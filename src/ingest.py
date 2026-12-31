from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal

import pymupdf
from dateutil import parser as dateutil_parser
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from src.config import get_settings
from src.db import (
    compute_chunk_hash,
    get_connection,
    init_db,
    insert_entry_if_new,
    update_entry_telemetry,
    upsert_single_file_entry,
)

logger = logging.getLogger(__name__)

SourceType = Literal["journal", "therapy", "book", "reflection"]
RoutingSourceType = Literal["journal", "therapy", "book", "reflection", "skip"]
TitlePosition = Literal["auto", "after", "before"]
TemporalFocus = Literal["past", "present", "future", "mixed"]

SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx", ".md"})
STANDARD_SOURCE_FOLDERS: tuple[tuple[SourceType, str], ...] = (
    ("journal", "journals"),
    ("therapy", "therapy"),
    ("book", "books"),
    ("reflection", "reflections"),
)
VALID_ROUTING_TYPES = frozenset({"journal", "therapy", "book", "reflection", "skip"})

HARD_IGNORED_DIRS = frozenset(
    {
        ".obsidian",
        ".trash",
        ".git",
        ".github",
        ".vscode",
        "node_modules",
        "__pycache__",
        ".smart-connections",
        ".makemd",
        ".space",
    }
)
SOFT_SKIPPED_DIRS = frozenset(
    {
        "templates",
        "template",
        "attachments",
        "attachment",
        "assets",
        "images",
        "img",
        "media",
        "files",
        "excalidraw",
        "canvas",
        "archive",
        "archives",
    }
)
_BINARY_EMBED_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".bmp",
        ".pdf",
        ".mp3",
        ".m4a",
        ".wav",
        ".ogg",
        ".mp4",
        ".mov",
        ".webm",
        ".canvas",
        ".excalidraw",
    }
)
_GENERIC_FOLDER_CONTAINERS = frozenset(
    {
        "journals",
        "journal",
        "therapy",
        "books",
        "book",
        "reflections",
        "reflection",
        "obsidian",
        "vault",
        "notes",
        "raw",
    }
)
_NUMERIC_SEGMENT_RE = re.compile(r"^(?:\d{4}|\d{2}|\d{4}-\d{2})$")
_DATE_FILENAME_PREFIX_RE = re.compile(r"^(\d{4})[-_.]?(\d{2})[-_.]?(\d{2})\b")
_THERAPY_DIR_RE = re.compile(r"\b(?:therapy|therapist|counseling|sessions?)\b", re.IGNORECASE)
_BOOK_DIR_RE = re.compile(r"\b(?:books?|readwise|kindle|reading|literature)\b", re.IGNORECASE)
_JOURNAL_DIR_RE = re.compile(r"\b(?:journals?|daily|diary|dailies|daybook)\b", re.IGNORECASE)
_MD_HEADING_PREFIX_RE = re.compile(r"^#{1,6}\s+")
_H1_HEADING_RE = re.compile(r"^#\s+(.+?)\s*$")
_OBSIDIAN_COMMENT_RE = re.compile(r"%%.*?%%", re.DOTALL)
_PLUGIN_BLOCK_RE = re.compile(
    r"```(?:dataview|dataviewjs|templater|tasks|meta-bind)\b.*?```",
    re.DOTALL | re.IGNORECASE,
)
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_EMBED_RE = re.compile(r"!\[\[([^\]]+)\]\]")
_WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
_INLINE_TAG_RE = re.compile(r"(?:^|(?<=\s))#(?!#)[A-Za-z][A-Za-z0-9_/-]{0,63}")
_TAG_ONLY_LINE_RE = re.compile(
    r"^\s*(?:tags?\s*:\s*)?(?:#[A-Za-z][A-Za-z0-9_/-]{0,63}[\s,]*)+$",
    re.IGNORECASE,
)
_CALLOUT_RE = re.compile(r"^(\s*>\s*)\[!([A-Za-z0-9_-]+)\][+-]?\s*(.*)$")
_TASK_CHECKBOX_RE = re.compile(r"^(\s*[-*+]\s+)\[[ xX/-]\]\s+")
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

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
class IngestConfig:
    version: int = 1
    default_unmatched: RoutingSourceType = "reflection"
    folder_overrides: dict[str, RoutingSourceType] = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoveredFolder:
    rel_path: str
    is_standard: bool
    status: Literal["ready", "empty", "missing"]
    file_counts: dict[str, int]
    total_files: int
    inferred_source_type: RoutingSourceType
    effective_source_type: RoutingSourceType
    override_active: bool
    reason: str


