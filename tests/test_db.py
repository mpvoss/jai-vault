from __future__ import annotations

import json
import sqlite3
import stat
from pathlib import Path

import pytest

from src.config import get_settings
from src.db import (
    VALID_ACTIONS,
    VALID_CATEGORIES,
    VALID_CHUNK_STATUSES,
    VALID_LOCUS,
    VALID_LOOP_OUTCOMES,
    VALID_SOURCE_TYPES,
    VALID_TEMPORAL_FOCUS,
    apply_feedback,
    compute_chunk_hash,
    compute_entry_hash,
    get_chunk_status,
    get_connection,
    get_entry,
    get_highlight,
    get_highlights_for_entry,
    init_db,
    insert_entry_if_new,
    list_entries,
    log_delivery,
    record_processed_chunk,
    search_entries_fts,
    update_entry_telemetry,
)


def test_init_db_schema_permissions_and_wal(tmp_db: Path) -> None:
    mode = stat.S_IMODE(tmp_db.stat().st_mode)
    assert mode == 0o600

    conn = get_connection(tmp_db)
    try:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert journal_mode.lower() == "wal"

        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        expected_tables = {
            "entries",
            "processed_chunks",
            "highlights",
            "delivery_log",
            "embeddings",
            "open_loop_outcomes",
            "entries_fts",
        }
        assert expected_tables.issubset(tables)

        triggers = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall()
        }
        assert {"entries_ai", "entries_ad", "entries_au"}.issubset(triggers)

        indexes = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        expected_indexes = {
            "idx_entries_source_date",
            "idx_entries_ym",
            "idx_processed_chunks_entry",
            "idx_processed_chunks_status",
            "idx_highlights_entry",
            "idx_highlights_eligible",
            "idx_highlights_open_loop",
            "idx_delivery_log_highlight_sent",
            "idx_embeddings_target",
        }
        assert expected_indexes.issubset(indexes)

        # Calling init_db again is idempotent
        init_db(tmp_db)
    finally:
        conn.close()

    assert stat.S_IMODE(tmp_db.stat().st_mode) == 0o600


def test_constants_and_hash_formulas() -> None:
    assert VALID_SOURCE_TYPES == ("journal", "therapy", "book", "reflection")
    assert VALID_CATEGORIES == ("insight", "funny", "pattern", "goal", "book_idea")
    assert VALID_CHUNK_STATUSES == ("ok", "content_filtered", "error")
    assert VALID_ACTIONS == ("kept", "muted", "viewed_context")
    assert VALID_TEMPORAL_FOCUS == ("past", "present", "future", "mixed")
    assert VALID_LOCUS == ("internal", "external", "mixed")
    assert VALID_LOOP_OUTCOMES == (
        "aged_well",
        "never_happened",
        "resolved_differently",
        "still_open",
        "dismissed",
    )

    h1 = compute_entry_hash("journal", "2025-01-15", "Morning", "  hello world  ")
    h2 = compute_entry_hash("journal", "2025-01-15", "Morning", "hello world")
    assert h1 == h2
    assert len(h1) == 64

    c1 = compute_chunk_hash("therapy", "  chunk body ")
    c2 = compute_chunk_hash("therapy", "chunk body")
    assert c1 == c2
    assert len(c1) == 64


def test_insert_entry_if_new_minimal_telemetry_and_idempotency(tmp_db: Path) -> None:
    conn = get_connection(tmp_db)
    try:
        entry_id, created = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2025-03.pdf",
            entry_date="2025-03-14",
            title="Pi Day",
            content="Thought carefully about long-term habits.",
        )
        assert created is True
        row = get_entry(conn, entry_id)
        assert row is not None
        assert row["entry_year_month"] == "2025-03"
        assert row["word_count"] is None
        assert row["pronoun_i_ratio"] is None
        assert row["hedge_density"] is None
        assert row["temporal_focus"] is None

        # Duplicate content_hash is idempotent
        dup_id, dup_created = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/duplicate.pdf",
            entry_date="2025-03-14",
            title="Pi Day",
            content="  Thought carefully about long-term habits.  ",
        )
        assert dup_created is False
        assert dup_id == entry_id

        # Full 5-column telemetry insert
        therapy_id, therapy_created = insert_entry_if_new(
            conn,
            source_type="therapy",
            source_file="therapy/session-1.pdf",
            entry_date="2025-04-02",
            title="Session 1",
            content="Maybe I should slow down before making a big promise.",
            word_count=10,
            entry_year_month="2025-04",
            pronoun_i_ratio=0.1,
            hedge_density=0.1,
            temporal_focus="future",
        )
        assert therapy_created is True
        therapy_row = get_entry(conn, therapy_id)
        assert therapy_row is not None
        assert therapy_row["word_count"] == 10
        assert therapy_row["entry_year_month"] == "2025-04"
        assert therapy_row["pronoun_i_ratio"] == pytest.approx(0.1)
        assert therapy_row["hedge_density"] == pytest.approx(0.1)
        assert therapy_row["temporal_focus"] == "future"

        # update_entry_telemetry updates existing minimal entry
        update_entry_telemetry(
            conn,
            entry_id,
            word_count=6,
            entry_year_month="2025-03",
            pronoun_i_ratio=0.0,
            hedge_density=0.0,
            temporal_focus="present",
        )
        updated = get_entry(conn, entry_id)
        assert updated is not None
        assert updated["word_count"] == 6
        assert updated["temporal_focus"] == "present"

        assert [r["id"] for r in list_entries(conn)] == [entry_id, therapy_id]
        assert [r["id"] for r in list_entries(conn, source_type="therapy")] == [
            therapy_id
        ]
    finally:
        conn.close()


