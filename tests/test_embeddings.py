from __future__ import annotations

import json
import random
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import pytest

from src.config import Settings, get_settings
from src.db import (
    compute_chunk_hash,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    record_processed_chunk,
)
from src.digest import run_digest
from src.embeddings import (
    DEFAULT_BEDROCK_EMBED_MODEL,
    _invoke_bedrock_embed,
    backfill_embeddings,
    compute_lifemap_2d,
    deserialize_vector,
    detect_recurring_loops,
    embed_texts,
    find_paired_highlight,
    strip_template_prefixes,
    upsert_embedding,
)


def _seed_highlight(
    db_path: Path,
    *,
    source_type: str,
    entry_date: str | None,
    title: str | None,
    quote: str,
    category: str = "insight",
    tags: list[str] | None = None,
    entities: list[str] | None = None,
    score: int = 5,
    valence: float | None = 0.1,
    energy: int | None = 3,
) -> tuple[int, int]:
    conn = get_connection(db_path)
    try:
        eid, _ = insert_entry_if_new(
            conn,
            source_type=source_type,
            source_file=f"{source_type}s/f.pdf",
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
                    "why_notable": "Seeded.",
                    "category": category,
                    "tags_json": tags or ["habits"],
                    "score": score,
                    "verified_verbatim": 1,
                    "valence": valence,
                    "energy": energy,
                    "entities": entities or [],
                }
            ],
        )
        hid = int(get_highlights_for_entry(conn, eid)[0]["id"])
        return eid, hid
    finally:
        conn.close()


def test_idempotent_backfill_and_l2_normalization(tmp_db: Path) -> None:
    _seed_highlight(
        tmp_db,
        source_type="journal",
        entry_date="2025-01-10",
        title="Entry A",
        quote="Habits require lowering friction.",
    )
    _seed_highlight(
        tmp_db,
        source_type="book",
        entry_date=None,
        title="Atomic Habits",
        quote="Make good cues obvious.",
        category="book_idea",
    )

    call_count = 0

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.url.path == "/api/embed"
        body = json.loads(request.content.decode("utf-8"))
        n = len(body["input"])
        vecs = [[3.0, 4.0, 0.0] for _ in range(n)]
        return httpx.Response(200, json={"embeddings": vecs})

    conn = get_connection(tmp_db)
    try:
        with httpx.Client(transport=httpx.MockTransport(ollama_handler)) as client:
            first = backfill_embeddings(
                conn,
                provider="ollama",
                model_name="nomic-embed-text",
                base_url="http://127.0.0.1:11434",
                target="all",
                client=client,
            )
            assert first == {"entry": 2, "highlight": 2}
            assert call_count == 2

            # Second run makes 0 HTTP calls
            second = backfill_embeddings(
                conn,
                provider="ollama",
                model_name="nomic-embed-text",
                base_url="http://127.0.0.1:11434",
                target="all",
                client=client,
            )
            assert second == {"entry": 0, "highlight": 0}
            assert call_count == 2

        rows = conn.execute("SELECT vector_blob, dimensions FROM embeddings").fetchall()
        assert len(rows) == 4
        for row in rows:
            assert row["dimensions"] == 3
            vec = deserialize_vector(row["vector_blob"])
            assert vec.dtype == np.float32
            assert np.isclose(np.linalg.norm(vec), 1.0)
    finally:
        conn.close()


def test_openai_compat_and_gemini_adapters() -> None:
    def openai_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/embeddings"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(openai_handler)) as client:
        vecs = embed_texts(
            ["a", "b"],
            provider="openai-compat",
            model_name="local-emb",
            base_url="http://127.0.0.1:8000/v1",
            client=client,
        )
    assert np.allclose(vecs[0], [1.0, 0.0])
    assert np.allclose(vecs[1], [0.0, 1.0])

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == "gkey"
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [0.5, 0.5]}]},
        )

    with httpx.Client(transport=httpx.MockTransport(gemini_handler)) as client:
        gvecs = embed_texts(
            ["hello"],
            provider="gemini",
            model_name="text-embedding-004",
            gemini_api_key="gkey",
            client=client,
        )
    assert np.allclose(gvecs[0], [0.5, 0.5])

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        embed_texts(["hello"], provider="gemini", gemini_api_key="")


