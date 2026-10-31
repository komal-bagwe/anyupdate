"""Model filter: ask the model whether each final_kept row holds a real interview experience.

Uses the filter prompt and answer schema (config/models.py) on Vercel AI Gateway, with light
text cleanup, max_tokens, a 120 second time limit and retries, and no input cap. One post per
request, optionally a few in parallel. Answers are appended to
data/state/model_filter_results.jsonl; answered ids are skipped on rerun and errored ones
retried. A credit or billing error stops the whole run. When every row has an answer, writes
model_kept.jsonl, model_dropped.jsonl and spotcheck_drops.md.
"""

import argparse
import json
import os
import random
import re
import socket
import sys
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import requests
from dotenv import load_dotenv
from urllib3.exceptions import ReadTimeoutError

from config.models import (
    ANSWER_SCHEMA,
    BILLING_ERROR_WORDS,
    CHARS_PER_TOKEN,
    CONNECT_TIMEOUT,
    FILTER_PROMPT,
    MAX_JSON_RETRIES,
    MAX_RATE_LIMIT_RETRIES,
    MAX_RETRY_WAIT,
    MODEL_CONTEXT_TOKENS,
    MODEL_FILTER_MAX_WORKERS,
    MODEL_FILTER_MODEL,
    MODEL_FILTER_PROGRESS_EVERY,
    MODEL_FILTER_WORKERS,
    PRICES_PER_M,
    REQUEST_TIMEOUT,
    SPOTCHECK_CHARS,
    SPOTCHECK_COUNT,
    SPOTCHECK_SEED,
    TEMPERATURE,
    VERCEL_MAX_TOKENS,
    VERCEL_MODEL,
    VERCEL_URL,
)
from config.paths import (
    ENV_FILE,
    FILTERED_DIR,
    MODEL_DROPPED_FILE,
    MODEL_FILTER_INPUT,
    MODEL_FILTER_RESULTS_FILE,
    MODEL_KEPT_FILE,
    SPOTCHECK_DROPS_FILE,
    STATE_DIR,
)

ANSWER_FIELDS = ("keep", "companies", "has_outcome_or_rounds", "confidence", "reason")

MODELS = {"vercel": VERCEL_MODEL}
KEY_NAMES = {"vercel": "AI_GATEWAY_API_KEY"}
RETRY_STATUSES = {429, 500, 502, 503, 504}  # rate limit or temporary overload: wait and retry

URL = r"\((?:[^()\s]|\([^()\s]*\))*\)"  # allows one level of parentheses inside the URL
IMAGE = re.compile(r"!\[[^\]]*\]" + URL)
LINK = re.compile(r"\[([^\]]*)\]" + URL)
BLANK_LINES = re.compile(r"\n[ \t]*(?:\n[ \t]*)+")


class RateLimited(Exception):
    def __init__(self, status, delay):
        label = "rate limited" if status == 429 else f"HTTP {status} (temporarily unavailable)"
        super().__init__(f"{label}, retry in {delay}s" if delay else label)
        self.delay = delay


class TimedOut(Exception):
    """The request passed REQUEST_TIMEOUT seconds of wall-clock time."""


class OutOfCredit(Exception):
    """A credit or billing error (HTTP 402, or a 403 about billing). Not caught by ask(); stops the whole run."""


def is_billing_error(resp):
    """HTTP 402 (no credit, or a budget limit hit), or a 403 whose error mentions billing (e.g. payment
    method required, model needs purchased credits). See https://vercel.com/docs/ai-gateway/faq."""
    if resp.status_code == 402:
        return True
    if resp.status_code != 403:
        return False
    try:
        error = resp.json().get("error", {})
        text = f"{error.get('type', '')} {error.get('code', '')} {error.get('message', '')}".lower()
    except (ValueError, AttributeError):
        text = resp.text.lower()
    return any(word in text for word in BILLING_ERROR_WORDS)


def load_api_key(name):
    load_dotenv(ENV_FILE)
    key = os.getenv(name)
    if not key:
        sys.exit(f"{name} is missing. Add it to .env in the repo root.")
    return key


def clean(text):
    """Light cleanup: drop images, unwrap links, collapse blank lines."""
    text = IMAGE.sub("", text or "")
    text = LINK.sub(r"\1", text)
    return BLANK_LINES.sub("\n\n", text).strip()


