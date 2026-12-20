"""Pull officially released, licensed CET sets into a separate, append-only catalogue.

All network authority comes from the operator's private configuration. No web handler
calls refresh, and a feed failure can never truncate the previous manual snapshot.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import threading
import logging
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import student_feeds as feeds

logger = logging.getLogger(__name__)
BEIJING = timezone(timedelta(hours=8))
MANIFEST = "cet-sources.json"
INBOX = "cet-inbox"
DATABASE = "cet-library.sqlite"
MAX_CHILDREN = 24
MAX_SIZE = 4_000_000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    slot TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, body TEXT NOT NULL,
    authority TEXT NOT NULL, license TEXT NOT NULL, released TEXT NOT NULL,
    inserted TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
    stamp TEXT PRIMARY KEY, slot TEXT NOT NULL REFERENCES papers(slot)
);
CREATE TABLE IF NOT EXISTS cursors (
    source TEXT PRIMARY KEY, offset INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS latest (
    id INTEGER PRIMARY KEY CHECK(id=1), status TEXT NOT NULL
);
"""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True,
                              str_min_length=1, str_max_length=2048)


class HtmlPaper(Strict):
    header: dict[str, str]
    row: str
    fields: dict[str, str]


class Source(Strict):
    type: Literal["inbox", "paper", "directory", "html"]
    name: str = Field(max_length=120)
    rights: Literal["print"]
    license: str
    url: str | None = None
    row: str | None = None
    fields: dict[str, str] | None = None
    media_prefix: str | None = None
    paper_html: HtmlPaper | None = None

    @model_validator(mode="after")
    def check(self):
        if self.type == "inbox":
            if self.url is not None or self.paper_html:
                raise ValueError("本地投递不接受网址")
        else:
            feeds.https(self.url or "")
        if self.type == "html":
            if not self.row or not self.fields or not {"url", "status", "published"} <= self.fields.keys():
                raise ValueError("缺少目录筛选规则")
        if self.media_prefix:
            if not feeds.https(self.media_prefix).endswith("/"):
                raise ValueError("媒体目录须以 / 结尾")
        return self


class Release(Strict):
    status: Literal["published", "pending", "draft", "withdrawn"]
    published: str | None = None

    def date(self):
        if self.status != "published":
            return None
        value = datetime.fromisoformat(self.published or "")
        if value.tzinfo is None:
            raise ValueError("公布时间缺失时区")
        return value


class Link(Release):
    url: str
    sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")


class Paper(Release):
    subject: Literal["英语四级", "英语六级"]
    year: int = Field(ge=1987, le=2100)
    month: Literal[6, 12]
    paper: int = Field(ge=1, le=99)
    count: int = Field(ge=1, le=150)
    exam_end: str | None = None
    items: list[dict] = Field(min_length=1, max_length=150)

    def questions(self, source: Source, location: str | None):
        if self.count != len(self.items):
            raise ValueError("整卷缺题")
        bundle = self.model_dump(include={"subject", "year", "month", "paper"})
        slot = _slot(bundle)
        rows = []
        for position, raw in enumerate(self.items, 1):
            if raw.get("position") != position or not raw.get("section"):
                raise ValueError("题号须从 1 连续递增，并注明部分")
            if any(raw.get(k, v) != v for k, v in bundle.items()):
                raise ValueError("试卷信息不一致")
            entry = {"chapter": raw["section"], "difficulty": "基础", "options": [], **raw}
            entry.update(bundle, id=f"{slot}-{position}", source=source.name)
            if location:
                entry["url"] = location
            if entry.get("audio"):
                entry["audio"] = _child(source.media_prefix or source.url, entry["audio"])
            rows.append(feeds.Question.model_validate(entry).model_dump(exclude_none=True))
        if len(feeds.encode(rows)) > MAX_SIZE:
            raise ValueError("单卷内容过大")
        return rows


def _slot(entry):
    if "paper" not in entry:
        return None
    level = {"英语四级": 4, "英语六级": 6}[entry["subject"]]
    return f"cet-{level}-{entry['year']}-{entry['month']:02d}-{entry['paper']}"


