from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError

from src.db import (
    compute_chunk_hash,
    get_chunk_status,
    get_connection,
    get_highlights_for_entry,
    insert_entry_if_new,
    record_processed_chunk,
)
from src.preprocess import (
    LLMCallResult,
    SYSTEM_PROMPT,
    call_bedrock,
    call_openai_compat,
    chunk_entry_text,
    main,
    parse_highlights_json,
    process_entries,
    run_concurrent_preprocess,
    verify_verbatim,
)


class _FakeBedrockClient:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def converse(self, **kwargs: Any) -> Any:
        self.calls += 1
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_chunk_entry_text_short_paragraph_and_bullet_book() -> None:
    short = "One concise reflection worth keeping."
    assert chunk_entry_text(short) == [short]
    assert chunk_entry_text("   ") == []

    # ~1,500-word multi-paragraph entry
    paragraphs = [
        f"Paragraph {i} " + " ".join(f"alpha{i}w{j}" for j in range(148))
        for i in range(10)
    ]
    long_para_text = "\n\n".join(paragraphs)
    p_chunks = chunk_entry_text(long_para_text, max_words=800, overlap_max_words=120)
    assert len(p_chunks) >= 2
    assert all(len(c.split()) <= 800 for c in p_chunks)
    # Overlap check: trailing paragraph words of chunk 0 should start chunk 1
    assert "alpha4w10" in p_chunks[0] or "alpha3w10" in p_chunks[0]
    first_tail_token = p_chunks[0].split()[-1]
    assert first_tail_token in p_chunks[1]

    # ~1,500-word single-\n bulleted book entry
    bullets = [
        f"• Bullet {i} " + " ".join(f"beta{i}w{j}" for j in range(47))
        for i in range(30)
    ]
    bullet_text = "\n".join(bullets)
    b_chunks = chunk_entry_text(bullet_text, max_words=800, overlap_max_words=120)
    assert len(b_chunks) >= 2
    assert all(len(c.split()) <= 800 for c in b_chunks)
    # Overlap preserved across bullet chunks
    tail_bullet = b_chunks[0].splitlines()[-1]
    assert tail_bullet in b_chunks[1]


def test_verify_verbatim_tiers() -> None:
    chunk = (
        "• I didn\u2019t realize how often I slip into self-\nsabotage "
        "when deadlines pile up on Monday mornings."
    )
    # Tier 1: PDF line wrap + curly apostrophe + hyphenated break + bullet strip
    assert verify_verbatim(
        "I didn't realize how often I slip into self-sabotage when deadlines pile up",
        chunk,
    ) == (True, 1)

    # Tier 2 (0.85 <= ratio < 0.92): minor typo/omission
    ok_fuzzy, flag_fuzzy = verify_verbatim(
        "I did not realize how often I slip into self-sabotage when deadlinez pile up",
        chunk,
    )
    assert ok_fuzzy is True
    assert flag_fuzzy in (0, 1)

    # Explicit check for 0.85 <= ratio < 0.92 window
    chunk_typo = "Sometimes the hardest lesson in leadership is simply listening quietly."
    quote_typo = "Sometimes the hardest lesson in leadership is listening softly."
    assert verify_verbatim(quote_typo, chunk_typo) == (True, 0)

    # Paraphrased summary rejected
    assert verify_verbatim(
        "The author reflects on struggling with time management at work.",
        chunk,
    ) == (False, 0)


