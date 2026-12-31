# JAI Vault — Personal Knowledge Digest & Analytics

Privacy-first pipeline to ingest **PDF, DOCX, and Obsidian Markdown (`.md`)** archives of personal journals, therapy notes, book notes, and reflections into a restricted local SQLite vault (`vault.db`, `chmod 600`), extract verbatim highlights and longitudinal psychological metadata in a single LLM batch pass (local **Ollama**, **AWS Bedrock ZDR**, or **OpenAI-compatible** endpoints), deliver zero-LLM daily Android digests over Tailscale via self-hosted `ntfy`, and explore multi-year patterns in the **JAI Vault** web app (with a built-in **Web Setup Wizard** and single-container Docker packaging).

---

## 0. Quick Start — Self-Hosted Docker & Web Setup Wizard

Run the entire backend, React UI, and Web Setup Wizard in one container (`127.0.0.1:8000` by default, or `${TAILSCALE_IP}:8000` when set in `.env`):

```bash
cp .env.example .env
chmod 600 .env
mkdir -p data/raw data/vault

# Drop .pdf, .docx, .md files or an entire Obsidian vault into data/raw/
docker compose up -d --build
# Optional profiles:
#   docker compose --profile local-llm up -d --build      # adds containerized Ollama
#   docker compose --profile notifications up -d --build  # adds self-hosted ntfy
```

Open **`http://127.0.0.1:8000`**:
1. **Source Folders & Obsidian Routing:** Automatically detects `journals/`, `therapy/`, `books/`, `reflections/` (skipping missing/empty folders gracefully) plus nested Obsidian vault subtopic folders (ignoring `.obsidian/`, `.trash/`, `Templates/`, `Attachments/`, and `*.excalidraw.md`). Routing overrides are saved to `data/vault/ingest_config.json`—the mounted `/app/data/raw:ro` folder is never modified.
2. **Provider Check & $0 Dry-Run Estimate:** Tests connectivity to `LLM_PROVIDER` (`ollama` | `bedrock` | `openai-compat`) and `EMBED_PROVIDER`, previews new vs. cached entries/chunks, and warns about image-only/scanned PDFs (`< 50` chars/page) or low disk space.
3. **Background Pipeline & Progressive Unlock:** Runs `ingest -> preprocess -> embed -> profile` in the background with live progress, ETA, and safe cancellation. You can open `Home`, `Feed`, `Archive`, and `Ask` as soon as entries finish ingesting.

*(CLI power-user mode remains available via `docker compose exec jai-vault uv run pd-ingest ...` or directly on the host with `uv run`.)*

---

## 1. Operational Architecture & Event Flows

`data/vault.db` (or `data/vault/vault.db` in Docker — SQLite in WAL mode, `chmod 600`) is the single shared state file. There is no message broker or external database daemon. Operationally, the system has **one on-demand batch pipeline** (run via the Web Setup Wizard or CLI) and **two local Tailscale services** (daily Android push/feedback + desktop/browser visual analytics).

