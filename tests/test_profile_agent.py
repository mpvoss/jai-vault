from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from src.db import (
    compute_chunk_hash,
    get_connection,
    insert_entry_if_new,
    record_processed_chunk,
)
from src.preprocess import LLMCallResult
from src.profile_agent import (
    PROFILE_SUMMARY_SYSTEM_PROMPT,
    build_synthesis_input_payload,
    generate_profile_summary,
    get_entity_valence_stats,
    main,
    parse_profile_summary_response,
    run_full_profile_pipeline,
)
from src.render_dossier import DossierDocument

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_PATH = PROJECT_ROOT / "data" / "profile" / "sample_dossier.json"


def _load_sample() -> DossierDocument:
    return DossierDocument.model_validate_json(SAMPLE_PATH.read_text(encoding="utf-8"))


class _FakeBedrockClient:
    def __init__(self, response_text: str) -> None:
        self.response_text = response_text
        self.calls: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        assert "data_retention_mode" not in kwargs
        return {
            "stopReason": "end_turn",
            "output": {
                "message": {
                    "content": [
                        {"reasoningContent": {"reasoningText": {"text": "synthesizing"}}},
                        {"text": self.response_text},
                    ]
                }
            },
        }


def test_build_synthesis_input_payload_and_db_enrichment(tmp_db: Path) -> None:
    conn = get_connection(tmp_db)
    try:
        eid, _ = insert_entry_if_new(
            conn,
            source_type="journal",
            source_file="journals/2026.pdf",
            entry_date="2026-06-15",
            title="Synthetic Day",
            content="Mapped out a clear plan and laughed at my own over-engineering.",
            word_count=12,
            entry_year_month="2026-06",
            pronoun_i_ratio=0.08,
            hedge_density=0.01,
            temporal_focus="future",
        )
        record_processed_chunk(
            conn,
            entry_id=eid,
            chunk_index=0,
            chunk_hash=compute_chunk_hash("journal", "synthetic-pa-1"),
            model_used="test-model",
            status="ok",
            highlights=[
                {
                    "quote": "Mapped out a clear plan and laughed at my own over-engineering.",
                    "why_notable": "Self-aware humor.",
                    "category": "funny",
                    "tags_json": ["systems", "humor"],
                    "score": 4,
                    "valence": 0.6,
                    "energy": 4,
                    "emotions_json": ["amusement", "clarity"],
                    "sarcasm_flag": 1,
                    "locus_of_control": "internal",
                    "entities_json": ["Northstar"],
                    "is_open_loop": 0,
                }
            ],
        )
    finally:
        conn.close()

    sample = _load_sample()
    payload = build_synthesis_input_payload(
        sample,
        db_path=tmp_db,
        critic_notes=["Tension A: Rest ideals vs weekday over-scoping", "Tension B: Solo default vs group energy"],
    )

    # All 7 compact sections present
    assert set(payload.keys()) == {
        "evidence_basis",
        "executive_thesis",
        "ocean_profile",
        "core_spectrums",
        "cross_source_deltas",
        "telemetry_summary",
        "recurring_drivers",
        "top_tensions_and_critic_notes",
    }
    assert payload["evidence_basis"]["entries_analyzed"] == 920
    assert payload["evidence_basis"]["date_span"] == "2019-01 to 2026-12"

    # Anchor quote caps respected
    for spec in payload["core_spectrums"]:
        assert len(spec["anchor_quotes"]) <= 3
    for trait in payload["ocean_profile"]:
        assert len(trait["anchor_quotes"]) <= 2

    # DB telemetry & drivers enriched
    tsum = payload["telemetry_summary"]
    assert tsum["sarcasm_rate_pct"] == pytest.approx(100.0)
    assert tsum["temporal_focus_distribution_pct"] == {"future": 100.0}
    assert payload["recurring_drivers"]["positive"][0]["theme"] == "systems"
    assert payload["recurring_drivers"]["top_emotions"][0]["emotion"] == "amusement"

    # Critic tensions capped at 3
    assert len(payload["top_tensions_and_critic_notes"]) <= 3
    assert "Tension A: Rest ideals vs weekday over-scoping" in payload["top_tensions_and_critic_notes"]


