"""Campus document receipts. Never infer a missing index receipt on read."""
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from deeptutor.multi_user.campus import active_user, campus
from deeptutor.multi_user.execution import checkpoint


def _id(value):
    return sha256(value.encode()).hexdigest()


def receipt(kb, path, *, deleting=False):
    from .source_pages import source_digest

    kb = Path(kb).resolve()
    raw = kb / "raw"
    candidate = Path(path).absolute()
    path = candidate.resolve(strict=True)
    if candidate != path or candidate.is_symlink():
        raise ValueError("Linked document")
    key = path.relative_to(raw).as_posix()
    if raw.is_symlink() or raw.resolve() != raw or not path.is_file():
        raise ValueError("Invalid document")
    scope = _id(str(kb.parent))
    doc = _id(json.dumps([scope, kb.name, key]))
    marker = kb / ".document-epochs" / doc
    if marker.is_symlink() or marker.resolve() != marker:
        raise ValueError("Invalid document marker")
    try:
        epoch = marker.read_bytes().decode()
    except FileNotFoundError:
        epoch = "initial"
    stat = path.stat()
    if stat.st_nlink != 1:
        raise ValueError("Linked document")
    digest = source_digest(path)
    after = path.stat()
    if (stat.st_ino, stat.st_mtime_ns, stat.st_size) != (
        after.st_ino, after.st_mtime_ns, after.st_size
    ):
        raise ValueError("Document changed")
    if epoch != "initial" and not deleting:
        retired = json.loads(epoch)
        if (retired["source_digest"] == digest and retired["inode"] == stat.st_ino
                and retired["mtime"] == stat.st_mtime_ns):
            # Tombstone was committed but unlink failed or the process crashed.
            raise ValueError("Retired document")
    version = _id(f"{doc}:{epoch}:{stat.st_ino}:{stat.st_mtime_ns}:{digest}")
    return dict(document_id=doc, document_version=version, document_key=key,
                source_digest=digest, kb_name=kb.name, workspace_id=scope)


def require_versioned_provider(provider):
    if campus() and provider != "llamaindex":
        raise PermissionError("Provider lacks versioned document receipts")


def writable_kb(kb):
    if not campus():
        return
    from deeptutor.multi_user.knowledge_access import assert_writable

    active_user()
    kb = Path(kb).resolve()
    allowed = assert_writable(kb.name)
    if allowed.assigned or allowed.base_dir.resolve() != kb.parent or allowed.name != kb.name:
        raise PermissionError("Knowledge base is not writable")


def invalidate(kb, path):
    if not campus():
        return
    from deeptutor.multi_user.execution import sensitive_io

    writable_kb(kb)
    actor = active_user()
    stat = path.stat()
    old = receipt(kb, path, deleting=True)
    folder = kb / ".document-epochs"
    with sensitive_io(actor):
        folder.mkdir(exist_ok=True)
        if folder.resolve() != kb.resolve() / folder.name:
            raise ValueError("Invalid epoch directory")
        tmp = folder / uuid4().hex
        with tmp.open("x", encoding="utf8") as stream:
            json.dump(dict(old, nonce=tmp.name, vectors="rebuild_required",
                           inode=stat.st_ino, mtime=stat.st_mtime_ns), stream)
        tmp.replace(folder / old["document_id"])
        current = path.stat()
        if (stat.st_ino, stat.st_mtime_ns) != (current.st_ino, current.st_mtime_ns):
            raise PermissionError("Document replaced during deletion")
        path.unlink()
    from .pipelines.llamaindex.storage import evict_kb

    evict_kb(kb)


def snapshot(kb, files):
    if not campus() or kb is None:
        return {}
    writable_kb(kb)
    checkpoint()
    return {Path(p).resolve(): receipt(kb, p) for p in files}


def stamp(kb, documents, before):
    if not before:
        return
    active_user()
    checkpoint()
    if snapshot(kb, before) != before:
        raise PermissionError("Document changed during parsing")
    for document in documents:
        path = document.metadata.get("file_path")
        if not path or Path(path).resolve() not in before:
            raise PermissionError("Unknown document origin")
        fields = before[Path(path).resolve()]
        document.metadata.update(fields)
        for excluded in (document.excluded_embed_metadata_keys, document.excluded_llm_metadata_keys):
            excluded.extend(k for k in fields if k not in excluded)