@dataclass(frozen=True)
class ObsidianFrontmatter:
    tags: tuple[str, ...] = ()
    links: tuple[str, ...] = ()
    entry_date: str | None = None
    title: str | None = None
    author: str | None = None
    source_type: RoutingSourceType | None = None


@dataclass(frozen=True)
class ParsedEntry:
    source_type: SourceType
    source_file: str
    entry_date: str | None
    title: str | None
    content: str
    entry_tags: tuple[str, ...] = ()
    entry_links: tuple[str, ...] = ()
    is_single_file: bool = False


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
    entries_updated: int = 0
    duplicates_skipped: int = 0
    total_words: int = 0


@dataclass
class IngestReport:
    stats_by_source: dict[str, SourceStats] = field(default_factory=dict)
    suspicious_headers: list[SuspiciousHeader] = field(default_factory=list)
    sparse_pdfs: list[tuple[str, int, float]] = field(default_factory=list)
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


def _strip_markdown_wrappers(line: str) -> str:
    s = _MD_HEADING_PREFIX_RE.sub("", line.strip()).strip()
    changed = True
    while changed and len(s) >= 4:
        changed = False
        for marker in ("**", "__"):
            if s.startswith(marker) and s.endswith(marker):
                s = s[len(marker) : -len(marker)].strip()
                changed = True
    return s


def parse_date_header(line: str) -> str | None:
    stripped = _strip_markdown_wrappers(_ZERO_WIDTH_RE.sub("", line))
    if not stripped or len(stripped) > 45:
        return None

    cleaned = stripped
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


def _normalize_rel_key(raw: str) -> str:
    return raw.replace("\\", "/").strip().strip("/")


def load_ingest_config(config_path: Path | None) -> IngestConfig:
    if config_path is None or not config_path.is_file():
        return IngestConfig()
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Failed to parse ingest config at %s; using defaults", config_path)
        return IngestConfig()
    if not isinstance(data, dict):
        return IngestConfig()

    raw_default = str(data.get("default_unmatched", "reflection")).strip().lower()
    default_unmatched: RoutingSourceType = (
        raw_default if raw_default in VALID_ROUTING_TYPES else "reflection"  # type: ignore[assignment]
    )
    overrides: dict[str, RoutingSourceType] = {}
    raw_overrides = data.get("folder_overrides", {})
    if isinstance(raw_overrides, dict):
        for k, v in raw_overrides.items():
            key = _normalize_rel_key(str(k))
            val = str(v).strip().lower()
            if key and val in VALID_ROUTING_TYPES:
                overrides[key] = val  # type: ignore[assignment]

    return IngestConfig(
        version=int(data.get("version", 1)),
        default_unmatched=default_unmatched,
        folder_overrides=overrides,
    )


def save_ingest_config(config_path: Path, config: IngestConfig) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    normalized_overrides = {
        _normalize_rel_key(k): v
        for k, v in sorted(config.folder_overrides.items())
        if _normalize_rel_key(k) and v in VALID_ROUTING_TYPES
    }
    payload = {
        "version": config.version,
        "default_unmatched": (
            config.default_unmatched
            if config.default_unmatched in VALID_ROUTING_TYPES
            else "reflection"
        ),
        "folder_overrides": normalized_overrides,
    }
    config_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _is_supported_file(path: Path) -> bool:
    name = path.name
    if name.startswith("~$") or name.startswith("."):
        return False
    lower = name.lower()
    if lower.endswith(".excalidraw.md"):
        return False
    return path.suffix.lower() in SUPPORTED_EXTENSIONS


def _is_hard_ignored_dir(dirname: str) -> bool:
    return dirname.lower() in HARD_IGNORED_DIRS


def _collect_supported_files(folder: Path, *, recursive: bool = True) -> list[Path]:
    if not folder.is_dir():
        return []
    matched: list[Path] = []
    if not recursive:
        for child in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if child.is_file() and _is_supported_file(child):
                matched.append(child)
        return matched
    for root_path, dirs, files in folder.walk():
        dirs[:] = sorted(d for d in dirs if not _is_hard_ignored_dir(d))
        for filename in sorted(files, key=str.lower):
            candidate = root_path / filename
            if _is_supported_file(candidate):
                matched.append(candidate)
    return matched


def _count_by_ext(files: list[Path]) -> dict[str, int]:
    counts = {"pdf": 0, "docx": 0, "md": 0}
    for f in files:
        ext = f.suffix.lower().lstrip(".")
        if ext in counts:
            counts[ext] += 1
    return counts


