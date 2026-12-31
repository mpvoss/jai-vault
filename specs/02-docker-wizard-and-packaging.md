# Specification 02 — Multi-Stage Docker Packaging, Background Pipeline Orchestrator API & Web Setup Wizard (v1)

* **Workspace Root:** `.` (repository root)
* **Source Brief:** `docker_dist.md`
* **Prerequisites:** Spec 01 (`specs/01-obsidian-markdown-ingestion.md` — `scan_raw_sources`, `load_ingest_config`, `save_ingest_config`, `IngestReport.sparse_pdfs`)
* **Target Agents:**
  1. **`backend`:**
     * Extend `src/config.py`, `src/preprocess.py`, `src/embeddings.py`, and `src/profile_agent.py` (clean `ollama` provider routing + progress/cancel hooks).
     * Create `src/setup_pipeline.py` (`/api/setup/*` discovery, config persistence, provider ping, dry-run estimator + scanned-PDF/disk-space preflight warnings, and single-flight background pipeline runner).
     * Mount `/api/setup/*` and compiled SPA static serving (`frontend/dist`) on `src/jai_api.py`, ensuring `vault.db` auto-initializes on empty fresh volumes.
     * Create `Dockerfile`, `.dockerignore`, and update `docker-compose.yml` + `.env.example`.
     * Add offline tests in `tests/test_setup_pipeline.py`.
  2. **`ui` / `frontend`:**
     * Update `frontend/src/api.ts` for production same-origin `/api/*` resolution.
     * Add `SetupWizardView.tsx`, wire first-run auto-routing + progressive-unlock background banner in `App.tsx`, and add `"Setup & Import..."` re-entry in `JaiAppBar.tsx` (**MUI v6 + Emotion `sx`, zero new npm packages**).

---

## 1. Architecture & Security Guardrails

1. **Privacy & Build Context Isolation (`.dockerignore`):**
   * `.env`, `data/`, `demo_data/`, `site/`, `docs/`, `scripts/`, `*.db`, `*.db-wal`, `*.db-shm`, `.venv/`, and `frontend/node_modules/` MUST be excluded in `.dockerignore` so personal archive files, SQLite databases, API keys, and marketing-site media assets never enter the runtime Docker image.
   * Do NOT touch `site/` or `docs/` (GitHub Pages product site).
2. **Host Port Binding Safety:**
   * Inside the container namespace, `uvicorn` listens on `0.0.0.0:8000` so Docker bridge port-forwarding works.
   * In `docker-compose.yml`, host port mapping MUST default to `"${TAILSCALE_IP:-127.0.0.1}:${JAI_PORT:-8000}:8000"` (never `"8000:8000"` wildcard on the host).
3. **Supported Day-1 Providers (`bedrock` | `ollama` | `openai-compat`):**
   * Do **not** add the Anthropic SDK or new Python dependencies.
   * When `LLM_PROVIDER=ollama`, route `pd-preprocess` and `pd-profile` through `call_openai_compat()` against `f"{settings.ollama_base_url.rstrip('/')}/v1"` using `model_id or settings.ollama_chat_model` and `api_key="EMPTY"`, recording `model_used=f"ollama:{resolved_model}"`.
   * When `LLM_PROVIDER=openai-compat` points to a non-loopback external URL (not `127.0.0.1` / `localhost` / `host.docker.internal` / `100.x` Tailscale), surface `is_external_cloud_api: true` in `/api/setup/status` so Step 2 of the Wizard renders a concise data-retention notice clarifying that consumer API endpoints follow that provider's retention policy rather than local Ollama or AWS Bedrock zero-data-retention.
4. **Fresh Empty Volume Boot Safety:**
   * On a brand-new Docker volume (`/app/data/vault`), `vault.db` does not exist yet, and `sqlite3.connect("file:...?mode=ro", uri=True)` raises `OperationalError`.
   * `create_jai_app()` MUST ensure `init_db(_resolve_db_path())` runs once if `_resolve_db_path()` does not yet exist before any `_ro_conn()` endpoint executes.
5. **No Live Cloud/Docker Daemon Calls in `pytest`:**
   * All provider connectivity pings and pipeline stages in `tests/test_setup_pipeline.py` must run offline using `tmp_path` and injected/mocked callables.

---

## 2. Config & Pipeline Hook Extensions (`backend`)

