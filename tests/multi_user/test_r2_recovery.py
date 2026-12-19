"""Offline recovery checks. All state lives inside mu_isolated_root."""
import secrets

import pytest

from deeptutor.core.errors import AccessError
from deeptutor.multi_user import identity, revocation
from scripts import campus_backup, campus_restore


@pytest.fixture
def recovery(mu_isolated_root, monkeypatch):
    data = mu_isolated_root / "data"
    auth = identity.AUTH_DIR
    auth.mkdir(parents=True, exist_ok=True)
    identity.SECRET_FILE.write_text(secrets.token_hex(32))
    revocation.initialize()
    identity.save_user("operator", "fixture")
    identity.save_user("old", "fixture")
    private = data / "user/workspace/file"
    private.parent.mkdir(parents=True)
    private.write_text("before")
    archive = campus_backup.build_backup(data, mu_isolated_root / "copies")
    private.write_text("current")
    old_users = identity.USERS_FILE.read_bytes()
    identity.delete_user("old")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    return data, archive, private, old_users


@pytest.mark.parametrize("case", ["missing", "corrupt", "ledger", "key", "identity", "mixed", "seal"])
def test_disagreeing_volumes(recovery, case):
    data, archive, private, old_users = recovery
    ledger = revocation.revoked_file()
    if case == "missing":
        ledger.unlink()
    if case == "corrupt":
        ledger.write_text("{")
    if case in {"ledger", "mixed"}:
        ledger.write_text("{}")
    if case == "key":
        identity.SECRET_FILE.write_text(secrets.token_hex(32))
    if case in {"identity", "mixed"}:
        identity.USERS_FILE.write_bytes(old_users)
    if case == "seal":
        ledger.with_suffix(".initialized").write_text("{}")
    with pytest.raises(SystemExit, match="revocation"):
        campus_restore.restore(archive, data, True)
    with pytest.raises(AccessError):
        revocation.is_revoked("old")
    assert private.read_text() == "current"


def test_interrupted_copy_blocks_use_and_retry(recovery, monkeypatch):
    from deeptutor.utils import fs_paths

    data, archive, private, _ = recovery
    def fail(*args):
        raise OSError("interrupted")

    monkeypatch.setattr(fs_paths, "copy_file", fail)
    with pytest.raises(OSError, match="interrupted"):
        campus_restore.restore(archive, data, True)
    assert (identity.AUTH_DIR / "restore.pending").is_file()
    with pytest.raises(SystemExit, match="Incomplete"):
        campus_restore.restore(archive, data, True)
    with pytest.raises(AccessError):
        revocation.is_revoked("old")
    assert private.read_text() == "current"


def test_success_preserves_deletion(recovery):
    data, archive, private, _ = recovery
    assert campus_restore.restore(archive, data, True) == 0
    assert private.read_text() == "before"
    assert revocation.is_revoked("old")
    assert not (identity.AUTH_DIR / "restore.pending").exists()
    assert identity.get_user("old") is None


def test_migration_requires_exact_independent_record(recovery, mu_isolated_root):
    import json

    directory = identity.AUTH_DIR
    marker = directory / "revoked.initialized"
    trusted = mu_isolated_root / "offline.json"
    original = marker.read_text()
    marker.write_text("{}")
    trusted.write_text(json.dumps({"revoked.json": "wrong"}))
    with pytest.raises(AccessError):
        revocation.migrate_verified_marker(directory, trusted)
    assert marker.read_text() == "{}"
    trusted.write_text(original)
    revocation.migrate_verified_marker(directory, trusted)
    revocation.verify_authority(directory)
    assert revocation.is_revoked("old")
