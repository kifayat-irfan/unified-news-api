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
short, mostly capital letters, no full stop — starts a new article;
everything after it belongs to that article until the next headline.
Mastheads, page numbers and photo captions are recognised and not treated
as articles. Each article records its newspaper, edition date, headline
and PDF page, and gets an ID that is a hash of those four things — so the
same article always gets the same ID, even if the edition is uploaded
again.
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
headline + first paragraph. Articles whose embeddings are very similar
(cosine similarity >= 0.75) are about the same event, so they are merged
into one story with all their sources kept. Different events score well
below 0.75 and stay apart — for example the Tangi police-station attack
and the Dukki coalminers' killings are two stories, not one.
*Why:* five papers covering one event should produce one story, not five
copies of it.

### 5. Rank — `group_rank.py`
Stories are ordered by how many **distinct newspapers** covered the
event — the most-covered event is the top story. Ties are broken first by
total article count, then alphabetically by headline. The rule never
changes, so the order is reproducible.
*Why:* coverage count is the most honest measure of "how big is this
story today", and a fixed tie-break means the demo order is explainable.

### 6. Write the story — `llm.py`
For each story, the LLM (SenseNova) receives only that date's retrieved
article text and must return a headline, a short summary and a complete
body. The prompt forbids inventing anything: every claim must come from
the evidence, and if two papers disagree the story must say so — in the
Tangi attack story: "Dawn reports that one police personnel was also
injured in the attack, while Daily Times and The Nation do not mention
any injuries." If the LLM call fails, an extractive fallback (the first
sentences of the evidence) is used so the demo never blocks. One quirk
worth knowing: the model is a *reasoning* model — it spends ~900 tokens
thinking before it writes. With `max_tokens=1024` it used the whole
budget on reasoning and returned nothing, so the code asks for 4096
(8192 on retry) and tries up to three times. In this build 28 of 29
stories are LLM-written; the one fallback is a Tribune tender notice.
*Why:* a publisher must be able to trust the feed — a reader should
understand the story without opening a PDF, and nothing in it may be
made up.

This build: **13 stories for 2026-12-01** (8 covered by 2–3 papers) and
**16 stories for 2026-12-02** (4 covered by 2–3 papers).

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
in `llm.py`, and cites the story IDs it used — so any sentence in the
answer can be traced to its newspaper, date and PDF page. The web UI at
`GET /` is one static page: date buttons, ranked story cards (with the
image rendered, caption and credit, when a story has one), and the same
ask box with 10 example chips, a date-scope selector (both dates / one
date), follow-up question chips after each answer, and a chat history of
previous Q&As with a Clear button. No build step; it calls the API with
`fetch`.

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
Embedding cosine similarity on headline + lead, threshold 0.75, merged
with union-find. Every group keeps all its sources.

**"Why is the ranking like this?"**
Distinct-newspaper count first; ties by total article count, then
headline A–Z. It is fixed and documented, so it is reproducible.

**"Do you support scanned pages?"**
Yes — Tesseract OCR, `--psm 4` for multi-column pages. Pages that
cannot be read are flagged in coverage.json instead of silently dropped.

**"Why is the image null?"**
An image is only returned when it is relevant and cleared for
republication. 5 of the 29 stories have one — a freely licensed archive
photograph of the place or topic (Moscow Kremlin / Red Square, Lahore
High Court building, a PIA Boeing 777 at Lahore airport, a CDC polio
vaccination photo), each with its credit on the story. The other 24
stories still publish with `"image": null` — exactly what the spec asks
for — because no honest free image exists for them: no verified photo
of the Islamabad High Court, no real photo of the attacks, and the one
candidate cable photo's licence could not be verified. Newspaper photos
are never copied, and no AI image fakes a photo of a real event.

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
from that evidence only and cites the story IDs, so every sentence can
be traced back to a newspaper, date and page.

**"What are the prompt templates?"**
Two, both in `llm.py`: the story prompt inside `generate_story` (write
headline + summary + body from evidence, never invent facts, attribute
disagreements) and `ASK_PROMPT_TEMPLATE` (answer the question from
evidence, 3–6 sentences, cite story IDs in brackets). The model,
temperature (0.0) and token budget live in the same file.
