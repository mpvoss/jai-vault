from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import numpy as np

from src.config import get_settings
from src.db import get_connection, init_db
from src.ingest import derive_folder_context

logger = logging.getLogger(__name__)

EmbedProvider = Literal["ollama", "openai-compat", "gemini", "bedrock"]
EmbedTarget = Literal["entry", "highlight"]

DEFAULT_BEDROCK_EMBED_MODEL = "amazon.titan-embed-text-v2:0"
DEFAULT_BEDROCK_MIN_INTERVAL = 0.08
DEFAULT_BEDROCK_WORKERS = 2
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

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BATCH_SIZE = 32

_BULLET_PREFIX = r"[ \t●•○◦▪▫‣⁃\-]*"
_BOILERPLATE_LINE_RE = re.compile(
    rf"^{_BULLET_PREFIX}(?:"
    r"[●•○◦▪▫‣⁃][ \t]*"
    r"|(?:pre|post)[ \t\-]?journal[.:\s]*"
    r"|(?:journal|pending|todo|asdf)[ \t]*:?"
    r"|(?:feelings|emotions)[ \t]*:[ \t]*todo\b.*"
    r"|firstly,[ \t]*do you wanna read some of what you['’]ve previously written\??.*"
    r"|are these long term goals still up to date\??.*"
    r")[ \t]*$",
    re.IGNORECASE,
)
_LABEL_PREFIX_RE = re.compile(
    rf"^{_BULLET_PREFIX}(?:fv|coding time)[ \t]*:[ \t]*",
    re.IGNORECASE,
)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def strip_template_prefixes(text: str) -> str:
    """Strip recurring journal template headers/boilerplate before embedding.

    Preserves substantive text after label prefixes like ``FV:`` or
    ``Coding time:`` and falls back to the original trimmed text if every line
    would be removed. Does not modify stored database rows.
    """
    if not text:
        return ""
    cleaned_lines: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        if _BOILERPLATE_LINE_RE.match(stripped):
            continue
        without_prefix = _LABEL_PREFIX_RE.sub("", raw_line).strip()
        if not without_prefix:
            continue
        cleaned_lines.append(without_prefix)

    result = _MULTI_BLANK_RE.sub("\n\n", "\n".join(cleaned_lines)).strip()
    return result if result else text.strip()


