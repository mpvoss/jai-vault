# Specification 01 — General-Purpose Obsidian & Markdown Ingestion, Deterministic Folder Discovery, and Tag/Wikilink Pipeline Bridge

* **Workspace Root:** `.` (repository root)
* **Source Brief:** `docker_dist.md` (Section 2)
* **Target Agents:**
  1. **`backend` (Primary):** Extend `src/db.py`, `src/ingest.py`, `src/preprocess.py`, `src/embeddings.py`, and `src/jai_api.py` with offline `pytest` coverage in `tests/test_obsidian_ingest.py` (**zero extra LLM calls, zero new Python packages**).
  2. **`ui` / `frontend` (Minor ~15-line polish, can be bundled with Spec 02):** Display optional `entry_tags` pills in `frontend/src/components/EntryReaderDrawer.tsx`.

---

## 1. Objective & Core Design Invariants

Enable `jai-vault` to ingest **Markdown (`.md`) and full Obsidian vaults** alongside `.pdf` and `.docx` files—extracting YAML frontmatter, `#tags` (including hierarchical `#topic/subtopic`), `[[Wikilinks]]`, and subtopic folder context into the existing analytics, RAG, embedding, and dossier pipeline **without rebuilding downstream modules or adding extra LLM passes**.

### Strict Invariants
1. **Zero Extra LLM Calls:**
   * Directory exploration, folder-to-`source_type` inference, frontmatter/tag/wikilink parsing, and prose normalization are **100% deterministic Python** (`0` LLM calls during discovery and `pd-ingest`).
   * `pd-preprocess` makes the **exact same 1 LLM call per 400–800 word chunk** as PDF/DOCX entries. Folder path context, `Author Tags`, and `Linked Notes` are passed as a compact metadata header on that single chunk prompt.
2. **Existing `chunk_hash` Cache Preservation:**
   * Keep `compute_chunk_hash(source_type, chunk_text)` in `src/db.py` **unchanged** (do NOT hash the prompt header). Existing `processed_chunks` rows in `vault.db` (and `demo_data/vault.db`) MUST remain valid.
3. **Read-Only Raw Directory Compatibility:**
   * Never write config or state files inside `settings.raw_dir` (mounted `:ro` in Docker). Folder-routing overrides live in `settings.data_dir / "ingest_config.json"` (i.e. `/app/data/vault/ingest_config.json`).
4. **Zero New Dependencies & Never Touch `docs/` or `site/`:**
   * Implement Obsidian frontmatter and markdown cleaning using Python stdlib (`re`, `json`, `dataclasses`, `pathlib`) + `python-dateutil` already in `pyproject.toml`. (Real Obsidian frontmatter frequently contains unquoted `[[Wikilinks]]` and `- #tags` that fail strict `yaml.safe_load`.)
   * Do not modify `site/` or `docs/` (which serve the GitHub Pages product site).

---

## 2. SQLite Schema Extension & Markdown Upsert (`src/db.py`)

### 2.1 Additive Columns on `entries`
Add two JSON-list text columns to `entries` (defaulting to `'[]'`):
* `entry_tags_json TEXT NOT NULL DEFAULT '[]'` — normalized lowercase tags extracted from frontmatter `tags` and inline `#tags` (e.g. `'["career/burnout", "anxiety"]'`).
* `entry_links_json TEXT NOT NULL DEFAULT '[]'` — deduplicated `[[Wikilink]]` note targets (e.g. `'["Valeria", "CAM Project"]'`).

**Migration rule (`init_db`):**
* Include both columns in `SCHEMA_SQL`, `_ENTRIES_COLUMNS`, and `_ENTRIES_NEW_TABLE_SQL`.
* Add an idempotent `_migrate_entries_obsidian_columns(conn: sqlite3.Connection) -> None` called in `init_db()` after `_migrate_entries_source_type_check(conn)`:
  * Inspect `{row["name"] for row in conn.execute("PRAGMA table_info(entries)").fetchall()}`.
  * If `"entry_tags_json"` is missing: `conn.execute("ALTER TABLE entries ADD COLUMN entry_tags_json TEXT NOT NULL DEFAULT '[]'")`.
  * If `"entry_links_json"` is missing: `conn.execute("ALTER TABLE entries ADD COLUMN entry_links_json TEXT NOT NULL DEFAULT '[]'")`.
