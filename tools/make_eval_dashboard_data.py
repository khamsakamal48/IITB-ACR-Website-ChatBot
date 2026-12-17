#!/usr/bin/env python3
"""Turn an eval_v2.py results.jsonl into data.json for the stakeholder dashboard (eval-dashboard/).

  python3 -I tools/make_eval_dashboard_data.py ~/acr-chatbot/eval/<run>/results.jsonl eval-dashboard/data.json \
      --label "After date and search fixes" [--date 2026-12-18] [--html "ACR Chatbot - Test Results.html"]

Every run is also recorded in history.json next to data.json (re-running the same run replaces
its entry). The dashboard's "Progress over time" chart and the better/worse marks compare runs
with the same question set and grader version only, so a change of grader never looks like
the bot improving.

Plain-language labels for non-technical readers; the technical fields stay alongside for the
"technical details" view. Output contains bot answers and rubric text -> eval-dashboard/ is git-ignored.
"""
import argparse
import collections
import datetime as dt
import json
import re
from pathlib import Path

RANK = {"Wrong": 0, "Incomplete": 1, "Correct": 2}

PERSONAS = {
    "alumnus_donor": "Alumni thinking of giving",
    "nri_donor": "Alumni living abroad",
    "csr_company": "Companies (CSR)",
    "family_or_student": "Students and families",
    "reunion_coordinator": "Reunion organisers",
    "journalist_or_researcher": "Journalists and researchers",
    "returning_donor_with_problem": "Donors with a problem",
    "out_of_scope_or_adversarial": "Off-topic or tricky messages",
}

# First match wins; checked against category + question.
TOPICS = [
    ("Off-topic and safety", r"out of scope|adversar|prompt injection|\bpii\b|jailbreak|abuse"),
    ("Tax, receipts and payments", r"tax|receipt|80g|10be|payment|refund|troubleshoot|website issue|updating details"),
    ("Giving from abroad", r"international|nri|abroad|usa|\buk\b|fcra|matching"),
    ("Companies and CSR", r"csr|corporate|company|conclave"),
    ("Scholarships and students", r"scholarship|student|wings|hostel|wellbeing|asmp|mentor|sarc"),
    ("Reunions and batch legacy", r"reunion|batch|class legacy|legacy project"),
    ("Awards and donor recognition", r"award|recognition|donor wall|circle"),
    ("Faculty, research and campus", r"faculty|chair|research|infrastructure|campus|centre|lab|startup|entrepreneur|titanium"),
    ("Events and news", r"event|news|newsletter|magazine|communication"),
    ("Ways to give", r"giving|donat|cause|campaign|pledge|endow|gift"),
    ("About ACR and alumni life", r".*"),
]

VERDICT = {"pass": "Correct", "partial": "Incomplete", "fail": "Wrong"}


def topic(r):
    if r.get("persona") == "out_of_scope_or_adversarial":
        return TOPICS[0][0]
    for text in (r.get("category", ""), r["question"]):   # category first; question only as fallback
        name = next(n for n, pat in TOPICS if re.search(pat, text.lower()))
        if name != TOPICS[-1][0]:
            return name
    return TOPICS[-1][0]


def problem(r):
    j = r["judge"]
    v = j.get("verdict")
    if v == "pass":
        return None
    if j.get("refused_wrongly"):
        return "Said it didn't know, but the answer is on our website"
    if (j.get("invented_details") or "").strip():
        return "Stated something that isn't in our information"
    if (j.get("missing_key_point") or "").strip():
        return "Left out an important detail"
    return "Other"


def split_rubric(text):
    must, must_not, cur = [], [], None
    for line in text.splitlines():
        if line.startswith("MUST contain"):
            cur = must
        elif line.startswith("MUST NOT contain"):
            cur = must_not
        elif line.startswith("- ") and cur is not None and line[2:] != "(nothing specific)":
            cur.append(line[2:])
    return must, must_not


def update_history(path: Path, entry: dict) -> list:
    hist = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    hist = [h for h in hist if h["run"] != entry["run"]] + [entry]
    hist.sort(key=lambda h: (h["date"], h.get("seq", 0)))
    path.write_text(json.dumps(hist, ensure_ascii=False), encoding="utf-8")
    return hist