def test_bedrock_titan_embed_and_backfill(tmp_db: Path) -> None:
    import io

    calls: list[dict[str, object]] = []

    class FakeBedrockClient:
        def invoke_model(
            self,
            *,
            modelId: str,
            contentType: str,
            accept: str,
            body: str,
        ) -> dict[str, object]:
            parsed = json.loads(body)
            calls.append(
                {
                    "modelId": modelId,
                    "contentType": contentType,
                    "accept": accept,
                    "payload": parsed,
                }
            )
            return {
                "body": io.BytesIO(
                    json.dumps(
                        {"embedding": [3.0, 4.0, 0.0], "inputTextTokenCount": 5}
                    ).encode("utf-8")
                )
            }

    fake = FakeBedrockClient()
    vecs = embed_texts(
        ["Hello Titan"],
        provider="bedrock",
        model_name=DEFAULT_BEDROCK_EMBED_MODEL,
        bedrock_client=fake,
    )
    assert len(vecs) == 1
    assert np.allclose(vecs[0], [3.0, 4.0, 0.0])
    assert calls[0] == {
        "modelId": "amazon.titan-embed-text-v2:0",
        "contentType": "application/json",
        "accept": "application/json",
        "payload": {"inputText": "Hello Titan", "normalize": True},
    }

    # Verify backfill stores provider-prefixed model_name and strips boilerplate.
    calls.clear()
    conn = get_connection(tmp_db)
    try:
        insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/f.pdf",
            entry_date="2025-03-01",
            title="Morning",
            content="Pre journal\nFV: Ship it\nClear focus today.",
        )
        first = backfill_embeddings(
            conn,
            provider="bedrock",
            model_name=DEFAULT_BEDROCK_EMBED_MODEL,
            bedrock_client=fake,
            target="entry",
            max_workers=1,
        )
        assert first == {"entry": 1, "highlight": 0}
        assert calls[0]["payload"] == {
            "inputText": "Morning\nShip it\nClear focus today.",
            "normalize": True,
        }
        row = conn.execute(
            "SELECT model_name, dimensions, vector_blob FROM embeddings"
        ).fetchone()
        assert row["model_name"] == "bedrock:amazon.titan-embed-text-v2:0"
        assert row["dimensions"] == 3
        vec = deserialize_vector(row["vector_blob"])
        assert vec.dtype == np.float32
        assert np.isclose(np.linalg.norm(vec), 1.0)

        # Idempotent on re-run
        second = backfill_embeddings(
            conn,
            provider="bedrock",
            model_name=DEFAULT_BEDROCK_EMBED_MODEL,
            bedrock_client=fake,
            target="entry",
            max_workers=1,
        )
        assert second == {"entry": 0, "highlight": 0}
        assert len(calls) == 1
    finally:
        conn.close()