def normalize_and_serialize(raw_vec: Sequence[float] | np.ndarray) -> tuple[bytes, int]:
    vec = np.asarray(raw_vec, dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec = vec / norm
    return vec.astype(np.float32, copy=False).tobytes(), int(vec.shape[0])


def deserialize_vector(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32).copy()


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


def _resolve_stored_model_name(provider: EmbedProvider, model_name: str) -> str:
    if provider == "bedrock" and not model_name.startswith("bedrock:"):
        return f"bedrock:{model_name}"
    return model_name


class _RatePacer:
    """Thread-safe minimum-interval pacer to prevent bursting Bedrock rate limits."""

    def __init__(self, min_interval: float) -> None:
        self._min_interval = max(0.0, float(min_interval))
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        if self._min_interval <= 0.0:
            return
        with self._lock:
            now = time.monotonic()
            delay = self._next_allowed - now
            if delay > 0.0:
                self._next_allowed += self._min_interval
            else:
                self._next_allowed = now + self._min_interval
                delay = 0.0
        if delay > 0.0:
            time.sleep(delay)


def _invoke_bedrock_embed(
    br_client: Any,
    *,
    model_id: str,
    text: str,
    max_retries: int = 8,
    base_backoff: float = 0.5,
    max_backoff: float = 20.0,
    pacer: _RatePacer | None = None,
) -> np.ndarray:
    api_model_id = model_id.removeprefix("bedrock:")
    payload = json.dumps({"inputText": text, "normalize": True})
    for attempt in range(max_retries + 1):
        if pacer is not None:
            pacer.wait()
        try:
            resp = br_client.invoke_model(
                modelId=api_model_id,
                contentType="application/json",
                accept="application/json",
                body=payload,
            )
            raw_body = resp["body"]
            body_bytes = raw_body.read() if hasattr(raw_body, "read") else raw_body
            data = json.loads(body_bytes)
            return np.asarray(data["embedding"], dtype=np.float32)
        except Exception as exc:
            err_code = ""
            response_attr = getattr(exc, "response", None)
            if isinstance(response_attr, dict):
                err_code = str(response_attr.get("Error", {}).get("Code", ""))
            retryable = err_code in _RETRYABLE_BEDROCK_CODES or (
                err_code == "" and "throttl" in str(exc).lower()
            )
            if attempt < max_retries and retryable:
                sleep_s = min(max_backoff, base_backoff * (2**attempt)) + random.uniform(
                    0.0, 0.5
                )
                log_fn = logger.warning if attempt >= 2 else logger.debug
                log_fn(
                    "Bedrock embed retry %d/%d after %s (sleep %.2fs)",
                    attempt + 1,
                    max_retries,
                    err_code or type(exc).__name__,
                    sleep_s,
                )
                time.sleep(sleep_s)
                continue
            raise
    raise RuntimeError("Unreachable Bedrock embed retry loop exit")


def embed_texts(
    texts: Sequence[str],
    *,
    provider: EmbedProvider = "ollama",
    model_name: str = "nomic-embed-text",
    base_url: str = "http://127.0.0.1:11434",
    gemini_api_key: str = "",
    aws_region: str = "us-east-1",
    bedrock_client: Any | None = None,
    client: httpx.Client | None = None,
) -> list[np.ndarray]:
    if not texts:
        return []

    if provider == "bedrock":
        br_client = bedrock_client
        if br_client is None:
            import boto3

            br_client = boto3.client("bedrock-runtime", region_name=aws_region)
        return [
            _invoke_bedrock_embed(br_client, model_id=model_name, text=text)
            for text in texts
        ]

    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=60.0)
    try:
        if provider == "ollama":
            url = f"{base_url.rstrip('/')}/api/embed"
            resp = http_client.post(
                url,
                json={"model": model_name, "input": list(texts)},
            )
            resp.raise_for_status()
            raw_embeddings = resp.json()["embeddings"]
            return [np.asarray(vec, dtype=np.float32) for vec in raw_embeddings]

        if provider == "openai-compat":
            url = f"{base_url.rstrip('/')}/embeddings"
            resp = http_client.post(
                url,
                json={"model": model_name, "input": list(texts)},
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            ordered = sorted(data, key=lambda x: int(x["index"]))
            return [np.asarray(item["embedding"], dtype=np.float32) for item in ordered]

        if provider == "gemini":
            if not gemini_api_key:
                raise ValueError("GEMINI_API_KEY is required when EMBED_PROVIDER=gemini")
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:batchEmbedContents"
            )
            payload = {
                "requests": [
                    {
                        "model": f"models/{model_name}",
                        "content": {"parts": [{"text": text}]},
                    }
                    for text in texts
                ]
            }
            resp = http_client.post(
                url,
                headers={"x-goog-api-key": gemini_api_key},
                json=payload,
            )
            resp.raise_for_status()
            items = resp.json()["embeddings"]
            return [np.asarray(item["values"], dtype=np.float32) for item in items]

        raise ValueError(f"Unsupported embedding provider: {provider!r}")
    finally:
        if owns_client:
            http_client.close()


def upsert_embedding(
    conn: sqlite3.Connection,
    *,
    target_type: EmbedTarget,
    target_id: int,
    model_name: str,
    raw_vec: Sequence[float] | np.ndarray,
) -> int:
    blob, dims = normalize_and_serialize(raw_vec)
    with conn:
        conn.execute(
            """
            INSERT INTO embeddings (target_type, target_id, model_name, vector_blob, dimensions)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(target_type, target_id, model_name) DO UPDATE SET
                vector_blob = excluded.vector_blob,
                dimensions = excluded.dimensions,
                created_at = CURRENT_TIMESTAMP
            """,
            (target_type, target_id, model_name, blob, dims),
        )
    return dims


