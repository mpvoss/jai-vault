from __future__ import annotations

import argparse
import html
import json
import math
import re
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from pydantic import BaseModel, Field

from src.config import get_settings
from src.db import get_connection

SourceModality = Literal["journal", "therapy", "reflection", "book"]
ConfidenceLevel = Literal["high", "moderate", "emerging", "low"]

SOURCE_ORDER: tuple[SourceModality, ...] = ("journal", "therapy", "reflection", "book")
SOURCE_LABELS: dict[SourceModality, str] = {
    "journal": "Journal",
    "therapy": "Therapy",
    "reflection": "Reflection",
    "book": "Book",
}
SOURCE_COLORS: dict[SourceModality, str] = {
    "journal": "#0B4A77",
    "therapy": "#5E4B8B",
    "reflection": "#236B62",
    "book": "#9A5B25",
}
CONFIDENCE_LABELS: dict[ConfidenceLevel, str] = {
    "high": "High Confidence",
    "moderate": "Moderate Confidence",
    "emerging": "Emerging Signal",
    "low": "Low Confidence",
}
CONFIDENCE_DOTS: dict[ConfidenceLevel, int] = {
    "high": 3,
    "moderate": 2,
    "emerging": 1,
    "low": 1,
}
STABILITY_LABELS: dict[str, str] = {
    "stable_trait": "Stable Trait",
    "moderate_range": "Moderate Range",
    "state_dependent": "State-Dependent",
}
OCEAN_ORDER: tuple[Literal["O", "C", "E", "A", "N"], ...] = ("O", "C", "E", "A", "N")

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

_TOKEN_RE = re.compile(r"[a-z]+(?:'[a-z]+)?")
_ABSOLUTIST_WORDS = frozenset(
    {
        "always",
        "never",
        "completely",
        "totally",
        "nothing",
        "everything",
        "entire",
        "entirely",
        "definitely",
        "impossible",
        "constantly",
        "forever",
    }
)
_EXCLUDED_LENS_FILES = frozenset(
    {"dossier.json", "sample_dossier.json", "meta_synthesis.json"}
)


class QuoteCitation(BaseModel):
    quote: str
    entry_id: int
    highlight_id: int | None = None
    source_type: SourceModality
    entry_date: str | None = None
    title: str | None = None
    context_note: str | None = None


class EvidenceBundle(BaseModel):
    evidence_id: str
    label: str
    summary: str
    confidence: ConfidenceLevel = "moderate"
    sample_count: int | None = None
    supporting_quotes: list[QuoteCitation] = Field(default_factory=list)
    counter_evidence_quotes: list[QuoteCitation] = Field(default_factory=list)


class DossierHeader(BaseModel):
    title: str = "Longitudinal Psychological Dossier"
    subtitle: str | None = None
    generated_at: str
    date_span_start: str
    date_span_end: str
    total_entries: int
    total_words: int
    source_breakdown: dict[SourceModality, int]
    overall_confidence: ConfidenceLevel
    confidence_rationale: str
    methodology_note: str = (
        "Descriptive synthesis of personal writing across four modalities. "
        "Scores reflect recurring linguistic and thematic patterns, not clinical diagnoses."
    )


class SpectrumItem(BaseModel):
    id: str
    left_pole: str
    right_pole: str
    mean_score: float = Field(ge=0.0, le=100.0)
    min_score: float = Field(ge=0.0, le=100.0)
    max_score: float = Field(ge=0.0, le=100.0)
    recent_score: float | None = Field(default=None, ge=0.0, le=100.0)
    stability_label: Literal["stable_trait", "moderate_range", "state_dependent"]
    interpretation: str
    evidence: EvidenceBundle


class OceanFacet(BaseModel):
    id: str
    name: str
    score: float = Field(ge=0.0, le=100.0)
    confidence: ConfidenceLevel
    evidence: EvidenceBundle


class OceanTrait(BaseModel):
    code: Literal["O", "C", "E", "A", "N"]
    name: str
    score: float = Field(ge=0.0, le=100.0)
    min_score: float | None = Field(default=None, ge=0.0, le=100.0)
    max_score: float | None = Field(default=None, ge=0.0, le=100.0)
    confidence: ConfidenceLevel
    summary: str
    facets: list[OceanFacet]
    evidence: EvidenceBundle


class CrossSourceDeltaItem(BaseModel):
    id: str
    dimension: str
    scores_by_source: dict[SourceModality, float]
    tension_summary: str
    evidence: EvidenceBundle


class TelemetryPoint(BaseModel):
    period: str
    value: float


class TelemetryAnnotation(BaseModel):
    period: str
    label: str
    direction: Literal["high", "low", "shift"] = "shift"


class TelemetryMetricSeries(BaseModel):
    id: str
    label: str
    unit: str
    current_display: str
    baseline_mean: float
    delta_label: str
    points: list[TelemetryPoint]
    annotations: list[TelemetryAnnotation] = Field(default_factory=list)
    evidence: EvidenceBundle


class OperatingManualBullet(BaseModel):
    headline: str
    detail: str
    evidence: EvidenceBundle


class OperatingManual(BaseModel):
    energy_recharge_triggers: list[OperatingManualBullet]
    early_warning_signs: list[OperatingManualBullet]
    high_leverage_environments: list[OperatingManualBullet]


class BehavioralExperiment(BaseModel):
    id: str
    title: str
    duration_days: int = 14
    observed_pattern: str
    hypothesis: str
    action_to_try: str
    signal_to_track: str
    evidence: EvidenceBundle


class BlindSpotPrompt(BaseModel):
    id: str
    theme: str
    blind_spot_signal: str
    journaling_prompt: str
    evidence: EvidenceBundle


class ProfileArchetype(BaseModel):
    label: str
    fit: Literal["primary", "secondary"] = "primary"
    basis: str


class ProfileEvidenceBasis(BaseModel):
    entries_analyzed: int
    date_span: str
    confidence: ConfidenceLevel


class ProfileSummary(BaseModel):
    headline: str
    archetypes: list[ProfileArchetype] = Field(default_factory=list)
    paragraphs: list[str] = Field(min_length=2, max_length=3)
    evidence_basis: ProfileEvidenceBasis


class TemporalEraItem(BaseModel):
    era: str
    date_range: str
    entry_count: int
    words_per_entry: float
    entries_per_month: float
    mean_valence: float | None = None
    mean_energy: float | None = None
    mean_i_ratio: float | None = None
    top_tags: list[str] = Field(default_factory=list)
    key_shift: str = ""
    status: Literal["ok", "insufficient_signal"] = "ok"
    evidence: EvidenceBundle | None = None