def test_generate_profile_summary_mocked_bedrock_converse() -> None:
    response_json = {
        "profile_summary": {
            "headline": "Structured Builder Learning to Pace Without Guilt",
            "archetypes": [
                {
                    "label": "The Pragmatic Systems Builder",
                    "fit": "primary",
                    "basis": "Openness 82, Systems & Order 79, narrow 14-pt analytical band (19-33).",
                },
                {
                    "label": "The Selective Collaborator",
                    "fit": "secondary",
                    "basis": "Stimulation seeking 28 with relational depth 62 and recent shift 38->49.",
                },
            ],
            "paragraphs": [
                "Paragraph one synthesizes stable analytical structuring and solo recharge baseline.",
                "Paragraph two ties primary and secondary archetypes to OCEAN and spectrum metrics.",
                "Paragraph three distinguishes enduring traits from situational swings and rest gaps.",
            ],
            # Omit evidence_basis intentionally to verify backfill from header
        }
    }
    raw_reply = f"<think>Checking evidence grounding.</think>\n```json\n{json.dumps(response_json)}\n```"
    fake_client = _FakeBedrockClient(raw_reply)

    sample = _load_sample()
    summary = generate_profile_summary(
        sample,
        provider="bedrock",
        model_id="qwen.test-model",
        aws_region="us-east-1",
        client=fake_client,
    )

    assert len(fake_client.calls) == 1
    call = fake_client.calls[0]
    assert call["modelId"] == "qwen.test-model"
    assert call["system"][0]["text"] == PROFILE_SUMMARY_SYSTEM_PROMPT
    assert "insights_json" in call["messages"][0]["content"][0]["text"]

    assert summary.headline == "Structured Builder Learning to Pace Without Guilt"
    assert len(summary.archetypes) == 2
    assert summary.archetypes[0].fit == "primary"
    assert summary.archetypes[1].fit == "secondary"
    assert len(summary.paragraphs) == 3
    # Backfilled from dossier header
    assert summary.evidence_basis.entries_analyzed == 920
    assert summary.evidence_basis.date_span == "2019-01 to 2026-12"
    assert summary.evidence_basis.confidence == "high"


def test_parse_profile_summary_two_paragraphs_direct_root() -> None:
    raw = json.dumps(
        {
            "headline": "Calm Pragmatist with High Curiosity",
            "archetypes": [
                {
                    "label": "The Analytical Anchor",
                    "basis": "Narrow analytical framing range (19-33) and high Openness (82).",
                }
            ],
            "paragraphs": [
                "First grounded paragraph covering disposition and energy profile.",
                "Second grounded paragraph covering tensions and enduring vs situational traits.",
            ],
            "evidence_basis": {
                "entries_analyzed": 450,
                "date_span": "2022-01 to 2026-12",
                "confidence": "moderate",
            },
        }
    )
    parsed = parse_profile_summary_response(raw)
    assert len(parsed.paragraphs) == 2
    assert parsed.archetypes[0].fit == "primary"
    assert parsed.evidence_basis.entries_analyzed == 450
    assert parsed.evidence_basis.confidence == "moderate"


