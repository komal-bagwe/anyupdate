"""Production extraction run: extract interview experiences from every cleaned post.

Input: data/filtered/clean_kept.jsonl (streamed, never modified); each row's text_model is the
user message. System prompt: the full text of extraction/rules.md. Model: EXTRACTION_MODEL
(google/gemini-2.5-flash) on Vercel AI Gateway (extraction/client.py), structured output with
EXTRACT_SCHEMA in strict mode, sent as a Gemini-compatible copy built at call time (EXTRACT_SCHEMA
itself is not changed). One post per request, sequential. Each answer is post-processed
(extraction/postprocess.py).

Output: data/extracted/extracted.jsonl, one line appended per post as it finishes. Resume: ids
with an answer are skipped; ids whose last attempt errored are retried. A billing error stops the
run at once (no line is written for that post). No cost guard.

--limit N: only the first N pending posts. --reprocess: no API calls; rerun post-processing on
the saved raw answers and rewrite the post-processed answers.
Production code: nothing is imported or read from eval/.
"""

import argparse
import copy
import json
import os
import sys
import time

from config.extraction import (
    EXTRACTION_MAX_TOKENS,
    EXTRACTION_MODEL,
    EXTRACTION_PROGRESS_EVERY,
    EXTRACTION_SCHEMA_ERROR_WORDS,
    EXTRACTION_SCHEMA_NAME,
)
from config.models import EXTRACT_SCHEMA
from config.paths import EXTRACTED_DIR, EXTRACTED_FILE, EXTRACTION_INPUT, EXTRACTION_RULES_PROD
from extraction.client import BillingError, extract, load_api_key
from extraction.postprocess import postprocess

COUNT_NAMES = ("rounds_removed", "experiences_removed", "focus_wrapped", "days_nulled")


def gemini_schema(schema):
    """A Gemini-compatible copy of a JSON schema: no additionalProperties, a single type plus
    "nullable": true instead of ["type", "null"], and no null inside enum lists."""
    out = copy.deepcopy(schema)

    def adapt(node):
        if isinstance(node, dict):
            node.pop("additionalProperties", None)
            types = node.get("type")
            if isinstance(types, list) and "null" in types:
                rest = [t for t in types if t != "null"]
                node["type"] = rest[0] if len(rest) == 1 else rest
                node["nullable"] = True
            if isinstance(node.get("enum"), list):
                node["enum"] = [v for v in node["enum"] if v is not None]
            for value in node.values():
                adapt(value)
        elif isinstance(node, list):
            for value in node:
                adapt(value)

    adapt(out)
    return out


def is_schema_rejection(error):
    """An HTTP 400 whose message is about the schema or response format."""
    text = (error or "").lower()
    return text.startswith("http 400") and any(word in text for word in EXTRACTION_SCHEMA_ERROR_WORDS)


def experience_count(answer):
    experiences = (answer or {}).get("experiences")
    return "null" if experiences is None else str(len(experiences))


def answered_ids():
    """Ids with an answer in the output file. Ids whose attempts all errored are not included,
    so they are retried."""
    if not EXTRACTED_FILE.exists():
        return set()
    with open(EXTRACTED_FILE, encoding="utf-8") as f:
        return {r["id"] for r in map(json.loads, f) if r.get("answer_raw") is not None}


