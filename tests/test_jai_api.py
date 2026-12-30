from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src.db import (
    compute_chunk_hash,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    log_delivery,
    record_processed_chunk,
)
from src.jai_api import create_jai_app, main, validate_bind_ip


def _seed_rich_vault(db_path: Path) -> dict[str, Any]:
    conn = get_connection(db_path)
    try:
        # Entry 1: 2021-03-10 positive + Valeria + Project A
        e1, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2021.pdf",
            entry_date="2021-03-10",
            title="Spring Walk",
            content="Walked with Valeria and felt clarity about leaving the old role.",
            word_count=120,
            entry_year_month="2021-03",
            pronoun_i_ratio=0.05,
            hedge_density=0.01,
            temporal_focus="present",
        )
        record_processed_chunk(
            conn,
            entry_id=e1,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", "e1"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Walked with Valeria and felt clarity about leaving the old role.",
                    "why_notable": "Strong turning point.",
                    "category": "insight",
                    "tags_json": ["career", "friends"],
                    "score": 5,
                    "verified_verbatim": 1,
                    "valence": 0.8,
                    "energy": 4,
                    "emotions": ["clarity", "gratitude"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": ["Valeria"],
                    "is_open_loop": False,
                }
            ],
        )
        h1 = int(get_highlights_for_entry(conn, e1)[0]["id"])

        # Entry 2: 2021-05-28 sarcastic negative + real negative (tests end-of-month inclusive stop="2021-05")
        e2, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2021.pdf",
            entry_date="2021-05-28",
            title="Deadline Chaos",
            content="My sleep schedule is held together by spite and cold brew. Terrified the launch will implode.",
            word_count=200,
            entry_year_month="2021-05",
            pronoun_i_ratio=0.09,
            hedge_density=0.03,
            temporal_focus="future",
        )
        record_processed_chunk(
            conn,
            entry_id=e2,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", "e2"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "My sleep schedule is held together by spite and cold brew.",
                    "why_notable": "Dark humor.",
                    "category": "funny",
                    "tags_json": ["burnout", "humor"],
                    "score": 4,
                    "verified_verbatim": 1,
                    "valence": -0.6,
                    "energy": 3,
                    "emotions": ["humor", "exhaustion"],
                    "sarcasm_flag": True,
                    "locus_of_control": "mixed",
                    "entities": ["Valeria"],
                    "is_open_loop": False,
                },
                {
                    "quote": "Terrified the launch will implode.",
                    "why_notable": "Prediction open loop.",
                    "category": "pattern",
                    "tags_json": ["career", "anxiety"],
                    "score": 4,
                    "verified_verbatim": 1,
                    "valence": -0.5,
                    "energy": 5,
                    "emotions": ["anxiety"],
                    "sarcasm_flag": False,
                    "locus_of_control": "external",
                    "entities": ["CAM Project"],
                    "is_open_loop": True,
                },
            ],
        )
        h2_rows = get_highlights_for_entry(conn, e2)
        h_sarc = int(h2_rows[0]["id"])
        h_loop = int(h2_rows[1]["id"])

        # Add 105 extra journal entries to confirm no silent 100-row cap
        for i in range(105):
            day = (date(2022, 1, 1) + timedelta(days=i)).isoformat()
            insert_entry_if_new(
                conn,
                source_type="journal",
                source_file="journals/2022.pdf",
                entry_date=day,
                title=f"Day {i}",
                content=f"Unique archival token xyzzy{i} on {day}.",
                word_count=50,
                entry_year_month=day[:7],
                pronoun_i_ratio=0.04,
                hedge_density=0.01,
                temporal_focus="present",
            )

        return {"e1": e1, "e2": e2, "h1": h1, "h_sarc": h_sarc, "h_loop": h_loop}
    finally:
        conn.close()


