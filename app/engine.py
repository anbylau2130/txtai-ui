"""向量引擎：封装 txtai Embeddings。

三种嵌入后端，全部通过 txtai 的官方扩展点接入：
- PyTorch（默认）：Embeddings(path=模型)，pooling 方式由模型的 sentence-transformers 配置决定
- ONNX（KB_ONNX=1|fp32）：首次启动自动导出 + 量化，之后用 ONNX Runtime 推理
- 云端 OpenAI 兼容 API（EMBED_BACKEND=openai）：自定义 Vectors 子类，小批次 + 自动减半重试

片段 id 即内容哈希；同一片段在全库只有一份向量，由 Store 的引用计数决定何时删除。
"""

from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import socket
import threading
import time
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

import numpy as np
from txtai import Embeddings

from .config import Config
from .store import Store

try:
    import openai
    from txtai.vectors.dense.openai import OpenAI as _OpenAIVectors

    HAS_OPENAI = True
except ImportError:  # 未安装 openai 包时云端后端不可用，其余功能不受影响
    HAS_OPENAI = False
    _OpenAIVectors = object
    openai = None

log = logging.getLogger("kb.engine")


class CloudVectors(_OpenAIVectors):  # type: ignore[misc,valid-type]
    """OpenAI 兼容嵌入 API。按小批调用；批次过大/内容过长时自动减半，限流/服务端错误指数退避。"""

    def encode(self, data, category=None):  # type: ignore[override]
        batch = max(1, int(self.config.get("encodebatch", 16)))
        out = [np.array(self._embed(list(data[i : i + batch])), dtype=np.float32) for i in range(0, len(data), batch)]
        return np.vstack(out) if out else np.zeros((0, 1), dtype=np.float32)

    def _embed(self, items: list[str]) -> list[list[float]]:
        if len(items) > 1:
            try:
                return self._request(items)
            except openai.BadRequestError:  # 批次或长度超限 → 拆成两半各自重试
                mid = len(items) // 2
                return self._embed(items[:mid]) + self._embed(items[mid:])
        try:
            return self._request(items)
        except openai.BadRequestError as e:
            raise ValueError(f"嵌入 API 拒绝了该片段（{items[0][:40]!r}）: {e}") from e

    def _request(self, items: list[str]) -> list[list[float]]:
        kwargs = {k: v for k, v in self.config.get("vectors", {}).items() if k not in self.CLIENT + ("api_base",)}
        path = self.config.get("path")
        path = path[len("openai/") :] if path.lower().startswith("openai/") else path
        last: Exception | None = None
        for attempt in range(6):
            try:
                resp = self.model.embeddings.create(model=path, input=items, **kwargs)
                return [x.embedding for x in resp.data]
            except openai.BadRequestError:
                raise
            except (openai.APIStatusError, openai.APIConnectionError, openai.APITimeoutError) as e:
                last = e
                time.sleep(min(30, 1.5 * (2**attempt)))
        raise ValueError(f"嵌入 API 请求失败: {last}") from last


