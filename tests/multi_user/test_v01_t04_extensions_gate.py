from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import (
    knowledge as knowledge_router,
    marginnote4 as mn4_router,
    mcp_settings,
    partners as partners_router,
    plugins,
    render_storage as render_storage_router,
    skills as skills_router,
    space_cli_apps,
    space_mcp,
)
from deeptutor.multi_user import identity
from deeptutor.multi_user.models import CurrentUser
from deeptutor.multi_user.paths import scope_for_user, user_context
from deeptutor.partners.channels.manager import ChannelManager
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.services.cli_apps.installer import install_app, uninstall_app
from deeptutor.services.cli_apps.provider import authorized_apps
from deeptutor.services.cli_apps.runner import run_app
from deeptutor.services.cli_apps.state import InstalledApp
from deeptutor.services.github_source.sync import sync_source as github_sync_source
from deeptutor.services.github_source.sync_service import GitHubSourceSyncService
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager
from deeptutor.services.rag.factory import get_pipeline
from deeptutor.services.rag.service import RAGService
from deeptutor.services.sandbox.service import SandboxService, exec_capability_available
from deeptutor.services.sandbox.spec import ExecRequest, IsolationLevel
from deeptutor.services.skill.hub import CommandProvider, get_hub_provider, install_from_hub
from deeptutor.services.web_source.scheduler import WebSourceSyncScheduler
from deeptutor.services.web_source.sync import sync_source as web_sync_source
from deeptutor.tools.builtin import (
    GeoGebraAnalysisTool,
    GithubTool,
    PaperSearchToolWrapper,
    WebFetchTool,
    WebSearchTool,
    ZoteroSearchToolWrapper,
)
from deeptutor.tools.exec_tool import ExecTool
from deeptutor.tools.github_query import run_github_query
from deeptutor.tools.media_gen_tool import ImagegenTool, VideogenTool
from tests.multi_user.test_r2_documents import students  # noqa: F401


def _student_and_admin(students_fixture):
    student = students_fixture[0]
    identity.save_user("op_t04", "hash", role="admin")
    name, rec = next((n, r) for n, r in identity.load_users().items() if n == "op_t04")
    admin = CurrentUser(
        rec["id"], name, "admin", scope_for_user(rec["id"], is_admin=True), generation=rec["generation"]
    )
    return student, admin


