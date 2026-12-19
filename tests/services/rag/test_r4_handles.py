from pathlib import Path

import pytest

from deeptutor.services.rag.live_document import checked_bytes


def test_link_and_swap(tmp_path, monkeypatch):
    source = tmp_path / "src"
    other = tmp_path / "other"
    source.write_bytes(b"one")
    other.write_bytes(b"two")
    assert checked_bytes(source, limit=3) == b"one"
    alias = tmp_path / "alias"
    alias.hardlink_to(source)
    with pytest.raises(ValueError):
        checked_bytes(source, limit=3)
    alias.unlink()
    original = Path.open

    def swap(path, *args, **kwargs):
        if path == source:
            other.replace(source)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", swap)
    with pytest.raises(ValueError):
        checked_bytes(source, limit=3)


def test_symlink_parent(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "source").write_bytes(b"one")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        checked_bytes(link / "source", limit=3)
