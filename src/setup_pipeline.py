from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import threading
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from src.config import Settings, get_settings
from src.db import compute_chunk_hash, get_connection, init_db
from src.embeddings import backfill_embeddings
from src.ingest import (
    VALID_ROUTING_TYPES,
    IngestConfig,
    RoutingSourceType,
    _files_for_discovered_folder,
    compute_entry_telemetry,
    ingest_directory,
    load_ingest_config,
    parse_books_docx,
    parse_books_pdf,
    parse_journal_docx,
    parse_journal_pdf,
    parse_markdown_file,
    parse_reflection_docx,
    parse_reflection_pdf,
    parse_therapy_docx,
    parse_therapy_pdf,
    save_ingest_config,
    scan_raw_sources,
)
from src.preprocess import chunk_entry_text, process_entries
from src.profile_agent import run_full_profile_pipeline

logger = logging.getLogger(__name__)

PipelineStage = Literal["ingest", "preprocess", "embed", "profile"]
PipelineState = Literal["idle", "running", "completed", "cancelled", "failed"]

CANONICAL_STAGES: tuple[PipelineStage, ...] = ("ingest", "preprocess", "embed", "profile")
_LOW_DISK_BYTES = 2 * 1024**3
_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_LOCAL_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1", "host.docker.internal", "ollama"})


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _is_external_cloud_api(settings: Settings) -> bool:
    if settings.llm_provider != "openai-compat":
        return False
    parsed = urlparse(settings.openai_compat_base_url)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in _LOCAL_HOSTNAMES:
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip in _TAILSCALE_NET:
            return False
    except ValueError:
        pass
    return True


def _resolve_active_llm_model(settings: Settings) -> str:
    if settings.llm_provider == "bedrock":
        return settings.bedrock_model_id
    if settings.llm_provider == "ollama":
        return settings.ollama_chat_model
    return settings.openai_compat_model


def _resolve_active_embed_model(settings: Settings) -> str:
    if settings.embed_provider == "bedrock":
        return settings.bedrock_embed_model_id
    return settings.embed_model


def _has_aws_credentials() -> bool:
    try:
        import boto3

        return boto3.Session().get_credentials() is not None
    except Exception:
        return False


def _read_db_counts(db_path: Path, profile_dir: Path) -> dict[str, Any]:
    entries = 0
    highlights = 0
    embeddings = 0
    if db_path.exists():
        conn = get_connection(db_path, read_only=True)
        try:
            entries = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
            highlights = int(conn.execute("SELECT COUNT(*) FROM highlights").fetchone()[0])
            embeddings = int(conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0])
        finally:
            conn.close()
    has_dossier = (profile_dir / "dossier.json").is_file()
    return {
        "entries": entries,
        "highlights": highlights,
        "embeddings": embeddings,
        "has_dossier": has_dossier,
    }


def _check_storage(data_dir: Path) -> dict[str, Any]:
    target = data_dir
    while not target.exists() and target != target.parent:
        target = target.parent
    writable = os.access(target, os.W_OK)
    try:
        usage = shutil.disk_usage(target)
        free_bytes = int(usage.free)
    except OSError:
        free_bytes = 0
    return {
        "vault_writable": writable,
        "free_disk_gb": round(free_bytes / (1024**3), 1),
        "low_disk_warning": free_bytes < _LOW_DISK_BYTES,
    }


def build_scan_response(raw_dir: Path, config_path: Path) -> dict[str, Any]:
    config = load_ingest_config(config_path)
    folders = scan_raw_sources(raw_dir, config)
    ready_count = sum(1 for f in folders if f.status == "ready" and f.effective_source_type != "skip")
    empty_count = sum(1 for f in folders if f.status == "empty")
    missing_count = sum(1 for f in folders if f.status == "missing")
    skipped_count = sum(1 for f in folders if f.effective_source_type == "skip")
    total_active_files = sum(
        f.total_files for f in folders if f.status == "ready" and f.effective_source_type != "skip"
    )
    return {
        "raw_dir": str(raw_dir),
        "default_unmatched": config.default_unmatched,
        "summary": {
            "ready_folders": ready_count,
            "empty_folders": empty_count,
            "missing_folders": missing_count,
            "skipped_folders": skipped_count,
            "total_active_files": total_active_files,
        },
        "folders": [asdict(f) for f in folders],
    }


