"""把 Docker 构建所需的全部依赖 wheel 预下载到 wheels/，实现离线/加速构建。

在有网络的电脑上、用仓库自带的 Python 3.12 运行：
    .venv/Scripts/python.exe scripts/download_wheels.py

生成的 wheels/ 目录随代码一起拷到 NAS（scp / rsync / SMB），之后
docker compose up -d --build 时检测到 wheels/.complete 就完全离线安装，
不再访问 PyPI / PyTorch 源；没有 wheels/ 时构建自动回退在线安装。

说明：
- wheel 按 Linux x86_64 + CPython 3.12 下载（与 Dockerfile 的基础镜像一致），
  在 Windows/macOS 上运行本脚本也没问题（--platform 参数决定下载哪端的包）。
- requirements.txt 升级依赖版本后重新运行一次即可；旧的 wheel 留着不影响安装，
  想清理可先删除 wheels/ 里的文件再重跑。
- 下载源可用环境变量覆盖：WHEELS_PYPI_INDEX / WHEELS_TORCH_INDEX。
- 镜像偶发断连时自动重试；已下载的 wheel 会通过 --find-links 本地复用，不会重下。
"""

from __future__ import annotations

import os
import runpy
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WHEELS = ROOT / "wheels"
PY_VERSION = "3.12"
TORCH = "torch==2.16.0"
PLATFORMS = (
    "manylinux_2_28_x86_64",
    "manylinux_2_26_x86_64",
    "manylinux_2_17_x86_64",
    "manylinux2014_x86_64",
)
DEFAULT_PYPI_INDEX = "https://mirrors.aliyun.com/pypi/simple/"
DEFAULT_TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
ATTEMPTS = 4


def pip_download(spec: list[str], index: str) -> None:
    """在当前进程内调用 pip download（runpy），失败自动重试。

    已下载的 wheel 通过 --find-links 本地复用，重跑只补缺失的包。
    """
    last: SystemExit | None = None
    for attempt in range(1, ATTEMPTS + 1):
        old_argv = sys.argv
        sys.argv = [
            "pip", "download",
            "--dest", str(WHEELS),
            "--find-links", str(WHEELS),
            "--only-binary=:all:",
            "--python-version", PY_VERSION,
            # 镜像/网络偶发断连（IncompleteRead）时按断点续传，不整包重来
            "--resume-retries", "5",
            *(f"--platform={p}" for p in PLATFORMS),
            *spec,
            "--index-url", index,
        ]
        try:
            runpy.run_module("pip", run_name="__main__")
            return  # pip 成功时不抛异常、正常返回
        except SystemExit as e:  # pip 无论成败都以 sys.exit 退出：0/None = 成功
            code = e.code
            if code in (0, None):
                return
            last = SystemExit(code)
        finally:
            sys.argv = old_argv
        if attempt < ATTEMPTS:
            wait = 3 * attempt
            print(f"==> 第 {attempt} 次下载失败，{wait} 秒后重试（已下载的 wheel 本地复用，不会重下）…")
            time.sleep(wait)
    if last is not None:
        raise last
    raise RuntimeError("pip download 未能完成（未知原因）")


def _linux_marker_env() -> dict[str, str]:
    return {
        "implementation_name": "cpython",
        "implementation_version": "3.12.0",
        "os_name": "posix",
        "platform_machine": "x86_64",
        "platform_python_implementation": "CPython",
        "platform_release": "",
        "platform_system": "Linux",
        "platform_version": "",
        "python_full_version": "3.12.0",
        "python_version": PY_VERSION,
        "sys_platform": "linux",
    }


def _patch_markers_for_linux() -> None:
    """跨平台下载的关键一步：pip 评估依赖的环境标记（如 mcp 的 pywin32）用的是
    “当前解释器”的环境，在 Windows 上直接下载 Linux 包会把 win32 专属依赖
    （pywin32 等）也算进来导致解析失败。这里把 pip 内置的标记评估环境临时替换成
    目标 Linux 环境，只影响本进程内的 pip 下载。"""
    try:
        from pip._vendor.packaging import markers as _vendored_markers
    except Exception:
        print("⚠️ 未能定位 pip 内置的 markers 模块，跳过环境标记补丁："
              "在 Windows 上运行可能因 win32 专属依赖（pywin32 等）解析失败")
        return
    _vendored_markers.default_environment = _linux_marker_env
    _vendored_markers._kb_linux_patch = True  # type: ignore[attr-defined]


def main() -> int:
    pypi_index = os.environ.get("WHEELS_PYPI_INDEX") or DEFAULT_PYPI_INDEX
    torch_index = os.environ.get("WHEELS_TORCH_INDEX") or DEFAULT_TORCH_INDEX

    if sys.version_info[:2] != (3, 12):
        print(
            f"请用仓库自带的 Python 3.12 运行本脚本（当前 {sys.version.split()[0]}）："
            ".venv/Scripts/python.exe scripts/download_wheels.py"
        )
        return 2

    _patch_markers_for_linux()
    WHEELS.mkdir(exist_ok=True)
    (WHEELS / ".complete").unlink(missing_ok=True)  # 下载未完成前先摘掉完成标记，构建会走在线回退

    print(f"==> 下载 {TORCH} 及其依赖（来自 {torch_index}）…")
    pip_download([TORCH], torch_index)

    print(f"==> 下载 requirements.txt 及全部传递依赖（来自 {pypi_index}）…")
    pip_download(["-r", str(ROOT / "requirements.txt")], pypi_index)

    (WHEELS / ".complete").write_text("ok\n", encoding="utf-8")
    wheels = sorted(WHEELS.glob("*.whl"))
    size = sum(f.stat().st_size for f in WHEELS.iterdir() if f.is_file())
    print(f"==> 完成：{len(wheels)} 个 wheel，共 {size / 1048576:.0f} MB，已写入 wheels/.complete")

    verify_offline()
    shutil.rmtree(ROOT / "local-data" / "verify", ignore_errors=True)
    print("==> 把整个 wheels/ 目录随代码一起拷到 NAS，docker compose up -d --build 即离线安装")
    return 0


def verify_offline() -> None:
    """自检：完全离线（--no-index）解析整个依赖闭包，确认 wheels/ 不缺包。"""
    import shutil

    target = ROOT / "local-data" / "verify"
    shutil.rmtree(target, ignore_errors=True)
    sys.argv = [
        "pip", "install", "--dry-run", "--no-index",
        "--find-links", str(WHEELS),
        "--target", str(target),
        "--only-binary=:all:",
        "--python-version", PY_VERSION,
        *(f"--platform={p}" for p in PLATFORMS),
        "-r", str(ROOT / "requirements.txt"),
        TORCH,
    ]
    print("==> 自检：--no-index 离线解析全部依赖 …")
    try:
        runpy.run_module("pip", run_name="__main__")
    except SystemExit as e:
        if e.code not in (0, None):
            raise SystemExit(
                f"离线解析失败：wheels/ 缺少依赖或版本不匹配（{e.code}）。"
                "删除 wheels/ 里的文件后重新运行本脚本可重建。"
            ) from e
    print("==> 自检通过：wheels/ 可满足全部依赖（含 torch），构建无需访问任何源")


if __name__ == "__main__":
    sys.exit(main())
