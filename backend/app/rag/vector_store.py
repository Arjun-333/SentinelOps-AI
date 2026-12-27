import json
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app import db
from app.config import Config

STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are", "arent",
    "as", "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "cant",
    "cannot", "could", "couldnt", "did", "didnt", "do", "does", "doesnt", "doing", "dont", "down", "during",
    "each", "few", "for", "from", "further", "had", "hadnt", "has", "hasnt", "have", "havent", "having",
    "he", "hed", "hell", "hes", "her", "here", "heres", "hers", "herself", "him", "himself", "his", "how",
    "hows", "i", "id", "ill", "im", "ive", "if", "in", "into", "is", "isnt", "it", "its", "itself", "lets",
    "me", "more", "most", "mustnt", "my", "myself", "no", "nor", "not", "of", "off", "on", "once", "only",
    "or", "other", "ought", "our", "ours", "ourselves", "out", "over", "own", "same", "shant", "she",
    "shed", "shell", "shes", "should", "shouldnt", "so", "some", "such", "than", "that", "thats", "the",
    "their", "theirs", "them", "themselves", "then", "there", "theres", "these", "they", "theyd", "theyll",
    "theyre", "theyve", "this", "those", "through", "to", "too", "under", "until", "up", "very", "was",
    "wasnt", "we", "wed", "well", "were", "weve", "werent", "what", "whats", "when", "whens", "where",
    "wheres", "which", "while", "who", "whos", "whom", "why", "whys", "with", "wont", "would", "wouldnt",
    "you", "youd", "youll", "youre", "youve", "your", "yours", "yourself", "yourselves",
}


class LocalVectorStore:
    """Offline TF-IDF cosine-similarity vector store backed by SQLite or a JSON file."""

    def __init__(
        self,
        runbooks_file_path: Optional[str | Path] = None,
        documents: Optional[List[Dict[str, Any]]] = None,
    ):
        self.documents: List[Dict[str, Any]] = []
        self.vocab: Dict[str, int] = {}
        self.idf: Dict[str, float] = {}
        self.doc_vectors: List[Dict[int, float]] = []

        if documents is not None:
            self.documents = list(documents)
            self._build_index()
        else:
            path = Path(runbooks_file_path) if runbooks_file_path else Config.RUNBOOKS_PATH
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    self.documents = json.load(f)
                self._build_index()

    @classmethod
    def from_db(cls) -> "LocalVectorStore":
        docs = db.list_runbooks()
        if not docs:
            return cls(Config.RUNBOOKS_PATH)
        return cls(documents=docs)

    def _tokenize(self, text: str) -> List[str]:
        tokens = re.findall(r"\b[a-z0-9_-]+\b", text.lower())
        return [t for t in tokens if t not in STOPWORDS]

    def _build_index(self) -> None:
        self.vocab = {}
        self.idf = {}
        self.doc_vectors = []
        if not self.documents:
            return

        doc_frequency: Dict[str, int] = {}
        doc_term_counts: List[Dict[str, int]] = []

        for doc in self.documents:
            title_text = f"{doc.get('title', '')} " * 3
            tags_text = f"{' '.join(doc.get('tags', []))} " * 5
            content_text = doc.get("content", "")
            tokens = self._tokenize(f"{title_text} {tags_text} {content_text}")

            counts: Dict[str, int] = {}
            for t in tokens:
                counts[t] = counts.get(t, 0) + 1
            doc_term_counts.append(counts)

            for t in counts:
                doc_frequency[t] = doc_frequency.get(t, 0) + 1

        self.vocab = {term: idx for idx, term in enumerate(doc_frequency.keys())}

        total_docs = len(self.documents)
        for term, freq in doc_frequency.items():
            self.idf[term] = math.log((total_docs + 1) / (freq + 0.5)) + 1.0

        for counts in doc_term_counts:
            vector: Dict[int, float] = {}
            length_sq = 0.0
            for term, count in counts.items():
                idx = self.vocab[term]
                tfidf = (1.0 + math.log(count)) * self.idf[term]
                vector[idx] = tfidf
                length_sq += tfidf ** 2

            length = math.sqrt(length_sq)
            if length > 0:
                self.doc_vectors.append({idx: val / length for idx, val in vector.items()})
            else:
                self.doc_vectors.append({})

    def similarity_search(self, query: str, k: int = 2) -> List[Dict[str, Any]]:
        return [doc for _, doc in self.similarity_search_with_scores(query, k=k)]

    def similarity_search_with_scores(self, query: str, k: int = 2) -> List[Tuple[float, Dict[str, Any]]]:
        if not self.documents or not query:
            return []

        query_tokens = self._tokenize(query)
        query_counts: Dict[str, int] = {}
        for t in query_tokens:
            if t in self.vocab:
                query_counts[t] = query_counts.get(t, 0) + 1

        query_vector: Dict[int, float] = {}
        length_sq = 0.0
        for term, count in query_counts.items():
            idx = self.vocab[term]
            tfidf = (1.0 + math.log(count)) * self.idf[term]
            query_vector[idx] = tfidf
            length_sq += tfidf ** 2

        query_length = math.sqrt(length_sq)
        if query_length == 0:
            # Substring fallback for partial technical terms (e.g. "redis", "oom")
            matches: List[Tuple[float, Dict[str, Any]]] = []
            for doc in self.documents:
                score = 0.0
                content_lower = doc.get("content", "").lower()
                title_lower = doc.get("title", "").lower()
                tags_lower = " ".join(doc.get("tags", [])).lower()
                for token in query_tokens:
                    if token in tags_lower:
                        score += 4.0
                    elif token in title_lower:
                        score += 3.0
                    elif token in content_lower:
                        score += 1.0
                if score > 0:
                    matches.append((min(0.95, score / 10.0), doc))
            matches.sort(key=lambda x: x[0], reverse=True)
            return matches[:k]

        normalized_query = {idx: val / query_length for idx, val in query_vector.items()}

        results: List[Tuple[float, Dict[str, Any]]] = []
        for doc_idx, doc_vector in enumerate(self.doc_vectors):
            similarity = sum(
                q_val * doc_vector[idx]
                for idx, q_val in normalized_query.items()
                if idx in doc_vector
            )
            if similarity > 0:
                results.append((round(similarity, 4), self.documents[doc_idx]))

        results.sort(key=lambda x: x[0], reverse=True)
        return results[:k]
