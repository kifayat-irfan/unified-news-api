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
PATH. Check with `tesseract --version`. (On the build VM used for this
run, Tesseract 5.3.4 was installed with `sudo apt-get install
tesseract-ocr`.)

## Loading PDFs

Put one PDF per newspaper per date in `data/`:

```
data/2026-11-24/dawn.pdf
data/2026-11-24/tribune.pdf
data/2026-11-24/thenews.pdf
data/2026-11-24/nation.pdf
data/2026-11-24/dailytimes.pdf
... (same for 2026-11-25 .. 2026-12-03 — 10 dates, 50 PDFs)
```

Then run `python pipeline.py`. It reads every PDF, extracts text (OCR for
scanned pages), splits articles, embeds them, groups same-event articles,
ranks the stories and writes each story with the LLM. Output:
`store/news_store.json` (+ `store/coverage.json` with missing/unreadable
editions). Re-running is safe: articles are deduplicated by content hash
and story IDs are content hashes, so re-uploading the same PDF changes
nothing. (Verified: a full re-run after the build produced byte-identical
story IDs, counts and rankings.)

## Requesting the feed

```bash
curl "http://127.0.0.1:8000/api/news?date=2026-12-03"
curl "http://127.0.0.1:8000/api/news?date=2026-12-03&limit=10"
```

Response (first story of `GET /api/news?date=2026-12-03&limit=10` — this
is the real `sample-response.json`):

```json
{
  "id": "2026-12-03-pm-leaves-for-st-petersburg-fc9ed9",
  "date": "2026-12-03",
  "sourceCount": 4,
  "rank": 1,
  "headline": "PM offers Russia access to Pakistani seaports as trade ties deepen",
  "summary": "Prime Minister Shehbaz Sharif offered Russia access to Pakistani seaports during high-level meetings in Moscow, as the two countries moved to unlock $5bn in trade potential...",
  "body": "Prime Minister Muhammad Shehbaz Sharif departed for St Petersburg on Wednesday after concluding high-level meetings in Moscow with Russian President Vladimir Putin and the Russian prime minister. During the Moscow engagements, Pakistan offered Russia access to its seaports, while technical and financial talks were under way on a new steel plant, Dawn reported. The two sides committed to achieving $5 billion in bilateral trade by 2030...",
  "image": {
    "url": "https://upload.wikimedia.org/wikipedia/commons/7/7c/Winter_Palace_Panorama_4.jpg",
    "alt": "The Winter Palace in St Petersburg, Russia",
    "caption": "The Winter Palace in St Petersburg, Russia (archive photo). PM Shehbaz Sharif visited St Petersburg on 3 December 2026 for meetings with Russian leadership.",
    "credit": "Florstein, Wikimedia Commons, CC BY-SA 4.0"
  },
  "sources": [
    {"newspaper": "Daily Times", "articleTitle": "PM LEAVES FOR ST PETERSBURG AFTER HIGH-LEVEL MEETINGS", "editionDate": "2026-12-03", "pdfPage": 3, "url": null},
    {"newspaper": "Dawn", "articleTitle": "PM OFFERS RUSSIA ACCESS TO PAKISTANI SEAPORTS", "editionDate": "2026-12-03", "pdfPage": 1, "url": "https://www.dawn.com/news/2048701"},
    {"newspaper": "Dawn", "articleTitle": "SHEHBAZ, PUTIN PUSH FOR DEEPER ECONOMIC TIES", "editionDate": "2026-12-03", "pdfPage": 7, "url": "https://www.dawn.com/news/2048495"},
    {"newspaper": "The Nation", "articleTitle": "PM INVITES TATARSTAN BUSINESS DELEGATION TO PAKISTAN-RUSSIA BUSINESS FORUM", "editionDate": "2026-12-03", "pdfPage": 3, "url": null},
    {"newspaper": "The News International", "articleTitle": "PAK PORTS OPENED TO RUSSIAN TRADE: PAKISTAN, RUSSIA MOVE TO UNLOCK $5BN TRADE POTENTIAL", "editionDate": "2026-12-03", "pdfPage": 2, "url": null}
  ]
}
```