def _load_missing_targets(
    conn: sqlite3.Connection,
    target_type: EmbedTarget,
    model_name: str,
    limit: int | None = None,
) -> list[tuple[int, str]]:
    if target_type == "highlight":
        sql = """
            SELECT h.id, h.category, h.quote
            FROM highlights h
            WHERE h.muted = 0
              AND NOT EXISTS (
                  SELECT 1 FROM embeddings emb
                  WHERE emb.target_type = 'highlight'
                    AND emb.target_id = h.id
                    AND emb.model_name = ?
              )
            ORDER BY h.id ASC
        """
        rows = conn.execute(sql, (model_name,)).fetchall()
        items = [
            (int(r["id"]), f"{r['category']}: {strip_template_prefixes(str(r['quote']))}")
            for r in rows
        ]
    else:
        sql = """
            SELECT e.id, e.title, e.content, e.source_file, e.entry_tags_json
            FROM entries e
            WHERE NOT EXISTS (
                  SELECT 1 FROM embeddings emb
                  WHERE emb.target_type = 'entry'
                    AND emb.target_id = e.id
                    AND emb.model_name = ?
              )
            ORDER BY e.id ASC
        """
        rows = conn.execute(sql, (model_name,)).fetchall()
        items = []
        for r in rows:
            header_lines: list[str] = []
            folder_ctx = derive_folder_context(str(r["source_file"]))
            if folder_ctx:
                header_lines.append(f"Folder: {folder_ctx}")
            entry_tags = _parse_json_list(r["entry_tags_json"])
            if entry_tags:
                header_lines.append(f"Tags: {', '.join(entry_tags[:12])}")
            if r["title"]:
                header_lines.append(str(r["title"]))
            body = strip_template_prefixes(str(r["content"]))
            full = f"{'\n'.join(header_lines)}\n{body}" if header_lines else body
            items.append((int(r["id"]), full[:8000]))

    if limit is not None:
        return items[:limit]
    return items


