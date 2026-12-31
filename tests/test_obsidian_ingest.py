from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient

from src.db import (
    compute_chunk_hash,
    get_connection,
    init_db,
    list_entries,
    record_processed_chunk,
)
from src.embeddings import _load_missing_targets
from src.ingest import (
    IngestConfig,
    clean_obsidian_markdown,
    derive_folder_context,
    format_audit_report,
    ingest_directory,
    load_ingest_config,
    parse_date_header,
    parse_markdown_file,
    parse_obsidian_frontmatter,
    save_ingest_config,
    scan_raw_sources,
)
from src.jai_api import create_jai_app
from src.preprocess import build_user_prompt, verify_verbatim


def test_obsidian_frontmatter_and_markdown_cleaning() -> None:
    raw = """\ufeff---
title: "[[Deep Work]] Notes"
author: [[Cal Newport]]
date: 2024-08-19
tags:
  - #book/focus
  - career/burnout
related: [[People/Valeria]]
---
Tags: #reading #deep-work
Felt #anxious about [[CAM Project|the migration]] and talked to [[People/Valeria|Valeria]].
![[diagram.png]]
![[Other Note#Section|linked note]]
%%secret private draft comment%%
```dataview
TABLE file.name FROM "Daily"
```
```python
#include <stdio.h>
x = a[[0]]
```
Inline code `#FAFAF9` and `[[not_a_link]]` stay intact.
> [!warning]+ Watch out
> - [ ] Fix retry backoff
- [x] Ship release
"""
    fm, body = parse_obsidian_frontmatter(raw)
    assert fm.title == "Deep Work Notes"
    assert fm.author == "Cal Newport"
    assert fm.entry_date == "2024-08-19"
    assert "book/focus" in fm.tags
    assert "career/burnout" in fm.tags
    assert "Valeria" in fm.links

    cleaned, inline_tags, inline_links = clean_obsidian_markdown(body)
    assert "reading" in inline_tags
    assert "deep-work" in inline_tags
    assert "anxious" in inline_tags
    assert "include" not in inline_tags
    assert "fafaf9" not in inline_tags
    assert "CAM Project" in inline_links
    assert "Valeria" in inline_links
    assert "Other Note" in inline_links
    assert "not_a_link" not in inline_links

    assert "Tags: #reading" not in cleaned
    assert "diagram.png" not in cleaned
    assert "secret private draft comment" not in cleaned
    assert "dataview" not in cleaned.lower()
    assert "Felt anxious about the migration and talked to Valeria." in cleaned
    assert "#include <stdio.h>" in cleaned
    assert "x = a[[0]]" in cleaned
    assert "`#FAFAF9`" in cleaned
    assert "`[[not_a_link]]`" in cleaned
    assert "> Warning: Watch out" in cleaned
    assert "- Ship release" in cleaned


def test_frontmatter_flow_tags_and_verbatim_verification(tmp_path: Path) -> None:
    md_path = tmp_path / "note.md"
    md_path.write_text(
        "---\ntags: [career/burnout, anxiety]\n---\n"
        "Felt #anxious about [[CAM Project|the migration]] all afternoon.\n",
        encoding="utf-8",
    )
    entries, _, skipped = parse_markdown_file(md_path, "obsidian/note.md")
    assert not skipped
    assert len(entries) == 1
    entry = entries[0]
    assert set(entry.entry_tags) >= {"career/burnout", "anxiety", "anxious"}
    assert "CAM Project" in entry.entry_links

    ok, flag = verify_verbatim(
        "Felt anxious about the migration all afternoon.", entry.content
    )
    assert ok is True
    assert flag == 1


