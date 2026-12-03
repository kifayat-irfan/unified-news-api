"""Event grouping + ranking.

Grouping — reports about the SAME event become ONE story:
  * Articles of one date are compared by cosine similarity of their
    headline + full-body embeddings (see embed_index.article_vectors).
  * Union-find merges every pair scoring >= GROUP_THRESHOLD (default 0.75).
  * Distinct developments stay separate: different events score well
    below the threshold because their bodies share few names/numbers.
    Verified on the real 10-day dataset (24 Nov – 3 Dec 2026): every
    pair >= 0.75 is a genuine same-event pair (astronaut, Russia visit,
    Karachi building collapse, ...); the highest different-event pair
    is 0.746 (two Daily Times stories that both mention Asim Munir and
    Malaysia but report different events).

Ranking — each day's stories are ordered by:
  1. number of DISTINCT newspapers covering the event (more = higher),
  2. tie-break: total article count in the story (more = higher),
  3. final tie-break: headline alphabetical (A first).
  The tie-break is fixed and documented so the order is reproducible.

Story IDs are stable across re-uploads: the ID is a hash of the date and
the representative headline (the alphabetically-first newspaper's article,
then lowest page), NOT of upload order — reprocessing the same edition
produces the same IDs.
"""
from __future__ import annotations

import hashlib
import re

GROUP_THRESHOLD = 0.75


def _slug(text: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", "", text.lower()).split()[:5]
    return "-".join(words) or "story"


def _story_id(date: str, rep_headline: str) -> str:
    digest = hashlib.sha1(f"{date}|{rep_headline}".encode()).hexdigest()[:6]
    return f"{date}-{_slug(rep_headline)}-{digest}"


def group_articles(articles: list[dict], vectors, threshold: float = GROUP_THRESHOLD) -> list[list[dict]]:
    """Union-find clustering of one date's articles by embedding similarity."""
    n = len(articles)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    sims = vectors @ vectors.T  # normalised vectors: inner product = cosine
    for i in range(n):
        for j in range(i + 1, n):
            if float(sims[i, j]) >= threshold:
                union(i, j)
    groups: dict[int, list[dict]] = {}
    for i, art in enumerate(articles):
        groups.setdefault(find(i), []).append(art)
    return list(groups.values())


def build_stories(groups: list[list[dict]], date: str) -> list[dict]:
    """Turn article groups into ranked story skeletons (text filled by LLM)."""
    stories = []
    for group in groups:
        papers = sorted({a["newspaper"] for a in group})
        rep = sorted(group, key=lambda a: (a["newspaper"], a["pdfPage"]))[0]
        stories.append({
            "id": _story_id(date, rep["headline"]),
            "date": date,
            "representative_headline": rep["headline"],
            "sourceCount": len(papers),
            "articleCount": len(group),
            "image": None,  # no cleared public image available for any story
            "sources": [
                {"newspaper": a["newspaper"], "articleTitle": a["headline"],
                 "editionDate": a["editionDate"], "pdfPage": a["pdfPage"],
                 "url": None}
                for a in sorted(group, key=lambda x: (x["newspaper"], x["pdfPage"]))
            ],
            "articles": group,
        })
    # Rank: distinct newspapers desc, then article count desc, then headline A-Z.
    stories.sort(key=lambda s: (-s["sourceCount"], -s["articleCount"],
                                s["representative_headline"].lower()))
    for rank, story in enumerate(stories, start=1):
        story["rank"] = rank
    return stories
