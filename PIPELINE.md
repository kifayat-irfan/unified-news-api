# Pipeline — plain-English explanation (for the demo)

## The pipeline in one sentence

Newspaper PDFs go in, and a ranked list of stories comes out — each story
built from every paper that covered the same event, written by an LLM
that is only allowed to use what those papers actually said.

## Step by step

### 1. Ingest — `ingest.py`
Every PDF in `data/<date>/<paper>.pdf` is opened page by page. If a page
has a real text layer, its text is taken directly. Pakistani e-papers are
scanned images, so most pages have no text layer — those pages are
rendered as images and read with **Tesseract OCR** (`--psm 4`, which
handles multi-column newspaper layouts). Pages that still yield nothing,
and editions that are missing entirely, are recorded in
`store/coverage.json` so a publisher can see the gaps.
*Why:* you cannot build a news feed from pictures of pages — the text
has to come out first, and the gaps have to be visible, not hidden.

### 2. Split into articles — `articles.py`
Page text is walked line by line. A line that looks like a headline —
short, mostly capital letters (at least 60% uppercase), no full stop —
starts a new article; everything after it belongs to that article until
the next headline. A block that never gets a real headline (a page
continuation fragment) is dropped. Mastheads, page numbers and photo
captions are recognised and not treated as articles. Two modes, because
the two kinds of text behave differently: clean-text editions (the web
papers) carry an article **across** page boundaries, so a headline at the
bottom of one page with its body on the next is not lost; OCR editions
(Tribune) are segmented **page by page**, because OCR interleaves
columns and garbles mastheads, so carrying across pages produced junk.
Each article records its newspaper, edition date, headline and PDF page,
and gets an ID that is a hash of those four things — so the same article
always gets the same ID, even if the edition is uploaded again.
*Why:* the spec demands every article carry its newspaper, date, headline
and page — that is the citation the demo traces a claim back to.

### 3. Chunk + embed + FAISS — `embed_index.py`
Each article is cut into ~500-word chunks (50 words overlap, so no
sentence is lost at a cut). Chunks are turned into numbers — embeddings
— with `sentence-transformers all-MiniLM-L6-v2`: sentences with similar
meaning get similar numbers. The chunks live in a **FAISS** index, which
is the searchable vector database. This is the "retrieval" in RAG: when
a story is written, only the relevant chunks are handed to the LLM.
*Why:* the LLM must not invent facts. Retrieval forces it to work only
from the day's real articles.

### 4. Group into events — `group_rank.py`
For each date, every article is represented by the embedding of its
headline + **full body** (first ~4000 chars). Articles whose embeddings
are very similar (cosine similarity >= 0.75) are about the same event,
so they are merged into one story with all their sources kept. Different
events score well below 0.75 and stay apart — for example the 3 Dec
Russia visit (4 papers, 5 articles) is one story, while the 3 Dec NAB
£190m hearing is a separate story. Full-body vectors are used because
two papers covering the same event often write different headlines and
leads, while their bodies share the event's names, places, quotes and
numbers — headline + lead alone scored same-event pairs as low as 0.66
and different-event pairs as high as 0.64 on this dataset (no usable
gap). Verified on the real 10-day data: every pair >= 0.75 is a genuine
same-event pair; the highest different-event pair is 0.746 (two Daily
Times stories that both mention Asim Munir and Malaysia but report
different events).
*Why:* five papers covering one event should produce one story, not five
copies of it.

### 5. Rank — `group_rank.py`
Stories are ordered by how many **distinct newspapers** covered the
event — the most-covered event is the top story. Ties are broken first by
total article count, then alphabetically by headline. The rule never
changes, so the order is reproducible. One more rule: the feed keeps the
top **12** ranked stories per date (`MAX_STORIES_PER_DATE = 12` in
`pipeline.py`) — real front pages yield ~30 stories per date and each
one costs an LLM call, so the cap keeps the build feasible; the full
article set stays in the FAISS index, so `/api/ask` still searches
everything.
*Why:* coverage count is the most honest measure of "how big is this
story today", and a fixed tie-break means the demo order is explainable.

