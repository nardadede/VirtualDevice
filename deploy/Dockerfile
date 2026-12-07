FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VD_FRONTEND_DIR=/app/frontend/dist VD_DATABASE=/data/virtualdevice.sqlite3
WORKDIR /app
COPY requirements.lock pyproject.toml README.md ./
COPY virtualdevice/ ./virtualdevice/
RUN pip install --no-cache-dir -r requirements.lock && pip install --no-cache-dir --no-deps . \
    && groupadd --gid 10001 virtualdevice && useradd --uid 10001 --gid virtualdevice --no-create-home virtualdevice \
    && mkdir /data && chown virtualdevice:virtualdevice /data
COPY --from=frontend /build/dist ./frontend/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"
CMD ["python", "-m", "uvicorn", "virtualdevice.server.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--ws-max-size", "8388608", "--proxy-headers", "--forwarded-allow-ips", "*"]
