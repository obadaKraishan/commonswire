"""The gated companion on invented feeds: no request leaves the test, and every text is invented."""

from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone

import pytest

from commonswire.cli import main
from commonswire.feeds import FULL_TEXT_MIN_WORDS, NotAFeed, parse_date, parse_feed
from commonswire.http import PoliteClient, UsageLog
from commonswire.ncnd import (
    COLUMNS,
    MIN_GAP,
    FeedEntry,
    NcNdError,
    NetworkPacer,
    Store,
    build,
    check,
    clear_refusal,
    feeds_from_page,
    pull,
    read_rows,
    robots_evidence,
    third_party_reason,
    write_feeds,
)
from commonswire.ncnd_card import CHECKBOX, TERMS, card
from commonswire.schema import article_id, text_hash
from commonswire.sources import load_sources
from fakes import CONNECTION_ERROR, FakeClock, FakeTransport
from test_sources import row, write_csv

ALPHA = "https://alpha.example.org"
BETA = "https://beta.example.org"
NATION = "https://nation.example.org"
SENTENCE = (
    "<p>The invented council of an invented town met on an invented Tuesday to talk about "
    "an invented bridge and its invented budget.</p>"
)
BODY = SENTENCE * 6  # about 130 words: full text
NOW = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
NEXT = datetime(2026, 12, 1, 13, 41, tzinfo=timezone.utc)


def gated(sid, name, home, **over):
    base = {
        "source_id": sid,
        "name": name,
        "homepage": f"{home}/",
        "license": "CC-BY-NC-ND-4.0",
        "license_url": f"{home}/republishing-guidelines/",
        "quote_license": "",
        "quote_attribution": "",
        "access": "rss",
        "credit_line": "{title}, by {authors}, {source} (" + home + "), {url}, {license}",
        "status": "include_gated",
        "reason_code": "written_permission_gated",
        "reason": "Used with the network's written permission of 2026-11-23, in the gated "
        "companion only.",
        "third_party_rule": "partner stories sit under /repub/",
    }
    base.update(over)
    return row(**base)


def registry(tmp_path):
    rows = [
        gated("alpha", "Alpha Reflector", ALPHA),
        gated("beta", "Beta Beacon", BETA),
        gated("nation", "Nation Desk", NATION),
        row(
            source_id="gamma",
            name="Gamma Courier",
            homepage="https://gamma.example.org/",
            license="CC-BY-NC-ND-4.0",
            quote_license="",
            status="pending",
            reason_code="nc_or_nd",
            reason="Is bulk use allowed?",
        ),
    ]
    return write_csv(tmp_path, rows)


def item(path, *, host=ALPHA, title="An invented headline", creators=("Ana Invented",),
         date="Mon, 30 Nov 2026 12:00:00 +0000", html=BODY, cats=("Invented Politics",),
         desc="A short invented summary."):  # fmt: skip
    return {
        "link": f"{host}/{path}/",
        "title": title,
        "creators": creators,
        "date": date,
        "html": html.replace("Tuesday", f"Tuesday ({path})", 1),
        "cats": cats,
        "desc": desc,
    }


def rss(items, channel_link=ALPHA):
    out = [
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
        'xmlns:content="http://purl.org/rss/1.0/modules/content/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>Invented</title>'
        f"<link>{channel_link}</link>"
    ]
    for it in items:
        out.append(
            f"<item><title>{it['title']}</title><link>{it['link']}</link>"
            f"<guid>{it['link']}</guid><pubDate>{it['date']}</pubDate>"
            + "".join(f"<dc:creator><![CDATA[{c}]]></dc:creator>" for c in it["creators"])
            + "".join(f"<category><![CDATA[{c}]]></category>" for c in it["cats"])
            + f"<description><![CDATA[{it['desc']}]]></description>"
            f"<content:encoded><![CDATA[{it['html']}]]></content:encoded></item>"
        )
    out.append("</channel></rss>")
    return "".join(out)


def entries():
    return [
        FeedEntry("nation", "Nation Desk", "national", f"{NATION}/feed/localFeed", ""),
        FeedEntry("alpha", "Alpha Reflector", "state", f"{ALPHA}/feed/localFeed", ""),
        FeedEntry("beta", "Beta Beacon", "state", f"{BETA}/feed/localFeed", ""),
    ]


