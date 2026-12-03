FROM python:3.12-slim
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cu126 \
 && pip install --no-cache-dir "transformers>=4.51,<5" "aiohttp>=3.9,<4" sentencepiece
# the on-demand text model (4-bit): its weights download to /llm (a volume) when the container starts;
# gcc: Triton compiles its GPU kernels on first use
RUN pip install --no-cache-dir "accelerate>=1.0" "bitsandbytes>=0.45" \
 && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
ENV HF_HOME=/models PYTHONUNBUFFERED=1 MODEL=intfloat/multilingual-e5-small LLM_DIR=/llm HOME=/tmp TRITON_CACHE_DIR=/tmp/triton HF_XET_CACHE=/tmp/xet
RUN mkdir -p /models && python -c "from transformers import AutoTokenizer, AutoModel; import os; m=os.environ['MODEL']; AutoTokenizer.from_pretrained(m); AutoModel.from_pretrained(m)" && chmod -R a+rX /models
WORKDIR /app
COPY embed.py /app/embed.py
USER 99:100
EXPOSE 8794
CMD ["python", "/app/embed.py"]