* Extend `insert_entry_if_new(...)` with keyword-only parameters `entry_tags: Sequence[str] | str = ()` and `entry_links: Sequence[str] | str = ()` (serialized via `json.dumps(list(...))` when not already a `str`, defaulting to `'[]'`).

### 2.2 In-Place Upsert for Single-Entry `.md` Files (`upsert_single_file_entry`)
Unlike annual PDF exports, live Obsidian `.md` notes get edited over time. Add a helper in `src/db.py`:

```python
def upsert_single_file_entry(
    conn: sqlite3.Connection,
    *,
    source_type: str,
    source_file: str,
    entry_date: str | None,
    title: str | None,
    content: str,
    word_count: int | None = None,
    entry_year_month: str | None = None,
    pronoun_i_ratio: float | None = None,
    hedge_density: float | None = None,
    temporal_focus: str | None = None,
    entry_tags: Sequence[str] = (),
    entry_links: Sequence[str] = (),
    active_chunk_hashes: Sequence[str] = (),
    quote_verifier: Callable[[str, str], bool] | None = None,
) -> tuple[int, Literal["inserted", "updated", "unchanged"]]:
```

Behavior inside a transaction:
1. Compute `content_hash = compute_entry_hash(source_type, entry_date, title, content)`, `tags_json = json.dumps(list(entry_tags))`, `links_json = json.dumps(list(entry_links))`.
2. Query `SELECT id, content_hash, entry_tags_json, entry_links_json FROM entries WHERE source_file = ? ORDER BY id ASC`.
3. If **0 rows** match `source_file`: check if `content_hash` already exists (`SELECT id FROM entries WHERE content_hash = ?`); if so return `(id, "unchanged")`, else `INSERT` and return `(new_id, "inserted")`.
4. If **1 row** matches `source_file`:
   * If `row["content_hash"] == content_hash` and `row["entry_tags_json"] == tags_json` and `row["entry_links_json"] == links_json`: return `(row["id"], "unchanged")`.
   * Otherwise (`"updated"`):
     * `UPDATE entries SET source_type=?, entry_date=?, title=?, content=?, content_hash=?, word_count=?, entry_year_month=?, pronoun_i_ratio=?, hedge_density=?, temporal_focus=?, entry_tags_json=?, entry_links_json=? WHERE id=?` (existing `entries_au` trigger updates `entries_fts` automatically).
     * Delete stale entry embeddings: `DELETE FROM embeddings WHERE target_type = 'entry' AND target_id = ?`.
     * Prune invalidated chunk checkpoints: if `active_chunk_hashes` is non-empty, delete rows in `processed_chunks` for `entry_id` whose `chunk_hash` is NOT in `active_chunk_hashes` (or all rows for `entry_id` if `active_chunk_hashes` is empty).
     * Prune highlights on `entry_id` whose `quote` no longer passes `quote_verifier(quote, content)` (when provided, e.g. `lambda q, c: verify_verbatim(q, c)[0]`), and delete `embeddings` where `target_type = 'highlight'` for any deleted highlight IDs. Surviving highlights retain their `id`, `boost_count`, `muted`, and `open_loop_outcomes`.
     * Return `(row["id"], "updated")`.
5. If **>1 rows** match `source_file` (multi-date running log): fall back to `insert_entry_if_new`.

*(Track `entries_updated: int = 0` on `SourceStats` in `src/ingest.py` and include `updated={s.entries_updated}` in `format_audit_report`.)*

---

## 3. Zero-LLM Directory Discovery, Configurable Routing & Scanned-PDF Detection (`src/ingest.py`)

