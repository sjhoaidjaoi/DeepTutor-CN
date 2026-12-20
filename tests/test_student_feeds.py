"""Offline student feed review tests. No DNS, network or real course data."""
from contextlib import contextmanager
from datetime import datetime
import json
from unittest.mock import Mock

import httpx
import pytest

from deeptutor.services.cn_study import student_feeds as feeds


EXAM = {
    "id": "reading-a",
    "subject": "英语四级",
    "chapter": "阅读",
    "year": 2026,
    "kind": "单选",
    "stem": "Choose the closest meaning of tiny.",
    "options": ["small", "large", "warm", "late"],
    "answer": "A",
    "explanation": "tiny 表示很小的。",
    "source": "本机模拟题",
    "difficulty": "基础",
}
CONTEST = {
    "id": "logic",
    "title": "练习赛",
    "url": "https://events.example.edu/logic",
    "register": "https://events.example.edu/apply",
    "majors": ["计算机"],
    "tags": ["程序设计"],
    "summary": "教学示例",
    "open": "2027-04-02",
    "deadline": "2027-04-10T12:00:00+08:00",
    "date": "2027-04-20T02:00:00Z",
}
SOURCE = {
    "url": "https://events.example.edu/feed",
    "license": "仅限本机合成数据测试",
    "rights": "publish",
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("no network allowed in feed tests")

    monkeypatch.setattr(feeds.socket, "getaddrinfo", reject)
    monkeypatch.setattr(httpx, "stream", reject)


@pytest.mark.parametrize(
    ("area", "row", "rights"),
    [("exams", EXAM, "print"), ("contests", CONTEST, "publish")],
)
def test_only_reviewed_snapshot_is_visible(tmp_path, area, row, rights):
    source = dict(SOURCE, rights=rights)
    loader = Mock(return_value=feeds.encode([row, row]))
    digest = feeds.collect(tmp_path, area, [source], loader=loader)
    loader.assert_called_once_with(source["url"])
    assert feeds.published(tmp_path, area) == {"items": [], "updated": ""}
    review = json.loads((tmp_path / f"{area}.review.json").read_bytes())
    assert review["items"] == [row]
    assert review["evidence"] == [{"url": source["url"], "license": source["license"], "count": 2}]

    with pytest.raises(ValueError):
        feeds.publish(tmp_path, area, "not-approved")
    assert not (tmp_path / f"{area}.json").exists()
    feeds.publish(tmp_path, area, digest)
    visible = feeds.published(tmp_path, area)
    assert visible["items"] == [row]
    assert datetime.fromisoformat(visible["updated"]).tzinfo
    assert "evidence" not in visible

    changed = dict(row, id="changed")
    loader.return_value = feeds.encode([changed])
    new = feeds.collect(tmp_path, area, [source], loader=loader)
    assert new != digest
    with pytest.raises(ValueError):
        feeds.publish(tmp_path, area, digest)
    assert feeds.published(tmp_path, area) == visible
    feeds.publish(tmp_path, area, new)
    assert feeds.published(tmp_path, area)["items"] == [changed]


def test_broken_import_never_replaces_approved_or_staged_data(tmp_path):
    digest = feeds.collect(tmp_path, "contests", [SOURCE], loader=lambda _: feeds.encode([CONTEST]))
    feeds.publish(tmp_path, "contests", digest)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    for invalid in (b"{}", b"<script>nothing</script>", feeds.encode([{"id": "invalid"}])):
        with pytest.raises(ValueError):
            feeds.collect(tmp_path, "contests", [SOURCE], loader=lambda _: invalid)
        assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_same_stem_dedup_and_conflicting_answers():
    duplicate = dict(EXAM, id="second", stem=EXAM["stem"].upper().replace(" ", "   "))
    assert feeds.validate("exams", [EXAM, duplicate]) == [EXAM]
    for change in [{"answer": "B"}, {"options": ["a", "b"]}]:
        with pytest.raises(ValueError):
            feeds.validate("exams", [EXAM, duplicate | change])
    with pytest.raises(ValueError):
        feeds.validate("contests", [CONTEST, dict(CONTEST, title="同编号另一条公告")])


def test_all_supported_exam_kinds():
    listening = dict(EXAM, kind="听力", transcript="I saw a tiny house.")
    assert feeds.validate("exams", [listening]) == [listening]
    for kind in ["翻译", "写作", "简答"]:
        item = dict(EXAM, kind=kind, options=[], answer="答题思路")
        assert feeds.validate("exams", [item]) == [item]


@pytest.mark.parametrize(
    "patch",
    [
        {"options": ["a", "a"]},
        {"answer": "E"},
        {"answer": ""},
        {"kind": "听力"},
        {"kind": "写作"},
        {"year": "2026"},
        {"url": "javascript:alert(1)"},
        {"explanation": " "},
        {"id": "../invalid"},
        {"unexpected": 1},
    ],
)
def test_incomplete_or_unsafe_exam_rejected(patch):
    with pytest.raises(ValueError):
        feeds.validate("exams", [EXAM | patch])


@pytest.mark.parametrize(
    "patch",
    [
        {"open": "2027-02-29"},
        {"date": "2027-04-12T10:30:00"},
        {"date": "20270412T103000Z"},
        {"deadline": "2027-03-01"},
        {"url": "http://events.example.edu/notice"},
        {"register": "https://student@events.example.edu"},
        {"register": "https://events.example.edu:8081"},
        {"majors": "计算机"},
        {"demo": True},
    ],
)
def test_invalid_notice_rejected(patch):
    with pytest.raises(ValueError):
        feeds.validate("contests", [CONTEST | patch])


def test_empty_major_list_and_utc_date_are_round_tripped():
    all_students = dict(CONTEST, majors=[], date="2028-02-29")
    assert feeds.validate("contests", [all_students]) == [all_students]
    with pytest.raises(ValueError):
        feeds.validate("contests", [all_students] * 2501)


@pytest.mark.parametrize(
    ("area", "source"),
    [
        ("exams", SOURCE),
        ("contests", dict(SOURCE, rights="print")),
        ("contests", dict(SOURCE, license="  ")),
        ("contests", {"url": SOURCE["url"], "rights": "publish"}),
        ("contests", dict(SOURCE, url="file:///example")),
    ],
)
def test_rejected_before_fetching(tmp_path, area, source):
    loader = Mock()
    with pytest.raises(ValueError):
        feeds.collect(tmp_path, area, [source], loader=loader)
    loader.assert_not_called()


def test_parse_only_embedded_feed_and_omit_unrelated_page_text(monkeypatch):
    body = feeds.encode([EXAM])
    html = b'<script id="other">ignored</script><script id="student-feed">' + body + b"</script>"
    assert feeds.parse(html) == [EXAM]
    assert feeds.parse(b"\xef\xbb\xbf" + body) == [EXAM]
    from deeptutor.services.cn_study import student_files

    extract = Mock(return_value=body.decode())
    monkeypatch.setattr(student_files, "extract", extract)
    for marker in (b"%PDF-", b"\x89PNG", b"\xff\xd8"):
        assert feeds.parse(marker) == [EXAM]
        extract.assert_called_with(marker)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.1.1", "::1"])
def test_nonpublic_or_mixed_resolution_is_rejected(monkeypatch, address):
    monkeypatch.setattr(
        feeds.socket, "getaddrinfo",
        lambda *a, **kw: [(0, 0, 0, "", (host, 443)) for host in ["1.1.1.1", address]],
    )
    with pytest.raises(ValueError):
        feeds.fetch(SOURCE["url"])


@pytest.mark.parametrize(
    ("code", "encoding", "payload"),
    [(302, "identity", b""), (200, "gzip", b""), (200, "identity", b"z" * 4_000_001)],
    ids=["redirect", "compressed", "oversize"],
)
def test_download_limits_with_mock_transport(monkeypatch, code, encoding, payload):
    monkeypatch.setattr(
        feeds.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("1.1.1.1", 443))]
    )

    @contextmanager
    def stream(method, url, **kwargs):
        assert method == "GET"
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        response = Mock(status_code=code, headers={"content-encoding": encoding})
        response.iter_raw.return_value = iter([payload])
        yield response

    monkeypatch.setattr(httpx, "stream", stream)
    with pytest.raises(ValueError):
        feeds.fetch(SOURCE["url"])

