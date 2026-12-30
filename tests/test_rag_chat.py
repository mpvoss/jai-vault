from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from src import embeddings as embeddings_mod
from src import rag as rag_mod
from src.db import (
    compute_chunk_hash,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    record_processed_chunk,
)
from src.embeddings import upsert_embedding
from src.jai_api import create_jai_app


def _seed_rag_vault(db_path: Path) -> dict[str, int]:
    conn = get_connection(db_path)
    try:
        # Entry 1: journal, pattern, score 4, open loop, future focus
        e1, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2024.pdf",
            entry_date="2024-02-14",
            title="After this sprint I'll slow down",
            content=(
                "Once this release wraps up I am definitely clearing my calendar and "
                "slowing down. I keep promising rest right after the next deadline."
            ),
            word_count=24,
            entry_year_month="2024-02",
            pronoun_i_ratio=0.074,
            hedge_density=0.01,
            temporal_focus="future",
        )
        record_processed_chunk(
            conn,
            entry_id=e1,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", "rag-e1"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Once this release wraps up I am definitely clearing my calendar and slowing down.",
                    "why_notable": "Recurring post-sprint promise.",
                    "category": "pattern",
                    "tags": ["rest", "work"],
                    "score": 4,
                    "verified_verbatim": 1,
                    "valence": -0.20,
                    "energy": 4,
                    "emotions": ["fatigue"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": [],
                    "is_open_loop": True,
                },
                {
                    "quote": "I keep promising rest right after the next deadline.",
                    "why_notable": "Lower score duplicate highlight for deduplication check.",
                    "category": "pattern",
                    "tags": ["rest"],
                    "score": 3,
                    "verified_verbatim": 1,
                    "valence": -0.10,
                    "energy": 3,
                    "emotions": ["fatigue"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": [],
                    "is_open_loop": False,
                },
                {
                    "quote": "Muted note about slowing down that must never appear.",
                    "why_notable": "Muted",
                    "category": "pattern",
                    "tags": ["rest"],
                    "score": 5,
                    "verified_verbatim": 1,
                    "valence": 0.0,
                    "energy": 2,
                    "emotions": [],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": [],
                    "is_open_loop": False,
                },
            ],
        )
        e1_hls = get_highlights_for_entry(conn, e1)
        h1_best = int(e1_hls[0]["id"])
        h1_muted = int(e1_hls[2]["id"])
        with conn:
            conn.execute("UPDATE highlights SET muted = 1 WHERE id = ?", (h1_muted,))

        # Entry 2: therapy, funny, sarcasm=True, score 5, past focus
        e2, _ = insert_entry_if_new(
            conn,
            source_type="therapy",
            source_file="therapy/2024.pdf",
            entry_date="2024-04-12",
            title="Deflection with dry humor",
            content=(
                "Caught myself making a dry joke right as slowing down got close to grief. "
                "Sarcasm isn't the problem—automatic deflection is."
            ),
            word_count=20,
            entry_year_month="2024-04",
            pronoun_i_ratio=0.069,
            hedge_density=0.02,
            temporal_focus="past",
        )
        record_processed_chunk(
            conn,
            entry_id=e2,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("therapy", "rag-e2"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Sarcasm isn't the problem—automatic deflection is.",
                    "why_notable": "Sharp therapy realization.",
                    "category": "funny",
                    "tags": ["humor", "grief"],
                    "score": 5,
                    "verified_verbatim": 1,
                    "valence": -0.25,
                    "energy": 3,
                    "emotions": ["humor"],
                    "sarcasm_flag": True,
                    "locus_of_control": "internal",
                    "entities": [],
                    "is_open_loop": False,
                }
            ],
        )
        h2 = int(get_highlights_for_entry(conn, e2)[0]["id"])

        # Entry 3: book, book_idea, score 5, undated
        e3, _ = insert_entry_if_new(
            conn,
            source_type="book",
            source_file="books/ftw.pdf",
            entry_date=None,
            title="Four Thousand Weeks",
            content=(
                "Treat attention as a finite commitment rather than an infinite queue "
                "when slowing down feels impossible."
            ),
            word_count=16,
            entry_year_month=None,
            pronoun_i_ratio=0.0,
            hedge_density=0.0,
            temporal_focus="present",
        )
        record_processed_chunk(
            conn,
            entry_id=e3,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("book", "rag-e3"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Treat attention as a finite commitment rather than an infinite queue.",
                    "why_notable": "Core thesis on limits.",
                    "category": "book_idea",
                    "tags": ["attention", "limits"],
                    "score": 5,
                    "verified_verbatim": 1,
                    "valence": 0.40,
                    "energy": 3,
                    "emotions": ["clarity"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": [],
                    "is_open_loop": False,
                }
            ],
        )
        h3 = int(get_highlights_for_entry(conn, e3)[0]["id"])

        # Entry 4: conceptual match with zero lexical overlap for hybrid test
        e4, _ = insert_entry_if_new(
            conn,
            source_type="reflection",
            source_file="reflections/annual.pdf",
            entry_date="2025-11-04",
            title="Quiet afternoon in the garden",
            content="Sat on the porch watching clouds drift by with nowhere urgent to be.",
            word_count=14,
            entry_year_month="2025-11",
            pronoun_i_ratio=0.0,
            hedge_density=0.0,
            temporal_focus="present",
        )
        record_processed_chunk(
            conn,
            entry_id=e4,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("reflection", "rag-e4"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Sat on the porch watching clouds drift by with nowhere urgent to be.",
                    "why_notable": "Rare unhurried presence.",
                    "category": "insight",
                    "tags": ["stillness"],
                    "score": 4,
                    "verified_verbatim": 1,
                    "valence": 0.70,
                    "energy": 2,
                    "emotions": ["calm"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": [],
                    "is_open_loop": False,
                }
            ],
        )
        h4 = int(get_highlights_for_entry(conn, e4)[0]["id"])

        return {"e1": e1, "e2": e2, "e3": e3, "e4": e4, "h1": h1_best, "h2": h2, "h3": h3, "h4": h4}
    finally:
        conn.close()