class RecurringLoopSummary(BaseModel):
    loop_label: str
    similarity: float
    gap_days: int
    pattern_note: str
    a_date: str | None = None
    b_date: str | None = None
    a_entry_id: int
    b_entry_id: int
    a_quote: str
    b_quote: str


class EntityValenceItem(BaseModel):
    entity: str
    mention_count: int
    mean_valence: float
    mean_energy: float | None = None
    mean_i_ratio: float | None = None
    trailing_48h_valence_delta: float | None = None


class EntityValenceSection(BaseModel):
    disclaimer: str = (
        "Mention valence reflects correlation in surrounding writing, not causation. "
        "People or topics often appear when you process hard decisions or intense events."
    )
    draining: list[EntityValenceItem] = Field(default_factory=list)
    lifting: list[EntityValenceItem] = Field(default_factory=list)
    status: Literal["ok", "insufficient_signal"] = "ok"


class MirrorReceipt(BaseModel):
    entry_id: int
    date: str | None = None
    source_type: SourceModality | None = None
    quote: str


class HardTruthItem(BaseModel):
    category: str
    claim: str
    the_pattern: str
    the_receipts: list[MirrorReceipt] = Field(default_factory=list)
    steelman_counter: str


class HardTruthSection(BaseModel):
    status: Literal["ok", "insufficient_signal"] = "ok"
    summary: str = ""
    items: list[HardTruthItem] = Field(default_factory=list)


class UnnoticedStrengthItem(BaseModel):
    category: str
    headline: str
    why_it_goes_unnoticed: str
    the_receipts: list[MirrorReceipt] = Field(default_factory=list)
    reality_check: str


class UnnoticedStrengthSection(BaseModel):
    status: Literal["ok", "insufficient_signal"] = "ok"
    summary: str = ""
    items: list[UnnoticedStrengthItem] = Field(default_factory=list)


class MirrorsSection(BaseModel):
    blind_spots_and_friction: HardTruthSection = Field(default_factory=HardTruthSection)
    unnoticed_strengths: UnnoticedStrengthSection = Field(default_factory=UnnoticedStrengthSection)


class DossierDocument(BaseModel):
    schema_version: str = "1.0"
    header: DossierHeader
    profile_summary: ProfileSummary | None = None
    executive_thesis: str
    core_spectrums: list[SpectrumItem]
    ocean_profile: list[OceanTrait]
    cross_source_deltas: list[CrossSourceDeltaItem]
    telemetry_strip: list[TelemetryMetricSeries]
    temporal_evolution: list[TemporalEraItem] = Field(default_factory=list)
    recurring_loops: list[RecurringLoopSummary] = Field(default_factory=list)
    entity_valence: EntityValenceSection | None = None
    mirrors: MirrorsSection | None = None
    lens_statuses: dict[str, str] = Field(default_factory=dict)
    operating_manual: OperatingManual
    experiments: list[BehavioralExperiment]
    blind_spot_prompts: list[BlindSpotPrompt]


def _clamp_score(value: float) -> float:
    return max(0.0, min(100.0, float(value)))


def _dedupe_quotes(quotes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, str]] = set()
    out: list[dict[str, Any]] = []
    for raw in quotes:
        key = (raw.get("entry_id"), str(raw.get("quote", "")).strip())
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(raw))
    return out


def _merge_evidence_dicts(
    base: Mapping[str, Any], incoming: Mapping[str, Any]
) -> dict[str, Any]:
    merged = dict(base)
    for field_name in ("label", "summary", "confidence", "sample_count"):
        if merged.get(field_name) in (None, "") and incoming.get(field_name) not in (
            None,
            "",
        ):
            merged[field_name] = incoming[field_name]
    merged["supporting_quotes"] = _dedupe_quotes(
        [
            *list(base.get("supporting_quotes", [])),
            *list(incoming.get("supporting_quotes", [])),
        ]
    )
    merged["counter_evidence_quotes"] = _dedupe_quotes(
        [
            *list(base.get("counter_evidence_quotes", [])),
            *list(incoming.get("counter_evidence_quotes", [])),
        ]
    )
    return merged


def _merge_item_lists(
    base_items: list[dict[str, Any]],
    incoming_items: list[dict[str, Any]],
    *,
    key_field: str = "id",
) -> list[dict[str, Any]]:
    out = [dict(item) for item in base_items]
    index_by_key = {item.get(key_field): idx for idx, item in enumerate(out)}
    for raw in incoming_items:
        item = dict(raw)
        key = item.get(key_field)
        if key in index_by_key:
            existing = out[index_by_key[key]]
            if isinstance(existing.get("evidence"), Mapping) and isinstance(
                item.get("evidence"), Mapping
            ):
                existing["evidence"] = _merge_evidence_dicts(
                    existing["evidence"], item["evidence"]
                )
            if key_field == "code" and isinstance(item.get("facets"), list):
                existing["facets"] = _merge_item_lists(
                    list(existing.get("facets", [])),
                    item["facets"],
                    key_field="id",
                )
        else:
            index_by_key[key] = len(out)
            out.append(item)
    return out


def _apply_supplemental_evidence(
    payload: dict[str, Any], evidence_by_id: Mapping[str, Mapping[str, Any]]
) -> None:
    if not evidence_by_id:
        return

    def _visit(node: Any) -> None:
        if isinstance(node, dict):
            ev = node.get("evidence")
            if isinstance(ev, dict):
                eid = ev.get("evidence_id")
                if eid in evidence_by_id:
                    node["evidence"] = _merge_evidence_dicts(ev, evidence_by_id[eid])
            for val in node.values():
                _visit(val)
        elif isinstance(node, list):
            for elem in node:
                _visit(elem)

    _visit(payload)


