from __future__ import annotations

import argparse
import difflib
import json
import logging
import math
import random
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
from botocore.exceptions import ClientError

from src.config import get_settings
from src.db import (
    VALID_CATEGORIES,
    VALID_LOCUS,
    compute_chunk_hash,
    get_chunk_status,
    get_connection,
    get_highlights_for_entry,
    init_db,
    list_entries,
    record_processed_chunk,
)
from src.ingest import derive_folder_context

logger = logging.getLogger(__name__)

LLMStatus = Literal["ok", "content_filtered", "error"]

_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_HYPHEN_BREAK_RE = re.compile(r"([A-Za-z])-\s*\n\s*([a-z])")
_LEADING_BULLET_RE = re.compile(r"^[\s•·●○◦▪▫\-*]+")
_WHITESPACE_RE = re.compile(r"\s+")

_QUOTE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2033": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
    }
)

_RETRYABLE_BEDROCK_CODES = frozenset(
    {
        "ThrottlingException",
        "ServiceUnavailableException",
        "ModelTimeoutException",
    }
)
_RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})
_EXCLUDED_ENTITIES = frozenset({"self", "author", "me", "i"})

SYSTEM_PROMPT = """You are a careful archivist extracting rare, high-signal verbatim highlights from a person's private archives (journals, therapy notes, reflections, or book notes).

Return ONLY valid JSON matching the schema below, with no commentary before or after.

Core Extraction Rules:
1. Mundane logistics, routine work updates, weather, errands, or filler days MUST return {"highlights": []}. Never force extraction.
2. "quote" MUST be copied verbatim from inside <chunk>...</chunk>. Preserve exact wording, profanity, dark humor, anger, and self-deprecation without bowdlerizing, censoring, fixing grammar, or inserting "..." ellipses.
3. "category": one of "insight", "funny", "pattern", "goal", "book_idea" (prefer "book_idea" or "insight" when Source: book).
4. "tags": 1 to 3 concise lowercase theme tags (e.g. ["career", "anxiety"], ["dating", "humor"]).
5. "score": integer 1 to 5 (5 = unforgettable realization or genuinely hilarious line; 4 = strong standalone reflection or idea worth revisiting months later; 3 = moderately notable; 1-2 = routine).
6. "why_notable": one short sentence explaining why this quote stands out.
- When `Folder`, `Author Tags`, or `Linked Notes` appear in the input header, use them as context: prefer reusing relevant `Author Tags` (or their leaf tag after `/`) in `tags`, and include relevant `Linked Notes` in `entities` when that person, project, or place is genuinely discussed in `<chunk>`.

Category calibration:
- Treat "insight" strictly as a fallback. Whenever a quote fits "pattern" (recurring habit, tendency, or cycle), "goal" (stated intention, priority, or commitment), "funny" (humor, self-deprecation, or sarcasm), or "book_idea" (external concept or reference), use that more specific category instead.

Score calibration (1-5):
- 5: Exceptional, rare, standout quote (aim for top ~10-15% of entries).
- 4: Strong, genuinely worth resurfacing months later (~25-30%).
- 3: Useful context or minor observation (~40-50%).
- 1-2: Routine, low-signal, or boilerplate (skip or score low).

Optional Longitudinal Metadata Fields (include on every highlight):
7. "valence": float from -1.0 (heavy/negative) to +1.0 (light/positive).
8. "energy": integer 1 (flat/drained) to 5 (wired/anxious/ecstatic).
9. "emotions": 1 to 3 lowercase emotion labels (e.g. ["frustration", "humor"], ["gratitude", "relief"]).
10. "sarcasm_flag": boolean (true if the quote uses dark humor, irony, or sarcastic exaggeration).
11. "locus_of_control": one of "internal", "external", "mixed".
12. "entities": 0 to 4 normalized names of specific people, projects, or places genuinely discussed (e.g. ["Valeria", "CAM Project", "Italy"]). Explicitly exclude the author themself ("I", "Self", "Matthew"), generic nouns ("friends", "coworker"), and figures invoked purely as expletives ("Jesus" in profanity).
13. "is_open_loop": boolean (true if the quote expresses an unresolved worry, pending life/work decision, or testable prediction about the future).

Target JSON shape:
{
  "highlights": [
    {
      "quote": "exact verbatim text from the source",
      "category": "insight",
      "tags": ["career", "boundaries"],
      "score": 4,
      "why_notable": "one short sentence explaining why this stands out",
      "valence": -0.3,
      "energy": 4,
      "emotions": ["frustration", "humor"],
      "sarcasm_flag": true,
      "locus_of_control": "internal",
      "entities": ["CAM Project"],
      "is_open_loop": false
    }
  ]
}

Example 1 (Mundane logistics -> empty):
Input:
Source: journal | Date: 2024-02-12
<chunk>
Picked up groceries, answered routine Slack messages, and did laundry. Felt a little tired by 9pm so went to bed early.
</chunk>
Output:
{"highlights": []}

Example 2 (Dense raw entry -> 2 extracts):
Input:
Source: journal | Date: 2024-08-19
<chunk>
I keep thinking if I quit the CAM Project next quarter I'll finally stop dreading Mondays, or maybe I'll just drag the same panic somewhere else. Either way, my sleep schedule is held together by spite and cold brew at this point, which is honestly hilarious.
</chunk>
Output:
{
  "highlights": [
    {
      "quote": "I keep thinking if I quit the CAM Project next quarter I'll finally stop dreading Mondays, or maybe I'll just drag the same panic somewhere else.",
      "category": "insight",
      "tags": ["career", "anxiety"],
      "score": 5,
      "why_notable": "Sharp self-awareness questioning whether a job change fixes an internal pattern.",
      "valence": -0.4,
      "energy": 4,
      "emotions": ["uncertainty", "anxiety"],
      "sarcasm_flag": false,
      "locus_of_control": "internal",
      "entities": ["CAM Project"],
      "is_open_loop": true
    },
    {
      "quote": "my sleep schedule is held together by spite and cold brew at this point, which is honestly hilarious.",
      "category": "funny",
      "tags": ["humor", "burnout"],
      "score": 4,
      "why_notable": "Wry self-deprecating line capturing burnout with real comedic voice.",
      "valence": -0.2,
      "energy": 3,
      "emotions": ["humor", "exhaustion"],
      "sarcasm_flag": true,
      "locus_of_control": "mixed",
      "entities": [],
      "is_open_loop": false
    }
  ]
}"""