def _write_sample_dossier(profile_dir: Path) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    dossier = {
        "profile_summary": {
            "headline": "Pragmatic systems builder balancing rigor and restlessness",
            "archetypes": [
                {"label": "The Pragmatic Systems Builder", "fit": "primary", "basis": "high C"},
                {"label": "The Dry Observer", "fit": "secondary", "basis": "high sarcasm rate"},
            ],
        }
    }
    (profile_dir / "dossier.json").write_text(json.dumps(dossier), encoding="utf-8")


def _install_fake_boto3(monkeypatch: pytest.MonkeyPatch, factory: Any) -> None:
    fake_mod = types.SimpleNamespace(client=factory)
    monkeypatch.setitem(sys.modules, "boto3", fake_mod)


def test_fts5_query_sanitizer_handles_punctuation_and_stopwords(tmp_db: Path) -> None:
    ids = _seed_rag_vault(tmp_db)
    raw = 'What patterns: slowing/down? AND OR NOT NEAR "nonexistent_term_xyz" - sprint!'
    tokens, strict_and, broad_or = rag_mod.build_fts5_queries(raw)
    assert "slowing" in tokens
    assert "sprint" in tokens
    assert "what" not in tokens
    assert broad_or is not None

    # Executes safely against real SQLite FTS5 and falls back from strict AND to OR
    filters = rag_mod.ChatFiltersInput(min_score=3, discount_sarcasm=False, top_k=8)
    sources, _, eff_mode = rag_mod.retrieve_sources(
        tmp_db,
        query_text=raw,
        tokens=tokens,
        filters=filters,
        mode="fts",
    )
    assert eff_mode == "fts"
    assert any(s["entry_id"] == ids["e1"] for s in sources)
    assert strict_and is None or "AND" in strict_and


