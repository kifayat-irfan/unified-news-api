"""Repair pass 2: retry the still-fallback stories with varied settings.

Pass 1 showed the failures are stochastic (the 3 Dec Russia story wrote
cleanly in a manual test, then failed in the repair run with the same
short evidence). So retry each remaining fallback up to 3 times with
different evidence lengths / token budgets:
  1. short evidence (300 chars/article), 8192 tokens
  2. very short evidence (150 chars/article), 8192 tokens
  3. short evidence (300 chars/article), 16384 tokens, long timeout
Updates the llm_cache under the original key on success.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from articles import split_articles  # noqa: E402
from ingest import load_editions  # noqa: E402
from llm import _call_via_cli  # noqa: E402
from repair_fallbacks import GARBLED, _short_prompt  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
PAPERS = ["dawn", "tribune", "thenews", "nation", "dailytimes"]
PAPER_NAMES = {"dawn": "Dawn", "tribune": "The Express Tribune",
               "thenews": "The News International", "nation": "The Nation",
               "dailytimes": "Daily Times"}


def _evidence(story, by_key, chars):
    parts = []
    for src in story["sources"]:
        a = by_key.get((src["articleTitle"], src["newspaper"],
                        src["editionDate"]))
        if a is None:
            continue
        parts.append(f"[{a['newspaper']}, page {a['pdfPage']}] "
                     f"{a['headline']}\n{a['text'][:chars]}")
    return "\n\n".join(parts)


def main() -> None:
    store = json.load(open(os.path.join(BASE, "store", "news_store.json")))
    cache_path = os.path.join(BASE, "store", "llm_cache.json")
    cache = json.load(open(cache_path))
    all_arts = []
    editions, _ = load_editions(os.path.join(BASE, "data"), PAPERS,
                                 sorted(store["dates"].keys()))
    for (date, paper), result in sorted(editions.items()):
        if result["error"]:
            continue
        all_arts += split_articles(result["pages"], PAPER_NAMES[paper], date)
    by_key = {(a["headline"], a["newspaper"], a["editionDate"]): a
              for a in all_arts}
    targets = []
    for date in sorted(store["dates"]):
        for st in store["dates"][date]["stories"]:
            if st["id"] in GARBLED:
                continue
            for k, v in cache.items():
                if k.split("|")[0] == st["id"] and not v.get("llm_used"):
                    targets.append((date, st, k))
                    break
    print(f"[repair2] {len(targets)} still-fallback stories to retry")
    for date, st, key in targets:
        ok = False
        for attempt, (chars, max_tokens, timeout) in enumerate(
                [(300, 8192, 240), (150, 8192, 240), (300, 16384, 280)]):
            try:
                out = _call_via_cli(
                    _short_prompt(_evidence(st, by_key, chars), date),
                    "sensenova-6.8-flash-lite",
                    max_tokens=max_tokens, timeout=timeout)
                out["llm_used"] = True
                cache[key] = out
                json.dump(cache, open(cache_path, "w"))
                print(f"[repair2] OK {date} {st['id'][:40]} "
                      f"(attempt {attempt + 1}) -> "
                      f"{(out.get('headline') or '?')[:60]}")
                ok = True
                break
            except Exception as exc:  # noqa: BLE001
                print(f"[repair2] attempt {attempt + 1} FAIL {date} "
                      f"{st['id'][:40]}: {str(exc)[:70]}")
        if not ok:
            print(f"[repair2] STILL FALLBACK {date} {st['id']}")
    left = sum(1 for date in store["dates"] for st in store["dates"][date]["stories"]
               if st["id"] not in GARBLED
               and any(k.split("|")[0] == st["id"] and not v.get("llm_used")
                       for k, v in cache.items()))
    print(f"[repair2] done — {left} stories still fallback (excl. garbled)")


if __name__ == "__main__":
    main()
