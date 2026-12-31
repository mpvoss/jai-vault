from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from src.config import get_settings

VALID_SOURCE_TYPES = ("journal", "therapy", "book", "reflection")
VALID_CATEGORIES = ("insight", "funny", "pattern", "goal", "book_idea")
VALID_CHUNK_STATUSES = ("ok", "content_filtered", "error")
VALID_ACTIONS = ("kept", "muted", "viewed_context")
VALID_TEMPORAL_FOCUS = ("past", "present", "future", "mixed")
VALID_LOCUS = ("internal", "external", "mixed")
VALID_LOOP_OUTCOMES = (
    "aged_well",
    "never_happened",
    "resolved_differently",
    "still_open",
    "dismissed",
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type TEXT NOT NULL CHECK (source_type IN ('journal', 'therapy', 'book', 'reflection')),
    source_file TEXT NOT NULL,
    entry_date TEXT,                 -- Normalized 'YYYY-MM-DD' or NULL
    title TEXT,                      -- Book title or fallback stem, or NULL
    content TEXT NOT NULL,
    content_hash TEXT UNIQUE NOT NULL,
    -- Zero-LLM deterministic behavioral telemetry (add-on.md Section 2.A)
    word_count INTEGER,
    entry_year_month TEXT,           -- 'YYYY-MM' derived from entry_date, or NULL
    pronoun_i_ratio REAL,            -- count('i','me','my','mine','myself',"i'm","i've","i'd","i'll") / max(word_count, 1)
    hedge_density REAL,              -- hedge word/phrase count / max(word_count, 1)
    temporal_focus TEXT CHECK (temporal_focus IN ('past', 'present', 'future', 'mixed') OR temporal_focus IS NULL),
    entry_tags_json TEXT NOT NULL DEFAULT '[]',
    entry_links_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS processed_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    chunk_hash TEXT UNIQUE NOT NULL,
    model_used TEXT NOT NULL,
    extract_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'content_filtered', 'error')),
    processed_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS highlights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    quote TEXT NOT NULL,
    why_notable TEXT,
    category TEXT NOT NULL CHECK (category IN ('insight', 'funny', 'pattern', 'goal', 'book_idea')),
    tags_json TEXT NOT NULL,         -- JSON array string, e.g. '["career", "humor"]'
    score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    verified_verbatim INTEGER NOT NULL DEFAULT 1 CHECK (verified_verbatim IN (0, 1)),
    boost_count INTEGER NOT NULL DEFAULT 0,
    muted INTEGER NOT NULL DEFAULT 0 CHECK (muted IN (0, 1)),
    -- Optional Pass-1 piggybacked psychological & entity metadata (add-on.md Section 2.B)
    valence REAL CHECK (valence IS NULL OR (valence >= -1.0 AND valence <= 1.0)),
    energy INTEGER CHECK (energy IS NULL OR (energy BETWEEN 1 AND 5)),
    emotions_json TEXT,              -- Nullable JSON array, e.g. '["frustration", "humor"]'
    sarcasm_flag INTEGER NOT NULL DEFAULT 0 CHECK (sarcasm_flag IN (0, 1)),
    locus_of_control TEXT CHECK (locus_of_control IN ('internal', 'external', 'mixed') OR locus_of_control IS NULL),
    entities_json TEXT,              -- Nullable JSON array of normalized people/projects/places
    is_open_loop INTEGER NOT NULL DEFAULT 0 CHECK (is_open_loop IN (0, 1)),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS delivery_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    highlight_id INTEGER NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
    sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    action_taken TEXT CHECK (action_taken IN ('kept', 'muted', 'viewed_context') OR action_taken IS NULL)
);

-- Reserved for Post-MVP Group 6 (Semantic Embeddings & Cross-Source Pairing; unpopulated in Core MVP)
CREATE TABLE IF NOT EXISTS embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_type TEXT NOT NULL CHECK (target_type IN ('entry', 'highlight')),
    target_id INTEGER NOT NULL,
    model_name TEXT NOT NULL,        -- e.g. 'nomic-embed-text' or 'google/gemini-embedding-2'
    vector_blob BLOB NOT NULL,       -- float32 little-endian bytes
    dimensions INTEGER,              -- vector length (e.g. 768)
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(target_type, target_id, model_name)
);