### 3.1 Supported Extensions & Ignored Paths
* Update `SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx", ".md"})`.
* Exclude filenames starting with `"~$"` or `"."`, and exclude `*.excalidraw.md` (Obsidian Excalidraw drawings).
* **Hard-ignored directory names** (case-insensitive, never traversed):
  ```python
  HARD_IGNORED_DIRS = frozenset({
      ".obsidian", ".trash", ".git", ".github", ".vscode",
      "node_modules", "__pycache__", ".smart-connections", ".makemd", ".space",
  })
  ```
* **Soft-skipped directory names** (discovered by scanner with default `inferred_source_type = "skip"`, overridable by user in `ingest_config.json`):
  ```python
  SOFT_SKIPPED_DIRS = frozenset({
      "templates", "template", "attachments", "attachment",
      "assets", "images", "img", "media", "files",
      "excalidraw", "canvas", "archive", "archives",
  })
  ```

### 3.2 Routing Config File (`ingest_config.json`)
Located at `config_path = settings.data_dir / "ingest_config.json"` (optional; if absent, defaults apply):
```json
{
  "version": 1,
  "default_unmatched": "reflection",
  "folder_overrides": {
    "obsidian/Daily Notes": "journal",
    "obsidian/Reading": "book",
    "obsidian/Work Wiki": "skip"
  }
}
```
* Valid `default_unmatched`: `"reflection" | "journal" | "therapy" | "book" | "skip"` (default `"reflection"`).
* Valid override values in `folder_overrides` (keys are POSIX relative paths under `raw_dir`, normalized without leading/trailing slashes): `"journal" | "therapy" | "book" | "reflection" | "skip"`.
* Provide `load_ingest_config(config_path: Path | None) -> IngestConfig` and `save_ingest_config(config_path: Path, config: IngestConfig) -> None`.

### 3.3 Directory Scanner (`scan_raw_sources`)
Used by both `ingest_directory()` and Spec 02's Web Setup Wizard Step 1:

```python
@dataclass(frozen=True)
class DiscoveredFolder:
    rel_path: str                                         # e.g. "journals", "obsidian/Daily Notes"
    is_standard: bool                                     # True for journals, therapy, books, reflections
    status: Literal["ready", "empty", "missing"]
    file_counts: dict[str, int]                           # {"pdf": 0, "docx": 0, "md": 42}
    total_files: int
    inferred_source_type: Literal["journal", "therapy", "book", "reflection", "skip"]
    effective_source_type: Literal["journal", "therapy", "book", "reflection", "skip"]
    override_active: bool
    reason: str                                           # Short deterministic explanation for UI tooltip
```

Discovery rules (`scan_raw_sources(raw_dir: Path, config: IngestConfig | None = None) -> list[DiscoveredFolder]`):
1. **Standard 4 folders (`journals`, `therapy`, `books`, `reflections`):**
   * Always appear first in canonical order, even if `missing` or `empty`, so the Setup Wizard always reports their status.
2. **Additional / Obsidian folders in `raw_dir`:**
   * For any other non-ignored top-level directory `D` under `raw_dir` (e.g. `raw/obsidian/`, `raw/MyVault/`, `raw/Career/`):
     * If `D` contains `.obsidian` OR contains subdirectories with supported files (vault-container pattern), expose each immediate non-ignored subdirectory `D/<subtopic>` as its own `DiscoveredFolder` (counting files recursively inside `D/<subtopic>`), plus `D` itself ONLY if `D` has supported files sitting directly at depth 0 of `D`.
     * Otherwise expose `D` as a single `DiscoveredFolder`.
   * Also check if supported files sit directly in `raw_dir` root (`rel_path="."`, exposed only if `total_files > 0`).
3. **Deterministic `inferred_source_type` heuristic (zero LLM calls):**
   * Standard 4 folders -> `"journal"`, `"therapy"`, `"book"`, `"reflection"`.
   * Leaf folder name (or any ancestor segment) in `SOFT_SKIPPED_DIRS` -> `"skip"` (`reason="template/attachment folder name"`).
   * Leaf folder name matches `\b(therapy|therapist|counseling|sessions?)\b` -> `"therapy"`.
   * Leaf folder name matches `\b(books?|readwise|kindle|reading|literature)\b` -> `"book"`.
   * Leaf folder name matches `\b(journals?|daily|diary|dailies|daybook)\b` -> `"journal"`.
   * Date-filename heuristic: if `>= 60%` of `.md` files (with at least 2 `.md` files) have filenames starting with a date (`^\d{4}[-_.]?\d{2}[-_.]?\d{2}\b`) -> `"journal"` (`reason="date-named markdown notes"`).
   * Fallback -> `config.default_unmatched` (`"reflection"` by default).
