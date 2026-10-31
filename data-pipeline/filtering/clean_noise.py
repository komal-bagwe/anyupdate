"""Noise removal and person splitting: prepare each post's text for extraction.

Noise removal deletes site UI, ads, bots and footers. Two methods, per source_domain (rules in
config/clean.py):
- Section markers: keep only the text from a start marker to an end marker.
- Line filters: inside what's kept, delete junk blocks and junk lines.
Text is never rewritten, only deleted. Each row gets text_clean = noise removal applied to
clean(text_plain) (clean() below: images dropped, links unwrapped, blank lines collapsed) and
clean_flags (start_missing, end_missing, heavy_cut, split_failed). Person splitting then adds
segments and text_model (OP / User N, no real usernames). Every other field, text_plain
included, is copied unchanged.

Default: reads data/filtered/model_kept.jsonl (never modified) and writes
data/filtered/clean_kept.jsonl. --input/--output (and --md for a readable copy) clean any rows
the same way, e.g. the extraction gold set into eval/. Production code: nothing is imported or
read from eval/ unless passed on the command line. No API calls.
"""

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from config.clean import (
    FLAG_EXAMPLES,
    HEAVY_CUT_SHARE,
    LEETCODE_DATE_LINE,
    MEDIUM_READ_TIME_LINE,
    MIN_SCRUB_NAME_CHARS,
    REDDIT_AUTHOR_LINE,
    REDDIT_COMMENTS_HEADING,
    REDDIT_TIME_LINE,
    REDDIT_USERNAME_LINE,
    SITE_RULES,
    SPLIT_SITES,
    UNKNOWN_USERNAMES,
    USERNAME_MAX_CHARS,
)
from config.paths import CLEAN_KEPT_FILE, CLEAN_NOISE_INPUT

FLAGS = ("start_missing", "end_missing", "heavy_cut", "split_failed")
UNKNOWN = set(UNKNOWN_USERNAMES)
REDDIT_AUTHOR = re.compile(REDDIT_AUTHOR_LINE)
REDDIT_HEADING = re.compile(REDDIT_COMMENTS_HEADING)
REDDIT_USERNAME = re.compile(REDDIT_USERNAME_LINE)
REDDIT_TIME = re.compile(REDDIT_TIME_LINE)
LEETCODE_DATE = re.compile(LEETCODE_DATE_LINE)
MEDIUM_READ_TIME = re.compile(MEDIUM_READ_TIME_LINE)
URL = r"\((?:[^()\s]|\([^()\s]*\))*\)"  # allows one level of parentheses inside the URL
IMAGE = re.compile(r"!\[[^\]]*\]" + URL)
LINK = re.compile(r"\[([^\]]*)\]" + URL)
BLANK_LINES = re.compile(r"\n[ \t]*(?:\n[ \t]*)+")
# Emojis and emoji-only symbols: pictographs, emoticons, flags, dingbats and misc symbols, plus the
# joiners and modifiers that build emoji sequences (variation selector, ZWJ, keycap, tag characters).
# Bullets and dots the noise rules match (•, ·) are outside these ranges. One space next to a run is
# removed too: before it ("offer 🎉!" -> "offer!"), or after it at the start of a line ("🔥 Amazon" -> "Amazon").
EMOJI_CHARS = r"[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿️‍⃣\U000E0020-\U000E007F]+"
EMOJI = re.compile(rf"^{EMOJI_CHARS} ?| ?{EMOJI_CHARS}", re.MULTILINE)


def clean(text):
    """Light cleanup before noise removal: drop images, unwrap links, collapse blank lines."""
    text = IMAGE.sub("", text or "")
    text = LINK.sub(r"\1", text)
    return BLANK_LINES.sub("\n\n", text).strip()


def compile_rules():
    """Compile every pattern in SITE_RULES once."""
    def marker(m):
        return [re.compile(p) for p in m] if isinstance(m, list) else [re.compile(m)]

    compiled = {}
    for domain, rules in SITE_RULES.items():
        compiled[domain] = {
            "start": [marker(m) for m in rules.get("start", [])],
            "end": [marker(m) for m in rules.get("end", [])],
            "blocks": [{"start": re.compile(b["start"]),
                        "end": "blank" if b["end"] == "blank" else re.compile(b["end"]),
                        "max_lines": b["max_lines"]} for b in rules.get("blocks", [])],
            "lines": [re.compile(p) for p in rules.get("lines", [])],
            "drop_trailing_pre_start_lines": rules.get("drop_trailing_pre_start_lines", False),
        }
    return compiled


