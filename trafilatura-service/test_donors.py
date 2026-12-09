"""Donor Wall: parser, /kb/donors filters, and sync rebuild rules. Self-contained (no bundle
needed): a small synthetic page that copies each circle's real card markup.

  uv run --python 3.12 --with-requirements requirements.txt --with pytest --with httpx \
      python -I -m pytest -q test_donors.py

Optional: DONOR_WALL_HTML=/path/to/saved/donor-wall.html also checks the live page's counts.
"""
import importlib
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "site-scrape"))   # the real scraper, not trafilatura-service/scrape_site.py
import scrape_site as ss  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}


# ---------------------------------------------------------------- synthetic page
def big_card(sid, i, name, l1, l2):          # Chairman's / Director's Circle
    return (f'<div class="f-col" id="{sid}-p{i}"><a href="#{sid}-{i}" class="dc-box popup-modal">'
            f'<div class="dc-details"><div class="dc-head"><h2 class="hdn_24_sb"> {name} </h2>'
            f'<div class="txt_16_r borderColor clamp"><p>Short bio.</p></div>'
            f'<div class="button link"><span>Read More</span><span>Read More</span></div></div>'
            f'<div class="dc-footer"><p class="txt_18_m borderColor"> {l1} </p>'
            f'<p class="txt_18_m dblue"> {l2} </p></div></div></a></div>')


def modal(sid, i, name):
    return f'<div id="{sid}-{i}" class="mfp-hide"><h2>{name}</h2><p>Full story of {name}.</p></div>'


def dean_card(i, name, l1, l2, cause=""):   # Dean's / Leadership Circle (theme leaves placeholder comments)
    return (f'<div class="f-col list-item" id="d{i}"><div class="dean-box"><div class="db-img-wrap">'
            f'<p class="dean-details white txt_18_m"> {cause} <!-- Cause Name --> </p></div>'
            f'<div class="dc-od db-other-details"><p class="hdn_24_sb"> <!-- Corina McCoy --> {name} </p>'
            f'<p class="txt_18_r dblue"> <!-- 2003 - B.Tech. <br> Computer Science & Engg. --> {l1} <br> {l2} </p>'
            f'<p class="dean-details dblue txt_18_r"> <!-- Cause Name --> {cause} </p></div></div></div>')


def giving_card(i, name, line):
    return (f'<div class="f-col list-item" id="g{i}"><div class="dean-box"><div class="dc-od">'
            f'<p class="hdn_24_sb "> {name} </p><p class="txt_18_r dblue "> {line} </p></div></div></div>')


def annual_card(i, name, line=""):
    return (f'<div class="f-col" id="a{i}"><div class="donor-content"><h2 class="hdn_30_m donor-name"> {name} </h2>'
            f'<p class="txt_20_r"> {line} </p><p class="txt_18_m borderColor"> </p></div></div>')


def accordion(groups):
    return '<div class="accordion">' + "".join(
        f'<div class="accordion-section"><a href="#x{n}" class="accordion-section-title">{title} '
        f'<span class="toggle"></span></a><div id="x{n}" class="accordion-section-content">'
        f'<div class="f-row">{"".join(cards)}</div></div></div>'
        for n, (title, cards) in enumerate(groups)) + "</div>"


def section(sid, title, inner):
    return f'<section id="{sid}"><h2 class="hdn_48_sb">{title}</h2><div class="section-body">{inner}</div></section>'


