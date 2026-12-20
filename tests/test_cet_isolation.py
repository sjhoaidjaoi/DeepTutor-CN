"""Keep ordinary exam progress separate from independent C1 evidence."""
from deeptutor.services.cn_study.store import DoubtStore
from deeptutor.services.cn_study.student import StudentStore


def test_cet_submission_and_retry_do_not_write_c1(tmp_path):
    scope = (tmp_path, "sample", "1", "course")
    exams, study = StudentStore(*scope), DoubtStore(*scope)
    with study.write() as db:
        baseline = list(db.iterdump())
    for revision in range(2):
        data = {"records": {"q": {"attempts": revision + 1, "misses": 1, "wrong": revision == 0}}}
        assert exams.save("exams", revision, data) == revision + 1
        assert exams.read()["exams"]["data"] == data
        with study.read() as db:
            assert db.execute("SELECT COUNT(*) FROM c1_events").fetchone()[0] == 0
            assert list(db.iterdump()) == baseline
