FROM python:3.14-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STORAGE_DIR=/app/storage
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir -m 0700 storage && chown 10001:10001 storage
COPY app/ app/
COPY templates/ templates/
COPY static/ static/
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--threads", "2", "--timeout", "120", "app.main:create_app()"]
