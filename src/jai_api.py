from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.config import get_settings
from src.db import (
    VALID_CATEGORIES,
    VALID_LOOP_OUTCOMES,
    apply_feedback,
    get_connection,
    init_db,
)
from src.digest import _is_prior_year_on_this_day, _weighted_sample_without_replacement
from src.open_loops import get_open_loop_stats, list_open_loops, resolve_open_loop
from src.rag import (
    ChatRequest,
    RAGProviderError,
    get_chat_models_status,
    run_rag_chat,
)
from src.render_dossier import (
    SOURCE_ORDER,
    DossierDocument,
    assemble_dossier_from_profile_dir,
    compute_telemetry_series_from_db,
    enrich_dossier_from_db,
)
from src.setup_pipeline import (
    PipelineManager,
    build_scan_response,
    estimate_archive,
    probe_providers,
    save_config_and_scan,
)

_WILDCARD_HOSTS = frozenset({"", "0.0.0.0", "::"})
_YM_RE = re.compile(r"^\d{4}-\d{2}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FTS_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _safe_fts_query_fallback(raw_query: str) -> str | None:
    tokens = _FTS_TOKEN_RE.findall(raw_query)
    if not tokens:
        return None
    return " AND ".join(f'"{tok}"' for tok in tokens)


def _execute_fts_query(
    conn: sqlite3.Connection,
    sql: str,
    params: dict[str, Any],
    raw_query: str,
) -> list[sqlite3.Row]:
    query_params = dict(params)
    query_params["fts_query"] = raw_query.strip()
    try:
        return conn.execute(sql, query_params).fetchall()
    except sqlite3.OperationalError:
        fallback = _safe_fts_query_fallback(raw_query)
        if not fallback:
            return []
        query_params["fts_query"] = fallback
        try:
            return conn.execute(sql, query_params).fetchall()
        except sqlite3.OperationalError:
            return []


def _tag_matches(candidate_tag: str, filter_tag_lower: str) -> bool:
    cand_lower = candidate_tag.strip().lower()
    if not cand_lower:
        return False
    return (
        cand_lower == filter_tag_lower
        or cand_lower.startswith(f"{filter_tag_lower}/")
        or cand_lower.split("/")[-1] == filter_tag_lower
    )


def _filter_entry_ids_by_highlights(
    conn: sqlite3.Connection,
    entry_ids: list[int],
    cat_lower: str | None,
    tag_lower: str | None,
    entity_lower: str | None,
) -> set[int]:
    if not entry_ids or not (cat_lower or tag_lower or entity_lower):
        return set(entry_ids)

    matched: set[int] = set()
    chunk_size = 500
    for i in range(0, len(entry_ids), chunk_size):
        chunk = entry_ids[i : i + chunk_size]
        placeholders = ",".join("?" for _ in chunk)

        entry_tag_matched: set[int] = set()
        if tag_lower:
            e_rows = conn.execute(
                f"SELECT id, entry_tags_json FROM entries WHERE id IN ({placeholders})",
                chunk,
            ).fetchall()
            for er in e_rows:
                eid = int(er["id"])
                if any(_tag_matches(t, tag_lower) for t in _parse_json_list(er["entry_tags_json"])):
                    entry_tag_matched.add(eid)
                    if not (cat_lower or entity_lower):
                        matched.add(eid)

        rows = conn.execute(
            f"""
            SELECT entry_id, category, tags_json, entities_json
            FROM highlights
            WHERE muted = 0 AND entry_id IN ({placeholders})
            """,
            chunk,
        ).fetchall()
        for r in rows:
            eid = int(r["entry_id"])
            if eid in matched:
                continue
            if cat_lower and str(r["category"]).lower() != cat_lower:
                continue
            if tag_lower:
                hl_tags = _parse_json_list(r["tags_json"])
                if not (
                    eid in entry_tag_matched
                    or any(_tag_matches(t, tag_lower) for t in hl_tags)
                ):
                    continue
            if entity_lower and entity_lower not in [
                e.lower() for e in _parse_json_list(r["entities_json"])
            ]:
                continue
            matched.add(eid)
    return matched


def _build_date_where(
    norm_start: str | None,
    norm_stop: str | None,
    exact_date: str | None,
    include_undated: bool,
    params: dict[str, Any],
) -> str | None:
    if exact_date:
        params["exact_date"] = exact_date
        return "e.entry_date = :exact_date"
    if norm_start or norm_stop:
        date_conds: list[str] = []
        if norm_start:
            date_conds.append("e.entry_date >= :norm_start")
            params["norm_start"] = norm_start
        if norm_stop:
            date_conds.append("e.entry_date <= :norm_stop")
            params["norm_stop"] = norm_stop
        range_expr = " AND ".join(date_conds)
        if include_undated:
            return f"(({range_expr}) OR e.entry_date IS NULL)"
        return f"(e.entry_date IS NOT NULL AND {range_expr})"
    if not include_undated:
        return "e.entry_date IS NOT NULL"
    return None


def validate_bind_ip(host: str) -> str:
    stripped = host.strip()
    if stripped in _WILDCARD_HOSTS:
        raise ValueError(
            "Refusing to bind jai_api to wildcard address; set TAILSCALE_IP or use 127.0.0.1"
        )
    return stripped


def _parse_cors_origins(raw: str, tailscale_ip: str) -> list[str]:
    origins = [
        item.strip()
        for item in raw.split(",")
        if item.strip() and item.strip() != "*"
    ]
    if tailscale_ip and tailscale_ip not in ("127.0.0.1", "localhost"):
        ts_origin = f"http://{tailscale_ip}:5173"
        if ts_origin not in origins:
            origins.append(ts_origin)
    return origins


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x).strip() for x in parsed if str(x).strip()]