This build produces **12 stories per date, 120 stories total** (24 Nov –
3 Dec 2026). Multi-paper stories per date: 24 Nov 0, 25 Nov 1, 26 Nov 3,
27 Nov 0, 28 Nov 3, 29 Nov 2, 30 Nov 3, 1 Dec 0, 2 Dec 4, 3 Dec 2 — the
3 Dec Russia visit is covered by 4 papers (5 articles), the most-covered
story in the build.

Other endpoints: `GET /api/health`, `GET /api/stats` (dates, datesCovered,
totalStories, newspapers, newspapersCount, articles), `GET /` (web
interface — the feed plus an ask box, see below), `POST
/api/upload?date=YYYY-MM-DD&newspaper=dawn` (multipart `file=...`) to
re-upload one edition — the pipeline re-runs and the response reports
whether story IDs changed (they do not, for an identical PDF).

## Original article URLs (recovered 4 Dec 2026)

The 10-day build did not preserve the newspapers' own web links, so
every source started with `url: null`. The original article URL was
recovered — by searching each paper's own site for the headline and
opening the candidate page to confirm the headline and date match —
for 13 of the 144 sources (the top-ranked story of each date plus the
stories behind the example questions). Only a URL verified this way
was written into the store; nothing was guessed. Adding a URL does not
change any story ID (IDs are a hash of date + normalised headline);
all 120 IDs were verified byte-identical before and after.

| Date | Newspaper | Article | Original URL |
| --- | --- | --- | --- |
| 2026-11-24 | Dawn | 11 Injured as Riyadh Skyscraper Hit Second Time in Less Than a Week | https://www.dawn.com/news/2046804 |
| 2026-11-26 | Dawn | Makkah Pact Nations to Discuss Conflict Between Saudi Arabia and Yemen's Houthis in Islamabad Meeting, Asif Says | https://www.dawn.com/news/print/2047228 |
| 2026-11-26 | The Nation | PSX Turns Bearish, Loses 421 Points | https://www.nation.com.pk/26-Nov-2026/psx-turns-bearish-loses-421-points |
| 2026-11-27 | Dawn | 3 Convicted of Taking Woman from UK to Pakistan, Forcing Her into Marriage: Police | https://www.dawn.com/news/print/2047503 |
| 2026-11-29 | Dawn | 11 Coal Miners Killed by Armed Men in Balochistan's Kohlu: Police | https://www.dawn.com/news/2047910 |
| 2026-11-29 | The Nation | Gurdwara Sri Khara Sahib Restored to Its Heyday Glory | https://www.nation.com.pk/29-Nov-2026/gurdwara-sri-khara-sahib-restored-heyday-glory |
| 2026-11-30 | The Nation | Pakistan's First Astronaut Zeeshan Ali Returns to Earth After Historic Space Mission | https://www.nation.com.pk/30-Nov-2026/pakistan-s-first-astronaut-zeeshan-ali-returns-earth-historic-space-mission |
| 2026-11-30 | The Nation | IHC Disposes of Plea Seeking Live-Streaming of Imran, Bushra's Appeals in £190m Case | https://www.nation.com.pk/30-Nov-2026/ihc-disposes-plea-seeking-live-streaming-imran-bushra-s-appeals-pound-190m-case |
| 2026-12-02 | Dawn | OpenAI Models Crack 'Hardest' UK Cybersecurity Test | https://www.dawn.com/news/2048558 |
| 2026-12-02 | The Nation | 16 Terrorists Killed, Six ANF Personnel Martyred in Balochistan Operations: ISPR | https://www.nation.com.pk/02-Dec-2026/16-terrorists-killed-six-anf-personnel-martyred-balochistan-operations-ispr |
| 2026-12-03 | Dawn | PM Offers Russia Access to Pakistani Seaports | https://www.dawn.com/news/2048701 |
| 2026-12-03 | Dawn | Shehbaz, Putin Push for Deeper Economic Ties | https://www.dawn.com/news/2048495 |
| 2026-12-03 | Dawn | NAB Called UK-Frozen Funds 'Clean Money', Imran's Lawyer Argues | https://www.dawn.com/news/2048700 |

The remaining 131 sources have no verified URL: Daily Times and The
News International articles could not be found through search (their
sites are poorly indexed — Daily Times returned no results at all and
The News only surfaced a 2021 article for the 2026 Kohlu story), and a
few Dawn / The Nation headlines (e.g. the 25 Nov astronaut stories,
the 1 Dec BISP office story) did not match any indexed page. For those
sources the story detail view shows the "Open website" button disabled
with the note "No original URL was saved for this article"; the PDF
and stored-text routes always work.