### 2.1 `src/config.py` Additions
Add fields to `Settings` (maintaining backward compatibility with existing `.env` files):
* `frontend_dist_dir: Path` — from `FRONTEND_DIST_DIR`, defaulting to `project_root / "frontend" / "dist"`.
* `preprocess_workers: int` — from `PREPROCESS_WORKERS`, defaulting to `4`.
* Fallback env aliases for Docker clarity:
  * `PD_RAW_DIR` falls back to `RAW_DATA_DIR`, then `data_dir / "raw"`.
  * `PD_DB_PATH` falls back to `VAULT_DB_PATH`, then `data_dir / "vault.db"`.
  * `JAI_PORT` falls back to `PORT`, then `8005`.

### 2.2 Progress & Cancellation Hooks (`preprocess.py` & `embeddings.py`)
To report live progress to the Web Setup Wizard without fragile stdout scraping:
1. **`src/preprocess.py`:**
   * Allow `--provider` choices `("bedrock", "ollama", "openai-compat")`.
   * Add optional parameters to `run_concurrent_preprocess(...)` and `process_entries(...)`:
     * `progress_callback: Callable[[int, int, dict[str, int], float | None], None] | None = None` — invoked on the main thread as chunks finish with `(completed, total, status_counts, eta_seconds)`.
     * `cancel_event: threading.Event | None = None` — checked in the main-thread `wait()` loop; when set, commits completed chunks, cancels queued futures (`executor.shutdown(wait=False, cancel_futures=True)`), and exits cleanly without corrupting SQLite.
2. **`src/embeddings.py`:**
   * Add optional `progress_callback: Callable[[int, int], None] | None = None` and `cancel_event: threading.Event | None = None` to `backfill_embeddings(...)`, invoked after each batch commit and stopping cleanly between batches if `cancel_event.is_set()`.

---

## 3. Setup & Pipeline Orchestrator API Contract (`src/setup_pipeline.py` -> `src/jai_api.py`)

Instantiate a single `PipelineManager` per `create_jai_app()` instance (using a `threading.Lock` so all state reads/updates are thread-safe and at most one pipeline run executes at a time).

### 3.1 `GET /api/setup/status`
Returns overall onboarding readiness, masked provider config, storage preflight check, and current pipeline snapshot:
```json
{
  "needs_setup": true,
  "counts": {
    "entries": 0,
    "highlights": 0,
    "embeddings": 0,
    "has_dossier": false
  },
  "storage": {
    "vault_writable": true,
    "free_disk_gb": 48.2,
    "low_disk_warning": false
  },
  "providers": {
    "llm_provider": "ollama",
    "llm_model": "qwen2.5:14b",
    "embed_provider": "ollama",
    "embed_model": "nomic-embed-text",
    "preprocess_workers": 4,
    "ollama_base_url": "http://host.docker.internal:11434",
    "openai_compat_base_url": "https://api.openai.com/v1",
    "openai_api_key_set": false,
    "is_external_cloud_api": false,
    "aws_region": "us-east-1",
    "aws_credentials_set": false
  },
  "pipeline": {
    "state": "idle",
    "current_stage": null,
    "stages_requested": [],
    "stages_completed": [],
    "progress": {
      "completed": 0,
      "total": 0,
      "percent": 0.0,
      "eta_seconds": null,
      "ok": 0,
      "content_filtered": 0,
      "error": 0
    },
    "message": null,
    "started_at": null,
    "finished_at": null,
    "error": null
  }
}
```
*(`pipeline.state` enum: `"idle" | "running" | "completed" | "cancelled" | "failed"`; `low_disk_warning` is `true` when `shutil.disk_usage(data_dir).free < 2 * 1024**3`.)*

### 3.2 `GET /api/setup/scan`
Runs Spec 01's `load_ingest_config` + `scan_raw_sources(raw_dir, config)` ($0 LLM cost):
```json
{
  "raw_dir": "/app/data/raw",
  "default_unmatched": "reflection",
  "summary": {
    "ready_folders": 2,
    "empty_folders": 1,
    "missing_folders": 2,
    "skipped_folders": 1,
    "total_active_files": 48
  },
  "folders": [
    {
      "rel_path": "journals",
      "is_standard": true,
      "status": "ready",
      "file_counts": { "pdf": 2, "docx": 0, "md": 0 },
      "total_files": 2,
      "inferred_source_type": "journal",
      "effective_source_type": "journal",
      "override_active": false,
      "reason": "standard folder"
    },
    {
      "rel_path": "therapy",
      "is_standard": true,
      "status": "missing",
      "file_counts": { "pdf": 0, "docx": 0, "md": 0 },
      "total_files": 0,
      "inferred_source_type": "therapy",
      "effective_source_type": "therapy",
      "override_active": false,
      "reason": "folder not mounted (will skip)"
    },
    {
      "rel_path": "obsidian/Career",
      "is_standard": false,
      "status": "ready",
      "file_counts": { "pdf": 0, "docx": 0, "md": 46 },
      "total_files": 46,
      "inferred_source_type": "reflection",
      "effective_source_type": "reflection",
      "override_active": false,
      "reason": "default unmatched policy"
    }
  ]
}
```