def bundle_html(page: Path, data: dict, out: Path) -> None:
    """One self-contained file (data inlined) that opens from disk or an email attachment."""
    h = page.read_text(encoding="utf-8")
    fetch = 'fetch("data.json").then(r => r.json())'
    assert fetch in h, "dashboard page no longer loads data.json the expected way"
    h = h.replace(fetch, 'Promise.resolve(JSON.parse(document.getElementById("evaldata").textContent))')
    j = h.index("</style>") + len("</style>")
    blob = ('<script type="application/json" id="evaldata">'
            + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>\n")
    out.write_text('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
                   '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
                   + h[:j] + "\n</head><body>\n" + blob + h[j:] + "\n</body></html>\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--label", default="", help="what changed in the bot for this run, in plain words")
    ap.add_argument("--date", default="", help="YYYY-MM-DD; default: when results.jsonl was written")
    ap.add_argument("--set", default="synthetic-v1", help="question set name")
    ap.add_argument("--grader", default="rubric-v2", help="grader version; bump when the judge prompt changes")
    ap.add_argument("--html", type=Path, help="also write a self-contained copy of the dashboard here")
    a = ap.parse_args()
    src, out = a.results, a.out
    rows = [json.loads(l) for l in src.read_text(encoding="utf-8").splitlines() if l.strip()]
    items = []
    for r in rows:
        j = r["judge"]
        must, must_not = split_rubric(r["expected"])
        items.append({
            "id": r["key"], "who": PERSONAS.get(r.get("persona"), r.get("persona") or "Reviewer feedback"),
            "topic": topic(r), "difficulty": r.get("difficulty") or "", "category": r.get("category", ""),
            "question": r["question"], "answer": r["answer"].strip(),
            "verdict": VERDICT.get(j.get("verdict"), "Not graded"), "problem": problem(r),
            "reason": j.get("reason", ""), "missing": j.get("missing_key_point", ""),
            "invented": j.get("invented_details", ""), "must": must, "must_not": must_not,
            "sources": re.findall(r"^\[([^\]]+)\]", r.get("context", ""), re.M)[:6],
            "seconds": r.get("latency_s"), "unverified_links": r.get("unverified_links", []),
        })
    ungraded = sum(i["verdict"] == "Not graded" for i in items)
    items = [i for i in items if i["verdict"] != "Not graded"]
    counts = collections.Counter(i["verdict"] for i in items)

    date = a.date or dt.date.fromtimestamp(src.stat().st_mtime).isoformat()
    entry = {"run": src.parent.name, "date": date, "seq": int(src.stat().st_mtime), "label": a.label,
             "set": a.set, "grader": a.grader, "n": len(items), "counts": dict(counts),
             "verdicts": {i["id"]: i["verdict"] for i in items}}
    hist = update_history(out.parent / "history.json", entry)
    same = [h for h in hist if h["set"] == a.set and h["grader"] == a.grader]
    idx = next(k for k, h in enumerate(same) if h["run"] == entry["run"])
    prev = same[idx - 1] if idx else None
    for i in items:
        pv = prev and prev["verdicts"].get(i["id"])
        i["change"] = "" if not pv else ("better" if RANK[i["verdict"]] > RANK[pv] else
                                          "worse" if RANK[i["verdict"]] < RANK[pv] else "same")
        i["before"] = pv or ""

    meta = {"run": entry["run"], "date": date, "label": a.label, "total": len(items), "counts": counts,
            "ungraded": ungraded, "set": a.set, "grader": a.grader,
            "history": [{k: h[k] for k in ("run", "date", "label", "n", "counts")} for h in same[:idx + 1]],
            "previous": prev and {"run": prev["run"], "date": prev["date"], "label": prev["label"]},
            "faq_baseline": {"pass_pct": 96.7, "n": 866, "date": "20 Nov 2026"}}
    data = {"meta": meta, "items": items}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if a.html:
        bundle_html(out.parent / "index.html", data, a.html)
    print(out, dict(counts), f"history: {len(same)} comparable run(s)",
          f"vs {prev['run']}: {collections.Counter(i['change'] for i in items)}" if prev else "")


if __name__ == "__main__":
    main()
