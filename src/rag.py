from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import httpx
import numpy as np
from pydantic import BaseModel, Field, model_validator

from src import embeddings as embeddings_mod
from src.config import Settings, get_settings
from src.db import get_connection

ChatProvider = Literal["ollama", "bedrock"]
ChatRetrievalMode = Literal["fts", "hybrid"]
ChatRole = Literal["user", "assistant"]
SourceFilter = Literal["all", "journal", "therapy", "book", "reflection"]
CategoryFilter = Literal["all", "insight", "pattern", "goal", "funny", "book_idea"]

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")
_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_YM_RE = re.compile(r"^\d{4}-\d{2}$")
_MAX_QUERY_TOKENS = 16
_RRF_K = 60

_STOPWORDS = frozenset(
    {
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "why",
        "how",
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "we",
        "our",
        "ours",
        "you",
        "your",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "am",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "can",
        "could",
        "would",
        "should",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "because",
        "as",
        "until",
        "while",
        "of",
        "at",
        "by",
        "for",
        "with",
        "about",
        "into",
        "through",
        "during",
        "to",
        "from",
        "in",
        "on",
        "tell",
        "show",
        "talk",
        "talked",
        "talking",
        "mention",
        "mentioned",
        "entries",
        "entry",
        "journal",
        "journals",
        "note",
        "notes",
        "vault",
        "archive",
        "times",
        "time",
    }
)

_BEDROCK_FALLBACK_MODELS = (
    "us.anthropic.claude-3-5-sonnet-20241022-v2:0",
    "anthropic.claude-3-5-sonnet-20241022-v2:0",
)

RAG_SYSTEM_PROMPT = """You are a grounded reflection assistant answering questions strictly from the user's personal archive excerpts provided below.
Each excerpt includes structured metadata: source type, date, title, category, score (1-5), valence (-1.0 to +1.0), energy (1-5), sarcasm flag, locus_of_control, open_loop status, and linguistic telemetry (i_ratio, focus).

Rules:
1. Cite every factual claim or quote inline using the exact bracket format: [#entry_id] (for example, [#108]). Never invent entry IDs.
2. Treat excerpts marked `sarcasm: TRUE` as dry humor, irony, or comedic exaggeration—do NOT misinterpret them as literal crisis or unmitigated distress.
3. Pay attention to `open_loop: true`, `locus`, `valence`, and cross-source differences (e.g., journal vs. therapy vs. book notes) when asked about recurring patterns or agency.
4. If the provided excerpts do not contain enough evidence to answer the question, say so plainly—do not guess or fabricate memories.
5. Preserve the user's candor and tone; avoid generic motivational clichés or hollow flattery."""

NO_RESULTS_REPLY = (
    "I couldn't find any matching entries in your archive for that question under the "
    "current filters. Try broadening the date range, lowering the minimum score, "
    "clearing the source/category filter, or switching retrieval to Hybrid."
)


class RAGProviderError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ChatMessageInput(BaseModel):
    role: ChatRole
    content: str


class ChatFiltersInput(BaseModel):
    source: SourceFilter = "all"
    category: CategoryFilter = "all"
    min_score: int = Field(default=3, ge=1, le=5)
    discount_sarcasm: bool = False
    open_loops_only: bool = False
    date_from: str | None = None
    date_to: str | None = None
    top_k: int = Field(default=8, ge=1, le=20)


class ChatRequest(BaseModel):
    messages: list[ChatMessageInput] = Field(min_length=1, max_length=30)
    filters: ChatFiltersInput = Field(default_factory=ChatFiltersInput)
    provider: ChatProvider = "ollama"
    model: str | None = None
    mode: ChatRetrievalMode = "fts"
    include_dossier_context: bool = True

    @model_validator(mode="after")
    def _validate_last_user_message(self) -> ChatRequest:
        last = self.messages[-1]
        if last.role != "user":
            raise ValueError("The last message in 'messages' must have role 'user'.")
        if not last.content.strip():
            raise ValueError("The latest user message must not be empty.")
        return self


def _normalize_date_start(value: str | None) -> str | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if _YM_RE.match(stripped):
        return f"{stripped}-01"
    return stripped


def _normalize_date_stop(value: str | None) -> str | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if _YM_RE.match(stripped):
        return f"{stripped}-31"
    return stripped


def _strip_think_tags(text: str) -> str:
    return _THINK_TAG_RE.sub("", text).strip()


def _format_i_ratio(value: Any) -> str | None:
    if value is None:
        return None
    return f"{float(value) * 100.0:.1f}%"


def _dedupe_preserve_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def build_fts5_queries(raw_query: str) -> tuple[list[str], str | None, str | None]:
    raw_tokens = _TOKEN_RE.findall(raw_query.lower())
    filtered = [tok for tok in raw_tokens if tok not in _STOPWORDS]
    chosen = filtered if filtered else raw_tokens
    tokens = _dedupe_preserve_order(chosen)[:_MAX_QUERY_TOKENS]
    if not tokens:
        return [], None, None

    quoted = [f'"{tok}"' for tok in tokens]
    strict_and_expr = " AND ".join(quoted) if 1 <= len(quoted) <= 4 else None
    broad_or_expr = " OR ".join(quoted)
    return tokens, strict_and_expr, broad_or_expr


