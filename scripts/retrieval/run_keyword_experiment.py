"""Deterministic keyword evaluation over independent, source-authored relevance labels."""

from collections import defaultdict
from functools import partial
import hashlib
import json
from pathlib import Path
import re
from statistics import mean
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llama_index.core.schema import TextNode

from deeptutor.services.rag.eval.metrics import evaluate_hits
from deeptutor.services.rag.pipelines.llamaindex.academic_chunks import VERSION, chunk_markdown
from deeptutor.services.rag.pipelines.llamaindex.cahr import AcademicBM25, sufficiency
from deeptutor.services.rag.pipelines.llamaindex.retrievers import BM25_TOKEN_PATTERN

ARTIFACTS = ROOT / "docs-cn/phase-02-9"
DATASET = ROOT / "datasets/cahr"
SEED = 2901


def save(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n",
    )


def save_lines(path, data):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in data),
        encoding="utf-8", newline="\n",
    )


def corpus():
    documents, queries, qrels = [], [], []
    notes = json.loads((Path(__file__).with_name("course_notes.json")).read_text(encoding="utf-8"))
    for course, topic, title, passage, semantic, followup in notes:
        document = f"{course}-{topic}"
        split = "dev" if course in {"os", "db"} else "test"
        documents.append({
            "id": document, "course": course, "topic": topic, "title": title,
            "text": f"# {title}\n\n{passage}\n",
            "source_type": "SYNTHETIC", "license": "Apache-2.0",
        })
        for kind, query in (("exact", title), ("paraphrase", semantic), ("detail", followup)):
            qid = f"{document}-{kind}"
            queries.append({
                "id": qid, "text": query, "course": course, "family": document,
                "kind": kind, "split": split, "answerable": True,
            })
            qrels.append({"query": qid, "document": document, "relevance": 2})
    extra = [
        ("os", "noanswer", "Linux seccomp 通知中的 SECCOMP_IOCTL_NOTIF_ADDFD 返回值是什么？", []),
        ("net", "noanswer", "HTTP 429 在校园图书馆接口的数值限额是多少？", []),
        ("db", "noanswer", "MySQL 9.1 在这台实验机器的 WAL 配置文件放在哪里？", []),
        ("math", "noanswer", "求具体矩阵 A=[[2,3],[5,4]] 的特征值", []),
        ("physics", "noanswer", "请列出校园实验中的电磁感应实测数据", []),
        ("edu", "noanswer", "根据本班成绩数据估计形成性评价的效应量", []),
        ("net", "noanswer", "ζ光谱天文目录 QZXV-029", []),
        ("net", "exact", "HTTP 429 与 TCP/IP 拥塞控制各涉及什么调节？", ["net-http", "net-tcp"]),
        ("math", "formula", "Av = λv 且 v ≠ 0", ["math-eigen"]),
        ("physics", "formula", "ε=−dΦ/dt", ["physics-faraday"]),
        ("db", "code", "GROUP BY course HAVING COUNT(*) > 2", ["db-sql"]),
        ("net", "typo", "ＴＣＰ／ＩＰ 佣塞窗口", ["net-tcp"]),
        ("db", "code", "LEFT JOIN WHERE NULL", ["db-join"]),
    ]
    for index, (course, kind, text, keys) in enumerate(extra):
        qid = f"challenge-{index+1:02d}"
        queries.append({
            "id": qid, "text": text, "course": course,
            "family": keys[0] if keys else qid, "kind": kind,
            "split": "dev" if course in {"os", "db"} else "test", "answerable": bool(keys),
        })
        qrels.extend({"query": qid, "document": doc, "relevance": 2} for doc in keys)
    assert len({row["text"] for row in queries}) == len(queries)
    save_lines(DATASET / "documents.jsonl", documents)
    save_lines(DATASET / "queries.jsonl", queries)
    save_lines(DATASET / "qrels.jsonl", qrels)
    save(DATASET / "source-license-manifest.json", {
        "license": "Apache-2.0", "source_type": "SYNTHETIC",
        "definition": "Original AI-assisted learning exemplars authored for this experiment.",
        "document_ids": [row["id"] for row in documents],
    })
    save(DATASET / "split-manifest.json", {
        "version": "cahr-notes-1", "seed": SEED, "shuffle": False,
        "rule": "Group by course. Shared fixed corpus. OS and DB are development courses.",
        "dev": [row["id"] for row in queries if row["split"] == "dev"],
        "test": [row["id"] for row in queries if row["split"] == "test"],
        "exact_query_duplicates": 0,
    })
    return documents, queries, qrels


def nodes_for(docs, builder):
    return [
        TextNode(id_=f"{doc['id']}:{number}", text=chunk, metadata={"document": doc["id"]})
        for doc in docs
        for number, chunk in enumerate(builder(doc["text"]))
    ]


def flatten_metrics(query, ranking, relevant):
    hits = [{key} if key in relevant else set() for key in ranking]
    metrics = {}
    for cutoff in (1, 5, 10):
        row = evaluate_hits(query["id"], hits, len(relevant), cutoff).values()
        row.pop(f"map@{cutoff}")
        row[f"mrr@{cutoff}"] = row.pop("mrr")
        metrics.update(row)
    return metrics