def assemble_dossier_from_profile_dir(profile_dir: Path) -> DossierDocument:
    meta_path = profile_dir / "meta_synthesis.json"
    merged: dict[str, Any] = {}
    if meta_path.exists():
        merged = json.loads(meta_path.read_text(encoding="utf-8"))

    for key in (
        "core_spectrums",
        "ocean_profile",
        "cross_source_deltas",
        "telemetry_strip",
        "temporal_evolution",
        "recurring_loops",
        "experiments",
        "blind_spot_prompts",
    ):
        merged.setdefault(key, [])
    merged.setdefault("lens_statuses", {})

    op_manual = dict(merged.get("operating_manual") or {})
    for col in (
        "energy_recharge_triggers",
        "early_warning_signs",
        "high_leverage_environments",
    ):
        op_manual.setdefault(col, [])
    merged["operating_manual"] = op_manual

    supplemental_evidence: dict[str, dict[str, Any]] = {}

    lens_files = sorted(
        (
            p
            for p in profile_dir.glob("*_report.json")
            if p.is_file() and p.name not in _EXCLUDED_LENS_FILES
        ),
        key=lambda p: p.name.lower(),
    )
    for lens_path in lens_files:
        lens_data = json.loads(lens_path.read_text(encoding="utf-8"))
        if not isinstance(lens_data, dict):
            continue

        for key in (
            "header",
            "profile_summary",
            "executive_thesis",
            "schema_version",
            "entity_valence",
        ):
            if not merged.get(key) and lens_data.get(key):
                merged[key] = lens_data[key]

        if isinstance(lens_data.get("temporal_evolution"), list) and not merged.get(
            "temporal_evolution"
        ):
            merged["temporal_evolution"] = lens_data["temporal_evolution"]

        if isinstance(lens_data.get("recurring_loops"), list) and not merged.get(
            "recurring_loops"
        ):
            merged["recurring_loops"] = lens_data["recurring_loops"]

        if isinstance(lens_data.get("lens_statuses"), dict):
            merged["lens_statuses"].update(lens_data["lens_statuses"])

        # Assemble Mirrors from blind_spots_report.json / unnoticed_strengths_report.json
        mirrors_acc = dict(merged.get("mirrors") or {})
        if isinstance(lens_data.get("mirrors"), dict):
            for mk, mv in lens_data["mirrors"].items():
                if mv:
                    mirrors_acc[mk] = mv
        if isinstance(lens_data.get("blind_spots_and_friction"), dict):
            mirrors_acc["blind_spots_and_friction"] = lens_data["blind_spots_and_friction"]
        if isinstance(lens_data.get("unnoticed_strengths"), dict):
            mirrors_acc["unnoticed_strengths"] = lens_data["unnoticed_strengths"]
        if mirrors_acc:
            merged["mirrors"] = mirrors_acc

        for key in (
            "core_spectrums",
            "cross_source_deltas",
            "telemetry_strip",
            "experiments",
            "blind_spot_prompts",
        ):
            items = lens_data.get(key)
            if isinstance(items, list):
                merged[key] = _merge_item_lists(merged[key], items, key_field="id")

        ocean_items = lens_data.get("ocean_profile")
        if isinstance(ocean_items, list):
            merged["ocean_profile"] = _merge_item_lists(
                merged["ocean_profile"], ocean_items, key_field="code"
            )

        lens_op = lens_data.get("operating_manual")
        if isinstance(lens_op, dict):
            for col in (
                "energy_recharge_triggers",
                "early_warning_signs",
                "high_leverage_environments",
            ):
                col_items = lens_op.get(col)
                if isinstance(col_items, list):
                    merged["operating_manual"][col] = _merge_item_lists(
                        merged["operating_manual"][col],
                        col_items,
                        key_field="headline",
                    )

        ev_section = lens_data.get("evidence")
        if isinstance(ev_section, dict):
            for eid, bundle in ev_section.items():
                if isinstance(bundle, Mapping):
                    existing = supplemental_evidence.get(eid)
                    supplemental_evidence[eid] = (
                        _merge_evidence_dicts(existing, bundle)
                        if existing
                        else dict(bundle)
                    )
        elif isinstance(ev_section, list):
            for bundle in ev_section:
                if isinstance(bundle, Mapping) and bundle.get("evidence_id"):
                    eid = str(bundle["evidence_id"])
                    existing = supplemental_evidence.get(eid)
                    supplemental_evidence[eid] = (
                        _merge_evidence_dicts(existing, bundle)
                        if existing
                        else dict(bundle)
                    )

    _apply_supplemental_evidence(merged, supplemental_evidence)

    # Ensure canonical O, C, E, A, N order when OCEAN traits are present.
    ocean_rank = {code: idx for idx, code in enumerate(OCEAN_ORDER)}
    merged["ocean_profile"] = sorted(
        merged["ocean_profile"],
        key=lambda item: ocean_rank.get(str(item.get("code", "")), 99),
    )

    return DossierDocument.model_validate(merged)


def _period_key(entry_date: str, bucket: Literal["quarter", "month"]) -> str:
    if bucket == "month":
        return entry_date[:7]
    year = entry_date[:4]
    month = int(entry_date[5:7])
    quarter = (month - 1) // 3 + 1
    return f"{year}-Q{quarter}"


def _build_peak_trough_annotations(
    points: list[TelemetryPoint], *, label_high: str, label_low: str
) -> list[TelemetryAnnotation]:
    if len(points) < 2:
        return []
    peak = max(points, key=lambda p: p.value)
    trough = min(points, key=lambda p: p.value)
    annotations: list[TelemetryAnnotation] = [
        TelemetryAnnotation(period=peak.period, label=label_high, direction="high")
    ]
    if trough.period != peak.period:
        annotations.append(
            TelemetryAnnotation(period=trough.period, label=label_low, direction="low")
        )
    return annotations