def _augment_query_text(messages: Sequence[ChatMessageInput]) -> tuple[str, list[str]]:
    latest_text = messages[-1].content.strip()
    tokens, _, _ = build_fts5_queries(latest_text)
    if len(tokens) >= 4:
        return latest_text, tokens

    prev_user_text = ""
    for msg in reversed(messages[:-1]):
        if msg.role == "user" and msg.content.strip():
            prev_user_text = msg.content.strip()
            break

    if not prev_user_text:
        return latest_text, tokens

    prev_tokens, _, _ = build_fts5_queries(prev_user_text)
    extras = [tok for tok in prev_tokens if tok not in tokens][:4]
    if not extras:
        return latest_text, tokens

    merged_tokens = _dedupe_preserve_order([*tokens, *extras])[:_MAX_QUERY_TOKENS]
    augmented_query = f"{latest_text} {' '.join(extras)}"
    return augmented_query, merged_tokens


def _extract_snippet(
    content: str,
    tokens: Sequence[str],
    *,
    max_chars: int = 320,
    highlight_quote: str | None = None,
) -> str:
    cleaned = " ".join(embeddings_mod.strip_template_prefixes(content).split())
    if not cleaned:
        return ""
    if highlight_quote and cleaned == " ".join(highlight_quote.split()):
        if len(cleaned) <= max_chars:
            return cleaned
        return cleaned[: max_chars - 1].rstrip() + "…"

    if len(cleaned) <= max_chars:
        return cleaned

    lower = cleaned.lower()
    match_pos = -1
    for tok in tokens:
        pos = lower.find(tok.lower())
        if pos != -1 and (match_pos == -1 or pos < match_pos):
            match_pos = pos

    if match_pos == -1:
        end = cleaned.rfind(" ", 0, max_chars - 1)
        if end < max_chars // 2:
            end = max_chars - 1
        return cleaned[:end].rstrip() + "…"

    half = max_chars // 2
    start = max(0, match_pos - half // 2)
    end = min(len(cleaned), start + max_chars)
    if end - start < max_chars:
        start = max(0, end - max_chars)

    if start > 0:
        sp = cleaned.find(" ", start)
        if sp != -1 and sp < match_pos:
            start = sp + 1
    if end < len(cleaned):
        sp = cleaned.rfind(" ", match_pos, end)
        if sp != -1 and sp > start + max_chars // 3:
            end = sp

    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(cleaned) else ""
    return f"{prefix}{cleaned[start:end].strip()}{suffix}"


def _entry_filter_sql(filters: ChatFiltersInput) -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}

    if filters.source != "all":
        clauses.append("e.source_type = :source")
        params["source"] = filters.source

    norm_from = _normalize_date_start(filters.date_from)
    norm_to = _normalize_date_stop(filters.date_to)
    if norm_from or norm_to:
        date_conds: list[str] = []
        if norm_from:
            date_conds.append("e.entry_date >= :date_from")
            params["date_from"] = norm_from
        if norm_to:
            date_conds.append("e.entry_date <= :date_to")
            params["date_to"] = norm_to
        range_expr = " AND ".join(date_conds)
        if filters.source in ("book", "reflection"):
            clauses.append(f"(({range_expr}) OR e.entry_date IS NULL)")
        else:
            clauses.append(f"(e.entry_date IS NOT NULL AND {range_expr})")

    return clauses, params


def _highlight_matches(row: sqlite3.Row, filters: ChatFiltersInput) -> bool:
    if int(row["muted"]) != 0:
        return False
    if int(row["score"]) < filters.min_score:
        return False
    if filters.category != "all" and str(row["category"]) != filters.category:
        return False
    if filters.open_loops_only and int(row["is_open_loop"]) != 1:
        return False
    if (
        filters.discount_sarcasm
        and filters.category != "funny"
        and int(row["sarcasm_flag"]) != 0
    ):
        return False
    return True


def _token_overlap(tokens: Sequence[str], row: sqlite3.Row) -> int:
    if not tokens:
        return 0
    haystack = " ".join(
        [
            str(row["quote"] or ""),
            str(row["why_notable"] or ""),
            str(row["tags_json"] or ""),
            str(row["entities_json"] or ""),
        ]
    ).lower()
    return sum(1 for tok in tokens if tok in haystack)


def _fetch_qualifying_highlights_map(
    conn: sqlite3.Connection,
    entry_ids: Sequence[int],
    filters: ChatFiltersInput,
) -> dict[int, list[sqlite3.Row]]:
    if not entry_ids:
        return {}
    result: dict[int, list[sqlite3.Row]] = {}
    unique_ids = list(dict.fromkeys(int(eid) for eid in entry_ids))
    chunk_size = 500
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"""
            SELECT *
            FROM highlights
            WHERE entry_id IN ({placeholders})
              AND muted = 0
            ORDER BY id ASC
            """,
            chunk,
        ).fetchall()
        for r in rows:
            if _highlight_matches(r, filters):
                eid = int(r["entry_id"])
                result.setdefault(eid, []).append(r)
    return result


