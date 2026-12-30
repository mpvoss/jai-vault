from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from src.config import Settings, get_settings
from src.db import (
    compute_chunk_hash,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    record_processed_chunk,
)
from src.feedback_api import create_app
from src.open_loops import (
    get_open_loop_stats,
    list_open_loops,
    main,
    resolve_open_loop,
    send_open_loop_notification,
)


def _seed_open_loop(
    db_path: Path,
    *,
    quote: str,
    entry_date: str | None,
    is_open_loop: int = 1,
    score: int = 4,
) -> tuple[int, int]:
    conn = get_connection(db_path)
    try:
        eid, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/test.pdf",
            entry_date=entry_date,
            title="Worry",
            content=quote,
        )
        record_processed_chunk(
            conn,
            entry_id=eid,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", quote),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": quote,
                    "why_notable": "Open loop prediction.",
                    "category": "pattern",
                    "tags_json": ["anxiety", "career"],
                    "score": score,
                    "verified_verbatim": 1,
                    "is_open_loop": is_open_loop,
                }
            ],
        )
        hid = int(get_highlights_for_entry(conn, eid)[0]["id"])
        return eid, hid
    finally:
        conn.close()


def test_90_day_maturity_gate(tmp_db: Path) -> None:
    today = date(2026, 12, 29)
    date_40d = (today - timedelta(days=40)).strftime("%Y-%m-%d")
    date_120d = (today - timedelta(days=120)).strftime("%Y-%m-%d")

    _, h_young = _seed_open_loop(
        tmp_db,
        quote="I worry this 40-day-old project will fail completely.",
        entry_date=date_40d,
    )
    _, h_matured = _seed_open_loop(
        tmp_db,
        quote="I predict I will have to quit by next quarter.",
        entry_date=date_120d,
    )

    conn = get_connection(tmp_db)
    try:
        loops_90 = list_open_loops(conn, min_age_days=90, today_local=today)
        hids_90 = [loop["highlight_id"] for loop in loops_90]
        assert hids_90 == [h_matured]
        assert loops_90[0]["age_days"] == 120

        # With min_age_days=30, both are included
        loops_30 = list_open_loops(conn, min_age_days=30, today_local=today)
        hids_30 = [loop["highlight_id"] for loop in loops_30]
        assert set(hids_30) == {h_young, h_matured}
    finally:
        conn.close()


def test_outcome_upsert_filtering_and_stats(tmp_db: Path) -> None:
    today = date(2026, 12, 29)
    date_100d = (today - timedelta(days=100)).strftime("%Y-%m-%d")
    _, hid = _seed_open_loop(
        tmp_db,
        quote="I am certain the client meeting will be disastrous.",
        entry_date=date_100d,
    )

    conn = get_connection(tmp_db)
    try:
        # Initially unresolved
        unresolved = list_open_loops(conn, min_age_days=90, status_filter="unresolved", today_local=today)
        assert len(unresolved) == 1
        assert unresolved[0]["highlight_id"] == hid
        assert list_open_loops(conn, min_age_days=90, status_filter="resolved", today_local=today) == []

        stats_before = get_open_loop_stats(conn, min_age_days=90, today_local=today)
        assert stats_before["total_open_loops"] == 1
        assert stats_before["matured_count"] == 1
        assert stats_before["unresolved_matured_count"] == 1
        assert stats_before["resolved_count"] == 0
        assert stats_before["by_outcome"]["never_happened"] == 0

        # Resolve as never_happened
        with pytest.raises(ValueError, match="Invalid outcome_status"):
            resolve_open_loop(conn, highlight_id=hid, outcome_status="bogus_status")

        assert resolve_open_loop(conn, highlight_id=999999, outcome_status="never_happened") is None

        res = resolve_open_loop(
            conn,
            highlight_id=hid,
            outcome_status="never_happened",
            outcome_notes="Client was thrilled actually.",
        )
        assert res is not None
        assert res["outcome_status"] == "never_happened"
        assert res["outcome_notes"] == "Client was thrilled actually."

        # Idempotently update notes
        res2 = resolve_open_loop(
            conn,
            highlight_id=hid,
            outcome_status="never_happened",
            outcome_notes="Client meeting was great; signed contract.",
        )
        assert res2 is not None
        assert res2["outcome_notes"] == "Client meeting was great; signed contract."

        # Now in resolved filter, gone from unresolved
        assert list_open_loops(conn, min_age_days=90, status_filter="unresolved", today_local=today) == []
        resolved = list_open_loops(conn, min_age_days=90, status_filter="resolved", today_local=today)
        assert len(resolved) == 1
        assert resolved[0]["highlight_id"] == hid
        assert resolved[0]["outcome_status"] == "never_happened"

        stats_after = get_open_loop_stats(conn, min_age_days=90, today_local=today)
        assert stats_after["resolved_count"] == 1
        assert stats_after["unresolved_matured_count"] == 0
        assert stats_after["by_outcome"]["never_happened"] == 1
    finally:
        conn.close()


