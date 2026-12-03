"""PDF ingestion: text extraction (with OCR fallback) + coverage flags.

For every PDF we record, per page, whether the text came from the embedded
text layer, from Tesseract OCR (scanned/image pages, which is how Pakistani
e-papers are published), or could not be read at all. Unreadable files and
missing editions are flagged in coverage.json so a publisher can see
incomplete coverage — the spec asks for exactly this.
"""
from __future__ import annotations

import json
import os

import pymupdf

try:
    import pytesseract
    from PIL import Image
    _OCR_AVAILABLE = True
except Exception:  # noqa: BLE001
    _OCR_AVAILABLE = False


def _page_text_or_ocr(page: "pymupdf.Page") -> tuple[str, str]:
    """Return (text, method) for one page: 'text', 'ocr' or 'unreadable'."""
    text = page.get_text("text").strip()
    if len(text) >= 50:
        return text, "text"
    if not _OCR_AVAILABLE:
        return text, "unreadable"
    try:
        pix = page.get_pixmap(dpi=200)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        # psm 4: one column of text of variable sizes — suits multi-column
        # newspaper pages better than the default single-block mode.
        ocr_text = pytesseract.image_to_string(img, config="--psm 4").strip()
    except Exception:  # noqa: BLE001
        return text, "unreadable"
    if len(ocr_text) >= 50:
        return ocr_text, "ocr"
    return text, "unreadable"


def _cache_path() -> str:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "store", "ocr_cache.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def _load_cache() -> dict:
    path = _cache_path()
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _save_cache(cache: dict) -> None:
    json.dump(cache, open(_cache_path(), "w", encoding="utf-8"))


def extract_pdf(pdf_path: str) -> dict:
    """Extract all pages of one PDF.

    Returns {"pages": [{"page": n, "text": str, "method": str}], "error": str|None}.
    OCR results are cached by (file hash, page) in store/ocr_cache.json so
    re-running the pipeline does not re-OCR unchanged pages.
    """
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as exc:  # noqa: BLE001
        return {"pages": [], "error": f"cannot open PDF: {exc}"}
    import hashlib
    file_hash = hashlib.sha1(open(pdf_path, "rb").read()).hexdigest()[:16]
    cache = _load_cache()
    pages = []
    dirty = False
    for i, page in enumerate(doc, start=1):
        key = f"{file_hash}|{i}"
        if key in cache:
            pages.append({"page": i, **cache[key]})
            continue
        text, method = _page_text_or_ocr(page)
        cache[key] = {"text": text, "method": method}
        dirty = True
        pages.append({"page": i, "text": text, "method": method})
    doc.close()
    if dirty:
        _save_cache(cache)
    return {"pages": pages, "error": None}


def load_editions(data_dir: str, papers: list[str],
                  dates: list[str]) -> tuple[dict, dict]:
    """Load every expected edition; flag the missing/unreadable ones.

    data_dir/<date>/<paper-slug>.pdf is the layout (e.g. data/2026-12-01/dawn.pdf).
    Returns (editions, coverage) where editions maps
    (date, paper) -> extract_pdf() output.
    """
    editions: dict = {}
    coverage = {"dates": {}, "missing": [], "unreadable": []}
    for date in dates:
        date_dir = os.path.join(data_dir, date)
        coverage["dates"][date] = {"processed": [], "missing": []}
        for paper in papers:
            path = os.path.join(date_dir, f"{paper}.pdf")
            if not os.path.exists(path):
                coverage["dates"][date]["missing"].append(paper)
                coverage["missing"].append(f"{date}/{paper}")
                continue
            result = extract_pdf(path)
            editions[(date, paper)] = result
            if result["error"]:
                coverage["unreadable"].append(
                    {"edition": f"{date}/{paper}", "error": result["error"]})
                continue
            bad = [p["page"] for p in result["pages"]
                   if p["method"] == "unreadable"]
            coverage["dates"][date]["processed"].append({
                "newspaper": paper,
                "pages": len(result["pages"]),
                "ocr_pages": sum(1 for p in result["pages"]
                                 if p["method"] == "ocr"),
                "unreadable_pages": bad,
            })
            if bad:
                coverage["unreadable"].append(
                    {"edition": f"{date}/{paper}", "pages": bad})
    return editions, coverage


if __name__ == "__main__":
    import sys
    data_dir = sys.argv[1] if len(sys.argv) > 1 else "data"
    papers = ["dawn", "tribune", "thenews", "nation", "dailytimes"]
    dates = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27",
             "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01",
             "2026-12-02", "2026-12-03"]
    editions, coverage = load_editions(data_dir, papers, dates)
    for (date, paper), result in sorted(editions.items()):
        n = len(result["pages"])
        methods = {}
        for p in result["pages"]:
            methods[p["method"]] = methods.get(p["method"], 0) + 1
        print(f"{date} {paper}: {n} pages {methods} "
              f"error={result['error']}")
    print(json.dumps(coverage, indent=2))
