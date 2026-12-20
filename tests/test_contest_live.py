"""Exercise 06-X discovery, time parsing, offline cache and manual releases without network."""
from pathlib import Path

import pytest

from deeptutor.services.cn_study import contest_live as live


def catalog(root):
    return live.merge(root, {"items": [], "updated": ""})


@pytest.fixture
def index(tmp_path):
    return {item["id"]: item for item in catalog(tmp_path)["items"]}


def test_offline_public_snapshot_and_manual_priority(tmp_path, index):
    assert len(index) >= 10
    assert all(row["register"].startswith("https://") for row in index.values())
    assert all("示例" not in row["title"] and "demo" not in row["id"] for row in index.values())
    assert index["swcontest-20"]["register"] == "https://www.swcontest.com.cn/"
    manual = dict(index["swcontest-20"], rules="以校内通知为准")
    incoming = {"items": [manual], "updated": "2028-01-01T00:00:00Z"}
    result = live.merge(tmp_path, incoming)
    assert result["items"][0] == manual
    assert len(result["items"]) == len(index)
    assert result["updated"] == incoming["updated"]
    assert result["contestSync"]["state"] == "cached"


def test_incremental_acquisition_and_failure_retention(tmp_path, index):
    def loader(url):
        if url == live.SOURCES["campus"]:
            row = '<a href="../info/1102/9001.htm">2027-12-20 第十届码蹄杯大赛通知</a>'
            return (row * 2).encode()
        if url == live.SOURCES["software"]:
            return "第二十届全国大学生软件创新大赛 报名时间：2026年10月30日至2027年1月18日18:00".encode()
        if url == live.SOURCES["design"]:
            return ('<a href="https://2027.jsjds.com.cn/">新赛季</a>'
                    '<a href="info/1041/9999.htm">01-01 .2027 第20届大赛最新公告</a>').encode()
        raise OSError("offline")

    status = live.refresh(tmp_path, loader)
    assert status["state"] == "partial" and status["ok"] == 3
    rows = {item["id"]: item for item in catalog(tmp_path)["items"]}
    assert len(rows) == len(index) + 1
    assert rows["xjtu-9001"]["url"] == "https://se.xjtu.edu.cn/info/1102/9001.htm"
    assert rows["xjtu-9001"]["register"] == "https://www.matiji.net/matibei"
    assert rows["swcontest-20"]["deadline"] == "2027-01-18T18:00:00+08:00"
    assert rows["design"]["published"] == "2027-01-01"
    assert rows["design"]["register"] == "https://2027.jsjds.com.cn/"
    assert rows["service"] == index["service"]
    live.refresh(tmp_path, loader)
    previous = catalog(tmp_path)
    assert previous["items"] == list(rows.values())
    failed = live.refresh(tmp_path, lambda _: b"<html>blocked</html>")
    assert failed["state"] == "offline" and failed["ok"] == 0
    assert catalog(tmp_path)["items"] == previous["items"]
    assert catalog(tmp_path)["updated"] == previous["updated"]
    (tmp_path / live.CACHE).write_bytes(b"not-json")
    assert catalog(tmp_path)["contestSync"]["state"] == "cached"


@pytest.mark.parametrize("link", [
    "https://other.test/info/1102/3001.htm", "http://se.xjtu.edu.cn/info/1102/4050.htm",
    "//se.xjtu.edu.cn@bad.test/info/1102/1.htm", "javascript:alert(1)",
    "/info/1102/443.htm?redirect=https://example.test", "/info/1102/4.htm#fragment",
])
def test_untrusted_bulletin_links_are_never_followed(link, index):
    data = f'<a href="{link}">2026-11-01 第十届码蹄杯大赛通知</a>'
    with pytest.raises(ValueError):
        live.parse("campus", data.encode(), index)
    with pytest.raises(ValueError):
        live.fetch(link)


def test_dynamic_design_and_service_notices_use_only_official_registration(index):
    data = ('<a href="https://2027.jsjds.com.cn.invalid/">报名</a>'
            '<a href="info/1042/2020.htm">竞赛报名通知和准备</a>'
            '<a href="https://example.org">点击陌生网站报名</a>')
    design = live.parse("design", data.encode(), index)[0]
    assert design["register"] == index["design"]["register"]
    assert "陌生" not in design["rules"]
    older = '<span>2026-07-08</span><a href="/news/show/321">第一轮赛事结果公布</a>'
    newer = '<span>2026-09-01</span><a href="/news/show/322">新一轮赛事赛题发布</a>'
    service = live.parse("service", (older + newer).encode(), index)[0]
    assert service["url"].endswith("/322")
    assert service["published"] == "2026-09-01"
    assert service["register"] == index["service"]["register"]


