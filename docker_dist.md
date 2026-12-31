# JAI Vault — Docker, Web Setup Wizard & Obsidian Input Design

* **Status:** Approved Architecture Brief (Implemented via `specs/01-obsidian-markdown-ingestion.md` and `specs/02-docker-wizard-and-packaging.md`)
* **Repository:** `jai-vault`
* **Purpose:** Package the entire `jai-vault` pipeline (`pd-ingest`, `pd-preprocess`, `pd-embed`, `pd-profile`) plus the FastAPI backend (`src/jai_api.py`) and compiled JAI Vault React UI (`frontend/`, 5 views: `Home`, `Feed`, `Archive`, `Insights`, `Ask` + v1 `Setup Wizard`) into a single self-hosted Docker image supporting `.pdf`, `.docx`, and Obsidian `.md` vaults with zero lost state across container restarts.

---

## 1. High-Level Container Architecture

Everything runs inside one multi-stage container:

1. **Stage 1 (Frontend Build):** `node:20-slim` compiles `/frontend` (`VITE_API_BASE_URL=""` for same-origin `/api/*` requests over loopback or Tailscale) into `/frontend/dist`. (Marketing site directories `site/`, `docs/`, and `demo_data/` are excluded via `.dockerignore`.)
2. **Stage 2 (Runtime):** `python:3.12-slim` with `uv` runs `uv sync --frozen --no-dev --extra analytics` (installing `numpy` for embeddings/RAG), copies `src/` and `/app/frontend/dist`, and exposes port `8000` (bound to `${TAILSCALE_IP:-127.0.0.1}:8000` on the host).
3. **Single-Process Serving:** `src.jai_api:app` serves `/api/*` endpoints and the compiled SPA static assets (with `index.html` fallback for non-API routes) from port `8000`.

---

## 2. Volume Contract, Obsidian Vault Support & Persistence

All mutable state lives in a writable `/app/data/vault` volume completely separate from the read-only `/app/data/raw:ro` inputs:

```text
host/
├── raw/                                # Mounted read-only -> /app/data/raw:ro
│   ├── journals/                       # Optional: *.pdf, *.docx, *.md
│   ├── therapy/                        # Optional: *.pdf, *.docx, *.md
│   ├── books/                          # Optional: *.pdf, *.docx, *.md
│   ├── reflections/                    # Optional: *.pdf, *.docx, *.md
│   └── obsidian/ (or custom folders)   # Optional: Direct bind-mount of an Obsidian vault (:ro)
└── vault/                              # Mounted read-write -> /app/data/vault
    ├── vault.db                        # SQLite WAL database (chmod 0600)
    ├── vault.db-wal                    # Active WAL file (same directory)
    ├── vault.db-shm
    ├── ingest_config.json              # User folder -> source_type/skip overrides saved via Wizard
    ├── profile/
    │   ├── dossier.json                # Output of pd-profile (8 lenses + narrative summary)
    │   └── dossier.html
    └── logs/
```

*(Quick demo tip: external users can also mount `./demo_data/raw:/app/data/raw:ro` or `./demo_data:/app/data/vault` to explore synthetic data before importing their own archive.)*

### Persistence & Input Rules
* **Read-only raw inputs (`:ro`):** The container never modifies or writes inside `/app/data/raw`. Folder-routing overrides configured in the Web Setup Wizard are persisted to `/app/data/vault/ingest_config.json`.
* **Graceful missing/empty folders & scanned-PDF warnings:** None of the 4 standard folders (`journals`, `therapy`, `books`, `reflections`) are required to exist; missing or empty folders are skipped gracefully and reported in the Setup Wizard. Dry-run estimates also flag image-only/scanned PDFs (`< 50` extractable chars/page) that need OCR before ingestion.
* **Zero-extra-LLM Obsidian & Markdown ingestion:**
  * Supports `.md` files dropped into the 4 standard folders **or** an entire Obsidian vault mounted under `raw/` (ignoring `.obsidian/`, `.trash/`, `.git/`, `.canvas`, `.excalidraw.md`, and template/attachment folders).
  * A fast, 100% deterministic Python directory scan infers `source_type` (`journal | therapy | book | reflection | skip`) per folder, editable in the Setup Wizard or `ingest_config.json` (**zero iterative LLM import passes**).
  * YAML frontmatter, inline `#tags` (including `#topic/subtopic`), `[[Wikilinks]]`, and relative subtopic folder paths are extracted deterministically at ingest time, stored on `entries` (`entry_tags_json`, `entry_links_json`), passed as lightweight header context to the *existing* Pass-1 `pd-preprocess` chunk calls (same chunk count, **zero extra LLM calls**), and prepended non-mutatingly during `pd-embed` so vector clustering captures folder/tag context.
  * Markdown/Obsidian syntax (`[[Target|Alias]]` -> `Alias`, frontmatter, `%%comments%%`, `dataview` fences, image embeds) is cleaned before saving `entries.content` so `verify_verbatim()` quote checks and linguistic telemetry remain accurate.
  * Edited `.md` files upsert in place by `source_file` on re-ingest rather than creating duplicate entries, preserving already-processed unchanged `chunk_hash`es.

