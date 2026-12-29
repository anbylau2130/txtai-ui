"""比较本地 PyTorch 与 ONNX int8 的向量一致性与编码速度。

用法（推荐在 NAS 容器内运行，得到该机器的真实数据）：
    docker compose exec txtai python scripts/benchmark_encoder.py --chunks 64
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from txtai import Embeddings  # noqa: E402

from app.config import Config  # noqa: E402
from app.engine import export_onnx  # noqa: E402

SAMPLES = [
    "如何处理订单支付超时的问题？",
    "public async Task<PayResult> PayAsync(Order order, CancellationToken token)",
    "Docker 部署知识库系统的步骤",
    "def chunk_text(text: str, kind: str) -> list[Chunk]:",
    "用户登录失败时应该提示什么",
    "SELECT * FROM orders WHERE status = 'pending' AND created_at < NOW() - INTERVAL 1 HOUR",
    "配置 Nginx 反向代理到 7860 端口",
    "const response = await fetch('/api/search', { method: 'POST' });",
    "本模块负责库存扣减与回补",
    "class OrderService { private readonly IPaymentGateway _gateway; }",
]

CODE = """    public async Task<PayResult> PayAsync(Order order, CancellationToken token)
    {{
        if (order.Amount <= 0)
        {{
            throw new ArgumentException("金额必须大于 0", nameof(order));
        }}
        var attempt = 0;
        while (attempt < _options.MaxRetries)
        {{
            attempt++;
            try
            {{
                var response = await _gateway.ChargeAsync(order.PaymentMethod, order.Amount, token);
                if (response.Succeeded)
                {{
                    order.MarkPaid(response.TransactionId);
                    await _repository.SaveChangesAsync(token);
                    return PayResult.Ok(response.TransactionId);
                }}
            }}
            catch (PaymentException ex) when (ex.IsRetryable)
            {{
                _logger.LogWarning(ex, "支付重试 {{Attempt}}", attempt);
            }}
        }}
        return PayResult.Failed("支付失败");
    }}
"""


def build_texts(n: int) -> list[str]:
    texts = []
    for i in range(n):
        texts.append((f"// 第 {i} 个示例方法\n" + CODE.format(Attempt=i)) if i % 2 else f"第{i}段。" + "这是一段用于测速的中文文本，模拟知识库里的文档内容。" * 18)
    return texts


def bench(emb: Embeddings, texts: list[str]) -> float:
    emb.upsert([(f"bench-{i}", t, None) for i, t in enumerate(texts)])
    emb.delete([f"bench-{i}" for i in range(len(texts))])
    return 0.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", type=int, default=64, help="测速用的片段数量（每段约 400 token）")
    args = ap.parse_args()

    cfg = Config.from_env()
    import torch

    torch.set_num_threads(cfg.threads or os.cpu_count() or 4)
    print(f"模型: {cfg.model}｜线程: {torch.get_num_threads()}｜片段数: {args.chunks}")

    t0 = time.time()
    t_emb = Embeddings({"path": cfg.model, "content": True, "encodebatch": cfg.encode_batch})
    t_emb.upsert([("warm", "预热", None)])
    print(f"PyTorch 加载 {time.time() - t0:.1f}s")

    t0 = time.time()
    onnx_path = export_onnx(cfg.model, cfg.onnx_dir / Path(cfg.model).name, quantize=True)
    o_emb = Embeddings({"path": str(onnx_path), "content": True, "maxlength": 512, "encodebatch": cfg.encode_batch})
    o_emb.upsert([("warm", "预热", None)])
    print(f"ONNX int8 就绪 {time.time() - t0:.1f}s（含首次导出）→ {onnx_path}")

    # 一致性
    vt = t_emb.model.encode(SAMPLES)
    vo = o_emb.model.encode(SAMPLES)
    vt, vo = np.asarray(vt), np.asarray(vo)
    vt = vt / np.linalg.norm(vt, axis=1, keepdims=True)
    vo = vo / np.linalg.norm(vo, axis=1, keepdims=True)
    cos = (vt * vo).sum(axis=1)
    print(f"向量一致性（余弦相似度）: 最低 {cos.min():.4f}｜平均 {cos.mean():.4f}｜维度 {vt.shape[1]}")

    # 速度
    texts = build_texts(args.chunks)
    for label, emb in (("PyTorch", t_emb), ("ONNX int8", o_emb)):
        emb.upsert([(f"w{i}", texts[i], None) for i in range(4)])  # 预热
        emb.delete([f"w{i}" for i in range(4)])
        t0 = time.time()
        emb.upsert([(f"bench-{i}", t, None) for i, t in enumerate(texts)])
        dt = time.time() - t0
        emb.delete([f"bench-{i}" for i in range(len(texts))])
        print(f"{label:10s} {args.chunks / dt:6.2f} 段/秒（{args.chunks} 段用时 {dt:.1f}s）")

    # 检索一致性
    t_emb.upsert([(f"d{i}", t, None) for i, t in enumerate(texts)])
    o_emb.upsert([(f"d{i}", t, None) for i, t in enumerate(texts)])
    same = 0
    for q in ("支付重试几次", "charge async payment gateway", "中文文本模拟文档", "库存扣减"):
        a = [r["id"] for r in t_emb.search(q, 5)]
        b = [r["id"] for r in o_emb.search(q, 5)]
        same += len(set(a) & set(b))
        print(f"  查询 {q!r}: top5 重合 {len(set(a) & set(b))}/5")


if __name__ == "__main__":
    main()
