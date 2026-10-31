"""Validation: clean and check the extracted experiences before they are loaded.

Input: data/extracted/extracted.jsonl (the post-processed "answer" of each line; for an id with
several answered lines, the last one counts). Lines with an error or a null answer are skipped and
counted. Steps per experience, in order:
1. company normalization: strip suffixes (LLC, Inc, Ltd, Pvt Ltd, Corp, Corporation, Co.), apply
   aliases (facebook -> Meta, aws -> Amazon with org AWS, ...), then use the most common
   capitalization of each name across the whole file ("Linkedin" -> "LinkedIn")
2. drop unnamed companies ("unnamed company"): null or empty, starting with "a "/"an "/"the ",
   or made only of generic words ("small startup")
3. drop experiences with no rounds ("no rounds"; a safety check, post-processing prevents this)
4. intern fix: role mentions intern/internship and level is null -> level "Intern"; a role that is
   only "intern"/"internship" becomes null
5. duplicates within a post (same person, company, outcome and rounds): keep one ("duplicate")
6. complete: true if at least one round has a non-empty focus list
7. flags (kept, never dropped): waited_but_not_waiting, days_out_of_range, odd_company
Word lists, aliases and thresholds are in config/validation.py. Every run rebuilds the outputs
from extracted.jsonl, so it's safe to rerun. Deterministic, no API calls, nothing from eval/.
File access is only in load_extracted() and save_validated(), so storage can change (e.g. to
MongoDB) without touching the rules.
"""

import json
import os
import re
from collections import Counter, defaultdict

from config.paths import (
    EXTRACTED_FILE,
    VALIDATED_DIR,
    VALIDATED_FILE,
    VALIDATION_DROPPED_FILE,
    VALIDATION_REVIEW_FILE,
)
from config.validation import (
    COMPANY_ALIASES,
    COMPANY_SUFFIXES,
    DAYS_MAX,
    DAYS_MIN,
    DROP_EXAMPLES,
    GENERIC_COMPANY_WORDS,
    INTERN_LEVEL,
    INTERN_WORDS,
    ODD_COMPANY_MAX_CHARS,
    ODD_COMPANY_MAX_WORDS,
    TOP_COMPANIES,
    UNNAMED_PREFIXES,
    WAITING_OUTCOMES,
)

DAYS_FIELDS = ("days_until_heard_back", "days_waited")
FLAGS = ("waited_but_not_waiting", "days_out_of_range", "odd_company")
DROP_REASONS = ("unnamed company", "no rounds", "duplicate")
OUTPUT_FIELDS = ("person", "company", "org", "role", "level", "country", "how_applied", "outcome", "rounds")

SUFFIXES = sorted((s.lower() for s in COMPANY_SUFFIXES), key=len, reverse=True)
ALIASES = {name.lower(): target for name, target in COMPANY_ALIASES.items()}
ALIAS_NAMES = {company.lower(): company for company, _ in COMPANY_ALIASES.values()}  # canonical spelling
GENERIC = {w.lower() for w in GENERIC_COMPANY_WORDS}
PREFIXES = tuple(p.lower() for p in UNNAMED_PREFIXES)
WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
INTERN = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, INTERN_WORDS), key=len, reverse=True)) + r")s?\b",
                    re.IGNORECASE)
WAITING = set(WAITING_OUTCOMES)


# Storage: the only functions that touch files

def load_extracted(path=EXTRACTED_FILE):
    """Return (posts, counts). posts: [{post_id, source_domain, url, experiences}] from the last
    answered line per id, in first-seen order. counts: lines, error_lines (error or null answer)."""
    posts, counts = {}, Counter()
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            counts["lines"] += 1
            if row.get("error") or row.get("answer") is None:
                counts["error_lines"] += 1
                continue
            posts[row["id"]] = {
                "post_id": row["id"],
                "source_domain": row.get("source_domain"),
                "url": row.get("url"),
                "experiences": row["answer"].get("experiences") or [],
            }
    return list(posts.values()), counts