def find_marker(lines, markers, start_at):
    """Index of the first line (from start_at) where any marker matches, or None.
    A marker is a list of patterns that must match consecutive lines."""
    for i in range(start_at, len(lines)):
        for patterns in markers:
            if i + len(patterns) <= len(lines) and all(
                    p.fullmatch(lines[i + k].strip()) for k, p in enumerate(patterns)):
                return i
    return None


def delete_blocks(lines, blocks):
    out, i = [], 0
    while i < len(lines):
        stripped = lines[i].strip()
        block = next((b for b in blocks if b["start"].fullmatch(stripped)), None)
        if block:
            for j in range(i + 1, min(i + 1 + block["max_lines"], len(lines))):
                if block["end"] == "blank":
                    if not lines[j].strip():
                        i = j  # keep the blank line
                        break
                elif block["end"].fullmatch(lines[j].strip()):
                    i = j + 1  # the end line is deleted too
                    break
            else:
                out.append(lines[i])  # end not found: delete nothing
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return out


def remove_noise(text, rules):
    """Return (cleaned text, flags). Deletes lines, and emojis inside the kept lines; never edits otherwise."""
    flags = []
    lines = text.split("\n")
    start = find_marker(lines, rules["start"], 0)
    if start is None:
        flags.append("start_missing")
        start = 0
    end = find_marker(lines, rules["end"], start + 1)
    if end is None:
        flags.append("end_missing")
        end = len(lines)
    pre_start = {line.strip() for line in lines[:start] if line.strip()}

    kept = delete_blocks(lines[start:end], rules["blocks"])
    kept = [line for line in kept if not any(p.fullmatch(line.strip()) for p in rules["lines"])]
    if rules["drop_trailing_pre_start_lines"]:
        while kept and (not kept[-1].strip() or kept[-1].strip() in pre_start):
            kept.pop()
    # Emojis go last, after the markers and line filters have matched the original lines
    text = EMOJI.sub("", "\n".join(kept))
    return BLANK_LINES.sub("\n\n", text).strip(), flags


class PersonLabels:
    """Labels for one post: OP for the author, User 1, User 2, ... for everyone else in order of first
    appearance. A name that can't identify a person gets a new number every time. The real names are
    only kept in memory, to replace them inside the texts; they are never stored."""

    def __init__(self, author):
        key = (author or "").strip().lower()
        self.author = None if key in UNKNOWN else key
        self.labels, self.count = {}, 0
        self.known = {author.strip(): "OP"} if self.author else {}  # real name -> label, for scrub()

    def get(self, name):
        key = (name or "").strip().lower()
        if key in UNKNOWN:
            self.count += 1
            return f"User {self.count}"
        if key == self.author:
            label = "OP"
        elif key in self.labels:
            label = self.labels[key]
        else:
            self.count += 1
            label = self.labels[key] = f"User {self.count}"
        self.known[name.strip()] = label
        return label

    def scrub(self, text):
        """Replace every known real name (and "u/<name>") inside text with its label."""
        for name in sorted(self.known, key=len, reverse=True):
            if len(name) >= MIN_SCRUB_NAME_CHARS:
                text = re.sub(rf"(?<![\w-])(?:u/)?{re.escape(name)}(?![\w-])", self.known[name], text,
                              flags=re.IGNORECASE)
        return text


def join(lines):
    return "\n".join(lines).strip()


def prev_nonblank(lines, i):
    """Index of the last non-blank line before i, or None."""
    return next((j for j in range(i - 1, -1, -1) if lines[j].strip()), None)


def split_reddit(lines, row):
    """Return (author, post lines, [(username, comment lines)], failed).
    The author is the "u/<name>" header line before the title, read from clean(text_plain)
    (noise removal starts at the title, so it isn't in text_clean)."""
    header = clean(row.get("text_plain")).split("\n")
    title_at = next((i for i, l in enumerate(header) if l.startswith("# ")), len(header))
    author = next((m.group(1) for l in header[:title_at] if (m := REDDIT_AUTHOR.fullmatch(l.strip()))), None)

    heading = next((i for i, l in enumerate(lines) if REDDIT_HEADING.fullmatch(l.strip())), None)
    starts = [i for i in range(len(lines) - 1)
              if REDDIT_USERNAME.fullmatch(lines[i].strip()) and REDDIT_TIME.fullmatch(lines[i + 1].strip())]
    if not starts:
        # An empty comments section is a post with no comments, not a failed split
        empty_section = heading is not None and not join(lines[heading + 1:])
        post = lines[:heading] if empty_section else lines
        return author, post, [], not empty_section
    post_end = heading if heading is not None and heading < starts[0] else starts[0]
    post = lines[:post_end] + (lines[post_end + 1:starts[0]] if post_end == heading else [])
    comments = [(lines[s].strip(), lines[s + 2:e]) for s, e in zip(starts, starts[1:] + [len(lines)])]
    return author, post, comments, False


