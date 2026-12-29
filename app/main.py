"""应用入口：uvicorn app.main:app"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware

from . import __version__
from .api import router as api_router
from .auth import Auth
from .config import Config
from .kb import KnowledgeBase
from .mcp_server import build_mcp

log = logging.getLogger("kb")
STATIC = Path(__file__).resolve().parent.parent / "static"


def _csp() -> dict[str, str]:
    """安全响应头。index.html 里的内联 import map 需要 CSP 哈希放行，这里在启动时按其实际内容计算。"""
    import base64
    import hashlib
    import re

    script_src = "'self'"
    try:
        html = (STATIC / "index.html").read_text("utf-8")
        m = re.search(r'<script type="importmap">(.*?)</script>', html, re.S)
        if m:
            digest = base64.b64encode(hashlib.sha256(m.group(1).encode("utf-8")).digest()).decode()
            script_src += f" 'sha256-{digest}'"
    except OSError:
        pass
    return {
        "Content-Security-Policy": f"default-src 'self'; script-src {script_src}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
        "X-Frame-Options": "DENY",
    }


HEADERS = _csp()


def create_app() -> FastAPI:
    cfg = Config.from_env()
    auth = Auth(cfg)
    kb = KnowledgeBase(cfg)
    mcp_routes, mcp_lifespan, mcp_middleware, _ = build_mcp(kb, auth)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        def boot():
            try:
                kb.start()
                app.state.ready = True
            except Exception as e:  # noqa: BLE001
                log.exception("初始化失败")
                app.state.error = f"{e.__class__.__name__}: {e}"

        threading.Thread(target=boot, name="kb-boot", daemon=True).start()
        async with mcp_lifespan(app):
            yield

    app = FastAPI(title=cfg.title, version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cfg, app.state.auth, app.state.kb = cfg, auth, kb
    app.state.ready, app.state.error = False, None
    app.user_middleware.extend(mcp_middleware)
    app.add_middleware(GZipMiddleware, minimum_size=1024)  # 预览/渲染 HTML 和检索 JSON 都不小，走 gzip
    app.include_router(api_router)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        if request.url.path.startswith("/static/"):
            # ES 模块之间是相对路径 import，无法逐个加版本号；必须每次协商校验，否则更新后浏览器会混用新旧模块
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse({"detail": exc.detail, "code": exc.status_code}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("未处理异常: %s %s", request.method, request.url.path)
        return JSONResponse({"detail": f"服务器内部错误: {exc.__class__.__name__}"}, status_code=500)

    for r in mcp_routes:
        app.router.routes.append(r)

    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(str(STATIC / "index.html"), headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.svg", include_in_schema=False)
    async def favicon():
        return FileResponse(str(STATIC / "favicon.svg"))

    @app.get("/api/openapi.json", include_in_schema=False)
    async def openapi(request: Request):
        await auth(request)
        return app.openapi()

    return app


app = create_app()


def main() -> None:
    """开发用：python -m app.main"""
    import os

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run("app.main:app", host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "7860")), log_level="info")


if __name__ == "__main__":
    main()