def _pick_best_highlight(
    highlights: Sequence[sqlite3.Row],
    tokens: Sequence[str],
    *,
    sim_by_highlight: dict[int, float] | None = None,
) -> sqlite3.Row | None:
    if not highlights:
        return None
    if sim_by_highlight:
        return min(
            highlights,
            key=lambda h: (
                -float(sim_by_highlight.get(int(h["id"]), -2.0)),
                -_token_overlap(tokens, h),
                -int(h["score"]),
                -int(h["boost_count"]),
                int(h["id"]),
            ),
        )
    return min(
        highlights,
        key=lambda h: (
            -_token_overlap(tokens, h),
            -int(h["score"]),
            -int(h["boost_count"]),
            int(h["id"]),
        ),
    )


def _select_embedding_model(
    conn: sqlite3.Connection,
    *,
    provider: ChatProvider,
    settings: Settings,
) -> str | None:
    rows = conn.execute(
        "SELECT DISTINCT model_name FROM embeddings ORDER BY model_name ASC"
    ).fetchall()
    models = [str(r["model_name"]) for r in rows if r["model_name"]]
    if not models:
        return None

    local_models = [m for m in models if not m.startswith("bedrock:")]
    bedrock_models = [m for m in models if m.startswith("bedrock:")]

    if provider == "ollama" and local_models:
        if settings.embed_model in local_models:
            return settings.embed_model
        return local_models[0]

    if bedrock_models:
        preferred = (
            settings.bedrock_embed_model_id
            if settings.bedrock_embed_model_id.startswith("bedrock:")
            else f"bedrock:{settings.bedrock_embed_model_id}"
        )
        if preferred in bedrock_models:
            return preferred
        return bedrock_models[0]

    return local_models[0] if local_models else None


def _run_fts_query(
    conn: sqlite3.Connection,
    match_expr: str,
    filters: ChatFiltersInput,
    pool_limit: int,
) -> list[tuple[sqlite3.Row, float]]:
    clauses, params = _entry_filter_sql(filters)
    clauses.insert(0, "entries_fts MATCH :fts_expr")
    params["fts_expr"] = match_expr
    params["pool_limit"] = pool_limit
    where_sql = " AND ".join(clauses)
    rows = conn.execute(
        f"""
        SELECT e.*, (-bm25(entries_fts, 2.0, 1.0)) AS fts_score
        FROM entries_fts
        JOIN entries e ON e.id = entries_fts.rowid
        WHERE {where_sql}
        ORDER BY fts_score DESC, e.id DESC
        LIMIT :pool_limit
        """,
        params,
    ).fetchall()
    return [(r, float(r["fts_score"])) for r in rows]


def _run_highlight_like_fallback(
    conn: sqlite3.Connection,
    tokens: Sequence[str],
    filters: ChatFiltersInput,
    pool_limit: int,
    exclude_entry_ids: set[int],
) -> list[tuple[sqlite3.Row, float]]:
    if not tokens:
        return []
    clauses, params = _entry_filter_sql(filters)
    clauses.append("h.muted = 0")
    token_conds: list[str] = []
    for idx, tok in enumerate(tokens[:8]):
        key = f"like_{idx}"
        params[key] = f"%{tok}%"
        token_conds.append(
            f"(LOWER(h.quote) LIKE :{key} OR LOWER(h.tags_json) LIKE :{key} "
            f"OR LOWER(COALESCE(h.entities_json, '')) LIKE :{key})"
        )
    clauses.append(f"({' OR '.join(token_conds)})")
    params["pool_limit"] = pool_limit
    where_sql = " AND ".join(clauses)

    rows = conn.execute(
        f"""
        SELECT DISTINCT e.*
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        WHERE {where_sql}
        ORDER BY h.score DESC, e.id DESC
        LIMIT :pool_limit
        """,
        params,
    ).fetchall()
    out: list[tuple[sqlite3.Row, float]] = []
    for r in rows:
        eid = int(r["id"])
        if eid not in exclude_entry_ids:
            out.append((r, 0.25))
    return out


def _serialize_source_item(
    entry_row: sqlite3.Row,
    highlight_row: sqlite3.Row | None,
    tokens: Sequence[str],
) -> dict[str, Any]:
    quote = str(highlight_row["quote"]) if highlight_row is not None else None
    snippet = _extract_snippet(
        str(entry_row["content"]),
        tokens,
        highlight_quote=quote,
    )
    return {
        "entry_id": int(entry_row["id"]),
        "highlight_id": int(highlight_row["id"]) if highlight_row is not None else None,
        "source": str(entry_row["source_type"]),
        "date": entry_row["entry_date"],
        "title": entry_row["title"],
        "category": str(highlight_row["category"]) if highlight_row is not None else None,
        "score": int(highlight_row["score"]) if highlight_row is not None else None,
        "valence": float(highlight_row["valence"])
        if highlight_row is not None and highlight_row["valence"] is not None
        else None,
        "energy": int(highlight_row["energy"])
        if highlight_row is not None and highlight_row["energy"] is not None
        else None,
        "sarcasm_flag": bool(int(highlight_row["sarcasm_flag"]))
        if highlight_row is not None
        else False,
        "locus_of_control": str(highlight_row["locus_of_control"])
        if highlight_row is not None and highlight_row["locus_of_control"] is not None
        else None,
        "is_open_loop": bool(int(highlight_row["is_open_loop"]))
        if highlight_row is not None
        else False,
        "i_ratio": _format_i_ratio(entry_row["pronoun_i_ratio"]),
        "temporal_focus": str(entry_row["temporal_focus"])
        if entry_row["temporal_focus"] is not None
        else None,
        "quote": quote,
        "snippet": snippet,
    }