```text
================================================================================
FLOW A: INITIAL / ANNUAL ARCHIVE CRUNCH (Web Setup Wizard or CLI — Idempotent)
================================================================================
[Drop PDFs / DOCX / Obsidian .md vault into data/raw/]
        |
        v
  1. uv run pd-ingest
     - Parses .pdf (PyMuPDF), .docx (python-docx), and Obsidian .md vaults
     - Extracts YAML frontmatter, #tags, [[Wikilinks]], & folder breadcrumbs (0 LLM calls)
     - Cleans Obsidian syntax before storage so verbatim quote checks remain exact
     - Upserts edited single-file .md notes in place without duplicating entries
     - Computes 5 zero-LLM linguistic metrics (word_count, I-ratio, hedge_density, temporal_focus)
     - Deduplicates by SHA-256 content_hash; flags sparse/scanned PDFs & header anomalies
        |
        v
  2. uv run pd-preprocess
     - Chunks entries (~400-800 words with overlap), skips chunks already 'ok' in processed_chunks
     - Passes Folder / Author Tags / Linked Notes context in the single chunk prompt (0 extra calls)
     - Calls Ollama, AWS Bedrock Converse (ZDR), or OpenAI-compatible API ONLY on new chunks
     - Verifies quotes verbatim in Python; stores highlights + valence/energy/emotions/entities/loops
        |
        v
  3. uv run pd-embed   (Phase 2 — Semantic Intelligence)
     - Calls local Ollama (nomic-embed-text) or Bedrock Titan ONLY on unembedded entries/highlights
     - Stores L2-normalized float32 vectors in embeddings table
        |
        v
  [vault.db updated in-place; WAL mode makes new rows visible immediately]


================================================================================
FLOW B: UNATTENDED DAILY DIGEST & FEEDBACK LOOP (Zero LLM Cost)
================================================================================
  [systemd user timer: personal-digest.timer @ 08:30 daily]
        |
        v  triggers oneshot service
  uv run pd-digest
     - Selects per source_type (score >= 4, muted = 0, 90-day cooldown)
     - Prioritizes prior-year "On This Day" (MM-DD) matches, else score/boost weighted random
     - Optionally pairs anchor highlight with resonant book_idea (--pair-semantic)
     - POSTs JSON notification to local Docker ntfy (http://$TAILSCALE_IP:8082)
     - Records send in delivery_log
        |
        v  over Tailscale
  [Android ntfy App]
     +-- Tap "Keep"    --> POST http://$TAILSCALE_IP:8081/feedback/{id}/keep
     +-- Tap "Mute"    --> POST http://$TAILSCALE_IP:8081/feedback/{id}/mute
     +-- Tap "Context" --> GET  http://$TAILSCALE_IP:8081/entry/{entry_id}?highlight_id={id}
                                   |
                                   v
                     [Always-on systemd user service: pd-feedback-api (:8081)]
                     - Updates boost_count / muted / delivery_log in vault.db
                     - Renders mobile HTML entry context with <mark> quote highlight
                     - Serves /loops mobile Open-Loop Prediction Ledger


================================================================================
FLOW C: DESKTOP VISUAL EXPLORATION (frontend/ + pd-jai-api)
================================================================================
  [Browser: http://127.0.0.1:8000 (Docker single-port) or http://127.0.0.1:5173 (dev)]
        |
        v
  [Vite/React/MUI/Recharts Frontend in frontend/]
        |  fetches /api/meta, /api/entries, /api/analytics/*, /api/setup/*
        v
  [uv run pd-jai-api (:8005) / uvicorn src.jai_api:app (:8000)] --> Queries vault.db (?mode=ro)
```

---

## 2. One-Time Environment & Security Pre-Flight

All commands below assume working directory is the repository root (`jai-vault/`) unless noted otherwise.

### 2.1 Install Python Environment (`uv`)

```bash
# Core MVP dependencies
uv sync

# Phase 2 dependencies (adds NumPy for embeddings/JAI analytics; use --extra umap if umap-learn is desired)
uv sync --extra analytics
```

### 2.2 Configure `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Find your machine's Tailscale IPv4 address:

```bash
tailscale ip -4
```

Key settings in `.env`:

```ini
# Network binding (defaults to 127.0.0.1 if unset; never use 0.0.0.0)
TAILSCALE_IP=100.x.y.z
FEEDBACK_PORT=8081
NTFY_PORT=8082
NTFY_TOPIC=personal-digest
JAI_PORT=8005
JAI_CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://100.x.y.z:5173

# Pass-1 Batch Preprocessing LLM (ollama | bedrock | openai-compat)
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_CHAT_MODEL=qwen2.5:14b
AWS_REGION=us-east-1
BEDROCK_MODEL_ID=qwen.qwen3-235b-a22b-2507-v1:0
PREPROCESS_WORKERS=4

# Ephemeral Fallback / Local OpenAI-Compatible Endpoint (RunPod vLLM SSH tunnel or external /v1)
OPENAI_COMPAT_BASE_URL=http://127.0.0.1:8000/v1
OPENAI_COMPAT_API_KEY=EMPTY
OPENAI_COMPAT_MODEL=default

# Phase 2 Embeddings (100% local Ollama by default)
EMBED_PROVIDER=ollama
EMBED_BASE_URL=http://127.0.0.1:11434
EMBED_MODEL=nomic-embed-text

# Daily Digest Tuning
DIGEST_MIN_SCORE=4
DIGEST_COOLDOWN_DAYS=90
DIGEST_PER_SOURCE=1
```

### 2.3 AWS Bedrock Privacy Pre-Flight (Before Running `pd-preprocess`)

Verify manually in your AWS account before sending personal archive text to Bedrock:
1. Confirm Bedrock account data retention / prompt training opt-out is active.
2. Confirm **Model Invocation Logging** in the AWS Bedrock console (Settings -> Model invocation logging) is **Disabled** so prompts/responses are never written to CloudWatch Logs or S3.

---

## 3. Runbook A — Initial Archive Crunch (~400 Pages)

### Step 1: Place Documents or Obsidian Vaults in Raw Source Folders

```text
data/raw/
├── journals/       # Optional: *.pdf, *.docx, *.md (dated journal entries)
├── therapy/        # Optional: *.pdf, *.docx, *.md (session notes)
├── books/          # Optional: *.pdf, *.docx, *.md (book notes & highlights)
├── reflections/    # Optional: *.pdf, *.docx, *.md (essays, annual reviews)
└── obsidian/       # Optional: Bind-mounted Obsidian vault (subtopic folders auto-discovered)
```

