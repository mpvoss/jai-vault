from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from docx import Document

from src.db import get_connection, insert_entry_if_new, list_entries
from src.ingest import (
    clean_text,
    compute_entry_telemetry,
    extract_docx_text,
    ingest_directory,
    main,
    parse_books_docx,
    parse_books_pdf,
    parse_date_header,
    parse_journal_pdf,
    parse_reflection_pdf,
    parse_therapy_pdf,
)


def _write_text_pdf(path: Path, lines: list[tuple[str, float, float]]) -> None:
    """Create a PDF from (text, y_step_after, fontsize) tuples."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72.0
    for text, y_step, fontsize in lines:
        if text:
            page.insert_text((50, y), text, fontsize=fontsize)
        y += y_step
    doc.save(path)
    doc.close()


def _write_simple_pdf(path: Path, lines: list[str], *, line_step: float = 16.0) -> None:
    _write_text_pdf(path, [(line, line_step, 11.0) for line in lines])


def test_clean_text_artifacts() -> None:
    raw = "hi\x00there\r\nfi\ufb01 \ufb02ow \ufb00 \ufb03 \ufb04   \r\n\n\n\nend  "
    cleaned = clean_text(raw)
    assert cleaned == "hithere\nfifi flow ff ffi ffl\n\nend"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2019-03-04", "2019-03-04"),
        ("March 4, 2019", "2019-03-04"),
        ("March 4 2019", "2019-03-04"),
        ("8 Dec 2019", "2019-12-08"),
        ("Sun Dec 08 2019", "2019-12-08"),
        ("Sept 12, 2021", "2021-09-12"),
        ("2020 Jan 7", "2020-01-07"),
        ("03/04/2019", "2019-03-04"),
    ],
)
def test_parse_date_header_variety(raw: str, expected: str) -> None:
    assert parse_date_header(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "2021",
        "10:30 PM",
        "1999-05-01",
        "2032-01-01",
        "On March 4, 2019 I decided to finally take a long walk across town",
        "Decembur 14 2021",
    ],
)
def test_parse_date_header_rejects_false_positives(raw: str) -> None:
    assert parse_date_header(raw) is None


def test_journal_preamble_fix_and_suspicious_detection(tmp_path: Path) -> None:
    pdf_path = tmp_path / "journals" / "2021.pdf"
    _write_simple_pdf(
        pdf_path,
        [
            "Journal Export 2021",
            "Page 1",
            "March 4, 2021",
            "Started the morning calmly with coffee.",
            "Decembur 14 2021",
            "Kept writing even though the header was misspelled.",
        ],
    )

    entries, suspicious = parse_journal_pdf(pdf_path, "journals/2021.pdf")
    assert len(entries) == 1
    assert entries[0].entry_date == "2021-03-04"
    assert "Journal Export 2021" not in entries[0].content
    assert "Page 1" not in entries[0].content
    assert "Started the morning calmly with coffee." in entries[0].content

    suspicious_lines = [s.line_text for s in suspicious]
    assert "Journal Export 2021" in suspicious_lines
    assert "Decembur 14 2021" in suspicious_lines

    # Long preamble (>= 20 words) is emitted as separate undated entry
    long_preamble_pdf = tmp_path / "journals" / "long_preamble.pdf"
    _write_simple_pdf(
        long_preamble_pdf,
        [
            " ".join(f"word{i}" for i in range(8)),
            " ".join(f"word{i}" for i in range(8, 16)),
            " ".join(f"word{i}" for i in range(16, 22)),
            "2022-05-01",
            "Actual dated journal entry body text.",
        ],
    )
    entries2, _ = parse_journal_pdf(long_preamble_pdf, "journals/long_preamble.pdf")
    assert len(entries2) == 2
    assert entries2[0].entry_date is None
    assert entries2[0].title == "long_preamble (preamble)"
    assert entries2[1].entry_date == "2022-05-01"


def test_zero_llm_telemetry_and_backfill(tmp_db: Path, tmp_path: Path) -> None:
    future_text = "I think maybe I should probably call my friend tomorrow and I\u2019ll plan next week"
    t_future = compute_entry_telemetry(future_text, "2025-06-15")
    assert t_future.word_count == 15
    assert t_future.entry_year_month == "2025-06"
    assert t_future.pronoun_i_ratio == pytest.approx(4 / 15, abs=1e-4)
    assert t_future.hedge_density == pytest.approx(3 / 15, abs=1e-4)
    assert t_future.temporal_focus == "future"

    past_text = "Yesterday I walked home and talked about what had happened"
    t_past = compute_entry_telemetry(past_text, "2024-11-20")
    assert t_past.word_count == 10
    assert t_past.entry_year_month == "2024-11"
    assert t_past.temporal_focus == "past"

    # Insert row with NULL telemetry and run --backfill-telemetry
    conn = get_connection(tmp_db)
    try:
        entry_id, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/legacy.pdf",
            entry_date="2025-06-15",
            title="Legacy",
            content=future_text,
        )
        before = conn.execute("SELECT word_count FROM entries WHERE id = ?", (entry_id,)).fetchone()
        assert before["word_count"] is None
    finally:
        conn.close()

    rc = main(["--backfill-telemetry", "--db-path", str(tmp_db), "--raw-dir", str(tmp_path)])
    assert rc == 0

    conn = get_connection(tmp_db)
    try:
        after = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        assert after["word_count"] == 15
        assert after["entry_year_month"] == "2025-06"
        assert after["pronoun_i_ratio"] == pytest.approx(4 / 15, abs=1e-4)
        assert after["hedge_density"] == pytest.approx(3 / 15, abs=1e-4)
        assert after["temporal_focus"] == "future"
    finally:
        conn.close()


def test_idempotent_reingest_and_therapy_preservation(tmp_db: Path, tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    _write_simple_pdf(
        raw_dir / "journals" / "j1.pdf",
        ["2023-07-01", "A calm summer evening walking by the lake."],
    )
    _write_simple_pdf(
        raw_dir / "therapy" / "t1.pdf",
        [
            "General context notes before our first session.",
            "2023-07-10",
            "Discussed setting firmer boundaries with coworkers.",
        ],
    )
    _write_simple_pdf(
        raw_dir / "therapy" / "undated.pdf",
        ["Undated therapy reflection about noticing defensiveness early."],
    )

    first = ingest_directory(raw_dir=raw_dir, db_path=tmp_db)
    assert first.stats_by_source["journal"].entries_inserted == 1
    assert first.stats_by_source["therapy"].entries_inserted == 3

    second = ingest_directory(raw_dir=raw_dir, db_path=tmp_db)
    assert second.stats_by_source["journal"].entries_inserted == 0
    assert second.stats_by_source["journal"].duplicates_skipped == 1
    assert second.stats_by_source["therapy"].entries_inserted == 0
    assert second.stats_by_source["therapy"].duplicates_skipped == 3

    conn = get_connection(tmp_db)
    try:
        therapy_rows = list_entries(conn, source_type="therapy")
        assert len(therapy_rows) == 3
        undated_titles = {r["title"] for r in therapy_rows if r["entry_date"] is None}
        assert undated_titles == {"t1", "undated"}
        assert all(r["entry_year_month"] == "2023-07" for r in therapy_rows if r["entry_date"])
    finally:
        conn.close()

    # Verify standalone therapy parser directly
    t_entries, _ = parse_therapy_pdf(raw_dir / "therapy" / "t1.pdf", "therapy/t1.pdf")
    assert len(t_entries) == 2
    assert t_entries[0].entry_date is None


def test_books_parser_after_before_and_loose_exceptions(tmp_path: Path) -> None:
    # "after" layout with vertical gap > 1.6 * median line height (~15pt * 1.6 = 24pt)
    after_pdf = tmp_path / "books" / "notes_after.pdf"
    _write_text_pdf(
        after_pdf,
        [
            ("• Small habits compound remarkably over time", 15.0, 11.0),
            ("• Focus on systems instead of goals", 15.0, 11.0),
            ("This is a loose unbulleted note ending in a period.", 15.0, 11.0),
            ("Atomic Habits", 42.0, 11.0),
            ("• Deep work requires scheduled distraction-free blocks", 15.0, 11.0),
            ("• Embrace boredom to rebuild concentration", 15.0, 11.0),
            ("Deep Work", 42.0, 11.0),
            ("• Trailing orphan bullet kept safe", 15.0, 11.0),
        ],
    )

    after_entries = parse_books_pdf(after_pdf, "books/notes_after.pdf", title_position="auto")
    assert [e.title for e in after_entries] == [
        "Atomic Habits",
        "Deep Work",
        "notes_after (Unsorted)",
    ]
    assert "This is a loose unbulleted note ending in a period." in after_entries[0].content
    assert "Deep work requires scheduled" in after_entries[1].content
    assert "Trailing orphan bullet kept safe" in after_entries[2].content

    # "before" layout auto-detection
    before_pdf = tmp_path / "books" / "notes_before.pdf"
    _write_text_pdf(
        before_pdf,
        [
            ("Atomic Habits", 15.0, 11.0),
            ("• Small habits compound over time", 15.0, 11.0),
            ("• Environment design beats willpower", 42.0, 11.0),
            ("Deep Work", 15.0, 11.0),
            ("• Protect long uninterrupted mornings", 15.0, 11.0),
            ("• Track deep work hours visibly", 15.0, 11.0),
        ],
    )

    before_entries = parse_books_pdf(before_pdf, "books/notes_before.pdf", title_position="auto")
    assert [e.title for e in before_entries] == ["Atomic Habits", "Deep Work"]
    assert "Environment design beats willpower" in before_entries[0].content
    assert "Track deep work hours visibly" in before_entries[1].content


def test_cli_dry_run_and_preview_books(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    raw_dir = tmp_path / "raw"
    db_path = tmp_path / "vault.db"
    _write_text_pdf(
        raw_dir / "books" / "reading.pdf",
        [
            ("• First key lesson from the book", 15.0, 11.0),
            ("• Second key lesson from the book", 15.0, 11.0),
            ("Good Strategy Bad Strategy", 42.0, 11.0),
        ],
    )

    rc = main(
        [
            "--raw-dir",
            str(raw_dir),
            "--db-path",
            str(db_path),
            "--dry-run",
            "--preview-books",
        ]
    )
    assert rc == 0
    assert not db_path.exists()
    out = capsys.readouterr().out
    assert "=== Personal Digest Ingest Sanity Audit ===" in out
    assert "Good Strategy Bad Strategy" in out
    assert "[Parsed Books Preview]" in out


def test_reflection_pdf_single_entry_and_telemetry(tmp_db: Path, tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    ref_pdf = raw_dir / "reflections" / "2026" / "end_of_year_session.pdf"
    ref_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text((50, 72), "2025-01-10")
    page1.insert_text((50, 90), "I think maybe I should reflect on this single session.")
    page2 = doc.new_page()
    page2.insert_text((50, 72), "Decembur 14 2024")
    page2.insert_text((50, 90), "Second page belongs to the very same reflection entry.")
    doc.save(ref_pdf)
    doc.close()

    parsed = parse_reflection_pdf(ref_pdf, "reflections/2026/end_of_year_session.pdf")
    assert len(parsed) == 1
    assert parsed[0].source_type == "reflection"
    assert parsed[0].entry_date is None
    assert parsed[0].title == "end_of_year_session"
    assert "2025-01-10" in parsed[0].content
    assert "Second page belongs to the very same reflection entry." in parsed[0].content

    report = ingest_directory(raw_dir=raw_dir, db_path=tmp_db, source_filter="reflection")
    assert report.stats_by_source["reflection"].pdfs_scanned == 1
    assert report.stats_by_source["reflection"].entries_inserted == 1
    assert report.suspicious_headers == []

    conn = get_connection(tmp_db)
    try:
        rows = list_entries(conn, source_type="reflection")
        assert len(rows) == 1
        assert rows[0]["entry_date"] is None
        assert rows[0]["entry_year_month"] is None
        assert rows[0]["title"] == "end_of_year_session"
        assert rows[0]["word_count"] > 10
        assert rows[0]["pronoun_i_ratio"] > 0
        assert rows[0]["hedge_density"] > 0
        assert rows[0]["temporal_focus"] in ("past", "present", "future", "mixed")
    finally:
        conn.close()


def test_docx_journal_reflection_and_lock_file_skip(tmp_db: Path, tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    journal_dir = raw_dir / "journals"
    ref_dir = raw_dir / "reflections"
    journal_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    # Journal .docx with two dated entries + table row
    j_doc = Document()
    j_doc.add_paragraph("2025-04-01")
    j_doc.add_paragraph("Yesterday I walked home and reflected on what had happened.")
    table = j_doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Mood"
    table.cell(0, 1).text = "Calm"
    table.cell(1, 0).text = "Energy"
    table.cell(1, 1).text = "High"
    j_doc.add_paragraph("2025-04-02")
    j_doc.add_paragraph("Tomorrow I will plan next week carefully and maybe call my friend.")
    j_path = journal_dir / "spring_journal.docx"
    j_doc.save(j_path)

    # Ensure table extraction joins non-empty cells with " | "
    extracted = extract_docx_text(j_path)
    assert "Mood | Calm" in extracted
    assert "Energy | High" in extracted

    # Reflection .docx with embedded date-like lines (must stay single undated entry)
    r_doc = Document()
    r_doc.add_paragraph("2024-11-05")
    r_doc.add_paragraph("I think maybe this single-session reflection belongs together.")
    r_doc.add_paragraph("2024-11-06")
    r_doc.add_paragraph("Second paragraph stays inside the exact same reflection.")
    r_doc.save(ref_dir / "autumn_session.docx")

    # Word temp lock file must be skipped even though it ends in .docx
    (journal_dir / "~$spring_journal.docx").write_text("lock", encoding="utf-8")
    (ref_dir / "~$autumn_session.docx").write_text("lock", encoding="utf-8")

    report = ingest_directory(raw_dir=raw_dir, db_path=tmp_db)
    assert report.stats_by_source["journal"].pdfs_scanned == 1
    assert report.stats_by_source["journal"].entries_inserted == 2
    assert report.stats_by_source["reflection"].pdfs_scanned == 1
    assert report.stats_by_source["reflection"].entries_inserted == 1

    conn = get_connection(tmp_db)
    try:
        j_rows = list_entries(conn, source_type="journal")
        assert [r["entry_date"] for r in j_rows] == ["2025-04-01", "2025-04-02"]
        assert "Mood | Calm" in j_rows[0]["content"]
        assert j_rows[0]["temporal_focus"] == "past"
        assert j_rows[1]["temporal_focus"] == "future"
        assert j_rows[1]["hedge_density"] > 0

        r_rows = list_entries(conn, source_type="reflection")
        assert len(r_rows) == 1
        assert r_rows[0]["entry_date"] is None
        assert r_rows[0]["entry_year_month"] is None
        assert r_rows[0]["title"] == "autumn_session"
        assert "2024-11-05" in r_rows[0]["content"]
        assert "Second paragraph stays inside" in r_rows[0]["content"]
    finally:
        conn.close()


def test_docx_books_parser_auto_before_and_after(tmp_path: Path) -> None:
    books_dir = tmp_path / "books"
    books_dir.mkdir(parents=True, exist_ok=True)

    # "before" layout using Word Heading + List Bullet styles (no literal bullet char)
    before_doc = Document()
    before_doc.add_heading("The Creative Act", level=2)
    before_doc.add_paragraph("Pay attention to fleeting ideas immediately.", style="List Bullet")
    before_doc.add_paragraph("Separate creation from editing.", style="List Bullet")
    before_doc.add_paragraph("")
    p_bold = before_doc.add_paragraph()
    run = p_bold.add_run("Four Thousand Weeks")
    run.bold = True
    before_doc.add_paragraph("Accept finite time rather than optimizing endlessly.", style="List Bullet")
    before_path = books_dir / "reading_before.docx"
    before_doc.save(before_path)

    before_entries = parse_books_docx(before_path, "books/reading_before.docx", title_position="auto")
    assert [e.title for e in before_entries] == ["The Creative Act", "Four Thousand Weeks"]
    assert "Separate creation from editing." in before_entries[0].content
    assert "Accept finite time" in before_entries[1].content

    # "after" layout using List Bullet notes followed by Heading title
    after_doc = Document()
    after_doc.add_paragraph("Small changes compound quietly over years.", style="List Bullet")
    after_doc.add_paragraph("Make good habits obvious and easy.", style="List Bullet")
    after_doc.add_heading("Atomic Habits", level=1)
    after_doc.add_paragraph("")
    after_doc.add_paragraph("Protect long uninterrupted focus blocks.", style="List Bullet")
    after_doc.add_heading("Deep Work", level=1)
    after_path = books_dir / "reading_after.docx"
    after_doc.save(after_path)

    after_entries = parse_books_docx(after_path, "books/reading_after.docx", title_position="auto")
    assert [e.title for e in after_entries] == ["Atomic Habits", "Deep Work"]
    assert "Make good habits obvious" in after_entries[0].content
    assert "Protect long uninterrupted focus blocks." in after_entries[1].content

    # Explicit title_position override works identically
    forced_after = parse_books_docx(after_path, "books/reading_after.docx", title_position="after")
    assert [e.title for e in forced_after] == ["Atomic Habits", "Deep Work"]
