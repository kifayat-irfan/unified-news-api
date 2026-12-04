"""Unified News API — FastAPI app.

Serves the stories built by pipeline.py from store/news_store.json.

  GET  /api/news?date=YYYY-MM-DD[&limit=N]   the consolidated feed
  GET  /api/health                            liveness check
  POST /api/upload?date=YYYY-MM-DD&newspaper=dawn   re-upload one edition
       (multipart file=...). Re-runs the pipeline; because articles are
       deduplicated and story IDs are content hashes, re-uploading the
       same PDF leaves story IDs, source counts and rankings unchanged.
  POST /api/ask  {"question": "...", "date": "YYYY-MM-DD" (optional)}
       ask the loaded editions: vector search over the FAISS index (or
       the top-ranked stories for "top news" questions), LLM answers
       from the retrieved evidence only, with story citations.
  GET  /pdf/{date}/{paper}.pdf    read-only: serve a stored edition PDF
       (paper = dawn | tribune | thenews | nation | dailytimes) so the
       UI can open it in the browser's PDF viewer at #page=N.
  GET  /api/article?newspaper=...&headline=...&date=...   read-only:
       the stored text of one article (its chunks from the store).
  GET  /                                      web interface (feed + ask)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

BASE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(BASE, "store", "news_store.json")
DATA_DIR = os.path.join(BASE, "data")


def _load_dotenv() -> None:
    """Load .env (SENSENOVA_API_KEY, SENSENOVA_MODEL) if present.

    pipeline.py has the same loader for the build step; the server needs
    it too — without it the uvicorn process has no key and /api/ask
    falls back to extractive answers ("no LLM route available").
    """
    path = os.path.join(BASE, ".env")
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip())


_load_dotenv()

app = FastAPI(title="Unified News API",
              description="Daily newspaper PDFs -> consolidated news feed (RAG + LLM)")


def _load_store() -> dict:
    if os.path.exists(STORE):
        return json.load(open(STORE, encoding="utf-8"))
    return {"dates": {}}


def _ids_hash(date: str) -> str:
    store = _load_store()
    day = store.get("dates", {}).get(date, {})
    ids = sorted(s["id"] for s in day.get("stories", []))
    return hashlib.sha1("|".join(ids).encode()).hexdigest()[:12]


@app.get("/api/health")
def health():
    store = _load_store()
    return {"status": "ok",
            "dates": {d: len(v.get("stories", []))
                      for d, v in store.get("dates", {}).items()}}


@app.get("/api/stats")
def stats():
    """Totals for the web UI stats bar: stories, dates, papers, articles."""
    store = _load_store()
    days = store.get("dates", {})
    total_stories = sum(len(v.get("stories", [])) for v in days.values())
    papers = set()
    for v in days.values():
        for s in v.get("stories", []):
            for src in s.get("sources", []):
                papers.add(src["newspaper"])
    articles_path = os.path.join(BASE, "store", "articles.json")
    n_articles = 0
    if os.path.exists(articles_path):
        n_articles = len(json.load(open(articles_path, encoding="utf-8")))
    return {"dates": sorted(days),
            "datesCovered": len(days),
            "totalStories": total_stories,
            "newspapers": sorted(papers),
            "newspapersCount": len(papers),
            "articles": n_articles}


@app.get("/api/news")
def news(date: str, limit: int | None = None):
    store = _load_store()
    day = store.get("dates", {}).get(date)
    if day is None:
        return {"date": date, "newspapersProcessed": 0, "stories": [],
                "note": "No editions loaded for this date."}
    stories = day["stories"]
    if limit is not None:
        stories = stories[: max(limit, 0)]
    return {"date": date,
            "newspapersProcessed": day["newspapersProcessed"],
            "stories": stories}


# Edition PDFs, by URL slug. The UI opens these in the browser's built-in
# PDF viewer at the source's page (#page=N). Slugs are an allowlist —
# nothing else under data/ is reachable through this route.
_PAPER_FILES = {
    "dawn": "dawn.pdf",
    "tribune": "tribune.pdf",
    "thenews": "thenews.pdf",
    "nation": "nation.pdf",
    "dailytimes": "dailytimes.pdf",
}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@app.get("/pdf/{date}/{paper}.pdf")
def edition_pdf(date: str, paper: str):
    """Read-only: serve one stored edition PDF."""
    if not _DATE_RE.match(date) or paper not in _PAPER_FILES:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    path = os.path.realpath(os.path.join(DATA_DIR, date, _PAPER_FILES[paper]))
    if not path.startswith(os.path.realpath(DATA_DIR) + os.sep):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if not os.path.exists(path):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(path, media_type="application/pdf")


_article_cache: dict = {}


def _load_articles() -> tuple:
    """(articles by id, chunks, chunk->article ids) from the store."""
    if _article_cache:
        return (_article_cache["articles"], _article_cache["chunks"],
                _article_cache["chunk_article"])
    store_dir = os.path.join(BASE, "store")
    with open(os.path.join(store_dir, "articles.json"),
              encoding="utf-8") as fh:
        articles = {a["id"]: a for a in json.load(fh)}
    chunks_doc = json.load(open(os.path.join(store_dir, "chunks.json"),
                                encoding="utf-8"))
    _article_cache.update({
        "articles": articles,
        "chunks": chunks_doc.get("chunks", []),
        "chunk_article": chunks_doc.get("chunk_article", []),
    })
    return (_article_cache["articles"], _article_cache["chunks"],
            _article_cache["chunk_article"])


@app.get("/api/article")
def article(newspaper: str, headline: str, date: str):
    """Read-only: the stored text of one article.

    Matched by (newspaper, headline, editionDate) — the same fields a
    story source carries. The text is the article's stored chunks joined
    in order; it is what the pipeline extracted, not a re-fetch.
    """
    articles, chunks, chunk_article = _load_articles()
    match = None
    for a in articles.values():
        if (a["newspaper"] == newspaper and a["headline"] == headline
                and a["editionDate"] == date):
            match = a
            break
    if match is None:
        return JSONResponse({"detail": "Article not found"}, status_code=404)
    text = "\n\n".join(
        chunks[i] for i, aid in enumerate(chunk_article)
        if aid == match["id"])
    return {"id": match["id"], "newspaper": match["newspaper"],
            "headline": match["headline"], "editionDate": match["editionDate"],
            "pdfPage": match["pdfPage"], "text": text,
            "chars": len(text)}


@app.post("/api/upload")
async def upload(date: str, newspaper: str, file: UploadFile = File(...)):
    before = _ids_hash(date)
    dest_dir = os.path.join(DATA_DIR, date)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, f"{newspaper}.pdf")
    content = await file.read()
    with open(dest, "wb") as fh:
        fh.write(content)
    proc = subprocess.run(
        [sys.executable, os.path.join(BASE, "pipeline.py")],
        capture_output=True, text=True, timeout=1200)
    after = _ids_hash(date)
    day = _load_store().get("dates", {}).get(date, {})
    return {"uploaded": f"{date}/{newspaper}.pdf",
            "bytes": len(content),
            "pipeline_exit": proc.returncode,
            "pipeline_tail": proc.stdout.strip().splitlines()[-3:],
            "story_ids_hash_before": before,
            "story_ids_hash_after": after,
            "ids_unchanged": before == after,
            "stories": len(day.get("stories", []))}


class AskRequest(BaseModel):
    question: str
    date: str | None = None
    top_k: int = 5
    # Recent conversation turns ({"question", "answer"}) so the model can
    # resolve follow-ups. Optional — old clients send nothing and the
    # endpoint behaves exactly as before.
    history: list[dict] | None = None


@app.post("/api/ask")
def ask(req: AskRequest):
    import ask as ask_mod  # lazy: loads the embedding model on first use
    return ask_mod.answer(req.question, req.date, req.top_k, req.history)


@app.get("/")
def index():
    path = os.path.join(BASE, "static", "index.html")
    if os.path.exists(path):
        return FileResponse(path, media_type="text/html")
    return {"message": "Unified News API — see /api/news and /api/ask"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
