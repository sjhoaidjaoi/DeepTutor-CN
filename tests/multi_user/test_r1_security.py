import asyncio
import secrets

import pytest
from fastapi import HTTPException
from jose import jwt

from deeptutor.api.routers import auth as router
from deeptutor.services import auth
from deeptutor.multi_user import identity, revocation
from deeptutor.core.errors import AccessError


@pytest.fixture(autouse=True)
def _isolate_usage_ledger(mu_isolated_root):
    """Exercise real per-account paths under the isolated home."""


@pytest.fixture
def account(mu_isolated_root, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setattr(router, "AUTH_ENABLED", True)
    identity.save_user("operator", "fixture")
    return identity.save_user("alice", "fixture")


def access(token):
    return asyncio.run(router.require_auth("Bearer " + token, None))


def test_generation(account):
    signed = auth.create_token("alice", "user")
    assert access(signed).user_id == account["id"]
    claims = jwt.decode(signed, auth.AUTH_SECRET, algorithms=["HS256"])
    del claims["uid"]
    legacy = jwt.encode(claims, auth.AUTH_SECRET, algorithm="HS256")
    assert identity.delete_user("alice")
    fresh = identity.save_user("alice", "fixture", role="admin")
    assert fresh["id"] != account["id"]
    assert access(auth.create_token("alice", "admin")).user_id == fresh["id"]
    for stale in [signed, legacy]:
        with pytest.raises(HTTPException):
            access(stale)


@pytest.mark.parametrize("bad", ["{", "[]", "null", '{"alice":42}', ""])
@pytest.mark.parametrize("store", ["users", "revoked"])
def test_storage(account, store, bad):
    signed = auth.create_token("alice", "user")
    target = identity.USERS_FILE if store == "users" else revocation.revoked_file()
    target.write_text(bad)
    with pytest.raises((HTTPException, AccessError)):
        access(signed)
    assert target.read_text() == bad


def test_delete_failure(account, monkeypatch):
    def fail(*args, **kwargs):
        raise PermissionError
    monkeypatch.setattr(revocation, "revoke", fail)
    with pytest.raises((PermissionError, AccessError)):
        identity.delete_user("alice")
    assert identity.load_users()["alice"]["id"] == account["id"]


def _offline_ledger(monkeypatch):
    """Model an admitted ledger in memory only. The real environment stays stopped."""
    import os
    import socket
    from deeptutor.services.llm import request_budget as budget

    class OfflineOS:
        def __getattr__(self, name):
            return getattr(os, name)

        def getenv(self, key, default=None):
            if key == "CAMPUS_MODEL_STOP":
                assert os.environ[key] == "1"
                return "0"
            return os.getenv(key, default)

    def deny(*args, **kwargs):
        pytest.fail("Offline budget test attempted network access")

    monkeypatch.setenv("CAMPUS_MODEL_STOP", "1")
    original = socket.socket.connect

    def local_pair(sock, address):
        import sys
        caller = sys._getframe(1)
        if (caller.f_globals is vars(socket) and caller.f_code.co_name == "_fallback_socketpair"
                and address[0] in ("127.0.0.1", "::1")):
            return original(sock, address)
        deny()

    monkeypatch.setattr(socket.socket, "connect", local_pair)
    for method in ("connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, method, deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setattr(budget, "os", OfflineOS())


@pytest.fixture
def offline_ledger(monkeypatch):
    _offline_ledger(monkeypatch)


def test_shared_budget(account, monkeypatch, as_user, offline_ledger):
    from concurrent.futures import ThreadPoolExecutor
    from deeptutor.services.llm import request_budget as budget

    users = {"alice": account, "bob": identity.save_user("bob", "fixture")}
    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(
        enabled=True, global_max_calls=3,
    ))

    def attempt(name):
        with as_user(users[name]["id"], username=name):
            try:
                item = budget.reserve_request()
                budget.mark_request_sent(item.request_id)
                budget.update_request(item.request_id, status="success", finished=True)
                return 1
            except budget.ModelBudgetExceeded:
                return 0

    assert attempt("alice") == attempt("bob") == 1
    with ThreadPoolExecutor(6) as pool:
        accepted = sum(pool.map(attempt, ["alice", "bob"] * 5))
    assert accepted == 1
    assert attempt("bob") == 0


def test_revoke_first(account, monkeypatch):
    signed = auth.create_token("alice", "user")
    with monkeypatch.context() as m:
        def fail(*args):
            raise PermissionError
        m.setattr(identity, "publish", fail)
        with pytest.raises(AccessError):
            identity.delete_user("alice")
    assert identity.load_users()["alice"]["id"] == account["id"]
    with pytest.raises(HTTPException):
        access(signed)
    assert identity.delete_user("alice")
    assert not identity.delete_user("alice")


def test_concurrent_history(account):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda i: revocation.revoke("alice", user_id=str(i)), range(24)))
    for i in range(24):
        assert revocation.is_revoked("alice", str(i))
    assert not revocation.is_revoked("alice", account["id"])
    revocation.revoked_file().unlink()
    with pytest.raises(AccessError):
        revocation.is_revoked("alice")