### 3.3 `POST /api/setup/config`
Persists folder routing overrides to `data_dir / "ingest_config.json"` and returns the refreshed `GET /api/setup/scan` response.
* **Request Body:**
  ```json
  {
    "default_unmatched": "reflection",
    "folder_overrides": {
      "obsidian/Career": "reflection",
      "obsidian/Work Wiki": "skip"
    }
  }
  ```
* Reject invalid `source_type` values (`422 Unprocessable Entity`). Drop overrides whose value equals `"auto"` (restoring heuristic inference).

### 3.4 `POST /api/setup/test-provider`
Tests connectivity to the active `LLM_PROVIDER` and `EMBED_PROVIDER` with a `4.0s` timeout (never sending user journal text):
* **`ollama`:** `GET {ollama_base_url}/api/tags`. Checks reachability and whether `ollama_chat_model` / `embed_model` appear in installed tags (matching `model` or `f"{model}:latest"`). If reachable but model missing, set `ok: false` and `hint: "Run: ollama pull <model>"`.
* **`openai-compat`:** `GET {openai_compat_base_url}/models` with `Authorization` header if key is set (treating HTTP 200 as `ok: true`; HTTP 401/403 as `ok: false, detail: "Authentication failed"`).
* **`bedrock`:** Check `boto3.Session().get_credentials() is not None`; if missing, return `ok: false, hint: "Set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY (or mount AWS profile)"`. If credentials exist, perform a lightweight `bedrock-runtime` check, catching `ClientError` cleanly into `{ ok: false, detail: ... }`.
* **Response (`200 OK`):**
  ```json
  {
    "llm": { "provider": "ollama", "model": "qwen2.5:14b", "ok": true, "detail": "Connected to Ollama", "hint": null },
    "embed": { "provider": "ollama", "model": "nomic-embed-text", "ok": true, "detail": "Model available", "hint": null }
  }
  ```

### 3.5 `POST /api/setup/estimate`
Runs `ingest_directory(raw_dir=..., db_path=..., dry_run=True)` and compares parsed entries/chunks against existing `vault.db` rows ($0 LLM cost), surfacing any `report.sparse_pdfs` (scanned/image-only PDFs needing OCR) and `report.suspicious_headers` in `warnings`:
```json
{
  "files_scanned": 48,
  "entries_parsed": 185,
  "entries_new_or_updated": 42,
  "entries_unchanged": 143,
  "total_words": 64200,
  "chunks_total": 210,
  "chunks_cached": 158,
  "chunks_to_process": 52,
  "estimated_input_tokens": 38500,
  "estimated_minutes": 3.5,
  "by_source": {
    "journal": { "files": 2, "entries": 139, "words": 48000 },
    "reflection": { "files": 46, "entries": 46, "words": 16200 }
  },
  "warnings": [
    "journals/2018_scan.pdf appears to be an image-only/scanned PDF (0.0 chars/page) — run OCR before importing."
  ]
}
```

### 3.6 `POST /api/setup/pipeline/start`, `GET /api/setup/pipeline/status`, `POST /api/setup/pipeline/cancel`
* **`POST /api/setup/pipeline/start`:**
  * Body: `{ "stages": ["ingest", "preprocess", "embed", "profile"], "max_workers": 4, "force_profile": false }`.
  * Returns `409 Conflict` if `pipeline.state == "running"`.
  * Starts daemon background thread executing requested stages in canonical order (`ingest` -> `preprocess` -> `embed` -> `profile`), updating `pipeline` snapshot at each stage transition and progress callback.
  * If `profile` is requested and total highlights in `vault.db` is `0`, skip `profile` gracefully with `message="Skipped profile synthesis (0 highlights extracted)"`.
* **`GET /api/setup/pipeline/status`:** Returns the `pipeline` object + current `counts` (`entries`, `highlights`, `embeddings`, `has_dossier`) so the UI sees live count increases for progressive unlock.
* **`POST /api/setup/pipeline/cancel`:** Signals `cancel_event`; returns `{ "status": "cancelling" }`.

---

## 4. Single-Process SPA Static Serving (`src/jai_api.py` & `frontend/src/api.ts`)