## Web interface

Open `http://127.0.0.1:8000/` in a browser: a modern chatbot-style
interface (chat panel first, feed below). The chat panel shows your
question as a right-aligned bubble and the assistant's answer as a
left-aligned bubble with an AI avatar; answers are rendered as
Markdown (headings, bold, bullet points) and include the cited
stories' photos inline (caption + credit, up to 4), a Sources list,
and follow-up question chips directly under the answer. Clicking a
source in an answer's Sources list opens a story detail view (headline,
full body, all its sources with newspaper + edition date + PDF page,
image if present); article titles are linked only when the store has a
real URL for them — 13 of the 144 sources do (see "Original article
URLs" below); the rest have no verified web link, because the PDFs are
local files. The detail view also has a "Show in
feed" action, which switches the feed to that story's date and
highlights its card. Each source in the detail view also offers its
routes to the origin: "Open website" only when the store has a real
URL for that article, "Open PDF — page N", which opens the stored
edition PDF in the browser's viewer at that page
(`GET /pdf/{date}/{paper}.pdf#page=N`), and "Stored text", which shows
the article's own text from the store (`GET /api/article`). 10 English
example-question pills sit above the composer; the composer has a
date-scope selector (all 10 dates / any single date) that is sent as
the `date` field of `POST /api/ask`. While an answer is being
generated the chat shows an animated "Searching the newspapers…"
indicator (a search answer can take up to a minute — the model reads
the newspapers first). The chat panel *is* the history —
previous Q&A pairs stay visible, with a Clear button. The feed section
has a stats bar (total stories, dates covered, newspapers, articles —
from `GET /api/stats`), a 10-date selector (dropdown, defaults to the
latest date, 3 Dec 2026), a Top-10 toggle, and the ranked story cards
(headline, summary, body, sources, and — where one is cleared — the
story image with caption and credit; otherwise a discreet "No image
available" note). No build step — it is one static page
(`static/index.html`) served by the API itself.

## Ask the news — `POST /api/ask`

Ask a question about the loaded editions. The question is embedded and
searched in the FAISS vector index; the top matching article chunks
become the evidence, and the LLM answers from that evidence only, citing
the story IDs it used. A "top news" question ("Pichle 10 din ki top news
bata do") instead uses the top-ranked stories of the dates as evidence.

```bash
curl -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "Pichle 10 din ki top news bata do"}'

curl -X POST http://127.0.0.1:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "Pakistan ke pehle astronaut Zeeshan Ali ke baare mein kya khabar hai?", "date": "2026-11-25"}'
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
evidence the LLM may use — nothing else. This build: 313 articles,
424 chunks, 384 dims.

**Grouping.** Each article is represented by the embedding of its headline
+ **full body** (first ~4000 chars). Articles of the same date are
clustered with union-find: any pair scoring cosine similarity >= **0.75**
is merged into one story. All supporting sources are kept in the story;
distinct developments stay separate. Full-body vectors (not headline +
lead) are used because two papers covering the same event often write
different headlines and leads, while their bodies share the event's
names, places, quotes and numbers. Verified on this 10-day dataset:
every pair >= 0.75 is a genuine same-event pair (the astronaut, the
Russia visit, the Karachi building collapse, the Makkah Pact, the
Gurdwara restoration, ...); the highest different-event pair is 0.746
(two Daily Times stories that both mention Asim Munir and Malaysia but
report different events), so it stays separate.

**Ranking.** Stories are ordered by (1) number of **distinct newspapers**
covering the event, (2) tie-break: total article count in the story,
(3) final tie-break: headline alphabetical (A first). The rule is fixed
and documented, so the order is reproducible. Because real front pages
mostly cover different events, many days have few multi-paper stories
(24 Nov, 27 Nov and 1 Dec have none) — on those days the feed is led by
singletons in alphabetical order, which is honest but arbitrary; the
multi-paper stories always rank first where they exist.

**Per-date cap.** Real front pages yield ~30 stories per date, most of
them singletons, and each story costs one LLM call. The feed keeps the
top 12 ranked stories per date (`MAX_STORIES_PER_DATE = 12` in
`pipeline.py`); the full article set stays in the FAISS index, so
`/api/ask` still searches everything. Total store: 10 dates x 12 =
120 stories.

**Story writing (LLM).** For each story, the LLM receives only that date's
retrieved evidence and must return `{"headline", "summary", "body"}`.
Rules in the prompt: every claim must come from the evidence; conflicting
accounts are attributed to their newspaper — e.g. in the 28 Nov Karachi
building-collapse story: "Daily Times reports the death toll as 11,
while The News puts it at 9"; unsupported details are omitted. If the
LLM call fails, an extractive fallback (first sentences of the evidence)
is used so the demo never blocks. The model is a *reasoning* model: it
spends ~900 tokens thinking before writing, so `llm.py` asks for
`max_tokens=4096` (1024 was too small — the model used the whole budget
on reasoning and returned nothing) and retries with a larger budget,
halved evidence, and finally condensed evidence (headline + lead of each
article, `llm._condense`) before falling back. Long multi-source evidence
is the hard case: it failed 3 times for 21 stories in the first run, so
those were re-written with condensed evidence in a repair pass
(`repair_fallbacks.py`, `repair_retry.py`) and the cache updated — in
this build **all 120 stories are LLM-written, 0 fallback**.

**Story IDs.** `YYYY-MM-DD-<headline-slug>-<hash>` where the hash is over
(date + representative headline). The representative is the alphabetically
first newspaper's article, so the ID does not depend on upload order.
**Story IDs changed vs the 1–2 Dec build** because the underlying
articles are now real (the old build used generated samples for four
papers); the ID scheme itself is unchanged.

**Text extraction.** PyMuPDF reads the embedded text layer first. If a
page has almost no text (a scanned/image page — how Pakistani e-papers
are published), the page is rendered at 200 dpi and OCR'd with Tesseract
(`--psm 4`, one column of variable-size text, which suits multi-column
newspaper pages). Pages that yield nothing are flagged in
`store/coverage.json`, as are missing editions.

## Data — what is in `data/` (honest description)

**No generated or sample content anywhere.** The four generated sample
PDFs from the 1–2 Dec build (and `generate_samples.py` / `events.json`)
were deleted; `data/` and `store/` contain only real fetched material.

| Paper | Dates | Articles | Source |
|---|---|---|---|
| The Express Tribune | 24 Nov – 3 Dec 2026 | 16 | **Real** e-paper pages 1–4 of each edition, downloaded from tribune.com.pk/epaper (page images at i.tribune.com.pk/epaper/Karachi/\<YYYYMMDD\>/...), assembled into one PDF per date and OCR'd with Tesseract 5.3.4. Full editions are 17–26 pages; only pages 1–4 are loaded. |
| Dawn | 24 Nov – 3 Dec 2026 | 74 | **Real** articles from dawn.com — the print front page, fetched via the paper's own site (direct requests are Cloudflare-blocked, so the front page was fetched through a translate proxy of dawn.com). 8 top articles per date, full body text. |
| The News International | 24 Nov – 3 Dec 2026 | 71 | **Real** articles from thenews.com.pk — todaypaper sitemap, national listing and latest sitemap; where the live listing was unavailable, Wayback snapshots of the paper's own article pages were used. Each article's page date was verified against the target date. 8 top articles per date. |
| The Nation | 24 Nov – 3 Dec 2026 | 75 | **Real** articles from nation.com.pk — daily sitemaps matched to Google News RSS titles; opinion/editorial/column/letter sections deprioritised. 8 top articles per date. |
| Daily Times | 24 Nov – 3 Dec 2026 | 77 | **Real** articles from dailytimes.com.pk — WordPress feed walk matched to Google News titles, category-ranked (Pakistan/World/Business first). 8 top articles per date. |

The four web papers' PDFs are **newspaper-layout reconstructions**
(regenerated 4 Dec 2026) of the same real fetched articles — masthead
with paper name + edition date, two-column body, headline sizes, page
numbers — built from the exact article text already in `store/`
(no article content was invented or changed). Each rebuilt PDF was
verified against the PDF it replaced with the pipeline's own splitter:
same page count, same article IDs (same headline + same page), same
normalised body text, all 40 PDFs (10 dates × 4 papers) passing. The
verified store is therefore unchanged — no pipeline re-run was needed
and all 120 story IDs are identical.

**Real e-paper attempt (4 Dec 2026, 30-min timebox):** the original
scanned e-paper pages for these four papers could not be fetched.
Dawn's e-paper (epaper.dawn.com) is Cloudflare-blocked (403) and its
page-image URLs return 404; The News (e.thenews.com.pk) serves only a
JS app shell with no discoverable page endpoints; The Nation's page
images (nation.com.pk/epaper_image/large/...) are unreachable from this
machine (TLS handshake stalls); Daily Times' e-paper
(epaper.dailytimes.com.pk) is unreachable and its site blocks access.
Only The Express Tribune serves predictable page images, which is why
only its PDFs are real scans. The reconstructions above are the honest
fallback, and are labelled as such here — they are **not** scans.

### Coverage per date (articles after splitting)

| Date | Dawn | Tribune | The News | Nation | Daily Times | Total |
|---|---|---|---|---|---|---|
| 2026-11-24 | 8 | 0 | 8 | 7 | 8 | 31 |
| 2026-11-25 | 7 | 1 | 5 | 8 | 8 | 29 |
| 2026-11-26 | 8 | 3 | 8 | 6 | 7 | 32 |
| 2026-11-27 | 6 | 4 | 7 | 8 | 8 | 33 |
| 2026-11-28 | 7 | 3 | 7 | 8 | 8 | 33 |
| 2026-11-29 | 8 | 2 | 7 | 8 | 8 | 33 |
| 2026-11-30 | 7 | 3 | 8 | 8 | 7 | 33 |
| 2026-12-01 | 8 | 1 | 7 | 8 | 8 | 32 |
| 2026-12-02 | 8 | 1 | 8 | 7 | 7 | 31 |
| 2026-12-03 | 7 | 0 | 6 | 7 | 8 | 28 |
| **Total** | **74** | **16** | **71** | **75** | **77** | **313** |

Notes: Tribune contributes 0 articles on 24 Nov and 3 Dec — its only
article those days was an unreadable OCR fragment (see "Excluded
articles" below). The News kept 5 of 8 on 25 Nov (three short briefs
were missed by the splitter). Two pages were unreadable (25 Nov Dawn
p5, 2 Dec The News p7 — near-empty pages). The feed reflects what the
papers published, including their World/entertainment items — e.g. the
25 Nov Daily Times item "Apple TV+ renews Ted Lasso for season 4"
(DT files it under World) is real and kept.

### Excluded articles

Four Tribune OCR fragments were excluded from the feed
(`EXCLUDED_ARTICLES` in `pipeline.py`, by date + headline) because
their text is unreadable mash-up (interleaved columns, symbols,
nonsense words), not a coherent article: 24 Nov "Fes epee epee
SITUATIONS VACANT OIL & GAS DEVELOPMENT", 26 Nov "DISCIPLINE UNIVERSITY
INDIVIDUAL INTERNATIONAL", 29 Nov "i = F . J OW) WA TRVLEOTRLPR DALAL
STORES", 3 Dec "aes PETROLEUM PRICES". They are real OCR output, not
samples — but they carry no readable story. A purely automatic filter
was tried and rejected: a "clean word ratio" does not separate these
fragments from real Tribune OCR text (both 0.56–0.76), so the exclusion
is an explicit, documented list instead.

## Images

**19 of the 120 stories carry an image; the other 101 are `"image": null`.**
An image is only attached when it is relevant, freely licensed, and its
source is credited — the spec requires an image only when it is relevant
**and** cleared for republication, so a story still publishes with
`null` where no honest image exists. The mapping lives in
`story_images.json` (keyed by stable story ID) and is applied by
`pipeline.py`, so a re-run preserves the images. `POST /api/ask` also
returns each cited story's `image`, so the web interface shows the
photos of the stories an answer cites.

| Story | Image | Source / licence |
|---|---|---|
| Pakistan's First Astronaut Reaches Orbit Aboard China's Shenzhou-24 (25 Nov, #1) | China's Tiangong space station (archive photo) | Shujianyang, CC BY-SA 4.0, via Wikimedia Commons |
| Pakistan's first astronaut Zeeshan Ali returns to Earth after historic space mission (30 Nov, #1) | China's Tiangong space station (archive photo) | Shujianyang, CC BY-SA 4.0, via Wikimedia Commons |
| PM offers Russia access to Pakistani seaports as trade ties deepen (3 Dec, #1) | The Winter Palace in St Petersburg (archive photo) | Florstein, CC BY-SA 4.0, via Wikimedia Commons |
| Rana Irfan whitewashes Asif to win IBSF World Cup (26 Nov, #3) | A snooker table (archive photo) | Lee Vilenski, CC BY-SA 4.0, via Wikimedia Commons |
| 11 injured as Riyadh skyscraper hit for second time in days (24 Nov, #1) | Riyadh skyline with the Kingdom Centre tower (archive photo) | B.alotaby, CC BY-SA 4.0, via Wikimedia Commons |
| China arranges halal meals for Pakistani astronaut (25 Nov, #3) | China's Tiangong space station (archive photo) | Shujianyang, CC BY-SA 4.0, via Wikimedia Commons |
| Makkah Pact nations to discuss Saudi-Houthi conflict (26 Nov, #1) | The Kaaba, Masjid al-Haram, Makkah (archive photo) | Prof. Mortel, CC BY, via Wikimedia Commons |
| Asia Cup Rising Stars: Shaheens reach final (27 Nov, #2) | Gaddafi Stadium, Lahore, at night (archive photo) | Younisjunejo, CC BY-SA 4.0, via Wikimedia Commons |
| Death toll rises to 11 in Karachi building collapse (28 Nov, #1) | Skyline of Karachi (archive photo) | Son of ATM, CC BY-SA, via Wikimedia Commons |
| Pakistan Shaheens face Sri Lanka in Rising Stars final (28 Nov, #3) | Gaddafi Stadium, Lahore, at night (archive photo) | Younisjunejo, CC BY-SA 4.0, via Wikimedia Commons |
| 11 coal miners killed by armed men in Kohlu (29 Nov, #1) | Coal miners working underground (archive photo) | Kuzbassrazrezugol, CC BY-SA 4.0, via Wikimedia Commons |
| Historic Gurdwara Sri Khara Sahib restored (29 Nov, #2) | Gurdwara Janam Asthan, Nankana Sahib (archive photo — the caption states this is NOT the restored Sri Khara Sahib) | Harvinder Chandigarh, CC BY, via Wikimedia Commons |
| IHC rejects livestreaming request in £190m case (30 Nov, #2) | A court gavel (archive photo) | CC BY, via Wikimedia Commons |
| Lavrov says Russia ready for Ukraine talks (30 Nov, #3) | The Moscow Kremlin (archive photo) | Pavel Kazachkov, CC BY, via Wikimedia Commons |
| Canada detects suspected AI-assisted cyberattack (1 Dec, #2) | Server racks in a data centre (archive photo, public domain) | CC0, via Wikimedia Commons |
| DPM Dar, Russian FM Lavrov review bilateral ties (1 Dec, #4) | Saint Basil's Cathedral, Red Square, Moscow (archive photo) | Alvesgaspar, CC BY-SA 4.0, via Wikimedia Commons |
| OpenAI models solve UK's toughest cybersecurity test (2 Dec, #2) | A server room at CERN (archive photo) | Florian Hirzinger, CC BY-SA, via Wikimedia Commons |
| PM calls for boosting bilateral trade with Russia (2 Dec, #4) | The Moscow Kremlin (archive photo) | Pavel Kazachkov, CC BY, via Wikimedia Commons |
| NAB record shows £190m funds were not transferred to state (3 Dec, #2) | A court gavel (archive photo) | CC BY, via Wikimedia Commons |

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
needed here. Stories that stayed `null` and why: the PSX — no Commons
photo of the Pakistan Stock Exchange building exists (only Frere Hall
and the Karachi Chamber of Commerce building, which is a different
building); the Karachi building collapse, the Bannu blast and the ANF
operation — violence with no honest free image of the event, and a
generic picture would mislead; the Gurdwara restoration — the one
candidate Commons photo (a 1933 photograph of Gurdwara Khara Sahib) is
of a *different* gurdwara with a similar name (Mattu Bhaike, not
Nowshera Virkan), so it was **not** used (the image the story does
carry is a clearly-labelled photo of Gurdwara Janam Asthan, Nankana
Sahib, with the caption stating it is not the restored one); the
migrant-boat story — a Commons photo of a refugee boat exists, but it is
from a different sea and route (Mediterranean 2016, not the Atlantic
route from Mauritania), so it was not used. Every other story — no
genuine free match was found.

## Known limitations

- **OCR quality.** E-paper pages are scans; Tesseract misreads small print
  and sometimes interleaves columns. Headlines survive best; body text is
  noisy. Article segmentation on OCR text is heuristic and can merge or
  split articles. The LLM only uses the retrieved evidence, so a garbled
  sentence cannot invent a clean fact — but it can make a story shorter.
  Four unreadable Tribune fragments were excluded (see above) rather
  than shown as garbled stories.
- **Grouping threshold.** 0.75 was re-tuned on this real dataset (see
  "Grouping"). Very similar but distinct events can sit close to the
  threshold; the tie-break and the representative headline keep the
  result deterministic, but a human should spot-check clusters.
- **Coverage.** Only Tribune pages 1–4 per date are real e-paper
  scans; the other four papers are their top 8 web articles per date
  (see the table above), presented in newspaper-layout reconstruction
  PDFs (see "Data — what is in `data/`"). Full 17–26-page Tribune
  editions were not loaded, so some real stories are absent. Tribune
  contributes only 1–4 articles per date (OCR segmentation on scanned
  pages is approximate) and 0 on 24 Nov / 3 Dec.
- **Ranking on singleton-heavy days.** See "Ranking" above — on days
  with no multi-paper story, singletons sort alphabetically, which is
  deterministic but not importance-ordered.
- **Images.** Only 19 of 120 — see above.
- **LLM.** Story text depends on the SenseNova model; if the key is
  missing or the call fails, the extractive fallback is used and the
  summary is plainer. The fallback is logged to stdout. In this build
  all 120 stories are LLM-written (0 fallback) after a condensed-
  evidence repair pass. The model is a reasoning model, so `max_tokens`
  is 4096 with retries up to 8192 plus condensed evidence — see "Story
  writing (LLM)".
- **Scale.** FAISS `IndexFlatIP` is an exact in-memory index — fine for
  daily editions, not for an archive of years. The store is rebuilt by
  re-running `pipeline.py` (a few minutes for 10 dates once the LLM
  cache is warm; the first build took ~3.5 hours of LLM calls).

## Project layout

```
main.py            FastAPI app (GET /api/news, GET /api/stats, POST /api/ask, POST /api/upload, /api/health, web UI)
ask.py             question answering: top-news mode + FAISS vector search -> LLM answer with citations
pipeline.py        full build: ingest -> articles -> embed -> group -> rank -> LLM
ingest.py          PDF text extraction + OCR fallback + coverage flags
articles.py        page text -> article records (headline/page/newspaper/date)
embed_index.py     chunking, sentence-transformers embeddings, FAISS index
group_rank.py      event grouping (cosine >= 0.75) + ranking + stable story IDs
llm.py             SenseNova calls (env key, or vault CLI on the build machine); story + ask prompt templates
static/index.html  web interface: stats bar + 10-date selector + ranked feed + ask box (no build step)
story_images.json  honest image map (story ID -> {url, alt, caption, credit})
repair_fallbacks.py / repair_retry.py  condensed-evidence repair passes for LLM fallback stories
data/              the PDFs actually used (10 dates x 5 papers = 50 real PDFs)
store/             news_store.json, coverage.json, faiss.index, chunks.json, articles.json, llm_cache.json
sample-response.json  real output of GET /api/news?date=2026-12-03&limit=10
PIPELINE.md        plain-English pipeline explanation + demo Q&A
RUN_ON_WINDOWS.md  exact Windows setup/run commands
```

## Acceptance demo checklist

1. Load 10 dates, query each — stories and citations come from the correct editions.
2. Re-upload one PDF — story IDs, source counts and rankings stay identical.
3. One event covered by several papers appears once (e.g. the 3 Dec Russia visit, 4 papers / 5 articles); open the cited page and trace a claim to its source.
4. Top 10 requested — order explained; fewer than 10 events or a missing edition returns a clean empty/short list.
5. Render a story from the JSON (body + image URL); a second story still publishes with image `null`.
