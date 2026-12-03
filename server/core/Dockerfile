FROM python:3.12-slim
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
WORKDIR /app
COPY mailhub /app/mailhub
COPY web /app/web
ENV MAILHUB_DATA=/data MAILHUB_WEB=/app/web PYTHONUNBUFFERED=1
USER 99:100
EXPOSE 8080
CMD ["python", "-m", "mailhub"]
