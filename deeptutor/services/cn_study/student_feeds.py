"""Operator-only acquisition. Web requests can read approved releases, never fetch URLs."""
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import socket
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def https(value):
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.port not in (None, 443) or "\\" in value or any(c.isspace() for c in value)):
        raise ValueError("需要 HTTPS 正式地址")
    return value


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True,
                              str_max_length=6000, strict=True, str_min_length=1)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")


class Question(Item):
    subject: str
    chapter: str
    stem: str
    options: list[str] = Field(max_length=15)
    answer: str
    explanation: str
    source: str
    difficulty: Literal["基础", "进阶", "挑战"]
    kind: Literal["单选", "听力", "翻译", "写作", "简答"]
    year: int | None = Field(None, ge=1900, le=2100)
    month: Literal[6, 12] | None = None
    paper: int | None = Field(None, ge=1, le=99)
    position: int | None = Field(None, ge=1, le=150)
    section: str | None = Field(None, max_length=120)
    passage: str | None = None
    audio: str | None = None
    transcript: str | None = None
    url: str | None = None

    @model_validator(mode="after")
    def check(self):
        if self.url:
            https(self.url)
        if self.audio:
            https(self.audio)
        if any((self.month, self.paper, self.position, self.section)):
            if (self.subject not in ("英语四级", "英语六级")
                    or not all((self.year, self.month, self.paper, self.position, self.section))):
                raise ValueError("四六级套卷元数据不完整")
        if self.year and self.year > datetime.now().year:
            raise ValueError
        n = len(self.options)
        if self.kind in ("单选", "听力"):
            if (n < 2 or n != len(set(self.options)) or len(self.answer) != 1
                    or self.answer not in "ABCDEFGHIJKLMNO"[:n] or (self.kind == "听力" and not self.transcript)):
                raise ValueError("选项、答案或听力原文不完整")
        elif n:
            raise ValueError("主观题不应含选项")
        return self


class Contest(Item):
    title: str
    url: str
    tags: list[str] = Field(max_length=50)
    majors: list[str] = Field(max_length=100)
    summary: str
    organizer: str | None = None
    location: str | None = None
    published: str | None = None
    open: str | None = None
    deadline: str | None = None
    deadlineScope: Literal["national", "campus"] | None = None
    registrationStatus: Literal["withdrawn", "unavailable"] | None = None
    date: str | None = None
    registration: str | None = Field(default=None, alias="register")
    requirements: str | None = None
    rules: str | None = None
    result: str | None = None
    format: str | None = None
    resources: str | None = None

    @field_validator("url", "registration")
    @classmethod
    def check_url(cls, value):
        return https(value) if value else value

    @model_validator(mode="after")
    def chronological(self):
        from .student import CN
        def instant(s):
            dt = datetime.fromisoformat(s)
            return dt if dt.tzinfo else dt.replace(tzinfo=CN)
        if self.open and self.deadline and instant(self.open) > instant(self.deadline if len(self.deadline) > 10 else self.deadline+"T23:59:59"):
            raise ValueError("报名时间冲突")
        return self

    @field_validator("open", "deadline", "date", "published")
    @classmethod
    def check_time(cls, value):
        if value:
            if not re.fullmatch(r"\d{4}-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d))?", value):
                raise ValueError
            parsed = datetime.fromisoformat(value)
            if len(value) != 10 and not parsed.tzinfo:
                raise ValueError("需带时区")
        return value


class Embedded(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        self.active = tag == "script" and dict(attrs).get("id") == "student-feed"

    def handle_endtag(self, tag):
        self.active = False

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def parse(raw):
    if raw.startswith((b"%PDF-", b"\x89PNG", b"\xff\xd8")):
        from .student_files import extract
        text = extract(raw)
    else:
        text = raw.decode("utf-8-sig")
    if text.lstrip().startswith("<"):
        parser = Embedded()
        parser.feed(text)
        text = "".join(parser.parts)
    return json.loads(text)


def _public_address(url):
    host = urlsplit(https(url)).hostname.encode("idna").decode("ascii")
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ip_address(info[4][0]) for info in answers]
    if not addresses or any(not a.is_global or a.is_multicast for a in addresses):
        raise ValueError("拒绝内网来源")
    return host, addresses[0]