@dataclass(frozen=True)
class LLMCallResult:
    status: LLMStatus
    raw_text: str
    model_used: str
    error_detail: str | None = None


@dataclass
class PreprocessStats:
    entries_scanned: int = 0
    chunks_total: int = 0
    chunks_processed: int = 0
    chunks_skipped: int = 0
    status_ok: int = 0
    status_content_filtered: int = 0
    status_error: int = 0
    highlights_saved: int = 0
    highlights_dropped_score: int = 0
    highlights_dropped_verbatim: int = 0
    highlights_dropped_dup: int = 0
    total_words: int = 0


def build_user_prompt(
    source_type: str,
    entry_date: str | None,
    title: str | None,
    chunk_text: str,
    *,
    folder_context: str | None = None,
    author_tags: Sequence[str] = (),
    linked_notes: Sequence[str] = (),
) -> str:
    meta_parts = [f"Source: {source_type}"]
    if entry_date:
        meta_parts.append(f"Date: {entry_date}")
    if title:
        meta_parts.append(f"Title: {title}")
    if folder_context:
        meta_parts.append(f"Folder: {folder_context}")
    if author_tags:
        meta_parts.append(f"Author Tags: {', '.join(list(author_tags)[:10])}")
    if linked_notes:
        meta_parts.append(f"Linked Notes: {', '.join(list(linked_notes)[:10])}")
    header = " | ".join(meta_parts)
    return f"{header}\n<chunk>\n{chunk_text}\n</chunk>"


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


def _decompose_blocks(
    text: str, max_words: int
) -> list[tuple[str, int, str]]:
    """Return list of (block_text, word_count, join_sep_before_block)."""
    blocks: list[tuple[str, int, str]] = []
    paragraphs = [p.strip() for p in _PARAGRAPH_SPLIT_RE.split(text.strip()) if p.strip()]

    for p_idx, para in enumerate(paragraphs):
        p_sep = "\n\n" if p_idx > 0 else ""
        p_wc = len(para.split())
        if p_wc <= max_words:
            blocks.append((para, p_wc, p_sep))
            continue

        lines = [ln.strip() for ln in para.split("\n") if ln.strip()]
        for l_idx, line in enumerate(lines):
            l_sep = p_sep if l_idx == 0 else "\n"
            l_wc = len(line.split())
            if l_wc <= max_words:
                blocks.append((line, l_wc, l_sep))
                continue

            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(line) if s.strip()]
            for s_idx, sent in enumerate(sentences):
                s_sep = l_sep if s_idx == 0 else " "
                blocks.append((sent, len(sent.split()), s_sep))

    return blocks


