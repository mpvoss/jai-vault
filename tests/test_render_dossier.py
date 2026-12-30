from __future__ import annotations

import html
import json
import re
from pathlib import Path

from src.db import get_connection, insert_entry_if_new
from src.render_dossier import (
    DossierDocument,
    assemble_dossier_from_profile_dir,
    collect_evidence_map,
    main,
    render_dossier_html,
    render_dumbbell_svg,
    render_ocean_radar_svg,
    render_spectrum_svg,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_PATH = PROJECT_ROOT / "data" / "profile" / "sample_dossier.json"


def _load_sample() -> DossierDocument:
    return DossierDocument.model_validate_json(SAMPLE_PATH.read_text(encoding="utf-8"))


def test_sample_fixture_validation_and_full_render(tmp_path: Path) -> None:
    dossier = _load_sample()
    html_out = render_dossier_html(dossier)
    out_file = tmp_path / "dossier.html"
    out_file.write_text(html_out, encoding="utf-8")

    # Zero external network / CDN dependencies.
    lower = html_out.lower()
    assert "https://fonts." not in lower
    assert "cdn." not in lower
    assert "<script src=" not in lower
    assert '<link rel="stylesheet" href="http' not in lower

    # Editorial tokens, chapter nav, drawer controls, and print stylesheet present.
    assert "#FAFAF9" in html_out
    assert "#FFFFFF" in html_out
    assert "#0B4A77" in html_out
    assert "@media print" in html_out
    assert 'class="chapter-nav no-print"' in html_out
    assert 'id="drawer-prev-btn"' in html_out
    assert 'id="drawer-next-btn"' in html_out
    assert 'class="spectrum-axis-svg"' in html_out
    assert 'class="dumbbell-axis-svg"' in html_out
    assert "linearGradient" in html_out

    # Every evidence_id appears as a trigger and inside embedded JSON payload.
    evidence_map = collect_evidence_map(dossier)
    assert len(evidence_map) > 30
    for eid in evidence_map:
        assert f'data-evidence-id="{eid}"' in html_out

    m = re.search(
        r'<script id="dossier-evidence-data" type="application/json">(.*?)</script>',
        html_out,
        flags=re.DOTALL,
    )
    assert m is not None
    embedded = json.loads(m.group(1))
    assert set(embedded.keys()) == set(evidence_map.keys())


def test_svg_geometry_spectrum_dumbbell_and_ocean() -> None:
    dossier = _load_sample()

    # Spectrum SVG: neutral midpoint at x=320 and monotonic min <= mean <= max.
    spec = dossier.core_spectrums[0]
    spec_svg = str(render_spectrum_svg(spec))
    assert 'x1="320.00"' in spec_svg
    m_mean = re.search(r'<circle class="spectrum-mean" cx="([0-9.]+)"', spec_svg)
    m_band = re.search(
        r'<rect class="spectrum-range" x="([0-9.]+)" y="16" width="([0-9.]+)"', spec_svg
    )
    assert m_mean is not None and m_band is not None
    x_mean = float(m_mean.group(1))
    x_min = float(m_band.group(1))
    x_max = x_min + float(m_band.group(2))
    assert x_min <= x_mean <= x_max

    # Dumbbell SVG: 4 distinct modality marker classes + accurate delta badge.
    delta_item = dossier.cross_source_deltas[0]
    db_svg = str(render_dumbbell_svg(delta_item))
    assert "marker-journal" in db_svg
    assert "marker-therapy" in db_svg
    assert "marker-reflection" in db_svg
    assert "marker-book" in db_svg
    expected_gap = max(delta_item.scores_by_source.values()) - min(
        delta_item.scores_by_source.values()
    )
    assert f"&#916; {expected_gap:.0f} pts" in db_svg

    # OCEAN radar SVG + all 15 facet bars rendered.
    radar_svg = str(render_ocean_radar_svg(dossier.ocean_profile))
    m_poly = re.search(r'<polygon class="ocean-polygon" points="([^"]+)"', radar_svg)
    assert m_poly is not None
    vertices = m_poly.group(1).strip().split(" ")
    assert len(vertices) == 5

    full_html = render_dossier_html(dossier)
    facet_count = sum(len(t.facets) for t in dossier.ocean_profile)
    assert facet_count == 15
    assert full_html.count('class="facet-cell evidence-trigger"') == 15


def test_multi_lens_directory_merger_and_cli(tmp_path: Path) -> None:
    sample = _load_sample().model_dump()
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir(parents=True)

    meta = {
        "schema_version": "1.0",
        "header": sample["header"],
        "executive_thesis": sample["executive_thesis"],
        "operating_manual": sample["operating_manual"],
        "experiments": sample["experiments"],
        "blind_spot_prompts": sample["blind_spot_prompts"],
    }
    (profile_dir / "meta_synthesis.json").write_text(
        json.dumps(meta), encoding="utf-8"
    )

    # First lens contributes spectrums + OCEAN traits.
    psych_lens = {
        "core_spectrums": sample["core_spectrums"],
        "ocean_profile": sample["ocean_profile"],
    }
    (profile_dir / "psychometric_report.json").write_text(
        json.dumps(psych_lens), encoding="utf-8"
    )

    # Second lens contributes deltas, telemetry, AND a duplicate + new quote for spec-solitude-social.
    existing_quote = sample["core_spectrums"][0]["evidence"]["supporting_quotes"][0]
    new_quote = {
        "quote": "Distinct supplemental quote merged from cross-source lens.",
        "entry_id": 999,
        "source_type": "therapy",
        "entry_date": "2026-12-10",
        "context_note": "Supplemental lens corroboration.",
    }
    cross_lens = {
        "cross_source_deltas": sample["cross_source_deltas"],
        "telemetry_strip": sample["telemetry_strip"],
        "evidence": {
            "spec-solitude-social": {
                "evidence_id": "spec-solitude-social",
                "supporting_quotes": [existing_quote, new_quote],
            }
        },
    }
    (profile_dir / "cross_source_report.json").write_text(
        json.dumps(cross_lens), encoding="utf-8"
    )

    assembled = assemble_dossier_from_profile_dir(profile_dir)
    sol_quotes = assembled.core_spectrums[0].evidence.supporting_quotes
    # Original 2 + 1 new quote (duplicate skipped).
    assert len(sol_quotes) == 3
    assert any(q.entry_id == 999 for q in sol_quotes)

    out_html = profile_dir / "dossier.html"
    rc = main(["--profile-dir", str(profile_dir), "--output", str(out_html)])
    assert rc == 0
    assert out_html.exists()
    assert (profile_dir / "dossier.json").exists()
    assert "Distinct supplemental quote merged from cross-source lens." in out_html.read_text(
        encoding="utf-8"
    )


def test_xss_and_raw_script_escaping() -> None:
    dossier = _load_sample()
    payload = "</script><script>alert('xss')</script> and <3 -> <tag>"
    dossier.core_spectrums[0].interpretation = payload
    dossier.core_spectrums[0].evidence.supporting_quotes[0].quote = payload

    html_out = render_dossier_html(dossier)
    assert "<script>alert('xss')</script>" not in html_out
    assert "</script><script>alert" not in html_out
    assert r"\u003c/script\u003e" in html_out

    m = re.search(
        r'<script id="dossier-evidence-data" type="application/json">(.*?)</script>',
        html_out,
        flags=re.DOTALL,
    )
    assert m is not None
    parsed = json.loads(m.group(1))
    assert parsed["spec-solitude-social"]["supporting_quotes"][0]["quote"] == payload


def test_enrich_telemetry_from_db_cli(tmp_db: Path, tmp_path: Path) -> None:
    conn = get_connection(tmp_db)
    try:
        entries = [
            ("2025-01-10", "I always think everything must happen today and I never slow down.", 12, 0.17, 0.0, "present"),
            ("2025-04-12", "Maybe I will plan tomorrow carefully and probably take a walk.", 11, 0.09, 0.18, "future"),
            ("2025-07-20", "Yesterday I walked home and talked about what had happened.", 10, 0.10, 0.0, "past"),
        ]
        for idx, (edate, text, wc, ir, hd, tf) in enumerate(entries, start=1):
            insert_entry_if_new(
                conn,
                source_type="journal",
                source_file=f"journals/q{idx}.pdf",
                entry_date=edate,
                title=None,
                content=text,
                word_count=wc,
                pronoun_i_ratio=ir,
                hedge_density=hd,
                temporal_focus=tf,
            )
    finally:
        conn.close()

    out_html = tmp_path / "enriched.html"
    rc = main(
        [
            "--sample",
            "--enrich-telemetry-from-db",
            "--db-path",
            str(tmp_db),
            "--output",
            str(out_html),
        ]
    )
    assert rc == 0
    html_text = out_html.read_text(encoding="utf-8")
    assert html_text.count('class="sparkline-svg"') == 5
    assert "3 dated entries" in html_text
    assert "2025-Q1" in html_text
    assert "2025-Q3" in html_text


def test_profile_summary_rendered_and_optional() -> None:
    dossier = _load_sample()
    assert dossier.profile_summary is not None

    html_with_profile = render_dossier_html(dossier)
    assert 'id="profile-summary"' in html_with_profile
    assert 'href="#profile-summary"' in html_with_profile
    unescaped_html = html.unescape(html_with_profile)
    assert dossier.profile_summary.headline in unescaped_html
    assert "archetype-pill fit-primary" in html_with_profile
    assert "archetype-pill fit-secondary" in html_with_profile
    for para in dossier.profile_summary.paragraphs:
        assert para in unescaped_html
    assert dossier.profile_summary.evidence_basis.date_span in html_with_profile

    # Backwards compatibility when profile_summary is None
    without_profile = dossier.model_copy(update={"profile_summary": None})
    html_without_profile = render_dossier_html(without_profile)
    assert 'id="profile-summary"' not in html_without_profile
    assert 'href="#profile-summary"' not in html_without_profile