### 6. Write the story — `llm.py`
For each story, the LLM (SenseNova) receives only that date's retrieved
article text and must return a headline, a short summary and a complete
body. The prompt forbids inventing anything: every claim must come from
the evidence, and if two papers disagree the story must say so — in the
28 Nov Karachi building-collapse story: "Daily Times reports the death
toll as 11, while The News puts it at 9." If the LLM call fails, an
extractive fallback (the first sentences of the evidence) is used so the
demo never blocks. One quirk worth knowing: the model is a *reasoning*
model — it spends ~900 tokens thinking before it writes. With
`max_tokens=1024` it used the whole budget on reasoning and returned
nothing, so the code asks for 4096 (8192 on retry), then halved evidence,
then condensed evidence (headline + lead of each article, `llm._condense`)
— four attempts in total before falling back. Long multi-source evidence
is the hard case: it failed 3 times for 21 stories in the first run, so
those were re-written with condensed evidence in a repair pass
(`repair_fallbacks.py`, `repair_retry.py`) and the cache updated. In this
build **all 120 stories are LLM-written; 0 fallback**.
*Why:* a publisher must be able to trust the feed — a reader should
understand the story without opening a PDF, and nothing in it may be
made up.

This build: **12 stories per date, 120 stories total** (24 Nov – 3 Dec
2026), from 313 articles. Multi-paper stories per date: 24 Nov 0, 25 Nov
1, 26 Nov 3, 27 Nov 0, 28 Nov 3, 29 Nov 2, 30 Nov 3, 1 Dec 0, 2 Dec 4,
3 Dec 2 (the 3 Dec Russia visit is covered by 4 papers).

### 7. Serve — `main.py`
`pipeline.py` writes everything to `store/news_store.json`. The FastAPI
app serves it at `GET /api/news?date=YYYY-MM-DD&limit=10`. Re-uploading
a PDF (`POST /api/upload`) re-runs the pipeline; because articles are
deduplicated and story IDs are content hashes, the IDs, source counts
and rankings come out identical.

### 8. Ask + web interface — `ask.py`, `static/index.html`
The same vector index answers questions. `POST /api/ask` takes a
question: if it asks for the top/latest news, the evidence is the
top-ranked stories of the dates in scope; otherwise the question is
embedded and the FAISS index returns the most similar article chunks.
The LLM answers from that evidence only, using the `ASK_PROMPT_TEMPLATE`
in `llm.py` — the prompt asks for short structured Markdown (a summary
paragraph, then 2–4 bullet points) — and cites the story IDs it used,
so any sentence in the answer can be traced to its newspaper, date and
PDF page. Each source in the response also carries the story's `image`
(field), so the UI can show the cited photos with the answer. When the
LLM is unavailable, the answer is an extractive fallback that is
cleaned up first: the source label is pulled out as a "**Source:** …"
citation line, line breaks are collapsed, and only the most coherent
sentences are kept (raw OCR is never dumped). The web UI at `GET /` is
one static page in a modern chatbot style: a chat panel first, where
the question appears as a right-aligned bubble and the answer as a
left-aligned bubble with an AI avatar, rendered as Markdown, with the
cited stories' photos inline (caption + credit), a Sources list, and
follow-up question chips directly under the answer (always at least
two); 10 English example-question pills sit above the composer, which
has a date-scope selector (all 10 dates / any single date); the chat
panel *is* the history — previous Q&As stay visible, with a Clear
button. Below it, the feed: a stats bar (total stories, dates covered,
newspapers, articles — from `GET /api/stats`), a 10-date selector
(dropdown, defaults to the latest date), ranked story cards (with the
image rendered, caption and credit, when a story has one), and a Top-10
toggle. No build step; it calls the API with `fetch`.

Two robustness fixes live here: `main.py` loads `.env` at startup
(before any LLM call reads the key), and the embedder loader in
`embed_index.py` retries with the local Hugging Face cache
(`HF_HUB_OFFLINE=1`) if the network is unavailable — so a question
never fails with a 500 just because huggingface.co cannot be reached;
if the model itself cannot load at all, `/api/ask` falls back to the
top-ranked stories instead of erroring.

