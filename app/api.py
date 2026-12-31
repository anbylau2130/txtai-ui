"""REST API（/api/*）：界面、脚本、curl 共用。鉴权见 auth.py。"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .auth import COOKIE, Auth
from .gitignore import DEFAULT_IGNORE_RULES, IgnoreRules
from .highlight import highlight_inline, highlight_page, lang_for
from .kb import KnowledgeBase
from .store import _UNSET

router = APIRouter(prefix="/api")


def get_kb(request: Request) -> KnowledgeBase:
    state = request.app.state
    if getattr(state, "error", None):
        raise HTTPException(503, f"服务初始化失败: {state.error}")
    if not getattr(state, "ready", False):
        raise HTTPException(503, "服务正在初始化（加载模型 / 索引），请稍候")
    return state.kb


async def guard(request: Request) -> str:
    return await request.app.state.auth(request)


def _err(e: Exception) -> HTTPException:
    if isinstance(e, KeyError):
        return HTTPException(404, str(e.args[0]) if e.args else "不存在")
    if isinstance(e, FileNotFoundError):
        return HTTPException(404, "源文件不存在")
    if isinstance(e, ValueError):
        return HTTPException(400, str(e))
    raise e


# ====================================================================== 公共 / 鉴权
@router.get("/health")
async def health(request: Request):
    s = request.app.state
    if getattr(s, "error", None):
        return {"status": "error", "detail": s.error, "version": __version__}
    if not getattr(s, "ready", False):
        return {"status": "starting", "version": __version__}
    return {"status": "ok", "version": __version__, "chunks": s.kb.store.chunk_count, "docs": len(s.kb.store.data["docs"]),
            "jobs": s.kb.jobs.active_count, "model": s.cfg.model, "need_rebuild": s.kb.engine.need_rebuild}


class LoginIn(BaseModel):
    username: str = ""
    password: str = ""


@router.post("/auth/login")
async def login(body: LoginIn, request: Request):
    auth: Auth = request.app.state.auth
    token = auth.login(request, body.username, body.password)
    cfg = request.app.state.cfg
    resp = JSONResponse({"ok": True, "username": cfg.username if cfg.auth_enabled else "anonymous"})
    resp.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=auth.is_secure(request), max_age=auth.cookie_max_age(cfg))
    return resp


@router.post("/auth/logout")
async def logout(request: Request):
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@router.get("/auth/me")
async def me(request: Request):
    auth: Auth = request.app.state.auth
    try:
        user = await auth(request)
    except HTTPException:
        user = None
    cfg = request.app.state.cfg
    return {"authenticated": user is not None, "username": user, "auth_enabled": cfg.auth_enabled,
            "ready": getattr(request.app.state, "ready", False)}


# ====================================================================== 系统
@router.get("/stats", dependencies=[Depends(guard)])
async def stats(kb: KnowledgeBase = Depends(get_kb)):
    return await asyncio.to_thread(kb.stats)


# ====================================================================== 分组
class GroupIn(BaseModel):
    name: str
    parent_id: str | None = None


class GroupPatch(BaseModel):
    name: str | None = None
    move_to: str | None = None  # 不传不移动；传 "root" 移到根；传分组 id 移到其下


@router.get("/groups", dependencies=[Depends(guard)])
async def list_groups(kb: KnowledgeBase = Depends(get_kb)):
    return {"groups": kb.groups()}


@router.post("/groups", dependencies=[Depends(guard)], status_code=201)
async def create_group(body: GroupIn, kb: KnowledgeBase = Depends(get_kb)):
    try:
        return kb.create_group(body.name, body.parent_id)
    except Exception as e:
        raise _err(e)


@router.patch("/groups/{gid}", dependencies=[Depends(guard)])
async def update_group(gid: str, body: GroupPatch, kb: KnowledgeBase = Depends(get_kb)):
    try:
        parent = None if body.move_to == "root" else body.move_to
        return kb.update_group(gid, body.name, parent if body.move_to is not None else _UNSET)
    except Exception as e:
        raise _err(e)


@router.delete("/groups/{gid}", dependencies=[Depends(guard)])
async def delete_group(gid: str, move_docs_to: str | None = None, kb: KnowledgeBase = Depends(get_kb)):
    try:
        return kb.delete_group(gid, move_docs_to)
    except Exception as e:
        raise _err(e)


# ====================================================================== 项目目录（选择器 / 预览）
@router.get("/projects/dirs", dependencies=[Depends(guard)])
async def list_dirs(path: str = "", kb: KnowledgeBase = Depends(get_kb)):
    try:
        return {"path": path, "dirs": await asyncio.to_thread(kb.list_dirs, path)}
    except Exception as e:
        raise _err(e)


@router.get("/projects/preview", dependencies=[Depends(guard)])
async def scan_preview(path: str = "", group_id: str | None = None, ignore_rules: str | None = None,
                       scan_max_mb: float | None = None, kb: KnowledgeBase = Depends(get_kb)):
    """扫描预览。按 group_id 的规则预览；也可直接传 ignore_rules（换行分隔）与 scan_max_mb 预览尚未保存的设置。"""
    try:
        rules = ignore_rules.split("\n") if ignore_rules is not None else None
        return await asyncio.to_thread(kb.scan_preview, path, group_id, rules, scan_max_mb)
    except Exception as e:
        raise _err(e)


# ====================================================================== 入库
class ScanIn(BaseModel):
    path: str | None = None
    group_id: str | None = None  # 给出时重扫该分组（忽略 path/name/parent_id）
    name: str | None = None
    parent_id: str | None = None
    force: bool = False
    # 可选：写入目标分组的扫描设置。不传 = 不改；ignore_rules 传 [] = 清除并恢复继承
    ignore_rules: list[str] | None = None
    scan_max_mb: float | None = None


class NoteIn(BaseModel):
    name: str = ""
    text: str
    group_id: str | None = None


def _job(job) -> dict:
    return job.to_dict()


@router.post("/ingest/scan", dependencies=[Depends(guard)], status_code=202)
async def ingest_scan(body: ScanIn, kb: KnowledgeBase = Depends(get_kb)):
    try:
        return _job(kb.submit_scan(body.path, body.group_id, body.name, body.parent_id, body.force,
                                   body.ignore_rules, body.scan_max_mb))
    except Exception as e:
        raise _err(e)


@router.post("/ingest/upload", dependencies=[Depends(guard)], status_code=202)
async def ingest_upload(files: list[UploadFile] = File(...), group_id: str | None = Form(None),
                        paths: list[str] | None = Form(None), kb: KnowledgeBase = Depends(get_kb)):
    """paths 与 files 一一对应：选择整个文件夹上传时是文件在文件夹内的相对路径（保留目录结构、
    按分组导入规则匹配）；单个文件上传可以不传。"""
    payload = []
    for f in files:
        data = await f.read()
        payload.append((f.filename or "unnamed", data))
    try:
        return _job(await asyncio.to_thread(kb.submit_upload, payload, group_id, paths))
    except Exception as e:
        raise _err(e)


@router.post("/ingest/note", dependencies=[Depends(guard)], status_code=202)
async def ingest_note(body: NoteIn, kb: KnowledgeBase = Depends(get_kb)):
    try:
        return _job(await asyncio.to_thread(kb.submit_note, body.name, body.text, body.group_id))
    except Exception as e:
        raise _err(e)


class RebuildIn(BaseModel):
    force: bool = False


@router.post("/reindex", dependencies=[Depends(guard)], status_code=202)
async def reindex(body: RebuildIn | None = None, kb: KnowledgeBase = Depends(get_kb)):
    return _job(kb.submit_rebuild(body.force if body else False))


# ====================================================================== 文档
@router.get("/documents", dependencies=[Depends(guard)])
async def documents(group_id: str | None = None, q: str | None = None, kind: str | None = None,
                    sort: str = "time", desc: bool = True, page: int = 1, page_size: int = 50,
                    kb: KnowledgeBase = Depends(get_kb)):
    return kb.documents(group_id, q, kind, sort, desc, max(1, page), max(1, min(page_size, 500)))


@router.get("/documents/lookup", dependencies=[Depends(guard)])  # 必须排在 /documents/{doc_id} 前面
async def lookup_document(path: str, from_id: str | None = None, kb: KnowledgeBase = Depends(get_kb)):
    """把 Markdown 里的相对链接解析成知识库里的文档（阅读视图里点链接、在抽屉里打开）。"""
    d = kb.store.lookup_document(path, from_id)
    if not d:
        raise HTTPException(404, "知识库里没有这个文档")
    return {"id": d["id"], "name": d["name"], "group_id": d.get("group"), "group_path": kb.store.group_path(d.get("group"))}


@router.get("/documents/{doc_id}", dependencies=[Depends(guard)])
async def document(doc_id: str, kb: KnowledgeBase = Depends(get_kb)):
    try:
        return kb.document(doc_id)
    except Exception as e:
        raise _err(e)


@router.get("/documents/{doc_id}/file", dependencies=[Depends(guard)])
async def document_file(doc_id: str, start: int = 1, end: int | None = None, hl: int = 1,
                        lines: str | None = None, kb: KnowledgeBase = Depends(get_kb)):
    try:
        data = await asyncio.to_thread(kb.read_document, doc_id, start, end)
    except Exception as e:
        raise _err(e)
    if hl:
        lang = lang_for(data["name"])
        context = ""
        if data["start"] > 1:
            try:
                context = (await asyncio.to_thread(kb.read_document, doc_id, max(1, data["start"] - 300), data["start"] - 1))["content"] + "\n"
            except Exception:  # noqa: BLE001
                context = ""
        hl_lines = [int(x) for x in (lines or "").split(",") if x.strip().isdigit()] or None
        data["html"] = await asyncio.to_thread(highlight_page, data["content"], lang, data["start"], context, hl_lines)
    return data


@router.get("/documents/{doc_id}/raw", dependencies=[Depends(guard)])
async def document_raw(doc_id: str, kb: KnowledgeBase = Depends(get_kb)):
    p = kb.raw_path(doc_id)
    if not p:
        raise HTTPException(404, "没有原始文件")
    return FileResponse(str(p), filename=p.name.split("_", 1)[-1], content_disposition_type="inline")


@router.get("/documents/{doc_id}/rendered", dependencies=[Depends(guard)])
async def document_rendered(doc_id: str, kb: KnowledgeBase = Depends(get_kb)):
    """Markdown 渲染视图（大文档首次渲染需要几秒，结果按内容哈希缓存）。"""
    try:
        return await asyncio.to_thread(kb.render_document, doc_id)
    except Exception as e:
        raise _err(e)


class DeleteDocsIn(BaseModel):
    ids: list[str]


@router.delete("/documents", dependencies=[Depends(guard)])
async def delete_documents(body: DeleteDocsIn, kb: KnowledgeBase = Depends(get_kb)):
    if not body.ids:
        raise HTTPException(400, "ids 不能为空")
    return await asyncio.to_thread(kb.delete_documents, body.ids)


@router.delete("/documents/{doc_id}", dependencies=[Depends(guard)])
async def delete_document(doc_id: str, kb: KnowledgeBase = Depends(get_kb)):
    return await asyncio.to_thread(kb.delete_documents, [doc_id])


# ====================================================================== 检索
class SearchIn(BaseModel):
    query: str = Field(..., min_length=1)
    limit: int = Field(10, ge=1, le=50)
    group_id: str | None = None


def _decorate(res: dict) -> dict:
    for r in res["results"]:
        r["html"] = highlight_inline(r.get("text", ""), lang_for(r["name"], r.get("chunk_kind")))
    return res


@router.post("/search", dependencies=[Depends(guard)])
async def search(body: SearchIn, kb: KnowledgeBase = Depends(get_kb)):
    try:
        res = await asyncio.to_thread(kb.search, body.query, body.limit, body.group_id)
    except Exception as e:
        raise _err(e)
    return await asyncio.to_thread(_decorate, res)


@router.get("/search", dependencies=[Depends(guard)])
async def search_get(q: str, limit: int = 10, group_id: str | None = None, raw: int = 0, kb: KnowledgeBase = Depends(get_kb)):
    try:
        res = await asyncio.to_thread(kb.search, q, max(1, min(limit, 50)), group_id)
    except Exception as e:
        raise _err(e)
    if raw:  # 兼容旧接口：返回纯文本，不附带高亮 HTML
        return res
    return await asyncio.to_thread(_decorate, res)


# ====================================================================== 导入规则（gitignore 风格，按分组继承）
class IgnoreIn(BaseModel):
    rules: list[str]  # 空列表 = 清除该分组自己的规则，恢复继承父分组


def _validate_rules(rules: list[str]) -> None:
    if len(rules) > 500:
        raise HTTPException(400, "规则不能超过 500 行")
    for line in rules:
        if len(line) > 500:
            raise HTTPException(400, "单条规则不能超过 500 字符")
    try:
        IgnoreRules(rules)  # 先编译一遍：非法规则（如 [z-a]）在这里拒绝，而不是等到扫描时才报错
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/settings/ignore", dependencies=[Depends(guard)])
async def get_ignore_rules(kb: KnowledgeBase = Depends(get_kb), group_id: str | None = None):
    """某个分组自身配置的规则及其生效规则。group_id 省略时指根目录。"""
    gid = group_id or "default"
    g = kb.store.group(gid)
    if not g:
        raise HTTPException(404, "分组不存在")
    env_rules = kb.cfg.ignore_rules_env.strip()
    return {
        "group_id": gid,
        "group_path": kb.store.group_path(gid),
        "rules": kb.store.ignore_rules(gid),  # 自己配置的；空 = 继承
        "effective": kb.store.effective_ignore_rules(gid),  # 实际生效的（继承后的）
        "inherited": not kb.store.ignore_rules(gid),
        "default": DEFAULT_IGNORE_RULES.splitlines(),
        "source": "env" if env_rules else "ui",
        "env_rules": env_rules.splitlines() if env_rules else [],  # source=env 时真正生效的是这一套（KnowledgeBase.ignore 接管）
        "exts": sorted(kb.cfg.exts),
    }


@router.put("/settings/ignore", dependencies=[Depends(guard)])
async def set_ignore_rules(body: IgnoreIn, kb: KnowledgeBase = Depends(get_kb), group_id: str | None = None):
    _validate_rules(body.rules)
    gid = group_id or "default"
    if not kb.store.group(gid):
        raise HTTPException(404, "分组不存在")
    kb.store.set_ignore_rules(body.rules, gid)
    return {"ok": True, "group_id": gid, "rules": kb.store.ignore_rules(gid), "effective": kb.store.effective_ignore_rules(gid)}


# ====================================================================== 后台任务
@router.get("/jobs", dependencies=[Depends(guard)])
async def jobs(kb: KnowledgeBase = Depends(get_kb)):
    return {"jobs": kb.jobs.list(), "active": kb.jobs.active_count}


@router.get("/jobs/{job_id}", dependencies=[Depends(guard)])
async def job(job_id: str, kb: KnowledgeBase = Depends(get_kb)):
    j = kb.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "任务不存在")
    return j.to_dict()


@router.post("/jobs/{job_id}/cancel", dependencies=[Depends(guard)])
async def cancel_job(job_id: str, kb: KnowledgeBase = Depends(get_kb)):
    return {"ok": kb.jobs.cancel(job_id)}
