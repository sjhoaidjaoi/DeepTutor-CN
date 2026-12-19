from dataclasses import replace
import json
import math

import pytest
from llama_index.core.schema import NodeWithScore, TextNode

from deeptutor.services.embedding.config import (
    EmbeddingConfig,
    embedding_config_scope,
    text_batch_size,
)
from deeptutor.services.llm import request_budget
from deeptutor.services.rag.pipelines.llamaindex import cahr
from deeptutor.services.rag.pipelines.llamaindex.academic_chunks import chunk_markdown
from deeptutor.services.rag.service import RAGService
from scripts.retrieval.local_embedding_server import local_embedding_server


def test_academic_tokens_preserve_technical_atoms_and_formula_symbols():
    tokens = cahr.tokenize("ＴＣＰ／ＩＰ B+树 C++ 算法 Python HTTP 429 x₁ ≤ y² v1.7.5 main.py")
    assert set(tokens) >= {
        "tcp/ip", "b+", "树", "c++", "算法", "python", "http", "429",
        "x", "₁", "≤", "y", "²", "v1.7.5", "main.py",
    }


def test_bm25_against_lucene_formula():
    index = cahr.AcademicBM25([
        TextNode(id_="b", text="apple banana"),
        TextNode(id_="a", text="apple apple banana"),
        TextNode(id_="duplicate", text="apple apple banana"),
        TextNode(id_="nonmatch", text="berry"),
    ])
    hits = index.retrieve("apple", 10)
    assert [hit.node.node_id for hit in hits] == ["a", "b"]
    # Lucene omits the constant numerator k1 + 1.
    idf = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5))
    expected = idf * 2 / (2 + 1.2 * (0.25 + 0.75 * 3 / 2))
    assert hits[0].score == pytest.approx(expected)
    assert index.retrieve("absent", 10) == []
    assert cahr.AcademicBM25([]).retrieve("apple", 10) == []


def test_structure_chunking_preserves_source_offsets_and_atomic_blocks():
    source = "# Definition\n\nVelocity is the rate of change.\n\n## Example\n\n"
    formula = "$$\nv=\\frac{dx}{dt}\n$$"
    code = "```py\ndef velocity(dx, dt):\n    return dx / dt\n```"
    source += f"{formula}\n\n{code}\n\n# Summary\n\nUse units consistently.\n"
    chunks = chunk_markdown(source, target_chars=25)
    assert "".join(chunk.text for chunk in chunks) == source
    assert all(source[chunk.start:chunk.end] == chunk.text for chunk in chunks)
    assert any(formula in chunk.text and chunk.section == ("Definition", "Example") for chunk in chunks)
    assert any(code in chunk.text and chunk.section == ("Definition", "Example") for chunk in chunks)


def test_exact_match_bias_does_not_depend_on_path_score_scales():
    exact = NodeWithScore(node=TextNode(id_="exact", text="HTTP 429"), score=0.01)
    indirect = NodeWithScore(node=TextNode(id_="indirect", text="接口频率"), score=9.0)
    hits, explanation = cahr.fuse("HTTP 429", [exact], [indirect], top_k=1, enhanced=True)
    assert [hit.node.node_id for hit in hits] == ["exact"]
    assert explanation["paths"]["exact"] == {"keyword": 1}
    assert explanation["weights"]["keyword"] > explanation["weights"]["semantic"]


def test_model_batch_limit_preserves_other_dashscope_models():
    config = EmbeddingConfig(
        model="text-embedding-v3", api_key="test", binding="aliyun", batch_size=100,
    )
    assert text_batch_size(config) == 10
    assert text_batch_size(replace(config, model="qwen3-vl-embedding")) > 10