def test_fastapi_loops_endpoints_and_xss_safety(tmp_db: Path) -> None:
    today = date.today()
    date_100d = (today - timedelta(days=100)).strftime("%Y-%m-%d")
    raw_quote = "Worry about <3 and <script>alert('xss')</script> in predictions."
    _, hid = _seed_open_loop(
        tmp_db,
        quote=raw_quote,
        entry_date=date_100d,
    )

    client = TestClient(create_app(tmp_db))

    # GET /loops escapes raw html
    resp = client.get("/loops?min_age_days=90&status=unresolved")
    assert resp.status_code == 200
    html = resp.text
    assert "<script>alert('xss')</script>" not in html
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in html or "&lt;script&gt;" in html
    assert "&lt;3" in html
    assert "Open Loop &amp; Prediction Ledger" in html

    # POST /loops/{id}/resolve with JSON
    r_bad = client.post(f"/loops/{hid}/resolve", json={"outcome_status": "bogus"})
    assert r_bad.status_code == 422

    r_404 = client.post("/loops/999999/resolve", json={"outcome_status": "aged_well"})
    assert r_404.status_code == 404

    r_ok = client.post(
        f"/loops/{hid}/resolve",
        json={"outcome_status": "aged_well", "outcome_notes": "Spot on prediction."},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["outcome_status"] == "aged_well"

    # POST /loops/{id}/resolve with form data
    r_form = client.post(
        f"/loops/{hid}/resolve",
        data={"outcome_status": "never_happened", "outcome_notes": "Did not happen."},
    )
    assert r_form.status_code == 200
    assert r_form.json()["outcome_status"] == "never_happened"


def test_cli_and_notify_flow(
    tmp_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date.today()
    date_110d = (today - timedelta(days=110)).strftime("%Y-%m-%d")
    _, hid = _seed_open_loop(
        tmp_db,
        quote="Worried about the lease renewal next month.",
        entry_date=date_110d,
    )

    # CLI list
    assert main(["--db-path", str(tmp_db), "list", "--min-age-days", "90"]) == 0
    out_list = capsys.readouterr().out
    assert f"#{hid}" in out_list
    assert "Worried about the lease renewal" in out_list

    # CLI stats
    assert main(["--db-path", str(tmp_db), "stats"]) == 0
    out_stats = capsys.readouterr().out
    assert "Matured (>=90d)" in out_stats
    assert "Total open loops" in out_stats

    # CLI resolve
    assert (
        main(
            [
                "--db-path",
                str(tmp_db),
                "resolve",
                str(hid),
                "--outcome",
                "resolved_differently",
                "--notes",
                "Moved to a new place instead.",
            ]
        )
        == 0
    )
    out_resolve = capsys.readouterr().out
    assert f"Resolved #{hid} as 'resolved_differently'." in out_resolve

    # Reset to still_open so notify finds it
    conn = get_connection(tmp_db)
    try:
        resolve_open_loop(conn, highlight_id=hid, outcome_status="still_open")
    finally:
        conn.close()

    # CLI notify dry-run
    assert main(["--db-path", str(tmp_db), "notify", "--dry-run"]) == 0
    out_notify_dry = capsys.readouterr().out
    parsed_payload = json.loads(out_notify_dry)
    assert parsed_payload["title"].startswith("Reality Check")
    assert "Never Happened" in [a["label"] for a in parsed_payload["actions"]]

    # Mock ntfy send
    base = get_settings()
    settings = Settings(
        **{
            **base.__dict__,
            "db_path": tmp_db,
            "ntfy_base_url": "http://127.0.0.1:8082",
            "feedback_base_url": "http://127.0.0.1:8081",
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "msg123"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        conn = get_connection(tmp_db)
        try:
            sent = send_open_loop_notification(conn, settings, min_age_days=90, client=client)
            assert sent is not None
            assert sent["highlight_id"] == hid
        finally:
            conn.close()