def _infer_folder_source_type(
    rel_path: str,
    files: list[Path],
    default_unmatched: RoutingSourceType,
) -> tuple[RoutingSourceType, str]:
    segments = [seg.lower() for seg in PurePosixPath(rel_path).parts if seg and seg != "."]
    if any(seg in SOFT_SKIPPED_DIRS for seg in segments):
        return "skip", "template/attachment folder name"

    leaf = segments[-1] if segments else ""
    if leaf and _THERAPY_DIR_RE.search(leaf):
        return "therapy", "folder name matches therapy"
    if leaf and _BOOK_DIR_RE.search(leaf):
        return "book", "folder name matches book"
    if leaf and _JOURNAL_DIR_RE.search(leaf):
        return "journal", "folder name matches journal"

    md_files = [f for f in files if f.suffix.lower() == ".md"]
    if len(md_files) >= 2:
        dated_count = sum(
            1 for f in md_files if _DATE_FILENAME_PREFIX_RE.match(f.stem)
        )
        if dated_count / len(md_files) >= 0.6:
            return "journal", "date-named markdown notes"

    return default_unmatched, "default unmatched policy"


def scan_raw_sources(
    raw_dir: Path,
    config: IngestConfig | None = None,
) -> list[DiscoveredFolder]:
    cfg = config if config is not None else IngestConfig()
    discovered: list[DiscoveredFolder] = []
    standard_names = {subdir.lower() for _, subdir in STANDARD_SOURCE_FOLDERS}

    for source_type, subdir in STANDARD_SOURCE_FOLDERS:
        folder_path = raw_dir / subdir
        if not folder_path.exists():
            status: Literal["ready", "empty", "missing"] = "missing"
            files: list[Path] = []
            reason = "folder not mounted (will skip)"
        else:
            files = _collect_supported_files(folder_path, recursive=True)
            if files:
                status = "ready"
                reason = "standard folder"
            else:
                status = "empty"
                reason = "no supported files found"
        override_val = cfg.folder_overrides.get(subdir)
        discovered.append(
            DiscoveredFolder(
                rel_path=subdir,
                is_standard=True,
                status=status,
                file_counts=_count_by_ext(files),
                total_files=len(files),
                inferred_source_type=source_type,
                effective_source_type=override_val if override_val is not None else source_type,
                override_active=override_val is not None,
                reason=reason,
            )
        )

    if not raw_dir.is_dir():
        return discovered

    extra_candidates: list[tuple[str, list[Path]]] = []
    for child in sorted(raw_dir.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir():
            continue
        if child.name.lower() in standard_names or _is_hard_ignored_dir(child.name):
            continue

        is_obsidian_vault = (child / ".obsidian").is_dir()
        subdirs = [
            sd
            for sd in sorted(child.iterdir(), key=lambda p: p.name.lower())
            if sd.is_dir() and not _is_hard_ignored_dir(sd.name)
        ]
        has_subdirs_with_files = any(
            bool(_collect_supported_files(sd, recursive=True)) for sd in subdirs
        )
        if is_obsidian_vault or has_subdirs_with_files:
            root_files = _collect_supported_files(child, recursive=False)
            if root_files:
                extra_candidates.append((child.relative_to(raw_dir).as_posix(), root_files))
            for sd in subdirs:
                sd_files = _collect_supported_files(sd, recursive=True)
                extra_candidates.append((sd.relative_to(raw_dir).as_posix(), sd_files))
        else:
            d_files = _collect_supported_files(child, recursive=True)
            extra_candidates.append((child.relative_to(raw_dir).as_posix(), d_files))

    root_level_files = _collect_supported_files(raw_dir, recursive=False)
    if root_level_files:
        extra_candidates.append((".", root_level_files))

    for rel_path, files in extra_candidates:
        if files:
            status = "ready"
            inferred, reason = _infer_folder_source_type(rel_path, files, cfg.default_unmatched)
        else:
            status = "empty"
            inferred, reason = _infer_folder_source_type(rel_path, files, cfg.default_unmatched)
            if inferred != "skip":
                reason = "no supported files found"
        override_val = cfg.folder_overrides.get(rel_path)
        discovered.append(
            DiscoveredFolder(
                rel_path=rel_path,
                is_standard=False,
                status=status,
                file_counts=_count_by_ext(files),
                total_files=len(files),
                inferred_source_type=inferred,
                effective_source_type=override_val if override_val is not None else inferred,
                override_active=override_val is not None,
                reason=reason,
            )
        )

    return discovered


def derive_folder_context(source_file: str) -> str | None:
    parts = [p for p in PurePosixPath(source_file.replace("\\", "/")).parts[:-1] if p and p != "."]
    while parts and parts[0].lower() in _GENERIC_FOLDER_CONTAINERS:
        parts.pop(0)
    meaningful = [p for p in parts if not _NUMERIC_SEGMENT_RE.match(p)]
    if not meaningful:
        return None
    return " / ".join(meaningful)


def _strip_outer_quotes(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1].strip()
    return s


def _normalize_tag(raw: str) -> str | None:
    s = _strip_outer_quotes(raw).lstrip("#").strip().lower()
    s = re.sub(r"\s+", "-", s)
    return s or None


def _extract_wikilink_display_and_target(inner: str) -> tuple[str | None, str]:
    alias: str | None = None
    target_part = inner
    if "|" in inner:
        target_part, alias_part = inner.split("|", 1)
        alias = alias_part.strip() or None
    base = re.split(r"[#^]", target_part, maxsplit=1)[0].strip()
    base_name = base.rsplit("/", 1)[-1].strip()
    link_target: str | None = None
    if base_name and not _ISO_DATE_RE.match(base_name):
        link_target = base_name
    display = alias if alias is not None else base_name
    return link_target, display


def _add_unique_tag(tags: list[str], seen: set[str], raw_tag: str, *, limit: int = 25) -> None:
    if len(tags) >= limit:
        return
    norm = _normalize_tag(raw_tag)
    if norm and norm not in seen:
        seen.add(norm)
        tags.append(norm)


def _add_unique_link(links: list[str], seen_lower: set[str], target: str | None, *, limit: int = 25) -> None:
    if len(links) >= limit or not target:
        return
    key = target.lower()
    if key not in seen_lower:
        seen_lower.add(key)
        links.append(target)


def _parse_frontmatter_date(raw: str) -> str | None:
    cleaned = _strip_outer_quotes(raw).replace("[[", "").replace("]]", "").strip()
    if not cleaned:
        return None
    m = _ISO_DATE_PREFIX_RE.match(cleaned)
    if m:
        candidate = m.group(1)
        try:
            dt = datetime.strptime(candidate, "%Y-%m-%d")
        except ValueError:
            return None
        if 2010 <= dt.year <= 2027:
            return candidate
        return None
    return parse_date_header(cleaned)


def _map_frontmatter_source_type(raw: str) -> RoutingSourceType | None:
    val = _strip_outer_quotes(raw).lower()
    if val in ("journal", "daily"):
        return "journal"
    if val == "therapy":
        return "therapy"
    if val in ("book", "books", "reading", "literature"):
        return "book"
    if val in ("reflection", "essay", "note"):
        return "reflection"
    if val in ("skip", "template"):
        return "skip"
    return None


def _clean_frontmatter_scalar(raw: str) -> str:
    s = _strip_outer_quotes(raw)
    def _replace_wl(match: re.Match[str]) -> str:
        _, display = _extract_wikilink_display_and_target(match.group(1))
        return display
    return _WIKILINK_RE.sub(_replace_wl, s).strip()


def parse_obsidian_frontmatter(text: str) -> tuple[ObsidianFrontmatter, str]:
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return ObsidianFrontmatter(), normalized

    lines = normalized.split("\n")
    end_idx: int | None = None
    for idx in range(1, min(len(lines), 201)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return ObsidianFrontmatter(), normalized

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])

    tags: list[str] = []
    seen_tags: set[str] = set()
    links: list[str] = []
    seen_links: set[str] = set()
    entry_date: str | None = None
    title: str | None = None
    author: str | None = None
    source_type: RoutingSourceType | None = None

    kv_fields: dict[str, list[str]] = defaultdict(list)
    current_key: str | None = None

    for raw_line in fm_lines:
        for wl_match in _WIKILINK_RE.finditer(raw_line):
            target, _ = _extract_wikilink_display_and_target(wl_match.group(1))
            _add_unique_link(links, seen_links, target)

        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if raw_line.lstrip().startswith("- ") and current_key is not None:
            item_val = stripped[2:].strip()
            kv_fields[current_key].append(item_val)
            continue

        if ":" in raw_line:
            key_raw, val_raw = raw_line.split(":", 1)
            key = key_raw.strip().lower()
            val = val_raw.strip()
            current_key = key
            if val:
                if val.startswith("[") and val.endswith("]") and not val.startswith("[["):
                    inner = val[1:-1].strip()
                    if inner:
                        for part in inner.split(","):
                            if part.strip():
                                kv_fields[key].append(part.strip())
                else:
                    kv_fields[key].append(val)

    for tag_key in ("tags", "tag"):
        for val in kv_fields.get(tag_key, []):
            parts = [p for p in re.split(r"[,\s]+", _strip_outer_quotes(val)) if p]
            for part in parts:
                _add_unique_tag(tags, seen_tags, part)

    for date_key in ("date", "journal_date", "created"):
        for val in kv_fields.get(date_key, []):
            parsed = _parse_frontmatter_date(val)
            if parsed is not None:
                entry_date = parsed
                break
        if entry_date is not None:
            break

    if kv_fields.get("title"):
        t = _clean_frontmatter_scalar(kv_fields["title"][0])
        if t:
            title = t

    for auth_key in ("author", "authors"):
        if kv_fields.get(auth_key):
            a = _clean_frontmatter_scalar(kv_fields[auth_key][0])
            if a:
                author = a
                break

    for st_key in ("source_type", "type", "category"):
        for val in kv_fields.get(st_key, []):
            mapped = _map_frontmatter_source_type(val)
            if mapped is not None:
                source_type = mapped
                break
        if source_type is not None:
            break

    return (
        ObsidianFrontmatter(
            tags=tuple(tags),
            links=tuple(links),
            entry_date=entry_date,
            title=title,
            author=author,
            source_type=source_type,
        ),
        body,
    )


