"""Vercel AI Gateway client for the production extraction run (OpenAI-compatible chat endpoint).

- Key AI_GATEWAY_API_KEY from .env at the repo root. Errors never include the key or headers.
- 120 second hard wall-clock limit per request: the response is streamed and read with a
  deadline, because the requests timeout only fires on silence and a server can keep a
  connection open with filler bytes.
- 429 and 5xx are retried with backoff (honoring retry-after); a requested wait over 5 minutes is
  recorded as an error for that post, which is retried on the next run.
- A billing error (HTTP 402, or a 403 about billing or credit) raises BillingError, which stops
  the whole run.
Settings are in config/extraction.py. Nothing here comes from eval/.
"""

import json
import os
import socket
import sys
import time

import requests
from dotenv import load_dotenv
from urllib3.exceptions import ReadTimeoutError

from config.extraction import (
    EXTRACTION_BILLING_WORDS,
    EXTRACTION_CONNECT_TIMEOUT,
    EXTRACTION_KEY_NAME,
    EXTRACTION_MAX_JSON_RETRIES,
    EXTRACTION_MAX_RETRIES,
    EXTRACTION_MAX_RETRY_WAIT,
    EXTRACTION_PRICES_PER_M,
    EXTRACTION_REQUEST_TIMEOUT,
    EXTRACTION_RETRY_STATUSES,
    EXTRACTION_TEMPERATURE,
    EXTRACTION_URL,
)
from config.paths import ENV_FILE


class BillingError(Exception):
    """HTTP 402, or a 403 about billing or credit. Not caught here; the caller stops the whole run."""


class RateLimited(Exception):
    def __init__(self, status, delay):
        label = "rate limited" if status == 429 else f"HTTP {status} (temporarily unavailable)"
        super().__init__(f"{label}, retry in {delay}s" if delay else label)
        self.delay = delay


class TimedOut(Exception):
    """The request passed the wall-clock limit."""


def load_api_key():
    load_dotenv(ENV_FILE)
    key = os.getenv(EXTRACTION_KEY_NAME)
    if not key:
        sys.exit(f"{EXTRACTION_KEY_NAME} is missing. Add it to .env in the repo root.")
    return key


def error_text(resp):
    """Status and error message only: never the request URL, headers or key."""
    try:
        error = resp.json().get("error", {})
        message = error.get("message", "") if isinstance(error, dict) else str(error)
    except ValueError:
        message = resp.text[:300]
    return f"HTTP {resp.status_code}: {message}"


def is_billing_error(resp):
    if resp.status_code == 402:
        return True
    if resp.status_code != 403:
        return False
    try:
        error = resp.json().get("error", {})
        text = f"{error.get('type', '')} {error.get('code', '')} {error.get('message', '')}".lower()
    except (ValueError, AttributeError):
        text = resp.text.lower()
    return any(word in text for word in EXTRACTION_BILLING_WORDS)


def retry_delay(resp):
    """Seconds to wait from retry-after or a RetryInfo block, or None."""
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
    """Read a streamed body, giving up at the deadline even if filler bytes keep arriving."""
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


def gateway_metadata(data):
    """providerMetadata.gateway from a gateway response (served provider, cost), or {}."""
    message = (data.get("choices") or [{}])[0].get("message") or {}
    for meta in (data.get("providerMetadata"), data.get("provider_metadata"),
                 message.get("providerMetadata"), message.get("provider_metadata")):
        if isinstance(meta, dict) and isinstance(meta.get("gateway"), dict):
            return meta["gateway"]
    return {}