def test_profile_cli_dry_run_and_update_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dossier_path = tmp_path / "dossier.json"
    shutil.copy(SAMPLE_PATH, dossier_path)
    missing_db = tmp_path / "nonexistent.db"

    # Dry-run prints compact JSON without calling Bedrock
    rc_dry = main(["--input", str(dossier_path), "--db-path", str(missing_db), "--dry-run"])
    assert rc_dry == 0
    captured = json.loads(capsys.readouterr().out)
    assert "ocean_profile" in captured
    assert "core_spectrums" in captured

    # Mocked call_bedrock updates dossier.json and renders dossier.html
    def _fake_call_bedrock(*args: Any, **kwargs: Any) -> LLMCallResult:
        del args, kwargs
        return LLMCallResult(
            status="ok",
            model_used="bedrock:mock",
            raw_text=json.dumps(
                {
                    "profile_summary": {
                        "headline": "CLI Updated Profile Headline",
                        "archetypes": [
                            {
                                "label": "Systems Builder",
                                "fit": "primary",
                                "basis": "Openness 82, Systems & Order 79.",
                            }
                        ],
                        "paragraphs": [
                            "CLI paragraph one describing core disposition.",
                            "CLI paragraph two describing central growth edge.",
                        ],
                        "evidence_basis": {
                            "entries_analyzed": 920,
                            "date_span": "2019-01 to 2026-12",
                            "confidence": "high",
                        },
                    }
                }
            ),
        )

    monkeypatch.setattr("src.profile_agent.call_bedrock", _fake_call_bedrock)
    rc_run = main(
        [
            "--input",
            str(dossier_path),
            "--db-path",
            str(missing_db),
            "--provider",
            "bedrock",
            "--render-html",
        ]
    )
    assert rc_run == 0

    updated = DossierDocument.model_validate_json(dossier_path.read_text(encoding="utf-8"))
    assert updated.profile_summary is not None
    assert updated.profile_summary.headline == "CLI Updated Profile Headline"

    html_path = tmp_path / "dossier.html"
    assert html_path.exists()
    html_text = html_path.read_text(encoding="utf-8")
    assert "CLI Updated Profile Headline" in html_text
    assert 'id="profile-summary"' in html_text


