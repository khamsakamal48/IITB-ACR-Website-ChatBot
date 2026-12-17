"""ACR knowledge service — serves the OKF Markdown bundle to the n8n chat agent.

No chunks, no embeddings: the agent reads WHOLE pages. Search is lexical (SQLite FTS5
/ BM25) and only tells the agent which pages to open.

Env:
  KB_DIR          bundle root (default /data/knowledge)
  KB_INDEX_DB     FTS index file, kept OUTSIDE the bundle (default /data/kb-index.sqlite)
  KB_TOKEN        required Bearer token for every /kb route
  KB_ALLOW_DRAFTS "1" = also serve concept pages not yet approved (testing only)
  KB_GIT          "1" = commit every write to a local git repo inside KB_DIR

Read routes (chat agent):   GET  /kb/context  /kb/page  /kb/search  /kb/list  /kb/donors
Write routes (sync jobs):   PUT  /kb/source   PUT /kb/page   DELETE /kb/page
                            PUT  /kb/faq      POST /kb/reindex   GET /kb/stale
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

import okf

KB_DIR = Path(os.environ.get("KB_DIR", "/data/knowledge"))
KB_INDEX_DB = Path(os.environ.get("KB_INDEX_DB", "/data/kb-index.sqlite"))
ALLOW_DRAFTS = os.environ.get("KB_ALLOW_DRAFTS") == "1"
GIT = os.environ.get("KB_GIT") == "1"

PAGE_CHARS = 30_000            # default page window; long PDFs are read in windows
TIER_BOOST = {"concepts": 1.6, "faq": 1.4, "sources": 1.0}   # bm25 is negative: bigger = better
REVIEW_NOTES = re.compile(r"\n## Review notes\b.*?(?=\n## |\Z)", re.S)

router = APIRouter(prefix="/kb", tags=["knowledge"])
_lock = threading.Lock()


# ---------------------------------------------------------------- auth
def require_token(authorization: Optional[str] = Header(None)) -> None:
    token = os.environ.get("KB_TOKEN")
    if not token:
        raise HTTPException(503, "KB_TOKEN not configured on the server")
    given = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "invalid or missing bearer token")


# ---------------------------------------------------------------- paths & policy
def resolve(rel: str) -> Path:
    """Bundle-relative .md path -> absolute path; refuses anything outside KB_DIR."""
    rel = rel.strip().lstrip("/")
    if not rel.endswith(".md"):
        rel += ".md"
    p = (KB_DIR / rel).resolve()
    root = KB_DIR.resolve()
    if root not in p.parents or not rel.split("/")[0] in ("concepts", "faq", "sources", "index.md"):
        raise HTTPException(400, f"path outside the knowledge bundle: {rel}")
    return p


def rel_of(p: Path) -> str:
    return p.resolve().relative_to(KB_DIR.resolve()).as_posix()


def servable(rel: str, meta: dict) -> bool:
    """Concept pages reach the bot only once the team approved them (verified: true).
    A stale concept stays servable: it is the last approved version until recompiled."""
    if rel.startswith("concepts/"):
        return ALLOW_DRAFTS or meta.get("verified") is True
    return True


def for_bot(body: str) -> str:
    return REVIEW_NOTES.sub("", body).strip()


# ---------------------------------------------------------------- FTS index
SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(
  title, description, tags, body,
  path UNINDEXED, tier UNINDEXED, type UNINDEXED, url UNINDEXED,
  modified UNINDEXED, servable UNINDEXED,
  tokenize = 'porter unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS concept_sources(concept TEXT, url TEXT);
CREATE INDEX IF NOT EXISTS cs_url ON concept_sources(url);
"""


@contextmanager
def db():
    KB_INDEX_DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(KB_INDEX_DB, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    try:
        con.executescript(SCHEMA)
        yield con
        con.commit()
    finally:
        con.close()


def _index_one(con: sqlite3.Connection, p: Path) -> None:
    rel = rel_of(p)
    con.execute("DELETE FROM docs WHERE path = ?", (rel,))
    if rel.startswith("concepts/"):
        con.execute("DELETE FROM concept_sources WHERE concept = ?", (rel,))
    if p.name == "index.md" or not p.exists():
        return
    meta, body = okf.split_frontmatter(p.read_text(encoding="utf-8"))
    tier = rel.split("/")[0]
    con.execute(
        "INSERT INTO docs(title, description, tags, body, path, tier, type, url, modified, servable)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (str(meta.get("title", "")), str(meta.get("description", "")),
         " ".join(map(str, meta.get("tags") or [])), for_bot(body), rel, tier,
         str(meta.get("type", "")), meta.get("resource") or "",
         str(meta.get("modified") or meta.get("timestamp") or ""),
         int(servable(rel, meta))))
    if tier == "concepts":
        con.executemany("INSERT INTO concept_sources VALUES (?,?)",
                        [(rel, s) for s in meta.get("sources") or [] if str(s).startswith("http")])