def _join_blocks(blocks: list[tuple[str, int, str]]) -> str:
    if not blocks:
        return ""
    parts = [blocks[0][0]]
    for text, _, sep in blocks[1:]:
        parts.append(sep or "\n")
        parts.append(text)
    return "".join(parts)


def chunk_entry_text(
    text: str,
    target_min_words: int = 400,
    max_words: int = 800,
    overlap_max_words: int = 120,
) -> list[str]:
    del target_min_words  # Kept in signature per spec contract.
    stripped = text.strip()
    if not stripped:
        return []
    if len(stripped.split()) <= max_words:
        return [stripped]

    blocks = _decompose_blocks(stripped, max_words)
    chunks: list[str] = []
    cur_overlap: list[tuple[str, int, str]] = []
    idx = 0
    n = len(blocks)

    while idx < n:
        cur: list[tuple[str, int, str]] = []
        cur_words = 0

        # Seed from previous chunk tail when continuing.
        if cur_overlap:
            for blk in cur_overlap:
                if cur_words + blk[1] <= max_words:
                    cur.append(blk)
                    cur_words += blk[1]

        added_new = 0
        while idx < n:
            blk = blocks[idx]
            if cur and cur_words + blk[1] > max_words:
                if added_new == 0:
                    # Drop overlap so we always advance past blk.
                    cur = []
                    cur_words = 0
                else:
                    break
            cur.append(blk)
            cur_words += blk[1]
            idx += 1
            added_new += 1

        chunks.append(_join_blocks(cur))

        if idx >= n:
            break

        # Build overlap tail strictly shorter than cur so chunking always progresses.
        tail: list[tuple[str, int, str]] = []
        tail_words = 0
        for blk in reversed(cur[1:] if len(cur) > 1 else []):
            if tail_words + blk[1] <= overlap_max_words:
                tail.append(blk)
                tail_words += blk[1]
            else:
                break
        if not tail and len(cur) > 1 and cur[-1][1] <= 200:
            tail = [cur[-1]]
        else:
            tail.reverse()

        cur_overlap = tail

    return chunks


def call_bedrock(
    user_prompt: str,
    *,
    model_id: str,
    aws_region: str = "us-east-1",
    client: Any | None = None,
    system_prompt: str = SYSTEM_PROMPT,
    max_retries: int = 3,
    base_backoff: float = 1.0,
) -> LLMCallResult:
    model_used = f"bedrock:{model_id}"
    if client is None:
        import boto3

        client = boto3.client("bedrock-runtime", region_name=aws_region)

    for attempt in range(max_retries + 1):
        try:
            resp = client.converse(
                modelId=model_id,
                system=[{"text": system_prompt}],
                messages=[{"role": "user", "content": [{"text": user_prompt}]}],
                inferenceConfig={"temperature": 0.15, "maxTokens": 2500},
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
            return LLMCallResult(
                status="ok",
                raw_text=raw_text,
                model_used=model_used,
            )
        except ClientError as exc:
            error_info = exc.response.get("Error", {})
            code = str(error_info.get("Code", ""))
            msg = str(exc)
            combined_lower = f"{code} {msg}".lower()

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

            if code in _RETRYABLE_BEDROCK_CODES and attempt < max_retries:
                if base_backoff > 0:
                    jitter = random.uniform(0.8, 1.3)
                    time.sleep(base_backoff * (2**attempt) * jitter)
                continue

            return LLMCallResult(
                status="error",
                raw_text="",
                model_used=model_used,
                error_detail=msg,
            )
        except Exception as exc:
            return LLMCallResult(
                status="error",
                raw_text="",
                model_used=model_used,
                error_detail=str(exc),
            )

    return LLMCallResult(
        status="error",
        raw_text="",
        model_used=model_used,
        error_detail="Exceeded maximum retries",
    )


def call_openai_compat(
    user_prompt: str,
    *,
    base_url: str,
    model_id: str,
    api_key: str = "EMPTY",
    client: httpx.Client | None = None,
    system_prompt: str = SYSTEM_PROMPT,
    max_retries: int = 3,
    base_backoff: float = 1.0,
    model_used_prefix: str = "openai-compat",
) -> LLMCallResult:
    model_used = f"{model_used_prefix}:{model_id}"
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key and api_key != "EMPTY":
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model_id,
        "temperature": 0.15,
        "max_tokens": 2500,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=120.0)
    try:
        for attempt in range(max_retries + 1):
            try:
                resp = http_client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                if attempt < max_retries:
                    if base_backoff > 0:
                        time.sleep(base_backoff * (2**attempt))
                    continue
                return LLMCallResult(
                    status="error",
                    raw_text="",
                    model_used=model_used,
                    error_detail=str(exc),
                )

            if resp.status_code in _RETRYABLE_HTTP_STATUSES:
                if attempt < max_retries:
                    if base_backoff > 0:
                        time.sleep(base_backoff * (2**attempt))
                    continue
                return LLMCallResult(
                    status="error",
                    raw_text="",
                    model_used=model_used,
                    error_detail=f"HTTP {resp.status_code}: {resp.text[:200]}",
                )

            if resp.status_code >= 400:
                return LLMCallResult(
                    status="error",
                    raw_text="",
                    model_used=model_used,
                    error_detail=f"HTTP {resp.status_code}: {resp.text[:200]}",
                )

            try:
                data = resp.json()
                choice = data["choices"][0]
                if choice.get("finish_reason") == "content_filter":
                    return LLMCallResult(
                        status="content_filtered",
                        raw_text="",
                        model_used=model_used,
                    )
                content = choice.get("message", {}).get("content") or ""
                return LLMCallResult(
                    status="ok",
                    raw_text=str(content),
                    model_used=model_used,
                )
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                return LLMCallResult(
                    status="error",
                    raw_text="",
                    model_used=model_used,
                    error_detail=f"Invalid response payload: {exc}",
                )
    finally:
        if owns_client:
            http_client.close()

    return LLMCallResult(
        status="error",
        raw_text="",
        model_used=model_used,
        error_detail="Exceeded maximum retries",
    )