def pending_ids(answered, limit):
    """(total posts, pending ids in input order, capped at limit). Streams the input."""
    total, pending = 0, []
    with open(EXTRACTION_INPUT, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            total += 1
            row_id = json.loads(line)["id"]
            if row_id not in answered and (limit is None or len(pending) < limit):
                pending.append(row_id)
    return total, pending


def reprocess():
    """Rerun postprocess() on every saved raw answer and rewrite the "answer" field (temp file, then
    rename). Raw answers and every other field are kept as they are. No API calls."""
    if not EXTRACTED_FILE.exists():
        sys.exit(f"No results to reprocess: {EXTRACTED_FILE} doesn't exist")
    totals = dict.fromkeys(COUNT_NAMES, 0)
    lines = errors = experiences = 0
    tmp = EXTRACTED_FILE.with_suffix(EXTRACTED_FILE.suffix + ".tmp")
    with open(EXTRACTED_FILE, encoding="utf-8") as f, open(tmp, "w", encoding="utf-8") as out:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            lines += 1
            if row.get("answer_raw") is None:  # an errored attempt: nothing to post-process
                errors += 1
            else:
                row["answer"], counts = postprocess(row["answer_raw"])
                experiences += len(row["answer"]["experiences"] or [])
                for name in COUNT_NAMES:
                    totals[name] += counts[name]
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, EXTRACTED_FILE)
    print(f"Reprocessed {lines - errors} answers ({errors} error lines left as they are). "
          f"Experiences after post-processing: {experiences}")
    print(f"Rounds removed {totals['rounds_removed']}, experiences removed {totals['experiences_removed']}, "
          f"focus fields wrapped {totals['focus_wrapped']}, days values nulled {totals['days_nulled']}")
    print(f"Rewrote {EXTRACTED_FILE}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="only the first N pending posts")
    parser.add_argument("--reprocess", action="store_true",
                        help="no API calls: rerun post-processing on the saved raw answers")
    args = parser.parse_args()
    if args.reprocess:
        reprocess()
        return

    answered = answered_ids()
    total, pending = pending_ids(answered, args.limit)
    print(f"Model: {EXTRACTION_MODEL} on Vercel AI Gateway, max_tokens {EXTRACTION_MAX_TOKENS:,}")
    print(f"Posts: {total} total, {len(answered)} already done, {len(pending)} pending"
          + (f" (--limit {args.limit})" if args.limit is not None else ""))
    if not pending:
        print(f"Nothing to do. Output: {EXTRACTED_FILE}")
        return

    system_prompt = EXTRACTION_RULES_PROD.read_text(encoding="utf-8")
    key = load_api_key()
    schema, schema_label = gemini_schema(EXTRACT_SCHEMA), "gemini-adapted"
    print("Using a Gemini-compatible copy of EXTRACT_SCHEMA (no additionalProperties, nullable instead of "
          "null types); EXTRACT_SCHEMA itself is unchanged")

    wanted = set(pending)
    stats = dict.fromkeys(COUNT_NAMES, 0)
    done = errors = tokens = experiences = 0
    cost = 0.0
    billing_error = None
    start_all = time.monotonic()
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    with open(EXTRACTION_INPUT, encoding="utf-8") as f, open(EXTRACTED_FILE, "a", encoding="utf-8") as out:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["id"] not in wanted:
                continue
            index = done + errors + 1
            text = row.get("text_model")
            start = time.monotonic()
            if not text:
                result = {"answer": None, "raw": None, "usage": None, "provider": None, "tokens": 0,
                          "cost": 0.0, "attempts": 0, "error": "row has no text_model (run filtering.clean_noise)"}
            else:
                try:
                    result = extract(key, EXTRACTION_MODEL, system_prompt, text, schema, EXTRACTION_SCHEMA_NAME,
                                     EXTRACTION_MAX_TOKENS, tag=row["id"])
                    if schema_label == "gemini-adapted" and is_schema_rejection(result["error"]):
                        print(f"  >>> The gateway rejected the Gemini-adapted schema: {result['error']}")
                        print("  >>> Falling back to the strict EXTRACT_SCHEMA for the rest of this run "
                              "(Gemini accepted it in the extraction test)")
                        schema, schema_label = EXTRACT_SCHEMA, "strict"
                        rejected = result
                        result = extract(key, EXTRACTION_MODEL, system_prompt, text, schema,
                                         EXTRACTION_SCHEMA_NAME, EXTRACTION_MAX_TOKENS, tag=row["id"])
                        result["attempts"] += rejected["attempts"]
                except BillingError as e:
                    billing_error = str(e)
                    break  # stop at once; no line is written for this post
            latency = round(time.monotonic() - start, 2)
            raw_answer, error = result["answer"], result["error"]
            if raw_answer is not None:
                answer, counts = postprocess(raw_answer)
                for name in COUNT_NAMES:
                    stats[name] += counts[name]
            else:
                answer = None
            out.write(json.dumps({
                "id": row["id"],
                "source_domain": row.get("source_domain"),
                "url": row.get("url"),
                "model": EXTRACTION_MODEL,
                "provider": result["provider"],
                "schema": schema_label,
                "answer_raw": raw_answer,  # the model's answer as returned
                "answer": answer,  # after extraction/postprocess.py
                "latency_s": latency,
                "usage": result["usage"],
                "tokens": result["tokens"],
                "cost": round(result["cost"], 6),  # estimated: the gateway's reported cost, else tokens x price
                "attempts": result["attempts"],
                "error": error,
                "raw": result["raw"] if error else None,
            }, ensure_ascii=False) + "\n")
            out.flush()
            tokens += result["tokens"]
            cost += result["cost"]
            if error:
                errors += 1
                print(f"[{index}/{len(pending)}] {row['id']}: ERROR {error} ({latency}s)")
            else:
                done += 1
                experiences += len(answer["experiences"] or [])
                print(f"[{index}/{len(pending)}] {row['id']}: experiences {experience_count(raw_answer)} -> "
                      f"{experience_count(answer)} after post-processing ({result['provider']}, {latency}s)")
            if (done + errors) % EXTRACTION_PROGRESS_EVERY == 0:
                print(f"--- {done} done, {experiences} experiences so far, {errors} errors, "
                      f"{tokens:,} tokens, ~${cost:.4f} so far")

    left = len(pending) - done - errors
    print("\nStopped on a billing error: " + billing_error if billing_error else "\nDone")
    print(f"  Posts: {done} done this run, {errors} errors (retried on the next run), {left} left"
          + (" (not marked as errors; rerun after fixing billing)" if billing_error else ""))
    print(f"  Experiences: {experiences} after post-processing")
    print(f"  Post-processing: rounds removed {stats['rounds_removed']}, experiences removed "
          f"{stats['experiences_removed']}, focus fields wrapped {stats['focus_wrapped']}, "
          f"days values nulled {stats['days_nulled']}")
    print(f"  Schema: {schema_label}. Tokens: {tokens:,}. Estimated cost: ${cost:.4f}. "
          f"Time: {time.monotonic() - start_all:.0f}s")
    print(f"  Output: {EXTRACTED_FILE}")
    if billing_error:
        sys.exit(1)


if __name__ == "__main__":
    main()
