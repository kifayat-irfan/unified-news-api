"""Question answering over the news store (POST /api/ask).

Two modes:
  * top-news: the question asks for the top/latest news ("top news",
    "pichle 2 din", "latest", ...) — the evidence is the top-ranked
    stories of the dates in scope, already ranked by coverage, so the
    answer is a summary of what mattered most.
  * search: anything else — the question is embedded with the same
    sentence-transformers model, the FAISS vector index returns the most
    similar article chunks, and those chunks are the evidence.

Both modes call the LLM with the retrieved evidence ONLY (llm.py's
ASK_PROMPT_TEMPLATE) and every answer cites the story IDs it came from,
so a claim can be traced back to its newspaper, date and PDF page.
"""
from __future__ import annotations

import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
STORE_DIR = os.path.join(BASE, "store")

_TOP_WORDS = ("top news", "top stories", "latest news", "taaza", "taza",
              "pichle", "last two days", "last 2 days", "do din",
              "last 10 days", "last ten days", "pichle 10 din",
              "pichle das din", "das din", "10 din",
              "most important", "sab se bari", "big news", "bari khabar",
              "aaj ki khabar", "aaj ki khabrein")

_cache: dict = {}


def _load() -> dict:
    """Load the store, chunks, article index and (lazily) the FAISS index."""
    if _cache:
        return _cache

    def _read(name: str, default):
        path = os.path.join(STORE_DIR, name)
        if not os.path.exists(path):
            return default
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    chunks_doc = _read("chunks.json", {"chunks": [], "chunk_article": []})
    _cache.update({
        "store": _read("news_store.json", {"dates": {}}),
        "chunks": chunks_doc.get("chunks", []),
        "chunk_article": chunks_doc.get("chunk_article", []),
        "articles": {a["id"]: a for a in _read("articles.json", [])},
        "embedder": None,
        "index": None,
    })
    return _cache


def _embedder():
    data = _load()
    if data["embedder"] is None:
        from embed_index import Embedder
        data["embedder"] = Embedder()
    return data["embedder"]


def _index():
    data = _load()
    if data["index"] is None:
        import faiss
        path = os.path.join(STORE_DIR, "faiss.index")
        data["index"] = faiss.read_index(path) if os.path.exists(path) else None
    return data["index"]


def _story_for_article(article: dict, store: dict):
    """Find the published story that cites this article."""
    for day in store.get("dates", {}).values():
        for story in day.get("stories", []):
            for src in story.get("sources", []):
                if (src["newspaper"] == article["newspaper"]
                        and src["articleTitle"] == article["headline"]
                        and src["editionDate"] == article["editionDate"]):
                    return story
    return None


def _is_top_news(question: str) -> bool:
    q = question.lower()
    return any(w in q for w in _TOP_WORDS)


def answer(question: str, date: str | None = None, top_k: int = 5,
           history: list | None = None) -> dict:
    """Answer one question from the loaded editions.

    Returns {"question", "answer", "llm_used", "mode", "dates", "sources"}.
    `history` is the recent conversation, passed through to the LLM so
    follow-up questions resolve against earlier turns.
    """
    from llm import answer_question

    data = _load()
    store = data["store"]
    dates = [date] if date else sorted(store.get("dates", {}))
    question = (question or "").strip()
    if not question:
        return {"question": question, "answer": "Please ask a question.",
                "llm_used": False, "mode": "empty", "dates": dates,
                "sources": []}
    if not dates or not any(store["dates"].get(d, {}).get("stories")
                            for d in dates):
        return {"question": question,
                "answer": "No editions are loaded for the requested date(s).",
                "llm_used": False, "mode": "none", "dates": dates,
                "sources": []}

    evidence_parts: list[str] = []
    sources: list[dict] = []
    seen: set[str] = set()

    def _add_source(story) -> None:
        if story is None or story["id"] in seen:
            return
        seen.add(story["id"])
        sources.append({"storyId": story["id"],
                        "headline": story["headline"],
                        "date": story["date"], "rank": story.get("rank"),
                        "sourceCount": story.get("sourceCount"),
                        # The UI shows the cited stories' photos with the
                        # answer (null when the story has no honest image).
                        "image": story.get("image")})

    def _top_stories_evidence(n_per_date: int = 3) -> None:
        for d in dates:
            for story in store["dates"].get(d, {}).get("stories", [])[:n_per_date]:
                evidence_parts.append(
                    f"[{story['id']}] {story['headline']} — "
                    f"{story['summary']}\n{story['body'][:800]}")
                _add_source(story)

    if _is_top_news(question):
        mode = "top-news"
        _top_stories_evidence()
    else:
        mode = "search"
        index = _index()
        if index is None or not data["chunks"]:
            # Vector index missing: fall back to the top stories.
            _top_stories_evidence()
        else:
            try:
                vec = _embedder().embed([question])
            except Exception as exc:  # noqa: BLE001
                # Model load failed (e.g. no network for the HF check):
                # answer from the top stories instead of 500ing.
                print(f"[ask] embedder unavailable ({exc}); "
                      "falling back to top stories.")
                _top_stories_evidence()
                vec = None
            if vec is not None:
                k = min(top_k * 2, len(data["chunks"]))
                _, idxs = index.search(vec, k)
                for idx in idxs[0]:
                    if idx < 0 or idx >= len(data["chunks"]):
                        continue
                    art = data["articles"].get(data["chunk_article"][idx])
                    if art is None or art["editionDate"] not in dates:
                        continue
                    story = _story_for_article(art, store)
                    # The story ID goes in the evidence label so the LLM can
                    # cite the real ID instead of inventing one.
                    label = (f"[{story['id']} | {art['newspaper']}, "
                             f"{art['editionDate']}, page {art['pdfPage']}]"
                             if story is not None else
                             f"[{art['newspaper']}, {art['editionDate']}, "
                             f"page {art['pdfPage']}]")
                    evidence_parts.append(
                        f"{label} {data['chunks'][idx][:600]}")
                    _add_source(story)
                    if len(evidence_parts) >= top_k:
                        break
                if not evidence_parts:
                    # Nothing similar in the vector index: say so, with top
                    # stories as context instead of inventing an answer.
                    _top_stories_evidence()

    out = answer_question("\n\n".join(evidence_parts), question,
                          ", ".join(dates), history=history)
    return {"question": question, "answer": out["answer"],
            "llm_used": out["llm_used"], "mode": mode, "dates": dates,
            "sources": sources}
