"""No network, real exam files or model required."""
import json
import os
import time

import pytest

from deeptutor.services.cn_study import cet_live as live


PAPER = dict(subject="英语四级", year=2025, month=12, paper=1, source="test",
             url="https://github.com/0609x/CET46-Resources/blob/main/example")
Q = dict(stem="Prompt", options=["one", "two", "three", "four"],
         section="听力", kind="听力", position=1, answer="B", explanation="position two")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(live, "_fetch", lambda *a: pytest.fail("no network access"))


@pytest.mark.parametrize("key", ["4-2025-12-0", "6-2099-1-2", "../x", "4-2025-12-1.pdf", "https://example.org"])
def test_only_known_keys(key, tmp_path):
    with pytest.raises(LookupError):
        live.practice(tmp_path, key)


def test_edition_track_filter(monkeypatch):
    monkeypatch.setattr(live, "MEDIA", {})
    choices = [dict(name=f"第{n}套听力", url=str(n)) for n in "一二"]
    assert live.tracks(dict(PAPER, tracks=choices)) == choices[:1]
    assert live.tracks(dict(PAPER, tracks=choices, paper=3)) == []


def test_reject_duplicate_positions_and_skip_invalid_keys():
    with pytest.raises(ValueError):
        live._assemble(PAPER, [Q,Q])
    result = live._assemble(PAPER, [dict(Q,answer="E"),dict(Q,position=3)])
    assert result["graded"] == 1
    assert result["questions"][0]["answer"] == ""
    assert result["missing"][0] == 2


def test_crosscheck_disagreement(monkeypatch):
    result = live._assemble(PAPER, [Q])
    monkeypatch.setattr(live.cet_nju,"parse",lambda *a:{1:dict(answer="A",explanation="conflict")})
    live._crosscheck(result,PAPER,b"")
    assert result["conflicts"] == [1] and result["graded"] == 0
    assert result["questions"][0]["answer"] == ""


def test_bank_key_belongs_to_own_options():
    doc = dict(level="cet4",year="2025",month=12,set=1,passages={},
               questions=[dict(no=1,options={"B":"two","A":"one","D":"four","C":"three"},answer="B")])
    rows = live._bank(json.dumps(doc), PAPER)
    assert rows[0]["options"] == Q["options"]
    assert rows[0]["answer"] == "B"
    with pytest.raises(ValueError):
        live._bank(json.dumps(doc), dict(PAPER,paper=2))


def test_cache_renewal_and_stale_fallback(tmp_path,monkeypatch):
    key=live.edition(PAPER)
    expected=live._assemble(PAPER,[Q])
    monkeypatch.setattr(live,"_extract",lambda *args:expected)
    assert live.practice(tmp_path,key)==expected
    def unavailable(*args):
        raise OSError
    monkeypatch.setattr(live,"_extract",unavailable)
    assert live.practice(tmp_path,key)==expected
    old=time.time()-21610
    os.utime(tmp_path/"cet-practice"/(key+".json"),(old,old))
    assert live.practice(tmp_path,key)==dict(expected,stale=True)


def test_quarantine_survives_partial_network_and_repeated_checks():
    paper = dict(PAPER, year=2024, month=6)
    result = live._assemble(paper, [Q,dict(Q,position=2)])
    for _ in range(2):
        result = live._quarantine(result, paper)
        assert result["graded"] == 1
        assert result["questions"][0]["answer"] == ""
        assert result["questions"][1]["answer"] == "B"


def test_mislabelled_supplement_does_not_change_bank(monkeypatch):
    p = dict(PAPER, subject="英语六级", month=6, paper=2)
    result = live._assemble(p, [dict(Q,position=26)])
    monkeypatch.setattr(live.cet_nju, "parse", lambda *a:{26:dict(answer="A")})
    live._crosscheck(result,p,b"")
    assert result["questions"][0]["answer"] == "B"
    assert not result["conflicts"]