def test_retrieve_sources_respects_all_metadata_filters_and_read_only(tmp_db: Path) -> None:
    ids = _seed_rag_vault(tmp_db)

    # Deduplication: e1 has 3 highlights (1 muted, 2 active) -> only 1 SOURCE block with best score
    sources, _, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(source="journal", min_score=3, top_k=8),
    )
    assert [s["entry_id"] for s in sources] == [ids["e1"]]
    assert sources[0]["highlight_id"] == ids["h1"]
    assert sources[0]["score"] == 4

    # Sarcasm discount hides sarcastic therapy entry unless category == "funny"
    s_no_sarc, _, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(
            source="therapy", discount_sarcasm=True, min_score=3, top_k=8
        ),
    )
    assert s_no_sarc == []

    s_with_sarc, _, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(
            source="therapy", category="funny", discount_sarcasm=True, min_score=3, top_k=8
        ),
    )
    assert [s["entry_id"] for s in s_with_sarc] == [ids["e2"]]
    assert s_with_sarc[0]["sarcasm_flag"] is True

    # open_loops_only returns only e1
    s_loops, _, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(open_loops_only=True, discount_sarcasm=False, top_k=8),
    )
    assert [s["entry_id"] for s in s_loops] == [ids["e1"]]

    # min_score=5 excludes e1 (score 4) and includes e3 (book, score 5)
    s_high, _, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(min_score=5, discount_sarcasm=True, top_k=8),
    )
    assert [s["entry_id"] for s in s_high] == [ids["e3"]]

    # Date filter keeps only matching dated entries (book undated excluded when source="all")
    s_date, _, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(
            date_from="2024-01",
            date_to="2024-03",
            discount_sarcasm=False,
            top_k=8,
        ),
    )
    assert [s["entry_id"] for s in s_date] == [ids["e1"]]

    # Confirm DB contents were never mutated
    conn = get_connection(tmp_db, read_only=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM delivery_log").fetchone()[0] == 0
    finally:
        conn.close()


def test_context_header_injects_all_psychological_and_telemetry_fields(
    tmp_db: Path, tmp_path: Path
) -> None:
    ids = _seed_rag_vault(tmp_db)
    profile_dir = tmp_path / "profile"
    _write_sample_dossier(profile_dir)

    _, blocks, _ = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(discount_sarcasm=False, min_score=3, top_k=8),
    )
    dossier_ctx = rag_mod.load_dossier_context(profile_dir)
    assert dossier_ctx is not None
    prompt = rag_mod.build_rag_system_prompt(blocks, dossier_context=dossier_ctx)

    # Check required metadata fields across journal (open_loop) and therapy (sarcasm: TRUE)
    assert f"[SOURCE #{ids['e1']} | journal | 2024-02-14 |" in prompt
    assert "category: pattern" in prompt
    assert "score: 4/5" in prompt
    assert "valence: -0.20" in prompt
    assert "energy: 4" in prompt
    assert "sarcasm: false" in prompt
    assert "locus: internal" in prompt
    assert "open_loop: true" in prompt
    assert "i_ratio: 7.4%" in prompt
    assert "focus: future" in prompt
    assert f"[SOURCE #{ids['e2']} | therapy | 2024-04-12 |" in prompt
    assert "sarcasm: TRUE" in prompt
    assert "Pragmatic systems builder" in prompt