def compute_telemetry_series_from_db(
    conn: sqlite3.Connection,
    *,
    bucket: Literal["quarter", "month"] = "quarter",
) -> list[TelemetryMetricSeries]:
    rows = conn.execute(
        """
        SELECT
            id,
            source_type,
            entry_date,
            content,
            word_count,
            pronoun_i_ratio,
            hedge_density,
            temporal_focus
        FROM entries
        WHERE entry_date IS NOT NULL
        ORDER BY entry_date ASC, id ASC
        """
    ).fetchall()
    if not rows:
        return []

    buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "i_ratios": [],
            "hedges": [],
            "abs_rates": [],
            "temporal": [],
            "words": 0,
            "entries": 0,
        }
    )

    for row in rows:
        entry_date = str(row["entry_date"])
        if len(entry_date) < 7:
            continue
        period = _period_key(entry_date, bucket)
        b = buckets[period]
        b["entries"] += 1

        content = str(row["content"] or "")
        tokens = _TOKEN_RE.findall(content.replace("\u2019", "'").lower())
        wc = int(row["word_count"]) if row["word_count"] is not None else len(tokens)
        b["words"] += wc

        if row["pronoun_i_ratio"] is not None:
            b["i_ratios"].append(float(row["pronoun_i_ratio"]) * 100.0)
        if row["hedge_density"] is not None:
            b["hedges"].append(float(row["hedge_density"]) * 100.0)

        abs_count = sum(1 for tok in tokens if tok in _ABSOLUTIST_WORDS)
        abs_denom = max(wc, 1)
        b["abs_rates"].append((abs_count / abs_denom) * 100.0)

        if row["temporal_focus"] is not None:
            b["temporal"].append(str(row["temporal_focus"]))

    sorted_periods = sorted(buckets.keys())
    if not sorted_periods:
        return []

    def _mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    i_points = [
        TelemetryPoint(period=p, value=round(_mean(buckets[p]["i_ratios"]), 2))
        for p in sorted_periods
    ]
    hedge_points = [
        TelemetryPoint(period=p, value=round(_mean(buckets[p]["hedges"]), 2))
        for p in sorted_periods
    ]
    abs_points = [
        TelemetryPoint(period=p, value=round(_mean(buckets[p]["abs_rates"]), 2))
        for p in sorted_periods
    ]
    temporal_points = [
        TelemetryPoint(
            period=p,
            value=round(
                (
                    (
                        buckets[p]["temporal"].count("future")
                        - buckets[p]["temporal"].count("past")
                    )
                    / max(len(buckets[p]["temporal"]), 1)
                )
                * 100.0,
                1,
            ),
        )
        for p in sorted_periods
    ]
    cadence_points = [
        TelemetryPoint(period=p, value=float(buckets[p]["words"]))
        for p in sorted_periods
    ]

    total_entries = len(rows)
    total_words = sum(buckets[p]["words"] for p in sorted_periods)
    bucket_label = "mo" if bucket == "month" else "qtr"

    def _delta_str(current: float, baseline: float, suffix: str) -> str:
        diff = current - baseline
        sign = "+" if diff >= 0 else ""
        return f"{sign}{diff:.2f}{suffix} vs archive mean"

    def _make_series(
        *,
        metric_id: str,
        label: str,
        unit: str,
        points: list[TelemetryPoint],
        current_display: str,
        delta_label: str,
        summary: str,
        label_high: str,
        label_low: str,
    ) -> TelemetryMetricSeries:
        baseline = _mean([pt.value for pt in points])
        return TelemetryMetricSeries(
            id=metric_id,
            label=label,
            unit=unit,
            current_display=current_display,
            baseline_mean=round(baseline, 2),
            delta_label=delta_label,
            points=points,
            annotations=_build_peak_trough_annotations(
                points, label_high=label_high, label_low=label_low
            ),
            evidence=EvidenceBundle(
                evidence_id=f"telemetry-{metric_id}",
                label=label,
                summary=summary,
                confidence="high" if total_entries >= 100 else "moderate",
                sample_count=total_entries,
            ),
        )

    i_mean = _mean([pt.value for pt in i_points])
    h_mean = _mean([pt.value for pt in hedge_points])
    a_mean = _mean([pt.value for pt in abs_points])
    t_mean = _mean([pt.value for pt in temporal_points])
    c_mean = _mean([pt.value for pt in cadence_points])

    t_diff = temporal_points[-1].value - t_mean
    t_sign = "+" if t_diff >= 0 else ""
    c_diff = cadence_points[-1].value - c_mean
    c_sign = "+" if c_diff >= 0 else ""

    return [
        _make_series(
            metric_id="i_ratio",
            label="First-Person Focus (I-Ratio)",
            unit="%",
            points=i_points,
            current_display=f"{i_points[-1].value:.2f}%",
            delta_label=_delta_str(i_points[-1].value, i_mean, " pts"),
            summary="Share of first-person singular pronouns (I, me, my, myself) computed deterministically from dated entries.",
            label_high=f"Peak {max(p.value for p in i_points):.1f}%",
            label_low=f"Low {min(p.value for p in i_points):.1f}%",
        ),
        _make_series(
            metric_id="hedge_density",
            label="Hedge Density",
            unit="%",
            points=hedge_points,
            current_display=f"{hedge_points[-1].value:.2f}%",
            delta_label=_delta_str(hedge_points[-1].value, h_mean, " pts"),
            summary="Rate of tentative hedging markers (maybe, should, probably, sort of, kind of) across dated entries.",
            label_high=f"Peak {max(p.value for p in hedge_points):.2f}%",
            label_low=f"Low {min(p.value for p in hedge_points):.2f}%",
        ),
        _make_series(
            metric_id="absolute_words",
            label="Absolute Words",
            unit="%",
            points=abs_points,
            current_display=f"{abs_points[-1].value:.2f}%",
            delta_label=_delta_str(abs_points[-1].value, a_mean, " pts"),
            summary="Frequency of all-or-nothing language (always, never, completely, nothing, everything, impossible).",
            label_high=f"Peak {max(p.value for p in abs_points):.2f}%",
            label_low=f"Low {min(p.value for p in abs_points):.2f}%",
        ),
        _make_series(
            metric_id="temporal_net",
            label="Temporal Focus (Future − Past)",
            unit="net %",
            points=temporal_points,
            current_display=f"{temporal_points[-1].value:+.1f}%",
            delta_label=f"{t_sign}{t_diff:.1f} pts vs archive mean",
            summary="Share of future-oriented entries minus past-oriented entries per bucket (negative = retrospective, positive = forward-looking).",
            label_high=f"Peak {max(p.value for p in temporal_points):+.0f}%",
            label_low=f"Low {min(p.value for p in temporal_points):+.0f}%",
        ),
        _make_series(
            metric_id="word_cadence",
            label="Archive Cadence",
            unit=f"w/{bucket_label}",
            points=cadence_points,
            current_display=f"{int(round(cadence_points[-1].value)):,}w",
            delta_label=f"{c_sign}{int(round(c_diff)):,}w · {total_entries:,} dated entries ({total_words:,}w total)",
            summary="Total dated word volume per period, highlighting peak processing sprints and quieter intervals.",
            label_high=f"Peak {int(round(max(p.value for p in cadence_points))):,}w",
            label_low=f"Low {int(round(min(p.value for p in cadence_points))):,}w",
        ),
    ]


def enrich_dossier_from_db(
    dossier: DossierDocument,
    db_path: Path,
    *,
    bucket: Literal["quarter", "month"] = "quarter",
) -> DossierDocument:
    conn = get_connection(db_path, read_only=True)
    try:
        series = compute_telemetry_series_from_db(conn, bucket=bucket)
        counts_rows = conn.execute(
            "SELECT source_type, COUNT(*) AS cnt FROM entries GROUP BY source_type"
        ).fetchall()
        bounds = conn.execute(
            "SELECT MIN(entry_date) AS min_d, MAX(entry_date) AS max_d, "
            "COUNT(*) AS total_n, COALESCE(SUM(word_count), 0) AS total_w "
            "FROM entries"
        ).fetchone()
    finally:
        conn.close()

    updates: dict[str, Any] = {}
    if series:
        updates["telemetry_strip"] = series

    header_updates: dict[str, Any] = {}
    if bounds and int(bounds["total_n"] or 0) > 0:
        breakdown: dict[SourceModality, int] = {src: 0 for src in SOURCE_ORDER}
        for r in counts_rows:
            st = str(r["source_type"])
            if st in breakdown:
                breakdown[st] = int(r["cnt"])  # type: ignore[index]
        if dossier.header.total_entries <= 0:
            header_updates["total_entries"] = int(bounds["total_n"])
            header_updates["source_breakdown"] = breakdown
        if dossier.header.total_words <= 0:
            header_updates["total_words"] = int(bounds["total_w"])
        if not dossier.header.date_span_start and bounds["min_d"]:
            header_updates["date_span_start"] = str(bounds["min_d"])
        if not dossier.header.date_span_end and bounds["max_d"]:
            header_updates["date_span_end"] = str(bounds["max_d"])

    if header_updates:
        updates["header"] = dossier.header.model_copy(update=header_updates)

    return dossier.model_copy(update=updates) if updates else dossier


