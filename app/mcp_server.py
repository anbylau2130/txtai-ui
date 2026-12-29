"""MCP 服务：Streamable HTTP（无状态 JSON 模式），端点 /mcp。

工具按知识库语义设计（分组范围、文件路径 + 行号、可读原文），返回 Markdown 文本供大模型直接使用。
"""

from __future__ import annotations

from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.routing import Route

from .auth import Auth
from .kb import KnowledgeBase

INSTRUCTIONS = """这是一个本地知识库（txtai 向量检索）。用法：
1. 先用 kb_list_groups 查看有哪些分组（知识库），了解可用的范围。
2. 用 kb_search 做语义检索；可用 group 参数把范围限定到某个分组（填分组名称或路径，如 "订单系统/支付模块"）。
3. 检索结果给出文件路径和行号；需要完整上下文时用 kb_read_document 读取该文件的指定行范围（大文件请分段读）。
4. 想了解某个分组里有哪些文件时用 kb_list_documents。
回答时请引用来源（文件路径 + 行号）。"""


def _fence(text: str, lang: str | None) -> str:
    text = text.rstrip("\n")
    fence = "````" if "```" in text else "```"
    return f"{fence}{lang or ''}\n{text}\n{fence}"


def _lang_for(kb: KnowledgeBase, r: dict) -> str | None:
    from .highlight import lang_for

    lang = lang_for(r["name"], r.get("chunk_kind"))
    if lang in ("text", "markdown", None):
        return None
    return lang


def _format_search(res: dict, scope: str) -> str:
    if not res["results"]:
        return f"在 {scope} 中没有找到相关内容。可以换个说法再试，或先用 kb_list_documents 查看该范围内有哪些文档。"
    out = [f"在 {scope} 中找到 {len(res['results'])} 条相关片段（按相关度排序）："]
    for i, r in enumerate(res["results"], 1):
        lines = r.get("lines")
        loc = f"第 {lines[0]}-{lines[1]} 行" if lines else ""
        head = f"[{i}] {r['group_path']} › {r['name']}  {loc}  相关度 {r['score']}"
        if r.get("heading"):
            head += f"\n    章节: {r['heading']}"
        out.append(head + "\n" + _fence(r["text"], _lang_for(None, r)))
    return "\n\n".join(out)


def _resolve_doc(kb: KnowledgeBase, ref: str) -> dict | str:
    docs = kb.store.docs_in()
    for d in docs:
        if d["id"] == ref:
            return d
    exact = [d for d in docs if d["name"] == ref]
    if len(exact) == 1:
        return exact[0]
    tail = [d for d in docs if d["name"].lower().endswith(ref.lower().lstrip("./"))]
    if len(tail) == 1:
        return tail[0]
    if len(tail) > 1:
        return "有多个匹配的文档，请用完整路径或 id：\n" + "\n".join(f"- {d['name']}  (id {d['id']})" for d in tail[:30])
    return "找不到该文档。可用 kb_list_documents 查看文档列表（支持按关键字过滤）。"