def _coerce_bool_flag(value: Any) -> int:
    return 1 if value in (True, 1, "1", "true", "True") else 0


def _coerce_valence(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return round(max(-1.0, min(1.0, parsed)), 3)


def _coerce_energy(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return max(1, min(5, int(round(parsed))))


def _coerce_emotions(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        norm = item.strip().lower()
        if not norm or norm in seen:
            continue
        seen.add(norm)
        cleaned.append(norm)
        if len(cleaned) >= 5:
            break
    return cleaned or None


def _coerce_entities(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    cleaned: list[str] = []
    seen_lower: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        norm = item.strip().strip("*'\"`").strip()
        if not norm or len(norm) > 40:
            continue
        lower = norm.lower()
        if lower in _EXCLUDED_ENTITIES or lower in seen_lower:
            continue
        seen_lower.add(lower)
        cleaned.append(norm)
        if len(cleaned) >= 6:
            break
    return cleaned or None


def _coerce_locus(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    norm = value.strip().lower()
    return norm if norm in VALID_LOCUS else None


def _extract_json_object(raw_text: str) -> str | None:
    cleaned = _THINK_TAG_RE.sub("", raw_text).strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    return cleaned[start : end + 1]


def parse_highlights_json(raw_text: str) -> list[dict[str, Any]] | None:
    json_str = _extract_json_object(raw_text)
    if json_str is None:
        return None

    try:
        payload = json.loads(json_str)
    except ValueError:
        return None

    if not isinstance(payload, dict):
        return None
    raw_items = payload.get("highlights")
    if not isinstance(raw_items, list):
        return None

    valid_items: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue

        quote = item.get("quote")
        if not isinstance(quote, str) or len(quote.strip()) < 12:
            continue

        raw_cat = item.get("category")
        if not isinstance(raw_cat, str):
            continue
        category = raw_cat.strip().lower()
        if category not in VALID_CATEGORIES:
            continue

        raw_score = item.get("score")
        if isinstance(raw_score, bool):
            continue
        try:
            score = int(raw_score)
        except (TypeError, ValueError):
            continue
        if not (1 <= score <= 5):
            continue

        raw_tags = item.get("tags")
        tags: list[str] = []
        if isinstance(raw_tags, list):
            for tag in raw_tags:
                if isinstance(tag, str) and tag.strip():
                    tags.append(tag.strip().lower())
                    if len(tags) >= 5:
                        break

        why_notable_raw = item.get("why_notable")
        why_notable = (
            why_notable_raw.strip()
            if isinstance(why_notable_raw, str) and why_notable_raw.strip()
            else None
        )

        valid_items.append(
            {
                "quote": quote.strip(),
                "category": category,
                "tags_json": json.dumps(tags),
                "score": score,
                "why_notable": why_notable,
                "valence": _coerce_valence(item.get("valence")),
                "energy": _coerce_energy(item.get("energy")),
                "emotions": _coerce_emotions(item.get("emotions")),
                "sarcasm_flag": _coerce_bool_flag(item.get("sarcasm_flag")),
                "locus_of_control": _coerce_locus(item.get("locus_of_control")),
                "entities": _coerce_entities(item.get("entities")),
                "is_open_loop": _coerce_bool_flag(item.get("is_open_loop")),
            }
        )

    return valid_items


def normalize_for_match(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text)
    norm = _HYPHEN_BREAK_RE.sub(r"\1\2", norm)
    norm = norm.translate(_QUOTE_TRANS)
    norm = _LEADING_BULLET_RE.sub("", norm)
    norm = norm.strip()
    while len(norm) >= 2 and norm[0] == norm[-1] and norm[0] in ('"', "'"):
        norm = norm[1:-1].strip()
    norm = _WHITESPACE_RE.sub(" ", norm).strip().lower()
    return norm


def verify_verbatim(quote: str, chunk: str) -> tuple[bool, int]:
    norm_quote = normalize_for_match(quote)
    norm_chunk = normalize_for_match(chunk)
    if not norm_quote or not norm_chunk:
        return (False, 0)

    if norm_quote in norm_chunk:
        return (True, 1)

    quote_words = norm_quote.split()
    chunk_words = norm_chunk.split()
    k = len(quote_words)
    m = len(chunk_words)
    if m == 0:
        return (False, 0)

    best_ratio = 0.0
    min_win = max(1, k - 2)
    max_win = min(m, k + 2)
    matcher = difflib.SequenceMatcher(None, a="", b=norm_quote)

    for win_len in range(min_win, max_win + 1):
        for start in range(0, m - win_len + 1):
            candidate = " ".join(chunk_words[start : start + win_len])
            matcher.set_seq1(candidate)
            if matcher.quick_ratio() < 0.85:
                continue
            ratio = matcher.ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                if best_ratio >= 0.92:
                    return (True, 1)

    if best_ratio >= 0.85:
        return (True, 0)
    return (False, 0)


def _is_duplicate_quote(norm_new: str, existing_norm_quotes: list[str]) -> bool:
    for norm_existing in existing_norm_quotes:
        if norm_new in norm_existing or norm_existing in norm_new:
            return True
        if difflib.SequenceMatcher(None, norm_new, norm_existing).ratio() >= 0.85:
            return True
    return False


def run_concurrent_preprocess(
    conn: sqlite3.Connection,
    chunks: list[dict[str, Any]],
    process_chunk_fn: Callable[[dict[str, Any]], Any],
    save_result_fn: Callable[[sqlite3.Connection, dict[str, Any], Any], str],
    max_workers: int = 4,
    batch_commit_size: int = 10,
    progress_interval_s: float = 3.0,
    progress_callback: Callable[[int, int, dict[str, int], float | None], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, int]:
    """
    Runs LLM extraction concurrently while keeping all SQLite writes
    strictly on the main thread.
    """
    total = len(chunks)
    if total == 0:
        print("Nothing to process.")
        return {}

    effective_workers = max(1, int(max_workers))
    effective_batch = max(1, int(batch_commit_size))
    counts: dict[str, int] = {}
    start_t = time.time()
    next_print_at = start_t + max(0.05, float(progress_interval_s))
    completed = 0
    uncommitted = 0
    interrupted = False

    def _compute_eta(now: float) -> float | None:
        elapsed = now - start_t
        rate = completed / elapsed if elapsed > 0 else 0.0
        if rate > 0:
            return max(0.0, (total - completed) / rate)
        return None

    def _print_progress(now: float) -> None:
        eta_s = _compute_eta(now)
        if eta_s is not None:
            eta_str = f"{int(eta_s // 60)}m{int(eta_s % 60):02d}s"
        else:
            eta_str = "calculating..."
        print(
            f"[{completed:>4}/{total}] "
            f"({completed / total * 100:5.1f}%) | "
            f"ok:{counts.get('ok', 0)} "
            f"filt:{counts.get('content_filtered', 0)} "
            f"err:{counts.get('error', 0)} | "
            f"ETA: {eta_str}",
            flush=True,
        )

    executor = ThreadPoolExecutor(max_workers=effective_workers)
    try:
        future_to_chunk = {
            executor.submit(process_chunk_fn, chunk): chunk
            for chunk in chunks
        }
        pending = set(future_to_chunk.keys())

        while pending:
            if cancel_event is not None and cancel_event.is_set():
                interrupted = True
                logger.info("Preprocess cancelled — committing completed chunks and cancelling queued work.")
                executor.shutdown(wait=False, cancel_futures=True)
                break

            remaining_wait = max(0.0, min(0.5, next_print_at - time.time()))
            done, pending = wait(
                pending,
                timeout=remaining_wait,
                return_when=FIRST_COMPLETED,
            )

            for future in done:
                chunk = future_to_chunk[future]
                try:
                    result = future.result()
                    status = save_result_fn(conn, chunk, result)
                except Exception as exc:
                    status = save_result_fn(
                        conn,
                        chunk,
                        LLMCallResult(
                            status="error",
                            raw_text="",
                            model_used="unknown",
                            error_detail=str(exc),
                        ),
                    )

                counts[status] = counts.get(status, 0) + 1
                completed += 1
                uncommitted += 1

                if uncommitted >= effective_batch:
                    conn.commit()
                    uncommitted = 0

                if progress_callback is not None:
                    progress_callback(completed, total, dict(counts), _compute_eta(time.time()))

                if cancel_event is not None and cancel_event.is_set():
                    interrupted = True
                    executor.shutdown(wait=False, cancel_futures=True)
                    break

            if interrupted:
                break

            now = time.time()
            if now >= next_print_at or not pending:
                _print_progress(now)
                next_print_at = now + max(0.05, float(progress_interval_s))
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted — committing completed chunks and cancelling queued work...")
        executor.shutdown(wait=False, cancel_futures=True)
    finally:
        if uncommitted > 0:
            conn.commit()
        if not interrupted:
            executor.shutdown(wait=True)

    return counts


def process_entries(
    *,
    db_path: Path,
    llm_callable: Callable[[str], LLMCallResult] | None = None,
    provider: str = "bedrock",
    model_id: str | None = None,
    source_filter: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
    limit_entries: int | None = None,
    limit_chunks: int | None = None,
    retry_filtered: bool = False,
    retry_errors: bool = False,
    dry_run: bool = False,
    max_workers: int = 4,
    batch_commit_size: int = 10,
    progress_callback: Callable[[int, int, dict[str, int], float | None], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> PreprocessStats:
    settings = get_settings()
    if provider == "bedrock":
        resolved_model = model_id or settings.bedrock_model_id
    elif provider == "ollama":
        resolved_model = model_id or settings.ollama_chat_model
    else:
        resolved_model = model_id or settings.openai_compat_model
    effective_workers = max(1, int(max_workers))
    stats = PreprocessStats()

    owned_http_client: httpx.Client | None = None
    if llm_callable is None and not dry_run:
        if provider == "bedrock":
            import boto3
            from botocore.config import Config

            bedrock_client = boto3.client(
                "bedrock-runtime",
                region_name=settings.aws_region,
                config=Config(max_pool_connections=max(10, effective_workers * 2)),
            )

            def _invoke(prompt: str) -> LLMCallResult:
                return call_bedrock(
                    prompt,
                    model_id=resolved_model,
                    aws_region=settings.aws_region,
                    client=bedrock_client,
                )

            llm_callable = _invoke
        else:
            pool_size = max(10, effective_workers * 2)
            owned_http_client = httpx.Client(
                timeout=120.0,
                limits=httpx.Limits(
                    max_connections=pool_size,
                    max_keepalive_connections=pool_size,
                ),
            )
            if provider == "ollama":
                base_url = f"{settings.ollama_base_url.rstrip('/')}/v1"
                api_key = "EMPTY"
                prefix = "ollama"
            else:
                base_url = settings.openai_compat_base_url
                api_key = settings.openai_compat_api_key
                prefix = "openai-compat"

            def _invoke(prompt: str) -> LLMCallResult:
                return call_openai_compat(
                    prompt,
                    base_url=base_url,
                    model_id=resolved_model,
                    api_key=api_key,
                    client=owned_http_client,
                    model_used_prefix=prefix,
                )

            llm_callable = _invoke

    if dry_run:
        conn = get_connection(db_path, read_only=True)
    else:
        init_db(db_path)
        conn = get_connection(db_path)

    retry_statuses: set[str] = set()
    if retry_filtered:
        retry_statuses.add("content_filtered")
    if retry_errors:
        retry_statuses.add("error")

    try:
        entries = list_entries(
            conn,
            source_type=None if source_filter == "all" else source_filter,
        )
        if limit_entries is not None:
            entries = entries[:limit_entries]

        pending_chunks: list[dict[str, Any]] = []
        existing_norm_quotes_by_entry: dict[int, list[str]] = {}

        for entry in entries:
            stats.entries_scanned += 1
            source_type = str(entry["source_type"])
            entry_id = int(entry["id"])
            chunks = chunk_entry_text(str(entry["content"]))

            existing_norm_quotes_by_entry[entry_id] = [
                normalize_for_match(str(h["quote"]))
                for h in get_highlights_for_entry(conn, entry_id, include_muted=True)
            ]

            for chunk_index, chunk_text in enumerate(chunks):
                if limit_chunks is not None and len(pending_chunks) >= limit_chunks:
                    break

                stats.chunks_total += 1
                chunk_hash = compute_chunk_hash(source_type, chunk_text)
                prior_status = get_chunk_status(conn, chunk_hash)

                if retry_statuses:
                    if prior_status not in retry_statuses:
                        stats.chunks_skipped += 1
                        continue
                elif prior_status is not None:
                    stats.chunks_skipped += 1
                    continue

                stats.total_words += len(chunk_text.split())
                if dry_run:
                    stats.chunks_processed += 1
                    pending_chunks.append({"entry_id": entry_id})
                    continue

                entry_keys = entry.keys()
                author_tags = (
                    _parse_json_list(entry["entry_tags_json"])
                    if "entry_tags_json" in entry_keys
                    else []
                )
                linked_notes = (
                    _parse_json_list(entry["entry_links_json"])
                    if "entry_links_json" in entry_keys
                    else []
                )
                pending_chunks.append(
                    {
                        "entry_id": entry_id,
                        "source_type": source_type,
                        "entry_date": entry["entry_date"],
                        "title": entry["title"],
                        "folder_context": derive_folder_context(str(entry["source_file"])),
                        "author_tags": author_tags,
                        "linked_notes": linked_notes,
                        "chunk_index": chunk_index,
                        "chunk_text": chunk_text,
                        "chunk_hash": chunk_hash,
                    }
                )

            if limit_chunks is not None and len(pending_chunks) >= limit_chunks:
                break

        if dry_run or not pending_chunks:
            return stats

        assert llm_callable is not None

        def _process_chunk(chunk: dict[str, Any]) -> LLMCallResult:
            user_prompt = build_user_prompt(
                source_type=chunk["source_type"],
                entry_date=chunk["entry_date"],
                title=chunk["title"],
                chunk_text=chunk["chunk_text"],
                folder_context=chunk.get("folder_context"),
                author_tags=chunk.get("author_tags", ()),
                linked_notes=chunk.get("linked_notes", ()),
            )
            return llm_callable(user_prompt)

        def _save_result(
            db_conn: sqlite3.Connection,
            chunk: dict[str, Any],
            result: LLMCallResult | dict[str, Any],
        ) -> str:
            entry_id = int(chunk["entry_id"])
            chunk_index = int(chunk["chunk_index"])
            chunk_hash = str(chunk["chunk_hash"])
            chunk_text = str(chunk["chunk_text"])
            stats.chunks_processed += 1

            if isinstance(result, dict):
                status_val = str(result.get("status", "error"))
                raw_text = str(result.get("raw_text", ""))
                model_used = str(result.get("model_used", "unknown"))
                error_detail = result.get("error") or result.get("error_detail")
                llm_res = LLMCallResult(
                    status=status_val if status_val in ("ok", "content_filtered", "error") else "error",  # type: ignore[arg-type]
                    raw_text=raw_text,
                    model_used=model_used,
                    error_detail=str(error_detail) if error_detail else None,
                )
            else:
                llm_res = result

            if llm_res.status == "content_filtered":
                logger.warning(
                    "Chunk content-filtered (entry_id=%d, chunk_index=%d, model=%s): %s",
                    entry_id,
                    chunk_index,
                    llm_res.model_used,
                    llm_res.error_detail or "guardrail/content_filter",
                )
                record_processed_chunk(
                    db_conn,
                    entry_id=entry_id,
                    chunk_index=chunk_index,
                    chunk_hash=chunk_hash,
                    model_used=llm_res.model_used,
                    status="content_filtered",
                    highlights=(),
                )
                stats.status_content_filtered += 1
                return "content_filtered"

            if llm_res.status == "error":
                logger.error(
                    "Chunk LLM error (entry_id=%d, chunk_index=%d, model=%s): %s",
                    entry_id,
                    chunk_index,
                    llm_res.model_used,
                    llm_res.error_detail or "unknown error",
                )
                record_processed_chunk(
                    db_conn,
                    entry_id=entry_id,
                    chunk_index=chunk_index,
                    chunk_hash=chunk_hash,
                    model_used=llm_res.model_used,
                    status="error",
                    highlights=(),
                )
                stats.status_error += 1
                return "error"

            parsed = parse_highlights_json(llm_res.raw_text)
            if parsed is None:
                logger.error(
                    "Chunk returned unparseable JSON (entry_id=%d, chunk_index=%d, model=%s, response_len=%d)",
                    entry_id,
                    chunk_index,
                    llm_res.model_used,
                    len(llm_res.raw_text),
                )
                record_processed_chunk(
                    db_conn,
                    entry_id=entry_id,
                    chunk_index=chunk_index,
                    chunk_hash=chunk_hash,
                    model_used=llm_res.model_used,
                    status="error",
                    highlights=(),
                )
                stats.status_error += 1
                return "error"

            existing_norm_quotes = existing_norm_quotes_by_entry.setdefault(entry_id, [])
            accepted: list[dict[str, Any]] = []
            for cand in parsed:
                if cand["score"] < 3:
                    stats.highlights_dropped_score += 1
                    continue

                ok, verified_flag = verify_verbatim(cand["quote"], chunk_text)
                if not ok:
                    stats.highlights_dropped_verbatim += 1
                    continue

                norm_q = normalize_for_match(cand["quote"])
                if _is_duplicate_quote(norm_q, existing_norm_quotes):
                    stats.highlights_dropped_dup += 1
                    continue

                cand["verified_verbatim"] = verified_flag
                existing_norm_quotes.append(norm_q)
                accepted.append(cand)

            saved_count = record_processed_chunk(
                db_conn,
                entry_id=entry_id,
                chunk_index=chunk_index,
                chunk_hash=chunk_hash,
                model_used=llm_res.model_used,
                status="ok",
                highlights=accepted,
            )
            stats.status_ok += 1
            stats.highlights_saved += saved_count
            return "ok"

        run_concurrent_preprocess(
            conn=conn,
            chunks=pending_chunks,
            process_chunk_fn=_process_chunk,
            save_result_fn=_save_result,
            max_workers=effective_workers,
            batch_commit_size=batch_commit_size,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )
    finally:
        conn.close()
        if owned_http_client is not None:
            owned_http_client.close()

    return stats


def format_stats(stats: PreprocessStats, *, dry_run: bool = False) -> str:
    est_tokens = int(stats.total_words * 1.35)
    mode = "DRY RUN" if dry_run else "RUN COMPLETE"
    lines = [
        f"=== Personal Digest Preprocess ({mode}) ===",
        f"  Entries scanned         : {stats.entries_scanned}",
        f"  Chunks total / skipped  : {stats.chunks_total} / {stats.chunks_skipped}",
        f"  Chunks processed        : {stats.chunks_processed}",
        f"  Total words             : {stats.total_words} (~{est_tokens} input tokens)",
    ]
    if not dry_run:
        lines.extend(
            [
                f"  Status ok/filt/err      : {stats.status_ok} / {stats.status_content_filtered} / {stats.status_error}",
                f"  Highlights saved        : {stats.highlights_saved}",
                f"  Dropped (score/verb/dup): {stats.highlights_dropped_score} / {stats.highlights_dropped_verbatim} / {stats.highlights_dropped_dup}",
            ]
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-preprocess",
        description="Extract verbatim highlights and longitudinal metadata from vault.db entries",
    )
    parser.add_argument("--db-path", type=Path, default=None)
    parser.add_argument("--provider", choices=("bedrock", "ollama", "openai-compat"), default=None)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument(
        "--source-type",
        choices=("all", "journal", "therapy", "book", "reflection"),
        default="all",
    )
    parser.add_argument("--limit-entries", type=int, default=None)
    parser.add_argument("--limit-chunks", type=int, default=None)
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--batch-commit-size", type=int, default=10)
    parser.add_argument("--retry-filtered", action="store_true")
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    db_path: Path = args.db_path if args.db_path is not None else settings.db_path
    provider: str = args.provider if args.provider is not None else settings.llm_provider

    if args.dry_run and not db_path.exists():
        logger.info("Database does not exist at %s; nothing to preprocess.", db_path)
        print(format_stats(PreprocessStats(), dry_run=True))
        return 0

    stats = process_entries(
        db_path=db_path,
        provider=provider,
        model_id=args.model,
        source_filter=args.source_type,
        limit_entries=args.limit_entries,
        limit_chunks=args.limit_chunks,
        retry_filtered=args.retry_filtered,
        retry_errors=args.retry_errors,
        dry_run=args.dry_run,
        max_workers=args.max_workers,
        batch_commit_size=args.batch_commit_size,
    )
    print(format_stats(stats, dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