def _safe_svg_id(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", raw)


def render_source_breakdown_svg(source_breakdown: Mapping[SourceModality, int]) -> Markup:
    total = sum(max(0, int(source_breakdown.get(src, 0))) for src in SOURCE_ORDER)
    width = 640
    height = 12
    if total <= 0:
        return Markup(
            f'<svg class="source-bar-svg" viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" aria-label="No source entries">'
            f'<rect x="0" y="1" width="{width}" height="10" rx="5" fill="#ECEAE4" /></svg>'
        )

    parts: list[str] = [
        f'<svg class="source-bar-svg" viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" aria-label="Archive source modality breakdown">',
        f'<clipPath id="source-bar-clip"><rect x="0" y="1" width="{width}" height="10" rx="5" /></clipPath>',
        '<g clip-path="url(#source-bar-clip)">',
    ]
    cursor = 0.0
    dividers: list[float] = []
    for src in SOURCE_ORDER:
        count = max(0, int(source_breakdown.get(src, 0)))
        if count <= 0:
            continue
        if cursor > 0.0:
            dividers.append(cursor)
        seg_w = (count / total) * width
        pct = (count / total) * 100.0
        color = SOURCE_COLORS[src]
        label = html.escape(f"{SOURCE_LABELS[src]}: {count:,} ({pct:.1f}%)")
        parts.append(
            f'<rect x="{cursor:.2f}" y="1" width="{seg_w:.2f}" height="10" fill="{color}"><title>{label}</title></rect>'
        )
        cursor += seg_w
    for dx in dividers:
        parts.append(
            f'<line x1="{dx:.2f}" y1="0" x2="{dx:.2f}" y2="12" stroke="#FFFFFF" stroke-width="1.5" />'
        )
    parts.append("</g></svg>")
    return Markup("".join(parts))


def render_spectrum_axis_svg() -> Markup:
    track_x = 24.0
    track_w = 592.0

    def _x(score: float) -> float:
        return track_x + (score / 100.0) * track_w

    parts = [
        '<svg class="spectrum-axis-svg" viewBox="0 0 640 18" width="100%" aria-hidden="true">',
    ]
    for tick, lbl in ((0, "0"), (25, "25"), (50, "50 · Midpoint"), (75, "75"), (100, "100")):
        tx = _x(tick)
        parts.append(
            f'<text x="{tx:.2f}" y="13" font-size="9.5" fill="#78756E" text-anchor="middle">{lbl}</text>'
        )
    parts.append("</svg>")
    return Markup("".join(parts))


def render_spectrum_svg(item: SpectrumItem) -> Markup:
    track_x = 24.0
    track_w = 592.0
    min_s = _clamp_score(min(item.min_score, item.max_score))
    max_s = _clamp_score(max(item.min_score, item.max_score))
    mean_s = _clamp_score(item.mean_score)
    grad_id = f"spec-grad-{_safe_svg_id(item.id)}"

    def _x(score: float) -> float:
        return track_x + (score / 100.0) * track_w

    x_mid = _x(50.0)
    x_min = _x(min_s)
    x_max = _x(max_s)
    x_mean = _x(mean_s)
    band_w = max(x_max - x_min, 2.0)

    parts = [
        '<svg class="spectrum-svg" viewBox="0 0 640 52" width="100%" role="img" '
        f'aria-label="{html.escape(item.left_pole)} to {html.escape(item.right_pole)}: mean {mean_s:.0f}, range {min_s:.0f} to {max_s:.0f}">',
        f'<defs><linearGradient id="{grad_id}" x1="0%" y1="0%" x2="100%" y2="0%">'
        '<stop offset="0%" stop-color="#D7E5F0" />'
        '<stop offset="50%" stop-color="#F2F0EA" />'
        '<stop offset="100%" stop-color="#D7E5F0" />'
        "</linearGradient></defs>",
        f'<rect x="{track_x:.1f}" y="23" width="{track_w:.1f}" height="6" rx="3" fill="url(#{grad_id})" stroke="#E2DFD7" stroke-width="0.6" />',
        f'<line x1="{x_mid:.2f}" y1="11" x2="{x_mid:.2f}" y2="41" stroke="#B8B4A8" stroke-width="1" stroke-dasharray="2 2" />',
        f'<rect class="spectrum-range" x="{x_min:.2f}" y="16" width="{band_w:.2f}" height="20" rx="10" '
        'fill="rgba(11, 74, 119, 0.15)" stroke="#5D87A8" stroke-width="1" />',
        f'<line x1="{x_min:.2f}" y1="19" x2="{x_min:.2f}" y2="33" stroke="#5D87A8" stroke-width="1.25" />',
        f'<line x1="{x_max:.2f}" y1="19" x2="{x_max:.2f}" y2="33" stroke="#5D87A8" stroke-width="1.25" />',
        f'<text x="{max(track_x, x_min - 4):.2f}" y="49" font-size="10" fill="#78756E" text-anchor="end">{min_s:.0f}</text>',
        f'<text x="{min(616.0, x_max + 4):.2f}" y="49" font-size="10" fill="#78756E" text-anchor="start">{max_s:.0f}</text>',
    ]

    if item.recent_score is not None:
        recent_s = _clamp_score(item.recent_score)
        x_recent = _x(recent_s)
        if abs(recent_s - mean_s) >= 5.0:
            parts.append(
                f'<line x1="{x_mean:.2f}" y1="26" x2="{x_recent:.2f}" y2="26" '
                'stroke="#0B4A77" stroke-width="1.25" stroke-dasharray="2 2" opacity="0.7" />'
            )
        parts.append(
            f'<polygon class="spectrum-recent" '
            f'points="{x_recent:.2f},21 {x_recent + 5:.2f},26 {x_recent:.2f},31 {x_recent - 5:.2f},26" '
            'fill="#FFFFFF" stroke="#0B4A77" stroke-width="1.6">'
            f'<title>Recent 12m: {recent_s:.0f}</title></polygon>'
        )

    parts.append(
        f'<circle class="spectrum-mean" cx="{x_mean:.2f}" cy="26" r="7" fill="#0B4A77" stroke="#FFFFFF" stroke-width="2">'
        f'<title>Mean: {mean_s:.0f}</title></circle>'
    )
    parts.append(
        f'<text x="{x_mean:.2f}" y="12" font-size="11" font-weight="700" fill="#0B4A77" text-anchor="middle">{mean_s:.0f}</text>'
    )
    parts.append("</svg>")
    return Markup("".join(parts))


def render_ocean_radar_svg(traits: Sequence[OceanTrait]) -> Markup:
    cx, cy, radius = 190.0, 160.0, 96.0
    angles_deg = (-90.0, -18.0, 54.0, 126.0, 198.0)

    def _pt(score: float, angle_deg: float) -> tuple[float, float]:
        r = (_clamp_score(score) / 100.0) * radius
        rad = math.radians(angle_deg)
        return cx + r * math.cos(rad), cy + r * math.sin(rad)

    ordered = {t.code: t for t in traits}
    slot_traits = [ordered.get(code) for code in OCEAN_ORDER]

    parts = [
        '<svg class="ocean-radar-svg" viewBox="0 0 380 310" width="100%" role="img" aria-label="Big Five OCEAN radar profile">',
    ]

    for ring in (25, 50, 75, 100):
        pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in (_pt(ring, a) for a in angles_deg))
        dash = ' stroke-dasharray="3 3"' if ring == 50 else ""
        stroke = "#C8C4B8" if ring == 100 else "#E5E3DC"
        parts.append(
            f'<polygon points="{pts}" fill="none" stroke="{stroke}" stroke-width="1"{dash} />'
        )

    for angle_deg in angles_deg:
        x_end, y_end = _pt(100, angle_deg)
        parts.append(
            f'<line x1="{cx:.2f}" y1="{cy:.2f}" x2="{x_end:.2f}" y2="{y_end:.2f}" stroke="#E5E3DC" stroke-width="1" />'
        )

    if any(t is not None and t.min_score is not None and t.max_score is not None for t in slot_traits):
        outer_pts: list[str] = []
        for idx, trait in enumerate(slot_traits):
            sc = trait.max_score if trait and trait.max_score is not None else (trait.score if trait else 50.0)
            x, y = _pt(sc, angles_deg[idx])
            outer_pts.append(f"{x:.2f},{y:.2f}")
        parts.append(
            f'<polygon class="ocean-envelope" points="{" ".join(outer_pts)}" fill="rgba(11, 74, 119, 0.08)" stroke="#9BB6CB" stroke-width="1" stroke-dasharray="2 2" />'
        )

    poly_pts: list[str] = []
    vertex_dots: list[str] = []
    labels: list[str] = []
    for idx, code in enumerate(OCEAN_ORDER):
        trait = slot_traits[idx]
        score = trait.score if trait else 0.0
        angle = angles_deg[idx]
        vx, vy = _pt(score, angle)
        poly_pts.append(f"{vx:.2f},{vy:.2f}")
        vertex_dots.append(
            f'<circle cx="{vx:.2f}" cy="{vy:.2f}" r="4.5" fill="#0B4A77" stroke="#FFFFFF" stroke-width="1.5" />'
        )

        lx, ly = _pt(118, angle)
        if angle == -90.0:
            anchor = "middle"
            ly -= 10.0
        elif math.cos(math.radians(angle)) > 0:
            anchor = "start"
        else:
            anchor = "end"
        short_name = html.escape(trait.name if trait else code)
        labels.append(
            f'<text x="{lx:.2f}" y="{ly:.2f}" text-anchor="{anchor}" font-size="11" font-weight="700" fill="#191918">{code} · {score:.0f}</text>'
            f'<text x="{lx:.2f}" y="{ly + 13:.2f}" text-anchor="{anchor}" font-size="9.5" fill="#78756E">{short_name}</text>'
        )

    parts.append(
        f'<polygon class="ocean-polygon" points="{" ".join(poly_pts)}" fill="rgba(11, 74, 119, 0.16)" stroke="#0B4A77" stroke-width="2" />'
    )
    parts.extend(vertex_dots)
    parts.extend(labels)
    parts.append("</svg>")
    return Markup("".join(parts))