def reindex_all() -> int:
    with _lock, db() as con:
        con.execute("DELETE FROM docs")
        con.execute("DELETE FROM concept_sources")
        n = 0
        for p in sorted(KB_DIR.glob("**/*.md")):
            if p.name != "index.md":
                _index_one(con, p)
                n += 1
    return n


STOPWORDS = set("""a an and are as at be been being but by can could did do does for from had has
have how i if in into is it its me my of on or our please so tell that the their them there these
they this to was we were what when where which who whom whose why will with would you your about
any anyone give get got know need want received receive won win
iit iitb bombay""".split())   # every page is about IIT Bombay: no signal
RECENT = {"latest", "current", "currently", "recent", "recently", "newest", "upcoming", "now", "today"}


def query_terms(q: str) -> list[str]:
    """Visitors type sentences; keep only the content words."""
    words = [t for t in re.findall(r"\w+(?:-\w+)*", q.lower()) if len(t) > 1]
    terms = [t for t in words if t not in STOPWORDS and t not in RECENT] or words
    return list(dict.fromkeys(terms))[:12]


def _fts_term(t: str) -> str:
    """A hyphenated word matches both spellings: "co-founder" finds "co founder" and "cofounder"."""
    if "-" in t:
        return f'("{t.replace("-", " ")}" OR "{t.replace("-", "")}")'
    return f'"{t}"'


def _stem(w: str) -> str:
    return w[:max(4, len(w) - 3)]


def _in_title(t: str, title: str) -> bool:
    tw = [_stem(w) for w in re.findall(r"\w+", (title or "").lower().replace("-", ""))]
    st = _stem(t.replace("-", ""))
    return any(x.startswith(st) or st.startswith(x) for x in tw if len(x) >= 3)


def title_hits(title: str, q: str) -> int:
    """How many query words appear in the page title (loose plural/suffix match)."""
    return sum(_in_title(t, title) for t in query_terms(q))


def _idf(con: sqlite3.Connection, terms: list[str]) -> dict:
    """Rare words weigh more: "wings" (a few pages) vs "student" (hundreds)."""
    n = con.execute("SELECT count(*) FROM docs").fetchone()[0] or 1
    out = {}
    for t in terms:
        df = con.execute("SELECT count(*) FROM docs WHERE docs MATCH ?", (_fts_term(t),)).fetchone()[0]
        out[t] = math.log((n + 1) / (df + 1))
    return out


def query_passes(q: str) -> list[str]:
    """Pass 1: pages matching all terms or all-but-one, ranked together by BM25 (one
    stray word in a visitor's sentence must not hide the right page; full matches
    still score higher). Pass 2: any term, to fill up."""
    terms = [_fts_term(t) for t in query_terms(q)]
    if not terms:
        return []
    if len(terms) >= 3:
        passes = [" OR ".join("(" + " AND ".join(terms[:i] + terms[i + 1:]) + ")"
                              for i in range(len(terms)))]
    else:
        passes = [" AND ".join(terms)]
    if len(terms) >= 2:
        passes.append(" OR ".join(terms))
    return passes


