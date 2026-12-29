"""通用小工具。"""

from __future__ import annotations

import datetime as _dt
import re
import uuid
from pathlib import Path


def uid(n: int = 12) -> str:
    """短随机 ID（hex）。"""
    return uuid.uuid4().hex[:n]


def now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def human_size(n: int | float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


def safe_filename(name: str) -> str:
    """去掉路径分隔符和控制字符，保证可以作为文件名的一部分。"""
    name = _UNSAFE.sub("_", Path(name).name).strip(" .")
    return name[:150] or "unnamed"


def dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total