def render_ocean_bar_svg(
    score: float,
    *,
    min_score: float | None = None,
    max_score: float | None = None,
    height: int = 8,
    fill: str = "#0B4A77",
) -> Markup:
    clamped = _clamp_score(score)
    w = 240.0
    rx = height / 2.0
    fill_w = (clamped / 100.0) * w
    parts = [
        f'<svg class="ocean-bar-svg" viewBox="0 0 {w:.0f} {height}" width="100%" height="{height}" aria-hidden="true">',
        f'<rect x="0" y="0" width="{w:.0f}" height="{height}" rx="{rx:.1f}" fill="#ECEAE4" />',
        f'<rect x="0" y="0" width="{fill_w:.2f}" height="{height}" rx="{rx:.1f}" fill="{html.escape(fill)}" />',
    ]
    if min_score is not None and max_score is not None:
        lo = (_clamp_score(min(min_score, max_score)) / 100.0) * w
        hi = (_clamp_score(max(min_score, max_score)) / 100.0) * w
        mid_y = height / 2.0
        parts.append(
            f'<line x1="{lo:.2f}" y1="{mid_y:.1f}" x2="{hi:.2f}" y2="{mid_y:.1f}" stroke="#191918" stroke-width="1.2" opacity="0.45" />'
        )
        parts.append(
            f'<line x1="{lo:.2f}" y1="1" x2="{lo:.2f}" y2="{height - 1}" stroke="#191918" stroke-width="1.2" opacity="0.55" />'
        )
        parts.append(
            f'<line x1="{hi:.2f}" y1="1" x2="{hi:.2f}" y2="{height - 1}" stroke="#191918" stroke-width="1.2" opacity="0.55" />'
        )
    parts.append("</svg>")
    return Markup("".join(parts))


def _render_modality_marker(src: SourceModality, x: float, y: float, score: float) -> str:
    color = SOURCE_COLORS[src]
    tip = html.escape(f"{SOURCE_LABELS[src]}: {score:.0f}")
    if src == "journal":
        return f'<circle class="marker-journal" cx="{x:.2f}" cy="{y:.2f}" r="6" fill="{color}" stroke="#FFFFFF" stroke-width="1.5"><title>{tip}</title></circle>'
    if src == "therapy":
        return (
            f'<polygon class="marker-therapy" '
            f'points="{x:.2f},{y - 7:.2f} {x + 7:.2f},{y:.2f} {x:.2f},{y + 7:.2f} {x - 7:.2f},{y:.2f}" '
            f'fill="{color}" stroke="#FFFFFF" stroke-width="1.5"><title>{tip}</title></polygon>'
        )
    if src == "reflection":
        return (
            f'<rect class="marker-reflection" x="{x - 5.5:.2f}" y="{y - 5.5:.2f}" width="11" height="11" rx="2" '
            f'fill="{color}" stroke="#FFFFFF" stroke-width="1.5"><title>{tip}</title></rect>'
        )
    return (
        f'<polygon class="marker-book" '
        f'points="{x:.2f},{y - 7:.2f} {x + 6.8:.2f},{y + 5.5:.2f} {x - 6.8:.2f},{y + 5.5:.2f}" '
        f'fill="{color}" stroke="#FFFFFF" stroke-width="1.5"><title>{tip}</title></polygon>'
    )