@pytest.mark.parametrize("store", ["users", "revoked"])
def test_read_denied(account, monkeypatch, store):
    from pathlib import Path
    from unittest.mock import AsyncMock
    token = auth.create_token("alice")
    target = identity.USERS_FILE if store == "users" else revocation.revoked_file()
    original = Path.read_text

    def denied(path, *args, **kwargs):
        if path == target:
            raise PermissionError
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(HTTPException):
        access(token)
    ws = AsyncMock()
    ws.query_params = {"token": token}
    assert asyncio.run(router.ws_require_auth(ws)) is router.ws_auth_failed
    ws.close.assert_awaited_once_with(code=4001)


def test_campus_credentials(account, monkeypatch, as_user, offline_ledger):
    from deeptutor.multi_user.campus import active_user
    from deeptutor.services.llm import request_budget as budget

    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(enabled=True))
    signed = auth.create_token("alice")
    with pytest.raises(HTTPException):
        access(auth.create_token("unknown", user_id="unverified"))
    with as_user(account["id"], username="alice"):
        item = budget.reserve_request()
        identity.set_role("alice", "admin")
        with pytest.raises(HTTPException):
            access(signed)
        with pytest.raises(PermissionError):
            active_user()
        identity.delete_user("alice")
        with pytest.raises(PermissionError):
            budget.mark_request_sent(item.request_id)
        with pytest.raises(PermissionError):
            budget.reserve_request()


def test_atomic_failure(account, monkeypatch):
    import os
    old = os.replace
    revocation.initialize()
    def fail(src, dst):
        if dst == revocation.revoked_file():
            raise PermissionError
        old(src, dst)
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(AccessError):
        identity.delete_user("alice")
    assert identity.load_users()["alice"] == account
    assert revocation._read() == {}


def test_campus_preflight(mu_isolated_root, monkeypatch):
    from deeptutor.multi_user import campus
    from deeptutor.services import config

    monkeypatch.setenv("CAMPUS_ORIGIN", "https://campus.example")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(auth, "AUTH_ENABLED", False)
    with pytest.raises(RuntimeError):
        campus.validate()
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setattr(config, "load_auth_settings", lambda: dict(enabled=True, cookie_secure=True))
    monkeypatch.setattr(config, "load_system_settings", lambda: dict(backend_port=8001, frontend_port=3782))
    monkeypatch.setattr(config, "load_model_budget_settings", lambda: dict(
        enabled=True, precision="exact_network", global_max_calls=20))
    identity.SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(auth.AUTH_SECRET)
    identity.publish(identity.USERS_FILE, {})
    revocation.initialize()
    with pytest.raises(RuntimeError):
        campus.validate()
    identity.save_user("operator", auth.hash_password(secrets.token_hex(18)))
    campus.validate()
    with monkeypatch.context() as m:
        m.setenv("NO_PROXY", "127.0.0.1,localhost,[::1]")
        with pytest.raises(RuntimeError, match="proxy"):
            campus.validate()
    identity.USERS_FILE.write_text("{")
    with pytest.raises(AccessError):
        campus.validate()


def test_interrupt_and_restart(account, mu_isolated_root, monkeypatch):
    import os
    import subprocess
    import sys
    signed = auth.create_token("alice")
    env = dict(os.environ, DEEPTUTOR_HOME=str(mu_isolated_root))
    script = """
import os
from deeptutor.multi_user import identity
assert str(identity.PROJECT_ROOT) == os.environ["DEEPTUTOR_HOME"]
identity.load_users()
identity.publish = lambda *a: os._exit(73)
identity.delete_user("alice")
"""
    assert subprocess.run([sys.executable, "-c", script], env=env).returncode == 73
    assert identity.load_users()["alice"]["id"] == account["id"]
    with pytest.raises(HTTPException):
        access(signed)
    assert identity.delete_user("alice")
    identity.save_user("alice", "fixture")
    with pytest.raises(HTTPException):
        access(signed)


def test_process_budget(account, mu_isolated_root, offline_ledger):
    import os
    import subprocess
    import sys
    identity.save_user("bob", "fixture")
    revocation.initialize()
    import inspect
    code = "import pytest\n" + inspect.getsource(_offline_ledger) + """
import sys
_offline_ledger(pytest.MonkeyPatch())
from deeptutor.multi_user import identity, context
from deeptutor.services.auth import TokenPayload
from deeptutor.services.llm import request_budget as b
name = sys.argv[1]
uid = identity.load_users()[name]["id"]
context.set_current_user(context.user_from_token_payload(TokenPayload(name, "user", uid)))
b.load_budget_config = lambda: b.BudgetConfig(enabled=True, global_max_calls=1)
try:
    item = b.reserve_request()
    b.mark_request_sent(item.request_id)
except b.ModelBudgetExceeded:
    sys.exit(42)
"""
    env = dict(os.environ, DEEPTUTOR_HOME=str(mu_isolated_root), DEEPTUTOR_CAMPUS="1")
    def launch(name):
        return subprocess.Popen([sys.executable, "-c", code, name], env=env)
    children = [launch(name) for name in ("alice", "bob")]
    assert sorted(child.wait(timeout=90) for child in children) == [0, 42]
    assert launch("bob").wait(timeout=90) == 42