def build_mcp(kb: KnowledgeBase, auth: Auth):
    """返回 (路由列表, lifespan 上下文管理器工厂, 中间件列表)，由 main.py 挂到 FastAPI 上。"""
    mcp = MCPServer(name="txtai-kb", instructions=INSTRUCTIONS, version="2.0")

    @mcp.tool(description="语义检索知识库。query 用自然语言描述要找的内容（中英文皆可）；group 可选，填分组名称或路径以限定范围；limit 为返回条数。返回片段文本及所在文件、行号、分组。", annotations=ToolAnnotations(readOnlyHint=True))
    async def kb_search(query: str, group: str | None = None, limit: int = 5) -> str:
        gid = None
        scope = "全部知识库"
        if group:
            gid = kb.store.resolve_group(group)
            if not gid:
                names = [g["path"] for g in kb.groups()]
                return f"没有找到分组 {group!r}。可用分组：\n" + "\n".join(f"- {n}" for n in names)
            scope = f"分组「{kb.store.group_path(gid)}」"
        res = await anyio.to_thread.run_sync(lambda: kb.search(query, max(1, min(limit, 20)), gid))
        return _format_search(res, scope)

    @mcp.tool(description="列出知识库中的全部分组（树状），以及每个分组包含的文档数和片段数。用于了解有哪些知识库可供检索。", annotations=ToolAnnotations(readOnlyHint=True))
    async def kb_list_groups() -> str:
        groups = kb.groups()
        by_parent: dict[str | None, list[dict]] = {}
        for g in groups:
            by_parent.setdefault(g.get("parent"), []).append(g)
        lines: list[str] = []

        def walk(parent, depth):
            for g in sorted(by_parent.get(parent, []), key=lambda x: x["name"]):
                src = (g.get("source") or {}).get("dir")
                extra = f"  (目录: {src})" if src else ""
                lines.append(f"{'  ' * depth}- {g['path']}  [{g['docs']} 个文档, {g['chunks']} 个片段]{extra}")
                walk(g["id"], depth + 1)

        walk(None, 0)
        return "\n".join(lines) or "知识库还没有任何分组。"

    @mcp.tool(description="列出某个分组（或全部）里的文档清单。group 可选（名称或路径）；keyword 可选，按文件名过滤。返回文件名、id、片段数、行数，便于决定要读取哪个文件。", annotations=ToolAnnotations(readOnlyHint=True))
    async def kb_list_documents(group: str | None = None, keyword: str | None = None, limit: int = 50) -> str:
        gid = kb.store.resolve_group(group) if group else None
        if group and not gid:
            return f"没有找到分组 {group!r}。"
        res = kb.documents(gid, keyword, sort="name", page=1, page_size=max(1, min(limit, 500)))
        if not res["items"]:
            return "没有匹配的文档。"
        scope = f"分组「{kb.store.group_path(gid)}」" if gid else "全部知识库"
        lines = [f"{scope} 共 {res['total']} 个文档（显示前 {len(res['items'])} 个）："]
        for d in res["items"]:
            lines.append(f"- {d['name']}  [{d['id']}]  {d['chunks']} 段{'，' + str(d['lines']) + ' 行' if d.get('lines') else ''}")
        return "\n".join(lines)

    @mcp.tool(description="读取某个文档的原文（带行号）。document 填文件路径（如 Services/PayService.cs）或文档 id；start_line/end_line 可选，指定行范围（大文件请分段读取，每次最多 1000 行）。用于在检索命中后查看完整上下文。", annotations=ToolAnnotations(readOnlyHint=True))
    async def kb_read_document(document: str, start_line: int | None = None, end_line: int | None = None) -> str:
        def run():
            d = _resolve_doc(kb, document)
            if isinstance(d, str):
                return d
            total_hint = ""
            start = start_line or 1
            end = end_line
            if end is None:
                if start == 1 and (d.get("lines") or 0) > 400:
                    end = 400
                    total_hint = f"\n（文件共 {d['lines']} 行，此处只显示前 400 行；用 start_line/end_line 继续读取）"
                else:
                    end = start + 399
            data = kb.read_document(d["id"], start, min(end, start + 999))
            content = data["content"]
            width = len(str(data["end"]))
            body = "\n".join(f"{n:>{width}}│ {line}" for n, line in zip(range(data["start"], data["end"] + 1), content.split("\n")))
            head = f"{kb.store.group_path(d.get('group'))} › {d['name']}  第 {data['start']}-{data['end']} 行（共 {data['total_lines']} 行）"
            return head + "\n" + _fence(body, None) + total_hint

        return await anyio.to_thread.run_sync(run)

    # 无状态 JSON 模式：每个请求独立处理，客户端无需维持会话；NAS 通过 IP/域名访问，关闭 Host 校验（已有自己的鉴权）
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp", json_response=True, stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False, validate_host=False, validate_origin=False),
    )

    class Guarded:
        """在 MCP 路由前套一层鉴权（Bearer / Basic / Cookie 均可）。"""

        def __init__(self, inner, methods):
            self.inner, self.methods = inner, methods

        async def __call__(self, scope, receive, send):
            await auth(Request(scope, receive))
            await self.inner(scope, receive, send)

    routes = [Route(r.path, endpoint=Guarded(r.app, r.methods), methods=list(r.methods or ["GET", "POST", "DELETE"])) for r in app.routes if isinstance(r, Route)]
    return routes, app.router.lifespan_context, list(app.user_middleware), mcp