def test_health_meta_and_entries_filters(tmp_db: Path) -> None:
    _seed_rich_vault(tmp_db)
    client = TestClient(create_jai_app(tmp_db))

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    health = r_health.json()
    assert health["status"] == "ok"
    assert health["entry_count"] == 107
    assert health["highlight_count"] == 3
    assert health["has_embeddings"] is False

    r_meta = client.get("/api/meta")
    assert r_meta.status_code == 200
    meta = r_meta.json()
    assert meta["months"] == ["2021-03", "2021-05", "2022-01", "2022-02", "2022-03", "2022-04"]
    assert meta["min_date"] == "2021-03-10"
    assert meta["top_tags"][0]["name"] == "career"
    assert meta["top_entities"][0] == {"name": "Valeria", "count": 2}

    # Inclusive end-of-month stop="2021-05" includes 2021-05-28
    r_may = client.get("/api/entries?start=2021-03&stop=2021-05")
    assert r_may.status_code == 200
    may_data = r_may.json()
    assert may_data["total"] == 2
    assert {item["entry_date"] for item in may_data["items"]} == {"2021-03-10", "2021-05-28"}

    # FTS search
    r_fts = client.get("/api/entries?q=xyzzy42")
    assert r_fts.status_code == 200
    assert r_fts.json()["total"] == 1
    assert "xyzzy42" in r_fts.json()["items"][0]["content"]

    # Not capped at 100 rows
    r_all = client.get("/api/entries?limit=500")
    assert r_all.status_code == 200
    assert r_all.json()["total"] == 107
    assert len(r_all.json()["items"]) == 107

    # Random entry endpoint
    r_rand = client.get("/api/entries/random?source_type=journal")
    assert r_rand.status_code == 200
    assert r_rand.json()["source_type"] == "journal"


def test_timeline_and_factors_sarcasm_discount(tmp_db: Path) -> None:
    _seed_rich_vault(tmp_db)
    client = TestClient(create_jai_app(tmp_db))

    # discount_sarcasm=True excludes sarcastic -0.6; only -0.5 remains
    tl_disc = client.get(
        "/api/analytics/timeline?start=2021-05&stop=2021-05&discount_sarcasm=true"
    ).json()
    assert len(tl_disc) == 1
    assert tl_disc[0]["negative_valence"] == pytest.approx(-0.5)

    # discount_sarcasm=False averages -0.6 and -0.5 -> -0.55
    tl_raw = client.get(
        "/api/analytics/timeline?start=2021-05&stop=2021-05&discount_sarcasm=false"
    ).json()
    assert len(tl_raw) == 1
    assert tl_raw[0]["negative_valence"] == pytest.approx(-0.55)

    # Factors: burnout tag only appears on sarcastic negative highlight
    fac_disc = client.get(
        "/api/analytics/factors?start=2021-03&stop=2021-05&dimension=tag&discount_sarcasm=true"
    ).json()
    assert "burnout" not in [x["name"] for x in fac_disc["negative"]]

    fac_raw = client.get(
        "/api/analytics/factors?start=2021-03&stop=2021-05&dimension=tag&discount_sarcasm=false"
    ).json()
    assert "burnout" in [x["name"] for x in fac_raw["negative"]]


def test_entities_dense_months_heatmap_and_psychology(tmp_db: Path) -> None:
    _seed_rich_vault(tmp_db)
    client = TestClient(create_jai_app(tmp_db))

    entities = client.get(
        "/api/analytics/entities?start=2021-03&stop=2021-05&discount_sarcasm=true"
    ).json()
    assert entities[0]["name"] == "Valeria"
    history = entities[0]["history"]
    assert [h["date"] for h in history] == ["2021-03", "2021-04", "2021-05"]
    assert history[0]["value"] == pytest.approx(0.8)
    assert history[1]["value"] is None
    assert history[1]["mentions"] == 0
    assert history[2]["mentions"] == 1
    assert history[2]["value"] == pytest.approx(0.0)  # sarcastic negative discounted

    hm = client.get("/api/analytics/heatmap?year=2021").json()
    assert hm["years"] == [2021, 2022]
    assert len(hm["days"]) == 2
    assert hm["days"][0]["date"] == "2021-03-10"

    psych = client.get(
        "/api/analytics/psychology?start=2021-01&stop=2021-06&bucket=quarter"
    ).json()
    assert len(psych["locus_series"]) == 2
    assert psych["locus_series"][0] == {
        "period": "2021-Q1",
        "internal": 1,
        "external": 0,
        "mixed": 0,
    }
    assert psych["locus_series"][1] == {
        "period": "2021-Q2",
        "internal": 0,
        "external": 1,
        "mixed": 1,
    }
    assert len(psych["top_emotions"]) > 0
    assert len(psych["emotion_series"]) == 2