def test_parse_highlights_json_full_partial_and_think_tags() -> None:
    raw = (
        "<think>Carefully evaluating whether these quotes qualify.</think>\n"
        "```json\n"
        + json.dumps(
            {
                "highlights": [
                    {
                        "quote": "I keep mistaking urgency for importance at work.",
                        "category": "insight",
                        "tags": ["Career", "Focus"],
                        "score": 5,
                        "why_notable": "Crisp distinction about prioritization.",
                        "valence": -0.35,
                        "energy": 4,
                        "emotions": ["Frustration", "Clarity"],
                        "sarcasm_flag": True,
                        "locus_of_control": "internal",
                        "entities": ["Self", "Valeria", "*Valeria*", "CAM Project"],
                        "is_open_loop": True,
                    },
                    {
                        "quote": "Resting feels weird until exhaustion forces it.",
                        "category": "PATTERN",
                        "tags": ["rest"],
                        "score": 4,
                        "why_notable": "Recurring burnout signal.",
                        "valence": 9.5,
                        "locus_of_control": "idk",
                    },
                ]
            }
        )
        + "\n```"
    )
    parsed = parse_highlights_json(raw)
    assert parsed is not None
    assert len(parsed) == 2

    first = parsed[0]
    assert first["valence"] == pytest.approx(-0.35)
    assert first["energy"] == 4
    assert first["emotions"] == ["frustration", "clarity"]
    assert first["sarcasm_flag"] == 1
    assert first["locus_of_control"] == "internal"
    assert first["entities"] == ["Valeria", "CAM Project"]
    assert first["is_open_loop"] == 1

    second = parsed[1]
    assert second["category"] == "pattern"
    assert second["valence"] == pytest.approx(1.0)
    assert second["energy"] is None
    assert second["emotions"] is None
    assert second["sarcasm_flag"] == 0
    assert second["locus_of_control"] is None
    assert second["entities"] is None
    assert second["is_open_loop"] == 0

    assert parse_highlights_json("not json at all") is None


def test_bedrock_adapter_reasoning_dedup_score_gate_and_filter(tmp_db: Path) -> None:
    chunk_text = (
        "This week taught me that saying no quickly saves everyone a month of friction. "
        "Routine status updates barely matter compared to clear ownership. "
        "I also wasted twenty minutes refreshing my inbox."
    )
    conn = get_connection(tmp_db)
    try:
        entry_id, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="j.pdf",
            entry_date="2025-05-01",
            title="Boundaries",
            content=chunk_text,
        )
    finally:
        conn.close()

    model_payload = json.dumps(
        {
            "highlights": [
                {
                    "quote": "saying no quickly saves everyone a month of friction.",
                    "category": "insight",
                    "tags": ["boundaries"],
                    "score": 5,
                    "why_notable": "Strong takeaway.",
                    "valence": 0.4,
                    "energy": 3,
                    "emotions": ["relief"],
                    "sarcasm_flag": False,
                    "locus_of_control": "internal",
                    "entities": ["Self", "Project Alpha"],
                    "is_open_loop": False,
                },
                {
                    # Duplicate / substring of first quote -> dropped
                    "quote": "saying no quickly saves everyone a month",
                    "category": "insight",
                    "tags": ["boundaries"],
                    "score": 4,
                    "why_notable": "Overlap dup.",
                },
                {
                    # Score < 3 -> dropped
                    "quote": "I also wasted twenty minutes refreshing my inbox.",
                    "category": "pattern",
                    "tags": ["focus"],
                    "score": 2,
                    "why_notable": "Minor routine note.",
                },
            ]
        }
    )

    fake_client = _FakeBedrockClient(
        [
            ClientError(
                {"Error": {"Code": "ThrottlingException", "Message": "slow down"}},
                "Converse",
            ),
            {
                "stopReason": "end_turn",
                "output": {
                    "message": {
                        "content": [
                            {"reasoningContent": {"reasoningText": {"text": "hmm"}}},
                            {"text": model_payload},
                        ]
                    }
                },
            },
        ]
    )

    stats = process_entries(
        db_path=tmp_db,
        provider="bedrock",
        model_id="qwen.test-model",
        llm_callable=lambda p: call_bedrock(
            p,
            model_id="qwen.test-model",
            client=fake_client,
            base_backoff=0.0,
        ),
    )
    assert fake_client.calls == 2
    assert stats.status_ok == 1
    assert stats.highlights_saved == 1
    assert stats.highlights_dropped_score == 1
    assert stats.highlights_dropped_dup == 1

    conn = get_connection(tmp_db)
    try:
        rows = get_highlights_for_entry(conn, entry_id)
        assert len(rows) == 1
        assert json.loads(rows[0]["entities_json"]) == ["Project Alpha"]
        ch = compute_chunk_hash("journal", chunk_text)
        pc = conn.execute(
            "SELECT model_used, status, extract_count FROM processed_chunks WHERE chunk_hash = ?",
            (ch,),
        ).fetchone()
        assert pc["model_used"] == "bedrock:qwen.test-model"
        assert pc["status"] == "ok"
        assert pc["extract_count"] == 1
    finally:
        conn.close()

    # Content-filtered response
    filtered_client = _FakeBedrockClient([{"stopReason": "content_filtered"}])
    res = call_bedrock("prompt", model_id="m", client=filtered_client, base_backoff=0.0)
    assert res.status == "content_filtered"
    assert res.model_used == "bedrock:m"