def _strip_comments_and_plugins(body: str) -> str:
    cleaned = _OBSIDIAN_COMMENT_RE.sub("", body)
    cleaned = _PLUGIN_BLOCK_RE.sub("", cleaned)
    return cleaned


def clean_obsidian_markdown(body: str) -> tuple[str, list[str], list[str]]:
    text = _strip_comments_and_plugins(body)
    masks: list[tuple[str, str]] = []

    def _mask(match: re.Match[str]) -> str:
        token = f"\x00CODE{len(masks)}\x00"
        masks.append((token, match.group(0)))
        return token

    text = _FENCED_CODE_RE.sub(_mask, text)
    text = _INLINE_CODE_RE.sub(_mask, text)

    links: list[str] = []
    seen_links: set[str] = set()
    tags: list[str] = []
    seen_tags: set[str] = set()

    def _replace_embed(match: re.Match[str]) -> str:
        inner = match.group(1)
        target_before = re.split(r"[|#]", inner, maxsplit=1)[0].strip()
        suffix = Path(target_before).suffix.lower()
        if suffix in _BINARY_EMBED_EXTENSIONS:
            return ""
        link_target, display = _extract_wikilink_display_and_target(inner)
        _add_unique_link(links, seen_links, link_target)
        return display

    text = _EMBED_RE.sub(_replace_embed, text)

    def _replace_wikilink(match: re.Match[str]) -> str:
        link_target, display = _extract_wikilink_display_and_target(match.group(1))
        _add_unique_link(links, seen_links, link_target)
        return display

    text = _WIKILINK_RE.sub(_replace_wikilink, text)

    out_lines: list[str] = []
    for line in text.split("\n"):
        if _TAG_ONLY_LINE_RE.match(line):
            for tag_match in _INLINE_TAG_RE.finditer(line):
                _add_unique_tag(tags, seen_tags, tag_match.group(0))
            continue

        def _replace_inline_tag(match: re.Match[str]) -> str:
            raw_tok = match.group(0)
            _add_unique_tag(tags, seen_tags, raw_tok)
            return raw_tok.lstrip("#")

        line = _INLINE_TAG_RE.sub(_replace_inline_tag, line)

        callout_m = _CALLOUT_RE.match(line)
        if callout_m:
            prefix, kind, rest = callout_m.groups()
            label = kind.capitalize()
            line = f"{prefix}{label}: {rest}" if rest.strip() else f"{prefix}{label}:"
        else:
            line = _TASK_CHECKBOX_RE.sub(r"\1", line)

        out_lines.append(line)

    rebuilt = "\n".join(out_lines)
    # Restore masked code spans before clean_text() strips NUL bytes.
    for token, original in masks:
        rebuilt = rebuilt.replace(token, original)

    return clean_text(rebuilt).strip(), tags, links