def build_input(row, max_chars=None):
    """Return (prompt text, cleaned length, cut). max_chars=None (the default) sends the whole cleaned text."""
    body = clean(row.get("text_plain"))
    cut = max_chars is not None and len(body) > max_chars
    if cut:
        body = body[:max_chars]
    title = (row.get("title") or "").strip()
    text = f"Title: {title}\n\n{body}" if title else body
    return text, len(body), cut


def retry_delay(resp):
    """Seconds to wait from a 429 response, or None."""
    header = resp.headers.get("retry-after")
    if header:
        try:
            return float(header)
        except ValueError:
            pass
    try:
        for detail in resp.json().get("error", {}).get("details", []):
            if detail.get("@type", "").endswith("RetryInfo"):
                return float(detail["retryDelay"].rstrip("s"))
    except (ValueError, KeyError, AttributeError):
        pass
    return None


def read_body(resp, deadline):
    """Read a streamed response body, giving up at the deadline even if filler bytes keep arriving.

    requests' own timeout only fires after a gap with no bytes, so a server that keeps sending
    keep-alive whitespace could hold the request open forever.
    """
    conn = resp.raw.connection
    sock = getattr(conn, "sock", None) if conn else None
    chunks = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimedOut
        if sock is not None:
            sock.settimeout(remaining)  # a silent connection can't outlast the deadline either
        try:
            chunk = resp.raw.read1(65536)  # returns as soon as any bytes arrive
        except (socket.timeout, ReadTimeoutError):
            raise TimedOut from None
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def describe_http_error(e):
    """HTTP error text without the request URL or headers (which could hold a key)."""
    resp = e.response
    try:
        message = resp.json().get("error", {}).get("message", "")
    except ValueError:
        message = resp.text[:300]
    return f"HTTP {resp.status_code}: {message}"


def call_chat(url, model, key, text, extra=None):
    """One OpenAI-compatible chat request with the filter prompt and schema, cut off after
    REQUEST_TIMEOUT seconds of wall-clock time.

    Returns (raw, usage, response JSON). Raises TimedOut past the limit and OutOfCredit on a billing error.
    """
    deadline = time.monotonic() + REQUEST_TIMEOUT
    try:
        resp = requests.post(
            url,
            # identity: an uncompressed body, so each read returns raw bytes right away
            headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
            json={
                "model": model,
                "temperature": TEMPERATURE,
                "messages": [
                    {"role": "system", "content": FILTER_PROMPT},
                    {"role": "user", "content": text},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "filter_decision", "strict": True, "schema": ANSWER_SCHEMA},
                },
                **(extra or {}),
            },
            timeout=(CONNECT_TIMEOUT, REQUEST_TIMEOUT),  # waiting for the response headers
            stream=True,
        )
    except requests.Timeout:
        raise TimedOut from None
    try:
        # Store the body where requests keeps it, so resp.json() and raise_for_status() work as usual
        resp._content = read_body(resp, deadline)
    finally:
        resp.close()
    if is_billing_error(resp):
        raise OutOfCredit(describe_http_error(requests.HTTPError(response=resp)))
    if resp.status_code in RETRY_STATUSES:
        raise RateLimited(resp.status_code, retry_delay(resp))
    resp.raise_for_status()
    data = resp.json()
    raw = data["choices"][0]["message"]["content"]
    u = data.get("usage", {})
    usage = {
        "input_tokens": u.get("prompt_tokens"),
        "output_tokens": u.get("completion_tokens"),
        "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "total_tokens": u.get("total_tokens"),
        "cost": None,  # USD, filled in by the caller when the response reports it
    }
    return raw, usage, data


def gateway_metadata(data):
    """providerMetadata.gateway from a Vercel AI Gateway response, or {}.

    Vercel documents this block (routing.finalProvider, cost) but not where Chat Completions
    responses put it, so the likely places are checked; provider and cost stay null otherwise.
    """
    message = (data.get("choices") or [{}])[0].get("message") or {}
    for meta in (data.get("providerMetadata"), data.get("provider_metadata"),
                 message.get("providerMetadata"), message.get("provider_metadata")):
        if isinstance(meta, dict) and isinstance(meta.get("gateway"), dict):
            return meta["gateway"]
    return {}


