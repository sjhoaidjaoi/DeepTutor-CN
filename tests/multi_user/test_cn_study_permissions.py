"""End-to-end route dependencies using temporary signed identities and real leases."""
from dataclasses import replace
import secrets
from uuid import uuid4

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth as gate, practice
from deeptutor.multi_user import identity, revocation, session_revocation
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.services import auth
from deeptutor.services.cn_study.store import DoubtStore
from deeptutor.services.workspace import ContentWorkspaceService
from deeptutor.services.workspace.activity import WorkspaceActivityMiddleware
from scripts import campus_backup, campus_restore


def test_auth_dependency_workspace_revocation_and_recreation(mu_isolated_root, monkeypatch, make_user):
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "0")
    monkeypatch.setattr(gate, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "AUTH_SECRET", secrets.token_hex(32))
    identity.save_user("operator", "fixture", role="admin")
    alice = identity.save_user("alice", "fixture", role="user")
    identity.save_user("bob", "fixture", role="user")
    user = replace(make_user(alice["id"]), generation=alice["generation"], username="alice")
    ctx = set_current_user(user)
    try:
        ws = ContentWorkspaceService().create_workspace("Study")["workspace_id"]
    finally:
        reset_current_user(ctx)

    app = FastAPI()
    app.add_middleware(WorkspaceActivityMiddleware)
    app.include_router(practice.router, dependencies=[Depends(gate.require_auth)])
    a = auth.create_token("alice", "user")
    def headers(token):
        return {"Authorization": "Bearer " + token}

    first = headers(a)
    second = headers(auth.create_token("bob", "user"))
    data = dict(course="算法", term="秋", request_id=uuid4().hex, question="private note")
    with TestClient(app, base_url="http://testserver/cn/v1/") as api:
        assert api.get("doubts").status_code == 401
        api.post("doubts", headers=first, json=data).raise_for_status()
        cid = api.get("courses", headers=first).json()["courses"][0]["id"]
        path = f"courses/{cid}/progress"
        assert api.get(path, headers=first).json()["open_questions"] == 1
        assert api.get(path, headers=second).status_code == 404
        assert api.get("doubts", headers=second).json() == []
        assert api.get("doubts", headers=second, params={"dt_workspace": ws}).status_code == 404
        private = first | {"X-DeepTutor-Workspace": ws}
        assert api.get(path, headers=private).status_code == 404
        team = f"courses/{cid}/team"
        brief = dict(question="请对比两份教材", minutes=10)
        response = api.post(team, headers=first, json=brief)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert response.json()["branches"][0]["status"] == "missing"
        records = api.get(team + "/history", headers=first)
        assert records.status_code == 200 and len(records.json()) == 1
        assert records.headers["cache-control"] == "private, no-store"
        assert api.get(team + "/history", headers=second).status_code == 404
        assert api.get(team + "/history", headers=private).status_code == 404
        assert api.post(team, headers=second, json=brief).status_code == 404
        assert api.post(team, headers=private, json=brief).status_code == 404
        assert api.post(team, headers=first, json=brief | {"cloud": True}).status_code == 422
        assert api.post(team, headers=first, json=brief | {"use_model": True}).status_code == 403
        assert api.post(team, headers=first, json=brief | {"others": [cid]}).status_code == 422
        agents = f"courses/{cid}/agents"
        req = dict(action="create", text="安排栈复习计划", request_id=uuid4().hex)
        assert api.get(agents, headers=first).json() is None
        assert api.post(agents, headers=first, json=req | {"tools": ["exec"]}).status_code == 422
        created = api.post(agents, headers=first, json=req)
        assert created.headers["cache-control"] == "private, no-store"
        assert api.post(agents, headers=first, json=req).json() == created.json()
        assert api.get(agents, headers=second).status_code == 404
        assert api.post(agents, headers=private, json=req).status_code == 404
        step = dict(action="advance", request_id=uuid4().hex, id=created.json()["id"], revision=1)
        assert api.post(agents, headers=first, json=step).json()["log"][0]["agent"] == "planner"
        assert api.post(agents, headers=first, json=step | {"request_id": uuid4().hex}).status_code == 409
        assert api.get("doubts?dt_workspace=other", headers=private).status_code == 400
        api.post("doubts", headers=private, json=data | {"question": "workspace note"}).raise_for_status()
        assert api.get("doubts", headers=private).json()[0]["question"] == "workspace note"
        assert api.get("doubts", headers=first).json()[0]["question"] == "private note"
        session_revocation.revoke_session(auth.decode_token(a).jti, exp=9_999_999_999.0)
        assert api.get("doubts", headers=first).status_code == 401
        assert api.get(agents, headers=first).status_code == 401
        assert api.post(team, headers=first, json=brief).status_code == 401
        assert api.post(agents, headers=first, json=step).status_code == 401
        assert api.post("doubts", headers=private, json=data).status_code == 401
        current = headers(auth.create_token("alice", "user"))
        assert api.get(path, headers=current).status_code == 200
        assert identity.delete_user("alice")
        identity.save_user("alice", "fresh", role="user")
        assert api.get(path, headers=current).status_code == 401
        replacement = headers(auth.create_token("alice", "user"))
        assert api.get("doubts", headers=replacement).json() == []
        assert api.get(path, headers=replacement).status_code == 404
        assert api.get(agents, headers=replacement).status_code == 404


def test_scoped_restore_never_overwrites_other_owners(mu_isolated_root, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "0")
    identity.AUTH_DIR.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    revocation.initialize()
    identity.save_user("operator", "fixture", role="admin")
    data = mu_isolated_root / "data"
    students = [identity.save_user(name, "fixture", role="user") for name in ("alice", "bob")]
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    stores = [DoubtStore(data / "users" / row["id"] / "user", row["id"], row["generation"], "")
              for row in students]
    admin = DoubtStore(data / "user", "local-admin", None, "")
    for store in stores + [admin]:
        store.course_change("", 0, "create", {"course": "old", "term": ""})
    archive = campus_backup.build_backup(data, mu_isolated_root / "backups")
    for store in stores + [admin]:
        store.course_change("", 0, "create", {"course": "new", "term": ""})
    session_revocation.revoke_session("after-backup", exp=9_999_999_999.0)
    assert campus_restore.restore(archive, data, True, user_id=students[0]["id"]) == 0
    assert [len(x.catalog()) for x in stores + [admin]] == [1, 2, 2]
    assert session_revocation.is_session_revoked("after-backup")
    assert campus_restore.restore(archive, data, True) == 0
    assert [len(x.catalog()) for x in stores + [admin]] == [1, 1, 1]
    assert session_revocation.is_session_revoked("after-backup")
    assert DoubtStore(stores[0].path.parent, students[0]["id"], "recreated", "").catalog() == []
    with pytest.raises(SystemExit, match="not active"):
        campus_restore.restore(archive, data, True, user_id="unknown")