def _child(base, value):
    """Only descend below the approved URL's directory and on the same HTTPS authority."""
    if not base or not isinstance(value, str) or not value.strip():
        raise ValueError("尚未登记子资源目录")
    url = feeds.https(urljoin(base, value))
    src, dst = urlsplit(base), urlsplit(url)
    prefix = src.path.rpartition("/")[0] + "/"
    decoded = unquote(dst.path)
    if (src.hostname != dst.hostname or not dst.path.startswith(prefix)
            or ".." in decoded.split("/") or "\\" in decoded or "%" in decoded
            or dst.fragment or any(ord(c) < 32 for c in decoded)):
        raise ValueError("拒绝越界子链接")
    return url


@contextmanager
def _database(root, write=False):
    path = root / DATABASE
    if root.is_symlink() or path.is_symlink():
        raise ValueError("拒绝重定向数据目录")
    if not write and not path.exists():
        yield None
        return
    if write:
        root.mkdir(parents=True, exist_ok=True)
    mode = "rwc" if write else "ro"
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=" + mode, uri=True)) as conn:
        with conn:
            if write:
                conn.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
            else:
                conn.execute("BEGIN")
                if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='latest' AND type='table'"
                ).fetchone():
                    # Concurrent initial creation: expose only the pre-existing manual bank.
                    yield None
                    return
            yield conn


def _manual(root):
    file = root / "exams.json"
    if not file.is_file():
        return {"updated": "", "items": []}
    data = json.loads(file.read_bytes())
    return {"updated": data["updated"], "items": feeds.validate("exams", data["items"])}


def publish_manual(root, snapshot):
    """A prior review cannot shadow any automatically published set or its IDs."""
    with _database(root, write=True) as conn:
        slots = {row[0] for row in conn.execute("SELECT slot FROM papers")}
        for item in snapshot["items"]:
            if _slot(item) in slots or item["id"].startswith("cet-") and item["id"].rpartition("-")[0] in slots:
                raise ValueError("已存在自动入库套卷，请核对编号")
        feeds.atomic(root / "exams.json", feeds.encode(snapshot))


def catalogue(root):
    """Read-only: return old compatible output when no auto source has been set up."""
    with _database(root) as conn:
        if conn is None:
            return _manual(root)
        response = _manual(root)
        for body, inserted in conn.execute("SELECT body, inserted FROM papers ORDER BY slot DESC"):
            response["items"].extend(json.loads(body))
            response["updated"] = max(response["updated"], inserted)
        status = conn.execute("SELECT status FROM latest").fetchone()
        if status:
            response["sync"] = json.loads(status[0])
        return response


def _read(path, size=MAX_SIZE):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > size:
        raise ValueError("文件无效或超限")
    with path.open("rb") as file:
        raw = file.read(size + 1)
    if len(raw) > size:
        raise ValueError("文件过大")
    return raw


def _manifest(root):
    config = json.loads(_read(root / MANIFEST, 128_000).decode("utf-8-sig"))
    if (not isinstance(config, dict) or not isinstance(config.get("sources"), list)
            or len(config["sources"]) > 12):
        raise ValueError("来源清单错误")
    interval = config.get("interval_minutes", 60)
    if type(interval) is not int or not 15 <= interval <= 1440:
        raise ValueError("网络轮询周期应在 15 至 1440 分钟之间")
    return config["sources"], interval


def _tree(raw):
    from lxml import html

    return html.fromstring(raw.decode("utf-8-sig"),
                           parser=html.HTMLParser(no_network=True, recover=True))


def _extract(node, fields):
    item = {}
    for field, expr in fields.items():
        values = node.xpath(expr)
        if not isinstance(values, list) or len(values) != 1:
            raise ValueError("字段匹配异常")
        value = values[0]
        text = value.text_content() if hasattr(value, "text_content") else str(value)
        item[field] = int(text) if field in ("year", "month", "paper", "count") else text
    return item


