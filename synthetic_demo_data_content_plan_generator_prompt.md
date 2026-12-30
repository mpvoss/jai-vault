# JAI Vault — Synthetic Demo Data Content Plan

**Purpose:** Generate a cohesive, believable **2-year personal archive (2025–2026)** for a fictional persona so you can run the full `personal-digest` pipeline (`pd-ingest` → `pd-preprocess` → `pd-embed` → `pd-profile`) in a cloned directory and capture realistic, privacy-safe screenshots of **Home**, **Feed**, **Archive**, **Insights**, and **Ask**.

---

## 1. Volume Target (Light, Fast, Visually Rich)

| Source Folder | Output File(s) | Entry Count | Approx. Words | Why This Amount Works |
| :--- | :--- | :--- | :--- | :--- |
| `raw/journals/` | `journals_2025.pdf`, `journals_2026.pdf` | **300** (150/yr) | ~45,000 | Populates the GitHub heatmap (~3 days/week), streaks, valence/energy trends, and `On This Day` matches. |
| `raw/therapy/` | `therapy_notes.pdf` | **24** (1/mo) | ~9,000 | Gives rich `Cross-Source Deltas`, analytical shielding patterns, and thoughtful Q&A highlights. |
| `raw/books/` | `book_highlights.pdf` | **20** (~40–60 quotes) | ~4,500 | Powers `book_idea` filter pills, aspirational vs. lived gaps, and cross-source pairing. |
| `raw/reflections/` | `reflections_undated.pdf` | **16** (undated) | ~3,500 | Gives clean timeless essays for **Home** carousels and tests undated entry handling. |
| **Total** | **5 PDFs** | **360 entries** | **~62,000 words** | Runs `pd-preprocess` + `pd-embed` + `pd-profile` in minutes while looking completely full in the UI. |

---

## 2. Fictional Persona: **Maya Chen** (2025–2026)

- **Age / Role:** 31-year-old senior product designer in Portland, OR. Transitioning from solo IC work to mentoring a small design-systems team.
- **Core Tension (for `core_spectrums` & `Mirrors`):**
  - High craft, high empathy, high openness (`O ~84`, `C ~72`, `E ~38`, `A ~70`, `N ~58`).
  - **Hard Truth #1 (`say_do_gap`):** Repeatedly promises to *"slow down after this sprint / launch"* and immediately takes on the next stretch project.
  - **Hard Truth #2 (`avoided_conclusion`):** Uses dry sarcasm and over-researching as a shield when interpersonal conversations feel ambiguous.
  - **Unnoticed Strength #1 (`recovery_latency`):** Rebounds from rough weeks in ~48 hours via trail running, simple routines, and honest check-ins.
  - **Unnoticed Strength #2 (`integrity`):** Holds clean, calm boundaries with stakeholders without escalating into defensiveness.
- **Recurring Characters (for `entity_valence` & Archive search):**
  - **Devon** *(partner, warm/stable, high valence ~0.75)* — supportive, weekend hikes, cooking together, occasional tension over travel/work hours.
  - **Priya** *(design mentor / peer, high valence ~0.70)* — sounding board for career transitions.
  - **Marcus** *(cross-functional PM, low valence ~-0.35)* — scope creep, last-minute launch shifts, recurring boundary practice.
  - **Toby** *(rescued terrier, high valence ~0.85)* — comic relief and daily walk anchor.

---

## 3. Narrative Arc (4 Eras Over 24 Months)

| Era | Period | Mood / Valence | Key Themes & Events |
| :--- | :--- | :--- | :--- |
| **1. Burnout & Over-Commitment** | Jan – Jun 2025 | Low–Mixed (`-0.2` to `0.3`) | Shipping a messy v2 redesign, saying yes to Marcus's urgent asks, skipped rest weeks, dry sarcastic coping jokes. |
| **2. The Reset & Boundaries** | Jul – Dec 2025 | Rising (`0.2` to `0.6`) | Starting monthly therapy, training for a half marathon (Seattle trip in Oct), reading *Four Thousand Weeks*, naming the "after this sprint" loop. |
| **3. Leadership Friction** | Jan – Jun 2026 | Mixed (`0.0` to `0.5`) | Promoted to Lead Designer; learning to delegate instead of fixing every edge case personally; **Mexico trip** in April with Devon (`55`-ish search hits? No, ~12–18 targeted hits for crisp heatmap demos!). |
| **4. Quiet Alignment** | Jul – Dec 2026 | Steady High (`0.4` to `0.8`) | Calmer cadence, holding clean boundaries with Marcus, shorter emotional rebound times, writing clearer undated reflections on craft and dignity. |