# ---------------------------------------------------------------- git history
def git_commit(message: str) -> None:
    if not GIT:
        return
    g = ["git", "-C", str(KB_DIR), "-c", "user.name=acr-knowledge", "-c", "user.email=kb@localhost"]
    if not (KB_DIR / ".git").exists():
        subprocess.run(g + ["init", "-q"], check=False)
    subprocess.run(g + ["add", "-A"], check=False)
    subprocess.run(g + ["commit", "-q", "-m", message], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@contextmanager
def write_lock():
    """Serialise writers across uvicorn workers (sync jobs may overlap)."""
    KB_INDEX_DB.parent.mkdir(parents=True, exist_ok=True)
    with open(KB_INDEX_DB.with_suffix(".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def mark_concepts_stale(con: sqlite3.Connection, url: Optional[str]) -> list[str]:
    """A source page changed/vanished -> every concept built from it needs recompiling."""
    if not url:
        return []
    variants = {url, url.rstrip("/"), url.rstrip("/") + "/"}
    rows = con.execute(f"SELECT DISTINCT concept FROM concept_sources WHERE url IN "
                       f"({','.join('?' * len(variants))})", tuple(variants)).fetchall()
    marked = []
    for (rel,) in rows:
        p = KB_DIR / rel
        if not p.exists():
            continue
        meta, body = okf.split_frontmatter(p.read_text(encoding="utf-8"))
        if meta.get("status") != "stale":
            meta["status"] = "stale"
            okf.write_atomic(p, okf.dump(meta, body))
            _index_one(con, p)
        marked.append(rel)
    return marked


# ---------------------------------------------------------------- read routes
_ctx_cache: dict = {}


@router.get("/context", dependencies=[Depends(require_token)])
def context():
    """Static prompt prefix: root index (approved concepts only) + every FAQ answer.
    Identical across calls until the bundle changes -> Gemini caches it."""
    files = [KB_DIR / "index.md"] + sorted((KB_DIR / "faq").glob("*.md"))
    sig = tuple((str(f), f.stat().st_mtime_ns) for f in files if f.exists())
    concepts_sig = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in (KB_DIR / "concepts").glob("*.md"))) \
        if (KB_DIR / "concepts").exists() else ()
    key = (sig, concepts_sig, ALLOW_DRAFTS)
    if _ctx_cache.get("key") == key:
        return _ctx_cache["value"]

    parts = []
    _, root = okf.split_frontmatter((KB_DIR / "index.md").read_text(encoding="utf-8"))
    keep = []
    for line in root.splitlines():
        m = re.search(r"\]\((concepts/[^)]+\.md)\)", line)
        if m:
            cm, _ = okf.split_frontmatter((KB_DIR / m.group(1)).read_text(encoding="utf-8")) \
                if (KB_DIR / m.group(1)).exists() else ({}, "")
            if not servable(m.group(1), cm):
                continue
        keep.append(line)
    if not any("](concepts/" in ln for ln in keep):
        keep = [ln if ln.strip() != "## Concepts" else "## Concepts\n\n- (none approved yet)" for ln in keep]
    parts.append("\n".join(keep).strip())
    for f in sorted((KB_DIR / "faq").glob("*.md")):
        if f.name == "index.md":
            continue
        _, body = okf.split_frontmatter(f.read_text(encoding="utf-8"))
        parts.append(f"<!-- file: faq/{f.name} -->\n{body.strip()}")
    text = "\n\n---\n\n".join(parts)
    value = {"version": hashlib.sha256(text.encode()).hexdigest()[:12],
             "chars": len(text), "text": text}
    _ctx_cache.update(key=key, value=value)
    return value


# ---------------------------------------------------------------- answer check
# Runs on every chat answer before it reaches the visitor (replaces an n8n Code node,
# whose task-runner cold start cost ~2-3 s per message on a quiet site).
ALLOWED_HOSTS = ("iitbombay.org", "iitb.ac.in", "iitbacr.com", "sarc-iitb.org")
ALLOWED_PREFIXES = ("https://docs.google.com/forms/",)
MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")
BARE_URL = re.compile(r"https?://[^\s)\]>\"'<]+")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
PHONE = re.compile(r"\+?\d[\d ()\-]{6,}\d")
YEAR_RANGE = re.compile(r"^(19|20)\d{2}\s*[-–]\s*(19|20)?\d{2}$")
MAILTO_LABEL = re.compile(r"\[([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\]\(mailto:[^)]*\)")
HOST_OF = re.compile(r"^https?://([^/?#:@\s]+)(?::\d+)?(?:[/?#]|$)", re.I)
FALLBACK_ANSWER = ("Sorry, I couldn't put an answer together. Please try rephrasing, "
                   "or write to us at dean.acr.office@iitbombay.org.")


def _ok_host(host: str) -> bool:
    host = host.lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def _ok_email(e: str) -> bool:
    e = e.lower()
    return any(e.endswith("@" + h) or e.endswith("." + h) for h in ALLOWED_HOSTS)


def _ok_url(u: str) -> bool:
    if u.lower().startswith("mailto:"):
        from urllib.parse import unquote
        return _ok_email(unquote(u[7:].split("?")[0]))
    m = HOST_OF.match(u)
    return bool(m) and (_ok_host(m.group(1)) or u.startswith(ALLOWED_PREFIXES))


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _norm_url(u: str) -> str:
    return re.sub(r"^(https?:)?//(www\.)?", "", u.rstrip(".,;:!?)")).rstrip("/").lower()


_known_cache: dict = {}


def known_links() -> tuple[set, set]:
    """Every URL and email written anywhere in the bundle. A link in an answer must be one
    of these (or appear in this turn's tool results): an allowed domain alone is not enough,
    the model once invented acr.iitbombay.org/causes/udaan/ (404)."""
    try:
        key = KB_INDEX_DB.stat().st_mtime_ns
    except OSError:
        key = None
    if _known_cache.get("key") != key or key is None:
        urls, emails, phones = set(), set(), set()
        for p in KB_DIR.glob("**/*.md"):
            s = p.read_text(encoding="utf-8", errors="replace")
            urls.update(_norm_url(u) for u in BARE_URL.findall(s))
            emails.update(e.lower().rstrip(".") for e in EMAIL.findall(s))
            for tok in PHONE.findall(s):
                d = _digits(tok)
                if len(d) >= 8:
                    phones.update((d, d[-8:]))
        _known_cache.update(key=key, urls=urls, emails=emails, phones=phones)
    return _known_cache["urls"], _known_cache["emails"]


def known_phones() -> set:
    known_links()
    return _known_cache.get("phones", set())


def check_answer_text(text: str, evidence: str, ground_links: bool = True) -> tuple[str, list[str]]:
    """Links and emails must be on the ACR allow-list AND exist in the knowledge (bundle or
    this turn's evidence); a phone number must appear in the evidence (prompt knowledge +
    tool results). Returns (clean text, removed items)."""
    removed: list[str] = []
    if ground_links:
        k_urls, k_emails = known_links()
        k_urls = k_urls | {_norm_url(u) for u in BARE_URL.findall(evidence)}
        k_emails = k_emails | {e.lower().rstrip(".") for e in EMAIL.findall(evidence)}
    url_ok = (lambda u: _ok_url(u) and (u.lower().startswith("mailto:") or _norm_url(u) in k_urls)) \
        if ground_links else _ok_url
    email_ok = (lambda e: _ok_email(e) and e.lower().rstrip(".") in k_emails) if ground_links else _ok_email

    def md(m):
        target = m.group(2)
        ok = email_ok(target[7:].split("?")[0]) if target.lower().startswith("mailto:") else url_ok(target)
        if ok:
            return m.group(0)
        removed.append(target)
        return m.group(1)

    def bare(m):
        u = m.group(0)
        clean = u.rstrip(".,;:!?")
        if url_ok(clean):
            return u
        removed.append(clean)
        return "[link removed]"

    def mail(m):
        if email_ok(m.group(0)):
            return m.group(0)
        removed.append(m.group(0))
        return "[email removed]"

    known: set[str] = set()
    for tok in PHONE.findall(evidence):
        d = _digits(tok)
        if len(d) >= 8:
            known.update((d, d[-8:]))

    if ground_links:          # a number written anywhere in the knowledge is real too (e.g. a
        known |= known_phones()   # page read in an earlier turn of the conversation)

    def phone(m):
        ph = m.group(0)
        d = _digits(ph)
        if len(d) < 8 or YEAR_RANGE.match(ph.strip()) or d in known or d[-8:] in known:
            return ph
        removed.append(ph)
        return "[number removed]"

    # [name@x.org](mailto:something-else) -> the link must point at the address it shows
    text = MAILTO_LABEL.sub(lambda m: f"[{m.group(1)}](mailto:{m.group(1)})", text)
    text = MD_LINK.sub(md, text)
    text = BARE_URL.sub(bare, text)
    text = EMAIL.sub(mail, text)
    text = PHONE.sub(phone, text)
    return text, removed


class CheckIn(BaseModel):
    answer: str = ""
    steps: list = Field(default_factory=list, description="AI Agent intermediateSteps, as-is")
    session_id: str = ""
    question: str = ""
    started_at: Optional[int] = Field(None, description="epoch ms when the request arrived")
    model: Optional[str] = None


@router.post("/check-answer", dependencies=[Depends(require_token)])
def check_answer(inp: CheckIn):
    """Clean the agent's answer and return the complete chat_logs record for it."""
    import json as _json
    import time as _time
    ctx = context()
    observations, pages = [], []
    for s in inp.steps:
        if not isinstance(s, dict):
            continue
        obs = s.get("observation", "")
        observations.append(obs if isinstance(obs, str) else _json.dumps(obs, ensure_ascii=False))
        action = s.get("action") or {}
        tool_input = action.get("toolInput") or {}
        if isinstance(tool_input, str):
            try:
                tool_input = _json.loads(tool_input)
            except ValueError:
                tool_input = {}
        if action.get("tool") == "read_page" and isinstance(tool_input, dict) and tool_input.get("path"):
            pages.append(str(tool_input["path"]))
    text, removed = check_answer_text(inp.answer.strip(), ctx["text"] + " " + " ".join(observations))
    return {
        "output": text.strip() or FALLBACK_ANSWER, "outcome": "answered",
        "session_id": inp.session_id, "question": inp.question, "guard_flags": None,
        "sanitized": {"removed": removed} if removed else None,
        "tool_calls": len(inp.steps), "pages_read": pages,
        "latency_ms": int(_time.time() * 1000) - inp.started_at if inp.started_at else None,
        "model": inp.model, "kb_version": ctx["version"],
    }


@router.get("/page", dependencies=[Depends(require_token)])
def page(path: str = Query(..., description="e.g. concepts/ways-of-giving.md"),
         offset: int = Query(0, ge=0), max_chars: int = Query(PAGE_CHARS, ge=1000, le=120_000)):
    p = resolve(path)
    if not p.exists():
        raise HTTPException(404, f"no such page: {path}")
    rel = rel_of(p)
    meta, body = okf.split_frontmatter(p.read_text(encoding="utf-8"))
    if not servable(rel, meta):
        raise HTTPException(404, f"page not approved yet: {rel}")
    body = for_bot(body)
    window = body[offset:offset + max_chars]
    end = offset + len(window)
    if end < len(body):                       # cut at a heading/paragraph, not mid-sentence
        cut = max(window.rfind("\n#"), window.rfind("\n\n"))
        if cut > max_chars // 2:
            window, end = window[:cut], offset + cut
    return {
        "path": rel, "title": meta.get("title"), "type": meta.get("type"),
        "url": meta.get("resource"), "modified": meta.get("modified") or meta.get("timestamp"),
        "verified": meta.get("verified"), "status": meta.get("status"),
        "content": window, "offset": offset, "total_chars": len(body),
        "next_offset": end if end < len(body) else None,
    }


@router.get("/search", dependencies=[Depends(require_token)])
def search(q: str = Query(..., min_length=2), type: Optional[str] = None,
           tier: Optional[str] = Query(None, pattern="^(concepts|faq|sources)$"),
           limit: int = Query(8, ge=1, le=25)):
    """Which whole pages to open. Strict match first, looser passes fill up."""
    where = ["docs MATCH ?", "servable = 1"]
    args: list = []
    if type:
        where.append("type = ?"); args.append(type)
    if tier:
        where.append("tier = ?"); args.append(tier)
    sql = ("SELECT path, title, description, url, modified, type, tier,"
           " bm25(docs, 10.0, 5.0, 3.0, 1.0) AS score,"
           " snippet(docs, 3, '**', '**', ' … ', 18) AS snip"
           f" FROM docs WHERE {' AND '.join(where)} ORDER BY score LIMIT ?")
    seen, hits = set(), []
    terms = query_terms(q)
    with db() as con:
        # Pass -1: pages whose TITLE carries two or more of the visitor's words ("WINGS
        # Scholarships" for a long WINGS question). Long PDFs contain nearly every word of a
        # long question and would otherwise fill the strict pass before any titled page.
        if terms:
            tq = "title : (" + " OR ".join(_fts_term(t) for t in terms) + ")"
            need = min(2, len(terms))
            idf = _idf(con, terms)
            recent = bool(RECENT & set(re.findall(r"\w+", q.lower())))
            titled = []
            for r in con.execute(sql, [tq, *args, 80]).fetchall():
                matched = [t for t in terms if _in_title(t, r[1])]
                if len(matched) >= need:
                    w = round(sum(idf[t] for t in matched), 1)
                    tie = -int(re.sub(r"\D", "", r[4] or "")[:8] or 0) if recent else r[7] * TIER_BOOST.get(r[6], 1.0)
                    titled.append((-w, tie, r[7] * TIER_BOOST.get(r[6], 1.0), r))
            for _w, _tie, sc, r in sorted(titled, key=lambda x: (x[0], x[1]))[:3]:
                seen.add(r[0])
                hits.append({"path": r[0], "title": r[1], "description": r[2], "url": r[3] or None,
                             "modified": r[4] or None, "type": r[5], "tier": r[6],
                             "snippet": r[8], "_score": sc, "_pass": -1})
        for pass_no, fq in enumerate(query_passes(q)):
            if len(hits) >= limit:
                break
            for r in con.execute(sql, [fq, *args, limit * 3]).fetchall():
                if r[0] in seen:
                    continue
                seen.add(r[0])
                hits.append({"path": r[0], "title": r[1], "description": r[2], "url": r[3] or None,
                             "modified": r[4] or None, "type": r[5], "tier": r[6],
                             "snippet": r[8],
                             # bm25 is negative: bigger magnitude = better. A page titled with the
                             # visitor's words ("WINGS Scholarships") beats long PDFs that only mention them.
                             "_score": r[7] * TIER_BOOST.get(r[6], 1.0) * (1 + 0.5 * title_hits(r[1], q)),
                             "_pass": pass_no})
    if RECENT & set(re.findall(r"\w+", q.lower())):
        # "latest newsletter": among equally relevant matches, newest first
        hits.sort(key=lambda h: (h["_pass"], -int(re.sub(r"\D", "", h["modified"] or "")[:8] or 0)))
    else:
        hits.sort(key=lambda h: (h["_pass"], h["_score"]))
    for h in hits:
        h.pop("_score"); h.pop("_pass")
    return {"query": q, "results": hits[:limit]}


@router.get("/list", dependencies=[Depends(require_token)])
def listing(folder: str = Query(..., description="e.g. sources/awards, faq, concepts")):
    folder = folder.strip("/")
    if folder == "concepts":
        rows = []
        for p in sorted((KB_DIR / "concepts").glob("*.md")):
            m, _ = okf.split_frontmatter(p.read_text(encoding="utf-8"))
            if servable(rel_of(p), m):
                rows.append(f"- [{m.get('title', p.stem)}]({p.name}) — {m.get('description', '')}")
        return {"folder": folder, "content": "# Topic pages\n\n" + ("\n".join(rows) or "- (none approved yet)")}
    p = resolve(f"{folder}/index.md")
    if not p.exists():
        raise HTTPException(404, f"no listing for {folder}")
    _, body = okf.split_frontmatter(p.read_text(encoding="utf-8"))
    return {"folder": folder, "content": body.strip()}


# ---------------------------------------------------------------- donor wall
# Rows parsed from https://acr.iitbombay.org/donor-wall/ by scrape_site.parse_donor_wall,
# written by the sync (sync.refresh_donor_wall). Counting donors by batch/department/degree
# must be exact, so it is a filter here, not something the model tallies from a long page.
DONORS_JSON = "sources/rosters/donor-wall.json"
DONOR_WALL_URL = "https://acr.iitbombay.org/donor-wall/"
_donor_cache: dict = {}
DEPT_ALIASES = {   # what visitors type -> a word in the canonical department name
    "ee": "electrical", "elec": "electrical", "cse": "computer", "cs": "computer", "comp": "computer",
    "me": "mechanical", "mech": "mechanical", "che": "chemical", "chem": "chemical", "ce": "civil",
    "aero": "aerospace", "mems": "metallurg", "meta": "metallurg", "metallurgy": "metallurg",
    "mm": "metallurg", "ep": "engineering physics", "bsbe": "bioscience", "bio": "bioscience",
    "hss": "humanities", "idc": "industrial design", "design": "industrial design",
    "ieor": "operations research", "som": "management", "sjmsom": "management", "mba": "management",
    "ctara": "rural", "csre": "resources", "cese": "environmental", "maths": "mathematics", "math": "mathematics"}
HONORIFIC = re.compile(r"^((mr|mrs|ms|dr|prof|late|shri|smt|padma shri awardee)\.?\s+)+", re.I)


def load_donors() -> list[dict]:
    p = KB_DIR / DONORS_JSON
    try:
        key = p.stat().st_mtime_ns
    except OSError:
        return []
    if _donor_cache.get("key") != key:
        _donor_cache.update(key=key, rows=json.loads(p.read_text(encoding="utf-8")))
    return _donor_cache["rows"]


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9&]", "", s.lower())


