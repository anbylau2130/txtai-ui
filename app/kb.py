"""知识库服务：分组、文档入库（上传 / 笔记 / 目录增量扫描）、删除、预览、检索、统计。

所有「注册表 + 向量索引」的成对修改都在 self._write 锁内完成；耗时的人工智能编码按小批次进行，
每批之间释放锁，因此入库期间检索和删除最多等待一个批次的时间。
"""

from __future__ import annotations

import fnmatch
import hashlib
import logging
import os
import re
import shutil
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import ui_version
from .chunking import ALL_EXTS, BINARY_DOC_EXTS, MARKDOWN_EXTS, chunk_text, decode_bytes, detect_kind, extract_text, normalize
from .config import Config
from .engine import Engine
from .gitignore import IgnoreRules
from .jobs import Cancelled, Job, JobManager
from .store import DEFAULT_GROUP, _UNSET, Store
from .util import dir_size, now, safe_filename, uid

log = logging.getLogger("kb")
MB = 1024 * 1024
AVG_CHUNK_TOKENS = 300


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def est_chunks_from_bytes(size: int) -> int:
    """粗估片段数：UTF-8 下中文 3 字节≈1 token，ASCII 3 字符≈1 token，故 tokens ≈ bytes/3。"""
    return max(1, round(size / 3 / AVG_CHUNK_TOKENS))