def _compute_vector_rankings(
    conn: sqlite3.Connection,
    *,
    query_text: str,
    model_name: str,
    filters: ChatFiltersInput,
    strict_hl_required: bool,
    settings: Settings,
    ollama_client: httpx.Client | None = None,
    bedrock_client: Any | None = None,
) -> tuple[list[tuple[int, float]], dict[int, float]]:
    is_bedrock = model_name.startswith("bedrock:")
    try:
        if is_bedrock:
            api_model_id = model_name.removeprefix("bedrock:")
            vecs = embeddings_mod.embed_texts(
                [query_text],
                provider="bedrock",
                model_name=api_model_id,
                aws_region=settings.aws_region,
                bedrock_client=bedrock_client,
            )
        else:
            vecs = embeddings_mod.embed_texts(
                [query_text],
                provider="ollama",
                model_name=model_name,
                base_url=settings.ollama_base_url,
                client=ollama_client,
            )
    except Exception as exc:
        provider_label = "Bedrock embedding" if is_bedrock else "Ollama embedding"
        raise RAGProviderError(
            status_code=502,
            detail=f"{provider_label} failed ({model_name}): {exc}",
        ) from exc

    if not vecs:
        return [], {}

    q_vec = np.asarray(vecs[0], dtype=np.float32)
    q_norm = float(np.linalg.norm(q_vec))
    if q_norm > 0.0:
        q_vec = q_vec / q_norm

    clauses, params = _entry_filter_sql(filters)
    where_entries = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    allowed_entries = {
        int(r["id"])
        for r in conn.execute(
            f"SELECT e.id FROM entries e {where_entries}", params
        ).fetchall()
    }
    if not allowed_entries:
        return [], {}

    best_entry_sim: dict[int, float] = {}
    sim_by_highlight: dict[int, float] = {}

    hl_rows = conn.execute(
        """
        SELECT h.id AS highlight_id, h.entry_id, h.score, h.category, h.muted,
               h.sarcasm_flag, h.is_open_loop, emb.vector_blob
        FROM embeddings emb
        JOIN highlights h ON h.id = emb.target_id
        WHERE emb.target_type = 'highlight'
          AND emb.model_name = ?
          AND h.muted = 0
        """,
        (model_name,),
    ).fetchall()

    filtered_hl_rows: list[sqlite3.Row] = []
    for r in hl_rows:
        eid = int(r["entry_id"])
        if eid in allowed_entries and _highlight_matches(r, filters):
            filtered_hl_rows.append(r)

    if filtered_hl_rows:
        dim = int(q_vec.shape[0])
        hl_vecs: list[np.ndarray] = []
        hl_meta: list[tuple[int, int]] = []
        for r in filtered_hl_rows:
            vec = embeddings_mod.deserialize_vector(r["vector_blob"])
            if int(vec.shape[0]) != dim:
                continue
            hl_vecs.append(vec)
            hl_meta.append((int(r["highlight_id"]), int(r["entry_id"])))
        if hl_vecs:
            matrix = np.vstack(hl_vecs)
            sims = matrix @ q_vec
            for (hid, eid), sim_val in zip(hl_meta, sims, strict=True):
                s = float(sim_val)
                sim_by_highlight[hid] = s
                prev = best_entry_sim.get(eid)
                if prev is None or s > prev:
                    best_entry_sim[eid] = s

    # Entry vectors: score allowed entries (only those with qualifying highlights when strict_hl_required)
    entry_rows = conn.execute(
        """
        SELECT emb.target_id AS entry_id, emb.vector_blob
        FROM embeddings emb
        WHERE emb.target_type = 'entry'
          AND emb.model_name = ?
        """,
        (model_name,),
    ).fetchall()

    if entry_rows:
        qualifying_for_entry_vec = (
            set(best_entry_sim.keys()) if strict_hl_required else allowed_entries
        )
        if strict_hl_required:
            # Also include entries with qualifying highlights that may lack highlight vectors
            missing_ids = [eid for eid in allowed_entries if eid not in qualifying_for_entry_vec]
            if missing_ids:
                hl_map = _fetch_qualifying_highlights_map(conn, missing_ids, filters)
                qualifying_for_entry_vec.update(hl_map.keys())

        dim = int(q_vec.shape[0])
        e_vecs: list[np.ndarray] = []
        e_ids: list[int] = []
        for r in entry_rows:
            eid = int(r["entry_id"])
            if eid not in qualifying_for_entry_vec:
                continue
            vec = embeddings_mod.deserialize_vector(r["vector_blob"])
            if int(vec.shape[0]) != dim:
                continue
            e_vecs.append(vec)
            e_ids.append(eid)
        if e_vecs:
            matrix = np.vstack(e_vecs)
            sims = matrix @ q_vec
            for eid, sim_val in zip(e_ids, sims, strict=True):
                s = float(sim_val)
                prev = best_entry_sim.get(eid)
                if prev is None or s > prev:
                    best_entry_sim[eid] = s

    ranked = sorted(best_entry_sim.items(), key=lambda item: (-item[1], item[0]))
    return ranked, sim_by_highlight


