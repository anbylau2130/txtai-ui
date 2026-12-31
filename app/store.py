"""注册表：分组树 + 文档元数据 + 片段引用关系。

全部常驻内存；任何修改都会标记 dirty，由 save() 原子写盘（临时文件 + rename）。
片段用内容哈希标识，相同片段可被多个文档引用，引用计数归零的哈希由调用方从向量索引中删除。
"""

from __future__ import annotations

import json
import os
import posixpath
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .gitignore import DEFAULT_IGNORE_RULES
from .util import now, uid

VERSION = 2
DEFAULT_GROUP = "default"
_SEPS = ("›", "/", ">", "»", "->")
_UNSET = object()


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self._last_save = 0.0
        self._dirty = False
        self.data: dict[str, Any] = {"version": VERSION, "encoder": None, "groups": {}, "docs": {}, "rates": {}}
        self._refs: dict[str, set[str]] = {}  # 片段哈希 -> 引用它的文档 id
        self.load()

    # ------------------------------------------------------------------ 持久化
    def load(self) -> None:
        with self.lock:
            if self.path.exists():
                try:
                    data = json.loads(self.path.read_text("utf-8"))
                except (OSError, ValueError) as e:
                    bad = self.path.with_name(f"{self.path.stem}.corrupt-{int(time.time())}.json")
                    self.path.rename(bad)
                    raise RuntimeError(f"kb.json 已损坏，原文件保存在 {bad}") from e
                if isinstance(data, dict) and isinstance(data.get("docs"), dict) and isinstance(data.get("groups"), dict):
                    self.data.update({k: data[k] for k in ("version", "encoder", "groups", "docs", "rates") if k in data})
                # 旧版把导入规则放在顶层 ignore_rules；现在规则按分组存放，用户改过的搬到根目录分组上
                legacy = data.get("ignore_rules") if isinstance(data, dict) else None
                if isinstance(legacy, list) and legacy != DEFAULT_IGNORE_RULES.splitlines():
                    self.data["groups"].setdefault(DEFAULT_GROUP, {"id": DEFAULT_GROUP, "name": "根目录", "parent": None, "time": now()})
                    self.data["groups"][DEFAULT_GROUP]["ignore_rules"] = list(legacy)
                    self._dirty = True
            self._refs.clear()
            for doc_id, d in self.data["docs"].items():
                for h in d.get("chunks", []):
                    self._refs.setdefault(h, set()).add(doc_id)
            if DEFAULT_GROUP not in self.data["groups"]:
                self.data["groups"][DEFAULT_GROUP] = {"id": DEFAULT_GROUP, "name": "根目录", "parent": None, "time": now()}
                self._dirty = True
            # 根目录是唯一的顶层：旧数据中无父分组或父分组失效的都挂到根目录下
            for gid, g in self.data["groups"].items():
                if gid == DEFAULT_GROUP:
                    continue
                p = g.get("parent")
                if p is None or p == gid or p not in self.data["groups"]:
                    g["parent"] = DEFAULT_GROUP
                    self._dirty = True
            self.save(force=True)

    def _touch(self) -> None:
        self._dirty = True

    def save(self, force: bool = False) -> None:
        """force=False 时最多每 2 秒写一次（入库任务中频繁更新用）。"""
        with self.lock:
            if not self._dirty and not force:
                return
            if not force and time.time() - self._last_save < 2.0:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, separators=(",", ":")), "utf-8")
            os.replace(tmp, self.path)
            self._dirty, self._last_save = False, time.time()

    # ------------------------------------------------------------------ 分组
    def group(self, gid: str | None) -> dict | None:
        return self.data["groups"].get(gid) if gid else None

    def group_path(self, gid: str | None) -> str:
        groups = self.data["groups"]
        names: list[str] = []
        seen: set[str] = set()
        cur = gid
        while cur in groups and cur not in seen:
            seen.add(cur)
            if cur != DEFAULT_GROUP:  # 根目录不作为路径前缀，保持「订单系统 › 支付模块」这类路径不变
                names.append(groups[cur]["name"])
            cur = groups[cur].get("parent")
        return " › ".join(reversed(names)) if names else (groups[gid]["name"] if gid in groups else (gid or ""))

    def subtree(self, gid: str) -> set[str]:
        """gid 及其全部子孙。"""
        out = {gid}
        for k, v in self.data["groups"].items():
            p = v.get("parent")
            while p and p not in out:
                p = self.data["groups"].get(p, {}).get("parent")
            if p:
                out.add(k)
        return out

    def subtree_up(self, gid: str | None) -> list[str]:
        """gid 及其全部祖先（自下而上），用于把文档数向上汇总。"""
        out: list[str] = []
        seen: set[str] = set()
        cur = gid
        while cur and cur in self.data["groups"] and cur not in seen:
            seen.add(cur)
            out.append(cur)
            cur = self.data["groups"][cur].get("parent")
        return out

    def create_group(self, name: str, parent: str | None = None, source: dict | None = None) -> dict:
        with self.lock:
            name = (name or "").strip()
            if not name:
                raise ValueError("分组名称不能为空")
            parent = parent or DEFAULT_GROUP
            if parent not in self.data["groups"]:
                raise ValueError("父分组不存在")
            g = {"id": uid(8), "name": name[:80], "parent": parent, "time": now()}
            if source:
                g["source"] = source
            self.data["groups"][g["id"]] = g
            self._touch()
            self.save(force=True)
            return g

    def update_group(self, gid: str, name: str | None = None, parent: Any = _UNSET) -> dict:
        """改名 / 移动。parent 不传则保持不变，传 None 表示移到根目录下。"""
        with self.lock:
            g = self.data["groups"].get(gid)
            if not g:
                raise ValueError("分组不存在")
            if name is not None:
                name = name.strip()
                if not name:
                    raise ValueError("分组名称不能为空")
                g["name"] = name[:80]
            if parent is not _UNSET:
                parent = parent or DEFAULT_GROUP
                if gid == DEFAULT_GROUP:
                    # 根目录是唯一顶层：只改名、不能挂到别的分组下（"移到根目录"等于不动，允许）
                    if parent != DEFAULT_GROUP:
                        raise ValueError("根目录不能移动")
                else:
                    if parent not in self.data["groups"]:
                        raise ValueError("父分组不存在")
                    if parent in self.subtree(gid):
                        raise ValueError("不能把分组移动到它自己或它的子分组下")
                    g["parent"] = parent
            self._touch()
            self.save(force=True)
            return g

    def delete_group(self, gid: str, move_docs_to: str | None = None) -> tuple[list[dict], list[str]]:
        """删除分组（含子孙）。move_docs_to 为空时其中的文档一并删除。

        返回 (被删除的文档记录, 因此不再被任何文档引用的片段哈希)，由调用方清理向量与文件。
        """
        with self.lock:
            if gid == DEFAULT_GROUP:
                raise ValueError("根目录不能删除")
            if gid not in self.data["groups"]:
                raise ValueError("分组不存在")
            if move_docs_to and move_docs_to not in self.data["groups"]:
                raise ValueError("目标分组不存在")
            ids = self.subtree(gid)
            removed: list[dict] = []
            orphans: list[str] = []
            for doc_id, d in list(self.data["docs"].items()):
                if d.get("group") not in ids:
                    continue
                if move_docs_to:
                    d["group"] = move_docs_to
                else:
                    removed.append(d)
                    orphans.extend(self.remove_doc(doc_id))
            for k in ids:
                self.data["groups"].pop(k, None)
            self._touch()
            self.save(force=True)
            return removed, orphans

    def list_groups(self) -> list[dict]:
        """扁平列表 + 每组直接包含的文档数 / 片段数。"""
        counts: dict[str, list[int]] = {}
        for d in self.data["docs"].values():
            c = counts.setdefault(d.get("group"), [0, 0])
            c[0] += 1
            c[1] += len(d.get("chunks", []))
        out = []
        for gid, g in self.data["groups"].items():
            c = counts.get(gid, [0, 0])
            out.append({**g, "path": self.group_path(gid), "docs": c[0], "chunks": c[1]})
        return out

    @staticmethod
    def _norm(s: str) -> str:
        for sep in _SEPS:
            s = s.replace(sep, "/")
        return "/".join(p.strip().lower() for p in s.split("/") if p.strip())

    def resolve_group(self, ref: str) -> str | None:
        """按 id / 完整路径 / 唯一名称解析分组（给 MCP 和 API 用）。"""
        with self.lock:
            groups = self.data["groups"]
            if ref in groups:
                return ref
            want = self._norm(ref)
            for gid in groups:
                if self._norm(self.group_path(gid)) == want:
                    return gid
            hits = [gid for gid, g in groups.items() if g["name"].strip().lower() == want]
            return hits[0] if len(hits) == 1 else None

    # ------------------------------------------------------------------ 文档
    def doc(self, doc_id: str) -> dict | None:
        return self.data["docs"].get(doc_id)

    def docs_in(self, groups: set[str] | None = None) -> list[dict]:
        with self.lock:
            if not groups:
                return list(self.data["docs"].values())
            return [d for d in self.data["docs"].values() if d.get("group") in groups]

    def lookup_document(self, path: str, from_id: str | None = None) -> dict | None:
        """把 Markdown 里的相对链接解析成知识库里的文档；找不到返回 None。

        链接相对源文档所在目录（文档名保留了目录结构），可能带 ./ ../、省略扩展名、指向目录、
        带 ?查询串 或 %XX 转义；以 / 开头的按站点根处理（不拼源文档的目录）。
        匹配优先级：完全同名（同分组优先）> 路径后缀相同 > 文件名相同（同分组、同目录优先）。
        """
        with self.lock:
            docs = list(self.data["docs"].values())
            src = self.data["docs"].get(from_id) if from_id else None
        src_name = str((src or {}).get("name", "")).replace("\\", "/")
        raw = unquote((path or "").strip()).replace("\\", "/").split("?", 1)[0].split("#", 1)[0].strip()
        from_root = raw.startswith("/")
        raw = raw.lstrip("/")
        if not raw:
            return None
        base = posixpath.dirname(src_name)
        rel = posixpath.normpath(raw) if from_root or not base else posixpath.normpath(posixpath.join(base, raw))
        escaped = rel.startswith("../")  # 链接跑出了扫描根：只能按文件名兜底
        stem = posixpath.basename(raw) if escaped else rel
        names = [stem]
        if not escaped and not posixpath.splitext(stem)[1]:  # 省略扩展名 / 指向目录
            names += [stem + ext for ext in (".md", ".markdown")] + [f"{stem}/README.md", f"{stem}/index.md"]
        lower = [n.lower() for n in names if n]
        if not lower:
            return None
        same_group = (src or {}).get("group")
        same_dir = posixpath.dirname(src_name.lower()) if escaped else posixpath.dirname(lower[0])
        base_name = posixpath.basename(lower[0]) if not escaped else stem.lower()

        def rank(d: dict) -> int:
            n = str(d.get("name", "")).replace("\\", "/").lower()
            g = d.get("group")
            for want in lower:
                if n == want:
                    return 0 if g == same_group else 1
            if not escaped:
                for want in lower:
                    if n.endswith("/" + want):
                        return 2
            if posixpath.basename(n) == base_name:
                if g != same_group:
                    return 5
                return 3 if posixpath.dirname(n) == same_dir else 4
            return 9

        best, best_rank = None, 9
        for d in docs:
            r = rank(d)
            if r < best_rank:
                best, best_rank = d, r
        return best

    def has_chunk(self, h: str) -> bool:
        return h in self._refs

    def docs_for_chunk(self, h: str) -> set[str]:
        return self._refs.get(h, set())

    @property
    def chunk_count(self) -> int:
        return len(self._refs)

    def _unref(self, doc_id: str, hashes: list[str]) -> list[str]:
        orphans = []
        for h in hashes:
            s = self._refs.get(h)
            if s:
                s.discard(doc_id)
                if not s:
                    del self._refs[h]
                    orphans.append(h)
        return orphans

    def add_doc(self, doc: dict, hashes: list[str]) -> None:
        with self.lock:
            self.data["docs"][doc["id"]] = doc
            for h in hashes:
                self._refs.setdefault(h, set()).add(doc["id"])
            self._touch()

    def remove_doc(self, doc_id: str) -> list[str]:
        """从注册表移除文档，返回因此不再被引用的片段哈希。"""
        with self.lock:
            d = self.data["docs"].pop(doc_id, None)
            if not d:
                return []
            orphans = self._unref(doc_id, d.get("chunks", []))
            self._touch()
            return orphans

    def remove_docs(self, doc_ids: list[str]) -> list[str]:
        orphans: list[str] = []
        for doc_id in doc_ids:
            orphans.extend(self.remove_doc(doc_id))
        return orphans

    def set_rate(self, encoder: str, chunks_per_sec: float) -> None:
        with self.lock:
            self.data.setdefault("rates", {})[encoder] = {"cps": round(chunks_per_sec, 3), "at": now()}
            self._touch()

    def rate(self, encoder: str) -> float | None:
        r = self.data.get("rates", {}).get(encoder)
        return r["cps"] if r else None

    # ------------------------------------------------------------------ 导入规则（按分组）
    def ignore_rules(self, gid: str | None = None) -> list[str]:
        """分组自身配置的规则；未配置返回空列表（调用方用 effective_ignore_rules 取继承后的）。"""
        g = self.group(gid or DEFAULT_GROUP)
        rules = (g or {}).get("ignore_rules")
        return list(rules) if isinstance(rules, list) else []

    def set_ignore_rules(self, rules: list[str], gid: str | None = None) -> None:
        """设置分组自身的规则（空列表 = 清除，恢复继承父分组）。保存即落盘。"""
        with self.lock:
            g = self.data["groups"].get(gid or DEFAULT_GROUP)
            if not g:
                raise ValueError("分组不存在")
            if rules:
                g["ignore_rules"] = list(rules)
            else:
                g.pop("ignore_rules", None)
            self._touch()
            self.save(force=True)

    def set_scan_settings(self, gid: str, ignore_rules: list[str] | None = None, scan_max_mb: float | None = None) -> None:
        """一次性写入分组的扫描设置。参数为 None 表示该项不改；ignore_rules 传空列表 = 清除并恢复继承。"""
        with self.lock:
            g = self.data["groups"].get(gid)
            if not g:
                raise ValueError("分组不存在")
            if ignore_rules is not None:
                if ignore_rules:
                    g["ignore_rules"] = list(ignore_rules)
                else:
                    g.pop("ignore_rules", None)
            if scan_max_mb is not None:
                if scan_max_mb > 0:
                    g["scan_max_mb"] = float(scan_max_mb)
                else:
                    g.pop("scan_max_mb", None)
            self._touch()
            self.save(force=True)

    def effective_ignore_rules(self, gid: str | None = None) -> list[str]:
        """分组实际生效的规则：沿分组树向上找第一个自己配置了规则的分组；都没有则用默认规则。

        环境变量 SCAN_IGNORE 非空时由 KnowledgeBase 层接管（部署级覆盖），这里不处理。
        """
        with self.lock:
            seen: set[str] = set()
            cur: str | None = gid or DEFAULT_GROUP
            while cur and cur in self.data["groups"] and cur not in seen:
                seen.add(cur)
                rules = self.data["groups"][cur].get("ignore_rules")
                if isinstance(rules, list) and rules:  # 空列表视为“未配置”，继续向上
                    return list(rules)
                cur = self.data["groups"][cur].get("parent")  # 根目录的 parent 是 None → 循环结束
            return list(DEFAULT_IGNORE_RULES.splitlines())