def test_embeddings_unavailable_and_mutations(tmp_db: Path) -> None:
    ids = _seed_rich_vault(tmp_db)
    client = TestClient(create_jai_app(tmp_db))

    assert client.get("/api/analytics/lifemap").json() == {
        "available": False,
        "model_name": None,
        "items": [],
    }
    assert client.get("/api/analytics/recurring-loops").json() == {
        "available": False,
        "model_name": None,
        "items": [],
    }

    r_keep = client.post(f"/api/highlights/{ids['h1']}/keep")
    assert r_keep.status_code == 200
    assert r_keep.json()["boost_count"] == 1

    r_mute = client.post(f"/api/highlights/{ids['h1']}/mute")
    assert r_mute.status_code == 200
    assert r_mute.json()["muted"] == 1

    r_loops = client.get("/api/open-loops?min_age_days=90&status=unresolved")
    assert r_loops.status_code == 200
    assert len(r_loops.json()["items"]) == 1

    r_res = client.post(
        f"/api/open-loops/{ids['h_loop']}/resolve",
        json={"outcome_status": "never_happened", "outcome_notes": "Shipped fine."},
    )
    assert r_res.status_code == 200
    assert r_res.json()["outcome_status"] == "never_happened"

    r_bad = client.post(
        f"/api/open-loops/{ids['h_loop']}/resolve",
        json={"outcome_status": "invalid"},
    )
    assert r_bad.status_code == 422


def test_bind_guard_and_cors_allowlist(
    tmp_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="wildcard address"):
        validate_bind_ip("0.0.0.0")
    with pytest.raises(ValueError, match="wildcard address"):
        validate_bind_ip("::")

    monkeypatch.setenv("TAILSCALE_IP", "0.0.0.0")
    with pytest.raises(ValueError, match="wildcard address"):
        main()

    monkeypatch.setenv("TAILSCALE_IP", "127.0.0.1")
    client = TestClient(create_jai_app(tmp_db))

    r_evil = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert r_evil.headers.get("access-control-allow-origin") is None

    r_ok = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r_ok.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_reflection_undated_entries_factors_open_loops_and_get_by_id(tmp_db: Path) -> None:
    _seed_rich_vault(tmp_db)
    conn = get_connection(tmp_db)
    try:
        ref_id, _ = insert_entry_if_new(
            conn,
            source_type="reflection",
            source_file="reflections/clarity.pdf",
            entry_date=None,
            title="clarity",
            content="Undated reflection about deep serenity and future choices.",
            word_count=9,
            entry_year_month=None,
            pronoun_i_ratio=0.0,
            hedge_density=0.0,
            temporal_focus="future",
        )
        record_processed_chunk(
            conn,
            entry_id=ref_id,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("reflection", "ref1"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Undated reflection about deep serenity and future choices.",
                    "why_notable": "Core anchor.",
                    "category": "insight",
                    "tags_json": ["serenity"],
                    "score": 5,
                    "valence": 0.9,
                    "energy": 3,
                    "emotions_json": ["calm"],
                    "sarcasm_flag": 0,
                    "locus_of_control": "internal",
                    "entities_json": ["Retreat"],
                    "is_open_loop": 1,
                }
            ],
        )
    finally:
        conn.close()

    client = TestClient(create_jai_app(tmp_db))

    # /api/meta includes reflection count
    meta = client.get("/api/meta").json()
    assert meta["source_counts"]["reflection"] == 1

    # /api/entries?source_type=reflection automatically includes undated rows
    r_ref = client.get("/api/entries?source_type=reflection&start=2021-01&stop=2021-12")
    assert r_ref.status_code == 200
    assert r_ref.json()["total"] == 1
    assert r_ref.json()["items"][0]["title"] == "clarity"

    # GET /api/entries/{entry_id} fetches single entry directly (and 404 when missing)
    r_one = client.get(f"/api/entries/{ref_id}")
    assert r_one.status_code == 200
    assert r_one.json()["id"] == ref_id
    assert len(r_one.json()["highlights"]) == 1
    assert client.get("/api/entries/999999").status_code == 404

    # /api/entries/random and analytics endpoints accept source_type=reflection
    assert client.get("/api/entries/random?source_type=reflection").status_code == 200
    assert client.get("/api/analytics/timeline?source_type=reflection").status_code == 200
    assert client.get("/api/analytics/entities?source_type=reflection").status_code == 200
    assert client.get("/api/analytics/heatmap?source_type=reflection").status_code == 200
    assert client.get("/api/analytics/psychology?source_type=reflection").status_code == 200
    assert client.get("/api/analytics/lifemap?source_type=reflection").status_code == 200

    # /api/analytics/factors includes undated reflection highlights under all and reflection
    fac_all = client.get(
        "/api/analytics/factors?start=2021-03&stop=2021-05&source_type=all&dimension=tag"
    ).json()
    assert "serenity" in [x["name"] for x in fac_all["positive"]]

    fac_ref = client.get(
        "/api/analytics/factors?start=2021-03&stop=2021-05&source_type=reflection&dimension=tag"
    ).json()
    assert [x["name"] for x in fac_ref["positive"]] == ["serenity"]

    # Undated reflection open loop is excluded from total_open_loops (only dated loop counted)
    loops = client.get("/api/open-loops?min_age_days=90&status=unresolved").json()
    assert loops["stats"]["total_open_loops"] == 1


