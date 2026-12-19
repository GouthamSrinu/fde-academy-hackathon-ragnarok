"""Retrieval evaluation, separate from the final answers: is the deciding passage in the top 1 and top 5?

Each question in eval/retrieval_set.jsonl names the file (and, where it matters, the clause or section) that decides
it. A hit is a retrieved chunk whose file contains the gold file name and whose locator contains the gold locator.
Runs several configurations so each retrieval stage can be measured on its own. No language model is used.

Usage (from the repository folder):  python eval/retrieval_eval.py  [--json eval/retrieval_results.json]
"""
import argparse
import json
import os
import sys
import tempfile
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

from lanesure.index import Index  # noqa: E402
from lanesure.ingest import ingest  # noqa: E402

CONFIGS = [
    ("BM25 only", dict(dense=False, rerank=False, authority=False, dedupe=False)),
    ("Embeddings only", dict(bm25=False, rerank=False, authority=False, dedupe=False)),
    ("BM25 + embeddings (RRF)", dict(rerank=False, authority=False, dedupe=False)),
    ("+ collapse repeated text", dict(rerank=False, authority=False)),
    ("+ cross-encoder rerank", dict(authority=False)),
    ("+ authority prior (full system)", dict()),
    ("full system, no metadata filter", dict(include_inactive=True)),
]


def hit(h, gold):
    for gfile, gloc in gold:
        if gfile.lower() in h.file.lower() and (gloc is None or gloc.lower() in h.locator.lower()):
            return True
    return False


def evaluate(index, items, cfg, k=5):
    rows = []
    for it in items:
        hits = index.search(it["question"], role="claims_manager", k=k, **cfg)
        ranks = [i for i, h in enumerate(hits, 1) if hit(h, it["gold"])]
        rows.append({"id": it["id"], "kind": it["kind"], "rank": ranks[0] if ranks else None,
                     "top": [h.source for h in hits[:3]]})
    return rows


def summarise(rows):
    def rate(rs, k):
        return sum(1 for r in rs if r["rank"] and r["rank"] <= k) / len(rs) if rs else 0.0
    by = defaultdict(list)
    for r in rows:
        by[r["kind"]].append(r)
    mrr = sum(1 / r["rank"] for r in rows if r["rank"]) / len(rows)
    return {"recall@1": rate(rows, 1), "recall@5": rate(rows, 5), "mrr": mrr,
            "by_kind": {k: {"n": len(v), "recall@1": rate(v, 1), "recall@5": rate(v, 5)} for k, v in sorted(by.items())}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "retrieval_set.jsonl"))
    ap.add_argument("--json", help="write full results here")
    a = ap.parse_args()
    items = [json.loads(l) for l in open(a.set, encoding="utf-8") if l.strip()]
    index = Index(os.path.join(tempfile.gettempdir(), "lanesure_retrieval_eval.db"))
    index.build(ingest(log=lambda *x: None), log=lambda *x: None)
    results = {}
    print(f"{len(items)} questions\n")
    print(f"{'configuration':<34}{'recall@1':>9}{'recall@5':>9}{'MRR':>7}")
    for name, cfg in CONFIGS:
        rows = evaluate(index, items, cfg)
        s = summarise(rows)
        results[name] = {"summary": s, "rows": rows}
        print(f"{name:<34}{s['recall@1']:>9.0%}{s['recall@5']:>9.0%}{s['mrr']:>7.2f}")
    full = results["+ authority prior (full system)"]
    print("\nFull system by kind of source:")
    for kind, v in full["summary"]["by_kind"].items():
        print(f"  {kind:<12} n={v['n']:<3} recall@1 {v['recall@1']:.0%}  recall@5 {v['recall@5']:.0%}")
    misses = [r for r in full["rows"] if not r["rank"] or r["rank"] > 5]
    if misses:
        print("\nNot in the top 5 (full system):")
        for r in misses:
            print(f"  {r['id']} ({r['kind']}): got {r['top']}")
    if a.json:
        json.dump(results, open(a.json, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
