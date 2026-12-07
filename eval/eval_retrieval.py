"""
eval_retrieval.py — golden retrieval evaluation for the KisanVaani knowledge index (Qdrant).

Measures the retriever the services actually use, src.knowledge_store.KnowledgeStore.search
(the same call behind services/rag_service POST /search and retrieval.LocalBackend), so a
change to retrieval (e.g. hybrid dense+sparse with RRF, a reranker) is measured by re-running
this script with a new --tag, without touching the script.

    python eval/eval_retrieval.py                                   # golden set, top-5, tag "baseline"
    python eval/eval_retrieval.py --tag hybrid_rrf --compare eval/results/retrieval_baseline.json
    python eval/eval_retrieval.py --dataset eval/eval_questions_extended.csv --tag csv_baseline
    EMBED_DOWNLOAD=true python eval/eval_retrieval.py --rebuild --tag bge_m3   # fresh bge-m3 index

Index used
----------
default    the existing collection: QDRANT_URL (server) or QDRANT_PATH (embedded), collection
           QDRANT_COLLECTION (src/settings.py), opened with KnowledgeStore.open_existing, i.e.
           with the embedder named in the points' `embedder` payload field. An index built before
           that field existed falls back to get_embedder() auto-selection; the report says so.
--rebuild  a fresh index in a temporary embedded Qdrant (your collection is not touched), built
           from the data pack with get_embedder(): BAAI/bge-m3 when its weights are cached or
           EMBED_DOWNLOAD=true, else multilingual-e5-large if cached, else the hashing embedder
           (CI=true always uses hashing). The resolved embedder is recorded in the report.

Datasets
--------
*.json   golden set (eval/golden_retrieval_dataset.json): id, query, language (en|hi|hinglish),
         category, expected_doc_ids, optional expected_chunk_ids ("<doc_id>:<chunk_index>") and
         metadata_filter ({payload_key: value | [values]}, passed to search(extra_filter=...)).
*.csv    eval/eval_questions_extended.csv: rows whose expected_sources name a knowledge document
         (filenames mapped to doc_ids via manifest.csv); structured tables / feeds are ignored.
         language hi-en is reported as "hinglish"; category = the row's domain. A historical
         question (is_historical_query) includes superseded documents, as the agents do.

Metrics (document level; k = --top-k chunks retrieved)
-------
Recall@n  share of expected doc_ids present among the documents of the top-n chunks
MRR@k     mean of 1 / rank of the first chunk whose doc_id is expected (0 if none in top k)
chunk-level Recall@k / MRR@k are also reported for queries with expected_chunk_ids.
Latency   wall time of each search call (query expansion + embedding + Qdrant), after one
          warm-up query that is not counted; mean and p95 in ms.
Failed    queries with Recall@3 == 0, printed with expected vs retrieved doc_ids.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import logging
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src import data_hygiene as dh  # noqa: E402
from src import settings  # noqa: E402
from src.knowledge_store import (KnowledgeStore, get_embedder, is_historical_query,  # noqa: E402
                                 load_manifest, open_qdrant_client)

DEFAULT_DATASET = REPO_ROOT / "eval" / "golden_retrieval_dataset.json"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
CUTOFFS = (1, 3, 5)
LANGUAGE_ALIASES = {"hi-en": "hinglish", "hinglish": "hinglish"}
_PHOTO_NOTE = __import__("re").compile(r"\[photo:[^\]]*\]\s*")

log = logging.getLogger("kisanvaani.eval_retrieval")


# ---------------------------------------------------------------------------
# Datasets
# ---------------------------------------------------------------------------

def load_dataset(path: Path) -> tuple[list[dict], dict]:
    """Normalised query dicts + dataset info. Both formats yield the same keys."""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data["queries"] if isinstance(data, dict) else data
        queries = [{
            "id": q["id"], "query": q["query"],
            "language": LANGUAGE_ALIASES.get(q["language"], q["language"]),
            "category": q.get("category") or "uncategorised",
            "expected_doc_ids": list(q["expected_doc_ids"]),
            "expected_chunk_ids": list(q.get("expected_chunk_ids") or []),
            "metadata_filter": q.get("metadata_filter") or None,
        } for q in rows]
        info = {"format": "json", "name": data.get("name") if isinstance(data, dict) else path.stem}
    elif path.suffix.lower() == ".csv":
        filename_to_doc = {Path(r["path"]).name: r["doc_id"] for r in load_manifest().to_dict(orient="records")}
        queries = []
        with open(path, encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                docs = [filename_to_doc[s.strip()] for s in row.get("expected_sources", "").split("|")
                        if s.strip() in filename_to_doc]
                if not docs:
                    continue                       # answered from tables/feeds only: not a RAG row
                text = _PHOTO_NOTE.sub("", row["question"]).strip()
                queries.append({
                    "id": row["qid"], "query": text,
                    "language": LANGUAGE_ALIASES.get(row["language"], row["language"]),
                    "category": row.get("domain") or "uncategorised",
                    "expected_doc_ids": list(dict.fromkeys(docs)), "expected_chunk_ids": [],
                    "metadata_filter": {"is_current": [True, False]} if is_historical_query(text) else None,
                })
        info = {"format": "csv", "name": path.stem, "rag_rows_selected": len(queries)}
    else:
        raise SystemExit(f"unsupported dataset format: {path.suffix} (use .json or .csv)")
    if not queries:
        raise SystemExit(f"{path}: no evaluable queries")
    ids = [q["id"] for q in queries]
    if len(ids) != len(set(ids)):
        raise SystemExit(f"{path}: duplicate query ids")
    return queries, info


def validate_ground_truth(queries: list[dict], store: KnowledgeStore) -> list[str]:
    """Every expected doc_id must exist in the manifest; chunk ids are checked against the index
    (a mismatch means the chunker changed: doc-level metrics stay valid, chunk-level do not)."""
    known_docs = set(load_manifest()["doc_id"])
    problems = []
    for q in queries:
        unknown = [d for d in q["expected_doc_ids"] if d not in known_docs]
        if unknown:
            raise SystemExit(f"{q['id']}: unknown expected_doc_ids {unknown} (not in manifest.csv)")
    wanted = {c for q in queries for c in q["expected_chunk_ids"]}
    if wanted:
        indexed = set()
        for doc_id in {c.rsplit(":", 1)[0] for c in wanted}:
            indexed |= {f"{h.doc_id}:{h.chunk_index}" for h in store.get_document_chunks(doc_id)}
        missing = sorted(wanted - indexed)
        if missing:
            problems.append(f"expected_chunk_ids not in the index (chunking changed?): {missing}")
    return problems


# ---------------------------------------------------------------------------
# Index
# ---------------------------------------------------------------------------

def open_store(rebuild: bool) -> tuple[KnowledgeStore, dict, list[str]]:
    warnings = []
    if rebuild:
        from src.runtime import extract_documents_tolerant

        tmp = Path(tempfile.mkdtemp(prefix="kv_eval_qdrant_"))
        client = open_qdrant_client(url=None, path=tmp)
        store = KnowledgeStore(client, get_embedder(), settings.COLLECTION)
        documents = extract_documents_tolerant()
        if len(documents) < len(load_manifest()):
            warnings.append(f"only {len(documents)} of {len(load_manifest())} documents extracted "
                            "(is Tesseract installed for the scanned circular?)")
        store.rebuild(documents)
        source = {"mode": "rebuild", "qdrant": f"embedded (temporary) {tmp}", "embedder_source": "get_embedder()"}
    else:
        client = open_qdrant_client()
        if not client.collection_exists(settings.COLLECTION):
            raise SystemExit(f"collection {settings.COLLECTION!r} not found: run scripts/ingest.py or use --rebuild")
        store = KnowledgeStore.open_existing(client, settings.COLLECTION)
        points, _ = client.scroll(settings.COLLECTION, limit=1, with_payload=True)
        named = points[0].payload.get("embedder")
        embedder_source = "payload" if named else "auto (index has no 'embedder' payload field)"
        if not named:
            warnings.append(f"legacy index without an 'embedder' payload field: querying with the "
                            f"auto-selected {store.embedder.name!r}. If that is not the model the index "
                            "was built with, results are meaningless; re-run scripts/ingest.py or use --rebuild.")
        source = {"mode": "existing", "qdrant": settings.QDRANT_URL or f"embedded {settings.QDRANT_PATH}",
                  "embedder_source": embedder_source}
    info = client.get_collection(settings.COLLECTION)
    vectors = info.config.params.vectors
    dim = vectors["dense"].size if isinstance(vectors, dict) else vectors.size
    if getattr(store.embedder, "dim", dim) != dim:
        raise SystemExit(f"embedder {store.embedder.name} has dim {store.embedder.dim}, index has {dim}")
    desc = store.describe()
    if desc["mode"] != "hybrid":
        warnings.append("legacy dense-only index (one unnamed vector): re-run scripts/ingest.py "
                        "to build the hybrid dense+sparse index")
    stages = ["glossary + intent-cue expansion", "is_current filter"]
    stages += ["dense+sparse prefetch", "RRF fusion"] if desc["mode"] == "hybrid" else ["dense"]
    stages.append(f"rerank {desc['reranker']}" if desc["reranker"] else "no rerank")
    source.update(collection=settings.COLLECTION, points=client.count(settings.COLLECTION).count,
                  vector_size=dim, embedder=getattr(store.embedder, "name", type(store.embedder).__name__),
                  configured_embed_model=settings.EMBED_MODEL,
                  search_mode=desc["mode"], sparse_encoder=desc["sparse"], fusion=desc["fusion"],
                  reranker=desc["reranker"] or "off",
                  retriever=f"src.knowledge_store.KnowledgeStore.search ({', '.join(stages)})")
    return store, source, warnings


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def score_query(q: dict, hits: list, top_k: int) -> dict:
    ranked_docs = [h.doc_id for h in hits[:top_k]]
    ranked_chunks = [f"{h.doc_id}:{h.chunk_index}" for h in hits[:top_k]]
    expected = set(q["expected_doc_ids"])
    out = {}
    for n in CUTOFFS:
        if n <= top_k:
            out[f"recall@{n}"] = len(expected & set(ranked_docs[:n])) / len(expected)
    first = next((i for i, d in enumerate(ranked_docs, 1) if d in expected), None)
    out[f"mrr@{top_k}"] = 1.0 / first if first else 0.0
    out["first_relevant_rank"] = first
    if q["expected_chunk_ids"]:
        exp_chunks = set(q["expected_chunk_ids"])
        out[f"chunk_recall@{top_k}"] = len(exp_chunks & set(ranked_chunks)) / len(exp_chunks)
        first_c = next((i for i, c in enumerate(ranked_chunks, 1) if c in exp_chunks), None)
        out[f"chunk_mrr@{top_k}"] = 1.0 / first_c if first_c else 0.0
    out["retrieved"] = [{"rank": i, "doc_id": h.doc_id, "chunk_id": f"{h.doc_id}:{h.chunk_index}",
                         "source": h.filename, "score": h.score, "is_current": h.is_current}
                        for i, h in enumerate(hits[:top_k], 1)]
    return out


def aggregate(results: list[dict], top_k: int) -> dict:
    keys = [f"recall@{n}" for n in CUTOFFS if n <= top_k] + [f"mrr@{top_k}"]
    agg = {"n": len(results)}
    for k in keys:
        agg[k] = round(statistics.fmean(r["metrics"][k] for r in results), 4)
    chunked = [r for r in results if f"chunk_recall@{top_k}" in r["metrics"]]
    if chunked:
        agg["n_with_chunk_labels"] = len(chunked)
        for k in (f"chunk_recall@{top_k}", f"chunk_mrr@{top_k}"):
            agg[k] = round(statistics.fmean(r["metrics"][k] for r in chunked), 4)
    lat = [r["latency_ms"] for r in results]
    agg["latency_mean_ms"] = round(statistics.fmean(lat), 2)
    agg["latency_p95_ms"] = round(percentile(lat, 95), 2)
    return agg


def percentile(values: list[float], pct: float) -> float:
    """Linear-interpolation percentile (same as numpy's default)."""
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * pct / 100
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def group_by(results: list[dict], key: str, top_k: int) -> dict:
    groups: dict[str, list] = {}
    for r in results:
        groups.setdefault(r[key], []).append(r)
    return {g: aggregate(rs, top_k) for g, rs in sorted(groups.items())}


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def evaluate(store: KnowledgeStore, queries: list[dict], top_k: int) -> list[dict]:
    store.search("warm-up query", top_k=top_k)                 # model load / first-call cost excluded
    results = []
    for q in queries:
        t0 = time.perf_counter()
        hits = store.search(q["query"], top_k=top_k, extra_filter=q["metadata_filter"])
        latency = (time.perf_counter() - t0) * 1000
        results.append({**{k: q[k] for k in ("id", "query", "language", "category", "expected_doc_ids",
                                             "expected_chunk_ids", "metadata_filter")},
                        "latency_ms": round(latency, 2), "metrics": score_query(q, hits, top_k)})
    return results


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                              text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None


def build_report(args, dataset_path: Path, dataset_info: dict, source: dict, results: list[dict],
                 warnings: list[str]) -> dict:
    k = args.top_k
    fail_at = min(3, k)
    failed = [{"id": r["id"], "language": r["language"], "category": r["category"], "query": r["query"],
               "expected_doc_ids": r["expected_doc_ids"],
               "retrieved_doc_ids": [h["doc_id"] for h in r["metrics"]["retrieved"]]}
              for r in results if r["metrics"][f"recall@{fail_at}"] == 0]
    return {
        "tag": args.tag,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "top_k": k,
        "dataset": {"path": dataset_path.relative_to(REPO_ROOT).as_posix()
                    if dataset_path.is_relative_to(REPO_ROOT) else str(dataset_path),
                    "sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
                    "n_queries": len(results), **dataset_info},
        "index": source,
        "metrics": {"overall": aggregate(results, k),
                    "by_language": group_by(results, "language", k),
                    "by_category": group_by(results, "category", k)},
        "failed_definition": f"recall@{fail_at} == 0",
        "failed_queries": failed,
        "warnings": warnings,
        "per_query": results,
    }


# ---------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------

def _table(title: str, rows: dict, k: int) -> list[str]:
    cols = [f"recall@{n}" for n in CUTOFFS if n <= k] + [f"mrr@{k}", "latency_mean_ms", "latency_p95_ms"]
    heads = ["n"] + [c.replace("latency_", "").replace("_ms", " ms") for c in cols]
    width = max([len(title)] + [len(str(name)) for name in rows]) + 2
    lines = [f"{title:<{width}}" + "".join(f"{h:>11}" for h in heads)]
    lines.append("-" * len(lines[0]))
    for name, agg in rows.items():
        cells = [f"{agg['n']:>11}"] + [f"{agg[c]:>11.3f}" if "latency" not in c else f"{agg[c]:>11.1f}"
                                       for c in cols]
        lines.append(f"{str(name):<{width}}" + "".join(cells))
    return lines


def print_summary(report: dict, compare: dict | None = None) -> None:
    k = report["top_k"]
    m = report["metrics"]
    idx = report["index"]
    print()
    print(f"Retrieval eval  tag={report['tag']}  top_k={k}  queries={report['dataset']['n_queries']}  "
          f"dataset={report['dataset']['path']}")
    print(f"index: {idx['collection']} ({idx['points']} chunks, {idx['qdrant']})  "
          f"embedder={idx['embedder']} [{idx['embedder_source']}]")
    if "search_mode" in idx:
        print(f"search: {idx['search_mode']}  sparse={idx['sparse_encoder']}  fusion={idx['fusion']}  "
              f"reranker={idx['reranker']}")
    for w in report["warnings"]:
        print(f"WARNING: {w}")
    print()
    for line in _table("overall", {"all": m["overall"]}, k):
        print(line)
    if "n_with_chunk_labels" in m["overall"]:
        o = m["overall"]
        print(f"chunk-level ({o['n_with_chunk_labels']} labelled): recall@{k}={o[f'chunk_recall@{k}']:.3f}  "
              f"mrr@{k}={o[f'chunk_mrr@{k}']:.3f}")
    print()
    for line in _table("language", m["by_language"], k):
        print(line)
    print()
    for line in _table("category", m["by_category"], k):
        print(line)

    if compare:
        print()
        print(f"vs {compare['tag']} ({compare['created_at']}, embedder={compare['index']['embedder']}):")
        keys = [f"recall@{n}" for n in CUTOFFS if n <= k] + [f"mrr@{k}", "latency_p95_ms"]
        for scope, now, before in [("overall", m["overall"], compare["metrics"]["overall"])] + [
                (f"lang {lang}", agg, compare["metrics"]["by_language"].get(lang))
                for lang, agg in m["by_language"].items()]:
            if not before:
                continue
            deltas = "  ".join(f"{key} {now[key] - before[key]:+.3f}" for key in keys if key in before)
            print(f"  {scope:<16}{deltas}")
        if compare["dataset"]["sha256"] != report["dataset"]["sha256"]:
            print("  NOTE: different dataset contents; deltas are not like-for-like")

    print()
    failed = report["failed_queries"]
    print(f"Failed queries ({report['failed_definition']}): {len(failed)}")
    for f in failed:
        print(f"  {f['id']} [{f['language']}/{f['category']}] {f['query']}")
        print(f"      expected:  {', '.join(f['expected_doc_ids'])}")
        print(f"      retrieved: {', '.join(f['retrieved_doc_ids']) or '(nothing)'}")
    print()


# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET,
                        help="golden .json (default) or eval_questions_extended.csv")
    parser.add_argument("--top-k", type=int, default=5, help="chunks retrieved per query (default 5)")
    parser.add_argument("--tag", default="baseline", help="run label, e.g. baseline, hybrid_rrf")
    parser.add_argument("--output", type=Path, default=None,
                        help="report path (default eval/results/retrieval_<tag>.json)")
    parser.add_argument("--rebuild", action="store_true",
                        help="build a fresh temporary index with get_embedder() instead of opening the existing one")
    parser.add_argument("--compare", type=Path, default=None, help="earlier report to print deltas against")
    parser.add_argument("--quiet", action="store_true", help="no terminal summary")
    args = parser.parse_args(argv)
    if args.top_k < 1:
        parser.error("--top-k must be >= 1")
    if not args.tag.replace("_", "").replace("-", "").isalnum():
        parser.error("--tag may contain letters, digits, '-' and '_' only")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    dataset_path = args.dataset.resolve()
    queries, dataset_info = load_dataset(dataset_path)
    store, source, warnings = open_store(args.rebuild)
    try:
        warnings += validate_ground_truth(queries, store)
        results = evaluate(store, queries, args.top_k)
    finally:
        store.client.close()

    report = build_report(args, dataset_path, dataset_info, source, results, warnings)
    output = args.output or RESULTS_DIR / f"retrieval_{args.tag}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    compare = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
    if not args.quiet:
        print_summary(report, compare)
        print(f"report: {output}")
    return report


if __name__ == "__main__":
    main()
