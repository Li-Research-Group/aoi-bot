"""
One-off tool: score the same candidate papers with two models and show where
they disagree. Run it by hand before changing MODEL in relevance.py.

    python compare_models.py                       # 60 papers, 4.6 vs 5.5
    python compare_models.py --limit 100 --a claude-sonnet-4-6 --b claude-haiku-5-5

Needs ANTHROPIC_API_KEY. The first run fetches live candidates the same way
run_weekly.py does and saves the sample to tmps/compare_papers.json; later runs
reuse it, so every comparison scores the same papers and OpenAlex isn't
queried again (pass --refresh for a new sample). It spends real tokens -- about 2 x --limit calls. It
posts nothing to Slack and does not touch the state file. Per-paper results
are written to tmps/compare_models.csv (git-ignored) so you can read the disagreements.
"""

import argparse
import csv
import json
import os
import random

import anthropic

import relevance
from relevance import _TRACKED_JOURNALS, score_paper
from sources import (
    dedupe,
    fetch_openalex_candidates,
    fetch_openalex_journal_candidates,
    fetch_rss_candidates,
)


def load_papers(limit: int, seed: int, cache: str, refresh: bool) -> list[dict]:
    """Reuse the sample saved by an earlier run so every comparison scores the
    same papers (and OpenAlex isn't hit again); fetch and save it otherwise."""
    if os.path.exists(cache) and not refresh:
        with open(cache, encoding="utf-8") as f:
            papers = json.load(f)
        print(f"Using {min(limit, len(papers))} of {len(papers)} cached papers from {cache} "
              f"(--refresh to fetch a new sample)")
        return papers[:limit]
    papers = collect(limit, seed)
    os.makedirs(os.path.dirname(cache) or ".", exist_ok=True)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(papers, f, ensure_ascii=False, indent=1)
    print(f"Fetched {len(papers)} papers and saved them to {cache}")
    return papers


def collect(limit: int, seed: int) -> list[dict]:
    rss, _ = fetch_rss_candidates()
    papers = dedupe(rss + fetch_openalex_journal_candidates() + fetch_openalex_candidates())
    # Same eligibility rule as filter_relevant: skip no-abstract papers from untracked journals.
    papers = [
        p for p in papers
        if (p.get("abstract") or "").strip() or p.get("journal", "") in _TRACKED_JOURNALS
    ]
    random.Random(seed).shuffle(papers)
    return papers[:limit]


def score_with(client, model: str, effort: str, paper: dict) -> tuple[dict, tuple[int, int]]:
    # score_paper reads these module globals at call time
    relevance.MODEL = model
    relevance.EFFORT = effort
    return score_paper(client, paper)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--a", default="claude-sonnet-4-6")
    ap.add_argument("--b", default="claude-sonnet-5-5")
    ap.add_argument("--effort-a", default="low", help="low|medium|high|max")
    ap.add_argument("--effort-b", default="low", help="low|medium|high|max")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="tmps/compare_models.csv")
    ap.add_argument("--cache", default="tmps/compare_papers.json",
                    help="sample of papers saved on the first run and reused after")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache and fetch a new sample")
    args = ap.parse_args()

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    papers = load_papers(args.limit, args.seed, args.cache, args.refresh)
    print(f"Scoring {len(papers)} papers with {args.a} and {args.b}...")

    rows, tokens = [], {args.a: [0, 0], args.b: [0, 0]}
    for i, paper in enumerate(papers, 1):
        res = {}
        for model, effort in ((args.a, args.effort_a), (args.b, args.effort_b)):
            result, (ti, to) = score_with(client, model, effort, paper)
            tokens[model][0] += ti
            tokens[model][1] += to
            res[model] = result
        a, b = res[args.a], res[args.b]
        rows.append({
            "title": " ".join(paper["title"].split()),
            "journal": paper.get("journal", ""),
            "a_relevant": bool(a.get("relevant")),
            "b_relevant": bool(b.get("relevant")),
            "a_topics": "; ".join(a.get("topics", [])),
            "b_topics": "; ".join(b.get("topics", [])),
            "a_reason": a.get("reason", ""),
            "b_reason": b.get("reason", ""),
        })
        print(f"  {i}/{len(papers)}", end="\r")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    both = sum(r["a_relevant"] and r["b_relevant"] for r in rows)
    only_a = [r for r in rows if r["a_relevant"] and not r["b_relevant"]]
    only_b = [r for r in rows if r["b_relevant"] and not r["a_relevant"]]
    topic_diff = [
        r for r in rows
        if r["a_relevant"] and r["b_relevant"]
        and set(r["a_topics"].split("; ")) != set(r["b_topics"].split("; "))
    ]
    parse_errs = {m: sum(r[k + "_reason"] == "parse error" for r in rows)
                  for m, k in ((args.a, "a"), (args.b, "b"))}

    print(f"\nRelevant in both: {both}")
    print(f"Only {args.a}: {len(only_a)}   Only {args.b}: {len(only_b)}")
    print(f"Both relevant but different topics: {len(topic_diff)}")
    print(f"Parse errors: {parse_errs}")
    print(f"Tokens (in, out): { {m: tuple(t) for m, t in tokens.items()} }")
    for label, group in ((f"ONLY {args.a}", only_a), (f"ONLY {args.b}", only_b)):
        print(f"\n--- {label} ---")
        for r in group:
            print(f"* {r['title'][:100]} ({r['journal']})")
            print(f"    {args.a}: {r['a_reason']}")
            print(f"    {args.b}: {r['b_reason']}")
    print(f"\nFull results: {args.out}")


if __name__ == "__main__":
    main()
