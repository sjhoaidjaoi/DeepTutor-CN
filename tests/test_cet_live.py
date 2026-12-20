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
