import hashlib
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from app import db
from app.agents.llm import get_embeddings_client
from app.rag.vector_store import STOPWORDS, LocalVectorStore

logger = logging.getLogger("sentinelops.rag")


def _tokenize(text: str) -> List[str]:
    tokens = re.findall(r"\b[a-z0-9_.:/-]+\b", text.lower())
    out: List[str] = []
    for t in tokens:
        if t in STOPWORDS:
            continue
        out.append(t)
        # Split compound identifiers so "exitcode-137" or "40p01" match parts too
        for sub in re.split(r"[_.:/-]+", t):
            if sub and sub != t and sub not in STOPWORDS and len(sub) > 1:
                out.append(sub)
    return out


def _doc_text(doc: Dict[str, Any]) -> str:
    title = doc.get("title", "")
    tags = " ".join(doc.get("tags", []))
    content = doc.get("content", "")
    return f"{title}\n{tags}\n{content}"


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class Bm25Retriever:
    """Okapi BM25 lexical retriever (excels on exact error codes, identifiers, flags)."""

    def __init__(self, documents: List[Dict[str, Any]], k1: float = 1.5, b: float = 0.75):
        self.documents = list(documents)
        self.k1 = k1
        self.b = b
        self.doc_freqs: Dict[str, int] = {}
        self.doc_term_counts: List[Dict[str, int]] = []
        self.doc_lengths: List[int] = []
        self.avgdl: float = 0.0
        self._build()

    def _build(self) -> None:
        if not self.documents:
            return
        for doc in self.documents:
            title_boost = f"{doc.get('title', '')} " * 2
            tags_boost = f"{' '.join(doc.get('tags', []))} " * 3
            tokens = _tokenize(f"{title_boost} {tags_boost} {doc.get('content', '')}")
            counts: Dict[str, int] = {}
            for tok in tokens:
                counts[tok] = counts.get(tok, 0) + 1
            self.doc_term_counts.append(counts)
            self.doc_lengths.append(len(tokens))
            for tok in counts:
                self.doc_freqs[tok] = self.doc_freqs.get(tok, 0) + 1

        self.avgdl = sum(self.doc_lengths) / max(len(self.doc_lengths), 1)

    def search(self, query: str, k: int = 3) -> List[Tuple[float, Dict[str, Any]]]:
        if not self.documents or not query:
            return []
        q_tokens = _tokenize(query)
        n_docs = len(self.documents)
        results: List[Tuple[float, Dict[str, Any]]] = []

        for idx, doc in enumerate(self.documents):
            counts = self.doc_term_counts[idx]
            dl = self.doc_lengths[idx]
            score = 0.0
            for tok in q_tokens:
                tf = counts.get(tok, 0)
                if tf == 0:
                    continue
                df = self.doc_freqs.get(tok, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / max(self.avgdl, 1e-6)))
                score += idf * (tf * (self.k1 + 1.0)) / denom
            if score > 0:
                results.append((round(score, 4), doc))

        results.sort(key=lambda x: x[0], reverse=True)
        return results[:k]


class DenseRetriever:
    """Semantic retriever using cached embeddings stored in SQLite."""

    def __init__(self, documents: List[Dict[str, Any]]):
        self.documents = list(documents)
        self.client, self.model = get_embeddings_client()

    @property
    def available(self) -> bool:
        return self.client is not None and self.model is not None

    def _ensure_doc_embeddings(self) -> Dict[str, List[float]]:
        if not self.available or not self.model:
            return {}
        cached = db.get_cached_embeddings(self.model)
        vectors: Dict[str, List[float]] = {}
        to_embed: List[Tuple[str, str, str]] = []

        for doc in self.documents:
            doc_id = doc["id"]
            h = db.compute_content_hash(doc.get("title", ""), doc.get("tags", []), doc.get("content", ""))
            entry = cached.get(doc_id)
            if entry and entry["content_hash"] == h and entry["vector"]:
                vectors[doc_id] = entry["vector"]
            else:
                to_embed.append((doc_id, h, _doc_text(doc)))

        if to_embed:
            try:
                batch_vecs = self.client.embed_documents([t[2] for t in to_embed])
                for (doc_id, h, _), vec in zip(to_embed, batch_vecs):
                    float_vec = [float(x) for x in vec]
                    db.upsert_embedding(doc_id, self.model, h, float_vec)
                    vectors[doc_id] = float_vec
            except Exception as exc:
                logger.warning("Dense embedding batch failed: %s", exc)
        return vectors

    def search(self, query: str, k: int = 3) -> List[Tuple[float, Dict[str, Any]]]:
        if not self.available or not self.documents or not query:
            return []
        doc_vectors = self._ensure_doc_embeddings()
        if not doc_vectors:
            return []
        try:
            q_vec = [float(x) for x in self.client.embed_query(query)]
        except Exception as exc:
            logger.warning("Query embedding failed: %s", exc)
            return []

        scored: List[Tuple[float, Dict[str, Any]]] = []
        for doc in self.documents:
            vec = doc_vectors.get(doc["id"])
            if not vec:
                continue
            sim = _cosine(q_vec, vec)
            if sim > 0:
                scored.append((round(sim, 4), doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:k]


def reciprocal_rank_fusion(
    ranked_lists: List[List[Tuple[float, Dict[str, Any]]]],
    k: int = 3,
    rrf_k: int = 60,
) -> List[Tuple[float, Dict[str, Any]]]:
    """Fuse multiple ranked result lists using Reciprocal Rank Fusion (RRF)."""
    scores: Dict[str, float] = {}
    docs_by_id: Dict[str, Dict[str, Any]] = {}

    for ranked in ranked_lists:
        for rank_idx, (_, doc) in enumerate(ranked, start=1):
            doc_id = doc["id"]
            docs_by_id[doc_id] = doc
            scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (rrf_k + rank_idx))

    if not scores:
        return []

    max_possible = len(ranked_lists) / (rrf_k + 1.0)
    fused = [
        (round(score / max_possible, 4), docs_by_id[doc_id])
        for doc_id, score in scores.items()
    ]
    fused.sort(key=lambda x: x[0], reverse=True)
    return fused[:k]


