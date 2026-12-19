"""Read exact pages from visible, locally managed personal knowledge bases."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from threading import Lock
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import fromstring

from deeptutor.core.errors import AccessError
from deeptutor.knowledge.kb_types import supports_local_raw_files
from deeptutor.multi_user import knowledge_access as kb
from deeptutor.multi_user.learning_access import current_learning_policy
from deeptutor.services.rag.live_document import checked_bytes
from deeptutor.services.rag.source_visuals import page_image, source_file

FORMATS = {".pdf", ".md", ".txt", ".docx", ".pptx"}
MAX_BYTES = 64 * 1024 * 1024
_pdf_lock = Lock()


def libraries() -> dict[str, str]:
    # A chat surface grant alone does not grant material access.
    if current_learning_policy() is not None:
        return {}
    return {
        item["id"]: item["name"] for item in kb.list_visible_knowledge_bases()
        if not item.get("assigned") and item.get("available", True)
    }


def _directory(key: str) -> Path:
    if key not in libraries():
        raise LookupError
    try:
        resource = kb.resolve_kb(key)
        manager = kb.manager_for_resource(resource)
        if not supports_local_raw_files(manager.get_kb_entry(resource.name)):
            raise LookupError
        root = manager.get_knowledge_base_path(resource.name)
    except AccessError as exc:
        raise LookupError from exc
    if root.resolve() != root.absolute() or (root / "raw").is_symlink():
        raise LookupError
    return root


def documents(key: str) -> list[str]:
    raw = _directory(key) / "raw"
    return sorted(
        p.relative_to(raw).as_posix() for p in raw.rglob("*")
        if p.suffix.lower() in FORMATS and p.is_file() and p.resolve() == p.absolute()
        and p.stat().st_nlink == 1
    )


def _xml(archive: ZipFile, path: str):
    with archive.open(path) as document:
        buf = document.read(8_000_001)
    if len(buf) > 8_000_000:
        raise ValueError
    return fromstring(buf)


def _office(data: bytes, kind: str, page: int, *, full_text: bool = False) -> tuple[str, int]:
    with ZipFile(BytesIO(data)) as archive:
        if kind == ".pptx":
            # Slide part numbers remain unchanged when a presentation is reordered.
            rels = _xml(archive, "ppt/_rels/presentation.xml.rels")
            targets = {r.attrib["Id"]: r.attrib["Target"] for r in rels
                       if r.get("Type", "").endswith("/slide") and not r.get("TargetMode") == "External"}
            deck = _xml(archive, "ppt/presentation.xml")
            slides = [node for node in deck.findall("./{*}sldIdLst/{*}sldId")]
            if not 1 <= page <= len(slides):
                raise ValueError
            reference = next((value for key, value in slides[page - 1].attrib.items()
                              if key.endswith("}id")), "")
            target = targets[reference].removeprefix("/ppt/")
            if not re.fullmatch(r"slides/slide[0-9]+\.xml", target):
                raise ValueError
            path = "ppt/" + target
        else:
            path = "word/document.xml"
        tree = _xml(archive, path)
        lines = [
            "".join(node.text or "" for node in p.iter() if node.tag.endswith("}t"))
            for p in tree.iter() if p.tag.endswith("}p")
        ]
        if kind == ".pptx":
            return "\n".join(lines), len(slides)
        if full_text:
            return "\n".join(lines), 1
        return _section("\n".join(lines), page)


def _section(text: str, page: int) -> tuple[str, int]:
    # Sections are explicit text offsets, never pretend they are printed pages.
    count = max(1, (len(text) + 2999) // 3000)
    if not 1 <= page <= count:
        raise ValueError
    return text[(page - 1) * 3000:page * 3000], count


def _read(key: str, filename: str, page: int, expected: str):
    if page < 1 or any(part in ("", ".", "..") for part in filename.split("/")):
        raise ValueError
    if ":" in filename or "\\" in filename:
        raise ValueError
    root = _directory(key)
    file = source_file(root, filename)
    kind = file.suffix.lower()
    if kind not in FORMATS or file.relative_to(root / "raw").as_posix() != filename:
        raise ValueError
    data = checked_bytes(file, limit=MAX_BYTES)
    digest = sha256(data).hexdigest()
    if expected and digest != expected:
        raise ValueError("Changed material")
    return root, kind, data, digest


def validate_citation(row) -> None:
    """Recheck the pinned file and its visibility without rendering a page."""
    _read(row["kb"], row["filename"], row["page"], row["digest"])


def inspect(key: str, filename: str, page: int, expected: str = "") -> dict:
    root, kind, data, digest = _read(key, filename, page, expected)
    result = {"digest": digest, "image": None, "count": None}
    if kind == ".pdf":
        with _pdf_lock:
            record, image = page_image(root, filename, page, expected_hash=digest)
        result.update(text=record["text"], image="data:" + record["mime_type"] +
                      ";base64," + b64encode(image).decode("ascii"))
    elif kind in {".docx", ".pptx"}:
        try:
            result["text"], result["count"] = _office(data, kind, page)
        except (BadZipFile, KeyError, SyntaxError, RuntimeError) as exc:
            raise ValueError("Unreadable office document") from exc
    else:
        result["text"], result["count"] = _section(data.decode("utf-8-sig"), page)
    return result