class World:
    def __init__(self, tmp_path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.tmp = tmp_path
        self.reg_path = registry(tmp_path)
        self.registry = load_sources(self.reg_path)
        self.store = Store(tmp_path / "store")
        write_feeds(self.store, entries(), page_sha256="0" * 64, read_on="2026-11-30")
        self.t = FakeTransport()
        for home in (ALPHA, BETA, NATION):
            self.t.add(f"{home}/robots.txt", (200, "User-agent: *\nDisallow: /wp-admin/\n"))

    def set(self, url, answer):
        """Replace a URL's answers (FakeTransport.add appends)."""
        self.t.routes[url] = [answer]

    def client(self):
        clock = FakeClock()
        pacer = NetworkPacer(
            self.tmp / "store" / "locks", MIN_GAP, clock=clock.time, sleep=clock.sleep
        )
        client = PoliteClient(
            usage_log=UsageLog(self.tmp / "store" / "logs" / "usage_log.csv"),
            pacer=pacer,
            transport=self.t,
            sleep=clock.sleep,
            jitter=lambda: 0.0,
            max_retries=0,
        )
        return client, clock

    def pull(self, day="2026-11-30", now=NOW):
        client, clock = self.client()
        res = pull(self.store, self.registry, client, now=now, day=day)
        return res, clock


def first_day(w):
    alpha_items = [
        item("2026/11/30/own-story"),
        item("2026/11/29/second-story", date="Sun, 29 Nov 2026 09:00:00 +0000"),
        item("repub/a-partner-story"),  # another outlet's story
        item(
            "2026/11/28/noted",
            html=BODY + "<p>This story was originally published by Invented Partner News.</p>",
            date="Sat, 28 Nov 2026 09:00:00 +0000",
        ),
        item("2026/11/27/no-byline", creators=(), date="Fri, 27 Nov 2026 09:00:00 +0000"),
        item("elsewhere", host="https://other.example.net"),
        item("2026/11/26/short", html="<p>Only a summary.</p>"),
    ]
    beta_items = [
        item("2026/11/30/beta-own", host=BETA, date="Mon, 30 Nov 2026 08:00:00 +0000"),
        item("2026/11/30/own-story"),  # alpha's story, also in beta's feed
    ]
    w.t.add(
        f"{ALPHA}/feed/localFeed",
        (200, rss(alpha_items), {"ETag": '"a1"', "Last-Modified": "Mon, 30 Nov 2026 12:00:00 GMT"}),
    )
    w.t.add(f"{BETA}/feed/localFeed", (200, rss(beta_items, BETA), {"ETag": '"b1"'}))
    w.t.add(f"{NATION}/feed/localFeed", (200, rss([], NATION)))
    return w.pull()


# ---------------------------------------------------------------- feeds.py


def test_parse_feed_reads_items_and_tells_full_text():
    feed = parse_feed(rss([item("a"), item("b", html="<p>Short.</p>", date="")]).encode())
    assert [i.link for i in feed.items] == [f"{ALPHA}/a/", f"{ALPHA}/b/"]
    a, b = feed.items
    assert a.creators == ("Ana Invented",) and a.categories == ("Invented Politics",)
    assert a.has_full_text and not b.has_full_text
    assert b.published is None
    assert feed.window() == (a.published, a.published)
    assert parse_date("Mon, 30 Nov 2026 12:00:00 +0000") == datetime(
        2026, 11, 30, 12, tzinfo=timezone.utc
    )
    assert parse_date("not a date") is None
    assert FULL_TEXT_MIN_WORDS == 80


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"<!doctype html><html><body>Just a moment</body></html>", "not XML"),
        (b'{"articles": []}', "not XML"),
        (b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>", "not <rss>"),
        (b"<rss version='2.0'></rss>", "no <channel>"),
        (b"<!DOCTYPE x [<!ENTITY a 'b'>]><rss/>", "declares entities"),
    ],
)
def test_parse_feed_refuses_what_is_not_rss(body, message):
    with pytest.raises(NotAFeed, match=message):
        parse_feed(body)


# ---------------------------------------------------------------- the feed list


