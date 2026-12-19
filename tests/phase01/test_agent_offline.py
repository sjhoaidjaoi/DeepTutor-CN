"""Deterministic offline Agent tool regression without model or provider calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deeptutor.services.path_service import PathService
from deeptutor.services.workspace import ContentWorkspaceService
from deeptutor.tools.workspace import WorkspaceListTool


@pytest.mark.asyncio
async def test_workspace_list_executes_against_isolated_local_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.workspace import service as service_module

    paths = PathService(workspace_root=tmp_path / "runtime")
    paths.ensure_all_directories()
    monkeypatch.setattr(service_module, "get_path_service", lambda: paths)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)

    service = ContentWorkspaceService()
    binding = service.current_binding(ensure_output=True)
    (binding.root / "synthetic.txt").write_text(
        "OFFLINE-TOOL-FIXTURE",
        encoding="utf-8",
    )

    result = await WorkspaceListTool().execute(_workspace_id=binding.workspace_id)

    assert result.success is True
    payload = json.loads(result.content)
    assert any(item["name"] == "synthetic.txt" for item in payload["entries"])
    assert payload["truncated"] is False
