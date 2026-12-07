"""
Hybrid retrieval (Phase 3.1): named dense + sparse vectors, RRF fusion, optional cross-encoder
reranking, multilingual intent cues, and backward compatibility with a dense-only index.

Everything runs offline (hashing dense embedder + token-hash sparse encoder in CI); the reranker
is exercised with a fake cross-encoder so no model is ever downloaded.
"""

from __future__ import annotations

import pytest

from src import knowledge_store as ks
from src.knowledge_store import (KnowledgeStore, TokenHashSparseEncoder, detect_cues,
                                 expand_query_with_cues, get_reranker, load_glossary)


@pytest.fixture(scope="module")
def glossary():
    return load_glossary()


@pytest.fixture(scope="module")
def alias_index():
    return ks._chemical_alias_index()


@pytest.fixture(scope="module")
def hash_store(tmp_path_factory, documents):
    """A hybrid index built with the offline encoders, whatever the environment has cached."""
    client = ks.open_qdrant_client(url=None, path=tmp_path_factory.mktemp("qdrant_hybrid"))
    store = KnowledgeStore(client, ks.HashingEmbedder(), "hybrid_test",
                           sparse=TokenHashSparseEncoder(), reranker=None)
    store.rebuild([dict(d) for d in documents])
    yield store
    client.close()


# ---- collection layout --------------------------------------------------------------------

def test_collection_has_named_dense_and_sparse_vectors(hash_store):
    params = hash_store.client.get_collection(hash_store.collection).config.params
    assert set(params.vectors) == {"dense"}
    assert params.vectors["dense"].size == hash_store.embedder.dim
    assert params.vectors["dense"].distance.value == "Cosine"
    assert set(params.sparse_vectors) == {"sparse"}
    assert params.sparse_vectors["sparse"].modifier.value == "idf"


def test_payload_records_both_encoders(hash_store):
    points, _ = hash_store.client.scroll(hash_store.collection, limit=3, with_payload=True)
    for p in points:
        assert p.payload["embedder"] == ks.HASH_EMBEDDER_NAME
        assert p.payload["sparse_encoder"] == ks.TOKEN_HASH_SPARSE_NAME


def test_open_existing_restores_hybrid_mode(hash_store):
    reopened = KnowledgeStore.open_existing(hash_store.client, hash_store.collection, reranker=None)
    assert reopened.describe() == {"mode": "hybrid", "embedder": ks.HASH_EMBEDDER_NAME,
                                   "sparse": ks.TOKEN_HASH_SPARSE_NAME, "fusion": "rrf", "reranker": None}
    q = "Can I spray tomorrow if rain is forecast?"
    assert [h.doc_id for h in reopened.search(q)] == [h.doc_id for h in hash_store.search(q)]


# ---- sparse encoder -----------------------------------------------------------------------

def test_sparse_encoder_is_deterministic_and_valid():
    enc = TokenHashSparseEncoder()
    a = enc.embed_queries(["DAP के पैसे कट गए"])[0]
    b = TokenHashSparseEncoder().embed_queries(["DAP के पैसे कट गए"])[0]
    assert a == b
    assert a.indices == sorted(set(a.indices)) and all(0 <= i < 2**32 for i in a.indices)
    assert enc.embed_queries(["what is the"])[0].indices == []          # stopwords only


def test_sparse_tokens_share_indic_stems():
    tokens = TokenHashSparseEncoder.tokens
    assert "காப்பீட்டு" in tokens("காப்பீட்டு") and "காப்பீட்ட" in tokens("காப்பீட்டு")
    # the passage form and the inflected query form share a sparse term (eval Q021, Q014)
    assert set(tokens("காப்பீடு")) & set(tokens("காப்பீட்டு"))
    assert set(tokens("कांदा")) & set(tokens("कांद्यावर"))
    assert tokens("urea") == ["urea"]                    # Latin words are left alone


def test_sparse_passages_use_bm25_saturation():
    enc = TokenHashSparseEncoder()
    short, long_ = enc.embed_passages(["urea urea", "urea " + "other words here " * 10])
    idx = enc._index("urea")
    w_short = short.values[short.indices.index(idx)]
    w_long = long_.values[long_.indices.index(idx)]
    assert w_short > w_long > 0                     # tf saturates and long passages are penalised
    assert w_short < enc.k1 + 1                     # BM25 upper bound


def test_get_sparse_encoder_offline_is_token_hash(monkeypatch):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("SPARSE_MODEL", "Qdrant/bm25")
    assert ks.get_sparse_encoder().name == ks.TOKEN_HASH_SPARSE_NAME


# ---- hybrid search ------------------------------------------------------------------------