PAGE = f"""<html><body>
<p>All state feeds can be found at [web address]/feed/localFeed - e.g.
<a href="{ALPHA}/feed/localFeed">{ALPHA}/feed/localFeed</a>.</p>
<a href="https://top.example.com/api/v1/articles">top stories RSS feed here</a>
<a href="https://top.example.com/api/v2/category?c=565">D.C. Bureau RSS feed here</a>
<a href="{NATION}/feed/localFeed">Stateline RSS feed here</a>
<a href="https://alfa.example.org/feed/localFeed">Alpha Reflector</a>
<a href="{BETA}/feed/localFeed">Beta Beacon</a>
<a href="https://delta/feed/localFeed">Delta Dispatch</a>
</body></html>"""


def test_feeds_from_page_takes_the_newsroom_feeds_and_the_dc_feed(tmp_path):
    reg = load_sources(registry(tmp_path))
    got, problems = feeds_from_page(PAGE, reg)
    assert [(e.kind, e.source_id) for e in got] == [
        ("national", "nation"),
        ("state", "alpha"),
        ("state", "beta"),
        ("dc", "statesnewsroom_dc"),
    ]
    alpha = got[1]
    assert alpha.url == f"{ALPHA}/feed/localFeed" and "page's rule" in alpha.note
    assert problems == [
        "deltadispatch: the listed address has no full host name; decide it by hand"
    ]
    got, problems = feeds_from_page(
        PAGE,
        reg,
        {"deltadispatch": "https://delta.example.org/feed/localFeed", "zeta": "https://z/"},
    )
    assert got[-2].source_id == "deltadispatch" and "decided by the maintainer" in got[-2].note
    assert problems == ["zeta: --use names a source that is not on the page"]


# ---------------------------------------------------------------- the pull


def test_the_first_pull_keeps_own_stories_and_drops_or_holds_the_rest(tmp_path):
    w = World(tmp_path)
    res, clock = first_day(w)
    assert res.status == "done", res.reason
    asked = [c[0] for c in w.t.calls]
    assert asked == [
        f"{NATION}/robots.txt",
        f"{NATION}/feed/localFeed",
        f"{ALPHA}/robots.txt",
        f"{ALPHA}/feed/localFeed",
        f"{BETA}/robots.txt",
        f"{BETA}/feed/localFeed",
    ]
    # At least 2 seconds between any two requests, across hosts.
    assert clock.sleeps == [MIN_GAP] * 5
    # No validators on the first pull.
    assert all("If-None-Match" not in dict(c[1]) for c in w.t.calls)
    stories = w.store.stories()
    own = article_id(f"{ALPHA}/2026/11/30/own-story/")
    assert set(stories) == {
        own,
        article_id(f"{ALPHA}/2026/11/29/second-story/"),
        article_id(f"{ALPHA}/2026/11/27/no-byline/"),
        article_id(f"{BETA}/2026/11/30/beta-own/"),
    }
    assert stories[own]["source_id"] == "alpha"
    assert stories[own]["seen_feeds"] == [f"{ALPHA}/feed/localFeed", f"{BETA}/feed/localFeed"]
    assert stories[own]["text"].count("\n\n") == 5  # six plain paragraphs
    alpha = next(f for f in res.feeds if f.source_id == "alpha")
    assert alpha.items == 7 and alpha.full_text_items == 6 and alpha.new == 3
    assert alpha.held_no_byline == 1
    assert alpha.third_party == {
        "republished": 1,
        "credited_elsewhere": 1,
        "not_an_outlet": 1,
    }
    assert alpha.skipped == {"no_full_text": 1}
    assert alpha.etag and alpha.last_modified and alpha.window_days == 3.12
    beta = next(f for f in res.feeds if f.source_id == "beta")
    assert beta.new == 1 and beta.other_outlet == 1
    assert w.store.third_party_ids() == {
        article_id(f"{ALPHA}/repub/a-partner-story/"),
        article_id(f"{ALPHA}/2026/11/28/noted/"),
        article_id("https://other.example.net/elsewhere/"),
    }
    raw = gzip.decompress(w.store.raw("2026-11-30", "alpha").read_bytes())
    assert raw.startswith(b"<?xml")
    # The requests are in the store's own log, never the tracked one.
    log = (w.tmp / "store" / "logs" / "usage_log.csv").read_text()
    assert log.count("nc-nd:") == 3 and log.count(",robots") == 3
    assert "2026-11-30 pull done: 6 requests" in w.store.runs_log.read_text()
    summary = json.loads(w.store.run_summary("2026-11-30").read_text())
    assert summary["robots"]["alpha"]["feed_allowed"] is True