def test_insights_dossier_fallback_sample_and_file(
    tmp_db: Path, tmp_path: Path
) -> None:
    _seed_rich_vault(tmp_db)
    empty_profile_dir = tmp_path / "empty_profile"
    empty_profile_dir.mkdir()

    client = TestClient(create_jai_app(tmp_db, profile_dir=empty_profile_dir))

    # 1. Empty profile_dir -> 200 OK with graceful telemetry_only state
    r_empty = client.get("/api/insights/dossier")
    assert r_empty.status_code == 200
    d_empty = r_empty.json()
    assert d_empty["available"] is False
    assert d_empty["source"] == "telemetry_only"
    assert d_empty["profile_summary"] is None
    assert d_empty["header"]["total_entries"] == 107
    assert len(d_empty["telemetry_strip"]) == 5

    # 2. ?include_sample=true falls back to synthetic sample_dossier.json
    r_sample = client.get("/api/insights/dossier?include_sample=true")
    assert r_sample.status_code == 200
    d_sample = r_sample.json()
    assert d_sample["available"] is True
    assert d_sample["source"] == "sample"
    assert d_sample["profile_summary"] is not None
    assert len(d_sample["profile_summary"]["headline"]) > 5

    # 3. Existing dossier.json in profile_dir is returned directly
    sample_path = Path(__file__).resolve().parent.parent / "data" / "profile" / "sample_dossier.json"
    sample_data = json.loads(sample_path.read_text(encoding="utf-8"))
    sample_data["profile_summary"]["headline"] = "Custom Workspace Dossier Headline"
    (empty_profile_dir / "dossier.json").write_text(
        json.dumps(sample_data), encoding="utf-8"
    )

    r_real = client.get("/api/insights/dossier")
    assert r_real.status_code == 200
    d_real = r_real.json()
    assert d_real["available"] is True
    assert d_real["source"] == "dossier"
    assert d_real["profile_summary"]["headline"] == "Custom Workspace Dossier Headline"


