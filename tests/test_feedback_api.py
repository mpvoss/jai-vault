from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from src.db import (
    compute_chunk_hash,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    log_delivery,
    record_processed_chunk,
)
from src.feedback_api import create_app, locate_quote_span, main, validate_bind_ip


def _seed_entry_and_highlight(
    db_path: Path,
    *,
    content: str,
    quote: str,
) -> tuple[int, int, int]:
    conn = get_connection(db_path)
    try:
        entry_id, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2025.pdf",
            entry_date="2025-07-04",
            title="Independence",
            content=content,
        )
        record_processed_chunk(
            conn,
            entry_id=entry_id,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", content),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": quote,
                    "why_notable": "Important moment.",
                    "category": "insight",
                    "tags_json": ["clarity", "humor"],
                    "score": 5,
                    "verified_verbatim": 1,
                }
            ],
        )
        highlight_id = int(get_highlights_for_entry(conn, entry_id)[0]["id"])
        delivery_id = log_delivery(conn, highlight_id, sent_at="2025-07-05 09:00:00")
        return entry_id, highlight_id, delivery_id
    finally:
        conn.close()


def test_health_endpoint(tmp_db: Path) -> None:
    client = TestClient(create_app(tmp_db))
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_keep_and_mute_feedback_endpoints(tmp_db: Path) -> None:
    _, hid, did = _seed_entry_and_highlight(
        tmp_db,
        content="Learning to pause before reacting changes everything.",
        quote="pause before reacting changes everything.",
    )
    client = TestClient(create_app(tmp_db))

    # Unknown IDs -> 404
    assert client.post("/feedback/999999/keep").status_code == 404
    assert client.post("/feedback/999999/mute").status_code == 404

    # Mute sets muted=1 and updates delivery_log
    r_mute = client.post(f"/feedback/{hid}/mute")
    assert r_mute.status_code == 200
    assert r_mute.json() == {
        "status": "ok",
        "highlight_id": hid,
        "action": "muted",
        "boost_count": 0,
        "muted": 1,
    }
    conn = get_connection(tmp_db)
    try:
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (did,)
        ).fetchone()["action_taken"]
        assert action == "muted"
    finally:
        conn.close()

    # Keep increments boost_count, clears muted=0, updates delivery_log
    r_keep = client.post(f"/feedback/{hid}/keep")
    assert r_keep.status_code == 200
    assert r_keep.json() == {
        "status": "ok",
        "highlight_id": hid,
        "action": "kept",
        "boost_count": 1,
        "muted": 0,
    }
    conn = get_connection(tmp_db)
    try:
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (did,)
        ).fetchone()["action_taken"]
        assert action == "kept"
    finally:
        conn.close()


def test_entry_context_highlighting_xss_and_viewed_context(tmp_db: Path) -> None:
    content = (
        "Intro <3 <script>alert(1)</script>\n"
        "I didn\u2019t realize self-\nsabotage hides behind perfectionism.\n"
        "Outro line."
    )
    quote = "I didn't realize self-sabotage hides behind perfectionism."
    eid, hid, did = _seed_entry_and_highlight(tmp_db, content=content, quote=quote)

    # Confirm tolerant span locator directly
    span = locate_quote_span(content, quote)
    assert span is not None
    assert "perfectionism." in content[span[0] : span[1]]

    client = TestClient(create_app(tmp_db))

    # 404 for unknown entry
    assert client.get("/entry/999999").status_code == 404

    # First view logs 'viewed_context' when action_taken is NULL
    resp = client.get(f"/entry/{eid}?highlight_id={hid}")
    assert resp.status_code == 200
    html = resp.text
    assert '<mark id="active-highlight">' in html
    assert "perfectionism.</mark>" in html
    # Raw XSS payload must be escaped
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;3" in html
    assert "#clarity" in html
    assert "#humor" in html

    conn = get_connection(tmp_db)
    try:
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (did,)
        ).fetchone()["action_taken"]
        assert action == "viewed_context"
    finally:
        conn.close()

    # Keep then revisit: viewed_context must NOT overwrite 'kept'
    assert client.post(f"/feedback/{hid}/keep").status_code == 200
    assert client.get(f"/entry/{eid}?highlight_id={hid}").status_code == 200

    conn = get_connection(tmp_db)
    try:
        action = conn.execute(
            "SELECT action_taken FROM delivery_log WHERE id = ?", (did,)
        ).fetchone()["action_taken"]
        assert action == "kept"
    finally:
        conn.close()


def test_wildcard_bind_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="wildcard address"):
        validate_bind_ip("0.0.0.0")
    with pytest.raises(ValueError, match="wildcard address"):
        validate_bind_ip("::")

    monkeypatch.setenv("TAILSCALE_IP", "0.0.0.0")
    with pytest.raises(ValueError, match="wildcard address"):
        main()


def test_docker_compose_and_ntfy_config() -> None:
    project_root = Path(__file__).resolve().parent.parent
    compose_path = project_root / "docker-compose.yml"
    ntfy_cfg_path = project_root / "ntfy" / "server.yml"

    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    ports = compose["services"]["ntfy"]["ports"]
    assert len(ports) == 1
    assert ports[0].startswith("${TAILSCALE_IP:-127.0.0.1}:")
    assert "0.0.0.0" not in ports[0]

    ntfy_cfg = yaml.safe_load(ntfy_cfg_path.read_text(encoding="utf-8"))
    assert ntfy_cfg["cache-file"] == "/var/cache/ntfy/cache.db"
    assert ntfy_cfg["cache-duration"] == "72h"
    assert "upstream-base-url" not in ntfy_cfg
