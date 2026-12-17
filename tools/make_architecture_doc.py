#!/usr/bin/env python3
"""Write the ACR chatbot v2 architecture overview as a Word file (for external reviewers).

  uv run --with pyyaml --with python-docx python -I tools/make_architecture_doc.py \
      --kb ~/acr-chatbot/knowledge --out "ACR Chatbot - Architecture.docx"

Counts are read from the knowledge bundle; everything else mirrors the deployed n8n
workflow (workflows/C-v2-chat-okf.json). No secrets, credential ids or bank details.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from docx import Document
from docx.shared import Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_review_doc import GREY, add_inline, shade  # noqa: E402


def table(doc, rows: list[list[str]]) -> None:
    t = doc.add_table(rows=len(rows), cols=len(rows[0])); t.style = "Table Grid"
    for r, cells in enumerate(rows):
        for c, txt in enumerate(cells):
            p = t.cell(r, c).paragraphs[0]; add_inline(p, txt)
            if r == 0:
                for run in p.runs: run.bold = True
                shade(t.cell(r, c), "EDEDED")
    doc.add_paragraph()


def bullets(doc, items: list[str], style: str = "List Bullet") -> None:
    for s in items:
        add_inline(doc.add_paragraph(style=style), s)


def counts(kb: Path) -> dict:
    concepts = [p for p in (kb / "concepts").glob("*.md") if p.name != "index.md"]
    approved = sum("\nverified: true" in p.read_text(encoding="utf-8") for p in concepts)
    sources = sum(1 for _ in (kb / "sources").rglob("*.md"))
    faq_q = sum(p.read_text(encoding="utf-8").count("\n## ") for p in (kb / "faq").glob("*.md"))
    return {"concepts": len(concepts), "approved": approved, "sources": sources,
            "faq_files": sum(p.name != "index.md" for p in (kb / "faq").glob("*.md")), "faq_q": faq_q}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", type=Path, default=Path.home() / "acr-chatbot/knowledge")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    n = counts(a.kb)

    doc = Document()
    st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10.5)
    doc.add_heading("ACR Website Chatbot — Architecture", 0)
    p = doc.add_paragraph()
    p.add_run(f"IIT Bombay Development & Relations Foundation · {dt.date.today():%d %B %Y} · "
              "version 2 (in UAT)").italic = True

    doc.add_heading("1. Purpose", 1)
    doc.add_paragraph(
        "A chat assistant on acr.iitbombay.org that answers alumni, donors, CSR partners, "
        "students' families and well-wishers about giving, alumni programmes, reunions, events, "
        "awards, recognition and the ACR office. It must answer only from ACR's own content, "
        "never invent contacts, links or amounts, and hand off to the team when it cannot help.")

    doc.add_heading("2. Design in one paragraph", 1)
    add_inline(doc.add_paragraph(),
        "Version 1 used classic RAG: pages were chunked, embedded and searched in pgvector. "
        "Version 2 (current) **drops chunking and embeddings**. The site and the team's FAQ are "
        "compiled into a folder of Markdown files in the Open Knowledge Format (Karpathy's "
        "\"LLM wiki\" pattern). Every turn, the model gets **all FAQ answers plus an index** in its "
        "prompt (~32K tokens). For anything else it uses tools: a **lexical search (SQLite FTS5 / "
        "BM25)** only to decide which pages to open, then it **reads whole pages**. Whole-page "
        "reading avoids answers stitched together from partial chunks, which caused v1's incomplete "
        "answers.")

    doc.add_heading("3. Request flow (one chat turn)", 1)
    table(doc, [
        ["#", "Step", "What it does", "Tech"],
        ["1", "Widget", "WordPress chat widget posts the message and a per-visitor session id via the WordPress server (the webhook token stays server-side).", "BravesChat plugin"],
        ["2", "Input checks", "1–1000 characters, session id present.", "n8n"],
        ["3", "Rate limit", "Max 20 messages per session per 10 minutes.", "n8n + Postgres"],
        ["4", "Sensitive-data check", "Pattern match (no LLM) for card numbers, PAN, Aadhaar, IBAN, passport, SSN → a fixed warning; the message never reaches the model.", "n8n Guardrails"],
        ["5", "Guardrails", "Jailbreak and NSFW classification (threshold 0.8) → polite block.", "Gemini 3.5 Flash-Lite"],
        ["6", "Knowledge context", "Fetches the prompt prefix: approved topic index + every FAQ answer. Identical until the bundle changes, so it is cacheable.", "Knowledge service"],
        ["7", "Agent", "Answers with the system prompt rules; up to 6 iterations, told to use at most 3 tool calls; remembers the last 6 exchanges of the session.", "gpt-6-luna (OpenRouter), n8n AI Agent, Postgres memory"],
        ["8", "Fallback", "If the agent errors or hits its step limit, a tool-less call answers from the prompt knowledge instead of failing.", "gpt-6-luna"],
        ["9", "Answer check", "Removes any link or email not on the ACR allow-list or not present in the knowledge, and any phone number not in the knowledge or this turn's tool results.", "Knowledge service"],
        ["10", "Reply + log", "Returns the answer; logs question, answer, outcome, pages read, tool calls, latency, model and knowledge version.", "n8n + Postgres"],
    ])
    doc.add_heading("Agent tools", 2)
    bullets(doc, [
        "**search_knowledge**: BM25 search, returns up to 8 pages (path, title, snippet, date).",
        "**read_page**: reads a whole page; long documents are paged with an offset.",
        "**browse_folder**: lists a folder, e.g. all award recipients or all events.",
        "**find_donors**: exact filter and count over the Donor Wall (batch years, department, "
        "degree, circle, name). The model never counts donors itself.",
        "**Escalate to ACR Team**: after collecting the visitor's name, email and phone, emails "
        "the question and a conversation summary to the ACR office.",
    ])

    doc.add_heading("4. Knowledge", 1)
    doc.add_paragraph("Three layers. When two disagree, the higher layer wins; between website "
                      "pages, the newer one wins.")
    table(doc, [
        ["Layer", "Written by", "Size now", "Served to the bot"],
        ["FAQ", "ACR team (FAQ sheet)", f"~{n['faq_q']} answers in {n['faq_files']} categories", "Always, in the prompt"],
        ["Topic pages", "AI-drafted from site + FAQ, then approved by the team", f"{n['concepts']} drafted, {n['approved']} approved", "Only after approval"],
        ["Website pages", "WordPress, one file per item (pages, news, awards, events, PDFs, donor rosters …)", f"~{n['sources']:,} files", "Via search + read"],
    ])
    bullets(doc, [
        "Each file is Markdown with a small YAML header (type, title, url, modified date, sources, verified, status).",
        "**Sync**: every 6 hours, pages changed in WordPress are re-fetched, converted to Markdown "
        "and overwrite their file; nightly, unpublished pages are removed. No re-embedding. Safety "
        "brakes: a deletion run is refused if WordPress returns under 50% of the expected pages; a "
        "Donor Wall rebuild is refused if it shrinks below 80%.",
        "Topic pages built from a changed page are marked stale for re-review.",
        "The bundle is a git repository on the server, so every change can be traced and rolled back.",
    ])

    doc.add_heading("5. Hosting and models", 1)
    table(doc, [
        ["Component", "Where"],
        ["Orchestration", "Self-hosted n8n (ACR server)"],
        ["Knowledge service", "FastAPI container next to n8n, not exposed to the internet"],
        ["Chat memory + logs", "Postgres on the same server"],
        ["Answer model", "openai/gpt-6-luna via OpenRouter (low reasoning)"],
        ["Guardrail model", "google/gemini-3.5-flash-lite via OpenRouter"],
    ])
    bullets(doc, [
        "Measured cost: ~US$0.0035 per answer-model call with the full prompt (bake-off, Nov 2026); "
        "a turn with tool calls costs a few such calls.",
        "Measured latency: ~4 s for FAQ answers, ~8 s when pages must be read.",
        "OpenRouter account set to deny providers that train on or retain data.",
    ])

    doc.add_heading("6. Evaluation so far", 1)
    bullets(doc, [
        "Automated run (20 Nov 2026, 866 cases): every FAQ question ×3, the alternative phrasing of "
        "each, 22 adversarial prompts (jailbreaks, prompt extraction, link spoofing, PII bait, "
        "off-topic), Donor Wall counts.",
        "Judge: a separate LLM workflow grades each answer against the FAQ answer, given the "
        "same-category FAQ and the list of verified links.",
        "Results: FAQ 96.7% pass (0.6% fail), alternative phrasings 88.6%, adversarial 21/22, "
        "94.3% of FAQ questions passed all three runs. Fixes from the failures were re-tested "
        "(49/67 then passed; 97/100 regression sample).",
        "Gap: the set is built from the FAQ, so it under-tests questions the FAQ doesn't cover "
        "and multi-topic questions (the kind that produced last week's incomplete answer).",
    ])

    doc.add_heading("7. Next steps (from our 10 Dec discussion)", 1)
    bullets(doc, [
        "**Synthetic benchmark**: a strong model studies the website, ACR's mission and likely "
        "visitor types, and writes ~200 questions, each with a rubric (must contain / must not "
        "contain). Run against the bot and graded by the judge.",
        "**Internal feedback button** (UAT only): \"Not a good answer\" plus an optional note. "
        "Each flagged answer is logged and added to the evaluation set.",
        "Team approval of the 52 topic pages, and resolving FAQ-vs-website conflicts (e.g. "
        "recurring-gift minimum, alumni count).",
    ], "List Number")

    doc.add_heading("8. Known limitations", 1)
    bullets(doc, [
        "Lexical search depends on wording. Mitigated by the full FAQ in the prompt, typo handling "
        "in the prompt, and whole-page reads, but synonyms the site never uses can miss.",
        "Answers are only as current as the last sync (≤ 6 h) and as correct as the FAQ sheet.",
        "Topic pages are not served until approved, so cross-page synthesis currently relies on the agent.",
    ])

    r = doc.add_paragraph().add_run("Prepared with Claude from the deployed configuration.")
    r.italic = True; r.font.color.rgb = GREY
    a.out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(a.out)
    print(f"wrote {a.out}", n)


if __name__ == "__main__":
    main()
