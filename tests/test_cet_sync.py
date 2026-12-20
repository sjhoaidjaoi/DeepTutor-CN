"""06-W. Synthetic documents only; fail if a test accidentally touches a real provider."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import threading
from unittest.mock import Mock

import httpx
import pytest

from deeptutor.services.cn_study import cet_sync as sync
from deeptutor.services.cn_study import student_feeds as feeds


SOURCE = {"type": "inbox", "name": "合成模拟", "rights": "print", "license": "本机测试"}
BASE = "https://teaching.example.org/cet/"
INDEX = {**SOURCE, "type": "directory", "url": BASE + "releases.json"}
PUBLISHED = "2025-12-22T13:00:00+08:00"
LINK = {"url": "exercise.json", "published": PUBLISHED, "status": "published"}
ONE = {"kind": "单选", "section": "阅读", "stem": "Test", "options": ["a", "b"],
       "answer": "A", "explanation": "Example", "position": 1, "passage": "a exercise"}
TWO = {**ONE, "position": 2, "answer": "B", "passage": "another exercise"}
PAPER = {"subject": "英语四级", "year": 2025, "month": 12, "paper": 1, "count": 2,
         "published": PUBLISHED, "status": "published", "items": [ONE, TWO]}


@pytest.fixture(autouse=True)
def no_remote(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("no external DNS or HTTP in this suite")
    monkeypatch.setattr(feeds.socket, "getaddrinfo", deny)
    monkeypatch.setattr(httpx, "stream", deny)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", deny)


def configure(root: Path, *sources):
    feeds.atomic(root / sync.MANIFEST, feeds.encode({"sources": list(sources)}))


def post(root, data, name="a.json"):
    feeds.atomic(root / sync.INBOX / name, feeds.encode(data))


def published(root):
    return feeds.published(root, "exams")


def items(root):
    return published(root)["items"]


def load_index(root, catalog, children):
    def serve(url):
        if url == INDEX["url"]:
            return feeds.encode({"papers": catalog})
        return children[url]
    loader = Mock(side_effect=serve)
    return sync.refresh(root, loader=loader), [c.args[0] for c in loader.call_args_list]


def test_no_default_authority_no_database_no_requests(tmp_path):
    root = tmp_path / "missing"
    assert published(root) == {"items": [], "updated": ""}
    assert sync.refresh(root)["state"] == "disabled"
    assert not root.exists()
    post(root, PAPER)
    assert sync.refresh(root)["configured"] is False
    assert not (root / sync.DATABASE).exists()
    assert not items(root)


def test_inbox_dedup_and_archival_with_repeated_stems(tmp_path):
    configure(tmp_path, SOURCE)
    post(tmp_path, PAPER)
    first = sync.refresh(tmp_path)
    assert first["added"] == 1 and first["state"] == "ok"
    assert published(tmp_path)["sync"] == first
    assert [(r["position"], r["answer"]) for r in items(tmp_path)] == [(1, "A"), (2, "B")]
    assert sync.refresh(tmp_path)["added"] == 0
    post(tmp_path, PAPER | {"paper": 2}, "b.json")
    post(tmp_path, PAPER | {"subject": "英语六级"}, "c.json")
    assert sync.refresh(tmp_path)["added"] == 2
    assert len({r["id"] for r in items(tmp_path)}) == 6
    original = items(tmp_path)
    post(tmp_path, PAPER | {"items": [ONE, TWO | {"answer": "A"}]})
    assert sync.refresh(tmp_path)["state"] == "partial"
    assert items(tmp_path) == original
    (tmp_path / sync.MANIFEST).unlink()
    assert sync.refresh(tmp_path)["state"] == "disabled"
    assert items(tmp_path) == original


@pytest.mark.parametrize("status", ["draft", "pending", "withdrawn"])
def test_undeclared_and_later_release(tmp_path, status):
    configure(tmp_path, SOURCE)
    post(tmp_path, {"status": status})
    assert sync.refresh(tmp_path)["state"] == "pending"
    assert not items(tmp_path)
    post(tmp_path, PAPER | {"published": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()})
    assert sync.refresh(tmp_path)["state"] == "pending"
    assert not items(tmp_path)
    post(tmp_path, PAPER)
    assert sync.refresh(tmp_path)["added"] == 1


@pytest.mark.parametrize("patch", [
    {"subject": "数学"}, {"month": 7}, {"paper": -1}, {"status": "unverified"},
    {"year": "2025"}, {"count": 3}, {"items": [TWO, ONE]}, {"items": [ONE, ONE]},
    {"items": [{**ONE, "section": ""}, TWO]}, {"items": [{**ONE, "year": 2002}, TWO]},
    {"items": [ONE, {**TWO, "options": ["a", "a"]}]},
    {"items": [ONE, {**TWO, "kind": "听力"}]},
    {"items": [ONE, {**TWO, "audio": "https://unapproved.example.org/test.mp3"}]},
    {"items": [ONE, {**TWO, "answer": "G"}]}, {"items": [ONE, {**TWO, "answer": ""}]},
    {"items": [ONE, {**TWO, "explanation": ""}]},
    {"published": "2025-12-22T13:00:00"}, {"published": "2025-09-12T13:00:00Z"},
])
def test_invalid_set_never_partly_visible(tmp_path, patch):
    configure(tmp_path, SOURCE)
    post(tmp_path, PAPER | patch)
    assert sync.refresh(tmp_path)["state"] == "error"
    assert not items(tmp_path)


def test_question_types_and_human_evidence(tmp_path):
    configure(tmp_path, SOURCE | {"media_prefix": BASE})
    rows = [
        ONE | {"options": list("abcdefghijklmno"), "answer": "O"},
        TWO | {"kind": "听力", "transcript": "hello", "audio": "samples/test.mp3"},
        ONE | {"kind": "写作", "options": [], "answer": "sample essay", "position": 3},
        TWO | {"kind": "翻译", "options": [], "answer": "sample translation", "position": 4},
    ]
    post(tmp_path, PAPER | {"items": rows, "count": 4})
    assert sync.refresh(tmp_path)["state"] == "ok"
    assert items(tmp_path)[1]["audio"] == BASE + "samples/test.mp3"
    assert items(tmp_path)[0]["answer"] == "O"
    assert SOURCE["license"] not in json.dumps(published(tmp_path), ensure_ascii=False)


def test_directory_publication_skips_unreleased_and_already_seen(tmp_path):
    configure(tmp_path, INDEX)
    status, urls = load_index(tmp_path, [LINK | {"status": "pending"}], {})
    assert status["state"] == "pending" and urls == [INDEX["url"]]
    child = BASE + LINK["url"]
    files = {child: feeds.encode(PAPER)}
    ready = LINK | {"sha256": sha256(files[child]).hexdigest()}
    status, urls = load_index(tmp_path, [ready, ready], files)
    assert urls == [INDEX["url"], child]
    assert status["added"] == 1
    status, urls = load_index(tmp_path, [ready], {})
    assert urls == [INDEX["url"]] and status["added"] == 0
    next_file = BASE + "next.json"
    status, urls = load_index(tmp_path, [ready, LINK | {"url": "next.json"}],
                              {next_file: feeds.encode(PAPER | {"paper": 2})})
    assert urls == [INDEX["url"], next_file]
    assert status["added"] == 1 and len(items(tmp_path)) == 4
    before = items(tmp_path)
    bad_hash = ready | {"sha256": sha256(b"mismatch").hexdigest()}
    assert load_index(tmp_path, [bad_hash], files)[0]["state"] == "error"
    assert sync.refresh(tmp_path, loader=Mock(side_effect=TimeoutError))["state"] == "error"
    assert items(tmp_path) == before


@pytest.mark.parametrize("target", [
    "https://other.example.org/cet/data", "http://teaching.example.org/cet/data",
    "https://wrong@teaching.example.org/cet/data", "file:///tmp/file", "https://127.0.0.1/cet/data",
    "../admin", "/outside", "%2e%2e/admin", "%252e%252e/admin", "a\\b", "x#test",
])
def test_no_offsite_or_parent_access(tmp_path, target):
    configure(tmp_path, INDEX)
    status, urls = load_index(tmp_path, [LINK | {"url": target}], {})
    assert urls == [INDEX["url"]]
    assert status["state"] == "error" and not items(tmp_path)


@pytest.mark.parametrize("patch", [
    {"rights": "publish"}, {"license": ""}, {"type": "unsupported"},
    {"url": "https://user@teaching.example.org/cet"}, {"url": "file:///cet/"},
    {"url": "https://host.example.org:8888/cet/"}, {"row": "//a", "type": "html"},
])
def test_no_request_without_valid_grant(tmp_path, patch):
    configure(tmp_path, INDEX | patch)
    loader = Mock()
    assert sync.refresh(tmp_path, loader=loader)["state"] == "error"
    loader.assert_not_called()


def test_html_entries_and_fresh_url(tmp_path):
    configure(tmp_path, INDEX | {"type": "html", "row": "//article",
               "fields": {"url": "a/@href", "status": "@data-state", "published": "time/@datetime"}})
    html = f'<article data-state="published"><a href="v1.html">set</a><time datetime="{PUBLISHED}"/></article>'
    body = b'<script id="student-feed">' + feeds.encode(PAPER) + b"</script>"
    def run(html, body):
        return sync.refresh(tmp_path, loader=Mock(side_effect=[html.encode(), body]))
    assert run(html, body)["added"] == 1
    assert run(html.replace("v1", "v2"), feeds.encode(PAPER | {"paper": 2}))["added"] == 1
    assert run("<article/>", b"null")["state"] == "error"
    assert len(items(tmp_path)) == 4


def test_direct_document_rechecked(tmp_path):
    configure(tmp_path, INDEX | {"type": "paper"})
    for number in (1, 2):
        loader = Mock(return_value=feeds.encode(PAPER | {"paper": number}))
        assert sync.refresh(tmp_path, loader=loader)["added"] == 1
    assert len(items(tmp_path)) == 4


def stage(tmp_path, entries):
    return feeds.collect(tmp_path, "exams", [INDEX], loader=lambda _: feeds.encode(entries))


def test_manual_publication_cannot_shadow_or_replace_automatic_sets(tmp_path):
    manual = ONE | {"id": "old", "chapter": "阅读", "difficulty": "基础",
                    "source": "人工题库", "subject": "英语四级", "year": 2025, "month": 12, "paper": 2}
    configure(tmp_path, SOURCE)
    post(tmp_path, PAPER)
    feeds.publish(tmp_path, "exams", stage(tmp_path, [manual]))
    assert sync.refresh(tmp_path)["added"] == 1
    before = items(tmp_path)
    assert len(before) == 3
    with pytest.raises(ValueError):
        feeds.publish(tmp_path, "exams", stage(tmp_path, [manual | {"paper": 1}]))
    assert items(tmp_path) == before
    post(tmp_path, PAPER | {"paper": 2})
    assert sync.refresh(tmp_path)["state"] == "error" and items(tmp_path) == before
    feeds.publish(tmp_path, "exams", stage(tmp_path, [manual | {"paper": 3}]))
    assert [r["paper"] for r in items(tmp_path)] == [3, 1, 1]


def test_no_race_on_duplicate_insert(tmp_path):
    configure(tmp_path, SOURCE)
    post(tmp_path, PAPER)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(sync.refresh, [tmp_path] * 3))
    assert sum(status["added"] for status in results) == 1
    assert len(items(tmp_path)) == 2


def test_start_calls_worker_stops_cleanly(tmp_path, monkeypatch):
    configure(tmp_path, SOURCE)
    post(tmp_path, PAPER)
    original = sync._check
    tick = threading.Event()
    def run(*args, **kwargs):
        result = original(*args, **kwargs)
        tick.set()
        return result
    monkeypatch.setattr(sync, "_check", run)
    stop = sync.start(tmp_path)
    try:
        assert tick.wait(5)
        assert len(items(tmp_path)) == 2
    finally:
        stop()
        stop()
    assert not any(t.name == "student-cet-refresh" for t in threading.enumerate())


def test_tls_authority_pinned_to_public_ip(monkeypatch):
    monkeypatch.setattr(feeds.socket, "getaddrinfo",
                        lambda *a, **kw: [(0, 0, 0, "", ("1.1.1.1", 443))])
    def serve(self, request):
        assert str(request.url) == "https://1.1.1.1/cet/releases.json"
        assert request.headers["Host"] == "teaching.example.org"
        assert request.headers["accept-encoding"] == "identity"
        assert request.extensions["sni_hostname"] == "teaching.example.org"
        return httpx.Response(200, stream=httpx.ByteStream(b"data"))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", serve)
    assert feeds.fetch_approved(INDEX["url"]) == b"data"


@pytest.mark.parametrize("code,encoding,payload", [
    (302, "identity", b""), (200, "gzip", b""), (200, "identity", b"x" * 4_000_001),
], ids=["redirect", "compressed", "oversize"])
def test_auto_download_limits(monkeypatch, code, encoding, payload):
    monkeypatch.setattr(feeds.socket, "getaddrinfo",
                        lambda *a, **kw: [(0, 0, 0, "", ("1.1.1.1", 443))])
    def serve(self, request):
        return httpx.Response(code, headers={"content-encoding": encoding, "location": BASE},
                              stream=httpx.ByteStream(payload))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", serve)
    with pytest.raises(ValueError):
        feeds.fetch_approved(INDEX["url"])


def test_manual_only_does_not_enable_sync(tmp_path):
    manual = {**ONE, "id": "local", "chapter": "阅读", "difficulty": "基础",
              "source": "人工", "subject": "英语四级", "year": 2025, "month": 12, "paper": 1}
    feeds.publish(tmp_path, "exams", stage(tmp_path, [manual]))
    before = published(tmp_path)
    assert "sync" not in before
    assert sync.refresh(tmp_path)["state"] == "disabled"
    assert published(tmp_path) == before


def test_public_notice_metadata():
    notice = {"id": "demo", "title": "test", "url": BASE, "tags": [], "majors": [],
              "summary": "Offline", "organizer": "Organizer", "location": "Campus",
              "published": "2026-12-01"}
    assert feeds.validate("contests", [notice]) == [notice]
    with pytest.raises(ValueError):
        feeds.validate("contests", [notice | {"published": "2026-12-01T01:00:00"}])


def test_native_html_child_and_dynamic_directory(tmp_path):
    schema = {
        "header": {name: f"//article/@data-{name}" for name in
                   ("subject", "year", "month", "paper", "published", "status", "count")},
        "row": "//section",
        "fields": {"kind": "@data-kind", "section": "@data-section", "position": "@data-no",
                   "options": ".//li", "stem": "h3", "answer": "strong", "explanation": "p"},
    }
    configure(tmp_path, INDEX | {"paper_html": schema})
    raw = f"""
    <article data-subject="英语六级" data-year="2025" data-month="12" data-paper="1"
             data-status="published" data-published="{PUBLISHED}" data-count="1">
       <section data-kind="单选" data-section="阅读理解" data-no="1">
          <h3>Choice</h3><ul><li>a</li><li>b</li></ul>
          <strong>A</strong><p>Explanation</p>
       </section>
    </article>"""
    files = {BASE + LINK["url"]: raw.encode()}
    assert load_index(tmp_path, [LINK], files)[0]["added"] == 1
    saved = items(tmp_path)
    assert saved[0]["stem"] == "Choice" and saved[0]["options"] == ["a", "b"]
    assert saved[0]["subject"] == "英语六级" and saved[0]["section"] == "阅读理解"
    child = "changed"
    files = {BASE + child: raw.replace("<strong>A</strong>", "").encode()}
    assert load_index(tmp_path, [LINK | {"url": child}], files)[0]["state"] == "error"
    assert items(tmp_path) == saved


def test_source_exam_end_chronology(tmp_path):
    configure(tmp_path, SOURCE)
    for stamp in ("2025-12-29T02:00:00Z", "2025-12-01", "2025-06-12T01:00:00Z"):
        post(tmp_path, PAPER | {"exam_end": stamp})
        assert sync.refresh(tmp_path)["state"] == "error"
        assert not items(tmp_path)
    post(tmp_path, PAPER | {"exam_end": "2025-12-15T12:00:00+08:00"})
    assert sync.refresh(tmp_path)["added"] == 1


def test_failed_links_do_not_starve_newer_papers(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "MAX_CHILDREN", 2)
    configure(tmp_path, INDEX)
    rows = [LINK | {"url": s} for s in ["broken1", "broken2", "good"]]
    docs = {BASE + "good": feeds.encode(PAPER)}
    status, urls = load_index(tmp_path, rows, docs)
    assert status["state"] == "error"
    assert urls == [INDEX["url"], BASE + "broken1", BASE + "broken2"]
    status, urls = load_index(tmp_path, rows, docs)
    assert urls == [INDEX["url"], BASE + "good", BASE + "broken1"]
    assert status["state"] == "partial" and status["added"] == 1
    assert len(items(tmp_path)) == 2