def test_fts5_triggers_sync_insert_update_delete(tmp_db: Path) -> None:
    conn = get_connection(tmp_db)
    try:
        entry_id, _ = insert_entry_if_new(
            conn,
            source_type="book",
            source_file="books/notes.pdf",
            entry_date="2024-11-01",
            title="Deep Work",
            content="Deliberate solitude sharpens attention.",
        )

        hits = search_entries_fts(conn, "solitude")
        assert [r["id"] for r in hits] == [entry_id]

        with conn:
            conn.execute(
                "UPDATE entries SET content = ? WHERE id = ?",
                ("Structured reflection builds clarity.", entry_id),
            )
        assert search_entries_fts(conn, "solitude") == []
        assert [r["id"] for r in search_entries_fts(conn, "clarity")] == [entry_id]

        with conn:
            conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        assert search_entries_fts(conn, "clarity") == []
    finally:
        conn.close()


def test_record_processed_chunk_optional_and_full_metadata(tmp_db: Path) -> None:
    conn = get_connection(tmp_db)
    try:
        entry_id, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2025.pdf",
            entry_date="2025-05-10",
            title="Reflection",
            content="Some text for extraction.",
        )

        hash_minimal = compute_chunk_hash("journal", "chunk minimal")
        assert get_chunk_status(conn, hash_minimal) is None

        inserted_min = record_processed_chunk(
            conn,
            entry_id=entry_id,
            chunk_index=0,
            chunk_hash=hash_minimal,
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Some text for extraction.",
                    "why_notable": "Simple baseline highlight",
                    "category": "insight",
                    "tags_json": ["focus", "habits"],
                    "score": 4,
                    "verified_verbatim": 1,
                }
            ],
        )
        assert inserted_min == 1
        assert get_chunk_status(conn, hash_minimal) == "ok"

        hash_full = compute_chunk_hash("journal", "chunk full")
        inserted_full = record_processed_chunk(
            conn,
            entry_id=entry_id,
            chunk_index=1,
            chunk_hash=hash_full,
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "I am worried this deadline will slip.",
                    "why_notable": "Captures recurring anticipation pattern",
                    "category": "pattern",
                    "tags_json": '["work", "stress"]',
                    "score": 5,
                    "verified_verbatim": True,
                    "valence": -0.6,
                    "energy": 4,
                    "emotions": ["anxiety", "determination"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": ["Alex", "Project Orion"],
                    "is_open_loop": True,
                }
            ],
        )
        assert inserted_full == 1

        highlights = get_highlights_for_entry(conn, entry_id)
        assert len(highlights) == 2

        minimal = highlights[0]
        assert json.loads(minimal["tags_json"]) == ["focus", "habits"]
        assert minimal["valence"] is None
        assert minimal["energy"] is None
        assert minimal["emotions_json"] is None
        assert minimal["sarcasm_flag"] == 0
        assert minimal["locus_of_control"] is None
        assert minimal["entities_json"] is None
        assert minimal["is_open_loop"] == 0

        full = highlights[1]
        assert json.loads(full["tags_json"]) == ["work", "stress"]
        assert full["valence"] == pytest.approx(-0.6)
        assert full["energy"] == 4
        assert json.loads(full["emotions_json"]) == ["anxiety", "determination"]
        assert full["sarcasm_flag"] == 0
        assert full["locus_of_control"] == "internal"
        assert json.loads(full["entities_json"]) == ["Alex", "Project Orion"]
        assert full["is_open_loop"] == 1

        joined = get_highlight(conn, full["id"])
        assert joined is not None
        assert joined["source_type"] == "journal"
        assert joined["entry_year_month"] == "2025-05"
        assert joined["title"] == "Reflection"

        # Upsert processed_chunks status on same hash
        inserted_upsert = record_processed_chunk(
            conn,
            entry_id=entry_id,
            chunk_index=0,
            chunk_hash=hash_minimal,
            model_used="test-model-v2",
            status="content_filtered",
            highlights=(),
        )
        assert inserted_upsert == 0
        assert get_chunk_status(conn, hash_minimal) == "content_filtered"
    finally:
        conn.close()