def _merge_ordered_unique(
    first: tuple[str, ...] | list[str],
    second: tuple[str, ...] | list[str],
    *,
    case_insensitive: bool = False,
    limit: int = 25,
) -> tuple[str, ...]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*first, *second):
        key = item.lower() if case_insensitive else item
        if item and key not in seen:
            seen.add(key)
            merged.append(item)
            if len(merged) >= limit:
                break
    return tuple(merged)


def _extract_filename_date(stem: str) -> str | None:
    m = _DATE_FILENAME_PREFIX_RE.match(stem.strip())
    if not m:
        return None
    candidate = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    try:
        dt = datetime.strptime(candidate, "%Y-%m-%d")
    except ValueError:
        return None
    if 2010 <= dt.year <= 2027:
        return candidate
    return None


def _extract_leading_h1(body: str) -> str | None:
    for line in body.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        m = _H1_HEADING_RE.match(stripped)
        if m:
            heading = m.group(1).strip()
            if heading and parse_date_header(heading) is None:
                return heading
        break
    return None


def _resolve_markdown_source_type(
    default_source_type: SourceType,
    fm: ObsidianFrontmatter,
    all_tags: tuple[str, ...],
    *,
    is_standard_folder: bool,
) -> RoutingSourceType:
    if fm.source_type is not None:
        return fm.source_type
    if not is_standard_folder:
        tag_set = {t.lower() for t in all_tags}
        tag_leaves = {t.split("/")[-1] for t in tag_set}
        combined = tag_set | tag_leaves
        if "therapy" in combined:
            return "therapy"
        if combined & {"book", "books", "readwise"}:
            return "book"
        if combined & {"journal", "daily"}:
            return "journal"
    return default_source_type


