"""Full pipeline: data/<date>/<paper>.pdf  ->  store/news_store.json.

Steps: ingest (text/OCR) -> split into articles -> dedupe -> chunk+embed
-> FAISS index -> group same-event articles -> rank -> LLM writes each
story from that date's evidence only -> write the JSON store the API serves.

Re-running is safe: articles are deduplicated by content hash, story IDs
are hashes of (date, representative headline), and LLM results are cached
in store/llm_cache.json keyed by (story id, evidence hash) — a re-upload
of the same PDF produces byte-identical story IDs, counts and rankings.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from articles import split_articles  # noqa: E402
from embed_index import Embedder, article_vectors, build_faiss, chunk_text  # noqa: E402
from group_rank import build_stories, group_articles  # noqa: E402
from ingest import load_editions  # noqa: E402
from llm import generate_story  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STORE_DIR = os.path.join(BASE, "store")
PAPERS = ["dawn", "tribune", "thenews", "nation", "dailytimes"]
PAPER_NAMES = {"dawn": "Dawn", "tribune": "The Express Tribune",
               "thenews": "The News International", "nation": "The Nation",
               "dailytimes": "Daily Times"}
DATES = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27",
         "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01",
         "2026-12-02", "2026-12-03"]
# Articles excluded from the feed: Tribune OCR fragments whose text is
# unreadable mash-up (interleaved columns, symbols, nonsense words), not
# a coherent article. They are real OCR output, not samples — but they
# carry no readable story, so they are dropped here (documented, with
# their headlines) rather than shown as garbled stories. A purely
# automatic filter was tried and rejected: a "clean word ratio" does not
# separate these fragments from real Tribune OCR text (both 0.56-0.76).
EXCLUDED_ARTICLES = {
    ("2026-11-24", "Fes epee epee SITUATIONS VACANT OIL & GAS DEVELOPMENT"),
    ("2026-11-26", "DISCIPLINE UNIVERSITY INDIVIDUAL INTERNATIONAL"),
    ("2026-11-29", "i = F . J OW) WA TRVLEOTRLPR DALAL STORES"),
    ("2026-12-03", "aes PETROLEUM PRICES"),
}
MAX_STORIES_PER_DATE = 12
# Per-date story cap: real front pages yield ~30 stories per date, most
# of them singletons, and each story costs one LLM call. The feed keeps
# the top 12 ranked stories per date (multi-paper stories first, then
# singletons); the full article set stays in the FAISS index, so /api/ask
# still searches everything. Total store: 10 dates x 12 = 120 stories.


def _load_dotenv() -> None:
    path = os.path.join(BASE, ".env")
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip())


def _evidence_text(story: dict) -> str:
    parts = []
    for art in story["articles"]:
        # Lead only (800 chars): OCR mash-ups can contain several stories
        # in one block, so the evidence stays focused on the lead.
        parts.append(f"[{art['newspaper']}, page {art['pdfPage']}] "
                     f"{art['headline']}\n{art['text'][:800]}")
    return "\n\n".join(parts)


def build() -> dict:
    _load_dotenv()
    os.makedirs(STORE_DIR, exist_ok=True)
    # Honest images: freely licensed Wikimedia Commons photos with credit,
    # keyed by stable story ID. Only genuine matches (see story_images.json
    # and README): an archive photo of the place/thing, never a newspaper
    # photo, never a fake photo of a real person or event. Every other
    # story keeps image: null. Applied here so a re-run preserves them.
    images_path = os.path.join(BASE, "story_images.json")
    story_images = json.load(open(images_path)) if os.path.exists(images_path) else {}
    editions, coverage = load_editions(DATA_DIR, PAPERS, DATES)

    # --- articles (deduplicated by content hash) ---
    all_articles: list[dict] = []
    seen_ids: set[str] = set()
    for (date, paper), result in sorted(editions.items()):
        if result["error"]:
            continue
        for art in split_articles(result["pages"], PAPER_NAMES[paper], date):
            if (date, art["headline"]) in EXCLUDED_ARTICLES:
                continue
            if art["id"] in seen_ids:
                continue
            seen_ids.add(art["id"])
            all_articles.append(art)
    print(f"[pipeline] {len(all_articles)} unique articles")

    # --- embeddings + FAISS (retrieval layer) ---
    embedder = Embedder()
    chunks, chunk_article = [], []
    for art in all_articles:
        for ch in chunk_text(art["text"]):
            chunks.append(ch)
            chunk_article.append(art["id"])
    chunk_vecs = embedder.embed(chunks)
    index = build_faiss(chunk_vecs)
    print(f"[pipeline] FAISS index: {len(chunks)} chunks, "
          f"{chunk_vecs.shape[1]} dims")
    import faiss
    faiss.write_index(index, os.path.join(STORE_DIR, "faiss.index"))
    json.dump({"chunks": chunks, "chunk_article": chunk_article},
              open(os.path.join(STORE_DIR, "chunks.json"), "w"))
    # Article index for the /api/ask path: chunk -> article -> story.
    json.dump([{"id": a["id"], "headline": a["headline"],
                "newspaper": a["newspaper"], "editionDate": a["editionDate"],
                "pdfPage": a["pdfPage"]} for a in all_articles],
              open(os.path.join(STORE_DIR, "articles.json"), "w"))

    # --- group + rank per date, then LLM writes each story ---
    cache_path = os.path.join(STORE_DIR, "llm_cache.json")
    cache = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
    store = {"dates": {}}
    for date in DATES:
        day_arts = [a for a in all_articles if a["editionDate"] == date]
        if not day_arts:
            store["dates"][date] = {"newspapersProcessed": 0, "stories": []}
            continue
        vecs = article_vectors(day_arts, embedder)
        groups = group_articles(day_arts, vecs)
        stories = build_stories(groups, date)
        # Keep only the top-ranked stories per date (see MAX_STORIES_PER_DATE).
        stories = stories[:MAX_STORIES_PER_DATE]
        for story in stories:
            if story["id"] in story_images:
                story["image"] = story_images[story["id"]]
        processed = len({a["newspaper"] for a in day_arts})
        for story in stories:
            evidence = _evidence_text(story)
            ev_hash = hashlib.sha1(evidence.encode()).hexdigest()[:12]
            key = f"{story['id']}|{ev_hash}"
            if key in cache:
                text = cache[key]
            else:
                text = generate_story(evidence, story["representative_headline"], date)
                cache[key] = text
                json.dump(cache, open(cache_path, "w"))
            story.update({"headline": text["headline"],
                          "summary": text["summary"], "body": text["body"]})
            story.pop("articles")
            story.pop("representative_headline")
            story.pop("articleCount")
        store["dates"][date] = {"newspapersProcessed": processed,
                                "stories": stories}
        print(f"[pipeline] {date}: {processed} papers, "
              f"{len(stories)} stories, "
              f"top sourceCount={stories[0]['sourceCount'] if stories else 0}")
    json.dump(store, open(os.path.join(STORE_DIR, "news_store.json"), "w"),
              indent=2)
    json.dump(coverage, open(os.path.join(STORE_DIR, "coverage.json"), "w"),
              indent=2)
    return store


if __name__ == "__main__":
    build()
    print("[pipeline] done — store/news_store.json written")
