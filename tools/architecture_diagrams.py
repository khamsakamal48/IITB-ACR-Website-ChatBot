#!/usr/bin/env python3
"""Architecture diagrams for the ACR chatbot v2 (Graphviz DOT -> PNG + SVG).

Used by make_architecture_doc.py; can also run alone to refresh the images:

  python -I tools/architecture_diagrams.py --out docs/architecture

Needs the `dot` binary (graphviz). Mirrors the deployed workflows in workflows/*-v2-*.json
and the knowledge service in trafilatura-service/. No secrets, hosts' IPs or credential ids.
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

FONT = "Inter"

# palette: one fill per kind of box, explained in the legend
C = {
    "actor": "#FFF4D6", "web": "#E3F0FF", "n8n": "#FCE8E6", "svc": "#E6F4EA",
    "data": "#F1E8FD", "ext": "#EDEDED", "dev": "#FFFFFF", "edge": "#444444",
    "block": "#B3261E", "async": "#1A73E8", "eval": "#7B1FA2",
}

HEAD = f"""
  graph [fontname="{FONT}", fontsize=11, nodesep=0.35, ranksep=0.55, pad=0.25,
         newrank=true, compound=true, bgcolor="white"];
  node  [fontname="{FONT}", fontsize=10, shape=box, style="rounded,filled",
         color="#888888", penwidth=1, margin="0.14,0.07"];
  edge  [fontname="{FONT}", fontsize=8.5, color="{C['edge']}", fontcolor="#333333",
         arrowsize=0.7];
