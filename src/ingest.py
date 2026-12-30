from __future__ import annotations

import argparse
import logging
import re
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

import pymupdf
from dateutil import parser as dateutil_parser
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from src.config import get_settings
from src.db import (
    get_connection,
    init_db,
    insert_entry_if_new,
    update_entry_telemetry,
)

logger = logging.getLogger(__name__)

SourceType = Literal["journal", "therapy", "book", "reflection"]
TitlePosition = Literal["auto", "after", "before"]
TemporalFocus = Literal["past", "present", "future", "mixed"]

SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx"})

_LIGATURE_TABLE = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
    }
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_TRAILING_SPACE_RE = re.compile(r"[ \t]+$", re.MULTILINE)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEPT_TYPO_RE = re.compile(r"\bSept\.?\s+", re.IGNORECASE)
_THERAPY_PREFIX_RE = re.compile(r"^therapy\s+", re.IGNORECASE)
_DATE_SUFFIX_RE = re.compile(
    r"(?:\s+\([^)]{1,32}\)|\s+[-:]\s*\d{1,2}:\d{2}|\s+\d{3,4}|\s+pt\.?\s*\d+|\s+-\s+.+)$",
    re.IGNORECASE,
)

_DATE_PATTERNS = (
    re.compile(r"^(?:[A-Za-z]{3,9},?\s+)?\d{4}[-/]\d{1,2}[-/]\d{1,2}$", re.IGNORECASE),
    re.compile(r"^(?:[A-Za-z]{3,9},?\s+)?\d{1,2}[/-]\d{1,2}[/-]\d{4}$", re.IGNORECASE),
    re.compile(
        r"^(?:[A-Za-z]{3,9},?\s+)?[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:[A-Za-z]{3,9},?\s+)?\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\d{4}\s+[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?$",
        re.IGNORECASE,
    ),
)

_SUSPICIOUS_YEAR_RE = re.compile(r"\b20[12]\d\b")

_BULLET_RE = re.compile(r"^\s*(?:[•·●○◦▪▫‣⁃\-*–—\uf0b7\uf0a7]|\d{1,2}[.)])\s+\S")
_STANDALONE_BULLET_RE = re.compile(r"^(?:[•·●○◦▪▫‣⁃\-*–—\uf0b7\uf0a7]|\d{1,2}[.)])$")

_ABBREVIATIONS = (
    "Jr.",
    "Sr.",
    "Dr.",
    "Mr.",
    "Mrs.",
    "Ms.",
    "St.",
    "Vol.",
    "Pt.",
    "Ed.",
    "Inc.",
    "Co.",
    "Ltd.",
    "U.S.",
    "vs.",
    "etc.",
)

# Zero-LLM behavioral telemetry vocabularies (add-on.md Section 2.A)
_TOKEN_RE = re.compile(r"[a-z]+(?:'[a-z]+)?")
_PRONOUN_I_WORDS = frozenset(
    {"i", "me", "my", "mine", "myself", "i'm", "i've", "i'd", "i'll"}
)
_HEDGE_WORDS = frozenset(
    {
        "maybe",
        "should",
        "probably",
        "hopefully",
        "perhaps",
        "might",
        "supposedly",
        "seemingly",
        "uncertain",
    }
)
_HEDGE_PHRASES_RE = re.compile(r"\b(?:sort of|kind of|i guess|not sure)\b")

_PAST_WORDS = frozenset(
    {
        "was",
        "were",
        "had",
        "did",
        "yesterday",
        "ago",
        "earlier",
        "previously",
        "regretted",
    }
)
_PAST_PHRASES_RE = re.compile(r"\bused to\b")
_NON_PAST_ED = frozenset(
    {"need", "tired", "stressed", "excited", "bored", "scared", "wicked"}
)

_PRESENT_WORDS = frozenset(
    {"am", "is", "are", "today", "now", "currently", "lately", "right", "feeling"}
)

_FUTURE_WORDS = frozenset(
    {
        "will",
        "gonna",
        "tomorrow",
        "soon",
        "someday",
        "upcoming",
        "plan",
        "planning",
        "hope",
        "hoping",
    }
)
_FUTURE_PHRASES_RE = re.compile(r"\b(?:going to|next (?:week|month|year))\b")


@dataclass(frozen=True)
class EntryTelemetry:
    word_count: int
    entry_year_month: str | None
    pronoun_i_ratio: float
    hedge_density: float
    temporal_focus: TemporalFocus


@dataclass(frozen=True)
class ParsedEntry:
    source_type: SourceType
    source_file: str
    entry_date: str | None
    title: str | None
    content: str


@dataclass(frozen=True)
class SuspiciousHeader:
    source_file: str
    page_number: int
    line_text: str