4. `effective_source_type` equals `config.folder_overrides.get(rel_path, inferred_source_type)`.
5. **Scanned / Image-Only PDF Anomaly Tracking (`IngestReport.sparse_pdfs`):**
   * During `ingest_directory()` (including `dry_run=True`), when parsing any `.pdf` file with `>= 1` page whose extracted text averages `< 50` non-whitespace characters per page, append `(rel_path, page_count, avg_chars_per_page)` to `report.sparse_pdfs: list[tuple[str, int, float]]` and surface it in `format_audit_report` (and Spec 02's `/api/setup/estimate` `warnings`) so users with scanned non-OCR PDFs get an immediate actionable warning.

---

## 4. Obsidian & Markdown Parsing Specification (`src/ingest.py`)

### 4.1 Resilient Obsidian Frontmatter Parser (`parse_obsidian_frontmatter`)
If a `.md` file starts (after UTF-8 BOM removal) with `---\n` (or `---\r\n`) followed by a closing `\n---` line within the first 200 lines:
* Parse key-value pairs and indented `- item` lists line-by-line without crashing on unquoted Obsidian syntax:
  * **`tags` / `tag`:** Accept flow arrays (`tags: [career/burnout, #anxiety]`), comma/space strings (`tags: career, anxiety`), or indented block lists (`tags:\n  - #career/burnout\n  - anxiety`). Strip surrounding quotes and leading `#`, lowercase, collapse whitespace inside tags to `-`, discard empty strings.
  * **`date` / `journal_date` / `created`:** Extract leading `YYYY-MM-DD` (or pass through `parse_date_header`); accept only valid calendar dates in `2010..2027`.
  * **`title`:** Clean scalar string (strip quotes and `[[...]]` brackets if present).
  * **`author` / `authors`:** Clean scalar/first list item (strip `[[Target|Alias]]` -> `Alias` or `[[Target]]` -> `Target`).
  * **`source_type` / `type` / `category`:** Lowercase scalar; map `"journal" | "daily"` -> `"journal"`, `"therapy"` -> `"therapy"`, `"book" | "books" | "reading" | "literature"` -> `"book"`, `"reflection" | "essay" | "note"` -> `"reflection"`, `"skip" | "template"` -> `"skip"`.
  * **Any frontmatter `[[Wikilinks]]`** (in `author`, `related`, `people`, `project`, etc.): harvest link targets into `frontmatter_links`.
* Strip the entire `--- ... ---` frontmatter block from the body text.

### 4.2 Inline `#tags` and `[[Wikilinks]]` Harvesting + Prose Normalization
On the remaining Markdown body:
1. **Strip comments & dynamic plugin blocks first:**
   * Remove Obsidian comments `%%...%%` (DOTALL, non-greedy).
   * Remove fenced plugin query blocks ```` ```(?:dataview|dataviewjs|templater|tasks|meta-bind)\b.*?``` ```` (DOTALL, case-insensitive).
2. **Protect code spans during tag/link harvesting:**
   * Mask remaining fenced code blocks (`` ```...``` ``) and inline code (`` `[^`\n]+` ``) so code tokens like `#include`, `#FAFAF9`, or `a[[0]]` are untouched.
3. **Harvest & clean embeds and wikilinks:**
   * Binary/non-prose embeds `![[target]]` where target (before `|` or `#`) has extension in `{.png, .jpg, .jpeg, .gif, .webp, .svg, .bmp, .pdf, .mp3, .m4a, .wav, .ogg, .mp4, .mov, .webm, .canvas, .excalidraw}` -> remove entirely.
   * Note embeds `![[Note#Heading|Alias]]` or `![[Note]]` -> harvest `Note` basename into `links`, replace with `Alias` (or `Note` basename).
   * Standard wikilinks `[[Target#Heading|Alias]]` / `[[Target|Alias]]` / `[[Target#Heading]]` / `[[Target]]`:
     * Let `base_target` be `Target` stripped of `#...` / `^...` anchors and directory prefix (`People/Valeria` -> `Valeria`). If non-empty and not a date-only string (`^\d{4}-\d{2}-\d{2}$`), add `base_target` to `links` (deduplicated case-insensitively, preserving first-seen casing, max 25).
     * Replace in prose with `Alias.strip()` if `|` is present, else `base_target`.
4. **Harvest & clean inline `#tags`:**
   * Match `(?:^|(?<=\s))#(?!#)[A-Za-z][A-Za-z0-9_/-]{0,63}`. Markdown headings (`# Heading`) have whitespace after `#` and are NOT matched.
   * Add lowercased tag (without `#`) to `tags` (deduplicated, preserving order alongside frontmatter tags, max 25).
   * If a line consists *solely* of optional `tags:` label + `#tag` tokens and whitespace (e.g. `Tags: #journal #work/cam`), remove the line completely so metadata lines do not pollute prose.
   * Otherwise (mid-sentence tag like `felt #anxious about the launch`), strip only the `#` character (`felt anxious about the launch`) so prose reads naturally and passes `verify_verbatim()`.
5. **Normalize callouts & checkboxes:**
   * Convert Obsidian callout headers `^(\s*>\s*)\[!([A-Za-z0-9_-]+)\][+-]?\s*(.*)$` -> `r"\1" + (f"{kind.capitalize()}: {rest}" if rest else f"{kind.capitalize()}:")`.
   * Convert task checkboxes `^(\s*[-*+]\s+)\[[ xX/-]\]\s+` -> `r"\1"`.
   * Run existing `clean_text()`.

### 4.3 Date Header Extension & Entry Splitting Rules for `.md`
1. **Markdown-aware `parse_date_header(line)`:**
   * Before checking length and `_DATE_PATTERNS`, strip optional leading Markdown heading hashes `^#{1,6}\s+` and outer bold/italic wrappers (`**...**`, `__...__`). (Ensure existing PDF/DOCX `test_ingest.py` tests remain 100% green.)
2. **Per-file `source_type` override:**
   * Start with the folder's `effective_source_type`.
   * If frontmatter specifies a valid `source_type` (`journal | therapy | book | reflection | skip`), it overrides the folder default. If `"skip"`, skip the file.
   * Else if the file is outside the 4 standard folders and has tag `therapy` -> `"therapy"`, `book`/`books`/`readwise` -> `"book"`, `journal`/`daily` -> `"journal"`.
3. **Granularity by resolved `source_type`:**
   * **`journal` or `therapy`:**
     * Count lines in the cleaned body where `parse_date_header(line) is not None`.
     * If **`>= 2` date headers** exist: split via `_parse_dated_pages([(1, raw_body)], ...)` (propagating frontmatter tags + section-specific inline tags/links to each split `ParsedEntry`, ingested via `insert_entry_if_new`).
     * Else (**single-entry note**, `is_single_file=True`):
       * `entry_date` priority: (1) frontmatter date, (2) filename prefix/stem date (`YYYY-MM-DD`, `YYYY_MM_DD`, `YYYYMMDD`), (3) single top line matching `parse_date_header` (stripping that date header line from `content` if consumed). **Never** use filesystem `mtime`.
       * `title`: frontmatter `title`, else leading `# H1` heading (if not a date), else `file_path.stem` (set `title = None` if `source_type == "journal"` and `file_path.stem` is just the date `entry_date`, matching existing dated journal convention).
   * **`book` (`is_single_file=True`):**
     * **1 `.md` file = 1 book entry** (do NOT run `_group_book_lines`, which would split `## Chapter` headings into separate books).
     * `title`: frontmatter `title` (appending `f" — {author}"` if frontmatter `author` exists and is not already in `title`), else top `# H1`, else `file_path.stem`. `entry_date`: frontmatter `date` if present, else `None`.
   * **`reflection` (`is_single_file=True`):**
     * **1 `.md` file = 1 reflection entry**.
     * `title`: frontmatter `title`, else top `# H1`, else `file_path.stem`. `entry_date`: frontmatter `date` or filename date prefix if present, else `None`.
   * Skip if cleaned `content.strip()` is empty.
   * Persist single-file `.md` entries via `upsert_single_file_entry(...)`.

### 4.4 Subtopic Folder Breadcrumb Helper (`derive_folder_context`)
Add a pure deterministic helper in `src/ingest.py` (importable by `preprocess.py` and `embeddings.py`):
```python
def derive_folder_context(source_file: str) -> str | None:
```
* Given POSIX `source_file` (e.g. `"obsidian/Reflections/Career/Promotion.md"` or `"journals/2024/q3.md"` or `"journals/export.pdf"`):
  * Take parent directory segments `PurePosixPath(source_file).parts[:-1]`.
  * Drop leading generic container segment(s) in `{"journals", "journal", "therapy", "books", "book", "reflections", "reflection", "obsidian", "vault", "notes", "raw"}`.
  * Drop purely numeric year/month segments (`^\d{4}$`, `^\d{2}$`, `^\d{4}-\d{2}$`).
  * Join remaining meaningful subtopic segments with `" / "` (e.g. `"Career"`, `"Areas / Health"`), or return `None` if empty.

---

## 5. Downstream Context Wiring (`preprocess.py`, `embeddings.py`, `jai_api.py`)

### 5.1 Pass-1 Prompt Enrichment (`src/preprocess.py` — Zero Extra LLM Calls)
1. Extend `build_user_prompt`:
   ```python
   def build_user_prompt(
       source_type: str,
       entry_date: str | None,
       title: str | None,
       chunk_text: str,
       *,
       folder_context: str | None = None,
       author_tags: Sequence[str] = (),
       linked_notes: Sequence[str] = (),
   ) -> str:
   ```
   * Append non-empty metadata fields to the pipe-delimited header before `<chunk>`:
     * `if folder_context: meta_parts.append(f"Folder: {folder_context}")`
     * `if author_tags: meta_parts.append(f"Author Tags: {', '.join(list(author_tags)[:10])}")`
     * `if linked_notes: meta_parts.append(f"Linked Notes: {', '.join(list(linked_notes)[:10])}")`
2. Add one calibration rule to `SYSTEM_PROMPT`:
   * *"When `Folder`, `Author Tags`, or `Linked Notes` appear in the input header, use them as context: prefer reusing relevant `Author Tags` (or their leaf tag after `/`) in `tags`, and include relevant `Linked Notes` in `entities` when that person, project, or place is genuinely discussed in `<chunk>`."*
3. In `process_entries()`, read `source_file`, `entry_tags_json`, and `entry_links_json` from each `entry` row and pass `folder_context=derive_folder_context(entry["source_file"])`, `author_tags`, and `linked_notes` into `build_user_prompt(...)`.
4. **Do NOT alter `compute_chunk_hash(source_type, chunk_text)`**.

### 5.2 Non-Mutating Embedding Prefix (`src/embeddings.py`)
In `_load_missing_targets(conn, target_type="entry", ...)`:
* Also `SELECT e.source_file, e.entry_tags_json` on `entries`.
* Build optional context header lines (only when present):
  * `Folder: {folder_context}` (from `derive_folder_context(source_file)`)
  * `Tags: {', '.join(entry_tags[:12])}`
* Prepend those lines + `title` above `strip_template_prefixes(content)` (truncated to `:8000`). Entries with no `folder_context` and `entry_tags == []` produce the exact same string as before.

### 5.3 Archive Tag Search & API Exposure (`src/jai_api.py`)
1. In `_fetch_entry_with_highlights` (and entry list serializers), include:
   * `"entry_tags": _parse_json_list(entry_row["entry_tags_json"])`
   * `"entry_links": _parse_json_list(entry_row["entry_links_json"])`
2. **Tag matching helper (`_tag_matches(candidate_tag: str, filter_tag_lower: str) -> bool`):**
   * Returns `True` if `cand_lower == filter_tag_lower` OR `cand_lower.startswith(f"{filter_tag_lower}/")` OR `cand_lower.split("/")[-1] == filter_tag_lower` (so filtering by `career` or `burnout` matches Obsidian nested `#career/burnout`).
3. **`GET /api/meta` (`top_tags`):**
   * Count unmuted highlight tags as today, **plus** for each entry in `entries`, add `1` for any tag in `entries.entry_tags_json` not already present on that entry's unmuted highlights (so Obsidian tags appear immediately in `Archive` filters even before `pd-preprocess` runs or on 0-highlight entries, without double-counting preprocessed entries).
4. **`GET /api/entries?tag=...`:**
   * An entry matches `tag` if `_tag_matches` holds for **any** tag in `entries.entry_tags_json` **or** any tag on its unmuted `highlights`.

### 5.4 Optional Frontend Polish (`frontend/src/models.ts` & `EntryReaderDrawer.tsx`)
* Add `entry_tags?: string[];` and `entry_links?: string[];` to `EntryItem` in `frontend/src/models.ts`.
* In `EntryReaderDrawer.tsx`, if `entry.entry_tags && entry.entry_tags.length > 0`, render compact `#tag` pills in the drawer metadata header using `TOKENS.subtleBg` / `TOKENS.textSecondary`.

---

## 6. Verification Checklist (`tests/test_obsidian_ingest.py`)

All tests MUST run 100% offline in `tmp_path` inside the repository:
1. **Frontmatter & Obsidian Syntax Cleaning:** Unquoted `author: [[Cal Newport]]`, `- #book/focus`, flow `tags: [career/burnout, anxiety]`, inline `#tags`, standalone `#tag` noise lines, `[[Target|Alias]]` -> `Alias`, `![[diagram.png]]` removal, `%%comments%%` removal, `dataview` block removal, callouts `> [!warning]`, task checkboxes `- [ ]`, and masked fenced code blocks containing `#include` / `[[0]]`.
2. **Verbatim Verification Compatibility:** Confirm quotes extracted from prose that originally contained `[[CAM Project|the migration]]` and mid-sentence `#anxious` pass `verify_verbatim(quote, cleaned_content)` with `verified_verbatim == 1`.
3. **Granularity & Date Resolution:**
   * Daily note `2024-08-19.md` (date from filename or frontmatter) -> 1 `journal` entry with `entry_date == "2024-08-19"`.
   * Running log `.md` with `## 2024-08-19` and `## Aug 22, 2024` -> splits into 2 dated entries.
   * Book note `.md` with `## Chapter 1` and `## Chapter 2` -> stays 1 single `book` entry titled `"Deep Work — Cal Newport"`.
4. **Directory Discovery, `ingest_config.json` & Scanned-PDF Warning:**
   * Verify `.obsidian/`, `.trash/`, `Templates/`, `Attachments/`, and `*.excalidraw.md` are skipped automatically.
   * Verify `scan_raw_sources()` reports `ready` / `empty` / `missing` on the 4 standard folders, discovers nested Obsidian folders, infers `journal` / `book` / `therapy` / `reflection` / `skip`, and honors `folder_overrides` from `ingest_config.json`.
   * Verify a blank/image-only 1-page PDF generated via PyMuPDF in `tmp_path` triggers `report.sparse_pdfs`.
5. **Live Edit Upsert:** Modify an ingested `.md` file and re-run `ingest_directory()`: confirm `entries` row count stays `1` (`updated == 1`), `entries_fts` reflects the new text, surviving highlight quotes + `boost_count` are preserved, deleted quotes are pruned, and unchanged chunk hashes remain cached in `processed_chunks`.
6. **Zero-Regression Full Suite:** `uv run pytest` passes 100% across all existing and new tests.