None of the four standard folders are required to exist; missing or empty folders are skipped gracefully. For Obsidian vaults, `.obsidian/`, `.trash/`, `Templates/`, `Attachments/`, and `*.excalidraw.md` are skipped automatically, and folder-to-`source_type` overrides can be saved in `data/vault/ingest_config.json` (or via the Web Setup Wizard).

### Step 2: Dry-Run PDF Ingestion & Verify Splits ($0 Cost)

Always run `--dry-run --preview-books` first to inspect parsed counts, suspicious unparsed 4-digit year headers, abnormally long (`>3000`-word) merged entries, and detected book titles before writing to SQLite:

```bash
uv run pd-ingest --dry-run --preview-books
```

* If book titles in your PDF appear *after* their bullets vs *before* their bullets and you want to force the grouping direction rather than relying on `auto`:
  ```bash
  uv run pd-ingest --dry-run --preview-books --book-title-position after
  # or: --book-title-position before
  ```

Once the dry-run report looks clean, commit entries and behavioral telemetry to `data/vault.db`:

```bash
uv run pd-ingest
```

*(Re-run audit anytime without touching PDFs via `uv run pd-ingest --audit-only`.)*

### Step 3: Batch LLM Highlight & Metadata Extraction (`pd-preprocess`)

1. **Estimate chunk & token volume ($0 cost):**
   ```bash
   uv run pd-preprocess --dry-run
   ```
2. **Smoke-test on 5 entries first:**
   ```bash
   uv run pd-preprocess --limit-entries 5
   ```
   Inspect a few extracted rows to confirm quote quality and metadata:
   ```bash
   sqlite3 data/vault.db "SELECT id, score, category, valence, energy, substr(quote, 1, 80) FROM highlights LIMIT 10;"
   ```
3. **Run the full archive batch:**
   ```bash
   uv run pd-preprocess
   ```
   *(Progress is checkpointed after every single chunk in `processed_chunks`. Safe to interrupt with `Ctrl+C` and resume later.)*

### Step 4 (Optional): Retry Any `content_filtered` Chunks via Unfiltered Fallback

At the end of `pd-preprocess`, check if any chunks were refused by Bedrock guardrails/filters:

```bash
sqlite3 data/vault.db "SELECT status, COUNT(*) FROM processed_chunks GROUP BY status;"
```

If `content_filtered > 0` and you want those chunks processed via an ephemeral RunPod vLLM pod (SSH-tunneled to `127.0.0.1:8000`) or local Ollama (`http://127.0.0.1:11434/v1`):

```bash
OPENAI_COMPAT_BASE_URL="http://127.0.0.1:8000/v1" \
  uv run pd-preprocess --retry-filtered --provider openai-compat --model "<vllm-model-name>"
```

*(Security reminder: if using an ephemeral RunPod pod, terminate **both** the pod and its disk volume immediately after `--retry-filtered` finishes.)*

### Step 5 (Phase 2): Generate Local Vector Embeddings (`pd-embed`)

Ensure local Ollama is running with `nomic-embed-text`:

```bash
ollama pull nomic-embed-text
uv run pd-embed
```

Preview detected 6-to-24-month recurring mental/life loops directly in the terminal:

```bash
uv run pd-embed --show-loops --min-similarity 0.85
```

---

## 4. Runbook B — Daily Android Push & Tailscale Feedback Services

### Step 1: Start Self-Hosted `ntfy` (Docker)

```bash
docker compose up -d
docker compose ps
```

*(Verify it is bound strictly to `<TAILSCALE_IP>:8082`, never `0.0.0.0:8082`.)*

### Step 2: Configure the Android `ntfy` App

1. Connect your Android phone to Tailscale.
2. Open the **ntfy** Android app -> **Settings** -> **Default server** (or specify server per subscription): `http://<TAILSCALE_IP>:8082`.
3. Tap **+** to subscribe to topic `personal-digest` (with **Instant delivery** enabled so `ntfy` holds a direct Tailscale connection without Google/Firebase relays).

### Step 3: Start the Tailscale Feedback/Context API & Send a Test Digest

Preview what today's digest payload looks like without sending or burning cooldowns:

```bash
uv run pd-digest --dry-run
```

Enable persistent `systemd --user` units so `pd-feedback-api` runs continuously and `pd-digest` fires every morning at 08:30:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/feedback-api.service deploy/personal-digest.service deploy/personal-digest.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now feedback-api.service personal-digest.timer

