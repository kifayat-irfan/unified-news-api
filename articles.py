"""Split extracted page text into articles.

Line-based heuristic (documented, explainable in the demo) — it works the
same for clean text PDFs and for OCR'd scanned pages, where paragraph
blank lines are unreliable:
  * Walk the page line by line.
  * A line starts a new article when it looks like a headline: short
    (< 120 chars) and either mostly UPPERCASE or title case without a
    full stop — the way newspaper headlines are printed.
  * A headline-like line directly after another headline (article still
    empty) is a wrapped headline, not a new article — it is appended.
  * Page furniture (masthead repeats, "Page N", section labels) and photo
    captions ("Photo: ...") are dropped or attached, never treated as
    articles of their own.

The web-paper PDFs are built from the fetched article text with the
headlines printed in caps, so this splits cleanly. For OCR'd real pages
the same rule applies, but OCR noise means segmentation is approximate —
noted as a limitation in the README.
"""
from __future__ import annotations

import hashlib
import re

FURNITURE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}|page\s+\d+|"
    r"(the express tribune|dawn|the news( international)?|the nation"
    r"|daily times)\b.*|tuesday|monday|wednesday|thursday|friday|saturday"
    r"|sunday|december\s+\d{1,2},?\s+2026|continued from page.*|"
    r"www\.\S+|epaper.*|rs ?\d+|jamadi.*|tribune\.com\.pk|.*\|.*)$",
    re.IGNORECASE)
CAPTION = re.compile(r"^(photo|picture|image|caption)\s*[:\-]", re.IGNORECASE)
BYLINE = re.compile(r"@|our correspondent|news desk", re.IGNORECASE)
MIN_TEXT_LEN = 250  # drop OCR fragments / ad scraps shorter than this


def _headline_is_real(headline: str) -> bool:
    """Reject OCR garbage headlines (symbols, too few real words)."""
    if "|" in headline:
        return False
    if not headline or not headline[0].isalnum():
        return False  # OCR noise starts with =, «, ", etc.
    if not headline[-1].isalnum():
        return False  # a finished headline ends on a word, not , & ! etc.
    # date tables / ad blocks are mostly digits ("19-12-2026 ... 25-03-2027")
    digits = sum(1 for ch in headline if ch.isdigit())
    if digits / max(len(headline), 1) > 0.20:
        return False
    words = [w for w in headline.split() if w.isalpha() and len(w) > 1]
    if len(words) < 3:
        return False
    # table headers repeat the same words ("Dates Locations Province ...")
    if len(set(words)) / len(words) < 0.6:
        return False
    # OCR shreds are mostly 2-3 letter fragments ("BEARS Ph MR KIRCEE Pa Ek")
    # — real headlines stay under ~45% short words.
    short = sum(1 for w in words if len(w) <= 3)
    if short / len(words) > 0.45:
        return False
    junk = sum(1 for ch in headline if not (ch.isalnum() or ch.isspace()))
    return junk / max(len(headline), 1) <= 0.3


def _clean_words(line: str) -> list[str]:
    return [w.strip(".,;:!?()\"'") for w in line.split()]


def _is_headline(line: str) -> bool:
    """A headline line: short (< 120 chars), no full stop, and mostly
    UPPERCASE. Real headlines in these PDFs are printed in caps (the
    reportlab editions upper-case them; printed papers print them in
    caps), while body lines are sentence case — a title-case body line
    ("Muhammad Sarfraz Dogar and Justice Muhammad Asif", "He said NAB
    was required to obtain relevant evidence from") must NOT split an
    article. OCR can lowercase a letter or two, so 60% caps is the bar,
    not 100%."""
    line = line.strip()
    if not line or len(line) > 120:
        return False
    # A wrapped headline may end with a comma; a finished sentence ends
    # with a full stop and is body text.
    if line.endswith("."):
        return False
    words = _clean_words(line)
    if len(words) < 2 or len(words) > 14:
        return False
    alpha = [w for w in words if w.isalpha()]
    if not alpha:
        return False
    upper = sum(1 for w in alpha if w.isupper()) / len(alpha)
    return upper >= 0.6


