"""LLM access for the Unified News API.

One function owns every LLM call: ``generate_story``. It turns retrieved
evidence (article text from ONE date) into a headline, summary and body.

How the key is used (never hard-coded, never logged):
  1. On the user's own PC the key comes from the SENSENOVA_API_KEY
     environment variable (loaded from .env) and is sent straight to
     https://token.sensenova.ai/v1/chat/completions.
  2. On this build machine the stored vault credential is used through the
     provided CLI (subprocess), which handles auth itself.

If every LLM path fails, ``generate_story`` falls back to an extractive
summary (first sentences of the evidence) so the demo never blocks.
The fallback is marked in the returned dict under ``llm_used``.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request

SENSENOVA_URL = "https://token.sensenova.ai/v1/chat/completions"
DEFAULT_MODEL = "sensenova-6.8-flash-lite"
CLI_PATH = os.path.expanduser(
    "~/workspace/custom-connectors/custom.legacy-sensenova/bin/sensenova_chat.py")
CLI_PYTHONPATH = "/opt/muse/skills/custom-connector-setup/bin"

# Bracketed story-ID citations as the model used to emit them, e.g.
# [2026-12-02-openai-models-solve-uks-toughest-343779].
_STORY_ID_RE = re.compile(r"\[\d{4}-\d{2}-\d{2}-[a-z0-9-]+\]")


def _extract_json(text: str) -> dict:
    """Parse the model reply; tolerate markdown fences around the JSON."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    return json.loads(text)


def _call_via_cli(prompt: str, model: str, timeout: int = 120,
                  max_tokens: int = 4096, json_mode: bool = True):
    """Call SenseNova through the vault-backed CLI (build machine only)."""
    req = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        # 4096, not 1024: this model is a *reasoning* model — it spends
        # ~900 tokens "thinking" before it writes anything. With
        # max_tokens=1024 it used the whole budget on reasoning and
        # returned NO content (finish_reason "length"). 4096 leaves room
        # for the story itself.
        "max_tokens": max_tokens,
        "timeout": timeout,
    }
    env = dict(os.environ, PYTHONPATH=CLI_PYTHONPATH)
    proc = subprocess.run(
        [sys.executable, CLI_PATH], input=json.dumps(req),
        capture_output=True, text=True, timeout=timeout + 30, env=env)
    body = json.loads(proc.stdout)
    if proc.returncode != 0:
        raise RuntimeError(f"LLM CLI failed: {body}")
    content = body["choices"][0]["message"].get("content") or ""
    if not content.strip():
        raise RuntimeError("LLM returned no content (reasoning-only reply)")
    return _extract_json(content) if json_mode else content


def _call_via_http(prompt: str, model: str, timeout: int = 120,
                   max_tokens: int = 4096, json_mode: bool = True):
    """Call SenseNova directly with the key from the environment."""
    key = os.environ.get("SENSENOVA_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SENSENOVA_API_KEY is not set")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        # 4096: reasoning model — see the note in _call_via_cli.
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        SENSENOVA_URL, data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        body = json.load(resp)
    content = body["choices"][0]["message"].get("content") or ""
    if not content.strip():
        raise RuntimeError("LLM returned no content (reasoning-only reply)")
    return _extract_json(content) if json_mode else content


def _fallback(evidence: str, headline_hint: str) -> dict:
    """Extractive fallback: first sentences of the evidence, no invention."""
    sentences = [s.strip() for s in evidence.replace("\n", " ").split(". ")
                 if len(s.strip()) > 20]
    summary = (sentences[0] + ".") if sentences else headline_hint
    body = ". ".join(sentences[:3])
    if body and not body.endswith("."):
        body += "."
    return {"headline": headline_hint, "summary": summary,
            "body": body or summary, "llm_used": False}


def _condense(evidence: str, chars_per_block: int = 300) -> str:
    """Shorten multi-article evidence: headline + first N chars per block.

    The evidence is blocks of "[newspaper, page N] headline\\nbody"
    separated by blank lines. Long multi-source evidence makes the
    reasoning model exhaust its token budget on thinking and return no
    content; condensed evidence (headline + lead of each article) lets
    the same model write the story — verified on the 3 Dec 2026 Russia
    visit (5 sources): full evidence failed 3 times, condensed evidence
    wrote cleanly at 8192 tokens.
    """
    blocks = [b for b in evidence.split("\n\n") if b.strip()]
    return "\n\n".join(b[:chars_per_block] for b in blocks)