def _person(name: str) -> str:
    return _squash(HONORIFIC.sub("", name))


def _dept_match(want: str, have: Optional[str]) -> bool:
    if not have:
        return False
    w = want.lower().strip()
    w = DEPT_ALIASES.get(_squash(w), w)
    w = re.sub(r"\bengg\b\.?", "engineering", w)
    return all(t in have.lower() for t in re.findall(r"[a-z&]+", w) if t not in ("and", "of", "dept", "department"))


def _degree_match(want: str, have: Optional[str]) -> bool:
    return bool(have) and _squash(want).replace("masters", "m").replace("phd/dphil", "phd") in _squash(have)


@router.get("/donors", dependencies=[Depends(require_token)])
def donors(year_from: Optional[str] = Query(None, description="e.g. 1990"),
           year_to: Optional[str] = Query(None, description="e.g. 1995 (same as year_from for one batch)"),
           department: Optional[str] = None, degree: Optional[str] = None,
           circle: Optional[str] = None, name: Optional[str] = None,
           limit: int = Query(300, ge=0, le=1200)):
    """Exact filter + count over the Donor Wall. Every filter is optional; they combine (AND).
    A year range matches a donor if any graduation year on their card is in it.
    Params are lenient strings: the n8n agent tool sends "" or 0 for filters it leaves out."""
    def year(v):
        m = re.search(r"\b(19|20)\d{2}\b", str(v or ""))
        return int(m.group(0)) if m else None

    def text(v):
        v = str(v or "").strip()
        return None if v.lower() in ("", "0", "any", "all", "none", "null", "undefined") else v

    year_from, year_to = year(year_from), year(year_to)
    department, degree, circle, name = map(text, (department, degree, circle, name))
    rows = load_donors()
    if not rows:
        raise HTTPException(503, "donor wall data not built yet (run /kb/sync)")
    if year_from and year_to and year_from > year_to:
        year_from, year_to = year_to, year_from
    yr_given = year_from is not None or year_to is not None
    lo, hi = year_from or 0, year_to or 9999
    tests = {
        "year": (lambda r: any(lo <= y <= hi for y in r.get("years") or [])) if yr_given else None,
        "department": (lambda r: _dept_match(department, r.get("department"))) if department else None,
        "degree": (lambda r: _degree_match(degree, r.get("degree"))) if degree else None,
        "circle": (lambda r: _squash(circle).replace("circle", "") in _squash(r["circle"])) if circle else None,
        "name": (lambda r: _person(name) in _person(r["name"])) if name else None,
    }
    tests = {k: f for k, f in tests.items() if f}
    hits = [r for r in rows if all(f(r) for f in tests.values())]
    # Same filters minus the year: donors who match everything else but show no year on the site.
    no_year = [r for r in rows if not r.get("years") and r["type"] != "corporate"
               and all(f(r) for k, f in tests.items() if k != "year")] if yr_given else []

    def counts(key):
        c: dict = {}
        for r in hits:
            k = r.get(key) or "(not shown)"
            c[k] = c.get(k, 0) + 1
        return dict(sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0]))))

    out = {
        "filters": {k: v for k, v in {"year_from": year_from, "year_to": year_to, "department": department,
                                      "degree": degree, "circle": circle, "name": name}.items() if v is not None},
        "count": len(hits),
        "unique_people": len({_person(r["name"]) for r in hits}),
        "by_circle": counts("circle"), "by_batch_year": counts("batch_year"),
        "by_department": counts("department"), "by_degree": counts("degree"),
        "donors": [{k: r[k] for k in ("name", "circle", "years", "degree", "department", "note", "cause")
                    if r.get(k)} | ({"type": r["type"]} if r["type"] != "individual" else {})
                   for r in hits[:limit]],
        "truncated": len(hits) > limit,
        "source": DONOR_WALL_URL,
        "notes": ["count = listings; a person in two circles is listed twice (see unique_people)",
                  "a joint listing (e.g. a couple) is one listing",
                  "Giving Circle and Annual Contributors years are the batch year they are listed under"],
    }
    if no_year:
        out["without_year_on_site"] = [r["name"] for r in no_year]
    if not hits:   # tell the model which values exist instead of letting it report "0"
        valid = {}
        for key, field in (("department", "department"), ("degree", "degree"), ("circle", "circle")):
            if key in tests and not any(tests[key](r) for r in rows):
                valid[key] = sorted({r[field] for r in rows if r.get(field)})
        if valid:
            out["valid_values"] = valid
    return out