def test_openai_compat_retry_filtered_flow(tmp_db: Path) -> None:
    filtered_text = "Some intense raw therapy entry that triggered a cloud filter."
    ok_text = "Another calm journal entry that was already processed successfully."

    conn = get_connection(tmp_db)
    try:
        e1, _ = insert_entry_if_new(
            conn,
            source_type="therapy",
            source_file="t.pdf",
            entry_date="2025-02-01",
            title="Session",
            content=filtered_text,
        )
        e2, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="j.pdf",
            entry_date="2025-02-02",
            title="Calm",
            content=ok_text,
        )
        h_filt = compute_chunk_hash("therapy", filtered_text)
        h_ok = compute_chunk_hash("journal", ok_text)
        record_processed_chunk(
            conn,
            entry_id=e1,
            chunk_index=0,
            chunk_hash=h_filt,
            model_used="bedrock:blocked-model",
            status="content_filtered",
        )
        record_processed_chunk(
            conn,
            entry_id=e2,
            chunk_index=0,
            chunk_hash=h_ok,
            model_used="bedrock:ok-model",
            status="ok",
        )
    finally:
        conn.close()

    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_prompts.append(body["messages"][1]["content"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "highlights": [
                                        {
                                            "quote": filtered_text,
                                            "category": "pattern",
                                            "tags": ["therapy"],
                                            "score": 4,
                                            "why_notable": "Recovered via local fallback.",
                                        }
                                    ]
                                }
                            )
                        },
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as http_client:
        stats = process_entries(
            db_path=tmp_db,
            provider="openai-compat",
            model_id="qwen2.5-72b-instruct",
            retry_filtered=True,
            llm_callable=lambda p: call_openai_compat(
                p,
                base_url="http://127.0.0.1:8000/v1",
                model_id="qwen2.5-72b-instruct",
                client=http_client,
                base_backoff=0.0,
            ),
        )

    assert len(seen_prompts) == 1
    assert filtered_text in seen_prompts[0]
    assert stats.chunks_skipped == 1
    assert stats.chunks_processed == 1
    assert stats.status_ok == 1
    assert stats.highlights_saved == 1

    conn = get_connection(tmp_db)
    try:
        assert get_chunk_status(conn, h_filt) == "ok"
        model_used = conn.execute(
            "SELECT model_used FROM processed_chunks WHERE chunk_hash = ?", (h_filt,)
        ).fetchone()["model_used"]
        assert model_used == "openai-compat:qwen2.5-72b-instruct"
        assert get_chunk_status(conn, h_ok) == "ok"
    finally:
        conn.close()