def call_vercel(key, text):
    raw, usage, data = call_chat(VERCEL_URL, VERCEL_MODEL, key, text, {"max_tokens": VERCEL_MAX_TOKENS})
    gateway = gateway_metadata(data)
    if gateway.get("cost") is not None:
        usage["cost"] = float(gateway["cost"])  # a decimal string in the response
    return raw, usage, (gateway.get("routing") or {}).get("finalProvider")  # the provider that served it


CALLS = {"vercel": call_vercel}


def request_cost(model, usage):
    """USD for one request: the reported cost if there is one, else tokens x PRICES_PER_M."""
    if usage.get("cost") is not None:
        return usage["cost"]
    price = PRICES_PER_M[model]
    return ((usage.get("input_tokens") or 0) * price["input"]
            + (usage.get("output_tokens") or 0) * price["output"]) / 1_000_000


def ask(model, key, text, tag=""):
    """Ask one post. Returns a dict: answer, raw, usage, provider, cost (USD) and tokens (both summed
    over all attempts), error, attempts. Raises OutOfCredit on a billing error.

    tag (e.g. the post id) names the post in the sending, wait and retry lines, for parallel runs.
    """
    call = CALLS[model]
    prefix = f"  {tag}: " if tag else "  "
    result = {"answer": None, "raw": None, "usage": None, "provider": None, "cost": 0.0, "tokens": 0,
              "error": None, "attempts": 0}
    rate_limit_tries = json_tries = 0
    while True:
        result["attempts"] += 1
        print(f"sending {tag} ({len(text):,} chars)" if tag else f"sending ({len(text):,} chars)")
        try:
            raw, usage, provider = call(key, text)
        except TimedOut:
            print(f"{prefix}timed out after {REQUEST_TIMEOUT}s, skipping this post (retried on the next run)")
            result["error"] = f"timed out after {REQUEST_TIMEOUT}s"
            return result
        except RateLimited as e:
            rate_limit_tries += 1
            if rate_limit_tries > MAX_RATE_LIMIT_RETRIES:
                result["error"] = str(e)
                return result
            delay = e.delay if e.delay is not None else 2 ** (rate_limit_tries + 2)
            if delay > MAX_RETRY_WAIT:
                print(f"{prefix}{e}; over the {MAX_RETRY_WAIT}s cap, skipping this post (retried on the next run)")
                result["error"] = f"{e} (over the {MAX_RETRY_WAIT}s retry cap)"
                return result
            print(f"{prefix}{e}; waiting {delay:.0f}s")
            time.sleep(delay + 1)
            continue
        except requests.HTTPError as e:
            result["error"] = describe_http_error(e)
            return result
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            result["error"] = f"{type(e).__name__}: {e}"
            return result

        result.update(raw=raw, usage=usage, provider=provider)
        result["cost"] += request_cost(model, usage)
        result["tokens"] += usage.get("total_tokens") or 0
        try:
            if not raw:
                raise ValueError("empty answer (the output token limit may have been reached)")
            answer = json.loads(raw)
            missing = [k for k in ANSWER_SCHEMA["required"] if k not in answer]
            if missing:
                raise ValueError(f"missing fields {missing}")
            result["answer"] = answer
            return result
        except ValueError as e:
            json_tries += 1
            if json_tries > MAX_JSON_RETRIES:
                result["error"] = f"invalid JSON: {e}"
                return result
            print(f"{prefix}invalid JSON ({e}), retrying once")


