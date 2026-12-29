"""配置：全部来自环境变量（见 docker-compose.yml 注释）。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .chunking import ALL_EXTS

DEFAULT_SKIP_DIRS = {
    ".git", ".svn", ".hg", ".vs", ".idea", ".vscode", "node_modules", "bower_components",
    "bin", "obj", "packages", "__pycache__", "__pypackages__", "venv", ".venv", "env",
    "Debug", "Release", "TestResults", "dist", "build", "out", "target", "cmake-build-debug",
    ".next", ".nuxt", ".gradle", ".tox", ".pytest_cache", ".mypy_cache", ".ruff_cache", "coverage",
}
DEFAULT_SKIP_GLOBS = (
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "npm-shrinkwrap.json", "bun.lockb",
    "*.min.js", "*.min.css", "*.min.mjs", "*.map",
    "*.g.cs", "*.g.i.cs", "*.Designer.cs", "*.designer.cs", "*.Designer.vb", "*.generated.*",
    "*.pb.go", "*_pb2.py", "*_pb2_grpc.py", "*.pb.cc", "*.pb.h",
    ".DS_Store", "Thumbs.db", ".env", ".env.*",
)
DEFAULT_SKIP_FILENAMES = {"package-lock.json", "yarn.lock", ".DS_Store", "Thumbs.db"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def _csv(name: str) -> set[str]:
    return {x.strip() for x in os.getenv(name, "").split(",") if x.strip()}


@dataclass(frozen=True)
class Config:
    data_dir: Path
    project_root: Path
    username: str
    password: str
    title: str = "本地知识库"
    version: str = "2.0"

    # ---- 嵌入 ----
    model: str = "BAAI/bge-small-zh-v1.5"
    onnx: str = "0"  # 0 关闭 | 1 int8 量化 | fp32
    embed_backend: str = "local"  # local | openai
    embed_api_base: str = ""
    embed_api_key: str = ""
    embed_api_model: str = ""
    embed_api_batch: int = 16
    embed_api_allow_private: bool = False
    encode_batch: int = 32
    threads: int = 0  # 0 = 自动（全部核心）

    # ---- 切块 ----
    chunk_tmin: int = 60
    chunk_tmax: int = 450

    # ---- 扫描 / 上传 ----
    exts: set[str] = field(default_factory=lambda: set(ALL_EXTS))
    skip_dirs: set[str] = field(default_factory=lambda: set(DEFAULT_SKIP_DIRS))
    skip_globs: tuple[str, ...] = DEFAULT_SKIP_GLOBS
    scan_max_mb: float = 2.0
    large_mb: float = 1.0
    max_upload_mb: float = 50.0
    ignore_rules_env: str = ""  # SCAN_IGNORE：部署级覆盖界面里的导入规则（多行，\n 分隔）

    session_days: int = 7

    @property
    def auth_enabled(self) -> bool:
        return bool(self.password)

    @property
    def cloud(self) -> bool:
        return self.embed_backend == "openai"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def texts_dir(self) -> Path:
        return self.data_dir / "texts"

    @property
    def secret_path(self) -> Path:
        return self.data_dir / ".secret"

    @property
    def onnx_dir(self) -> Path:
        """首次开启 KB_ONNX 时导出并量化模型的缓存目录（放在 HF_HOME 卷里）。"""
        base = Path(os.getenv("HF_HOME") or (self.data_dir / "hf"))
        return base / "onnx-export"

    def encoder_id(self) -> str:
        """决定向量是否兼容的标识：不同模型/云端模型的向量不能混用。"""
        return f"openai:{self.embed_api_model}" if self.cloud else self.model

    def backend_label(self) -> str:
        if self.cloud:
            return f"云端 API · {self.embed_api_model}"
        if self.onnx == "1":
            return f"ONNX int8 · {self.model}"
        if self.onnx.lower() == "fp32":
            return f"ONNX fp32 · {self.model}"
        return f"PyTorch · {self.model}"

    @classmethod
    def from_env(cls) -> "Config":
        cfg = cls(
            data_dir=Path(os.getenv("DATA_DIR", "/data")),
            project_root=Path(os.getenv("PROJECT_ROOT", "/projects")),
            username=os.getenv("KB_USERNAME", "admin"),
            password=os.getenv("KB_PASSWORD", ""),
            title=os.getenv("KB_TITLE", "本地知识库"),
            model=os.getenv("MODEL_NAME", "BAAI/bge-small-zh-v1.5"),
            onnx=os.getenv("KB_ONNX", "0").strip(),
            embed_backend=os.getenv("EMBED_BACKEND", "local").strip().lower(),
            embed_api_base=os.getenv("EMBED_API_BASE", "").strip().rstrip("/"),
            embed_api_key=os.getenv("EMBED_API_KEY", "").strip(),
            embed_api_model=os.getenv("EMBED_API_MODEL", "").strip(),
            embed_api_batch=_int("EMBED_API_BATCH", 16),
            embed_api_allow_private=os.getenv("EMBED_API_ALLOW_PRIVATE", "0").strip() in ("1", "true", "yes"),
            encode_batch=_int("ENCODE_BATCH", 32),
            threads=_int("KB_THREADS", 0) or _int("OMP_NUM_THREADS", 0),
            chunk_tmin=_int("CHUNK_TMIN", 60),
            chunk_tmax=_int("CHUNK_TMAX", 450),
            exts={x if x.startswith(".") else "." + x for x in _csv("SCAN_EXTS")} or set(ALL_EXTS),
            skip_dirs=_csv("SCAN_SKIP_DIRS") or set(DEFAULT_SKIP_DIRS),
            skip_globs=tuple(sorted(_csv("SCAN_SKIP_GLOBS") or set(DEFAULT_SKIP_GLOBS))),
            scan_max_mb=_float("SCAN_MAX_MB", 2.0),
            large_mb=_float("LARGE_FILE_MB", 1.0),
            max_upload_mb=_float("MAX_UPLOAD_MB", 50.0),
            session_days=_int("SESSION_DAYS", 7),
            ignore_rules_env=os.getenv("SCAN_IGNORE", "").replace("\\n", "\n"),
        )
        if cfg.chunk_tmax <= cfg.chunk_tmin:
            cfg = Config(**{**cfg.__dict__, "chunk_tmin": 60, "chunk_tmax": 450})
        return cfg