def test_hybrid_search_respects_is_current_filter(hash_store):
    q = "drip irrigation subsidy percentage"
    assert all(h.is_current for h in hash_store.search(q, top_k=10))
    hist = hash_store.search(q, top_k=20, extra_filter={"is_current": [True, False]})
    assert any(not h.is_current for h in hist)
    only_old = hash_store.search(q, top_k=10, extra_filter={"is_current": False})
    assert only_old and all(not h.is_current for h in only_old)


def test_hybrid_search_respects_extra_filter(hash_store):
    hits = hash_store.search("onion storage", top_k=10, extra_filter={"doc_id": "KB-COOP-CS-EN"})
    assert hits and {h.doc_id for h in hits} == {"KB-COOP-CS-EN"}


def test_exact_chemical_names_reach_safety_policy(hash_store):
    hits = hash_store.search("Can I mix Florimectin and Imidrin in one tank?", top_k=3)
    assert hits[0].doc_id == "KB-COOP-SAFE-EN"


def test_search_in_document_still_dense_only(hash_store):
    hits = hash_store.search_in_document("KB-COOP-SAFE-EN", "rain wind spraying", top_k=2)
    assert hits and all(h.doc_id == "KB-COOP-SAFE-EN" for h in hits)


# ---- legacy dense-only index --------------------------------------------------------------

def test_legacy_unnamed_vector_index_is_still_searchable(tmp_path, documents):
    from qdrant_client import models

    client = ks.open_qdrant_client(url=None, path=tmp_path)
    emb = ks.HashingEmbedder()
    client.create_collection("legacy", vectors_config=models.VectorParams(
        size=emb.dim, distance=models.Distance.COSINE))
    doc = next(d for d in documents if d["doc_id"] == "KB-COOP-SAFE-EN")
    chunks = ks.chunk_text(doc["text"])
    client.upsert("legacy", points=[models.PointStruct(
        id=i, vector=v, payload={**{k: doc[k] for k in ("doc_id", "title", "path", "language",
                                                        "superseded_by", "extraction", "effective_from")},
                                 "is_current": True, "chunk_index": i, "text": c,
                                 "embedder": emb.name})
        for i, (c, v) in enumerate(zip(chunks, emb.embed_passages(chunks)))])
    store = KnowledgeStore.open_existing(client, "legacy", reranker=None)
    assert store.describe()["mode"] == "dense" and store.sparse is None
    assert store.search("spray in rain", top_k=2)[0].doc_id == "KB-COOP-SAFE-EN"
    assert store.search_in_document("KB-COOP-SAFE-EN", "wind", top_k=1)
    client.close()


# ---- reranker -----------------------------------------------------------------------------

def test_reranker_bypassed_in_ci(monkeypatch):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("USE_RERANKER", "true")
    monkeypatch.setenv("RERANK_DOWNLOAD", "true")
    assert get_reranker() is None