@pytest.mark.asyncio
async def test_real_loopback_index_preview_budget_identity_and_failed_publish(
    tmp_path, monkeypatch, record_property,
):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("DEEPTUTOR_HOME", str(home))
    monkeypatch.setenv("DEEPTUTOR_MODEL_RUNTIME_MODE", "offline_test")
    monkeypatch.setenv("DEEPTUTOR_MODEL_TEST_RUN_ID", "phase029-index-protocol")
    # LlamaIndex's default splitter can download tokenizer data on first use.
    # Character counting keeps this protocol check independent of model caches.
    import llama_index.core

    monkeypatch.setattr(llama_index.core, "global_tokenizer", list)
    monkeypatch.setattr(request_budget, "budget_path", lambda: tmp_path / "budget.sqlite3")
    budget = request_budget.BudgetConfig(enabled=True, global_max_calls=40, embedding_max_calls=40)
    monkeypatch.setattr(request_budget, "load_budget_config", lambda: budget)
    base = tmp_path / "knowledge_bases"
    raw = base / "course" / "raw"
    raw.mkdir(parents=True)
    first = raw / "networks.txt"
    second = raw / "math.txt"
    first.write_text("TCP/IP 网络拥塞控制。HTTP 429 表示服务端拒绝过量请求。", encoding="utf-8")
    second.write_text("矩阵的特征向量满足 Av=λv。", encoding="utf-8")
    service = RAGService(kb_base_dir=str(base), provider="llamaindex")

    with local_embedding_server() as (url, records, control):
        config = EmbeddingConfig(
            model="phase029-embedding", api_key="sk-test-local", binding="openai", dim=8,
            base_url=url, effective_url=url, profile_id="isolated-a", send_dimensions=True,
        )
        with embedding_config_scope(config):
            assert await service.initialize("course", [str(first), str(second)])
            assert sum(record["input_count"] for record in records) == 3
            before = len(records)
            keyword = await service.search("HTTP 429", "course", retrieval_preview="keyword")
            assert keyword["sources"][0]["source"] == "networks.txt"
            assert keyword["sources"][0]["source_digest"]
            assert len(records) == before
            hybrid = await service.search("HTTP 429", "course", retrieval_preview="cahr")
            assert hybrid["sources"][0]["source"] == "networks.txt"
            assert hybrid["preview"]["channels"] == {"keyword": "available", "semantic": "available"}
            assert len(records) == before + 1
        for incompatible in (
            replace(config, profile_id="isolated-b"),
            replace(config, model="different-model"),
            replace(config, dim=6),
        ):
            with embedding_config_scope(incompatible):
                before = len(records)
                mismatch = await service.search("HTTP 429", "course", retrieval_preview="semantic")
                assert mismatch["preview"]["channels"]["semantic"] == "index_identity_unverified"
                assert len(records) == before

        with embedding_config_scope(config):
            control["dimension"] = 7
            with pytest.raises(ValueError, match="expected 8 dimensions"):
                await service.initialize("course", [str(first)])
            control["dimension"] = 8
            preserved = await service.search("HTTP 429", "course", retrieval_preview="semantic")
            assert preserved["preview"]["index"]["version"] == hybrid["preview"]["index"]["version"]
            assert preserved["preview"]["channels"]["semantic"] == "available"
            third = raw / "sql.txt"
            third.write_text("SQL GROUP BY 可用 HAVING 子句筛选分组。", encoding="utf-8")
            before = len(records)
            assert await service.add_documents("course", [str(third)])
            assert [row["input_count"] for row in records[before:]] == [1, 1]
            updated = await service.search("SQL GROUP BY", "course", retrieval_preview="keyword")
            assert updated["sources"][0]["source"] == "sql.txt"
            assert updated["preview"]["index"]["version"] != preserved["preview"]["index"]["version"]
            budget = replace(budget, embedding_max_calls=0)
            before = len(records)
            blocked = await service.search("HTTP 429", "course", retrieval_preview="semantic")
            assert blocked["preview"]["channels"]["semantic"] == "budget_exhausted"
            assert len(records) == before
            first.unlink()
            removed = await service.search("HTTP 429", "course", retrieval_preview="keyword")
            assert removed["sources"] == []
        record_property("loopback_http_requests", json.dumps(records))
