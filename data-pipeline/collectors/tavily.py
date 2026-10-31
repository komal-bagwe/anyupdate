"""Collect public interview-experience posts via the Tavily search API.

Runs every query against one domain at a time and appends each result, raw, to
tavily_results.jsonl. Progress is saved per query so a run can be resumed.
After all queries finish, results are deduplicated by URL into tavily_posts.jsonl.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

from dotenv import load_dotenv

from config.paths import (
    ENV_FILE,
    RAW_DIR,
    STATE_DIR,
    TAVILY_FAILED_FILE as FAILED_FILE,
    TAVILY_POSTS_FILE as POSTS_FILE,
    TAVILY_PROGRESS_FILE as PROGRESS_FILE,
    TAVILY_RESULTS_FILE as RESULTS_FILE,
)
from config.tavily import (
    COMPANIES,
    COMPANY_TEMPLATES,
    GENERIC_QUERIES,
    LINKEDIN_DOMAIN,
    MAIN_DOMAINS,
    MAX_RESULTS,
    MAX_RETRIES,
    REQUEST_PAUSE,
    SEARCH_DEPTH,
)


def save_json(path, data):
    """Write JSON atomically so an interruption never leaves a corrupt file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load_json(path, default):
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def query_key(q):
    return f"{q['domain']}|{q['query']}"


def build_queries():
    """Return every planned query as {query, domain, company}."""
    queries = []
    for domain in MAIN_DOMAINS:
        for company in COMPANIES:
            for template in COMPANY_TEMPLATES:
                queries.append({"query": template.format(company=company), "domain": domain, "company": company})
        for query in GENERIC_QUERIES:
            queries.append({"query": query, "domain": domain, "company": None})
    for query in GENERIC_QUERIES:
        queries.append({"query": query, "domain": LINKEDIN_DOMAIN, "company": None})
    return queries


def load_api_key():
    load_dotenv(ENV_FILE)
    key = os.getenv("TAVILY_API_KEY")
    if not key:
        sys.exit("TAVILY_API_KEY is missing. Add it to .env in the repo root: TAVILY_API_KEY=tvly-...")
    return key


def search(client, q):
    """Run one Tavily search, retrying up to MAX_RETRIES times. Returns (results, error)."""
    error = None
    for attempt in range(1 + MAX_RETRIES):
        time.sleep(REQUEST_PAUSE)
        try:
            resp = client.search(
                q["query"],
                search_depth=SEARCH_DEPTH,
                max_results=MAX_RESULTS,
                include_raw_content=True,
                include_domains=[q["domain"]],
            )
            return resp.get("results", []), None
        except Exception as e:
            error = e
            if attempt < MAX_RETRIES:
                backoff = 2 ** (attempt + 1)
                print(f"  request failed ({e}), retry {attempt + 1} of {MAX_RETRIES} in {backoff}s")
                time.sleep(backoff)
    return None, str(error)


def result_to_row(result, q, fetched_at):
    return {
        "source": "tavily",
        "source_domain": q["domain"],
        "source_id": result.get("url"),
        "url": result.get("url"),
        "title": result.get("title"),
        "text": result.get("raw_content") or result.get("content"),
        "snippet": result.get("content"),
        "date": result.get("published_date"),
        "matched_query": q["query"],
        "company": q["company"],
        "score": result.get("score"),
        "fetched_at": fetched_at,
    }


def run_queries(pending):
    """Run pending queries, appending results and saving progress after each one."""
    from tavily import TavilyClient

    client = TavilyClient(api_key=load_api_key())
    done = load_json(PROGRESS_FILE, [])
    failed = {f["key"]: f for f in load_json(FAILED_FILE, [])}
    stats = {"run": 0, "failed": 0, "results": 0, "empty": {}}

    with open(RESULTS_FILE, "a", encoding="utf-8") as out:
        for i, q in enumerate(pending, 1):
            key = query_key(q)
            results, error = search(client, q)
            if results is None:
                failed[key] = {"key": key, "query": q["query"], "domain": q["domain"], "error": error}
                save_json(FAILED_FILE, list(failed.values()))
                stats["failed"] += 1
                print(f"FAILED: {key} ({error})")
                continue

            fetched_at = datetime.now(timezone.utc).isoformat()
            for result in results:
                out.write(json.dumps(result_to_row(result, q, fetched_at), ensure_ascii=False) + "\n")
            out.flush()

            done.append(key)
            save_json(PROGRESS_FILE, done)
            if failed.pop(key, None):
                save_json(FAILED_FILE, list(failed.values()))

            stats["run"] += 1
            stats["results"] += len(results)
            if not results:
                stats["empty"][q["domain"]] = stats["empty"].get(q["domain"], 0) + 1
            print(f"query {i} of {len(pending)} [{q['domain']}] {q['query']!r}: {len(results)} results")
    return stats


def dedupe():
    """Stream the results file and write one line per unique URL."""
    posts = {}
    total = 0
    if RESULTS_FILE.exists():
        with open(RESULTS_FILE, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                total += 1
                post = posts.get(row["url"])
                if post is None:
                    post = dict(row, matched_query=[], company=[])
                    posts[row["url"]] = post
                if row["matched_query"] not in post["matched_query"]:
                    post["matched_query"].append(row["matched_query"])
                if row["company"] and row["company"] not in post["company"]:
                    post["company"].append(row["company"])

    tmp = POSTS_FILE.with_suffix(POSTS_FILE.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for post in posts.values():
            f.write(json.dumps(post, ensure_ascii=False) + "\n")
    os.replace(tmp, POSTS_FILE)
    return total, posts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print planned queries, make no API calls")
    parser.add_argument("--limit", type=int, help="run only the first N pending queries")
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    queries = build_queries()
    done = set(load_json(PROGRESS_FILE, []))
    pending = [q for q in queries if query_key(q) not in done]

    if args.dry_run:
        for i, q in enumerate(queries, 1):
            status = "done" if query_key(q) in done else "pending"
            print(f"{i:3}. [{q['domain']}] {q['query']!r} company={q['company']} ({status})")
        print(f"\nTotal planned queries: {len(queries)}")
        print(f"Already done: {len(queries) - len(pending)}, pending: {len(pending)}")
        return

    if args.limit is not None:
        pending = pending[:args.limit]
    print(f"Running {len(pending)} queries ({len(done)} already done)")
    stats = run_queries(pending)

    total, posts = dedupe()
    print(f"Saved {len(posts)} unique posts to {POSTS_FILE}")

    per_domain = {}
    for post in posts.values():
        per_domain[post["source_domain"]] = per_domain.get(post["source_domain"], 0) + 1
    linkedin_run = sum(1 for q in pending if q["domain"] == LINKEDIN_DOMAIN)

    print("\nSummary")
    print(f"Queries run: {stats['run']}")
    print(f"Queries failed: {stats['failed']}")
    print(f"Total results this run: {stats['results']} (all runs: {total})")
    print(f"Unique URLs: {len(posts)}")
    for domain in MAIN_DOMAINS + [LINKEDIN_DOMAIN]:
        print(f"  {domain}: {per_domain.get(domain, 0)}")
    print(f"LinkedIn queries with empty results this run: {stats['empty'].get(LINKEDIN_DOMAIN, 0)} of {linkedin_run}")


if __name__ == "__main__":
    main()