# ---------------------------------------------------------------- write routes
class SourceIn(BaseModel):
    folder: str = Field(..., pattern=r"^[a-z0-9_]+$", description="WP type, e.g. page, news, awards")
    slug: str = Field(..., pattern=r"^[A-Za-z0-9._-]+$")
    markdown: str = Field(..., min_length=1)
    url: str
    title: Optional[str] = None
    post_id: Optional[int] = None
    published: Optional[str] = None
    modified: Optional[str] = None
    tags: list[str] = []


@router.put("/source", dependencies=[Depends(require_token)])
def put_source(inp: SourceIn):
    """Sync job (Workflow A): one changed WP item -> sources/<folder>/<slug>.md.
    Replaces the file, refreshes the folder listing and search index, and flags every
    concept built from this URL as stale. No chunking, no embedding."""
    meta_in = {"url": inp.url, "title": inp.title, "post_id": inp.post_id,
               "published": inp.published, "modified": inp.modified, "tags": inp.tags}
    with write_lock():
        r = write_source(inp.folder, inp.slug, inp.markdown, meta_in)
        okf.write_folder_index(KB_DIR / "sources" / inp.folder)
        if r["created"]:
            okf.write_root_index(KB_DIR)
        git_commit(f"{'add' if r['created'] else 'update'} {r['path']}")
    return r