def wall_html(extra_annual=()):
    chair = [("Mr. Nandan Nilekani", "B. Tech. - 1978", "Electrical Engineering"),
             ("Ms. Rekha Koita", "B. Tech. - 1992", "Metallurgical Engineering & Material Science"),
             ("Mr. Rizwan Koita", "B. Tech. - 1992", "Co-Founder - CitiusTech & Koita Foundation"),
             ("Dr. Shridhar Shukla", "Electrical Engineering", "B. Tech. – 1983")]   # flipped order
    direc = [("Mr. Beerud Sheth", "B. Tech. - 1991", "Computer Science & Engineering"),
             ("Mr. Hem Agrawal and Mrs. Lynette Agrawal", "", "")]
    body = (section("chairman", "Chairman's Circle",
                    "".join(big_card("chairman", i, *c) for i, c in enumerate(chair, 1)))
            + section("director", "Director's Circle",
                      "".join(big_card("director", i, *c) for i, c in enumerate(direc)))
            + section("dean", "Dean's Circle",
                      dean_card(1, "Mr. Dilip Bhagwat", "1971 - B. Tech.", "Aerospace Engineering", "Auto Clay Lab")
                      + dean_card(2, "Mr. Abhay Pandey", "1993 - M.Tech.", "Computer Science & Engg.")
                      + dean_card(4, "Prof. S. P. Sukhatme", "Former Director", "IIT Bombay - 1995 - 2000"))
            + section("leadership", "Leadership Circle",
                      dean_card(3, "Mr. D C Agrawal", "1969 - B. Tech.", "Mechanical Engineering"))
            + section("giving-circle", "Giving Circle", accordion([
                ("Well Wisher", [giving_card(1, "Ms. Veena Joshi", "Well Wisher")]),
                ("1990", [giving_card(2, "Mr. Raj Shah", "Dual Degree - Electrical Engineering")]),
                ("1995", [giving_card(3, "Ms. Asha Rao", "B.Tech. - Chemical Engineering")])]))
            + section("annual-contributors", "Annual Contributors", accordion([
                ("2022", [annual_card(1, "Dr. Suchismita Das", "Ph.D. / D.Phil. - Physics")]),
                ("1992", [annual_card(2, "Ms. Rekha Koita", "B.Tech. - Metallurgical Engineering & Materials Science"),
                          annual_card(3, "Mr. Kiran Mehta", "M.Sc. / S.M. - Chemistry"), *extra_annual]),
                ("Corporate", [annual_card(4, "Bank of Baroda")])])))
    modals = "".join(modal("chairman", i, c[0]) for i, c in enumerate(chair, 1)) + \
        "".join(modal("director", i, c[0]) for i, c in enumerate(direc))
    return f"<html><body><main>{body}</main>{modals}</body></html>"


# ---------------------------------------------------------------- parser
def test_parser_reads_every_circle_and_card_layout():
    rows = ss.parse_donor_wall(wall_html())
    by = {(r["circle"], r["name"]): r for r in rows}
    assert len(rows) == 17
    suk = by[("Dean's Circle", "Prof. S. P. Sukhatme")]                 # tenure years are not a batch
    assert suk["years"] == [] and "1995–2000" in suk["note"]
    assert [c for c in ss.DONOR_CIRCLES.values()] == list(dict.fromkeys(r["circle"] for r in rows))
    n = by[("Chairman's Circle", "Mr. Nandan Nilekani")]
    assert (n["years"], n["degree"], n["department"]) == ([1978], "B.Tech", "Electrical Engineering")
    assert n["bio"] == "Full story of Mr. Nandan Nilekani."                 # from the modal, no "Read More"
    assert by[("Chairman's Circle", "Dr. Shridhar Shukla")]["years"] == [1983]    # flipped footer
    rk = by[("Chairman's Circle", "Mr. Rizwan Koita")]
    assert rk["department"] is None and rk["note"].startswith("Co-Founder")  # job title is not a department
    assert by[("Chairman's Circle", "Ms. Rekha Koita")]["department"] == "Metallurgical Engineering & Materials Science"
    d = by[("Dean's Circle", "Mr. Dilip Bhagwat")]                     # placeholder comments ignored
    assert (d["years"], d["degree"], d["department"], d["cause"]) == ([1971], "B.Tech", "Aerospace Engineering", "Auto Clay Lab")
    assert by[("Dean's Circle", "Mr. Abhay Pandey")]["department"] == "Computer Science & Engineering"
    g = by[("Giving Circle", "Mr. Raj Shah")]                           # year from the accordion heading
    assert (g["years"], g["degree"]) == ([1990], "Dual Degree")
    assert by[("Giving Circle", "Ms. Veena Joshi")]["type"] == "well_wisher"
    assert by[("Annual Contributors", "Bank of Baroda")]["type"] == "corporate"
    assert by[("Annual Contributors", "Mr. Kiran Mehta")]["degree"] == "M.Sc"
    hem = by[("Director's Circle", "Mr. Hem Agrawal and Mrs. Lynette Agrawal")]
    assert hem["years"] == [] and hem["batch_year"] is None


