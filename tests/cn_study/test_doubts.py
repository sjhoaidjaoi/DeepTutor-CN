from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import practice
from deeptutor.services.cn_study.store import DoubtStore
from deeptutor.services.path_service import PathService

URL = "/practice/cn/v1/doubts"


def new(**changes):
    return dict(request_id=str(uuid4()), course="数据结构", term="秋", question="为什么 hi=mid？",
                source="讲义 p.8") | changes


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "0")
    monkeypatch.setattr(practice, "get_path_service", lambda: PathService(tmp_path))
    app = FastAPI()
    app.include_router(practice.router, prefix="/practice")
    with TestClient(app) as client:
        yield client


def test_read_only_and_disabled(api, tmp_path, monkeypatch):
    assert api.get(URL).json() == []
    assert not (tmp_path / "user").exists()
    monkeypatch.delenv("DEEPTUTOR_CN_STUDY")
    assert api.get(URL).status_code == 404
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    assert api.post(URL, json=new()).status_code == 404
    assert not (tmp_path / "user").exists()


def test_retry_conflict_reopen_and_delete(api):
    data = new()
    record = api.post(URL, json=data).json()
    assert api.post(URL, json=data).json() == record
    assert api.post(URL, json=data | {"question": "changed"}).status_code == 409
    target = URL + "/" + record["id"]
    action = dict(request_id=str(uuid4()), action="resolve", base_revision=1)
    assert api.post(target, json=action).status_code == 200
    assert api.post(target, json=action).status_code == 200
    response = api.get(URL)
    assert "no-store" in response.headers["cache-control"]
    row, = response.json()
    assert (row["resolved"], row["revision"], row["source"]) == (1, 2, "讲义 p.8")
    assert api.post(target, json=action | {"request_id": str(uuid4())}).status_code == 409
    for step, revision in [("reopen", 2), ("delete", 3)]:
        req = dict(request_id=str(uuid4()), action=step, base_revision=revision)
        assert api.post(target, json=req).status_code == 200
        assert api.post(target, json=req).status_code == 200
    assert api.post(URL, json=data).json() == record
    assert not api.get(URL).json()


@pytest.mark.parametrize("changes", [{"course": "  "}, {"question": " "}, {"owner": "other"},
                                     {"question": "x" * 1201}, {"resolved": 1}])
def test_invalid_input(api, changes):
    assert api.post(URL, json=new(**changes)).status_code == 422


def test_concurrent_scope_and_restart(tmp_path):
    paths = PathService(tmp_path)
    root = paths.get_user_root()
    store = DoubtStore(root, "alice", "1", "w1")
    data = new()
    uid = data.pop("request_id")
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(lambda _: store.save(uid, data), range(8)))
    assert len(ids) == 1
    assert len(DoubtStore(root, "alice", "1", "w1").list_all()) == 1
    for scope in [("bob", "1", "w1"), ("alice", "2", "w1"), ("alice", "1", "w2")]:
        other = DoubtStore(root, *scope)
        assert other.list_all() == []
        with pytest.raises(LookupError):
            other.save(str(uuid4()), {"action": "delete", "base_revision": 1}, next(iter(ids)))
    assert len(store.list_all()) == 1
    assert paths.resolve_public_output_path(store.path) is None


def test_router_rechecks_identity_and_workspace(api, monkeypatch):
    from dataclasses import replace

    user = practice.get_current_user()
    record_id = api.post(URL, json=new()).json()["id"]
    for identity, workspace in [(replace(user, id="another"), ""),
                                (replace(user, generation="next"), ""),
                                (user, "other-workspace")]:
        monkeypatch.setattr(practice, "get_current_user", lambda u=identity: u)
        monkeypatch.setattr(practice, "current_workspace_id", lambda w=workspace: w)
        assert api.get(URL).json() == []
        assert api.post(f"{URL}/{record_id}", json={
            "action": "delete", "base_revision": 1, "request_id": str(uuid4())
        }).status_code == 404
    monkeypatch.setattr(practice, "get_current_user", lambda: user)
    monkeypatch.setattr(practice, "current_workspace_id", lambda: "")
    assert api.get(URL).json()[0]["id"] == record_id