def test_a_second_pull_the_same_day_sends_nothing(tmp_path):
    w = World(tmp_path)
    first_day(w)
    before = len(w.t.calls)
    res, _ = w.pull()
    assert res.status == "already" and len(w.t.calls) == before
    assert (
        w.store.runs_log.read_text()
        .splitlines()[-1]
        .startswith("2026-11-30 pull already (the day's pull has run): 0 requests")
    )


def test_the_next_day_asks_with_validators_and_records_edits(tmp_path):
    w = World(tmp_path)
    first_day(w)
    edited = item("2026/11/30/own-story", html=BODY + "<p>An invented correction.</p>")
    w.set(f"{ALPHA}/feed/localFeed", (200, rss([edited]), {"ETag": '"a2"'}))
    w.set(f"{BETA}/feed/localFeed", (304, ""))
    w.set(f"{NATION}/feed/localFeed", (304, ""))
    res, _ = w.pull(day="2026-12-01", now=NEXT)
    assert res.status == "done"
    sent = {c[0]: dict(c[1]) for c in w.t.calls[-6:]}
    assert sent[f"{ALPHA}/feed/localFeed"]["If-None-Match"] == '"a1"'
    assert sent[f"{ALPHA}/feed/localFeed"]["If-Modified-Since"].startswith("Mon, 30 Nov")
    assert sent[f"{BETA}/feed/localFeed"]["If-None-Match"] == '"b1"'
    outcomes = {f.source_id: f.outcome for f in res.feeds}
    assert outcomes == {"nation": "unchanged", "alpha": "read", "beta": "unchanged"}
    rec = w.store.stories()[article_id(f"{ALPHA}/2026/11/30/own-story/")]
    assert rec["status"] == "changed" and len(rec["earlier_hashes"]) == 1
    assert [c["kind"] for c in rec["changes"]] == ["new", "changed"]
    assert rec["retrieved_at"] == "2026-12-01T13:41:00Z"
    assert json.loads(w.store.state_path.read_text())["feeds"]["alpha"]["etag"] == '"a2"'


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ((403, "Forbidden"), 403),
        ((429, "Slow down"), 429),
        ((200, "<!doctype html><html><body>Checking your browser</body></html>"), 200),
        ((503, "<title>Just a moment...</title>"), 503),
    ],
)
def test_a_refusal_stops_the_pull_and_latches(tmp_path, answer, status):
    w = World(tmp_path)
    w.t.add(f"{NATION}/feed/localFeed", answer)
    res, _ = w.pull()
    assert res.status == "stopped" and "later pulls wait for clear-refusal" in res.reason
    assert [f.outcome for f in res.feeds] == ["refused", "not_asked", "not_asked"]
    assert [c[0] for c in w.t.calls] == [f"{NATION}/robots.txt", f"{NATION}/feed/localFeed"]
    state = json.loads(w.store.state_path.read_text())
    assert state["refusal"]["status"] == status
    # The next day sends nothing until the maintainer clears the latch.
    res, _ = w.pull(day="2026-12-01")
    assert res.status == "latched" and len(w.t.calls) == 2
    assert "2026-12-01 pull latched (a refusal on 2026-11-30" in w.store.runs_log.read_text()
    cleared = clear_refusal(w.store, note="asked the publisher", day="2026-12-02")
    assert cleared["day"] == "2026-11-30"
    with pytest.raises(NcNdError, match="no refusal to clear"):
        clear_refusal(w.store, note="again", day="2026-12-02")
    assert w.store.state()["refusals_cleared"][0]["note"] == "asked the publisher"


