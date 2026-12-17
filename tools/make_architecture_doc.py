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
import json
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Inches, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_review_doc import GREY, add_inline, shade  # noqa: E402
from architecture_diagrams import render  # noqa: E402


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


def new_section(doc, landscape: bool) -> None:
    sec = doc.add_section(WD_SECTION.NEW_PAGE)
    w, h = sorted((sec.page_width, sec.page_height))
    sec.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
    sec.page_width, sec.page_height = (h, w) if landscape else (w, h)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(1.6) if landscape else Inches(1))


def figure(doc, img: Path, caption: str, width) -> None:
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(str(img), width=width)
    c = doc.add_paragraph(); c.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = c.add_run(caption); r.italic = True; r.font.size = Pt(9); r.font.color.rgb = GREY


def diagrams(doc, img: dict[str, Path]) -> None:
    new_section(doc, landscape=True)
    doc.add_heading("3. Architecture diagrams", 1)
    doc.add_paragraph(
        "Four views, from the whole system down to the details. Editable sources and full-size "
        "SVG/PNG copies are in the project repository (docs/architecture/).")
    table(doc, [
        ["What an architecture diagram usually shows", "Where it is here"],
        ["Users and other actors", "Figure 1 (top row): visitors, ACR team, maintainer"],
        ["Front end and the public entry point", "Figure 1: BravesChat widget → n8n webhook (the only public door)"],
        ["Core components and what each is responsible for", "Figure 1: n8n workflows, knowledge service; Figure 2: each step of a turn"],
        ["Data stores and what they hold", "Figure 1: Postgres, knowledge bundle, search index; Figure 3: the three knowledge layers"],
        ["External / third-party services", "Figure 1: OpenRouter models, Microsoft 365 Outlook, WordPress"],
        ["Data flows, their direction and order", "Numbered arrows 1–6 in Figure 1; top-to-bottom flow in Figure 2"],
        ["Trust and network boundaries (hosting / deployment)", "Figure 1 boxes: internet, WordPress, ACR server (bold), third parties, laptop"],
        ["Security controls", "Figure 2: input checks, rate limit, sensitive-data check, guardrails, answer check"],
        ["Background jobs and data pipelines", "Figure 3: 6-hourly sync, nightly reconcile, FAQ load, topic-page approval"],
        ["Failure handling", "Figure 2: fixed replies, fallback answer; Figure 3: safety brakes and alerts"],
        ["Monitoring, evaluation and feedback loops", "Figure 4; chat_logs in Figure 1"],
        ["Legend, version and date", "Legend beside Figure 1; date on the title page"],
    ])

    doc.add_page_break()
    t = doc.add_table(rows=1, cols=2)
    figcell, legcell = t.rows[0].cells
    figcell.width, legcell.width = Inches(7.8), Inches(1.9)
    figcell.paragraphs[0].add_run().add_picture(str(img["1-overall"]), width=Inches(7.65))
    legcell.paragraphs[0].add_run().add_picture(str(img["0-legend"]), width=Inches(1.8))
    key = legcell.add_paragraph()
    key.add_run("Live request\n").bold = True
    key.add_run("1 Visitor asks in the widget.\n2 WordPress forwards it to n8n with a secret header.\n"
                "3 n8n reads knowledge and checks the answer via the knowledge service.\n"
                "4 Guardrail and answer models via OpenRouter.\n5 Memory, rate limit and log in Postgres.\n"
                "6 Optional hand-off email to the ACR office.")
    for r in key.runs: r.font.size = Pt(7.5)
    c = doc.add_paragraph(); c.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = c.add_run("Figure 1. Overall architecture: components, data stores, external services and "
                  "trust boundaries."); r.italic = True; r.font.size = Pt(9); r.font.color.rgb = GREY
    bullets(doc, [
        "**Public surface**: only the n8n webhooks (chat, feedback) accept internet traffic, and the "
        "chat webhook needs a token that only the WordPress server holds. The knowledge service "
        "listens on localhost; Postgres is not exposed.",
        "**Data leaving the server**: the visitor's message and the knowledge the model needs go to "
        "OpenRouter (providers that train on or retain data are denied). Escalation emails go "
        "through ACR's Microsoft 365 account, only after the visitor gives contact details.",
    ])

    doc.add_page_break()
    figure(doc, img["2-chat-turn"], "Figure 2. One chat turn: checks in order, the agent and its "
           "tools, fallback, answer check and logging. Red dashed = the message stops with a fixed reply.",
           Inches(6.3))
    doc.add_page_break()
    figure(doc, img["3-knowledge"], "Figure 3. Knowledge pipeline: how website pages and FAQ answers "
           "become the bundle the bot reads, with the safety brakes and team approval.", Inches(8.6))
    doc.add_page_break()
    figure(doc, img["4-quality"], "Figure 4. Quality loop: test sets and UAT feedback → live bot → "
           "judge → dashboard → fixes.", Inches(9.6))
    new_section(doc, landscape=False)