def test_resurfaced_highlights_cooldown_and_mute(tmp_db: Path) -> None:
    ids = _seed_rich_vault(tmp_db)
    # Add a 4th high-signal highlight from a different source (book) so we verify 3-card variety
    conn = get_connection(tmp_db)
    try:
        book_eid, _ = insert_entry_if_new(
            conn,
            source_type="book",
            source_file="books/notes.pdf",
            entry_date=None,
            title="Synthetic Book",
            content="Clear systems beat heroic effort over long horizons.",
            word_count=8,
            entry_year_month=None,
            pronoun_i_ratio=0.0,
            hedge_density=0.0,
            temporal_focus="present",
        )
        record_processed_chunk(
            conn,
            entry_id=book_eid,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("book", "book-resurface-1"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Clear systems beat heroic effort over long horizons.",
                    "why_notable": "Core principle.",
                    "category": "book_idea",
                    "tags_json": ["systems"],
                    "score": 5,
                    "valence": 0.7,
                    "energy": 3,
                    "emotions_json": ["clarity"],
                    "sarcasm_flag": 0,
                    "locus_of_control": "internal",
                    "entities_json": [],
                    "is_open_loop": 0,
                }
            ],
        )
        h_book = int(get_highlights_for_entry(conn, book_eid)[0]["id"])
    finally:
        conn.close()

    client = TestClient(create_jai_app(tmp_db))

    r1 = client.get("/api/highlights/resurfaced?limit=3&min_score=4&cooldown_days=90&seed=test1")
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["total_eligible"] == 4
    assert len(body1["items"]) == 3
    # Deterministic for same seed
    r1_repeat = client.get("/api/highlights/resurfaced?limit=3&min_score=4&cooldown_days=90&seed=test1")
    assert [it["highlight_id"] for it in r1_repeat.json()["items"]] == [
        it["highlight_id"] for it in body1["items"]
    ]

    # Log delivery inside 90-day cooldown -> excluded from resurfaced
    conn = get_connection(tmp_db)
    try:
        recent_ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        log_delivery(conn, ids["h1"], sent_at=recent_ts)
    finally:
        conn.close()

    r2 = client.get("/api/highlights/resurfaced?limit=3&min_score=4&cooldown_days=90&seed=test1")
    assert r2.status_code == 200
    eligible_ids_2 = {it["highlight_id"] for it in r2.json()["items"]}
    assert ids["h1"] not in eligible_ids_2
    assert r2.json()["total_eligible"] == 3

    # Mute (Skip) h_book -> excluded from resurfaced
    assert client.post(f"/api/highlights/{h_book}/mute").status_code == 200
    r3 = client.get("/api/highlights/resurfaced?limit=3&min_score=4&cooldown_days=90&seed=test1")
    assert r3.status_code == 200
    assert r3.json()["total_eligible"] == 2
    assert h_book not in {it["highlight_id"] for it in r3.json()["items"]}