def test_page_markdown_has_circle_tables_and_profiles():
    md = ss.donor_wall_md(ss.parse_donor_wall(wall_html()))
    for c in ss.DONOR_CIRCLES.values():
        assert f"## {c}" in md
    assert "| Mr. Raj Shah | 1990 | Dual Degree | Electrical Engineering |  |" in md
    assert "### Mr. Nandan Nilekani (Chairman's Circle)" in md and "Full story of" in md
    assert "- Bank of Baroda" in md
    assert md.count("Mr. Nandan Nilekani") == 3                         # table row + profile heading + bio
    assert "Short bio." not in md                                       # card excerpt not repeated


def test_rebuild_refused_when_list_shrinks_or_a_circle_vanishes():
    rows = ss.parse_donor_wall(wall_html())
    assert ss.donor_wall_problem([], rows) is None
    assert "no donors parsed" in ss.donor_wall_problem(rows, [])
    assert "only 3" in ss.donor_wall_problem(rows, rows[:3])
    no_dean = [r for r in rows if r["circle"] != "Dean's Circle"]
    assert "Dean's Circle" in ss.donor_wall_problem(rows, no_dean)


@pytest.mark.skipif(not os.environ.get("DONOR_WALL_HTML"), reason="set DONOR_WALL_HTML to a saved live page")
def test_live_page_card_counts():
    rows = ss.parse_donor_wall(Path(os.environ["DONOR_WALL_HTML"]).read_bytes())
    counts = {c: sum(r["circle"] == c for r in rows) for c in ss.DONOR_CIRCLES.values()}
    assert all(counts.values()), counts
    assert ss.donor_wall_problem([], rows) is None


# ---------------------------------------------------------------- service fixtures
class Resp:
    def __init__(self, status=200, data=None, content=b""):
        self.status_code, self._data, self.content = status, data, content
        self.headers = {"X-WP-TotalPages": "1"}

    def json(self):
        return self._data


class FakeWP:
    def __init__(self):
        self.html = wall_html().encode()
        self.dean_items = []

    def api_all(self, base, params=None):
        if base == "dean_circle":
            since = (params or {}).get("modified_after")
            return [dict(i) for i in self.dean_items if not since or i["modified"] > since]
        return []

    def get(self, url, timeout=60, **kw):
        if url.endswith("/types"):
            return Resp(data={"page": {"rest_base": "pages"}, "dean_circle": {"rest_base": "dean_circle"}})
        if url == ss.DONOR_WALL_URL:
            return Resp(content=self.html)
        return Resp(status=404)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    kb = tmp_path / "knowledge"
    (kb / "faq").mkdir(parents=True)
    (kb / "index.md").write_text("---\ntype: index\ntitle: Root\n---\n\n# Root\n\n## Concepts\n")
    monkeypatch.setenv("KB_DIR", str(kb))
    monkeypatch.setenv("KB_INDEX_DB", str(tmp_path / "idx.sqlite"))
    monkeypatch.setenv("KB_TOKEN", "test-token")
    monkeypatch.setenv("KB_GIT", "1")
    import knowledge, sync, app  # noqa: E401
    importlib.reload(knowledge); importlib.reload(sync); importlib.reload(app)
    wp = FakeWP()
    monkeypatch.setattr(ss, "load_taxonomies", lambda: {})
    monkeypatch.setattr(ss, "api_all", wp.api_all)
    monkeypatch.setattr(ss.session, "get", wp.get)
    monkeypatch.setattr(sync, "_ss", lambda: ss)
    from fastapi.testclient import TestClient
    with TestClient(app.app) as c:
        c.kb, c.wp = kb, wp
        yield c