def _index(source, raw):
    if source.type == "html":
        tree = _tree(raw)
        entries = [_extract(block, source.fields) for block in tree.xpath(source.row)]
        if not entries:
            raise ValueError("目录可能改版")
    else:
        entries = json.loads(raw.decode("utf-8-sig"))["papers"]
    if not isinstance(entries, list) or len(entries) > 500:
        raise ValueError("目录数量异常")
    return entries


def _fingerprint(rows):
    # Ignore mirrors but never silently accept changed solutions at the same position.
    content = [{k: v for k, v in row.items() if k not in {"url", "source"}} for row in rows]
    return sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _register(root, source, raw, now, url=None, stamp=None, stop=None):
    if source.paper_html:
        tree = _tree(raw)
        body = _extract(tree, source.paper_html.header)
    else:
        text = raw.decode("utf-8-sig").lstrip()
        body = feeds.parse(raw) if text.startswith("<") else json.loads(text)
    release = Release.model_validate({k: body[k] for k in ("status", "published") if k in body})
    released = release.date()
    if released is None or released > now:
        return "pending"
    if source.paper_html:
        from .student_sources import rows_from_web

        schema = source.paper_html.model_dump(include={"row", "fields"})
        body["items"] = rows_from_web({**schema, "url": url}, raw, "exams", tree=tree)
    paper = Paper.model_validate(body)
    if paper.exam_end:
        end = datetime.fromisoformat(paper.exam_end)
        if end.tzinfo is None or end > released:
            raise ValueError("缺少考试时区或尚未结束")
        local_end = end.astimezone(BEIJING)
        if (local_end.year, local_end.month) != (paper.year, paper.month):
            raise ValueError("考试年月与结束时间不吻合")
    local = released.astimezone(BEIJING)
    if (local.year, local.month) < (paper.year, paper.month):
        raise ValueError("公布时间早于考试月份")
    rows = paper.questions(source, url)
    slot, digest = _slot(rows[0]), _fingerprint(rows)
    if stop is not None and stop.is_set():
        return "pending"
    with _database(root, write=True) as conn:
        found = conn.execute("SELECT fingerprint FROM papers WHERE slot=?", (slot,)).fetchone()
        if found and found[0] != digest:
            raise ValueError("已发布试卷有变化，保留旧卷并转人工核查")
        if not found:
            ids = {row["id"] for row in rows}
            if any(_slot(row) == slot or row["id"] in ids for row in _manual(root)["items"]):
                raise ValueError("与已审题库冲突")
            conn.execute("INSERT INTO papers VALUES (?,?,?,?,?,?,?)", (
                slot, digest, json.dumps(rows, ensure_ascii=False), source.name, source.license,
                released.isoformat(), now.isoformat()))
        if stamp:
            conn.execute("INSERT OR IGNORE INTO links VALUES (?,?)", (stamp, slot))
    return "present" if found else "added"


