"""Generate realistic sample newspaper PDFs (reportlab, two-column).

Used for the four papers whose e-papers could not be downloaded as PDFs
(Dawn, The News, The Nation, Daily Times — their e-paper viewers are
image-based / bot-blocked). The Express Tribune pages are REAL e-paper
pages, OCR'd — see README.

Input: events.json next to this script:
  {"2026-12-01": {"dawn": [{"headline": ..., "body": ...}, ...], ...}, ...}
Headlines are printed in CAPS bold so the article splitter can find them,
exactly like a printed paper. Bodies are plain paragraphs.

Usage: python generate_samples.py events.json
"""
from __future__ import annotations

import json
import os
import sys

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, PageBreak,
                                PageTemplate, Paragraph, Spacer)

BASE = os.path.dirname(os.path.abspath(__file__))
PAPER_TITLES = {"dawn": "DAWN", "tribune": "The Express Tribune",
                "thenews": "The News International", "nation": "The Nation",
                "dailytimes": "Daily Times"}

HEAD = ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=12,
                      leading=14, spaceBefore=6, spaceAfter=3)
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12,
                      spaceAfter=4)
MAST = ParagraphStyle("mast", fontName="Helvetica-Bold", fontSize=20,
                      leading=22, alignment=1, spaceAfter=2)
DATE = ParagraphStyle("date", fontName="Helvetica", fontSize=9, leading=11,
                      alignment=1, spaceAfter=8)
CAP = ParagraphStyle("cap", fontName="Helvetica-Oblique", fontSize=8,
                     leading=10, spaceAfter=6)


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.drawCentredString(A4[0] / 2, 12 * mm, f"Page {doc.page}")
    canvas.restoreState()


def make_pdf(path: str, paper: str, date: str, articles: list[dict]) -> None:
    doc = BaseDocTemplate(path, pagesize=A4,
                          leftMargin=14 * mm, rightMargin=14 * mm,
                          topMargin=14 * mm, bottomMargin=16 * mm,
                          title=f"{PAPER_TITLES[paper]} — {date}")
    w, h = A4[0] - 28 * mm, A4[1] - 30 * mm
    col_w, gap = (w - 6 * mm) / 2, 6 * mm
    frame1 = Frame(14 * mm, 16 * mm, col_w, h, id="left")
    frame2 = Frame(14 * mm + col_w + gap, 16 * mm, col_w, h, id="right")
    doc.addPageTemplates([PageTemplate(id="two-col", frames=[frame1, frame2],
                                       onPage=_footer)])
    story = [Paragraph(PAPER_TITLES[paper], MAST),
             Paragraph(date, DATE)]
    for art in articles:
        story.append(Paragraph(art["headline"].upper(), HEAD))
        for para in art["body"].split("\n"):
            if para.strip():
                story.append(Paragraph(para.strip(), BODY))
        if art.get("caption"):
            story.append(Paragraph("Photo: " + art["caption"], CAP))
        story.append(Spacer(1, 4))
    doc.build(story)


if __name__ == "__main__":
    events = json.load(open(sys.argv[1], encoding="utf-8"))
    for date, papers in events.items():
        for paper, arts in papers.items():
            out = os.path.join(BASE, "data", date, f"{paper}.pdf")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            make_pdf(out, paper, date, arts)
            print(f"wrote {out} ({len(arts)} articles)")
