"""Test whether Tavily Extract returns full page content for snippet-only rows.

Samples a few snippet-only Tavily URLs per domain from rule_kept.jsonl, extracts
them with each depth, and writes one raw line per URL per depth to
tavily_extract_test.jsonl. Input files are only read.
"""

import json
import os
import random
import statistics
from collections import defaultdict

from collectors.tavily import load_api_key
from config.paths import RULE_KEPT_FILE, TAVILY_EXTRACT_TEST_FILE
from config.tavily import (
    EXTRACT_TEST_DEPTHS,
    EXTRACT_TEST_DOMAINS,
    EXTRACT_TEST_PER_DOMAIN,
    EXTRACT_TEST_PREVIEW_CHARS,
    EXTRACT_TEST_SEED,
    EXTRACT_TEST_TIMEOUT,
)


def sample_urls():
    """Stream rule_kept.jsonl and pick a seeded sample of snippet-only Tavily URLs per domain."""
    candidates = defaultdict(list)
    with open(RULE_KEPT_FILE, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["source"] == "tavily" and row.get("needs_full_fetch") and row["source_domain"] in EXTRACT_TEST_DOMAINS:
                candidates[row["source_domain"]].append((row["url"], len(row.get("text") or "")))

    rng = random.Random(EXTRACT_TEST_SEED)
    sample = []
    for domain in EXTRACT_TEST_DOMAINS:
        picked = rng.sample(candidates[domain], min(EXTRACT_TEST_PER_DOMAIN, len(candidates[domain])))
        sample.extend({"url": url, "source_domain": domain, "snippet_length": n} for url, n in picked)
    return sample


def extract(client, sample, depth):
    """Run one extract call. Returns (rows, credits)."""
    urls = [s["url"] for s in sample]
    try:
        resp = client.extract(urls, extract_depth=depth, include_usage=True, timeout=EXTRACT_TEST_TIMEOUT)
    except Exception as e:
        resp = {"results": [], "failed_results": [{"url": url, "error": f"request failed: {e}"} for url in urls]}
    results = {r.get("url"): r for r in resp.get("results", [])}
    failed = {r.get("url"): r.get("error") for r in resp.get("failed_results", [])}
    credits = (resp.get("usage") or {}).get("credits")

    rows = []
    for s in sample:
        result = results.get(s["url"])
        raw = result.get("raw_content") if result else None
        rows.append({
            "url": s["url"],
            "source_domain": s["source_domain"],
            "depth": depth,
            "success": result is not None,
            "content_length": len(raw or ""),
            "raw_content": raw,
            "error": failed.get(s["url"]) if result is None else None,
        })
    return rows, credits


def main():
    from tavily import TavilyClient

    sample = sample_urls()
    print(f"Sampled {len(sample)} snippet-only URLs (seed {EXTRACT_TEST_SEED})")
    for s in sample:
        print(f"  [{s['source_domain']}] {s['url']} (snippet {s['snippet_length']} chars)")

    client = TavilyClient(api_key=load_api_key())
    rows = []
    credits = {}
    for depth in EXTRACT_TEST_DEPTHS:
        depth_rows, credits[depth] = extract(client, sample, depth)
        rows.extend(depth_rows)
        print(f"extract_depth={depth}: {sum(r['success'] for r in depth_rows)} of {len(depth_rows)} succeeded")

    tmp = TAVILY_EXTRACT_TEST_FILE.with_suffix(TAVILY_EXTRACT_TEST_FILE.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, TAVILY_EXTRACT_TEST_FILE)
    print(f"Saved {len(rows)} rows to {TAVILY_EXTRACT_TEST_FILE}")

    snippet_len = {s["url"]: s["snippet_length"] for s in sample}
    print("\nSummary")
    print(f"{'domain':<14}{'depth':<10}{'success':<9}{'median len':>11}{'median snippet':>16}")
    for domain in EXTRACT_TEST_DOMAINS:
        for depth in EXTRACT_TEST_DEPTHS:
            group = [r for r in rows if r["source_domain"] == domain and r["depth"] == depth]
            ok = [r["content_length"] for r in group if r["success"]]
            median = f"{statistics.median(ok):.0f}" if ok else "-"
            snip = statistics.median(snippet_len[r["url"]] for r in group) if group else 0
            print(f"{domain:<14}{depth:<10}{len(ok)} of {len(group):<4}{median:>11}{snip:>16.0f}")
    known = [c for c in credits.values() if c is not None]
    per_depth = ", ".join(f"{d}: {c}" for d, c in credits.items())
    print(f"Credits used: {sum(known) if known else 'not reported'} ({per_depth})")

    print("\nPreviews (first successful result per domain and depth)")
    for domain in EXTRACT_TEST_DOMAINS:
        for depth in EXTRACT_TEST_DEPTHS:
            ok = [r for r in rows if r["source_domain"] == domain and r["depth"] == depth and r["success"]]
            print(f"\n--- {domain} / {depth} ---")
            if not ok:
                errors = {r["error"] for r in rows if r["source_domain"] == domain and r["depth"] == depth}
                print(f"no successful result. errors: {errors}")
                continue
            r = ok[0]
            print(f"{r['url']}\ncontent {r['content_length']} chars vs snippet {snippet_len[r['url']]} chars")
            print(repr((r["raw_content"] or "")[:EXTRACT_TEST_PREVIEW_CHARS]))


if __name__ == "__main__":
    main()
