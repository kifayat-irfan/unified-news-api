# Run on Windows — exact commands

## 1. Install Python 3.11 or newer
https://www.python.org/downloads/ — tick **"Add python.exe to PATH"**
during setup. Check: `python --version`.

## 2. Install Tesseract (for scanned e-paper pages)
Download the installer from
https://github.com/UB-Mannheim/tesseract/wiki (e.g.
`tesseract-ocr-w64-setup-5.3.4.exe`), install it, and add
`C:\Program Files\Tesseract-OCR` to PATH. Check:

```bat
tesseract --version
```

## 3. Unzip the project and open a terminal in its folder

```bat
cd now-software-unified-news-api
```

## 4. Create a virtual environment and install the packages

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

This downloads torch and the embedding model (~2.5 GB) — on a slow
connection it can take 20–30 minutes. Run it the night before the demo.

## 5. Put your SenseNova key in `.env`

```bat
copy .env.example .env
notepad .env
```

Replace the empty value with your own key:

```
SENSENOVA_API_KEY=paste-your-key-here
SENSENOVA_MODEL=sensenova-6.8-flash-lite
```

Never share or commit `.env`.

## 6. Load the PDFs and build the news store

PDFs go in `data\<date>\<paper>.pdf`, e.g. `data\2026-12-03\dawn.pdf`.
The project already ships with the PDFs used for the demo — 50 real PDFs
(10 dates, 24 Nov – 3 Dec 2026, 5 papers each; Tribune e-paper pages +
the other four papers' real web articles as PDFs). To rebuild:

```bat
python pipeline.py
```

With the LLM cache warm this takes a few minutes (embeddings + the
newly-promoted stories only). A cold build takes ~3.5 hours of LLM calls
(120 stories), so run it the night before the demo. Output:
`store\news_store.json` and `store\coverage.json`.

## 7. Start the API

```bat
uvicorn main:app --reload
```

Open in a browser:

```
http://127.0.0.1:8000/
http://127.0.0.1:8000/api/news?date=2026-12-03
http://127.0.0.1:8000/api/news?date=2026-12-03&limit=10
http://127.0.0.1:8000/api/stats
http://127.0.0.1:8000/api/health
```

## 8. Re-upload demo (acceptance point 2)

In PowerShell:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/api/upload?date=2026-12-03&newspaper=tribune" -F "file=@data\2026-12-03\tribune.pdf"
```

The response shows `ids_unchanged: true` — the same PDF produces the
same story IDs, source counts and rankings.

## If something fails

- `tesseract is not recognized` — Tesseract is not on PATH; re-check step 2.
- `SENSENOVA_API_KEY is not set` — `.env` is missing or empty; the LLM
  falls back to extractive summaries and the API still works.
- `pip install` is slow — that is the torch download; let it finish.
- Port 8000 busy — run `uvicorn main:app --port 8001` instead.
