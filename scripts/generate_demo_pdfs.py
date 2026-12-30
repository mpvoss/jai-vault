"""Generate a 2-year synthetic personal archive (Maya Chen, 2025-2026) as PDFs.

Uses PyMuPDF (already installed in this project) with no extra dependencies.
Outputs into demo_data/raw/ by default:
  - journals/journals_2025.pdf    (150 entries)
  - journals/journals_2026.pdf    (150 entries)
  - therapy/therapy_notes.pdf     (24 monthly entries)
  - books/book_highlights.pdf     (20 book sections, 58 highlights)
  - reflections/reflections_undated.pdf (16 undated essays; or 16 files with --split-reflections)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pymupdf

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from demo_content.books import BOOK_SECTIONS
from demo_content.journals_2025_h1 import ENTRIES_2025_H1
from demo_content.journals_2025_h2 import ENTRIES_2025_H2
from demo_content.journals_2026_h1 import ENTRIES_2026_H1
from demo_content.journals_2026_h2 import ENTRIES_2026_H2
from demo_content.reflections import REFLECTIONS
from demo_content.therapy import THERAPY_ENTRIES

PAGE_WIDTH = 612.0  # US Letter
PAGE_HEIGHT = 792.0
MARGIN_X = 64.0
MARGIN_TOP = 64.0
MARGIN_BOTTOM = 60.0
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN_X

HELV = pymupdf.Font("helv")
HEBO = pymupdf.Font("hebo")

# Map non-WinAnsi glyphs to safe equivalents for PDF base14 fonts.
_FONT_SAFE_MAP = str.maketrans(
    {
        "\u014d": "o",  # ō (Jun'ichirō)
        "\u2014": "--",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)


def _safe_text(text: str) -> str:
    return text.translate(_FONT_SAFE_MAP)


def _wrap_line(text: str, font: pymupdf.Font, fontsize: float, max_width: float) -> list[str]:
    if not text:
        return [""]
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if font.text_length(candidate, fontsize=fontsize) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


class _PdfFlowWriter:
    def __init__(self) -> None:
        self.doc = pymupdf.open()
        self.page: pymupdf.Page | None = None
        self.y = PAGE_HEIGHT

    def new_page(self) -> None:
        self.page = self.doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        self.y = MARGIN_TOP

    def ensure_space(self, needed: float) -> None:
        if self.page is None or self.y + needed > PAGE_HEIGHT - MARGIN_BOTTOM:
            self.new_page()

    def write_heading(
        self,
        text: str,
        *,
        fontsize: float = 12.0,
        leading: float = 16.0,
        space_before: float = 18.0,
        space_after: float = 5.0,
        min_following: float = 36.0,
    ) -> None:
        wrapped = _wrap_line(_safe_text(text), HEBO, fontsize, CONTENT_WIDTH)
        block_h = len(wrapped) * leading + space_after + min_following
        if self.page is None:
            self.new_page()
        elif self.y + block_h > PAGE_HEIGHT - MARGIN_BOTTOM:
            self.new_page()
        elif self.y > MARGIN_TOP:
            self.y += space_before

        assert self.page is not None
        for line in wrapped:
            self.page.insert_text(
                (MARGIN_X, self.y + fontsize),
                line,
                fontname="hebo",
                fontsize=fontsize,
                color=(0.1, 0.1, 0.12),
            )
            self.y += leading
        self.y += space_after

    def write_paragraphs(
        self,
        text: str,
        *,
        fontsize: float = 10.0,
        leading: float = 14.0,
        para_gap: float = 6.0,
        x_offset: float = 0.0,
    ) -> None:
        paragraphs = _safe_text(text).split("\n")
        max_w = CONTENT_WIDTH - x_offset
        for idx, para in enumerate(paragraphs):
            stripped = para.strip()
            if not stripped:
                self.y += para_gap
                continue
            wrapped = _wrap_line(stripped, HELV, fontsize, max_w)
            for line in wrapped:
                self.ensure_space(leading)
                assert self.page is not None
                self.page.insert_text(
                    (MARGIN_X + x_offset, self.y + fontsize),
                    line,
                    fontname="helv",
                    fontsize=fontsize,
                    color=(0.18, 0.18, 0.2),
                )
                self.y += leading
            if idx < len(paragraphs) - 1:
                self.y += 1.5

    def write_bullet(
        self,
        text: str,
        *,
        fontsize: float = 10.0,
        leading: float = 14.0,
        space_after: float = 6.0,
    ) -> None:
        safe = _safe_text(text)
        bullet_prefix = "• "
        wrapped = _wrap_line(f"{bullet_prefix}{safe}", HELV, fontsize, CONTENT_WIDTH)
        # Keep short bullets together on one page so continuation lines do not split awkwardly.
        self.ensure_space(len(wrapped) * leading)
        assert self.page is not None
        for line in wrapped:
            self.ensure_space(leading)
            self.page.insert_text(
                (MARGIN_X, self.y + fontsize),
                line,
                fontname="helv",
                fontsize=fontsize,
                color=(0.18, 0.18, 0.2),
            )
            self.y += leading
        self.y += space_after

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(path), deflate=True)
        self.doc.close()


def _write_dated_pdf(path: Path, entries: list[tuple[str, str]], *, space_before: float = 16.0) -> None:
    writer = _PdfFlowWriter()
    for header, body in entries:
        writer.write_heading(header, fontsize=11.5, leading=15.0, space_before=space_before, space_after=4.0, min_following=44.0)
        writer.write_paragraphs(body, fontsize=10.0, leading=14.0, para_gap=5.5)
    writer.save(path)


def _write_books_pdf(path: Path, sections: list[tuple[str, list[str]]]) -> None:
    writer = _PdfFlowWriter()
    for title, quotes in sections:
        # Keep title >= 1.5pt larger and bold so pd-ingest classifies it cleanly as a book title.
        writer.write_heading(title, fontsize=13.0, leading=17.0, space_before=24.0, space_after=8.0, min_following=54.0)
        for quote in quotes:
            writer.write_bullet(quote, fontsize=10.0, leading=14.0, space_after=5.0)
    writer.save(path)


def _slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")


def _write_reflections_pdfs(reflections_dir: Path, essays: list[tuple[str, list[str]]], *, split: bool) -> list[Path]:
    if split:
        paths: list[Path] = []
        for idx, (title, paragraphs) in enumerate(essays, start=1):
            path = reflections_dir / f"{idx:02d}_{_slugify(title)}.pdf"
            writer = _PdfFlowWriter()
            writer.write_heading(title, fontsize=14.0, leading=18.0, space_before=0.0, space_after=10.0, min_following=48.0)
            writer.write_paragraphs("\n\n".join(paragraphs), fontsize=10.5, leading=15.0, para_gap=8.0)
            writer.save(path)
            paths.append(path)
        return paths

    path = reflections_dir / "reflections_undated.pdf"
    writer = _PdfFlowWriter()
    for title, paragraphs in essays:
        writer.write_heading(title, fontsize=13.5, leading=17.5, space_before=24.0, space_after=8.0, min_following=56.0)
        writer.write_paragraphs("\n\n".join(paragraphs), fontsize=10.2, leading=14.5, para_gap=7.0)
    writer.save(path)
    return [path]


def _verify_pdf_words(path: Path) -> tuple[int, int, str]:
    with pymupdf.open(path) as doc:
        text = "\n".join(page.get_text("text") for page in doc)
        pages = len(doc)
    words = len(re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", text))
    return pages, words, text


def _count_entry_hits(entries: list[tuple[str, str]], pattern: str) -> int:
    rx = re.compile(pattern, re.IGNORECASE)
    return sum(1 for _, body in entries if rx.search(body))


def generate_all(output_dir: Path, *, split_reflections: bool = False) -> None:
    journals_2025 = ENTRIES_2025_H1 + ENTRIES_2025_H2
    journals_2026 = ENTRIES_2026_H1 + ENTRIES_2026_H2
    all_journals = journals_2025 + journals_2026

    p_j25 = output_dir / "journals" / "journals_2025.pdf"
    p_j26 = output_dir / "journals" / "journals_2026.pdf"
    p_th = output_dir / "therapy" / "therapy_notes.pdf"
    p_bk = output_dir / "books" / "book_highlights.pdf"

    _write_dated_pdf(p_j25, journals_2025, space_before=15.0)
    _write_dated_pdf(p_j26, journals_2026, space_before=15.0)
    _write_dated_pdf(p_th, THERAPY_ENTRIES, space_before=20.0)
    _write_books_pdf(p_bk, BOOK_SECTIONS)
    ref_paths = _write_reflections_pdfs(output_dir / "reflections", REFLECTIONS, split=split_reflections)

    print("=== Generated Demo PDFs Verification ===")
    total_words = 0
    for label, path, logical_count in [
        ("journals_2025", p_j25, len(journals_2025)),
        ("journals_2026", p_j26, len(journals_2026)),
        ("therapy_notes", p_th, len(THERAPY_ENTRIES)),
        ("book_highlights", p_bk, len(BOOK_SECTIONS)),
    ]:
        pages, words, _ = _verify_pdf_words(path)
        total_words += words
        print(f"  {label:18s}: pages={pages:2d}, entries={logical_count:3d}, words={words:6d} -> {path}")

    ref_pages = 0
    ref_words = 0
    for rp in ref_paths:
        pages, words, _ = _verify_pdf_words(rp)
        ref_pages += pages
        ref_words += words
    total_words += ref_words
    print(
        f"  {'reflections':18s}: files={len(ref_paths):2d}, pages={ref_pages:2d}, "
        f"essays={len(REFLECTIONS):2d}, words={ref_words:6d}"
    )

    total_quotes = sum(len(qs) for _, qs in BOOK_SECTIONS)
    total_entries = len(all_journals) + len(THERAPY_ENTRIES) + len(BOOK_SECTIONS) + len(REFLECTIONS)
    print(f"\nTotal logical entries: {total_entries} (book quotes: {total_quotes}) | Total PDF words: {total_words}")

    print("\n=== Seeded Keyword Coverage (Journal Entries, n=300) ===")
    for label, pat in [
        ("Mexico", r"\bmexico\b"),
        ("Marcus", r"\bmarcus\b(?!\s+aurelius)"),
        ("Devon", r"\bdevon\b"),
        ("Priya", r"\bpriya\b"),
        ("Toby", r"\btoby\b"),
        ("slow down / after this sprint", r"slow down|after this sprint"),
    ]:
        print(f"  {label:30s}: {_count_entry_hits(all_journals, pat):3d} journal entries")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Maya Chen synthetic demo archive PDFs.")
    parser.add_argument("--output-dir", type=Path, default=Path("demo_data/raw"))
    parser.add_argument(
        "--split-reflections",
        action="store_true",
        help="Emit 16 separate reflection PDFs instead of one combined reflections_undated.pdf.",
    )
    args = parser.parse_args(argv)
    generate_all(args.output_dir, split_reflections=args.split_reflections)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