def test_cli_dry_run(tmp_db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conn = get_connection(tmp_db)
    try:
        insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="j.pdf",
            entry_date="2025-03-01",
            title="Test",
            content="Writing a short test entry for dry run accounting.",
        )
    finally:
        conn.close()

    rc = main(["--db-path", str(tmp_db), "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "Chunks processed        : 1" in out
    assert "input tokens" in out


def test_system_prompt_calibration_rules() -> None:
    assert "Category calibration:" in SYSTEM_PROMPT
    assert 'Treat "insight" strictly as a fallback.' in SYSTEM_PROMPT
    assert "Score calibration (1-5):" in SYSTEM_PROMPT
    assert "top ~10-15%" in SYSTEM_PROMPT


def test_concurrent_preprocess_main_thread_writes_and_exceptions(
    tmp_db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import threading

    main_tid = threading.get_ident()
    worker_tids: set[int] = set()
    save_tids: set[int] = set()
    tid_lock = threading.Lock()

    conn = get_connection(tmp_db)
    try:
        entries_text = [
            f"Entry number {i} contains a genuine pattern worth recording carefully."
            for i in range(6)
        ]
        for idx, text in enumerate(entries_text):
            insert_entry_if_new(
                conn,
                source_type="journal",
                source_file=f"j{idx}.pdf",
                entry_date=f"2025-04-{idx + 1:02d}",
                title=f"Day {idx}",
                content=text,
            )
    finally:
        conn.close()

    def fake_llm(prompt: str) -> LLMCallResult:
        with tid_lock:
            worker_tids.add(threading.get_ident())
        if "Entry number 3" in prompt:
            raise RuntimeError("transient worker failure")
        for idx in range(6):
            needle = f"Entry number {idx} contains a genuine pattern worth recording carefully."
            if needle in prompt:
                return LLMCallResult(
                    status="ok",
                    model_used="bedrock:mock",
                    raw_text=json.dumps(
                        {
                            "highlights": [
                                {
                                    "quote": needle,
                                    "category": "pattern",
                                    "tags": ["habit"],
                                    "score": 4 if idx == 0 else 3,
                                    "why_notable": "Synthetic highlight.",
                                }
                            ]
                        }
                    ),
                )
        return LLMCallResult(status="ok", model_used="bedrock:mock", raw_text='{"highlights": []}')

    stats = process_entries(
        db_path=tmp_db,
        llm_callable=fake_llm,
        max_workers=4,
        batch_commit_size=2,
    )
    out = capsys.readouterr().out
    assert "[   6/6]" in out
    assert stats.chunks_processed == 6
    assert stats.status_ok == 5
    assert stats.status_error == 1
    assert stats.highlights_saved == 5

    # Direct unit check for run_concurrent_preprocess keeping saves strictly on main thread
    conn = get_connection(tmp_db)
    try:
        counts = run_concurrent_preprocess(
            conn=conn,
            chunks=[{"id": i} for i in range(4)],
            process_chunk_fn=lambda c: {"status": "ok", "id": c["id"]},
            save_result_fn=lambda _c, _ch, _res: (save_tids.add(threading.get_ident()) or "ok"),
            max_workers=4,
            batch_commit_size=2,
        )
        assert counts == {"ok": 4}
        assert save_tids == {main_tid}
        assert len(worker_tids) >= 1
    finally:
        conn.close()

    # Verify timer-based ETA prints even while a worker is still in flight
    import time

    def slow_chunk(_c: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.14)
        return {"status": "ok"}

    conn = get_connection(tmp_db)
    try:
        counts = run_concurrent_preprocess(
            conn=conn,
            chunks=[{"id": 1}],
            process_chunk_fn=slow_chunk,
            save_result_fn=lambda _c, _ch, _res: "ok",
            max_workers=1,
            progress_interval_s=0.05,
        )
        assert counts == {"ok": 1}
        hb_out = capsys.readouterr().out
        assert "ETA: calculating..." in hb_out
        assert "[   1/1]" in hb_out
    finally:
        conn.close()


def test_bedrock_client_pool_size_configured(
    tmp_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import boto3

    captured: dict[str, Any] = {}

    def fake_boto3_client(service: str, **kwargs: Any) -> Any:
        captured["service"] = service
        captured["config"] = kwargs.get("config")
        return _FakeBedrockClient(
            [
                {
                    "stopReason": "end_turn",
                    "output": {"message": {"content": [{"text": '{"highlights": []}'}]}},
                }
            ]
        )

    conn = get_connection(tmp_db)
    try:
        insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="j.pdf",
            entry_date="2025-05-10",
            title="Pool Check",
            content="Testing boto3 connection pool sizing for concurrent preprocess.",
        )
    finally:
        conn.close()

    monkeypatch.setattr(boto3, "client", fake_boto3_client)
    stats = process_entries(
        db_path=tmp_db,
        provider="bedrock",
        model_id="qwen.test",
        max_workers=6,
    )
    assert stats.status_ok == 1
    assert captured["service"] == "bedrock-runtime"
    assert captured["config"] is not None
    assert captured["config"].max_pool_connections == 12
