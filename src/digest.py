from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from src.config import Settings, get_settings
from src.db import VALID_SOURCE_TYPES, get_connection, log_delivery

logger = logging.getLogger(__name__)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SOURCE_LABELS = {
    "journal": "Journal",
    "therapy": "Therapy",
    "book": "Book",
    "reflection": "Reflection",
}


def compute_weight(score: int, boost_count: int) -> float:
    base = max(1, score - 2) ** 2
    boost_multiplier = 1.0 + 0.5 * min(max(boost_count, 0), 10)
    return float(base) * boost_multiplier


def _weighted_sample_without_replacement(
    items: Sequence[dict[str, Any]],
    k: int,
    rng: random.Random,
) -> list[dict[str, Any]]:
    if k <= 0 or not items:
        return []
    pool = list(items)
    if k >= len(pool):
        # Preserve weighted order without replacement for determinism.
        selected: list[dict[str, Any]] = []
    else:
        selected = []

    target = min(k, len(pool))
    for _ in range(target):
        weights = [
            compute_weight(int(item["score"]), int(item["boost_count"]))
            for item in pool
        ]
        total = sum(weights)
        pick = rng.uniform(0.0, total)
        acc = 0.0
        chosen_idx = len(pool) - 1
        for idx, w in enumerate(weights):
            acc += w
            if pick <= acc:
                chosen_idx = idx
                break
        selected.append(pool.pop(chosen_idx))
    return selected


def _is_prior_year_on_this_day(entry_date: str | None, today_local: date) -> bool:
    if not entry_date or not _ISO_DATE_RE.match(entry_date):
        return False
    return (
        entry_date[5:10] == today_local.strftime("%m-%d")
        and int(entry_date[:4]) < today_local.year
    )


