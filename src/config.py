from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    raw_dir: Path
    db_path: Path
    tailscale_ip: str
    feedback_port: int
    feedback_base_url: str
    ntfy_port: int
    ntfy_base_url: str
    ntfy_topic: str
    ntfy_token: str
    llm_provider: str
    aws_region: str
    bedrock_model_id: str
    openai_compat_base_url: str
    openai_compat_api_key: str
    openai_compat_model: str
    digest_min_score: int
    digest_cooldown_days: int
    digest_per_source: int
    embed_provider: str
    embed_model: str
    embed_base_url: str
    bedrock_embed_model_id: str
    ollama_base_url: str
    ollama_chat_model: str
    bedrock_chat_model_id: str
    gemini_api_key: str
    jai_port: int
    jai_cors_origins: str
    frontend_dist_dir: Path
    preprocess_workers: int


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


def get_settings() -> Settings:
    project_root = Path(_env_str("PD_PROJECT_ROOT", str(DEFAULT_PROJECT_ROOT))).resolve()
    load_dotenv(project_root / ".env", override=False)

    # Re-resolve in case .env supplied PD_PROJECT_ROOT and process env did not.
    project_root = Path(_env_str("PD_PROJECT_ROOT", str(DEFAULT_PROJECT_ROOT))).resolve()
    data_dir = Path(_env_str("PD_DATA_DIR", str(project_root / "data")))
    raw_dir = Path(_env_str("PD_RAW_DIR", _env_str("RAW_DATA_DIR", str(data_dir / "raw"))))
    db_path = Path(_env_str("PD_DB_PATH", _env_str("VAULT_DB_PATH", str(data_dir / "vault.db"))))
    frontend_dist_dir = Path(
        _env_str("FRONTEND_DIST_DIR", str(project_root / "frontend" / "dist"))
    )
    preprocess_workers = max(1, _env_int("PREPROCESS_WORKERS", 4))

    tailscale_ip = _env_str("TAILSCALE_IP", "127.0.0.1")
    feedback_port = _env_int("FEEDBACK_PORT", 8081)
    feedback_base_url = _env_str("FEEDBACK_BASE_URL", f"http://{tailscale_ip}:{feedback_port}")
    ntfy_port = _env_int("NTFY_PORT", 8082)
    ntfy_base_url = _env_str("NTFY_BASE_URL", f"http://{tailscale_ip}:{ntfy_port}")
    bedrock_model_id = _env_str("BEDROCK_MODEL_ID", "qwen.qwen3-235b-a22b-2507-v1:0")
    embed_base_url = _env_str("EMBED_BASE_URL", "http://127.0.0.1:11434")
    ollama_base_url = _env_str("OLLAMA_BASE_URL", embed_base_url)
    ollama_chat_model = _env_str("OLLAMA_CHAT_MODEL", "qwen2.5:14b")
    bedrock_chat_model_id = _env_str("BEDROCK_CHAT_MODEL_ID", bedrock_model_id)

    return Settings(
        project_root=project_root,
        data_dir=data_dir,
        raw_dir=raw_dir,
        db_path=db_path,
        tailscale_ip=tailscale_ip,
        feedback_port=feedback_port,
        feedback_base_url=feedback_base_url,
        ntfy_port=ntfy_port,
        ntfy_base_url=ntfy_base_url,
        ntfy_topic=_env_str("NTFY_TOPIC", "jai-vault"),
        ntfy_token=os.getenv("NTFY_TOKEN", ""),
        llm_provider=_env_str("LLM_PROVIDER", "bedrock"),
        aws_region=_env_str("AWS_REGION", "us-east-1"),
        bedrock_model_id=bedrock_model_id,
        openai_compat_base_url=_env_str("OPENAI_COMPAT_BASE_URL", "http://127.0.0.1:8000/v1"),
        openai_compat_api_key=_env_str("OPENAI_COMPAT_API_KEY", "EMPTY"),
        openai_compat_model=_env_str("OPENAI_COMPAT_MODEL", "default"),
        digest_min_score=_env_int("DIGEST_MIN_SCORE", 4),
        digest_cooldown_days=_env_int("DIGEST_COOLDOWN_DAYS", 90),
        digest_per_source=_env_int("DIGEST_PER_SOURCE", 1),
        embed_provider=_env_str("EMBED_PROVIDER", "ollama"),
        embed_model=_env_str("EMBED_MODEL", "nomic-embed-text"),
        embed_base_url=embed_base_url,
        bedrock_embed_model_id=_env_str(
            "BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0"
        ),
        ollama_base_url=ollama_base_url,
        ollama_chat_model=ollama_chat_model,
        bedrock_chat_model_id=bedrock_chat_model_id,
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        jai_port=_env_int("JAI_PORT", _env_int("PORT", 8005)),
        jai_cors_origins=_env_str(
            "JAI_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ),
        frontend_dist_dir=frontend_dist_dir,
        preprocess_workers=preprocess_workers,
    )