def group_metrics(rows):
    positive = [row for row in rows if row["metrics"]]
    negative = [row for row in rows if row["metrics"] is None]
    refused = {"INSUFFICIENT", "RETRIEVAL_UNAVAILABLE", "UNKNOWN"}
    output = {"queries": len(rows), "answerable": len(positive), "unanswerable": len(negative)}
    if positive:
        output.update({
            key: round(mean(row["metrics"][key] for row in positive), 5)
            for key in positive[0]["metrics"]
        })
        output["false_refusal_rate"] = mean(row["sufficiency"] in refused for row in positive)
    if negative:
        output["no_answer_refusal_rate"] = mean(row["sufficiency"] in refused for row in negative)
    for p in (50, 95, 99):
        times = sorted(row["ms"] for row in rows)
        if times:
            output[f"p{p}_ms"] = round(times[round((len(times)-1) * p/100)], 4)
    return output


def evaluate(index, queries, gold):
    per_query = []
    for query in queries:
        start = time.perf_counter()
        hits = index.retrieve(query["text"], 10)
        outcome = sufficiency(query["text"], hits[:5], keyword_available=True, semantic_available=False)
        elapsed = 1000 * (time.perf_counter() - start)
        ranking = list(dict.fromkeys(hit.node.metadata["document"] for hit in hits))
        relevant = gold[query["id"]]
        per_query.append({
            "query": query["id"], "course": query["course"], "kind": query["kind"],
            "split": query["split"], "ranking": ranking, "gold": sorted(relevant),
            "sufficiency": outcome, "ms": elapsed,
            "metrics": flatten_metrics(query, ranking, relevant) if relevant else None,
        })
    return per_query


def performance(docs):
    result = []
    for size in (100, 1000, 10000):
        tracemalloc.start()
        start = time.perf_counter()
        nodes = [
            TextNode(id_=f"p-{i}", text=f"{docs[i % len(docs)]['text']}\n讲义副本编号 {i}")
            for i in range(size)
        ]
        index = AcademicBM25(nodes)
        build_ms = (time.perf_counter() - start) * 1000
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        durations = []
        for _ in range(30):
            start = time.perf_counter()
            assert index.retrieve("TCP/IP 拥塞窗口", 10)
            durations.append((time.perf_counter() - start) * 1000)
        durations.sort()
        result.append({
            "chunks": size, "node_and_index_build_ms": build_ms, "tracemalloc_peak_bytes": peak,
            "p50_ms": durations[15], "p95_ms": durations[28], "p99_ms": durations[29],
        })
    return result


def main():
    DATASET.mkdir(parents=True, exist_ok=True)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    documents, queries, qrels = corpus()
    hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(DATASET.iterdir()) if path.suffix in {".json", ".jsonl"}
    }
    save(ARTIFACTS / "dataset-manifest.json", {
        "version": "cahr-notes-1", "documents": len(documents), "queries": len(queries),
        "qrels": len(qrels), "sha256": hashes,
    })
    gold = defaultdict(set)
    for relation in qrels:
        gold[relation["query"]].add(relation["document"])
    stock = partial(re.compile(BM25_TOKEN_PATTERN).findall)
    whole = nodes_for(documents, lambda text: [text])
    structured = nodes_for(
        documents, lambda text: [chunk.text for chunk in chunk_markdown(text, target_chars=100)]
    )
    configurations = [
        ("upstream_tokenizer_proxy", whole, {"tokenizer": lambda text: stock(text.lower())}),
        ("cahr_keyword", whole, {}),
        ("without_terminology", whole, {"terminology": False}),
        ("structure_experimental", structured, {}),
    ]
    summaries, ranking = {}, {}
    for name, nodes, settings in configurations:
        rows = evaluate(AcademicBM25(nodes, **settings), queries, gold)
        ranking[name] = rows
        test = [row for row in rows if row["split"] == "test"]
        summaries[name] = {
            "chunks": len(nodes), "dev": group_metrics([r for r in rows if r["split"] == "dev"]),
            "test": group_metrics(test),
            "by_course": {key: group_metrics([r for r in test if r["course"] == key])
                          for key in sorted({row["course"] for row in test})},
            "by_kind": {key: group_metrics([r for r in test if r["kind"] == key])
                        for key in sorted({row["kind"] for row in test})},
        }
    save(ARTIFACTS / "per-query-results.json", ranking)
    save(ARTIFACTS / "experiment-results.json", {
        "experiment": "actual_local_keyword", "semantic_results": "BLOCKED_ENV",
        "chunker": VERSION, "bm25": {"method": "lucene", "k1": 1.2, "b": 0.75},
        "qa_labels": "authored before retrieval; no human assessor",
        "results": summaries, "performance": performance(documents),
    })
    print(f"Evaluated {len(queries)} queries on {len(documents)} bundled course notes.")


if __name__ == "__main__":
    main()
