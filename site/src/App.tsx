import { useEffect, useState } from "react";
import {
  Shield,
  Lock,
  Terminal,
  Copy,
  Check,
  Sun,
  Moon,
  ArrowRight,
  Bell,
  FileText,
  Database,
  Cpu,
  Sparkles,
  RotateCcw,
  Github,
  Layers,
  Maximize2,
  X,
} from "lucide-react";

type TourShot = {
  label: string;
  src: string;
  caption: string;
};

type TourView = {
  id: string;
  label: string;
  title: string;
  caption: string;
  shots: TourShot[];
};

const TOUR_VIEWS: TourView[] = [
  {
    id: "dossier",
    label: "Dossier",
    title: "Longitudinal Dossier & OCEAN Radar",
    caption: "360 entries synthesized into Big Five scores, facet bars, and expandable spectrums.",
    shots: [
      {
        label: "OCEAN Radar",
        src: "media/10_insights_ocean_radar.png",
        caption: "Custom SVG Big Five radar with facet bars and confidence indicators",
      },
      {
        label: "Dossier Header",
        src: "media/09_insights_hero_header.png",
        caption: "Archetype synthesis & 4-modality coverage header",
      },
      {
        label: "Core Spectrums",
        src: "media/09b_insights_core_spectrums.png",
        caption: "Expandable spectrums with dated supporting & counter-evidence quotes",
      },
    ],
  },
  {
    id: "home",
    label: "Home",
    title: "Daily Digest & 2-Year Arc",
    caption: "On This Day highlights, full-archive valence & energy curve, and active open loops.",
    shots: [
      {
        label: "Home Overview",
        src: "media/01_home_overview.png",
        caption: "On This Day digest, 2-year Valence & Energy curve, and Active Open Loops",
      },
    ],
  },
  {
    id: "mirrors",
    label: "Mirrors",
    title: "The Mirrors & Cross-Source Delta",
    caption: "Hard truths and unnoticed strengths backed by ≥3 dated receipts alongside lived vs. aspirational gaps.",
    shots: [
      {
        label: "The Mirrors",
        src: "media/14_insights_mirrors.png",
        caption: "Hard Truths (revealed) side-by-side with Unnoticed Strengths — ≥3 dated receipts each",
      },
      {
        label: "Cross-Source Delta",
        src: "media/11_insights_cross_source_delta.png",
        caption: "Lived journals & therapy notes compared against books & reflections",
      },
    ],
  },
  {
    id: "people",
    label: "People",
    title: "Relational & Entity Valence",
    caption: "Recurring people and places ranked by surrounding sentiment, I-ratio, and 48h shift.",
    shots: [
      {
        label: "Entity Valence",
        src: "media/13_insights_entity_valence.png",
        caption: "People & places ranked by surrounding sentiment, I-ratio, and 48h trailing shift",
      },
    ],
  },
  {
    id: "archive",
    label: "Archive",
    title: "Search-Aware Heatmap & Reader",
    caption: "Search \"Mexico\" to light up matching dates across the heatmap, factor bars, and reader drawer.",
    shots: [
      {
        label: "Mexico Heatmap",
        src: "media/06_archive_search_mexico.png",
        caption: "Search 'Mexico' illuminates Feb–Jun 2026 across the calendar heatmap & highlights",
      },
      {
        label: "Reader Drawer",
        src: "media/07_archive_entry_drawer.png",
        caption: "Full original entry slides open with extracted highlights & Keep / Mute actions",
      },
    ],
  },
  {
    id: "feed",
    label: "Feed",
    title: "Editorial Triage Feed",
    caption: "Filter insights, patterns, goals, funny moments, and book ideas with sarcasm flags.",
    shots: [
      {
        label: "Mixed Stream",
        src: "media/03_feed_mixed.png",
        caption: "All 5 categories with inline dry-humor / sarcasm badge and telemetry pills",
      },
      {
        label: "Funny Filter",
        src: "media/04_feed_funny_sarcasm.png",
        caption: "Filtered to Funny — 70 dry-humor & self-aware moments resurfaced",
      },
    ],
  },
  {
    id: "ask",
    label: "Ask",
    title: "Cited RAG Chat",
    caption: "Switch between local Ollama and AWS Bedrock; every answer links to clickable source entries.",
    shots: [
      {
        label: "Bedrock Hybrid RAG",
        src: "media/17_ask_rag_chat.png",
        caption: "Live Hybrid RAG synthesis with clickable #entry_id citations and Sources (8)",
      },
    ],
  },
  {
    id: "telemetry",
    label: "Telemetry",
    title: "Behavioral Telemetry & Playbook",
    caption: "Zero-LLM linguistic sparklines, life eras, 14-day experiments, and per-person scatter charts.",
    shots: [
      {
        label: "Telemetry & Eras",
        src: "media/12_insights_telemetry_life_eras.png",
        caption: "Zero-LLM linguistic baselines and frequency-normalized era shifts",
      },
      {
        label: "Actionable Playbook",
        src: "media/15_insights_playbook.png",
        caption: "Operating manual, 14-day experiments & blind-spot prompts",
      },
      {
        label: "Archive Charts",
        src: "media/08_archive_charts_deep_dive.png",
        caption: "Per-person scatter charts & linguistic telemetry inside Archive",
      },
    ],
  },
  {
    id: "setup",
    label: "Setup",
    title: "Guided Web Setup Wizard & Obsidian Routing",
    caption: "Auto-discovers PDF, DOCX, and Obsidian vaults with a $0 dry-run estimate and live pipeline telemetry.",
    shots: [
      {
        label: "Folder & Obsidian Routing",
        src: "media/18_setup_wizard_folders.png",
        caption: "Zero-LLM directory discovery maps standard folders and Obsidian subtopic trees cleanly",
      },
      {
        label: "Provider Check & Live Run",
        src: "media/19_setup_wizard_pipeline.png",
        caption: "Verify Ollama/Bedrock/OpenAI-compat connectivity, preview chunk counts, and unlock tabs mid-run",
      },
    ],
  },
];

