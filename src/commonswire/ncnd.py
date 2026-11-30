"""CommonsWire's gated companion: stories under NonCommercial or NoDerivatives licenses whose
publishers allow research use in writing (``docs/nc-nd.md``).

The companion is a separate dataset, ``obadakr/commonswire-nc-nd``, gated on Hugging Face, so
its stories never enter the open dataset, its Kaggle mirror or Zenodo. Its sources are the
registry rows with status ``include_gated``; ``commonswire update`` never collects them, and
the open release's checks fail on any of their rows (``commonswire.release``).

Collection keeps the promise made to the publisher, and nothing more:

- **once a day**: a second pull on the same local day is refused before any request;
- **one request per feed**, conditional (``If-None-Match`` and ``If-Modified-Since`` from the
  last answer), so an unchanged feed answers 304 with no body; each host's robots.txt is read
  once per pull (RFC 9309's 24-hour cache) and honored;
- **at least 2 seconds between any two requests**, to any of the publisher's hosts (one pacer
  key for the whole network, not one per host), with the project's User-Agent, never retried;
- **the full text comes from the feed itself**: no article page is ever fetched. A feed whose
  items have no full text is reported, never worked around;
- **a refusal stops the pull**: 401, 403, 429 or 451, a bot-check page, or an HTML page served
  instead of the feed. It also sets a latch, so no later pull sends anything until the
  maintainer clears it (``commonswire nc-nd clear-refusal``) after talking to the publisher.

The store is local and never committed (``data/nc-nd/``, gitignored, outside every path the
open dataset reads): the raw feed answers (gzip, written once), the stories (one JSON line
each, with every earlier text hash), the feed list, the state, a request log of its own and a
dated line per run. A build (``commonswire nc-nd build``) writes one version of the companion;
``commonswire nc-nd check`` re-reads each story's text from its saved raw feed and compares
the hashes.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from commonswire.feeds import FeedItem, NotAFeed, parse_feed
from commonswire.html import article_text, links
from commonswire.http import (
    _BOT_WALL_MARKERS,
    Blocked,
    BudgetExceeded,
    Disallowed,
    FetchError,
    Pacer,
    PoliteClient,
    UsageLog,
)
from commonswire.licensing import license_url
from commonswire.schema import Article, article_id, text_hash
from commonswire.sources import GATED_STATUS, Source, read_registry, render_credit
from commonswire.variables import html_link_hosts, link_stats

#: The one license of the companion's first sources (States Newsroom's newsrooms).
LICENSE = "CC-BY-NC-ND-4.0"
#: Seconds between the end of one request and the start of the next, to any host.
MIN_GAP = 2.0
#: The pacer key shared by every host of the companion's sources.
NETWORK_KEY = "nc-nd-network"
FEED_ACCEPT = "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8"
FEED_MAX_BYTES = 8 * 1024 * 1024
#: HTTP answers that are a refusal: the pull stops and the latch is set.
REFUSAL_STATUSES = frozenset({401, 403, 429, 451})
#: The released columns of the companion, in order: CommonsWire's columns where they fit,
#: then the feed a story came from and the other feeds that carried it.
COLUMNS = (
    "id",
    "source_id",
    "kind",
    "title",
    "authors",
    "published_at",
    "retrieved_at",
    "language",
    "url",
    "license",
    "license_url",
    "credit_line",
    "text",
    "content_hash",
    "status",
    "near_duplicates",
    "publisher_categories",
    "n_links",
    "n_links_external",
    "link_hosts",
    "feed",
    "other_feeds",
)
LIST_COLUMNS = frozenset(
    {"authors", "near_duplicates", "publisher_categories", "link_hosts", "other_feeds"}
)
#: A paragraph that says the story comes from another outlet (a republication note).
_ELSEWHERE = re.compile(
    r"^\W*(?:editor'?s note\W*)?(?:this|the following|the)\s+"
    r"(?:story|article|report|piece|commentary|column|op-ed|essay|analysis)\s+"
    r"(?:was|is|has been)?\s*(?:originally|first)\s+"
    r"(?:published|appeared|reported|posted|produced)\b"
    r"|^\W*(?:this\s+(?:story|article)\s+(?:is|was)\s+)?republished\s+(?:from|with permission)",
    re.I,
)
#: A part of a byline that is an outlet, not a person ("Jane Doe, Invented Health News"): it
#: ends with one of these words. A newsroom's own staff byline ("Staff Report") is not.
_OUTLET_PART = re.compile(
    r"\b(?:news|newsroom|press|times|journal|post|tribune|radio|media|reuters)\s*$", re.I
)
#: The network the first sources belong to: a byline naming it names the story's own network.
NETWORK_NAMES = frozenset({"states newsroom", "news from the states"})
_BYLINE_PARTS = re.compile(r"\s*[,|/;]\s*|\s+and\s+")
_HTML_START = re.compile(rb"^\s*(?:<!doctype\s+html|<html|<head|<body)", re.I)


class NcNdError(ValueError):
    """The companion cannot do what was asked; the message says what to fix."""


# ---------------------------------------------------------------- the store


@dataclass(frozen=True)
class FeedEntry:
    """One feed of the list built from the publisher's feeds page."""

    source_id: str
    name: str
    kind: str  # national, state or dc
    url: str
    listed_url: str
    note: str = ""