def write_source(folder: str, slug: str, markdown: str, meta_in: dict) -> dict:
    """Write one source page + update its search entry + flag dependent concepts stale.
    Caller holds write_lock() and refreshes folder/root indexes + commits (so a sync batch
    does that once, not per page)."""
    # slugs come from URL paths and may carry %-encoded unicode (e.g. "...plus%c2%b2-ignite");
    # resolve() below still refuses anything that escapes the bundle.
    if not re.fullmatch(r"[a-z0-9_]+", folder) or not re.fullmatch(r"[A-Za-z0-9._%~-]+", slug.removesuffix(".md")) \
            or slug.startswith("."):
        raise HTTPException(400, f"bad folder/slug: {folder}/{slug}")
    body = markdown.strip()
    if not body.startswith("# "):
        body = f"# {meta_in.get('title') or slug}\n\n{body}"
    meta = okf.source_doc(meta_in, body, folder)
    p = resolve(f"sources/{folder}/{slug}")
    existed = p.exists()
    if existed and p.read_text(encoding="utf-8") == okf.dump(meta, body):
        return {"path": rel_of(p), "created": False, "changed": False, "stale_concepts": []}
    okf.write_atomic(p, okf.dump(meta, body))
    with _lock, db() as con:
        _index_one(con, p)
        stale = mark_concepts_stale(con, meta_in.get("url"))
    return {"path": rel_of(p), "created": not existed, "changed": True, "stale_concepts": stale}


