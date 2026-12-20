"""Public CET directory, opt-in for the local student web launcher.

Only path metadata goes into the cache. Original files are opened on demand in
the reader. This directory is neither an answer key nor a trusted exam feed.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
import re
from threading import Event, Thread
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

REPO = "0609x/CET46-Resources"
TREE = f"https://api.github.com/repos/{REPO}/git/trees/main?recursive=1"
INDEX = Path(__file__).with_name("cet_index.json")
CST = timezone(timedelta(hours=8))
LIMIT = 4_000_000
MATCH = re.compile(r"([四六])级真题/(20\d\d)\.(0[1-9]|1[012])/(真题PDF|听力音频|答案解析)/([^/\\\x00-\x1f]{1,180})$")
SUITE = re.compile(r"(?:第|全|卷|_|（)([123一二三])(?:[-、]([23二三]))?(?:套|）|\.pdf)", re.I)


def selected(paths):
    """Keep just the public file names needed to construct the directory."""
    found = set()
    for path in paths:
        m = MATCH.fullmatch(path)
        if m and path.lower().endswith((".mp3", ".pdf", ".doc", ".docx", ".md")):
            found.add(path)
    return sorted(found)


def catalog(paths, today):
    papers, tracks, answers, ranks = {}, {}, set(), {}
    for path in paths:
        m = MATCH.fullmatch(path)
        if not m:
            continue
        level, year, month, kind, name = m.groups()
        year, month = int(year), int(month)
        if (year, month) > (today.year, today.month):
            continue
        key = (level, year, month)
        if kind == "答案解析":
            answers.add(key)
        elif kind == "听力音频" and name.lower().endswith(".mp3"):
            tracks.setdefault(key, []).append({
                "name": name[:-4],
                "url": f"https://raw.githubusercontent.com/{REPO}/main/" + quote(path),
            })
        elif kind == "真题PDF" and name.lower().endswith(".pdf"):
            hit = SUITE.search(name)
            if not hit:
                continue
            n = int(hit[1].translate(str.maketrans("一二三", "123")))
            start = 1 if "全" in hit[0] else n
            end = int(hit[2].translate(str.maketrans('二三','23'))) if hit[2] else n
            for number in range(start, end + 1):
                entry = dict(subject=f"英语{level}级", year=year, month=month, paper=number,
                             source="CET46-Resources",
                             url=f"https://github.com/{REPO}/blob/main/" + quote(path))
                if start != end:
                    entry["combined"] = f"{start}–{end}"
                # Prefer a standalone searchable file to a combined/scanned copy.
                ident = key + (number,)
                rank = (start == end, "可复制" in name,
                        key == ("四", 2023, 6) and name.startswith("2023年"), name)
                if ident not in ranks or rank > ranks[ident]:
                    papers[ident], ranks[ident] = entry, rank
    for (level, year, month, _), row in papers.items():
        key = level, year, month
        folder = f"https://github.com/{REPO}/tree/main/" + quote(f"{level}级真题/{year}.{month:02d}/")
        if key in tracks:
            row.update(tracks=tracks[key], audio=folder + quote("听力音频"))
        if key in answers:
            row["answers"] = folder + quote("答案解析")
    return sorted(papers.values(), key=lambda p: (-p["year"], -p["month"], p["subject"], p["paper"]))


def _load(path):
    data = json.loads(path.read_text("utf-8"))
    datetime.fromisoformat(data["updated"])
    if not isinstance(data["paths"], list) or not all(isinstance(p, str) for p in data["paths"]):
        raise ValueError("目录损坏")
    return data


def snapshot(root):
    try:
        data = _load(root / "public-cet.json")
        status = "ok"
    except (OSError, TypeError, ValueError, KeyError):
        data = _load(INDEX)
        status = "cached"
    if (root / "public-cet.failed").exists():
        status = "offline"
    return data, status


def read(root):
    data, status = snapshot(root)
    return dict(catalog=catalog(data["paths"], datetime.now(CST)), catalogUpdated=data["updated"],
                catalogStatus=status)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch():
    req = Request(TREE, headers={"User-Agent": "DeepTutor-CN-CET-Catalog/1"})
    with build_opener(_NoRedirect).open(req, timeout=15) as response:
        raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("目录超长")
    data = json.loads(raw)
    if data.get("truncated") is not False:
        raise ValueError("目录不完整")
    return selected(row["path"] for row in data["tree"] if row["type"] == "blob")


def refresh(root):
    root.mkdir(parents=True, exist_ok=True)
    target = root / "public-cet.json"
    failed = root / "public-cet.failed"
    tmp = root / f".public-{uuid4().hex}.tmp"
    try:
        paths = fetch()
        now = datetime.now(CST)
        found = catalog(paths, now)
        if len(found) < len(read(root)["catalog"]) * .8 or len({p["subject"] for p in found}) != 2:
            raise ValueError("目录异常缩减")
        tmp.write_text(json.dumps(dict(updated=now.isoformat(), paths=paths), ensure_ascii=False), "utf-8")
        tmp.replace(target)
        failed.unlink(missing_ok=True)
        return True
    except (OSError, HTTPException, ValueError, LookupError, TypeError, AttributeError):
        failed.touch()
        return False
    finally:
        tmp.unlink(missing_ok=True)


def start(root):
    halt = Event()

    def run():
        while not halt.is_set():
            try:
                ok = refresh(root)
            except OSError:
                ok = False
            halt.wait(6 * 3600 if ok else 3600)

    Thread(target=run, daemon=True, name="cet-public-index").start()
    return halt.set