def test_robots_refusal_is_a_refusal_and_other_failures_are_not(tmp_path):
    w = World(tmp_path)
    w.set(f"{NATION}/robots.txt", (500, "oops"))  # unreachable: skip, no latch
    w.set(f"{ALPHA}/feed/localFeed", (404, "gone"))
    w.set(f"{BETA}/robots.txt", (403, "no"))
    res, _ = w.pull()
    assert [f.outcome for f in res.feeds] == ["robots_unreachable", "http_404", "refused"]
    assert res.status == "stopped"

    w2 = World(tmp_path / "two")
    w2.set(f"{NATION}/robots.txt", (200, "User-agent: *\nDisallow: /feed/\n"))
    w2.set(f"{ALPHA}/feed/localFeed", CONNECTION_ERROR)
    w2.set(f"{BETA}/feed/localFeed", (200, '{"not": "rss"}'))
    res, _ = w2.pull()
    assert [f.outcome for f in res.feeds] == ["disallowed_by_robots", "error", "not_rss"]
    assert res.status == "done"


def test_a_source_not_gated_in_the_registry_is_never_asked(tmp_path):
    w = World(tmp_path)
    write_feeds(
        w.store,
        [FeedEntry("gamma", "Gamma Courier", "state", "https://gamma.example.org/feed/", "")],
        page_sha256="0" * 64,
        read_on="2026-11-30",
    )
    res, _ = w.pull()
    assert [f.outcome for f in res.feeds] == ["not_gated_in_registry"]
    assert w.t.calls == []


def test_third_party_reason_needs_a_note_that_names_someone_else(tmp_path):
    reg = load_sources(registry(tmp_path))
    names = {"alpha reflector", "beta beacon", "nation desk"}
    it = parse_feed(rss([item("x", creators=("Beta Beacon",))]).encode()).items[0]
    assert third_party_reason(it, "Text.", reg["alpha"], names) == "byline_names_outlet"
    own_note = "Body.\n\nThis story was first published by Alpha Reflector."
    it = parse_feed(rss([item("y")]).encode()).items[0]
    assert third_party_reason(it, own_note, reg["alpha"], names) == ""
    mention = "The plan, first published in 2019, was invented."
    assert third_party_reason(it, mention, reg["alpha"], names) == ""


# ---------------------------------------------------------------- build and check


def test_build_and_check_a_version(tmp_path):
    w = World(tmp_path)
    first_day(w)
    out = w.store.release("0.1.0")
    m = build(w.store, w.reg_path, w.registry, "0.1.0", out)
    assert m["rows"] == 3 and m["left_out"] == {"held_no_byline": 1}
    assert m["third_party_dropped"] == 3 and m["first_pull"] == "2026-11-30"
    assert m["sources"] == ["alpha", "beta", "nation"]
    assert m["feed_windows_first_pull"]["feeds"] == 2
    assert check(w.store, out, w.registry) == []
    rows = read_rows(out)
    assert list(rows[0]) == list(COLUMNS)
    own = next(r for r in rows if r["url"].endswith("own-story/"))
    assert own["credit_line"] == (
        f"An invented headline, by Ana Invented, Alpha Reflector ({ALPHA}), {own['url']}, "
        "CC BY-NC-ND 4.0"
    )
    assert own["feed"] == f"{ALPHA}/feed/localFeed"
    assert own["other_feeds"] == [f"{BETA}/feed/localFeed"]
    assert own["license_url"] == "https://creativecommons.org/licenses/by-nc-nd/4.0/"
    assert own["content_hash"] == text_hash(own["text"])
    assert own["publisher_categories"] == ["Invented Politics"]
    ids = (out.parent / "0.1.0.ids.txt").read_text().split()
    assert ids[0] == "id" and len(ids) == 4
    text = (out / "README.md").read_text()
    assert "extra_gated_prompt: |-" in text and f"  {CHECKBOX}: checkbox" in text
    assert all(t[:40] in text for t in TERMS)
    assert "Used with States Newsroom's written permission of 2026-11-23" in text
    assert "license: cc-by-nc-nd-4.0" in text
    sources = (out / "sources.csv").read_text()
    assert "gamma" not in sources and sources.count("include_gated") == 3
    # The same store gives the same bytes.
    m2 = build(w.store, w.reg_path, w.registry, "0.1.0", tmp_path / "again" / "0.1.0")
    assert m2["files"] == m["files"]
    with pytest.raises(NcNdError, match="never overwritten"):
        build(w.store, w.reg_path, w.registry, "0.1.0", out)