def write_atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save_validated(kept, dropped, review):
    """Rebuild every output file (temp file, then rename)."""
    VALIDATED_DIR.mkdir(parents=True, exist_ok=True)
    write_atomic(VALIDATED_FILE, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept))
    write_atomic(VALIDATION_DROPPED_FILE, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in dropped))
    write_atomic(VALIDATION_REVIEW_FILE, review)


# Step 1: company normalization

def strip_suffixes(name):
    """Remove trailing suffixes (and the "," or space before them), repeatedly: "Acme, Inc." -> "Acme"."""
    changed = True
    while changed:
        changed = False
        low = name.lower()
        for suffix in SUFFIXES:
            if low.endswith(suffix) and len(low) > len(suffix):
                before = name[:-len(suffix)]
                if before[-1] in " ,":
                    name = before.rstrip(" ,")
                    changed = True
                    break
    return name


def base_company(name):
    """(name before file-wide capitalization, alias org or None, alias applied). Aliases are
    checked before and after the suffixes are stripped. None for a null or empty name."""
    if not name or not name.strip():
        return None, None, False
    name = " ".join(name.split())
    for candidate in (name, strip_suffixes(name)):
        target = ALIASES.get(candidate.lower())
        if target:
            return target[0], target[1], True
    return strip_suffixes(name), None, False


def capitalization_map(posts):
    """lowercase name -> its most common spelling across the file (alias targets keep their own).
    A tie goes to the spelling with more capital letters ("LinkedIn" over "Linkedin"), then to the
    alphabetically first, so the result doesn't depend on file order."""
    spellings = defaultdict(Counter)
    for post in posts:
        for exp in post["experiences"]:
            name = base_company(exp.get("company"))[0]
            if name:
                spellings[name.lower()][name] += 1
    best = {key: min(counter, key=lambda s: (-counter[s], -sum(c.isupper() for c in s), s))
            for key, counter in spellings.items()}
    best.update(ALIAS_NAMES)
    return best


# Steps 2-7

def is_unnamed(company):
    if not company or not company.strip():
        return True
    low = company.strip().lower()
    if low.startswith(PREFIXES):
        return True
    words = WORD.findall(low)
    return not words or all(w in GENERIC for w in words)


def as_number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def has_focus(round_):
    focus = round_.get("focus")
    return bool(focus) and (not isinstance(focus, str) or bool(focus.strip()))


def flags_for(record):
    flags = []
    rounds = record["rounds"]
    if any(r.get("days_waited") for r in rounds) and record["outcome"] not in WAITING:
        flags.append("waited_but_not_waiting")
    numbers = [as_number(r.get(f)) for r in rounds for f in DAYS_FIELDS if r.get(f) is not None]
    if any(n is not None and (n < DAYS_MIN or n > DAYS_MAX) for n in numbers):
        flags.append("days_out_of_range")
    company = record["company"]
    if (len(company) > ODD_COMPANY_MAX_CHARS or len(company.split()) > ODD_COMPANY_MAX_WORDS
            or (company == company.lower() and any(c.isalpha() for c in company))):
        flags.append("odd_company")
    return flags


def round_key(round_):
    focus = round_.get("focus")
    focus = tuple(focus) if isinstance(focus, list) else focus
    return (round_.get("stage"), focus, round_.get("days_until_heard_back"), round_.get("days_waited"))


