from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from src.config import get_settings
from src.jai_api import create_jai_app
from src.setup_pipeline import (
    PipelineManager,
    _is_external_cloud_api,
    probe_providers,
)


def test_fresh_empty_volume_auto_init(tmp_path: Path) -> None:
    db_path = tmp_path / "vault" / "vault.db"
    assert not db_path.exists()

    client = TestClient(create_jai_app(db_path=db_path, raw_dir=tmp_path / "raw"))
    assert db_path.exists()

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["entry_count"] == 0

    status = client.get("/api/setup/status")
    assert status.status_code == 200
    data = status.json()
    assert data["needs_setup"] is True
    assert data["counts"]["entries"] == 0
    assert data["storage"]["vault_writable"] is True
    assert data["pipeline"]["state"] == "idle"


def test_scan_config_and_estimate_do_not_write_to_raw_dir(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    (raw_dir / "journals").mkdir(parents=True)
    (raw_dir / "obsidian" / "Work Wiki").mkdir(parents=True)
    (raw_dir / "obsidian" / "Work Wiki" / "ops.md").write_text(
        "Internal runbook instructions for deployment.", encoding="utf-8"
    )
    (raw_dir / "obsidian" / "Career").mkdir(parents=True)
    (raw_dir / "obsidian" / "Career" / "promo.md").write_text(
        "Reflection on engineering leadership and craft.", encoding="utf-8"
    )

    vault_dir = tmp_path / "vault"
    db_path = vault_dir / "vault.db"
    client = TestClient(create_jai_app(db_path=db_path, raw_dir=raw_dir))

    scan_resp = client.get("/api/setup/scan")
    assert scan_resp.status_code == 200
    scan = scan_resp.json()
    assert [f["rel_path"] for f in scan["folders"][:4]] == [
        "journals",
        "therapy",
        "books",
        "reflections",
    ]
    assert scan["summary"]["empty_folders"] == 1
    assert scan["summary"]["missing_folders"] == 3
    assert scan["summary"]["total_active_files"] == 2

    est_before = client.post("/api/setup/estimate").json()
    assert est_before["files_scanned"] == 2
    assert est_before["entries_new_or_updated"] == 2

    # Invalid override rejected with 422
    bad = client.post(
        "/api/setup/config",
        json={"default_unmatched": "reflection", "folder_overrides": {"obsidian/Work Wiki": "bogus"}},
    )
    assert bad.status_code == 422

    # Toggle Work Wiki to skip and verify config stored in vault_dir (never raw_dir)
    cfg_resp = client.post(
        "/api/setup/config",
        json={
            "default_unmatched": "reflection",
            "folder_overrides": {"obsidian/Work Wiki": "skip"},
        },
    )
    assert cfg_resp.status_code == 200
    assert (vault_dir / "ingest_config.json").is_file()
    assert not (raw_dir / "ingest_config.json").exists()

    est_after = client.post("/api/setup/estimate").json()
    assert est_after["files_scanned"] == 1
    assert est_after["entries_new_or_updated"] == 1


def test_provider_probe_ollama_states_and_external_cloud_flag() -> None:
    base = get_settings()

    # External cloud detection
    s_ext = replace(
        base,
        llm_provider="openai-compat",
        openai_compat_base_url="https://api.openai.com/v1",
    )
    assert _is_external_cloud_api(s_ext) is True

    s_local = replace(
        base,
        llm_provider="openai-compat",
        openai_compat_base_url="http://127.0.0.1:8000/v1",
    )
    assert _is_external_cloud_api(s_local) is False

    s_ts = replace(
        base,
        llm_provider="openai-compat",
        openai_compat_base_url="http://100.80.10.20:8000/v1",
    )
    assert _is_external_cloud_api(s_ts) is False

    s_ollama = replace(
        base,
        llm_provider="ollama",
        ollama_base_url="http://mock-ollama:11434",
        ollama_chat_model="qwen2.5:14b",
        embed_provider="ollama",
        embed_base_url="http://mock-ollama:11434",
        embed_model="nomic-embed-text",
    )

    # 1. Both models available
    transport_ok = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={"models": [{"name": "qwen2.5:14b"}, {"name": "nomic-embed-text:latest"}]},
        )
    )
    with httpx.Client(transport=transport_ok) as hc:
        res_ok = probe_providers(s_ollama, http_client=hc)
    assert res_ok["llm"]["ok"] is True
    assert res_ok["embed"]["ok"] is True

    # 2. Reachable, embed model missing -> hint
    transport_missing = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"models": [{"name": "qwen2.5:14b"}]})
    )
    with httpx.Client(transport=transport_missing) as hc:
        res_missing = probe_providers(s_ollama, http_client=hc)
    assert res_missing["llm"]["ok"] is True
    assert res_missing["embed"]["ok"] is False
    assert "ollama pull nomic-embed-text" in res_missing["embed"]["hint"]

    # 3. Offline -> clean ok=False without raising
    def _raise_conn(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=req)

    with httpx.Client(transport=httpx.MockTransport(_raise_conn)) as hc:
        res_off = probe_providers(s_ollama, http_client=hc)
    assert res_off["llm"]["ok"] is False
    assert res_off["embed"]["ok"] is False