def test_post_api_chat_ollama_makes_zero_bedrock_calls(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed_rag_vault(tmp_db)
    profile_dir = tmp_path / "profile"
    _write_sample_dossier(profile_dir)

    def _fail_boto3(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("boto3.client must not be called for provider='ollama' + mode='fts'")

    _install_fake_boto3(monkeypatch, _fail_boto3)

    captured: dict[str, Any] = {}

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": f"<think>internal reasoning</think>You promised rest [#{ids['e1']}].",
                }
            },
        )

    orig_client = httpx.Client

    def _mock_client(*args: Any, **kwargs: Any) -> httpx.Client:
        return orig_client(transport=httpx.MockTransport(_ollama_handler), timeout=5.0)

    monkeypatch.setattr(rag_mod.httpx, "Client", _mock_client)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://100.64.0.10:11434")
    monkeypatch.setenv("OLLAMA_CHAT_MODEL", "qwen2.5:14b")

    app = create_jai_app(db_path=tmp_db, profile_dir=profile_dir)
    client = TestClient(app)

    resp = client.post(
        "/api/chat",
        json={
            "messages": [{"role": "user", "content": "What happens when I talk about slowing down?"}],
            "filters": {"discount_sarcasm": True, "min_score": 3, "top_k": 5},
            "provider": "ollama",
            "mode": "fts",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "ollama"
    assert body["retrieval_mode"] == "fts"
    assert body["model"] == "qwen2.5:14b"
    assert body["used_dossier_context"] is True
    assert "<think>" not in body["reply"]
    assert body["reply"] == f"You promised rest [#{ids['e1']}]."
    assert any(s["entry_id"] == ids["e1"] for s in body["sources"])
    assert captured["url"] == "http://100.64.0.10:11434/api/chat"
    assert captured["json"]["messages"][0]["role"] == "system"


def test_post_api_chat_ollama_unreachable_never_falls_back_to_bedrock(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_rag_vault(tmp_db)

    def _fail_boto3(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("boto3.client must never be called as fallback when Ollama fails")

    _install_fake_boto3(monkeypatch, _fail_boto3)

    def _down_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    orig_client = httpx.Client

    def _mock_client(*args: Any, **kwargs: Any) -> httpx.Client:
        return orig_client(transport=httpx.MockTransport(_down_handler), timeout=2.0)

    monkeypatch.setattr(rag_mod.httpx, "Client", _mock_client)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://100.64.0.99:11434")

    client = TestClient(create_jai_app(db_path=tmp_db, profile_dir=tmp_path / "profile"))
    resp = client.post(
        "/api/chat",
        json={
            "messages": [{"role": "user", "content": "slowing down"}],
            "provider": "ollama",
            "mode": "fts",
        },
    )
    assert resp.status_code == 503
    assert "Ollama unreachable" in resp.json()["detail"]


def test_post_api_chat_bedrock_multi_turn_normalization(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed_rag_vault(tmp_db)
    captured: dict[str, Any] = {}

    class _FakeBedrockClient:
        def converse(self, **kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {
                "stopReason": "end_turn",
                "output": {
                    "message": {
                        "content": [
                            {"text": f"<think>plan</think>Clear synthesis [#{ids['e1']}]."}
                        ]
                    }
                },
            }

    _install_fake_boto3(monkeypatch, lambda service, region_name=None: _FakeBedrockClient())
    monkeypatch.setenv("BEDROCK_CHAT_MODEL_ID", "test.bedrock-chat-model")

    client = TestClient(create_jai_app(db_path=tmp_db, profile_dir=tmp_path / "profile"))
    resp = client.post(
        "/api/chat",
        json={
            "messages": [
                {"role": "assistant", "content": "Leading assistant message should be dropped"},
                {"role": "user", "content": "Tell me about slowing down"},
                {"role": "user", "content": "especially in my journal"},
                {"role": "assistant", "content": "First answer."},
                {"role": "user", "content": "How about rest?"},
            ],
            "provider": "bedrock",
            "mode": "fts",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "bedrock"
    assert body["model"] == "test.bedrock-chat-model"
    assert body["reply"] == f"Clear synthesis [#{ids['e1']}]."

    sent_msgs = captured["messages"]
    assert [m["role"] for m in sent_msgs] == ["user", "assistant", "user"]
    assert "Tell me about slowing down\n\nespecially in my journal" == sent_msgs[0]["content"][0]["text"]
    assert f"[SOURCE #{ids['e1']}" in captured["system"][0]["text"]


def test_post_api_chat_bedrock_error_returns_502(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_rag_vault(tmp_db)

    class _ErrBedrockClient:
        def converse(self, **kwargs: Any) -> dict[str, Any]:
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "Not authorized"}},
                "Converse",
            )

    _install_fake_boto3(monkeypatch, lambda service, region_name=None: _ErrBedrockClient())
    client = TestClient(create_jai_app(db_path=tmp_db, profile_dir=tmp_path / "profile"))
    resp = client.post(
        "/api/chat",
        json={
            "messages": [{"role": "user", "content": "slowing down"}],
            "provider": "bedrock",
            "mode": "fts",
        },
    )
    assert resp.status_code == 502
    assert "AccessDeniedException" in resp.json()["detail"]


def test_post_api_chat_hybrid_rrf_and_empty_embeddings_fallback(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed_rag_vault(tmp_db)

    # 1. Empty embeddings table -> falls back cleanly to "fts"
    sources_empty, _, mode_empty = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(min_score=3, top_k=5),
        mode="hybrid",
    )
    assert mode_empty == "fts"
    assert any(s["entry_id"] == ids["e1"] for s in sources_empty)

    # 2. Seed synthetic vectors where e4 (zero lexical overlap) matches query vector strongly
    conn = get_connection(tmp_db)
    try:
        upsert_embedding(
            conn,
            target_type="highlight",
            target_id=ids["h1"],
            model_name="nomic-embed-text",
            raw_vec=[0.2, 0.98, 0.0],
        )
        upsert_embedding(
            conn,
            target_type="highlight",
            target_id=ids["h4"],
            model_name="nomic-embed-text",
            raw_vec=[1.0, 0.0, 0.0],
        )
    finally:
        conn.close()

    monkeypatch.setattr(
        embeddings_mod,
        "embed_texts",
        lambda texts, **kwargs: [np.asarray([1.0, 0.0, 0.0], dtype=np.float32)],
    )

    sources_hybrid, _, mode_hybrid = rag_mod.retrieve_sources(
        tmp_db,
        query_text="slowing down",
        filters=rag_mod.ChatFiltersInput(min_score=3, discount_sarcasm=True, top_k=5),
        provider="ollama",
        mode="hybrid",
    )
    assert mode_hybrid == "hybrid"
    assert any(s["entry_id"] == ids["e4"] for s in sources_hybrid)


def test_get_api_chat_models_online_and_offline(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed_rag_vault(tmp_db)
    profile_dir = tmp_path / "profile"
    _write_sample_dossier(profile_dir)

    conn = get_connection(tmp_db)
    try:
        upsert_embedding(
            conn,
            target_type="highlight",
            target_id=ids["h1"],
            model_name="bedrock:amazon.titan-embed-text-v2:0",
            raw_vec=[1.0, 0.0],
        )
    finally:
        conn.close()

    monkeypatch.setenv("OLLAMA_BASE_URL", "http://100.64.0.10:11434")
    monkeypatch.setenv("OLLAMA_CHAT_MODEL", "qwen2.5:14b")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "qwen.qwen3-235b-a22b-2507-v1:0")
    monkeypatch.delenv("BEDROCK_CHAT_MODEL_ID", raising=False)

    orig_client = httpx.Client

    # Online case (must filter out embedding models from /api/tags)
    def _tags_ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "nomic-embed-text:latest"},
                    {"name": "llama3.1:8b"},
                    {"name": "qwen2.5:14b"},
                ]
            },
        )

    monkeypatch.setattr(
        rag_mod.httpx,
        "Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(_tags_ok), timeout=2.0),
    )

    client = TestClient(create_jai_app(db_path=tmp_db, profile_dir=profile_dir))
    r_ok = client.get("/api/chat/models")
    assert r_ok.status_code == 200
    data = r_ok.json()
    assert data["default_provider"] == "ollama"
    assert data["ollama"]["available"] is True
    assert data["ollama"]["models"] == ["llama3.1:8b", "qwen2.5:14b"]
    assert "nomic-embed-text:latest" not in data["ollama"]["models"]
    assert data["bedrock"]["default_model"] == "qwen.qwen3-235b-a22b-2507-v1:0"
    assert data["hybrid"] == {
        "available": True,
        "embedding_model": "bedrock:amazon.titan-embed-text-v2:0",
        "requires_bedrock_embed": True,
    }
    assert data["dossier_context_available"] is True

    # Offline case (must still return 200 with available=False)
    def _tags_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    monkeypatch.setattr(
        rag_mod.httpx,
        "Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(_tags_timeout), timeout=2.0),
    )
    r_down = client.get("/api/chat/models")
    assert r_down.status_code == 200
    down_data = r_down.json()
    assert down_data["ollama"]["available"] is False
    assert down_data["ollama"]["models"] == ["qwen2.5:14b"]
    assert down_data["ollama"]["error"] is not None


def test_post_api_chat_validation_and_zero_results_short_circuit(
    tmp_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_rag_vault(tmp_db)
    client = TestClient(create_jai_app(db_path=tmp_db, profile_dir=tmp_path / "profile"))

    # Empty messages -> 422
    assert client.post("/api/chat", json={"messages": []}).status_code == 422
    # Last message not user -> 422
    assert (
        client.post(
            "/api/chat", json={"messages": [{"role": "assistant", "content": "hi"}]}
        ).status_code
        == 422
    )
    # Blank user message -> 422
    assert (
        client.post(
            "/api/chat", json={"messages": [{"role": "user", "content": "   "}]}
        ).status_code
        == 422
    )

    # Zero results short-circuits without calling Ollama/Bedrock
    def _fail_http(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("LLM provider must not be called when 0 archive sources match")

    monkeypatch.setattr(rag_mod.httpx, "Client", _fail_http)
    r_empty = client.post(
        "/api/chat",
        json={
            "messages": [{"role": "user", "content": "zzzyyyxxxnonexistenttoken"}],
            "provider": "ollama",
            "mode": "fts",
        },
    )
    assert r_empty.status_code == 200
    assert r_empty.json()["sources"] == []
    assert r_empty.json()["reply"] == rag_mod.NO_RESULTS_REPLY
