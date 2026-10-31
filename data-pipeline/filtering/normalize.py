"""Normalize raw collector output into one shared row format.

Reads the HN matched posts and the deduplicated Tavily posts from data/raw and
writes one JSON object per line to data/filtered/normalized.jsonl. Only reshapes
data: no record is dropped except exact duplicate ids, and raw text is kept as is.
"""

import hashlib
import html
import json
import os
import re
import statistics
from collections import Counter, defaultdict

from config.paths import FILTERED_DIR, NORMALIZE_HN_INPUT, NORMALIZE_TAVILY_INPUT, NORMALIZED_FILE

HN_DOMAIN = "news.ycombinator.com"
SAMPLE_CHARS = 300

BREAK_TAGS = re.compile(r"<\s*(p|br)\b[^>]*>", re.IGNORECASE)
OTHER_TAGS = re.compile(r"<[^>]+>")
SPACES = re.compile(r"[^\S\n]+")
BLANK_LINES = re.compile(r"\s*\n\s*")


def to_plain(text):
    """Turn raw HTML-ish text into plain text, for filtering only."""
    if not text:
        return ""
    text = BREAK_TAGS.sub("\n", text)
    text = OTHER_TAGS.sub("", text)
    text = html.unescape(text)
    text = SPACES.sub(" ", text)
    text = BLANK_LINES.sub("\n", text)
    return text.strip()


def hn_rows():
    with open(NORMALIZE_HN_INPUT, encoding="utf-8") as f:
        posts = json.load(f)
    for post in posts:
        text = post.get("text")
        is_story = post.get("type") == "story"
        yield {
            "id": f"hn:{post['id']}",
            "source": "hn",
            "source_domain": HN_DOMAIN,
            "url": post.get("link"),
            "post_type": post.get("type"),
            "title": (text or "").split("\n\n", 1)[0] if is_story else None,
            "text": text,
            "text_plain": to_plain(text),
            "is_snippet": False,
            "date": post.get("date"),
            "matched_queries": post.get("matched_phrases") or [],
            "company_hint": [],
            "parent_id": post.get("parent_id"),
        }, None


def tavily_rows():
    """Stream the Tavily posts file. Also yields whether text was identical to the snippet."""
    with open(NORMALIZE_TAVILY_INPUT, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            post = json.loads(line)
            url = post.get("url")
            text = post.get("text")
            is_snippet = text == post.get("snippet")
            yield {
                "id": "tavily:" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:16],
                "source": "tavily",
                "source_domain": post.get("source_domain"),
                "url": url,
                "post_type": "page",
                "title": post.get("title"),
                "text": text,
                "text_plain": to_plain(text),
                "is_snippet": is_snippet,
                "date": post.get("date"),
                "matched_queries": post.get("matched_query") or [],
                "company_hint": post.get("company") or [],
                "parent_id": None,
            }, is_snippet


def truncate(row):
    row = dict(row)
    for field in ("text", "text_plain"):
        if row[field] and len(row[field]) > SAMPLE_CHARS:
            row[field] = row[field][:SAMPLE_CHARS] + "..."
    return row


def main():
    FILTERED_DIR.mkdir(parents=True, exist_ok=True)
    seen = set()
    duplicates = 0
    per_source = Counter()
    per_type = Counter()
    empty_plain = 0
    null_date = Counter()
    lengths = defaultdict(list)
    snippet_only = Counter()
    samples = {}

    tmp = NORMALIZED_FILE.with_suffix(NORMALIZED_FILE.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as out:
        for rows in (hn_rows(), tavily_rows()):
            for row, text_is_snippet in rows:
                if row["id"] in seen:
                    duplicates += 1
                    continue
                seen.add(row["id"])
                out.write(json.dumps(row, ensure_ascii=False) + "\n")

                per_source[row["source"]] += 1
                per_type[row["post_type"]] += 1
                if not row["text_plain"]:
                    empty_plain += 1
                if row["date"] is None:
                    null_date[row["source"]] += 1
                lengths[row["source_domain"]].append(len(row["text_plain"]))
                if text_is_snippet:
                    snippet_only[row["source_domain"]] += 1
                samples.setdefault(row["source"], row)
    os.replace(tmp, NORMALIZED_FILE)

    print(f"Saved {len(seen)} rows to {NORMALIZED_FILE}")
    print("\nSummary")
    print(f"Total rows written: {len(seen)} (duplicate ids skipped: {duplicates})")
    for source, n in per_source.items():
        print(f"  {source}: {n}")
    print("Rows per post_type:")
    for post_type, n in per_type.items():
        print(f"  {post_type}: {n}")
    print(f"Rows with empty text_plain: {empty_plain}")
    print("Rows with null date:")
    for source in per_source:
        print(f"  {source}: {null_date[source]}")
    print("text_plain length per source_domain (median / average):")
    for domain, values in lengths.items():
        print(f"  {domain}: {statistics.median(values):.0f} / {statistics.mean(values):.0f}")
    print("Tavily rows where text is identical to snippet (no full page content):")
    for domain, values in lengths.items():
        if domain != HN_DOMAIN:
            print(f"  {domain}: {snippet_only[domain]} of {len(values)}")

    print("\nSample rows")
    for source in ("hn", "tavily"):
        if source in samples:
            print(json.dumps(truncate(samples[source]), ensure_ascii=False))


if __name__ == "__main__":
    main()
