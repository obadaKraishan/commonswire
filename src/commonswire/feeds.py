"""Read an RSS 2.0 feed answer: its items and the fields CommonsWire uses (no request).

A publisher's feed is the only route of the gated companion (``commonswire.ncnd``): the full
text comes from each item's ``content:encoded``, and no article page is ever fetched. Anything
that is not an RSS 2.0 document (an HTML page, a firewall's challenge page, a JSON answer) is
:class:`NotAFeed`, which the collector treats as a refusal.

Only the standard library is used. ``xml.etree`` never loads external entities, and a document
type declaration that defines entities is refused before parsing.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape

from commonswire.html import strip_tags

CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
CREATOR = "{http://purl.org/dc/elements/1.1/}creator"
#: An item has the full text when ``content:encoded`` holds at least this many words, and more
#: than its summary (``description``). A feed of summaries is reported, never worked around.
FULL_TEXT_MIN_WORDS = 80

_ENTITY_DECL = re.compile(rb"<!ENTITY", re.I)
_WORD = re.compile(r"\w+")


class NotAFeed(ValueError):
    """The answer is not an RSS 2.0 feed (for example an HTML page served instead)."""


@dataclass(frozen=True)
class FeedItem:
    guid: str
    link: str
    title: str
    creators: tuple[str, ...]
    published: datetime | None
    categories: tuple[str, ...]
    content_html: str
    description: str

    @property
    def has_full_text(self) -> bool:
        words = len(_WORD.findall(strip_tags(self.content_html)))
        summary = len(_WORD.findall(strip_tags(self.description)))
        return words >= FULL_TEXT_MIN_WORDS and words > summary


@dataclass(frozen=True)
class Feed:
    title: str
    link: str
    items: tuple[FeedItem, ...]

    def window(self) -> tuple[datetime | None, datetime | None]:
        """The oldest and newest publication time among the items."""
        dates = [i.published for i in self.items if i.published is not None]
        return (min(dates), max(dates)) if dates else (None, None)


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def parse_date(value: str) -> datetime | None:
    """An RSS date (RFC 822), as an aware UTC time; None when it cannot be read."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_feed(body: bytes) -> Feed:
    """The feed's items in document order. Raises :class:`NotAFeed` for anything else."""
    head = body[:4096]
    if _ENTITY_DECL.search(head):
        raise NotAFeed("the document declares entities; a feed never needs them")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise NotAFeed(f"not XML ({exc})") from exc
    if root.tag != "rss":
        raise NotAFeed(f"the root element is <{root.tag}>, not <rss>")
    channel = root.find("channel")
    if channel is None:
        raise NotAFeed("an <rss> document with no <channel>")
    items = []
    for it in channel.findall("item"):
        title = unescape(strip_tags(_text(it.find("title"))))
        items.append(
            FeedItem(
                guid=_text(it.find("guid")),
                link=_text(it.find("link")),
                title=title,
                creators=tuple(c for c in (unescape(_text(x)) for x in it.findall(CREATOR)) if c),
                published=parse_date(_text(it.find("pubDate"))),
                categories=tuple(
                    c for c in (unescape(_text(x)) for x in it.findall("category")) if c
                ),
                content_html=_text(it.find(CONTENT)),
                description=_text(it.find("description")),
            )
        )
    return Feed(
        title=_text(channel.find("title")), link=_text(channel.find("link")), items=tuple(items)
    )
