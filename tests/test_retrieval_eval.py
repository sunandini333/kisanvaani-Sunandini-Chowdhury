"""
The golden retrieval set and eval/eval_retrieval.py: dataset integrity, metric arithmetic,
the extra_filter added to KnowledgeStore.search, and an end-to-end run on the test index.
No recall thresholds here: CI uses the hashing embedder, so quality is tracked through the
reports in eval/results/, not asserted.
"""

from __future__ import annotations

import collections
import importlib.util
import json
from types import SimpleNamespace

import pytest

from src import data_hygiene as dh
from src.knowledge_store import load_manifest

SPEC = importlib.util.spec_from_file_location("eval_retrieval", dh.REPO_ROOT / "eval" / "eval_retrieval.py")
er = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(er)

GOLDEN = dh.REPO_ROOT / "eval" / "golden_retrieval_dataset.json"


@pytest.fixture(scope="module")
def golden():
    return er.load_dataset(GOLDEN)[0]


def test_golden_set_shape(golden):
    raw = json.loads(GOLDEN.read_text(encoding="utf-8"))["queries"]
    assert 20 <= len(golden) <= 25
    for q in raw:
        assert {"id", "query", "language", "category", "expected_doc_ids"} <= set(q)
        assert q["language"] in {"en", "hi", "hinglish"}
    counts = collections.Counter(q["language"] for q in golden)
    assert set(counts) == {"en", "hi", "hinglish"} and min(counts.values()) >= 6
    assert len({q["id"] for q in golden}) == len(golden)


def test_golden_ground_truth_exists_in_manifest_and_index(golden, knowledge_store):
    docs = set(load_manifest()["doc_id"])
    assert all(d in docs for q in golden for d in q["expected_doc_ids"])
    assert er.validate_ground_truth(golden, knowledge_store) == []      # every chunk id is indexed


def test_devanagari_queries_are_devanagari(golden):
    for q in golden:
        has_deva = any("ऀ" <= ch <= "ॿ" for ch in q["query"])
        assert has_deva == (q["language"] == "hi"), q["id"]


def test_csv_dataset_selects_only_knowledge_rows():
    queries, info = er.load_dataset(dh.REPO_ROOT / "eval" / "eval_questions_extended.csv")
    assert info["format"] == "csv" and len(queries) == 39
    assert {q["language"] for q in queries} >= {"en", "hi", "hinglish"}             # hi-en renamed
    q030 = next(q for q in queries if q["id"] == "Q030")
    assert q030["expected_doc_ids"] == ["KB-SCH-DRIP-2025"]
    assert q030["metadata_filter"] == {"is_current": [True, False]}               # historical question


def _hit(doc, chunk=0):
    return SimpleNamespace(doc_id=doc, chunk_index=chunk, filename=f"{doc}.x", score=0.5, is_current=True)


def test_metric_arithmetic():
    q = {"expected_doc_ids": ["A", "B"], "expected_chunk_ids": ["B:2"]}
    m = er.score_query(q, [_hit("C"), _hit("A"), _hit("A", 1), _hit("D"), _hit("B", 2)], top_k=5)
    assert m["recall@1"] == 0 and m["recall@3"] == 0.5 and m["recall@5"] == 1.0
    assert m["mrr@5"] == 0.5 and m["first_relevant_rank"] == 2
    assert m["chunk_recall@5"] == 1.0 and m["chunk_mrr@5"] == 0.2
    miss = er.score_query({"expected_doc_ids": ["Z"], "expected_chunk_ids": []}, [_hit("A")], top_k=5)
    assert miss["mrr@5"] == 0 and miss["first_relevant_rank"] is None
    assert er.percentile([10, 20, 30, 40, 50], 95) == pytest.approx(48.0)


def test_extra_filter_on_search(knowledge_store):
    q = "drip subsidy rate for other farmers circular"
    current_only = {h.doc_id for h in knowledge_store.search(q, top_k=10)}
    assert "KB-SCH-DRIP-2025" not in current_only
    both = {h.doc_id for h in knowledge_store.search(q, top_k=32, extra_filter={"is_current": [True, False]})}
    assert "KB-SCH-DRIP-2025" in both
    old = knowledge_store.search(q, top_k=5, extra_filter={"is_current": False})
    assert old and {h.doc_id for h in old} == {"KB-SCH-DRIP-2025"}
    crop = knowledge_store.search("spray", top_k=5, extra_filter={"crop": ["paddy", "cotton"]})
    assert crop and {h.doc_id for h in crop} <= {"KB-CROP-PAD-EN", "KB-CROP-COT-EN"}


def test_end_to_end_report(golden, knowledge_store, tmp_path):
    results = er.evaluate(knowledge_store, golden, top_k=5)
    args = SimpleNamespace(top_k=5, tag="pytest")
    report = er.build_report(args, GOLDEN, {"format": "json"}, {"embedder": knowledge_store.embedder.name},
                             results, [])
    overall = report["metrics"]["overall"]
    assert overall["n"] == len(golden)
    for key in ("recall@1", "recall@3", "recall@5", "mrr@5", "latency_mean_ms", "latency_p95_ms"):
        assert key in overall
    assert overall["recall@1"] <= overall["recall@3"] <= overall["recall@5"]
    assert set(report["metrics"]["by_language"]) == {"en", "hi", "hinglish"}
    assert all(f["retrieved_doc_ids"] is not None for f in report["failed_queries"])
    assert len(results[0]["metrics"]["retrieved"]) == 5
    json.dumps(report, ensure_ascii=False)                                         # serialisable
