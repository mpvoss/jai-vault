from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sqlite3
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from src.config import get_settings
from src.db import get_connection
from src.embeddings import detect_recurring_loops
from src.preprocess import (
    LLMCallResult,
    call_bedrock,
    call_openai_compat,
)
from src.render_dossier import (
    SOURCE_ORDER,
    ConfidenceLevel,
    DossierDocument,
    ProfileSummary,
    SourceModality,
    assemble_dossier_from_profile_dir,
    enrich_dossier_from_db,
    render_dossier_html,
)

logger = logging.getLogger(__name__)

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_RETRYABLE_BEDROCK_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "InternalServerException",
        "ModelTimeoutException",
        "ModelNotReadyException",
    }
)

_ENTITY_CAUSATION_DISCLAIMER = (
    "Mention valence reflects correlation in surrounding writing, not causation. "
    "People or topics often appear when you process hard decisions or intense events."
)

_ANTI_SYCOPHANCY_CLAUSE = (
    "ANTI-SYCOPHANCY & EXIT HATCH RULE: Never fabricate Barnum-effect traits, horoscope fluff, "
    "or hollow praise adjectives (amazing, extraordinary, inspiring, remarkable, phenomenal). "
    "If the supplied evidence is thin, contradictory without a clear pattern, or lacks enough "
    "dated receipts to support a claim, set \"status\": \"insufficient_signal\" and explain why "
    "rather than forcing a conclusion."
)

_FLATTERY_WORDS = frozenset(
    {"amazing", "extraordinary", "inspiring", "remarkable", "phenomenal", "unbelievable"}
)

PROFILE_SUMMARY_SYSTEM_PROMPT = """You are an objective longitudinal psychologist and editorial biographer synthesizing a 2-to-3 paragraph Psychological Profile & Archetype Summary from structured psychometric and linguistic metrics.

You are operating in a zero-data-retention environment (AWS Bedrock account data_retention_mode=none). Do not request raw archive access; rely exclusively on the structured synthesis payload provided by the user.

Strict Writing & Grounding Rules:
1. Write EXACTLY 2 or 3 crisp paragraphs in plain, grounded English ("paragraphs": array of 2 or 3 strings).
   - Paragraph 1: Overall synthesis — core disposition, energy profile, cognitive style, and how this person consistently navigates complexity, decisions, and stress.
   - Paragraph 2: Archetypes & strengths — which psychological/behavioral archetypes fit best, what makes them effective across modalities, and where the data shows durable consistency.
   - Paragraph 3 (optional 3rd paragraph, strongly recommended when cross-source tensions exist): Central tensions & growth edges — where lived daily behavior (journals/therapy) diverges from aspirational values (books/reflections), situational shifts vs. enduring traits, and the primary blind spot worth watching.
2. Avoid horoscope fluff, clinical diagnoses, or hollow flattery. Never use vague praise adjectives like "amazing", "inspiring", "extraordinary", or "remarkable".
3. Explicitly distinguish ENDURING TRAITS (narrow historical range bands, stable across years and modalities) from SITUATIONAL PHASES (wide state-dependent swings or recent 12-month shifts).
4. Assign 2 (or up to 3) grounded archetypes ("fit": "primary" or "secondary"). Every archetype "basis" MUST cite specific metrics from the payload (e.g., OCEAN facet scores, spectrum range bands, cross-source point gaps, or I-ratio/hedge/sarcasm telemetry). Never invent unsupported labels.
5. Return ONLY valid JSON matching the exact schema below, with no markdown fences or commentary outside the JSON object:

{
  "profile_summary": {
    "headline": "Concise 6-to-12 word plain-English synthesis headline",
    "archetypes": [
      {
        "label": "The Pragmatic Systems Builder",
        "fit": "primary",
        "basis": "Concrete metric basis citing OCEAN facets, spectrum stability, or telemetry."
      },
      {
        "label": "The Selective Collaborator",
        "fit": "secondary",
        "basis": "Concrete metric basis citing secondary pattern or cross-source behavior."
      }
    ],
    "paragraphs": [
      "Paragraph 1...",
      "Paragraph 2...",
      "Paragraph 3..."
    ],
    "evidence_basis": {
      "entries_analyzed": 920,
      "date_span": "2019-01 to 2026-12",
      "confidence": "high"
    }
  }
}"""


def _truncate_text(value: Any, max_chars: int = 220) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= max_chars:
        return text
    return f"{text[: max_chars - 1].rstrip()}…"


def _extract_anchor_quotes(
    evidence: Mapping[str, Any] | None,
    *,
    max_supporting: int = 2,
    max_counter: int = 1,
) -> list[dict[str, Any]]:
    if not isinstance(evidence, Mapping):
        return []
    anchors: list[dict[str, Any]] = []
    for kind, key, cap in (
        ("supporting", "supporting_quotes", max_supporting),
        ("counter", "counter_evidence_quotes", max_counter),
    ):
        raw_list = evidence.get(key)
        if not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
            continue
        for q in list(raw_list)[:cap]:
            if not isinstance(q, Mapping) or not q.get("quote"):
                continue
            anchors.append(
                {
                    "role": kind,
                    "entry_id": q.get("entry_id"),
                    "source_type": q.get("source_type"),
                    "date": q.get("entry_date") or q.get("title"),
                    "quote": _truncate_text(q.get("quote"), 220),
                }
            )
    return anchors


def _format_date_span(start: str | None, end: str | None) -> str:
    s = (start or "").strip()
    e = (end or "").strip()
    if len(s) >= 7 and len(e) >= 7:
        return f"{s[:7]} to {e[:7]}"
    if s and e:
        return f"{s} to {e}"
    return s or e or "unknown"


def _compute_db_telemetry_and_drivers(
    db_path: Path,
    *,
    top_n: int = 6,
) -> dict[str, Any]:
    if not db_path.exists():
        return {}

    conn = get_connection(db_path, read_only=True)
    try:
        tf_rows = conn.execute(
            """
            SELECT temporal_focus, COUNT(*) AS cnt
            FROM entries
            WHERE temporal_focus IS NOT NULL
            GROUP BY temporal_focus
            """
        ).fetchall()

        hl_totals = conn.execute(
            """
            SELECT
                COUNT(*) AS total_hl,
                COALESCE(SUM(CASE WHEN sarcasm_flag = 1 THEN 1 ELSE 0 END), 0) AS sarcasm_hl
            FROM highlights
            WHERE muted = 0
            """
        ).fetchone()

        hl_rows = conn.execute(
            """
            SELECT tags_json, emotions_json, category, score, valence, sarcasm_flag
            FROM highlights
            WHERE muted = 0 AND valence IS NOT NULL
            """
        ).fetchall()
    except sqlite3.Error as exc:
        logger.warning("Skipping optional DB telemetry enrichment for synthesis: %s", exc)
        return {}
    finally:
        conn.close()

    tf_total = sum(int(r["cnt"]) for r in tf_rows)
    temporal_dist = (
        {
            str(r["temporal_focus"]): round((int(r["cnt"]) / tf_total) * 100.0, 1)
            for r in tf_rows
        }
        if tf_total > 0
        else {}
    )

    total_hl = int(hl_totals["total_hl"] or 0) if hl_totals else 0
    sarcasm_hl = int(hl_totals["sarcasm_hl"] or 0) if hl_totals else 0
    sarcasm_rate_pct = round((sarcasm_hl / total_hl) * 100.0, 2) if total_hl > 0 else 0.0

    pos_weights: dict[str, float] = defaultdict(float)
    neg_weights: dict[str, float] = defaultdict(float)
    emo_counts: Counter[str] = Counter()

    for r in hl_rows:
        valence = float(r["valence"])
        score = int(r["score"] or 3)
        sarcasm = int(r["sarcasm_flag"] or 0) == 1

        try:
            tags = json.loads(r["tags_json"] or "[]")
        except ValueError:
            tags = []
        try:
            emotions = json.loads(r["emotions_json"] or "[]")
        except ValueError:
            emotions = []

        for emo in emotions:
            if isinstance(emo, str) and emo.strip():
                emo_counts[emo.strip().lower()] += 1

        if valence == 0.0 or (valence < 0 and sarcasm):
            continue
        weight = abs(valence) * score
        labels = [str(t).strip().lower() for t in tags if str(t).strip()]
        if not labels and r["category"]:
            labels = [str(r["category"]).strip().lower()]
        for lbl in labels:
            if valence > 0:
                pos_weights[lbl] += weight
            else:
                neg_weights[lbl] += weight

    return {
        "temporal_focus_distribution_pct": temporal_dist,
        "sarcasm_rate_pct": sarcasm_rate_pct,
        "active_highlights": total_hl,
        "positive_drivers": [
            {"theme": k, "weight": round(v, 2)}
            for k, v in sorted(pos_weights.items(), key=lambda kv: -kv[1])[:top_n]
        ],
        "negative_drivers": [
            {"theme": k, "weight": round(v, 2)}
            for k, v in sorted(neg_weights.items(), key=lambda kv: -kv[1])[:top_n]
        ],
        "top_emotions": [
            {"emotion": k, "count": cnt} for k, cnt in emo_counts.most_common(top_n)
        ],
    }


