"""Phase 02.8: attachment store session isolation and path traversal guards."""

from __future__ import annotations

import asyncio

from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore


def test_cross_session_attachment_is_not_resolvable(tmp_path):
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    url = asyncio.run(
        store.put(
            session_id="session-a",
            attachment_id="att-1",
            filename="原始 图片.png",
            data=b"\x89PNG\r\n\x1a\nsynthetic",
            mime_type="image/png",
        )
    )
    assert url.startswith("/files/attachments/session-a/att-1/")

    resolved_a = store.resolve_path(
        session_id="session-a", attachment_id="att-1", filename="原始 图片.png"
    )
    assert resolved_a is not None and resolved_a.exists()

    # Same attachment id from another session must not resolve.
    assert (
        store.resolve_path(session_id="session-b", attachment_id="att-1", filename="原始 图片.png")
        is None
    )


def test_traversal_segments_are_rejected(tmp_path):
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    asyncio.run(
        store.put(
            session_id="session-a",
            attachment_id="att-1",
            filename="a.png",
            data=b"data",
            mime_type="image/png",
        )
    )
    for attachment_id, filename in (
        ("../session-b/att-1", "a.png"),
        ("att-1", "../../etc/passwd"),
        ("att-1", "..\\..\\secret.png"),
    ):
        assert (
            store.resolve_path(
                session_id="session-a", attachment_id=attachment_id, filename=filename
            )
            is None
        )


def test_delete_attachment_removes_only_that_attachment(tmp_path):
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    asyncio.run(store.put(session_id="s", attachment_id="one", filename="1.png", data=b"1"))
    asyncio.run(store.put(session_id="s", attachment_id="two", filename="2.png", data=b"2"))
    asyncio.run(store.delete_attachment("s", "one"))
    assert store.resolve_path(session_id="s", attachment_id="one", filename="1.png") is None
    assert store.resolve_path(session_id="s", attachment_id="two", filename="2.png") is not None
