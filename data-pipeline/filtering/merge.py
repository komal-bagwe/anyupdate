"""Merge fetched full page content into the rule-kept rows.

Tavily rows that only had a snippet get the fetched raw_content as text and a
recomputed text_plain. Snippet-only rows that were never fetched successfully are
dropped. signals and needs_full_fetch are removed; the rule filter recomputes signals.
"""

import json
import os
import statistics
from collections import Counter, defaultdict

from config.paths import FILTERED_DIR, MERGE_FETCHED_INPUT, MERGE_ROWS_INPUT, MERGED_FILE
from filtering.normalize import to_plain

REMOVED_FIELDS = ("signals", "needs_full_fetch")
SAMPLE_CHARS = 300


def load_fetched():
    """Return {id: raw_content} for every id with at least one successful fetch line."""
    fetched = {}
    with open(MERGE_FETCHED_INPUT, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("success"):
                fetched[row["id"]] = row.get("raw_content")
    return fetched


def merge_row(row, fetched):
    """Return the merged row, or None if it needed a fetch that never succeeded."""
    if row["source"] == "tavily" and row.get("needs_full_fetch"):
        if row["id"] not in fetched:
            return None
        row["text"] = fetched[row["id"]]
        row["text_plain"] = to_plain(row["text"])
        row["is_snippet"] = False
        row["fetch_status"] = "fetched"
    else:
        row["fetch_status"] = "not_needed"
    for field in REMOVED_FIELDS:
        row.pop(field, None)
    return row


def truncate(row):
    row = dict(row)
    for field in ("text", "text_plain"):
        if row[field] and len(row[field]) > SAMPLE_CHARS:
            row[field] = row[field][:SAMPLE_CHARS] + "..."
    return row


def main():
    FILTERED_DIR.mkdir(parents=True, exist_ok=True)
    fetched = load_fetched()
    print(f"Loaded {len(fetched)} successfully fetched pages")

    rows_in = Counter()
    rows_out = Counter()
    dropped = Counter()
    statuses = Counter()
    before = defaultdict(list)
    after = defaultdict(list)
    sample = None

    tmp = MERGED_FILE.with_suffix(MERGED_FILE.suffix + ".tmp")
    with open(MERGE_ROWS_INPUT, encoding="utf-8") as f, open(tmp, "w", encoding="utf-8") as out:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            source, domain = row["source"], row["source_domain"]
            rows_in[source] += 1
            rows_in[domain] += 1
            before[domain].append(len(row.get("text_plain") or ""))

            row = merge_row(row, fetched)
            if row is None:
                dropped[source] += 1
                dropped[domain] += 1
                continue
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows_out[source] += 1
            rows_out[domain] += 1
            statuses[row["fetch_status"]] += 1
            after[domain].append(len(row["text_plain"]))
            if sample is None and row["fetch_status"] == "fetched":
                sample = row
    os.replace(tmp, MERGED_FILE)

    total_in = rows_in["hn"] + rows_in["tavily"]
    total_out = rows_out["hn"] + rows_out["tavily"]
    print(f"Saved {total_out} rows to {MERGED_FILE}")

    print("\nSummary")
    print(f"Rows in: {total_in}, out: {total_out}, dropped (fetch failed): {total_in - total_out}")
    print(f"{'':<22}{'in':>7}{'out':>7}{'dropped':>9}")
    for key in ["hn", "tavily"] + list(before):
        print(f"  {key:<20}{rows_in[key]:>7}{rows_out[key]:>7}{dropped[key]:>9}")
    print("Rows per fetch_status:")
    for status, n in statuses.items():
        print(f"  {status}: {n}")
    print("Median text_plain length per source_domain (before -> after):")
    for domain in before:
        after_median = f"{statistics.median(after[domain]):.0f}" if after[domain] else "-"
        print(f"  {domain}: {statistics.median(before[domain]):.0f} -> {after_median}")

    if sample:
        print("\nSample fetched row")
        print(json.dumps(truncate(sample), ensure_ascii=False))


if __name__ == "__main__":
    main()
