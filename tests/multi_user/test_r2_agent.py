"""Exercise the actual turn, SQLite, tool registry and workspace file tools offline."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from deeptutor.api.utils.task_id_manager import TaskIDManager
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.multi_user import identity, revocation
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.execution import checkpoint
from deeptutor.multi_user.paths import user_context
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.services.session import TurnRuntimeManager, get_session_store
from deeptutor.tools.file_tools import ReadFileTool, WriteFileTool


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disable", "delete", "reset", "demote", "restart"])
async def test_tool_chain(mu_isolated_root, monkeypatch, change):
    revocation.initialize()
    uid = identity.save_user("operator", "fixture")["id"]
    identity.save_user("backup", "fixture")
    identity.set_role("backup", "admin")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    user = job_identity(uid)
    tools = ToolRegistry()
    tools.register(ReadFileTool())
    tools.register(WriteFileTool())
    path = mu_isolated_root / "private"
    path.write_text("marker")
    scope = dict(_workspace_dir=str(mu_isolated_root), _allowed_dir=str(mu_isolated_root))
    entered, release, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def local(request):
        calls.append(request.url.path)
        return httpx.Response(200, text="local")

    async def request():
        checkpoint()
        async with httpx.AsyncClient(transport=httpx.MockTransport(local)) as client:
            response = await client.get("http://127.0.0.1/fixture")
        return ToolResult(content=response.text)

    async def long_running():
        entered.set()
        try:
            await release.wait()
        finally:
            stopped.set()
        return ToolResult(content="stale private result")

    tools.register(SimpleNamespace(name="fixture_http", execute=request))
    tools.register(SimpleNamespace(name="fixture_wait", execute=long_running))

    class Chain:
        async def execute(self, context):
            from deeptutor.multi_user.execution import sensitive_io

            assert not (await tools.execute("read_file", path="private", **scope)).success
            assert not (await tools.execute("write_file", path="before", content="ok", **scope)).success
            assert not (mu_isolated_root / "before").exists()
            # Exercise permitted task persistence separately from the disabled tools.
            with sensitive_io():
                assert path.read_text() == "marker"
                (mu_isolated_root / "before").write_text("ok")
            assert (await tools.execute("fixture_http")).content == "local"
            await tools.execute("fixture_wait")
            with sensitive_io():
                (mu_isolated_root / "after").write_text("leak")
            await tools.execute("write_file", path="after", content="leak", **scope)
            await tools.execute("fixture_http")
            yield None

    with user_context(user):
        manager = TaskIDManager.get_instance()
        task_id = manager.generate_task_id("agent", "private")
        store = get_session_store()
        if change == "delete":
            transition = store.transition_turn

            async def slow_transition(turn_id, status, **kwargs):
                if status == "cancelled":
                    # Exercise a cancellation write spanning a watcher tick.
                    await asyncio.sleep(1.2)
                return await transition(turn_id, status, **kwargs)

            monkeypatch.setattr(store, "transition_turn", slow_transition)
        runtime = TurnRuntimeManager(store, turn_engine=Chain())
        session, turn = await runtime.start_turn({"content": "local chain", "language": "en"})
        try:
            await asyncio.wait_for(entered.wait(), 15)
            assert (mu_isolated_root / "before").read_text() == "ok"
            snapshot = runtime._executions[turn["id"]].task
            if change == "delete":
                assert identity.delete_user("operator")
            elif change == "demote":
                assert identity.set_role("operator", "user")
            elif change == "disable":
                assert identity.set_disabled("operator", True)
            else:
                identity.set_password("operator", "different")
            if change != "disable":
                release.set()
            await asyncio.wait_for(stopped.wait(), 5)
            await asyncio.wait_for(asyncio.gather(snapshot, return_exceptions=True), 5)
            assert (await store.get_turn(turn["id"]))["status"] == "cancelled"
            assert not (mu_isolated_root / "after").exists()
            assert calls == ["/fixture"]
            with pytest.raises(PermissionError):
                manager.get_task_metadata(task_id)
            with pytest.raises(PermissionError):
                await anext(runtime.subscribe_turn(turn["id"]))
            if change == "restart":
                await runtime.close()
                runtime = TurnRuntimeManager(store, turn_engine=Chain())
                with pytest.raises(PermissionError):
                    await runtime.start_turn({"session_id": session["id"], "content": "stale"})
                assert not await runtime.has_live_executions()
            assert "stale private result" not in str(await store.get_turn_events(turn["id"]))
        finally:
            await runtime.close()


@pytest.mark.asyncio
async def test_in_flight_tool_cannot_commit(mu_isolated_root, monkeypatch):
    from deeptutor.multi_user.execution import Execution, bind_execution

    revocation.initialize()
    actor = job_identity(identity.save_user("alice", "fixture")["id"])
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    scope = dict(_workspace_dir=str(mu_isolated_root), _allowed_dir=str(mu_isolated_root))
    with user_context(actor), bind_execution(Execution(actor)):
        store = get_session_store()
        session = await store.create_session()
        identity.set_password("alice", "new")
        assert not (await WriteFileTool().execute(path="late", content="late", **scope)).success
        assert not (mu_isolated_root / "late").exists()
        with pytest.raises(PermissionError):
            await store.add_message(session["id"], "assistant", "late")