def live_hits(kb, hits):
    if not campus():
        return hits
    from deeptutor.multi_user.knowledge_access import resolve_kb, admin_kb_base_dir

    actor = active_user()
    checkpoint()
    kb = Path(kb).resolve()
    ref = ("admin:kb:" if kb.parent == admin_kb_base_dir().resolve() else "") + kb.name
    resource = resolve_kb(ref)
    if resource.base_dir.resolve() != kb.parent or resource.name != kb.name:
        raise PermissionError("Knowledge scope changed")
    verified = {}
    result = []
    for hit in hits:
        meta = hit.node.metadata or {}
        path = meta.get("file_path")
        if not isinstance(path, str) or not path:
            continue
        try:
            if path not in verified:
                verified[path] = receipt(kb, kb / "raw" / path)
            if all(meta.get(k) == v for k, v in verified[path].items()):
                result.append(hit)
        except (ValueError, OSError):
            continue
    if actor != active_user():
        raise PermissionError("Owner changed")
    checkpoint()
    return result


def current_version(kb, path, expected=None):
    """None selects the current raw file. A reference must carry its own version."""
    if not campus():
        return ""
    active_user()
    checkpoint()
    version = receipt(kb, path)["document_version"]
    if expected is not None and expected != version:
        raise ValueError("Expired document reference")
    return version


def checked_bytes(path, *, limit):
    """Read one regular source handle and reject replacements and linked aliases."""
    import os
    import stat

    path = Path(path).absolute()
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or path.resolve(strict=True) != path or before.st_size > limit):
        raise ValueError("Unsafe source")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened) or opened.st_nlink != 1:
            raise ValueError("Source replaced")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if (len(data) != before.st_size or after.st_nlink != 1
                or before.st_mtime_ns != after.st_mtime_ns
                or not os.path.samestat(after, path.lstat()) or path.resolve() != path):
            raise ValueError("Source changed")
        return data


def retire_kb(kb):
    """Detach one owned directory atomically. Remaining tickets are retryable."""
    from deeptutor.multi_user.execution import sensitive_io
    from .pipelines.llamaindex.storage import evict_kb

    kb = Path(kb).absolute()
    if kb.resolve(strict=True) != kb or kb.is_symlink():
        raise PermissionError("Linked knowledge base")
    actor = active_user()
    with sensitive_io(actor):
        writable_kb(kb)
        ticket = kb.parent.parent / (".retired-kb-" + uuid4().hex)
        kb.rename(ticket)
        evict_kb(kb)
    return ticket


def purge_retired(ticket):
    import re
    import shutil
    from deeptutor.multi_user.knowledge_access import current_kb_manager
    from deeptutor.utils.fs_paths import extended_path

    active_user()
    root = Path(current_kb_manager().base_dir).resolve().parent
    if (ticket.parent != root or ticket.resolve() != ticket or ticket.is_symlink()
            or not re.fullmatch(r"\.retired-kb-[a-f0-9]{32}", ticket.name)):
        raise PermissionError("Invalid cleanup ticket")
    if ticket.exists():
        shutil.rmtree(extended_path(ticket))


def compact_vectors_offline(kb):
    """Maintenance only, with all index writers stopped. Keep unknown records."""
    from deeptutor.multi_user.execution import sensitive_io
    from deeptutor.services.file_io import atomic_write_json
    from .index_versioning import list_kb_versions
    from .pipelines.llamaindex.storage import evict_kb

    if not campus():
        raise PermissionError("Campus maintenance only")
    kb = Path(kb).absolute()
    if kb.resolve(strict=True) != kb:
        raise PermissionError("Linked knowledge base")
    actor = active_user()
    writable_kb(kb)
    removed = 0
    scope = _id(str(kb.parent))
    for entry in list_kb_versions(kb):
        target = Path(entry["storage_path"]) / "default__vector_store.json"
        if not target.exists():
            continue
        if not target.is_relative_to(kb) or target.resolve() != target:
            raise PermissionError("Invalid vector store")
        original = checked_bytes(target, limit=target.stat().st_size)
        store = json.loads(original)
        versions = {}
        stale = []
        for node, meta in store["metadata_dict"].items():
            key = meta.get("document_key")
            if (not key or meta.get("workspace_id") != scope or meta.get("kb_name") != kb.name
                    or Path(key).is_absolute() or ".." in Path(key).parts
                    # SimpleVectorStore overwrites document_id with ref_doc_id.
                    or meta.get("file_path") != str(kb / "raw" / key)
                    or not meta.get("document_version")):
                continue
            if key not in versions:
                source = kb / "raw" / key
                try:
                    versions[key] = receipt(kb, source)["document_version"]
                except FileNotFoundError:
                    if source.exists() or source.is_symlink():
                        raise
                    versions[key] = None
            if versions[key] != meta["document_version"]:
                stale.append(node)
        if not stale:
            continue
        for node in stale:
            for field in ("metadata_dict", "embedding_dict", "text_id_to_ref_doc_id"):
                store[field].pop(node, None)
        with sensitive_io(actor):
            writable_kb(kb)
            if checked_bytes(target, limit=len(original)) != original:
                raise ValueError("Concurrent vector store modification")
            atomic_write_json(target, store)
            evict_kb(kb)
        removed += len(stale)
    return removed