def validate(posts):
    """Apply steps 1-7. Returns (kept records, dropped records, counts)."""
    spelling = capitalization_map(posts)
    kept, dropped, counts = [], [], Counter()
    for post in posts:
        seen = set()
        for exp in post["experiences"]:
            counts["experiences_in"] += 1
            original = exp.get("company")
            record = {"post_id": post["post_id"], "source_domain": post["source_domain"], "url": post["url"]}
            record.update({field: exp.get(field) for field in OUTPUT_FIELDS})
            record["rounds"] = exp.get("rounds") or []

            name, alias_org, alias_applied = base_company(original)  # 1
            company = spelling.get(name.lower(), name) if name else None
            if alias_applied:
                counts["aliases_applied"] += 1
                if alias_org and not record["org"]:
                    record["org"] = alias_org
            if company != original:
                counts["companies_normalized"] += 1
            record["company"] = company

            reason = None
            if is_unnamed(company):  # 2
                reason = "unnamed company"
            elif not record["rounds"]:  # 3
                reason = "no rounds"
            if reason:
                dropped.append({"post_id": post["post_id"], "company": original, "reason": reason})
                continue

            role = record["role"]  # 4
            if role and INTERN.search(role):
                fixed = False
                if not record["level"]:
                    record["level"] = INTERN_LEVEL
                    fixed = True
                if role.strip().lower() in INTERN_WORDS:
                    record["role"] = None
                    fixed = True
                counts["intern_fixes"] += fixed

            key = (record["person"], company.lower(), record["outcome"],  # 5
                   tuple(round_key(r) for r in record["rounds"]))
            if key in seen:
                dropped.append({"post_id": post["post_id"], "company": original, "reason": "duplicate"})
                counts["duplicates_removed"] += 1
                continue
            seen.add(key)

            record["complete"] = any(has_focus(r) for r in record["rounds"])  # 6
            record["flags"] = flags_for(record)  # 7
            kept.append(record)
    return kept, dropped, counts


# Report

def describe(record):
    """Three lines: "Company · person · outcome", the rounds, and the post url."""
    parts = []
    for r in record["rounds"]:
        focus = r.get("focus")
        focus = ", ".join(focus) if isinstance(focus, list) else (focus or "")
        days = r.get("days_until_heard_back") or "-"
        if r.get("days_waited"):
            days += f" (waited {r['days_waited']})"
        parts.append(f"R{r.get('order')}: {r.get('stage')} [{focus}] → {days}")
    return (f"{record['company']} · {record['person']} · {record['outcome']}\n"
            f"{' · '.join(parts) or '(no rounds)'}\n{record['url']}\n")


def review_markdown(kept):
    lines = ["# Validation review: flagged experiences\n",
             "Flagged records are kept; check them by hand. Rebuilt by `python -m validation.validate`.\n"]
    for flag in FLAGS:
        records = [r for r in kept if flag in r["flags"]]
        lines.append(f"\n## {flag} ({len(records)})\n")
        for record in records:
            lines.append(f"\n```text\n{describe(record)}```\n")
    return "".join(lines)


def main():
    posts, load_counts = load_extracted()
    kept, dropped, counts = validate(posts)
    save_validated(kept, dropped, review_markdown(kept))

    print(f"Posts read: {len(posts)} (from {load_counts['lines']} lines in {EXTRACTED_FILE.name}); "
          f"error lines skipped: {load_counts['error_lines']}; experiences in: {counts['experiences_in']}")

    print("\nDropped")
    by_reason = defaultdict(list)
    for d in dropped:
        by_reason[d["reason"]].append(d["company"])
    for reason in DROP_REASONS:
        companies = by_reason[reason]
        examples = f" (e.g. {', '.join(repr(c) for c in companies[:DROP_EXAMPLES])})" if companies else ""
        print(f"  {reason}: {len(companies)}{examples}")

    print("\nFixes")
    print(f"  companies normalized: {counts['companies_normalized']}")
    print(f"  aliases applied: {counts['aliases_applied']}")
    print(f"  intern fixes: {counts['intern_fixes']}")
    print(f"  duplicates removed: {counts['duplicates_removed']}")

    complete = sum(r["complete"] for r in kept)
    print(f"\nKept experiences: {len(kept)} (complete: {complete} true, {len(kept) - complete} false)")

    print("\nFlags")
    for flag in FLAGS:
        print(f"  {flag}: {sum(flag in r['flags'] for r in kept)}")

    print(f"\nTop {TOP_COMPANIES} companies by kept experiences")
    for company, n in Counter(r["company"] for r in kept).most_common(TOP_COMPANIES):
        print(f"  {company}: {n}")

    print(f"\nSaved {VALIDATED_FILE}")
    print(f"Saved {VALIDATION_DROPPED_FILE}")
    print(f"Saved {VALIDATION_REVIEW_FILE}")


if __name__ == "__main__":
    main()
