# 基础镜像可按网络环境替换：.env 里 DOCKER_BASE_IMAGE（或 CI 传 --build-arg）
ARG BASE_IMAGE=docker.1ms.run/library/python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models HF_ENDPOINT=https://hf-mirror.com \
    TOKENIZERS_PARALLELISM=false
ARG PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
ARG TORCH_VERSION=2.16.0
WORKDIR /app

COPY requirements.txt .
# wheels/ 只有 .gitkeep（未跑 scripts/download_wheels.py）时走在线安装；
# 有 wheels/.complete 时全部依赖（含 torch CPU 版）从本地离线安装，不访问任何源
COPY wheels ./wheels/
RUN if [ -f wheels/.complete ]; then \
        echo "==> 检测到本地 wheel 包（wheels/.complete），离线安装依赖"; \
        pip install --no-cache-dir --no-index --find-links=/app/wheels "torch==${TORCH_VERSION}" \
     && pip install --no-cache-dir --no-index --find-links=/app/wheels -r requirements.txt; \
    else \
        echo "==> 未找到 wheels/.complete，在线安装（国内建议配好镜像源）"; \
        pip install --no-cache-dir "torch==${TORCH_VERSION}" --index-url "${TORCH_INDEX}" \
     && pip install --no-cache-dir -r requirements.txt -i "${PIP_INDEX}"; \
    fi

COPY app ./app
COPY static ./static
COPY scripts/benchmark_encoder.py ./scripts/

EXPOSE 7860
# 首次启动要下载模型，start-period 给足
HEALTHCHECK --interval=30s --timeout=10s --start-period=20m --retries=3 \
  CMD python -c "import urllib.request,sys;sys.exit(0 if b'\"ok\"' in urllib.request.urlopen('http://127.0.0.1:7860/api/health',timeout=5).read() else 1)" || exit 1

# 索引常驻内存，必须单 worker
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1"]