@dataclass
class _LayoutLine:
    text: str
    is_blank: bool
    max_font_size: float = 0.0
    is_bold: bool = False
    y0: float = 0.0
    y1: float = 0.0
    x0: float = 0.0
    is_heading: bool = False
    is_list_item: bool = False


@dataclass
class SourceStats:
    pdfs_scanned: int = 0
    entries_parsed: int = 0
    entries_inserted: int = 0
    duplicates_skipped: int = 0
    total_words: int = 0


@dataclass
class IngestReport:
    stats_by_source: dict[str, SourceStats] = field(default_factory=dict)
    suspicious_headers: list[SuspiciousHeader] = field(default_factory=list)
    out_of_range_dates: list[tuple[str, str | None, str | None]] = field(
        default_factory=list
    )
    duplicate_journal_dates: list[tuple[str, int]] = field(default_factory=list)
    abnormally_long: list[tuple[str, str | None, str | None, int]] = field(
        default_factory=list
    )
    abnormally_short: list[tuple[str, str | None, str | None, int]] = field(
        default_factory=list
    )
    parsed_books: list[tuple[ParsedEntry, EntryTelemetry]] = field(default_factory=list)
    telemetry_backfilled: int = 0


def clean_text(text: str) -> str:
    cleaned = text.replace("\x00", "")
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.translate(_LIGATURE_TABLE)
    cleaned = _TRAILING_SPACE_RE.sub("", cleaned)
    cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned)
    return cleaned