def test_review_register_and_offline_quarantine():
    import csv
    from pathlib import Path

    with Path("docs/cet-review.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 94
    assert {(r["套次"], int(r["题号"])) for r in rows} == {
        (k, n) for k, nums in live.DISPUTES.items() for n in nums
    }
    for key in ("4-2024-12-2", "6-2024-12-2"):
        p = dict(PAPER, subject="英语四级" if key[0] == "4" else "英语六级", year=2024, paper=2)
        sample = [dict(Q, position=int(r["题号"])) for r in rows
                  if r["套次"] == key and r["合成抽检"] == "1"]
        assert len(sample) == 5
        result = live._quarantine(dict(questions=sample + [
            dict(Q, position=55), dict(Q, position=54, answer=""),
            dict(Q, position=56, kind="写作", answer="example"),
        ]), p)
        assert result["graded"] == 1
        assert all(not q["answer"] and key in q["explanation"] for q in sample)


def test_ambiguous_cache_and_option_spacing():
    rows = [dict(Q), dict(Q), dict(Q, position=2, options=["a b", " a  b "]),
            dict(Q, position=3, options=["US", "us"])]
    result = live._quarantine(dict(questions=rows), PAPER)
    assert result["graded"] == 1
    assert [q["answer"] for q in rows] == ["", "", "", "B"]
    with pytest.raises(ValueError, match="题号异常"):
        live._assemble(PAPER, rows)


def test_reordered_choices_and_cross_edition_cache(monkeypatch):
    original = live._assemble(PAPER, [Q])
    reordered = dict(Q, options=["two", "one", "three", "four"], answer="A")
    monkeypatch.setattr(live.cet_nju, "parse", lambda *_: {1: reordered})
    checked = live._crosscheck(original, PAPER, b"")
    assert live._quarantine(checked, PAPER)["graded"] == 0
    other = live._assemble(dict(PAPER, paper=2), [Q])
    assert live._quarantine(other, PAPER)["graded"] == 0


def test_fallback_cannot_erase_conflict_evidence(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from deeptutor.services.cn_study import cet_questions

    path = "四级真题/2025.12/真题PDF/样例第一套.pdf"
    paper = dict(PAPER, url=PAPER["url"].replace("example", path))
    monkeypatch.setitem(live.MEDIA, live.edition(paper), {"bank": "mock"})
    monkeypatch.setattr(live, "_fetch", lambda *_: b"mock")
    monkeypatch.setattr(cet_questions, "parse", lambda *_: [Q])
    monkeypatch.setattr(live.cet_answers, "parse", lambda *a, **kw: {
        1: dict(answer="", conflict_source="原卷与配套答案汇总")
    })
    monkeypatch.setattr(live, "_bank", lambda *_: [Q, dict(Q, position=2)])
    monkeypatch.setattr(live.cet_nju, "parse", lambda *_: {1: dict(answer="B")})
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = live._paper(paper, [path], pool)
    assert result["alternate"] and result["graded"] == 1
    live._crosscheck(result, paper, b"mock")
    cached = live._quarantine(json.loads(json.dumps(result)), paper)
    assert cached["conflicts"] == [1]
    assert [q["answer"] for q in cached["questions"]] == ["", "B"]
    assert "原卷与配套答案汇总" in cached["questions"][0]["explanation"]


def test_review_register_has_resolvable_evidence_for_every_sample():
    import csv
    from pathlib import Path

    docs = Path(__file__).resolve().parents[1] / "docs"
    with (docs / "cet-review.csv").open(encoding="utf-8-sig") as f:
        register = list(csv.DictReader(f))
    with (docs / "cet-round2.csv").open(encoding="utf-8-sig") as f:
        sample = list(csv.DictReader(f))
    for row in register:
        key, n = row["套次"], int(row["题号"])
        assert row["证据"] == f"cet_disputes.json#{key}/{n}"
        assert row["状态"] == "待复核" and row["原因"]
        assert n in live.DISPUTES[key]
    assert len(sample) == 10
    assert {r["证据定位"] for r in sample} == {
        r["证据"] for r in register if r["合成抽检"] == "1"
    }


def test_cached_disputes_retain_static_and_live_evidence():
    paper = dict(PAPER, year=2024, paper=2)
    result = dict(questions=[dict(Q, position=8)], conflicts=[8],
                  conflict_sources={"8": "公开自测交叉比对"})
    for _ in range(2):
        result = live._quarantine(json.loads(json.dumps(result)), paper)
        row = result["questions"][0]
        assert result["graded"] == 0 and not row["answer"]
        for marker in ("4-2024-12-2", "第8题", "cet_disputes.json", "公开自测交叉比对", "待复核"):
            assert marker in row["explanation"]


def test_new_download_cannot_reenable_a_disputed_answer(tmp_path, monkeypatch):
    key = live.edition(PAPER)
    first = live._assemble(PAPER, [dict(Q, answer="", conflict_source="原卷与配套答案汇总")])
    fresh = live._assemble(PAPER, [Q, dict(Q, position=2)])
    results = iter([first, fresh])
    monkeypatch.setattr(live, "_extract", lambda *_: next(results))
    assert live.practice(tmp_path, key)["graded"] == 0
    cache = tmp_path / "cet-practice" / (key + ".json")
    old = time.time() - 21610
    os.utime(cache, (old, old))
    for _ in range(2):
        result = live.practice(tmp_path, key)
        assert result["graded"] == 1
        assert result["conflicts"] == [1]
        assert [q["answer"] for q in result["questions"]] == ["", "B"]
        assert "原卷与配套答案汇总" in result["questions"][0]["explanation"]