def parse_markdown_file(
    md_path: Path,
    source_file: str | None = None,
    *,
    default_source_type: SourceType = "reflection",
    is_standard_folder: bool = False,
) -> tuple[list[ParsedEntry], list[SuspiciousHeader], bool]:
    rel = source_file if source_file is not None else md_path.name
    raw_text = md_path.read_text(encoding="utf-8", errors="replace")
    fm, raw_body = parse_obsidian_frontmatter(raw_text)
    cleaned_body, inline_tags, inline_links = clean_obsidian_markdown(raw_body)

    all_tags = _merge_ordered_unique(fm.tags, inline_tags, case_insensitive=True)
    all_links = _merge_ordered_unique(fm.links, inline_links, case_insensitive=True)

    resolved_type = _resolve_markdown_source_type(
        default_source_type,
        fm,
        all_tags,
        is_standard_folder=is_standard_folder,
    )
    if resolved_type == "skip":
        return [], [], True

    if not cleaned_body.strip():
        return [], [], False

    if resolved_type in ("journal", "therapy"):
        date_header_indices = [
            idx
            for idx, line in enumerate(cleaned_body.split("\n"))
            if parse_date_header(line) is not None
        ]
        if len(date_header_indices) >= 2:
            split_entries, suspicious = _parse_dated_pages(
                [(1, _strip_comments_and_plugins(raw_body))],
                md_path,
                rel,
                source_type=resolved_type,
                min_preamble_words=20 if resolved_type == "journal" else 5,
                preamble_title=(
                    f"{md_path.stem} (preamble)"
                    if resolved_type == "journal"
                    else md_path.stem
                ),
            )
            enriched: list[ParsedEntry] = []
            for entry in split_entries:
                sec_body, sec_tags, sec_links = clean_obsidian_markdown(entry.content)
                if not sec_body.strip():
                    continue
                enriched.append(
                    ParsedEntry(
                        source_type=entry.source_type,
                        source_file=entry.source_file,
                        entry_date=entry.entry_date,
                        title=entry.title,
                        content=sec_body,
                        entry_tags=_merge_ordered_unique(fm.tags, sec_tags, case_insensitive=True),
                        entry_links=_merge_ordered_unique(fm.links, sec_links, case_insensitive=True),
                        is_single_file=False,
                    )
                )
            return enriched, suspicious, False

        entry_date = fm.entry_date or _extract_filename_date(md_path.stem)
        content_final = cleaned_body
        if entry_date is None and len(date_header_indices) == 1:
            body_lines = cleaned_body.split("\n")
            first_non_blank_idx = next(
                (i for i, ln in enumerate(body_lines) if ln.strip()),
                None,
            )
            if first_non_blank_idx == date_header_indices[0]:
                parsed_d = parse_date_header(body_lines[first_non_blank_idx])
                if parsed_d is not None:
                    entry_date = parsed_d
                    content_final = "\n".join(body_lines[first_non_blank_idx + 1 :]).strip()

        if not content_final:
            return [], [], False

        title = fm.title or _extract_leading_h1(content_final) or md_path.stem
        if (
            resolved_type == "journal"
            and fm.title is None
            and _extract_leading_h1(content_final) is None
            and entry_date is not None
            and md_path.stem.strip() == entry_date
        ):
            title = None

        return (
            [
                ParsedEntry(
                    source_type=resolved_type,
                    source_file=rel,
                    entry_date=entry_date,
                    title=title,
                    content=content_final,
                    entry_tags=all_tags,
                    entry_links=all_links,
                    is_single_file=True,
                )
            ],
            [],
            False,
        )

    if resolved_type == "book":
        title = fm.title or _extract_leading_h1(cleaned_body) or md_path.stem
        if fm.author and fm.author.lower() not in title.lower():
            title = f"{title} — {fm.author}"
        return (
            [
                ParsedEntry(
                    source_type="book",
                    source_file=rel,
                    entry_date=fm.entry_date,
                    title=title,
                    content=cleaned_body,
                    entry_tags=all_tags,
                    entry_links=all_links,
                    is_single_file=True,
                )
            ],
            [],
            False,
        )

    # reflection
    entry_date = fm.entry_date or _extract_filename_date(md_path.stem)
    title = fm.title or _extract_leading_h1(cleaned_body) or md_path.stem
    return (
        [
            ParsedEntry(
                source_type="reflection",
                source_file=rel,
                entry_date=entry_date,
                title=title,
                content=cleaned_body,
                entry_tags=all_tags,
                entry_links=all_links,
                is_single_file=True,
            )
        ],
        [],
        False,
    )