### 4.1 Frontend Same-Origin API Resolution (`frontend/src/api.ts`)
Replace lines 28–30 of `frontend/src/api.ts` with:
```ts
const envApiBase = import.meta.env.VITE_API_BASE_URL;
export const API_BASE_URL = (
  envApiBase !== undefined ? envApiBase : import.meta.env.PROD ? '' : 'http://127.0.0.1:8005'
).replace(/\/+$/, '');
```
* Preserves `http://127.0.0.1:8005` during two-terminal `npm run dev` when `VITE_API_BASE_URL` is unset.
* Uses relative `''` (`/api/...`) automatically in `npm run build` (`PROD === true`) and when `VITE_API_BASE_URL=""`, working seamlessly over `127.0.0.1:8000` and `http://<TAILSCALE_IP>:8000`.

### 4.2 FastAPI Static Mount (`src/jai_api.py`)
At the bottom of `create_jai_app()` (strictly **after** all `/api/*` routes):
* Resolve `dist_dir = settings.frontend_dist_dir.resolve()`.
* If `(dist_dir / "index.html").is_file()`:
  * If `(dist_dir / "assets").is_dir()`, mount `app.mount("/assets", StaticFiles(directory=str(dist_dir / "assets")), name="frontend-assets")`.
  * Register `@app.get("/{full_path:path}", include_in_schema=False)`:
    * If `full_path == "api"` or `full_path.startswith("api/")`: raise `HTTPException(status_code=404, detail="Not Found")`.
    * Resolve `candidate = (dist_dir / full_path).resolve()`. If `full_path` is non-empty, `candidate.is_relative_to(dist_dir)`, and `candidate.is_file()`: return `FileResponse(candidate)`.
    * Otherwise return `FileResponse(dist_dir / "index.html")`.

---

## 5. Web Setup Wizard UI Specification (`frontend/`)

### 5.1 View Routing & Progressive Unlock (`models.ts`, `App.tsx`, `JaiAppBar.tsx`)
1. Extend `AppView` in `frontend/src/models.ts`:
   `export type AppView = 'home' | 'feed' | 'archive' | 'insights' | 'ask' | 'setup';`
2. **First-Run Auto-Open (`App.tsx`):**
   * On initial mount, call `getSetupStatus()`. If `status.needs_setup` (`counts.entries === 0`), set `activeView = 'setup'`.
   * Keep the clean 5-tab center nav bar (`Home`, `Feed`, `Archive`, `Insights`, `Ask`) unchanged. Add:
     * A **"Setup & Import..."** action inside `JaiAppBar.tsx`'s top-right account popover menu so users can open `'setup'` anytime to ingest new Obsidian/PDF files or re-run stages.
     * Whenever `pipeline.state === 'running'` AND `activeView !== 'setup'`, render a slim, non-blocking top status strip right below `JaiAppBar`:
       `Pipeline running: {current_stage} ({completed}/{total}{eta}) — [View Progress]` (clicking switches to `'setup'`; when `pipeline.state` transitions to `'completed'`, refresh `getMeta()` / current view data automatically).

### 5.2 `SetupWizardView.tsx` Layout (MUI v6 + `TOKENS`)
Centered editorial container (`maxWidth: 920`, `mx: 'auto'`, `px: { xs: 2, md: 3 }`, `py: 3.5`) with 4 stacked frosted cards (`TOKENS.cardBg`, `borderRadius: `${TOKENS.cardRadius}px``, `border: 1px solid ${TOKENS.borderHairline}`):

1. **Card 1 — Source Folders & Obsidian Routing:**
   * Header with **"Rescan Folders"** button (`GET /api/setup/scan`).
   * Displays standard 4 folders (`journals`, `therapy`, `books`, `reflections`) + any discovered custom/Obsidian subtopic folders:
     * Status pill: `Ready` (`TOKENS.positiveSoft`/`TOKENS.positive`), `Empty — skipped` (`TOKENS.subtleBg`), `Missing — skipped` (`TOKENS.subtleBg`), or `Skipped` (muted).
     * Format breakdown badges (`PDF: N`, `DOCX: N`, `MD: N`).
     * Compact `Select` (`Journal`, `Therapy`, `Book`, `Reflection`, `Skip — Do not import`) + global `"Unmatched folders default"` selector (`Reflection` | `Skip`). Changes auto-save via `POST /api/setup/config`.
