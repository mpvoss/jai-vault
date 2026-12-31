# JAI Vault (`~/projects/jai-vault`) — Distribution & Multi-Format Ingestion Roadmap

This directory contains self-contained implementation specifications for self-hosted Docker packaging, the v1 Web Setup Wizard, and general-purpose Obsidian/Markdown vault ingestion in this repository.

*(Important repo note: `docs/` and `site/` in this repository power the GitHub Pages product marketing site — keep engineering specifications in `specs/` and exclude `site/`, `docs/`, `demo_data/`, and `scripts/` from the runtime Docker build context via `.dockerignore`.)*

---

## Implementation Order & Status

| Order | Spec | Scope & Target Agent(s) | Status |
| --- | --- | --- | --- |
| 1 | `specs/01-obsidian-markdown-ingestion.md` | **Obsidian & Markdown Ingestion + Deterministic Directory Scanner** (`backend`, minor `EntryReaderDrawer` tag pill for `ui`): `.md` frontmatter/`#tag`/`[[wikilink]]` parsing & prose cleanup (preserving `verify_verbatim()`), `scan_raw_sources()`, `ingest_config.json`, scanned-PDF detection, single-file `.md` upsert, `entry_tags_json`/`entry_links_json` columns, and zero-extra-LLM folder/tag context headers in `preprocess.py` + `embeddings.py` + `jai_api.py`. | Ready for Implementation |
| 2 | `specs/02-docker-wizard-and-packaging.md` | **Multi-Stage Docker, Background Pipeline API & Web Setup Wizard v1** (`backend` + `ui`): `src/setup_pipeline.py` (`/api/setup/*`), `LLM_PROVIDER=ollama` routing, fresh-volume `vault.db` auto-init, single-port SPA static serving on `src/jai_api.py`, `SetupWizardView.tsx` with progressive unlock, `Dockerfile`, `.dockerignore`, and `docker-compose.yml` (`jai-vault` core + optional `local-llm` and `notifications` profiles). | Ready for Implementation |

---

## Guardrails for Implementation Agents in `~/projects/jai-vault`

* **No Cloud / Infrastructure CLI Execution:** Never run `aws ...` or `terraform ...` commands, and mock all external LLM/HTTP calls in `pytest`.
* **No Git Push:** Never run `git push` unless explicitly requested by the user.
* **Network Binding Safety:** Default host Docker ports to `${TAILSCALE_IP:-127.0.0.1}` (never `0.0.0.0` on the host).
* **Data Privacy:** Never log personal archive text at `INFO` level, enforce `0600` permissions on `vault.db`, and exclude `data/`, `.env`, and `*.db*` in `.dockerignore`.