---

## 4. Seeded Features to Make Every Screen Pop

Make sure the generated entries deliberately include:
1. **Sarcasm & Dry Humor (~10–12% of journal entries):** e.g., *"Promised I wouldn't check Slack after 7pm. Checked at 7:04. Growth."* — makes the `Discount sarcasm` toggle and `Funny` Feed pill visibly work.
2. **Searchable Demo Keywords:**
   - `"Mexico"` (~12 entries across planning, April 2026 trip, and post-trip reflection) → showcases the search-aware Archive heatmap.
   - `"Marcus"` (~15 entries) → showcases clickable entity pills + negative-leaning entity valence.
   - `"Devon"` (~25 entries) → showcases positive-leaning entity valence.
   - `"slow down"` / `"after this sprint"` (~10 entries) → fuels **Hard Truths** receipts and **Recurring Loops**.
3. **Category Diversity:** Mix practical insights, recurring behavioral patterns, concrete goals, genuinely funny one-liners, and book ideas so every Feed filter pill (`Insight`, `Pattern`, `Goal`, `Funny`, `Book idea`) has rich cards.
4. **Messy Realistic Formatting:** Vary header styles slightly (`2025-03-14`, `March 18, 2025`, `14 Apr 2025`), include a few short 40-word logs alongside deeper 250-word entries, and add occasional recurring template lines (like `Energy: 6/10` or `Morning note:`) so `strip_template_prefixes()` gets exercised too.

---

## 5. Copy-Paste Prompt for Your Coding Agent

Hand this prompt to your coding agent in a **cloned demo directory** (never touching your real `data/vault.db`):

```markdown
Please write a Python script `scripts/generate_demo_pdfs.py` (using `fpdf2` or `reportlab`) that generates a realistic, cohesive 2-year synthetic personal archive for the fictional persona **Maya Chen (2025–2026)** and outputs PDFs directly into `demo_data/raw/`:

1. **Output files & target counts:**
   - `demo_data/raw/journals/journals_2025.pdf` — **150 entries** across 2025
   - `demo_data/raw/journals/journals_2026.pdf` — **150 entries** across 2026
   - `demo_data/raw/therapy/therapy_notes.pdf` — **24 entries** (1/month across 2025–2026)
   - `demo_data/raw/books/book_highlights.pdf` — **20 book sections** (40–60 total highlighted quotes with book titles & authors, e.g., *Four Thousand Weeks*, *The Courage to Be Disliked*, *Atomic Habits*, *Deep Work*, *Meditations*)
   - `demo_data/raw/reflections/reflections_undated.pdf` — **16 undated short essays** (2–4 paragraphs each)

2. **Persona & narrative arc (follow `docs/SYNTHETIC_DEMO_CONTENT_PLAN.md`):**
   - **Maya Chen**, 31, product designer in Portland, OR moving from IC to Lead Designer.
   - **Era 1 (Jan–Jun 2025):** Burnout, over-commitment, saying yes to scope creep.
   - **Era 2 (Jul–Dec 2025):** Starting therapy, half-marathon training, learning boundaries.
   - **Era 3 (Jan–Jun 2026):** Lead Designer transition, delegating, **Mexico trip** in April 2026.
   - **Era 4 (Jul–Dec 2026):** Calmer cadence, faster recovery from bad days, values-first alignment.

3. **Seeded signals for JAI Vault UI demos:**
   - Recurring entities: `Devon` (partner, warm/positive), `Priya` (mentor, positive), `Toby` (dog, positive/funny), `Marcus` (PM, recurring scope-creep friction).
   - Include `"Mexico"` in ~12 entries (planning in Feb–Mar 2026, trip in Apr 2026, reflections in May–Jun 2026) so Archive search + heatmap highlighting looks sharp.
   - Include ~10–12% dry humor / sarcasm entries (tagged naturally by tone, no literal `[SARCASM]` labels).
   - Include recurring `"after this sprint"` / `"slow down"` promises across 2025–2026 to trigger recurring loops and Hard Truths.
   - Vary journal date header formats slightly (`YYYY-MM-DD`, `Month D, YYYY`, `D Mon YYYY`) and keep total length reasonable (~100–250 words per entry, with some short 40–60 word days).

4. **Make it rich, non-repetitive, and believable:**
   - Avoid mad-libs template repetition—generate varied, natural prose with specific concrete details (trail runs, design critiques, coffee shops, recipes, book notes, therapy questions).
   - Verify all 5 PDFs parse cleanly with `pymupdf` (`fitz`) and report entry/word counts.
```