def backfill_embeddings(
    conn: sqlite3.Connection,
    *,
    provider: EmbedProvider = "ollama",
    model_name: str = "nomic-embed-text",
    base_url: str = "http://127.0.0.1:11434",
    gemini_api_key: str = "",
    aws_region: str = "us-east-1",
    bedrock_client: Any | None = None,
    max_workers: int | None = None,
    min_interval: float | None = None,
    target: Literal["all", "highlight", "entry"] = "all",
    limit: int | None = None,
    batch_size: int = _BATCH_SIZE,
    client: httpx.Client | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, int]:
    targets: list[EmbedTarget] = (
        ["entry", "highlight"] if target == "all" else [target]
    )
    stored_model_name = _resolve_stored_model_name(provider, model_name)
    counts = {"entry": 0, "highlight": 0}
    remaining = limit

    resolved_workers = (
        int(max_workers)
        if max_workers is not None
        else (DEFAULT_BEDROCK_WORKERS if provider == "bedrock" else 1)
    )
    effective_workers = max(1, resolved_workers)
    resolved_interval = (
        float(min_interval)
        if min_interval is not None
        else (DEFAULT_BEDROCK_MIN_INTERVAL if provider == "bedrock" else 0.0)
    )
    pacer = _RatePacer(resolved_interval) if provider == "bedrock" else None

    br_client = bedrock_client
    if provider == "bedrock" and br_client is None:
        import boto3
        from botocore.config import Config

        br_client = boto3.client(
            "bedrock-runtime",
            region_name=aws_region,
            config=Config(max_pool_connections=max(10, effective_workers * 2)),
        )

    owns_client = client is None and provider != "bedrock"
    http_client = (
        client
        if client is not None
        else (httpx.Client(timeout=60.0) if provider != "bedrock" else None)
    )
    try:
        target_batches: list[tuple[EmbedTarget, list[tuple[int, str]]]] = []
        total_all = 0
        for ttype in targets:
            if remaining is not None and remaining <= 0:
                break
            missing = _load_missing_targets(conn, ttype, stored_model_name, limit=remaining)
            if not missing:
                continue
            target_batches.append((ttype, missing))
            total_all += len(missing)
            if remaining is not None:
                remaining -= len(missing)

        completed_all = 0
        if progress_callback is not None:
            progress_callback(0, total_all)

        for ttype, missing in target_batches:
            if cancel_event is not None and cancel_event.is_set():
                break
            total_missing = len(missing)
            logger.info(
                "Backfilling %d %s embeddings (provider=%s, model=%s, workers=%d, min_interval=%.2fs)",
                total_missing,
                ttype,
                provider,
                stored_model_name,
                effective_workers,
                resolved_interval,
            )
            for start in range(0, total_missing, batch_size):
                if cancel_event is not None and cancel_event.is_set():
                    break
                batch = missing[start : start + batch_size]
                batch_ids = [item[0] for item in batch]
                batch_texts = [item[1] for item in batch]
                if provider == "bedrock" and len(batch_texts) > 0:
                    if effective_workers > 1 and len(batch_texts) > 1:
                        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
                            vectors = list(
                                pool.map(
                                    lambda text: _invoke_bedrock_embed(
                                        br_client,
                                        model_id=model_name,
                                        text=text,
                                        pacer=pacer,
                                    ),
                                    batch_texts,
                                )
                            )
                    else:
                        vectors = [
                            _invoke_bedrock_embed(
                                br_client,
                                model_id=model_name,
                                text=text,
                                pacer=pacer,
                            )
                            for text in batch_texts
                        ]
                else:
                    vectors = embed_texts(
                        batch_texts,
                        provider=provider,
                        model_name=model_name,
                        base_url=base_url,
                        gemini_api_key=gemini_api_key,
                        aws_region=aws_region,
                        bedrock_client=br_client,
                        client=http_client,
                    )
                with conn:
                    for tid, vec in zip(batch_ids, vectors, strict=True):
                        blob, dims = normalize_and_serialize(vec)
                        conn.execute(
                            """
                            INSERT INTO embeddings (target_type, target_id, model_name, vector_blob, dimensions)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(target_type, target_id, model_name) DO UPDATE SET
                                vector_blob = excluded.vector_blob,
                                dimensions = excluded.dimensions,
                                created_at = CURRENT_TIMESTAMP
                            """,
                            (ttype, tid, stored_model_name, blob, dims),
                        )
                        counts[ttype] += 1
                        completed_all += 1
                if progress_callback is not None:
                    progress_callback(completed_all, total_all)
                if counts[ttype] % 512 == 0 or counts[ttype] == total_missing:
                    logger.info(
                        "Progress %s: %d / %d",
                        ttype,
                        counts[ttype],
                        total_missing,
                    )
    finally:
        if owns_client and http_client is not None:
            http_client.close()

    return counts


def _parse_iso_date(value: str | None) -> datetime | None:
    if not value or not _ISO_DATE_RE.match(value):
        return None
    return datetime.strptime(value, "%Y-%m-%d")