---

## 3. Environment Variables & Docker Compose Contract

Supported LLM providers for v1: **`bedrock`**, **`ollama`**, and **`openai-compat`** (no native Anthropic SDK). Self-hosted `ntfy` (`--profile notifications`) and an optional containerized Ollama sidecar (`--profile local-llm`) are gated behind optional Compose profiles.

```yaml
services:
  jai-vault:
    build: .
    image: jai-vault:latest
    container_name: jai-vault
    ports:
      # Privacy default: loopback only (or set TAILSCALE_IP=100.x.y.z in .env)
      - "${TAILSCALE_IP:-127.0.0.1}:${JAI_PORT:-8000}:8000"
    volumes:
      - ${RAW_HOST_DIR:-./data/raw}:/app/data/raw:ro
      - ${VAULT_HOST_DIR:-./data/vault}:/app/data/vault
    environment:
      - PD_RAW_DIR=/app/data/raw
      - PD_DATA_DIR=/app/data/vault
      - PD_DB_PATH=/app/data/vault/vault.db
      - JAI_PORT=8000
      # LLM Provider: bedrock | ollama | openai-compat
      - LLM_PROVIDER=${LLM_PROVIDER:-ollama}
      # AWS Bedrock credentials / region (when LLM_PROVIDER=bedrock or EMBED_PROVIDER=bedrock)
      - AWS_ACCESS_KEY_ID=${AWS_ACCESS_KEY_ID:-}
      - AWS_SECRET_ACCESS_KEY=${AWS_SECRET_ACCESS_KEY:-}
      - AWS_SESSION_TOKEN=${AWS_SESSION_TOKEN:-}
      - AWS_REGION=${AWS_REGION:-us-east-1}
      - BEDROCK_MODEL_ID=${BEDROCK_MODEL_ID:-qwen.qwen3-235b-a22b-2507-v1:0}
      - BEDROCK_EMBED_MODEL_ID=${BEDROCK_EMBED_MODEL_ID:-amazon.titan-embed-text-v2:0}
      # Local Ollama (default for 100% local operation)
      - OLLAMA_BASE_URL=${OLLAMA_BASE_URL:-http://host.docker.internal:11434}
      - OLLAMA_CHAT_MODEL=${OLLAMA_CHAT_MODEL:-qwen2.5:14b}
      - EMBED_PROVIDER=${EMBED_PROVIDER:-ollama}
      - EMBED_BASE_URL=${EMBED_BASE_URL:-http://host.docker.internal:11434}
      - EMBED_MODEL=${EMBED_MODEL:-nomic-embed-text}
      # OpenAI-compatible endpoint (OpenAI /v1, vLLM, or local gateway)
      - OPENAI_COMPAT_BASE_URL=${OPENAI_COMPAT_BASE_URL:-https://api.openai.com/v1}
      - OPENAI_COMPAT_API_KEY=${OPENAI_COMPAT_API_KEY:-EMPTY}
      - OPENAI_COMPAT_MODEL=${OPENAI_COMPAT_MODEL:-gpt-4o-mini}
      # Pipeline tuning
      - PREPROCESS_WORKERS=${PREPROCESS_WORKERS:-4}
    extra_hosts:
      - "host.docker.internal:host-gateway"
    restart: unless-stopped

  ollama:
    profiles: ["local-llm"]
    image: ollama/ollama:latest
    container_name: jai-vault-ollama
    volumes:
      - ./data/ollama:/root/.ollama
    ports:
      - "127.0.0.1:11434:11434"
    restart: unless-stopped

  ntfy:
    profiles: ["notifications"]
    image: binwiederhier/ntfy:v2.11.0
    container_name: jai-vault-ntfy
    command: ["serve"]
    environment:
      - TZ=UTC
    volumes:
      - ./ntfy/server.yml:/etc/ntfy/server.yml:ro
      - ./data/ntfy-cache:/var/cache/ntfy
    ports:
      - "${TAILSCALE_IP:-127.0.0.1}:${NTFY_PORT:-8082}:80"
    restart: unless-stopped
```