def test_read_only_connection_allows_select_and_rejects_writes(tmp_db: Path) -> None:
    rw_conn = get_connection(tmp_db)
    try:
        insert_entry_if_new(
            rw_conn,
            source_type="journal",
            source_file="j.pdf",
            entry_date="2025-01-01",
            title="New Year",
            content="Fresh start.",
        )
    finally:
        rw_conn.close()

    ro_conn = get_connection(tmp_db, read_only=True)
    try:
        rows = ro_conn.execute("SELECT title FROM entries").fetchall()
        assert [r["title"] for r in rows] == ["New Year"]

        with pytest.raises(sqlite3.OperationalError):
            ro_conn.execute(
                "INSERT INTO entries (source_type, source_file, content, content_hash) "
                "VALUES ('journal', 'x.pdf', 'nope', 'deadbeef')"
            )

        with pytest.raises(sqlite3.OperationalError):
            ro_conn.execute("UPDATE entries SET title = 'Blocked'")
    finally:
        ro_conn.close()


def test_apply_feedback_kept_muted_and_viewed_context(tmp_db: Path) -> None:
    conn = get_connection(tmp_db)
    try:
        entry_id, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="j.pdf",
            entry_date="2025-02-10",
            title="Notes",
            content="Keep what matters.",
        )
        record_processed_chunk(
            conn,
            entry_id=entry_id,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", "Keep what matters."),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Keep what matters.",
                    "why_notable": "Core principle",
                    "category": "insight",
                    "tags_json": ["values"],
                    "score": 5,
                    "verified_verbatim": 1,
                }
            ],
        )
        highlight_id = get_highlights_for_entry(conn, entry_id)[0]["id"]

        assert apply_feedback(conn, 999999, "kept") is None
        with pytest.raises(ValueError):
            apply_feedback(conn, highlight_id, "invalid")

        delivery_id = log_delivery(conn, highlight_id, sent_at="2025-02-11 08:00:00")
        assert delivery_id > 0

        # viewed_context sets action when NULL
        viewed = apply_feedback(conn, highlight_id, "viewed_context")
        assert viewed is not None
        assert viewed["boost_count"] == 0
        assert viewed["muted"] == 0
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (delivery_id,)
        ).fetchone()["action_taken"]
        assert action == "viewed_context"

        # kept increments boost_count and updates action_taken
        kept = apply_feedback(conn, highlight_id, "kept")
        assert kept is not None
        assert kept["boost_count"] == 1
        assert kept["muted"] == 0
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (delivery_id,)
        ).fetchone()["action_taken"]
        assert action == "kept"

        # viewed_context must NOT overwrite 'kept'
        apply_feedback(conn, highlight_id, "viewed_context")
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (delivery_id,)
        ).fetchone()["action_taken"]
        assert action == "kept"

        # muted sets muted=1 and updates latest delivery_log row
        delivery_id_2 = log_delivery(conn, highlight_id, sent_at="2025-02-12 08:00:00")
        muted = apply_feedback(conn, highlight_id, "muted")
        assert muted is not None
        assert muted["muted"] == 1
        action_2 = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (delivery_id_2,)
        ).fetchone()["action_taken"]
        assert action_2 == "muted"

        # viewed_context must NOT overwrite 'muted'
        apply_feedback(conn, highlight_id, "viewed_context")
        action_2 = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (delivery_id_2,)
        ).fetchone()["action_taken"]
        assert action_2 == "muted"

        assert get_highlights_for_entry(conn, entry_id, include_muted=False) == []
        assert len(get_highlights_for_entry(conn, entry_id, include_muted=True)) == 1
    finally:
        conn.close()


def test_get_settings_env_overrides_and_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PD_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("TAILSCALE_IP", raising=False)
    monkeypatch.delenv("FEEDBACK_BASE_URL", raising=False)
    monkeypatch.delenv("NTFY_BASE_URL", raising=False)
    monkeypatch.delenv("EMBED_PROVIDER", raising=False)
    monkeypatch.delenv("EMBED_MODEL", raising=False)
    monkeypatch.setenv("FEEDBACK_PORT", "9091")

    settings = get_settings()
    assert settings.project_root == tmp_path.resolve()
    assert settings.tailscale_ip == "127.0.0.1"
    assert settings.feedback_port == 9091
    assert settings.feedback_base_url == "http://127.0.0.1:9091"
    assert settings.ntfy_base_url == "http://127.0.0.1:8082"
    assert settings.db_path == tmp_path.resolve() / "data" / "vault.db"
    assert settings.embed_provider == "ollama"
    assert settings.embed_model == "nomic-embed-text"
    assert settings.jai_port == 8005