def test_distinct_races_timestamps_and_edition_check(index):
    data = ("第十八届蓝桥杯 <i>专项赛（鸿蒙应用开发）报名时间</i>：2026 年 10 月 8 日 10:00—2026 年 12 月 18 日 14:00 "
            "数字科技创新赛报名及提交作品时间：2026年10月8日10:00—2027年4月26日14:00")
    art, code = live.parse("lanqiao", data.encode(), index)
    assert art["deadline"] == "2027-04-26T14:00:00+08:00"
    assert code["deadline"] == "2026-12-18T14:00:00+08:00"
    with pytest.raises(ValueError):
        live.parse("lanqiao", data.replace("第十八", "第十九").encode(), index)
    times = ("2027年全国大学生英语竞赛 报名时间：2026.12.15 00:00 - 2027.03.15 23:59 "
             "比赛时间：2027.04.18 09:00 - 2027.04.18 11:00")
    english = live.parse("english", times.encode(), index)[0]
    assert english["deadline"] == "2027-03-15T23:59:00+08:00"
    assert english["date"] == "2027-04-18T09:00:00+08:00"
    comap = b"2027 MCM/ICM no later than 3pm EST on Thursday, January 28, 2027."
    assert live.parse("comap", comap, index)[0]["deadline"] == "2027-01-28T15:00:00-05:00"
    with pytest.raises(ValueError):
        live.parse("software", b"<script>not visible</script>", index)


def test_six_hour_poll_start_and_stop(monkeypatch, tmp_path):
    calls = []

    class Stop:
        done = False

        def is_set(self):
            return self.done

        def set(self):
            self.done = True

        def wait(self, interval):
            calls.append(interval)
            self.set()

    class Worker:
        def __init__(self, target, daemon, name):
            assert daemon and name == "contest-calendar"
            self.start = target

    monkeypatch.setattr(live, "refresh", lambda root: calls.append(Path(root)))
    monkeypatch.setattr(live, "Thread", Worker)
    monkeypatch.setattr(live, "Event", Stop)
    stop = live.start(tmp_path)
    stop()
    assert calls == [tmp_path, 6 * 3600]


def test_replay_track_changes_withdrawal_and_recovery(tmp_path):
    def replay(code, art="2027年4月26日", heading="时间"):
        def loader(url):
            if url != live.SOURCES["lanqiao"]:
                raise OSError("offline")
            return (
                "第十八届蓝桥杯。校内专项赛（鸿蒙应用开发）报名时间：2026年10月8日至2026年12月16日。"
                f"专项赛（鸿蒙应用开发）报名{heading}：{code}。"
                f"数字科技创新赛报名及提交作品时间：2026年10月8日至{art}。"
            ).encode()

        return live.refresh(tmp_path, loader)

    def rows():
        return {row["id"]: row for row in catalog(tmp_path)["items"]}

    code, art = "lanqiao-18-code", "lanqiao-18-design"
    assert replay("2026年10月8日至2026年12月18日18:00")["refreshed"] == [art, code]
    assert rows()[code]["deadline"] == "2026-12-18T18:00:00+08:00"
    assert rows()[art]["deadline"] == "2027-04-26"
    replay("2026年12月20日18:00", heading="截止时间")
    changed = rows()
    assert changed[code]["deadline"] == "2026-12-20T18:00:00+08:00"
    assert changed[art]["deadline"] == "2027-04-26"

    def unavailable(_):
        raise OSError("synthetic source failure")

    assert live.refresh(tmp_path, unavailable)["state"] == "offline"
    assert rows() == changed
    replay("报名入口已失效")
    assert rows()[code]["registrationStatus"] == "unavailable"
    assert rows()[code]["deadline"] == changed[code]["deadline"]
    replay("已撤回")
    assert rows()[code]["registrationStatus"] == "withdrawn"
    assert "deadline" not in rows()[code] and "open" not in rows()[code]
    assert rows()[art] == changed[art]
    replay("2026年10月8日至2026年12月21日18:00")
    assert "registrationStatus" not in rows()[code]
    assert rows()[code]["deadline"] == "2026-12-21T18:00:00+08:00"