def _normalize_start(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if _YM_RE.match(v):
        return f"{v}-01"
    return v


def _normalize_stop(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if _YM_RE.match(v):
        return f"{v}-31"
    return v


def _to_quarter(date_or_ym: str) -> str:
    year = date_or_ym[:4]
    month = int(date_or_ym[5:7])
    q = (month - 1) // 3 + 1
    return f"{year}-Q{q}"


def _month_range(start_ym: str, stop_ym: str) -> list[str]:
    y1, m1 = int(start_ym[:4]), int(start_ym[5:7])
    y2, m2 = int(stop_ym[:4]), int(stop_ym[5:7])
    months: list[str] = []
    y, m = y1, m1
    while (y, m) <= (y2, m2):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def _serialize_highlight(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "quote": str(row["quote"]),
        "why_notable": row["why_notable"],
        "category": str(row["category"]),
        "tags": _parse_json_list(row["tags_json"]),
        "score": int(row["score"]),
        "boost_count": int(row["boost_count"]),
        "muted": int(row["muted"]),
        "valence": row["valence"],
        "energy": row["energy"],
        "emotions": _parse_json_list(row["emotions_json"]),
        "sarcasm_flag": int(row["sarcasm_flag"]),
        "locus_of_control": row["locus_of_control"],
        "entities": _parse_json_list(row["entities_json"]),
        "is_open_loop": int(row["is_open_loop"]),
    }


def _build_entry_summary(highlights: list[dict[str, Any]]) -> dict[str, Any]:
    active = [h for h in highlights if h["muted"] == 0]
    valences = [float(h["valence"]) for h in active if h["valence"] is not None]
    energies = [float(h["energy"]) for h in active if h["energy"] is not None]
    positives = [h for h in active if h["valence"] is not None and float(h["valence"]) > 0]
    negatives = [h for h in active if h["valence"] is not None and float(h["valence"]) < 0]

    top_pos = max(positives, key=lambda h: float(h["valence"]), default=None)
    top_neg = min(negatives, key=lambda h: float(h["valence"]), default=None)

    return {
        "highlight_count": len(active),
        "max_positive_valence": round(max((float(h["valence"]) for h in positives)), 3)
        if positives
        else None,
        "min_negative_valence": round(min((float(h["valence"]) for h in negatives)), 3)
        if negatives
        else None,
        "mean_valence": round(sum(valences) / len(valences), 3) if valences else None,
        "mean_energy": round(sum(energies) / len(energies), 2) if energies else None,
        "top_positive_quote": top_pos["quote"] if top_pos else None,
        "top_negative_quote": top_neg["quote"] if top_neg else None,
    }


def _fetch_entry_with_highlights(
    conn: sqlite3.Connection, entry_row: sqlite3.Row
) -> dict[str, Any]:
    entry_id = int(entry_row["id"])
    h_rows = conn.execute(
        "SELECT * FROM highlights WHERE entry_id = ? ORDER BY id ASC",
        (entry_id,),
    ).fetchall()
    highlights = [_serialize_highlight(r) for r in h_rows]
    entry_keys = entry_row.keys()
    return {
        "id": entry_id,
        "source_type": str(entry_row["source_type"]),
        "source_file": str(entry_row["source_file"]),
        "entry_date": entry_row["entry_date"],
        "entry_year_month": entry_row["entry_year_month"],
        "title": entry_row["title"],
        "content": str(entry_row["content"]),
        "word_count": entry_row["word_count"],
        "pronoun_i_ratio": entry_row["pronoun_i_ratio"],
        "hedge_density": entry_row["hedge_density"],
        "temporal_focus": entry_row["temporal_focus"],
        "entry_tags": _parse_json_list(entry_row["entry_tags_json"])
        if "entry_tags_json" in entry_keys
        else [],
        "entry_links": _parse_json_list(entry_row["entry_links_json"])
        if "entry_links_json" in entry_keys
        else [],
        "summary": _build_entry_summary(highlights),
        "highlights": highlights,
    }


def _get_latest_embedding_info(conn: sqlite3.Connection) -> tuple[int, str] | None:
    row = conn.execute(
        """
        SELECT id, model_name
        FROM embeddings
        WHERE target_type = 'highlight'
        ORDER BY id DESC
        LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None
    return int(row["id"]), str(row["model_name"])


class SetupConfigRequest(BaseModel):
    default_unmatched: str = "reflection"
    folder_overrides: dict[str, str] = Field(default_factory=dict)


class SetupPipelineStartRequest(BaseModel):
    stages: list[str] = Field(
        default_factory=lambda: ["ingest", "preprocess", "embed", "profile"]
    )
    max_workers: int = Field(default=4, ge=1, le=32)
    force_profile: bool = False


def create_jai_app(
    db_path: Path | None = None,
    profile_dir: Path | None = None,
    *,
    raw_dir: Path | None = None,
    frontend_dist_dir: Path | None = None,
    pipeline_manager: PipelineManager | None = None,
    provider_tester: Callable[[], dict[str, Any]] | None = None,
) -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="JAI Longitudinal Analytics API")

    cors_origins = _parse_cors_origins(settings.jai_cors_origins, settings.tailscale_ip)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    lifemap_cache: dict[tuple[int, str], list[dict[str, Any]]] = {}

    def _resolve_db_path() -> Path:
        return Path(db_path) if db_path is not None else get_settings().db_path

    def _resolve_raw_dir() -> Path:
        return Path(raw_dir) if raw_dir is not None else get_settings().raw_dir

    def _resolve_profile_dir() -> Path:
        if profile_dir is not None:
            return Path(profile_dir)
        if db_path is not None:
            return Path(db_path).parent / "profile"
        return get_settings().data_dir / "profile"

    def _resolve_config_path() -> Path:
        return _resolve_db_path().parent / "ingest_config.json"

    def _ensure_db_initialized() -> None:
        resolved = _resolve_db_path()
        if not resolved.exists():
            init_db(resolved)

    _ensure_db_initialized()

    manager = pipeline_manager or PipelineManager(
        db_path_fn=_resolve_db_path,
        profile_dir_fn=_resolve_profile_dir,
        raw_dir_fn=_resolve_raw_dir,
    )

    def _ro_conn() -> sqlite3.Connection:
        _ensure_db_initialized()
        return get_connection(_resolve_db_path(), read_only=True)

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        conn = _ro_conn()
        try:
            entry_count = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
            highlight_count = int(conn.execute("SELECT COUNT(*) FROM highlights").fetchone()[0])
            emb_count = int(conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0])
        finally:
            conn.close()
        return {
            "status": "ok",
            "entry_count": entry_count,
            "highlight_count": highlight_count,
            "has_embeddings": emb_count > 0,
        }

    @app.get("/api/meta")
    def api_meta() -> dict[str, Any]:
        conn = _ro_conn()
        try:
            months = [
                str(r["entry_year_month"])
                for r in conn.execute(
                    "SELECT DISTINCT entry_year_month FROM entries "
                    "WHERE entry_year_month IS NOT NULL ORDER BY entry_year_month ASC"
                ).fetchall()
            ]
            bounds = conn.execute(
                "SELECT MIN(entry_date) AS min_d, MAX(entry_date) AS max_d "
                "FROM entries WHERE entry_date IS NOT NULL"
            ).fetchone()
            source_counts = {"journal": 0, "therapy": 0, "book": 0, "reflection": 0}
            for r in conn.execute(
                "SELECT source_type, COUNT(*) AS cnt FROM entries GROUP BY source_type"
            ).fetchall():
                source_counts[str(r["source_type"])] = int(r["cnt"])

            tag_counter: Counter[str] = Counter()
            entity_counter: Counter[str] = Counter()
            hl_tags_by_entry: dict[int, set[str]] = defaultdict(set)
            for r in conn.execute(
                "SELECT entry_id, tags_json, entities_json FROM highlights WHERE muted = 0"
            ).fetchall():
                eid = int(r["entry_id"])
                for t in _parse_json_list(r["tags_json"]):
                    tl = t.lower()
                    tag_counter[tl] += 1
                    hl_tags_by_entry[eid].add(tl)
                for ent in _parse_json_list(r["entities_json"]):
                    entity_counter[ent] += 1
            for er in conn.execute(
                "SELECT id, entry_tags_json FROM entries WHERE entry_tags_json != '[]'"
            ).fetchall():
                eid = int(er["id"])
                seen_on_entry = hl_tags_by_entry.get(eid, set())
                for t in _parse_json_list(er["entry_tags_json"]):
                    tl = t.lower()
                    if tl not in seen_on_entry:
                        tag_counter[tl] += 1
        finally:
            conn.close()

        return {
            "months": months,
            "min_date": bounds["min_d"] if bounds else None,
            "max_date": bounds["max_d"] if bounds else None,
            "source_counts": source_counts,
            "categories": list(VALID_CATEGORIES),
            "top_tags": [
                {"name": name, "count": cnt} for name, cnt in tag_counter.most_common(30)
            ],
            "top_entities": [
                {"name": name, "count": cnt} for name, cnt in entity_counter.most_common(30)
            ],
        }

    @app.get("/api/entries")
    def api_entries(
        start: str | None = None,
        stop: str | None = None,
        entry_date: str | None = None,
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
        include_undated: bool = False,
        category: str | None = None,
        tag: str | None = None,
        entity: str | None = None,
        q: str | None = None,
        limit: int = Query(default=500, ge=1, le=2000),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        norm_start = _normalize_start(start)
        norm_stop = _normalize_stop(stop)
        exact_date = entry_date.strip() if entry_date and _ISO_DATE_RE.match(entry_date.strip()) else None
        eff_include_undated = False if exact_date else (include_undated or (source_type in ("book", "reflection")))
        clean_q = q.strip() if q and q.strip() else None

        cat_lower = category.strip().lower() if category and category.strip() else None
        tag_lower = tag.strip().lower() if tag and tag.strip() else None
        entity_lower = entity.strip().lower() if entity and entity.strip() else None
        need_highlight_filter = bool(cat_lower or tag_lower or entity_lower)

        # Base query without source_type filter so we can compute accurate source_counts
        base_where: list[str] = []
        base_params: dict[str, Any] = {}
        date_expr = _build_date_where(
            norm_start,
            norm_stop,
            exact_date,
            include_undated=False if exact_date else True,
            params=base_params,
        )
        if date_expr:
            base_where.append(date_expr)

        join_fts = ""
        if clean_q:
            join_fts = "JOIN entries_fts f ON f.rowid = e.id"
            base_where.append("entries_fts MATCH :fts_query")

        base_where_sql = f"WHERE {' AND '.join(base_where)}" if base_where else ""

        conn = _ro_conn()
        try:
            sql = f"""
                SELECT e.id, e.source_type, e.entry_date
                FROM entries e
                {join_fts}
                {base_where_sql}
                ORDER BY COALESCE(e.entry_date, '0000-00-00') DESC, e.id DESC
            """
            if clean_q:
                candidate_rows = _execute_fts_query(conn, sql, base_params, clean_q)
            else:
                candidate_rows = conn.execute(sql, base_params).fetchall()

            if need_highlight_filter and candidate_rows:
                valid_ids = _filter_entry_ids_by_highlights(
                    conn,
                    [int(r["id"]) for r in candidate_rows],
                    cat_lower,
                    tag_lower,
                    entity_lower,
                )
                candidate_rows = [r for r in candidate_rows if int(r["id"]) in valid_ids]

            source_counts = {"journal": 0, "therapy": 0, "book": 0, "reflection": 0}
            filtered_ids: list[int] = []
            for r in candidate_rows:
                st = str(r["source_type"])
                is_dated = r["entry_date"] is not None
                # Count undated rows for book/reflection (and for journal/therapy only if explicitly included)
                include_in_count = is_dated or (st in ("book", "reflection") and not exact_date) or (include_undated and not exact_date)
                if include_in_count and st in source_counts:
                    source_counts[st] += 1

                if source_type != "all" and st != source_type:
                    continue
                if not is_dated and not eff_include_undated:
                    continue
                filtered_ids.append(int(r["id"]))

            total = len(filtered_ids)
            page_ids = filtered_ids[offset : offset + limit]
            matched_items: list[dict[str, Any]] = []
            if page_ids:
                placeholders = ",".join("?" for _ in page_ids)
                entry_rows = conn.execute(
                    f"SELECT * FROM entries WHERE id IN ({placeholders})",
                    page_ids,
                ).fetchall()
                by_id = {int(r["id"]): r for r in entry_rows}
                for eid in page_ids:
                    row = by_id.get(eid)
                    if row is not None:
                        matched_items.append(_fetch_entry_with_highlights(conn, row))
        finally:
            conn.close()

        return {
            "total": total,
            "items": matched_items,
            "source_counts": source_counts,
        }

    @app.get("/api/entries/random")
    def api_random_entry(
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
    ) -> dict[str, Any]:
        conn = _ro_conn()
        try:
            if source_type == "all":
                row = conn.execute(
                    "SELECT * FROM entries ORDER BY RANDOM() LIMIT 1"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM entries WHERE source_type = ? ORDER BY RANDOM() LIMIT 1",
                    (source_type,),
                ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="No entries found")
            return _fetch_entry_with_highlights(conn, row)
        finally:
            conn.close()

    @app.get("/api/entries/{entry_id}")
    def api_get_entry(entry_id: int) -> dict[str, Any]:
        conn = _ro_conn()
        try:
            row = conn.execute(
                "SELECT * FROM entries WHERE id = ?",
                (entry_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Entry not found")
            return _fetch_entry_with_highlights(conn, row)
        finally:
            conn.close()

    @app.get("/api/analytics/timeline")
    def api_analytics_timeline(
        start: str | None = None,
        stop: str | None = None,
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "journal",
        bucket: Literal["month", "quarter", "entry"] = "month",
        discount_sarcasm: bool = False,
    ) -> list[dict[str, Any]]:
        norm_start = _normalize_start(start)
        norm_stop = _normalize_stop(stop)

        where = ["e.entry_date IS NOT NULL"]
        params: dict[str, Any] = {}
        if source_type != "all":
            where.append("e.source_type = :source_type")
            params["source_type"] = source_type
        if norm_start:
            where.append("e.entry_date >= :norm_start")
            params["norm_start"] = norm_start
        if norm_stop:
            where.append("e.entry_date <= :norm_stop")
            params["norm_stop"] = norm_stop

        def _period_key(entry_date: str) -> str:
            if bucket == "entry":
                return entry_date
            if bucket == "quarter":
                return _to_quarter(entry_date)
            return entry_date[:7]

        conn = _ro_conn()
        try:
            entries = conn.execute(
                f"SELECT id, entry_date, word_count, pronoun_i_ratio, hedge_density, temporal_focus "
                f"FROM entries e WHERE {' AND '.join(where)} ORDER BY e.entry_date ASC",
                params,
            ).fetchall()

            entry_buckets: dict[str, list[sqlite3.Row]] = defaultdict(list)
            entry_to_period: dict[int, str] = {}
            for e in entries:
                period = _period_key(str(e["entry_date"]))
                entry_buckets[period].append(e)
                entry_to_period[int(e["id"])] = period

            if not entry_to_period:
                return []

            placeholders = ",".join("?" for _ in entry_to_period)
            h_rows = conn.execute(
                f"SELECT entry_id, quote, valence, energy, sarcasm_flag "
                f"FROM highlights WHERE muted = 0 AND entry_id IN ({placeholders})",
                list(entry_to_period.keys()),
            ).fetchall()

            h_buckets: dict[str, list[sqlite3.Row]] = defaultdict(list)
            for h in h_rows:
                h_buckets[entry_to_period[int(h["entry_id"])]].append(h)
        finally:
            conn.close()

        results: list[dict[str, Any]] = []
        for period in sorted(entry_buckets.keys()):
            e_list = entry_buckets[period]
            h_list = h_buckets.get(period, [])

            pos_items = [h for h in h_list if h["valence"] is not None and float(h["valence"]) > 0]
            neg_items = [
                h
                for h in h_list
                if h["valence"] is not None
                and float(h["valence"]) < 0
                and not (discount_sarcasm and int(h["sarcasm_flag"]) == 1)
            ]
            energies = [float(h["energy"]) for h in h_list if h["energy"] is not None]

            pos_val = (
                sum(float(h["valence"]) for h in pos_items) / len(pos_items)
                if pos_items
                else 0.0
            )
            neg_val = (
                sum(float(h["valence"]) for h in neg_items) / len(neg_items)
                if neg_items
                else 0.0
            )
            top_pos = max(pos_items, key=lambda h: float(h["valence"]), default=None)
            top_neg = min(neg_items, key=lambda h: float(h["valence"]), default=None)

            total_words = sum(int(e["word_count"]) for e in e_list if e["word_count"] is not None)
            pronouns = [float(e["pronoun_i_ratio"]) for e in e_list if e["pronoun_i_ratio"] is not None]
            hedges = [float(e["hedge_density"]) for e in e_list if e["hedge_density"] is not None]
            tf_counts = {"past": 0, "present": 0, "future": 0, "mixed": 0}
            for e in e_list:
                tf = e["temporal_focus"]
                if tf in tf_counts:
                    tf_counts[str(tf)] += 1

            results.append(
                {
                    "period": period,
                    "positive_valence": round(pos_val, 3),
                    "positive_score_10": round(pos_val * 10.0, 2),
                    "negative_valence": round(neg_val, 3),
                    "negative_score_10": round(neg_val * 10.0, 2),
                    "mean_energy": round(sum(energies) / len(energies), 2) if energies else None,
                    "top_positive_quote": str(top_pos["quote"]) if top_pos else None,
                    "top_negative_quote": str(top_neg["quote"]) if top_neg else None,
                    "entry_count": len(e_list),
                    "total_words": total_words,
                    "mean_pronoun_i_ratio": round(sum(pronouns) / len(pronouns), 4)
                    if pronouns
                    else None,
                    "mean_hedge_density": round(sum(hedges) / len(hedges), 4) if hedges else None,
                    "temporal_focus": tf_counts,
                }
            )
        return results

    @app.get("/api/analytics/factors")
    def api_analytics_factors(
        start: str | None = None,
        stop: str | None = None,
        entry_date: str | None = None,
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
        dimension: Literal["tag", "category", "emotion"] = "tag",
        discount_sarcasm: bool = False,
        q: str | None = None,
        category: str | None = None,
        tag: str | None = None,
        entity: str | None = None,
        top_n: int = Query(default=8, ge=1, le=50),
    ) -> dict[str, Any]:
        norm_start = _normalize_start(start)
        norm_stop = _normalize_stop(stop)
        exact_date = entry_date.strip() if entry_date and _ISO_DATE_RE.match(entry_date.strip()) else None
        clean_q = q.strip() if q and q.strip() else None
        cat_lower = category.strip().lower() if category and category.strip() else None
        tag_lower = tag.strip().lower() if tag and tag.strip() else None
        entity_lower = entity.strip().lower() if entity and entity.strip() else None
        need_highlight_filter = bool(cat_lower or tag_lower or entity_lower)

        entry_where: list[str] = []
        entry_params: dict[str, Any] = {}
        if source_type != "all":
            entry_where.append("e.source_type = :source_type")
            entry_params["source_type"] = source_type

        if exact_date:
            entry_where.append("e.entry_date = :exact_date")
            entry_params["exact_date"] = exact_date
        elif source_type not in ("book", "reflection") and (norm_start or norm_stop):
            date_expr = _build_date_where(
                norm_start,
                norm_stop,
                exact_date=None,
                include_undated=(source_type == "all"),
                params=entry_params,
            )
            if date_expr:
                entry_where.append(date_expr)

        join_fts = ""
        if clean_q:
            join_fts = "JOIN entries_fts f ON f.rowid = e.id"
            entry_where.append("entries_fts MATCH :fts_query")

        entry_where_sql = f"WHERE {' AND '.join(entry_where)}" if entry_where else ""

        conn = _ro_conn()
        try:
            if clean_q or need_highlight_filter:
                sql = f"SELECT e.id FROM entries e {join_fts} {entry_where_sql}"
                if clean_q:
                    id_rows = _execute_fts_query(conn, sql, entry_params, clean_q)
                else:
                    id_rows = conn.execute(sql, entry_params).fetchall()
                entry_ids = [int(r["id"]) for r in id_rows]
                if need_highlight_filter and entry_ids:
                    matched_set = _filter_entry_ids_by_highlights(
                        conn, entry_ids, cat_lower, tag_lower, entity_lower
                    )
                    entry_ids = [eid for eid in entry_ids if eid in matched_set]
                if not entry_ids:
                    return {"positive": [], "negative": []}

                rows: list[sqlite3.Row] = []
                chunk_size = 500
                for i in range(0, len(entry_ids), chunk_size):
                    chunk = entry_ids[i : i + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    rows.extend(
                        conn.execute(
                            f"""
                            SELECT h.category, h.tags_json, h.emotions_json, h.score, h.valence, h.sarcasm_flag
                            FROM highlights h
                            WHERE h.muted = 0 AND h.valence IS NOT NULL AND h.entry_id IN ({placeholders})
                            """,
                            chunk,
                        ).fetchall()
                    )
            else:
                where = ["h.muted = 0", "h.valence IS NOT NULL", *entry_where]
                rows = conn.execute(
                    f"""
                    SELECT h.category, h.tags_json, h.emotions_json, h.score, h.valence, h.sarcasm_flag
                    FROM highlights h
                    JOIN entries e ON e.id = h.entry_id
                    WHERE {' AND '.join(where)}
                    """,
                    entry_params,
                ).fetchall()
        finally:
            conn.close()

        pos_weights: dict[str, float] = defaultdict(float)
        pos_counts: Counter[str] = Counter()
        neg_weights: dict[str, float] = defaultdict(float)
        neg_counts: Counter[str] = Counter()

        for r in rows:
            valence = float(r["valence"])
            score = int(r["score"])
            if valence == 0.0:
                continue
            if valence < 0 and discount_sarcasm and int(r["sarcasm_flag"]) == 1:
                continue

            if dimension == "category":
                labels = [str(r["category"]).lower()]
            elif dimension == "emotion":
                labels = [x.lower() for x in _parse_json_list(r["emotions_json"])]
            else:
                labels = [x.lower() for x in _parse_json_list(r["tags_json"])]

            weight = abs(valence) * score
            for lbl in labels:
                if valence > 0:
                    pos_weights[lbl] += weight
                    pos_counts[lbl] += 1
                else:
                    neg_weights[lbl] += weight
                    neg_counts[lbl] += 1

        positive = [
            {"name": name, "value": round(val, 2), "count": pos_counts[name]}
            for name, val in sorted(pos_weights.items(), key=lambda kv: -kv[1])[:top_n]
        ]
        negative = [
            {"name": name, "value": round(val, 2), "count": neg_counts[name]}
            for name, val in sorted(neg_weights.items(), key=lambda kv: -kv[1])[:top_n]
        ]
        return {"positive": positive, "negative": negative}

    @app.get("/api/analytics/entities")
    def api_analytics_entities(
        start: str | None = None,
        stop: str | None = None,
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
        top_n: int = Query(default=12, ge=1, le=50),
        discount_sarcasm: bool = False,
    ) -> list[dict[str, Any]]:
        norm_start = _normalize_start(start)
        norm_stop = _normalize_stop(stop)

        where = ["h.muted = 0", "h.entities_json IS NOT NULL", "e.entry_year_month IS NOT NULL"]
        params: dict[str, Any] = {}
        if source_type != "all":
            where.append("e.source_type = :source_type")
            params["source_type"] = source_type
        if norm_start:
            where.append("e.entry_date >= :norm_start")
            params["norm_start"] = norm_start
        if norm_stop:
            where.append("e.entry_date <= :norm_stop")
            params["norm_stop"] = norm_stop

        conn = _ro_conn()
        try:
            rows = conn.execute(
                f"""
                SELECT e.entry_year_month, h.entities_json, h.valence, h.sarcasm_flag, h.quote
                FROM highlights h
                JOIN entries e ON e.id = h.entry_id
                WHERE {' AND '.join(where)}
                ORDER BY e.entry_year_month ASC, h.id ASC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        if not rows:
            return []

        mention_counts: Counter[str] = Counter()
        by_entity_month: dict[str, dict[str, list[tuple[float | None, str]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        observed_months: list[str] = []

        for r in rows:
            ym = str(r["entry_year_month"])
            observed_months.append(ym)
            raw_val = r["valence"]
            val: float | None = float(raw_val) if raw_val is not None else None
            if val is not None and val < 0 and discount_sarcasm and int(r["sarcasm_flag"]) == 1:
                val = 0.0
            quote = str(r["quote"])

            for ent in _parse_json_list(r["entities_json"]):
                mention_counts[ent] += 1
                by_entity_month[ent][ym].append((val, quote))

        start_ym = start[:7] if start and len(start) >= 7 else min(observed_months)
        stop_ym = stop[:7] if stop and len(stop) >= 7 else max(observed_months)
        months = _month_range(start_ym, stop_ym)

        results: list[dict[str, Any]] = []
        for name, total_mentions in mention_counts.most_common(top_n):
            month_map = by_entity_month[name]
            history: list[dict[str, Any]] = []
            net_valence = 0.0
            for idx, ym in enumerate(months, start=1):
                items = month_map.get(ym, [])
                if not items:
                    history.append(
                        {
                            "date": ym,
                            "index": idx,
                            "value": None,
                            "mentions": 0,
                            "sample_quote": None,
                        }
                    )
                else:
                    vals = [v for v, _ in items if v is not None]
                    month_val = sum(vals) if vals else 0.0
                    net_valence += month_val
                    history.append(
                        {
                            "date": ym,
                            "index": idx,
                            "value": round(month_val, 3),
                            "mentions": len(items),
                            "sample_quote": items[0][1],
                        }
                    )

            results.append(
                {
                    "name": name,
                    "total_mentions": int(total_mentions),
                    "net_valence": round(net_valence, 3),
                    "history": history,
                }
            )
        return results

    @app.get("/api/analytics/heatmap")
    def api_analytics_heatmap(
        year: int | None = None,
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "journal",
        q: str | None = None,
        category: str | None = None,
        tag: str | None = None,
        entity: str | None = None,
    ) -> dict[str, Any]:
        where = ["e.entry_date IS NOT NULL"]
        params: dict[str, Any] = {}
        if source_type != "all":
            where.append("e.source_type = :source_type")
            params["source_type"] = source_type

        clean_q = q.strip() if q and q.strip() else None
        cat_lower = category.strip().lower() if category and category.strip() else None
        tag_lower = tag.strip().lower() if tag and tag.strip() else None
        entity_lower = entity.strip().lower() if entity and entity.strip() else None
        need_highlight_filter = bool(cat_lower or tag_lower or entity_lower)
        filter_active = bool(clean_q or need_highlight_filter)

        conn = _ro_conn()
        try:
            years_rows = conn.execute(
                f"SELECT DISTINCT SUBSTR(e.entry_date, 1, 4) AS yr "
                f"FROM entries e WHERE {' AND '.join(where)} ORDER BY yr ASC",
                params,
            ).fetchall()
            years = [int(r["yr"]) for r in years_rows if r["yr"] and str(r["yr"]).isdigit()]

            matched_entry_ids: set[int] | None = None
            matching_year_counts: dict[str, int] = {}
            if filter_active:
                match_where = list(where)
                match_params = dict(params)
                join_fts = ""
                if clean_q:
                    join_fts = "JOIN entries_fts f ON f.rowid = e.id"
                    match_where.append("entries_fts MATCH :fts_query")
                m_sql = (
                    f"SELECT e.id, SUBSTR(e.entry_date, 1, 4) AS yr "
                    f"FROM entries e {join_fts} WHERE {' AND '.join(match_where)}"
                )
                if clean_q:
                    m_rows = _execute_fts_query(conn, m_sql, match_params, clean_q)
                else:
                    m_rows = conn.execute(m_sql, match_params).fetchall()

                m_ids = [int(r["id"]) for r in m_rows]
                if need_highlight_filter and m_ids:
                    matched_entry_ids = _filter_entry_ids_by_highlights(
                        conn, m_ids, cat_lower, tag_lower, entity_lower
                    )
                else:
                    matched_entry_ids = set(m_ids)

                yr_counter: Counter[str] = Counter()
                for r in m_rows:
                    if int(r["id"]) in matched_entry_ids and r["yr"]:
                        yr_counter[str(r["yr"])] += 1
                matching_year_counts = dict(yr_counter)

            day_where = list(where)
            day_params = dict(params)
            if year is not None:
                day_where.append("e.entry_date LIKE :year_prefix")
                day_params["year_prefix"] = f"{year:04d}-%"

            entries = conn.execute(
                f"SELECT id, entry_date, word_count FROM entries e "
                f"WHERE {' AND '.join(day_where)} ORDER BY e.entry_date ASC",
                day_params,
            ).fetchall()

            entry_to_date = {int(e["id"]): str(e["entry_date"]) for e in entries}
            day_entry_count: Counter[str] = Counter()
            day_word_count: Counter[str] = Counter()
            day_match_entry_count: Counter[str] = Counter()
            day_match_word_count: Counter[str] = Counter()
            for e in entries:
                eid = int(e["id"])
                d = str(e["entry_date"])
                wc = int(e["word_count"] or 0)
                day_entry_count[d] += 1
                day_word_count[d] += wc
                if matched_entry_ids is None or eid in matched_entry_ids:
                    day_match_entry_count[d] += 1
                    day_match_word_count[d] += wc

            day_hl_count: Counter[str] = Counter()
            day_valences: dict[str, list[float]] = defaultdict(list)
            day_energies: dict[str, list[float]] = defaultdict(list)

            if entry_to_date:
                all_ids = list(entry_to_date.keys())
                chunk_size = 500
                for i in range(0, len(all_ids), chunk_size):
                    chunk = all_ids[i : i + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    h_rows = conn.execute(
                        f"SELECT entry_id, valence, energy FROM highlights "
                        f"WHERE muted = 0 AND entry_id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                    for h in h_rows:
                        d = entry_to_date[int(h["entry_id"])]
                        day_hl_count[d] += 1
                        if h["valence"] is not None:
                            day_valences[d].append(float(h["valence"]))
                        if h["energy"] is not None:
                            day_energies[d].append(float(h["energy"]))
        finally:
            conn.close()

        days = []
        matching_entries = 0
        matching_days = 0
        for d in sorted(day_entry_count.keys()):
            vals = day_valences.get(d, [])
            engs = day_energies.get(d, [])
            m_ec = day_match_entry_count[d]
            m_wc = day_match_word_count[d]
            if m_ec > 0:
                matching_entries += m_ec
                matching_days += 1
            days.append(
                {
                    "date": d,
                    "entry_count": day_entry_count[d],
                    "word_count": day_word_count[d],
                    "highlight_count": day_hl_count[d],
                    "mean_valence": round(sum(vals) / len(vals), 3) if vals else None,
                    "mean_energy": round(sum(engs) / len(engs), 2) if engs else None,
                    "match_entry_count": m_ec,
                    "match_word_count": m_wc,
                }
            )
        return {
            "years": years,
            "days": days,
            "filter_active": filter_active,
            "matching_entries": matching_entries,
            "matching_days": matching_days,
            "matching_year_counts": matching_year_counts,
        }

    @app.get("/api/analytics/psychology")
    def api_analytics_psychology(
        start: str | None = None,
        stop: str | None = None,
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
        bucket: Literal["quarter", "month"] = "quarter",
    ) -> dict[str, Any]:
        norm_start = _normalize_start(start)
        norm_stop = _normalize_stop(stop)

        where = ["h.muted = 0", "e.entry_date IS NOT NULL"]
        params: dict[str, Any] = {}
        if source_type != "all":
            where.append("e.source_type = :source_type")
            params["source_type"] = source_type
        if norm_start:
            where.append("e.entry_date >= :norm_start")
            params["norm_start"] = norm_start
        if norm_stop:
            where.append("e.entry_date <= :norm_stop")
            params["norm_stop"] = norm_stop

        conn = _ro_conn()
        try:
            rows = conn.execute(
                f"""
                SELECT e.entry_date, h.locus_of_control, h.emotions_json
                FROM highlights h
                JOIN entries e ON e.id = h.entry_id
                WHERE {' AND '.join(where)}
                ORDER BY e.entry_date ASC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        locus_by_period: dict[str, dict[str, int]] = defaultdict(
            lambda: {"internal": 0, "external": 0, "mixed": 0}
        )
        emotion_totals: Counter[str] = Counter()
        emotion_by_period: dict[str, Counter[str]] = defaultdict(Counter)
        periods: set[str] = set()

        for r in rows:
            d = str(r["entry_date"])
            period = _to_quarter(d) if bucket == "quarter" else d[:7]
            periods.add(period)

            locus = r["locus_of_control"]
            if locus in ("internal", "external", "mixed"):
                locus_by_period[period][str(locus)] += 1

            for emo in _parse_json_list(r["emotions_json"]):
                emo_l = emo.lower()
                emotion_totals[emo_l] += 1
                emotion_by_period[period][emo_l] += 1

        top_emotions = [name for name, _ in emotion_totals.most_common(6)]
        top_set = set(top_emotions)

        sorted_periods = sorted(periods)
        locus_series = [
            {"period": p, **locus_by_period[p]} for p in sorted_periods
        ]

        emotion_series: list[dict[str, Any]] = []
        for p in sorted_periods:
            entry: dict[str, Any] = {"period": p}
            counts = emotion_by_period[p]
            for emo in top_emotions:
                entry[emo] = counts.get(emo, 0)
            entry["other"] = sum(cnt for emo, cnt in counts.items() if emo not in top_set)
            emotion_series.append(entry)

        return {
            "locus_series": locus_series,
            "top_emotions": top_emotions,
            "emotion_series": emotion_series,
        }

    @app.get("/api/analytics/lifemap")
    def api_analytics_lifemap(
        source_type: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
        category: str | None = None,
        tag: str | None = None,
        entity: str | None = None,
    ) -> dict[str, Any]:
        conn = _ro_conn()
        try:
            info = _get_latest_embedding_info(conn)
            if info is None:
                return {"available": False, "model_name": None, "items": []}

            cache_key = info
            try:
                from src.embeddings import compute_lifemap_2d
            except ImportError:
                return {"available": False, "model_name": None, "items": []}

            if cache_key not in lifemap_cache:
                lifemap_cache.clear()
                lifemap_cache[cache_key] = compute_lifemap_2d(conn, model_name=info[1])
            items = lifemap_cache[cache_key]
        finally:
            conn.close()

        cat_l = category.strip().lower() if category else None
        tag_l = tag.strip().lower() if tag else None
        ent_l = entity.strip().lower() if entity else None

        filtered = []
        for item in items:
            if source_type != "all" and item["source_type"] != source_type:
                continue
            if cat_l and item["category"].lower() != cat_l:
                continue
            if tag_l and tag_l not in [t.lower() for t in item["tags"]]:
                continue
            if ent_l and ent_l not in [e.lower() for e in item["entities"]]:
                continue
            filtered.append(item)

        return {"available": True, "model_name": info[1], "items": filtered}

    @app.get("/api/analytics/recurring-loops")
    def api_analytics_recurring_loops(
        min_similarity: float = 0.80,
        min_gap_days: int = 180,
        max_gap_days: int = 730,
        tag: str | None = None,
        entity: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        conn = _ro_conn()
        try:
            info = _get_latest_embedding_info(conn)
            if info is None:
                return {"available": False, "model_name": None, "items": []}
            try:
                from src.embeddings import detect_recurring_loops
            except ImportError:
                return {"available": False, "model_name": None, "items": []}

            items = detect_recurring_loops(
                conn,
                target_type="highlight",
                model_name=info[1],
                min_similarity=min_similarity,
                min_gap_days=min_gap_days,
                max_gap_days=max_gap_days,
                limit=limit,
            )
        finally:
            conn.close()

        tag_l = tag.strip().lower() if tag else None
        ent_l = entity.strip().lower() if entity else None
        if tag_l or ent_l:
            items = [
                it
                for it in items
                if (not tag_l or tag_l in [t.lower() for t in it["shared_tags"]])
                and (not ent_l or ent_l in [e.lower() for e in it["shared_entities"]])
            ]

        return {"available": True, "model_name": info[1], "items": items}

    @app.get("/api/highlights/resurfaced")
    def api_resurfaced_highlights(
        limit: int = Query(default=3, ge=1, le=20),
        min_score: int = Query(default=4, ge=1, le=5),
        cooldown_days: int = Query(default=90, ge=0, le=3650),
        seed: str | None = None,
    ) -> dict[str, Any]:
        today_local = datetime.now().date()
        now_utc = datetime.now(UTC)
        cutoff_utc = (now_utc - timedelta(days=cooldown_days)).strftime("%Y-%m-%d %H:%M:%S")
        resolved_seed = seed if seed is not None and seed != "" else today_local.isoformat()
        rng = random.Random(resolved_seed)

        conn = _ro_conn()
        try:
            rows = conn.execute(
                """
                SELECT
                    h.id AS highlight_id,
                    h.entry_id,
                    h.quote,
                    h.why_notable,
                    h.category,
                    h.tags_json,
                    h.score,
                    h.boost_count,
                    h.muted,
                    h.valence,
                    h.energy,
                    h.emotions_json,
                    h.sarcasm_flag,
                    h.locus_of_control,
                    h.entities_json,
                    h.is_open_loop,
                    e.source_type,
                    e.source_file,
                    e.entry_date,
                    e.title
                FROM highlights h
                JOIN entries e ON e.id = h.entry_id
                WHERE h.muted = 0
                  AND h.score >= :min_score
                  AND NOT EXISTS (
                      SELECT 1
                      FROM delivery_log dl
                      WHERE dl.highlight_id = h.id
                        AND dl.sent_at >= :cutoff_utc
                  )
                ORDER BY h.id ASC
                """,
                {"min_score": min_score, "cutoff_utc": cutoff_utc},
            ).fetchall()
        finally:
            conn.close()

        candidates: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["is_on_this_day"] = _is_prior_year_on_this_day(item["entry_date"], today_local)
            candidates.append(item)

        if not candidates:
            return {"total_eligible": 0, "items": []}

        selected: list[dict[str, Any]] = []
        selected_ids: set[int] = set()

        # 1. Prioritize prior-year "On This Day" matches
        otd_pool = [c for c in candidates if c["is_on_this_day"]]
        for picked in _weighted_sample_without_replacement(otd_pool, limit, rng):
            hid = int(picked["highlight_id"])
            if hid not in selected_ids:
                selected.append(picked)
                selected_ids.add(hid)

        # 2. Pick across distinct source_type buckets for modality variety
        if len(selected) < limit:
            represented_sources = {str(item["source_type"]) for item in selected}
            for src in SOURCE_ORDER:
                if len(selected) >= limit:
                    break
                if src in represented_sources:
                    continue
                bucket = [
                    c
                    for c in candidates
                    if str(c["source_type"]) == src and int(c["highlight_id"]) not in selected_ids
                ]
                picks = _weighted_sample_without_replacement(bucket, 1, rng)
                if picks:
                    selected.append(picks[0])
                    selected_ids.add(int(picks[0]["highlight_id"]))
                    represented_sources.add(src)

        # 3. Fill any remaining slots from the overall remaining pool
        if len(selected) < limit:
            remaining_pool = [
                c for c in candidates if int(c["highlight_id"]) not in selected_ids
            ]
            for picked in _weighted_sample_without_replacement(
                remaining_pool, limit - len(selected), rng
            ):
                selected.append(picked)
                selected_ids.add(int(picked["highlight_id"]))

        serialized_items = [
            {
                "highlight_id": int(item["highlight_id"]),
                "entry_id": int(item["entry_id"]),
                "quote": str(item["quote"]),
                "why_notable": item["why_notable"],
                "category": str(item["category"]),
                "tags": _parse_json_list(item["tags_json"]),
                "score": int(item["score"]),
                "boost_count": int(item["boost_count"]),
                "muted": int(item["muted"]),
                "valence": item["valence"],
                "energy": item["energy"],
                "emotions": _parse_json_list(item["emotions_json"]),
                "sarcasm_flag": int(item["sarcasm_flag"]),
                "locus_of_control": item["locus_of_control"],
                "entities": _parse_json_list(item["entities_json"]),
                "is_open_loop": int(item["is_open_loop"]),
                "source_type": str(item["source_type"]),
                "source_file": str(item["source_file"]),
                "entry_date": item["entry_date"],
                "title": item["title"],
                "is_on_this_day": bool(item["is_on_this_day"]),
            }
            for item in selected
        ]
        return {"total_eligible": len(candidates), "items": serialized_items}

    @app.get("/api/insights/dossier")
    def api_insights_dossier(
        include_sample: bool = False,
    ) -> dict[str, Any]:
        pdir = _resolve_profile_dir()
        resolved_db = _resolve_db_path()
        dossier_path = pdir / "dossier.json"

        # 1. Pre-assembled dossier.json
        if dossier_path.exists():
            dossier = DossierDocument.model_validate_json(
                dossier_path.read_text(encoding="utf-8")
            )
            if resolved_db.exists() and (
                not dossier.telemetry_strip or dossier.header.total_entries <= 0
            ):
                dossier = enrich_dossier_from_db(dossier, resolved_db)
            return {"available": True, "source": "dossier", **dossier.model_dump()}

        # 2. Assemble from meta_synthesis.json / *_report.json lens files
        if pdir.exists() and (
            (pdir / "meta_synthesis.json").exists()
            or any(
                p.is_file() and p.name not in {"dossier.json", "sample_dossier.json", "meta_synthesis.json"}
                for p in pdir.glob("*_report.json")
            )
        ):
            dossier = assemble_dossier_from_profile_dir(pdir)
            if resolved_db.exists() and (
                not dossier.telemetry_strip or dossier.header.total_entries <= 0
            ):
                dossier = enrich_dossier_from_db(dossier, resolved_db)
            return {"available": True, "source": "assembled", **dossier.model_dump()}

        # 3. Optional synthetic sample dossier fallback
        if include_sample:
            sample_path = pdir / "sample_dossier.json"
            if not sample_path.exists():
                sample_path = (
                    Path(__file__).resolve().parent.parent
                    / "data"
                    / "profile"
                    / "sample_dossier.json"
                )
            if sample_path.exists():
                dossier = DossierDocument.model_validate_json(
                    sample_path.read_text(encoding="utf-8")
                )
                return {"available": True, "source": "sample", **dossier.model_dump()}

        # 4. Graceful unpopulated pd-profile state with live zero-LLM DB telemetry
        source_breakdown: dict[str, int] = {src: 0 for src in SOURCE_ORDER}
        total_entries = 0
        total_words = 0
        date_span_start = ""
        date_span_end = ""
        telemetry_strip: list[dict[str, Any]] = []

        if resolved_db.exists():
            conn = _ro_conn()
            try:
                counts_rows = conn.execute(
                    "SELECT source_type, COUNT(*) AS cnt FROM entries GROUP BY source_type"
                ).fetchall()
                for r in counts_rows:
                    st = str(r["source_type"])
                    if st in source_breakdown:
                        source_breakdown[st] = int(r["cnt"])

                bounds = conn.execute(
                    "SELECT MIN(entry_date) AS min_d, MAX(entry_date) AS max_d, "
                    "COUNT(*) AS total_n, COALESCE(SUM(word_count), 0) AS total_w "
                    "FROM entries"
                ).fetchone()
                if bounds:
                    total_entries = int(bounds["total_n"] or 0)
                    total_words = int(bounds["total_w"] or 0)
                    date_span_start = str(bounds["min_d"] or "")
                    date_span_end = str(bounds["max_d"] or "")

                series = compute_telemetry_series_from_db(conn)
                telemetry_strip = [s.model_dump() for s in series]
            finally:
                conn.close()

        return {
            "available": False,
            "source": "telemetry_only",
            "schema_version": "1.0",
            "header": {
                "title": "Longitudinal Psychological Dossier",
                "subtitle": None,
                "generated_at": datetime.now().date().isoformat(),
                "date_span_start": date_span_start,
                "date_span_end": date_span_end,
                "total_entries": total_entries,
                "total_words": total_words,
                "source_breakdown": source_breakdown,
                "overall_confidence": "emerging",
                "confidence_rationale": (
                    "Zero-LLM archive telemetry is ready. Run `uv run pd-profile` to "
                    "synthesize psychometric spectrums, OCEAN traits, and narrative profile."
                ),
                "methodology_note": (
                    "Descriptive synthesis of personal writing across four modalities. "
                    "Scores reflect recurring linguistic and thematic patterns, not clinical diagnoses."
                ),
            },
            "profile_summary": None,
            "executive_thesis": None,
            "core_spectrums": [],
            "ocean_profile": [],
            "cross_source_deltas": [],
            "telemetry_strip": telemetry_strip,
            "temporal_evolution": [],
            "recurring_loops": [],
            "entity_valence": None,
            "mirrors": None,
            "lens_statuses": {},
            "operating_manual": {
                "energy_recharge_triggers": [],
                "early_warning_signs": [],
                "high_leverage_environments": [],
            },
            "experiments": [],
            "blind_spot_prompts": [],
        }

    @app.get("/api/feed")
    def api_feed(
        seed: int | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=10, ge=1, le=100),
        category: Literal["insight", "pattern", "goal", "funny", "book_idea"] | None = None,
        min_score: int = Query(default=3, ge=1, le=5),
        discount_sarcasm: bool = False,
        exclude_seen: bool = True,
        cooldown_days: int = Query(default=90, ge=0, le=3650),
        session_ts: str | None = None,
    ) -> dict[str, Any]:
        now_utc = datetime.now(UTC)
        now_utc_precise = now_utc.strftime("%Y-%m-%d %H:%M:%S.%f")
        resolved_seed = int(seed) if seed is not None else random.randint(1, 2_147_483_647)
        resolved_session_ts = (
            session_ts.strip() if session_ts is not None and session_ts.strip() else now_utc_precise
        )
        cutoff_utc = (now_utc - timedelta(days=cooldown_days)).strftime("%Y-%m-%d %H:%M:%S")

        where_clauses = [
            "h.muted = 0",
            "h.score >= :min_score",
        ]
        params: dict[str, Any] = {
            "min_score": min_score,
            "cutoff_utc": cutoff_utc,
            "session_ts": resolved_session_ts,
        }

        if category is not None:
            where_clauses.append("h.category = :category")
            params["category"] = category

        if discount_sarcasm:
            where_clauses.append("h.sarcasm_flag = 0")

        if exclude_seen:
            where_clauses.append(
                """
                NOT EXISTS (
                    SELECT 1
                    FROM delivery_log dl
                    WHERE dl.highlight_id = h.id
                      AND dl.sent_at >= :cutoff_utc
                      AND dl.sent_at <= :session_ts
                )
                """
            )

        where_sql = " AND ".join(where_clauses)

        conn = _ro_conn()
        try:
            rows = conn.execute(
                f"""
                SELECT
                    h.id AS highlight_id,
                    h.entry_id,
                    h.quote,
                    h.why_notable,
                    h.category,
                    h.tags_json,
                    h.score,
                    h.boost_count,
                    h.sarcasm_flag,
                    e.source_type,
                    e.entry_date,
                    e.title,
                    e.word_count,
                    e.pronoun_i_ratio,
                    EXISTS (
                        SELECT 1
                        FROM delivery_log dl
                        WHERE dl.highlight_id = h.id
                          AND dl.sent_at >= :cutoff_utc
                    ) AS is_seen
                FROM highlights h
                JOIN entries e ON e.id = h.entry_id
                WHERE {where_sql}
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        ordered_rows = sorted(
            rows,
            key=lambda r: (
                hashlib.blake2b(
                    f"{resolved_seed}:{int(r['highlight_id'])}".encode("utf-8"),
                    digest_size=8,
                ).digest(),
                int(r["highlight_id"]),
            ),
        )

        total = len(ordered_rows)
        page_rows = ordered_rows[offset : offset + limit]
        has_more = (offset + limit) < total

        items: list[dict[str, Any]] = []
        for r in page_rows:
            i_ratio_val = r["pronoun_i_ratio"]
            i_ratio_str = (
                f"{float(i_ratio_val) * 100.0:.1f}%" if i_ratio_val is not None else None
            )
            boost_cnt = int(r["boost_count"])
            items.append(
                {
                    "highlight_id": int(r["highlight_id"]),
                    "entry_id": int(r["entry_id"]),
                    "source": str(r["source_type"]),
                    "date": r["entry_date"],
                    "title": r["title"],
                    "quote": str(r["quote"]),
                    "why_notable": r["why_notable"],
                    "category": str(r["category"]),
                    "score": int(r["score"]),
                    "tags": _parse_json_list(r["tags_json"]),
                    "sarcasm_flag": int(r["sarcasm_flag"]),
                    "telemetry": {
                        "words": int(r["word_count"]) if r["word_count"] is not None else None,
                        "i_ratio": i_ratio_str,
                    },
                    "boost_count": boost_cnt,
                    "liked": boost_cnt > 0,
                    "seen": bool(r["is_seen"]),
                }
            )

        return {
            "seed": resolved_seed,
            "total": total,
            "has_more": has_more,
            "session_ts": resolved_session_ts,
            "items": items,
        }

    @app.post("/api/feedback")
    async def api_post_feedback(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=422, detail="Invalid JSON body")
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="JSON body must be an object")

        raw_hid = body.get("highlight_id")
        if isinstance(raw_hid, bool) or not isinstance(raw_hid, int):
            try:
                if isinstance(raw_hid, str) and raw_hid.strip().isdigit():
                    highlight_id = int(raw_hid.strip())
                else:
                    raise ValueError("invalid highlight_id")
            except ValueError:
                raise HTTPException(status_code=422, detail="Invalid highlight_id")
        else:
            highlight_id = raw_hid

        action = body.get("action")
        if action not in ("like", "unlike", "skip", "seen"):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid action: {action!r}; expected 'like', 'unlike', 'skip', or 'seen'",
            )

        now_utc = datetime.now(UTC)
        cutoff_utc = (now_utc - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
        now_utc_precise = now_utc.strftime("%Y-%m-%d %H:%M:%S.%f")

        conn = get_connection(_resolve_db_path())
        try:
            existing = conn.execute(
                "SELECT id, boost_count, muted FROM highlights WHERE id = ?",
                (highlight_id,),
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Highlight not found")

            if action == "like":
                updated = apply_feedback(conn, highlight_id, "kept")
                assert updated is not None
                boost_count = int(updated["boost_count"])
                muted = int(updated["muted"])
            elif action == "unlike":
                with conn:
                    conn.execute(
                        "UPDATE highlights SET boost_count = 0 WHERE id = ?",
                        (highlight_id,),
                    )
                boost_count = 0
                muted = int(existing["muted"])
            elif action == "skip":
                updated = apply_feedback(conn, highlight_id, "muted")
                assert updated is not None
                boost_count = int(updated["boost_count"])
                muted = int(updated["muted"])
            else:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO delivery_log (highlight_id, sent_at, action_taken)
                        VALUES (?, ?, 'viewed_context')
                        """,
                        (highlight_id, now_utc_precise),
                    )
                boost_count = int(existing["boost_count"])
                muted = int(existing["muted"])

            seen_row = conn.execute(
                """
                SELECT 1
                FROM delivery_log
                WHERE highlight_id = ? AND sent_at >= ?
                LIMIT 1
                """,
                (highlight_id, cutoff_utc),
            ).fetchone()
            is_seen = seen_row is not None
        finally:
            conn.close()

        return {
            "status": "ok",
            "highlight_id": highlight_id,
            "action": action,
            "liked": boost_count > 0,
            "boost_count": boost_count,
            "muted": muted,
            "seen": is_seen,
        }

    @app.post("/api/highlights/{highlight_id}/keep")
    def api_keep_highlight(highlight_id: int) -> dict[str, Any]:
        conn = get_connection(_resolve_db_path())
        try:
            row = apply_feedback(conn, highlight_id, "kept")
        finally:
            conn.close()
        if row is None:
            raise HTTPException(status_code=404, detail="Highlight not found")
        return {
            "status": "ok",
            "highlight_id": int(row["id"]),
            "action": "kept",
            "boost_count": int(row["boost_count"]),
            "muted": int(row["muted"]),
        }

    @app.post("/api/highlights/{highlight_id}/mute")
    def api_mute_highlight(highlight_id: int) -> dict[str, Any]:
        conn = get_connection(_resolve_db_path())
        try:
            row = apply_feedback(conn, highlight_id, "muted")
        finally:
            conn.close()
        if row is None:
            raise HTTPException(status_code=404, detail="Highlight not found")
        return {
            "status": "ok",
            "highlight_id": int(row["id"]),
            "action": "muted",
            "boost_count": int(row["boost_count"]),
            "muted": int(row["muted"]),
        }

    @app.get("/api/open-loops")
    def api_list_open_loops(
        min_age_days: int = 90,
        status: Literal["unresolved", "resolved", "all"] = "unresolved",
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        conn = _ro_conn()
        try:
            stats = get_open_loop_stats(conn, min_age_days=min_age_days)
            items = list_open_loops(
                conn,
                min_age_days=min_age_days,
                status_filter=status,
                limit=limit,
            )
        finally:
            conn.close()
        return {"stats": stats, "items": items}

    @app.post("/api/open-loops/{highlight_id}/resolve")
    async def api_resolve_open_loop(request: Request, highlight_id: int) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=422, detail="Invalid JSON body")
        outcome_status = body.get("outcome_status")
        outcome_notes = body.get("outcome_notes")
        if not outcome_status or outcome_status not in VALID_LOOP_OUTCOMES:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid outcome_status: {outcome_status!r}",
            )

        conn = get_connection(_resolve_db_path())
        try:
            res = resolve_open_loop(
                conn,
                highlight_id=highlight_id,
                outcome_status=str(outcome_status),
                outcome_notes=str(outcome_notes) if outcome_notes is not None else None,
            )
        finally:
            conn.close()
        if res is None:
            raise HTTPException(status_code=404, detail="Highlight not found")
        return {"status": "ok", **res}

    @app.get("/api/chat/models")
    def api_chat_models() -> dict[str, Any]:
        return get_chat_models_status(
            db_path=_resolve_db_path(),
            profile_dir=_resolve_profile_dir(),
            settings=get_settings(),
        )

    @app.post("/api/chat")
    def api_chat(payload: ChatRequest) -> dict[str, Any]:
        try:
            return run_rag_chat(
                request=payload,
                db_path=_resolve_db_path(),
                profile_dir=_resolve_profile_dir(),
                settings=get_settings(),
            )
        except RAGProviderError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/setup/status")
    def api_setup_status() -> dict[str, Any]:
        _ensure_db_initialized()
        return manager.get_status_payload()

    @app.get("/api/setup/scan")
    def api_setup_scan() -> dict[str, Any]:
        return build_scan_response(_resolve_raw_dir(), _resolve_config_path())

    @app.post("/api/setup/config")
    def api_setup_config(payload: SetupConfigRequest) -> dict[str, Any]:
        try:
            return save_config_and_scan(
                _resolve_raw_dir(),
                _resolve_config_path(),
                default_unmatched=payload.default_unmatched,
                folder_overrides=payload.folder_overrides,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/setup/test-provider")
    def api_setup_test_provider() -> dict[str, Any]:
        if provider_tester is not None:
            return provider_tester()
        return probe_providers(get_settings())

    @app.post("/api/setup/estimate")
    def api_setup_estimate() -> dict[str, Any]:
        _ensure_db_initialized()
        return estimate_archive(
            _resolve_raw_dir(),
            _resolve_db_path(),
            _resolve_config_path(),
            llm_provider=get_settings().llm_provider,
        )

    @app.post("/api/setup/pipeline/start")
    def api_setup_pipeline_start(payload: SetupPipelineStartRequest) -> dict[str, Any]:
        _ensure_db_initialized()
        try:
            started = manager.start(
                stages=payload.stages,
                max_workers=payload.max_workers,
                force_profile=payload.force_profile,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not started:
            raise HTTPException(status_code=409, detail="Pipeline is already running")
        return manager.get_pipeline_status_payload()

    @app.get("/api/setup/pipeline/status")
    def api_setup_pipeline_status() -> dict[str, Any]:
        _ensure_db_initialized()
        return manager.get_pipeline_status_payload()

    @app.post("/api/setup/pipeline/cancel")
    def api_setup_pipeline_cancel() -> dict[str, str]:
        return manager.cancel()

    dist_dir = (
        Path(frontend_dist_dir)
        if frontend_dist_dir is not None
        else get_settings().frontend_dist_dir
    ).resolve()
    if (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                candidate = (dist_dir / full_path).resolve()
                if candidate.is_relative_to(dist_dir) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return app


app = create_jai_app()


def main() -> None:
    settings = get_settings()
    bind_ip = validate_bind_ip(settings.tailscale_ip)
    init_db(settings.db_path)
    uvicorn.run(
        create_jai_app(settings.db_path),
        host=bind_ip,
        port=settings.jai_port,
    )


if __name__ == "__main__":
    main()