def save_config_and_scan(
    raw_dir: Path,
    config_path: Path,
    *,
    default_unmatched: str = "reflection",
    folder_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    norm_default = default_unmatched.strip().lower()
    if norm_default not in VALID_ROUTING_TYPES:
        raise ValueError(f"Invalid default_unmatched: {default_unmatched!r}")

    cleaned_overrides: dict[str, RoutingSourceType] = {}
    for raw_key, raw_val in (folder_overrides or {}).items():
        key = raw_key.replace("\\", "/").strip().strip("/")
        val = str(raw_val).strip().lower()
        if not key:
            continue
        if val == "auto":
            continue
        if val not in VALID_ROUTING_TYPES:
            raise ValueError(f"Invalid source_type override {raw_val!r} for folder {raw_key!r}")
        cleaned_overrides[key] = val  # type: ignore[assignment]

    config = IngestConfig(
        version=1,
        default_unmatched=norm_default,  # type: ignore[arg-type]
        folder_overrides=cleaned_overrides,
    )
    save_ingest_config(config_path, config)
    return build_scan_response(raw_dir, config_path)


def _ollama_model_installed(target_model: str, installed_names: list[str]) -> bool:
    norm_target = target_model.strip().lower()
    if not norm_target:
        return False
    accepted = {norm_target}
    if ":" not in norm_target:
        accepted.add(f"{norm_target}:latest")
    for raw_name in installed_names:
        name = raw_name.strip().lower()
        if name in accepted:
            return True
    return False


def _probe_ollama(
    base_url: str,
    model: str,
    http_client: httpx.Client,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        resp = http_client.get(url, timeout=4.0)
        resp.raise_for_status()
        data = resp.json()
        models = [
            str(m.get("name", ""))
            for m in data.get("models", [])
            if isinstance(m, dict) and m.get("name")
        ]
    except httpx.HTTPError as exc:
        return {
            "provider": "ollama",
            "model": model,
            "ok": False,
            "detail": f"Could not reach Ollama at {base_url} ({exc.__class__.__name__})",
            "hint": "Ensure Ollama is running and reachable at OLLAMA_BASE_URL",
        }
    except ValueError:
        return {
            "provider": "ollama",
            "model": model,
            "ok": False,
            "detail": "Ollama returned invalid JSON from /api/tags",
            "hint": "Check OLLAMA_BASE_URL points to an Ollama server",
        }

    if _ollama_model_installed(model, models):
        return {
            "provider": "ollama",
            "model": model,
            "ok": True,
            "detail": "Connected to Ollama; model available",
            "hint": None,
        }
    return {
        "provider": "ollama",
        "model": model,
        "ok": False,
        "detail": f"Connected to Ollama, but model '{model}' is not installed",
        "hint": f"Run: ollama pull {model}",
    }


def _probe_openai_compat(
    base_url: str,
    model: str,
    api_key: str,
    http_client: httpx.Client,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/models"
    headers: dict[str, str] = {}
    if api_key and api_key != "EMPTY":
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        resp = http_client.get(url, headers=headers, timeout=4.0)
    except httpx.HTTPError as exc:
        return {
            "provider": "openai-compat",
            "model": model,
            "ok": False,
            "detail": f"Could not reach endpoint ({exc.__class__.__name__})",
            "hint": "Check OPENAI_COMPAT_BASE_URL and network connectivity",
        }
    if resp.status_code in (401, 403):
        return {
            "provider": "openai-compat",
            "model": model,
            "ok": False,
            "detail": "Authentication failed",
            "hint": "Verify OPENAI_COMPAT_API_KEY",
        }
    if resp.status_code == 200:
        return {
            "provider": "openai-compat",
            "model": model,
            "ok": True,
            "detail": "Connected to OpenAI-compatible endpoint",
            "hint": None,
        }
    return {
        "provider": "openai-compat",
        "model": model,
        "ok": False,
        "detail": f"Endpoint returned HTTP {resp.status_code}",
        "hint": "Verify OPENAI_COMPAT_BASE_URL points to a /v1 compatible API",
    }


def _probe_bedrock(
    region: str,
    model: str,
    bedrock_checker: Callable[[str, str], tuple[bool, str, str | None]] | None = None,
) -> dict[str, Any]:
    if bedrock_checker is not None:
        ok, detail, hint = bedrock_checker(region, model)
        return {"provider": "bedrock", "model": model, "ok": ok, "detail": detail, "hint": hint}
    if not _has_aws_credentials():
        return {
            "provider": "bedrock",
            "model": model,
            "ok": False,
            "detail": "No AWS credentials found",
            "hint": "Set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY (or mount AWS profile)",
        }
    try:
        import boto3
        from botocore.exceptions import ClientError

        client = boto3.client("bedrock", region_name=region)
        client.list_foundation_models(byOutputModality="TEXT")
        return {
            "provider": "bedrock",
            "model": model,
            "ok": True,
            "detail": f"AWS Bedrock credentials valid ({region})",
            "hint": None,
        }
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "ClientError")
        if code in ("AccessDeniedException", "UnauthorizedOperation"):
            # Runtime invoke permission may still exist without ListFoundationModels.
            return {
                "provider": "bedrock",
                "model": model,
                "ok": True,
                "detail": f"AWS credentials detected ({region}); model-list permission restricted",
                "hint": None,
            }
        return {
            "provider": "bedrock",
            "model": model,
            "ok": False,
            "detail": f"Bedrock check failed: {code}",
            "hint": "Verify AWS credentials, region, and Bedrock model access",
        }
    except Exception as exc:
        return {
            "provider": "bedrock",
            "model": model,
            "ok": False,
            "detail": f"Bedrock check failed ({exc.__class__.__name__})",
            "hint": "Verify AWS credentials and region configuration",
        }


def probe_providers(
    settings: Settings,
    *,
    http_client: httpx.Client | None = None,
    bedrock_checker: Callable[[str, str], tuple[bool, str, str | None]] | None = None,
) -> dict[str, Any]:
    owns_client = http_client is None
    client = http_client if http_client is not None else httpx.Client(timeout=4.0)
    try:
        # LLM provider probe
        llm_model = _resolve_active_llm_model(settings)
        if settings.llm_provider == "ollama":
            llm_res = _probe_ollama(settings.ollama_base_url, llm_model, client)
        elif settings.llm_provider == "openai-compat":
            llm_res = _probe_openai_compat(
                settings.openai_compat_base_url,
                llm_model,
                settings.openai_compat_api_key,
                client,
            )
        else:
            llm_res = _probe_bedrock(settings.aws_region, llm_model, bedrock_checker)

        # Embed provider probe
        embed_model = _resolve_active_embed_model(settings)
        if settings.embed_provider == "ollama":
            embed_res = _probe_ollama(settings.embed_base_url, embed_model, client)
        elif settings.embed_provider == "openai-compat":
            embed_res = _probe_openai_compat(
                settings.embed_base_url,
                embed_model,
                settings.openai_compat_api_key,
                client,
            )
        elif settings.embed_provider == "gemini":
            ok = bool(settings.gemini_api_key)
            embed_res = {
                "provider": "gemini",
                "model": embed_model,
                "ok": ok,
                "detail": "GEMINI_API_KEY configured" if ok else "GEMINI_API_KEY missing",
                "hint": None if ok else "Set GEMINI_API_KEY in .env",
            }
        else:
            embed_res = _probe_bedrock(settings.aws_region, embed_model, bedrock_checker)

        return {"llm": llm_res, "embed": embed_res}
    finally:
        if owns_client:
            client.close()


def estimate_archive(
    raw_dir: Path,
    db_path: Path,
    config_path: Path,
    *,
    llm_provider: str = "ollama",
) -> dict[str, Any]:
    config = load_ingest_config(config_path)
    discovered = scan_raw_sources(raw_dir, config)

    # First run dry-run ingest_directory for authoritative counts + sparse PDFs + suspicious headers
    report = ingest_directory(
        raw_dir=raw_dir,
        db_path=db_path,
        dry_run=True,
        config=config,
        config_path=config_path,
    )

    existing_entry_hashes: set[str] = set()
    existing_chunk_hashes: set[str] = set()
    if db_path.exists():
        conn = get_connection(db_path, read_only=True)
        try:
            existing_entry_hashes = {
                str(r["content_hash"])
                for r in conn.execute("SELECT content_hash FROM entries").fetchall()
            }
            existing_chunk_hashes = {
                str(r["chunk_hash"])
                for r in conn.execute("SELECT chunk_hash FROM processed_chunks").fetchall()
            }
        finally:
            conn.close()

    from src.db import compute_entry_hash

    files_scanned = 0
    entries_parsed = 0
    entries_new_or_updated = 0
    entries_unchanged = 0
    total_words = 0
    chunks_total = 0
    chunks_cached = 0
    chunks_to_process = 0
    words_to_process = 0
    by_source: dict[str, dict[str, int]] = {}
    seen_files: set[Path] = set()

    for folder in discovered:
        if folder.effective_source_type == "skip" or folder.status != "ready":
            continue
        folder_st = folder.effective_source_type
        for file_path in _files_for_discovered_folder(raw_dir, folder):
            rf = file_path.resolve()
            if rf in seen_files:
                continue
            seen_files.add(rf)
            rel_path = file_path.relative_to(raw_dir).as_posix()
            suffix = file_path.suffix.lower()
            is_docx = suffix == ".docx"

            if suffix == ".md":
                entries, _, skipped = parse_markdown_file(
                    file_path,
                    rel_path,
                    default_source_type=folder_st,  # type: ignore[arg-type]
                    is_standard_folder=folder.is_standard,
                )
                if skipped:
                    continue
                files_scanned += 1
                src_bucket = entries[0].source_type if entries else folder_st
                by_source.setdefault(src_bucket, {"files": 0, "entries": 0, "words": 0})["files"] += 1
            else:
                files_scanned += 1
                by_source.setdefault(folder_st, {"files": 0, "entries": 0, "words": 0})["files"] += 1
                if folder_st == "journal":
                    entries, _ = (
                        parse_journal_docx(file_path, rel_path)
                        if is_docx
                        else parse_journal_pdf(file_path, rel_path)
                    )
                elif folder_st == "therapy":
                    entries, _ = (
                        parse_therapy_docx(file_path, rel_path)
                        if is_docx
                        else parse_therapy_pdf(file_path, rel_path)
                    )
                elif folder_st == "reflection":
                    entries = (
                        parse_reflection_docx(file_path, rel_path)
                        if is_docx
                        else parse_reflection_pdf(file_path, rel_path)
                    )
                else:
                    entries = (
                        parse_books_docx(file_path, rel_path)
                        if is_docx
                        else parse_books_pdf(file_path, rel_path)
                    )

            for entry in entries:
                entries_parsed += 1
                tel = compute_entry_telemetry(entry.content, entry.entry_date)
                total_words += tel.word_count
                bucket = by_source.setdefault(
                    entry.source_type, {"files": 0, "entries": 0, "words": 0}
                )
                bucket["entries"] += 1
                bucket["words"] += tel.word_count

                eh = compute_entry_hash(
                    entry.source_type, entry.entry_date, entry.title, entry.content
                )
                if eh in existing_entry_hashes:
                    entries_unchanged += 1
                else:
                    entries_new_or_updated += 1

                for chunk_text in chunk_entry_text(entry.content):
                    chunks_total += 1
                    ch = compute_chunk_hash(entry.source_type, chunk_text)
                    if ch in existing_chunk_hashes:
                        chunks_cached += 1
                    else:
                        chunks_to_process += 1
                        words_to_process += len(chunk_text.split())

    estimated_input_tokens = int(words_to_process * 1.35)
    seconds_per_chunk = 4.0 if llm_provider == "ollama" else 1.5
    estimated_minutes = round((chunks_to_process * seconds_per_chunk) / 60.0, 1)

    warnings: list[str] = []
    for rel_path, _pages, avg_chars in report.sparse_pdfs:
        warnings.append(
            f"{rel_path} appears to be an image-only/scanned PDF ({avg_chars:.1f} chars/page) — run OCR before importing."
        )
    if report.suspicious_headers:
        warnings.append(
            f"{len(report.suspicious_headers)} line(s) looked like date headers but could not be parsed."
        )

    return {
        "files_scanned": files_scanned,
        "entries_parsed": entries_parsed,
        "entries_new_or_updated": entries_new_or_updated,
        "entries_unchanged": entries_unchanged,
        "total_words": total_words,
        "chunks_total": chunks_total,
        "chunks_cached": chunks_cached,
        "chunks_to_process": chunks_to_process,
        "estimated_input_tokens": estimated_input_tokens,
        "estimated_minutes": estimated_minutes,
        "by_source": by_source,
        "warnings": warnings,
    }


def _empty_pipeline_snapshot() -> dict[str, Any]:
    return {
        "state": "idle",
        "current_stage": None,
        "stages_requested": [],
        "stages_completed": [],
        "progress": {
            "completed": 0,
            "total": 0,
            "percent": 0.0,
            "eta_seconds": None,
            "ok": 0,
            "content_filtered": 0,
            "error": 0,
        },
        "message": None,
        "started_at": None,
        "finished_at": None,
        "error": None,
    }


class PipelineManager:
    def __init__(
        self,
        *,
        db_path_fn: Callable[[], Path],
        profile_dir_fn: Callable[[], Path],
        raw_dir_fn: Callable[[], Path] | None = None,
        ingest_runner: Callable[..., Any] | None = None,
        preprocess_runner: Callable[..., Any] | None = None,
        embed_runner: Callable[..., Any] | None = None,
        profile_runner: Callable[..., Any] | None = None,
    ) -> None:
        self._db_path_fn = db_path_fn
        self._profile_dir_fn = profile_dir_fn
        self._raw_dir_fn = raw_dir_fn or (lambda: get_settings().raw_dir)
        self._ingest_runner = ingest_runner
        self._preprocess_runner = preprocess_runner
        self._embed_runner = embed_runner
        self._profile_runner = profile_runner
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._state: dict[str, Any] = _empty_pipeline_snapshot()
        self._worker: threading.Thread | None = None

    def get_pipeline_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._state,
                "stages_requested": list(self._state["stages_requested"]),
                "stages_completed": list(self._state["stages_completed"]),
                "progress": dict(self._state["progress"]),
            }

    def get_status_payload(self) -> dict[str, Any]:
        settings = get_settings()
        db_path = self._db_path_fn()
        profile_dir = self._profile_dir_fn()
        data_dir = db_path.parent
        counts = _read_db_counts(db_path, profile_dir)
        return {
            "needs_setup": counts["entries"] == 0,
            "counts": counts,
            "storage": _check_storage(data_dir),
            "providers": {
                "llm_provider": settings.llm_provider,
                "llm_model": _resolve_active_llm_model(settings),
                "embed_provider": settings.embed_provider,
                "embed_model": _resolve_active_embed_model(settings),
                "preprocess_workers": settings.preprocess_workers,
                "ollama_base_url": settings.ollama_base_url,
                "openai_compat_base_url": settings.openai_compat_base_url,
                "openai_api_key_set": bool(
                    settings.openai_compat_api_key
                    and settings.openai_compat_api_key != "EMPTY"
                ),
                "is_external_cloud_api": _is_external_cloud_api(settings),
                "aws_region": settings.aws_region,
                "aws_credentials_set": _has_aws_credentials(),
            },
            "pipeline": self.get_pipeline_snapshot(),
        }

    def get_pipeline_status_payload(self) -> dict[str, Any]:
        db_path = self._db_path_fn()
        profile_dir = self._profile_dir_fn()
        return {
            "pipeline": self.get_pipeline_snapshot(),
            "counts": _read_db_counts(db_path, profile_dir),
        }

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _update_progress(
        self,
        *,
        completed: int,
        total: int,
        eta_seconds: float | None = None,
        status_counts: dict[str, int] | None = None,
    ) -> None:
        percent = round((completed / total) * 100.0, 1) if total > 0 else 0.0
        with self._lock:
            prog = self._state["progress"]
            prog["completed"] = completed
            prog["total"] = total
            prog["percent"] = percent
            prog["eta_seconds"] = round(eta_seconds, 1) if eta_seconds is not None else None
            if status_counts is not None:
                prog["ok"] = int(status_counts.get("ok", 0))
                prog["content_filtered"] = int(status_counts.get("content_filtered", 0))
                prog["error"] = int(status_counts.get("error", 0))

    def start(
        self,
        *,
        stages: Sequence[str],
        max_workers: int = 4,
        force_profile: bool = False,
    ) -> bool:
        ordered = [s for s in CANONICAL_STAGES if s in set(stages)]
        if not ordered:
            raise ValueError("At least one valid stage must be requested")

        with self._lock:
            if self._state["state"] == "running":
                return False
            self._cancel_event = threading.Event()
            self._state = _empty_pipeline_snapshot()
            self._state["state"] = "running"
            self._state["stages_requested"] = ordered
            self._state["started_at"] = _utc_now_iso()
            self._state["message"] = f"Starting pipeline ({', '.join(ordered)})"
            cancel_event = self._cancel_event

        worker = threading.Thread(
            target=self._run_worker,
            args=(ordered, max(1, int(max_workers)), bool(force_profile), cancel_event),
            daemon=True,
        )
        self._worker = worker
        worker.start()
        return True

    def cancel(self) -> dict[str, str]:
        with self._lock:
            self._cancel_event.set()
            if self._state["state"] == "running":
                self._state["message"] = "Cancelling after current chunk..."
        return {"status": "cancelling"}

    def _run_worker(
        self,
        stages: list[PipelineStage],
        max_workers: int,
        force_profile: bool,
        cancel_event: threading.Event,
    ) -> None:
        settings = get_settings()
        db_path = self._db_path_fn()
        raw_dir = self._raw_dir_fn()
        profile_dir = self._profile_dir_fn()
        config_path = db_path.parent / "ingest_config.json"

        try:
            for stage in stages:
                if cancel_event.is_set():
                    self._update(
                        state="cancelled",
                        current_stage=None,
                        finished_at=_utc_now_iso(),
                        message="Pipeline cancelled",
                    )
                    return

                self._update(
                    current_stage=stage,
                    message=f"Running {stage}...",
                    progress={
                        "completed": 0,
                        "total": 0,
                        "percent": 0.0,
                        "eta_seconds": None,
                        "ok": 0,
                        "content_filtered": 0,
                        "error": 0,
                    },
                )

                if stage == "ingest":
                    if self._ingest_runner is not None:
                        self._ingest_runner(
                            raw_dir=raw_dir,
                            db_path=db_path,
                            config_path=config_path,
                        )
                    else:
                        ingest_directory(
                            raw_dir=raw_dir,
                            db_path=db_path,
                            config_path=config_path,
                        )
                    self._update_progress(completed=1, total=1, eta_seconds=0.0)

                elif stage == "preprocess":
                    def _on_pre_progress(
                        completed: int,
                        total: int,
                        counts: dict[str, int],
                        eta_s: float | None,
                    ) -> None:
                        self._update_progress(
                            completed=completed,
                            total=total,
                            eta_seconds=eta_s,
                            status_counts=counts,
                        )

                    if self._preprocess_runner is not None:
                        self._preprocess_runner(
                            db_path=db_path,
                            provider=settings.llm_provider,
                            max_workers=max_workers,
                            progress_callback=_on_pre_progress,
                            cancel_event=cancel_event,
                        )
                    else:
                        process_entries(
                            db_path=db_path,
                            provider=settings.llm_provider,
                            max_workers=max_workers,
                            progress_callback=_on_pre_progress,
                            cancel_event=cancel_event,
                        )

                elif stage == "embed":
                    def _on_embed_progress(completed: int, total: int) -> None:
                        self._update_progress(completed=completed, total=total, eta_seconds=None)

                    if self._embed_runner is not None:
                        self._embed_runner(
                            db_path=db_path,
                            provider=settings.embed_provider,
                            progress_callback=_on_embed_progress,
                            cancel_event=cancel_event,
                        )
                    else:
                        init_db(db_path)
                        conn = get_connection(db_path)
                        try:
                            embed_model = _resolve_active_embed_model(settings)
                            backfill_embeddings(
                                conn,
                                provider=settings.embed_provider,  # type: ignore[arg-type]
                                model_name=embed_model,
                                base_url=settings.embed_base_url,
                                gemini_api_key=settings.gemini_api_key,
                                aws_region=settings.aws_region,
                                progress_callback=_on_embed_progress,
                                cancel_event=cancel_event,
                            )
                        finally:
                            conn.close()

                elif stage == "profile":
                    hl_count = _read_db_counts(db_path, profile_dir)["highlights"]
                    if hl_count == 0:
                        self._update(
                            message="Skipped profile synthesis (0 highlights extracted)",
                        )
                        with self._lock:
                            self._state["stages_completed"].append(stage)
                        continue
                    if self._profile_runner is not None:
                        self._profile_runner(
                            db_path=db_path,
                            profile_dir=profile_dir,
                            provider=settings.llm_provider,
                            force=force_profile,
                        )
                    else:
                        run_full_profile_pipeline(
                            db_path=db_path,
                            profile_dir=profile_dir,
                            provider=settings.llm_provider,
                            force=force_profile,
                        )
                    self._update_progress(completed=1, total=1, eta_seconds=0.0)

                if cancel_event.is_set():
                    self._update(
                        state="cancelled",
                        current_stage=None,
                        finished_at=_utc_now_iso(),
                        message="Pipeline cancelled",
                    )
                    return

                with self._lock:
                    self._state["stages_completed"].append(stage)

            self._update(
                state="completed",
                current_stage=None,
                finished_at=_utc_now_iso(),
                message=(
                    self._state["message"]
                    if self._state["message"]
                    and str(self._state["message"]).startswith("Skipped profile")
                    else "Pipeline completed"
                ),
            )
        except Exception as exc:
            logger.exception("Setup pipeline failed")
            self._update(
                state="failed",
                current_stage=None,
                finished_at=_utc_now_iso(),
                error=str(exc),
                message=f"Pipeline failed: {exc}",
            )
