"""Offline public directory checks using synthetic paths, never real question contents."""
from datetime import date
from io import BytesIO
import json
import threading
from urllib.parse import unquote

import pytest

from deeptutor.services.cn_study import cet_catalog as directory


A = "四级真题/2025.12/"
B = "六级真题/2025.12/"
FIRST = A + "真题PDF/样例第一套.pdf"
SECOND = B + "真题PDF/样例第二套.pdf"
THIRD = A + "真题PDF/样例第三套.pdf"
DAY = date(2025, 12, 30)
UPDATED = "2025-12-29T12:00:00+08:00"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail("no external requests in public directory tests")

    monkeypatch.setattr(directory, "build_opener", denied)
    index = tmp_path / "bundled.json"
    index.write_text(json.dumps({"paths": [FIRST, SECOND], "updated": UPDATED}), "utf-8")
    monkeypatch.setattr(directory, "INDEX", index)


def test_public_listing_paths_only():
    raw = [FIRST, SECOND, FIRST, A + "听力音频/音频 1 #测试.mp3",
           B + "答案解析/示例.docx", B + "答案解析/another.pdf", B + "答案解析/ignored.exe",
           A + "真题PDF/nested/第一套.pdf", "答案.doc", "四级真题/2025.13/真题PDF/第一套.pdf",
           "考研真题/2025.12/真题PDF/第一套.pdf", A + "听力音频/..\\out.mp3"]
    chosen = directory.selected(raw)
    assert set(chosen) == {FIRST, SECOND, raw[3], raw[4], raw[5]}
    by_level = {r["subject"]: r for r in directory.catalog(chosen, DAY)}
    four, six = by_level["英语四级"], by_level["英语六级"]
    assert four["paper"] == 1 and six["paper"] == 2
    assert unquote(four["url"]).endswith(FIRST)
    assert not ({"answer", "answers", "stem"} & four.keys())
    track = four["tracks"][0]
    assert track["name"] == "音频 1 #测试"
    assert unquote(track["url"]).endswith(raw[3]) and "#" not in track["url"]
    assert track["url"].startswith("https://raw.githubusercontent.com/")
    assert unquote(six["answers"]).endswith(B + "答案解析")
    assert "audio" not in six and "tracks" not in six


@pytest.mark.parametrize("name,numbers", [
    ("模拟第1-3套.pdf", [1, 2, 3]), ("模拟全三套.pdf", [1, 2, 3]),
    ("模拟第1-2套.pdf", [1, 2]), ("模拟（四）.pdf", []),
    ("模拟第三套.PDF", [3]), ("模拟题.pdf", []),
])
def test_set_numbers(name, numbers):
    rows = directory.catalog([A + "真题PDF/" + name], DAY)
    assert [r["paper"] for r in rows] == numbers


def test_prefer_single_to_bundle_and_ignore_future():
    bundle = A + "真题PDF/模拟全三套.pdf"
    june = FIRST.replace(".12/", ".06/")
    future = FIRST.replace("2025.", "2026.")
    for paths in [[bundle, FIRST], [FIRST, bundle]]:
        rows = directory.catalog([future, june] + paths, DAY)
        assert [(r["month"], r["paper"]) for r in rows] == [(12, 1), (12, 2), (12, 3), (6, 1)]
        assert "combined" not in rows[0] and unquote(rows[0]["url"]).endswith(FIRST)
        assert rows[1]["combined"] == "1–3"


def test_local_cache_failure_preservation_and_recovery(tmp_path, monkeypatch):
    first = directory.read(tmp_path)
    assert first["catalogStatus"] == "cached" and first["catalogUpdated"] == UPDATED
    cache = tmp_path / "public-cet.json"
    cache.write_text("{", "utf-8")
    assert directory.read(tmp_path) == first
    monkeypatch.setattr(directory, "fetch", lambda: [FIRST, SECOND, THIRD])
    assert directory.refresh(tmp_path)
    saved = cache.read_bytes()
    active = directory.read(tmp_path)
    assert active["catalogStatus"] == "ok" and len(active["catalog"]) == 3

    def unavailable():
        raise TimeoutError

    for source in [unavailable, lambda: [], lambda: [FIRST, THIRD]]:
        monkeypatch.setattr(directory, "fetch", source)
        assert not directory.refresh(tmp_path)
        assert cache.read_bytes() == saved
        assert directory.read(tmp_path) == {**active, "catalogStatus": "offline"}
    monkeypatch.setattr(directory, "fetch", lambda: [FIRST, SECOND, THIRD])
    assert directory.refresh(tmp_path)
    assert directory.read(tmp_path)["catalogStatus"] == "ok"
    assert not list(tmp_path.glob(".public-*.tmp"))


def mock_tree(monkeypatch, data):
    class Opener:
        def open(self, request, timeout):
            assert request.full_url == directory.TREE
            assert request.get_method() == "GET"
            assert timeout <= 15
            return BytesIO(data)

    def build(handler):
        assert handler().redirect_request() is None
        return Opener()

    monkeypatch.setattr(directory, "build_opener", build)


def test_fetch_filters_non_file_paths(monkeypatch):
    data = {"truncated": False, "tree": [
        {"type": "blob", "path": FIRST},
        {"type": "tree", "path": SECOND},
        {"type": "blob", "path": "README.md"},
    ]}
    mock_tree(monkeypatch, json.dumps(data).encode())
    assert directory.fetch() == [FIRST]


@pytest.mark.parametrize("payload", [b"{}", b'{"truncated": true}', b"{", b" " * 4_000_001],
                         ids=["missing", "truncated", "malformed", "oversized"])
def test_incomplete_tree_not_accepted(monkeypatch, payload):
    mock_tree(monkeypatch, payload)
    with pytest.raises(ValueError):
        directory.fetch()


def test_start_runs_immediately_and_supports_shutdown(tmp_path, monkeypatch):
    seen = threading.Event()

    def update(root):
        if root == tmp_path:
            seen.set()
        return True

    monkeypatch.setattr(directory, "refresh", update)
    stop = directory.start(tmp_path)
    try:
        assert seen.wait(4)
    finally:
        stop()