# Optional: allow user timers/services to run even when logged out of desktop/SSH
loginctl enable-linger "$USER"
```

Trigger one immediate live push to test **Keep**, **Mute**, and **Context** buttons on your phone:

```bash
uv run pd-digest
# Or with Phase 2 cross-source book pairing enabled:
uv run pd-digest --pair-semantic
```

Useful `systemd` status commands:

```bash
systemctl --user status feedback-api.service
systemctl --user list-timers --all | grep personal-digest
journalctl --user -u personal-digest.service -n 50 --no-pager
journalctl --user -u feedback-api.service -f
```

---

## 5. Runbook C — Launching the JAI Vault Webapp (`frontend/`)

The JAI dashboard runs on demand (no Postgres required; it reads `data/vault.db` directly via `pd-jai-api`).

### Terminal 1 — Start the Analytics API (`:8005`)

```bash
# From the repository root:
uv run pd-jai-api
```

### Terminal 2 — Start the React/Recharts Frontend (`:5173`)

```bash
cd frontend
npm install   # first time only

# Local browser on the same machine:
VITE_API_BASE_URL="http://127.0.0.1:8005" npm run dev -- --host 127.0.0.1

# Or accessible from another device over Tailscale:
VITE_API_BASE_URL="http://<TAILSCALE_IP>:8005" npm run dev -- --host <TAILSCALE_IP>
```

Open `http://127.0.0.1:5173` (or `http://<TAILSCALE_IP>:5173`):
* **Tab 1 (Archive & Mood Overview):** Date-range slider, `Journal / Therapy / Book` filter, FTS5 full-text search, **Discount Sarcasm** toggle, positive/negative valence & energy timeline, top Tag/Category/Emotion drivers, virtualized entry/highlight explorer, and `Spacebar` random entry explorer.
* **Tab 2 (People, Psychology & Linguistic Telemetry):** Monthly entity/people influence bubble chart (`PersonChart`), quarterly `locus_of_control` (`internal` vs `external`) and emotion stacked area charts, plus zero-LLM `pronoun_i_ratio` and `hedge_density` trendlines.
* **Tab 3 (Heatmap, Semantic Life Map & Open Loops):** GitHub-style daily activity/valence/energy calendar heatmap, 2D embedding scatter map + 6-24 month recurring loops, and interactive Open-Loop outcome resolution.

---

## 6. Runbook D — Open Loop & Prediction Ledger (`pd-loops`)

Review past worries, pending decisions, and predictions (`is_open_loop = 1`) once at least 90 days have elapsed:

```bash
# List matured (>=90 days old) unresolved worries/predictions
uv run pd-loops list --min-age-days 90 --status unresolved

# View reality-testing calibration stats (e.g., how many worries never happened)
uv run pd-loops stats

# Resolve a specific highlight from the CLI
uv run pd-loops resolve <HIGHLIGHT_ID> --outcome never_happened --notes "Turned out completely fine"

# Or review interactively in a mobile/desktop browser over Tailscale:
# http://<TAILSCALE_IP>:8081/loops
```

---

## 7. Runbook E — Annual Archive Dump (Adding Another Year of PDFs)

When you export a new batch of journals, therapy notes, or updated book notes a year later, drop the new PDFs into `data/raw/{journals,therapy,books}/` and run:

```bash
# 1. Verify new PDF splits & book titles at $0 cost
uv run pd-ingest --dry-run --preview-books

# 2. Ingest new entries (existing SHA-256 entry hashes are skipped automatically)
uv run pd-ingest

# 3. Extract highlights ONLY for new chunks (already-processed chunk hashes are skipped)
uv run pd-preprocess

# 4. Backfill embeddings ONLY for new entries/highlights
uv run pd-embed
```

*Because SQLite runs in WAL mode, `feedback-api.service` and `pd-jai-api` pick up the newly added year immediately with zero downtime or restarts.*

---

## 8. Backup & Quick Maintenance Cheat Sheet

```bash
# Online-safe SQLite backup (safe while feedback-api is running)
sqlite3 data/vault.db ".backup 'data/vault_$(date +%Y%m%d).db'"
chmod 600 data/vault_*.db

# Archive summary counts by source_type
sqlite3 data/vault.db "SELECT source_type, COUNT(*), SUM(word_count) FROM entries GROUP BY source_type;"

# Highlight distribution by category and score
sqlite3 data/vault.db "SELECT category, score, COUNT(*) FROM highlights WHERE muted = 0 GROUP BY category, score ORDER BY category, score DESC;"

# Re-try any chunks that hit transient network/JSON errors during preprocessing
uv run pd-preprocess --retry-errors

# Recompute zero-LLM behavioral telemetry across all entries
uv run pd-ingest --backfill-telemetry
```
