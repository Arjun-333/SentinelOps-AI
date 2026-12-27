# SentinelOps AI — Retrieval Evaluation Report

- **Generated:** 2026-12-27 10:03 UTC
- **Corpus Size:** 15 runbooks (`backend/app/rag/runbooks.json`)
- **Benchmark Queries:** 28 labeled cases (exact error codes + symptom paraphrases)

| Retriever | Effective Mode | Recall@1 | Recall@3 | Recall@5 | MRR | Exact R@3 | Paraphrase R@3 | Avg Latency |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `tfidf` | `tfidf` | 92.9% | 100.0% | 100.0% | 0.964 | 100.0% | 100.0% | 3.73ms |
| `bm25` | `bm25` | 92.9% | 100.0% | 100.0% | 0.964 | 100.0% | 100.0% | 2.73ms |
| `dense` | `dense` | 100.0% | 100.0% | 100.0% | 1.000 | 100.0% | 100.0% | 919.76ms |
| `hybrid` | `hybrid-bm25-dense-rrf` | 100.0% | 100.0% | 100.0% | 1.000 | 100.0% | 100.0% | 769.54ms |