2. **Card 2 — Provider Connectivity, Privacy Boundary & Dry-Run Estimate:**
   * Displays active `LLM_PROVIDER` (`model`) and `EMBED_PROVIDER` (`model`) from `/api/setup/status` (never exposing raw secret keys).
   * If `providers.is_external_cloud_api` is `true`, render an info `Alert` noting that an external OpenAI-compatible API endpoint is configured (governed by that provider's retention policy rather than local Ollama or AWS Bedrock zero-data-retention).
   * **"Test Provider Connection"** button -> `POST /api/setup/test-provider`, rendering pass/fail chips + copyable remediation hint (e.g. `ollama pull nomic-embed-text`) if a check fails.
   * **"Calculate Archive Estimate"** button -> `POST /api/setup/estimate`, showing `New/Updated Entries`, `Already Cached Entries`, `Chunks to Preprocess`, `Estimated Time` (`$0` dry run), and any scanned-PDF/storage `warnings`.
3. **Card 3 — Run Pipeline & Live Telemetry:**
   * Checkboxes for stages (`Ingest`, `Extract Highlights`, `Embeddings`, `Psychological Profile`) + concurrency selector (`1`, `2`, `4`, `8` workers).
   * **"Start Pipeline"** primary navy button (`TOKENS.accentPrimary`) and **"Stop After Current Chunk"** button while running.
   * Polls `GET /api/setup/pipeline/status` every `1500ms` while `state === 'running'`.
   * Renders 4-step horizontal status chips (`Ingest -> Preprocess -> Embed -> Profile`), MUI `LinearProgress` bar, `[completed / total] (percent%)`, `ok / filtered / error` counters, and formatted `ETA`.
4. **Card 4 / Footer Action — Progressive Unlock:**
   * As soon as `counts.entries > 0` (immediately after `Ingest` completes, even while `Preprocess` / `Embed` / `Profile` are still running, or once `state === 'completed'`), enable **"Open JAI Vault ->"** (`onViewChange('home')` + refresh app metadata).

---

## 6. Docker Artifacts (repo root)

1. **`.dockerignore`:**
   Exclude `.git`, `.venv`, `__pycache__`, `.pytest_cache`, `tests`, `site`, `docs`, `demo_data`, `scripts`, `frontend/node_modules`, `frontend/dist`, `data`, `.env`, `*.db`, `*.db-wal`, `*.db-shm`, `*.pyc`.
2. **`Dockerfile`:**
   Implement the 2-stage `node:20-slim` (`frontend/` with `ENV VITE_API_BASE_URL=""` -> `npm ci && npm run build`) + `python:3.12-slim` (`uv sync --frozen --no-dev --extra analytics`, `EXPOSE 8000`, `CMD ["uv", "run", "uvicorn", "src.jai_api:app", "--host", "0.0.0.0", "--port", "8000"]`) blueprint from `docker_dist.md` Section 5.
3. **`docker-compose.yml`:**
   Implement the `jai-vault` service (`"${TAILSCALE_IP:-127.0.0.1}:${JAI_PORT:-8000}:8000"`, `./data/raw:/app/data/raw:ro`, `./data/vault:/app/data/vault`, `host.docker.internal:host-gateway`), optional `ollama` sidecar under `profiles: ["local-llm"]`, and existing `jai-vault-ntfy` under `profiles: ["notifications"]` as specified in `docker_dist.md` Section 3.

---

## 7. Verification Checklist

1. **Backend Unit & API Tests (`uv run pytest` in repo root):**
   * Empty non-existent `vault.db` path auto-initializes cleanly when `create_jai_app(tmp_db)` boots and serves `GET /api/health` + `GET /api/setup/status` (`needs_setup == True`).
   * `GET /api/setup/scan` and `POST /api/setup/config` accurately report missing/empty standard folders, discover Obsidian subtopic folders, persist `ingest_config.json` in `data_dir` (never writing to `raw_dir`), and update `POST /api/setup/estimate` counts when a folder is toggled to `"skip"`.
   * `POST /api/setup/test-provider` handles mocked Ollama online/missing-model/offline responses without leaking secrets or throwing 500s.
   * `POST /api/setup/pipeline/start` runs mocked stages end-to-end, rejects concurrent second starts with `409`, updates progress counters, and honors `POST /api/setup/pipeline/cancel`.
   * Static SPA mount serves `index.html` on `/` and client routes, serves static files under `dist/`, blocks `..` path traversal, and returns JSON `404` for unknown `/api/...` routes.
2. **Frontend Build & Lint (`frontend/`):**
   * `npm run build` (`tsc -b && vite build`) and `npm run lint` succeed with zero errors.