def test_entity_valence_stats_read_only_and_8_lens_pipeline(
    tmp_db: Path, tmp_path: Path
) -> None:
    # Seed 9 dated entries across 3 eras with repeated entities + open loops + strengths.
    seed_rows = [
        ("journal", "2023-01-10", "Day 1", "Handled it with Alex and felt calm.", 0.7, 4, ["Alex"], 0),
        ("journal", "2023-02-10", "Day 2", "Alex helped clarify the roadmap.", 0.6, 4, ["alex"], 0),
        ("journal", "2023-03-10", "Day 3", "Proud I held a boundary with Alex.", 0.5, 4, ["Alex"], 0),
        ("journal", "2024-01-10", "Day 4", "I keep telling myself next week with Jordan.", -0.6, 2, ["Jordan"], 1),
        ("journal", "2024-01-11", "Day 5", "Recovered slightly after Jordan meeting.", 0.2, 3, ["Jordan"], 0),
        ("journal", "2024-06-10", "Day 6", "Once I finish X with Jordan I will rest.", -0.7, 2, ["jordan"], 1),
        ("therapy", "2025-01-10", "Sess 1", "Avoided conversation with Jordan again.", -0.5, 2, ["Jordan"], 1),
        ("reflection", "2025-06-10", "Refl 1", "Glad I figured out how to pace myself.", 0.8, 4, ["Alex"], 0),
        ("book", None, "Book 1", "Rest precedes durable craft.", 0.6, 3, [], 0),
    ]
    eids: list[int] = []
    conn = get_connection(tmp_db)
    try:
        for idx, (st, ed, title, text, val, eng, ents, is_loop) in enumerate(seed_rows):
            eid, _ = insert_entry_if_new(
                conn,
                source_type=st,
                source_file=f"{st}/f.pdf",
                entry_date=ed,
                title=title,
                content=text,
                word_count=len(text.split()),
                entry_year_month=ed[:7] if ed else None,
                pronoun_i_ratio=0.06,
                hedge_density=0.01,
                temporal_focus="present",
            )
            eids.append(eid)
            record_processed_chunk(
                conn,
                entry_id=eid,
                chunk_index=0,
                chunk_hash=compute_chunk_hash(st, f"lens-{idx}-{text}"),
                model_used="test-model",
                status="ok",
                highlights=[
                    {
                        "quote": text,
                        "why_notable": "Seeded.",
                        "category": "insight",
                        "tags_json": ["pacing", "boundaries"],
                        "score": 5,
                        "valence": val,
                        "energy": eng,
                        "emotions_json": ["clarity"],
                        "sarcasm_flag": 0,
                        "locus_of_control": "internal",
                        "entities_json": ents,
                        "is_open_loop": is_loop,
                    }
                ],
            )
    finally:
        conn.close()

    # Verify read-only entity valence aggregation (case-insensitive + 48h shift).
    ro_conn = get_connection(tmp_db, read_only=True)
    try:
        draining = get_entity_valence_stats(ro_conn, min_mentions=3, order="asc", limit=5)
        lifting = get_entity_valence_stats(ro_conn, min_mentions=3, order="desc", limit=5)
        assert draining[0]["entity"] == "Jordan"
        assert draining[0]["mention_count"] == 4
        assert draining[0]["mean_valence"] < 0
        assert draining[0]["trailing_48h_valence_delta"] is not None
        assert lifting[0]["entity"] == "Alex"
        assert lifting[0]["mention_count"] == 4
        assert lifting[0]["mean_valence"] > 0
        # Confirm connection truly rejects writes.
        with pytest.raises(Exception):
            ro_conn.execute("DELETE FROM entries")
    finally:
        ro_conn.close()

    def _fake_lens_llm(system_prompt: str, user_prompt: str) -> LLMCallResult:
        del user_prompt
        if "4 bipolar spectrums" in system_prompt:
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps(
                    {
                        "status": "ok",
                        "core_spectrums": [
                            {
                                "id": "autonomy-connection",
                                "left_pole": "Autonomy",
                                "right_pole": "Connection",
                                "mean_score": 42,
                                "min_score": 30,
                                "max_score": 58,
                                "recent_score": 50,
                                "stability_label": "moderate_range",
                                "interpretation": "Balanced autonomy with steady relational check-ins.",
                                "evidence": {
                                    "evidence_id": "ev-spec-1",
                                    "label": "Autonomy vs Connection",
                                    "summary": "Grounded in 3 entries.",
                                    "confidence": "moderate",
                                    "supporting_quotes": [
                                        {"entry_id": eids[0], "quote": seed_rows[0][3]}
                                    ],
                                    "counter_evidence_quotes": [
                                        {"entry_id": eids[2], "quote": seed_rows[2][3]}
                                    ],
                                },
                            }
                        ],
                    }
                ),
            )
        if "Estimate Big Five" in system_prompt:
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps(
                    {
                        "status": "ok",
                        "ocean_profile": [
                            {
                                "code": "C",
                                "name": "Conscientiousness",
                                "score": 74,
                                "confidence": "moderate",
                                "summary": "Consistent planning habits.",
                                "facets": [
                                    {
                                        "id": "c-f1",
                                        "name": "Self-Discipline",
                                        "score": 72,
                                        "confidence": "moderate",
                                        "evidence": {
                                            "evidence_id": "ev-c-f1",
                                            "label": "Self-Discipline",
                                            "summary": "Follow-through visible.",
                                            "confidence": "moderate",
                                            "supporting_quotes": [
                                                {"entry_id": eids[0], "quote": seed_rows[0][3]}
                                            ],
                                            "counter_evidence_quotes": [],
                                        },
                                    }
                                ],
                                "evidence": {
                                    "evidence_id": "ev-ocean-c",
                                    "label": "Conscientiousness",
                                    "summary": "High baseline.",
                                    "confidence": "moderate",
                                    "supporting_quotes": [
                                        {"entry_id": eids[0], "quote": seed_rows[0][3]}
                                    ],
                                    "counter_evidence_quotes": [],
                                },
                            }
                        ],
                    }
                ),
            )
        if "Compare lived daily writing" in system_prompt:
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps({"status": "insufficient_signal", "cross_source_deltas": []}),
            )
        if "chronologically balanced eras" in system_prompt:
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps(
                    {
                        "status": "ok",
                        "era_notes": [
                            {"era": "Earliest Era", "key_shift": "Steady baseline."},
                            {"era": "Middle Era", "key_shift": "More open loops logged."},
                            {"era": "Latest Era", "key_shift": "Clearer pacing reflections."},
                        ],
                    }
                ),
            )
        if "devil's advocate" in system_prompt:
            # Return one valid 3-receipt claim + one invalid 2-receipt claim (must be dropped).
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps(
                    {
                        "blind_spots_and_friction": {
                            "status": "ok",
                            "summary": "Deferred conversations recur with Jordan.",
                            "items": [
                                {
                                    "category": "say_do_gap",
                                    "claim": "Repeatedly defers hard Jordan conversations.",
                                    "the_pattern": "Pushes back action until 'next week'.",
                                    "the_receipts": [
                                        {"entry_id": eids[3], "quote": seed_rows[3][3]},
                                        {"entry_id": eids[5], "quote": seed_rows[5][3]},
                                        {"entry_id": eids[6], "quote": seed_rows[6][3]},
                                    ],
                                    "steelman_counter": "Might be waiting for calmer context.",
                                },
                                {
                                    "category": "avoided_conclusion",
                                    "claim": "Should be dropped (<3 receipts).",
                                    "the_pattern": "Only 2 receipts.",
                                    "the_receipts": [
                                        {"entry_id": eids[3], "quote": seed_rows[3][3]},
                                        {"entry_id": eids[5], "quote": seed_rows[5][3]},
                                    ],
                                    "steelman_counter": "Thin signal.",
                                },
                            ],
                        }
                    }
                ),
            )
        if "durable strengths" in system_prompt:
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps(
                    {
                        "unnoticed_strengths": {
                            "status": "ok",
                            "summary": "Steady boundary-holding and calm execution.",
                            "items": [
                                {
                                    "category": "quiet_competence",
                                    "headline": "Handles hard moments calmly",
                                    "why_it_goes_unnoticed": "Minimized in passing notes.",
                                    "the_receipts": [
                                        {"entry_id": eids[0], "quote": seed_rows[0][3]},
                                        {"entry_id": eids[1], "quote": seed_rows[1][3]},
                                        {"entry_id": eids[2], "quote": seed_rows[2][3]},
                                    ],
                                    "reality_check": "Still harder during high-stress weeks.",
                                }
                            ],
                        }
                    }
                ),
            )
        if "personal playbook" in system_prompt:
            return LLMCallResult(
                status="ok",
                model_used="mock",
                raw_text=json.dumps(
                    {
                        "executive_thesis": "Balanced builder with clear pacing growth edge.",
                        "operating_manual": {
                            "energy_recharge_triggers": [],
                            "early_warning_signs": [],
                            "high_leverage_environments": [],
                        },
                        "experiments": [],
                        "blind_spot_prompts": [],
                    }
                ),
            )
        # Final profile_summary synthesis pass
        return LLMCallResult(
            status="ok",
            model_used="mock",
            raw_text=json.dumps(
                {
                    "profile_summary": {
                        "headline": "Steady Pacer Closing Say-Do Loops",
                        "archetypes": [
                            {
                                "label": "The Grounded Planner",
                                "fit": "primary",
                                "basis": "Conscientiousness 74 and consistent reflection habits.",
                            }
                        ],
                        "paragraphs": [
                            "Paragraph one summarizes grounded baseline and energy.",
                            "Paragraph two summarizes deferred Jordan loops and growth.",
                        ],
                        "evidence_basis": {
                            "entries_analyzed": 9,
                            "date_span": "2023-01 to 2025-06",
                            "confidence": "emerging",
                        },
                    }
                }
            ),
        )

    out_dir = tmp_path / "profile"
    dossier = run_full_profile_pipeline(
        db_path=tmp_db,
        profile_dir=out_dir,
        provider="bedrock",
        model_id="mock-model",
        llm_callable=_fake_lens_llm,
        render_html=True,
    )

    assert dossier.lens_statuses["cross_source_deltas"] == "insufficient_signal"
    assert dossier.lens_statuses["recurring_loops"] == "insufficient_signal"
    assert dossier.entity_valence is not None
    assert "not causation" in dossier.entity_valence.disclaimer.lower()
    assert dossier.mirrors is not None
    # Claim with <3 receipts dropped; valid 3-receipt claim kept.
    assert len(dossier.mirrors.blind_spots_and_friction.items) == 1
    assert len(dossier.mirrors.blind_spots_and_friction.items[0].the_receipts) == 3
    assert len(dossier.mirrors.unnoticed_strengths.items) == 1
    assert dossier.profile_summary is not None
    assert dossier.profile_summary.headline == "Steady Pacer Closing Say-Do Loops"

    html_text = (out_dir / "dossier.html").read_text(encoding="utf-8")
    assert "Reveal Hard Truths" in html_text
    assert "Unnoticed Strengths &amp; Growth" in html_text
    assert "not causation" in html_text.lower()
    assert "Earliest Era" in html_text