def retrieve_sources(
    db_path: Path,
    *,
    query_text: str,
    tokens: Sequence[str] | None = None,
    filters: ChatFiltersInput,
    provider: ChatProvider = "ollama",
    mode: ChatRetrievalMode = "fts",
    settings: Settings | None = None,
    ollama_client: httpx.Client | None = None,
    bedrock_embed_client: Any | None = None,
) -> tuple[list[dict[str, Any]], list[str], ChatRetrievalMode]:
    resolved_settings = settings if settings is not None else get_settings()
    if tokens is None:
        resolved_tokens, strict_and_expr, broad_or_expr = build_fts5_queries(query_text)
    else:
        resolved_tokens = list(tokens)
        quoted = [f'"{tok}"' for tok in resolved_tokens]
        strict_and_expr = " AND ".join(quoted) if 1 <= len(quoted) <= 4 else None
        broad_or_expr = " OR ".join(quoted) if quoted else None

    pool_limit = max(filters.top_k * 8, 64)
    effective_mode: ChatRetrievalMode = mode

    conn = get_connection(db_path, read_only=True)
    try:
        total_db_highlights = int(
            conn.execute("SELECT COUNT(*) FROM highlights WHERE muted = 0").fetchone()[0]
        )
        strict_hl_required = (
            filters.category != "all"
            or filters.open_loops_only
            or (total_db_highlights > 0 and filters.min_score > 1)
        )

        # --- FTS5 Leg ---
        fts_candidates: dict[int, tuple[sqlite3.Row, float]] = {}
        qualifying_hl_map: dict[int, list[sqlite3.Row]] = {}

        def _merge_fts_rows(rows: list[tuple[sqlite3.Row, float]], bonus: float = 0.0) -> None:
            new_ids = [int(r["id"]) for r, _ in rows if int(r["id"]) not in qualifying_hl_map]
            if new_ids:
                fetched = _fetch_qualifying_highlights_map(conn, new_ids, filters)
                for eid in new_ids:
                    qualifying_hl_map[eid] = fetched.get(eid, [])
            for r, score in rows:
                eid = int(r["id"])
                if strict_hl_required and not qualifying_hl_map.get(eid):
                    continue
                boosted = score + bonus
                prev = fts_candidates.get(eid)
                if prev is None or boosted > prev[1]:
                    fts_candidates[eid] = (r, boosted)

        if strict_and_expr:
            _merge_fts_rows(_run_fts_query(conn, strict_and_expr, filters, pool_limit), bonus=2.0)

        if len(fts_candidates) < filters.top_k and broad_or_expr and broad_or_expr != strict_and_expr:
            _merge_fts_rows(_run_fts_query(conn, broad_or_expr, filters, pool_limit), bonus=0.0)

        if len(fts_candidates) < filters.top_k and resolved_tokens:
            like_rows = _run_highlight_like_fallback(
                conn,
                resolved_tokens,
                filters,
                pool_limit,
                exclude_entry_ids=set(fts_candidates.keys()),
            )
            _merge_fts_rows(like_rows, bonus=0.0)

        # --- Optional Hybrid Vector Leg ---
        vec_ranked: list[tuple[int, float]] = []
        sim_by_highlight: dict[int, float] = {}
        if mode == "hybrid":
            emb_model = _select_embedding_model(conn, provider=provider, settings=resolved_settings)
            if emb_model is None:
                effective_mode = "fts"
            else:
                vec_ranked, sim_by_highlight = _compute_vector_rankings(
                    conn,
                    query_text=query_text,
                    model_name=emb_model,
                    filters=filters,
                    strict_hl_required=strict_hl_required,
                    settings=resolved_settings,
                    ollama_client=ollama_client,
                    bedrock_client=bedrock_embed_client,
                )

        if effective_mode == "hybrid" and vec_ranked:
            fts_ordered = sorted(
                fts_candidates.items(), key=lambda item: (-item[1][1], item[0])
            )
            fts_ranks = {eid: rank for rank, (eid, _) in enumerate(fts_ordered, start=1)}
            vec_ranks = {eid: rank for rank, (eid, _) in enumerate(vec_ranked[:pool_limit], start=1)}

            all_eids = set(fts_ranks.keys()) | set(vec_ranks.keys())
            missing_entry_ids = [eid for eid in all_eids if eid not in fts_candidates]
            extra_entries: dict[int, sqlite3.Row] = {}
            if missing_entry_ids:
                placeholders = ",".join("?" for _ in missing_entry_ids)
                for r in conn.execute(
                    f"SELECT * FROM entries WHERE id IN ({placeholders})",
                    missing_entry_ids,
                ).fetchall():
                    extra_entries[int(r["id"])] = r
                hl_fetched = _fetch_qualifying_highlights_map(conn, missing_entry_ids, filters)
                for eid in missing_entry_ids:
                    qualifying_hl_map[eid] = hl_fetched.get(eid, [])

            scored_entries: list[tuple[float, sqlite3.Row, sqlite3.Row | None]] = []
            for eid in all_eids:
                entry_row = (
                    fts_candidates[eid][0]
                    if eid in fts_candidates
                    else extra_entries.get(eid)
                )
                if entry_row is None:
                    continue
                hl_list = qualifying_hl_map.get(eid, [])
                if strict_hl_required and not hl_list:
                    continue
                best_hl = _pick_best_highlight(
                    hl_list, resolved_tokens, sim_by_highlight=sim_by_highlight
                )
                best_score = int(best_hl["score"]) if best_hl is not None else 3
                best_boost = int(best_hl["boost_count"]) if best_hl is not None else 0

                rrf = 0.0
                if eid in fts_ranks:
                    rrf += 1.0 / (_RRF_K + fts_ranks[eid])
                if eid in vec_ranks:
                    rrf += 1.0 / (_RRF_K + vec_ranks[eid])
                rrf += 0.002 * best_score + 0.001 * min(best_boost, 3)
                scored_entries.append((rrf, entry_row, best_hl))

            scored_entries.sort(key=lambda item: (-item[0], int(item[1]["id"])))
            selected = scored_entries[: filters.top_k]
        else:
            if not fts_candidates:
                return [], [], effective_mode
            max_fts = max(max(score, 0.0) for _, score in fts_candidates.values())
            scored_entries = []
            for eid, (entry_row, fts_score) in fts_candidates.items():
                hl_list = qualifying_hl_map.get(eid, [])
                best_hl = _pick_best_highlight(hl_list, resolved_tokens)
                best_score = int(best_hl["score"]) if best_hl is not None else 3
                best_boost = int(best_hl["boost_count"]) if best_hl is not None else 0
                norm_fts = (max(fts_score, 0.0) / max_fts) if max_fts > 0.0 else 0.0
                combined = norm_fts + 0.18 * (best_score / 5.0) + 0.05 * min(best_boost, 3)
                scored_entries.append((combined, entry_row, best_hl))

            scored_entries.sort(key=lambda item: (-item[0], int(item[1]["id"])))
            selected = scored_entries[: filters.top_k]

        sources: list[dict[str, Any]] = []
        context_blocks: list[str] = []
        for _, entry_row, best_hl in selected:
            src_item = _serialize_source_item(entry_row, best_hl, resolved_tokens)
            sources.append(src_item)
            context_blocks.append(format_context_block(entry_row, best_hl, src_item["snippet"]))

        return sources, context_blocks, effective_mode
    finally:
        conn.close()