def test_t04_http_layer_blocks_all_extension_routes_for_student_and_admin(students):
    student, admin = _student_and_admin(students)
    app = FastAPI()
    app.include_router(skills_router.router, prefix="/api/skills")
    app.include_router(partners_router.router, prefix="/api/partners")
    app.include_router(knowledge_router.router, prefix="/api")
    app.include_router(mn4_router.router, prefix="/api/marginnote4")
    app.include_router(render_storage_router.router, prefix="/api/render-storage")
    app.include_router(plugins.router, prefix="/api/plugins")
    app.include_router(mcp_settings.router, prefix="/api/space/mcp")
    app.include_router(space_cli_apps.router, prefix="/api/space/cli-apps")
    app.include_router(space_mcp.router, prefix="/api/mcp")

    # Bypass auth DI only where a route uses Depends(require_auth/admin) so we verify
    # that require_extensions rejects BOTH ordinary students AND admins.
    app.dependency_overrides[mn4_router.require_auth] = lambda: None
    app.dependency_overrides[render_storage_router.require_auth] = lambda: None
    app.dependency_overrides[partners_router.require_admin] = lambda: None

    checks = [
        ("GET", "/api/skills/hub/catalog", None),
        ("GET", "/api/skills/hub/detail?slug=demo", None),
        ("POST", "/api/skills/install", {"ref": "eduhub:demo"}),
        ("POST", "/api/skills/create", {"name": "s1"}),
        ("PUT", "/api/skills/s1", {"description": "x"}),
        ("DELETE", "/api/skills/s1", None),
        ("POST", "/api/skills/tags/create", {"name": "t1"}),
        ("PUT", "/api/skills/tags/t1", {"rename_to": "t2"}),
        ("DELETE", "/api/skills/tags/t1", None),
        ("POST", "/api/partners/p1/channels/weixin/qr", None),
        ("GET", "/api/partners/p1/channels/weixin/qr/s1", None),
        ("POST", "/api/partners/p1/channels/reload", None),
        ("POST", "/api/partners/p1/channel-onboarding/start", {"channel": "feishu"}),
        ("GET", "/api/partners/p1/channel-onboarding/s1", None),
        ("DELETE", "/api/partners/p1/channel-onboarding/s1", None),
        ("POST", "/api/partners/p1/channel-onboarding/s1/apply", None),
        ("POST", "/api/knowledge-bases/kb1/github-source", {"repo": "a/b"}),
        ("GET", "/api/knowledge-bases/kb1/github-sources", None),
        ("DELETE", "/api/knowledge-bases/kb1/github-source/s1", None),
        ("POST", "/api/knowledge-bases/kb1/sync-github", None),
        ("POST", "/api/knowledge-bases/kb1/web-source", {"url": "https://example.com"}),
        ("GET", "/api/knowledge-bases/kb1/web-sources", None),
        ("DELETE", "/api/knowledge-bases/kb1/web-source/s1", None),
        ("GET", "/api/knowledge-bases/kb1/web-source-sync", None),
        ("GET", "/api/knowledge-bases/kb1/web-source/s1/pairings", None),
        ("PUT", "/api/knowledge-bases/kb1/web-source/s1/schedule", {"auto_sync_enabled": True}),
        ("POST", "/api/knowledge-bases/kb1/web-source/s1/cancel", None),
        ("POST", "/api/knowledge-bases/kb1/web-source/s1/retry", None),
        ("POST", "/api/knowledge-bases/kb1/sync-web", None),
        ("POST", "/api/marginnote4/pair", {"device_name": "ipad"}),
        ("POST", "/api/marginnote4/sync", {"objects": []}),
        ("POST", "/api/marginnote4/heartbeat", None),
        ("POST", "/api/render-storage/w1/i1/reveal", None),
        ("POST", "/api/render-storage/w1/i1/reveal-generated-output", None),
        ("GET", "/api/plugins/list", None),
        ("GET", "/api/space/mcp", None),
        ("GET", "/api/mcp/servers", None),
        ("GET", "/api/space/cli-apps/apps", None),
    ]

    with TestClient(app) as client:
        for actor in (student, admin):
            with user_context(actor):
                for method, path, body in checks:
                    resp = client.request(method, path, json=body)
                    assert resp.status_code == 403, f"{actor.role} {method} {path} -> {resp.status_code}: {resp.text}"
                    assert resp.json()["detail"] == "Campus extensions disabled"

                # Partner external IM channels rejected via _validate_channels_payload,
                # while empty channels dict ({}) stays allowed for local Web Partner.
                with pytest.raises(Exception) as exc_info:
                    partners_router._validate_channels_payload({"telegram": {"enabled": True, "token": "t"}})
                assert getattr(exc_info.value, "status_code", None) == 403
                partners_router._validate_channels_payload({})
                knowledge_router._assert_provider_ready("llamaindex")
                with pytest.raises(Exception) as rag_exc:
                    knowledge_router._assert_provider_ready("lightrag")
                assert getattr(rag_exc.value, "status_code", None) == 403


