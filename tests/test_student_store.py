"""06-V student data boundaries. All writes stay below pytest's isolated tmp_path."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from threading import Barrier
from types import SimpleNamespace

import pytest

from deeptutor.services.cn_study import student
from deeptutor.services.cn_study.student import Conflict, Exhausted, StudentStore


@pytest.fixture
def store(tmp_path):
    return StudentStore(tmp_path / "student-home", "student-A", 1, "math")


def peer(store, user="student-A", generation=1, workspace="math"):
    return StudentStore(store.path.parent, user, generation, workspace)


def board_item(key=None):
    return SimpleNamespace(id=key, contest="example", title="一起刷题", contact="站内联系")


def test_read_only_absent_home_does_not_create_files(store):
    assert store.read() == {}
    assert store.count() == 0
    assert store.teams() == []
    assert not store.path.parent.exists()


def test_document_scope_and_optimistic_locking(store):
    value = {"title": "考试错题", "answers": ["A", None, 1]}
    assert store.save("exams", 0, value) == 1
    assert peer(store).read() == {"exams": {"revision": 1, "data": value}}
    assert store.save("notes", 0, {"pages": []}) == 1
    assert peer(store).save("exams", 1, {"correct": 4}) == 2
    with pytest.raises(Conflict):
        store.save("exams", 1, {"correct": 0})
    for other in (peer(store, "student-B"), peer(store, generation=2), peer(store, workspace="data")):
        assert other.read() == {}
        with pytest.raises(Conflict):
            other.save("exams", 2, {})
        assert other.save("notes", 0, {"private": True}) == 1
    assert store.read() == {
        "exams": {"revision": 2, "data": {"correct": 4}},
        "notes": {"revision": 1, "data": {"pages": []}},
    }


def test_bad_values_or_too_many_utf8_bytes_rejected_before_write(store, monkeypatch):
    monkeypatch.setattr(student, "LIMIT", 10)
    for area, value in (("other", {}), ("notes", float("nan")), ("exams", "四个汉字")):
        with pytest.raises(ValueError):
            store.save(area, 0, value)
    assert not store.path.exists()


def race(fn, workers=6):
    gate = Barrier(workers)

    def submit(i):
        gate.wait(timeout=10)
        try:
            return fn(i)
        except (Conflict, Exhausted) as exc:
            return type(exc)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(submit, range(workers)))


def test_concurrent_save_allows_exactly_one_same_revision(store):
    store.save("notes", 0, {})
    results = race(lambda i: peer(store).save("notes", 1, {"attempt": i}))
    assert results.count(2) == 1
    assert results.count(Conflict) == 5
    assert store.read()["notes"] == {"revision": 2, "data": {"attempt": results.index(2)}}


def test_daily_allowance_is_atomic_across_workspaces(store):
    # Includes cold concurrent SQLite creation and reservation under independent connections.
    results = race(lambda i: peer(store, workspace=str(i)).count((str(i), "notes", 2)))
    assert results.count(Exhausted) == 4
    assert sorted(v for v in results if isinstance(v, int)) == [1, 2]
    assert store.count() == 2
    assert peer(store, "student-B").count() == 0
    assert peer(store, generation=2).count() == 0


def test_duplicate_and_ambiguous_requests_are_not_replayed_after_restart(store, monkeypatch):
    t = datetime(2030, 3, 31, 23, 59, tzinfo=student.CN)
    monkeypatch.setattr(student, "now", lambda: t)
    assert store.count(("q1", "exams", 4)) == 1
    assert store.count(("q2", "growth", 4)) == 2
    peer(store, "student-B").finish("q1", "complete")
    store.finish("q2", "failed")
    with store.connect() as connection:
        assert dict(connection.execute("SELECT id, status FROM requests")) == {
            "q1": "pending", "q2": "failed"
        }
    assert peer(store, workspace="science").count() == 2
    with pytest.raises(Conflict):
        peer(store, workspace="history").count(("q2", "contests", 4))
    assert store.count() == 2
    t += timedelta(minutes=1)
    assert store.count() == 0
    with pytest.raises(Conflict):
        store.count(("q1", "notes", 4))
    assert store.count(("q3", "notes", 4)) == 1


def test_board_shared_only_in_scope_and_only_creator_can_withdraw(store):
    row = store.teams(board_item())[0]
    assert row["mine"] is True
    assert set(row) == {"id", "mine", "contact", "title", "contest", "created"}
    other = peer(store, user="student-B")
    assert other.teams() == [{**row, "mine": False}]
    assert peer(store, workspace="arts").teams() == []
    for stranger in (other, peer(store, generation=2), peer(store, workspace="arts")):
        with pytest.raises(LookupError):
            stranger.teams(board_item(row["id"]))
    assert store.teams(board_item(row["id"])) == []
    assert other.teams() == []


def test_board_limit_and_expiry_are_owner_scoped_and_read_only(store, monkeypatch):
    t = datetime(2030, 2, 1, tzinfo=student.CN)
    monkeypatch.setattr(student, "now", lambda: t)
    for _ in range(15):
        store.teams(board_item())
    with pytest.raises(Exhausted):
        store.teams(board_item())
    assert len(peer(store, "student-B").teams(board_item())) == 16
    t += timedelta(days=61)
    before = store.path.read_bytes()
    assert store.teams() == []
    assert store.path.read_bytes() == before
    assert len(store.teams(board_item())) == 1


def test_policy_fails_closed_for_missing_permits_or_unusable_tiers(monkeypatch):
    # Mock the module's environment reader, never change actual model flags or send requests.
    config = {"default": "basic", "accounts": {"student-A": "school"},
              "tiers": {"school": {"daily": 5, "models": {"exams": "local-test"}},
                        "basic": {"daily": 1, "models": {"notes": "local-test"}}}}
    env = {
        "CAMPUS_MODEL_STOP": "0", "DEEPTUTOR_CN_ASSISTANT": "1",
        "DEEPTUTOR_MODEL_BUDGET_ENABLED": "1", "DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED": "1",
        "DEEPTUTOR_CN_ALLOWANCES": json.dumps(config),
    }
    monkeypatch.setattr(student, "os", SimpleNamespace(getenv=env.get, environ=env))
    assert student.policy("student-A")["daily"] == 5
    assert student.policy("student-B")["tier"] == "basic"
    for key in list(env):
        saved = env.pop(key)
        assert student.policy("student-A")["enabled"] is False
        env[key] = saved
    env["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "offline_test"
    assert not student.policy("student-A")["enabled"]
    env.pop("DEEPTUTOR_MODEL_RUNTIME_MODE")
    for value in ("not-json", "{}", json.dumps({**config, "tiers": {
            "school": {"daily": 501, "models": {}}}})):
        env["DEEPTUTOR_CN_ALLOWANCES"] = value
        assert not student.policy("student-A")["enabled"]
