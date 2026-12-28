"""Tests for offline research workbench, verification metadata, and student storage sections."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import student as student_router
from deeptutor.services.cn_study import photo_qa, research
from deeptutor.services.cn_study.student import SECTIONS, StudentStore


EN_PAPER = """Retrieval-Augmented Verification for Scientific Writing
Alice Zhang, Bob Li
NeurIPS 2025
doi:10.1145/1234567.8901234

Abstract
Scientific writing faces severe hallucination challenges when summarizing citations.

1. Method
We propose a deterministic cross-check framework that links every claim to exact PDF pages.

2. Experiments
We evaluate on the SciCite benchmark dataset with five strong baselines. Our method achieves Accuracy: 94.2% and F1: 0.89 on the test split.

3. Limitations
However, the evaluation is only conducted on English text and future work should support multilingual tables.
"""

ZH_PAPER = """面向高校课程的多智能体交叉核验方法
张三, 李四
软件学报 2026

摘要
针对课程问答中大模型易产生幻觉的问题，本文旨在构建可追溯核验框架。

2. 研究方法
本文提出双视图识别与符号验算结合的协作架构，对关键计算步骤进行独立复核。

3. 实验设定
我们在自建基准数据集上完成对比实验，准确率 91.5%，延迟 320 ms。

4. 局限性
当前方法仍受限于清晰排版文档，对复杂手写公式有待进一步优化。
"""


def test_parse_paper_english_and_chinese():
    en = research.parse_paper("rag-verify.pdf", EN_PAPER)
    assert en["title"] == "Retrieval-Augmented Verification for Scientific Writing"
    assert "Alice Zhang" in en["authors"]
    assert en["year"] == "2025"
    assert en["venue"] == "NeurIPS"
    assert en["doi"] == "10.1145/1234567.8901234"
    assert en["problem"]["page"] == 1
    assert en["method"]["quote"]
    assert en["experiment"]["quote"]
    assert en["limitations"]["quote"]
    assert any(m["name"].lower() == "accuracy" and "94.2%" in m["value"] for m in en["metrics"])
    assert "@article{" in en["bibtex"]
    assert "2025" in en["gbt7714"]

    zh = research.parse_paper("multi-agent.txt", ZH_PAPER)
    assert zh["title"] == "面向高校课程的多智能体交叉核验方法"
    assert zh["year"] == "2026"
    assert zh["venue"] == "软件学报"
    assert any(m["name"] == "准确率" and "91.5%" in m["value"] for m in zh["metrics"])
    assert "软件学报" in zh["gbt7714"]


def test_compare_papers_matrix():
    p1 = research.parse_paper("p1.txt", EN_PAPER)
    p2 = research.parse_paper("p2.txt", ZH_PAPER)
    res = research.compare_papers([p1, p2])
    assert len(res["columns"]) == 2
    assert [r["dimension"] for r in res["rows"]] == ["研究问题", "核心方法", "实验设定", "关键指标", "局限性"]
    assert "| 对比维度 |" in res["markdown"]
    assert "参考文献（GB/T 7714）" in res["markdown"]


def test_verify_draft_citations_metrics_and_dimensions():
    p1 = research.parse_paper("p1.txt", EN_PAPER)
    draft = (
        "According to [1], Accuracy reaches 94.2% on SciCite.\n"
        "Another draft claims [1] achieved Accuracy: 98.5%.\n"
        "As reported by [9], this method is unrelated.\n"
        "实验中将 5 m + 3 s 直接相加，且速度为 4 m/s²。\n"
        "Completely unsupported remark about Mars colonization."
    )
    res = research.verify_draft(draft, [p1])
    s = res["summary"]
    assert s["total"] == 5
    assert s["verified"] >= 1
    assert s["mismatch"] >= 1
    assert s["unverified"] >= 1
    assert s["citation_issues"] >= 1
    assert s["dimension_issues"] >= 2

    statuses = [item["status"] for item in res["items"]]
    assert "verified" in statuses
    assert "mismatch" in statuses
    assert "unverified" in statuses
    assert any("引用 [9]" in issue for item in res["items"] for issue in item["citationIssues"])
    assert any("量纲不一致" in issue for item in res["items"] for issue in item["dimensionIssues"])
    assert any("单位可疑" in issue for item in res["items"] for issue in item["dimensionIssues"])


def test_student_sections_and_research_routes(tmp_path, monkeypatch):
    assert "research" in SECTIONS
    assert "cards" in SECTIONS

    store = StudentStore(tmp_path, "local-admin", 1, "ws-1")
    rev_r = store.save("research", 0, {"papers": []})
    rev_c = store.save("cards", 0, {"items": []})
    assert rev_r == 1 and rev_c == 1
    assert "research" in store.read() and "cards" in store.read()

    app = FastAPI()
    monkeypatch.setattr(
        student_router,
        "get_current_user",
        lambda: type("U", (), {"id": "local-admin", "generation": 1})(),
    )
    monkeypatch.setattr(
        student_router,
        "get_path_service",
        lambda: type("P", (), {"get_user_root": lambda _self: tmp_path, "workspace_root": tmp_path})(),
    )
    monkeypatch.setattr(student_router, "current_workspace_id", lambda: "ws-1")
    app.include_router(student_router.create_router(lambda _resp: None))
    client = TestClient(app)

    # Stale tab guard returns 412 when identity header is missing
    assert client.post("/cn/v1/student/research/parse", json={"filename": "a.txt", "text": EN_PAPER}).status_code == 412

    headers = {"X-Student-Identity": store.identity}
    r1 = client.post("/cn/v1/student/research/parse", headers=headers, json={"filename": "a.txt", "text": EN_PAPER})
    assert r1.status_code == 200
    p1 = r1.json()
    p2 = client.post("/cn/v1/student/research/parse", headers=headers, json={"filename": "b.txt", "text": ZH_PAPER}).json()

    r2 = client.post("/cn/v1/student/research/compare", headers=headers, json={"papers": [p1, p2]})
    assert r2.status_code == 200
    assert len(r2.json()["rows"]) == 5

    r3 = client.post(
        "/cn/v1/student/research/verify",
        headers=headers,
        json={"draft": "According to [1], Accuracy: 94.2%.", "papers": [p1]},
    )
    assert r3.status_code == 200
    assert r3.json()["summary"]["verified"] == 1


def test_photo_qa_emits_verification_metadata(tmp_path):
    class FakeCourseStore:
        path = tmp_path / "cn_study.db"
        owner = "u1"

        def read(self):
            from contextlib import nullcontext
            return nullcontext(None)

    class FakeModel:
        def team(self, _progress):
            from contextlib import nullcontext

            def joint(**kwargs):
                if kwargs["kind"] == "read":
                    return {"answer": "求有向图通路"}
                return {
                    "answer": "共 32 条通路",
                    "roles": ["千问 · 双视图识别", "DeepSeek · 列式推导", "本机 · 矩阵乘方核对"],
                    "summary": "已通过像素与矩阵交叉验算",
                    "verified": "A^4 总和 = 32",
                }

            return nullcontext(joint)

    # Monkeypatch check_scope and _valid for unit isolation
    orig_check = photo_qa.check_scope
    photo_qa.check_scope = lambda db, scope, book: None
    try:
        out = photo_qa.solve(FakeCourseStore(), "c1", "", "求通路数", None, FakeModel(), progress=lambda _s: None)
        assert out["verification"]["deterministic_check"] is True
        assert out["verification"]["cross_model"] is True
        assert out["verification"]["verified_facts"] == "A^4 总和 = 32"
        assert "矩阵乘方核对" in " ".join(out["verification"]["roles"])
    finally:
        photo_qa.check_scope = orig_check