# Simple in-process cache invalidated whenever runbook contents change
_cache_sig: Optional[str] = None
_cached_docs: List[Dict[str, Any]] = []
_cached_tfidf: Optional[LocalVectorStore] = None
_cached_bm25: Optional[Bm25Retriever] = None


def _corpus_signature(docs: List[Dict[str, Any]]) -> str:
    parts = [f"{d.get('id')}:{d.get('updated_at', '')}:{len(d.get('content', ''))}" for d in docs]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _get_cached_lexical(documents: Optional[List[Dict[str, Any]]] = None) -> Tuple[List[Dict[str, Any]], LocalVectorStore, Bm25Retriever]:
    global _cache_sig, _cached_docs, _cached_tfidf, _cached_bm25
    docs = documents if documents is not None else db.list_runbooks()
    sig = _corpus_signature(docs)
    if documents is None and sig == _cache_sig and _cached_tfidf is not None and _cached_bm25 is not None:
        return _cached_docs, _cached_tfidf, _cached_bm25

    tfidf = LocalVectorStore(documents=docs)
    bm25 = Bm25Retriever(docs)
    if documents is None:
        _cache_sig = sig
        _cached_docs = docs
        _cached_tfidf = tfidf
        _cached_bm25 = bm25
    return docs, tfidf, bm25


def search_runbooks(
    query: str,
    k: int = 3,
    mode: str = "hybrid",
    documents: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Tuple[float, Dict[str, Any]]], str]:
    """Search runbooks using tfidf, bm25, dense, or hybrid (BM25 + Dense via RRF).

    Returns (scored_results, effective_mode_used).
    """
    docs, tfidf, bm25 = _get_cached_lexical(documents)
    if not docs or not query:
        return [], mode

    if mode == "tfidf":
        return tfidf.similarity_search_with_scores(query, k=k), "tfidf"
    if mode == "bm25":
        return bm25.search(query, k=k), "bm25"

    dense = DenseRetriever(docs)
    if mode == "dense":
        if not dense.available:
            return [], "dense-unavailable"
        return dense.search(query, k=k), "dense"

    # Default: hybrid RRF
    bm25_hits = bm25.search(query, k=max(k * 3, 10))
    if dense.available:
        dense_hits = dense.search(query, k=max(k * 3, 10))
        if dense_hits:
            return reciprocal_rank_fusion([bm25_hits, dense_hits], k=k), "hybrid-bm25-dense-rrf"

    tfidf_hits = tfidf.similarity_search_with_scores(query, k=max(k * 3, 10))
    return reciprocal_rank_fusion([bm25_hits, tfidf_hits], k=k), "hybrid-bm25-tfidf-rrf"


def index_resolved_postmortem(
    postmortem_id: str,
    incident_name: str,
    service: str,
    rca_report: Optional[Dict[str, Any]],
    remediation: str,
) -> str:
    """Auto-index a resolved incident's postmortem back into the RAG knowledge base."""
    doc_id = f"POSTMORTEM_{postmortem_id}"
    probable = (rca_report or {}).get("probable_cause", "")
    details = (rca_report or {}).get("technical_details", "")
    content = (
        f"Resolved Incident: {incident_name} on service {service}. "
        f"Root Cause: {probable} {details} "
        f"Verified Remediation: {remediation}"
    ).strip()
    tags = [service, "postmortem", "resolved"]
    db.upsert_runbook(
        runbook_id=doc_id,
        title=f"Postmortem {postmortem_id}: {incident_name} ({service})",
        category="Historical Incident",
        tags=tags,
        content=content,
    )
    return doc_id