def test_feed_pagination_sarcasm_and_feedback_cooldown(tmp_db: Path) -> None:
    ids = _seed_rich_vault(tmp_db)
    conn = get_connection(tmp_db)
    try:
        extra_eid, _ = insert_entry_if_new(
            conn,
            source_type="reflection",
            source_file="reflections/2025.pdf",
            entry_date="2025-12-31",
            title="Year End",
            content="Goal one. Goal two. Pattern three.",
            word_count=271,
            entry_year_month="2025-12",
            pronoun_i_ratio=0.048,
            hedge_density=0.01,
            temporal_focus="future",
        )
        record_processed_chunk(
            conn,
            entry_id=extra_eid,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("reflection", "feed-test-chunk"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Goal one for the coming year.",
                    "why_notable": "Clear intention.",
                    "category": "goal",
                    "tags_json": ["goals"],
                    "score": 4,
                    "valence": 0.5,
                    "energy": 4,
                    "sarcasm_flag": 0,
                },
                {
                    "quote": "Goal two for sustainable pacing.",
                    "why_notable": "Second goal.",
                    "category": "goal",
                    "tags_json": ["pacing"],
                    "score": 3,
                    "valence": 0.3,
                    "energy": 3,
                    "sarcasm_flag": 0,
                },
            ],
        )
    finally:
        conn.close()

    client = TestClient(create_jai_app(tmp_db))

    # 1. Sarcasm discount hides funny sarcastic quote when discount_sarcasm=true
    r_funny_disc = client.get("/api/feed?category=funny&discount_sarcasm=true&seed=42")
    assert r_funny_disc.status_code == 200
    assert r_funny_disc.json()["items"] == []
    assert r_funny_disc.json()["has_more"] is False

    r_funny_raw = client.get("/api/feed?category=funny&discount_sarcasm=false&seed=42")
    assert r_funny_raw.status_code == 200
    assert len(r_funny_raw.json()["items"]) == 1
    assert r_funny_raw.json()["items"][0]["highlight_id"] == ids["h_sarc"]

    # 2. Telemetry formatting & min_score filter (Home carousels pass min_score=4)
    r_goals_4 = client.get("/api/feed?category=goal&min_score=4&seed=42").json()
    assert len(r_goals_4["items"]) == 1
    assert r_goals_4["items"][0]["telemetry"] == {"words": 271, "i_ratio": "4.8%"}

    r_goals_3 = client.get("/api/feed?category=goal&min_score=3&seed=42").json()
    assert len(r_goals_3["items"]) == 2

    # 3. Deterministic blake2b pagination + mid-session "seen" stability via session_ts
    # With discount_sarcasm=true and min_score=3, there are 4 non-sarcastic highlights total.
    full = client.get("/api/feed?seed=99&offset=0&limit=10&discount_sarcasm=true").json()
    full_ids = [it["highlight_id"] for it in full["items"]]
    assert len(full_ids) == 4

    page1 = client.get("/api/feed?seed=99&offset=0&limit=2&discount_sarcasm=true").json()
    assert page1["seed"] == 99
    assert page1["has_more"] is True
    session_ts = page1["session_ts"]
    p1_ids = [it["highlight_id"] for it in page1["items"]]
    assert p1_ids == full_ids[:2]

    # Mark the first card on page 1 as "seen" mid-session
    seen_hid = p1_ids[0]
    r_seen = client.post("/api/feedback", json={"highlight_id": seen_hid, "action": "seen"})
    assert r_seen.status_code == 200
    assert r_seen.json()["seen"] is True
    assert r_seen.json()["muted"] == 0

    # Page 2 using the same session_ts does NOT skip full_ids[2]
    page2 = client.get(
        f"/api/feed?seed=99&offset=2&limit=2&discount_sarcasm=true&session_ts={session_ts}"
    ).json()
    assert page2["has_more"] is False
    assert [it["highlight_id"] for it in page2["items"]] == full_ids[2:]

    # Fresh load / Reseed (no session_ts) excludes seen_hid during 90-day cooldown
    fresh = client.get("/api/feed?seed=99&offset=0&limit=10&discount_sarcasm=true").json()
    assert seen_hid not in [it["highlight_id"] for it in fresh["items"]]
    assert len(fresh["items"]) == 3

    # exclude_seen=false returns seen_hid with seen=True
    incl_seen = client.get(
        "/api/feed?seed=99&offset=0&limit=10&discount_sarcasm=true&exclude_seen=false"
    ).json()
    by_id = {it["highlight_id"]: it for it in incl_seen["items"]}
    assert by_id[seen_hid]["seen"] is True

    # 4. POST /api/feedback "like", "skip", 404, and 422 validation
    like_hid = full_ids[1]
    r_like = client.post("/api/feedback", json={"highlight_id": like_hid, "action": "like"})
    assert r_like.status_code == 200
    assert r_like.json()["liked"] is True
    assert r_like.json()["boost_count"] == 1

    r_unlike = client.post("/api/feedback", json={"highlight_id": like_hid, "action": "unlike"})
    assert r_unlike.status_code == 200
    assert r_unlike.json()["liked"] is False
    assert r_unlike.json()["boost_count"] == 0

    r_skip = client.post("/api/feedback", json={"highlight_id": like_hid, "action": "skip"})
    assert r_skip.status_code == 200
    assert r_skip.json()["muted"] == 1

    after_skip = client.get("/api/feed?seed=99&offset=0&limit=10&discount_sarcasm=true").json()
    assert like_hid not in [it["highlight_id"] for it in after_skip["items"]]

    assert client.post("/api/feedback", json={"highlight_id": 999999, "action": "like"}).status_code == 404
    assert client.post("/api/feedback", json={"highlight_id": like_hid, "action": "bogus"}).status_code == 422