const PIPELINE_STAGES = [
  {
    num: "01",
    label: "Multi-Format Ingest",
    cost: "$0 · Local CPU",
    icon: FileText,
    desc: "Parses PDFs, DOCX files, and entire Obsidian Markdown vaults—extracting frontmatter, #tags, [[Wikilinks]], and folder context deterministically with live-edit upsert.",
    cmd: "uv run pd-ingest --dry-run && uv run pd-ingest",
    privacy: "100% offline. Mounted raw/ folders are read-only and never modified.",
  },
  {
    num: "02",
    label: "SQLite Vault",
    cost: "0600 · Local Disk",
    icon: Database,
    desc: "Stores entries, chunk checkpoints, 0-to-N highlights, delivery logs, feedback, and embeddings inside a single portable SQLite WAL database with FTS5 triggers.",
    cmd: "ls -la data/vault.db  # -rw------- 1 user user",
    privacy: "Analytics and chat endpoints strictly open SQLite with ?mode=ro.",
  },
  {
    num: "03",
    label: "Batch Curate",
    cost: "$0 Ollama / Bedrock",
    icon: Cpu,
    desc: "Idempotent chunk extraction via local Ollama, AWS Bedrock (ZDR), or OpenAI-compatible endpoints. Enriches prompts with folder/tag/wikilink context at zero extra LLM calls.",
    cmd: "uv run pd-preprocess --provider ollama --max-workers 4",
    privacy: "No prompt logging, no model training, resumable chunk checkpoints.",
  },
  {
    num: "04",
    label: "Embed & Profile",
    cost: "8 Lenses",
    icon: Sparkles,
    desc: "Generates dense vectors (nomic-embed-text or Titan v2) for recurring loop detection and runs 8 analytical lenses—including Hard Truths and Unnoticed Strengths.",
    cmd: "uv run pd-embed --provider ollama && uv run pd-profile",
    privacy: "Generates static dossier.json + dossier.html locally in data/profile/.",
  },
  {
    num: "05",
    label: "Docker & Wizard",
    cost: "1 Container",
    icon: Bell,
    desc: "Single-container Docker image serves the 5-tab JAI Vault app + Web Setup Wizard on :8000, with optional local Ollama and Tailscale ntfy profiles.",
    cmd: "docker compose up -d --build  # open http://127.0.0.1:8000",
    privacy: "Binds strictly to 127.0.0.1 or your Tailscale IP. Zero public ports.",
  },
];

const CLI_STEPS = [
  {
    label: "1. Docker Boot",
    code: `git clone https://github.com/yourname/jai-vault.git\ncd jai-vault && cp .env.example .env\nmkdir -p data/raw data/vault\ndocker compose up -d --build`,
  },
  {
    label: "2. Drop & Route",
    code: `# Drop .pdf, .docx, or an Obsidian vault into data/raw/\n# Then open http://127.0.0.1:8000 to map folders & run $0 dry-run estimate\n# Or run via CLI:\ndocker compose exec jai-vault uv run pd-ingest --dry-run`,
  },
  {
    label: "3. Curate & Profile",
    code: `# Run via Web Setup Wizard UI or CLI (Ollama, Bedrock ZDR, or OpenAI-compat)\nuv run pd-preprocess --provider ollama --max-workers 4\nuv run pd-embed --provider ollama\nuv run pd-profile`,
  },
  {
    label: "4. Explore & Notify",
    code: `# Optional containerized Ollama & Tailscale ntfy profiles:\ndocker compose --profile local-llm --profile notifications up -d\nuv run pd-digest --dry-run`,
  },
];

