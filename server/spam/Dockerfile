FROM python:3.12-slim
# CPU-only torch (2026-12-06): the embedding model runs on the CPU; the GPU is the Assistant's
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "transformers>=4.51,<5" "aiohttp>=3.9,<4" sentencepiece
ENV HF_HOME=/models PYTHONUNBUFFERED=1 MODEL=intfloat/multilingual-e5-small HOME=/tmp
RUN mkdir -p /models && python -c "from transformers import AutoTokenizer, AutoModel; import os; m=os.environ['MODEL']; AutoTokenizer.from_pretrained(m); AutoModel.from_pretrained(m)" && chmod -R a+rX /models
WORKDIR /app
COPY embed.py /app/embed.py
USER 99:100
EXPOSE 8794
CMD ["python", "/app/embed.py"]