def donors(client, **params):
    r = client.get("/kb/donors", params=params, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def test_first_sync_builds_donor_list_and_filters_are_exact(client):
    rep = client.post("/kb/sync", headers=AUTH, json={}).json()
    assert rep["donor_wall"]["donors"] == 17 and rep["donor_wall"]["changed"], rep
    assert (client.kb / "sources/rosters/donor-wall.json").exists()
    page = (client.kb / "sources/page/donor-wall.md").read_text()
    assert "## Dean's Circle" in page and "resource: https://acr.iitbombay.org/donor-wall/" in page

    r = donors(client, year_from=1990, year_to=1995)
    names = sorted(d["name"] for d in r["donors"])
    assert names == ["Mr. Abhay Pandey", "Mr. Beerud Sheth", "Mr. Kiran Mehta", "Mr. Raj Shah",
                     "Mr. Rizwan Koita", "Ms. Asha Rao", "Ms. Rekha Koita", "Ms. Rekha Koita"]
    assert r["count"] == 8 and r["unique_people"] == 7                   # Rekha Koita is in two circles
    assert r["by_circle"]["Chairman's Circle"] == 2
    assert "Mr. Hem Agrawal and Mrs. Lynette Agrawal" in r["without_year_on_site"]
    assert donors(client, department="EE")["count"] == 3                  # alias -> Electrical Engineering
    assert donors(client, department="computer science", year_from=1993)["count"] == 1
    assert donors(client, degree="phd")["donors"][0]["name"] == "Dr. Suchismita Das"
    assert donors(client, circle="dean's", degree="M.Tech")["count"] == 1
    assert donors(client, name="koita")["count"] == 3
    # the n8n tool sends "" / 0 for filters the model leaves out
    assert donors(client, year_from="1990", year_to="1990", department="", degree="0", circle="", name="")["count"] == 1
    assert donors(client, year_from="", year_to="")["count"] == 17
    miss = donors(client, department="Underwater Basket Weaving")
    assert miss["count"] == 0 and "Electrical Engineering" in miss["valid_values"]["department"]


def test_roster_change_rebuilds_donor_list_even_though_page_date_is_old(client):
    client.post("/kb/sync", headers=AUTH, json={})
    # A donor is added on WordPress: a new dean_circle item; /donor-wall/ itself is not "modified".
    client.wp.html = wall_html(extra_annual=[annual_card(9, "Mr. New Donor", "B.Tech. - Civil Engineering")]).encode()
    client.wp.dean_items = [{"id": 5, "slug": "new-donor", "link": "https://acr.iitbombay.org/dean_circle/new-donor/",
                             "type": "dean_circle", "title": {"rendered": "Mr. New Donor"},
                             "date": "2099-01-01T00:00:00", "modified": "2099-01-01T00:00:00"}]
    rep = client.post("/kb/sync", headers=AUTH, json={}).json()
    assert rep["donor_wall"]["changed"] and rep["donor_wall"]["donors"] == 18
    assert donors(client, name="new donor")["count"] == 1
    # nothing changed on the site -> the nightly reconcile rebuild is a no-op
    assert client.post("/kb/reconcile", headers=AUTH, json={}).json()["donor_wall"]["changed"] is False


def test_broken_fetch_keeps_previous_list(client):
    client.post("/kb/sync", headers=AUTH, json={})
    before = (client.kb / "sources/rosters/donor-wall.json").read_text()
    client.wp.html = section("chairman", "Chairman's Circle",
                             big_card("chairman", 1, "Mr. Nandan Nilekani", "B. Tech. - 1978", "EE")).encode()
    rep = client.post("/kb/reconcile", headers=AUTH, json={}).json()
    assert "refused" in rep["donor_wall"]["error"]
    assert (client.kb / "sources/rosters/donor-wall.json").read_text() == before
    assert donors(client)["count"] == 17
    # explicit override after a human checked the site
    rep = client.post("/kb/reconcile", headers=AUTH, json={"donor_wall_force": True}).json()
    assert rep["donor_wall"]["changed"] and donors(client)["count"] == 1


def test_donors_needs_token_and_data(client):
    assert client.get("/kb/donors").status_code == 401
    assert client.get("/kb/donors", headers=AUTH).status_code == 503        # not built yet
