from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from src.config import get_settings
from src.db import (
    VALID_LOOP_OUTCOMES,
    apply_feedback,
    get_connection,
    get_entry,
    get_highlights_for_entry,
    init_db,
)
from src.open_loops import get_open_loop_stats, list_open_loops, resolve_open_loop

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_WILDCARD_HOSTS = frozenset({"", "0.0.0.0", "::"})

_APOSTROPHE_CHARS = frozenset({"'", "\u2018", "\u2019", "\u2032"})
_DOUBLE_QUOTE_CHARS = frozenset({'"', "\u201c", "\u201d", "\u2033"})
_DASH_CHARS = frozenset({"-", "\u2013", "\u2014"})


def validate_bind_ip(host: str) -> str:
    stripped = host.strip()
    if stripped in _WILDCARD_HOSTS:
        raise ValueError(
            "Refusing to bind feedback_api to wildcard address; set TAILSCALE_IP or use 127.0.0.1"
        )
    return stripped


def _parse_tags(tags_json: str | None) -> list[str]:
    if not tags_json:
        return []
    try:
        parsed = json.loads(tags_json)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(t) for t in parsed if str(t).strip()]


def _serialize_highlight(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "entry_id": int(row["entry_id"]),
        "quote": str(row["quote"]),
        "why_notable": row["why_notable"],
        "category": str(row["category"]),
        "tags": _parse_tags(row["tags_json"]),
        "score": int(row["score"]),
        "boost_count": int(row["boost_count"]),
        "muted": int(row["muted"]),
    }


def _token_to_regex(token: str) -> str:
    parts: list[str] = []
    for idx, ch in enumerate(token):
        if idx > 0 and ch.isalnum() and token[idx - 1].isalnum():
            parts.append(r"(?:-\s*\n\s*)?")
        if ch in _APOSTROPHE_CHARS:
            parts.append(r"['\u2018\u2019\u2032]")
        elif ch in _DOUBLE_QUOTE_CHARS:
            parts.append(r'["\u201c\u201d\u2033]')
        elif ch in _DASH_CHARS:
            parts.append(r"[-\u2013\u2014](?:\s*\n\s*)?")
        else:
            parts.append(re.escape(ch))
    return "".join(parts)


def locate_quote_span(content: str, quote: str) -> tuple[int, int] | None:
    needle = quote.strip()
    if not needle or not content:
        return None

    direct_idx = content.lower().find(needle.lower())
    if direct_idx != -1:
        return (direct_idx, direct_idx + len(needle))

    tokens = needle.split()
    if not tokens:
        return None

    pattern = r"\s+".join(_token_to_regex(tok) for tok in tokens)
    match = re.search(pattern, content, flags=re.IGNORECASE | re.DOTALL)
    if match is None:
        return None
    return (match.start(), match.end())


def create_app(db_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Personal Digest Feedback API")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    def _resolve_db_path() -> Path:
        return Path(db_path) if db_path is not None else get_settings().db_path

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/feedback/{highlight_id}/keep")
    def keep_highlight(highlight_id: int) -> dict[str, Any]:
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

    @app.post("/feedback/{highlight_id}/mute")
    def mute_highlight(highlight_id: int) -> dict[str, Any]:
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

    @app.get("/entry/{entry_id}", response_class=HTMLResponse)
    def view_entry(
        request: Request,
        entry_id: int,
        highlight_id: int | None = Query(default=None),
    ) -> HTMLResponse:
        conn = get_connection(_resolve_db_path())
        try:
            entry_row = get_entry(conn, entry_id)
            if entry_row is None:
                raise HTTPException(status_code=404, detail="Entry not found")

            entry_highlights = get_highlights_for_entry(
                conn, entry_id, include_muted=True
            )

            active_highlight: dict[str, Any] | None = None
            other_highlights: list[dict[str, Any]] = []

            if highlight_id is not None and any(
                int(h["id"]) == highlight_id for h in entry_highlights
            ):
                refreshed = apply_feedback(conn, highlight_id, "viewed_context")
                if refreshed is not None:
                    active_highlight = _serialize_highlight(refreshed)
                for h in entry_highlights:
                    if int(h["id"]) != highlight_id:
                        other_highlights.append(_serialize_highlight(h))
            else:
                other_highlights = [_serialize_highlight(h) for h in entry_highlights]

            content = str(entry_row["content"])
            content_before = content
            content_highlighted: str | None = None
            content_after = ""

            if active_highlight is not None:
                span = locate_quote_span(content, active_highlight["quote"])
                if span is not None:
                    start, end = span
                    content_before = content[:start]
                    content_highlighted = content[start:end]
                    content_after = content[end:]

            entry_dict = {
                "id": int(entry_row["id"]),
                "source_type": str(entry_row["source_type"]),
                "source_file": str(entry_row["source_file"]),
                "entry_date": entry_row["entry_date"],
                "title": entry_row["title"],
                "content": content,
            }
        finally:
            conn.close()

        return templates.TemplateResponse(
            request=request,
            name="entry_context.html",
            context={
                "entry": entry_dict,
                "content_before": content_before,
                "content_highlighted": content_highlighted,
                "content_after": content_after,
                "active_highlight": active_highlight,
                "other_highlights": other_highlights,
            },
        )

    @app.get("/loops", response_class=HTMLResponse)
    def view_loops(
        request: Request,
        min_age_days: int = Query(default=90),
        status: str = Query(default="unresolved"),
    ) -> HTMLResponse:
        conn = get_connection(_resolve_db_path())
        try:
            stats = get_open_loop_stats(conn, min_age_days=min_age_days)
            status_filter = status if status in ("unresolved", "resolved", "all") else "unresolved"
            loops = list_open_loops(
                conn,
                min_age_days=min_age_days,
                status_filter=status_filter,  # type: ignore[arg-type]
            )
        finally:
            conn.close()

        return templates.TemplateResponse(
            request=request,
            name="open_loops.html",
            context={
                "stats": stats,
                "loops": loops,
                "current_status": status_filter,
                "min_age_days": min_age_days,
            },
        )

    @app.post("/loops/{highlight_id}/resolve")
    async def resolve_loop(
        request: Request,
        highlight_id: int,
    ) -> dict[str, Any]:
        content_type = request.headers.get("content-type", "")
        raw_body = await request.body()
        outcome_status: str | None = None
        outcome_notes: str | None = None

        if "application/json" in content_type or raw_body.strip().startswith(b"{"):
            try:
                body = json.loads(raw_body.decode("utf-8"))
                outcome_status = body.get("outcome_status")
                outcome_notes = body.get("outcome_notes")
            except Exception:
                raise HTTPException(status_code=422, detail="Invalid JSON body")
        else:
            try:
                parsed = parse_qs(raw_body.decode("utf-8"))
                status_list = parsed.get("outcome_status")
                outcome_status = status_list[0] if status_list else None
                notes_list = parsed.get("outcome_notes")
                outcome_notes = notes_list[0] if notes_list else None
            except Exception:
                pass

        if not outcome_status or outcome_status not in VALID_LOOP_OUTCOMES:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid outcome_status: {outcome_status!r}; expected one of {VALID_LOOP_OUTCOMES}",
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

    return app


app = create_app()


def main() -> None:
    settings = get_settings()
    bind_ip = validate_bind_ip(settings.tailscale_ip)
    init_db(settings.db_path)
    uvicorn.run(
        create_app(settings.db_path),
        host=bind_ip,
        port=settings.feedback_port,
    )


if __name__ == "__main__":
    main()
