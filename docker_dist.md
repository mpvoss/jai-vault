VaultPulse / JAI Vault — Docker & Self-Hosted Deployment Design

Status: Draft Spec

Purpose: Package the entire personal-digest pipeline (pd-ingest, pd-preprocess, pd-embed, pd-profile) plus the FastAPI backend and compiled JAI Vault React UI into a single self-hosted Docker image that anyone can run with 4 mounted PDF folders, a persistent data volume, and an API key (or local Ollama URL).

1. High-Level Container Architecture

Everything runs inside one multi-stage container:

Stage 1 (Frontend Build): node:20-slim builds the React/Vite app (Home, Feed, Archive, Insights) into static assets (/app/web/dist).

Stage 2 (Runtime): python:3.12-slim with uv installs Python dependencies, copies src/ and /app/web/dist, and exposes port 8000 (bound to 127.0.0.1 by default on the host).

Single-process serving: FastAPI serves both /api/* endpoints and the compiled SPA static files from port 8000.

2. Volume Contract & Persistence (Surviving Container Restarts)

To guarantee zero lost processing when the container stops, rebuilds, or upgrades, all mutable state lives in a mounted host volume separate from the read-only raw PDFs:

host/
├── raw/                        # Mounted read-only -> /app/data/raw:ro
│   ├── journals/               # *.pdf (daily journals, logs)
│   ├── therapy/                # *.pdf (session notes)
│   ├── books/                  # *.pdf (book highlights / exports)
│   └── reflections/            # *.pdf (undated essays / principles)
└── vault/                      # Mounted read-write -> /app/data/vault
    ├── vault.db                # SQLite WAL database (entries, highlights, embeddings, feedback)
    ├── vault.db-wal            # Active WAL file (keep in same directory!)
    ├── vault.db-shm
    ├── profile/
    │   ├── dossier.json        # Output of pd-profile (8 lenses + narrative summary)
    │   └── dossier.html
    └── logs/


Persistence rules:

raw/ is mounted :ro so the container can never modify or delete original PDFs.

vault.db lives exclusively in /app/data/vault/vault.db with chmod 0600.

Re-running the container skips already-ingested PDFs (via SHA-256 hash) and already-extracted chunks (via processed_chunks checkpoints).

SQLite WAL mode works cleanly on a single-container local bind mount (avoid NFS/SMB network mounts for vault/).

3. Environment Variables & API Key Passthrough

services:
  vaultpulse:
    image: ghcr.io/yourname/vaultpulse:latest
    container_name: vaultpulse
    ports:
      # Privacy default: loopback only (or swap to your Tailscale IP)
      - "127.0.0.1:8000:8000"
    volumes:
      - ./raw:/app/data/raw:ro
      - ./vault:/app/data/vault
    environment:
      # LLM Provider: bedrock | openai | anthropic | ollama
      - LLM_PROVIDER=${LLM_PROVIDER:-ollama}
      # Cloud API keys (only set the one matching your provider)
      - OPENAI_API_KEY=${OPENAI_API_KEY:-}
      - ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY:-}
      - AWS_ACCESS_KEY_ID=${AWS_ACCESS_KEY_ID:-}
      - AWS_SECRET_ACCESS_KEY=${AWS_SECRET_ACCESS_KEY:-}
      - AWS_REGION=${AWS_REGION:-us-east-1}
      # Local GPU option
      - OLLAMA_BASE_URL=${OLLAMA_BASE_URL:-http://host.docker.internal:11434}
      # Tuning & behavior
      - PREPROCESS_WORKERS=${PREPROCESS_WORKERS:-4}
      - AUTO_PIPELINE=${AUTO_PIPELINE:-false}
    extra_hosts:
      - "host.docker.internal:host-gateway"
    restart: unless-stopped


Key design notes:

Never bake .env or API keys into the image.

Pass keys exclusively via runtime environment variables (or Docker secrets).

Support ollama out of the box via host.docker.internal:11434 for users who refuse to send journals to cloud APIs.

4. Onboarding & Orchestration UX (Web Setup Wizard + CLI)

Because a full 1,500-chunk pd-preprocess pass can take 1+ hours, blocking container startup until processing finishes is a poor UX. Instead:

Immediate Web Boot (AUTO_PIPELINE=false default):

Container starts FastAPI on http://127.0.0.1:8000 within seconds.

First-Run Detection:

If /app/data/vault/vault.db does not exist (or has 0 entries), the UI automatically redirects to a clean Setup Wizard:

Step 1 — Folder Check: Shows detected PDF counts inside /app/data/raw/{journals,therapy,books,reflections} with warnings for empty/missing folders.

Step 2 — Provider & Cost Estimate: Validates the configured LLM_PROVIDER / API key with a lightweight test ping, then runs a dry-run count (N PDFs → M chunks → estimated time & cost).

Step 3 — Start Pipeline: Launches pd-ingest → pd-preprocess → pd-embed → pd-profile as a background task inside the container, streaming live progress bars ([228/1525] ok:228 err:0 ETA: 24m) to the browser.

Step 4 — Progressive Unlock: Users can browse Home, Feed, and Archive as soon as chunks land, even before pd-profile completes.

CLI Power-User Mode:

Every step remains runnable directly via docker compose exec:

docker compose exec vaultpulse uv run pd-ingest --dry-run
docker compose exec vaultpulse uv run pd-preprocess --workers 4
docker compose exec vaultpulse uv run pd-embed
docker compose exec vaultpulse uv run pd-profile


5. Multi-Stage Dockerfile Blueprint

# --- Stage 1: Build React UI ---
FROM node:20-slim AS web-builder
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# --- Stage 2: Python Runtime + FastAPI ---
FROM python:3.12-slim AS runtime
WORKDIR /app

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Copy Python project & install deps
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY src/ ./src/
COPY --from=web-builder /web/dist ./web/dist

# Ensure mount targets exist
RUN mkdir -p /app/data/raw /app/data/vault/profile /app/data/vault/logs

ENV VAULT_DB_PATH=/app/data/vault/vault.db \
    RAW_DATA_DIR=/app/data/raw \
    PROFILE_DIR=/app/data/vault/profile \
    PORT=8000

EXPOSE 8000
CMD ["uv", "run", "uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8000"]


(Note: --host 0.0.0.0 is strictly inside the container namespace; host exposure is locked down via 127.0.0.1:8000:8000 in docker-compose.yml.)

6. Security & Privacy Posture

Non-public by default: Compose binds 127.0.0.1:8000:8000 (docs explicitly warn against exposing port 8000 directly to the internet; recommend Tailscale for mobile access).

Read-only raw PDFs: :ro volume flag prevents accidental modification.

No prompt/journal logging: Container stdout logs only chunk IDs, status counts, and timings—never raw entry text.

Safe backups: Backing up the entire app state is a single cp ./vault/vault.db (or sqlite3 .backup).

7. Open Questions to Clarify Before Implementation

Primary LLM providers to support on day 1: Bedrock + Ollama only, or also OpenAI / Anthropic?

Onboarding preference: Start with CLI-only (docker compose exec ...) for v1, or build the Web Setup Wizard right away?

Notifications (pd-digest / ntfy): Keep ntfy as an optional sidecar service in docker-compose.yml, or leave it out of the initial distributable image?

PDF folder strictness: Should the 4 folders (journals, therapy, books, reflections) be required, or should missing/empty folders simply be skipped gracefully?