@pytest.mark.asyncio
async def test_t04_runtime_and_direct_service_layer_refusal_and_restart_safety(students, tmp_path):
    student, admin = _student_and_admin(students)

    for actor in (student, admin):
        with user_context(actor):
            # 1. Skills Hub & CommandProvider
            with pytest.raises(PermissionError, match="campus mode"):
                CommandProvider("cmd", fetch_cmd="echo {slug}")
            with pytest.raises(PermissionError, match="campus mode"):
                get_hub_provider("eduhub")
            with pytest.raises(PermissionError, match="campus mode"):
                install_from_hub("eduhub:demo", service=object())  # type: ignore[arg-type]

            # 2. ExecTool / SandboxService / CLI Apps
            with pytest.raises(PermissionError, match="campus mode"):
                await ExecTool().execute(code="print(1)", language="python")
            sandbox = SandboxService()
            assert await sandbox.isolation_level() is IsolationLevel.OFF
            assert exec_capability_available() is False
            with pytest.raises(PermissionError, match="campus mode"):
                await sandbox.run(ExecRequest(command="echo hi"), user_id=actor.id)
            with pytest.raises(PermissionError, match="campus mode"):
                await install_app(object())  # type: ignore[arg-type]
            with pytest.raises(PermissionError, match="campus mode"):
                await uninstall_app("demo")
            fake_app = InstalledApp(
                id="demo",
                entry_point="demo",
                runtime="python",
                kind="pip",
                target="demo",
                pin="",
                abi="",
                installed_at="2026-01-01T00:00:00Z",
            )
            with pytest.raises(PermissionError, match="campus mode"):
                await run_app(fake_app, ["hi"], user_id=actor.id)
            access = authorized_apps(owner_id=actor.id)
            assert access.apps == () and access.blocked_reason == "cli_apps.blocked_campus"

            # 3. External IM channels on startup/persisted config & restart recovery
            pm = PartnerManager()
            cfg = PartnerConfig(
                name="P",
                owner_id=actor.id,
                channels={"telegram": {"enabled": True, "token": "x"}, "feishu": {"enabled": True}},
            )
            assert pm._build_channel_manager(cfg, None, partner_id="p1") is None
            await ChannelManager.start_all(object())  # type: ignore[arg-type]

            # 4. KB Web / GitHub remote sync & background schedulers on restart
            ws_sched = WebSourceSyncScheduler()
            await ws_sched.start()
            assert ws_sched._running is False
            with pytest.raises(PermissionError, match="campus mode"):
                await ws_sched.retry(actor.id, "kb1", "s1")
            with pytest.raises(PermissionError, match="campus mode"):
                await web_sync_source("kb1", {"id": "s1", "url": "https://example.com"}, base_dir=str(tmp_path))

            gh_svc = GitHubSourceSyncService(base_dir=str(tmp_path), owner=actor)
            await gh_svc.start()
            assert gh_svc._running is False
            with pytest.raises(PermissionError, match="campus mode"):
                await github_sync_source("kb1", {"id": "s1", "repo": "a/b"}, base_dir=str(tmp_path))
            with pytest.raises(PermissionError, match="campus mode"):
                await run_github_query(query_type="repo", target="a/b")

            # 5. Built-in external network / media tools (both ToolRegistry and direct execute)
            tools = ToolRegistry()
            for name in ("exec", "web_search", "paper_search", "zotero_search", "imagegen", "videogen", "geogebra_analysis", "mcp"):
                with pytest.raises(PermissionError):
                    await tools.execute(name, enabled=True, is_admin=True)
            for tool in (
                WebSearchTool(),
                PaperSearchToolWrapper(),
                ZoteroSearchToolWrapper(),
                GeoGebraAnalysisTool(),
                WebFetchTool(),
                GithubTool(),
                ImagegenTool(),
                VideogenTool(),
            ):
                with pytest.raises(PermissionError, match="campus mode"):
                    await tool.execute()

            # 6. Extended RAG providers blocked (LlamaIndex remains available)
            for ext_provider in ("lightrag", "graphrag", "pageindex", "pageindex-oss", "ima", "weknora", "kiwix", "lightrag-server"):
                with pytest.raises(PermissionError):
                    get_pipeline(ext_provider, kb_base_dir=str(tmp_path))
                with pytest.raises(PermissionError):
                    RAGService(kb_base_dir=str(tmp_path), provider=ext_provider)._resolve_provider("kb1")
