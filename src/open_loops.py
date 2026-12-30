from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx

from src.config import Settings, get_settings
from src.db import VALID_LOOP_OUTCOMES, get_connection, init_db

logger = logging.getLogger(__name__)

StatusFilter = Literal["unresolved", "resolved", "all"]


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


def list_open_loops(
    conn: Any,
    *,
    min_age_days: int = 90,
    status_filter: StatusFilter = "unresolved",
    today_local: date | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    resolved_today = today_local if today_local is not None else datetime.now().date()
    cutoff_date = (resolved_today - timedelta(days=min_age_days)).strftime("%Y-%m-%d")

    where_clauses = ["h.is_open_loop = 1", "h.muted = 0"]
    params: dict[str, Any] = {"limit": limit}

    if min_age_days > 0:
        where_clauses.append("e.entry_date IS NOT NULL")
        where_clauses.append("e.entry_date <= :cutoff_date")
        params["cutoff_date"] = cutoff_date

    if status_filter == "unresolved":
        where_clauses.append("(o.outcome_status IS NULL OR o.outcome_status = 'still_open')")
    elif status_filter == "resolved":
        where_clauses.append(
            "o.outcome_status IN ('aged_well', 'never_happened', 'resolved_differently', 'dismissed')"
        )

    where_str = " AND ".join(where_clauses)
    sql = f"""
        SELECT
            h.id AS highlight_id,
            h.entry_id,
            h.quote,
            h.why_notable,
            h.category,
            h.score,
            h.tags_json,
            h.entities_json,
            e.source_type,
            e.source_file,
            e.entry_date,
            e.title,
            o.outcome_status,
            o.outcome_notes,
            o.resolved_at,
            o.updated_at
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        LEFT JOIN open_loop_outcomes o ON o.highlight_id = h.id
        WHERE {where_str}
        ORDER BY e.entry_date ASC, h.score DESC, h.id ASC
        LIMIT :limit
    """

    rows = conn.execute(sql, params).fetchall()
    results: list[dict[str, Any]] = []
    for r in rows:
        entry_date_str = r["entry_date"]
        age_days: int | None = None
        if entry_date_str:
            try:
                dt = date.fromisoformat(str(entry_date_str))
                age_days = (resolved_today - dt).days
            except ValueError:
                pass

        results.append(
            {
                "highlight_id": int(r["highlight_id"]),
                "entry_id": int(r["entry_id"]),
                "quote": str(r["quote"]),
                "why_notable": r["why_notable"],
                "category": str(r["category"]),
                "score": int(r["score"]),
                "tags": _parse_tags(r["tags_json"]),
                "entities": _parse_tags(r["entities_json"]),
                "source_type": str(r["source_type"]),
                "source_file": str(r["source_file"]),
                "entry_date": entry_date_str,
                "title": r["title"],
                "outcome_status": r["outcome_status"],
                "outcome_notes": r["outcome_notes"],
                "resolved_at": r["resolved_at"],
                "updated_at": r["updated_at"],
                "age_days": age_days,
            }
        )
    return results


def resolve_open_loop(
    conn: Any,
    *,
    highlight_id: int,
    outcome_status: str,
    outcome_notes: str | None = None,
) -> dict[str, Any] | None:
    if outcome_status not in VALID_LOOP_OUTCOMES:
        raise ValueError(
            f"Invalid outcome_status {outcome_status!r}; expected one of {VALID_LOOP_OUTCOMES}"
        )

    with conn:
        exists = conn.execute(
            "SELECT id FROM highlights WHERE id = ?",
            (highlight_id,),
        ).fetchone()
        if exists is None:
            return None

        conn.execute(
            """
            INSERT INTO open_loop_outcomes (
                highlight_id,
                outcome_status,
                outcome_notes,
                resolved_at,
                updated_at
            )
            VALUES (?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            ON CONFLICT(highlight_id) DO UPDATE SET
                outcome_status = excluded.outcome_status,
                outcome_notes = excluded.outcome_notes,
                updated_at = CURRENT_TIMESTAMP
            """,
            (highlight_id, outcome_status, outcome_notes),
        )

        row = conn.execute(
            """
            SELECT
                h.id AS highlight_id,
                h.entry_id,
                h.quote,
                o.outcome_status,
                o.outcome_notes,
                o.resolved_at,
                o.updated_at
            FROM highlights h
            JOIN open_loop_outcomes o ON o.highlight_id = h.id
            WHERE h.id = ?
            """,
            (highlight_id,),
        ).fetchone()

    return dict(row) if row is not None else None


def get_open_loop_stats(
    conn: Any,
    *,
    min_age_days: int = 90,
    today_local: date | None = None,
) -> dict[str, Any]:
    resolved_today = today_local if today_local is not None else datetime.now().date()
    cutoff_date = (resolved_today - timedelta(days=min_age_days)).strftime("%Y-%m-%d")

    total_open_loops = conn.execute(
        """
        SELECT COUNT(*)
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        WHERE h.is_open_loop = 1
          AND h.muted = 0
          AND e.entry_date IS NOT NULL
        """
    ).fetchone()[0]

    matured_count = conn.execute(
        """
        SELECT COUNT(*)
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        WHERE h.is_open_loop = 1
          AND h.muted = 0
          AND e.entry_date IS NOT NULL
          AND e.entry_date <= ?
        """,
        (cutoff_date,),
    ).fetchone()[0]

    unresolved_matured_count = conn.execute(
        """
        SELECT COUNT(*)
        FROM highlights h
        JOIN entries e ON e.id = h.entry_id
        LEFT JOIN open_loop_outcomes o ON o.highlight_id = h.id
        WHERE h.is_open_loop = 1
          AND h.muted = 0
          AND e.entry_date IS NOT NULL
          AND e.entry_date <= ?
          AND (o.outcome_status IS NULL OR o.outcome_status = 'still_open')
        """,
        (cutoff_date,),
    ).fetchone()[0]

    outcome_counts = {status: 0 for status in VALID_LOOP_OUTCOMES}
    outcome_rows = conn.execute(
        """
        SELECT o.outcome_status, COUNT(*) AS cnt
        FROM open_loop_outcomes o
        JOIN highlights h ON h.id = o.highlight_id
        WHERE h.muted = 0
        GROUP BY o.outcome_status
        """
    ).fetchall()
    for r in outcome_rows:
        st = r["outcome_status"]
        if st in outcome_counts:
            outcome_counts[st] = int(r["cnt"])

    terminal_outcomes = ("aged_well", "never_happened", "resolved_differently", "dismissed")
    resolved_count = sum(outcome_counts[st] for st in terminal_outcomes)

    return {
        "total_open_loops": int(total_open_loops),
        "matured_count": int(matured_count),
        "unresolved_matured_count": int(unresolved_matured_count),
        "resolved_count": int(resolved_count),
        "by_outcome": outcome_counts,
    }


def build_open_loop_ntfy_payload(
    loop: Mapping[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    base = settings.feedback_base_url.rstrip("/")
    hid = int(loop["highlight_id"])
    quote = str(loop["quote"])
    date_label = str(loop.get("entry_date") or "Past Worry")
    loops_url = f"{base}/loops"

    return {
        "topic": settings.ntfy_topic,
        "title": f"Reality Check - {date_label}",
        "message": f'"{quote}"\n\nDid this worry or prediction materialize?',
        "click": loops_url,
        "actions": [
            {
                "action": "http",
                "label": "Never Happened",
                "url": f"{base}/loops/{hid}/resolve",
                "method": "POST",
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"outcome_status": "never_happened"}),
                "clear": True,
            },
            {
                "action": "view",
                "label": "Review Loops",
                "url": loops_url,
            },
        ],
    }


def send_open_loop_notification(
    conn: Any,
    settings: Settings,
    *,
    min_age_days: int = 90,
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any] | None:
    loops = list_open_loops(
        conn,
        min_age_days=min_age_days,
        status_filter="unresolved",
        limit=1,
    )
    if not loops:
        logger.info("No matured unresolved open loops found.")
        return None

    chosen = loops[0]
    payload = build_open_loop_ntfy_payload(chosen, settings)

    if dry_run:
        print(json.dumps(payload, indent=2))
        return chosen

    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=30.0)
    try:
        url = f"{settings.ntfy_base_url.rstrip('/')}/"
        headers = {"Content-Type": "application/json"}
        if settings.ntfy_token:
            headers["Authorization"] = f"Bearer {settings.ntfy_token}"
        resp = http_client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
    finally:
        if owns_client:
            http_client.close()

    return chosen


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-loops",
        description="Query and resolve matured open loops / prediction ledger",
    )
    parser.add_argument("--db-path", type=Path, default=None)
    subparsers = parser.add_subparsers(dest="command", required=True)

    # list
    list_p = subparsers.add_parser("list", help="List open loops")
    list_p.add_argument("--min-age-days", type=int, default=90)
    list_p.add_argument(
        "--status",
        choices=("unresolved", "resolved", "all"),
        default="unresolved",
    )
    list_p.add_argument("--limit", type=int, default=50)

    # stats
    stats_p = subparsers.add_parser("stats", help="Show open loop calibration stats")
    stats_p.add_argument("--min-age-days", type=int, default=90)

    # resolve
    resolve_p = subparsers.add_parser("resolve", help="Record real-world outcome")
    resolve_p.add_argument("highlight_id", type=int)
    resolve_p.add_argument(
        "--outcome",
        choices=VALID_LOOP_OUTCOMES,
        required=True,
    )
    resolve_p.add_argument("--notes", type=str, default=None)

    # notify
    notify_p = subparsers.add_parser("notify", help="Send ntfy check-in for 1 matured loop")
    notify_p.add_argument("--min-age-days", type=int, default=90)
    notify_p.add_argument("--dry-run", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    db_path: Path = args.db_path if args.db_path is not None else settings.db_path

    if not db_path.exists() and args.command != "resolve":
        init_db(db_path)

    conn = get_connection(db_path)
    try:
        if args.command == "list":
            loops = list_open_loops(
                conn,
                min_age_days=args.min_age_days,
                status_filter=args.status,
                limit=args.limit,
            )
            print(f"=== Open Loops ({len(loops)}) [status={args.status}, age>={args.min_age_days}d] ===")
            for item in loops:
                status_str = f" [{item['outcome_status']}]" if item["outcome_status"] else ""
                print(
                    f"#{item['highlight_id']} ({item['entry_date'] or 'undated'}, {item['age_days']}d ago){status_str}:\n"
                    f"  \"{item['quote']}\""
                )
            return 0

        if args.command == "stats":
            stats = get_open_loop_stats(conn, min_age_days=args.min_age_days)
            print("=== Open Loop Calibration Stats ===")
            print(f"  Total open loops       : {stats['total_open_loops']}")
            print(f"  Matured (>={args.min_age_days}d)        : {stats['matured_count']}")
            print(f"  Unresolved matured     : {stats['unresolved_matured_count']}")
            print(f"  Resolved terminal      : {stats['resolved_count']}")
            print("  By outcome:")
            for outcome, cnt in stats["by_outcome"].items():
                print(f"    - {outcome:20s}: {cnt}")
            return 0

        if args.command == "resolve":
            res = resolve_open_loop(
                conn,
                highlight_id=args.highlight_id,
                outcome_status=args.outcome,
                outcome_notes=args.notes,
            )
            if res is None:
                print(f"Highlight #{args.highlight_id} not found.")
                return 1
            print(f"Resolved #{args.highlight_id} as '{args.outcome}'.")
            return 0

        if args.command == "notify":
            res = send_open_loop_notification(
                conn,
                settings,
                min_age_days=args.min_age_days,
                dry_run=args.dry_run,
            )
            if res is None:
                print("No candidate found for check-in notification.")
                return 0
            if not args.dry_run:
                print(f"Sent check-in notification for highlight #{res['highlight_id']}.")
            return 0
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