def _sync_source(root, source, now, loader, stop, outcomes):
    if source.type == "inbox":
        inbox = root / INBOX
        if inbox.is_symlink() or (hasattr(inbox, "is_junction") and inbox.is_junction()):
            raise ValueError("投递箱不能是链接")
        files = sorted(inbox.glob("*.json"))
        if len(files) > 500:
            raise ValueError("投递箱文件过多")
        if not files:
            outcomes.append("pending")
        for file in files:
            if stop.is_set():
                break
            try:
                outcomes.append(_register(root, source, _read(file), now, stop=stop))
            except Exception as exc:
                _record_error(outcomes, exc)
        return

    raw = loader(source.url)
    if source.type == "paper":
        outcomes.append(_register(root, source, raw, now, source.url, stop=stop))
        return

    entries = _index(source, raw)
    if not entries:
        outcomes.append("pending")
        return
    # Rotate the next scan past failed downloads too. A broken first page must not
    # starve a newly released set at the end of a busy directory.
    source_id = sha256(feeds.encode([source.name, source.url])).hexdigest()
    with _database(root, write=True) as conn:
        known = {r[0] for r in conn.execute("SELECT stamp FROM links")}
        cursor = conn.execute("SELECT offset FROM cursors WHERE source=?", (source_id,)).fetchone()
    offset = cursor[0] % len(entries) if cursor else 0
    fetched = 0
    resume = 0
    for i in range(len(entries)):
        pos = (offset + i) % len(entries)
        row = entries[pos]
        if stop.is_set():
            break
        try:
            link = Link.model_validate(row)
            date = link.date()
            if not date or date > now:
                outcomes.append("pending")
                continue
            location = _child(source.url, link.url)
            key = [source.name, location, date.isoformat(), link.sha256]
            stamp = sha256(feeds.encode(key)).hexdigest()
            if stamp in known:
                outcomes.append("present")
                continue
            if fetched == MAX_CHILDREN:
                resume = pos
                outcomes.append("pending")
                break
            fetched += 1
            body = loader(location)
            if link.sha256 and sha256(body).hexdigest() != link.sha256:
                raise ValueError("子卷校验失败")
            result = _register(root, source, body, now, location, stamp, stop)
            outcomes.append(result)
            if result != "pending":
                known.add(stamp)
        except Exception as exc:
            _record_error(outcomes, exc)
    if resume != offset and not stop.is_set():
        with _database(root, write=True) as conn:
            conn.execute("INSERT OR REPLACE INTO cursors VALUES (?,?)", (source_id, resume))


def _record_error(outcomes, exc):
    # Provider responses, signed URLs, local filenames and license text stay out of logs.
    logger.warning("CET source rejected (%s)", type(exc).__name__)
    outcomes.append("error")


def _check(root, *, now, loader, stop):
    outcomes = []
    interval = 30
    present = (root / MANIFEST).exists()
    if present:
        try:
            sources, minutes = _manifest(root)
            if any(not isinstance(s, dict) or s.get("type") != "inbox" for s in sources):
                interval = minutes * 60
            for spec in sources:
                if stop.is_set():
                    break
                try:
                    source = Source.model_validate(spec)
                    _sync_source(root, source, now, loader, stop, outcomes)
                except Exception as exc:
                    _record_error(outcomes, exc)
        except Exception as exc:
            _record_error(outcomes, exc)

    if "error" in outcomes:
        state = "partial" if "added" in outcomes or "present" in outcomes else "error"
    elif "pending" in outcomes:
        state = "pending"
    elif outcomes:
        state = "ok"
    else:
        state = "disabled"
    status = dict(configured=state != "disabled", state=state, added=outcomes.count("added"),
                  checked=now.isoformat())
    persist = present
    if not present and (root / DATABASE).is_file():
        with _database(root) as conn:
            prior = conn.execute("SELECT status FROM latest").fetchone() if conn else None
            persist = prior and json.loads(prior[0])["configured"]
    if not stop.is_set() and persist:
        with _database(root, write=True) as conn:
            conn.execute("INSERT OR REPLACE INTO latest VALUES (1,?)", (json.dumps(status),))
    return status, interval


def refresh(root: Path, *, loader=None):
    """One explicitly requested operator scan; the default loader is HTTPS-only."""
    return _check(Path(root), now=datetime.now(timezone.utc), loader=loader or feeds.fetch_approved,
                  stop=threading.Event())[0]


def start(root: Path):
    """Run one non-overlapping watcher per local server, without installing OS tasks."""
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            try:
                _, delay = _check(Path(root), now=datetime.now(timezone.utc), loader=feeds.fetch_approved,
                                  stop=stop)
            except Exception as exc:
                logger.warning("CET catalogue inaccessible (%s)", type(exc).__name__)
                delay = 900
            stop.wait(delay)

    worker = threading.Thread(target=watch, name="student-cet-refresh", daemon=True)
    worker.start()

    def shutdown():
        stop.set()
        worker.join(timeout=3)

    return shutdown


if __name__ == "__main__":
    from deeptutor.services.path_service import get_path_service
    print(json.dumps(refresh(get_path_service().workspace_root / "student_feeds")))