def _check_sparse_pdf(pdf_path: Path, rel_path: str) -> tuple[str, int, float] | None:
    try:
        with pymupdf.open(pdf_path) as doc:
            page_count = len(doc)
            if page_count < 1:
                return None
            non_ws_chars = sum(
                len("".join(page.get_text("text").split())) for page in doc
            )
    except Exception:
        return None
    avg_chars = non_ws_chars / page_count
    if avg_chars < 50.0:
        return (rel_path, page_count, round(avg_chars, 1))
    return None


def _iter_source_files(raw_dir: Path, subdir: str) -> list[Path]:
    source_root = raw_dir / subdir
    return _collect_supported_files(source_root, recursive=True)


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


def _files_for_discovered_folder(raw_dir: Path, folder: DiscoveredFolder) -> list[Path]:
    if folder.rel_path == ".":
        return _collect_supported_files(raw_dir, recursive=False)
    target = raw_dir / folder.rel_path
    if not target.is_dir():
        return []
    if not folder.is_standard and "/" not in folder.rel_path:
        is_obsidian_vault = (target / ".obsidian").is_dir()
        subdirs = [
            sd
            for sd in target.iterdir()
            if sd.is_dir() and not _is_hard_ignored_dir(sd.name)
        ]
        has_subdirs_with_files = any(
            bool(_collect_supported_files(sd, recursive=True)) for sd in subdirs
        )
        if is_obsidian_vault or has_subdirs_with_files:
            return _collect_supported_files(target, recursive=False)
    return _collect_supported_files(target, recursive=True)