"""


def cluster(name: str, label: str, body: str, fill: str = "#FAFAFA",
            style: str = "rounded,dashed", color: str = "#9E9E9E") -> str:
    return f"""
  subgraph cluster_{name} {{
    label=<<B>{label}</B>>; labeljust=l; style="{style}"; color="{color}";
    fillcolor="{fill}"; bgcolor="{fill}"; fontsize=10.5; margin=12;
    {body}
  }}"""


def lbl(title: str, sub: str = "") -> str:
    """HTML label: bold title + small grey subtitle lines (| splits lines)."""
    s = "".join(f'<BR/><FONT POINT-SIZE="8" COLOR="#555555">{x}</FONT>' for x in sub.split("|") if x)
    return f"<<B>{title}</B>{s}>"


# ---------------------------------------------------------------- 1. overall architecture
def overall() -> str:
    return f"""digraph overall {{ rankdir=TB; {HEAD}
  {cluster("users", "Users (internet)", f'''
    visitor [label={lbl("Website visitor", "alumni, donors, CSR,|families, students")}, fillcolor="{C['actor']}", shape=box];
    team    [label={lbl("ACR team", "UAT testers, FAQ owners,|topic-page reviewers")}, fillcolor="{C['actor']}"];
  ''')}
  {cluster("wp", "acr.iitbombay.org (WordPress)", f'''
    widget [label={lbl("BravesChat widget + proxy", "chat UI in the page;|keeps the webhook token|server-side")}, fillcolor="{C['web']}"];
    wpapi  [label={lbl("WordPress content + REST API", "pages, news, awards, events,|PDFs, donor rosters")}, fillcolor="{C['web']}"];
  ''')}
  {cluster("server", "ACR server (self-hosted) — only the n8n webhooks are public", f'''
    {cluster("n8n", "n8n (orchestration)", f'''
      chat  [label={lbl("Chat workflow", "checks → guardrails → agent|→ answer check → log")}, fillcolor="{C['n8n']}"];
      fb    [label={lbl("Feedback workflow", "“Not a good answer”|+ export for eval")}, fillcolor="{C['n8n']}"];
      jobs  [label={lbl("Sync jobs", "A: every 6 h (changed pages)|A2: nightly (unpublished)")}, fillcolor="{C['n8n']}"];
      judge [label={lbl("Eval judge", "inactive between runs")}, fillcolor="{C['n8n']}"];
    ''', fill="#FFF8F7", style="rounded", color="#E0A39C")}
    {cluster("kbs", "Knowledge service (FastAPI, localhost only)", f'''
      kbapi [label={lbl("/kb API", "context · search · page · list|donors · check-answer|sync · reconcile · faq")}, fillcolor="{C['svc']}"];
      bundle [label={lbl("Knowledge bundle", "Markdown (OKF) files|FAQ · topic pages · site pages|git history = audit + rollback")}, shape=folder, fillcolor="{C['data']}"];
      fts    [label={lbl("Search index", "SQLite FTS5 / BM25|rebuilt from the bundle")}, shape=cylinder, fillcolor="{C['data']}"];
    ''', fill="#F6FBF7", style="rounded", color="#9CCBA8")}
    pg [label={lbl("Postgres", "chat memory (last 6 turns)|chat_logs: outcome, pages read,|latency, feedback · rate limit")}, shape=cylinder, fillcolor="{C['data']}"];
  ''', fill="#FCFCFC", style="rounded,bold", color="#5F6368")}
  {cluster("ext", "Third-party services", f'''
    or [label={lbl("OpenRouter (LLM gateway)", "answers: gpt-6-luna|guardrails: gemini-3.5-flash-lite|judge: gpt-6.1-terra|no-training / no-retention providers")}, fillcolor="{C['ext']}"];
    m365 [label={lbl("Microsoft 365 Outlook", "escalations to ACR office|sync / reconcile alerts")}, fillcolor="{C['ext']}"];
  ''')}
  {cluster("dev", "Maintainer laptop (offline tools)", f'''
    faqx  [label={lbl("FAQ spreadsheet", "faq_to_json.py → PUT /kb/faq")}, fillcolor="{C['dev']}"];
    evalt [label={lbl("Evaluation tools", "eval_v2.py · 200 rubric questions|results dashboard")}, fillcolor="{C['dev']}"];
  ''', fill="#FFFFFF")}

  visitor -> widget [label="1  question"];
  team -> widget [label="UAT chat + feedback", style=dashed];
  widget -> chat [label="2  HTTPS webhook\\n(auth header)", penwidth=1.6];
  chat -> kbapi [label="3  context, tools,\\nanswer check", penwidth=1.6];
  chat -> or [label="4  guardrail + answer\\nmodel calls", penwidth=1.6];
  chat -> pg [label="5  memory, rate limit, log"];
  chat -> m365 [label="6  escalation (with consent)", style=dashed];
  widget -> fb [label="flag answer", style=dashed];
  fb -> pg;
  kbapi -> bundle; kbapi -> fts;
  jobs -> kbapi [label="sync / reconcile", color="{C['async']}", fontcolor="{C['async']}", style=dashed];
  wpapi -> kbapi [label="fetch changed pages", dir=back, color="{C['async']}", fontcolor="{C['async']}", style=dashed];
  jobs -> m365 [label="alert on errors", color="{C['async']}", fontcolor="{C['async']}", style=dashed];
  faqx -> kbapi [label="FAQ update", color="{C['async']}", fontcolor="{C['async']}", style=dashed];
  evalt -> fb [label="test questions → chat; judge;\\nflagged answers ← feedback export", lhead=cluster_n8n, color="{C['eval']}", fontcolor="{C['eval']}", style=dotted];
  judge -> or [color="{C['eval']}", style=dotted];
  {{rank=same; visitor; team; evalt; faqx}}
  {{rank=same; widget; wpapi}}
  {{rank=same; chat; fb; jobs; judge}}
  {{rank=same; kbapi; pg; or; m365}}
}}"""


# ---------------------------------------------------------------- 2. one chat turn
def chat_turn() -> str:
    r = f'fillcolor="#FDECEA", color="{C["block"]}", fontcolor="{C["block"]}"'
    be = f'color="{C["block"]}", fontcolor="{C["block"]}", style=dashed'
    step = f'fillcolor="{C["n8n"]}"'
    return f"""digraph turn {{ rankdir=TB; ordering=out; {HEAD}
  node [width=2.6];
  in    [label={lbl("Message from widget", "text + session id + msg id")}, fillcolor="{C['web']}"];
  valid [label={lbl("Input checks", "1–1000 chars, session id")}, {step}];
  rate  [label={lbl("Rate limit", "≤ 20 messages / session / 10 min|(Postgres)")}, {step}];
  pii   [label={lbl("Sensitive-data check", "pattern match, no LLM: card, PAN,|Aadhaar, IBAN, passport, SSN")}, {step}];
  guard [label={lbl("Guardrails", "jailbreak + NSFW, threshold 0.8|gemini-3.5-flash-lite")}, {step}];
  ctx   [label={lbl("Knowledge context", "approved topic index + every|FAQ answer (~32K tokens, cacheable)")}, fillcolor="{C['svc']}"];
  agent [label={lbl("AI Agent — gpt-6-luna", "system-prompt rules · ≤ 6 iterations|aim ≤ 3 tool calls · 6-turn memory")}, fillcolor="{C['n8n']}", penwidth=2];
  fall  [label={lbl("Fallback answer", "tool-less call on the prompt knowledge|if the agent errors / hits step limit")}, fillcolor="#FFF4D6"];
  check [label={lbl("Answer check", "drop links/emails not on allow-list or|not in knowledge; phones not in|knowledge or this turn's tool results")}, fillcolor="{C['svc']}"];
  out   [label={lbl("Reply to widget")}, fillcolor="{C['web']}"];
  log   [label={lbl("Log turn", "question, answer, outcome, pages read,|tool calls, latency, model, KB version")}, shape=cylinder, fillcolor="{C['data']}"];

  subgraph cluster_tools {{
    label=<<B>Agent tools</B>>; style="rounded,dashed"; color="#9CCBA8"; bgcolor="#F6FBF7"; labeljust=l;
    node [width=1.9, fillcolor="{C['svc']}"];
    t1 [label={lbl("search_knowledge", "BM25, top 8 pages")}];
    t2 [label={lbl("read_page", "whole page, paged")}];
    t3 [label={lbl("browse_folder", "list awards, events …")}];
    t4 [label={lbl("find_donors", "exact filter + count")}];
    t5 [label={lbl("Escalate to ACR Team", "name, email, phone →|Outlook email")}, fillcolor="{C['ext']}"];
  }}

  bad [label={lbl("Fixed polite reply", "invalid · rate-limited · sensitive data|blocked · error")}, {r}];

  in -> valid -> rate -> pii -> guard -> ctx -> agent;
  agent -> check [label="answer"];
  agent -> fall [label="error / step limit", style=dashed];
  fall -> check;
  check -> out -> log;
  agent -> t1 [dir=both]; agent -> t2 [dir=both]; agent -> t3 [dir=both];
  agent -> t4 [dir=both]; agent -> t5 [style=dashed];
  valid -> bad [label="fails", {be}];
  rate -> bad [label="over limit", {be}];
  pii -> bad [label="found — never sent to a model", {be}];
  guard -> bad [label="flagged", {be}];
  bad -> out [{be}];
  {{rank=same; guard; bad}}
}}"""


# ---------------------------------------------------------------- 3. knowledge pipeline
def knowledge() -> str:
    a = f'color="{C["async"]}", fontcolor="{C["async"]}"'
    return f"""digraph kb {{ rankdir=TB; {HEAD}
  {cluster("src", "Sources", f'''
    wp  [label={lbl("WordPress", "pages, news, awards, events,|PDFs, donor rosters")}, fillcolor="{C['web']}"];
    faq [label={lbl("FAQ spreadsheet", "written by the ACR team")}, fillcolor="{C['actor']}"];
  ''')}
  {cluster("proc", "Processing (knowledge service, triggered by n8n)", f'''
    sync [label={lbl("Sync — every 6 h", "REST API modified_after watermark|HTML/PDF → Markdown (trafilatura)|overwrite one file per item")}, fillcolor="{C['n8n']}"];
    rec  [label={lbl("Reconcile — nightly", "remove unpublished pages|rebuild Donor Wall roster")}, fillcolor="{C['n8n']}"];
    brake [label={lbl("Safety brakes", "refuse deletion if WP returns &lt; 50 %|refuse Donor Wall shrink below 80 %")}, fillcolor="#FDECEA", color="{C['block']}"];
    faqj [label={lbl("FAQ load", "faq_to_json.py → PUT /kb/faq|(manual, per FAQ change)")}, fillcolor="{C['dev']}"];
    draft [label={lbl("Topic-page drafting", "AI drafts cross-page summaries|from site + FAQ")}, fillcolor="{C['dev']}"];
  ''')}
  {cluster("store", "Knowledge bundle (git repository on the server)", f'''
    l1 [label={lbl("Layer 1 — FAQ", "always in the prompt|highest authority")}, shape=folder, fillcolor="{C['data']}"];
    l2 [label={lbl("Layer 2 — Topic pages", "served only when verified: true|marked stale when a source changes")}, shape=folder, fillcolor="{C['data']}"];
    l3 [label={lbl("Layer 3 — Website pages", "one Markdown file per item|YAML header: type, url, modified")}, shape=folder, fillcolor="{C['data']}"];
  ''', fill="#FBF8FE", style="rounded", color="#B39DDB")}
  idx [label={lbl("FTS5 search index", "reindexed after each write")}, shape=cylinder, fillcolor="{C['data']}"];
  bot [label={lbl("Chat agent", "prompt context + tools")}, fillcolor="{C['n8n']}"];
  team [label={lbl("ACR team review", "approve / edit topic pages")}, fillcolor="{C['actor']}"];
  alert [label={lbl("Outlook alert", "sync errors, refusals")}, fillcolor="{C['ext']}"];

  wp -> sync [{a}]; wp -> rec [{a}];
  sync -> l3 [label="git commit"]; rec -> brake; brake -> l3 [label="git commit"];
  faq -> faqj -> l1;
  l3 -> draft [style=dashed]; l1 -> draft [style=dashed];
  draft -> team [label="for review"]; team -> l2 [label="verified: true"];
  sync -> l2 [label="mark stale", style=dashed];
  l1 -> idx; l2 -> idx; l3 -> idx;
  l1 -> bot [label="every turn"]; idx -> bot [label="search"]; l3 -> bot [label="read whole page"];
  sync -> alert [style=dashed, {a}]; brake -> alert [style=dashed, {a}];
  {{rank=same; wp; faq}}
  {{rank=same; sync; rec; faqj}}
  {{rank=same; l1; l2; l3}}
  {{rank=same; idx; draft}}
}}"""


# ---------------------------------------------------------------- 4. quality loop
def quality() -> str:
    e = f'color="{C["eval"]}", fontcolor="{C["eval"]}"'
    return f"""digraph q {{ rankdir=LR; {HEAD}
  syn  [label={lbl("Synthetic benchmark", "a strong model writes ~200 visitor|questions with must / must-not rubrics")}, fillcolor="{C['dev']}"];
  faqs [label={lbl("FAQ + adversarial set", "every FAQ ×3, paraphrases,|jailbreak / PII / link-spoof prompts")}, fillcolor="{C['dev']}"];
  uat  [label={lbl("UAT feedback", "“Not a good answer” + note|stored in chat_logs")}, fillcolor="{C['actor']}"];
  run  [label={lbl("eval_v2.py", "sends each question to the live bot|(eval-* sessions, excluded from feedback)")}, fillcolor="{C['dev']}", penwidth=2];
  bot  [label={lbl("Chat workflow", "same path as visitors")}, fillcolor="{C['n8n']}"];
  judge [label={lbl("Judge — gpt-6.1-terra", "grades vs FAQ / rubric|sees the pages the bot linked|correct · incomplete · wrong")}, fillcolor="{C['n8n']}"];
  dash [label={lbl("Results dashboard", "plain-language scores, run history,|better / worse vs last run")}, fillcolor="{C['web']}"];
  fix  [label={lbl("Fixes", "prompt rules, search tuning,|FAQ / content corrections")}, fillcolor="{C['svc']}"];

  syn -> run [{e}]; faqs -> run [{e}]; uat -> run [label="added to the set", {e}];
  run -> bot [label="question"]; bot -> run [label="answer + pages read"];
  run -> judge [{e}]; judge -> dash [{e}];
  dash -> fix [label="review failures"]; fix -> bot [label="deploy", style=dashed];
  {{rank=same; syn; faqs; uat}}
}}"""


# ---------------------------------------------------------------- legend (for fig 1)
def legend() -> str:
    def row(fill, shape, text):
        return f'<TR><TD BGCOLOR="{fill}" BORDER="1" COLOR="#888888" WIDTH="26" HEIGHT="14"></TD><TD ALIGN="LEFT">{text}</TD></TR>'
    rows = "".join([
        row(C["actor"], "", "People"),
        row(C["web"], "", "WordPress / website"),
        row(C["n8n"], "", "n8n workflow"),
        row(C["svc"], "", "Knowledge service"),
        row(C["data"], "", "Data store (cylinder / folder)"),
        row(C["ext"], "", "Third-party service"),
        row(C["dev"], "", "Offline maintainer tool"),
    ])
    lines = (f'<TR><TD COLSPAN="2" ALIGN="LEFT"><FONT COLOR="{C["edge"]}">━━  live chat request (numbered = order)</FONT></TD></TR>'
             f'<TR><TD COLSPAN="2" ALIGN="LEFT"><FONT COLOR="{C["async"]}">╍╍  scheduled / background update</FONT></TD></TR>'
             f'<TR><TD COLSPAN="2" ALIGN="LEFT"><FONT COLOR="{C["edge"]}">╍╍  optional / only some turns</FONT></TD></TR>'
             f'<TR><TD COLSPAN="2" ALIGN="LEFT"><FONT COLOR="{C["eval"]}">┈┈  evaluation (offline)</FONT></TD></TR>'
             f'<TR><TD COLSPAN="2" ALIGN="LEFT"><FONT COLOR="{C["block"]}">╍╍  blocked / fixed reply</FONT></TD></TR>')
    return f"""digraph legend {{ {HEAD}
  l [shape=plaintext, style="", label=<<TABLE BORDER="0" CELLSPACING="4" CELLPADDING="2">
     <TR><TD COLSPAN="2" ALIGN="LEFT"><B>Legend</B></TD></TR>{rows}{lines}</TABLE>>];
}}"""


DIAGRAMS = {"1-overall": overall, "2-chat-turn": chat_turn, "3-knowledge": knowledge,
            "4-quality": quality, "0-legend": legend}


def render(out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, fn in DIAGRAMS.items():
        src = out / f"{name}.dot"
        src.write_text(fn(), encoding="utf-8")
        for fmt in ("png", "svg"):
            args = ["dot", f"-T{fmt}", str(src), "-o", str(out / f"{name}.{fmt}")]
            if fmt == "png":
                args.insert(1, "-Gdpi=220")
            subprocess.run(args, check=True)
        paths[name] = out / f"{name}.png"
    return paths


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("docs/architecture"))
    print(render(ap.parse_args().out))
