# Unified News API — AI Engineer Assessment

A working REST API that turns daily newspaper PDFs into a consolidated
news feed. A publisher can display a complete story (and a photograph,
when one is cleared) using the API response alone. Built with retrieval-
augmented generation (RAG) and a large language model (LLM): stories are
grounded in the uploaded editions, grouped by event, and ranked by how
many newspapers covered them.

## Quick start

```bash
python -m venv venv
venv\Scripts\activate            # Windows (on Linux/macOS: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env           # then put your SenseNova key in .env
python pipeline.py               # ingest PDFs -> build the news store
uvicorn main:app --reload        # start the API on http://127.0.0.1:8000
```

Tesseract (for scanned pages) is not a pip package — install it for
Windows from https://github.com/UB-Mannheim/tesseract/wiki and add it to
PATH. Check with `tesseract --version`.

## Loading PDFs

Put one PDF per newspaper per date in `data/`:

```
data/2026-12-01/dawn.pdf
data/2026-12-01/tribune.pdf
data/2026-12-01/thenews.pdf
data/2026-12-01/nation.pdf
data/2026-12-01/dailytimes.pdf
data/2026-12-02/dawn.pdf
... (same for 2026-12-02)
```

Then run `python pipeline.py`. It reads every PDF, extracts text (OCR for
scanned pages), splits articles, embeds them, groups same-event articles,
ranks the stories and writes each story with the LLM. Output:
`store/news_store.json` (+ `store/coverage.json` with missing/unreadable
editions). Re-running is safe: articles are deduplicated by content hash
and story IDs are content hashes, so re-uploading the same PDF changes
nothing.

## Requesting the feed

```bash
curl "http://127.0.0.1:8000/api/news?date=2026-12-02"
curl "http://127.0.0.1:8000/api/news?date=2026-12-02&limit=10"
```

Response (first story of `GET /api/news?date=2026-12-02&limit=10` — this
is the real `sample-response.json`):

```json
{
  "date": "2026-12-02",
  "newspapersProcessed": 5,
  "stories": [
    {
      "id": "2026-12-02-moscow-trip-seals-bonanza-of-ae6e51",
      "headline": "Russia Trip Seals Bonanza of Deals",
      "summary": "Prime Minister Shehbaz Sharif's visit to Russia sealed a bonanza of deals, with Pakistan and Russia signing memoranda of understanding on various sectors.",
      "body": "Prime Minister Shehbaz Sharif's visit to Russia sealed a bonanza of deals on Tuesday, with Pakistan and Russia signing memoranda of understanding on tax administration, labour inspection, employment promotion, culture, transport, communications and information technology...",
      "sourceCount": 3,
      "rank": 1,
      "image": null,
      "sources": [
        {"newspaper": "Daily Times", "articleTitle": "MOSCOW TRIP SEALS BONANZA OF DEALS",
         "editionDate": "2026-12-02", "pdfPage": 1, "url": null},
        {"newspaper": "Dawn", "articleTitle": "RUSSIA TRIP SEALS BONANZA OF DEALS",
         "editionDate": "2026-12-02", "pdfPage": 1, "url": null},
        {"newspaper": "The News International", "articleTitle": "PM'S MOSCOW VISIT YIELDS FLURRY OF MOUS",
         "editionDate": "2026-12-02", "pdfPage": 1, "url": null}
      ]
    }
  ]
}
```

This build produces **13 stories for 2026-12-01** (8 covered by 2–3 papers)
and **16 stories for 2026-12-02** (4 covered by 2–3 papers).

Other endpoints: `GET /api/health`, `GET /` (web interface — the feed
plus an ask box, see below), `POST /api/upload?date=YYYY-MM-DD&newspaper=dawn`
(multipart `file=...`) to re-upload one edition — the pipeline re-runs
and the response reports whether story IDs changed (they do not, for an
identical PDF).

## Web interface

Open `http://127.0.0.1:8000/` in a browser: pick a date, see the ranked
story cards (headline, summary, body, sources, and — where one is
cleared — the story image with caption and credit; otherwise an
"image: null" badge), and ask a question in the ask box. The ask box
has 10 example-question chips, a date-scope selector (both dates / 1 Dec
/ 2 Dec) that is sent as the `date` field of `POST /api/ask`, follow-up
question chips after each answer (taken from the answer's source
stories), and a chat history that keeps previous Q&A pairs on the page
with a Clear button. No build step — it is one static page
(`static/index.html`) served by the API itself.

## Ask the news — `POST /api/ask`