def test_markdown_granularity_and_date_resolution(tmp_path: Path) -> None:
    # 1. Single daily note from filename
    daily = tmp_path / "2024-08-19.md"
    daily.write_text("Long quiet morning walk before work.", encoding="utf-8")
    entries, _, skipped = parse_markdown_file(
        daily, "obsidian/Daily Notes/2024-08-19.md", default_source_type="journal"
    )
    assert not skipped
    assert len(entries) == 1
    assert entries[0].source_type == "journal"
    assert entries[0].entry_date == "2024-08-19"
    assert entries[0].title is None
    assert entries[0].is_single_file is True

    # 2. Running log with >= 2 markdown date headers
    assert parse_date_header("## 2024-08-19") == "2024-08-19"
    assert parse_date_header("**Aug 22, 2024**") == "2024-08-22"
    running = tmp_path / "running.md"
    running.write_text(
        "---\ntags: [log]\n---\n"
        "## 2024-08-19\nFirst day reflection #mood.\n\n"
        "## Aug 22, 2024\nSecond day reflection with [[Alex]].\n",
        encoding="utf-8",
    )
    split_entries, _, _ = parse_markdown_file(
        running, "journals/running.md", default_source_type="journal", is_standard_folder=True
    )
    assert len(split_entries) == 2
    assert split_entries[0].entry_date == "2024-08-19"
    assert "log" in split_entries[0].entry_tags
    assert "mood" in split_entries[0].entry_tags
    assert split_entries[1].entry_date == "2024-08-22"
    assert "Alex" in split_entries[1].entry_links
    assert all(not e.is_single_file for e in split_entries)

    # 3. Book note stays 1 entry despite ## Chapter headings
    book = tmp_path / "deep-work.md"
    book.write_text(
        "---\ntitle: Deep Work\nauthor: [[Cal Newport]]\ntype: book\n---\n"
        "## Chapter 1\nFocus without distraction.\n\n"
        "## Chapter 2\nEmbrace boredom.\n",
        encoding="utf-8",
    )
    book_entries, _, _ = parse_markdown_file(book, "obsidian/Reading/deep-work.md")
    assert len(book_entries) == 1
    assert book_entries[0].source_type == "book"
    assert book_entries[0].title == "Deep Work — Cal Newport"
    assert book_entries[0].is_single_file is True


def test_scan_raw_sources_config_and_sparse_pdf(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "journals").mkdir(parents=True)
    # Create an image-only / blank 1-page PDF
    doc = pymupdf.open()
    doc.new_page()
    doc.save(raw / "journals" / "scan.pdf")
    doc.close()

    # Obsidian vault layout
    vault = raw / "obsidian"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / ".obsidian" / "app.json").write_text("{}", encoding="utf-8")
    (vault / ".trash").mkdir()
    (vault / ".trash" / "deleted.md").write_text("ignored", encoding="utf-8")
    (vault / "Templates").mkdir()
    (vault / "Templates" / "daily.md").write_text("template", encoding="utf-8")
    (vault / "Attachments").mkdir()
    (vault / "Attachments" / "note.md").write_text("attach note", encoding="utf-8")
    (vault / "Daily Notes").mkdir()
    (vault / "Daily Notes" / "2025-01-01.md").write_text("hello", encoding="utf-8")
    (vault / "Daily Notes" / "2025-01-02.md").write_text("world", encoding="utf-8")
    (vault / "Daily Notes" / "drawing.excalidraw.md").write_text("{}", encoding="utf-8")
    (vault / "Work Wiki").mkdir()
    (vault / "Work Wiki" / "runbook.md").write_text("ops doc", encoding="utf-8")
    (vault / "DatedMisc").mkdir()
    (vault / "DatedMisc" / "2025-03-01.md").write_text("a", encoding="utf-8")
    (vault / "DatedMisc" / "2025-03-02.md").write_text("b", encoding="utf-8")

    # Apply override for Work Wiki -> skip
    cfg_path = tmp_path / "vault" / "ingest_config.json"
    cfg = IngestConfig(folder_overrides={"obsidian/Work Wiki": "skip"})
    save_ingest_config(cfg_path, cfg)
    loaded_cfg = load_ingest_config(cfg_path)
    assert loaded_cfg.folder_overrides == {"obsidian/Work Wiki": "skip"}

    folders = scan_raw_sources(raw, loaded_cfg)
    by_path = {f.rel_path: f for f in folders}

    # Standard 4 appear first in canonical order
    assert [f.rel_path for f in folders[:4]] == [
        "journals",
        "therapy",
        "books",
        "reflections",
    ]
    assert by_path["journals"].status == "ready"
    assert by_path["therapy"].status == "missing"
    assert by_path["books"].status == "missing"
    assert by_path["reflections"].status == "missing"

    assert "obsidian/.obsidian" not in by_path
    assert "obsidian/.trash" not in by_path
    assert by_path["obsidian/Templates"].inferred_source_type == "skip"
    assert by_path["obsidian/Attachments"].inferred_source_type == "skip"
    assert by_path["obsidian/Daily Notes"].inferred_source_type == "journal"
    assert by_path["obsidian/Daily Notes"].total_files == 2  # excludes .excalidraw.md
    assert by_path["obsidian/DatedMisc"].inferred_source_type == "journal"
    assert by_path["obsidian/Work Wiki"].effective_source_type == "skip"
    assert by_path["obsidian/Work Wiki"].override_active is True

    # Dry-run flags sparse PDF
    db_path = tmp_path / "vault" / "vault.db"
    report = ingest_directory(raw_dir=raw, db_path=db_path, dry_run=True)
    assert len(report.sparse_pdfs) == 1
    assert report.sparse_pdfs[0][0] == "journals/scan.pdf"
    assert report.sparse_pdfs[0][1] == 1
    assert report.sparse_pdfs[0][2] == 0.0
    audit_text = format_audit_report(report)
    assert "Sparse / Image-Only PDFs" in audit_text
    assert "journals/scan.pdf" in audit_text
    assert "updated=" in audit_text


