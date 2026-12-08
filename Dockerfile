# Stage 1: Build React 19 + TypeScript + Tailwind + ECharts frontend
FROM node:24-alpine AS web-builder
WORKDIR /build/web
COPY web/package.json web/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

# Stage 2: Python 3.11 FastAPI + Uvicorn runtime
FROM python:3.11-slim AS runtime
ARG INSTALL_PLAYWRIGHT=false

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_PLAYWRIGHT" = "true" ]; then \
         pip install --no-cache-dir playwright && playwright install --with-deps chromium; \
       fi

COPY dataify_monitor/ ./dataify_monitor/
COPY --from=web-builder /build/web/dist ./web/dist

RUN mkdir -p /app/var

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)" || exit 1

CMD ["python", "-m", "dataify_monitor", "ui", "--host", "0.0.0.0", "--port", "8765", "--allow-non-loopback", "--auth-required"]
