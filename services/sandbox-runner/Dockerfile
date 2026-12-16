# Build context: ./services
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/common
WORKDIR /app

COPY sandbox-runner/requirements.txt .
RUN pip install --no-cache-dir --retries 10 --timeout 120 -r requirements.txt

COPY common/day28common /app/common/day28common
COPY sandbox-runner/app /app/app

# Chạy root để dùng docker.sock (rủi ro đã biết, xem TROUBLESHOOTING). Có thể thay bằng user thuộc group docker.
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=5 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