def test_check_finds_a_text_that_differs_from_its_feed(tmp_path):
    w = World(tmp_path)
    first_day(w)
    stories = w.store.stories()
    own = article_id(f"{ALPHA}/2026/11/30/own-story/")
    stories[own]["text"] += "\n\nAn invented addition."
    stories[own]["content_hash"] = text_hash(stories[own]["text"])
    w.store.save_stories(stories)
    out = tmp_path / "v"
    build(w.store, w.reg_path, w.registry, "0.1.0", out)
    assert check(w.store, out, w.registry) == [f"{own}: the text differs from its saved feed item"]
    (out / "changes.csv").write_text("tampered")
    assert check(w.store, out, w.registry) == ["changes.csv differs from the manifest"]


def test_a_taken_down_story_is_left_out_and_never_stored_again(tmp_path):
    w = World(tmp_path)
    own = article_id(f"{ALPHA}/2026/11/30/own-story/")
    w.store.root.mkdir(parents=True, exist_ok=True)
    w.store.takedowns_path.write_text(f"id,requested_on,basis\n{own},2026-11-30,publisher\n")
    first_day(w)
    assert own not in w.store.stories()
    m = build(w.store, w.reg_path, w.registry, "0.1.0", tmp_path / "v")
    assert m["rows"] == 2


def test_build_needs_stories(tmp_path):
    w = World(tmp_path)
    with pytest.raises(NcNdError, match="no story yet"):
        build(w.store, w.reg_path, w.registry, "0.1.0", tmp_path / "v")


def test_card_names_no_kind_it_does_not_hold():
    info = {
        "version": "0.1.0",
        "rows": 12,
        "rows_by_kind": {"state": 12},
        "sources_by_kind": {"state": 2},
        "first_pull": "2026-11-30",
        "last_pull": "2026-11-30",
        "left_out": {},
        "third_party_dropped": 0,
        "windows": {"min": 3.0, "median": 5.0, "max": 9.0, "feeds": 2},
    }
    text = card(info)
    assert (
        "from the feeds of 2 newsrooms of States Newsroom, a nonprofit news network: 2 state"
        in text
    )
    assert "Washington" not in text.split("## What it holds")[1].split("\n- Stories by kind")[0]
    assert "reached back 3.0 to 9.0 days (median 5.0)" in text
    assert "- Collected on 2026-11-30, the first pull." in text
    info.update(
        sources_by_kind={"state": 2, "national": 1, "dc": 1},
        rows_by_kind={"state": 10, "national": 1, "dc": 1},
        last_pull="2026-12-07",
    )
    text = card(info)
    assert (
        "2 state newsrooms, Stateline (national stories) and the Washington, D.C., Bureau" in text
    )
    assert "- Collected from 2026-11-30 to 2026-12-07." in text


def test_card_cites_the_paper_first():
    from commonswire import citation

    info = {
        "version": "0.1.3",
        "rows": 12,
        "rows_by_kind": {"state": 12},
        "sources_by_kind": {"state": 2},
        "first_pull": "2026-11-30",
        "last_pull": "2026-12-07",
        "left_out": {},
        "third_party_dropped": 0,
        "windows": {"min": 3.0, "median": 5.0, "max": 9.0, "feeds": 2},
    }
    cite = card(info).split("## How to cite\n", 1)[1].split("\n## ", 1)[0]
    lines = [x for x in cite.splitlines() if x]
    assert lines[:2] == [citation.PAPER_FIRST, citation.paper_apa()]
    assert "arXiv:2612.05772" in lines[1]
    # Then the companion with its version, and CommonsWire with its Zenodo DOI, as before.
    assert lines[2].startswith("To name the exact data you used, also cite the companion")
    assert "(Version 0.1.3) [Data set]" in lines[3]
    assert "obadakr/commonswire-nc-nd" in lines[3]
    assert "https://doi.org/10.5281/zenodo.24231835" in lines[4]


# ---------------------------------------------------------------- the commands