def find_paired_highlight(
    conn: sqlite3.Connection,
    *,
    anchor_highlight_id: int,
    model_name: str,
    min_similarity: float = 0.72,
    cooldown_days: int = 90,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    anchor_row = conn.execute(
        """
        SELECT
            h.id AS highlight_id,
            h.entry_id,
            e.entry_date,
            emb.vector_blob
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        JOIN embeddings emb
          ON emb.target_type = 'highlight'
         AND emb.target_id = h.id
         AND emb.model_name = ?
        WHERE h.id = ?
        """,
        (model_name, anchor_highlight_id),
    ).fetchone()
    if anchor_row is None:
        return None

    anchor_vec = deserialize_vector(anchor_row["vector_blob"])
    anchor_entry_id = int(anchor_row["entry_id"])
    anchor_dt = _parse_iso_date(anchor_row["entry_date"])

    resolved_now = now_utc if now_utc is not None else datetime.now(UTC)
    cutoff_utc = (resolved_now - timedelta(days=cooldown_days)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    rows = conn.execute(
        """
        SELECT
            h.id AS highlight_id,
            h.entry_id,
            h.quote,
            h.category,
            e.source_type,
            e.entry_date,
            e.title,
            emb.vector_blob
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        JOIN embeddings emb
          ON emb.target_type = 'highlight'
         AND emb.target_id = h.id
         AND emb.model_name = ?
        WHERE h.muted = 0
          AND h.id != ?
          AND h.entry_id != ?
          AND NOT EXISTS (
              SELECT 1 FROM delivery_log dl
              WHERE dl.highlight_id = h.id
                AND dl.sent_at >= ?
          )
        ORDER BY h.id ASC
        """,
        (model_name, anchor_highlight_id, anchor_entry_id, cutoff_utc),
    ).fetchall()
    if not rows:
        return None

    book_candidates: list[sqlite3.Row] = []
    historical_candidates: list[sqlite3.Row] = []
    for row in rows:
        if row["source_type"] == "book" or row["category"] == "book_idea":
            book_candidates.append(row)
        elif row["source_type"] in ("journal", "therapy") and anchor_dt is not None:
            cand_dt = _parse_iso_date(row["entry_date"])
            if cand_dt is not None and (anchor_dt - cand_dt).days >= 180:
                historical_candidates.append(row)

    def _best_match(pool: list[sqlite3.Row]) -> dict[str, Any] | None:
        if not pool:
            return None
        matrix = np.vstack([deserialize_vector(r["vector_blob"]) for r in pool])
        sims = matrix @ anchor_vec
        best_idx = int(np.argmax(sims))
        best_sim = float(sims[best_idx])
        if best_sim < min_similarity:
            return None
        best_row = pool[best_idx]
        return {
            "highlight_id": int(best_row["highlight_id"]),
            "entry_id": int(best_row["entry_id"]),
            "quote": str(best_row["quote"]),
            "title": best_row["title"],
            "entry_date": best_row["entry_date"],
            "source_type": str(best_row["source_type"]),
            "similarity": round(best_sim, 4),
        }

    book_match = _best_match(book_candidates)
    if book_match is not None:
        return book_match
    return _best_match(historical_candidates)


def detect_recurring_loops(
    conn: sqlite3.Connection,
    *,
    target_type: Literal["highlight", "entry"] = "highlight",
    model_name: str,
    min_similarity: float = 0.80,
    min_gap_days: int = 180,
    max_gap_days: int = 730,
    min_text_len: int = 40,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if target_type == "highlight":
        rows = conn.execute(
            """
            SELECT
                h.id AS target_id,
                h.entry_id,
                h.quote AS text,
                h.tags_json,
                h.entities_json,
                e.source_type,
                e.entry_date,
                emb.vector_blob
            FROM highlights h
            JOIN entries e ON e.id = h.entry_id
            JOIN embeddings emb
              ON emb.target_type = 'highlight'
             AND emb.target_id = h.id
             AND emb.model_name = ?
            WHERE h.muted = 0
              AND e.source_type IN ('journal', 'therapy')
              AND e.entry_date IS NOT NULL
            ORDER BY e.entry_date ASC, h.id ASC
            """,
            (model_name,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT
                e.id AS target_id,
                e.id AS entry_id,
                SUBSTR(e.content, 1, 240) AS text,
                '[]' AS tags_json,
                '[]' AS entities_json,
                e.source_type,
                e.entry_date,
                emb.vector_blob
            FROM entries e
            JOIN embeddings emb
              ON emb.target_type = 'entry'
             AND emb.target_id = e.id
             AND emb.model_name = ?
            WHERE e.source_type IN ('journal', 'therapy')
              AND e.entry_date IS NOT NULL
            ORDER BY e.entry_date ASC, e.id ASC
            """,
            (model_name,),
        ).fetchall()

    dated_rows: list[tuple[sqlite3.Row, datetime]] = []
    for row in rows:
        if target_type == "highlight" and len(str(row["text"] or "").strip()) < min_text_len:
            continue
        dt = _parse_iso_date(row["entry_date"])
        if dt is not None:
            dated_rows.append((row, dt))

    if len(dated_rows) < 2:
        return []

    matrix = np.vstack([deserialize_vector(r["vector_blob"]) for r, _ in dated_rows])
    sim_matrix = matrix @ matrix.T

    candidates: list[dict[str, Any]] = []
    n = len(dated_rows)
    for i in range(n):
        row_i, dt_i = dated_rows[i]
        tags_i = set(_parse_json_list(row_i["tags_json"]))
        ents_i = set(_parse_json_list(row_i["entities_json"]))
        for j in range(i + 1, n):
            sim = float(sim_matrix[i, j])
            if sim < min_similarity:
                continue
            row_j, dt_j = dated_rows[j]
            gap_days = abs((dt_j - dt_i).days)
            if not (min_gap_days <= gap_days <= max_gap_days):
                continue

            tags_j = set(_parse_json_list(row_j["tags_json"]))
            ents_j = set(_parse_json_list(row_j["entities_json"]))
            candidates.append(
                {
                    "target_type": target_type,
                    "similarity": round(sim, 4),
                    "gap_days": gap_days,
                    "a": {
                        "id": int(row_i["target_id"]),
                        "entry_id": int(row_i["entry_id"]),
                        "entry_date": str(row_i["entry_date"]),
                        "source_type": str(row_i["source_type"]),
                        "text": str(row_i["text"]),
                    },
                    "b": {
                        "id": int(row_j["target_id"]),
                        "entry_id": int(row_j["entry_id"]),
                        "entry_date": str(row_j["entry_date"]),
                        "source_type": str(row_j["source_type"]),
                        "text": str(row_j["text"]),
                    },
                    "shared_tags": sorted(tags_i & tags_j),
                    "shared_entities": sorted(ents_i & ents_j),
                }
            )

    candidates.sort(key=lambda item: (-item["similarity"], -item["gap_days"]))

    # Deduplicate so each highlight ID and normalized quote appears at most once
    deduped: list[dict[str, Any]] = []
    used_ids: set[int] = set()
    used_norm_texts: set[str] = set()
    for pair in candidates:
        id_a = int(pair["a"]["id"])
        id_b = int(pair["b"]["id"])
        norm_a = " ".join(str(pair["a"]["text"]).lower().split())
        norm_b = " ".join(str(pair["b"]["text"]).lower().split())
        if id_a in used_ids or id_b in used_ids:
            continue
        if norm_a in used_norm_texts or norm_b in used_norm_texts:
            continue
        used_ids.add(id_a)
        used_ids.add(id_b)
        used_norm_texts.add(norm_a)
        used_norm_texts.add(norm_b)
        deduped.append(pair)
        if len(deduped) >= limit:
            break

    return deduped


def _scale_to_unit_range(coords: np.ndarray) -> np.ndarray:
    scaled = np.zeros_like(coords, dtype=np.float64)
    for col in range(coords.shape[1]):
        col_vals = coords[:, col]
        c_min = float(col_vals.min())
        c_max = float(col_vals.max())
        span = c_max - c_min
        if span > 1e-12:
            scaled[:, col] = 2.0 * (col_vals - c_min) / span - 1.0
        else:
            scaled[:, col] = 0.0
    return scaled


def compute_lifemap_2d(
    conn: sqlite3.Connection,
    *,
    model_name: str,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            h.id AS highlight_id,
            h.entry_id,
            h.quote,
            h.category,
            h.score,
            h.valence,
            h.energy,
            h.tags_json,
            h.entities_json,
            e.entry_date,
            e.source_type,
            emb.vector_blob
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        JOIN embeddings emb
          ON emb.target_type = 'highlight'
         AND emb.target_id = h.id
         AND emb.model_name = ?
        WHERE h.muted = 0
        ORDER BY h.id ASC
        """,
        (model_name,),
    ).fetchall()

    if len(rows) < 3:
        return []

    matrix = np.vstack([deserialize_vector(r["vector_blob"]) for r in rows])
    coords: np.ndarray | None = None

    if len(rows) >= 10:
        try:
            import umap  # type: ignore[import-not-found]

            reducer = umap.UMAP(n_components=2, metric="cosine", random_state=42)
            coords = np.asarray(reducer.fit_transform(matrix), dtype=np.float64)
        except ImportError:
            coords = None

    if coords is None:
        centered = matrix - matrix.mean(axis=0, keepdims=True)
        _, _, vt = np.linalg.svd(centered, full_matrices=False)
        if vt.shape[0] >= 2:
            coords = centered @ vt[:2].T
        else:
            first = centered @ vt[:1].T
            coords = np.hstack([first, np.zeros_like(first)])

    scaled = _scale_to_unit_range(coords)
    results: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        results.append(
            {
                "highlight_id": int(row["highlight_id"]),
                "entry_id": int(row["entry_id"]),
                "x": round(float(scaled[idx, 0]), 4),
                "y": round(float(scaled[idx, 1]), 4),
                "quote": str(row["quote"]),
                "category": str(row["category"]),
                "score": int(row["score"]),
                "valence": row["valence"],
                "energy": row["energy"],
                "entry_date": row["entry_date"],
                "source_type": str(row["source_type"]),
                "tags": _parse_json_list(row["tags_json"]),
                "entities": _parse_json_list(row["entities_json"]),
            }
        )
    return results


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-embed",
        description="Backfill L2-normalized embeddings, detect recurring loops, and project Life Map",
    )
    parser.add_argument("--db-path", type=Path, default=None)
    parser.add_argument(
        "--provider",
        choices=("ollama", "openai-compat", "gemini", "bedrock"),
        default=None,
    )
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument(
        "--target",
        choices=("all", "highlight", "entry"),
        default="all",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--workers",
        "--max-workers",
        dest="workers",
        type=int,
        default=None,
        help="Concurrent requests (default: 2 for bedrock, 1 otherwise)",
    )
    parser.add_argument(
        "--min-interval",
        type=float,
        default=None,
        help="Minimum seconds between Bedrock requests (default: 0.08)",
    )
    parser.add_argument("--show-loops", action="store_true")
    parser.add_argument("--min-similarity", type=float, default=0.85)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    db_path: Path = args.db_path if args.db_path is not None else settings.db_path
    provider: EmbedProvider = (
        args.provider if args.provider is not None else settings.embed_provider  # type: ignore[assignment]
    )
    if args.model is not None:
        model_name = args.model
    elif provider == "bedrock":
        model_name = settings.bedrock_embed_model_id or DEFAULT_BEDROCK_EMBED_MODEL
    else:
        model_name = settings.embed_model
    stored_model_name = _resolve_stored_model_name(provider, model_name)

    if args.show_loops:
        if not db_path.exists():
            print("No vault.db found; 0 recurring loops.")
            return 0
        conn = get_connection(db_path, read_only=True)
        try:
            loops = detect_recurring_loops(
                conn,
                target_type="entry" if args.target == "entry" else "highlight",
                model_name=stored_model_name,
                min_similarity=args.min_similarity,
            )
        finally:
            conn.close()
        print(f"=== Recurring Loops ({len(loops)}) ===")
        for idx, loop in enumerate(loops, start=1):
            print(
                f"{idx:2d}. sim={loop['similarity']:.3f} gap={loop['gap_days']}d | "
                f"{loop['a']['entry_date']} <-> {loop['b']['entry_date']}\n"
                f"    A: {loop['a']['text'][:90]}\n"
                f"    B: {loop['b']['text'][:90]}"
            )
        return 0

    init_db(db_path)
    conn = get_connection(db_path)
    try:
        counts = backfill_embeddings(
            conn,
            provider=provider,
            model_name=model_name,
            base_url=settings.embed_base_url,
            gemini_api_key=settings.gemini_api_key,
            aws_region=settings.aws_region,
            max_workers=args.workers,
            min_interval=args.min_interval,
            target=args.target,
            limit=args.limit,
        )
    finally:
        conn.close()

    print(
        f"Embedded entries={counts['entry']}, highlights={counts['highlight']} "
        f"(provider={provider}, model={stored_model_name})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