class KnowledgeBase:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.store = Store(cfg.data_dir / "kb.json")
        self.engine = Engine(cfg, self.store)
        self.jobs = JobManager()
        self._write = threading.RLock()
        self._last_engine_save = 0.0
        self._render_cache: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._ignore_cache: dict[tuple, IgnoreRules] = {}  # (来源, 分组id, 规则签名) -> 编译结果
        self._preview_limit: int | None = None  # scan_preview 临时覆盖的大小上限

    # ---- 导入规则（gitignore 风格，按分组继承）----
    def ignore(self, group_id: str | None = None) -> IgnoreRules:
        """分组实际生效的规则。SCAN_IGNORE 环境变量非空时全局覆盖（部署级），
        否则取该分组自己的规则，没配置则沿分组树继承，都没有则用默认规则。"""
        gid = group_id or DEFAULT_GROUP
        env = self.cfg.ignore_rules_env
        if env.strip():
            rules, key = env, ("env",)
        else:
            rules, key = self.store.effective_ignore_rules(gid), ("ui", gid)
        sig = (key, tuple(rules) if isinstance(rules, list) else rules)
        cached = self._ignore_cache.get(sig)
        if cached is None:
            if len(self._ignore_cache) > 256:
                self._ignore_cache.clear()
            cached = self._ignore_cache[sig] = IgnoreRules(rules)
        return cached

    def scan_limit(self, group_id: str | None = None) -> int:
        """分组生效的单文件大小上限（字节）：沿分组树继承 scan_max_mb，都没有则用全局配置。"""
        seen: set[str] = set()
        cur = group_id or DEFAULT_GROUP
        while cur:
            g = self.store.group(cur)
            if not g or cur in seen:
                break
            seen.add(cur)
            v = g.get("scan_max_mb")
            if isinstance(v, (int, float)) and v > 0:
                return int(v * MB)
            cur = g.get("parent")
        return int(self.cfg.scan_max_mb * MB)

    # ================================================================== 启动
    def start(self) -> None:
        self._archive_legacy()
        self.engine.start()
        if self.engine.need_rebuild:
            log.warning("检测到缺失向量，自动提交重建任务")
            self.submit_rebuild()
        else:
            self.engine.save()

    def _archive_legacy(self) -> None:
        """旧版（Gradio 版）数据与新版格式不兼容：整体移入 legacy-<时间>/ 保留，不删除。"""
        d = self.cfg.data_dir
        if not ((d / "documents.json").exists() or (d / "groups.json").exists()):
            return
        dest = d / f"legacy-{time.strftime('%Y%m%d-%H%M%S')}"
        dest.mkdir(parents=True, exist_ok=True)
        for name in ("documents.json", "groups.json", "index", "uploads"):
            src = d / name
            if src.exists():
                shutil.move(str(src), str(dest / name))
        log.warning("检测到旧版数据，已整体移入 %s（确认无误后可手动删除）", dest)

    # ================================================================== 分组
    def group_counts(self) -> dict[str, dict[str, int]]:
        """每个分组（含子孙）的文档数 / 片段数。"""
        counts: dict[str, dict[str, int]] = {gid: {"docs": 0, "chunks": 0} for gid in self.store.data["groups"]}
        for d in self.store.data["docs"].values():
            for gid in self.store.subtree_up(d.get("group")):
                if gid in counts:
                    counts[gid]["docs"] += 1
                    counts[gid]["chunks"] += len(d.get("chunks", []))
        return counts

    def groups(self) -> list[dict]:
        counts = self.group_counts()
        return [{**g, **counts.get(g["id"], {"docs": 0, "chunks": 0})} for g in self.store.list_groups()]

    def create_group(self, name: str, parent_id: str | None = None, source: dict | None = None) -> dict:
        return self.store.create_group(name, parent_id, source)

    def update_group(self, gid: str, name: str | None = None, parent: Any = _UNSET) -> dict:
        return self.store.update_group(gid, name, parent)

    def delete_group(self, gid: str, move_docs_to: str | None = None) -> dict:
        with self._write:
            docs, orphans = self.store.delete_group(gid, move_docs_to)
            self.engine.remove(orphans)
            self.engine.save()
        for d in docs:
            self._delete_files(d)
        return {"deleted_docs": len(docs), "removed_chunks": len(orphans)}

    # ================================================================== 文档
    def documents(
        self, group_id: str | None = None, q: str | None = None, kind: str | None = None,
        sort: str = "time", desc: bool = True, page: int = 1, page_size: int = 50,
    ) -> dict:
        groups = self.store.subtree(group_id) if group_id else None
        items = self.store.docs_in(groups)
        q = (q or "").strip().lower()
        if q:
            items = [d for d in items if q in d.get("name", "").lower() or q in (d.get("heading") or "").lower()]
        if kind:
            items = [d for d in items if d.get("kind") == kind]
        key = {
            "name": lambda d: d.get("name", "").lower(),
            "time": lambda d: d.get("time", ""),
            "size": lambda d: d.get("size", 0),
            "chunks": lambda d: len(d.get("chunks", [])),
        }.get(sort, lambda d: d.get("time", ""))
        items.sort(key=key, reverse=desc if sort != "name" else False)
        total = len(items)
        start = (max(1, page) - 1) * page_size
        group_names = {gid: self.store.group_path(gid) for gid in self.store.data["groups"]}
        rows = []
        for d in items[start : start + page_size]:
            rows.append({
                "id": d["id"], "name": d["name"], "kind": d.get("kind"), "group_id": d.get("group"),
                "group_path": group_names.get(d.get("group"), ""), "size": d.get("size", 0), "lines": d.get("lines"),
                "chunks": len(d.get("chunks", [])), "time": d.get("time"), "lang": d.get("lang"),
            })
        return {"total": total, "page": page, "page_size": page_size, "items": rows}

    def document(self, doc_id: str) -> dict:
        d = self.store.doc(doc_id)
        if not d:
            raise KeyError("文档不存在")
        ranges, kinds, headings = d.get("ranges", []), d.get("kinds", []), d.get("headings", [])
        return {
            **d, "group_path": self.store.group_path(d.get("group")),
            "chunk_list": [
                {"id": h, "lines": ranges[i] if i < len(ranges) else None,
                 "kind": kinds[i] if i < len(kinds) else None, "heading": headings[i] if i < len(headings) else None}
                for i, h in enumerate(d.get("chunks", []))
            ],
        }

    def delete_documents(self, ids: list[str]) -> dict:
        ids = [i for i in ids if i]
        with self._write:
            docs = [d for d in (self.store.doc(i) for i in ids) if d]
            orphans = self.store.remove_docs([d["id"] for d in docs])
            self.engine.remove(orphans)
            self.engine.save()
        for d in docs:
            self._delete_files(d)
        return {"deleted": len(docs), "removed_chunks": len(orphans)}

    def _delete_files(self, d: dict) -> None:
        for key in ("file", "text_file"):
            p = d.get(key)
            if p:
                try:
                    Path(p).unlink(missing_ok=True)
                except OSError:
                    pass

    # ---- 源文件读取 ----
    def _source_path(self, d: dict) -> Path | None:
        for key in ("text_file", "file", "path"):
            p = d.get(key)
            if p and Path(p).exists():
                return Path(p)
        return None

    def doc_text(self, d: dict) -> str | None:
        """文档的纯文本（与切块时使用的是同一份文本，保证行号一致）。源文件不存在返回 None。"""
        p = self._source_path(d)
        if not p:
            return None
        ext = Path(d.get("file") or d.get("path") or d.get("name")).suffix.lower()
        if d.get("text_file") or ext not in BINARY_DOC_EXTS:
            return decode_bytes(p.read_bytes())
        return extract_text(p)

    def read_document(self, doc_id: str, start: int = 1, end: int | None = None) -> dict:
        d = self.store.doc(doc_id)
        if not d:
            raise KeyError("文档不存在")
        text = self.doc_text(d)
        if text is None:
            raise FileNotFoundError("源文件不存在（可能已被移动或删除）")
        lines = normalize(text).split("\n")
        total = len(lines)
        start = max(1, start)
        end = min(total, end or start + 1499)
        return {
            "id": d["id"], "name": d["name"], "kind": d.get("kind"), "group_id": d.get("group"),
            "group_path": self.store.group_path(d.get("group")), "ext": Path(d["name"]).suffix.lower(),
            "total_lines": total, "start": start, "end": end, "content": "\n".join(lines[start - 1 : end]),
            "raw_available": bool(d.get("file")) and Path(d["name"]).suffix.lower() in (".pdf",),
            "time": d.get("time"),
        }

    def raw_path(self, doc_id: str) -> Path | None:
        d = self.store.doc(doc_id)
        if d and d.get("file") and Path(d["file"]).exists():
            return Path(d["file"])
        return None

    def render_document(self, doc_id: str) -> dict:
        """Markdown 文档渲染成安全 HTML（带目录）。按内容哈希缓存，文档更新后自动重渲染。"""
        d = self.store.doc(doc_id)
        if not d:
            raise KeyError("文档不存在")
        if Path(d["name"]).suffix.lower() not in MARKDOWN_EXTS:
            raise ValueError("该文档不是 Markdown 文件")
        text = self.doc_text(d)
        if text is None:
            raise FileNotFoundError("源文件不存在")
        key = (doc_id, d.get("sha"))
        hit = self._render_cache.get(key)
        if hit:
            self._render_cache.move_to_end(key)
            return hit
        from .markdown_render import render

        res = render(text)
        res.update(id=doc_id, name=d["name"], chars=len(text))
        self._render_cache[key] = res
        while len(self._render_cache) > 12:
            self._render_cache.popitem(last=False)
        return res

    # ================================================================== 入库
    def _index_document(self, job: Job, doc: dict, text: str, kind: str, replace_id: str | None) -> dict:
        """切块 → 只对索引里还没有的片段编码 → 替换注册表中的文档记录。"""
        cfg = self.cfg
        chunks = chunk_text(text, kind, cfg.chunk_tmin, cfg.chunk_tmax)
        hashes = [c.key for c in chunks]
        items = [(c.key, c.text) for c in chunks if not self.store.has_chunk(c.key)]
        seen: set[str] = set()
        items = [(h, t) for h, t in items if not (h in seen or seen.add(h))]
        for i in range(0, len(items), cfg.encode_batch):
            job.check()
            part = items[i : i + cfg.encode_batch]
            with self._write:
                self.engine.add(part)
            job.progress(chunks=len(part))
            self._maybe_save_engine()
        doc.update(
            chunks=hashes, ranges=[[c.start, c.end] for c in chunks], kinds=[c.kind for c in chunks],
            lines=len(normalize(text).split("\n")), time=now(),
        )
        if any(c.heading for c in chunks):
            doc["headings"] = [c.heading for c in chunks]
        with self._write:
            orphans = self.store.remove_doc(replace_id) if replace_id else []
            self.store.add_doc(doc, hashes)
            orphans = [h for h in orphans if not self.store.has_chunk(h)]
            self.engine.remove(orphans)
            self.store.save()
        reused = len(hashes) - len(items)
        job.progress(reused=reused)
        return {"chunks": len(hashes), "new": len(items), "reused": reused}

    def _maybe_save_engine(self, interval: float = 120.0) -> None:
        if time.time() - self._last_engine_save > interval:
            with self._write:
                self.engine.save()
            self._last_engine_save = time.time()

    def _record_rate(self, job: Job) -> None:
        if job.chunks_done >= 8 and job.elapsed > 0:
            self.store.set_rate(self.engine.encoder_id, job.chunks_done / job.elapsed)

    # ---- 上传 ----
    def submit_upload(self, files: list[tuple[str, bytes]], group_id: str | None,
                      paths: list[str | None] | None = None) -> Job:
        """提交上传任务。paths 与 files 一一对应，是文件在所选文件夹内的相对路径
        （如 "Services/PayService.cs"），用来保留目录结构并按分组规则匹配；没有则用文件名。"""
        group = self.store.group(group_id) or self.store.group(DEFAULT_GROUP)
        ign = self.ignore(group["id"])
        limit = self.scan_limit(group_id) if group_id else self.cfg.max_upload_mb * MB
        saved: list[tuple[str, Path, int]] = []  # (相对路径, 落盘位置, 大小)
        skipped: list[str] = []
        seen: set[str] = set()
        for i, (name, data) in enumerate(files):
            raw = (paths[i] if paths and i < len(paths) else None) or name
            rel = self._upload_rel(raw)
            ext = Path(rel).suffix.lower()
            if ext not in ALL_EXTS:
                raise ValueError(f"不支持的文件类型: {ext or name}")
            if rel in seen:
                continue
            seen.add(rel)
            if any(fnmatch.fnmatch(Path(rel).name, g) for g in self.cfg.skip_globs):
                skipped.append(rel)
                continue
            if ign.ignored(rel):  # 按目标分组的规则（含目录规则）匹配，与目录扫描一致
                skipped.append(rel)
                continue
            if len(data) > limit:
                raise ValueError(f"{rel} 超过大小上限 {limit / MB:g}MB")
            if not data:
                skipped.append(rel)
                continue
            doc_id = uid(12)
            path = self.cfg.uploads_dir / f"{doc_id}_{safe_filename(Path(rel).name)}"
            path.write_bytes(data)
            saved.append((rel, path, len(data)))
        if not saved:
            detail = f"，{len(skipped)} 个被导入规则 / 跳过规则过滤" if skipped else ""
            raise ValueError(f"没有可入库的文件{detail}" + ("。可在该分组的「导入规则」中调整" if skipped else ""))
        est = sum(est_chunks_from_bytes(s) for _, _, s in saved)
        gid = group["id"]
        n_skip = len(skipped)
        return self.jobs.submit("upload", f"入库 {len(saved)} 个文件", lambda j: self._ingest_uploads(j, gid, saved, est, n_skip))

    @staticmethod
    def _upload_rel(raw: str) -> str:
        """把浏览器传来的路径整理成干净的 POSIX 相对路径：去盘符、去 ..、统一分隔符。"""
        s = (raw or "").replace("\\", "/")
        s = re.sub(r"^[A-Za-z]:/", "", s)
        parts = [p for p in s.split("/") if p and p not in (".", "..")]
        return "/".join(parts) or "unnamed"

    def _ingest_uploads(self, job: Job, group_id: str, saved: list[tuple[str, Path, int]], est: int, skipped: int = 0) -> dict:
        job.total, job.chunks_total = len(saved), est
        if skipped:
            job.info(f"ℹ️ {skipped} 个文件被分组导入规则 / 跳过规则过滤，未入库")
        existing = {d["name"]: d for d in self.store.docs_in({group_id}) if d.get("kind") == "upload"}
        ok, failed, new, reused = 0, 0, 0, 0
        for name, path, size in saved:
            job.check()
            job.message = name
            ext = path.suffix.lower()
            old = existing.get(name)
            doc_id = old["id"] if old else path.name[:12]
            try:
                text = extract_text(path)
                if not text.strip():
                    raise ValueError("未提取到文本")
                text_file = None
                if ext in BINARY_DOC_EXTS:
                    text_file = self.cfg.texts_dir / f"{doc_id}.txt"
                    text_file.write_text(text, "utf-8")
                doc = {
                    "id": doc_id, "group": group_id, "name": name, "kind": "upload", "file": str(path),
                    "text_file": str(text_file) if text_file else None, "sha": file_sha(path), "size": size,
                    "created": old.get("created", now()) if old else now(), "lang": ext,
                }
                r = self._index_document(job, doc, text, detect_kind(name), replace_id=old["id"] if old else None)
                ok, new, reused = ok + 1, new + r["new"], reused + r["reused"]
                job.info(f"✅ {name}: {r['chunks']} 段（新增 {r['new']}，复用 {r['reused']}）")
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                failed += 1
                path.unlink(missing_ok=True)
                job.info(f"❌ {name}: {e}")
            job.progress(files=1)
        self.engine.save()
        self._last_engine_save = time.time()
        self._record_rate(job)
        return {"files": ok, "failed": failed, "chunks_new": new, "chunks_reused": reused}

    # ---- 笔记 ----
    def submit_note(self, name: str, text: str, group_id: str | None) -> Job:
        group = self.store.group(group_id) or self.store.group(DEFAULT_GROUP)
        name = (name or "").strip() or f"笔记 {now()}"
        text = text.strip()
        if not text:
            raise ValueError("内容不能为空")
        doc_id = uid(12)
        text_file = self.cfg.texts_dir / f"{doc_id}.txt"
        text_file.parent.mkdir(parents=True, exist_ok=True)
        text_file.write_text(text, "utf-8")
        doc = {"id": doc_id, "group": group["id"], "name": name[:120], "kind": "note", "text_file": str(text_file),
               "sha": hashlib.sha256(text.encode("utf-8")).hexdigest(), "size": len(text.encode("utf-8")),
               "created": now(), "lang": ".md"}
        est = est_chunks_from_bytes(doc["size"])

        def run(job: Job) -> dict:
            job.total, job.chunks_total = 1, est
            r = self._index_document(job, doc, text, "markdown", None)
            self.engine.save()
            return r

        return self.jobs.submit("note", f"入库笔记「{doc['name']}」", run)

    # ---- 目录扫描 ----
    def _resolve_project_dir(self, rel: str) -> Path:
        rel = (rel or "").strip().replace("\\", "/").strip("/")
        root = self.cfg.project_root.resolve()
        target = (root / rel).resolve()
        if not target.is_relative_to(root):
            raise ValueError("路径越界：只能选择项目根目录内的目录")
        if not target.is_dir():
            raise ValueError(f"目录不存在: /{rel}" if rel else "项目根目录不存在（请检查 projects 挂载）")
        return target

    def list_dirs(self, rel: str = "") -> list[dict]:
        target = self._resolve_project_dir(rel)
        out = []
        for d in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if d.is_dir() and not d.name.startswith(".") and d.name not in self.cfg.skip_dirs:
                out.append({"path": (f"{rel.strip('/')}/{d.name}" if rel.strip("/") else d.name), "name": d.name})
        return out

    def _collect(self, target: Path, group_id: str | None = None, rules_key: tuple | None = None) -> tuple[list[tuple[Path, int]], list[str], int]:
        """遍历目录，返回 (待入库文件, 因过大跳过的, 因规则跳过的数量)。规则与大小上限取自 group_id 对应的分组。"""
        files: list[tuple[Path, int]] = []
        large: list[str] = []
        skipped = 0
        limit = self._preview_limit if self._preview_limit is not None else self.scan_limit(group_id)
        ign = self._ignore_cache[rules_key] if rules_key else self.ignore(group_id)
        for root, dirs, names in os.walk(target):
            # 目录级规则：命中即剪枝（其下内容一律不扫，git 语义）
            dirs[:] = sorted(d for d in dirs if d not in self.cfg.skip_dirs and not d.startswith("."))
            kept = []
            for d in dirs:
                rel = str((Path(root) / d).relative_to(target)).replace("\\", "/")
                if ign.ignored_dir(rel):
                    skipped += 1
                    continue
                kept.append(d)
            dirs[:] = kept
            for n in sorted(names):
                if Path(n).suffix.lower() not in self.cfg.exts or n.startswith("."):
                    continue
                if any(fnmatch.fnmatch(n, g) for g in self.cfg.skip_globs):
                    skipped += 1
                    continue
                p = Path(root) / n
                rel = str(p.relative_to(target)).replace("\\", "/")
                if ign.ignored(rel):
                    skipped += 1
                    continue
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                if size > limit:
                    large.append(str(p.relative_to(target)).replace("\\", "/"))
                    continue
                files.append((p, size))
        return files, large, skipped

    def scan_preview(self, rel: str, group_id: str | None = None, ignore_rules: list[str] | None = None,
                     scan_max_mb: float | None = None) -> dict:
        """扫描预览，按分组的规则与大小上限（新建分组时传父分组即可预览继承效果）。

        ignore_rules / scan_max_mb 给出时临时覆盖（预览尚未保存的设置），不影响任何分组。
        """
        target = self._resolve_project_dir(rel)
        gid = group_id or DEFAULT_GROUP
        rules_key = None
        if ignore_rules is not None:
            rules_key = ("preview", gid)
            self._ignore_cache[rules_key] = IgnoreRules(ignore_rules)
        if scan_max_mb is not None:
            if not (0 < scan_max_mb <= 1024):
                raise ValueError("单文件大小上限需在 0–1024MB 之间")
            self._preview_limit = scan_max_mb * MB
        try:
            files, large, skipped = self._collect(target, gid, rules_key)
        finally:
            self._ignore_cache.pop(("preview", gid), None)
            self._preview_limit = None
        size = sum(s for _, s in files)
        est = sum(est_chunks_from_bytes(s) for _, s in files)
        rate = self.store.rate(self.engine.encoder_id)
        return {
            "path": rel.strip("/"), "name": target.name or str(target), "files": len(files), "bytes": size,
            "skipped_large": large[:50], "skipped_large_count": len(large), "skipped_rules": skipped,
            "est_chunks": est, "est_seconds": round(est / rate) if rate else None,
            "limit_mb": scan_max_mb if scan_max_mb is not None else self.scan_limit(gid) / MB,
        }

    def submit_scan(self, rel: str | None = None, group_id: str | None = None, name: str | None = None,
                    parent_id: str | None = None, force: bool = False, ignore_rules: list[str] | None = None,
                    scan_max_mb: float | None = None) -> Job:
        """提交扫描任务。ignore_rules / scan_max_mb 给出时写入目标分组（新建或重扫时都可设置）。"""
        if ignore_rules is not None:
            if len(ignore_rules) > 500 or any(len(r) > 500 for r in ignore_rules):
                raise ValueError("规则不能超过 500 行，单条不能超过 500 字符")
            IgnoreRules(ignore_rules)  # 非法规则在这里拒绝，而不是等任务跑起来才报错
        if scan_max_mb is not None and not (0 < scan_max_mb <= 1024):
            raise ValueError("单文件大小上限需在 0–1024MB 之间")
        if group_id:  # 重新扫描已有分组
            g = self.store.group(group_id)
            if not g:
                raise ValueError("分组不存在")
            src = (g.get("source") or {}).get("dir")
            if not src:
                raise ValueError("该分组不是目录扫描创建的，请用「扫描目录」并选择目标父分组")
            rel = src
        else:
            target = self._resolve_project_dir(rel or "")
            rel = (rel or "").strip().strip("/")
            g = self.store.create_group((name or "").strip() or target.name or "项目", parent_id)
            group_id = g["id"]
        self.store.set_scan_settings(group_id, ignore_rules, scan_max_mb)
        gid, r = group_id, rel
        return self.jobs.submit("scan", f"{'全量重建' if force else '扫描'} {r}", lambda j: self._scan(j, gid, r, force))

    def _scan(self, job: Job, group_id: str, rel: str, force: bool) -> dict:
        target = self._resolve_project_dir(rel)
        files, large, skipped = self._collect(target, group_id)
        existing = {d["path"]: d for d in self.store.docs_in({group_id}) if d.get("kind") == "dir"}
        changed: list[tuple[Path, int, str, int]] = []
        unchanged = 0
        for p, size in files:  # 第一遍：找出变化的文件（大小+修改时间相同直接跳过，否则比对内容哈希）
            job.check()
            old = existing.get(str(p))
            mtime = p.stat().st_mtime_ns
            if old and not force and old.get("size") == size and old.get("mtime") == mtime:
                unchanged += 1
                continue
            sha = file_sha(p)
            if old and not force and old.get("sha") == sha:
                old["mtime"] = mtime
                unchanged += 1
                continue
            changed.append((p, size, sha, mtime))
        est = [est_chunks_from_bytes(s) for _, s, _, _ in changed]
        suffix = [0] * (len(changed) + 1)
        for i in range(len(changed) - 1, -1, -1):
            suffix[i] = suffix[i + 1] + est[i]
        job.total, job.done, job.chunks_total = len(files), unchanged, suffix[0]
        ign = self.ignore(group_id)
        job.info(f"📂 {rel}: 共 {len(files)} 个文件｜未变化 {unchanged}｜需处理 {len(changed)}｜规则跳过 {skipped}｜过大跳过 {len(large)}")
        if large:
            job.info(f"⚠️ 超过分组大小上限 {self.scan_limit(group_id) / MB:g}MB 未入库: {', '.join(large[:5])}{' …' if len(large) > 5 else ''}")
        ok = failed = new = reused = 0
        for i, (p, size, sha, mtime) in enumerate(changed):
            job.check()
            job.chunks_total = job.chunks_done + suffix[i]
            relname = str(p.relative_to(target)).replace("\\", "/")
            job.message = relname
            old = existing.get(str(p))
            try:
                text = extract_text(p)
                if not text.strip():
                    job.info(f"⚠️ {relname}: 没有文本，跳过")
                    continue
                doc = {
                    "id": old["id"] if old else uid(12), "group": group_id, "name": relname, "kind": "dir", "path": str(p),
                    "sha": sha, "size": size, "mtime": mtime, "created": old.get("created", now()) if old else now(),
                    "lang": p.suffix.lower(),
                }
                r = self._index_document(job, doc, text, detect_kind(p.name), replace_id=old["id"] if old else None)
                ok, new, reused = ok + 1, new + r["new"], reused + r["reused"]
                job.info(f"✅ {relname}: {r['chunks']} 段（新增 {r['new']}，复用 {r['reused']}）")
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                failed += 1
                job.info(f"❌ {relname}: {e}")
            job.progress(files=1)
        seen = {str(p) for p, _ in files}
        # 这次没有入库的历史文档分三类移除，日志分别报告（规则可能是在入库之后才加的）
        gone_docs: list[dict] = []  # 文件已不存在
        by_rule: list[dict] = []  # 命中导入规则
        filtered: list[dict] = []  # 其他扫描条件：扩展名、大小上限、跳过规则
        for d in existing.values():
            if d["path"] in seen:
                continue
            p = Path(d["path"])
            if not p.exists():
                gone_docs.append(d)
                continue
            try:
                rel_doc = str(p.relative_to(target)).replace("\\", "/")
            except ValueError:
                rel_doc = ""
            (by_rule if rel_doc and ign.ignored(rel_doc) else filtered).append(d)
        rule_removed = gone_docs + by_rule + filtered
        removed_ids = {d["id"] for d in rule_removed}
        with self._write:
            orphans = self.store.remove_docs(list(removed_ids))
            self.engine.remove(orphans)
            g = self.store.data["groups"].get(group_id)
            if g:
                g["source"] = {"kind": "dir", "dir": rel}
                g["scanned"] = now()
            self.store.save(force=True)
            self.engine.save()
        self._last_engine_save = time.time()
        if gone_docs:
            job.info(f"🗑 已移除 {len(gone_docs)} 个不存在的文件")
        if by_rule:
            job.info(f"🗑 已按导入规则移除 {len(by_rule)} 个文档")
        if filtered:
            job.info(f"🗑 已移除 {len(filtered)} 个不再符合扫描条件的文件（扩展名 / 大小上限 / 跳过规则）")
        self._record_rate(job)
        return {"files": len(files), "indexed": ok, "unchanged": unchanged, "removed": len(rule_removed), "failed": failed,
                "chunks_new": new, "chunks_reused": reused, "skipped_large": large[:50]}

    # ================================================================== 重建
    def submit_rebuild(self, force: bool = False) -> Job:
        return self.jobs.submit("rebuild", "重建向量索引", lambda j: self._rebuild(j, force))

    def _rebuild(self, job: Job, force: bool) -> dict:
        with self._write:
            if force:
                self.engine.clear()
            missing = self.engine.rebuild_missing()
        todo = [d for d in self.store.docs_in() if any(h in missing for h in d.get("chunks", []))]
        job.total, job.chunks_total = len(todo), len(missing)
        job.info(f"需要重新编码 {len(missing)} 个片段，涉及 {len(todo)} 个文档")
        done = 0
        for d in todo:
            job.check()
            job.message = d["name"]
            text = self.doc_text(d)
            if text is None:
                job.info(f"⚠️ 源文件不存在，跳过: {d['name']}")
                continue
            by_key = {c.key: c.text for c in chunk_text(text, detect_kind(d["name"]), self.cfg.chunk_tmin, self.cfg.chunk_tmax)}
            items = [(h, by_key[h]) for h in d["chunks"] if h in missing and h in by_key]
            for i in range(0, len(items), self.cfg.encode_batch):
                job.check()
                part = items[i : i + self.cfg.encode_batch]
                with self._write:
                    self.engine.add(part)
                job.progress(chunks=len(part))
                self._maybe_save_engine()
            done += 1
            job.progress(files=1)
        self.engine.save()
        self.engine.need_rebuild = False
        self._last_engine_save = time.time()
        self._record_rate(job)
        return {"docs": done, "chunks": job.chunks_done}

    # ================================================================== 检索 / 统计
    def search(self, query: str, limit: int = 10, group_id: str | None = None) -> dict:
        groups = None
        if group_id:
            if not self.store.group(group_id):
                raise ValueError("分组不存在")
            groups = self.store.subtree(group_id)
        t0 = time.time()
        results = self.engine.search(query, max(1, min(limit, 50)), groups)
        return {"query": query, "results": results, "took_ms": round((time.time() - t0) * 1000), "total_chunks": self.store.chunk_count}

    def stats(self) -> dict[str, Any]:
        cfg = self.cfg
        rate = self.store.rate(self.engine.encoder_id)
        return {
            "version": cfg.version, "ui": ui_version(), "title": cfg.title, "backend": cfg.backend_label(), "encoder_id": self.engine.encoder_id,
            "cloud": {"base": cfg.embed_api_base, "model": cfg.embed_api_model} if cfg.cloud else None,
            "docs": len(self.store.data["docs"]), "groups": len(self.store.data["groups"]), "chunks": self.store.chunk_count,
            "index_chunks": self.engine.count(), "index_bytes": dir_size(cfg.index_dir),
            "rate": rate, "need_rebuild": self.engine.need_rebuild, "jobs_active": self.jobs.active_count,
            "project_root": str(cfg.project_root), "projects_available": cfg.project_root.is_dir(),
            "limits": {"scan_max_mb": cfg.scan_max_mb, "large_mb": cfg.large_mb, "max_upload_mb": cfg.max_upload_mb,
                       "exts": sorted(cfg.exts), "skip_globs": list(cfg.skip_globs), "chunk_tmin": cfg.chunk_tmin, "chunk_tmax": cfg.chunk_tmax},
            "auth": cfg.auth_enabled, "username": cfg.username if not cfg.auth_enabled else None,
            "started": round(self.engine.started_at, 1), "time": now(),
        }
