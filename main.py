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
  GET  /                                      web interface (feed + ask)
"""
from __future__ import annotations

import hashlib
import json
import os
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


@app.post("/api/ask")
def ask(req: AskRequest):
    import ask as ask_mod  # lazy: loads the embedding model on first use
    return ask_mod.answer(req.question, req.date, req.top_k)


@app.get("/")
def index():
    path = os.path.join(BASE, "static", "index.html")
    if os.path.exists(path):
        return FileResponse(path, media_type="text/html")
    return {"message": "Unified News API — see /api/news and /api/ask"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