---

## 4. Onboarding & Orchestration UX (Web Setup Wizard v1 + CLI)

Because a full archive `pd-preprocess` pass can take 30–60+ minutes, container startup never blocks on batch processing:

1. **Immediate Web Boot:** Container starts FastAPI on `http://127.0.0.1:8000` within seconds.
2. **First-Run Detection & Re-entry:**
   * If `vault.db` has `0` entries, the React UI opens directly into the **Setup Wizard** (and a `"Setup & Import..."` action in the top-right account menu lets users re-open the wizard anytime to ingest newly added PDFs or Obsidian notes).
3. **4-Step Web Setup Wizard (v1):**
   * **Step 1 — Source & Folder Discovery:** Runs the zero-LLM directory scanner over `/app/data/raw`. Reports status of the 4 standard folders (`Ready`, `Empty — skipped`, `Missing — skipped`) plus any detected custom/Obsidian subtopic folders with file counts (`.pdf`, `.docx`, `.md`) and an editable `source_type` selector (`journal | therapy | book | reflection | skip`), persisted to `/app/data/vault/ingest_config.json`.
   * **Step 2 — Provider Verification, Privacy Notice & Dry-Run Estimate:** Tests connectivity to the configured `LLM_PROVIDER` (`ollama` `/api/tags`, `bedrock`, or `openai-compat`) and `EMBED_PROVIDER`, displays a clear privacy/retention note if a non-local `openai-compat` cloud URL is active, checks for scanned/image-only PDFs or low disk space, and previews parsed entry/word/chunk counts + estimated runtime (`$0` dry run) before spending tokens.
   * **Step 3 — Background Pipeline Execution:** Launches `ingest -> preprocess -> embed -> profile` in a single-flight background worker thread inside FastAPI, reporting live stage status, `[completed/total]` chunk counts, `ok/filtered/error` tallies, and ETA via `/api/setup/pipeline/status` (with safe cancellation after current chunk commit).
   * **Step 4 — Progressive Unlock:** Users can switch directly into `Home`, `Feed`, `Archive`, and `Ask` as soon as `ingest` / `preprocess` rows commit to SQLite WAL, even while `embed` or `profile` finishes in the background.
4. **CLI Power-User Mode Preserved:**
   ```bash
   docker compose exec jai-vault uv run pd-ingest --dry-run
   docker compose exec jai-vault uv run pd-preprocess --max-workers 4
   docker compose exec jai-vault uv run pd-embed
   docker compose exec jai-vault uv run pd-profile
   ```

---

## 5. Multi-Stage Dockerfile Blueprint

```dockerfile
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
```

---

## 6. Resolved Architectural Decisions

1. **LLM Providers (v1):** `bedrock`, `ollama`, and `openai-compat` (`ollama` routes seamlessly over `/v1/chat/completions` for `pd-preprocess`/`pd-profile` when `LLM_PROVIDER=ollama`, and native `/api/chat` for `Ask`). Native Anthropic SDK is out of scope.
2. **Onboarding UX (v1):** Include the 4-step **Web Setup Wizard** in v1 alongside full `docker compose exec` CLI compatibility.
3. **Notifications & Local Ollama Sidecar:** `ntfy` is gated behind `profiles: ["notifications"]`; containerized `ollama` is optionally available behind `profiles: ["local-llm"]`.
4. **Folder Strictness & Obsidian:** Missing/empty standard folders are skipped gracefully and shown in the Setup Wizard; arbitrary Obsidian/Markdown folder trees are discovered deterministically with configurable folder-to-`source_type` (`or skip`) mapping and zero iterative LLM import calls.
