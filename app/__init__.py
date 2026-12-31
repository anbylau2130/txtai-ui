"""txtai 知识库：FastAPI + 单页界面 + MCP 服务。"""

__version__ = "2.0.0"


def ui_version() -> str:
    """前端静态资源的版本号（static/index.html 里的 v=N）。

    后端版本号很少变，前端却几乎每次提交都在变；界面里显示它，升级后一眼能看出浏览器拿到的是哪一版。
    """
    import re
    from pathlib import Path

    try:
        html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text("utf-8")
    except OSError:
        return ""
    m = re.search(r'app\.js\?v=(\w+)', html)
    return f"v{m.group(1)}" if m else ""