def _download(response, cutoff):
    from time import monotonic

    if (response.status_code != 200
            or response.headers.get("content-encoding", "identity") != "identity"):
        raise ValueError("来源不可用")
    out = bytearray()
    for chunk in response.iter_raw():
        out.extend(chunk)
        if len(out) > 4_000_000 or monotonic() > cutoff:
            raise ValueError("来源过大")
    return bytes(out)


def fetch(url):
    """Compatibility loader for manually specified review pages."""
    from time import monotonic
    import httpx

    _public_address(url)
    cutoff = monotonic() + 30
    with httpx.stream("GET", url, follow_redirects=False, trust_env=False, timeout=12,
                      headers={"Accept-Encoding": "identity"}) as response:
        return _download(response, cutoff)


def fetch_approved(url):
    """Pin automatic directory and child downloads to a pre-validated public IP."""
    from time import monotonic
    import httpx

    host, address = _public_address(url)
    target = str(address) if address.version == 4 else f"[{address}]"
    authority = f"[{host}]" if ":" in host else host
    endpoint = urlsplit(url)._replace(netloc=target, fragment="").geturl()
    cutoff = monotonic() + 30
    with httpx.Client(follow_redirects=False, trust_env=False, timeout=12) as client:
        with client.stream("GET", endpoint, extensions={"sni_hostname": host},
                           headers={"Accept-Encoding": "identity", "Host": authority}) as response:
            return _download(response, cutoff)


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid4().hex + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def encode(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode()


def validate(area, entries):
    cls = {"exams": Question, "contests": Contest}[area]
    if not isinstance(entries, list) or len(entries) > 2500:
        raise ValueError("来源格式错误")
    ids, stems, rows = {}, {}, []
    for value in entries:
        row = cls.model_validate(value).model_dump(exclude_none=True, by_alias=True)
        key = re.sub(r"\s+", "", row.get("stem", row["id"])).casefold()
        if "position" in row:
            # Two sets may share prompts. A paper uses its physical position, not a stem hash.
            key = tuple(row[k] for k in ("subject", "year", "month", "paper", "position"))
            if key in stems and stems[key] != row:
                raise ValueError("套卷题号冲突")
        if row["id"] in ids and ids[row["id"]] != row:
            raise ValueError("重复编号冲突")
        ids[row["id"]] = row
        if key in stems:
            original = stems[key]
            if any(row.get(f) != original.get(f) for f in ("options", "answer", "transcript")):
                raise ValueError("同题答案冲突")
            continue
        stems[key] = row
        rows.append(row)
    return rows


def collect(root: Path, area, sources, loader=fetch):
    entries, evidence = [], []
    for s in sources:
        needed = "print" if area == "exams" else "publish"
        if s.get("rights") != needed or not s.get("license", "").strip():
            raise ValueError("缺少采集与分发许可")
        url = https(s["url"])
        from .student_sources import labelled_paper, rows_from_web
        raw = loader(url)
        if s.get("format") == "html":
            values = rows_from_web(s, raw, area)
        elif area == "exams" and s.get("format") == "paper":
            values = labelled_paper(s, raw)
        else:
            values = parse(raw)
        if not isinstance(values, list) or not values:
            raise ValueError
        entries.extend(values)
        evidence.append({"url": url, "license": s["license"], "count": len(values)})
    if not evidence:
        raise ValueError
    data = encode({"items": validate(area, entries), "evidence": evidence})
    if len(data) > 5_000_000:
        raise ValueError
    digest = hashlib.sha256(data).hexdigest()
    atomic(root / (area + ".review.json"), data)
    return digest


def publish(root, area, digest):
    content = (root / (area + ".review.json")).read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("待审内容已改变")
    payload = json.loads(content)
    data = dict(items=validate(area, payload["items"]), updated=datetime.now(timezone.utc).isoformat())
    if area == "exams":
        from .cet_sync import publish_manual
        publish_manual(root, data)
    else:
        atomic(root / (area + ".json"), encode(data))


def published(root, area):
    path = root / (area + ".json")
    if area == "exams":
        from .cet_sync import catalogue
        return catalogue(root)
    if not path.is_file():
        return {"items": [], "updated": ""}
    payload = json.loads(path.read_bytes())
    return dict(items=validate(area, payload["items"]), updated=payload["updated"])
