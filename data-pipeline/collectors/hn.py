"""Collect Hacker News posts about interview experiences via the Algolia HN API.

Phase 1 searches for each phrase and saves matching posts.
Phase 2 fetches the full thread for every matched story and flattens it into rows.
"""

import json
import os
import time

import requests

from config.hn import HN_LINK, ITEM_URL, MAX_RETRIES, PHRASES, REQUEST_PAUSE, SEARCH_URL, SINCE
from config.paths import HN_MATCHED_FILE as MATCHED_FILE, RAW_DIR
# from config.paths import HN_THREAD_ROWS_FILE as ROWS_FILE, HN_THREAD_PROGRESS_FILE as PROGRESS_FILE

skipped = []


def get_json(url, params=None):
    """GET a URL and return parsed JSON, retrying up to MAX_RETRIES times. Returns None on failure."""
    error = None
    for attempt in range(1 + MAX_RETRIES):
        time.sleep(REQUEST_PAUSE)
        try:
            resp = requests.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as e:
            error = e
            if attempt < MAX_RETRIES:
                print(f"  request failed ({e}), retry {attempt + 1} of {MAX_RETRIES}")
    print(f"SKIPPED: {url} {params or ''} ({error})")
    skipped.append({"url": url, "params": params, "error": str(error)})
    return None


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


def hit_to_post(hit):
    """Convert a search hit to a post dict, or None if it should be skipped."""
    post_id = int(hit["objectID"])
    if "story" in hit.get("_tags", []):
        story_text = hit.get("story_text")
        if not story_text:
            return None
        return {
            "id": post_id,
            "type": "story",
            "text": (hit.get("title") or "") + "\n\n" + story_text,
            "link": HN_LINK.format(post_id),
            "date": hit.get("created_at"),
            "author": hit.get("author"),
            "story_id": post_id,
            "parent_id": None,
            "matched_phrases": [],
        }
    return {
        "id": post_id,
        "type": "comment",
        "text": hit.get("comment_text"),
        "link": HN_LINK.format(post_id),
        "date": hit.get("created_at"),
        "author": hit.get("author"),
        "story_id": hit.get("story_id"),
        "parent_id": hit.get("parent_id"),
        "matched_phrases": [],
    }


def search_phrases():
    """Phase 1: search every phrase and return matched posts keyed by id."""
    matched = {}
    for phrase in PHRASES:
        count = 0
        page = 0
        while True:
            params = {
                "query": phrase,
                "tags": "(story,comment)",
                "numericFilters": f"created_at_i>{SINCE}",
                "page": page,
                "hitsPerPage": 1000,
            }
            data = get_json(SEARCH_URL, params)
            if not data or not data.get("hits"):
                break
            for hit in data["hits"]:
                post = hit_to_post(hit)
                if post is None:
                    continue
                post = matched.setdefault(post["id"], post)
                if phrase not in post["matched_phrases"]:
                    post["matched_phrases"].append(phrase)
                    count += 1
            page += 1
            if page >= data.get("nbPages", 0):
                break
        print(f"{phrase!r}: {count} posts")

    save_json(MATCHED_FILE, list(matched.values()))
    print(f"Saved {len(matched)} unique posts to {MATCHED_FILE}")
    return matched


# def flatten_thread(item, story_id, matched):
#     """Flatten an item's nested children into one row per comment (depth-first)."""
#     rows = []
#     stack = [(child, 1) for child in reversed(item.get("children") or [])]
#     while stack:
#         node, depth = stack.pop()
#         node_id = node["id"]
#         post = matched.get(node_id)
#         rows.append({
#             "id": node_id,
#             "parent_id": node.get("parent_id"),
#             "story_id": story_id,
#             "author": node.get("author"),
#             "text": node.get("text"),
#             "date": node.get("created_at"),
#             "depth": depth,
#             "link": HN_LINK.format(node_id),
#             "matched": post is not None,
#             "matched_phrases": post["matched_phrases"] if post else [],
#         })
#         stack.extend((child, depth + 1) for child in reversed(node.get("children") or []))
#     return rows


# def fetch_threads(matched):
#     """Phase 2: fetch each unique story thread once, saving progress as we go."""
#     story_ids = sorted({p["story_id"] for p in matched.values() if p["story_id"] is not None})
#     done = set(load_json(PROGRESS_FILE, []))
#     rows = load_json(ROWS_FILE, [])
#     if done:
#         print(f"Resuming: {len(done)} threads already fetched, skipping them")

#     total = len(story_ids)
#     for i, story_id in enumerate(story_ids, 1):
#         if story_id in done:
#             continue
#         item = get_json(ITEM_URL.format(story_id))
#         if item is None:
#             continue
#         thread_rows = flatten_thread(item, story_id, matched)
#         rows.extend(thread_rows)
#         done.add(story_id)
#         save_json(ROWS_FILE, rows)
#         save_json(PROGRESS_FILE, sorted(done))
#         print(f"fetched thread {i} of {total} (story {story_id}: {len(thread_rows)} comments)")

#     return done, rows


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    matched = search_phrases()

    print("\nSummary")
    print(f"Total matched posts: {len(matched)}")
    

    # done, rows = fetch_threads(matched)
    # print(f"Total threads fetched: {len(done)}")
    # print(f"Total thread rows saved: {len(rows)}")


if __name__ == "__main__":
    main()