def generate_story(evidence: str, headline_hint: str,
                   date: str, model: str | None = None) -> dict:
    """Write one story from retrieved evidence for a single date.

    The prompt forbids inventing facts: every claim must come from the
    evidence, conflicting accounts must be attributed to their newspaper.
    """
    model = model or os.environ.get("SENSENOVA_MODEL", DEFAULT_MODEL)
    # Retries: the model's reasoning length varies run to run even at
    # temperature 0 — the same prompt can return no content once and a
    # full story the next time. So retry the FULL evidence first (with a
    # bigger token budget), then halved evidence, then condensed evidence
    # (headline + lead per article). The extractive fallback is the last
    # resort, so the demo never blocks.
    attempts = ((evidence, 4096), (evidence, 8192),
                (evidence[: len(evidence) // 2], 8192),
                (_condense(evidence), 8192))
    for attempt, (ev, max_tokens) in enumerate(attempts):
        try:
            prompt = (
                "You are a news editor. Using ONLY the evidence below, write one "
                "news story. Reply with a JSON object with exactly these keys: "
                '"headline" (original, short), "summary" (one or two sentences), '
                '"body" (a complete article, 4-8 sentences).\n\n'
                "Rules:\n"
                "- Every factual claim must come from the evidence. Do NOT add "
                "facts, numbers, names or dates that are not in the evidence.\n"
                "- If newspapers disagree, attribute each account, e.g. "
                "'Dawn reports X, while The News says Y'.\n"
                "- If a detail is missing, leave it out — do not guess.\n"
                "- The reader must understand the story without opening a PDF.\n\n"
                f"Date: {date}\nEvidence:\n{ev}"
            )
            if os.environ.get("SENSENOVA_API_KEY"):
                out = _call_via_http(prompt, model, max_tokens=max_tokens)
            elif os.path.exists(CLI_PATH):
                out = _call_via_cli(prompt, model, max_tokens=max_tokens)
            else:
                raise RuntimeError("no LLM route available")
            out["llm_used"] = True
            return out
        except Exception as exc:  # noqa: BLE001
            print(f"[llm] LLM call failed ({exc}); "
                  f"{'retrying' if attempt < len(attempts) - 1 else 'using extractive fallback'}.")
    return _fallback(evidence, headline_hint)


# --- Question answering (POST /api/ask) -------------------------------------
# A second prompt template, kept next to the story prompt above so both are
# easy to show and explain in the demo.
ASK_PROMPT_TEMPLATE = (
    "You are a news assistant. Answer the question using ONLY the evidence "
    "below. Reply in English, in short structured Markdown. If the user asks "
    "for a specific format — for example a table, a numbered list, or only "
    "headlines — use exactly that format instead of the default below (a "
    "Markdown table must have one row per story, including every story "
    "asked for, no rows dropped). Otherwise start with a 1-2 sentence "
    "summary paragraph, then 2-4 bullet points (each starting with '- ') "
    "with the key facts. Answer directly and briefly — do not think at "
    "length. Do NOT include story IDs, bracketed codes or reference "
    "numbers in your answer — the sources are listed separately below the "
    "answer. If the evidence does not contain the answer, say so plainly — "
    "do not guess. For a 'top news' question, the evidence already "
    "contains the top-ranked stories, so summarize the most important "
    "ones — do not refuse to rank them and do not say no single story can "
    "be identified.\n\n"
    "Dates covered: {dates}\n{history}Question: {question}\n\nEvidence:\n{evidence}"
)


def _strip_story_ids(text: str) -> str:
    """Remove bracketed story-ID citations from an answer.

    The Sources list under the answer already carries the citations, so
    raw IDs like [2026-12-02-openai-models-solve-uks-toughest-343779] in
    the prose only clutter the demo. Tidy the space left behind.
    """
    text = _STORY_ID_RE.sub("", text)
    text = text.replace(" .", ".").replace(" ,", ",")
    lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip()
             for ln in text.split("\n")]
    return "\n".join(lines).strip()


def _clean_fallback(evidence: str) -> str:
    """Turn the first evidence block into a readable extractive answer.

    The raw block is OCR text with a bracketed source label in front
    ("[Newspaper, YYYY-MM-DD, page N]" or "[storyId | Newspaper, ...]").
    Pull the label out as a clean citation line, collapse the line breaks
    and stray spaces, and keep the most coherent sentences — so the
    fallback reads like an answer, not a raw OCR dump.
    """
    if not evidence.strip():
        return "I could not find anything about that in the loaded editions."
    block = evidence.split("\n\n")[0].strip()
    citation = ""
    if block.startswith("["):
        end = block.find("]")
        if end > 0:
            label = block[1:end]
            block = block[end + 1:].strip()
            if " | " in label:
                label = label.split(" | ", 1)[1]
            # A real citation has commas ("Newspaper, YYYY-MM-DD, page N");
            # a bare story ID has none, so it is never used as a citation.
            if ", " in label and any(str(y) in label for y in range(2020, 2031)):
                citation = label
    text = " ".join(block.split())
    sentences = [s.strip() for s in text.split(". ") if len(s.strip()) > 25]

    def _prose(s: str) -> bool:
        letters = sum(c.isalpha() or c.isspace() for c in s)
        return letters / max(len(s), 1) > 0.75

    sentences = [s for s in sentences if _prose(s)]
    body = ". ".join(sentences[:3])
    if body and not body.endswith("."):
        body += "."
    if not body:
        body = text[:500].strip()
    if citation:
        return f"**Source:** {citation}\n\n{body}"
    return body


def answer_question(evidence: str, question: str, dates: str,
                    model: str | None = None,
                    history: list | None = None) -> dict:
    """Answer one question from retrieved evidence (the /api/ask path).

    Returns {"answer": str, "llm_used": bool}. Falls back to the most
    relevant evidence excerpt when the LLM is unavailable, so the demo
    never blocks. `history` is the recent conversation (list of
    {"question", "answer"} dicts) — only the last 3 turns, truncated,
    so the model can resolve follow-ups ("more about it", "in a table")
    without the long-evidence reasoning timeouts.
    """
    model = model or os.environ.get("SENSENOVA_MODEL", DEFAULT_MODEL)
    history_block = ""
    if history:
        turns = []
        for turn in list(history)[-3:]:
            q = str(turn.get("question", ""))[:200].strip()
            a = str(turn.get("answer", ""))[:500].strip()
            if q:
                turns.append(f"Q: {q}\nA: {a}")
        if turns:
            history_block = (
                "Previous conversation (for context only — use it to "
                "understand references like 'that', 'more about it', or "
                "'in a table'; answer the NEW question from the evidence, "
                "do not repeat old answers):\n" + "\n\n".join(turns) + "\n\n")
    # Attempt ladder. Search answers were flaky: this is a reasoning model
    # and it sometimes spends its whole token budget thinking on long
    # evidence and returns no content, while a 16k-token reply can exceed
    # the 120s read timeout — so the demo sat "Thinking…" for ~6 minutes
    # (full 8192 reasoning-only, then full 16384 read-timeout, then
    # condensed). Now: condensed evidence FIRST (short evidence = short
    # reasoning, fastest and most reliable), then the full evidence once
    # with a big budget. Each attempt has its own short timeout so a hung
    # call fails fast. Two failed attempts fall back to the extractive
    # answer — worst case about 3 minutes, not 6.
    attempts = ((_condense(evidence, 400), 8192, 75),
                (evidence, 16384, 90))
    for attempt, (ev, max_tokens, timeout) in enumerate(attempts):
        try:
            prompt = ASK_PROMPT_TEMPLATE.format(
                dates=dates, question=question, evidence=ev,
                history=history_block)
            if os.environ.get("SENSENOVA_API_KEY"):
                text = _call_via_http(prompt, model, timeout=timeout,
                                      max_tokens=max_tokens, json_mode=False)
            elif os.path.exists(CLI_PATH):
                text = _call_via_cli(prompt, model, timeout=timeout,
                                     max_tokens=max_tokens, json_mode=False)
            else:
                raise RuntimeError("no LLM route available")
            if text.strip():
                # The vault CLI forces JSON-object mode, so the model
                # answers as a JSON object — take its text value(s).
                cleaned = text.strip()
                if cleaned.startswith("{"):
                    try:
                        parsed = json.loads(cleaned)
                        if isinstance(parsed, dict):
                            vals: list[str] = []
                            for v in parsed.values():
                                if isinstance(v, str) and v.strip():
                                    vals.append(v)
                                elif isinstance(v, list):
                                    vals += [x for x in v
                                             if isinstance(x, str) and x.strip()]
                            if vals:
                                cleaned = "\n".join(vals)
                    except Exception:  # noqa: BLE001
                        pass
                return {"answer": _strip_story_ids(cleaned.strip()),
                        "llm_used": True}
        except Exception as exc:  # noqa: BLE001
            print(f"[llm] ask failed ({exc}); "
                  f"{'retrying' if attempt < len(attempts) - 1 else 'using evidence fallback'}.")
    return {"answer": _strip_story_ids(_clean_fallback(evidence)),
            "llm_used": False}
