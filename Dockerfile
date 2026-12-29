# 基础镜像可按网络环境替换：docker compose build --build-arg BASE_IMAGE=python:3.12-slim
ARG BASE_IMAGE=docker.1ms.run/library/python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models HF_ENDPOINT=https://hf-mirror.com \
    TOKENIZERS_PARALLELISM=false
ARG PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
WORKDIR /app

# 先装 CPU 版 torch（版本锁定），避免 pip 从默认源拉取 CUDA 依赖
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.16.0 --index-url ${TORCH_INDEX} \
 && pip install --no-cache-dir -r requirements.txt -i ${PIP_INDEX}

COPY app ./app
COPY static ./static
COPY scripts/benchmark_encoder.py ./scripts/

EXPOSE 7860
# 首次启动要下载模型，start-period 给足
HEALTHCHECK --interval=30s --timeout=10s --start-period=20m --retries=3 \
  CMD python -c "import urllib.request,sys;sys.exit(0 if b'\"ok\"' in urllib.request.urlopen('http://127.0.0.1:7860/api/health',timeout=5).read() else 1)" || exit 1

# 索引常驻内存，必须单 worker
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1"]