def ingest_directory(
    *,
    raw_dir: Path,
    db_path: Path,
    source_filter: Literal["all", "journal", "therapy", "book", "reflection"] = "all",
    book_title_position: TitlePosition = "auto",
    dry_run: bool = False,
    config: IngestConfig | None = None,
    config_path: Path | None = None,
) -> IngestReport:
    report = IngestReport()
    resolved_config = (
        config
        if config is not None
        else load_ingest_config(
            config_path if config_path is not None else (db_path.parent / "ingest_config.json")
        )
    )
    discovered_folders = scan_raw_sources(raw_dir, resolved_config)

    conn: sqlite3.Connection | None = None
    if not dry_run:
        init_db(db_path)
        conn = get_connection(db_path)

    parsed_records_for_audit: list[tuple[str, str | None, str | None, int]] = []
    seen_files: set[Path] = set()

    chunk_entry_text_fn = None
    verify_verbatim_fn = None
    if conn is not None:
        from src.preprocess import chunk_entry_text, verify_verbatim

        chunk_entry_text_fn = chunk_entry_text
        verify_verbatim_fn = verify_verbatim

    try:
        for folder in discovered_folders:
            if folder.effective_source_type == "skip":
                continue
            if folder.status != "ready":
                continue
            if source_filter != "all" and folder.effective_source_type != source_filter:
                # Still inspect standard/other folders only if filter matches.
                continue

            folder_source_type: SourceType = folder.effective_source_type  # type: ignore[assignment]
            file_paths = _files_for_discovered_folder(raw_dir, folder)

            for file_path in file_paths:
                resolved_file = file_path.resolve()
                if resolved_file in seen_files:
                    continue
                seen_files.add(resolved_file)

                rel_path = file_path.relative_to(raw_dir).as_posix()
                suffix = file_path.suffix.lower()
                is_docx = suffix == ".docx"
                is_md = suffix == ".md"

                if suffix == ".pdf":
                    sparse_info = _check_sparse_pdf(file_path, rel_path)
                    if sparse_info is not None:
                        report.sparse_pdfs.append(sparse_info)

                if is_md:
                    entries, suspicious, skipped = parse_markdown_file(
                        file_path,
                        rel_path,
                        default_source_type=folder_source_type,
                        is_standard_folder=folder.is_standard,
                    )
                    report.suspicious_headers.extend(suspicious)
                    if skipped:
                        continue
                    stats_key = entries[0].source_type if entries else folder_source_type
                    stats = report.stats_by_source.setdefault(stats_key, SourceStats())
                    stats.pdfs_scanned += 1
                else:
                    stats = report.stats_by_source.setdefault(folder_source_type, SourceStats())
                    stats.pdfs_scanned += 1
                    if folder_source_type == "journal":
                        entries, suspicious = (
                            parse_journal_docx(file_path, rel_path)
                            if is_docx
                            else parse_journal_pdf(file_path, rel_path)
                        )
                        report.suspicious_headers.extend(suspicious)
                    elif folder_source_type == "therapy":
                        entries, suspicious = (
                            parse_therapy_docx(file_path, rel_path)
                            if is_docx
                            else parse_therapy_pdf(file_path, rel_path)
                        )
                        report.suspicious_headers.extend(suspicious)
                    elif folder_source_type == "reflection":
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
                    entry_stats = report.stats_by_source.setdefault(entry.source_type, SourceStats())
                    telemetry = compute_entry_telemetry(entry.content, entry.entry_date)
                    entry_stats.entries_parsed += 1
                    entry_stats.total_words += telemetry.word_count
                    parsed_records_for_audit.append(
                        (
                            entry.source_type,
                            entry.entry_date,
                            entry.title,
                            telemetry.word_count,
                        )
                    )
                    if entry.source_type == "book":
                        report.parsed_books.append((entry, telemetry))

                    if conn is not None:
                        if entry.is_single_file:
                            assert chunk_entry_text_fn is not None
                            assert verify_verbatim_fn is not None
                            active_hashes = [
                                compute_chunk_hash(entry.source_type, chunk)
                                for chunk in chunk_entry_text_fn(entry.content)
                            ]
                            _, outcome = upsert_single_file_entry(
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
                                entry_tags=entry.entry_tags,
                                entry_links=entry.entry_links,
                                active_chunk_hashes=active_hashes,
                                quote_verifier=lambda q, c: verify_verbatim_fn(q, c)[0],
                            )
                            if outcome == "inserted":
                                entry_stats.entries_inserted += 1
                            elif outcome == "updated":
                                entry_stats.entries_updated += 1
                            else:
                                entry_stats.duplicates_skipped += 1
                        else:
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
                                entry_tags=entry.entry_tags,
                                entry_links=entry.entry_links,
                            )
                            if created:
                                entry_stats.entries_inserted += 1
                            else:
                                entry_stats.duplicates_skipped += 1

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
                f"inserted={s.entries_inserted}, updated={s.entries_updated}, "
                f"duplicates={s.duplicates_skipped}, words={s.total_words}"
            )

    if report.telemetry_backfilled:
        lines.append(f"\n[Telemetry Backfilled]: {report.telemetry_backfilled} row(s)")

    if report.sparse_pdfs:
        lines.append(f"\n[Sparse / Image-Only PDFs (needs OCR)]: {len(report.sparse_pdfs)}")
        for rel_path, page_count, avg_chars in report.sparse_pdfs:
            lines.append(
                f"  - {rel_path}: {page_count} page(s), avg {avg_chars:.1f} chars/page"
            )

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
        description="Ingest journal, therapy, reflection, and book-note documents (.pdf, .docx, .md) into vault.db",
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