## Demo questions — short answers

**"What is the pipeline?"**
PDF → text/OCR → articles → chunks → embeddings → FAISS → similarity
grouping → coverage ranking → LLM grounded summary → API.

**"How did you group the stories?"**
Embedding cosine similarity on headline + full body (first ~4000 chars),
threshold 0.75, merged with union-find. Every group keeps all its
sources. Headline + lead alone did not separate same-event from
different-event pairs on real news, so the full body is used.

**"Why is the ranking like this?"**
Distinct-newspaper count first; ties by total article count, then
headline A–Z. It is fixed and documented, so it is reproducible. The
feed keeps the top 12 stories per date (a cap, not a limit on the
articles — `/api/ask` still searches all 313).

**"Why are there only 12 stories per date?"**
Real front pages yield ~30 stories per date and each one costs an LLM
call. The cap keeps the build feasible; the most-covered stories always
rank first, and the full article set is still searchable through
`/api/ask`.

**"Do you support scanned pages?"**
Yes — Tesseract OCR, `--psm 4` for multi-column pages. Pages that
cannot be read are flagged in coverage.json instead of silently dropped.

**"Why is the image null?"**
An image is only returned when it is relevant and cleared for
republication. 19 of the 120 stories have one — freely licensed archive
photographs of the place or topic (China's Tiangong space station for
the astronaut stories, the Winter Palace in St Petersburg for the Russia
visit, a snooker table for the IBSF World Cup, the Kremlin for the
Russia meetings, a court gavel for the £190m hearings, the Kaaba for
the Makkah Pact, the Karachi skyline for the building collapse, and
more — full list in README.md), each with its credit on the story.
The other 101 stories still publish with `"image": null` — exactly
what the spec asks for — because no honest free image exists for them:
no verified photo of the Pakistan Stock Exchange building, no real
photo of the attacks or the migrant boat, the one candidate Gurdwara
photo turned out to be a *different* gurdwara with a similar name.
Newspaper photos are never copied, and no AI image fakes a photo of a
real event.

**"What happened to the four garbled Tribune stories?"**
Four Tribune OCR fragments were excluded from the feed (listed in
`EXCLUDED_ARTICLES` in `pipeline.py`) because their text is unreadable
mash-up, not a coherent article. They are real OCR output, not samples
— but they carry no readable story, so they are dropped rather than
shown as garbled headlines. A purely automatic filter was tried and
rejected (a "clean word ratio" does not separate them from real Tribune
OCR text), so the exclusion is an explicit, documented list.

**"What if the network is down during the demo?"**
The feed works offline (everything is in `store/news_store.json`). For
questions, the embedder retries from the local Hugging Face cache if
huggingface.co cannot be reached, and if the model cannot load at all,
`/api/ask` answers from the top-ranked stories instead of erroring.

**"Why didn't the story ID change on re-upload?"**
The ID is a hash of the date and the representative headline, not of
upload order. The same edition always produces the same IDs, and
duplicate articles are removed by their content hash.

**"How does the chatbot work?"**
It is `POST /api/ask` in `ask.py`. A "top news" question uses the
top-ranked stories as evidence; any other question is embedded and the
FAISS vector index returns the closest article chunks. The LLM answers
from that evidence only — as short structured Markdown (summary
paragraph + bullet points) — and cites the story IDs, so every
sentence can be traced back to a newspaper, date and page. The
response also returns each cited story's image, so the chat UI shows
the photos with the answer, plus follow-up question chips. If the LLM
is unavailable, the answer is an extractive fallback that is cleaned
up first (source pulled out as a citation line, line breaks collapsed,
only coherent sentences kept) — never a raw OCR dump.

**"What are the prompt templates?"**
Two, both in `llm.py`: the story prompt inside `generate_story` (write
headline + summary + body from evidence, never invent facts, attribute
disagreements) and `ASK_PROMPT_TEMPLATE` (answer the question from
evidence, 3–6 sentences, cite story IDs in brackets). The model,
temperature (0.0) and token budget live in the same file.