def test_init_db_migrates_legacy_entries_check_constraint(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_type TEXT NOT NULL CHECK (source_type IN ('journal', 'therapy', 'book')),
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
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE processed_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                chunk_index INTEGER NOT NULL,
                chunk_hash TEXT UNIQUE NOT NULL,
                model_used TEXT NOT NULL,
                extract_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'content_filtered', 'error')),
                processed_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE highlights (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                quote TEXT NOT NULL,
                why_notable TEXT,
                category TEXT NOT NULL CHECK (category IN ('insight', 'funny', 'pattern', 'goal', 'book_idea')),
                tags_json TEXT NOT NULL,
                score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
                verified_verbatim INTEGER NOT NULL DEFAULT 1 CHECK (verified_verbatim IN (0, 1)),
                boost_count INTEGER NOT NULL DEFAULT 0,
                muted INTEGER NOT NULL DEFAULT 0 CHECK (muted IN (0, 1)),
                valence REAL CHECK (valence IS NULL OR (valence >= -1.0 AND valence <= 1.0)),
                energy INTEGER CHECK (energy IS NULL OR (energy BETWEEN 1 AND 5)),
                emotions_json TEXT,
                sarcasm_flag INTEGER NOT NULL DEFAULT 0 CHECK (sarcasm_flag IN (0, 1)),
                locus_of_control TEXT CHECK (locus_of_control IN ('internal', 'external', 'mixed') OR locus_of_control IS NULL),
                entities_json TEXT,
                is_open_loop INTEGER NOT NULL DEFAULT 0 CHECK (is_open_loop IN (0, 1)),
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE VIRTUAL TABLE entries_fts USING fts5(title, content, content='entries', content_rowid='id');
            CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
                INSERT INTO entries_fts(rowid, title, content) VALUES (new.id, COALESCE(new.title, ''), new.content);
            END;
            CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
                INSERT INTO entries_fts(entries_fts, rowid, title, content) VALUES ('delete', old.id, COALESCE(old.title, ''), old.content);
            END;
            CREATE TRIGGER entries_au AFTER UPDATE ON entries BEGIN
                INSERT INTO entries_fts(entries_fts, rowid, title, content) VALUES ('delete', old.id, COALESCE(old.title, ''), old.content);
                INSERT INTO entries_fts(rowid, title, content) VALUES (new.id, COALESCE(new.title, ''), new.content);
            END;
            INSERT INTO entries (id, source_type, source_file, entry_date, title, content, content_hash)
            VALUES (42, 'journal', 'journals/old.pdf', '2022-05-01', 'Legacy', 'Legacy searchable insight.', 'hash-42');
            INSERT INTO processed_chunks (entry_id, chunk_index, chunk_hash, model_used, extract_count, status)
            VALUES (42, 0, 'chunk-42', 'test', 1, 'ok');
            INSERT INTO highlights (entry_id, quote, category, tags_json, score)
            VALUES (42, 'Legacy searchable insight.', 'insight', '["life"]', 5);
            """
        )
        conn.commit()
    finally:
        conn.close()

    # First init_db performs the rebuild migration; second call is idempotent.
    init_db(db_path)
    init_db(db_path)

    migrated = get_connection(db_path)
    try:
        ddl = migrated.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='entries'"
        ).fetchone()["sql"]
        assert "'reflection'" in ddl
        assert migrated.execute("PRAGMA foreign_key_check;").fetchall() == []

        # Original row ID and child FK rows preserved.
        legacy_entry = get_entry(migrated, 42)
        assert legacy_entry is not None
        assert legacy_entry["title"] == "Legacy"
        assert len(get_highlights_for_entry(migrated, 42)) == 1
        assert get_chunk_status(migrated, "chunk-42") == "ok"

        # FTS index rebuilt and returns legacy row.
        fts_hits = migrated.execute(
            "SELECT rowid FROM entries_fts WHERE entries_fts MATCH 'searchable'"
        ).fetchall()
        assert [int(r["rowid"]) for r in fts_hits] == [42]

        # Inserting a reflection entry now succeeds and stays FTS-synced.
        ref_id, created = insert_entry_if_new(
            migrated,
            source_type="reflection",
            source_file="reflections/winter_note.pdf",
            entry_date=None,
            title="winter_note",
            content="A calm undated reflection session.",
        )
        assert created is True
        assert ref_id > 42
        ref_fts = migrated.execute(
            "SELECT rowid FROM entries_fts WHERE entries_fts MATCH 'undated'"
        ).fetchall()
        assert [int(r["rowid"]) for r in ref_fts] == [ref_id]
    finally:
        migrated.close()
