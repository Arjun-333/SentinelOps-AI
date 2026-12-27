#!/usr/bin/env python3
"""Reproducible retrieval & RAG ablation benchmark for SentinelOps AI.

Usage:
    cd backend
    ./venv/bin/python evals/run_eval.py
    ./venv/bin/python evals/run_eval.py --modes tfidf,bm25,hybrid --min-recall3 0.85
    ./venv/bin/python evals/run_eval.py --modes tfidf,bm25,dense,hybrid --write-report
"""
import argparse
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app import db  # noqa: E402
from app.config import Config  # noqa: E402
from app.rag.hybrid import search_runbooks  # noqa: E402


def evaluate_mode(
    mode: str,
    dataset: List[Dict[str, Any]],
    documents: List[Dict[str, Any]],
) -> Dict[str, Any]:
    r1 = 0
    r3 = 0
    r5 = 0
    mrr_sum = 0.0
    latencies: List[float] = []
    by_cat: Dict[str, List[float]] = {}
    misses: List[Dict[str, Any]] = []
    effective_modes = set()

    for case in dataset:
        expected = set(case["expected"])
        start = time.perf_counter()
        hits, eff = search_runbooks(case["query"], k=5, mode=mode, documents=documents)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        latencies.append(elapsed_ms)
        effective_modes.add(eff)

        hit_ids = [doc["id"] for _, doc in hits]
        rank = None
        for idx, doc_id in enumerate(hit_ids, start=1):
            if doc_id in expected:
                rank = idx
                break

        rr = (1.0 / rank) if rank is not None else 0.0
        mrr_sum += rr
        cat = case.get("category", "all")
        by_cat.setdefault(cat, []).append(1.0 if (rank is not None and rank <= 3) else 0.0)

        if rank is not None and rank <= 1:
            r1 += 1
        if rank is not None and rank <= 3:
            r3 += 1
        if rank is not None and rank <= 5:
            r5 += 1
        else:
            misses.append({"id": case["id"], "query": case["query"], "expected": sorted(expected), "got": hit_ids[:3]})

    n = max(len(dataset), 1)
    cat_summary = {k: round(sum(v) / max(len(v), 1), 4) for k, v in by_cat.items()}
    return {
        "mode": mode,
        "effective_modes": sorted(effective_modes),
        "cases": len(dataset),
        "recall_at_1": round(r1 / n, 4),
        "recall_at_3": round(r3 / n, 4),
        "recall_at_5": round(r5 / n, 4),
        "mrr": round(mrr_sum / n, 4),
        "avg_latency_ms": round(sum(latencies) / n, 2),
        "recall_at_3_by_category": cat_summary,
        "misses": misses,
    }


def render_markdown(results: List[Dict[str, Any]], dataset_len: int, corpus_len: int) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# SentinelOps AI — Retrieval Evaluation Report",
        "",
        f"- **Generated:** {now}",
        f"- **Corpus Size:** {corpus_len} runbooks (`backend/app/rag/runbooks.json`)",
        f"- **Benchmark Queries:** {dataset_len} labeled cases (exact error codes + symptom paraphrases)",
        "",
        "| Retriever | Effective Mode | Recall@1 | Recall@3 | Recall@5 | MRR | Exact R@3 | Paraphrase R@3 | Avg Latency |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        cats = r["recall_at_3_by_category"]
        lines.append(
            f"| `{r['mode']}` | `{', '.join(r['effective_modes'])}` | "
            f"{r['recall_at_1']*100:.1f}% | {r['recall_at_3']*100:.1f}% | {r['recall_at_5']*100:.1f}% | "
            f"{r['mrr']:.3f} | {cats.get('exact_code', 0)*100:.1f}% | {cats.get('paraphrase', 0)*100:.1f}% | "
            f"{r['avg_latency_ms']:.2f}ms |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate SentinelOps AI RAG retrievers.")
    parser.add_argument("--modes", default="tfidf,bm25,hybrid", help="Comma-separated modes: tfidf,bm25,dense,hybrid")
    parser.add_argument("--min-recall3", type=float, default=0.0, help="Fail with exit 1 if best/hybrid Recall@3 < threshold")
    parser.add_argument("--write-report", action="store_true", help="Write markdown table to backend/evals/report.md")
    parser.add_argument("--offline", action="store_true", help="Force EMBEDDING_PROVIDER=none for deterministic CI runs")
    args = parser.parse_args()

    if args.offline:
        Config.EMBEDDING_PROVIDER = "none"
        Config.LLM_PROVIDER = "none"

    eval_dir = Path(__file__).resolve().parent
    dataset = json.loads((eval_dir / "dataset.json").read_text(encoding="utf-8"))
    documents = json.loads(Config.RUNBOOKS_PATH.read_text(encoding="utf-8"))
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]

    # Use isolated DB for any embedding cache writes when not offline
    with tempfile.TemporaryDirectory() as tmp:
        if "dense" in modes or (not args.offline and Config.EMBEDDING_PROVIDER != "none"):
            cache_db = Config.DATA_DIR / "sentinelops.db"
            db.set_db_path(cache_db if cache_db.exists() else Path(tmp) / "eval.db")
            db.init_db(Config.RUNBOOKS_PATH)
        else:
            db.set_db_path(Path(tmp) / "eval.db")
            db.init_db(Config.RUNBOOKS_PATH)

        results = [evaluate_mode(m, dataset, documents) for m in modes]

    report_md = render_markdown(results, len(dataset), len(documents))
    print(report_md)

    if args.write_report:
        out_path = eval_dir / "report.md"
        out_path.write_text(report_md + "\n", encoding="utf-8")
        print(f"Wrote report to {out_path}")

    if args.min_recall3 > 0:
        target = next((r for r in results if r["mode"] == "hybrid"), results[-1])
        if target["recall_at_3"] < args.min_recall3:
            print(
                f"FAIL: {target['mode']} Recall@3={target['recall_at_3']:.4f} < threshold {args.min_recall3:.4f}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