def format_context_block(
    entry_row: sqlite3.Row,
    highlight_row: sqlite3.Row | None,
    snippet: str,
) -> str:
    entry_id = int(entry_row["id"])
    source_type = str(entry_row["source_type"])
    date_str = str(entry_row["entry_date"]) if entry_row["entry_date"] else "undated"
    title_str = str(entry_row["title"]) if entry_row["title"] else "none"
    i_ratio_str = _format_i_ratio(entry_row["pronoun_i_ratio"]) or "n/a"
    focus_str = str(entry_row["temporal_focus"]) if entry_row["temporal_focus"] else "n/a"

    if highlight_row is not None:
        cat_str = str(highlight_row["category"])
        score_str = f"{int(highlight_row['score'])}/5"
        valence_str = (
            f"{float(highlight_row['valence']):.2f}"
            if highlight_row["valence"] is not None
            else "n/a"
        )
        energy_str = (
            str(int(highlight_row["energy"]))
            if highlight_row["energy"] is not None
            else "n/a"
        )
        sarcasm_str = "TRUE" if int(highlight_row["sarcasm_flag"]) == 1 else "false"
        locus_str = (
            str(highlight_row["locus_of_control"])
            if highlight_row["locus_of_control"] is not None
            else "n/a"
        )
        open_loop_str = "true" if int(highlight_row["is_open_loop"]) == 1 else "false"
    else:
        cat_str = "none"
        score_str = "n/a"
        valence_str = "n/a"
        energy_str = "n/a"
        sarcasm_str = "false"
        locus_str = "n/a"
        open_loop_str = "false"

    header = (
        f"[SOURCE #{entry_id} | {source_type} | {date_str} | title: {title_str} | "
        f"category: {cat_str} | score: {score_str} | valence: {valence_str} | "
        f"energy: {energy_str} | sarcasm: {sarcasm_str} | locus: {locus_str} | "
        f"open_loop: {open_loop_str} | i_ratio: {i_ratio_str} | focus: {focus_str}]"
    )

    lines = [header]
    if highlight_row is not None:
        lines.append(f'Highlight: "{str(highlight_row["quote"]).strip()}"')
        if highlight_row["why_notable"]:
            lines.append(f"Why notable: {str(highlight_row['why_notable']).strip()}")
    if snippet:
        lines.append(f"Excerpt: {snippet}")
    return "\n".join(lines)