def test_disable_reactivate_and_history(account, monkeypatch):
    signed = auth.create_token("alice")
    users = identity.load_users()
    users["alice"]["disabled"] = True
    identity._write_users(users)
    with pytest.raises(HTTPException):
        access(signed)
    users["alice"]["disabled"] = False
    identity._write_users(users)
    with pytest.raises(HTTPException):
        access(signed)
    assert access(auth.create_token("alice")).user_id == account["id"]
    identity.delete_user("alice")
    identity._write_users(users)
    with pytest.raises(HTTPException):
        access(signed)


def test_corrupt_ledger_and_stop(account, monkeypatch, as_user):
    import sqlite3
    from deeptutor.services.llm import request_budget as budget

    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(enabled=True))
    with as_user(account["id"], username="alice"):
        monkeypatch.setenv("CAMPUS_MODEL_STOP", "1")
        with pytest.raises(budget.ModelBudgetReservationError):
            budget.reserve_request()
        _offline_ledger(monkeypatch)
        budget.budget_path().write_bytes(b"damaged")
        with pytest.raises(sqlite3.DatabaseError):
            budget.reserve_request()


def test_campus_tools(account, monkeypatch, as_user):
    from deeptutor.runtime.registry.tool_registry import ToolRegistry

    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    with as_user(account["id"], username="alice"):
        for name in ("exec", "web_fetch", "read_file", "web_search", "imagegen"):
            with pytest.raises(PermissionError):
                asyncio.run(ToolRegistry().execute(name))


def test_campus_transport(account, monkeypatch, as_user, offline_ledger):
    import httpx
    from deeptutor.services.llm import request_budget as budget

    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(
        enabled=True, global_max_calls=1))
    sent = []

    async def receive(req):
        import json
        sent.append(json.loads(req.content)["max_tokens"])
        return httpx.Response(200, json={"ok": True})

    async def run():
        ctx = budget.build_model_call_context()
        token = budget._current_context.set(ctx)
        try:
            transport = budget.GovernedAsyncTransport(httpx.MockTransport(receive))
            async with httpx.AsyncClient(transport=transport) as client:
                url = "http://127.0.0.1/v1/chat/completions"
                assert (await client.post(url, json={"max_tokens": 8192})).is_success
                with pytest.raises(budget.ModelBudgetExceeded):
                    await client.post(url, json={})
        finally:
            budget._current_context.reset(token)

    with as_user(account["id"], username="alice"):
        asyncio.run(run())
        assert sent == [4096]
        assert budget.request_records_readonly()
    bob = identity.save_user("bob", "fixture")
    with as_user(bob["id"], username="bob"):
        assert not budget.request_records_readonly()


def test_offline_concurrency_and_cancel(account, monkeypatch, as_user, offline_ledger):
    from deeptutor.services.llm import request_budget as budget

    users = [account] + [identity.save_user("peer" + str(i), "fixture") for i in range(4)]
    revocation.initialize()
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(
        enabled=True, global_max_calls=100))
    for i, user in enumerate(users):
        with as_user(user["id"], username="alice" if not i else "peer" + str(i-1)):
            if i < 4:
                first = budget.reserve_request()
                second = budget.reserve_request()
                if i == 0:
                    sent, pending = first.request_id, second.request_id
                    budget.mark_request_sent(sent)
            with pytest.raises(budget.ModelBudgetExceeded):
                budget.reserve_request()
    with as_user(account["id"], username="alice"):
        identity.set_disabled("alice", True)
        with pytest.raises(PermissionError):
            budget.mark_request_sent(pending)
        budget.cancel_request(pending)
        budget.cancel_request(sent, sent=True)
    identity.set_disabled("alice", False)
    with as_user(account["id"], username="alice"):
        rows = {r["request_id"]: r for r in budget.request_records_readonly()}
        assert rows[sent]["status"] == "cancelled_after_send"
        assert rows[pending]["status"] == "cancelled_before_send"
        assert rows[sent]["owner_id"] == rows[pending]["owner_id"] == account["id"]
        assert rows[sent]["sent_at"] and rows[pending]["sent_at"] is None
        # Six other reservations + one sent request. Only the unsent slot returns.
        monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(
            enabled=True, global_max_calls=7))
        with pytest.raises(budget.ModelBudgetExceeded):
            budget.reserve_request()
        monkeypatch.setattr(budget, "load_budget_config", lambda: budget.BudgetConfig(
            enabled=True, global_max_calls=8))
        assert budget.reserve_request().request_id