def test_pipeline_start_conflict_progress_and_cancel(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    profile_dir = tmp_path / "profile"
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()

    started_evt = threading.Event()
    release_evt = threading.Event()

    def fake_ingest(**_kwargs):
        return None

    def fake_preprocess(*, progress_callback, cancel_event, **_kwargs):
        started_evt.set()
        progress_callback(1, 3, {"ok": 1}, 2.0)
        # Wait briefly until released or cancelled
        for _ in range(100):
            if cancel_event.is_set() or release_evt.is_set():
                break
            time.sleep(0.01)
        progress_callback(3, 3, {"ok": 3}, 0.0)

    def fake_embed(*, progress_callback, **_kwargs):
        progress_callback(2, 2)

    manager = PipelineManager(
        db_path_fn=lambda: db_path,
        profile_dir_fn=lambda: profile_dir,
        raw_dir_fn=lambda: raw_dir,
        ingest_runner=fake_ingest,
        preprocess_runner=fake_preprocess,
        embed_runner=fake_embed,
    )
    client = TestClient(
        create_jai_app(
            db_path=db_path,
            profile_dir=profile_dir,
            raw_dir=raw_dir,
            pipeline_manager=manager,
        )
    )

    r1 = client.post(
        "/api/setup/pipeline/start",
        json={"stages": ["ingest", "preprocess", "embed", "profile"], "max_workers": 2},
    )
    assert r1.status_code == 200
    assert started_evt.wait(timeout=2.0)

    # Second concurrent start rejected with 409
    r_conflict = client.post(
        "/api/setup/pipeline/start",
        json={"stages": ["ingest"], "max_workers": 1},
    )
    assert r_conflict.status_code == 409

    # Progress visible
    st = client.get("/api/setup/pipeline/status").json()
    assert st["pipeline"]["state"] == "running"
    assert st["pipeline"]["current_stage"] == "preprocess"
    assert st["pipeline"]["progress"]["ok"] == 1

    # Complete cleanly (0 highlights -> profile skipped gracefully)
    release_evt.set()
    for _ in range(100):
        st = client.get("/api/setup/pipeline/status").json()
        if st["pipeline"]["state"] != "running":
            break
        time.sleep(0.02)
    assert st["pipeline"]["state"] == "completed"
    assert "profile" in st["pipeline"]["stages_completed"]
    assert "Skipped profile" in (st["pipeline"]["message"] or "")

    # Cancel flow
    started_evt.clear()
    release_evt.clear()
    r2 = client.post(
        "/api/setup/pipeline/start",
        json={"stages": ["preprocess"], "max_workers": 1},
    )
    assert r2.status_code == 200
    assert started_evt.wait(timeout=2.0)
    c_resp = client.post("/api/setup/pipeline/cancel")
    assert c_resp.status_code == 200
    assert c_resp.json() == {"status": "cancelling"}
    for _ in range(100):
        st = client.get("/api/setup/pipeline/status").json()
        if st["pipeline"]["state"] != "running":
            break
        time.sleep(0.02)
    assert st["pipeline"]["state"] == "cancelled"


def test_spa_static_serving_traversal_and_api_404(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>JAI SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")

    db_path = tmp_path / "vault.db"
    client = TestClient(
        create_jai_app(db_path=db_path, frontend_dist_dir=dist_dir)
    )

    root = client.get("/")
    assert root.status_code == 200
    assert "JAI SPA" in root.text

    spa_route = client.get("/archive/2025")
    assert spa_route.status_code == 200
    assert "JAI SPA" in spa_route.text

    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "console.log('ok');" in asset.text

    traversal = client.get("/%2e%2e/secret.txt")
    assert "TOP SECRET" not in traversal.text

    api_404 = client.get("/api/does-not-exist")
    assert api_404.status_code == 404
    assert api_404.json() == {"detail": "Not Found"}
