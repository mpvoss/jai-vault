from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from src.config import Settings, get_settings
from src.db import (
    compute_chunk_hash,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    log_delivery,
    record_processed_chunk,
)
from src.digest import (
    build_ntfy_payload,
    compute_weight,
    main,
    run_digest,
    select_daily_highlights,
)


def _add_entry_highlight(
    db_path: Path,
    *,
    source_type: str,
    entry_date: str | None,
    title: str | None,
    quote: str,
    score: int = 4,
    category: str = "insight",
    tags: list[str] | None = None,
    muted: int = 0,
    boost_count: int = 0,
) -> tuple[int, int]:
    conn = get_connection(db_path)
    try:
        eid, _ = insert_entry_if_new(
            conn,
            source_type=source_type,
            source_file=f"{source_type}s/test.pdf",
            entry_date=entry_date,
            title=title,
            content=quote,
        )
        record_processed_chunk(
            conn,
            entry_id=eid,
            chunk_index=0,
            chunk_hash=compute_chunk_hash(source_type, quote),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": quote,
                    "why_notable": "Notable line.",
                    "category": category,
                    "tags_json": tags if tags is not None else ["reflection"],
                    "score": score,
                    "verified_verbatim": 1,
                }
            ],
        )
        hid = int(get_highlights_for_entry(conn, eid)[0]["id"])
        if muted or boost_count:
            with conn:
                conn.execute(
                    "UPDATE highlights SET muted = ?, boost_count = ? WHERE id = ?",
                    (muted, boost_count, hid),
                )
        return eid, hid
    finally:
        conn.close()


def _test_settings(tmp_path: Path, *, ntfy_token: str = "") -> Settings:
    base = get_settings()
    return Settings(
        **{
            **base.__dict__,
            "db_path": tmp_path / "vault.db",
            "tailscale_ip": "100.64.0.10",
            "feedback_port": 8081,
            "feedback_base_url": "http://100.64.0.10:8081",
            "ntfy_port": 8082,
            "ntfy_base_url": "http://100.64.0.10:8082",
            "ntfy_topic": "personal-digest",
            "ntfy_token": ntfy_token,
        }
    )


def test_exclusion_filters_muted_score_and_cooldown(tmp_db: Path) -> None:
    now = datetime(2026, 12, 29, 14, 0, 0, tzinfo=UTC)
    today = date(2026, 12, 29)

    _, h_muted = _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2025-01-01", title=None,
        quote="Muted quote should never appear.", score=5, muted=1,
    )
    _, h_low = _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2025-01-02", title=None,
        quote="Low score quote stays excluded.", score=3,
    )
    _, h_recent = _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2025-01-03", title=None,
        quote="Recently sent quote stays on cooldown.", score=5,
    )
    _, h_expired = _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2025-01-04", title=None,
        quote="Quote sent 91 days ago is eligible again.", score=4,
    )

    conn = get_connection(tmp_db)
    try:
        log_delivery(
            conn, h_recent, sent_at=(now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        )
        log_delivery(
            conn, h_expired, sent_at=(now - timedelta(days=91)).strftime("%Y-%m-%d %H:%M:%S")
        )
        picks = select_daily_highlights(
            conn,
            source_types=("journal",),
            per_source=5,
            min_score=4,
            cooldown_days=90,
            today_local=today,
            now_utc=now,
            rng=random.Random(42),
        )
        picked_ids = {int(c["highlight_id"]) for c, _ in picks}
        assert picked_ids == {h_expired}
        assert h_muted not in picked_ids
        assert h_low not in picked_ids
        assert h_recent not in picked_ids
    finally:
        conn.close()


def test_on_this_day_priority_and_same_year_exclusion(tmp_db: Path, tmp_path: Path) -> None:
    today = date(2026, 12, 29)
    now = datetime(2026, 12, 29, 14, 0, 0, tzinfo=UTC)
    settings = _test_settings(tmp_path)

    _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2025-06-01", title=None,
        quote="Heavily boosted non-matching date.", score=5, boost_count=10,
    )
    _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2026-12-29", title=None,
        quote="Same year entry should not match OTD.", score=5, boost_count=10,
    )
    _, h_otd = _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2020-12-29", title=None,
        quote="Prior year matching month and day.", score=4, boost_count=0,
    )

    conn = get_connection(tmp_db)
    try:
        picks = select_daily_highlights(
            conn,
            source_types=("journal",),
            per_source=1,
            min_score=4,
            cooldown_days=90,
            today_local=today,
            now_utc=now,
            rng=random.Random(7),
        )
        assert len(picks) == 1
        cand, is_otd = picks[0]
        assert int(cand["highlight_id"]) == h_otd
        assert is_otd is True

        payload = build_ntfy_payload(cand, settings, is_on_this_day=is_otd)
        assert payload["title"] == "Journal - Dec 29, 2020 (On This Day)"
    finally:
        conn.close()