def render_dumbbell_axis_svg() -> Markup:
    track_x = 18.0
    track_w = 532.0

    def _x(score: float) -> float:
        return track_x + (score / 100.0) * track_w

    parts = [
        '<svg class="dumbbell-axis-svg" viewBox="0 0 640 20" width="100%" aria-hidden="true">',
    ]
    for tick in (0, 25, 50, 75, 100):
        tx = _x(tick)
        parts.append(
            f'<text x="{tx:.2f}" y="13" font-size="10" fill="#78756E" text-anchor="middle">{tick}</text>'
        )
    parts.append(
        '<text x="597" y="13" font-size="9.5" fill="#78756E" text-anchor="middle">Spread</text>'
    )
    parts.append("</svg>")
    return Markup("".join(parts))


def render_dumbbell_svg(item: CrossSourceDeltaItem) -> Markup:
    track_x = 18.0
    track_w = 532.0
    y = 22.0

    def _x(score: float) -> float:
        return track_x + (_clamp_score(score) / 100.0) * track_w

    entries = [(src, _clamp_score(item.scores_by_source[src])) for src in SOURCE_ORDER if src in item.scores_by_source]
    vals = [v for _, v in entries]
    lo = min(vals) if vals else 0.0
    hi = max(vals) if vals else 0.0
    gap = hi - lo

    gap_bg = "#FBF5EE" if gap >= 25.0 else "#F3F2EE"
    gap_fg = "#8C5A2B" if gap >= 25.0 else "#4A4945"
    gap_border = "#DEC3A6" if gap >= 25.0 else "#E5E3DC"

    parts = [
        '<svg class="dumbbell-svg" viewBox="0 0 640 44" width="100%" role="img" '
        f'aria-label="{html.escape(item.dimension)}: delta {gap:.0f} points">',
        f'<line x1="{track_x:.1f}" y1="{y:.1f}" x2="{track_x + track_w:.1f}" y2="{y:.1f}" stroke="#ECEAE4" stroke-width="2" />',
    ]
    for tick in (0, 25, 50, 75, 100):
        tx = _x(tick)
        parts.append(
            f'<line x1="{tx:.2f}" y1="14" x2="{tx:.2f}" y2="30" stroke="#E5E3DC" stroke-width="1" />'
        )
    if entries:
        parts.append(
            f'<line x1="{_x(lo):.2f}" y1="{y:.1f}" x2="{_x(hi):.2f}" y2="{y:.1f}" '
            'stroke="#CFCBC0" stroke-width="3.5" stroke-linecap="round" />'
        )
    for src, score in entries:
        parts.append(_render_modality_marker(src, _x(score), y, score))

    parts.append(
        f'<rect x="564" y="10" width="66" height="24" rx="12" fill="{gap_bg}" stroke="{gap_border}" stroke-width="1" />'
        f'<text class="delta-badge" x="597" y="26" font-size="11" font-weight="700" fill="{gap_fg}" text-anchor="middle">&#916; {gap:.0f} pts</text>'
    )
    parts.append("</svg>")
    return Markup("".join(parts))


def render_sparkline_svg(series: TelemetryMetricSeries) -> Markup:
    w, h = 210.0, 64.0
    pad_x, pad_y = 6.0, 9.0
    pts = series.points
    if not pts:
        return Markup(
            f'<svg class="sparkline-svg" viewBox="0 0 {w:.0f} {h:.0f}" width="100%" height="{h:.0f}" role="img" aria-label="No data">'
            f'<line x1="{pad_x}" y1="{h / 2:.1f}" x2="{w - pad_x}" y2="{h / 2:.1f}" stroke="#E5E3DC" stroke-dasharray="3 3" /></svg>'
        )

    vals = [p.value for p in pts] + [series.baseline_mean]
    v_min = min(vals)
    v_max = max(vals)
    span = v_max - v_min
    if span < 1e-9:
        v_min -= 1.0
        v_max += 1.0
        span = 2.0

    def _xy(idx: int, value: float) -> tuple[float, float]:
        x = pad_x + (idx / max(len(pts) - 1, 1)) * (w - 2 * pad_x)
        y = (h - pad_y) - ((value - v_min) / span) * (h - 2 * pad_y)
        return x, y

    coords = [_xy(idx, p.value) for idx, p in enumerate(pts)]
    poly_str = " ".join(f"{x:.2f},{y:.2f}" for x, y in coords)
    area_str = (
        f"{coords[0][0]:.2f},{h - pad_y:.2f} "
        f"{poly_str} "
        f"{coords[-1][0]:.2f},{h - pad_y:.2f}"
    )
    _, base_y = _xy(0, series.baseline_mean)

    annotated_periods = {ann.period: ann for ann in series.annotations}
    grad_id = f"spark-grad-{_safe_svg_id(series.id)}"

    parts = [
        f'<svg class="sparkline-svg" viewBox="0 0 {w:.0f} {h:.0f}" width="100%" height="{h:.0f}" role="img" aria-label="{html.escape(series.label)} sparkline">',
        f'<defs><linearGradient id="{grad_id}" x1="0%" y1="0%" x2="0%" y2="100%">'
        '<stop offset="0%" stop-color="#0B4A77" stop-opacity="0.18" />'
        '<stop offset="100%" stop-color="#0B4A77" stop-opacity="0.01" />'
        "</linearGradient></defs>",
        f'<line x1="{pad_x:.1f}" y1="{base_y:.2f}" x2="{w - pad_x:.1f}" y2="{base_y:.2f}" stroke="#B8B4A8" stroke-width="1" stroke-dasharray="3 3" />',
        f'<polygon points="{area_str}" fill="url(#{grad_id})" />',
        f'<polyline points="{poly_str}" fill="none" stroke="#0B4A77" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" />',
    ]

    for idx, pt in enumerate(pts):
        if pt.period in annotated_periods:
            ax, ay = coords[idx]
            tip = html.escape(f"{pt.period}: {annotated_periods[pt.period].label}")
            parts.append(
                f'<circle cx="{ax:.2f}" cy="{ay:.2f}" r="3.6" fill="#FFFFFF" stroke="#8C5A2B" stroke-width="2"><title>{tip}</title></circle>'
            )

    last_x, last_y = coords[-1]
    parts.append(
        f'<circle cx="{last_x:.2f}" cy="{last_y:.2f}" r="3" fill="#0B4A77" />'
    )
    parts.append("</svg>")
    return Markup("".join(parts))