def _mostly_upper(line: str) -> bool:
    """True when a line is (nearly) all capitals — a wrapped headline."""
    alpha = [w for w in _clean_words(line) if w.isalpha()]
    if not alpha:
        return False
    return sum(1 for w in alpha if w.isupper()) / len(alpha) >= 0.6


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def article_id(newspaper: str, date: str, headline: str, page: int) -> str:
    key = f"{newspaper}|{date}|{_norm(headline)}|{page}"
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def split_articles(pages: list[dict], newspaper: str,
                   edition_date: str) -> list[dict]:
    """Turn extracted pages into article records.

    Two modes, chosen by text quality (the pages carry a "method"):
    * Clean text (embedded text layer): `current` is carried ACROSS
      pages — a real article's headline can sit at the bottom of one
      page with its body on the next, and dropping the in-progress
      article at each page boundary would lose both the head
      (headline, no body yet) and the tail (body, no headline).
    * OCR text (scanned pages): the in-progress article is reset at
      each page boundary. OCR interleaves columns and garbles
      mastheads, so caps-like lines abound; carrying across pages
      lets one page's junk accumulate into the next page's articles.
      The article keeps the page its headline was found on, which is
      the page a citation should point to.
    """
    articles: list[dict] = []
    ocr_only = bool(pages) and all(p.get("method") == "ocr"
                                   for p in pages)
    current = None  # {"headline", "text", "headline_ok", "page"}
    for page in pages:
        text = page["text"]
        page_no = page["page"]
        if ocr_only:
            current = None  # OCR pages are segmented independently
        lines = [ln.strip() for ln in text.split("\n")]
        for line in lines:
            if not line:
                continue
            if FURNITURE.match(line) or BYLINE.search(line):
                continue  # page furniture / byline, not content
            if CAPTION.match(line):
                if current is not None:
                    current["text"] += " " + line
                continue
            if _is_headline(line):
                if current is not None and len(current["text"]) > 80:
                    # Close the previous article — but only if it ever got
                    # a real headline. A block that started with a body
                    # line (headline_ok False) is the tail of an article
                    # continued from another page: drop it, its head was
                    # captured on the earlier page.
                    if current["headline_ok"]:
                        articles.append({"headline": current["headline"],
                                         "page": current["page"],
                                         "text": current["text"]})
                    current = {"headline": line, "text": "",
                               "headline_ok": True, "page": page_no}
                elif current is not None and current["headline_ok"] \
                        and _mostly_upper(line):
                    # wrapped headline: second line belongs to the headline
                    current["headline"] += " " + line
                elif current is not None and not current["headline_ok"]:
                    # headline was provisional (a stray body line): replace it
                    current["headline"] = line
                    current["headline_ok"] = True
                    current["page"] = page_no
                elif current is None:
                    current = {"headline": line, "text": "",
                               "headline_ok": True, "page": page_no}
                else:
                    # headline-like line right after a fresh headline:
                    # a dateline / first body line, not a new article
                    current["text"] += " " + line
                continue
            if current is None:
                current = {"headline": line[:80], "page": page_no,
                           "text": line, "headline_ok": False}
            elif current["text"] == "" and current["headline_ok"] \
                    and len(line.split()) == 1 and line.isupper() \
                    and len(line) > 2:
                # wrapped headline tail ("WORKERS" on the next line)
                current["headline"] += " " + line
            else:
                current["text"] += " " + line
        if ocr_only and current is not None \
                and len(current["text"]) > 80 and current["headline_ok"]:
            # OCR mode: close the page's last article here — the next
            # page starts fresh (see the reset at the top of the loop).
            articles.append({"headline": current["headline"],
                             "page": current["page"],
                             "text": current["text"]})
            current = None
    if current is not None and len(current["text"]) > 80 \
            and current["headline_ok"]:
        articles.append({"headline": current["headline"],
                         "page": current["page"], "text": current["text"]})
    out, seen = [], set()
    for art in articles:
        if len(art["text"]) < MIN_TEXT_LEN:
            continue  # OCR fragment / ad scrap, not a real article
        if not _headline_is_real(art["headline"]):
            continue  # garbled OCR headline
        aid = article_id(newspaper, edition_date, art["headline"], art["page"])
        if aid in seen:  # same article seen twice in one edition: keep one
            continue
        seen.add(aid)
        out.append({
            "id": aid,
            "newspaper": newspaper,
            "editionDate": edition_date,
            "headline": art["headline"],
            "pdfPage": art["page"],
            "text": re.sub(r"\s+", " ", art["text"]).strip(),
        })
    return out