def eval_summary(path: Path) -> dict:
    """Percentages of the run in the dashboard data (written by make_eval_dashboard_data.py)."""
    meta = json.loads(path.read_text(encoding="utf-8"))["meta"]
    c, n = meta["counts"], sum(meta["counts"].values())
    pct = lambda k: round(100 * c.get(k, 0) / n)  # noqa: E731
    return {"n": n, "correct": pct("Correct"), "incomplete": pct("Incomplete"), "wrong": pct("Wrong"),
            "run": meta["run"]}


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
    ap.add_argument("--diagrams", type=Path, default=Path("docs/architecture"),
                    help="where the diagram sources and images are written")
    ap.add_argument("--eval-data", type=Path, default=Path("eval-dashboard/data.json"),
                    help="dashboard data of the synthetic-benchmark run to quote")
    a = ap.parse_args()
    n = counts(a.kb)
    img = render(a.diagrams)
    ev = eval_summary(a.eval_data)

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

    diagrams(doc, img)

    doc.add_heading("4. Request flow (one chat turn, Figure 2)", 1)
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

    doc.add_heading("5. Knowledge (Figure 3)", 1)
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

    doc.add_heading("6. Hosting and models", 1)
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

    doc.add_heading("7. Evaluation (Figure 4)", 1)
    doc.add_paragraph("Two test sets, both sent to the live bot and graded by a separate judge "
                      "workflow (gpt-6.1-terra) that is switched off between runs.")
    doc.add_heading("FAQ and adversarial set (20 Nov 2026)", 2)
    bullets(doc, [
        "866 cases: every FAQ question ×3, the alternative phrasing of each, 22 adversarial prompts "
        "(jailbreaks, prompt extraction, link spoofing, PII bait, off-topic), Donor Wall counts. "
        "Graded against the FAQ answer, with the same-category FAQ and the verified links.",
        "Results: FAQ 96.7% pass (0.6% fail), alternative phrasings 88.6%, adversarial 21/22, "
        "94.3% of FAQ questions passed all three runs. Fixes from the failures were re-tested "
        "(49/67 then passed; 97/100 regression sample).",
        "Gap: built from the FAQ, so it under-tests questions the FAQ doesn't cover and "
        "multi-topic questions. The synthetic benchmark below closes that gap.",
    ])
    doc.add_heading("Synthetic benchmark (17 Dec 2026, baseline)", 2)
    bullets(doc, [
        "Claude Opus studied the website and FAQ, ACR's mission and the visitor types, and wrote "
        "200 realistic questions (8 batches of 25), many spanning several pages. Each has a rubric: "
        "points a good answer **must** contain and things it **must not** say.",
        "The judge grades each answer as **correct**, **incomplete** (an essential point missing) or "
        "**wrong** (an invented or contradicted fact, or a must-not item). It sees the pages the "
        "bot linked, separates essential from minor points, and accepts either version where the "
        "website contradicts itself.",
        f"Baseline result: **{ev['correct']}% correct, {ev['incomplete']}% incomplete, "
        f"{ev['wrong']}% wrong** of {ev['n']} graded answers. A first grading scored 17.5% correct "
        "with a stricter grader that counted minor omissions and the website's own contradictions "
        "as failures; we fixed the grader and re-graded the same answers. Only runs graded the "
        "same way are compared.",
        "This is much lower than the FAQ set because these questions go beyond the FAQ, often "
        "into long pages, and need several facts combined. It is the honest starting point for "
        "improvement, not a go-live score.",
        "Main causes found and fixed on 17 Dec: (a) years and \"current\" figures stated without a "
        "source date. The prompt now forbids unsourced years and names the source's month (live). "
        "(b) Search misses: a page titled with the query words not ranked first, hyphenated words "
        "(co-founder / cofounder), \"IIT Bombay\" swamping results, older pages before newer for "
        "\"latest\" questions. Search fixes are written and tested, and go live with the next "
        "server update.",
    ])
    doc.add_heading("UAT feedback button", 2)
    bullets(doc, [
        "Internal testers on the UAT site get a \"Not a good answer\" button and an optional note "
        "under each reply. The flag is stored with that answer in the chat log, and flagged "
        "answers are pulled into the next evaluation run as new test cases. Test-run sessions are "
        "excluded so the eval never feeds itself.",
        "A results dashboard shows each run in plain language: scores, history, and which "
        "questions got better or worse since the previous run.",
    ])

    doc.add_heading("8. Next steps", 1)
    bullets(doc, [
        "Put the search fixes live, re-run the synthetic benchmark and compare with the baseline "
        "on the dashboard. Repeat after every bot change.",
        "Turn on the feedback button on UAT (plugin update) and ask the ACR team to flag weak answers.",
        "Work through the **incomplete** answers (the largest group) by question type: "
        "multi-part questions, long pages, lists.",
        "ACR team decisions: approve the 52 topic pages and resolve FAQ-vs-website conflicts "
        "(e.g. recurring-gift minimum, receipt timing, hostel naming). A short checklist has been "
        "prepared separately.",
        "Go-live once the benchmark shows few wrong answers and the team's flagged answers are fixed.",
    ], "List Number")

    doc.add_heading("9. Known limitations", 1)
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