def test_reranker_bypassed_when_disabled(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("KISANVAANI_OFFLINE", raising=False)
    monkeypatch.setenv("USE_RERANKER", "false")
    assert get_reranker() is None


def test_reranker_bypassed_when_not_cached(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("KISANVAANI_OFFLINE", raising=False)
    monkeypatch.setenv("USE_RERANKER", "true")
    monkeypatch.setenv("RERANK_DOWNLOAD", "false")
    monkeypatch.setattr(ks, "is_model_cached", lambda *a, **k: False)
    assert get_reranker() is None


class _FakeCrossEncoder:
    """Scores a passage by whether it belongs to one chosen document."""
    name = "fake-cross-encoder"

    def __init__(self, favourite: str):
        self.favourite, self.calls = favourite, []

    def score(self, query, passages):
        self.calls.append(len(passages))
        return [10.0 if self.favourite in p else 0.0 for p in passages]


def test_fake_cross_encoder_reorders_candidates(hash_store, monkeypatch):
    monkeypatch.setenv("RERANK_CANDIDATES", "15")
    q = "Can I spray tomorrow if rain is forecast?"
    base = hash_store.search(q, top_k=15)
    target = base[-1]                                   # the worst fused candidate ...
    fake = _FakeCrossEncoder(target.title)
    reranked = KnowledgeStore(hash_store.client, hash_store.embedder, hash_store.collection,
                              sparse=hash_store.sparse, reranker=fake)
    hits = reranked.search(q, top_k=3)
    assert fake.calls == [15]                           # top RERANK_CANDIDATES were re-scored
    assert hits[0].doc_id == target.doc_id and hits[0].score == 10.0   # ... comes first
    assert len(hits) == 3


def test_failing_reranker_keeps_fused_order(hash_store):
    class Broken:
        name = "broken"

        def score(self, query, passages):
            raise RuntimeError("onnx session died")

    q = "cold storage rent per quintal"
    store = KnowledgeStore(hash_store.client, hash_store.embedder, hash_store.collection,
                           sparse=hash_store.sparse, reranker=Broken())
    assert [h.doc_id for h in store.search(q, top_k=5)] == [h.doc_id for h in hash_store.search(q, top_k=5)]


# ---- multilingual intent cues -------------------------------------------------------------

@pytest.mark.parametrize("query, cue", [
    ("उद्या कांद्यावर फवारणी करू का?", "spray_safety"),                  # mr (Q041)
    ("రేపు మిరపకు మందు కొట్టవచ్చా?", "spray_safety"),                    # te (Q075)
    ("कल छिड़काव कर सकते हैं क्या?", "spray_safety"),                        # hi
    ("kal spray kar sakte hain?", "spray_safety"),                         # hinglish
    ("शीतगृहात कांदा ठेवायला जागा आहे का?", "cold_storage"),                # mr (Q014)
    ("குளிர்பதன கிடங்கில் மஞ்சள் வைக்க இடம் உள்ளதா?", "cold_storage"),      # ta (Q069)
    ("Can I mix Florimectin and Imidrin?", "tank_mix"),                     # en (Q046)
    ("DAP के पैसे कट गए पर खाद नहीं आया", "money_debit"),                  # hi (Q048)
    ("DAP के पैसे कट गए पर खाद नहीं आया", "fertiliser"),
    ("mera urea ka order kab aayega", "input_order"),
    ("किस्त भरने के लिए साहूकार से कर्ज़ ले लूँ क्या?", "credit_loan"),   # hi (Q024)
])
def test_intent_cues_fire_per_language(query, cue, glossary, alias_index):
    assert cue in [c.name for c in detect_cues(query, glossary, alias_index)]


def test_tank_mix_cue_fires_on_two_chemical_names_alone(glossary, alias_index):
    names = sorted(set(alias_index.values()))[:2]
    assert "tank_mix" in [c.name for c in detect_cues(f"{names[0]} and {names[1]} together?",
                                                      glossary, alias_index)]


@pytest.mark.parametrize("query", [
    "Pink bollworm in cotton, what to spray?",
    "कपास में गुलाबी सुंडी के लिए क्या छिड़काव करें?",
])
def test_spray_cue_suppressed_for_pest_questions(query, glossary, alias_index):
    assert "spray_safety" not in [c.name for c in detect_cues(query, glossary, alias_index)]


def test_no_cue_for_unrelated_question(glossary, alias_index):
    assert detect_cues("What is the drip irrigation subsidy?", glossary, alias_index) == []


def test_cue_expansion_appends_policy_vocabulary(glossary, alias_index):
    expanded, _, cues = expand_query_with_cues("शीतगृहात जागा आहे का?", glossary, alias_index)
    assert cues == ["cold_storage"]
    assert expanded.startswith("शीतगृहात जागा आहे का?") and "cold storage booking" in expanded


@pytest.mark.parametrize("query, expected", [
    ("उद्या कांद्यावर फवारणी करू का?", "KB-COOP-SAFE-EN"),
    ("రేపు మిరపకు మందు కొట్టవచ్చా?", "KB-COOP-SAFE-EN"),
    ("शीतगृहात जागा आहे का?", "KB-COOP-CS-EN"),
    ("குளிர்பதன கிடங்கில் இடம் உள்ளதா?", "KB-COOP-CS-EN"),
    ("DAP के पैसे कट गए पर खाद नहीं आया", "KB-COOP-ORD-EN"),
])
def test_cue_queries_rank_the_policy_first(hash_store, query, expected):
    assert hash_store.search(query, top_k=3)[0].doc_id == expected


@pytest.mark.parametrize("query, cue", [
    ("प्याज़ को कोल्ड स्टोरेज में रखने पर कितना वजन घटता है?", "cold_storage"),   # storage practice
    ("कांदा आता विकू की शीतगृहात ठेवू?", "cold_storage"),                          # sell vs store
])
def test_cue_skip_terms_leave_practice_questions_to_the_crop_guide(query, cue, glossary, alias_index):
    assert cue not in [c.name for c in detect_cues(query, glossary, alias_index)]


def test_sparse_query_keeps_known_vocabulary_only(hash_store):
    q = "DAP के पैसे कट गए, फसल बीमा भी नहीं आया, लाल दवा भी चाहिए"
    expanded, _ = hash_store.expand(q)
    sparse = hash_store.sparse_query_text(q, expanded)
    assert "DAP" in sparse                              # Latin-script exact term
    assert "Endovane" in sparse                         # alias लाल दवा -> canonical chemical
    assert "member credit" in sparse                    # cue vocabulary
    assert "फसल" not in sparse.replace(expanded[len(q):], "")   # free native words stay dense-only
