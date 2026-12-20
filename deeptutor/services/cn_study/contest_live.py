"""Local 06-X contest calendar. Poll fixed public pages, never browser-supplied URLs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
from threading import Event, Thread
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .student_feeds import atomic, encode, validate

SEED = Path(__file__).with_name("contest_seed.json")
CACHE = "public-contests.json"
CST = timezone(timedelta(hours=8))
INTERVAL = 6 * 3600
LIMIT = 1_500_000
# Only these public documents are downloaded. Registration pages are student-click links.
SOURCES = {
    "campus": "https://se.xjtu.edu.cn/rcpy/cxsj.htm",
    "software": "https://se.xjtu.edu.cn/info/1102/4079.htm",
    "lanqiao": "https://se.xjtu.edu.cn/info/1102/4008.htm",
    "ecommerce": "https://jmxy.shou.edu.cn/2026/1124/c17373a357781/page.htm",
    "english": "https://m.saikr.com/neccs/2027",
    "comap": "https://www.contest.comap.org/undergraduate/contests/mcm/register.php",
    "cumcm": "https://www.mcm.edu.cn/",
    "service": "https://www.fwwb.org.cn/",
    "design": "https://jsjds.blcu.edu.cn/",
}
CHANNELS = {
    "cumcm": r"/html_cn/node/[0-9a-f]{32}\.html",
    "service": r"/news/show/\d+",
    "design": r"/info/104[12]/\d+\.htm",
    "campus": r"/info/1102/\d+\.htm",
}
# A campus bulletin may identify a new edition, never its sign-up destination.
PROGRAMS = {
    "码蹄杯": ("https://www.matiji.net/matibei", ["程序设计", "算法"]),
    "蓝桥杯": ("https://dasai.lanqiao.cn/", ["软件", "电子"]),
    "全国大学生软件创新大赛": ("https://www.swcontest.com.cn/", ["软件", "人工智能"]),
    "服务外包创新创业大赛": ("https://www.fwwb.org.cn/team/register", ["创新创业"]),
    "全国大学生数学建模竞赛": ("https://cumcm.cnki.net/cumcm", ["数学建模"]),
}
ERRORS = (OSError, HTTPException, LookupError, ValueError, TypeError, OverflowError)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url):
    if url not in SOURCES.values():
        raise ValueError("未登记公告")
    req = Request(url, headers={"User-Agent": "DeepTutor-CN-Contest-Calendar/1"})
    with build_opener(NoRedirect).open(req, timeout=10) as res:
        raw = res.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("公告页过大")
    return raw


class Page(HTMLParser):
    """Extract inert visible text and link labels, dropping all markup."""

    def __init__(self, raw):
        super().__init__()
        self.body = []
        self.links = []
        self.dates = {}
        self.hidden = False
        self.anchor = None
        self.feed(raw.decode("utf-8-sig"))
        self.close()
        self.text = re.sub(r"\s+", "", "".join(self.body)).replace("：", ":")

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        if tag == "a" and not self.hidden:
            self.anchor = (dict(attrs).get("href") or "", len(self.body))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False
        if tag == "a" and self.anchor is not None:
            url, offset = self.anchor
            label = " ".join(" ".join(self.body[offset:]).split())
            self.links.append((url, label))
            if offset:
                match = re.fullmatch(r"20\d\d-\d\d-\d\d", self.body[offset-1].strip())
                if match:
                    self.dates[url] = match.group()
            self.anchor = None

    def handle_data(self, data):
        if not self.hidden:
            self.body.append(data)


def _entries(key, page):
    found = {}
    for href, label in page.links:
        if not 6 <= len(label) <= 180 or "\\" in href or len(href) > 350:
            continue
        url = urlsplit(urljoin(SOURCES[key], href))
        if (url.scheme != "https" or url.netloc != urlsplit(SOURCES[key]).netloc
                or not re.fullmatch(CHANNELS[key], url.path) or url.query or url.fragment):
            continue
        found.setdefault(url.geturl(), label)
    return found


def _discover(page):
    # Stable one-per-issue IDs and deduplication of featured duplicate links.
    additions = {}
    entries = _entries("campus", page)
    for url, label in entries.items():
        match = re.fullmatch(r"(20\d\d-\d\d-\d\d)\s*(.+)", label)
        if not match:
            continue
        published, title = match.groups()
        if (not re.search(r"参赛|报名|大赛通知|竞赛通知|关于举办", title)
                or re.search(r"获奖|结果|公示|喜获|第二十届全国大学生软件创新大赛|第十八届蓝桥杯", title)):
            continue
        pairs = [p for name, p in PROGRAMS.items() if name in title]
        if len(pairs) != 1 or title in additions:
            continue
        register, tags = pairs[0]
        additions[title] = dict(
            id="xjtu-" + Path(urlsplit(url).path).stem, title=title,
            published=published, tags=tags, majors=[], register=register, url=url,
            summary="西安交通大学软件学院发布参赛通知。请查看当届赛程，并向本校确认选拔与报名安排。",
        )
        if url.endswith("/4110.htm") and "第九届码蹄杯" in title:
            additions[title].update(
                summary="程序设计个人赛，分省赛和国赛。常规赛道初赛共三场，AI 辅助编程另行安排。",
                format="学校组织线下或线上初赛",
                requirements="三场初赛为 2027 年 3 月 7 日、4 月 4 日、5 月 16 日，各场 14 至 17 时。",
            )
    if not entries:
        raise ValueError("未找到学院公告")
    return list(additions.values())


def _channel(key, page, row):
    # One card per competition. Keep multiple official updates inside the card.
    entries = _entries(key, page)
    if not entries:
        raise ValueError("未找到官网公告")
    if key == "service":
        by_url = {urljoin(SOURCES[key], path): value for path, value in page.dates.items()}
        entries = dict(sorted(entries.items(), key=lambda e: by_url.get(e[0], ""), reverse=True))
        if date := by_url.get(next(iter(entries))):
            row["published"] = date
    if key == "design":
        if m := re.match(r"(\d\d-\d\d)\s*\.(20\d\d)", next(iter(entries.values()))):
            row["published"] = m[2] + "-" + m[1]
    notices = list(entries.items())[:4]
    row.update(url=notices[0][0], rules="近期公告\n" + "\n".join(t for _, t in notices))
    if key == "design":
        for link, _ in page.links:
            if re.fullmatch(r"https://20\d\d\.jsjds\.com\.cn/", link):
                row["register"] = link
                break
    return [row]


CN_DATE = r"(20\d\d)年(\d{1,2})月(\d{1,2})日(?:(\d{1,2}):(\d{2}))?"


def _cn(groups):
    year, month, day, hour, minute = groups
    dt = datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), tzinfo=CST)
    return dt.isoformat() if hour else dt.date().isoformat()


def _windows(text, marker, suffix):
    # A relay page can put campus selection next to the national registration window.
    campus = r"(?:校内|学校|本校|高校|院校|校级)[^:。；;，,<>]{0,12}$"
    return {
        match.groups()
        for match in re.finditer(marker + suffix, text)
        if not re.search(campus, text[max(0, match.start() - 20) : match.start()])
    }


def _range(text, marker):
    matches = _windows(text, marker, r":?" + CN_DATE + r"(?:至|—|-|~)" + CN_DATE)
    if len(matches) != 1:
        raise ValueError("无法可靠提取报名时段")
    (window,) = matches
    return {"open": _cn(window[:5]), "deadline": _cn(window[5:])}


def _registration(text, heading, row):
    # Only explicit statements attached to the known registration heading apply to this track.
    status = _windows(
        text, heading, r"(?:时间)?:?(已撤回|取消报名|暂停报名|(?:报名)?入口已失效)(?=$|[。；;，,<])"
    )
    if len(status) > 1:
        raise ValueError("报名状态冲突")
    if status:
        ((value,),) = status
        if value in ("已撤回", "取消报名"):
            return dict(row, open=None, deadline=None, registrationStatus="withdrawn")
        return dict(row, registrationStatus="unavailable")
    amended = _windows(text, heading, r"截止(?:时间)?(?::?(?:调整至|延至|改为)|:)" + CN_DATE)
    if amended:
        if len(amended) != 1:
            raise ValueError("报名截止公告冲突")
        (deadline,) = amended
        return dict(row, deadline=_cn(deadline), registrationStatus=None)
    return dict(row, registrationStatus=None, **_range(text, heading + "时间"))


def parse(key, raw, current):
    """Parse each institution separately. Never carry an old date onto a new edition."""
    page = Page(raw)
    t = page.text
    if key == "campus":
        rows = _discover(page)
    elif key in CHANNELS:
        rows = _channel(key, page, current[key].copy())
    elif key == "software" and "第二十届全国大学生软件创新大赛" in t:
        rows = [_registration(t, "报名", current["swcontest-20"])]
    elif key == "lanqiao" and "第十八届蓝桥杯" in t:
        rows = [
            _registration(t, "数字科技创新赛报名及提交作品", current["lanqiao-18-design"]),
            _registration(t, r"专项赛[（(]鸿蒙应用开发[）)]报名", current["lanqiao-18-code"]),
        ]
    elif key == "ecommerce" and "第十七届" in t and "3chuang.net" in t:
        # This notice has a school-specific opening day. Only compare the overall deadline.
        end = _range(t, "报名时间")["deadline"]
        if end != current["ec-17"]["deadline"]:
            raise ValueError("学校时段与官网不同")
        rows = [current["ec-17"]]
    elif key == "english" and "2027年全国大学生英语竞赛" in t:
        times = {}
        for label, field in [("报名时间", "open"), ("比赛时间", "date")]:
            dt = r"(20\d\d\.\d\d\.\d\d\d\d:\d\d)"
            matches = _windows(t, label, ":" + dt + "-" + dt)
            if len(matches) != 1:
                raise ValueError("缺少起止日期")
            (window,) = matches
            start, end = [datetime.strptime(s, "%Y.%m.%d%H:%M").replace(tzinfo=CST) for s in window]
            times[field] = start.isoformat()
            if field == "open":
                times["deadline"] = end.isoformat()
        rows = [dict(current["neccs-2027"], **times)]
    elif key == "comap" and "2027MCM/ICM" in t:
        found = re.search(r"nolaterthan(\d{1,2})(am|pm)ESTon[A-Za-z]+,January(\d{1,2}),2027", t)
        if not found:
            raise ValueError("未能核实美东时刻")
        h, half, day = found.groups()
        hour = int(h) % 12 + 12 * (half == "pm")
        end = datetime(2027, 1, int(day), hour, tzinfo=timezone(timedelta(hours=-5)))
        rows = [dict(current["mcm-2027"], deadline=end.isoformat())]
    else:
        raise ValueError("未识别赛事或届次")
    return validate("contests", rows)


def _snapshot(root):
    seed = json.loads(SEED.read_bytes())
    fallback = dict(items=validate("contests", seed["items"]), updated=seed["updated"],
                    contestSync=dict(state="cached", checked="", total=len(SOURCES), ok=0))
    try:
        data = json.loads((root / CACHE).read_bytes())
        data["items"] = validate("contests", data["items"])
        if not {c["id"] for c in fallback["items"]} <= {c["id"] for c in data["items"]}:
            raise ValueError("快照缺项")
        datetime.fromisoformat(data["updated"])
        datetime.fromisoformat(data["contestSync"]["checked"])
        return data
    except ERRORS:
        return fallback


def merge(root, data):
    """Keep manually approved rows authoritative. Reads never trigger an external request."""
    live = _snapshot(root)
    rows = {item["id"]: item for item in data["items"]}
    for row in live["items"]:
        rows.setdefault(row["id"], row)
    freshest = max(filter(None, (data["updated"], live["updated"])),
                   key=lambda s: datetime.fromisoformat(s).timestamp())
    sync = live["contestSync"]
    if data["items"] and "refreshed" in sync:
        approved = {row["id"] for row in data["items"]}
        sync = dict(sync, refreshed=[key for key in sync["refreshed"] if key not in approved])
    return dict(items=list(rows.values()), updated=freshest, contestSync=sync)


def refresh(root, loader=fetch):
    data = _snapshot(root)
    current = {c["id"]: c for c in data["items"]}
    results = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {key: pool.submit(loader, source) for key, source in SOURCES.items()}
        for key, job in jobs.items():
            try:
                results[key] = parse(key, job.result(), current)
            except ERRORS:
                continue
    for rows in results.values():
        current.update({row["id"]: row for row in rows})
    checked = datetime.now(timezone.utc).isoformat()
    if results:
        data.update(items=list(current.values()), updated=checked)
    status = "ok" if len(results) == len(SOURCES) else ("partial" if results else "offline")
    data["contestSync"] = dict(
        state=status,
        checked=checked,
        ok=len(results),
        total=len(SOURCES),
        refreshed=[row["id"] for rows in results.values() for row in rows],
    )
    atomic(root / CACHE, encode(data))
    return data["contestSync"]


def start(root):
    halt = Event()

    def run():
        while not halt.is_set():
            try:
                refresh(root)
            except ERRORS:
                pass  # Keep the previous atomic snapshot on local write failures.
            halt.wait(INTERVAL)

    Thread(target=run, daemon=True, name="contest-calendar").start()
    return halt.set