def split_leetcode(lines):
    """Return (author, post lines, [(username, comment lines)], failed).
    The author is the first line after the title, followed by one or two date lines; a comment
    starts at a username line followed (after optional blank lines) by a date line."""
    author, body_start = None, 1
    first = next((i for i in range(1, len(lines)) if lines[i].strip()), None)
    if first is not None and not LEETCODE_DATE.fullmatch(lines[first].strip()):
        j = first + 1
        while j < len(lines) and LEETCODE_DATE.fullmatch(lines[j].strip()):
            j += 1
        if j > first + 1:  # the author line and its dates are dropped from the post text
            author, body_start = lines[first].strip(), j

    starts = []  # (username line, date line)
    for k in range(body_start, len(lines)):
        if LEETCODE_DATE.fullmatch(lines[k].strip()):
            p = prev_nonblank(lines, k)
            if (p is not None and p >= body_start and len(lines[p].strip()) <= USERNAME_MAX_CHARS
                    and not LEETCODE_DATE.fullmatch(lines[p].strip())):
                starts.append((p, k))
    post = lines[:1] + lines[body_start:starts[0][0] if starts else len(lines)]
    comments = [(lines[p].strip(), lines[k + 1:end])
                for (p, k), end in zip(starts, [s[0] for s in starts[1:]] + [len(lines)])]
    return author, post, comments, not starts


def medium_author(lines):
    """Remove the author's name line (the line before "N min read") and return (author, lines)."""
    for i, line in enumerate(lines):
        if MEDIUM_READ_TIME.fullmatch(line.strip()):
            p = prev_nonblank(lines, i)
            if p is not None and p > 0 and not lines[p].startswith("#"):
                return lines[p].strip(), lines[:p] + lines[p + 1:]
            break
    return None, lines


def split_people(row):
    """Add segments and text_model; return ["split_failed"] or []."""
    domain = row.get("source_domain")
    lines = row["text_clean"].split("\n")
    comments, failed, author = [], False, None
    if domain == "reddit.com":
        author, post, comments, failed = split_reddit(lines, row)
    elif domain == "leetcode.com":
        author, post, comments, failed = split_leetcode(lines)
    elif domain == "medium.com":
        author, post = medium_author(lines)
    else:
        post = lines

    people = PersonLabels(author)
    raw_segments = [("OP", "post", join(post))]
    for username, body in comments:
        if join(body):  # a comment with no text gets no label
            raw_segments.append((people.get(username), "comment", join(body)))
    row["segments"] = [{"person": person, "kind": kind, "text": people.scrub(text)}
                       for person, kind, text in raw_segments]

    title = (row.get("title") or "").strip()
    blocks = [f"=== {s['kind'].upper()} by {s['person']} ===\n{s['text']}" for s in row["segments"]]
    row["text_model"] = (f"Title: {people.scrub(title)}\n\n" if title else "") + "\n\n".join(blocks)
    return ["split_failed"] if failed and domain in SPLIT_SITES else []


def people_count(row):
    return 1 + len({s["person"] for s in row["segments"] if s["person"] != "OP"})


def comment_count(row):
    return sum(s["kind"] == "comment" for s in row["segments"])


def clean_row(row, compiled):
    """Add text_clean, clean_flags, segments and text_model; return the number of characters before
    noise removal."""
    before = clean(row.get("text_plain"))
    rules = compiled.get(row.get("source_domain"))
    if rules:
        text_clean, flags = remove_noise(before, rules)
    else:
        text_clean, flags = before, []
    if before and 1 - len(text_clean) / len(before) > HEAVY_CUT_SHARE:
        flags.append("heavy_cut")
    row["text_clean"] = text_clean
    flags += split_people(row)  # person splitting runs right after noise removal
    row["clean_flags"] = flags
    return len(before)