def call_once(key, model_id, system_prompt, text, schema, schema_name, max_tokens):
    """One request. Returns (raw text, usage, provider). Raises TimedOut, RateLimited, BillingError,
    requests.HTTPError or requests.RequestException."""
    deadline = time.monotonic() + EXTRACTION_REQUEST_TIMEOUT
    try:
        resp = requests.post(
            EXTRACTION_URL,
            # identity: an uncompressed body, so each read returns raw bytes right away
            headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
            json={
                "model": model_id,
                "temperature": EXTRACTION_TEMPERATURE,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
            },
            timeout=(EXTRACTION_CONNECT_TIMEOUT, EXTRACTION_REQUEST_TIMEOUT),  # waiting for the headers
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
        raise BillingError(error_text(resp))
    if resp.status_code in EXTRACTION_RETRY_STATUSES:
        raise RateLimited(resp.status_code, retry_delay(resp))
    if resp.status_code >= 400:
        raise requests.HTTPError(error_text(resp), response=resp)
    data = resp.json()
    raw = data["choices"][0]["message"]["content"]
    u = data.get("usage", {})
    gateway = gateway_metadata(data)
    usage = {
        "input_tokens": u.get("prompt_tokens"),
        "output_tokens": u.get("completion_tokens"),
        "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "total_tokens": u.get("total_tokens"),
        "cost": float(gateway["cost"]) if gateway.get("cost") is not None else None,  # reported by the gateway
    }
    return raw, usage, (gateway.get("routing") or {}).get("finalProvider")


def estimated_cost(usage):
    """USD for one request: the gateway's reported cost, else tokens x EXTRACTION_PRICES_PER_M."""
    if not usage:
        return 0.0
    if usage.get("cost") is not None:
        return usage["cost"]
    return ((usage.get("input_tokens") or 0) * EXTRACTION_PRICES_PER_M["input"]
            + (usage.get("output_tokens") or 0) * EXTRACTION_PRICES_PER_M["output"]) / 1_000_000


def extract(key, model_id, system_prompt, text, schema, schema_name, max_tokens, tag=""):
    """Ask for one post with retries. Returns a dict: answer (parsed JSON or None), raw, usage
    (last attempt), provider, tokens and cost (summed over attempts), attempts, error.
    Raises BillingError, which the caller must not catch per post."""
    prefix = f"  {tag}: " if tag else "  "
    result = {"answer": None, "raw": None, "usage": None, "provider": None, "tokens": 0, "cost": 0.0,
              "attempts": 0, "error": None}
    retries = json_tries = 0
    while True:
        result["attempts"] += 1
        try:
            raw, usage, provider = call_once(key, model_id, system_prompt, text, schema, schema_name, max_tokens)
        except TimedOut:
            result["error"] = f"timed out after {EXTRACTION_REQUEST_TIMEOUT}s"
            print(f"{prefix}{result['error']}, skipping this post (retried on the next run)")
            return result
        except RateLimited as e:
            retries += 1
            if retries > EXTRACTION_MAX_RETRIES:
                result["error"] = str(e)
                return result
            delay = e.delay if e.delay is not None else 2 ** (retries + 2)
            if delay > EXTRACTION_MAX_RETRY_WAIT:
                result["error"] = f"{e} (over the {EXTRACTION_MAX_RETRY_WAIT}s retry cap)"
                print(f"{prefix}{result['error']}, skipping this post (retried on the next run)")
                return result
            print(f"{prefix}{e}; waiting {delay:.0f}s")
            time.sleep(delay + 1)
            continue
        except requests.HTTPError as e:
            result["error"] = str(e)  # error_text(): status and message only
            return result
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            result["error"] = f"{type(e).__name__}: {e}"
            return result

        result.update(raw=raw, usage=usage, provider=provider)
        result["tokens"] += usage.get("total_tokens") or 0
        result["cost"] += estimated_cost(usage)
        try:
            if not raw:
                raise ValueError("empty answer (the output token limit may have been reached)")
            answer = json.loads(raw)
            if "experiences" not in answer:
                raise ValueError("missing field experiences")
            result["answer"] = answer
            return result
        except ValueError as e:
            json_tries += 1
            if json_tries > EXTRACTION_MAX_JSON_RETRIES:
                result["error"] = f"invalid JSON: {e}"
                return result
            print(f"{prefix}invalid JSON ({e}), retrying once")