def load_dossier_context(profile_dir: Path) -> str | None:
    dossier_path = profile_dir / "dossier.json"
    if not dossier_path.exists():
        return None
    try:
        data = json.loads(dossier_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    summary = data.get("profile_summary")
    if not isinstance(summary, dict):
        return None
    headline = str(summary.get("headline") or "").strip()
    raw_archetypes = summary.get("archetypes")
    archetype_labels: list[str] = []
    if isinstance(raw_archetypes, list):
        for item in raw_archetypes[:2]:
            if isinstance(item, dict) and item.get("label"):
                label = str(item["label"]).strip()
                fit = str(item.get("fit") or "").strip()
                archetype_labels.append(f"{label} ({fit})" if fit else label)
    if not headline and not archetype_labels:
        return None

    parts: list[str] = []
    if headline:
        parts.append(f"Headline: {headline}")
    if archetype_labels:
        parts.append(f"Archetypes: {', '.join(archetype_labels)}")
    return (
        "[BASELINE PROFILE CONTEXT — high-level longitudinal summary; "
        "do NOT cite as a factual [#entry_id] receipt]\n"
        + " | ".join(parts)
    )


def build_rag_system_prompt(
    context_blocks: Sequence[str],
    *,
    dossier_context: str | None = None,
) -> str:
    sections = [RAG_SYSTEM_PROMPT]
    if dossier_context:
        sections.append(dossier_context)
    if context_blocks:
        sections.append("[RETRIEVED ARCHIVE EXCERPTS]\n" + "\n\n".join(context_blocks))
    else:
        sections.append("[NO MATCHING ARCHIVE EXCERPTS FOUND FOR CURRENT FILTERS]")
    return "\n\n".join(sections)


def normalize_messages_for_bedrock(
    messages: Sequence[ChatMessageInput],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, str]] = []
    for msg in messages:
        content = msg.content.strip()
        if not content:
            continue
        if not normalized:
            if msg.role == "assistant":
                # Bedrock converse requires the first message to be from the user.
                continue
            normalized.append({"role": msg.role, "content": content})
            continue
        if normalized[-1]["role"] == msg.role:
            normalized[-1]["content"] = f"{normalized[-1]['content']}\n\n{content}"
        else:
            normalized.append({"role": msg.role, "content": content})

    return [
        {"role": item["role"], "content": [{"text": item["content"]}]}
        for item in normalized
    ]


def call_ollama_chat(
    messages: Sequence[ChatMessageInput],
    *,
    system_prompt: str,
    base_url: str,
    model_id: str,
    client: httpx.Client | None = None,
) -> str:
    url = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model_id,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            *[{"role": m.role, "content": m.content} for m in messages],
        ],
        "options": {"temperature": 0.2},
    }
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=120.0)
    try:
        try:
            resp = http_client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise RAGProviderError(
                status_code=503,
                detail=f"Ollama unreachable at {base_url}: {exc}",
            ) from exc
    finally:
        if owns_client:
            http_client.close()

    if resp.status_code == 404:
        raise RAGProviderError(
            status_code=502,
            detail=(
                f"Ollama model '{model_id}' not found at {base_url}. "
                f"Pull it with `ollama pull {model_id}` or select another model."
            ),
        )
    if resp.status_code >= 400:
        raise RAGProviderError(
            status_code=502,
            detail=f"Ollama error (HTTP {resp.status_code}) at {base_url}.",
        )

    try:
        data = resp.json()
        raw_text = str(data["message"]["content"])
    except (ValueError, KeyError, TypeError) as exc:
        raise RAGProviderError(
            status_code=502,
            detail=f"Unexpected Ollama response format: {exc}",
        ) from exc

    return _strip_think_tags(raw_text)


def call_bedrock_chat(
    messages: Sequence[ChatMessageInput],
    *,
    system_prompt: str,
    model_id: str,
    aws_region: str,
    client: Any | None = None,
) -> str:
    import boto3
    from botocore.exceptions import ClientError

    br_client = (
        client
        if client is not None
        else boto3.client("bedrock-runtime", region_name=aws_region)
    )
    bedrock_messages = normalize_messages_for_bedrock(messages)
    if not bedrock_messages:
        raise RAGProviderError(status_code=422, detail="No user message provided.")

    try:
        resp = br_client.converse(
            modelId=model_id,
            system=[{"text": system_prompt}],
            messages=bedrock_messages,
            inferenceConfig={"temperature": 0.2, "maxTokens": 2048},
        )
    except ClientError as exc:
        error_info = exc.response.get("Error", {}) if isinstance(exc.response, dict) else {}
        code = str(error_info.get("Code", "ClientError"))
        raise RAGProviderError(
            status_code=502,
            detail=f"Bedrock error ({code}) for model '{model_id}': {error_info.get('Message', str(exc))}",
        ) from exc
    except Exception as exc:
        raise RAGProviderError(
            status_code=502,
            detail=f"Bedrock request failed: {type(exc).__name__}: {exc}",
        ) from exc

    stop_reason = resp.get("stopReason")
    if stop_reason in ("content_filtered", "guardrail_intervened"):
        return (
            "The selected Bedrock model declined to respond to this prompt due to its "
            "safety filter. You can switch to Local Only (Ollama) to keep processing fully local."
        )

    blocks = resp.get("output", {}).get("message", {}).get("content", [])
    raw_text = "".join(
        str(block["text"])
        for block in blocks
        if isinstance(block, dict) and "text" in block
    )
    return _strip_think_tags(raw_text)