def validate_api_url(url: str, allow_private: bool) -> None:
    """校验嵌入 API 地址：仅 http/https；默认拒绝环回/私有/保留地址（可用 EMBED_API_ALLOW_PRIVATE=1 显式放行局域网服务）。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"EMBED_API_BASE 必须是 http(s)://host[:port] 形式，当前: {url!r}")
    if allow_private:
        return
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ValueError(f"EMBED_API_BASE 主机无法解析: {parsed.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError(
                f"EMBED_API_BASE 指向内网/本机地址 {ip}，默认已拒绝。若确实是局域网内的嵌入服务，请设置 EMBED_API_ALLOW_PRIVATE=1"
            )


def export_onnx(model_name: str, out_dir: Path, quantize: bool) -> Path:
    """把 HF 模型导出为「CLS pooling 已包含在图内」的 ONNX；quantize=True 时做 int8 动态量化。"""
    import torch
    from transformers import AutoModel, AutoTokenizer

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / ("model_quantized.onnx" if quantize else "model_fp32.onnx")
    if target.exists() and (out_dir / "tokenizer.json").exists():
        return target

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    tokenizer.save_pretrained(str(out_dir))
    model = AutoModel.from_pretrained(model_name)
    model.eval()

    class Cls(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, input_ids, attention_mask):
            return self.m(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state[:, 0]

    wrapped = Cls(model)
    enc = tokenizer(["示例文本"], return_tensors="pt")
    ids, mask = enc["input_ids"], enc["attention_mask"]
    fp32 = out_dir / "model.onnx"
    with torch.no_grad():
        torch.onnx.export(
            wrapped, (ids, mask), str(fp32),
            input_names=["input_ids", "attention_mask"], output_names=["sentence_embedding"],
            dynamic_axes={"input_ids": {0: "batch", 1: "seq"}, "attention_mask": {0: "batch", 1: "seq"}, "sentence_embedding": {0: "batch"}},
            opset_version=17, do_constant_folding=True, dynamo=False,
        )
    if quantize:
        from onnxruntime.quantization import QuantType, quantize_dynamic

        # 必须按通道量化：默认的逐张量 int8 既不准（余弦 0.96）也不快，按通道可达 0.993 且更快
        quantize_dynamic(str(fp32), str(target), weight_type=QuantType.QInt8, per_channel=True)
        fp32.unlink(missing_ok=True)
    else:
        fp32.replace(target)
    return target


class Engine:
    """所有向量操作都经 self.lock 串行化（txtai 写入不是线程安全的）。"""

    def __init__(self, cfg: Config, store: Store):
        self.cfg, self.store = cfg, store
        self.lock = threading.RLock()
        self.emb: Embeddings | None = None
        self.need_rebuild = False
        self.started_at = 0.0

    # ------------------------------------------------------------------ 启动
    @property
    def encoder_id(self) -> str:
        base = self.cfg.encoder_id()
        if self.cfg.cloud:
            return base
        return base + ("#onnx-int8" if self.cfg.onnx == "1" else "#onnx-fp32" if self.cfg.onnx.lower() == "fp32" else "")

    def _model_path(self) -> str:
        if self.cfg.cloud:
            return self.cfg.embed_api_model
        if self.cfg.onnx == "0":
            return self.cfg.model
        quantize = self.cfg.onnx == "1"
        out = self.cfg.onnx_dir / Path(self.cfg.model).name
        log.info("准备 ONNX 模型（首次需要导出，约 1 分钟）: %s", out)
        return str(export_onnx(self.cfg.model, out, quantize))

    def _config(self) -> dict[str, Any]:
        cfg = self.cfg
        conf: dict[str, Any] = {"path": self._model_path(), "content": True, "encodebatch": cfg.encode_batch}
        if cfg.cloud:
            if not HAS_OPENAI:
                raise ValueError("云端嵌入需要安装 openai 包（pip install openai）")
            if not cfg.embed_api_base or not cfg.embed_api_key or not cfg.embed_api_model:
                raise ValueError("EMBED_BACKEND=openai 需要同时设置 EMBED_API_BASE / EMBED_API_KEY / EMBED_API_MODEL")
            validate_api_url(cfg.embed_api_base, cfg.embed_api_allow_private)
            os.environ.setdefault("OPENAI_API_KEY", cfg.embed_api_key)
            conf.update(method="app.engine.CloudVectors", vectors={"base_url": cfg.embed_api_base, "timeout": 120, "max_retries": 2})
        elif cfg.onnx != "0":
            conf.update(maxlength=512)
        return conf

    def start(self) -> None:
        t0 = time.time()
        cfg = self.cfg
        if not cfg.cloud:
            import torch

            torch.set_num_threads(cfg.threads or os.cpu_count() or 4)
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.texts_dir.mkdir(parents=True, exist_ok=True)

        conf = self._config()
        index = cfg.index_dir
        self.need_rebuild = False
        loaded = False
        if (index / "config.json").exists() and self.store.data.get("encoder") == self.encoder_id:
            try:
                emb = Embeddings()
                emb.load(str(index), config={k: v for k, v in conf.items() if k in ("path", "method", "maxlength", "encodebatch", "vectors", "tokenizer")})
                self.emb, loaded = emb, True
            except Exception as e:  # 索引损坏或与当前 txtai 版本不兼容 → 重建
                log.error("索引加载失败，将重建: %s", e)
        if not loaded:
            if index.exists():
                backup = index.with_name(f"index.broken-{time.strftime('%Y%m%d-%H%M%S')}")
                shutil.move(str(index), str(backup))
                log.warning("旧索引已移到 %s", backup)
            self.emb = Embeddings(conf)
            self.need_rebuild = bool(self.store.data["docs"])
        self.store.data["encoder"] = self.encoder_id
        self._reconcile()
        self.store.save(force=True)
        self.started_at = time.time() - t0
        log.info("引擎就绪: %s｜%d 段｜启动 %.1fs%s", cfg.backend_label(), self.count(), self.started_at, "｜需要重建向量" if self.need_rebuild else "")

    def _index_ids(self) -> set[str]:
        assert self.emb is not None
        if not self.emb.database:
            return set()
        rows = self.emb.database.search("SELECT id FROM txtai")
        return {r["id"] for r in rows}

    def _reconcile(self) -> None:
        """注册表是事实来源：索引里多余片段删除；缺失片段标记为需重建。"""
        with self.lock:
            have = self._index_ids()
        wanted = set(self.store._refs)
        orphans = have - wanted
        if orphans:
            log.info("清理索引中无引用的 %d 个片段", len(orphans))
            self.remove(sorted(orphans))
        missing = wanted - have
        if missing:
            log.warning("有 %d 个片段缺失向量，需要重建", len(missing))
            self.need_rebuild = True

    # ------------------------------------------------------------------ 写
    def add(self, items: list[tuple[str, str]]) -> None:
        """items: [(片段哈希, 文本)]，txtai 会分批编码并写入。"""
        if not items or self.emb is None:
            return
        with self.lock:
            self.emb.upsert([(i, t, None) for i, t in items])

    def remove(self, ids: Iterable[str]) -> None:
        ids = list(ids)
        if not ids or self.emb is None:
            return
        with self.lock:
            self.emb.delete(ids)

    def save(self) -> None:
        if self.emb is None:
            return
        with self.lock:
            self.emb.save(str(self.cfg.index_dir))

    def clear(self) -> None:
        """清空向量索引（保留注册表），用于重建。"""
        assert self.emb is not None
        with self.lock:
            self.emb.index([])
            self.emb.delete(list(self._index_ids()))

    def count(self) -> int:
        with self.lock:
            return self.emb.count() if self.emb else 0

    def rebuild_missing(self) -> dict[str, str]:
        """返回 {片段哈希: 缺失标记}，由入库模块重新生成文本后调用 add()。"""
        with self.lock:
            have = self._index_ids()
        return {h: "" for h in self.store._refs if h not in have}

    # ------------------------------------------------------------------ 读
    def search(self, query: str, limit: int, groups: set[str] | None = None) -> list[dict]:
        """向量检索。指定分组时自适应过采样后在注册表上过滤（分组在索引中占比越小，过采样越多）。"""
        assert self.emb is not None
        query = (query or "").strip()
        if not query:
            return []
        with self.lock:
            total = self.emb.count()
            if not total:
                return []
            k = min(total, limit) if groups is None else min(total, max(limit * 4, 32))
            while True:
                hits = self.emb.search(query, k)
                out, seen = [], set()
                for h in hits:
                    docs = [d for d in (self.store.doc(x) for x in self.store.docs_for_chunk(str(h["id"]))) if d]
                    if groups is not None:
                        docs = [d for d in docs if d.get("group") in groups]
                    if not docs or h["id"] in seen:
                        continue
                    seen.add(h["id"])
                    out.append(self._hit(h, docs[0], len(docs)))
                    if len(out) >= limit:
                        return out
                if k >= total:
                    return out
                k = min(total, k * 4)

    def _hit(self, h: dict, doc: dict, dupes: int) -> dict:
        key = str(h["id"])
        i = doc["chunks"].index(key)
        ranges, kinds = doc.get("ranges", []), doc.get("kinds", [])
        headings = doc.get("headings", [])
        return {
            "id": key,
            "score": round(float(h.get("score", 0)), 4),
            "text": h.get("text") or "",
            "doc_id": doc["id"],
            "name": doc["name"],
            "kind": doc.get("kind"),
            "group_id": doc.get("group"),
            "group_path": self.store.group_path(doc.get("group")),
            "lines": ranges[i] if i < len(ranges) else None,
            "heading": headings[i] if i < len(headings) else None,
            "chunk_kind": kinds[i] if i < len(kinds) else doc.get("lang", "text"),
            "duplicates": dupes,
        }
