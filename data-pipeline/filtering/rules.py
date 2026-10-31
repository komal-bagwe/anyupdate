"""Rule-based filter over normalized or merged rows.

Streams the input file (default data/filtered/normalized.jsonl) and splits it into
kept and dropped files (default rule_kept.jsonl and rule_dropped.jsonl). Rules run
in order and the first one a row fails becomes its drop_reason. Kept rows get
signals, plus needs_full_fetch when the input has no fetch_status yet; all other
fields are copied.
"""

import argparse
import json
import os
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from config.filters import (
    INTERVIEW_WORDS,
    JOB_AD_PHRASES,
    JOB_AD_PIPE_WORDS,
    MIN_TEXT_CHARS,
    OUTCOME_WORDS,
    ROUND_CONTENT_WORDS,
    SPOT_CHECK_CHARS,
    SPOT_CHECK_DROPPED_PER_REASON,
    SPOT_CHECK_KEPT,
    SPOT_CHECK_SEED,
    TIMING_WORDS,
)
from config.paths import RULE_DROPPED_FILE, RULE_KEPT_FILE, RULES_INPUT

RULE_ORDER = ["too_short", "duplicate_text", "job_ad", "no_interview_word", "no_outcome_or_round_content"]


def term_pattern(term):
    """Whole-word, case-insensitive pattern. Spaces match any whitespace, apostrophes match ' or ’."""
    parts = [re.escape(word) for word in term.split()]
    body = r"\s+".join(parts).replace("'", "['’]")
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)


def pipe_pattern(word):
    return re.compile(rf"\|\s*{re.escape(word)}\s*\|", re.IGNORECASE)


JOB_AD_PATTERNS = [(p, term_pattern(p)) for p in JOB_AD_PHRASES] + [
    (f"| {w} |", pipe_pattern(w)) for w in JOB_AD_PIPE_WORDS
]
SIGNAL_PATTERNS = {
    "outcome": [term_pattern(t) for t in OUTCOME_WORDS],
    "round_content": [term_pattern(t) for t in ROUND_CONTENT_WORDS],
    "timing": [term_pattern(t) for t in TIMING_WORDS],
}
INTERVIEW_PATTERNS = [term_pattern(t) for t in INTERVIEW_WORDS]


def any_match(patterns, text):
    return any(p.search(text) for p in patterns)


def check(row, seen_texts):
    """Return (drop_reason, drop_detail, signals). drop_reason is None for kept rows."""
    plain = row.get("text_plain") or ""
    text = (row.get("title") or "") + "\n" + plain

    if len(plain) < MIN_TEXT_CHARS:
        return "too_short", None, None

    key = plain.strip().lower()
    if key in seen_texts:
        return "duplicate_text", None, None
    seen_texts.add(key)

    for phrase, pattern in JOB_AD_PATTERNS:
        if pattern.search(text):
            return "job_ad", phrase, None

    if not any_match(INTERVIEW_PATTERNS, text):
        return "no_interview_word", None, None

    signals = [name for name, patterns in SIGNAL_PATTERNS.items() if any_match(patterns, text)]
    if not row.get("is_snippet") and "outcome" not in signals and "round_content" not in signals:
        return "no_outcome_or_round_content", None, None

    return None, None, signals