def get_chat_models_status(
    *,
    db_path: Path,
    profile_dir: Path,
    settings: Settings | None = None,
    ollama_client: httpx.Client | None = None,
) -> dict[str, Any]:
    resolved = settings if settings is not None else get_settings()

    ollama_available = False
    ollama_models: list[str] = []
    ollama_error: str | None = None

    owns_client = ollama_client is None
    http_client = ollama_client if ollama_client is not None else httpx.Client(timeout=2.5)
    try:
        try:
            resp = http_client.get(f"{resolved.ollama_base_url.rstrip('/')}/api/tags")
            if resp.status_code == 200:
                data = resp.json()
                raw_models = data.get("models", []) if isinstance(data, dict) else []
                for item in raw_models:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "").strip()
                    if not name or "embed" in name.lower():
                        continue
                    ollama_models.append(name)
                ollama_available = True
            else:
                ollama_error = f"HTTP {resp.status_code} from {resolved.ollama_base_url}/api/tags"
        except (httpx.HTTPError, ValueError) as exc:
            ollama_error = str(exc)
    finally:
        if owns_client:
            http_client.close()

    ollama_models = _dedupe_preserve_order(ollama_models)
    if resolved.ollama_chat_model and resolved.ollama_chat_model not in ollama_models:
        if ollama_models:
            ollama_models.append(resolved.ollama_chat_model)
        else:
            ollama_models = [resolved.ollama_chat_model]

    bedrock_models = _dedupe_preserve_order(
        [
            resolved.bedrock_chat_model_id,
            resolved.bedrock_model_id,
            *_BEDROCK_FALLBACK_MODELS,
        ]
    )

    emb_model: str | None = None
    if db_path.exists():
        conn = get_connection(db_path, read_only=True)
        try:
            emb_model = _select_embedding_model(conn, provider="ollama", settings=resolved)
        finally:
            conn.close()

    return {
        "default_provider": "ollama",
        "ollama": {
            "available": ollama_available,
            "base_url": resolved.ollama_base_url,
            "default_model": resolved.ollama_chat_model,
            "models": ollama_models,
            "error": ollama_error,
        },
        "bedrock": {
            "available": True,
            "region": resolved.aws_region,
            "default_model": resolved.bedrock_chat_model_id,
            "models": bedrock_models,
        },
        "hybrid": {
            "available": emb_model is not None,
            "embedding_model": emb_model,
            "requires_bedrock_embed": bool(emb_model and emb_model.startswith("bedrock:")),
        },
        "dossier_context_available": load_dossier_context(profile_dir) is not None,
    }


def run_rag_chat(
    *,
    request: ChatRequest,
    db_path: Path,
    profile_dir: Path,
    settings: Settings | None = None,
    ollama_client: httpx.Client | None = None,
    bedrock_client: Any | None = None,
    bedrock_embed_client: Any | None = None,
) -> dict[str, Any]:
    resolved = settings if settings is not None else get_settings()
    model_id = (request.model or "").strip()
    if not model_id:
        model_id = (
            resolved.ollama_chat_model
            if request.provider == "ollama"
            else resolved.bedrock_chat_model_id
        )

    query_text, tokens = _augment_query_text(request.messages)
    sources, context_blocks, effective_mode = retrieve_sources(
        db_path,
        query_text=query_text,
        tokens=tokens,
        filters=request.filters,
        provider=request.provider,
        mode=request.mode,
        settings=resolved,
        ollama_client=ollama_client,
        bedrock_embed_client=bedrock_embed_client,
    )

    dossier_context = (
        load_dossier_context(profile_dir) if request.include_dossier_context else None
    )

    if not sources:
        return {
            "reply": NO_RESULTS_REPLY,
            "sources": [],
            "provider": request.provider,
            "retrieval_mode": effective_mode,
            "model": model_id,
            "used_dossier_context": dossier_context is not None,
        }

    system_prompt = build_rag_system_prompt(
        context_blocks,
        dossier_context=dossier_context,
    )

    if request.provider == "ollama":
        reply = call_ollama_chat(
            request.messages,
            system_prompt=system_prompt,
            base_url=resolved.ollama_base_url,
            model_id=model_id,
            client=ollama_client,
        )
    else:
        reply = call_bedrock_chat(
            request.messages,
            system_prompt=system_prompt,
            model_id=model_id,
            aws_region=resolved.aws_region,
            client=bedrock_client,
        )

    return {
        "reply": reply,
        "sources": sources,
        "provider": request.provider,
        "retrieval_mode": effective_mode,
        "model": model_id,
        "used_dossier_context": dossier_context is not None,
    }