def select_daily_highlights(
    conn: sqlite3.Connection,
    *,
    source_types: Sequence[str] = VALID_SOURCE_TYPES,
    per_source: int = 1,
    min_score: int = 4,
    cooldown_days: int = 90,
    today_local: date | None = None,
    now_utc: datetime | None = None,
    rng: random.Random | None = None,
) -> list[tuple[dict[str, Any], bool]]:
    resolved_today = today_local if today_local is not None else datetime.now().date()
    resolved_now = now_utc if now_utc is not None else datetime.now(UTC)
    resolved_rng = rng if rng is not None else random.Random()
    cutoff_utc = (resolved_now - timedelta(days=cooldown_days)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    picks: list[tuple[dict[str, Any], bool]] = []
    for source_type in source_types:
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
                e.source_type,
                e.source_file,
                e.entry_date,
                e.title
            FROM highlights h
            JOIN entries e ON e.id = h.entry_id
            WHERE e.source_type = :source_type
              AND h.muted = 0
              AND h.score >= :min_score
              AND NOT EXISTS (
                  SELECT 1
                  FROM delivery_log dl
                  WHERE dl.highlight_id = h.id
                    AND dl.sent_at >= :cutoff_utc
              )
            ORDER BY h.id ASC
            """,
            {
                "source_type": source_type,
                "min_score": min_score,
                "cutoff_utc": cutoff_utc,
            },
        ).fetchall()

        if not rows:
            logger.info("No eligible highlights for source_type=%s", source_type)
            continue

        candidates = [dict(row) for row in rows]
        on_this_day_pool = [
            c for c in candidates if _is_prior_year_on_this_day(c["entry_date"], resolved_today)
        ]
        otd_ids = {int(c["highlight_id"]) for c in on_this_day_pool}
        general_pool = [c for c in candidates if int(c["highlight_id"]) not in otd_ids]

        otd_selected = _weighted_sample_without_replacement(
            on_this_day_pool, per_source, resolved_rng
        )
        for item in otd_selected:
            picks.append((item, True))

        remaining = per_source - len(otd_selected)
        if remaining > 0:
            general_selected = _weighted_sample_without_replacement(
                general_pool, remaining, resolved_rng
            )
            for item in general_selected:
                picks.append((item, False))

    return picks


def _format_display_date(entry_date: str) -> str:
    dt = datetime.strptime(entry_date, "%Y-%m-%d").date()
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}"


def _parse_tags(tags_json: str | None) -> list[str]:
    if not tags_json:
        return []
    try:
        parsed = json.loads(tags_json)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(t).strip() for t in parsed if str(t).strip()]


def build_ntfy_payload(
    candidate: Mapping[str, Any],
    settings: Settings,
    *,
    is_on_this_day: bool = False,
    paired_note: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    source_type = str(candidate["source_type"])
    source_label = _SOURCE_LABELS.get(source_type, source_type.capitalize())
    entry_date = candidate.get("entry_date")
    title_val = candidate.get("title")

    if entry_date and _ISO_DATE_RE.match(str(entry_date)):
        header = f"{source_label} - {_format_display_date(str(entry_date))}"
        if is_on_this_day:
            header = f"{header} (On This Day)"
    elif title_val:
        header = f"{source_label} - {title_val}"
    else:
        header = source_label

    quote = str(candidate["quote"])
    category = str(candidate["category"])
    tags = _parse_tags(candidate.get("tags_json"))
    meta_line = category
    if tags:
        meta_line = f"{category} | {' '.join(f'#{t}' for t in tags)}"

    message = f'"{quote}"\n\n{meta_line}'
    if paired_note is not None:
        paired_label = str(
            paired_note.get("label") or paired_note.get("title") or "Related"
        )
        paired_quote = str(paired_note.get("quote", ""))
        message = f'{message}\n\nPaired ({paired_label}): "{paired_quote}"'

    base = settings.feedback_base_url.rstrip("/")
    hid = int(candidate["highlight_id"])
    eid = int(candidate["entry_id"])
    context_url = f"{base}/entry/{eid}?highlight_id={hid}"

    return {
        "topic": settings.ntfy_topic,
        "title": header,
        "message": message,
        "click": context_url,
        "actions": [
            {
                "action": "http",
                "label": "Keep",
                "url": f"{base}/feedback/{hid}/keep",
                "method": "POST",
                "clear": False,
            },
            {
                "action": "http",
                "label": "Mute",
                "url": f"{base}/feedback/{hid}/mute",
                "method": "POST",
                "clear": True,
            },
            {
                "action": "view",
                "label": "Context",
                "url": context_url,
            },
        ],
    }


def publish_highlight(
    payload: Mapping[str, Any],
    settings: Settings,
    *,
    client: httpx.Client | None = None,
) -> None:
    url = f"{settings.ntfy_base_url.rstrip('/')}/"
    headers = {"Content-Type": "application/json"}
    if settings.ntfy_token:
        headers["Authorization"] = f"Bearer {settings.ntfy_token}"

    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=30.0)
    try:
        resp = http_client.post(url, headers=headers, json=dict(payload))
        resp.raise_for_status()
    finally:
        if owns_client:
            http_client.close()


def _format_paired_label(match: Mapping[str, Any]) -> str:
    source_type = str(match["source_type"])
    source_label = _SOURCE_LABELS.get(source_type, source_type.capitalize())
    entry_date = match.get("entry_date")
    title_val = match.get("title")
    if entry_date and _ISO_DATE_RE.match(str(entry_date)):
        return f"{source_label} - {_format_display_date(str(entry_date))}"
    if title_val:
        return f"{source_label} - {title_val}"
    return source_label


def run_digest(
    *,
    db_path: Path,
    settings: Settings,
    source_types: Sequence[str] = VALID_SOURCE_TYPES,
    per_source: int | None = None,
    min_score: int | None = None,
    cooldown_days: int | None = None,
    today_local: date | None = None,
    now_utc: datetime | None = None,
    rng: random.Random | None = None,
    dry_run: bool = False,
    pair_semantic: bool = False,
    http_client: httpx.Client | None = None,
) -> int:
    resolved_per_source = (
        per_source if per_source is not None else settings.digest_per_source
    )
    resolved_min_score = (
        min_score if min_score is not None else settings.digest_min_score
    )
    resolved_cooldown = (
        cooldown_days if cooldown_days is not None else settings.digest_cooldown_days
    )
    resolved_now = now_utc if now_utc is not None else datetime.now(UTC)
    now_utc_str = resolved_now.strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path, read_only=dry_run)
    failures = 0
    try:
        picks = select_daily_highlights(
            conn,
            source_types=source_types,
            per_source=resolved_per_source,
            min_score=resolved_min_score,
            cooldown_days=resolved_cooldown,
            today_local=today_local,
            now_utc=resolved_now,
            rng=rng,
        )

        payloads: list[tuple[int, dict[str, Any]]] = []
        for cand, is_otd in picks:
            paired_note: dict[str, Any] | None = None
            if pair_semantic and cand["source_type"] in ("journal", "therapy", "reflection"):
                from src.embeddings import find_paired_highlight

                match = find_paired_highlight(
                    conn,
                    anchor_highlight_id=int(cand["highlight_id"]),
                    model_name=settings.embed_model,
                    cooldown_days=resolved_cooldown,
                    now_utc=resolved_now,
                )
                if match is not None:
                    paired_note = {
                        "label": _format_paired_label(match),
                        "quote": match["quote"],
                    }
            payloads.append(
                (
                    int(cand["highlight_id"]),
                    build_ntfy_payload(
                        cand,
                        settings,
                        is_on_this_day=is_otd,
                        paired_note=paired_note,
                    ),
                )
            )

        if dry_run:
            print(json.dumps([p for _, p in payloads], indent=2))
            return 0

        for highlight_id, payload in payloads:
            try:
                publish_highlight(payload, settings, client=http_client)
            except Exception as exc:
                failures += 1
                logger.error(
                    "Failed to publish highlight_id=%d to ntfy: %s",
                    highlight_id,
                    exc,
                )
                continue
            log_delivery(conn, highlight_id, sent_at=now_utc_str)
    finally:
        conn.close()

    return 1 if failures > 0 else 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-digest",
        description="Select daily highlights from vault.db and push to self-hosted ntfy",
    )
    parser.add_argument("--db-path", type=Path, default=None)
    parser.add_argument(
        "--source-type",
        choices=("all", "journal", "therapy", "book", "reflection"),
        default="all",
    )
    parser.add_argument("--per-source", type=int, default=None)
    parser.add_argument("--min-score", type=int, default=None)
    parser.add_argument("--cooldown-days", type=int, default=None)
    parser.add_argument("--date", type=str, default=None, help="Override today (YYYY-MM-DD)")
    parser.add_argument("--pair-semantic", action="store_true", default=None)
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
    if not db_path.exists():
        logger.info("Database does not exist at %s; nothing to send.", db_path)
        if args.dry_run:
            print("[]")
        return 0

    source_types = (
        VALID_SOURCE_TYPES if args.source_type == "all" else (args.source_type,)
    )
    today_local = (
        datetime.strptime(args.date, "%Y-%m-%d").date()
        if args.date is not None
        else None
    )
    pair_semantic = (
        bool(args.pair_semantic)
        if args.pair_semantic is not None
        else os.getenv("DIGEST_PAIR_SEMANTIC", "").strip().lower() in ("1", "true", "yes")
    )

    return run_digest(
        db_path=db_path,
        settings=settings,
        source_types=source_types,
        per_source=args.per_source,
        min_score=args.min_score,
        cooldown_days=args.cooldown_days,
        today_local=today_local,
        pair_semantic=pair_semantic,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    raise SystemExit(main())
