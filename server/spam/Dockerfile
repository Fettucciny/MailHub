FROM python:3.12-slim
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cu126 \
 && pip install --no-cache-dir "transformers>=4.44,<5" "aiohttp>=3.9,<4" sentencepiece
ENV HF_HOME=/models PYTHONUNBUFFERED=1 MODEL=intfloat/multilingual-e5-small
RUN mkdir -p /models && python -c "from transformers import AutoTokenizer, AutoModel; import os; m=os.environ['MODEL']; AutoTokenizer.from_pretrained(m); AutoModel.from_pretrained(m)" && chmod -R a+rX /models
WORKDIR /app
COPY embed.py /app/embed.py
USER 99:100
EXPOSE 8794
CMD ["python", "/app/embed.py"]
