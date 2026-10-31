"""Fetch full page content for snippet-only Tavily rows via Tavily Extract.

Reads rule_kept.jsonl (Tavily rows with needs_full_fetch true), extracts them in
batches per domain, and appends one raw line per URL attempted to
tavily_fetched.jsonl. Progress (fetched ids, failed ids, credits used) is saved
after every batch, and a cumulative credit budget is never exceeded.
"""

import argparse
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

from collectors.tavily import load_api_key, load_json, save_json
from config.paths import RAW_DIR, RULE_KEPT_FILE, STATE_DIR, TAVILY_FETCH_PROGRESS_FILE, TAVILY_FETCHED_FILE
from config.tavily import (
    CREDIT_BUDGET,
    FETCH_BATCH_SIZE,
    FETCH_CREDITS_PER_5_URLS,
    FETCH_DEPTH,
    FETCH_ORDER,
    FETCH_PREVIEW_CHARS,
    FETCH_TIMEOUT,
    MAX_RETRIES,
    REQUEST_PAUSE,
)


def load_progress():
    progress = load_json(TAVILY_FETCH_PROGRESS_FILE, {})
    return {
        "fetched_ids": progress.get("fetched_ids", []),
        "failed_ids": progress.get("failed_ids", []),
        "credits_used": progress.get("credits_used", 0),
    }