def test_live_edit_upsert_preserves_boosted_highlights_and_chunk_cache(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    notes_dir = raw / "reflections" / "Career"
    notes_dir.mkdir(parents=True)
    note = notes_dir / "promo.md"
    initial_body = (
        "Keeping this exact insight sentence about steady craft over hype.\n"
        "This old paragraph will be deleted on the next edit."
    )
    note.write_text(f"---\ntags: [career/growth]\n---\n{initial_body}\n", encoding="utf-8")

    db_path = tmp_path / "vault.db"
    r1 = ingest_directory(raw_dir=raw, db_path=db_path)
    assert r1.stats_by_source["reflection"].entries_inserted == 1

    conn = get_connection(db_path)
    try:
        entry = list_entries(conn)[0]
        eid = int(entry["id"])
        ch = compute_chunk_hash("reflection", entry["content"])
        record_processed_chunk(
            conn,
            entry_id=eid,
            chunk_index=0,
            chunk_hash=ch,
            model_used="test",
            status="ok",
            highlights=[
                {
                    "quote": "Keeping this exact insight sentence about steady craft over hype.",
                    "category": "insight",
                    "tags": ["career"],
                    "score": 5,
                },
                {
                    "quote": "This old paragraph will be deleted on the next edit.",
                    "category": "pattern",
                    "tags": ["old"],
                    "score": 4,
                },
            ],
        )
        # Boost surviving highlight
        conn.execute(
            "UPDATE highlights SET boost_count = 3 WHERE quote LIKE 'Keeping this exact%'"
        )
        # Add dummy entry embedding
        conn.execute(
            "INSERT INTO embeddings (target_type, target_id, model_name, vector_blob, dimensions) "
            "VALUES ('entry', ?, 'm', ?, 1)",
            (eid, b"\x00\x00\x80?"),
        )
        conn.commit()
    finally:
        conn.close()

    # Edit note: keep first sentence, replace second sentence with brand new text
    updated_body = (
        "Keeping this exact insight sentence about steady craft over hype.\n"
        "Fresh brand new reflection text mentioning quasar."
    )
    note.write_text(
        f"---\ntags: [career/growth, leadership]\n---\n{updated_body}\n",
        encoding="utf-8",
    )

    r2 = ingest_directory(raw_dir=raw, db_path=db_path)
    assert r2.stats_by_source["reflection"].entries_updated == 1

    conn = get_connection(db_path)
    try:
        entries = list_entries(conn)
        assert len(entries) == 1
        fts_hits = conn.execute(
            "SELECT rowid FROM entries_fts WHERE entries_fts MATCH 'quasar'"
        ).fetchall()
        assert len(fts_hits) == 1

        hls = conn.execute(
            "SELECT quote, boost_count FROM highlights WHERE entry_id = ?", (eid,)
        ).fetchall()
        assert len(hls) == 1
        assert "Keeping this exact" in hls[0]["quote"]
        assert int(hls[0]["boost_count"]) == 3

        emb_count = conn.execute(
            "SELECT COUNT(*) FROM embeddings WHERE target_type = 'entry' AND target_id = ?",
            (eid,),
        ).fetchone()[0]
        assert emb_count == 0
    finally:
        conn.close()


def test_context_headers_embeddings_and_api_tag_matching(tmp_path: Path) -> None:
    assert derive_folder_context("obsidian/Reflections/Career/Promotion.md") == "Career"
    assert derive_folder_context("obsidian/Areas/Health/sleep.md") == "Areas / Health"
    assert derive_folder_context("journals/2024/q3.md") is None
    assert derive_folder_context("journals/2024/08/entry.md") is None
    assert derive_folder_context("journals/export.pdf") is None

    prompt = build_user_prompt(
        "reflection",
        "2024-08-19",
        "Promotion",
        "Some body text.",
        folder_context="Career",
        author_tags=["career/burnout", "growth"],
        linked_notes=["Valeria", "CAM Project"],
    )
    assert "Folder: Career" in prompt
    assert "Author Tags: career/burnout, growth" in prompt
    assert "Linked Notes: Valeria, CAM Project" in prompt

    db_path = tmp_path / "vault.db"
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO entries (source_type, source_file, entry_date, title, content, content_hash, entry_tags_json, entry_links_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "reflection",
                "obsidian/Career/note.md",
                "2024-08-19",
                "Burnout Note",
                "Feeling stretched at work.",
                "hash1",
                json.dumps(["career/burnout", "sleep"]),
                json.dumps(["CAM Project"]),
            ),
        )
        eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO highlights (entry_id, quote, category, tags_json, score) VALUES (?, ?, ?, ?, ?)",
            (eid, "Feeling stretched at work.", "pattern", json.dumps(["career/burnout"]), 4),
        )
        conn.commit()

        missing = _load_missing_targets(conn, "entry", "nomic-embed-text")
        assert len(missing) == 1
        assert "Folder: Career" in missing[0][1]
        assert "Tags: career/burnout, sleep" in missing[0][1]
        assert "Burnout Note" in missing[0][1]
    finally:
        conn.close()

    client = TestClient(create_jai_app(db_path=db_path))
    meta = client.get("/api/meta").json()
    tag_map = {item["name"]: item["count"] for item in meta["top_tags"]}
    assert tag_map["career/burnout"] == 1  # not double-counted
    assert tag_map["sleep"] == 1  # surfaced from entry_tags_json

    for q_tag in ("career", "burnout", "career/burnout", "sleep"):
        resp = client.get(f"/api/entries?tag={q_tag}").json()
        assert resp["total"] == 1
        assert resp["items"][0]["entry_tags"] == ["career/burnout", "sleep"]
        assert resp["items"][0]["entry_links"] == ["CAM Project"]


def test_legacy_db_migration_adds_obsidian_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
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
            temporal_focus TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        "INSERT INTO entries (source_type, source_file, entry_date, title, content, content_hash) "
        "VALUES ('journal', 'journals/old.pdf', '2020-01-01', NULL, 'Old entry text.', 'oldhash')"
    )
    conn.commit()
    conn.close()

    init_db(db_path)
    conn = get_connection(db_path)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(entries)").fetchall()}
        assert "entry_tags_json" in cols
        assert "entry_links_json" in cols
        row = conn.execute("SELECT entry_tags_json, entry_links_json FROM entries").fetchone()
        assert row["entry_tags_json"] == "[]"
        assert row["entry_links_json"] == "[]"
    finally:
        conn.close()
