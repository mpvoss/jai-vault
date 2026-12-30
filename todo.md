Personal Digest & JAI Vault — Post-Preprocess Todo

Update checkboxes ([x]) and fill in notes/counts as each step completes.

0. Current Step: pd-preprocess

[x] Full pd-preprocess run finished across all chunks

- Entries scanned: `1,198`, Chunks processed: `1,525` (`1,524 ok` / `0` filtered / `0` errors)
- Highlights saved: `6,980` (`insight: 3,587`, `pattern: 1,342`, `goal: 1,220`, `funny: 641`, `book_idea: 190`)
- Scores: `3: 1,406`, `4: 3,912`, `5: 1,662`
- Sarcasm: `0: 6,156`, `1: 824` (`11.8%`)

1. Audit Extraction Results

[x] Run final status / category / score / sarcasm distribution check on data/vault.db (backup: `data/backups/vault_20261230_082043.db`, `9.0M`, mode `600`)

[x] Re-run any content_filtered or error chunks (--retry-filtered / --retry-errors) — none needed (`0` filtered, `0` errors)

[x] (Optional quick win) Strip recurring template prefixes before telemetry and embeddings (`strip_template_prefixes` in `src/embeddings.py`, non-mutating)

[ ] (Optional quick win) Add lightweight entity_aliases mapping table before entity valence stats — Deferred until Insights entity stats are wired.

sqlite3 -header -column data/vault.db "
SELECT '--- STATUS ---' AS check_type, status AS label, COUNT(*) AS cnt FROM processed_chunks GROUP BY status
UNION ALL
SELECT '--- CATEGORY ---', category, COUNT(*) FROM highlights GROUP BY category
UNION ALL
SELECT '--- SCORE ---', CAST(score AS TEXT), COUNT(*) FROM highlights GROUP BY score
UNION ALL
SELECT '--- SARCASM ---', CAST(sarcasm_flag AS TEXT), COUNT(*) FROM highlights GROUP BY sarcasm_flag;
"


2. Compute Embeddings (pd-embed)

[x] Run pd-embed to generate vector embeddings for entries and highlights (`bedrock / amazon.titan-embed-text-v2:0`, stored as `bedrock:amazon.titan-embed-text-v2:0`, `1024` dims, `workers=2`, `min_interval=0.08s`, `0` errors)

[x] Verify embeddings count matches indexed entries/highlights (`1,198 / 1,198` entries, `6,980 / 6,980` highlights = `8,178` total)

[x] Confirm semantic search / recurring loop detection (cosine >= 0.85) and cross-source pairing work (`5` recurring loops detected at `>= 0.85`; note: Titan v2 journal↔book pairing scores ~`0.25–0.40`, lower than the `0.72` default tuned for `nomic-embed-text` — tune `min_similarity` before enabling `--pair-semantic`, and note `EMBED_MODEL=bedrock:amazon.titan-embed-text-v2:0` in `.env` for `pd-digest`)

3. Run Profile Agent (pd-profile)

[x] Run all 8 analytical lenses over vault.db (read-only `?mode=ro`, all 8 status=`ok`, anti-sycophancy `insufficient_signal` exit hatch implemented)

[x] Core Spectrums (`core_spectrums_report.json` — 4 spectrums with mean, range band, supporting + counter receipts)

[x] Big Five (OCEAN) facets (`ocean_report.json` — O:85, C:65, E:40, A:70, N:75 with confidence badges & 2 facets each)

[x] Cross-Source Deltas (Journal vs. Book vs. Therapy vs. Reflection) (`cross_source_deltas_report.json` — 5 dimensions)

[x] Lens 7: blind_spots_and_friction (Hard Truths + dated receipts + steelman_counter) (`blind_spots_report.json` — 5 items, all 3/3 dated receipts + `steelman_counter`)

[x] Lens 8: unnoticed_strengths (Unnoticed Strengths & Growth + dated receipts + reality_check) (`unnoticed_strengths_report.json` — 3 items, all 3/3 dated receipts + `reality_check`)

[x] Run final narrative synthesis pass (profile_summary — 2–3 paragraph plain-English profile)

[x] Generate data/profile/dossier.json and data/profile/dossier.html (`dossier.json` `117K`, `dossier.html` `284K`)

[ ] Spot-check dossier against known entries to confirm tone and accuracy

4. Backend / API Endpoints (src/api.py or equivalent)

[x] Confirm/add GET /api/feed (`src/jai_api.py` — `seed`, `offset`, `limit`, `category`, `discount_sarcasm`, `exclude_seen`, `session_ts`)

Query params: seed, offset, limit, category, discount_sarcasm, exclude_seen

Returns: { seed, has_more, items: [...] }

[x] Confirm/add POST /api/feedback (`src/jai_api.py` — `like` / `skip` / `seen` with 90-day `delivery_log` cooldown)

Body: { highlight_id, action: "like" | "skip" | "seen" }

Persists seen_at / cooldown window (e.g., 90 days) in SQLite

[x] Confirm/add GET /api/insights/dossier (`src/jai_api.py` — returns `profile_summary`, `mirrors`, `core_spectrums`, `ocean_profile`, `cross_source_deltas`, `temporal_evolution`, `recurring_loops`, `entity_valence`, and playbook)

Returns profile_summary, mirrors, spectrums, OCEAN, and playbook

5. Ship & Verify JAI Vault Frontend

[x] Strictly single-line top navbar (Home, Feed, Archive, Insights | icon-only Random | compact search with quick jumps | avatar menu with Discount sarcasm toggle + active dot)

[x] Home: Remove top Daily Pulse banner; open directly on horizontally scrollable category carousels (Insights, Patterns, Goals, etc.) + Valence/Energy sparkline + Open Loops + Browse by Source

[x] Feed: Centered endless scroll stream with Reseed, category filter pills (All, Insight, Pattern, Goal, Funny, Book idea), Like, Mark seen, Load more, empty-state note when Discount sarcasm hides rows, and Read full entry → drawer

[x] Archive & Insights: Wire real data from vault.db and dossier.json (including gated Reveal Hard Truths toggle on Mirrors)

[x] Verify npm run build succeeds with zero TypeScript errors

6. Daily Automation

[ ] Verify pd-digest systemd timer runs cleanly with zero LLM tokens
- Note: `.env` updated to `EMBED_PROVIDER=bedrock` / `EMBED_MODEL=bedrock:amazon.titan-embed-text-v2:0`. Tune `--pair-semantic` threshold (`~0.28–0.35`) for Titan v2 when enabling cross-source pairing.
