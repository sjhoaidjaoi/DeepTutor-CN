"""Offline recovery must keep evidence and execution while excluding live authority."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tarfile
from uuid import uuid4

import pytest

from deeptutor.services.cn_study import training
from deeptutor.services.cn_study.store import DoubtStore
from scripts import campus_backup


def seed(tmp_path):
    home = tmp_path / "source"
    store = DoubtStore(home / "data/user", "local-admin", None, "")
    store.save(uuid4().hex, dict(course="算法", term="秋", question="为何空栈？", source="讲义"))
    cid = store.catalog()[0]["id"]
    kb = home / "data/knowledge_bases"
    raw = kb / "DS/raw"
    raw.mkdir(parents=True)
    (raw / "notes.txt").write_text("notes", encoding="utf8")
    (kb / "kb_config.json").write_text(json.dumps({"knowledge_bases": {"DS": {
        "path": "DS", "description": "", "rag_provider": "llamaindex"}}}), encoding="utf8")
    (home / "data/user/settings").mkdir()
    (home / "data/user/settings/private.json").write_text("excluded")
    return home, store, cid


def test_app_backup_retains_study_db(tmp_path):
    home, store, _ = seed(tmp_path)
    archive = campus_backup.build_backup(home / "data", tmp_path / "out")
    with tarfile.open(archive) as tar:
        assert "data/user/cn_study.db" in tar.getnames()


def test_personal_recovery_preserves_paused_plan_and_rejects_overwrite(tmp_path):
    from scripts.cn_study_recovery import snapshot, restore
    home, original, cid = seed(tmp_path)
    def call(store, action, **args):
        command = dict(action=action, minutes=15, goal="stack", focus=["pop", "mixed"],
                       exclude=[], locked=[], request_id=uuid4().hex)
        return training.run(store, cid, command | args, now=1000)

    preview = call(original, "plan")
    saved = call(original, "save", preview_id=preview["preview_id"])
    started = call(original, "begin", condition="pop", plan_revision=saved["execution"]["revision"])
    graded = call(original, "submit", attempt_id=started["active"]["id"], answer="8,EMPTY",
                  plan_revision=started["execution"]["revision"])
    second = call(original, "begin", condition="mixed", plan_revision=graded["execution"]["revision"])
    paused = call(original, "pause", plan_revision=second["execution"]["revision"])
    bundle, fresh = tmp_path / "backup", tmp_path / "fresh"
    with closing(sqlite3.connect(original.path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE doubts SET question='wal-only'")
        db.commit()
        digest = snapshot(home, bundle)
        before = original.path.read_bytes()
        restore(bundle, fresh, digest)
        assert original.path.read_bytes() == before
    new = DoubtStore(fresh / "data/user", "local-admin", None, "")
    assert not (fresh / "data/user/settings").exists()
    assert (fresh / "data/knowledge_bases/DS/raw/notes.txt").read_text() == "notes"
    assert new.list_all()[0]["question"] == "wal-only"
    assert DoubtStore(new.path.parent, "local-admin", "new", "").catalog() == []
    assert DoubtStore(new.path.parent, "local-admin", None, "other").catalog() == []
    loaded = call(new, "resume")
    assert loaded["history"] == paused["history"]
    assert loaded["execution"] == paused["execution"]
    continued = call(new, "continue", plan_revision=loaded["execution"]["revision"])
    result = call(new, "submit", attempt_id=second["active"]["id"], answer="4",
                  plan_revision=continued["execution"]["revision"])
    assert len(result["execution"]["completed"]) == 2
    assert call(original, "resume")["execution"]["state"] == "paused"
    with pytest.raises(FileExistsError):
        restore(bundle, fresh, digest)
    with pytest.raises(FileExistsError):
        snapshot(home, bundle)


@pytest.mark.parametrize("defect", ["wrong_hash", "missing", "corrupt", "unlisted", "escape"])
def test_failed_restore_never_publishes_partial_data(tmp_path, defect):
    from scripts.cn_study_recovery import snapshot, restore
    home, _, _ = seed(tmp_path)
    bundle, target = tmp_path / "backup", tmp_path / "target"
    digest = snapshot(home, bundle)
    if defect == "wrong_hash":
        digest = "0" * 64
    if defect == "missing":
        (bundle / "data/user/cn_study.db").unlink()
    if defect == "corrupt":
        (bundle / "data/knowledge_bases/DS/raw/notes.txt").write_text("bad")
    if defect == "unlisted":
        (bundle / "credentials.txt").write_text("extra")
    if defect == "escape":
        path = bundle / "manifest.json"
        doc = json.loads(path.read_bytes())
        doc["files"]["../other"] = "0" * 64
        path.write_text(json.dumps(doc))
        digest = sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        restore(bundle, target, digest)
    assert not target.exists() and not (tmp_path / "other").exists()


@pytest.mark.parametrize("problem", ["linked", "damaged", "multi", "authority"])
def test_no_snapshot_of_unsafe_data(tmp_path, problem):
    from scripts.cn_study_recovery import snapshot
    home, store, _ = seed(tmp_path)
    if problem == "linked":
        os.link(store.path, tmp_path / "hardlink.db")
    if problem == "damaged":
        store.path.write_bytes(b"damaged")
    if problem == "multi":
        DoubtStore(store.path.parent, "other", "gen", "").course_change(
            "", 0, "create", {"course": "DS", "term": ""})
    if problem == "authority":
        (home / "data/system/auth").mkdir(parents=True)
        (home / "data/system/auth/users.json").write_text("{}")
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        snapshot(home, tmp_path / "out")
    assert not (tmp_path / "out").exists()