def save_progress(progress):
    """Compact JSON, written atomically."""
    tmp = TAVILY_FETCH_PROGRESS_FILE.with_suffix(TAVILY_FETCH_PROGRESS_FILE.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(progress, f, separators=(",", ":"))
    tmp.replace(TAVILY_FETCH_PROGRESS_FILE)


def candidates():
    """Stream rule_kept.jsonl and return snippet-only Tavily rows per domain, in file order."""
    rows = defaultdict(list)
    with open(RULE_KEPT_FILE, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["source"] == "tavily" and row.get("needs_full_fetch") and row["source_domain"] in FETCH_DEPTH:
                rows[row["source_domain"]].append({"id": row["id"], "url": row["url"]})
    return rows


def batches(items):
    for i in range(0, len(items), FETCH_BATCH_SIZE):
        yield items[i:i + FETCH_BATCH_SIZE]


def estimate_credits(n_urls, depth):
    """Worst-case cost of one extract call."""
    return math.ceil(n_urls / 5) * FETCH_CREDITS_PER_5_URLS[depth]


def estimate_domain(n_urls, depth):
    return sum(estimate_credits(len(b), depth) for b in batches([None] * n_urls))


def extract_batch(client, urls, depth):
    """One extract call, retrying network errors. Returns (response, error)."""
    error = None
    for attempt in range(1 + MAX_RETRIES):
        time.sleep(REQUEST_PAUSE)
        try:
            return client.extract(urls, extract_depth=depth, include_usage=True, timeout=FETCH_TIMEOUT), None
        except Exception as e:
            error = e
            if attempt < MAX_RETRIES:
                backoff = 2 ** (attempt + 1)
                print(f"  request failed ({e}), retry {attempt + 1} of {MAX_RETRIES} in {backoff}s")
                time.sleep(backoff)
    return None, str(error)


def batch_rows(batch, domain, depth, resp, error):
    """Turn one extract response into one output row per URL."""
    results = {r.get("url"): r for r in (resp or {}).get("results", [])}
    failed = {r.get("url"): r.get("error") for r in (resp or {}).get("failed_results", [])}
    fetched_at = datetime.now(timezone.utc).isoformat()
    rows = []
    for item in batch:
        result = results.get(item["url"])
        raw = result.get("raw_content") if result else None
        if result is None:
            err = error or failed.get(item["url"]) or "missing from response"
        else:
            err = None
        rows.append({
            "id": item["id"],
            "url": item["url"],
            "source_domain": domain,
            "depth": depth,
            "success": result is not None,
            "raw_content": raw,
            "content_length": len(raw or ""),
            "error": err,
            "fetched_at": fetched_at,
        })
    return rows


def pending_by_domain(all_rows, progress, retry_failed):
    fetched = set(progress["fetched_ids"])
    failed = set(progress["failed_ids"])
    pending = {}
    for domain in FETCH_ORDER:
        if retry_failed:
            pending[domain] = [r for r in all_rows[domain] if r["id"] in failed and r["id"] not in fetched]
        else:
            pending[domain] = [r for r in all_rows[domain] if r["id"] not in fetched and r["id"] not in failed]
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print pending URLs and estimated credits, no API calls")
    parser.add_argument("--limit", type=int, help="fetch only the first N pending URLs")
    parser.add_argument("--retry-failed", action="store_true", help="retry only previously failed ids")
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    progress = load_progress()
    all_rows = candidates()
    pending = pending_by_domain(all_rows, progress, args.retry_failed)
    mode = "previously failed" if args.retry_failed else "pending"

    if args.dry_run:
        total_urls = total_credits = 0
        print(f"{'domain':<14}{'depth':<10}{mode:>18}{'est. credits':>14}")
        for domain in FETCH_ORDER:
            n = len(pending[domain])
            est = estimate_domain(n, FETCH_DEPTH[domain])
            total_urls += n
            total_credits += est
            print(f"{domain:<14}{FETCH_DEPTH[domain]:<10}{n:>18}{est:>14}")
        print(f"{'total':<24}{total_urls:>18}{total_credits:>14}")
        print(f"\nCredits already used: {progress['credits_used']} of {CREDIT_BUDGET} "
              f"(remaining {CREDIT_BUDGET - progress['credits_used']})")
        print(f"Already fetched: {len(progress['fetched_ids'])}, previously failed: {len(progress['failed_ids'])}")
        return

    queue = [(domain, item) for domain in FETCH_ORDER for item in pending[domain]]
    if args.limit is not None:
        queue = queue[:args.limit]
    print(f"Fetching {len(queue)} {mode} URLs (credits used so far: {progress['credits_used']} of {CREDIT_BUDGET})")

    from tavily import TavilyClient

    client = TavilyClient(api_key=load_api_key())
    fetched = set(progress["fetched_ids"])
    failed = set(progress["failed_ids"])
    credits_this_run = 0
    attempted = Counter()
    succeeded = Counter()
    lengths = defaultdict(list)
    previews = {}
    stopped = False

    with open(TAVILY_FETCHED_FILE, "a", encoding="utf-8") as out:
        for domain in FETCH_ORDER:
            items = [item for d, item in queue if d == domain]
            depth = FETCH_DEPTH[domain]
            for batch in batches(items):
                estimate = estimate_credits(len(batch), depth)
                if progress["credits_used"] + estimate > CREDIT_BUDGET:
                    print(f"Credit budget reached: {progress['credits_used']} used + {estimate} estimated "
                          f"> {CREDIT_BUDGET}. Stopping.")
                    stopped = True
                    break

                resp, error = extract_batch(client, [item["url"] for item in batch], depth)
                usage = (resp or {}).get("usage") or {}
                credits = usage.get("credits")
                if credits is None:
                    credits = estimate if resp is not None else 0  # no usage reported: assume worst case
                progress["credits_used"] += credits
                credits_this_run += credits

                rows = batch_rows(batch, domain, depth, resp, error)
                for row in rows:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    attempted[domain] += 1
                    if row["success"]:
                        succeeded[domain] += 1
                        lengths[domain].append(row["content_length"])
                        previews.setdefault(domain, row)
                        fetched.add(row["id"])
                        failed.discard(row["id"])
                    else:
                        failed.add(row["id"])
                out.flush()

                progress["fetched_ids"] = sorted(fetched)
                progress["failed_ids"] = sorted(failed - fetched)
                save_progress(progress)
                ok = sum(r["success"] for r in rows)
                print(f"[{domain}] batch of {len(batch)} ({depth}): {ok} ok, {len(batch) - ok} failed, "
                      f"{credits} credits (total {progress['credits_used']})")
                if error:
                    print(f"  FAILED batch: {error}")
            if stopped:
                break

    remaining = pending_by_domain(all_rows, progress, args.retry_failed)
    print("\nSummary")
    print(f"{'domain':<14}{'attempted':>10}{'succeeded':>10}{'failed':>8}{'median len':>12}")
    for domain in FETCH_ORDER:
        median = f"{statistics.median(lengths[domain]):.0f}" if lengths[domain] else "-"
        print(f"{domain:<14}{attempted[domain]:>10}{succeeded[domain]:>10}"
              f"{attempted[domain] - succeeded[domain]:>8}{median:>12}")
    print(f"Credits used this run: {credits_this_run}")
    print(f"Total credits used: {progress['credits_used']} of {CREDIT_BUDGET} "
          f"(remaining {CREDIT_BUDGET - progress['credits_used']})")
    print(f"URLs still {mode} per domain:")
    for domain in FETCH_ORDER:
        print(f"  {domain}: {len(remaining[domain])}")
    print(f"Previously failed (use --retry-failed): {len(progress['failed_ids'])}")

    print("\nPreviews (one successful URL per domain)")
    for domain in FETCH_ORDER:
        if domain in previews:
            row = previews[domain]
            print(f"--- {domain}: {row['url']} ({row['content_length']} chars)")
            print(repr(row["raw_content"][:FETCH_PREVIEW_CHARS]))


if __name__ == "__main__":
    main()