def test_commands_without_requests(tmp_path, capsys):
    w = World(tmp_path)
    first_day(w)
    root = ["--root", str(tmp_path)]
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "sources.csv").write_bytes(w.reg_path.read_bytes())
    store = ["--store", str(w.store.root)]
    page = tmp_path / "page.html"
    page.write_text(PAGE)
    other = ["--store", str(tmp_path / "other")]
    assert main([*root, "nc-nd", "feeds", "--page", str(page), "--read-on", "x", *other]) == 1
    assert "not taken: deltadispatch" in capsys.readouterr().out
    assert main([*root, "nc-nd", "pull", *store, "--day", "2026-11-30"]) == 4
    assert "pull already" in capsys.readouterr().out
    assert main([*root, "nc-nd", "pull", "--store", str(tmp_path / "empty")]) == 2
    assert main([*root, "nc-nd", "build", "--version", "0.1.0", *store]) == 0
    assert "0.1.0: 3 rows from 2 sources" in capsys.readouterr().out
    assert main([*root, "nc-nd", "check", "--version", "0.1.0", *store]) == 0
    assert main([*root, "nc-nd", "check", "--version", "9.9.9", *store]) == 2
    assert main([*root, "nc-nd", "status", *store]) == 0
    assert "4 stories (live 4)" in capsys.readouterr().out
    assert main([*root, "nc-nd", "clear-refusal", "--note", "n", *store]) == 2
    (tmp_path / "data" / "evidence").mkdir()
    assert main([*root, "nc-nd", "robots-evidence", "--day", "2026-11-30", *store]) == 0
    assert "3 robots.txt rows added" in capsys.readouterr().out
    assert robots_evidence(w.store, tmp_path, w.registry, "2026-11-30") == 0
    with pytest.raises(NcNdError, match="no pull summary"):
        robots_evidence(w.store, tmp_path, w.registry, "2026-01-01")


@pytest.mark.parametrize(
    ("creators", "outlet"),
    [
        (("Ana Invented",), False),
        (("Ana Invented and Bo Invented",), False),
        (("Staff Report",), False),
        (("Alpha Reflector Staff",), False),
        (("Alpha Reflector",), False),
        (("Ana Invented, States Newsroom",), False),
        (("Ana Invented, Invented Health News",), True),
        (("Ana Invented | Invented Valley Press",), True),
        (("Ana Invented / Invented Midwest Newsroom",), True),
        (("Ana Invented, Beta Beacon",), True),
        (("Gamma Courier",), True),
    ],
)
def test_byline_outlet(creators, outlet):
    from commonswire.ncnd import byline_outlet

    names = {"alpha reflector", "beta beacon", "gamma courier", "nation desk"}
    assert byline_outlet(creators, "alpha reflector", names) is outlet


def test_replay_rebuilds_the_store_from_the_raw_feeds_with_no_request(tmp_path):
    from commonswire.ncnd import replay

    w = World(tmp_path)
    first_day(w)
    before = w.store.stories()
    calls = len(w.t.calls)
    out = replay(w.store, w.registry, started={}, stamp="T1")
    assert len(w.t.calls) == calls
    assert w.store.stories() == before
    assert out.stories_after == len(before) and out.status == "replayed"
    assert "(no request; earlier files kept as *.before-T1)" in w.store.runs_log.read_text()
    assert (w.store.root / "stories.jsonl.before-T1").exists()
    assert (w.store.root / "third_party.csv.before-T1").exists()
    assert w.store.third_party_ids() == {
        article_id(f"{ALPHA}/repub/a-partner-story/"),
        article_id(f"{ALPHA}/2026/11/28/noted/"),
        article_id("https://other.example.net/elsewhere/"),
    }
    summary = json.loads(w.store.run_summary("2026-11-30").read_text())
    assert summary["started_at"] == "2026-11-30T18:00:00Z"
    summary["started_at"] = ""
    w.store.run_summary("2026-11-30").write_text(json.dumps(summary))
    with pytest.raises(NcNdError, match="no start time for 2026-11-30"):
        replay(w.store, w.registry, started={}, stamp="T2")
    root = ["--root", str(tmp_path)]
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "sources.csv").write_bytes(w.reg_path.read_bytes())
    store = ["--store", str(w.store.root)]
    started = ["--started-at", "2026-11-30=2026-11-30T18:00:00Z"]
    assert main([*root, "nc-nd", "replay", *store, *started]) == 0
    assert w.store.stories() == before
    assert main([*root, "nc-nd", "replay", *store]) == 2
