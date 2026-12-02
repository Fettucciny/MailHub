FROM python:3.12-slim
RUN pip install --no-cache-dir "aiohttp>=3.9,<4"
WORKDIR /app
COPY bridge.py /app/bridge.py
COPY extension /app/extension
USER 99:100
EXPOSE 8790 8791
CMD ["python", "-u", "/app/bridge.py"]