@dataclass
class Store:
    """The companion's local store (``data/nc-nd/`` by default; gitignored)."""

    root: Path

    @property
    def feeds_path(self) -> Path:
        return self.root / "feeds.json"

    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    @property
    def stories_path(self) -> Path:
        return self.root / "stories.jsonl"

    @property
    def third_party_path(self) -> Path:
        return self.root / "third_party.csv"

    @property
    def takedowns_path(self) -> Path:
        return self.root / "takedowns.csv"

    @property
    def runs_log(self) -> Path:
        return self.root / "runs.log"

    def raw(self, day: str, source_id: str) -> Path:
        return self.root / "raw" / day / f"{source_id}.xml.gz"

    def run_summary(self, day: str) -> Path:
        return self.root / "runs" / f"{day}.json"

    def usage_log(self) -> UsageLog:
        return UsageLog(self.root / "logs" / "usage_log.csv")

    def release(self, version: str) -> Path:
        return self.root / "release" / version

    def feeds(self) -> list[FeedEntry]:
        if not self.feeds_path.exists():
            raise NcNdError(
                f"{self.feeds_path} is missing: build the feed list first "
                "(commonswire nc-nd feeds --page SAVED_FEEDS_PAGE)"
            )
        data = json.loads(self.feeds_path.read_text(encoding="utf-8"))
        return [FeedEntry(**f) for f in data["feeds"]]

    def state(self) -> dict:
        if not self.state_path.exists():
            return {"last_pull_day": None, "refusal": None, "refusals_cleared": [], "feeds": {}}
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def save_state(self, state: dict) -> None:
        _write_atomic(self.state_path, _json_bytes(state))

    def stories(self) -> dict[str, dict]:
        if not self.stories_path.exists():
            return {}
        out = {}
        with self.stories_path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rec = json.loads(line)
                    out[rec["id"]] = rec
        return out

    def save_stories(self, stories: Mapping[str, dict]) -> None:
        body = "".join(
            json.dumps(stories[k], ensure_ascii=False, sort_keys=True) + "\n"
            for k in sorted(stories)
        )
        _write_atomic(self.stories_path, body.encode("utf-8"))

    def takedowns(self) -> set[str]:
        if not self.takedowns_path.exists():
            return set()
        with self.takedowns_path.open(newline="", encoding="utf-8") as fh:
            return {r["id"] for r in csv.DictReader(fh) if r.get("id")}

    def third_party_ids(self) -> set[str]:
        if not self.third_party_path.exists():
            return set()
        with self.third_party_path.open(newline="", encoding="utf-8") as fh:
            return {r["id"] for r in csv.DictReader(fh)}

    def add_third_party(self, rows: list[dict[str, str]]) -> None:
        if not rows:
            return
        new = not self.third_party_path.exists()
        self.root.mkdir(parents=True, exist_ok=True)
        with self.third_party_path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["id", "day", "feed_source", "reason"])
            if new:
                w.writeheader()
            w.writerows(rows)

    def log_line(self, line: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.runs_log.open("a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")


def _json_bytes(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode()


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with tmp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _save_once(path: Path, body: bytes) -> bool:
    from commonswire.backfill import save_once

    return save_once(path, body)


# ---------------------------------------------------------------- the feed list


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _plain_name(name: str) -> str:
    return re.sub(r"\s*\(States Newsroom\)\s*$", "", name).strip().lower()


def feeds_from_page(
    html: str, registry: Mapping[str, Source], use: Mapping[str, str] | None = None
) -> tuple[list[FeedEntry], list[str]]:
    """The feed list from the publisher's saved feeds page, and what could not be resolved.

    Taken: each newsroom's ``/feed/localFeed`` link (named by its link text), and a D.C.
    Bureau feed when the page lists one by that name. Left out: the top-stories feed (it mixes
    partners' stories) and the topic feeds (they repeat the newsrooms' stories). A listed
    address whose host differs from the outlet's web address in the registry follows the
    page's own rule ("[web address]/feed/localFeed") with the registry's web address, noted.
    ``use`` (source id -> address) settles an entry the maintainer decided by hand."""
    use = dict(use or {})
    by_name = {_plain_name(s.name): s for s in registry.values()}
    by_host = {_host(s.homepage): s for s in registry.values()}
    entries: list[FeedEntry] = []
    problems: list[str] = []
    seen: set[str] = set()
    for href, text in links(html):
        text = " ".join(text.split())
        low = href.lower()
        if low.rstrip("/").endswith("/feed/localfeed"):
            if text.lower().startswith(("http://", "https://")):
                continue  # the page's example of the rule, not a listing
            national = text.lower().startswith("stateline")
            name = "Stateline" if national else text
            kind = "national" if national else "state"
        elif "d.c. bureau" in text.lower() and "feed" in text.lower():
            name, kind = "States Newsroom D.C. Bureau", "dc"
        else:
            continue
        src = by_name.get(_plain_name(name)) or by_host.get(_host(href))
        if src is not None:
            sid = src.source_id
        else:
            sid = "statesnewsroom_dc" if kind == "dc" else _proposed_id(href, name)
        if sid in seen:
            continue
        seen.add(sid)
        url, note = href, ""
        if sid in use:
            url, note = use.pop(sid), "the address decided by the maintainer"
        elif kind != "dc" and src is not None and _host(href) != _host(src.homepage):
            url = src.homepage.rstrip("/") + "/feed/localFeed"
            note = "listed host differs from the outlet's web address; the page's rule used"
        elif "." not in (urlsplit(href).hostname or ""):
            problems.append(f"{sid}: the listed address has no full host name; decide it by hand")
            continue
        entries.append(FeedEntry(sid, name, kind, url, href, note))
    for sid in use:
        problems.append(f"{sid}: --use names a source that is not on the page")
    order = {"national": 0, "state": 1, "dc": 2}
    entries.sort(key=lambda e: order[e.kind])
    return entries, problems


def _proposed_id(href: str, name: str) -> str:
    host = _host(href)
    stem = host.split(".")[0] if "." in host else re.sub(r"[^a-z0-9]", "", name.lower())
    return re.sub(r"[^a-z0-9_]", "", stem.replace("-", ""))


def write_feeds(store: Store, entries: list[FeedEntry], *, page_sha256: str, read_on: str) -> None:
    data = {
        "page_sha256": page_sha256,
        "read_on": read_on,
        "feeds": [asdict(e) for e in entries],
    }
    _write_atomic(store.feeds_path, _json_bytes(data))


# ---------------------------------------------------------------- the pull


class NetworkPacer(Pacer):
    """One pacing slot for every host of the network: each request starts at least
    :data:`MIN_GAP` seconds (or the host's crawl-delay, if longer) after the last one ended,
    whatever the host."""

    def slot(self, host: str = "", interval: float | None = None):  # type: ignore[override]
        gap = None if interval is None else max(interval, MIN_GAP)
        return super().slot(NETWORK_KEY, gap)


def make_pull_client(store: Store, *, byte_budget: int, request_budget: int) -> PoliteClient:
    client = PoliteClient(
        usage_log=store.usage_log(),
        pacer=NetworkPacer(store.root / "locks", MIN_GAP),
        byte_budget=byte_budget,
        request_budget=request_budget,
        max_retries=0,
    )
    return client


@dataclass
class FeedResult:
    source_id: str
    kind: str
    outcome: str = "not_asked"
    status: int | str = ""
    bytes: int = 0
    items: int = 0
    full_text_items: int = 0
    oldest: str | None = None
    newest: str | None = None
    window_days: float | None = None
    etag: bool = False
    last_modified: bool = False
    validators_sent: bool = False
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    other_outlet: int = 0
    held_no_byline: int = 0
    third_party: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)


@dataclass
class PullResult:
    day: str
    started_at: str = ""
    status: str = "done"  # done, stopped, already, latched
    reason: str = ""
    feeds: list[FeedResult] = field(default_factory=list)
    requests: int = 0
    bytes: int = 0
    robots: dict[str, dict] = field(default_factory=dict)
    stories_before: int = 0
    stories_after: int = 0

    def counts(self) -> dict[str, int]:
        c: Counter[str] = Counter()
        for f in self.feeds:
            c[f"outcome:{f.outcome}"] += 1
            c["new"] += f.new
            c["changed"] += f.changed
            c["items"] += f.items
            c["held_no_byline"] += f.held_no_byline
            c["other_outlet"] += f.other_outlet
            for k, v in f.third_party.items():
                c[f"third_party:{k}"] += v
        return dict(sorted(c.items()))

    def line(self) -> str:
        c = self.counts()
        outcomes = ", ".join(
            f"{k.split(':', 1)[1]} {v}" for k, v in c.items() if k.startswith("outcome:")
        )
        third = sum(v for k, v in c.items() if k.startswith("third_party:"))
        head = f"{self.day} pull {self.status}"
        if self.reason:
            head += f" ({self.reason})"
        return (
            f"{head}: {self.requests} requests, {self.bytes:,} bytes; feeds: {outcomes or 'none'}; "
            f"stories new {c.get('new', 0)}, changed {c.get('changed', 0)}, third-party dropped "
            f"{third}, held {c.get('held_no_byline', 0)}; store {self.stories_before} -> "
            f"{self.stories_after}"
        )


def _is_refusal_page(body: bytes) -> bool:
    return bool(_HTML_START.match(body[:512])) or any(m in body for m in _BOT_WALL_MARKERS)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def byline_outlet(creators: Iterable[str], own: str, names: set[str]) -> bool:
    """Whether a byline names an outlet other than the item's own: a part of it (split at
    commas, bars, slashes and "and") that is another registry source's name, or that ends with
    an outlet's word (News, Newsroom, Press, Times, ...), unless it is the newsroom's own name
    or its staff."""
    for creator in creators:
        for part in _BYLINE_PARTS.split(creator):
            plain = _plain_name(part)
            if not plain or plain == own or "staff" in plain or own in plain:
                continue
            if plain in NETWORK_NAMES:
                continue
            if plain in names or any(n in plain for n in names if len(n) > 6):
                return True
            if _OUTLET_PART.search(part):
                return True
    return False


def third_party_reason(item: FeedItem, text: str, owner: Source | None, names: set[str]) -> str:
    """Why an item is another outlet's story (empty when it is the outlet's own): an address
    under ``/repub/``, an address on no outlet's host, a byline that names another outlet
    (:func:`byline_outlet`; ``names`` are the registry's source names), or a paragraph that
    says the story was first published elsewhere."""
    if owner is None:
        return "not_an_outlet"
    if "/repub/" in urlsplit(item.link).path.lower():
        return "republished"
    own = _plain_name(owner.name)
    if byline_outlet(item.creators, own, names):
        return "byline_names_outlet"
    for para in text.split("\n\n"):
        if _ELSEWHERE.search(para) and own not in para.lower():
            return "credited_elsewhere"
    return ""


def pull(
    store: Store,
    registry: Mapping[str, Source],
    client: PoliteClient,
    *,
    now: datetime,
    day: str,
    say=lambda _msg: None,
) -> PullResult:
    """The day's pull: every feed of the list once, in order. See the module's docstring."""
    res = PullResult(day=day, started_at=_iso(now) or "")
    state = store.state()
    if state.get("refusal"):
        r = state["refusal"]
        res.status, res.reason = "latched", f"a refusal on {r['day']} is not cleared"
        store.log_line(res.line())
        return res
    if state.get("last_pull_day") == day:
        res.status, res.reason = "already", "the day's pull has run"
        store.log_line(res.line())
        return res
    entries = store.feeds()
    gated = {sid: s for sid, s in registry.items() if s.status == GATED_STATUS}
    names = {_plain_name(s.name) for s in registry.values()} - NETWORK_NAMES
    by_host = {_host(s.homepage): s for s in gated.values()}
    stories = store.stories()
    res.stories_before = len(stories)
    takedowns = store.takedowns()
    known_third = store.third_party_ids()
    third_rows: list[dict[str, str]] = []
    touched: set[str] = set()
    state["last_pull_day"] = day
    state.setdefault("feeds", {})
    store.save_state(state)  # a second pull the same day is refused even after a crash
    stop = False
    for entry in entries:
        fr = FeedResult(entry.source_id, entry.kind)
        res.feeds.append(fr)
        if stop:
            fr.outcome = "not_asked"
            continue
        if entry.source_id not in gated:
            fr.outcome = "not_gated_in_registry"
            continue
        fs = state["feeds"].setdefault(entry.source_id, {})
        headers = {}
        if fs.get("etag"):
            headers["If-None-Match"] = fs["etag"]
        if fs.get("last_modified"):
            headers["If-Modified-Since"] = fs["last_modified"]
        fr.validators_sent = bool(headers)
        say(f"{entry.source_id}: asking its feed")
        try:
            resp = client.get(
                entry.url,
                accept=FEED_ACCEPT,
                headers=headers,
                note=f"nc-nd:{entry.source_id}",
                max_bytes=FEED_MAX_BYTES,
            )
        except Disallowed:
            rule = client._robots.get((urlsplit(entry.url).hostname or "").lower())
            if rule is not None and rule.blocked:
                # robots.txt itself was refused (401, 403 or 451): a refusal like any other.
                fr.outcome, fr.status = "refused", rule.status
                _refuse(state, res, day, entry, rule.status, "robots.txt refused")
                stop = True
            elif rule is not None and rule.unreachable:
                fr.outcome = "robots_unreachable"
            else:
                fr.outcome = "disallowed_by_robots"
            continue
        except Blocked as exc:
            fr.outcome, fr.status = "refused", exc.status
            _refuse(state, res, day, entry, exc.status, exc.reason)
            stop = True
            continue
        except BudgetExceeded as exc:
            fr.outcome = "budget"
            res.status, res.reason = "stopped", str(exc)
            stop = True
            continue
        except FetchError as exc:
            fr.outcome, fr.status = "error", type(exc).__name__
            continue
        fr.status, fr.bytes = resp.status, len(resp.body)
        fs["last_status"], fs["last_asked"] = resp.status, day
        if resp.status == 304:
            fr.outcome = "unchanged"
            continue
        if resp.status in REFUSAL_STATUSES or (resp.status >= 400 and _is_refusal_page(resp.body)):
            fr.outcome = "refused"
            _refuse(state, res, day, entry, resp.status, f"HTTP {resp.status}")
            stop = True
            continue
        if resp.status != 200:
            fr.outcome = f"http_{resp.status}"
            continue
        if resp.truncated:
            fr.outcome = "too_large"
            continue
        try:
            feed = parse_feed(resp.body)
        except NotAFeed as exc:
            if _is_refusal_page(resp.body):
                fr.outcome = "refused"
                _refuse(state, res, day, entry, 200, "a web page instead of the feed")
                stop = True
            else:
                fr.outcome = "not_rss"
                fs["not_rss"] = str(exc)[:200]
            continue
        _save_once(store.raw(day, entry.source_id), gzip.compress(resp.body, mtime=0))
        fs["etag"] = _header(resp.headers, "ETag")
        fs["last_modified"] = _header(resp.headers, "Last-Modified")
        fr.etag, fr.last_modified = bool(fs["etag"]), bool(fs["last_modified"])
        fr.outcome = "read"
        fr.items = len(feed.items)
        oldest, newest = feed.window()
        fr.oldest, fr.newest = _iso(oldest), _iso(newest)
        if oldest and newest:
            fr.window_days = round((newest - oldest).total_seconds() / 86400, 2)
        raw_name = f"{day}/{entry.source_id}.xml.gz"
        for item in feed.items:
            _take(
                item, entry, raw_name, fr, stories=stories, gated=gated, by_host=by_host,
                names=names, now=now, day=day, takedowns=takedowns, touched=touched,
                third_rows=third_rows, known_third=known_third,
            )  # fmt: skip
    res.requests, res.bytes = client.requests_sent, client.bytes_used
    for entry in entries:
        parts = urlsplit(entry.url)
        rule = client._robots.get((parts.hostname or "").lower())
        if rule is None:
            continue
        base = f"{parts.scheme}://{parts.netloc}"
        res.robots[entry.source_id] = {
            "host": rule.host,
            "status": rule.status,
            "state": rule.state,
            "home_allowed": rule.allows(base + "/"),
            "feed_allowed": rule.allows(entry.url),
            "wp_json_allowed": rule.allows(base + "/wp-json/wp/v2/posts"),
            "crawl_delay": rule.crawl_delay(),
            "ai_crawlers_shut_out": list(rule.ai_crawlers_shut_out),
        }
    store.save_stories(stories)
    store.add_third_party(third_rows)
    res.stories_after = len(stories)
    store.save_state(state)
    summary = asdict(res)
    summary["counts"] = res.counts()
    _write_atomic(store.run_summary(day), _json_bytes(summary))
    store.log_line(res.line())
    return res


def _header(headers: object, name: str) -> str:
    for key, value in getattr(headers, "items", lambda: [])():
        if key.lower() == name.lower():
            return str(value)
    return ""


def _refuse(state: dict, res: PullResult, day: str, entry: FeedEntry, status, reason: str) -> None:
    state["refusal"] = {
        "day": day,
        "source_id": entry.source_id,
        "status": status,
        "reason": reason,
    }
    res.status = "stopped"
    res.reason = f"refused by {entry.source_id} ({reason}); later pulls wait for clear-refusal"


def _take(
    item: FeedItem,
    entry: FeedEntry,
    raw_name: str,
    fr: FeedResult,
    *,
    stories: dict[str, dict],
    gated: Mapping[str, Source],
    by_host: Mapping[str, Source],
    names: set[str],
    now: datetime,
    day: str,
    takedowns: set[str],
    touched: set[str],
    third_rows: list[dict[str, str]],
    known_third: set[str],
) -> None:
    """One feed item into the store (or counted as left out)."""

    def skip(reason: str) -> None:
        fr.skipped[reason] = fr.skipped.get(reason, 0) + 1

    if not item.link:
        return skip("no_link")
    try:
        rid = article_id(item.link)
    except ValueError:
        return skip("bad_link")
    if item.has_full_text:
        fr.full_text_items += 1
    else:
        return skip("no_full_text")
    if not item.title:
        return skip("no_title")
    if item.published is None:
        return skip("no_date")
    if rid in takedowns:
        return skip("taken_down")
    owner = by_host.get(_host(item.link))
    text = article_text(item.content_html)
    if not text.strip():
        return skip("empty_text")
    why = third_party_reason(item, text, owner, names)
    if why:
        fr.third_party[why] = fr.third_party.get(why, 0) + 1
        if rid not in known_third:
            known_third.add(rid)
            third_rows.append(
                {"id": rid, "day": day, "feed_source": entry.source_id, "reason": why}
            )
        return None
    assert owner is not None
    if owner.source_id != entry.source_id:
        fr.other_outlet += 1
    rec = stories.get(rid)
    if rec is not None and entry.url not in rec["seen_feeds"]:
        rec["seen_feeds"] = sorted({*rec["seen_feeds"], entry.url})
    h = text_hash(text)
    hosts = html_link_hosts(item.content_html, item.link)
    n_links, n_ext, link_hosts = link_stats(hosts, _host(item.link))
    fields = {
        "source_id": owner.source_id,
        "url": item.link,
        "guid": item.guid,
        "title": item.title,
        "authors": list(item.creators),
        "published_at": _iso(item.published),
        "text": text,
        "content_hash": h,
        "publisher_categories": list(item.categories),
        "n_links": n_links,
        "n_links_external": n_ext,
        "link_hosts": list(link_hosts),
        "raw": raw_name,
        "raw_feed": entry.url,
    }
    if rec is not None and rid in touched:
        # Already taken in this run from another feed: the owner's own copy wins, and a second
        # copy is never counted as an edit.
        if owner.source_id == entry.source_id and rec["content_hash"] != h:
            rec.update(fields)
            rec["changes"][-1]["content_hash"] = h
        return None
    if rec is None:
        stories[rid] = {
            "id": rid,
            **fields,
            "retrieved_at": _iso(now),
            "first_seen": day,
            "status": "live",
            "earlier_hashes": [],
            "changes": [{"day": day, "kind": "new", "content_hash": h}],
            "seen_feeds": [entry.url],
        }
        fr.new += 1
        if not item.creators:
            fr.held_no_byline += 1  # stored, but not released: the rule asks for the author
        touched.add(rid)
        return None
    same = (rec["content_hash"], rec["title"], rec["authors"]) == (h, item.title, fields["authors"])
    if same:
        fr.unchanged += 1
        return None
    if rec["content_hash"] != h:
        rec["earlier_hashes"] = [*rec["earlier_hashes"], rec["content_hash"]]
    rec.update(fields)
    rec["retrieved_at"] = _iso(now)
    rec["status"] = "changed"
    rec["changes"] = [*rec["changes"], {"day": day, "kind": "changed", "content_hash": h}]
    fr.changed += 1
    touched.add(rid)
    return None


def robots_evidence(store: Store, root: Path, registry: Mapping[str, Source], day: str) -> int:
    """Add the robots.txt answers a pull read to ``data/evidence/robots.csv`` (the registry's
    evidence), one row per source not yet recorded for that day; returns the rows added."""
    from commonswire.evidence import ROBOTS_FIELDS, _append, read_rows

    path = store.run_summary(day)
    if not path.exists():
        raise NcNdError(f"no pull summary for {day}")
    robots = json.loads(path.read_text(encoding="utf-8"))["robots"]
    target = root / "data" / "evidence" / "robots.csv"
    done = {(r["checked_on"], r["source_id"]) for r in read_rows(target)}
    yes = {True: "yes", False: "no"}
    rows = [
        {
            "checked_on": day,
            "source_id": sid,
            "host": r["host"],
            "robots_status": r["status"],
            "state": r["state"],
            "home_allowed": yes[r["home_allowed"]],
            "feed_allowed": yes[r["feed_allowed"]],
            "wp_json_allowed": yes[r["wp_json_allowed"]],
            "crawl_delay": "" if r["crawl_delay"] is None else r["crawl_delay"],
            "ai_crawlers_shut_out": ";".join(r["ai_crawlers_shut_out"]),
        }
        for sid, r in sorted(robots.items())
        if sid in registry and (day, sid) not in done
    ]
    _append(target, ROBOTS_FIELDS, rows)
    return len(rows)


def replay(
    store: Store,
    registry: Mapping[str, Source],
    *,
    started: Mapping[str, datetime],
    stamp: str,
) -> PullResult:
    """Rebuild the stories and the third-party list from the saved raw feed answers, day by
    day, with the rules as they are now; no request is sent. The files it replaces are kept,
    renamed with ``stamp``. ``started`` gives each day's pull start (the stories' retrieval
    time), from the day's summary where it is recorded."""
    days = sorted(p.name for p in (store.root / "raw").iterdir() if p.is_dir())
    for path in (store.stories_path, store.third_party_path):
        if path.exists():
            path.rename(path.with_name(f"{path.name}.before-{stamp}"))
    entries = store.feeds()
    gated = {sid: s for sid, s in registry.items() if s.status == GATED_STATUS}
    names = {_plain_name(s.name) for s in registry.values()} - NETWORK_NAMES
    by_host = {_host(s.homepage): s for s in gated.values()}
    stories: dict[str, dict] = {}
    takedowns = store.takedowns()
    known: set[str] = set()
    rows: list[dict[str, str]] = []
    res = PullResult(day=",".join(days), status="replayed")
    for day in days:
        when = started.get(day)
        if when is None:
            summary = store.run_summary(day)
            given = json.loads(summary.read_text()).get("started_at") if summary.exists() else ""
            if not given:
                raise NcNdError(f"no start time for {day}: give it (--started-at {day}=ISO)")
            when = _parse_ts(given)
        touched: set[str] = set()
        for entry in entries:
            raw = store.raw(day, entry.source_id)
            if not raw.exists():
                continue
            fr = FeedResult(entry.source_id, entry.kind, outcome="read")
            res.feeds.append(fr)
            feed = parse_feed(gzip.decompress(raw.read_bytes()))
            fr.items = len(feed.items)
            for item in feed.items:
                _take(
                    item, entry, f"{day}/{entry.source_id}.xml.gz", fr, stories=stories,
                    gated=gated, by_host=by_host, names=names, now=when, day=day,
                    takedowns=takedowns, touched=touched, third_rows=rows, known_third=known,
                )  # fmt: skip
    store.save_stories(stories)
    store.add_third_party(rows)
    res.stories_after = len(stories)
    store.log_line(res.line() + f" (no request; earlier files kept as *.before-{stamp})")
    return res


def clear_refusal(store: Store, *, note: str, day: str) -> dict:
    """Clear the refusal latch after the maintainer has looked; the refusal is kept in
    ``refusals_cleared`` with the day and the note."""
    state = store.state()
    refusal = state.get("refusal")
    if not refusal:
        raise NcNdError("there is no refusal to clear")
    state.setdefault("refusals_cleared", []).append({**refusal, "cleared": day, "note": note})
    state["refusal"] = None
    store.save_state(state)
    store.log_line(f"{day} refusal of {refusal['day']} cleared: {note}")
    return refusal


# ---------------------------------------------------------------- the build


def gated_registry(registry_path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """The registry's header and its ``include_gated`` rows, as they are."""
    rows, _coded = read_registry(registry_path)
    with registry_path.open(newline="", encoding="utf-8") as fh:
        header = next(csv.reader(fh))
    return header, [r for r in rows if r["status"] == GATED_STATUS]


def _csv_bytes(header: list[str], rows: Iterable[Mapping[str, object]]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in header})
    return buf.getvalue().encode("utf-8")


def _schema():  # type: ignore[no-untyped-def]
    import pyarrow as pa

    ts = pa.timestamp("s", tz="UTC")
    text = pa.string()
    types = {c: pa.list_(text) for c in LIST_COLUMNS}
    types.update({"n_links": pa.int64(), "n_links_external": pa.int64()})
    types.update({"published_at": ts, "retrieved_at": ts})
    return pa.schema([pa.field(c, types.get(c, text), nullable=False) for c in COLUMNS])


def _parquet_bytes(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.Table.from_pylist(rows, schema=_schema())
    sink = io.BytesIO()
    pq.write_table(table, sink, compression="zstd", row_group_size=10_000)
    return sink.getvalue()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def rows_for_release(
    stories: Mapping[str, dict], registry: Mapping[str, Source], takedowns: set[str]
) -> tuple[list[dict], Counter[str]]:
    """The released rows (each checked against the schema) and the counts of rows left out."""
    from commonswire.dedup import Row, exact_duplicates, near_duplicates
    from commonswire.release import NEAR_DUPLICATE_THRESHOLD, _flags

    left: Counter[str] = Counter()
    kept: dict[str, dict] = {}
    for rid in sorted(stories):
        rec = stories[rid]
        src = registry.get(rec["source_id"])
        if src is None or src.status != GATED_STATUS:
            raise NcNdError(f"{rid}: its source {rec['source_id']} is not include_gated")
        if rid in takedowns:
            left["taken_down"] += 1
            continue
        if not rec["authors"]:
            left["held_no_byline"] += 1
            continue
        kept[rid] = rec
    order = sorted({r["source_id"] for r in kept.values()})
    dedup_rows = {
        rid: Row(
            id=rid,
            source_id=r["source_id"],
            published_at=r["published_at"],
            content_hash=r["content_hash"],
            text=r["text"],
            title=r["title"],
        )
        for rid, r in kept.items()
    }
    exact = exact_duplicates(dedup_rows.values(), order)
    for rid in exact.dropped:
        left["exact_duplicate"] += 1
        kept.pop(rid, None)
    pairs, _ = near_duplicates(dedup_rows, exact.kept_ids) if len(kept) > 1 else ([], 0)
    flags, _n = _flags(pairs, NEAR_DUPLICATE_THRESHOLD)
    rows = []
    for rid, rec in kept.items():
        src = registry[rec["source_id"]]
        credit = render_credit(
            src.credit_line,
            title=rec["title"],
            authors=rec["authors"],
            source=src.name,
            url=rec["url"],
            license=src.license,
        )
        Article.model_validate(
            {
                "id": rid,
                "source_id": rec["source_id"],
                "url": rec["url"],
                "title": rec["title"],
                "authors": tuple(rec["authors"]),
                "published_at": rec["published_at"],
                "retrieved_at": rec["retrieved_at"],
                "language": "en",
                "text": rec["text"],
                "license": src.license,
                "credit_line": credit,
                "content_hash": rec["content_hash"],
                "status": rec["status"],
                "publisher_categories": tuple(rec["publisher_categories"]),
                "n_links": rec["n_links"],
                "n_links_external": rec["n_links_external"],
                "link_hosts": tuple(rec["link_hosts"]),
            }
        )
        own_feed = [f for f in rec["seen_feeds"] if _host(f) == _host(src.homepage)]
        feed = own_feed[0] if own_feed else rec["seen_feeds"][0]
        rows.append(
            {
                "id": rid,
                "source_id": rec["source_id"],
                "kind": src.kind,
                "title": rec["title"],
                "authors": rec["authors"],
                "published_at": _parse_ts(rec["published_at"]),
                "retrieved_at": _parse_ts(rec["retrieved_at"]),
                "language": "en",
                "url": rec["url"],
                "license": src.license,
                "license_url": license_url(src.license),
                "credit_line": credit,
                "text": rec["text"],
                "content_hash": rec["content_hash"],
                "status": rec["status"],
                "near_duplicates": flags.get(rid, []),
                "publisher_categories": rec["publisher_categories"],
                "n_links": rec["n_links"],
                "n_links_external": rec["n_links_external"],
                "link_hosts": rec["link_hosts"],
                "feed": feed,
                "other_feeds": sorted(f for f in rec["seen_feeds"] if f != feed),
            }
        )
    rows.sort(key=lambda r: (r["published_at"], r["id"]))
    return rows, left


def build(
    store: Store,
    registry_path: Path,
    registry: Mapping[str, Source],
    version: str,
    out: Path,
) -> dict:
    """Write one version of the companion to ``out`` (an empty or new folder) and return its
    manifest. The same store and registry give the same bytes."""
    if out.exists() and any(out.iterdir()):
        raise NcNdError(f"{out} is not empty: a version is never overwritten")
    stories = store.stories()
    if not stories:
        raise NcNdError("the store holds no story yet: pull first")
    rows, left = rows_for_release(stories, registry, store.takedowns())
    header, gated_rows = gated_registry(registry_path)
    changes = sorted(
        (
            {"id": rid, "day": ch["day"], "kind": ch["kind"], "content_hash": ch["content_hash"]}
            for rid in {r["id"] for r in rows}
            for ch in stories[rid]["changes"]
        ),
        key=lambda c: (c["day"], c["id"], c["kind"]),
    )
    by_source = Counter(r["source_id"] for r in rows)
    days = sorted({s["first_seen"] for s in stories.values()})
    last_pull = max(store.state().get("last_pull_day") or days[-1], days[-1])
    kinds = {e.source_id: e.kind for e in store.feeds()}
    info = {
        "version": version,
        "rows": len(rows),
        "rows_by_kind": dict(Counter(kinds.get(r["source_id"], "state") for r in rows)),
        "sources_by_kind": dict(Counter(kinds.values())),
        "first_pull": days[0],
        "last_pull": last_pull,
        "left_out": dict(left),
        "third_party_dropped": len(store.third_party_ids()),
        "windows": feed_windows(store, days[0]),
    }
    from commonswire.ncnd_card import card

    files: dict[str, bytes] = {
        "data/stories.parquet": _parquet_bytes(rows),
        "sources.csv": _csv_bytes(header, gated_rows),
        "changes.csv": _csv_bytes(["id", "day", "kind", "content_hash"], changes),
        "README.md": card(info).encode("utf-8"),
    }
    manifest = {
        "dataset": "obadakr/commonswire-nc-nd",
        "version": version,
        "license": LICENSE,
        "rows": len(rows),
        "rows_by_source": dict(sorted(by_source.items())),
        "sources": sorted(r["source_id"] for r in gated_rows),
        "left_out": dict(sorted(left.items())),
        "third_party_dropped": len(store.third_party_ids()),
        "first_pull": days[0],
        "last_pull": last_pull,
        "feed_windows_first_pull": info["windows"],
        "columns": list(COLUMNS),
        "files": [
            {"path": p, "bytes": len(b), "sha256": _sha(b)} for p, b in sorted(files.items())
        ],
    }
    for path, data in files.items():
        _write_atomic(out / path, data)
    _write_atomic(out / "manifest.json", _json_bytes(manifest))
    ids = "id\n" + "".join(f"{r['id']}\n" for r in rows)
    _write_atomic(out.parent / f"{version}.ids.txt", ids.encode())
    return manifest


def feed_windows(store: Store, day: str) -> dict[str, object]:
    """How far back the feeds reached on a pull: the smallest, median and largest window in
    days among the feeds read that day, and how many feeds were counted."""
    path = store.run_summary(day)
    if not path.exists():
        return {"min": None, "median": None, "max": None, "feeds": 0}
    summary = json.loads(path.read_text(encoding="utf-8"))
    days = sorted(f["window_days"] for f in summary["feeds"] if f.get("window_days") is not None)
    if not days:
        return {"min": None, "median": None, "max": None, "feeds": 0}
    mid = len(days) // 2
    median = days[mid] if len(days) % 2 else (days[mid - 1] + days[mid]) / 2
    return {
        "min": round(days[0], 1),
        "median": round(median, 1),
        "max": round(days[-1], 1),
        "feeds": len(days),
    }


def read_rows(out: Path) -> list[dict]:
    import pyarrow.parquet as pq

    return pq.read_table(out / "data" / "stories.parquet").to_pylist()


def check(store: Store, out: Path, registry: Mapping[str, Source]) -> list[str]:
    """Check a built version: every file against the manifest, the columns, each id once,
    each row's license, license link and credit line, each source ``include_gated``, no
    third-party or taken-down story, and every text equal by hash to its item re-read from the
    saved raw feed."""
    problems: list[str] = []
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    listed = {f["path"]: f for f in manifest["files"]}
    for path, f in listed.items():
        p = out / path
        if not p.exists():
            problems.append(f"{path} is missing")
        elif p.stat().st_size != f["bytes"] or _sha(p.read_bytes()) != f["sha256"]:
            problems.append(f"{path} differs from the manifest")
    for p in sorted(out.rglob("*")):
        rel = str(p.relative_to(out))
        if p.is_file() and rel not in listed and rel != "manifest.json":
            problems.append(f"{rel} is not in the manifest")
    if problems:
        return problems
    import pyarrow.parquet as pq

    if pq.read_schema(out / "data" / "stories.parquet").names != list(COLUMNS):
        problems.append("data/stories.parquet: its columns are not the companion's")
    stories = store.stories()
    third = store.third_party_ids()
    takedowns = store.takedowns()
    feeds_cache: dict[str, dict[str, FeedItem]] = {}
    seen: set[str] = set()
    rows = read_rows(out)
    for r in rows:
        rid = r["id"]
        if rid in seen:
            problems.append(f"{rid} is in the version twice")
        seen.add(rid)
        src = registry.get(r["source_id"])
        if src is None or src.status != GATED_STATUS:
            problems.append(f"{rid}: {r['source_id']} is not include_gated")
            continue
        if r["license"] != src.license or r["license_url"] != license_url(src.license):
            problems.append(f"{rid}: license or license link is not the source's")
        want = render_credit(
            src.credit_line,
            title=r["title"],
            authors=r["authors"],
            source=src.name,
            url=r["url"],
            license=src.license,
        )
        if r["credit_line"] != want:
            problems.append(f"{rid}: the credit line is not its source's template")
        if rid in third:
            problems.append(f"{rid} is a third-party item")
        if rid in takedowns:
            problems.append(f"{rid} was taken down")
        if text_hash(r["text"]) != r["content_hash"]:
            problems.append(f"{rid}: content_hash does not match the text")
        rec = stories.get(rid)
        if rec is None:
            problems.append(f"{rid} is not in the store")
            continue
        items = feeds_cache.get(rec["raw"])
        if items is None:
            raw = store.root / "raw" / rec["raw"]
            items = {i.link: i for i in parse_feed(gzip.decompress(raw.read_bytes())).items}
            feeds_cache[rec["raw"]] = items
        item = items.get(rec["url"])
        if item is None:
            problems.append(f"{rid}: not in its saved raw feed")
        elif text_hash(article_text(item.content_html)) != r["content_hash"]:
            problems.append(f"{rid}: the text differs from its saved feed item")
    if len(rows) != manifest["rows"]:
        problems.append(f"{len(rows)} rows in the file, {manifest['rows']} in the manifest")
    return problems