def parse_date_header(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or len(stripped) > 45:
        return None

    cleaned = _ZERO_WIDTH_RE.sub("", stripped)
    cleaned = cleaned.replace("\u2013", "-").replace("\u2014", "-")
    cleaned = _THERAPY_PREFIX_RE.sub("", cleaned).strip()
    cleaned = _SEPT_TYPO_RE.sub("Sep ", cleaned)

    candidate: str | None = None
    if any(pattern.match(cleaned) for pattern in _DATE_PATTERNS):
        candidate = cleaned
    else:
        trimmed = _DATE_SUFFIX_RE.sub("", cleaned).strip()
        if trimmed != cleaned and any(pattern.match(trimmed) for pattern in _DATE_PATTERNS):
            candidate = trimmed

    if candidate is None:
        return None

    try:
        d1 = dateutil_parser.parse(candidate, default=datetime(1900, 1, 1), fuzzy=False)
        d2 = dateutil_parser.parse(candidate, default=datetime(1901, 2, 2), fuzzy=False)
    except (ValueError, OverflowError):
        return None

    if d1.date() != d2.date():
        return None
    if not (2010 <= d1.year <= 2027):
        return None

    return d1.strftime("%Y-%m-%d")


def compute_entry_telemetry(content: str, entry_date: str | None) -> EntryTelemetry:
    normalized_lower = content.replace("\u2019", "'").lower()
    tokens = _TOKEN_RE.findall(normalized_lower)
    word_count = len(tokens)
    denom = max(word_count, 1)

    entry_year_month: str | None = (
        entry_date[:7] if entry_date and _ISO_DATE_RE.match(entry_date) else None
    )

    i_count = sum(1 for tok in tokens if tok in _PRONOUN_I_WORDS)
    pronoun_i_ratio = round(i_count / denom, 4)

    hedge_count = sum(1 for tok in tokens if tok in _HEDGE_WORDS)
    hedge_count += len(_HEDGE_PHRASES_RE.findall(normalized_lower))
    hedge_density = round(hedge_count / denom, 4)

    past_hits = sum(
        1
        for tok in tokens
        if tok in _PAST_WORDS
        or (len(tok) >= 5 and tok.endswith("ed") and tok not in _NON_PAST_ED)
    )
    past_hits += len(_PAST_PHRASES_RE.findall(normalized_lower))

    present_hits = sum(1 for tok in tokens if tok in _PRESENT_WORDS)

    future_hits = sum(
        1 for tok in tokens if tok in _FUTURE_WORDS or tok.endswith("'ll")
    )
    future_hits += len(_FUTURE_PHRASES_RE.findall(normalized_lower))

    total_hits = past_hits + present_hits + future_hits
    temporal_focus: TemporalFocus = "mixed"
    if total_hits > 0:
        threshold = 0.50 * total_hits
        if past_hits > threshold:
            temporal_focus = "past"
        elif present_hits > threshold:
            temporal_focus = "present"
        elif future_hits > threshold:
            temporal_focus = "future"

    return EntryTelemetry(
        word_count=word_count,
        entry_year_month=entry_year_month,
        pronoun_i_ratio=pronoun_i_ratio,
        hedge_density=hedge_density,
        temporal_focus=temporal_focus,
    )


def _is_bullet_line(text: str) -> bool:
    return bool(_BULLET_RE.match(text))


def _ends_with_sentence_period(text: str) -> bool:
    if not text.endswith("."):
        return False
    return not any(text.endswith(abbr) for abbr in _ABBREVIATIONS)


def extract_docx_text(docx_path: Path) -> str:
    doc = Document(str(docx_path))
    lines: list[str] = []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            lines.append(clean_text(block.text))
        elif isinstance(block, Table):
            for row in block.rows:
                cells: list[str] = []
                seen_tc: set[int] = set()
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id in seen_tc:
                        continue
                    seen_tc.add(tc_id)
                    cell_text = clean_text(cell.text).strip()
                    if cell_text:
                        cells.append(cell_text)
                if cells:
                    lines.append(" | ".join(cells))
    return clean_text("\n".join(lines))


def _parse_dated_pages(
    pages: list[tuple[int, str]],
    doc_path: Path,
    source_file: str,
    *,
    source_type: Literal["journal", "therapy"],
    min_preamble_words: int,
    preamble_title: str,
) -> tuple[list[ParsedEntry], list[SuspiciousHeader]]:
    entries: list[ParsedEntry] = []
    suspicious: list[SuspiciousHeader] = []

    preamble_lines: list[str] = []
    body_lines: list[str] = []
    current_date: str | None = None

    for page_idx, raw_page_text in pages:
        page_text = clean_text(raw_page_text)
        for line in page_text.split("\n"):
            parsed_date = parse_date_header(line)
            if parsed_date is not None:
                if current_date is None:
                    preamble_text = clean_text("\n".join(preamble_lines)).strip()
                    if len(preamble_text.split()) >= min_preamble_words:
                        entries.append(
                            ParsedEntry(
                                source_type=source_type,
                                source_file=source_file,
                                entry_date=None,
                                title=preamble_title,
                                content=preamble_text,
                            )
                        )
                else:
                    entry_text = clean_text("\n".join(body_lines)).strip()
                    if entry_text:
                        entries.append(
                            ParsedEntry(
                                source_type=source_type,
                                source_file=source_file,
                                entry_date=current_date,
                                title=None,
                                content=entry_text,
                            )
                        )
                current_date = parsed_date
                body_lines = []
            else:
                stripped = line.strip()
                if (
                    stripped
                    and len(stripped) <= 50
                    and _SUSPICIOUS_YEAR_RE.search(stripped)
                ):
                    suspicious.append(
                        SuspiciousHeader(
                            source_file=source_file,
                            page_number=page_idx,
                            line_text=stripped,
                        )
                    )
                if current_date is None:
                    preamble_lines.append(line)
                else:
                    body_lines.append(line)

    if current_date is None:
        full_text = clean_text("\n".join(preamble_lines)).strip()
        if full_text:
            entries.append(
                ParsedEntry(
                    source_type=source_type,
                    source_file=source_file,
                    entry_date=None,
                    title=doc_path.stem,
                    content=full_text,
                )
            )
    else:
        entry_text = clean_text("\n".join(body_lines)).strip()
        if entry_text:
            entries.append(
                ParsedEntry(
                    source_type=source_type,
                    source_file=source_file,
                    entry_date=current_date,
                    title=None,
                    content=entry_text,
                )
            )

    return entries, suspicious


def _parse_dated_pdf(
    pdf_path: Path,
    source_file: str,
    *,
    source_type: Literal["journal", "therapy"],
    min_preamble_words: int,
    preamble_title: str,
) -> tuple[list[ParsedEntry], list[SuspiciousHeader]]:
    with pymupdf.open(pdf_path) as doc:
        pages = [
            (page_idx, page.get_text("text"))
            for page_idx, page in enumerate(doc, start=1)
        ]
    return _parse_dated_pages(
        pages,
        pdf_path,
        source_file,
        source_type=source_type,
        min_preamble_words=min_preamble_words,
        preamble_title=preamble_title,
    )


def parse_journal_pdf(
    pdf_path: Path, source_file: str | None = None
) -> tuple[list[ParsedEntry], list[SuspiciousHeader]]:
    rel = source_file if source_file is not None else pdf_path.name
    return _parse_dated_pdf(
        pdf_path,
        rel,
        source_type="journal",
        min_preamble_words=20,
        preamble_title=f"{pdf_path.stem} (preamble)",
    )


def parse_journal_docx(
    docx_path: Path, source_file: str | None = None
) -> tuple[list[ParsedEntry], list[SuspiciousHeader]]:
    rel = source_file if source_file is not None else docx_path.name
    return _parse_dated_pages(
        [(1, extract_docx_text(docx_path))],
        docx_path,
        rel,
        source_type="journal",
        min_preamble_words=20,
        preamble_title=f"{docx_path.stem} (preamble)",
    )


def parse_therapy_pdf(
    pdf_path: Path, source_file: str | None = None
) -> tuple[list[ParsedEntry], list[SuspiciousHeader]]:
    rel = source_file if source_file is not None else pdf_path.name
    return _parse_dated_pdf(
        pdf_path,
        rel,
        source_type="therapy",
        min_preamble_words=5,
        preamble_title=pdf_path.stem,
    )


def parse_therapy_docx(
    docx_path: Path, source_file: str | None = None
) -> tuple[list[ParsedEntry], list[SuspiciousHeader]]:
    rel = source_file if source_file is not None else docx_path.name
    return _parse_dated_pages(
        [(1, extract_docx_text(docx_path))],
        docx_path,
        rel,
        source_type="therapy",
        min_preamble_words=5,
        preamble_title=docx_path.stem,
    )


def parse_reflection_pdf(
    pdf_path: Path, source_file: str | None = None
) -> list[ParsedEntry]:
    rel = source_file if source_file is not None else pdf_path.name
    page_texts: list[str] = []
    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            cleaned_page = clean_text(page.get_text("text")).strip()
            if cleaned_page:
                page_texts.append(cleaned_page)
    full_text = clean_text("\n\n".join(page_texts)).strip()
    if not full_text:
        return []
    return [
        ParsedEntry(
            source_type="reflection",
            source_file=rel,
            entry_date=None,
            title=pdf_path.stem,
            content=full_text,
        )
    ]


def parse_reflection_docx(
    docx_path: Path, source_file: str | None = None
) -> list[ParsedEntry]:
    rel = source_file if source_file is not None else docx_path.name
    full_text = extract_docx_text(docx_path).strip()
    if not full_text:
        return []
    return [
        ParsedEntry(
            source_type="reflection",
            source_file=rel,
            entry_date=None,
            title=docx_path.stem,
            content=full_text,
        )
    ]


def _extract_layout_lines(pdf_path: Path) -> list[_LayoutLine]:
    all_lines: list[_LayoutLine] = []

    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            page_dict = page.get_text("dict")
            raw_spans: list[_LayoutLine] = []

            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    if not spans:
                        continue
                    text_parts: list[str] = []
                    max_size = 0.0
                    bold_chars = 0
                    total_chars = 0
                    for span in spans:
                        raw_txt = clean_text(span.get("text", ""))
                        if not raw_txt:
                            continue
                        text_parts.append(raw_txt)
                        size = float(span.get("size", 0.0))
                        if raw_txt.strip():
                            max_size = max(max_size, size)
                        flags = int(span.get("flags", 0))
                        font_name = str(span.get("font", "")).lower()
                        span_bold = bool(flags & 16) or ("bold" in font_name)
                        non_ws = len("".join(raw_txt.split()))
                        total_chars += non_ws
                        if span_bold:
                            bold_chars += non_ws

                    joined = " ".join(part.strip() for part in text_parts if part.strip())
                    if not joined:
                        continue
                    bbox = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
                    is_bold = (bold_chars / total_chars > 0.5) if total_chars > 0 else False
                    raw_spans.append(
                        _LayoutLine(
                            text=joined,
                            is_blank=False,
                            max_font_size=max_size,
                            is_bold=is_bold,
                            x0=float(bbox[0]),
                            y0=float(bbox[1]),
                            y1=float(bbox[3]),
                        )
                    )

            if not raw_spans:
                continue

            # Sort in reading order and merge standalone bullet glyphs sharing a baseline.
            raw_spans.sort(key=lambda ln: (round(ln.y0, 1), ln.x0))
            merged: list[_LayoutLine] = []
            for item in raw_spans:
                if merged:
                    prev = merged[-1]
                    prev_h = max(prev.y1 - prev.y0, 1.0)
                    item_h = max(item.y1 - item.y0, 1.0)
                    same_baseline = abs(item.y0 - prev.y0) <= 0.4 * min(prev_h, item_h)
                    if same_baseline and (
                        _STANDALONE_BULLET_RE.match(prev.text)
                        or _STANDALONE_BULLET_RE.match(item.text)
                    ):
                        left, right = (prev, item) if prev.x0 <= item.x0 else (item, prev)
                        content_line = right if _STANDALONE_BULLET_RE.match(left.text) else left
                        merged[-1] = _LayoutLine(
                            text=f"{left.text} {right.text}",
                            is_blank=False,
                            max_font_size=max(prev.max_font_size, item.max_font_size),
                            is_bold=content_line.is_bold,
                            x0=min(prev.x0, item.x0),
                            y0=min(prev.y0, item.y0),
                            y1=max(prev.y1, item.y1),
                        )
                        continue
                merged.append(item)

            heights = [ln.y1 - ln.y0 for ln in merged if ln.y1 > ln.y0]
            median_h = statistics.median(heights) if heights else 12.0
            gap_threshold = 1.6 * median_h

            page_out: list[_LayoutLine] = []
            for idx, item in enumerate(merged):
                if idx > 0:
                    gap = item.y0 - merged[idx - 1].y1
                    if gap > gap_threshold:
                        page_out.append(_LayoutLine(text="", is_blank=True))
                page_out.append(item)

            if all_lines and not all_lines[-1].is_blank:
                # Preserve separation between pages only if not mid-bullet? Keep soft check.
                pass
            all_lines.extend(page_out)

    return all_lines


def _classify_book_lines(lines: list[_LayoutLine]) -> list[str]:
    bullet_lines = [
        ln
        for ln in lines
        if not ln.is_blank and (ln.is_list_item or _is_bullet_line(ln.text))
    ]
    sample = bullet_lines or [ln for ln in lines if not ln.is_blank]
    if not sample:
        return ["blank"] * len(lines)

    body_font_size = statistics.median(ln.max_font_size for ln in sample)
    body_is_bold = sum(1 for ln in sample if ln.is_bold) > (len(sample) / 2)

    n = len(lines)
    labels: list[str] = []
    for idx, ln in enumerate(lines):
        if ln.is_blank:
            labels.append("blank")
            continue

        text = ln.text.strip()
        if ln.is_list_item or _is_bullet_line(text) or _STANDALONE_BULLET_RE.match(text):
            labels.append("note")
            continue

        if not (2 <= len(text) <= 100 and len(text.split()) <= 15):
            labels.append("note")
            continue
        if parse_date_header(text) is not None or text.isdigit():
            labels.append("note")
            continue

        styled_heading = (
            ln.is_heading
            or (ln.max_font_size >= body_font_size + 1.0)
            or (ln.is_bold and not body_is_bold)
        )
        if styled_heading:
            labels.append("title")
            continue

        prev_is_blank_or_bof = idx == 0 or lines[idx - 1].is_blank
        next_is_blank_or_eof = idx == n - 1 or lines[idx + 1].is_blank
        prev_is_bullet = (
            idx > 0
            and not lines[idx - 1].is_blank
            and (lines[idx - 1].is_list_item or _is_bullet_line(lines[idx - 1].text))
        )
        next_is_bullet = (
            idx < n - 1
            and not lines[idx + 1].is_blank
            and (lines[idx + 1].is_list_item or _is_bullet_line(lines[idx + 1].text))
        )

        adjacent_blank_or_boundary = prev_is_blank_or_bof or next_is_blank_or_eof
        after_layout_title = prev_is_bullet and next_is_blank_or_eof
        before_layout_title = prev_is_blank_or_bof and next_is_bullet

        if (
            (adjacent_blank_or_boundary or after_layout_title or before_layout_title)
            and not _ends_with_sentence_period(text)
        ):
            labels.append("title")
        else:
            labels.append("note")

    return labels


def _resolve_title_position(
    labels: list[str], requested: TitlePosition
) -> Literal["after", "before"]:
    if requested in ("after", "before"):
        return requested

    non_blank = [lbl for lbl in labels if lbl != "blank"]
    if not non_blank or "title" not in non_blank:
        return "after"
    if non_blank[0] == "note":
        return "after"
    return "before"


def _extract_docx_layout_lines(docx_path: Path) -> list[_LayoutLine]:
    doc = Document(str(docx_path))
    lines: list[_LayoutLine] = []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            text = clean_text(block.text).strip()
            if not text:
                lines.append(_LayoutLine(text="", is_blank=True))
                continue
            style_name = block.style.name if block.style and block.style.name else ""
            is_heading = style_name.startswith("Heading")
            is_list_item = style_name.startswith("List") or _is_bullet_line(text)
            is_bold = any(bool(r.bold) for r in block.runs if r.text.strip())
            lines.append(
                _LayoutLine(
                    text=text,
                    is_blank=False,
                    max_font_size=14.0 if is_heading else 11.0,
                    is_bold=is_bold,
                    is_heading=is_heading,
                    is_list_item=is_list_item,
                )
            )
        elif isinstance(block, Table):
            for row in block.rows:
                cells: list[str] = []
                seen_tc: set[int] = set()
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id in seen_tc:
                        continue
                    seen_tc.add(tc_id)
                    cell_text = clean_text(cell.text).strip()
                    if cell_text:
                        cells.append(cell_text)
                if cells:
                    lines.append(
                        _LayoutLine(
                            text=" | ".join(cells),
                            is_blank=False,
                            max_font_size=11.0,
                        )
                    )
    return lines


def _group_book_lines(
    lines: list[_LayoutLine],
    doc_path: Path,
    rel: str,
    *,
    title_position: TitlePosition = "auto",
) -> list[ParsedEntry]:
    if not lines:
        return []

    labels = _classify_book_lines(lines)
    if "title" not in labels:
        full_text = clean_text(
            "\n".join("" if ln.is_blank else ln.text for ln in lines)
        ).strip()
        if not full_text:
            return []
        logger.info("Book parser resolved title_position=fallback for %s (no titles found)", rel)
        return [
            ParsedEntry(
                source_type="book",
                source_file=rel,
                entry_date=None,
                title=doc_path.stem,
                content=full_text,
            )
        ]

    resolved_mode = _resolve_title_position(labels, title_position)
    logger.info("Book parser resolved title_position=%s for %s", resolved_mode, rel)

    entries: list[ParsedEntry] = []

    if resolved_mode == "after":
        note_buf: list[str] = []
        title_buf: list[str] = []

        def flush_after() -> None:
            nonlocal note_buf, title_buf
            content = clean_text("\n".join(note_buf)).strip()
            if title_buf and content:
                entries.append(
                    ParsedEntry(
                        source_type="book",
                        source_file=rel,
                        entry_date=None,
                        title=" — ".join(title_buf),
                        content=content,
                    )
                )
            elif content:
                entries.append(
                    ParsedEntry(
                        source_type="book",
                        source_file=rel,
                        entry_date=None,
                        title=f"{doc_path.stem} (Unsorted)",
                        content=content,
                    )
                )
            note_buf = []
            title_buf = []

        for ln, lbl in zip(lines, labels):
            if lbl == "title":
                title_buf.append(ln.text.strip())
            elif lbl == "note":
                if title_buf:
                    flush_after()
                note_buf.append(ln.text)
            else:  # blank
                if title_buf:
                    flush_after()
                elif note_buf and note_buf[-1] != "":
                    note_buf.append("")

        if note_buf or title_buf:
            flush_after()
    else:  # "before"
        current_titles: list[str] = []
        note_buf = []

        def flush_before() -> None:
            nonlocal current_titles, note_buf
            content = clean_text("\n".join(note_buf)).strip()
            if content:
                title = (
                    " — ".join(current_titles)
                    if current_titles
                    else f"{doc_path.stem} (Unsorted)"
                )
                entries.append(
                    ParsedEntry(
                        source_type="book",
                        source_file=rel,
                        entry_date=None,
                        title=title,
                        content=content,
                    )
                )
            current_titles = []
            note_buf = []

        for ln, lbl in zip(lines, labels):
            if lbl == "title":
                if note_buf and any(part.strip() for part in note_buf):
                    flush_before()
                current_titles.append(ln.text.strip())
            elif lbl == "note":
                note_buf.append(ln.text)
            else:  # blank
                if note_buf and any(part.strip() for part in note_buf):
                    if note_buf[-1] != "":
                        note_buf.append("")

        if note_buf or current_titles:
            flush_before()

    return entries


def parse_books_pdf(
    pdf_path: Path,
    source_file: str | None = None,
    *,
    title_position: TitlePosition = "auto",
) -> list[ParsedEntry]:
    rel = source_file if source_file is not None else pdf_path.name
    return _group_book_lines(
        _extract_layout_lines(pdf_path),
        pdf_path,
        rel,
        title_position=title_position,
    )


def parse_books_docx(
    docx_path: Path,
    source_file: str | None = None,
    *,
    title_position: TitlePosition = "auto",
) -> list[ParsedEntry]:
    rel = source_file if source_file is not None else docx_path.name
    return _group_book_lines(
        _extract_docx_layout_lines(docx_path),
        docx_path,
        rel,
        title_position=title_position,
    )


def _iter_source_files(raw_dir: Path, subdir: str) -> list[Path]:
    source_root = raw_dir / subdir
    if not source_root.exists():
        return []
    matched: list[Path] = []
    for root_str, dirs, files in source_root.walk():
        dirs.sort()
        for filename in sorted(files, key=str.lower):
            if filename.startswith("~$"):
                continue
            path = root_str / filename
            if path.suffix.lower() in SUPPORTED_EXTENSIONS:
                matched.append(path)
    return matched


def _audit_records(
    records: list[tuple[str, str | None, str | None, int]],
    report: IngestReport,
) -> None:
    journal_date_counts: dict[str, int] = defaultdict(int)
    for source_type, entry_date, title, word_count in records:
        if entry_date is not None and (
            entry_date < "2010-01-01" or entry_date > "2027-12-31"
        ):
            report.out_of_range_dates.append((source_type, entry_date, title))
        if source_type == "journal" and entry_date is not None:
            journal_date_counts[entry_date] += 1
        if word_count > 3000:
            report.abnormally_long.append((source_type, entry_date, title, word_count))
        if word_count < 5:
            report.abnormally_short.append((source_type, entry_date, title, word_count))

    for date_str, count in sorted(journal_date_counts.items()):
        if count > 1:
            report.duplicate_journal_dates.append((date_str, count))


def _audit_db(conn: sqlite3.Connection, report: IngestReport) -> None:
    rows = conn.execute(
        "SELECT source_type, entry_date, title, COALESCE(word_count, 0) AS wc FROM entries"
    ).fetchall()
    records = [
        (str(r["source_type"]), r["entry_date"], r["title"], int(r["wc"]))
        for r in rows
    ]
    _audit_records(records, report)


def ingest_directory(
    *,
    raw_dir: Path,
    db_path: Path,
    source_filter: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
    book_title_position: TitlePosition = "auto",
    dry_run: bool = False,
) -> IngestReport:
    report = IngestReport()
    source_map: list[tuple[SourceType, str]] = [
        ("journal", "journals"),
        ("therapy", "therapy"),
        ("book", "books"),
        ("reflection", "reflections"),
    ]
    if source_filter != "all":
        source_map = [item for item in source_map if item[0] == source_filter]

    conn: sqlite3.Connection | None = None
    if not dry_run:
        init_db(db_path)
        conn = get_connection(db_path)

    parsed_records_for_audit: list[tuple[str, str | None, str | None, int]] = []

    try:
        for source_type, subdir in source_map:
            stats = report.stats_by_source.setdefault(source_type, SourceStats())
            file_paths = _iter_source_files(raw_dir, subdir)

            for file_path in file_paths:
                stats.pdfs_scanned += 1
                rel_path = file_path.relative_to(raw_dir).as_posix()
                is_docx = file_path.suffix.lower() == ".docx"

                if source_type == "journal":
                    entries, suspicious = (
                        parse_journal_docx(file_path, rel_path)
                        if is_docx
                        else parse_journal_pdf(file_path, rel_path)
                    )
                    report.suspicious_headers.extend(suspicious)
                elif source_type == "therapy":
                    entries, suspicious = (
                        parse_therapy_docx(file_path, rel_path)
                        if is_docx
                        else parse_therapy_pdf(file_path, rel_path)
                    )
                    report.suspicious_headers.extend(suspicious)
                elif source_type == "reflection":
                    entries = (
                        parse_reflection_docx(file_path, rel_path)
                        if is_docx
                        else parse_reflection_pdf(file_path, rel_path)
                    )
                else:
                    entries = (
                        parse_books_docx(
                            file_path, rel_path, title_position=book_title_position
                        )
                        if is_docx
                        else parse_books_pdf(
                            file_path, rel_path, title_position=book_title_position
                        )
                    )

                for entry in entries:
                    telemetry = compute_entry_telemetry(entry.content, entry.entry_date)
                    stats.entries_parsed += 1
                    stats.total_words += telemetry.word_count
                    parsed_records_for_audit.append(
                        (
                            entry.source_type,
                            entry.entry_date,
                            entry.title,
                            telemetry.word_count,
                        )
                    )
                    if source_type == "book":
                        report.parsed_books.append((entry, telemetry))

                    if conn is not None:
                        _, created = insert_entry_if_new(
                            conn,
                            source_type=entry.source_type,
                            source_file=entry.source_file,
                            entry_date=entry.entry_date,
                            title=entry.title,
                            content=entry.content,
                            word_count=telemetry.word_count,
                            entry_year_month=telemetry.entry_year_month,
                            pronoun_i_ratio=telemetry.pronoun_i_ratio,
                            hedge_density=telemetry.hedge_density,
                            temporal_focus=telemetry.temporal_focus,
                        )
                        if created:
                            stats.entries_inserted += 1
                        else:
                            stats.duplicates_skipped += 1

        if conn is not None:
            _audit_db(conn, report)
        else:
            _audit_records(parsed_records_for_audit, report)
    finally:
        if conn is not None:
            conn.close()

    return report


def backfill_telemetry(db_path: Path, *, force: bool = False) -> IngestReport:
    report = IngestReport()
    conn = get_connection(db_path)
    try:
        if force:
            rows = conn.execute(
                "SELECT id, entry_date, content FROM entries ORDER BY id ASC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, entry_date, content FROM entries WHERE word_count IS NULL ORDER BY id ASC"
            ).fetchall()

        for row in rows:
            telemetry = compute_entry_telemetry(str(row["content"]), row["entry_date"])
            update_entry_telemetry(
                conn,
                int(row["id"]),
                word_count=telemetry.word_count,
                entry_year_month=telemetry.entry_year_month,
                pronoun_i_ratio=telemetry.pronoun_i_ratio,
                hedge_density=telemetry.hedge_density,
                temporal_focus=telemetry.temporal_focus,
            )
            report.telemetry_backfilled += 1

        _audit_db(conn, report)
    finally:
        conn.close()
    return report


def format_audit_report(report: IngestReport, *, preview_books: bool = False) -> str:
    lines: list[str] = ["=== Personal Digest Ingest Sanity Audit ==="]

    if report.stats_by_source:
        lines.append("\n[Counts by Source]")
        for source_type in ("journal", "therapy", "book", "reflection"):
            if source_type not in report.stats_by_source:
                continue
            s = report.stats_by_source[source_type]
            lines.append(
                f"  {source_type:10s}: files={s.pdfs_scanned}, parsed={s.entries_parsed}, "
                f"inserted={s.entries_inserted}, duplicates={s.duplicates_skipped}, "
                f"words={s.total_words}"
            )

    if report.telemetry_backfilled:
        lines.append(f"\n[Telemetry Backfilled]: {report.telemetry_backfilled} row(s)")

    lines.append(
        f"\n[Suspicious Unparsed Year-Lines]: {len(report.suspicious_headers)}"
    )
    for item in report.suspicious_headers:
        lines.append(f"  - {item.source_file} (p.{item.page_number}): {item.line_text}")

    lines.append("\n[Date & Size Anomalies]")
    lines.append(f"  Out-of-range dates      : {len(report.out_of_range_dates)}")
    for stype, edate, title in report.out_of_range_dates:
        lines.append(f"    - [{stype}] {edate} ({title or 'untitled'})")

    lines.append(f"  Duplicate journal dates : {len(report.duplicate_journal_dates)}")
    for edate, count in report.duplicate_journal_dates:
        lines.append(f"    - {edate}: {count} entries")

    lines.append(f"  Abnormally long (>3000w): {len(report.abnormally_long)}")
    for stype, edate, title, wc in report.abnormally_long:
        lines.append(f"    - [{stype}] {edate or 'undated'} ({title or 'untitled'}): {wc}w")

    lines.append(f"  Abnormally short (<5w)  : {len(report.abnormally_short)}")
    for stype, edate, title, wc in report.abnormally_short:
        lines.append(f"    - [{stype}] {edate or 'undated'} ({title or 'untitled'}): {wc}w")

    if preview_books and report.parsed_books:
        lines.append("\n[Parsed Books Preview]")
        for idx, (entry, telemetry) in enumerate(report.parsed_books, start=1):
            first_line = next(
                (ln.strip() for ln in entry.content.splitlines() if ln.strip()), ""
            )
            snippet = first_line[:60]
            lines.append(
                f"  {idx:3d}. {entry.title or 'untitled'} ({telemetry.word_count}w) | {snippet}"
            )

    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pd-ingest",
        description="Ingest journal, therapy, reflection, and book-note documents (.pdf, .docx) into vault.db",
    )
    parser.add_argument("--raw-dir", type=Path, default=None)
    parser.add_argument("--db-path", type=Path, default=None)
    parser.add_argument(
        "--source-type",
        choices=("all", "journal", "therapy", "book", "reflection"),
        default="all",
    )
    parser.add_argument(
        "--book-title-position",
        choices=("auto", "after", "before"),
        default="auto",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--backfill-telemetry", action="store_true")
    parser.add_argument("--force-telemetry", action="store_true")
    parser.add_argument("--preview-books", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    raw_dir: Path = args.raw_dir if args.raw_dir is not None else settings.raw_dir
    db_path: Path = args.db_path if args.db_path is not None else settings.db_path

    if args.audit_only:
        report = IngestReport()
        if db_path.exists():
            conn = get_connection(db_path, read_only=True)
            try:
                _audit_db(conn, report)
            finally:
                conn.close()
        else:
            logger.warning("Database does not exist at %s", db_path)
        print(format_audit_report(report, preview_books=args.preview_books))
        return 0

    if args.backfill_telemetry:
        report = backfill_telemetry(db_path, force=args.force_telemetry)
        print(format_audit_report(report, preview_books=args.preview_books))
        return 0

    report = ingest_directory(
        raw_dir=raw_dir,
        db_path=db_path,
        source_filter=args.source_type,
        book_title_position=args.book_title_position,
        dry_run=args.dry_run,
    )
    print(format_audit_report(report, preview_books=args.preview_books))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