export default function App() {
  const [dark, setDark] = useState(false);
  const [activeTour, setActiveTour] = useState(0);
  const [activeShot, setActiveShot] = useState(0);
  const [lightboxShot, setLightboxShot] = useState<TourShot | null>(null);
  const [activeStage, setActiveStage] = useState(3);
  const [activeCli, setActiveCli] = useState(0);
  const [copied, setCopied] = useState(false);

  // Interactive ntfy demo state
  const [boost, setBoost] = useState(2);
  const [ntfyState, setNtfyState] = useState<"default" | "kept" | "muted">("default");
  const [showContext, setShowContext] = useState(false);

  const curTour = TOUR_VIEWS[activeTour];
  const curShot = curTour.shots[activeShot] ?? curTour.shots[0];
  const curStage = PIPELINE_STAGES[activeStage];
  const curCli = CLI_STEPS[activeCli];

  useEffect(() => {
    setActiveShot(0);
  }, [activeTour]);

  useEffect(() => {
    if (!lightboxShot) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxShot(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lightboxShot]);

  const handleCopy = () => {
    if (navigator.clipboard) {
      navigator.clipboard.writeText(curCli.code).catch(() => {});
    } else {
      const el = document.createElement("textarea");
      el.value = curCli.code;
      document.body.appendChild(el);
      el.select();
      document.execCommand("copy");
      document.body.removeChild(el);
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };

  return (
    <div className={dark ? "dark" : ""}>
      <div className="min-h-screen bg-[#FAFAF9] text-stone-900 dark:bg-[#0B1117] dark:text-slate-100 antialiased transition-colors duration-200">
        {/* Sticky Navigation (Flash → Values → How-To) */}
        <header className="sticky top-0 z-50 border-b border-stone-200/80 dark:border-slate-800/80 bg-[#FAFAF9]/90 dark:bg-[#0B1117]/90 backdrop-blur-md">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
            <a href="#top" className="flex items-center gap-2.5 shrink-0">
              <div
                className="w-8 h-8 rounded-lg flex items-center justify-center text-white shadow-sm"
                style={{ background: "linear-gradient(135deg, #0B2545 0%, #0B4A77 100%)" }}
              >
                <Layers className="w-4 h-4" />
              </div>
              <span className="font-bold tracking-tight text-base">
                Vault<span className="text-[#0B4A77] dark:text-sky-400">Pulse</span>
              </span>
              <span className="hidden sm:inline-flex items-center text-[10px] font-mono uppercase tracking-wider px-2 py-0.5 rounded-full border border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-400">
                MIT · Open Source
              </span>
            </a>

            <nav className="hidden md:flex items-center gap-6 text-sm font-medium text-stone-600 dark:text-slate-300">
              <a href="#tour" className="hover:text-[#0B4A77] dark:hover:text-white transition-colors">
                Tour
              </a>
              <a href="#use-cases" className="hover:text-[#0B4A77] dark:hover:text-white transition-colors">
                Use Cases
              </a>
              <a href="#values" className="hover:text-[#0B4A77] dark:hover:text-white transition-colors">
                Values
              </a>
              <a href="#pipeline" className="hover:text-[#0B4A77] dark:hover:text-white transition-colors">
                Pipeline
              </a>
              <a href="#howto" className="hover:text-[#0B4A77] dark:hover:text-white transition-colors">
                How-To
              </a>
            </nav>

            <div className="flex items-center gap-2">
              <button
                onClick={() => setDark((d) => !d)}
                aria-label="Toggle theme"
                className="p-2 rounded-lg border border-stone-200 dark:border-slate-700 text-stone-600 dark:text-slate-300 hover:bg-stone-100 dark:hover:bg-slate-800 transition-colors"
              >
                {dark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
              </button>
              <a
                href="#howto"
                className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium border border-stone-300 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-stone-50 dark:hover:bg-slate-800 transition-colors"
              >
                <Github className="w-4 h-4" />
                GitHub
              </a>
              <a
                href="#howto"
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-sm font-semibold bg-[#0B4A77] text-white hover:bg-[#093c61] transition-colors shadow-sm"
              >
                Get Started
              </a>
            </div>
          </div>
        </header>

        {/* 1. HERO: Abandoned PDFs → Valuable Insight */}
        <section id="top" className="border-b border-stone-200/70 dark:border-slate-800/70">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 pt-14 pb-16 sm:pt-20 sm:pb-24">
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-12 items-center">
              <div className="lg:col-span-7 space-y-6">
                <div className="inline-flex items-center gap-2 text-xs font-mono px-3 py-1 rounded-full border border-stone-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-emerald-700 dark:text-emerald-400 shadow-sm">
                  <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                  1-Container Docker · PDF, DOCX &amp; Obsidian .md · Ollama or Bedrock ZDR
                </div>

                <h1 className="text-4xl sm:text-5xl font-extrabold tracking-tight leading-[1.08] text-stone-900 dark:text-white">
                  Turn scattered notes &amp; PDFs into
                  <span className="block text-[#0B4A77] dark:text-sky-400 mt-1">
                    a private intelligence archive.
                  </span>
                </h1>

                <p className="text-base sm:text-lg text-stone-600 dark:text-slate-300 leading-relaxed max-w-2xl">
                  VaultPulse transforms years of messy <strong>journals, therapy notes, book highlights, and Obsidian vaults</strong> into a searchable archive with a guided Web Setup Wizard, sarcasm-aware extraction, longitudinal profiling, daily digests, and cited RAG chat.
                </p>

                <div className="flex flex-wrap items-center gap-3 pt-1">
                  <a
                    href="#tour"
                    className="inline-flex items-center gap-2 px-5 py-3 rounded-xl text-sm font-semibold bg-[#0B4A77] text-white hover:bg-[#093c61] transition-all shadow-md"
                  >
                    See What It Does
                    <ArrowRight className="w-4 h-4" />
                  </a>
                  <a
                    href="#howto"
                    className="inline-flex items-center gap-2 px-5 py-3 rounded-xl text-sm font-semibold border border-stone-300 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-stone-50 dark:hover:bg-slate-800 transition-colors"
                  >
                    Run in 4 Commands
                  </a>
                </div>
              </div>

              {/* Interactive Android ntfy Digest Preview */}
              <div className="lg:col-span-5">
                <div className="rounded-2xl border border-stone-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-5 shadow-xl">
                  <div className="flex items-center justify-between mb-3">
                    <span className="text-[11px] font-mono text-stone-500 dark:text-slate-400 flex items-center gap-2">
                      <span className="w-2 h-2 rounded-full bg-emerald-500" />
                      ntfy · 100.x.y.z:8082
                      <span className="px-1.5 py-0.5 rounded-full text-[9px] font-semibold uppercase tracking-wide bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800">
                        Live demo
                      </span>
                    </span>
                    <button
                      onClick={() => {
                        setBoost(2);
                        setNtfyState("default");
                        setShowContext(false);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] font-mono px-2 py-0.5 rounded border border-stone-200 dark:border-slate-700 text-stone-500 hover:text-stone-900 dark:hover:text-white"
                    >
                      <RotateCcw className="w-3 h-3" /> Reset
                    </button>
                  </div>

                  <div
                    className={`rounded-xl border border-stone-200 dark:border-slate-700 bg-[#FAFAF9] dark:bg-slate-950 p-4 transition-opacity ${
                      ntfyState === "muted" ? "opacity-60" : ""
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2 mb-2.5">
                      <div className="flex items-center gap-2">
                        <div className="w-7 h-7 rounded-lg bg-[#0B4A77] text-white flex items-center justify-center shrink-0">
                          <Bell className="w-3.5 h-3.5" />
                        </div>
                        <div>
                          <p className="text-xs font-bold">
                            Journal — Dec 30, 2025{" "}
                            <span className="text-[#0B4A77] dark:text-sky-400">(On This Day)</span>
                          </p>
                          <p className="text-[10px] font-mono text-stone-500">
                            vaultpulse · daily digest · 0 tokens
                          </p>
                        </div>
                      </div>
                      <span
                        className={`text-[10px] font-mono px-2 py-0.5 rounded-full font-semibold ${
                          ntfyState === "kept"
                            ? "bg-emerald-500/20 text-emerald-700 dark:text-emerald-300"
                            : ntfyState === "muted"
                            ? "bg-rose-500/20 text-rose-700 dark:text-rose-300"
                            : "bg-stone-200 dark:bg-slate-800 text-stone-700 dark:text-slate-300"
                        }`}
                      >
                        {ntfyState === "kept"
                          ? `BOOST: ${boost}`
                          : ntfyState === "muted"
                          ? "MUTED"
                          : "SCORE 5/5"}
                      </span>
                    </div>

                    <blockquote
                      className={`text-sm leading-relaxed my-3 pl-3 border-l-2 border-[#0B4A77] text-stone-800 dark:text-slate-200 ${
                        ntfyState === "muted" ? "line-through" : ""
                      }`}
                    >
                      “January 2025 Maya was running on caffeine, dry jokes, and the promise of resting ‘after this sprint.’ December Maya finished a half marathon, held steady boundaries, and took eleven days offline.”
                    </blockquote>

                    {showContext && (
                      <div className="mb-3 p-3 rounded-lg border border-stone-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs leading-relaxed text-stone-600 dark:text-slate-300">
                        <div className="text-[10px] font-mono opacity-75 mb-1">
                          GET /api/entry/150?highlight=218
                        </div>
                        End-of-year reflection at the kitchen table.{" "}
                        <mark className="px-1 rounded bg-amber-200/80 dark:bg-amber-500/30 text-stone-900 dark:text-amber-100">
                          Not everything is solved—I still itch to fix every rough edge myself—but the direction feels unmistakably truer.
                        </mark>
                      </div>
                    )}

                    <div className="grid grid-cols-3 gap-2 pt-2.5 border-t border-dashed border-stone-300 dark:border-slate-700">
                      <button
                        onClick={() => {
                          setBoost((b) => b + 1);
                          setNtfyState("kept");
                        }}
                        className="py-2 rounded-lg text-xs font-semibold border border-stone-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-emerald-50 dark:hover:bg-emerald-950 transition-colors"
                      >
                        Keep
                      </button>
                      <button
                        onClick={() => setNtfyState("muted")}
                        className="py-2 rounded-lg text-xs font-semibold border border-stone-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-rose-50 dark:hover:bg-rose-950 transition-colors"
                      >
                        Mute
                      </button>
                      <button
                        onClick={() => setShowContext((s) => !s)}
                        className="py-2 rounded-lg text-xs font-semibold border border-stone-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-sky-50 dark:hover:bg-sky-950 transition-colors"
                      >
                        Context
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 2. FLASH: Image-First Product Showcase */}
        <section id="tour" className="max-w-6xl mx-auto px-4 sm:px-6 py-20">
          <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 mb-6">
            <div>
              <p className="text-xs font-mono uppercase tracking-widest text-[#0B4A77] dark:text-sky-400 mb-1.5">
                Maya Chen Demo Archive · 2025–2026
              </p>
              <h2 className="text-3xl font-bold tracking-tight">Inside JAI Vault</h2>
            </div>

            <div className="max-w-full overflow-x-auto pb-0.5">
              <div className="inline-flex flex-nowrap gap-1 bg-stone-100 dark:bg-slate-900 p-1 rounded-xl border border-stone-200 dark:border-slate-800 min-w-max">
                {TOUR_VIEWS.map((v, i) => (
                  <button
                    key={v.id}
                    onClick={() => setActiveTour(i)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-semibold whitespace-nowrap transition-all ${
                      i === activeTour
                        ? "bg-[#0B4A77] text-white shadow-sm"
                        : "text-stone-600 dark:text-slate-300 hover:text-stone-900 dark:hover:text-white"
                    }`}
                  >
                    {v.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="rounded-2xl border border-stone-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden shadow-lg">
            {/* Minimal Browser Chrome Header */}
            <div className="bg-stone-100/90 dark:bg-slate-900 px-4 py-2.5 border-b border-stone-200/80 dark:border-slate-800 flex items-center justify-between gap-3">
              <div className="flex items-center gap-1.5 min-w-0">
                <span className="w-2.5 h-2.5 rounded-full bg-rose-400/90 shrink-0" />
                <span className="w-2.5 h-2.5 rounded-full bg-amber-400/90 shrink-0" />
                <span className="w-2.5 h-2.5 rounded-full bg-emerald-400/90 shrink-0" />
                <span className="ml-2.5 text-[11px] font-mono text-stone-500 dark:text-slate-400 truncate">
                  jai-vault.local/{curTour.id}
                </span>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                {curTour.shots.length > 1 && (
                  <div className="hidden sm:inline-flex items-center gap-1">
                    {curTour.shots.map((s, idx) => (
                      <button
                        key={s.src}
                        onClick={() => setActiveShot(idx)}
                        className={`px-2 py-0.5 rounded-md text-[11px] font-medium transition-colors border whitespace-nowrap ${
                          idx === activeShot
                            ? "bg-white dark:bg-slate-800 text-[#0B4A77] dark:text-sky-300 border-[#0B4A77]/30 dark:border-sky-500/40 shadow-sm"
                            : "bg-transparent text-stone-500 dark:text-slate-400 border-transparent hover:bg-white/70 dark:hover:bg-slate-800"
                        }`}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                )}
                <span className="text-[11px] font-mono text-stone-400 dark:text-slate-500 tabular-nums">
                  {activeTour + 1} / {TOUR_VIEWS.length}
                </span>
                <button
                  onClick={() => setLightboxShot(curShot)}
                  aria-label="Expand screenshot"
                  className="inline-flex items-center gap-1 text-[11px] font-mono px-2 py-0.5 rounded-md bg-white/80 dark:bg-slate-800 border border-stone-200 dark:border-slate-700 text-stone-600 dark:text-slate-300 hover:text-[#0B4A77] dark:hover:text-sky-300 transition-colors"
                >
                  <Maximize2 className="w-3 h-3" />
                  <span className="hidden sm:inline">Expand</span>
                </button>
              </div>
            </div>

            {/* Mobile sub-shot switcher */}
            {curTour.shots.length > 1 && (
              <div className="sm:hidden px-3 py-2 bg-stone-50 dark:bg-slate-950 border-b border-stone-200/80 dark:border-slate-800 flex gap-1.5 overflow-x-auto">
                {curTour.shots.map((s, idx) => (
                  <button
                    key={s.src}
                    onClick={() => setActiveShot(idx)}
                    className={`px-2.5 py-1 rounded-md text-[11px] font-medium whitespace-nowrap border ${
                      idx === activeShot
                        ? "bg-white dark:bg-slate-800 text-[#0B4A77] dark:text-sky-300 border-[#0B4A77]/30"
                        : "bg-transparent text-stone-500 border-stone-200/80 dark:border-slate-800"
                    }`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            )}

            {/* Full-Width Screenshot Frame */}
            <button
              type="button"
              onClick={() => setLightboxShot(curShot)}
              className="group block w-full bg-[#FAFAF9] dark:bg-slate-950 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-[#0B4A77]/40"
            >
              <img
                src={curShot.src}
                alt={curShot.caption}
                className="w-full h-auto block transition-transform duration-300 group-hover:scale-[1.005]"
              />
            </button>

            {/* Compact Single-Line Caption Bar */}
            <div className="px-4 sm:px-5 py-3 border-t border-stone-200/80 dark:border-slate-800 bg-white dark:bg-slate-900 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 text-sm">
              <p className="text-stone-600 dark:text-slate-300 leading-snug">
                <strong className="font-semibold text-stone-900 dark:text-white">{curTour.title}</strong>
                <span className="mx-2 text-stone-300 dark:text-slate-600">·</span>
                {curTour.caption}
              </p>
              <button
                type="button"
                onClick={() => setLightboxShot(curShot)}
                className="text-xs font-mono text-[#0B4A77] dark:text-sky-400 hover:underline shrink-0 text-left sm:text-right"
              >
                Full 2× view
              </button>
            </div>
          </div>

          {/* Bento Preview Strip */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 mt-6">
            {[
              { label: "Setup Wizard", src: "media/18_setup_wizard_folders.png", tourIdx: 8, shotIdx: 0 },
              { label: "OCEAN Radar", src: "media/10_insights_ocean_radar.png", tourIdx: 0, shotIdx: 0 },
              { label: "Entity Valence", src: "media/13_insights_entity_valence.png", tourIdx: 3, shotIdx: 0 },
              { label: "Hard Truths & Mirrors", src: "media/14_insights_mirrors.png", tourIdx: 2, shotIdx: 0 },
            ].map((card) => (
              <button
                key={card.label}
                type="button"
                onClick={() => {
                  setActiveTour(card.tourIdx);
                  setActiveShot(card.shotIdx);
                  document.getElementById("tour")?.scrollIntoView({ behavior: "smooth" });
                }}
                className="group rounded-xl border border-stone-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden text-left shadow-sm hover:shadow-md hover:border-[#0B4A77]/40 transition-all"
              >
                <div className="h-36 overflow-hidden bg-stone-50 dark:bg-slate-950 border-b border-stone-200/80 dark:border-slate-800">
                  <img
                    src={card.src}
                    alt={card.label}
                    className="w-full h-full object-cover object-top transition-transform duration-300 group-hover:scale-105"
                  />
                </div>
                <div className="px-3.5 py-2.5 flex items-center justify-between">
                  <span className="text-xs font-semibold">{card.label}</span>
                  <ArrowRight className="w-3.5 h-3.5 text-stone-400 group-hover:text-[#0B4A77] dark:group-hover:text-sky-400 transition-colors" />
                </div>
              </button>
            ))}
          </div>
        </section>

        {/* 3. Use Cases */}
        <section
          id="use-cases"
          className="py-16 bg-stone-100/70 dark:bg-slate-950/70 border-y border-stone-200 dark:border-slate-800"
        >
          <div className="max-w-6xl mx-auto px-4 sm:px-6">
            <h2 className="text-2xl sm:text-3xl font-bold tracking-tight mb-8">
              What you can actually do with it
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
              {[
                {
                  tag: "LONGITUDINAL",
                  title: "Spot Multi-Year Loops",
                  desc: "Surface echoes 6–24 months apart—like recurring burnout cycles or promises to slow down after this sprint.",
                },
                {
                  tag: "THERAPY PREP",
                  title: "Bring Receipts to Sessions",
                  desc: "Filter Archive by a person or emotion across years and see matching dates, valence shifts, and verbatim quotes.",
                },
                {
                  tag: "PRIVATE RAG",
                  title: "Ask Your Archive Anything",
                  desc: "Toggle between Local Only (Tailscale Ollama) and AWS Bedrock. Every claim cites a clickable [#entry_id] badge.",
                },
                {
                  tag: "DAILY NTFY PUSH",
                  title: "Your Past Self Pings You",
                  desc: "Self-hosted ntfy over Tailscale delivers daily reminders, insights, random past advice, and funny moments—with interactive Keep / Mute / Context buttons.",
                },
                {
                  tag: "OBSIDIAN + WIZARD",
                  title: "Zero-Friction Vault Import",
                  desc: "Mount PDFs, DOCX files, or an Obsidian vault (:ro). The Setup Wizard infers folder routing, preserves #tags and [[Wikilinks]], and upserts edits in place.",
                },
                {
                  tag: "KEYBOARD TRIAGE",
                  title: "Mine Forgotten Voice & Ideas",
                  desc: "Blaze through your Endless Feed by insight, funny, or book_idea using j/k/l/s shortcuts to resurface your sharpest lines.",
                },
              ].map((c) => (
                <div
                  key={c.title}
                  className="rounded-2xl border border-stone-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-6"
                >
                  <span className="inline-block text-[10px] font-mono px-2 py-0.5 rounded bg-sky-50 text-[#0B4A77] dark:bg-sky-950 dark:text-sky-300 mb-3">
                    {c.tag}
                  </span>
                  <h3 className="font-bold text-base mb-2">{c.title}</h3>
                  <p className="text-sm text-stone-600 dark:text-slate-400 leading-relaxed">
                    {c.desc}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 4. VALUES: Your Data, Your Machine, Your API Key, Your Insights */}
        <section id="values" className="max-w-6xl mx-auto px-4 sm:px-6 py-20 space-y-10">
          <div className="max-w-2xl">
            <p className="text-xs font-mono uppercase tracking-widest text-emerald-700 dark:text-emerald-400 mb-2">
              Principles & Privacy
            </p>
            <h2 className="text-3xl font-bold tracking-tight mb-3">
              Your data. Your machine. Your API key. Your insights.
            </h2>
            <p className="text-stone-600 dark:text-slate-400">
              Enforced in code—not just promised in a README.
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {[
              { title: "Your Data", body: "One portable SQLite WAL file (chmod 0600). No cloud sync, no vendor lock-in." },
              { title: "Your Machine", body: "Binds strictly to localhost or your Tailscale IP. Zero public ports." },
              { title: "Your API Key", body: "Run 100% local Ollama, or opt into AWS Bedrock under zero-data-retention IAM." },
              { title: "Your Insights", body: "0-to-N verbatim extraction with ≥3 dated receipts and steelman counters." },
            ].map((item) => (
              <div
                key={item.title}
                className="rounded-xl border border-stone-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-2"
              >
                <div className="flex items-center gap-2 font-bold text-sm text-[#0B4A77] dark:text-sky-400">
                  <Lock className="w-4 h-4" />
                  {item.title}
                </div>
                <p className="text-xs text-stone-600 dark:text-slate-400 leading-relaxed">
                  {item.body}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* 5. Pipeline */}
        <section
          id="pipeline"
          className="py-16 bg-stone-100/70 dark:bg-slate-950/70 border-y border-stone-200 dark:border-slate-800"
        >
          <div className="max-w-6xl mx-auto px-4 sm:px-6 space-y-6">
            <h2 className="text-2xl sm:text-3xl font-bold tracking-tight">
              Five-stage local-first pipeline
            </h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
              {PIPELINE_STAGES.map((s, i) => {
                const Icon = s.icon;
                const selected = i === activeStage;
                return (
                  <button
                    key={s.num}
                    onClick={() => setActiveStage(i)}
                    className={`text-left p-4 rounded-xl border transition-all ${
                      selected
                        ? "bg-white dark:bg-slate-900 border-[#0B4A77] dark:border-sky-500 ring-2 ring-[#0B4A77]/15"
                        : "bg-white/70 dark:bg-slate-900/60 border-stone-200 dark:border-slate-800"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-2">
                      <span className="text-[10px] font-mono font-bold px-1.5 py-0.5 rounded bg-[#0B4A77] text-white">
                        {s.num}
                      </span>
                      <Icon className="w-4 h-4 text-[#0B4A77] dark:text-sky-400" />
                    </div>
                    <div className="font-bold text-sm">{s.label}</div>
                    <div className="text-[10px] font-mono text-emerald-700 dark:text-emerald-400 mt-1">
                      {s.cost}
                    </div>
                  </button>
                );
              })}
            </div>

            <div className="rounded-2xl border border-stone-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-6 grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
              <div className="lg:col-span-7 space-y-2">
                <h3 className="text-lg font-bold">
                  Stage {curStage.num}: {curStage.label}
                </h3>
                <p className="text-sm text-stone-600 dark:text-slate-300 leading-relaxed">
                  {curStage.desc}
                </p>
              </div>
              <div className="lg:col-span-5 space-y-3">
                <div className="rounded-xl bg-stone-900 dark:bg-[#0B1117] p-3.5 font-mono text-xs text-emerald-300 overflow-x-auto">
                  $ {curStage.cmd}
                </div>
                <div className="p-3 rounded-xl border border-emerald-200 dark:border-emerald-900 bg-emerald-50 dark:bg-emerald-950/30 text-xs text-emerald-800 dark:text-emerald-300 flex items-start gap-2">
                  <Shield className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>{curStage.privacy}</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 6. HOW-TO: 4 Commands */}
        <section id="howto" className="py-20 bg-[#0B1117] text-slate-100">
          <div className="max-w-4xl mx-auto px-4 sm:px-6">
            <div className="text-center mb-10">
              <p className="text-xs font-mono uppercase tracking-widest text-sky-400 mb-2">
                How-To Quick Start
              </p>
              <h2 className="text-3xl font-bold tracking-tight mb-2">
                Running locally in four commands
              </h2>
            </div>

            <div className="rounded-2xl border border-slate-800 bg-slate-950 overflow-hidden shadow-2xl">
              <div className="flex items-center justify-between px-4 py-2.5 border-b border-slate-800 bg-slate-900/90 overflow-x-auto gap-4">
                <div className="flex items-center gap-1.5">
                  <Terminal className="w-3.5 h-3.5 text-slate-400 mr-1" />
                  {CLI_STEPS.map((c, i) => (
                    <button
                      key={c.label}
                      onClick={() => setActiveCli(i)}
                      className={`px-2.5 py-1 rounded-md text-xs font-mono whitespace-nowrap transition-colors ${
                        i === activeCli
                          ? "bg-[#0B4A77] text-white"
                          : "text-slate-400 hover:text-white hover:bg-slate-800"
                      }`}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
                <button
                  onClick={handleCopy}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-mono border border-slate-700 text-slate-300 hover:bg-slate-800 shrink-0"
                >
                  {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                  {copied ? "Copied!" : "Copy"}
                </button>
              </div>
              <pre className="p-6 text-xs sm:text-sm font-mono overflow-x-auto leading-relaxed text-emerald-300">
                <code>{curCli.code}</code>
              </pre>
            </div>
          </div>
        </section>

        {/* Minimal Footer */}
        <footer className="bg-[#0B1117] border-t border-slate-800/80 text-slate-400">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 py-6 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs font-mono">
            <span>VaultPulse · MIT License</span>
            <span>Local-first · Tailscale-only · Zero telemetry</span>
          </div>
        </footer>

        {/* Full-resolution screenshot lightbox */}
        {lightboxShot && (
          <div
            className="fixed inset-0 z-[100] bg-black/80 backdrop-blur-sm p-4 sm:p-8 flex items-center justify-center"
            onClick={() => setLightboxShot(null)}
          >
            <div
              className="relative max-w-6xl w-full max-h-[92vh] bg-white dark:bg-slate-900 rounded-2xl overflow-hidden shadow-2xl border border-stone-200 dark:border-slate-700 flex flex-col"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="px-4 py-3 border-b border-stone-200 dark:border-slate-800 flex items-center justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold">{lightboxShot.label}</div>
                  <div className="text-xs text-stone-500 dark:text-slate-400">{lightboxShot.caption}</div>
                </div>
                <button
                  onClick={() => setLightboxShot(null)}
                  aria-label="Close screenshot preview"
                  className="p-1.5 rounded-lg border border-stone-200 dark:border-slate-700 hover:bg-stone-100 dark:hover:bg-slate-800"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
              <div className="overflow-auto bg-[#FAFAF9] dark:bg-slate-950 p-3 flex justify-center">
                <img
                  src={lightboxShot.src}
                  alt={lightboxShot.caption}
                  className="max-w-full h-auto rounded-lg shadow-sm"
                />
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