def md_section(row):
    """id, url, people, comments, flags and the full text_model (no real usernames)."""
    return (f"\n## {row['id']}\n\n"
            f"- url: {row.get('url')}\n"
            f"- people: {people_count(row)} (OP plus {people_count(row) - 1} users)\n"
            f"- comments: {comment_count(row)}\n"
            f"- flags: {', '.join(row['clean_flags']) or '-'}\n\n"
            f"````text\n{row['text_model']}\n````\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=CLEAN_NOISE_INPUT, help=f"default: {CLEAN_NOISE_INPUT}")
    parser.add_argument("--output", type=Path, default=CLEAN_KEPT_FILE, help=f"default: {CLEAN_KEPT_FILE}")
    parser.add_argument("--md", type=Path, help="optional readable copy (id, url, people, comments, flags, text_model)")
    args = parser.parse_args()
    input_path, output_path, md_path = args.input, args.output, args.md
    if output_path.resolve() == input_path.resolve():
        sys.exit("--output must differ from --input: the input file is never modified")
    print(f"Reading {input_path} (not modified)")

    compiled = compile_rules()
    rows = Counter()
    chars_before, chars_after = Counter(), Counter()
    people, comments = Counter(), Counter()
    flagged = defaultdict(list)
    split_ids, one_block_ids = [], []

    tmp = output_path.with_suffix(output_path.suffix + ".tmp")
    md_tmp = md_path.with_suffix(md_path.suffix + ".tmp") if md_path else None
    md = open(md_tmp, "w", encoding="utf-8") if md_tmp else None
    try:
        if md:
            md.write(f"# Noise removal and person splitting: {input_path.name}\n\nThe text below is "
                     "`text_model`, what extraction reads: the post and each comment labeled OP or User N, "
                     "with no real usernames. Rules: `config/clean.py`.\n")
        with open(input_path, encoding="utf-8") as f, open(tmp, "w", encoding="utf-8") as out:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                before = clean_row(row, compiled)
                domain = row.get("source_domain")
                rows[domain] += 1
                chars_before[domain] += before
                chars_after[domain] += len(row["text_clean"])
                people[domain] += people_count(row)
                comments[domain] += comment_count(row)
                for flag in row["clean_flags"]:
                    flagged[flag].append(row["id"])
                if domain in SPLIT_SITES and "split_failed" not in row["clean_flags"]:
                    split_ids.append(row["id"])
                else:
                    one_block_ids.append(row["id"])
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                if md:
                    md.write(md_section(row))
    finally:
        if md:
            md.close()
    os.replace(tmp, output_path)
    if md_tmp:
        os.replace(md_tmp, md_path)

    print(f"\n{'source_domain':<24}{'rows':>6}{'avg before':>12}{'avg after':>11}"
          f"{'comments':>10}{'avg people':>12}  rules")
    for domain in sorted(rows):
        n = rows[domain]
        print(f"  {domain:<22}{n:>6}{chars_before[domain] // n:>12,}{chars_after[domain] // n:>11,}"
              f"{comments[domain]:>10,}{people[domain] / n:>12.1f}  "
              f"{'yes' if domain in SITE_RULES else 'none (unchanged)'}")
    total = sum(rows.values())
    if total:
        print(f"  {'total':<22}{total:>6}{sum(chars_before.values()) // total:>12,}"
              f"{sum(chars_after.values()) // total:>11,}{sum(comments.values()):>10,}"
              f"{sum(people.values()) / total:>12.1f}")
    print("  (characters before = after clean(), before noise removal; people = OP plus users per post)")
    print("\nFlags")
    for flag in FLAGS:
        ids = flagged[flag]
        examples = f" (e.g. {', '.join(ids[:FLAG_EXAMPLES])})" if ids else ""
        print(f"  {flag}: {len(ids)}{examples}")
    print("\nPerson splitting")
    print(f"  posts split into post and comments: {len(split_ids)}")
    print(f"  posts kept as one block by OP: {len(one_block_ids)}")
    failed = flagged["split_failed"]
    print(f"  split_failed: {len(failed)}" + (f" (e.g. {', '.join(failed[:FLAG_EXAMPLES])})" if failed else ""))
    print(f"\nSaved {output_path}")
    if md_path:
        print(f"Saved {md_path}")


if __name__ == "__main__":
    main()
