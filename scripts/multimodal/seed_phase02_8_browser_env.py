"""Seed an isolated DEEPTUTOR_HOME for the Phase 02.8 multimodal browser run.

Writes only into the caller-supplied temporary home. No production data and no
real credentials: the OpenAI-compatible provider points at the loopback mock
(``http://127.0.0.1:18039/v1``) with a synthetic placeholder key.

The model catalog declares two models explicitly:

- ``mock-vl``   -> ``capabilities.vision = true``
- ``mock-text`` -> ``capabilities.vision = false``

``mock-vl`` is the active chat model. The explicit capability declarations are
what the runtime vision gate reads (``catalog_capability_override``), so this
seed proves the gate through real configuration rather than by relaxing code.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]

MOCK_BASE_URL = "http://127.0.0.1:18039/v1"
SYNTHETIC_API_KEY = "sk-test-local-not-real"
PROFILE_ID = "phase028-local-mock-profile"
VL_MODEL_ID = "phase028-mock-vl"
TEXT_MODEL_ID = "phase028-mock-text"
BACKEND_PORT = 18038
FRONTEND_PORT = 13038


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _catalog() -> dict:
    return {
        "version": 1,
        "connections": [],
        "services": {
            "llm": {
                "active_profile_id": PROFILE_ID,
                "active_model_id": VL_MODEL_ID,
                "fallbacks": [],
                "profiles": [
                    {
                        "id": PROFILE_ID,
                        "name": "Phase 02.8 Local Mock",
                        "binding": "openai",
                        "api_format": "openai_chat",
                        "wire_api": "chat_completions",
                        "base_url": MOCK_BASE_URL,
                        "api_key": SYNTHETIC_API_KEY,
                        "api_version": "",
                        "extra_headers": {},
                        "models": [
                            {
                                "id": VL_MODEL_ID,
                                "name": "mock-vl",
                                "model": "mock-vl",
                                "capabilities": {"vision": True},
                            },
                            {
                                "id": TEXT_MODEL_ID,
                                "name": "mock-text",
                                "model": "mock-text",
                                "capabilities": {"vision": False},
                            },
                        ],
                    }
                ],
            },
            "task": {
                "active_profile_id": None,
                "active_model_id": None,
                "profiles": [],
            },
        },
    }


def seed_isolated_home(home_dir: Path) -> dict:
    home_dir = Path(home_dir).resolve()
    os.environ["DEEPTUTOR_HOME"] = str(home_dir)
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    from deeptutor.services.config.model_catalog import ModelCatalogService
    from deeptutor.services.config.runtime_settings import (
        DEFAULT_MODEL_BUDGET_SETTINGS,
        DEFAULT_SYSTEM_SETTINGS,
    )

    settings_dir = home_dir / "data" / "user" / "settings"

    _write_json(
        settings_dir / "system.json",
        {
            **DEFAULT_SYSTEM_SETTINGS,
            "ui_language": "zh",
            "backend_port": BACKEND_PORT,
            "frontend_port": FRONTEND_PORT,
        },
    )
    _write_json(
        settings_dir / "interface.json",
        {"version": 1, "language": "zh", "response_language": "zh"},
    )
    _write_json(settings_dir / "auth.json", {"enabled": False})
    _write_json(
        settings_dir / "model_budget.json",
        {**DEFAULT_MODEL_BUDGET_SETTINGS, "enabled": False},
    )

    catalog_path = settings_dir / "model_catalog.json"
    ModelCatalogService(path=catalog_path).save(_catalog())

    return {
        "home_dir": str(home_dir),
        "settings_dir": str(settings_dir),
        "catalog_path": str(catalog_path),
        "mock_base_url": MOCK_BASE_URL,
        "profile_id": PROFILE_ID,
        "mock_vl_model_id": VL_MODEL_ID,
        "mock_text_model_id": TEXT_MODEL_ID,
        "backend_port": BACKEND_PORT,
        "frontend_port": FRONTEND_PORT,
    }


if __name__ == "__main__":
    target = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(REPO_ROOT / ".tmp_phase02_8_browser_home")
    )
    print(json.dumps(seed_isolated_home(target), ensure_ascii=False))