def test_configured_page_selectors_and_source_changes(tmp_path):
    item = dict(SOURCE, format="html", row="//article",
                fields={"title": "./h2", "url": ".//a/@href", "summary": "./p",
                        "tags": "./small"}, defaults={"majors": []})
    sample = b'<article><h2>Contest</h2><p>Summary</p><a href="/go"></a><small>AI</small></article>'
    digest = feeds.collect(tmp_path, "contests", [item], loader=lambda _: sample)
    feeds.publish(tmp_path, "contests", digest)
    [row] = feeds.published(tmp_path, "contests")["items"]
    assert row["tags"] == ["AI"] and row["url"] == "https://events.example.edu/go"
    with pytest.raises(ValueError):
        feeds.collect(tmp_path, "contests", [item], loader=lambda _: b"<h2>Changed</h2>")
    assert feeds.published(tmp_path, "contests")["items"] == [row]


def test_single_choice_sheet(tmp_path):
    item = dict(SOURCE, format="paper", rights="print", defaults={
        "subject": "英语六级", "source": "本机样本", "difficulty": "基础", "chapter": "词汇"})
    q = "1. Choose a synonym of small.\nA. tiny\nB. vast\n答案：A\n解析：tiny 意为小。"
    digest = feeds.collect(tmp_path, "exams", [item], loader=lambda _: q.encode())
    feeds.publish(tmp_path, "exams", digest)
    [row] = feeds.published(tmp_path, "exams")["items"]
    assert row["options"] == ["tiny", "vast"] and row["answer"] == "A"
    with pytest.raises(ValueError):
        feeds.collect(tmp_path, "exams", [item], loader=lambda _: q.split("解析")[0].encode())
