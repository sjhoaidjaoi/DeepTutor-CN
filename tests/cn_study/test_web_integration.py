"""Cross-course and identity tests for the read-only learning overview."""
from dataclasses import replace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import practice
from deeptutor.services.path_service import PathService


def test_same_named_courses_and_identical_request_in_different_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "0")
    paths = PathService(tmp_path)
    monkeypatch.setattr(practice, "get_path_service", lambda: paths)
    initial = practice.get_current_user()
    user = replace(initial, id="student-1")
    monkeypatch.setattr(practice, "get_current_user", lambda: user)
    workspace = "w1"
    monkeypatch.setattr(practice, "current_workspace_id", lambda: workspace)
    app = FastAPI()
    app.include_router(practice.router)
    request = dict(request_id=str(uuid4()), course="数据结构", term="春", question="队列为空吗")
    with TestClient(app, base_url="http://testserver/cn/v1/") as api:
        assert api.get("courses/missing/progress").status_code == 404
        assert not (paths.get_user_root() / "cn_study.db").exists()
        api.post("doubts", json=request).raise_for_status()
        spring = api.get("courses").json()["courses"][0]["id"]
        fall = api.post("courses", json=dict(action="create", course="数据结构", term="秋")).json()["id"]
        assert spring != fall
        base = f"courses/{spring}/"
        plan = dict(action="plan", minutes=3, focus=["pop"], request_id=str(uuid4()))
        preview = api.post(base + "training", json=plan).json()
        saved = api.post(base + "training", json=plan | dict(action="save",
                         request_id=str(uuid4()), preview_id=preview["preview_id"])).json()
        assert saved["saved"] == ["pop"]
        summary = api.get(base + "progress").json()
        assert summary["queue"]["remaining"] == summary["open_questions"] == 1
        autumn = api.get(f"courses/{fall}/progress").json()
        assert autumn["queue"] is None and not autumn["open_questions"]
        for identity, workspace in [("student-2", "w1"), ("student-1", "w2")]:
            user = replace(initial, id=identity)
            assert api.get(base + "progress").status_code == 404
            assert api.get("doubts").json() == []
            api.post("doubts", json=request).raise_for_status()
            item, = api.get("courses").json()["courses"]
            assert item["id"] not in (spring, fall)
            assert api.get(f"courses/{item['id']}/progress").json()["queue"] is None
            assert api.post(f"courses/{item['id']}/training", json=plan | dict(action="save",
                            preview_id=preview["preview_id"])).status_code == 409
        user, workspace = replace(initial, id="student-1"), "w1"
        assert api.get(base + "progress").json() == summary

