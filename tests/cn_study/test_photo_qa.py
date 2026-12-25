import base64
from io import BytesIO
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from deeptutor.api.routers import practice
from deeptutor.services.cn_study import photo_qa
from tests.cn_study.test_home_chat import store, linked_books  # noqa: F401


class Vision:
    origin = "http://testserver"

    def __init__(self):
        self.prompts = []

    def __call__(self, prompt, picture):
        self.prompts.append(prompt)
        assert picture["mimeType"] == "image/jpeg"
        assert base64.b64decode(picture["base64"]).startswith(b"\xff\xd8\xff")
        return "链式法则" if "仅提取图中" in prompt else "测试解答 [1]"


@pytest.fixture
def qa(monkeypatch, store, linked_books):
    model = Vision()
    monkeypatch.setattr(photo_qa, "provider", model)
    monkeypatch.setattr(practice, "_doubts", lambda response: store)
    monkeypatch.setattr(practice, "get_current_user", lambda: SimpleNamespace(id="local-admin"))
    app = FastAPI()
    app.include_router(practice.router)
    buf = BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, format="PNG")
    with TestClient(app, base_url="http://testserver/cn/v1/courses/first/") as c:
        c.headers.update({"origin": model.origin, "x-study-photo":"confirmed"})
        yield c, model, dict(image=base64.b64encode(buf.getvalue()).decode(), book="", question="")


def test_general_never_opens_books(qa, linked_books):
    c, model, data = qa
    response = c.post("photo-question", json=data)
    assert response.status_code == 200
    assert response.json()["mode"] == "general" and not response.json()["refs"]
    assert not linked_books and len(model.prompts) == 1


def test_bound_uses_image_and_entire_selected_edition(qa, linked_books):
    c, model, data = qa
    response = c.post("photo-question", json={**data, "book": "a1"})
    assert response.status_code == 200
    result = response.json()
    assert result["mode"] == "textbook"
    assert result["refs"][0]["page"] == 2 and "外层导数" in model.prompts[-1]
    assert "蓝色" not in model.prompts[-1] and set(linked_books) == {"bookA.md"}
    assert len(model.prompts) == 2


@pytest.mark.parametrize("book", ["foreign","deleted"])
def test_unavailable_binding_never_falls_back(qa,book):
    c, model, data = qa
    assert c.post("photo-question", json={**data, "book": book}).status_code == 409
    assert not model.prompts


def test_photo_miss_is_explicit(qa, monkeypatch):
    c, model, data = qa
    monkeypatch.setattr(photo_qa.lesson_agents, "search", lambda *_: [])
    r = c.post("photo-question", json={**data, "book":"b"})
    assert r.json()["mode"] == "miss" and len(model.prompts) == 1


def test_only_local_consent_and_clean_image(qa):
    c, model, data = qa
    assert c.post("photo-question",json=data, headers={"origin":"http://other"}).status_code == 403
    assert c.post("photo-question",json=data, headers={"x-study-photo":""}).status_code == 403
    assert c.post("photo-question",json={**data,"model":"extra"}).status_code == 400
    assert c.post("photo-question",json={**data,"image":"MTIz"}).status_code == 415
    assert c.post("photo-question",json={**data,"image":"X"*3_000_000}).status_code == 413
    assert not model.prompts


@pytest.mark.parametrize("answer", ["教材未说明", "引用不存在的编号 [9]", "NO_MATCH"])
def test_no_unsupported_textbook_answer(qa,monkeypatch,answer):
    c, model, data = qa
    monkeypatch.setattr(Vision, "__call__", lambda self, prompt, picture:
                        "链式法则" if "仅提取图中" in prompt else answer)
    result = c.post("photo-question",json={**data,"book":"a1"}).json()
    assert result["mode"] == "miss" and result["refs"] == []
    assert answer not in result["answer"]
