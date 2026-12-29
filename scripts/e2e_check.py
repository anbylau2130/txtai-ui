"""端到端检查：REST API + MCP（需要服务已在 BASE 上运行）。

    python scripts/e2e_check.py [--base http://127.0.0.1:7860] [--password xxx]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import httpx

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ✅ " if cond else "  ❌ ") + name + (f"  — {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def wait_job(c: httpx.Client, job: dict, timeout: float = 600) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/jobs/{job['id']}").json()
        if j["status"] in ("done", "error", "cancelled"):
            return j
        time.sleep(0.5)
    raise TimeoutError("job timeout")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:7860")
    ap.add_argument("--password", default="test-pass")
    ap.add_argument("--username", default="admin")
    args = ap.parse_args()
    base = args.base
    H = {"X-Requested-With": "kb"}

    print("== 健康 / 鉴权 ==")
    with httpx.Client(base_url=base, timeout=60) as c:
        h = c.get("/api/health").json()
        check("health 公开可访问", h.get("status") in ("ok", "starting"), str(h))
        r = c.get("/api/stats")
        check("未登录访问受保护接口 → 401", r.status_code == 401)
        r = c.post("/api/auth/login", json={"username": args.username, "password": "wrong"}, headers=H)
        check("错误密码被拒绝", r.status_code == 401)
        r = c.post("/api/auth/login", json={"username": args.username, "password": args.password}, headers=H)
        check("登录成功并拿到 Cookie", r.status_code == 200 and "kb_session" in r.headers.get("set-cookie", ""))
        r = c.post("/api/groups", json={"name": "csrf-test"})
        check("Cookie 鉴权的修改请求缺少防跨站头 → 403", r.status_code == 403)
        r = c.post("/api/groups", json={"name": "csrf-test"}, headers=H)
        check("带头后成功", r.status_code == 201, r.text[:80])
        gid_csrf = r.json().get("id")
        r = c.post("/api/groups", json={"name": "origin-test"}, headers={**H, "Origin": "http://evil.example"})
        check("跨站 Origin 被拒绝", r.status_code == 403)
        basic = httpx.Client(base_url=base, timeout=60, auth=(args.username, args.password))
        bearer = httpx.Client(base_url=base, timeout=60, headers={"Authorization": f"Bearer {args.password}"})
        check("HTTP Basic 可用", basic.get("/api/stats").status_code == 200)
        check("Bearer 可用", bearer.get("/api/stats").status_code == 200)
        check("页面可访问且带 CSP", "content-security-policy" in c.get("/").headers)

    with httpx.Client(base_url=base, timeout=120, headers=H, auth=(args.username, args.password)) as c:
        print("\n== 目录扫描入库 ==")
        r = c.get("/api/projects/preview", params={"path": "demo"})
        pv = r.json()
        check("扫描预览", r.status_code == 200 and pv["files"] > 5, f"files={pv.get('files')} skipped_rules={pv.get('skipped_rules')} large={pv.get('skipped_large_count')}")
        check("锁文件/压缩文件/隐藏文件被规则跳过", pv.get("skipped_rules", 0) >= 2)
        check("超大文件被跳过", "big.json" in pv.get("skipped_large", []))
        r = c.post("/api/ingest/scan", json={"path": "demo", "name": "Demo 订单系统"})
        job = wait_job(c, r.json())
        check("扫描任务完成", job["status"] == "done", json.dumps(job.get("result"), ensure_ascii=False)[:200])
        check("入库了文件且没有失败", job["result"].get("indexed", 0) >= 5 and job["result"].get("failed", 0) == 0)
        demo_group = next(g["id"] for g in c.get("/api/groups").json()["groups"] if g["name"] == "Demo 订单系统")
        docs = c.get("/api/documents", params={"group_id": demo_group, "page_size": 100}).json()
        check("跳过目录/锁文件/压缩文件/大文件均未入库", not any(
            x in d["name"] for d in docs["items"] for x in ("node_modules", "big.json", "app.min.js", "package-lock", ".env")), str([d["name"] for d in docs["items"]]))
        check("文档列表包含 GBK 文件", any("LegacyHelper" in d["name"] for d in docs["items"]))

        print("\n== 增量重扫 ==")
        r = c.post("/api/ingest/scan", json={"group_id": demo_group})
        job2 = wait_job(c, r.json())
        check("无改动重扫：全部复用、零编码", job2["status"] == "done" and job2["result"]["unchanged"] == job2["result"]["files"] and job2["chunks_done"] == 0,
              f"unchanged={job2['result'].get('unchanged')} files={job2['result'].get('files')} encoded={job2.get('chunks_done')}")

        print("\n== 检索 ==")
        r = c.post("/api/search", json={"query": "支付失败重试", "limit": 5})
        res = r.json()
        check("全库检索返回结果", r.status_code == 200 and len(res["results"]) > 0, f"took {res.get('took_ms')}ms")
        top = res["results"][0]
        check("结果带文件名/行号/分组/高亮", top.get("name") and top.get("lines") and top.get("group_path") and "<span" in top.get("html", ""), json.dumps({k: top[k] for k in ("name", "lines", "heading", "score")}, ensure_ascii=False))
        check("中文检索命中支付相关代码", any("Pay" in x["name"] for x in res["results"][:3]), str([x["name"] for x in res["results"][:3]]))
        r = c.post("/api/search", json={"query": "nginx 反向代理配置", "limit": 3})
        check("Markdown 内容可检索", any(x["name"].endswith(".md") for x in r.json()["results"]), str([x["name"] for x in r.json()["results"][:3]]))
        r = c.post("/api/search", json={"query": "GBK 编码的旧文件", "limit": 3})
        check("GBK 文件内容可检索", any("LegacyHelper" in x["name"] for x in r.json()["results"][:3]))
        r = c.post("/api/search", json={"query": "订单", "limit": 5, "group_id": gid_csrf})
        check("限定空分组检索返回空", r.status_code == 200 and r.json()["results"] == [])
        r = c.post("/api/search", json={"query": "订单", "limit": 5, "group_id": demo_group})
        check("限定分组的检索结果全部来自该分组", all(x["group_id"] == demo_group for x in r.json()["results"]) and r.json()["results"])

        print("\n== 预览 / 高亮 ==")
        doc = next(d for d in docs["items"] if d["name"].endswith("PayService.cs"))
        f = c.get(f"/api/documents/{doc['id']}/file", params={"start": 1, "end": 40, "lines": "20,21"}).json()
        check("文件分页读取", f["start"] == 1 and f["end"] == 40 and "PayService" in f["content"])
        check("语法高亮 + 行号锚点 + 指定行高亮", 'id="L-20"' in f["html"] and "hll" in f["html"] and "<span" in f["html"])
        r = c.get(f"/api/documents/does-not-exist/file")
        check("不存在的文档 → 404", r.status_code == 404)

        print("\n== 分组 / 文档管理 ==")
        r = c.delete(f"/api/groups/{gid_csrf}")
        check("删除分组", r.status_code == 200)
        d = c.get("/api/documents", params={"group_id": demo_group, "q": "Legacy", "page_size": 10}).json()
        check("文档按关键字过滤", d["total"] == 1)
        r = c.request("DELETE", "/api/documents", json={"ids": [d["items"][0]["id"]]})
        check("删除文档", r.status_code == 200 and r.json()["deleted"] == 1)
        check("删除后检索不到", not any("LegacyHelper" in x["name"] for x in c.post("/api/search", json={"query": "GBK 编码", "limit": 10}).json()["results"]))
        stats = c.get("/api/stats").json()
        check("注册表与索引片段数一致", stats["chunks"] == stats["index_chunks"], f"{stats['chunks']} vs {stats['index_chunks']}")

        print("\n== 上传 / 笔记 ==")
        r = c.post("/api/ingest/upload", files=[("files", ("笔记说明.md", "# 上传测试\n\n这是一段上传的测试内容，关于库存扣减的规则。\n".encode("utf-8"), "text/markdown"))], data={"group_id": demo_group})
        j = wait_job(c, r.json())
        check("上传并入库", j["status"] == "done" and j["result"]["files"] == 1, json.dumps(j.get("result"), ensure_ascii=False))
        r = c.post("/api/ingest/note", json={"name": "临时笔记", "text": "## 会议纪要\n\n下周上线支付网关切换。", "group_id": demo_group})
        j = wait_job(c, r.json())
        check("笔记入库", j["status"] == "done")
        check("笔记内容可检索", any(x["name"] == "临时笔记" for x in c.post("/api/search", json={"query": "支付网关切换上线时间", "limit": 5}).json()["results"]))
        r = c.post("/api/ingest/upload", files=[("files", ("x.exe", b"MZ123", "application/octet-stream"))])
        check("不支持的类型被拒绝", r.status_code == 400)

    print("\n== MCP ==")
    asyncio.run(mcp_check(base, args.password))


async def mcp_check(base: str, password: str) -> None:
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    url = f"{base}/mcp"

    def walk(e: BaseException) -> str:
        parts = [f"{type(e).__name__}: {e}"]
        for sub in getattr(e, "exceptions", None) or []:
            parts.append(walk(sub))
        if e.__cause__:
            parts.append(walk(e.__cause__))
        return " | ".join(parts)

    try:
        async with httpx.AsyncClient(timeout=30) as hc:
            async with streamable_http_client(url, http_client=hc) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
        check("未鉴权的 MCP 请求被拒绝（不应走到这里）", False)
    except BaseException as e:  # noqa: BLE001
        text = walk(e).lower()
        # SDK 对非 2xx 统一抛 "Server returned an error response"（服务端实际返回 401，见下方 curl 级检查）
        check("未鉴权的 MCP 请求被拒绝", "error response" in text or "401" in text or "unauthor" in text, text[:120])
    r = httpx.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1"}}},
        headers={"Accept": "application/json, text/event-stream"}, timeout=30)
    check("未鉴权 MCP 原始请求 → HTTP 401", r.status_code == 401)

    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {password}"}, timeout=120) as hc:
        async with streamable_http_client(url, http_client=hc) as (r, w):
            async with ClientSession(r, w) as s:
                init = await s.initialize()
                check("MCP initialize", init.server_info.name == "txtai-kb", init.server_info.name)
                tools = await s.list_tools()
                names = sorted(t.name for t in tools.tools)
                check("tools/list 暴露 4 个工具", names == ["kb_list_documents", "kb_list_groups", "kb_read_document", "kb_search"], str(names))
                res = await s.call_tool("kb_list_groups", {})
                text = res.content[0].text
                check("kb_list_groups", "Demo 订单系统" in text, text.replace("\n", " | ")[:120])
                res = await s.call_tool("kb_search", {"query": "支付失败怎么重试", "limit": 3})
                text = res.content[0].text
                check("kb_search 返回文件+行号", "第" in text and "行" in text and "PayService.cs" in text, text.split("\n")[1][:120] if "\n" in text else text[:120])
                res = await s.call_tool("kb_search", {"query": "运维", "group": "Demo 订单系统", "limit": 2})
                check("kb_search 按分组路径过滤", "分组「Demo 订单系统」" in res.content[0].text)
                res = await s.call_tool("kb_list_documents", {"group": "Demo 订单系统", "keyword": "Service"})
                check("kb_list_documents 关键字过滤", "PayService.cs" in res.content[0].text and "README" not in res.content[0].text)
                res = await s.call_tool("kb_read_document", {"document": "Services/PayService.cs", "start_line": 1, "end_line": 30})
                text = res.content[0].text
                check("kb_read_document 带行号", " 1│ using System;" in text and "class PayService" in text, text.split("\n")[0][:120])
                res = await s.call_tool("kb_read_document", {"document": "README.md"})
                check("kb_read_document 整文件读取", "# Demo 订单系统" in res.content[0].text)


if __name__ == "__main__":
    completed = False
    try:
        main()
        completed = True
    finally:
        print("\n" + ("全部通过 ✅" if not FAILS and completed else f"失败 {len(FAILS)} 项: {FAILS}" + ("" if completed else "（脚本异常中断）")))
        sys.exit(1 if FAILS or not completed else 0)