-- Reserved for Post-MVP Group 7 (Open Loop / Prediction Ledger; unpopulated in Core MVP)
CREATE TABLE IF NOT EXISTS open_loop_outcomes (
    highlight_id INTEGER PRIMARY KEY REFERENCES highlights(id) ON DELETE CASCADE,
    outcome_status TEXT NOT NULL CHECK (
        outcome_status IN ('aged_well', 'never_happened', 'resolved_differently', 'still_open', 'dismissed')
    ),
    outcome_notes TEXT,
    resolved_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    title,
    content,
    content='entries',
    content_rowid='id'
);

-- External-content FTS5 synchronization triggers (required so entries_fts stays populated)
CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, title, content)
    VALUES (new.id, COALESCE(new.title, ''), new.content);
END;

CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, title, content)
    VALUES ('delete', old.id, COALESCE(old.title, ''), old.content);
END;

CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, title, content)
    VALUES ('delete', old.id, COALESCE(old.title, ''), old.content);
    INSERT INTO entries_fts(rowid, title, content)
    VALUES (new.id, COALESCE(new.title, ''), new.content);
END;

CREATE INDEX IF NOT EXISTS idx_entries_source_date ON entries(source_type, entry_date);
CREATE INDEX IF NOT EXISTS idx_entries_ym ON entries(entry_year_month);
CREATE INDEX IF NOT EXISTS idx_processed_chunks_entry ON processed_chunks(entry_id);
CREATE INDEX IF NOT EXISTS idx_processed_chunks_status ON processed_chunks(status);
CREATE INDEX IF NOT EXISTS idx_highlights_entry ON highlights(entry_id);
CREATE INDEX IF NOT EXISTS idx_highlights_eligible ON highlights(muted, score);
CREATE INDEX IF NOT EXISTS idx_highlights_open_loop ON highlights(is_open_loop);
CREATE INDEX IF NOT EXISTS idx_delivery_log_highlight_sent ON delivery_log(highlight_id, sent_at);
CREATE INDEX IF NOT EXISTS idx_embeddings_target ON embeddings(target_type, target_id);
"""


def _enforce_db_permissions(db_path: Path) -> None:
    for candidate in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if candidate.exists():
            os.chmod(candidate, 0o600)


def _derive_year_month(entry_date: str | None) -> str | None:
    if entry_date and _ISO_DATE_RE.match(entry_date):
        return entry_date[:7]
    return None


def _serialize_optional_json_list(
    item: Mapping[str, Any], list_key: str, json_key: str
) -> str | None:
    if json_key in item and item[json_key] is not None:
        raw = item[json_key]
    elif list_key in item and item[list_key] is not None:
        raw = item[list_key]
    else:
        return None
    if isinstance(raw, str):
        return raw
    return json.dumps(list(raw))


def get_connection(
    db_path: Path | None = None, *, read_only: bool = False
) -> sqlite3.Connection:
    resolved = Path(db_path) if db_path is not None else get_settings().db_path

    if read_only:
        uri = f"file:{quote(str(resolved.resolve()), safe='/')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    _enforce_db_permissions(resolved)
    return conn


_ENTRIES_COLUMNS = (
    "id, source_type, source_file, entry_date, title, content, content_hash, "
    "word_count, entry_year_month, pronoun_i_ratio, hedge_density, temporal_focus, "
    "entry_tags_json, entry_links_json, created_at"
)

_ENTRIES_NEW_TABLE_SQL = """
CREATE TABLE entries_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type TEXT NOT NULL CHECK (source_type IN ('journal', 'therapy', 'book', 'reflection')),
    source_file TEXT NOT NULL,
    entry_date TEXT,
    title TEXT,
    content TEXT NOT NULL,
    content_hash TEXT UNIQUE NOT NULL,
    word_count INTEGER,
    entry_year_month TEXT,
    pronoun_i_ratio REAL,
    hedge_density REAL,
    temporal_focus TEXT CHECK (temporal_focus IN ('past', 'present', 'future', 'mixed') OR temporal_focus IS NULL),
    entry_tags_json TEXT NOT NULL DEFAULT '[]',
    entry_links_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
)
"""

_ENTRIES_INDEXES_AND_TRIGGERS_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_entries_source_date ON entries(source_type, entry_date)",
    "CREATE INDEX IF NOT EXISTS idx_entries_ym ON entries(entry_year_month)",
    """
    CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
        INSERT INTO entries_fts(rowid, title, content)
        VALUES (new.id, COALESCE(new.title, ''), new.content);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
        INSERT INTO entries_fts(entries_fts, rowid, title, content)
        VALUES ('delete', old.id, COALESCE(old.title, ''), old.content);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
        INSERT INTO entries_fts(entries_fts, rowid, title, content)
        VALUES ('delete', old.id, COALESCE(old.title, ''), old.content);
        INSERT INTO entries_fts(rowid, title, content)
        VALUES (new.id, COALESCE(new.title, ''), new.content);
    END
    """,
)


def _migrate_entries_source_type_check(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'entries'"
    ).fetchone()
    if row is None or "'reflection'" in str(row["sql"]):
        return

    prev_isolation = conn.isolation_level
    conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(entries)").fetchall()
            }
            col_names = [c.strip() for c in _ENTRIES_COLUMNS.split(",")]
            select_exprs = [
                col if col in existing_cols else "'[]'"
                for col in col_names
            ]
            conn.execute("DROP TABLE IF EXISTS entries_new;")
            conn.execute(_ENTRIES_NEW_TABLE_SQL)
            conn.execute(
                f"INSERT INTO entries_new ({_ENTRIES_COLUMNS}) "
                f"SELECT {', '.join(select_exprs)} FROM entries;"
            )
            conn.execute("DROP TRIGGER IF EXISTS entries_ai;")
            conn.execute("DROP TRIGGER IF EXISTS entries_ad;")
            conn.execute("DROP TRIGGER IF EXISTS entries_au;")
            conn.execute("DROP TABLE entries;")
            conn.execute("ALTER TABLE entries_new RENAME TO entries;")
            for stmt in _ENTRIES_INDEXES_AND_TRIGGERS_SQL:
                conn.execute(stmt)
            conn.execute("INSERT INTO entries_fts(entries_fts) VALUES ('rebuild');")
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.isolation_level = prev_isolation

    fk_errors = conn.execute("PRAGMA foreign_key_check;").fetchall()
    if fk_errors:
        raise RuntimeError(
            f"Foreign key check failed after entries migration: {fk_errors}"
        )


def _migrate_entries_obsidian_columns(conn: sqlite3.Connection) -> None:
    cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(entries)").fetchall()
    }
    if "entry_tags_json" not in cols:
        conn.execute(
            "ALTER TABLE entries ADD COLUMN entry_tags_json TEXT NOT NULL DEFAULT '[]'"
        )
    if "entry_links_json" not in cols:
        conn.execute(
            "ALTER TABLE entries ADD COLUMN entry_links_json TEXT NOT NULL DEFAULT '[]'"
        )


def init_db(db_path: Path | None = None) -> None:
    resolved = Path(db_path) if db_path is not None else get_settings().db_path
    conn = get_connection(resolved)
    try:
        conn.executescript(f"BEGIN;\n{SCHEMA_SQL}\nCOMMIT;")
        _migrate_entries_source_type_check(conn)
        _migrate_entries_obsidian_columns(conn)
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()
    _enforce_db_permissions(resolved)


def compute_entry_hash(
    source_type: str, entry_date: str | None, title: str | None, content: str
) -> str:
    payload = f"{source_type}|{entry_date or ''}|{title or ''}|{content.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_chunk_hash(source_type: str, chunk_text: str) -> str:
    payload = f"{source_type}|{chunk_text.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _serialize_json_list_default_empty(raw: Sequence[str] | str | None) -> str:
    if raw is None:
        return "[]"
    if isinstance(raw, str):
        return raw
    return json.dumps(list(raw))


def insert_entry_if_new(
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
    entry_tags: Sequence[str] | str = (),
    entry_links: Sequence[str] | str = (),
) -> tuple[int, bool]:
    content_hash = compute_entry_hash(source_type, entry_date, title, content)
    if entry_year_month is None:
        entry_year_month = _derive_year_month(entry_date)
    tags_json = _serialize_json_list_default_empty(entry_tags)
    links_json = _serialize_json_list_default_empty(entry_links)

    with conn:
        existing = conn.execute(
            "SELECT id FROM entries WHERE content_hash = ?",
            (content_hash,),
        ).fetchone()
        if existing is not None:
            return int(existing["id"]), False

        cursor = conn.execute(
            """
            INSERT INTO entries (
                source_type,
                source_file,
                entry_date,
                title,
                content,
                content_hash,
                word_count,
                entry_year_month,
                pronoun_i_ratio,
                hedge_density,
                temporal_focus,
                entry_tags_json,
                entry_links_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_type,
                source_file,
                entry_date,
                title,
                content,
                content_hash,
                word_count,
                entry_year_month,
                pronoun_i_ratio,
                hedge_density,
                temporal_focus,
                tags_json,
                links_json,
            ),
        )
        return int(cursor.lastrowid), True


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
    content_hash = compute_entry_hash(source_type, entry_date, title, content)
    if entry_year_month is None:
        entry_year_month = _derive_year_month(entry_date)
    tags_json = _serialize_json_list_default_empty(entry_tags)
    links_json = _serialize_json_list_default_empty(entry_links)

    existing_rows = conn.execute(
        "SELECT id, content_hash, entry_tags_json, entry_links_json FROM entries "
        "WHERE source_file = ? ORDER BY id ASC",
        (source_file,),
    ).fetchall()

    if len(existing_rows) > 1:
        eid, created = insert_entry_if_new(
            conn,
            source_type=source_type,
            source_file=source_file,
            entry_date=entry_date,
            title=title,
            content=content,
            word_count=word_count,
            entry_year_month=entry_year_month,
            pronoun_i_ratio=pronoun_i_ratio,
            hedge_density=hedge_density,
            temporal_focus=temporal_focus,
            entry_tags=tags_json,
            entry_links=links_json,
        )
        return eid, ("inserted" if created else "unchanged")

    with conn:
        if len(existing_rows) == 0:
            by_hash = conn.execute(
                "SELECT id FROM entries WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()
            if by_hash is not None:
                return int(by_hash["id"]), "unchanged"
            cursor = conn.execute(
                """
                INSERT INTO entries (
                    source_type,
                    source_file,
                    entry_date,
                    title,
                    content,
                    content_hash,
                    word_count,
                    entry_year_month,
                    pronoun_i_ratio,
                    hedge_density,
                    temporal_focus,
                    entry_tags_json,
                    entry_links_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_type,
                    source_file,
                    entry_date,
                    title,
                    content,
                    content_hash,
                    word_count,
                    entry_year_month,
                    pronoun_i_ratio,
                    hedge_density,
                    temporal_focus,
                    tags_json,
                    links_json,
                ),
            )
            return int(cursor.lastrowid), "inserted"

        row = existing_rows[0]
        entry_id = int(row["id"])
        if (
            str(row["content_hash"]) == content_hash
            and str(row["entry_tags_json"]) == tags_json
            and str(row["entry_links_json"]) == links_json
        ):
            return entry_id, "unchanged"

        conn.execute(
            """
            UPDATE entries
            SET source_type = ?,
                entry_date = ?,
                title = ?,
                content = ?,
                content_hash = ?,
                word_count = ?,
                entry_year_month = ?,
                pronoun_i_ratio = ?,
                hedge_density = ?,
                temporal_focus = ?,
                entry_tags_json = ?,
                entry_links_json = ?
            WHERE id = ?
            """,
            (
                source_type,
                entry_date,
                title,
                content,
                content_hash,
                word_count,
                entry_year_month,
                pronoun_i_ratio,
                hedge_density,
                temporal_focus,
                tags_json,
                links_json,
                entry_id,
            ),
        )
        conn.execute(
            "DELETE FROM embeddings WHERE target_type = 'entry' AND target_id = ?",
            (entry_id,),
        )
        if active_chunk_hashes:
            placeholders = ",".join("?" for _ in active_chunk_hashes)
            conn.execute(
                f"DELETE FROM processed_chunks WHERE entry_id = ? AND chunk_hash NOT IN ({placeholders})",
                (entry_id, *active_chunk_hashes),
            )
        else:
            conn.execute(
                "DELETE FROM processed_chunks WHERE entry_id = ?",
                (entry_id,),
            )
        if quote_verifier is not None:
            hl_rows = conn.execute(
                "SELECT id, quote FROM highlights WHERE entry_id = ?",
                (entry_id,),
            ).fetchall()
            deleted_hl_ids = [
                int(hl["id"])
                for hl in hl_rows
                if not quote_verifier(str(hl["quote"]), content)
            ]
            if deleted_hl_ids:
                placeholders = ",".join("?" for _ in deleted_hl_ids)
                conn.execute(
                    f"DELETE FROM embeddings WHERE target_type = 'highlight' AND target_id IN ({placeholders})",
                    deleted_hl_ids,
                )
                conn.execute(
                    f"DELETE FROM highlights WHERE id IN ({placeholders})",
                    deleted_hl_ids,
                )
        return entry_id, "updated"


def update_entry_telemetry(
    conn: sqlite3.Connection,
    entry_id: int,
    *,
    word_count: int,
    entry_year_month: str | None,
    pronoun_i_ratio: float,
    hedge_density: float,
    temporal_focus: str | None,
) -> None:
    with conn:
        conn.execute(
            """
            UPDATE entries
            SET word_count = ?,
                entry_year_month = ?,
                pronoun_i_ratio = ?,
                hedge_density = ?,
                temporal_focus = ?
            WHERE id = ?
            """,
            (
                word_count,
                entry_year_month,
                pronoun_i_ratio,
                hedge_density,
                temporal_focus,
                entry_id,
            ),
        )


def get_entry(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()


def list_entries(
    conn: sqlite3.Connection, source_type: str | None = None
) -> list[sqlite3.Row]:
    if source_type is not None:
        return conn.execute(
            "SELECT * FROM entries WHERE source_type = ? ORDER BY id ASC",
            (source_type,),
        ).fetchall()
    return conn.execute("SELECT * FROM entries ORDER BY id ASC").fetchall()


def search_entries_fts(
    conn: sqlite3.Connection, query: str, limit: int = 20
) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT e.*
        FROM entries_fts f
        JOIN entries e ON e.id = f.rowid
        WHERE entries_fts MATCH ?
        ORDER BY bm25(entries_fts)
        LIMIT ?
        """,
        (query, limit),
    ).fetchall()


def get_chunk_status(conn: sqlite3.Connection, chunk_hash: str) -> str | None:
    row = conn.execute(
        "SELECT status FROM processed_chunks WHERE chunk_hash = ?",
        (chunk_hash,),
    ).fetchone()
    return str(row["status"]) if row is not None else None


def record_processed_chunk(
    conn: sqlite3.Connection,
    *,
    entry_id: int,
    chunk_index: int,
    chunk_hash: str,
    model_used: str,
    status: str,
    highlights: Sequence[Mapping[str, Any]] = (),
) -> int:
    inserted = 0
    with conn:
        for item in highlights:
            raw_tags = item["tags_json"] if "tags_json" in item else item.get("tags", [])
            tags_json = (
                raw_tags if isinstance(raw_tags, str) else json.dumps(list(raw_tags))
            )
            emotions_json = _serialize_optional_json_list(
                item, "emotions", "emotions_json"
            )
            entities_json = _serialize_optional_json_list(
                item, "entities", "entities_json"
            )
            conn.execute(
                """
                INSERT INTO highlights (
                    entry_id,
                    quote,
                    why_notable,
                    category,
                    tags_json,
                    score,
                    verified_verbatim,
                    valence,
                    energy,
                    emotions_json,
                    sarcasm_flag,
                    locus_of_control,
                    entities_json,
                    is_open_loop
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    item["quote"],
                    item.get("why_notable"),
                    item["category"],
                    tags_json,
                    item["score"],
                    int(bool(item.get("verified_verbatim", 1))),
                    item.get("valence", None),
                    item.get("energy", None),
                    emotions_json,
                    int(bool(item.get("sarcasm_flag", 0))),
                    item.get("locus_of_control", None),
                    entities_json,
                    int(bool(item.get("is_open_loop", 0))),
                ),
            )
            inserted += 1

        conn.execute(
            """
            INSERT INTO processed_chunks (
                entry_id,
                chunk_index,
                chunk_hash,
                model_used,
                extract_count,
                status
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(chunk_hash) DO UPDATE SET
                model_used = excluded.model_used,
                extract_count = excluded.extract_count,
                status = excluded.status,
                processed_at = CURRENT_TIMESTAMP
            """,
            (entry_id, chunk_index, chunk_hash, model_used, inserted, status),
        )
    return inserted


def get_highlight(conn: sqlite3.Connection, highlight_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT
            h.*,
            e.source_type,
            e.source_file,
            e.entry_date,
            e.entry_year_month,
            e.title
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        WHERE h.id = ?
        """,
        (highlight_id,),
    ).fetchone()


def get_highlights_for_entry(
    conn: sqlite3.Connection, entry_id: int, include_muted: bool = True
) -> list[sqlite3.Row]:
    if include_muted:
        return conn.execute(
            "SELECT * FROM highlights WHERE entry_id = ? ORDER BY id ASC",
            (entry_id,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM highlights WHERE entry_id = ? AND muted = 0 ORDER BY id ASC",
        (entry_id,),
    ).fetchall()


def log_delivery(
    conn: sqlite3.Connection, highlight_id: int, sent_at: str | None = None
) -> int:
    with conn:
        if sent_at is None:
            cursor = conn.execute(
                "INSERT INTO delivery_log (highlight_id) VALUES (?)",
                (highlight_id,),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO delivery_log (highlight_id, sent_at) VALUES (?, ?)",
                (highlight_id, sent_at),
            )
        return int(cursor.lastrowid)


def apply_feedback(
    conn: sqlite3.Connection, highlight_id: int, action: str
) -> sqlite3.Row | None:
    if action not in VALID_ACTIONS:
        raise ValueError(f"Invalid feedback action {action!r}; expected one of {VALID_ACTIONS}")

    with conn:
        exists = conn.execute(
            "SELECT id FROM highlights WHERE id = ?",
            (highlight_id,),
        ).fetchone()
        if exists is None:
            return None

        if action == "kept":
            conn.execute(
                "UPDATE highlights SET boost_count = boost_count + 1, muted = 0 WHERE id = ?",
                (highlight_id,),
            )
            conn.execute(
                """
                UPDATE delivery_log
                SET action_taken = 'kept'
                WHERE id = (
                    SELECT id FROM delivery_log
                    WHERE highlight_id = ?
                    ORDER BY sent_at DESC, id DESC
                    LIMIT 1
                )
                """,
                (highlight_id,),
            )
        elif action == "muted":
            conn.execute(
                "UPDATE highlights SET muted = 1 WHERE id = ?",
                (highlight_id,),
            )
            conn.execute(
                """
                UPDATE delivery_log
                SET action_taken = 'muted'
                WHERE id = (
                    SELECT id FROM delivery_log
                    WHERE highlight_id = ?
                    ORDER BY sent_at DESC, id DESC
                    LIMIT 1
                )
                """,
                (highlight_id,),
            )
        else:  # viewed_context
            conn.execute(
                """
                UPDATE delivery_log
                SET action_taken = 'viewed_context'
                WHERE id = (
                    SELECT id FROM delivery_log
                    WHERE highlight_id = ?
                    ORDER BY sent_at DESC, id DESC
                    LIMIT 1
                )
                AND action_taken IS NULL
                """,
                (highlight_id,),
            )

    return get_highlight(conn, highlight_id)