def test_bedrock_retry_jitter_backoff_and_log_levels(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import io
    import logging

    sleeps: list[float] = []
    monkeypatch.setattr("src.embeddings.time.sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr("src.embeddings.random.uniform", lambda a, b: 0.25)

    class FakeThrottleError(Exception):
        def __init__(self) -> None:
            super().__init__("ThrottlingException")
            self.response = {"Error": {"Code": "ThrottlingException"}}

    class FlakyClient:
        def __init__(self, failures: int) -> None:
            self.failures = failures
            self.attempts = 0

        def invoke_model(self, **_: object) -> dict[str, object]:
            self.attempts += 1
            if self.attempts <= self.failures:
                raise FakeThrottleError()
            return {
                "body": io.BytesIO(json.dumps({"embedding": [1.0, 0.0]}).encode("utf-8"))
            }

    caplog.set_level(logging.DEBUG, logger="src.embeddings")
    flaky = FlakyClient(failures=4)
    vec = _invoke_bedrock_embed(
        flaky, model_id=DEFAULT_BEDROCK_EMBED_MODEL, text="hello"
    )
    assert np.allclose(vec, [1.0, 0.0])
    assert flaky.attempts == 5
    # attempt=0 -> 0.5+0.25, 1 -> 1.0+0.25, 2 -> 2.0+0.25, 3 -> 4.0+0.25
    assert sleeps == [0.75, 1.25, 2.25, 4.25]

    retry_records = [r for r in caplog.records if "Bedrock embed retry" in r.message]
    assert [r.levelno for r in retry_records] == [
        logging.DEBUG,
        logging.DEBUG,
        logging.WARNING,
        logging.WARNING,
    ]


def test_cross_source_pairing_and_digest_integration(
    tmp_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, h_journal = _seed_highlight(
        tmp_db,
        source_type="journal",
        entry_date="2025-05-01",
        title="Morning",
        quote="Every time I rely on willpower my habit breaks down.",
        category="pattern",
    )
    _, h_book = _seed_highlight(
        tmp_db,
        source_type="book",
        entry_date=None,
        title="Atomic Habits",
        quote="Environment is the invisible hand that shapes human behavior.",
        category="book_idea",
    )
    _, h_unrelated = _seed_highlight(
        tmp_db,
        source_type="book",
        entry_date=None,
        title="Cookbook",
        quote="Roast garlic slowly in olive oil.",
        category="book_idea",
    )

    conn = get_connection(tmp_db)
    try:
        upsert_embedding(
            conn, target_type="highlight", target_id=h_journal,
            model_name="nomic-embed-text", raw_vec=[1.0, 0.1, 0.0],
        )
        upsert_embedding(
            conn, target_type="highlight", target_id=h_book,
            model_name="nomic-embed-text", raw_vec=[0.98, 0.15, 0.0],
        )
        upsert_embedding(
            conn, target_type="highlight", target_id=h_unrelated,
            model_name="nomic-embed-text", raw_vec=[0.0, 0.0, 1.0],
        )

        match = find_paired_highlight(
            conn,
            anchor_highlight_id=h_journal,
            model_name="nomic-embed-text",
            min_similarity=0.72,
        )
        assert match is not None
        assert match["highlight_id"] == h_book
        assert match["source_type"] == "book"
        assert match["similarity"] >= 0.72
    finally:
        conn.close()

    base = get_settings()
    settings = Settings(
        **{
            **base.__dict__,
            "db_path": tmp_db,
            "embed_model": "nomic-embed-text",
            "feedback_base_url": "http://127.0.0.1:8081",
        }
    )
    rc = run_digest(
        db_path=tmp_db,
        settings=settings,
        source_types=("journal",),
        per_source=1,
        today_local=date(2026, 12, 29),
        rng=random.Random(1),
        pair_semantic=True,
        dry_run=True,
    )
    assert rc == 0
    payloads = json.loads(capsys.readouterr().out)
    assert len(payloads) == 1
    assert 'Paired (Book - Atomic Habits): "Environment is the invisible hand' in payloads[0]["message"]


def test_recurring_loop_detection(tmp_db: Path) -> None:
    _, h1 = _seed_highlight(
        tmp_db,
        source_type="journal",
        entry_date="2024-01-10",
        title="Jan 2024",
        quote="Overcommitting makes me resent my own calendar.",
        tags=["boundaries", "work"],
        entities=["CAM"],
    )
    _, h2 = _seed_highlight(
        tmp_db,
        source_type="journal",
        entry_date="2024-01-15",  # Only 5 days later -> excluded vs h1
        title="Jan 2024 b",
        quote="Still overcommitting to every meeting on my calendar.",
        tags=["boundaries"],
    )
    _, h3 = _seed_highlight(
        tmp_db,
        source_type="therapy",
        entry_date="2024-11-15",  # ~10 months later -> included
        title="Nov 2024",
        quote="Saying yes out of guilt ruins my calendar again.",
        tags=["boundaries", "guilt"],
        entities=["CAM"],
    )
    _, h_short1 = _seed_highlight(
        tmp_db,
        source_type="journal",
        entry_date="2024-01-01",
        title="Short 1",
        quote="Buddhism is dope",  # < 40 chars -> excluded
        tags=["philosophy"],
    )
    _, h_short2 = _seed_highlight(
        tmp_db,
        source_type="journal",
        entry_date="2024-12-01",
        title="Short 2",
        quote="Buddhism is dope",  # < 40 chars -> excluded
        tags=["philosophy"],
    )

    conn = get_connection(tmp_db)
    try:
        for hid, vec in [
            (h1, [1.0, 0.0, 0.0]),
            (h2, [0.99, 0.05, 0.0]),
            (h3, [0.97, 0.08, 0.0]),
            (h_short1, [1.0, 0.0, 0.0]),
            (h_short2, [1.0, 0.0, 0.0]),
        ]:
            upsert_embedding(
                conn,
                target_type="highlight",
                target_id=hid,
                model_name="nomic-embed-text",
                raw_vec=vec,
            )

        loops = detect_recurring_loops(
            conn,
            target_type="highlight",
            model_name="nomic-embed-text",
            min_similarity=0.80,
            min_gap_days=180,
            max_gap_days=730,
        )
        # Short quotes excluded; (h1, h2) is only 5 days apart;
        # deduplication ensures each highlight ID appears at most once.
        all_ids = [hid for p in loops for hid in (p["a"]["id"], p["b"]["id"])]
        assert h_short1 not in all_ids
        assert h_short2 not in all_ids
        assert len(all_ids) == len(set(all_ids))
        assert len(loops) == 1
        assert {loops[0]["a"]["id"], loops[0]["b"]["id"]} == {h2, h3}
        assert loops[0]["gap_days"] == 305
        assert loops[0]["shared_tags"] == ["boundaries"]
    finally:
        conn.close()


def test_lifemap_2d_numpy_svd_fallback(tmp_db: Path) -> None:
    vecs = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.7, 0.7, 0.0, 0.1],
    ]
    conn = get_connection(tmp_db)
    try:
        for idx, vec in enumerate(vecs):
            _, hid = _seed_highlight(
                tmp_db,
                source_type="journal",
                entry_date=f"2025-01-0{idx + 1}",
                title=f"Entry {idx}",
                quote=f"Distinct thought number {idx} for projection testing.",
            )
            upsert_embedding(
                conn,
                target_type="highlight",
                target_id=hid,
                model_name="nomic-embed-text",
                raw_vec=vec,
            )

        points = compute_lifemap_2d(conn, model_name="nomic-embed-text")
        assert len(points) == 4
        for pt in points:
            assert -1.0 <= pt["x"] <= 1.0
            assert -1.0 <= pt["y"] <= 1.0
            assert "quote" in pt
            assert "tags" in pt
            assert "entities" in pt
    finally:
        conn.close()


def test_strip_template_prefixes_and_non_mutation(tmp_db: Path) -> None:
    raw = (
        "●\n"
        "Pre Journal\n"
        "FV: Family video\n"
        "Coding time: Learny\n"
        "Feelings: TODO\n"
        "Are these long term goals still up to date? Yes\n"
        "Feelings: Calm, focused\n"
        "Real reflection about my day.\n"
        "Post journal\n"
        "FV:\n"
        "○\n"
        "More substantive insight."
    )
    cleaned = strip_template_prefixes(raw)
    assert cleaned == (
        "Family video\n"
        "Learny\n"
        "Feelings: Calm, focused\n"
        "Real reflection about my day.\n"
        "More substantive insight."
    )
    # Fallback when every line is boilerplate so we never embed empty text.
    assert strip_template_prefixes("●\nTODO\n") == "●\nTODO"

    # Verify backfill applies stripping before embedding without mutating entries.content.
    conn = get_connection(tmp_db)
    captured_inputs: list[str] = []

    def capture_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_inputs.extend(body["input"])
        vecs = [[1.0, 0.0] for _ in body["input"]]
        return httpx.Response(200, json={"embeddings": vecs})

    try:
        eid, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/f.pdf",
            entry_date="2025-02-01",
            title="Daily",
            content="Pre journal\nFV: Talk to Val\nReal note.",
        )
        with httpx.Client(transport=httpx.MockTransport(capture_handler)) as client:
            backfill_embeddings(
                conn,
                provider="ollama",
                model_name="nomic-embed-text",
                target="entry",
                client=client,
            )
        assert captured_inputs == ["Daily\nTalk to Val\nReal note."]
        stored = conn.execute("SELECT content FROM entries WHERE id = ?", (eid,)).fetchone()
        assert stored["content"] == "Pre journal\nFV: Talk to Val\nReal note."
    finally:
        conn.close()
