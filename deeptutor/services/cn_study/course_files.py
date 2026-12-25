"""Ingest local course material without scheduling upstream cloud indexing."""
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4
from zipfile import BadZipFile

from . import sources
from .store import RevisionConflict

MAX_BYTES = 12 * 1024 * 1024
MAX_PAGES = 360
MAX_LINKS = 1080


def pdf_sections(raw):
    """Suppress repeated margins only, keep page IDs and numerical formula lines."""
    from collections import Counter
    pages={n:[v.strip() for v in s.splitlines() if v.strip()] for n,s in raw.items()}
    counts=Counter(s for lines in pages.values() if len(lines)>=4 for s in set(lines[:1]+lines[-1:]))
    out={}
    for n,lines in pages.items():
        clean=[]
        start=0
        # Some textbooks put the section number, title, print date and folio on separate lines.
        if len(lines)>4 and re.fullmatch(r"\d+(?:\.\d+)+",lines[0]) and "年" in lines[2] and lines[3].isdigit():
            clean.append(lines[0]+" "+lines[1])
            start=4
        for i,s in enumerate(lines[start:],start):
            if len(lines)>=4 and i in (0,len(lines)-1) and (
                (counts[s]>=max(3,len(pages)//3) and len(s)<42 and not s.endswith(("。","．")))
                or s.isdigit() or s.startswith("https://")):
                continue
            if (clean and re.fullmatch(r"\d+(?:\.\d+){1,4}",clean[-1])
                    and re.fullmatch(r"[\u4e00-\u9fff][\w ]{1,24}",s)):
                clean[-1]+=" "+s
            elif (clean and not _HEADING.match(clean[-1]) and not _HEADING.match(s)
                    and re.search(r"[\u4e00-\u9fff，、]$",clean[-1])
                    and re.match(r"[\u4e00-\u9fff]",s) and len(clean[-1])>=12
                    and len(clean[-1])+len(s)<480):
                clean[-1]+=s
            else:
                clean.append(s)
        out[n]="\n".join(clean)
    return out


_HEADING=re.compile(r"^(第[一二三四五六七八九十百\d]+[章节]|\d+(?:\.\d+){1,4})\s*([\u4e00-\u9fffA-Za-z][^。，．]{1,39})$")


def pages(data, kind):
    if kind not in sources.FORMATS or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Unsupported size or type")
    try:
        if kind == ".pdf":
            import pymupdf
            with sources._pdf_lock, pymupdf.open(stream=data, filetype="pdf") as doc:
                if not doc.is_pdf or doc.needs_pass or len(doc) > MAX_PAGES:
                    raise ValueError
                raw = {}
                for i, p in enumerate(doc, 1):
                    text = p.get_text()
                    if len(text) > 24000:
                        raise ValueError
                    raw[i] = text
        elif kind == ".pptx":
            first, count = sources._office(data, kind, 1)
            if count > 60 or len(first) > 24000:
                raise ValueError
            raw = {1:first}
            for i in range(2, count+1):
                part, _ = sources._office(data, kind, i)
                if len(part) > 24000:
                    raise ValueError
                raw[i] = part
        else:
            text = sources._office(data,kind,1,full_text=True)[0] if kind == ".docx" else data.decode("utf-8-sig")
            if len(text) > MAX_PAGES*3000 or "\x00" in text:
                raise ValueError
            raw = {i//3000+1:text[i:i+3000] for i in range(0, len(text), 3000)}
    except (BadZipFile, RuntimeError, OSError, KeyError, SyntaxError, IndexError, TypeError, ValueError) as e:
        raise ValueError("Cannot parse file") from e
    if sum(len(t) for t in raw.values()) > 1080000:
        raise ValueError
    if kind==".pdf":
        raw=pdf_sections(raw)
    result = {n: t.strip() for n,t in raw.items() if re.search(r"\w", t)}
    if not result:
        raise ValueError("No text")
    return result


def destination(course):
    """Write only to a managed, visible library in this workspace."""
    from deeptutor.multi_user.knowledge_access import current_kb_manager
    from deeptutor.services.workspace.resources import current_resources

    if sources.current_learning_policy() is not None or not re.fullmatch("[0-9a-f]{32}", course):
        raise LookupError
    manager = current_kb_manager()
    name = "CN-Study-" + course
    base = manager.base_dir
    folder = base/name
    raw = folder/"raw"
    if not folder.exists():
        if current_resources().knowledge_bases is not None or manager.get_kb_entry(name):
            raise LookupError
        raw.mkdir(parents=True)
        manager.register_knowledge_base(name, description="课程资料原文")
    if raw.resolve() != raw.absolute() or not raw.is_dir():
        raise LookupError
    keys = [k for k, v in sources.libraries().items() if v == name and sources._directory(k) == folder]
    if len(keys) != 1:
        raise LookupError
    return keys[0], raw


def upload(store, course, revision, filename, data):
    if not re.fullmatch(r"[\w（）() .-]{1,120}", filename) or filename.startswith("."):
        raise ValueError("Invalid name")
    kind = Path(filename).suffix.lower()
    parsed = pages(data, kind)
    digest = sha256(data).hexdigest()
    name = f"{digest[:12]}-{Path(filename).stem}{kind}"
    scope = (store.owner, course)
    created = None
    try:
        with store.write() as db:
            row = db.execute("SELECT revision FROM courses WHERE owner=? AND id=? AND archived=0",
                             scope).fetchone()
            if row is None:
                raise LookupError
            if row[0] != revision:
                raise RevisionConflict("STALE_COURSE")
            key, root = destination(course)
            target = root/name
            if target.exists():
                # Never overwrite an earlier upload or a different managed file.
                sources.validate_citation(dict(kb=key,filename=name,page=1,digest=digest))
            else:
                with target.open("xb") as f:
                    created = target
                    f.write(data)
            added = 0
            for number in parsed:
                added += db.execute(
                    "INSERT OR IGNORE INTO citations VALUES(?,?,?,?,?,?,?,?)",
                    (store.owner,uuid4().hex,course,key,name,number,digest,"")).rowcount
                citation = db.execute(
                    "SELECT id FROM citations WHERE owner=? AND course_id=? AND kb=? AND filename=? "
                    "AND page=? AND digest=? AND doubt_id=''", (*scope,key,name,number,digest)
                ).fetchone()[0]
                db.execute("INSERT OR REPLACE INTO lesson_pages VALUES(?,?,?,?)",
                           (store.owner, citation, digest, parsed[number]))
            if added:
                db.execute("UPDATE courses SET revision=revision+1 WHERE owner=? AND id=?",scope)
            return dict(added=added, pages=len(parsed), filename=name, kb=key)
    except BaseException:
        if created is not None:
            created.unlink(missing_ok=True)
        raise


def _markdown(text):
    """Strip presentation syntax without evaluating markup or following links."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    fenced = ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(("\x60\x60\x60","~~~")):
            if not fenced or s.startswith(fenced):
                fenced = "" if fenced else s[:3]
            continue
        if fenced or s.startswith(("===","!!!","???","{{","{%","--8<","<img")):
            continue
        if re.fullmatch(r"[|: \-]+",s):
            continue
        if re.search(r"代码[如所]|代码[：:]|以下代码|&nbsp;",s):
            continue
        s = re.sub(r"!\[[^]]*\]\([^)]*\)", "", s)
        s = re.sub(r"\[([^]]+)\]\([^)]*\)",r"\1",s)
        s = re.sub(r"</?[a-zA-Z][^>]*>|\*\*|\x60", "", s)
        yield re.sub(r"^(?:[-*>]|\d+\.)\s+", "", s)


def _structured(text,kind):
    """Keep context within a single pinned page. Never synthesize source IDs."""
    path=[]
    pending=""
    header=""
    display=False
    lines=_markdown(text) if kind==".md" else text.splitlines()
    for line in lines:
        s=line.strip()
        if s=="$$":
            display=not display
            continue
        heading=re.match(r"^(#{1,6})\s+(.+)$",s) if kind==".md" else None
        if kind==".pdf" and (match:=_HEADING.match(s)):
            heading=(None,"#"*(1+match[1].count(".")),s)
        section=" / ".join(v for _,v in path)
        if pending and (heading or not s or s.startswith("|")):
            yield section,pending,False
            pending=""
        if heading:
            depth=len(heading[1])
            path=[(n,v) for n,v in path if n<depth]+[(depth,heading[2][:60])]
            header=""
            continue
        if not s:
            header=""
            continue
        if s.startswith("|") and s.endswith("|"):
            if not header:
                header=" · ".join(c.strip() for c in s.strip("|").split("|"))[:90]
                continue
            section=(section+" / "+header).strip(" /")
        else:
            header=""
        if pending:
            s=pending+s
            pending=""
        if s.endswith(("，","、","（")) and len(s)<170:
            pending=s
            continue
        yield section,s,display or (kind==".pdf" and bool(re.search(r"[=∑∫∂≈]",s)) and len(re.findall(r"[\u4e00-\u9fff]",s))<5)
    if pending:
        yield " / ".join(v for _,v in path),pending,False


def passages(db, scope, selected="", *, documents_in_scope=None):
    """Read each visible source once, and never use unlinked pages as candidates."""
    sql = ("SELECT c.*,p.body FROM citations c LEFT JOIN lesson_pages p ON p.owner=c.owner "
           "AND p.citation=c.id AND p.digest=c.digest WHERE c.owner=? AND c.course_id=? " +
           ("AND id=? " if selected else "") + "ORDER BY c.rowid DESC LIMIT ?")
    args = (*scope,selected,MAX_LINKS) if selected else (*scope,MAX_LINKS)
    documents = {}
    total = 0
    for row in db.execute(sql, args):
        doc = row["kb"],row["filename"],row["digest"]
        if documents_in_scope is not None and doc not in documents_in_scope:
            continue
        if doc not in documents:
            documents[doc] = None
            try:
                if total >= 48 * 1024 * 1024:
                    continue
                _, kind, data, _ = sources._read(doc[0], doc[1], row["page"], doc[2])
                total += len(data)
                documents[doc] = (kind,data,{})
            except (OSError, LookupError, ValueError):
                continue
        if documents[doc] is None:
            continue
        kind, data, cache = documents[doc]
        text = row["body"]
        if text is None:  # Legacy manually pinned materials have no precomputed page.
            if "pages" not in cache:
                try:
                    cache["pages"] = pages(data, kind)
                except (ValueError, OSError):
                    cache["pages"] = {}
            text = cache["pages"].get(row["page"], "")
        for section,line,formula in _segments(text,kind):
            line = " ".join(line.split())
            for start in range(0,len(line),200):
                part = line[start:start+200]
                # Each retrieved quote must support an unambiguous, reversible blank.
                if (len(part) >= 6 and "____" not in part
                        and re.search(r"[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]{2,}", part)):
                    yield dict(ref=row["id"],filename=row["filename"],page=row["page"],
                               digest=row["digest"], quote=part, section=section, formula=formula)


def _segments(text,kind):
    for section,line,formula in _structured(text,kind):
        for part in re.split(r"(?<=[。！？!?；．])",line):
            yield section,part,formula