def load_results():
    """Return ({id: last answer line}, set of ids that only errored, total tokens of every line)."""
    answered, errored, tokens = {}, set(), 0
    if not MODEL_FILTER_RESULTS_FILE.exists():
        return answered, errored, tokens
    with open(MODEL_FILTER_RESULTS_FILE, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            tokens += row.get("tokens") or 0
            if row.get("answer") is not None:
                answered[row["id"]] = row
                errored.discard(row["id"])
            elif row["id"] not in answered:
                errored.add(row["id"])
    return answered, errored, tokens


def pending_posts(answered):
    """(row count, pending posts) from final_kept (streamed). Each post: id, source_domain, text."""
    total, pending = 0, []
    with open(MODEL_FILTER_INPUT, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            total += 1
            row = json.loads(line)
            if row["id"] in answered:
                continue
            text, _, _ = build_input(row, max_chars=None)  # no input cap
            pending.append({"id": row["id"], "source_domain": row["source_domain"], "text": text})
    return total, pending


def dry_run(total, answered, errored, pending):
    prompt_tokens = len(FILTER_PROMPT) // CHARS_PER_TOKEN
    per_post = [len(p["text"]) // CHARS_PER_TOKEN + prompt_tokens for p in pending]
    too_long = [p["id"] for p, t in zip(pending, per_post) if t + VERCEL_MAX_TOKENS > MODEL_CONTEXT_TOKENS]
    print(f"Model: {MODEL_FILTER_MODEL} ({MODELS[MODEL_FILTER_MODEL]})")
    print(f"Rows in {MODEL_FILTER_INPUT.name}: {total}. Already answered: {len(answered)}. "
          f"Errored before (will retry): {len(errored)}. To run: {len(pending)}")
    print(f"Estimated input tokens: ~{sum(per_post):,} (1 token ~ {CHARS_PER_TOKEN} chars, system prompt included, "
          f"no input cap). Output: up to {VERCEL_MAX_TOKENS:,} per post")
    if per_post:
        print(f"Largest post: ~{max(per_post):,} tokens")
    print(f"Posts estimated over the {MODEL_CONTEXT_TOKENS:,}-token context: {len(too_long)}"
          + (f" ({', '.join(too_long[:10])}{', ...' if len(too_long) > 10 else ''})" if too_long else ""))


def run(key, pending, total, answered_before, tokens_before, workers):
    """Ask every pending post; the main thread writes the results file. Returns posts left."""
    model = MODEL_FILTER_MODEL
    kept, dropped, errors = Counter(), Counter(), 0
    tokens = tokens_before
    done = answered_before
    finished = 0
    billing_error = None
    start = time.monotonic()

    def work(post):
        t = time.monotonic()
        result = ask(model, key, post["text"], tag=post["id"])  # raises OutOfCredit
        return post, result, round(time.monotonic() - t, 2)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    posts = iter(pending)
    with ThreadPoolExecutor(max_workers=workers) as pool, \
            open(MODEL_FILTER_RESULTS_FILE, "a", encoding="utf-8") as out:
        running = set()

        def submit_next():
            post = next(posts, None)
            if post is not None:
                running.add(pool.submit(work, post))

        for _ in range(workers):
            submit_next()
        while running:
            finished_now, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished_now:
                running.discard(future)
                try:
                    post, result, latency = future.result()
                except OutOfCredit as e:
                    if billing_error is None:
                        billing_error = str(e)
                        print(f"Credit or billing error: {e}. Stopping: no new posts, "
                              f"finishing {len(running)} in flight")
                    continue
                answer, error = result["answer"], result["error"]
                out.write(json.dumps({
                    "id": post["id"],
                    "model": MODELS[model],
                    "provider": result["provider"],
                    "answer": answer,
                    "input_chars": len(post["text"]),
                    "latency_s": latency,
                    "usage": result["usage"],
                    "tokens": result["tokens"],
                    "cost": round(result["cost"], 6),
                    "attempts": result["attempts"],
                    "error": error,
                    "raw": result["raw"] if error else None,
                }, ensure_ascii=False) + "\n")
                out.flush()

                tokens += result["tokens"]
                finished += 1
                if error:
                    errors += 1
                    print(f"  {post['id']}: ERROR {error}")
                else:
                    done += 1
                    (kept if answer["keep"] else dropped)[post["source_domain"]] += 1
                if finished % MODEL_FILTER_PROGRESS_EVERY == 0:
                    print(f"[{done}/{total}] this run: kept {sum(kept.values())}, dropped {sum(dropped.values())}, "
                          f"errors {errors}, tokens {tokens - tokens_before:,} (all runs {tokens:,})")
                if billing_error is None:
                    submit_next()

    left = total - done
    print("\nSummary")
    print(f"{'source_domain':<24}{'kept':>7}{'dropped':>9}")
    for domain in sorted(set(kept) | set(dropped)):
        print(f"  {domain:<22}{kept[domain]:>7}{dropped[domain]:>9}")
    print(f"  {'total':<22}{sum(kept.values()):>7}{sum(dropped.values()):>9}")
    print(f"Errors: {errors} (retried on the next run)")
    print(f"Tokens this run: {tokens - tokens_before:,}, all runs: {tokens:,}")
    print(f"Time: {time.monotonic() - start:.0f}s")
    print(f"Posts left without an answer: {left}")
    if billing_error:
        sys.exit(f"Stopped on a credit or billing error: {billing_error}. Rerun after fixing it; answered posts are kept.")
    return left


def write_outputs():
    """Write model_kept.jsonl, model_dropped.jsonl and spotcheck_drops.md from the latest answers."""
    answered, _, _ = load_results()
    FILTERED_DIR.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    drops = []
    kept_tmp = MODEL_KEPT_FILE.with_suffix(MODEL_KEPT_FILE.suffix + ".tmp")
    dropped_tmp = MODEL_DROPPED_FILE.with_suffix(MODEL_DROPPED_FILE.suffix + ".tmp")
    with open(MODEL_FILTER_INPUT, encoding="utf-8") as f, \
            open(kept_tmp, "w", encoding="utf-8") as kept_out, \
            open(dropped_tmp, "w", encoding="utf-8") as dropped_out:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            answer = answered[row["id"]]["answer"]
            row.update({field: answer[field] for field in ANSWER_FIELDS})
            (kept_out if answer["keep"] else dropped_out).write(json.dumps(row, ensure_ascii=False) + "\n")
            counts["kept" if answer["keep"] else "dropped"] += 1
            if not answer["keep"]:
                drops.append({"id": row["id"], "source_domain": row["source_domain"], "url": row.get("url"),
                              "reason": answer["reason"], "text": clean(row.get("text_plain"))[:SPOTCHECK_CHARS]})
    os.replace(kept_tmp, MODEL_KEPT_FILE)
    os.replace(dropped_tmp, MODEL_DROPPED_FILE)
    print(f"\nSaved {counts['kept']} rows to {MODEL_KEPT_FILE}")
    print(f"Saved {counts['dropped']} rows to {MODEL_DROPPED_FILE}")

    sample = random.Random(SPOTCHECK_SEED).sample(drops, min(SPOTCHECK_COUNT, len(drops)))
    tmp = SPOTCHECK_DROPS_FILE.with_suffix(SPOTCHECK_DROPS_FILE.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(f"# Spot check: model drops\n\n{len(sample)} random drops (seed {SPOTCHECK_SEED}) out of "
                f"{len(drops)}. Text is the cleaned text_plain, first {SPOTCHECK_CHARS:,} characters.\n")
        for i, d in enumerate(sample, 1):
            f.write(f"\n## {i}. {d['id']}\n\n- source_domain: {d['source_domain']}\n- url: {d['url']}\n"
                    f"- reason: {d['reason']}\n\n````text\n{d['text']}\n````\n")
    os.replace(tmp, SPOTCHECK_DROPS_FILE)
    print(f"Saved {len(sample)} spot-check drops to {SPOTCHECK_DROPS_FILE}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=MODEL_FILTER_WORKERS,
                        choices=range(1, MODEL_FILTER_MAX_WORKERS + 1), help="posts in flight at once")
    parser.add_argument("--dry-run", action="store_true", help="row count and token estimate; no API calls")
    args = parser.parse_args()

    answered, errored, tokens = load_results()
    total, pending = pending_posts(answered)

    if args.dry_run:
        dry_run(total, answered, errored, pending)
        return

    print(f"Model: {MODEL_FILTER_MODEL} ({MODELS[MODEL_FILTER_MODEL]}), workers: {args.workers}")
    print(f"Rows: {total}. Already answered: {len(answered)}. To run: {len(pending)} "
          f"({len(errored)} errored before). Tokens so far (all runs): {tokens:,}")

    left = total - len(answered)
    if pending:
        key = load_api_key(KEY_NAMES[MODEL_FILTER_MODEL])
        left = run(key, pending, total, len(answered), tokens, args.workers)

    if left == 0:
        write_outputs()
    else:
        print(f"Outputs are written once every row has an answer ({left} left).")


if __name__ == "__main__":
    main()