def test_archive_search_aware_heatmap_sources_and_factors(tmp_db: Path) -> None:
    _seed_rich_vault(tmp_db)
    conn = get_connection(tmp_db)
    try:
        # Add a therapy entry matching Valeria and an undated reflection matching Valeria
        e_th, _ = insert_entry_if_new(
            conn,
            source_type="therapy",
            source_file="therapy/2021.pdf",
            entry_date="2021-03-10",
            title="Therapy Session",
            content="Discussed boundaries with Valeria in session.",
            word_count=90,
            entry_year_month="2021-03",
            pronoun_i_ratio=0.06,
            hedge_density=0.01,
            temporal_focus="present",
        )
        record_processed_chunk(
            conn,
            entry_id=e_th,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("therapy", "e_th"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Discussed boundaries with Valeria in session.",
                    "why_notable": "Boundary insight.",
                    "category": "insight",
                    "tags_json": ["boundaries", "friends"],
                    "score": 4,
                    "verified_verbatim": 1,
                    "valence": 0.4,
                    "energy": 3,
                    "emotions": ["relief"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": ["Valeria"],
                    "is_open_loop": False,
                }
            ],
        )
        insert_entry_if_new(
            conn,
            source_type="reflection",
            source_file="reflections/notes.pdf",
            entry_date=None,
            title="Undated Reflection",
            content="Valeria always brings clarity to hard decisions.",
            word_count=40,
            entry_year_month=None,
            pronoun_i_ratio=0.03,
            hedge_density=0.0,
            temporal_focus="mixed",
        )
    finally:
        conn.close()

    client = TestClient(create_jai_app(tmp_db))

    # 1. /api/entries returns filtered source_counts across all sources even when source_type=journal
    r_entries = client.get("/api/entries?q=Valeria&source_type=journal")
    assert r_entries.status_code == 200
    data = r_entries.json()
    assert data["total"] == 1
    assert data["source_counts"] == {"journal": 1, "therapy": 1, "book": 0, "reflection": 1}

    # Exact entry_date excludes undated reflections
    r_exact = client.get("/api/entries?entry_date=2021-03-10&include_undated=true")
    assert r_exact.status_code == 200
    assert r_exact.json()["total"] == 2
    assert r_exact.json()["source_counts"] == {"journal": 1, "therapy": 1, "book": 0, "reflection": 0}

    # FTS punctuation fallback does not error
    r_punct = client.get("/api/entries?q=Valeria.&include_undated=true")
    assert r_punct.status_code == 200
    assert r_punct.json()["total"] == 3

    # 2. /api/analytics/factors scopes drivers to q / entity / entry_date
    r_fac_q = client.get("/api/analytics/factors?q=boundaries&dimension=tag")
    assert r_fac_q.status_code == 200
    assert [x["name"] for x in r_fac_q.json()["positive"]] == ["boundaries", "friends"]
    assert r_fac_q.json()["negative"] == []

    # 3. /api/analytics/heatmap returns match counts when q is active
    r_hm = client.get("/api/analytics/heatmap?year=2021&source_type=all&q=Valeria")
    assert r_hm.status_code == 200
    hm = r_hm.json()
    assert hm["filter_active"] is True
    assert hm["matching_entries"] == 2
    assert hm["matching_days"] == 1
    assert hm["matching_year_counts"] == {"2021": 2}
    by_date = {d["date"]: d for d in hm["days"]}
    assert by_date["2021-03-10"]["match_entry_count"] == 2
    assert by_date["2021-05-28"]["match_entry_count"] == 0