class PageIn(BaseModel):
    path: str
    content: str = Field(..., min_length=10, description="full file incl. OKF frontmatter")


@router.put("/page", dependencies=[Depends(require_token)])
def put_page(inp: PageIn):
    """Write a whole OKF file (concept recompiles, team-approved edits)."""
    meta, _ = okf.split_frontmatter(inp.content)
    if not meta.get("type"):
        raise HTTPException(422, "content must start with OKF frontmatter containing 'type'")
    p = resolve(inp.path)
    with write_lock():
        existed = p.exists()
        okf.write_atomic(p, inp.content if inp.content.endswith("\n") else inp.content + "\n")
        with _lock, db() as con:
            _index_one(con, p)
        if p.parent.parent.name == "sources":
            okf.write_folder_index(p.parent)
        okf.write_root_index(KB_DIR)
        git_commit(f"{'update' if existed else 'add'} {rel_of(p)}")
    return {"path": rel_of(p), "created": not existed}


@router.delete("/page", dependencies=[Depends(require_token)])
def delete_page(path: str):
    """Sync job (Workflow A2): page unpublished on WordPress."""
    p = resolve(path)
    if not p.exists():
        raise HTTPException(404, f"no such page: {path}")
    meta, _ = okf.split_frontmatter(p.read_text(encoding="utf-8"))
    rel = rel_of(p)
    with write_lock():
        p.unlink()
        with _lock, db() as con:
            con.execute("DELETE FROM docs WHERE path = ?", (rel,))
            con.execute("DELETE FROM concept_sources WHERE concept = ?", (rel,))
            stale = mark_concepts_stale(con, meta.get("resource"))
        if p.parent.parent.name == "sources":
            okf.write_folder_index(p.parent)
        okf.write_root_index(KB_DIR)
        git_commit(f"delete {rel}")
    return {"deleted": rel, "stale_concepts": stale}