def short(text):
    text = text or ""
    return text[:SPOT_CHECK_CHARS] + ("..." if len(text) > SPOT_CHECK_CHARS else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=RULES_INPUT, help="rows to filter (JSONL)")
    parser.add_argument("--kept", type=Path, default=RULE_KEPT_FILE, help="output for kept rows")
    parser.add_argument("--dropped", type=Path, default=RULE_DROPPED_FILE, help="output for dropped rows")
    args = parser.parse_args()
    if args.input.resolve() in (args.kept.resolve(), args.dropped.resolve()):
        parser.error("--input must differ from --kept and --dropped")

    args.kept.parent.mkdir(parents=True, exist_ok=True)
    args.dropped.parent.mkdir(parents=True, exist_ok=True)
    seen_texts = set()
    total = 0
    kept_by = Counter()
    dropped_by = Counter()
    reasons = defaultdict(Counter)
    combos = Counter()
    full_fetch = Counter()
    adds_full_fetch = False
    kept_samples = []
    dropped_samples = defaultdict(list)

    kept_tmp = args.kept.with_suffix(args.kept.suffix + ".tmp")
    dropped_tmp = args.dropped.with_suffix(args.dropped.suffix + ".tmp")
    with open(args.input, encoding="utf-8") as f, \
            open(kept_tmp, "w", encoding="utf-8") as kept_out, \
            open(dropped_tmp, "w", encoding="utf-8") as dropped_out:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            total += 1
            reason, detail, signals = check(row, seen_texts)
            source, domain = row["source"], row["source_domain"]

            if reason is None:
                row["signals"] = signals
                if "fetch_status" not in row:  # fetch step hasn't run on this input yet
                    row["needs_full_fetch"] = bool(row.get("is_snippet"))
                    adds_full_fetch = True
                kept_out.write(json.dumps(row, ensure_ascii=False) + "\n")
                kept_by[source] += 1
                kept_by[domain] += 1
                combos[" + ".join(signals) or "none"] += 1
                if row.get("needs_full_fetch"):
                    full_fetch[domain] += 1
                kept_samples.append((row["id"], domain, signals, short(row["text_plain"])))
            else:
                row["drop_reason"] = reason
                row["drop_detail"] = detail
                dropped_out.write(json.dumps(row, ensure_ascii=False) + "\n")
                dropped_by[source] += 1
                dropped_by[domain] += 1
                reasons[reason][source] += 1
                dropped_samples[reason].append((row["id"], domain, reason, detail, short(row["text_plain"])))
    os.replace(kept_tmp, args.kept)
    os.replace(dropped_tmp, args.dropped)

    kept = sum(kept_by[s] for s in ("hn", "tavily"))
    print(f"Read {total} rows from {args.input}")
    print(f"Saved {kept} kept rows to {args.kept}")
    print(f"Saved {total - kept} dropped rows to {args.dropped}")

    print("\nSummary")
    print(f"Rows in: {total}, kept: {kept}, dropped: {total - kept}")
    print("Kept / dropped per source and source_domain:")
    for key in ("hn", "tavily", "news.ycombinator.com", "reddit.com", "medium.com", "leetcode.com", "linkedin.com"):
        print(f"  {key}: {kept_by[key]} / {dropped_by[key]}")
    print("Dropped per drop_reason (hn / tavily):")
    for reason in RULE_ORDER:
        print(f"  {reason}: {reasons[reason]['hn']} / {reasons[reason]['tavily']}")
    print(f"Tavily rows dropped by rule 5 (no_outcome_or_round_content) this run: "
          f"{reasons['no_outcome_or_round_content']['tavily']}")
    print("Kept rows per signal combination:")
    for combo, n in combos.most_common():
        print(f"  {combo}: {n}")
    if adds_full_fetch:
        print("Kept rows with needs_full_fetch true:")
        for domain in ("news.ycombinator.com", "reddit.com", "medium.com", "leetcode.com", "linkedin.com"):
            print(f"  {domain}: {full_fetch[domain]} of {kept_by[domain]}")

    rng = random.Random(SPOT_CHECK_SEED)
    print(f"\nSpot check (seed {SPOT_CHECK_SEED})")
    print(f"Kept ({SPOT_CHECK_KEPT} random):")
    for row_id, domain, signals, text in rng.sample(kept_samples, min(SPOT_CHECK_KEPT, len(kept_samples))):
        print(f"- {row_id} [{domain}] signals={signals}\n  {text!r}")
    for reason in RULE_ORDER:
        samples = dropped_samples[reason]
        if not samples:
            continue
        print(f"Dropped: {reason} ({SPOT_CHECK_DROPPED_PER_REASON} random):")
        for row_id, domain, reason, detail, text in rng.sample(samples, min(SPOT_CHECK_DROPPED_PER_REASON, len(samples))):
            extra = f" detail={detail!r}" if detail else ""
            print(f"- {row_id} [{domain}] {reason}{extra}\n  {text!r}")


if __name__ == "__main__":
    main()
