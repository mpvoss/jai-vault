# --- Stage 1: Build JAI Vault React UI ---
FROM node:20-slim AS web-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_BASE_URL=""
RUN npm run build

# --- Stage 2: Python Runtime + FastAPI ---
FROM python:3.12-slim AS runtime
WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev --extra analytics

COPY --from=web-builder /frontend/dist ./frontend/dist

RUN mkdir -p /app/data/raw /app/data/vault/profile /app/data/vault/logs

ENV PD_RAW_DIR=/app/data/raw \
    PD_DATA_DIR=/app/data/vault \
    PD_DB_PATH=/app/data/vault/vault.db \
    FRONTEND_DIST_DIR=/app/frontend/dist \
    JAI_PORT=8000

EXPOSE 8000
CMD ["uv", "run", "uvicorn", "src.jai_api:app", "--host", "0.0.0.0", "--port", "8000"]