class FaqIn(BaseModel):
    rows: list[dict] = Field(..., min_length=1, description=f"keys: {', '.join(okf.FAQ_FIELDS)}")
    sheet_name: str = "Chatbot FAQ ACR"


@router.put("/faq", dependencies=[Depends(require_token)])
def put_faq(inp: FaqIn):
    """Sync job (Workflow B): the whole FAQ sheet -> faq/ (full refresh)."""
    with write_lock():
        try:
            cats = okf.write_faq(inp.rows, KB_DIR / "faq", inp.sheet_name)
        except ValueError as e:
            raise HTTPException(422, str(e))
        okf.write_root_index(KB_DIR)
        with _lock, db() as con:
            con.execute("DELETE FROM docs WHERE tier = 'faq'")
            for p in (KB_DIR / "faq").glob("*.md"):
                _index_one(con, p)
        git_commit("refresh FAQ from sheet")
    return {"categories": len(cats), "answers": sum(cats.values())}


@router.post("/reindex", dependencies=[Depends(require_token)])
def reindex():
    with write_lock():
        okf.write_root_index(KB_DIR)
        n = reindex_all()
    return {"indexed": n}


@router.get("/stale", dependencies=[Depends(require_token)])
def stale():
    """Concepts whose sources changed since they were compiled (input to recompile job)."""
    out = []
    for p in sorted((KB_DIR / "concepts").glob("*.md")):
        m, _ = okf.split_frontmatter(p.read_text(encoding="utf-8"))
        if m.get("status") == "stale":
            out.append({"path": rel_of(p), "title": m.get("title"), "sources": m.get("sources")})
    return {"stale": out}


def startup() -> None:
    """Build the search index on boot if it is missing or empty."""
    if not KB_DIR.exists():
        return
    data_dir = KB_INDEX_DB.parent
    for d in (data_dir, KB_DIR):
        if not os.access(d, os.W_OK):
            st = d.stat()
            raise RuntimeError(
                f"{d} is owned by uid {st.st_uid}:{st.st_gid} but the service runs as "
                f"uid {os.getuid()}:{os.getgid()} and cannot write to it. On the host run: "
                f"sudo chown -R <KB_UID>:<KB_GID> <data dir>  (README step 2), then restart.")
    try:
        with db() as con:
            n = con.execute("SELECT count(*) FROM docs").fetchone()[0]
    except sqlite3.DatabaseError:
        KB_INDEX_DB.unlink(missing_ok=True)
        n = 0
    if n == 0:
        with write_lock():
            reindex_all()