Ask a question about the loaded editions. The question is embedded and
searched in the FAISS vector index; the top matching article chunks
become the evidence, and the LLM answers from that evidence only, citing
the story IDs it used. A "top news" question ("Pichle 2 din ki top news
bata do") instead uses the top-ranked stories of the dates as evidence.

```bash
curl -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "Pichle 2 din ki top news bata do"}'

curl -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "Moscow mein PM Shehbaz ne kis se mulaqat ki?", "date": "2026-12-01"}'
```

Response: `{"question", "answer", "llm_used", "mode": "top-news"|"search",
"dates", "sources": [{"storyId", "headline", "date", "rank", "sourceCount"}]}`.
`mode` tells the demo which retrieval path ran; `llm_used: false` means
the extractive fallback answered (first evidence excerpt). The two prompt
templates live in `llm.py`: the story prompt inside `generate_story` and
`ASK_PROMPT_TEMPLATE` for questions — both forbid inventing facts and
require citing the evidence.

## How it works

**Retrieval (RAG).** Each article is split into ~500-word chunks with a
50-word overlap. Chunks are embedded with `sentence-transformers`
`all-MiniLM-L6-v2` (384-dim) and stored in a FAISS `IndexFlatIP` over
L2-normalised vectors, so inner product equals cosine similarity. For
story writing, the chunks of that date's articles are retrieved as the
evidence the LLM may use — nothing else.

**Grouping.** Each article is represented by the embedding of its headline
+ lead paragraph. Articles of the same date are clustered with union-find:
any pair scoring cosine similarity >= **0.75** is merged into one story.
All supporting sources are kept in the story; distinct developments stay
separate (e.g. the Tangi police-station attack and the Dukki coalminers'
killings are two stories, even though both happened in Balochistan).

**Ranking.** Stories are ordered by (1) number of **distinct newspapers**
covering the event, (2) tie-break: total article count in the story,
(3) final tie-break: headline alphabetical (A first). The rule is fixed
and documented, so the order is reproducible.

**Story writing (LLM).** For each story, the LLM receives only that date's
retrieved evidence and must return `{"headline", "summary", "body"}`.
Rules in the prompt: every claim must come from the evidence; conflicting
accounts are attributed to their newspaper — e.g. in the Tangi attack
story: "Dawn reports that one police personnel was also injured in the
attack, while Daily Times and The Nation do not mention any injuries";
unsupported details are omitted. If the LLM call fails, an extractive
fallback (first sentences of the evidence) is used so the demo never
blocks. The model is a *reasoning* model: it spends ~900 tokens thinking
before writing, so `llm.py` asks for `max_tokens=4096` (1024 was too
small — the model used the whole budget on reasoning and returned
nothing) and retries up to twice with a larger budget before falling
back. In this build 28 of 29 stories are LLM-written; the one fallback
is a Tribune tender notice whose OCR text is a garbled table.

**Story IDs.** `YYYY-MM-DD-<headline-slug>-<hash>` where the hash is over
(date + representative headline). The representative is the alphabetically
first newspaper's article, so the ID does not depend on upload order.

**Text extraction.** PyMuPDF reads the embedded text layer first. If a
page has almost no text (a scanned/image page — how Pakistani e-papers
are published), the page is rendered at 200 dpi and OCR'd with Tesseract
(`--psm 4`, one column of variable-size text, which suits multi-column
newspaper pages). Pages that yield nothing are flagged in
`store/coverage.json`, as are missing editions.

## Data — what is in `data/` (honest description)

| Paper | Dates | Source |
|---|---|---|
| The Express Tribune | 1 + 2 Dec 2026 | **Real** e-paper pages (front + national, pages 1–4 of each edition), downloaded from tribune.com.pk/epaper and OCR'd. Full editions are 18 pages; only pages 1–4 are loaded. |
| Dawn, The News International, The Nation, Daily Times | 1 + 2 Dec 2026 | **Generated samples** (reportlab, two-column PDFs) written for this demo. Their articles cover the same real events of those dates (PM's Moscow visit, Tangi attack, PEACE cable repairs, PIA Birmingham flights, etc., as reported by Tribune) plus paper-specific stories, in each paper's own wording. The pipeline treats them exactly like real PDFs — drop real editions into `data/` and re-run `pipeline.py`. |

## Images

**5 of the 29 stories carry an image; the other 24 are `"image": null`.**
An image is only attached when it is relevant, freely licensed, and its
source is credited — the spec requires an image only when it is relevant
**and** cleared for republication, so a story still publishes with
`null` where no honest image exists.

| Story | Image | Source / licence |
|---|---|---|
| Russia Trip Seals Bonanza of Deals (2 Dec, #1) | The Moscow Kremlin | Pavel Kazachkov, CC BY, via Wikimedia Commons |
| PM Shehbaz arrives in Moscow for talks with Putin (1 Dec, #2) | Red Square, Moscow | Adam Baker, CC BY, via Wikimedia Commons |
| Govt tells LHC Afghan students have no automatic right to stay (2 Dec, #3) | Lahore High Court building | MariyamAftab, CC BY-SA 4.0, via Wikimedia Commons |
| PIA resumes direct flights to Birmingham after six years (2 Dec, #4) | PIA Boeing 777 at Allama Iqbal International Airport, Lahore (2019) | Ahmed Basit, CC BY-SA, via Wikimedia Commons |
| Polio drive from Dec 12 to cover 45m children (1 Dec, #7) | Health worker giving oral polio vaccine, Kharotabad, Balochistan (July 2011, archive photo) | CDC / Public Health Image Library, public domain |

Every image is an **archive photograph of the place or topic**, never a
photograph of the event itself — the captions say so. The shape is
`{"url", "alt", "caption", "credit"}` on the story, exactly as the API
already returns.

**Images policy.** Freely licensed sources only (CC-BY, CC-BY-SA, public
domain), with the credit stored on the story and shown under the image.
Newspaper photographs are never copied. No AI-generated image is used
to fake a photo of a real person or real event; a clearly labelled AI
illustration ("AI illustration — not a photo of the event") would be the
only acceptable generated image, for a generic topic, and none was
needed here. Stories that stayed `null` and why: the court case
(190m pound case) — no verified free photo of the Islamabad High Court
exists on Wikimedia Commons; the Tangi attack, Dukki miners' killings
and Bannu blast — violence with no honest free image of the event, and a
generic picture would mislead; the PEACE cable repairs — the one
candidate Commons photo's licence could not be verified, so it was left
out; every other story — no genuine free match was found.

## Known limitations

- **OCR quality.** E-paper pages are scans; Tesseract misreads small print
  and sometimes interleaves columns. Headlines survive best; body text is
  noisy. Article segmentation on OCR text is heuristic and can merge or
  split articles. The LLM only uses the retrieved evidence, so a garbled
  sentence cannot invent a clean fact — but it can make a story shorter.
- **Grouping threshold.** 0.75 was tuned on this dataset. Very similar but
  distinct events (two attacks on the same day) can sit close to the
  threshold; the tie-break and the representative headline keep the
  result deterministic, but a human should spot-check clusters.
- **Coverage.** Only Tribune pages 1–4 per date are real; the other four
  papers are generated samples (see table above). Full 18-page Tribune
  editions were not loaded, so some real stories are absent.
- **Images.** None — see above.
- **LLM.** Story text depends on the SenseNova model; if the key is
  missing or the call fails, the extractive fallback is used and the
  summary is plainer. The fallback is logged to stdout. In this build
  28 of 29 stories are LLM-written; the one fallback is a Tribune
  tender notice (a garbled OCR table). The model is a reasoning model,
  so `max_tokens` is 4096 with retries — see "Story writing (LLM)".
- **Scale.** FAISS `IndexFlatIP` is an exact in-memory index — fine for
  daily editions, not for an archive of years. The store is rebuilt by
  re-running `pipeline.py` (a few minutes for two dates).

## Project layout

```
main.py            FastAPI app (GET /api/news, POST /api/ask, POST /api/upload, /api/health, web UI)
ask.py             question answering: top-news mode + FAISS vector search -> LLM answer with citations
pipeline.py        full build: ingest -> articles -> embed -> group -> rank -> LLM
ingest.py          PDF text extraction + OCR fallback + coverage flags
articles.py        page text -> article records (headline/page/newspaper/date)
embed_index.py     chunking, sentence-transformers embeddings, FAISS index
group_rank.py      event grouping (cosine >= 0.75) + ranking + stable story IDs
llm.py             SenseNova calls (env key, or vault CLI on the build machine); story + ask prompt templates
static/index.html  web interface: ranked feed + ask box (no build step)
generate_samples.py  builds the generated sample PDFs from events.json
events.json        the sample articles used to generate the four sample papers
data/              the PDFs actually used (see table above)
store/             news_store.json, coverage.json, faiss.index, chunks.json, articles.json
sample-response.json  real output of GET /api/news?date=2026-12-02&limit=10
PIPELINE.md        plain-English pipeline explanation + demo Q&A
RUN_ON_WINDOWS.md  exact Windows setup/run commands
```

## Acceptance demo checklist

1. Load 2 dates, query each — stories and citations come from the correct editions.
2. Re-upload one PDF — story IDs, source counts and rankings stay identical.
3. One event covered by several papers appears once; open the cited page and trace a claim to its source.
4. Top 10 requested — order explained; fewer than 10 events or a missing edition returns a clean empty/short list.
5. Render a story from the JSON (body + image URL); a second story still publishes with image `null`.