def collect_evidence_map(dossier: DossierDocument) -> dict[str, dict[str, Any]]:
    bundles: list[EvidenceBundle] = []
    for spec in dossier.core_spectrums:
        bundles.append(spec.evidence)
    for trait in dossier.ocean_profile:
        bundles.append(trait.evidence)
        for facet in trait.facets:
            bundles.append(facet.evidence)
    for delta in dossier.cross_source_deltas:
        bundles.append(delta.evidence)
    for series in dossier.telemetry_strip:
        bundles.append(series.evidence)
    for bullet in dossier.operating_manual.energy_recharge_triggers:
        bundles.append(bullet.evidence)
    for bullet in dossier.operating_manual.early_warning_signs:
        bundles.append(bullet.evidence)
    for bullet in dossier.operating_manual.high_leverage_environments:
        bundles.append(bullet.evidence)
    for exp in dossier.experiments:
        bundles.append(exp.evidence)
    for prompt in dossier.blind_spot_prompts:
        bundles.append(prompt.evidence)

    out: dict[str, dict[str, Any]] = {}
    for bundle in bundles:
        out[bundle.evidence_id] = bundle.model_dump()
    return out


def serialize_evidence_json(evidence_map: Mapping[str, Any]) -> Markup:
    encoded = json.dumps(evidence_map, ensure_ascii=False)
    safe = (
        encoded.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return Markup(safe)


def render_dossier_html(
    dossier: DossierDocument,
    *,
    entry_url_base: str | None = None,
    template_dir: Path | None = None,
) -> str:
    resolved_templates = template_dir if template_dir is not None else TEMPLATES_DIR
    env = Environment(
        loader=FileSystemLoader(str(resolved_templates)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("dossier.html")

    evidence_map = collect_evidence_map(dossier)
    source_bar_svg = render_source_breakdown_svg(dossier.header.source_breakdown)
    spectrum_axis_svg = render_spectrum_axis_svg()
    spectrum_svgs = {item.id: render_spectrum_svg(item) for item in dossier.core_spectrums}
    ocean_radar_svg = render_ocean_radar_svg(dossier.ocean_profile)
    ocean_bar_svgs = {
        trait.code: render_ocean_bar_svg(
            trait.score,
            min_score=trait.min_score,
            max_score=trait.max_score,
            height=8,
            fill="#0B4A77",
        )
        for trait in dossier.ocean_profile
    }
    facet_bar_svgs = {
        facet.id: render_ocean_bar_svg(facet.score, height=5, fill="#4E7A9B")
        for trait in dossier.ocean_profile
        for facet in trait.facets
    }
    dumbbell_axis_svg = render_dumbbell_axis_svg()
    dumbbell_svgs = {
        item.id: render_dumbbell_svg(item) for item in dossier.cross_source_deltas
    }
    sparkline_svgs = {
        series.id: render_sparkline_svg(series) for series in dossier.telemetry_strip
    }

    normalized_url_base = entry_url_base.rstrip("/") if entry_url_base else None

    return template.render(
        dossier=dossier,
        source_order=SOURCE_ORDER,
        source_labels=SOURCE_LABELS,
        source_colors=SOURCE_COLORS,
        confidence_labels=CONFIDENCE_LABELS,
        confidence_dots=CONFIDENCE_DOTS,
        stability_labels=STABILITY_LABELS,
        source_bar_svg=source_bar_svg,
        spectrum_axis_svg=spectrum_axis_svg,
        spectrum_svgs=spectrum_svgs,
        ocean_radar_svg=ocean_radar_svg,
        ocean_bar_svgs=ocean_bar_svgs,
        facet_bar_svgs=facet_bar_svgs,
        dumbbell_axis_svg=dumbbell_axis_svg,
        dumbbell_svgs=dumbbell_svgs,
        sparkline_svgs=sparkline_svgs,
        evidence_map=evidence_map,
        evidence_json=serialize_evidence_json(evidence_map),
        entry_url_base=normalized_url_base,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-render-dossier",
        description="Render the self-contained Psychological Dossier HTML infographic",
    )
    parser.add_argument("--input", type=Path, default=None, help="Path to unified dossier.json")
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=None,
        help="Directory containing meta_synthesis.json and *_report.json lens files",
    )
    parser.add_argument("--output", type=Path, default=None, help="Output HTML path")
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Render data/profile/sample_dossier.json preview fixture",
    )
    parser.add_argument(
        "--enrich-telemetry-from-db",
        action="store_true",
        help="Recompute the 5 zero-LLM behavioral telemetry sparklines from vault.db",
    )
    parser.add_argument("--db-path", type=Path, default=None, help="Override vault.db path")
    parser.add_argument(
        "--entry-url-base",
        type=str,
        default=None,
        help="Optional feedback reader URL base (e.g. http://127.0.0.1:8081) for clickable citations",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    profile_dir = (
        args.profile_dir if args.profile_dir is not None else settings.data_dir / "profile"
    )
    output_path = args.output if args.output is not None else profile_dir / "dossier.html"
    db_path = args.db_path if args.db_path is not None else settings.db_path

    if args.sample:
        sample_path = settings.data_dir / "profile" / "sample_dossier.json"
        if not sample_path.exists():
            sample_path = Path(__file__).resolve().parent.parent / "data" / "profile" / "sample_dossier.json"
        dossier = DossierDocument.model_validate_json(sample_path.read_text(encoding="utf-8"))
    elif args.input is not None:
        dossier = DossierDocument.model_validate_json(args.input.read_text(encoding="utf-8"))
    elif (profile_dir / "dossier.json").exists():
        dossier = DossierDocument.model_validate_json(
            (profile_dir / "dossier.json").read_text(encoding="utf-8")
        )
    elif (profile_dir / "meta_synthesis.json").exists() or list(profile_dir.glob("*_report.json")):
        dossier = assemble_dossier_from_profile_dir(profile_dir)
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / "dossier.json").write_text(
            dossier.model_dump_json(indent=2), encoding="utf-8"
        )
    else:
        raise SystemExit(
            f"No dossier.json or meta_synthesis.json found in {profile_dir}. "
            "Pass --sample to preview with sample_dossier.json or --input PATH."
        )

    if args.enrich_telemetry_from_db:
        if not db_path.exists():
            raise SystemExit(f"Database not found at {db_path}")
        dossier = enrich_dossier_from_db(dossier, db_path)

    rendered = render_dossier_html(dossier, entry_url_base=args.entry_url_base)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    print(f"Rendered dossier to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