def build_synthesis_input_payload(
    dossier_payload: Mapping[str, Any] | DossierDocument,
    *,
    db_path: Path | None = None,
    critic_notes: Sequence[str] | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a compact, grounded JSON payload for the final profile_summary pass."""
    raw: dict[str, Any] = (
        dossier_payload.model_dump()
        if isinstance(dossier_payload, DossierDocument)
        else dict(dossier_payload)
    )

    header = dict(raw.get("header") or {})
    date_span = _format_date_span(
        header.get("date_span_start"), header.get("date_span_end")
    )

    # 1. Big Five (OCEAN) scores + facet notes + confidence + 2 anchor quotes
    ocean_compact: list[dict[str, Any]] = []
    for trait in raw.get("ocean_profile") or []:
        if not isinstance(trait, Mapping):
            continue
        facets_compact = [
            {
                "name": f.get("name"),
                "score": f.get("score"),
                "confidence": f.get("confidence"),
                "note": _truncate_text((f.get("evidence") or {}).get("summary"), 160),
            }
            for f in (trait.get("facets") or [])
            if isinstance(f, Mapping)
        ]
        ocean_compact.append(
            {
                "code": trait.get("code"),
                "name": trait.get("name"),
                "score": trait.get("score"),
                "min_score": trait.get("min_score"),
                "max_score": trait.get("max_score"),
                "confidence": trait.get("confidence"),
                "summary": _truncate_text(trait.get("summary"), 200),
                "facets": facets_compact,
                "anchor_quotes": _extract_anchor_quotes(
                    trait.get("evidence"), max_supporting=1, max_counter=1
                ),
            }
        )

    # 2. Core Spectrum placements (mean, min/max band, recent shift, stability, 2-3 quotes)
    spectrums_compact: list[dict[str, Any]] = []
    for spec in raw.get("core_spectrums") or []:
        if not isinstance(spec, Mapping):
            continue
        min_s = float(spec.get("min_score", 0.0))
        max_s = float(spec.get("max_score", 0.0))
        spectrums_compact.append(
            {
                "id": spec.get("id"),
                "poles": f"{spec.get('left_pole')} <-> {spec.get('right_pole')}",
                "mean_score": spec.get("mean_score"),
                "range_band": [min_s, max_s],
                "range_width": round(abs(max_s - min_s), 1),
                "recent_score": spec.get("recent_score"),
                "stability_label": spec.get("stability_label"),
                "interpretation": _truncate_text(spec.get("interpretation"), 200),
                "anchor_quotes": _extract_anchor_quotes(
                    spec.get("evidence"), max_supporting=2, max_counter=1
                ),
            }
        )

    # 3. Cross-Source Deltas
    deltas_compact: list[dict[str, Any]] = []
    for delta in raw.get("cross_source_deltas") or []:
        if not isinstance(delta, Mapping):
            continue
        scores_map = dict(delta.get("scores_by_source") or {})
        vals = [float(v) for v in scores_map.values() if isinstance(v, (int, float))]
        spread = round(max(vals) - min(vals), 1) if vals else 0.0
        deltas_compact.append(
            {
                "dimension": delta.get("dimension"),
                "scores_by_source": scores_map,
                "spread_pts": spread,
                "tension_summary": _truncate_text(delta.get("tension_summary"), 200),
                "anchor_quotes": _extract_anchor_quotes(
                    delta.get("evidence"), max_supporting=2, max_counter=1
                ),
            }
        )

    # 4. Quantitative Telemetry Summary
    db_stats = _compute_db_telemetry_and_drivers(db_path) if db_path is not None else {}
    telemetry_metrics: list[dict[str, Any]] = []
    for series in raw.get("telemetry_strip") or []:
        if not isinstance(series, Mapping):
            continue
        pts = series.get("points") or []
        first_pt = pts[0] if pts and isinstance(pts[0], Mapping) else None
        last_pt = pts[-1] if pts and isinstance(pts[-1], Mapping) else None
        telemetry_metrics.append(
            {
                "id": series.get("id"),
                "label": series.get("label"),
                "current_display": series.get("current_display"),
                "baseline_mean": series.get("baseline_mean"),
                "delta_label": series.get("delta_label"),
                "trend_endpoints": (
                    {
                        "start": f"{first_pt.get('period')}: {first_pt.get('value')}",
                        "end": f"{last_pt.get('period')}: {last_pt.get('value')}",
                    }
                    if first_pt and last_pt
                    else None
                ),
                "annotations": [
                    f"{a.get('period')}: {a.get('label')}"
                    for a in (series.get("annotations") or [])[:2]
                    if isinstance(a, Mapping)
                ],
            }
        )

    telemetry_summary: dict[str, Any] = {
        "series": telemetry_metrics,
        "temporal_focus_distribution_pct": (
            raw.get("temporal_focus_distribution_pct")
            or db_stats.get("temporal_focus_distribution_pct")
            or {}
        ),
        "sarcasm_rate_pct": (
            raw.get("sarcasm_rate_pct")
            if raw.get("sarcasm_rate_pct") is not None
            else db_stats.get("sarcasm_rate_pct")
        ),
    }

    # 5. Top 5-8 Recurring Themes / Emotions / Drivers (positive & negative)
    op_manual = dict(raw.get("operating_manual") or {})
    fallback_pos = [
        _truncate_text(item.get("headline"), 90)
        for item in [
            *(op_manual.get("energy_recharge_triggers") or []),
            *(op_manual.get("high_leverage_environments") or []),
        ]
        if isinstance(item, Mapping) and item.get("headline")
    ][:6]
    fallback_neg = [
        _truncate_text(item.get("headline"), 90)
        for item in (op_manual.get("early_warning_signs") or [])
        if isinstance(item, Mapping) and item.get("headline")
    ][:6]

    recurring_drivers = {
        "positive": raw.get("positive_drivers")
        or db_stats.get("positive_drivers")
        or fallback_pos,
        "negative": raw.get("negative_drivers")
        or db_stats.get("negative_drivers")
        or fallback_neg,
        "top_emotions": raw.get("top_emotions") or db_stats.get("top_emotions") or [],
    }

    # 6. Top 2-3 Tensions or Contradictions (Devil's Advocate critic pass + widest gaps + blind spots)
    tensions: list[str] = []
    explicit_critic = critic_notes if critic_notes is not None else raw.get("critic_notes")
    if isinstance(explicit_critic, Sequence) and not isinstance(
        explicit_critic, (str, bytes)
    ):
        for note in explicit_critic:
            if note:
                tensions.append(_truncate_text(note, 220))
    elif isinstance(explicit_critic, Mapping):
        for val in explicit_critic.values():
            if isinstance(val, str) and val.strip():
                tensions.append(_truncate_text(val, 220))
            elif isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
                for sub in val:
                    if sub:
                        tensions.append(_truncate_text(sub, 220))

    sorted_deltas = sorted(
        deltas_compact, key=lambda d: float(d.get("spread_pts") or 0.0), reverse=True
    )
    for d in sorted_deltas[:2]:
        if d.get("tension_summary"):
            tensions.append(f"{d['dimension']} (Δ {d['spread_pts']} pts): {d['tension_summary']}")

    for bp in (raw.get("blind_spot_prompts") or [])[:2]:
        if isinstance(bp, Mapping) and bp.get("blind_spot_signal"):
            tensions.append(
                f"Blind spot ({bp.get('theme')}): {_truncate_text(bp.get('blind_spot_signal'), 180)}"
            )

    mirrors_raw = raw.get("mirrors")
    if isinstance(mirrors_raw, Mapping):
        bs = mirrors_raw.get("blind_spots_and_friction")
        if isinstance(bs, Mapping) and bs.get("status") != "insufficient_signal":
            for item in (bs.get("items") or [])[:2]:
                if isinstance(item, Mapping) and item.get("claim"):
                    tensions.append(f"Hard truth: {_truncate_text(item.get('claim'), 180)}")

    deduped_tensions: list[str] = []
    for t in tensions:
        if t not in deduped_tensions:
            deduped_tensions.append(t)
        if len(deduped_tensions) >= 4:
            break

    return {
        "evidence_basis": {
            "entries_analyzed": int(header.get("total_entries") or 0),
            "date_span": date_span,
            "confidence": header.get("overall_confidence") or "moderate",
            "source_breakdown": header.get("source_breakdown") or {},
        },
        "executive_thesis": _truncate_text(raw.get("executive_thesis"), 360),
        "ocean_profile": ocean_compact,
        "core_spectrums": spectrums_compact,
        "cross_source_deltas": deltas_compact,
        "telemetry_summary": telemetry_summary,
        "recurring_drivers": recurring_drivers,
        "top_tensions_and_critic_notes": deduped_tensions[:3],
    }


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
    cleaned = _THINK_TAG_RE.sub("", raw_text).strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("LLM response did not contain a JSON object")
    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("LLM response JSON root must be an object")
    return parsed


def _normalize_paragraphs(raw_paragraphs: Any) -> list[str]:
    if isinstance(raw_paragraphs, str):
        parts = [p.strip() for p in re.split(r"\n\s*\n", raw_paragraphs) if p.strip()]
    elif isinstance(raw_paragraphs, Sequence):
        parts = [" ".join(str(p).split()) for p in raw_paragraphs if str(p).strip()]
    else:
        parts = []

    if len(parts) > 3:
        parts = [*parts[:2], " ".join(parts[2:])]
    elif len(parts) == 1 and len(parts[0]) >= 160:
        sentences = [s.strip() for s in _SENTENCE_BOUNDARY_RE.split(parts[0]) if s.strip()]
        if len(sentences) >= 2:
            mid = max(1, len(sentences) // 2)
            parts = [" ".join(sentences[:mid]), " ".join(sentences[mid:])]

    return parts


def parse_profile_summary_response(
    raw_text: str,
    *,
    default_entries_analyzed: int = 0,
    default_date_span: str = "unknown",
    default_confidence: ConfidenceLevel = "moderate",
) -> ProfileSummary:
    root = _extract_json_dict(raw_text)
    candidate = (
        dict(root["profile_summary"])
        if isinstance(root.get("profile_summary"), Mapping)
        else dict(root)
    )

    candidate["paragraphs"] = _normalize_paragraphs(candidate.get("paragraphs"))

    raw_basis = candidate.get("evidence_basis")
    basis: dict[str, Any] = dict(raw_basis) if isinstance(raw_basis, Mapping) else {}
    if not basis.get("entries_analyzed"):
        basis["entries_analyzed"] = default_entries_analyzed
    if not basis.get("date_span"):
        basis["date_span"] = default_date_span
    if basis.get("confidence") not in ("high", "moderate", "emerging", "low"):
        basis["confidence"] = default_confidence
    candidate["evidence_basis"] = basis

    raw_archetypes = candidate.get("archetypes")
    if isinstance(raw_archetypes, Sequence) and not isinstance(raw_archetypes, (str, bytes)):
        normalized_arch: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_archetypes[:3]):
            if not isinstance(item, Mapping):
                continue
            fit_raw = str(item.get("fit", "")).strip().lower()
            fit = fit_raw if fit_raw in ("primary", "secondary") else ("primary" if idx == 0 else "secondary")
            normalized_arch.append(
                {
                    "label": str(item.get("label", "")).strip(),
                    "fit": fit,
                    "basis": str(item.get("basis", "")).strip(),
                }
            )
        candidate["archetypes"] = [a for a in normalized_arch if a["label"] and a["basis"]]

    return ProfileSummary.model_validate(candidate)


def generate_profile_summary(
    dossier_payload: Mapping[str, Any] | DossierDocument,
    *,
    llm_callable: Callable[[str], LLMCallResult] | None = None,
    provider: str | None = None,
    model_id: str | None = None,
    aws_region: str | None = None,
    client: Any | None = None,
    db_path: Path | None = None,
    critic_notes: Sequence[str] | Mapping[str, Any] | None = None,
) -> ProfileSummary:
    """Synthesize the 2-3 paragraph Psychological Profile & Archetypes from structured Insights JSON."""
    settings = get_settings()
    resolved_provider = provider or settings.llm_provider
    resolved_region = aws_region or settings.aws_region
    if resolved_provider == "bedrock":
        resolved_model = model_id or settings.bedrock_model_id
    elif resolved_provider == "ollama":
        resolved_model = model_id or settings.ollama_chat_model
    else:
        resolved_model = model_id or settings.openai_compat_model

    compact_input = build_synthesis_input_payload(
        dossier_payload,
        db_path=db_path,
        critic_notes=critic_notes,
    )
    user_prompt = (
        "Synthesize `profile_summary` from the following structured Insights payload:\n"
        f"<insights_json>\n{json.dumps(compact_input, ensure_ascii=False, indent=2)}\n</insights_json>"
    )

    if llm_callable is not None:
        result = llm_callable(user_prompt)
    elif resolved_provider == "bedrock":
        result = call_bedrock(
            user_prompt,
            model_id=resolved_model,
            aws_region=resolved_region,
            client=client,
            system_prompt=PROFILE_SUMMARY_SYSTEM_PROMPT,
        )
    else:
        http_client = client if isinstance(client, httpx.Client) else None
        if resolved_provider == "ollama":
            compat_base_url = f"{settings.ollama_base_url.rstrip('/')}/v1"
            compat_api_key = "EMPTY"
            compat_prefix = "ollama"
        else:
            compat_base_url = settings.openai_compat_base_url
            compat_api_key = settings.openai_compat_api_key
            compat_prefix = "openai-compat"
        result = call_openai_compat(
            user_prompt,
            base_url=compat_base_url,
            model_id=resolved_model,
            api_key=compat_api_key,
            client=http_client,
            system_prompt=PROFILE_SUMMARY_SYSTEM_PROMPT,
            model_used_prefix=compat_prefix,
        )

    if result.status != "ok":
        raise RuntimeError(
            f"Profile summary synthesis failed with status={result.status!r}: "
            f"{result.error_detail or 'no output'}"
        )

    basis = compact_input["evidence_basis"]
    conf_raw = str(basis.get("confidence", "moderate"))
    default_conf: ConfidenceLevel = (
        conf_raw  # type: ignore[assignment]
        if conf_raw in ("high", "moderate", "emerging", "low")
        else "moderate"
    )
    return parse_profile_summary_response(
        result.raw_text,
        default_entries_analyzed=int(basis.get("entries_analyzed") or 0),
        default_date_span=str(basis.get("date_span") or "unknown"),
        default_confidence=default_conf,
    )


def _invoke_bedrock_converse(
    user_prompt: str,
    *,
    system_prompt: str,
    model_id: str,
    aws_region: str = "us-east-1",
    client: Any | None = None,
    max_tokens: int = 8000,
    temperature: float = 0.15,
    max_retries: int = 8,
    base_backoff: float = 0.5,
    max_backoff: float = 20.0,
) -> LLMCallResult:
    """Invoke Bedrock Converse with jittered exponential backoff for transient rate limits."""
    model_used = f"bedrock:{model_id}"
    br_client = client
    if br_client is None:
        import boto3
        from botocore.config import Config

        br_client = boto3.client(
            "bedrock-runtime",
            region_name=aws_region,
            config=Config(read_timeout=240, connect_timeout=30),
        )

    for attempt in range(max_retries + 1):
        try:
            resp = br_client.converse(
                modelId=model_id,
                system=[{"text": system_prompt}],
                messages=[{"role": "user", "content": [{"text": user_prompt}]}],
                inferenceConfig={"temperature": temperature, "maxTokens": max_tokens},
            )
            stop_reason = resp.get("stopReason")
            if stop_reason in ("content_filtered", "guardrail_intervened"):
                return LLMCallResult(
                    status="content_filtered",
                    raw_text="",
                    model_used=model_used,
                )
            blocks = resp.get("output", {}).get("message", {}).get("content", [])
            raw_text = "".join(
                str(block["text"])
                for block in blocks
                if isinstance(block, dict) and "text" in block
            )
            return LLMCallResult(status="ok", raw_text=raw_text, model_used=model_used)
        except Exception as exc:
            err_code = ""
            response_attr = getattr(exc, "response", None)
            if isinstance(response_attr, dict):
                err_code = str(response_attr.get("Error", {}).get("Code", ""))
            msg = str(exc)
            combined_lower = f"{err_code} {msg}".lower()
            if (
                "content_filter" in combined_lower
                or "content filter" in combined_lower
                or "guardrail" in combined_lower
            ):
                return LLMCallResult(
                    status="content_filtered",
                    raw_text="",
                    model_used=model_used,
                    error_detail=msg,
                )
            retryable = err_code in _RETRYABLE_BEDROCK_CODES or (
                err_code == ""
                and ("throttl" in combined_lower or "read timeout" in combined_lower or "timed out" in combined_lower)
            )
            if attempt < max_retries and retryable:
                sleep_s = min(max_backoff, base_backoff * (2**attempt)) + random.uniform(
                    0.0, 0.5
                )
                log_fn = logger.warning if attempt >= 2 else logger.debug
                log_fn(
                    "Bedrock converse retry %d/%d after %s (sleep %.2fs)",
                    attempt + 1,
                    max_retries,
                    err_code or type(exc).__name__,
                    sleep_s,
                )
                time.sleep(sleep_s)
                continue
            return LLMCallResult(
                status="error",
                raw_text="",
                model_used=model_used,
                error_detail=msg,
            )

    return LLMCallResult(
        status="error",
        raw_text="",
        model_used=model_used,
        error_detail="Exceeded maximum retries",
    )


def _call_lens_llm(
    user_prompt: str,
    *,
    system_prompt: str,
    provider: str,
    model_id: str,
    aws_region: str,
    openai_compat_base_url: str,
    openai_compat_api_key: str,
    client: Any | None = None,
    llm_callable: Callable[[str, str], LLMCallResult] | None = None,
    max_json_attempts: int = 2,
) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(max_json_attempts):
        if llm_callable is not None:
            result = llm_callable(system_prompt, user_prompt)
        elif provider == "bedrock":
            result = _invoke_bedrock_converse(
                user_prompt,
                system_prompt=system_prompt,
                model_id=model_id,
                aws_region=aws_region,
                client=client,
            )
        else:
            http_client = client if isinstance(client, httpx.Client) else None
            prefix = "ollama" if provider == "ollama" else "openai-compat"
            result = call_openai_compat(
                user_prompt,
                base_url=openai_compat_base_url,
                model_id=model_id,
                api_key=openai_compat_api_key,
                client=http_client,
                system_prompt=system_prompt,
                model_used_prefix=prefix,
            )

        if result.status != "ok":
            raise RuntimeError(
                f"Lens LLM call failed with status={result.status!r}: "
                f"{result.error_detail or 'no output'}"
            )
        try:
            return _extract_json_dict(result.raw_text)
        except (ValueError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt + 1 < max_json_attempts:
                logger.warning(
                    "Invalid JSON from lens LLM (attempt %d/%d): %s; retrying",
                    attempt + 1,
                    max_json_attempts,
                    exc,
                )
                continue
    assert last_err is not None
    raise last_err


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value or not _ISO_DATE_RE.match(value.strip()):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError:
        return None


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x).strip() for x in parsed if str(x).strip()]


def build_entry_lookup(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, source_type, entry_date, title FROM entries"
    ).fetchall()
    return {
        int(r["id"]): {
            "entry_id": int(r["id"]),
            "source_type": str(r["source_type"]),
            "entry_date": str(r["entry_date"]) if r["entry_date"] else None,
            "title": str(r["title"]) if r["title"] else None,
        }
        for r in rows
    }


def _ground_quote_citations(
    raw_quotes: Any,
    lookup: Mapping[int, Mapping[str, Any]],
    *,
    max_items: int = 4,
) -> list[dict[str, Any]]:
    if not isinstance(raw_quotes, Sequence) or isinstance(raw_quotes, (str, bytes)):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for q in raw_quotes:
        if not isinstance(q, Mapping):
            continue
        raw_eid = q.get("entry_id")
        try:
            eid = int(raw_eid)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        meta = lookup.get(eid)
        if meta is None:
            continue
        quote_text = " ".join(str(q.get("quote") or "").split())
        if not quote_text:
            continue
        key = (eid, quote_text[:80])
        if key in seen:
            continue
        seen.add(key)
        src_raw = str(meta["source_type"])
        src: SourceModality = (
            src_raw  # type: ignore[assignment]
            if src_raw in SOURCE_ORDER
            else "journal"
        )
        out.append(
            {
                "quote": _truncate_text(quote_text, 420),
                "entry_id": eid,
                "highlight_id": int(q["highlight_id"])
                if isinstance(q.get("highlight_id"), int)
                else None,
                "source_type": src,
                "entry_date": meta["entry_date"],
                "title": meta["title"],
                "context_note": _truncate_text(q.get("context_note"), 200)
                if q.get("context_note")
                else None,
            }
        )
        if len(out) >= max_items:
            break
    return out


def _ground_evidence_bundle(
    raw_ev: Any,
    lookup: Mapping[int, Mapping[str, Any]],
    *,
    fallback_id: str,
    fallback_label: str,
) -> dict[str, Any]:
    ev = dict(raw_ev) if isinstance(raw_ev, Mapping) else {}
    conf_raw = str(ev.get("confidence") or "moderate").strip().lower()
    conf: ConfidenceLevel = (
        conf_raw  # type: ignore[assignment]
        if conf_raw in ("high", "moderate", "emerging", "low")
        else "moderate"
    )
    supporting = _ground_quote_citations(ev.get("supporting_quotes"), lookup, max_items=4)
    counter = _ground_quote_citations(ev.get("counter_evidence_quotes"), lookup, max_items=2)
    return {
        "evidence_id": str(ev.get("evidence_id") or fallback_id),
        "label": str(ev.get("label") or fallback_label),
        "summary": str(ev.get("summary") or "Grounded from vault.db highlights."),
        "confidence": conf,
        "sample_count": int(ev["sample_count"])
        if isinstance(ev.get("sample_count"), int)
        else len(supporting) + len(counter),
        "supporting_quotes": supporting,
        "counter_evidence_quotes": counter,
    }


def _ground_mirror_receipts(
    raw_receipts: Any,
    lookup: Mapping[int, Mapping[str, Any]],
    *,
    require_dated: bool = True,
    max_items: int = 5,
) -> list[dict[str, Any]]:
    if not isinstance(raw_receipts, Sequence) or isinstance(raw_receipts, (str, bytes)):
        return []
    out: list[dict[str, Any]] = []
    seen_entries: set[int] = set()
    for r in raw_receipts:
        if not isinstance(r, Mapping):
            continue
        try:
            eid = int(r.get("entry_id"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if eid in seen_entries:
            continue
        meta = lookup.get(eid)
        if meta is None:
            continue
        entry_date = meta["entry_date"]
        if require_dated and not entry_date:
            continue
        quote_text = " ".join(str(r.get("quote") or "").split())
        if not quote_text:
            continue
        seen_entries.add(eid)
        out.append(
            {
                "entry_id": eid,
                "date": entry_date,
                "source_type": meta["source_type"],
                "quote": _truncate_text(quote_text, 360),
            }
        )
        if len(out) >= max_items:
            break
    return out


def get_entity_valence_stats(
    conn: sqlite3.Connection,
    *,
    min_mentions: int = 4,
    order: str = "asc",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Aggregate entity sentiment and 48h trailing valence shift (read-only).

    ``order='asc'`` surfaces lower-valence (draining) entities;
    ``order='desc'`` surfaces higher-valence (lifting) entities.
    """
    rows = conn.execute(
        """
        SELECT
            h.entry_id,
            h.valence,
            h.energy,
            h.entities_json,
            e.entry_date,
            e.pronoun_i_ratio
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        WHERE h.muted = 0
          AND h.valence IS NOT NULL
          AND h.entities_json IS NOT NULL
          AND h.entities_json != '[]'
        """
    ).fetchall()

    # Precompute daily mean valence for 48h trailing shift lookup.
    dated_entries: list[tuple[datetime, int, float]] = []
    entry_val_rows = conn.execute(
        """
        SELECT e.id AS entry_id, e.entry_date, AVG(h.valence) AS avg_val
        FROM entries e
        JOIN highlights h ON h.entry_id = e.id
        WHERE h.muted = 0 AND h.valence IS NOT NULL AND e.entry_date IS NOT NULL
        GROUP BY e.id, e.entry_date
        ORDER BY e.entry_date ASC, e.id ASC
        """
    ).fetchall()
    for er in entry_val_rows:
        dt = _parse_iso_dt(er["entry_date"])
        if dt is not None:
            dated_entries.append((dt, int(er["entry_id"]), float(er["avg_val"])))

    # Index trailing 48h average valence delta per entry_id.
    trailing_map: dict[int, float] = {}
    n_dated = len(dated_entries)
    for i in range(n_dated):
        dt_i, eid_i, val_i = dated_entries[i]
        later_vals: list[float] = []
        for j in range(i + 1, n_dated):
            dt_j, _, val_j = dated_entries[j]
            diff_days = (dt_j - dt_i).days
            if diff_days > 2:
                break
            if diff_days >= 0:
                later_vals.append(val_j)
        if later_vals:
            trailing_map[eid_i] = (sum(later_vals) / len(later_vals)) - val_i

    # Case-insensitive grouping while preserving the most common display label.
    label_counts: dict[str, Counter[str]] = defaultdict(Counter)
    val_lists: dict[str, list[float]] = defaultdict(list)
    energy_lists: dict[str, list[float]] = defaultdict(list)
    i_lists: dict[str, list[float]] = defaultdict(list)
    delta_lists: dict[str, list[float]] = defaultdict(list)
    entry_sets: dict[str, set[int]] = defaultdict(set)

    for r in rows:
        eid = int(r["entry_id"])
        val = float(r["valence"])
        eng = float(r["energy"]) if r["energy"] is not None else None
        i_rat = float(r["pronoun_i_ratio"]) if r["pronoun_i_ratio"] is not None else None
        for ent in _safe_json_list(r["entities_json"]):
            if len(ent) < 2:
                continue
            key = ent.lower()
            label_counts[key][ent] += 1
            val_lists[key].append(val)
            entry_sets[key].add(eid)
            if eng is not None:
                energy_lists[key].append(eng)
            if i_rat is not None:
                i_lists[key].append(i_rat)
            if eid in trailing_map:
                delta_lists[key].append(trailing_map[eid])

    stats: list[dict[str, Any]] = []
    for key, vals in val_lists.items():
        mentions = len(vals)
        if mentions < min_mentions:
            continue
        display_name = label_counts[key].most_common(1)[0][0]
        stats.append(
            {
                "entity": display_name,
                "mention_count": mentions,
                "distinct_entries": len(entry_sets[key]),
                "mean_valence": round(sum(vals) / mentions, 3),
                "mean_energy": round(sum(energy_lists[key]) / len(energy_lists[key]), 2)
                if energy_lists[key]
                else None,
                "mean_i_ratio": round(sum(i_lists[key]) / len(i_lists[key]), 4)
                if i_lists[key]
                else None,
                "trailing_48h_valence_delta": round(
                    sum(delta_lists[key]) / len(delta_lists[key]), 3
                )
                if delta_lists[key]
                else None,
            }
        )

    reverse = order.lower() == "desc"
    stats.sort(
        key=lambda item: (
            item["mean_valence"],
            -item["mention_count"] if not reverse else item["mention_count"],
        ),
        reverse=reverse,
    )
    return stats[:limit]


def _extract_temporal_eras(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            e.id,
            e.entry_date,
            e.word_count,
            e.pronoun_i_ratio,
            AVG(h.valence) AS mean_val,
            AVG(h.energy) AS mean_eng,
            GROUP_CONCAT(h.tags_json, '|||') AS all_tags
        FROM entries e
        LEFT JOIN highlights h ON h.entry_id = e.id AND h.muted = 0
        WHERE e.entry_date IS NOT NULL
        GROUP BY e.id
        ORDER BY e.entry_date ASC, e.id ASC
        """
    ).fetchall()
    if len(rows) < 6:
        return []

    n = len(rows)
    cuts = [0, n // 3, (2 * n) // 3, n]
    labels = ("Earliest Era", "Middle Era", "Latest Era")
    eras: list[dict[str, Any]] = []
    for idx, label in enumerate(labels):
        chunk = rows[cuts[idx] : cuts[idx + 1]]
        if not chunk:
            continue
        start_d = str(chunk[0]["entry_date"])
        end_d = str(chunk[-1]["entry_date"])
        dt_start = _parse_iso_dt(start_d)
        dt_end = _parse_iso_dt(end_d)
        span_months = (
            max(1.0, ((dt_end - dt_start).days + 1) / 30.44)
            if dt_start and dt_end
            else 1.0
        )
        words = [int(r["word_count"]) for r in chunk if r["word_count"] is not None]
        vals = [float(r["mean_val"]) for r in chunk if r["mean_val"] is not None]
        engs = [float(r["mean_eng"]) for r in chunk if r["mean_eng"] is not None]
        iratios = [float(r["pronoun_i_ratio"]) for r in chunk if r["pronoun_i_ratio"] is not None]
        tag_counts: Counter[str] = Counter()
        for r in chunk:
            if not r["all_tags"]:
                continue
            for blob in str(r["all_tags"]).split("|||"):
                for t in _safe_json_list(blob):
                    tag_counts[t.lower()] += 1
        eras.append(
            {
                "era": label,
                "date_range": f"{start_d} to {end_d}",
                "entry_count": len(chunk),
                "entries_per_month": round(len(chunk) / span_months, 2),
                "words_per_entry": round(sum(words) / len(words), 1) if words else 0.0,
                "mean_valence": round(sum(vals) / len(vals), 3) if vals else None,
                "mean_energy": round(sum(engs) / len(engs), 2) if engs else None,
                "mean_i_ratio": round(sum(iratios) / len(iratios), 4) if iratios else None,
                "top_tags": [t for t, _ in tag_counts.most_common(6)],
            }
        )
    return eras


def _extract_highlight_samples(
    conn: sqlite3.Connection,
    *,
    where_sql: str = "h.muted = 0",
    params: Sequence[Any] = (),
    limit: int = 30,
    order_sql: str = "h.score DESC, e.entry_date DESC",
) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT
            h.id AS highlight_id,
            h.entry_id,
            e.source_type,
            e.entry_date,
            e.title,
            h.category,
            h.score,
            h.valence,
            h.energy,
            h.sarcasm_flag,
            h.locus_of_control,
            h.tags_json,
            h.entities_json,
            h.quote
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT ?
        """,
        (*params, limit),
    ).fetchall()
    return [
        {
            "entry_id": int(r["entry_id"]),
            "highlight_id": int(r["highlight_id"]),
            "source_type": str(r["source_type"]),
            "entry_date": r["entry_date"],
            "title": r["title"],
            "category": str(r["category"]),
            "score": int(r["score"]),
            "valence": r["valence"],
            "energy": r["energy"],
            "sarcasm_flag": int(r["sarcasm_flag"] or 0),
            "locus_of_control": r["locus_of_control"],
            "tags": _safe_json_list(r["tags_json"])[:4],
            "quote": _truncate_text(r["quote"], 260),
        }
        for r in rows
    ]


def _extract_stratified_samples(
    conn: sqlite3.Connection, *, per_source: dict[str, int]
) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for src, cap in per_source.items():
        if src == "journal":
            # Pull stratified mix of high-signal positive, negative, and middle-year rows.
            hi = _extract_highlight_samples(
                conn,
                where_sql="h.muted = 0 AND e.source_type = 'journal' AND h.score >= 4 AND h.valence >= 0.3",
                limit=max(4, cap // 3),
                order_sql="e.entry_date ASC",
            )
            lo = _extract_highlight_samples(
                conn,
                where_sql="h.muted = 0 AND e.source_type = 'journal' AND h.score >= 4 AND h.valence <= -0.2 AND h.sarcasm_flag = 0",
                limit=max(4, cap // 3),
                order_sql="e.entry_date DESC",
            )
            mid = _extract_highlight_samples(
                conn,
                where_sql="h.muted = 0 AND e.source_type = 'journal' AND h.score = 5",
                limit=max(4, cap - len(hi) - len(lo)),
                order_sql="h.id % 7, e.entry_date DESC",
            )
            seen: set[int] = set()
            for item in [*hi, *lo, *mid]:
                if item["highlight_id"] not in seen:
                    seen.add(item["highlight_id"])
                    samples.append(item)
        else:
            samples.extend(
                _extract_highlight_samples(
                    conn,
                    where_sql="h.muted = 0 AND e.source_type = ?",
                    params=(src,),
                    limit=cap,
                )
            )
    return samples


def _extract_blind_spots_evidence(conn: sqlite3.Connection) -> dict[str, Any]:
    draining = get_entity_valence_stats(conn, min_mentions=4, order="asc", limit=8)
    open_loops = _extract_highlight_samples(
        conn,
        where_sql="h.muted = 0 AND h.is_open_loop = 1 AND e.entry_date IS NOT NULL",
        limit=18,
        order_sql="h.score DESC, e.entry_date ASC",
    )
    hedging = _extract_highlight_samples(
        conn,
        where_sql=(
            "h.muted = 0 AND e.entry_date IS NOT NULL AND ("
            "LOWER(h.quote) LIKE '%once i %' OR LOWER(h.quote) LIKE '%next week%' OR "
            "LOWER(h.quote) LIKE '%just this time%' OR LOWER(h.quote) LIKE '%i know i should%' OR "
            "LOWER(h.quote) LIKE '%i need to stop%' OR LOWER(h.quote) LIKE '%keep telling myself%')"
        ),
        limit=18,
        order_sql="e.entry_date ASC",
    )
    sarcasm = _extract_highlight_samples(
        conn,
        where_sql="h.muted = 0 AND h.sarcasm_flag = 1 AND e.entry_date IS NOT NULL",
        limit=14,
        order_sql="h.score DESC, e.entry_date DESC",
    )
    low_valence = _extract_highlight_samples(
        conn,
        where_sql=(
            "h.muted = 0 AND e.source_type IN ('journal', 'therapy') "
            "AND e.entry_date IS NOT NULL AND h.valence IS NOT NULL AND h.valence <= -0.4 "
            "AND h.sarcasm_flag = 0"
        ),
        limit=18,
        order_sql="h.valence ASC, e.entry_date DESC",
    )
    book_themes_rows = conn.execute(
        """
        SELECT tags_json FROM highlights h JOIN entries e ON e.id = h.entry_id
        WHERE h.muted = 0 AND e.source_type = 'book'
        """
    ).fetchall()
    book_tags: Counter[str] = Counter()
    for r in book_themes_rows:
        for t in _safe_json_list(r["tags_json"]):
            book_tags[t.lower()] += 1

    return {
        "draining_entities": draining,
        "disclaimer": _ENTITY_CAUSATION_DISCLAIMER,
        "open_loops_and_deferrals": open_loops,
        "hedging_and_avoided_conclusions": hedging,
        "sarcasm_deflection_examples": sarcasm,
        "lowest_valence_entries": low_valence,
        "top_book_themes": [{"theme": k, "count": v} for k, v in book_tags.most_common(12)],
    }


def _extract_unnoticed_strengths_evidence(conn: sqlite3.Connection) -> dict[str, Any]:
    lifting = get_entity_valence_stats(conn, min_mentions=4, order="desc", limit=8)
    quiet_comp = _extract_highlight_samples(
        conn,
        where_sql=(
            "h.muted = 0 AND e.entry_date IS NOT NULL AND ("
            "LOWER(h.quote) LIKE '%figured out%' OR LOWER(h.quote) LIKE '%handled%' OR "
            "LOWER(h.quote) LIKE '%proud%' OR LOWER(h.quote) LIKE '%worth it%' OR "
            "LOWER(h.quote) LIKE '%glad i%' OR LOWER(h.quote) LIKE '%boundary%' OR "
            "LOWER(h.quote) LIKE '%committed%' OR LOWER(h.quote) LIKE '%followed through%')"
        ),
        limit=22,
        order_sql="e.entry_date ASC",
    )
    eras = _extract_temporal_eras(conn)

    # Measure rebound latency after bottom-15% valence entries.
    entry_vals = conn.execute(
        """
        SELECT e.id AS entry_id, e.entry_date, AVG(h.valence) AS avg_val
        FROM entries e JOIN highlights h ON h.entry_id = e.id
        WHERE h.muted = 0 AND h.valence IS NOT NULL AND e.entry_date IS NOT NULL
          AND e.source_type IN ('journal', 'therapy')
        GROUP BY e.id, e.entry_date
        ORDER BY e.entry_date ASC, e.id ASC
        """
    ).fetchall()
    rebound_examples: list[dict[str, Any]] = []
    if len(entry_vals) >= 15:
        vals_sorted = sorted(float(r["avg_val"]) for r in entry_vals)
        baseline = vals_sorted[len(vals_sorted) // 2]
        p15 = vals_sorted[max(0, int(len(vals_sorted) * 0.15) - 1)]
        rebound_days: list[int] = []
        for idx, er in enumerate(entry_vals):
            v = float(er["avg_val"])
            if v > p15:
                continue
            dt0 = _parse_iso_dt(er["entry_date"])
            if dt0 is None:
                continue
            for nxt in entry_vals[idx + 1 : idx + 8]:
                if float(nxt["avg_val"]) >= baseline:
                    dt1 = _parse_iso_dt(nxt["entry_date"])
                    if dt1 is not None:
                        rebound_days.append((dt1 - dt0).days)
                    break
        rebound_summary = {
            "baseline_median_valence": round(baseline, 3),
            "p15_dip_threshold": round(p15, 3),
            "measured_dips_count": len(rebound_days),
            "median_rebound_days": sorted(rebound_days)[len(rebound_days) // 2]
            if rebound_days
            else None,
        }
    else:
        rebound_summary = {"measured_dips_count": 0, "median_rebound_days": None}

    early_wins = _extract_highlight_samples(
        conn,
        where_sql="h.muted = 0 AND e.source_type IN ('journal', 'therapy') AND e.entry_date IS NOT NULL AND h.valence >= 0.5 AND h.score >= 4",
        limit=12,
        order_sql="e.entry_date ASC",
    )
    recent_wins = _extract_highlight_samples(
        conn,
        where_sql="h.muted = 0 AND e.source_type IN ('journal', 'therapy') AND e.entry_date IS NOT NULL AND h.valence >= 0.5 AND h.score >= 4",
        limit=12,
        order_sql="e.entry_date DESC",
    )

    return {
        "lifting_entities": lifting,
        "disclaimer": _ENTITY_CAUSATION_DISCLAIMER,
        "quiet_competence_and_values": quiet_comp,
        "era_trajectory": eras,
        "rebound_latency": rebound_summary,
        "early_positive_examples": early_wins,
        "recent_positive_examples": recent_wins,
        "rebound_examples": rebound_examples,
    }


def _extract_recurring_loops_evidence(
    conn: sqlite3.Connection, *, min_similarity: float = 0.85
) -> tuple[str | None, list[dict[str, Any]]]:
    row = conn.execute(
        "SELECT model_name FROM embeddings GROUP BY model_name ORDER BY COUNT(*) DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None, []
    model_name = str(row["model_name"])
    loops = detect_recurring_loops(
        conn,
        target_type="highlight",
        model_name=model_name,
        min_similarity=min_similarity,
        min_gap_days=180,
        max_gap_days=730,
        limit=20,
    )
    return model_name, loops


def _write_checkpoint(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_or_run_lens(
    checkpoint_path: Path,
    *,
    force: bool,
    runner: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    if checkpoint_path.exists() and not force:
        logger.info("Reusing checkpoint %s", checkpoint_path.name)
        return json.loads(checkpoint_path.read_text(encoding="utf-8"))
    logger.info("Running lens -> %s", checkpoint_path.name)
    data = runner()
    _write_checkpoint(checkpoint_path, data)
    return data


def _build_archive_header(conn: sqlite3.Connection) -> dict[str, Any]:
    breakdown: dict[str, int] = {src: 0 for src in SOURCE_ORDER}
    for r in conn.execute(
        "SELECT source_type, COUNT(*) AS cnt FROM entries GROUP BY source_type"
    ).fetchall():
        st = str(r["source_type"])
        if st in breakdown:
            breakdown[st] = int(r["cnt"])
    bounds = conn.execute(
        """
        SELECT MIN(entry_date) AS min_d, MAX(entry_date) AS max_d,
               COUNT(*) AS n_entries, COALESCE(SUM(word_count), 0) AS n_words
        FROM entries
        """
    ).fetchone()
    total_entries = int(bounds["n_entries"] or 0) if bounds else 0
    total_words = int(bounds["n_words"] or 0) if bounds else 0
    min_d = str(bounds["min_d"] or "") if bounds else ""
    max_d = str(bounds["max_d"] or "") if bounds else ""
    non_empty_sources = sum(1 for v in breakdown.values() if v > 0)
    conf: ConfidenceLevel = (
        "high"
        if total_entries >= 400 and non_empty_sources >= 3
        else ("moderate" if total_entries >= 100 else "emerging")
    )
    return {
        "title": "Longitudinal Psychological Dossier",
        "subtitle": "Eight-lens empirical synthesis across journals, therapy notes, reflections, and books",
        "generated_at": datetime.now().date().isoformat(),
        "date_span_start": min_d,
        "date_span_end": max_d,
        "total_entries": total_entries,
        "total_words": total_words,
        "source_breakdown": breakdown,
        "overall_confidence": conf,
        "confidence_rationale": (
            f"Grounded in {total_entries:,} entries ({total_words:,} words) across "
            f"{non_empty_sources} modalities ({min_d} to {max_d})."
        ),
    }


def run_full_profile_pipeline(
    *,
    db_path: Path,
    profile_dir: Path,
    provider: str | None = None,
    model_id: str | None = None,
    aws_region: str | None = None,
    client: Any | None = None,
    llm_callable: Callable[[str, str], LLMCallResult] | None = None,
    force: bool = False,
    render_html: bool = True,
) -> DossierDocument:
    """Run all 8 analytical lenses read-only over vault.db and build dossier.json/html."""
    settings = get_settings()
    resolved_provider = provider or settings.llm_provider
    resolved_region = aws_region or settings.aws_region
    if resolved_provider == "bedrock":
        resolved_model = model_id or settings.bedrock_model_id
    elif resolved_provider == "ollama":
        resolved_model = model_id or settings.ollama_chat_model
    else:
        resolved_model = model_id or settings.openai_compat_model

    if not db_path.exists():
        raise FileNotFoundError(f"vault.db not found at {db_path}")

    profile_dir.mkdir(parents=True, exist_ok=True)
    br_client = client
    if resolved_provider == "bedrock" and br_client is None and llm_callable is None:
        import boto3
        from botocore.config import Config

        br_client = boto3.client(
            "bedrock-runtime",
            region_name=resolved_region,
            config=Config(read_timeout=240, connect_timeout=30),
        )

    def call_llm(system_prompt: str, user_prompt: str) -> dict[str, Any]:
        return _call_lens_llm(
            user_prompt,
            system_prompt=system_prompt,
            provider=resolved_provider,
            model_id=resolved_model,
            aws_region=resolved_region,
            openai_compat_base_url=(
                f"{settings.ollama_base_url.rstrip('/')}/v1"
                if resolved_provider == "ollama"
                else settings.openai_compat_base_url
            ),
            openai_compat_api_key=(
                "EMPTY"
                if resolved_provider == "ollama"
                else settings.openai_compat_api_key
            ),
            client=br_client,
            llm_callable=llm_callable,
        )

    conn = get_connection(db_path, read_only=True)
    try:
        lookup = build_entry_lookup(conn)
        header = _build_archive_header(conn)
        db_telemetry = _compute_db_telemetry_and_drivers(db_path, top_n=8)
        stratified = _extract_stratified_samples(
            conn, per_source={"journal": 36, "therapy": 16, "reflection": 12, "book": 16}
        )
        eras_raw = _extract_temporal_eras(conn)
        emb_model, loops_raw = _extract_recurring_loops_evidence(conn, min_similarity=0.85)
        draining_ents = get_entity_valence_stats(conn, min_mentions=4, order="asc", limit=10)
        lifting_ents = get_entity_valence_stats(conn, min_mentions=4, order="desc", limit=10)
        blind_ev = _extract_blind_spots_evidence(conn)
        strength_ev = _extract_unnoticed_strengths_evidence(conn)
    finally:
        conn.close()

    lens_statuses: dict[str, str] = {}

    # Lens 1: Core Spectrums
    def _run_spectrums() -> dict[str, Any]:
        sys_p = (
            "You are an objective longitudinal psychometrician. Place the writer on 4 bipolar "
            "spectrums (0..100 scale, 50=midpoint) using ONLY the supplied samples and telemetry.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "status": "ok | insufficient_signal",\n'
            '  "core_spectrums": [\n'
            "    {\n"
            '      "id": "introversion-extraversion | autonomy-connection | analytical-emotional | past-future",\n'
            '      "left_pole": "...", "right_pole": "...",\n'
            '      "mean_score": 0..100, "min_score": 0..100, "max_score": 0..100, "recent_score": 0..100,\n'
            '      "stability_label": "stable_trait | moderate_range | state_dependent",\n'
            '      "interpretation": "1 grounded sentence",\n'
            '      "evidence": {\n'
            '        "evidence_id": "spec-...", "label": "...", "summary": "...",\n'
            '        "confidence": "high | moderate | emerging | low",\n'
            '        "supporting_quotes": [{"entry_id": 1, "quote": "exact quote from input", "context_note": "..."}],\n'
            '        "counter_evidence_quotes": [{"entry_id": 2, "quote": "exact quote from input", "context_note": "..."}]\n'
            "      }\n"
            "    }\n"
            "  ]\n"
            "}"
        )
        user_p = json.dumps(
            {
                "header": header,
                "telemetry": db_telemetry,
                "required_spectrums": [
                    "Introversion & Solitude <-> Extraversion & Social Immersion",
                    "Autonomy & Self-Reliance <-> Connection & Vulnerability",
                    "Analytical Shielding <-> Emotional Openness",
                    "Past Processing <-> Future Planning",
                ],
                "samples": stratified,
            },
            ensure_ascii=False,
        )
        raw = call_llm(sys_p, user_p)
        status = "insufficient_signal" if raw.get("status") == "insufficient_signal" else "ok"
        items: list[dict[str, Any]] = []
        if status == "ok":
            for it in raw.get("core_spectrums") or []:
                if not isinstance(it, Mapping):
                    continue
                sid = str(it.get("id") or f"spec-{len(items)+1}")
                mean_s = max(0.0, min(100.0, float(it.get("mean_score", 50.0))))
                min_s = max(0.0, min(100.0, float(it.get("min_score", mean_s))))
                max_s = max(0.0, min(100.0, float(it.get("max_score", mean_s))))
                if min_s > max_s:
                    min_s, max_s = max_s, min_s
                rec_raw = it.get("recent_score")
                rec_s = max(0.0, min(100.0, float(rec_raw))) if isinstance(rec_raw, (int, float)) else None
                stab = str(it.get("stability_label") or "moderate_range")
                if stab not in ("stable_trait", "moderate_range", "state_dependent"):
                    stab = "moderate_range"
                items.append(
                    {
                        "id": sid,
                        "left_pole": str(it.get("left_pole") or "Left Pole"),
                        "right_pole": str(it.get("right_pole") or "Right Pole"),
                        "mean_score": round(mean_s, 1),
                        "min_score": round(min_s, 1),
                        "max_score": round(max_s, 1),
                        "recent_score": round(rec_s, 1) if rec_s is not None else None,
                        "stability_label": stab,
                        "interpretation": str(it.get("interpretation") or ""),
                        "evidence": _ground_evidence_bundle(
                            it.get("evidence"), lookup, fallback_id=f"ev-{sid}", fallback_label=sid
                        ),
                    }
                )
        if not items:
            status = "insufficient_signal"
        return {"status": status, "core_spectrums": items}

    spec_report = _load_or_run_lens(
        profile_dir / "core_spectrums_report.json", force=force, runner=_run_spectrums
    )
    lens_statuses["core_spectrums"] = str(spec_report.get("status", "ok"))

    # Lens 2: Big Five (OCEAN) facets
    def _run_ocean() -> dict[str, Any]:
        sys_p = (
            "Estimate Big Five (O, C, E, A, N) scores (0..100) and 2 concise facets per trait with "
            "confidence badges and 1-2 short verbatim receipts strictly from the supplied samples. "
            "Keep summaries concise (1 sentence each) and ensure strictly valid JSON.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "status": "ok | insufficient_signal",\n'
            '  "ocean_profile": [\n'
            "    {\n"
            '      "code": "O | C | E | A | N", "name": "...",\n'
            '      "score": 0..100, "min_score": 0..100, "max_score": 0..100,\n'
            '      "confidence": "high | moderate | emerging | low", "summary": "...",\n'
            '      "facets": [{"id": "...", "name": "...", "score": 0..100, "confidence": "...", "evidence": {"evidence_id": "...", "label": "...", "summary": "...", "confidence": "...", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": []}}],\n'
            '      "evidence": {"evidence_id": "ocean-O", "label": "...", "summary": "...", "confidence": "...", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": [{"entry_id": 2, "quote": "..."}]}\n'
            "    }\n"
            "  ]\n"
            "}"
        )
        raw = call_llm(
            sys_p,
            json.dumps({"header": header, "telemetry": db_telemetry, "samples": stratified}, ensure_ascii=False),
        )
        status = "insufficient_signal" if raw.get("status") == "insufficient_signal" else "ok"
        traits: list[dict[str, Any]] = []
        if status == "ok":
            for t in raw.get("ocean_profile") or []:
                if not isinstance(t, Mapping):
                    continue
                code = str(t.get("code") or "").upper()
                if code not in ("O", "C", "E", "A", "N"):
                    continue
                score = max(0.0, min(100.0, float(t.get("score", 50.0))))
                min_s = t.get("min_score")
                max_s = t.get("max_score")
                conf = str(t.get("confidence") or "moderate").lower()
                if conf not in ("high", "moderate", "emerging", "low"):
                    conf = "moderate"
                facets: list[dict[str, Any]] = []
                for idx, f in enumerate((t.get("facets") or [])[:4]):
                    if not isinstance(f, Mapping):
                        continue
                    fid = str(f.get("id") or f"ocean-{code.lower()}-f{idx+1}")
                    fconf = str(f.get("confidence") or conf).lower()
                    if fconf not in ("high", "moderate", "emerging", "low"):
                        fconf = "moderate"
                    facets.append(
                        {
                            "id": fid,
                            "name": str(f.get("name") or fid),
                            "score": round(max(0.0, min(100.0, float(f.get("score", score)))), 1),
                            "confidence": fconf,
                            "evidence": _ground_evidence_bundle(
                                f.get("evidence"), lookup, fallback_id=f"ev-{fid}", fallback_label=str(f.get("name") or fid)
                            ),
                        }
                    )
                traits.append(
                    {
                        "code": code,
                        "name": str(t.get("name") or code),
                        "score": round(score, 1),
                        "min_score": round(max(0.0, min(100.0, float(min_s))), 1) if isinstance(min_s, (int, float)) else None,
                        "max_score": round(max(0.0, min(100.0, float(max_s))), 1) if isinstance(max_s, (int, float)) else None,
                        "confidence": conf,
                        "summary": str(t.get("summary") or ""),
                        "facets": facets,
                        "evidence": _ground_evidence_bundle(
                            t.get("evidence"), lookup, fallback_id=f"ev-ocean-{code.lower()}", fallback_label=str(t.get("name") or code)
                        ),
                    }
                )
        if not traits:
            status = "insufficient_signal"
        return {"status": status, "ocean_profile": traits}

    ocean_report = _load_or_run_lens(
        profile_dir / "ocean_report.json", force=force, runner=_run_ocean
    )
    lens_statuses["ocean_profile"] = str(ocean_report.get("status", "ok"))

    # Lens 3: Cross-Source Deltas (Journal vs Therapy vs Reflection vs Book)
    def _run_deltas() -> dict[str, Any]:
        sys_p = (
            "Compare lived daily writing (journal, therapy) against curated/aspirational writing "
            "(reflection, book) across 4-5 meaningful psychological dimensions (0..100). "
            "Highlight real divergences and cite verbatim quotes from multiple modalities.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "status": "ok | insufficient_signal",\n'
            '  "cross_source_deltas": [\n'
            "    {\n"
            '      "id": "delta-...", "dimension": "...",\n'
            '      "scores_by_source": {"journal": 0..100, "therapy": 0..100, "reflection": 0..100, "book": 0..100},\n'
            '      "tension_summary": "...",\n'
            '      "evidence": {"evidence_id": "ev-delta-...", "label": "...", "summary": "...", "confidence": "...", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": [{"entry_id": 2, "quote": "..."}]}\n'
            "    }\n"
            "  ]\n"
            "}"
        )
        raw = call_llm(
            sys_p,
            json.dumps({"header": header, "samples": stratified}, ensure_ascii=False),
        )
        status = "insufficient_signal" if raw.get("status") == "insufficient_signal" else "ok"
        deltas: list[dict[str, Any]] = []
        if status == "ok":
            for idx, d in enumerate(raw.get("cross_source_deltas") or []):
                if not isinstance(d, Mapping):
                    continue
                did = str(d.get("id") or f"delta-{idx+1}")
                sbs_raw = d.get("scores_by_source") or {}
                sbs = {
                    k: round(max(0.0, min(100.0, float(v))), 1)
                    for k, v in sbs_raw.items()
                    if k in SOURCE_ORDER and isinstance(v, (int, float))
                }
                if len(sbs) < 2:
                    continue
                deltas.append(
                    {
                        "id": did,
                        "dimension": str(d.get("dimension") or did),
                        "scores_by_source": sbs,
                        "tension_summary": str(d.get("tension_summary") or ""),
                        "evidence": _ground_evidence_bundle(
                            d.get("evidence"), lookup, fallback_id=f"ev-{did}", fallback_label=str(d.get("dimension") or did)
                        ),
                    }
                )
        if not deltas:
            status = "insufficient_signal"
        return {"status": status, "cross_source_deltas": deltas}

    deltas_report = _load_or_run_lens(
        profile_dir / "cross_source_deltas_report.json", force=force, runner=_run_deltas
    )
    lens_statuses["cross_source_deltas"] = str(deltas_report.get("status", "ok"))

    # Lens 4: Temporal / Life-Era Evolution (normalized for frequency/gaps)
    def _run_temporal() -> dict[str, Any]:
        if len(eras_raw) < 2:
            return {"status": "insufficient_signal", "temporal_evolution": []}
        sys_p = (
            "Summarize how this writer evolved across the 3 chronologically balanced eras "
            "using the normalized metrics (entries_per_month, words_per_entry, valence, energy, "
            "I-ratio, top_tags). Do NOT confuse higher writing frequency with emotional change.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "status": "ok | insufficient_signal",\n'
            '  "era_notes": [{"era": "Earliest Era | Middle Era | Latest Era", "key_shift": "1-2 crisp sentences"}]\n'
            "}"
        )
        raw = call_llm(sys_p, json.dumps({"eras": eras_raw}, ensure_ascii=False))
        status = "insufficient_signal" if raw.get("status") == "insufficient_signal" else "ok"
        notes_map = {
            str(item.get("era")): str(item.get("key_shift") or "")
            for item in (raw.get("era_notes") or [])
            if isinstance(item, Mapping)
        }
        enriched_eras = [
            {**era, "key_shift": notes_map.get(era["era"], ""), "status": status}
            for era in eras_raw
        ]
        return {"status": status, "temporal_evolution": enriched_eras}

    temporal_report = _load_or_run_lens(
        profile_dir / "temporal_evolution_report.json", force=force, runner=_run_temporal
    )
    lens_statuses["temporal_evolution"] = str(temporal_report.get("status", "ok"))

    # Lens 5: Recurring Loops & High-Signal Themes (using existing embeddings)
    def _run_loops() -> dict[str, Any]:
        if not loops_raw:
            return {
                "status": "insufficient_signal",
                "embedding_model": emb_model,
                "recurring_loops": [],
            }
        compact_loops = [
            {
                "idx": idx,
                "similarity": lp["similarity"],
                "gap_days": lp["gap_days"],
                "a_date": lp["a"]["entry_date"],
                "b_date": lp["b"]["entry_date"],
                "a_entry_id": lp["a"]["entry_id"],
                "b_entry_id": lp["b"]["entry_id"],
                "a_quote": _truncate_text(lp["a"]["text"], 180),
                "b_quote": _truncate_text(lp["b"]["text"], 180),
            }
            for idx, lp in enumerate(loops_raw[:12])
        ]
        sys_p = (
            "Label each detected long-gap recurring semantic loop (cosine >= 0.85, >= 180d gap) "
            "and write a concise 1-sentence pattern_note describing whether it is a stable core "
            "value, repeating reminder, or unresolved loop.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "status": "ok | insufficient_signal",\n'
            '  "loops": [{"idx": 0, "loop_label": "...", "pattern_note": "..."}]\n'
            "}"
        )
        raw = call_llm(sys_p, json.dumps({"loops": compact_loops}, ensure_ascii=False))
        status = "insufficient_signal" if raw.get("status") == "insufficient_signal" else "ok"
        label_map = {
            int(it["idx"]): (str(it.get("loop_label") or "Recurring theme"), str(it.get("pattern_note") or ""))
            for it in (raw.get("loops") or [])
            if isinstance(it, Mapping) and isinstance(it.get("idx"), int)
        }
        out_loops = []
        for lp in compact_loops:
            lbl, note = label_map.get(lp["idx"], ("Recurring theme", "Repeated across time."))
            out_loops.append(
                {
                    "loop_label": lbl,
                    "similarity": lp["similarity"],
                    "gap_days": lp["gap_days"],
                    "pattern_note": note,
                    "a_date": lp["a_date"],
                    "b_date": lp["b_date"],
                    "a_entry_id": lp["a_entry_id"],
                    "b_entry_id": lp["b_entry_id"],
                    "a_quote": lp["a_quote"],
                    "b_quote": lp["b_quote"],
                }
            )
        return {
            "status": status,
            "embedding_model": emb_model,
            "recurring_loops": out_loops,
        }

    loops_report = _load_or_run_lens(
        profile_dir / "recurring_loops_report.json", force=force, runner=_run_loops
    )
    lens_statuses["recurring_loops"] = str(loops_report.get("status", "ok"))

    # Lens 6: Entity / Relationship Valence (deterministic SQL + causation disclaimer)
    def _run_entities() -> dict[str, Any]:
        status = "ok" if (draining_ents or lifting_ents) else "insufficient_signal"
        return {
            "status": status,
            "entity_valence": {
                "disclaimer": _ENTITY_CAUSATION_DISCLAIMER,
                "draining": draining_ents,
                "lifting": lifting_ents,
                "status": status,
            },
        }

    entity_report = _load_or_run_lens(
        profile_dir / "entity_valence_report.json", force=force, runner=_run_entities
    )
    lens_statuses["entity_valence"] = str(entity_report.get("status", "ok"))

    # Lens 7: blind_spots_and_friction (Hard Truths — >= 3 dated verbatim receipts + steelman_counter)
    def _run_blind_spots() -> dict[str, Any]:
        sys_p = (
            "You are a candid, fair-minded devil's advocate analyst identifying recurring blind spots, "
            "say-do gaps, deferred commitments, draining relational patterns, avoided conclusions, "
            "and aspirational-vs-lived gaps.\n"
            "STRICT RECEIPTS RULE: Every item in \"items\" MUST cite at least 3 independent DATED "
            "entry_ids from the supplied evidence with verbatim quotes, AND include a charitable "
            "\"steelman_counter\" so the reader can judge fairness.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "blind_spots_and_friction": {\n'
            '    "status": "ok | insufficient_signal",\n'
            '    "summary": "2-sentence blunt overview",\n'
            '    "items": [\n'
            "      {\n"
            '        "category": "say_do_gap | draining_entity | avoided_conclusion | aspirational_gap | sabotage_trigger",\n'
            '        "claim": "One plain-English sentence",\n'
            '        "the_pattern": "Concise description of what keeps repeating",\n'
            '        "the_receipts": [{"entry_id": 1, "date": "YYYY-MM-DD", "quote": "Verbatim quote"}],\n'
            '        "steelman_counter": "Charitable explanation or exception"\n'
            "      }\n"
            "    ]\n"
            "  }\n"
            "}"
        )
        raw = call_llm(sys_p, json.dumps(blind_ev, ensure_ascii=False))
        sec = raw.get("blind_spots_and_friction") if isinstance(raw.get("blind_spots_and_friction"), Mapping) else raw
        status = "insufficient_signal" if sec.get("status") == "insufficient_signal" else "ok"
        valid_items: list[dict[str, Any]] = []
        if status == "ok":
            for it in sec.get("items") or []:
                if not isinstance(it, Mapping):
                    continue
                receipts = _ground_mirror_receipts(it.get("the_receipts"), lookup, require_dated=True)
                counter = str(it.get("steelman_counter") or "").strip()
                if len(receipts) < 3 or not counter:
                    continue
                valid_items.append(
                    {
                        "category": str(it.get("category") or "say_do_gap"),
                        "claim": str(it.get("claim") or ""),
                        "the_pattern": str(it.get("the_pattern") or ""),
                        "the_receipts": receipts,
                        "steelman_counter": counter,
                    }
                )
        if not valid_items:
            status = "insufficient_signal"
        return {
            "status": status,
            "blind_spots_and_friction": {
                "status": status,
                "summary": str(sec.get("summary") or (
                    "Insufficient entries met the strict 3-receipt dated threshold."
                    if status == "insufficient_signal"
                    else ""
                )),
                "items": valid_items,
            },
        }

    bs_report = _load_or_run_lens(
        profile_dir / "blind_spots_report.json", force=force, runner=_run_blind_spots
    )
    lens_statuses["blind_spots_and_friction"] = str(bs_report.get("status", "ok"))

    # Lens 8: unnoticed_strengths (>= 3 dated verbatim receipts + reality_check)
    def _run_strengths() -> dict[str, Any]:
        sys_p = (
            "You are an objective longitudinal observer identifying durable strengths, quiet competence, "
            "lifting relationships, values held under friction, and recovery speed that the writer "
            "tends to minimize or skip past.\n"
            "STRICT RECEIPTS RULE: Every item in \"items\" MUST cite at least 3 independent DATED "
            "entry_ids from the supplied evidence with verbatim quotes, AND include an honest "
            "\"reality_check\" noting where the strength is fragile or situational.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "unnoticed_strengths": {\n'
            '    "status": "ok | insufficient_signal",\n'
            '    "summary": "2-sentence grounded overview",\n'
            '    "items": [\n'
            "      {\n"
            '        "category": "quiet_competence | growth | lifting_entity | integrity | resilience",\n'
            '        "headline": "Short plain-English strength or shift",\n'
            '        "why_it_goes_unnoticed": "Why the writer tends to skip past this",\n'
            '        "the_receipts": [{"entry_id": 1, "date": "YYYY-MM-DD", "quote": "Verbatim quote"}],\n'
            '        "reality_check": "Honest caveat on fragility or context"\n'
            "      }\n"
            "    ]\n"
            "  }\n"
            "}"
        )
        raw = call_llm(sys_p, json.dumps(strength_ev, ensure_ascii=False))
        sec = raw.get("unnoticed_strengths") if isinstance(raw.get("unnoticed_strengths"), Mapping) else raw
        status = "insufficient_signal" if sec.get("status") == "insufficient_signal" else "ok"
        valid_items: list[dict[str, Any]] = []
        if status == "ok":
            for it in sec.get("items") or []:
                if not isinstance(it, Mapping):
                    continue
                receipts = _ground_mirror_receipts(it.get("the_receipts"), lookup, require_dated=True)
                caveat = str(it.get("reality_check") or "").strip()
                if len(receipts) < 3 or not caveat:
                    continue
                valid_items.append(
                    {
                        "category": str(it.get("category") or "quiet_competence"),
                        "headline": str(it.get("headline") or ""),
                        "why_it_goes_unnoticed": str(it.get("why_it_goes_unnoticed") or ""),
                        "the_receipts": receipts,
                        "reality_check": caveat,
                    }
                )
        if not valid_items:
            status = "insufficient_signal"
        return {
            "status": status,
            "unnoticed_strengths": {
                "status": status,
                "summary": str(sec.get("summary") or (
                    "Insufficient entries met the strict 3-receipt dated threshold."
                    if status == "insufficient_signal"
                    else ""
                )),
                "items": valid_items,
            },
        }

    str_report = _load_or_run_lens(
        profile_dir / "unnoticed_strengths_report.json", force=force, runner=_run_strengths
    )
    lens_statuses["unnoticed_strengths"] = str(str_report.get("status", "ok"))

    # Meta-synthesis: executive_thesis + operating_manual + 14-day experiments + blind_spot_prompts
    def _run_meta() -> dict[str, Any]:
        sys_p = (
            "Synthesize an actionable personal playbook from the 8 completed lenses: "
            "executive_thesis (1 crisp sentence), 3-column operating_manual (2-3 bullets each), "
            "3-4 targeted 14-day behavioral experiments, and 3-4 blind_spot_prompts.\n"
            f"{_ANTI_SYCOPHANCY_CLAUSE}\n"
            "Return ONLY JSON:\n"
            "{\n"
            '  "executive_thesis": "...",\n'
            '  "operating_manual": {\n'
            '    "energy_recharge_triggers": [{"headline": "...", "detail": "...", "evidence": {"evidence_id": "om-e1", "label": "...", "summary": "...", "confidence": "moderate", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": []}}],\n'
            '    "early_warning_signs": [{"headline": "...", "detail": "...", "evidence": {"evidence_id": "om-w1", "label": "...", "summary": "...", "confidence": "moderate", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": []}}],\n'
            '    "high_leverage_environments": [{"headline": "...", "detail": "...", "evidence": {"evidence_id": "om-h1", "label": "...", "summary": "...", "confidence": "moderate", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": []}}]\n'
            "  },\n"
            '  "experiments": [{"id": "exp-1", "title": "...", "duration_days": 14, "observed_pattern": "...", "hypothesis": "...", "action_to_try": "...", "signal_to_track": "...", "evidence": {"evidence_id": "ev-exp-1", "label": "...", "summary": "...", "confidence": "moderate", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": []}}],\n'
            '  "blind_spot_prompts": [{"id": "bsp-1", "theme": "...", "blind_spot_signal": "...", "journaling_prompt": "...", "evidence": {"evidence_id": "ev-bsp-1", "label": "...", "summary": "...", "confidence": "moderate", "supporting_quotes": [{"entry_id": 1, "quote": "..."}], "counter_evidence_quotes": []}}]\n'
            "}"
        )
        compact_lenses = {
            "core_spectrums": spec_report.get("core_spectrums", []),
            "ocean_profile": ocean_report.get("ocean_profile", []),
            "cross_source_deltas": deltas_report.get("cross_source_deltas", []),
            "temporal_evolution": temporal_report.get("temporal_evolution", []),
            "recurring_loops": loops_report.get("recurring_loops", [])[:5],
            "blind_spots_and_friction": bs_report.get("blind_spots_and_friction", {}),
            "unnoticed_strengths": str_report.get("unnoticed_strengths", {}),
        }
        raw = call_llm(sys_p, json.dumps(compact_lenses, ensure_ascii=False))
        raw_om = raw.get("operating_manual") if isinstance(raw.get("operating_manual"), Mapping) else {}
        om: dict[str, list[dict[str, Any]]] = {}
        for col in (
            "energy_recharge_triggers",
            "early_warning_signs",
            "high_leverage_environments",
        ):
            col_out: list[dict[str, Any]] = []
            for idx, b in enumerate((raw_om.get(col) or [])[:4]):
                if not isinstance(b, Mapping):
                    continue
                col_out.append(
                    {
                        "headline": str(b.get("headline") or ""),
                        "detail": str(b.get("detail") or ""),
                        "evidence": _ground_evidence_bundle(
                            b.get("evidence"),
                            lookup,
                            fallback_id=f"ev-{col}-{idx+1}",
                            fallback_label=str(b.get("headline") or col),
                        ),
                    }
                )
            om[col] = col_out

        exps: list[dict[str, Any]] = []
        for idx, e in enumerate((raw.get("experiments") or [])[:5]):
            if not isinstance(e, Mapping):
                continue
            eid = str(e.get("id") or f"exp-{idx+1}")
            exps.append(
                {
                    "id": eid,
                    "title": str(e.get("title") or eid),
                    "duration_days": int(e.get("duration_days") or 14),
                    "observed_pattern": str(e.get("observed_pattern") or ""),
                    "hypothesis": str(e.get("hypothesis") or ""),
                    "action_to_try": str(e.get("action_to_try") or ""),
                    "signal_to_track": str(e.get("signal_to_track") or ""),
                    "evidence": _ground_evidence_bundle(
                        e.get("evidence"), lookup, fallback_id=f"ev-{eid}", fallback_label=str(e.get("title") or eid)
                    ),
                }
            )

        prompts: list[dict[str, Any]] = []
        for idx, bp in enumerate((raw.get("blind_spot_prompts") or [])[:5]):
            if not isinstance(bp, Mapping):
                continue
            bid = str(bp.get("id") or f"bsp-{idx+1}")
            prompts.append(
                {
                    "id": bid,
                    "theme": str(bp.get("theme") or bid),
                    "blind_spot_signal": str(bp.get("blind_spot_signal") or ""),
                    "journaling_prompt": str(bp.get("journaling_prompt") or ""),
                    "evidence": _ground_evidence_bundle(
                        bp.get("evidence"), lookup, fallback_id=f"ev-{bid}", fallback_label=str(bp.get("theme") or bid)
                    ),
                }
            )

        return {
            "schema_version": "1.0",
            "header": header,
            "executive_thesis": str(raw.get("executive_thesis") or "Longitudinal synthesis across 8 lenses."),
            "operating_manual": om,
            "experiments": exps,
            "blind_spot_prompts": prompts,
            "lens_statuses": lens_statuses,
        }

    _load_or_run_lens(
        profile_dir / "meta_synthesis.json", force=force, runner=_run_meta
    )

    dossier = assemble_dossier_from_profile_dir(profile_dir)
    dossier = enrich_dossier_from_db(dossier, db_path)

    # Final narrative synthesis pass (profile_summary)
    summary = generate_profile_summary(
        dossier,
        llm_callable=(
            (lambda up: llm_callable(PROFILE_SUMMARY_SYSTEM_PROMPT, up))
            if llm_callable is not None
            else None
        ),
        provider=resolved_provider,
        model_id=resolved_model,
        aws_region=resolved_region,
        client=br_client,
        db_path=db_path,
    )
    updated = dossier.model_copy(update={"profile_summary": summary, "lens_statuses": lens_statuses})

    out_json = profile_dir / "dossier.json"
    out_json.write_text(updated.model_dump_json(indent=2), encoding="utf-8")
    logger.info("Wrote %s", out_json)

    if render_html:
        out_html = profile_dir / "dossier.html"
        out_html.write_text(render_dossier_html(updated), encoding="utf-8")
        logger.info("Rendered %s", out_html)

    return updated


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-profile",
        description="Run the 8-lens longitudinal profile pipeline and/or generate profile_summary",
    )
    parser.add_argument("--input", type=Path, default=None, help="Path to unified dossier.json (summary-only mode)")
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=None,
        help="Directory for checkpointed *_report.json, meta_synthesis.json, dossier.json/html",
    )
    parser.add_argument("--output", type=Path, default=None, help="Output dossier.json path")
    parser.add_argument("--db-path", type=Path, default=None, help="Optional vault.db path (opened read-only)")
    parser.add_argument("--provider", choices=("bedrock", "ollama", "openai-compat"), default=None)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument(
        "--run-lenses",
        action="store_true",
        help="Run all 8 analytical lenses over vault.db (read-only) and assemble dossier.json + dossier.html",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-run lens checkpoints even if *_report.json files already exist",
    )
    parser.add_argument(
        "--render-html",
        action="store_true",
        help="Also render dossier.html alongside the updated dossier.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print compact synthesis input payload JSON without invoking Bedrock",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    profile_dir = (
        args.profile_dir if args.profile_dir is not None else settings.data_dir / "profile"
    )
    db_path = args.db_path if args.db_path is not None else settings.db_path

    # Full 8-lens pipeline mode when explicitly requested or when no dossier.json exists yet.
    if args.input is None and not args.dry_run and (
        args.run_lenses
        or args.force
        or (
            not (profile_dir / "dossier.json").exists()
            and not (profile_dir / "meta_synthesis.json").exists()
            and db_path.exists()
        )
    ):
        updated = run_full_profile_pipeline(
            db_path=db_path,
            profile_dir=profile_dir,
            provider=args.provider,
            model_id=args.model,
            force=args.force,
            render_html=True,
        )
        print(
            f"Generated {profile_dir / 'dossier.json'} and {profile_dir / 'dossier.html'} "
            f"(lenses={updated.lens_statuses})"
        )
        return 0

    if args.input is not None:
        dossier = DossierDocument.model_validate_json(args.input.read_text(encoding="utf-8"))
        out_json = args.output if args.output is not None else args.input
    elif (profile_dir / "dossier.json").exists():
        dossier = DossierDocument.model_validate_json(
            (profile_dir / "dossier.json").read_text(encoding="utf-8")
        )
        out_json = args.output if args.output is not None else profile_dir / "dossier.json"
    elif (profile_dir / "meta_synthesis.json").exists() or list(profile_dir.glob("*_report.json")):
        dossier = assemble_dossier_from_profile_dir(profile_dir)
        out_json = args.output if args.output is not None else profile_dir / "dossier.json"
    else:
        raise SystemExit(
            f"No dossier.json or meta_synthesis.json found in {profile_dir}. "
            "Pass --input PATH or ensure data/vault.db exists."
        )

    if db_path.exists():
        dossier = enrich_dossier_from_db(dossier, db_path)

    if args.dry_run:
        payload = build_synthesis_input_payload(
            dossier, db_path=db_path if db_path.exists() else None
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    summary = generate_profile_summary(
        dossier,
        provider=args.provider,
        model_id=args.model,
        db_path=db_path if db_path.exists() else None,
    )
    updated = dossier.model_copy(update={"profile_summary": summary})
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(updated.model_dump_json(indent=2), encoding="utf-8")
    print(f"Wrote profile_summary into {out_json}")

    if args.render_html:
        html_path = out_json.parent / "dossier.html"
        html_path.write_text(render_dossier_html(updated), encoding="utf-8")
        print(f"Rendered dossier HTML to {html_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