def test_weighting_formula_and_seeded_bias() -> None:
    w_high = compute_weight(score=5, boost_count=3)
    w_low = compute_weight(score=4, boost_count=0)
    assert w_high == pytest.approx(22.5)
    assert w_low == pytest.approx(4.0)
    assert w_high > w_low
    # Boost cap at 10
    assert compute_weight(score=5, boost_count=99) == compute_weight(score=5, boost_count=10)


def test_book_payload_actions_and_paired_note_hook(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path)
    candidate = {
        "highlight_id": 108,
        "entry_id": 42,
        "source_type": "book",
        "entry_date": None,
        "title": "Deep Work",
        "quote": "Clarity about what matters provides clarity about what does not.",
        "category": "book_idea",
        "tags_json": json.dumps(["focus", "priorities"]),
    }
    payload = build_ntfy_payload(
        candidate,
        settings,
        is_on_this_day=False,
        paired_note={"label": "Journal - Mar 4, 2021", "quote": "Saying no saved my week."},
    )
    assert payload["topic"] == "personal-digest"
    assert payload["title"] == "Book - Deep Work"
    assert payload["click"] == "http://100.64.0.10:8081/entry/42?highlight_id=108"
    assert "book_idea | #focus #priorities" in payload["message"]
    assert 'Paired (Journal - Mar 4, 2021): "Saying no saved my week."' in payload["message"]
    assert payload["actions"] == [
        {
            "action": "http",
            "label": "Keep",
            "url": "http://100.64.0.10:8081/feedback/108/keep",
            "method": "POST",
            "clear": False,
        },
        {
            "action": "http",
            "label": "Mute",
            "url": "http://100.64.0.10:8081/feedback/108/mute",
            "method": "POST",
            "clear": True,
        },
        {
            "action": "view",
            "label": "Context",
            "url": "http://100.64.0.10:8081/entry/42?highlight_id=108",
        },
    ]


def test_publish_failure_atomicity_success_token_and_dry_run(
    tmp_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _add_entry_highlight(
        tmp_db, source_type="journal", entry_date="2024-03-04", title=None,
        quote="Keep testing failure paths explicitly.", score=5, category="funny",
        tags=["humor"],
    )
    settings = _test_settings(tmp_path, ntfy_token="secret-tok")

    # Dry run does not write to delivery_log
    rc_dry = run_digest(
        db_path=tmp_db,
        settings=settings,
        dry_run=True,
        today_local=date(2026, 12, 29),
        rng=random.Random(1),
    )
    assert rc_dry == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert len(dry_out) == 1
    assert dry_out[0]["title"] == "Journal - Mar 4, 2024"

    conn = get_connection(tmp_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM delivery_log").fetchone()[0] == 0
    finally:
        conn.close()

    # HTTP 500 leaves delivery_log empty and returns non-zero
    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with httpx.Client(transport=httpx.MockTransport(fail_handler)) as fail_client:
        rc_fail = run_digest(
            db_path=tmp_db,
            settings=settings,
            http_client=fail_client,
            today_local=date(2026, 12, 29),
            rng=random.Random(1),
        )
    assert rc_fail == 1
    conn = get_connection(tmp_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM delivery_log").fetchone()[0] == 0
    finally:
        conn.close()

    # HTTP 200 sends Authorization header and logs delivery
    seen_headers: dict[str, str] = {}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        return httpx.Response(200, json={"id": "abc"})

    with httpx.Client(transport=httpx.MockTransport(ok_handler)) as ok_client:
        rc_ok = run_digest(
            db_path=tmp_db,
            settings=settings,
            http_client=ok_client,
            today_local=date(2026, 12, 29),
            rng=random.Random(1),
        )
    assert rc_ok == 0
    assert seen_headers.get("authorization") == "Bearer secret-tok"
    conn = get_connection(tmp_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM delivery_log").fetchone()[0] == 1
    finally:
        conn.close()


def test_reflection_payload_and_selection(tmp_db: Path, tmp_path: Path) -> None:
    _add_entry_highlight(
        tmp_db,
        source_type="reflection",
        entry_date=None,
        title="quiet_evening_reflection",
        quote="Slowing down revealed what actually mattered.",
        score=5,
        category="insight",
        tags=["clarity", "values"],
    )
    settings = _test_settings(tmp_path)
    conn = get_connection(tmp_db)
    try:
        picks = select_daily_highlights(
            conn,
            source_types=("reflection",),
            per_source=1,
            min_score=4,
            cooldown_days=90,
            today_local=date(2026, 12, 29),
            rng=random.Random(7),
        )
    finally:
        conn.close()

    assert len(picks) == 1
    cand, is_otd = picks[0]
    assert is_otd is False
    payload = build_ntfy_payload(cand, settings, is_on_this_day=is_otd)
    assert payload["title"] == "Reflection - quiet_evening_reflection"
    assert "insight | #clarity #values" in payload["message"]

    # CLI --dry-run on empty DB path
    assert main(["--db-path", str(tmp_path / "missing.db"), "--dry-run"]) == 0
