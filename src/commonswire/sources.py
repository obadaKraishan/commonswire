"""The source registry (``data/sources.csv``): one row per source, with the evidence for its status.

The clean-source rule. A source's full text may enter the corpus only when all four hold, each
read on a primary page of that source and recorded with the URL, the date and a short exact
quote:

1. a license or public-domain statement that allows redistributing the full text unchanged;
2. no clause against systematic, wholesale, bulk or automatic republishing, and no required
   tracking pixel or counter;
3. its terms of use and robots.txt do not forbid automated collection of the pages or feeds
   used;
4. a way to tell the source's own articles from third-party material (wire copy, partner
   stories, syndicated pieces), which is always left out.

A source that fails 1, 2 or 3 is ``exclude``. A source whose pages are silent or unclear on any
point is ``pending``. The rulings of 2026-11-13: (a) an invitation ("contact us if you would
like to republish regularly") is not a condition; (b) a request ("we urge you to link") is not a
restriction; (c) a site with no terms of use page passes point 3 when its robots.txt allows the
pages or feeds used; (d) silence on bulk use passes only under public domain, CC0, CC BY and
CC BY-SA, where the license itself grants it, and stays ``pending`` under NonCommercial or
NoDerivatives licenses and under bespoke permissions.

:func:`validate_sources` checks every rule and returns plain-language problems;
:func:`check_quotes` confirms that each quote is verbatim on a saved page of its source.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SOURCE_FIELDS = [
    "source_id",
    "name",
    "kind",
    "homepage",
    "country",
    "languages",
    "edition_of",
    "license",
    "license_url",
    "terms_url",
    "checked_on",
    "quote_license",
    "quote_bulk",
    "quote_attribution",
    "quote_terms",
    "bulk_clause",
    "robots",
    "terms_automation",
    "tracking_required",
    "third_party_rule",
    "access",
    "est_articles_per_day",
    "archive_from",
    "credit_line",
    "status",
    "reason_code",
    "reason",
    "notes",
]
#: The registry's columns before ``reason_code`` was added. Versions 0.1.x and 0.2.x ship a
#: ``sources.csv`` with this header, so it is still read; its rows have no reason code.
LEGACY_FIELDS = [f for f in SOURCE_FIELDS if f not in ("reason_code", "edition_of")]

#: Why a source has its status: one code per row, from this fixed list (the free-text
#: ``reason`` stays). The status each code goes with is in :data:`CODE_STATUS`.
REASON_CODES: dict[str, str] = {
    "license_allows": "a license or public-domain statement allows unchanged redistribution, "
    "and nothing on the publisher's pages conflicts",
    "released_with_english": "a license allows unchanged redistribution, and third-party "
    "material is told on the English pages: a row is released only when its English version "
    "is a released row of the corpus (the Lingua rule, the maintainer's of 2026-11-23)",
    "nc_or_nd": "a NonCommercial or NoDerivatives license, silent on bulk use",
    "bulk_clause": "a clause against systematic, wholesale, bulk or automatic republishing",
    "tracker_required": "republishing requires a tracking pixel or counter",
    "terms_forbid_automation": "the terms of use forbid automated collection",
    "robots_forbid": "robots.txt forbids the pages or feeds used",
    "third_party_portal": "a portal of other outlets' stories, with no license to them",
    "rights_reserved": "all rights reserved: no license allows redistribution",
    "no_license": "no license is named (no statement, or a permission of the publisher's own)",
    "conflicting_statements": "the publisher's own pages contradict each other on the license",
    "partial_license": "the license covers only some of the publisher's articles, which needs "
    "the maintainer's decision",
    "extra_conditions": "conditions added to the license that the corpus cannot meet",
    "third_party_unclear": "no way to tell the publisher's own articles from third-party ones",
    "refused_requests": "the site refused scripted requests, so its pages could not be read",
    "site_unavailable": "the site was not there to read (suspended or gone)",
    "statement_unread": "the license statement is in a language this project could not read "
    "with confidence (or shows a broken template), so the maintainer decides",
    "written_permission_gated": "a NonCommercial or NoDerivatives license, and the publisher's "
    "written permission to collect its stories for CommonsWire's gated companion dataset only, "
    "whose users agree to research-only, noncommercial terms; never the open dataset",
}
#: The status each reason code goes with.
CODE_STATUS: dict[str, str] = {
    "license_allows": "include",
    "released_with_english": "include",
    "bulk_clause": "exclude",
    "tracker_required": "exclude",
    "terms_forbid_automation": "exclude",
    "robots_forbid": "exclude",
    "third_party_portal": "exclude",
    "rights_reserved": "exclude",
    "nc_or_nd": "pending",
    "no_license": "pending",
    "conflicting_statements": "pending",
    "partial_license": "pending",
    "extra_conditions": "pending",
    "third_party_unclear": "pending",
    "refused_requests": "pending",
    "site_unavailable": "pending",
    "statement_unread": "pending",
    "written_permission_gated": "include_gated",
}

QUOTE_FIELDS = ("quote_license", "quote_bulk", "quote_attribution", "quote_terms")
MAX_QUOTE = 300

PUBLIC_DOMAIN = "public-domain"
NO_LICENSE = "NOASSERTION"
ALL_RIGHTS_RESERVED = "LicenseRef-all-rights-reserved"

#: Licenses that allow verbatim redistribution of the full text by anyone, for any purpose.
OPEN_LICENSES = frozenset(
    {
        PUBLIC_DOMAIN,
        "CC0-1.0",
        "CC-PDDC",
        "CC-BY-2.0",
        "CC-BY-2.5",
        "CC-BY-3.0",
        "CC-BY-3.0-US",
        "CC-BY-3.0-IGO",
        "CC-BY-4.0",
        "CC-BY-SA-2.0",
        "CC-BY-SA-2.5",
        "CC-BY-SA-3.0",
        "CC-BY-SA-3.0-IGO",
        "CC-BY-SA-4.0",
    }
)
#: Creative Commons licenses with NonCommercial or NoDerivatives terms. They allow verbatim,
#: noncommercial redistribution, so they pass point 1, but silence on bulk use leaves them
#: pending.
RESTRICTED_LICENSES = frozenset(
    {
        f"CC-{kind}-{version}"
        for kind in ("BY-NC", "BY-ND", "BY-NC-ND", "BY-NC-SA")
        for version in ("2.0", "2.5", "3.0", "3.0-US", "3.0-IGO", "4.0")
    }
)
KNOWN_LICENSES = OPEN_LICENSES | RESTRICTED_LICENSES | {NO_LICENSE, ALL_RIGHTS_RESERVED}

#: ``state-agency`` is a news agency or news site run or paid for by a state; ``church-agency``
#: one run by a church. Like ``official`` and ``advocacy``, they get a verdict but are not
#: collected unless the maintainer decides so.
Kind = Literal[
    "news", "fact-check", "official", "advocacy", "portal", "state-agency", "church-agency"
]
#: The kinds that are collected when their status is ``include``.
COLLECTED_KINDS = frozenset({"news", "fact-check"})
Clause = Literal["allows", "silent", "forbids"]
Robots = Literal["allows", "forbids", "none", "blocked"]
#: ``include_gated``: collected only for the gated companion dataset (``commonswire.ncnd``),
#: under a written permission; never collected by ``update`` and never in the open dataset.
Status = Literal["include", "include_gated", "pending", "exclude"]
#: The status of the sources the open dataset may hold.
OPEN_STATUS = "include"
GATED_STATUS = "include_gated"
ACCESS = frozenset({"dump", "api", "feed", "rss", "sitemap", "listing"})
#: The open points an ``include_gated`` row may keep: the written permission settles bulk use
#: of a NonCommercial or NoDerivatives license, and the license may be stated by the network
#: the outlet belongs to rather than quoted from the outlet's own pages.
GATED_OPEN_POINTS = ("2: a NonCommercial", "1: no quote for the license")
_PERMISSION_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")

_ID = re.compile(r"^[a-z0-9][a-z0-9_]*$")
_LANG = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
_COUNTRY = re.compile(r"^([A-Z]{2}|INTL)$")
_URL = re.compile(r"^https?://[^\s/]+\.[^\s]+$")
_YEAR_OR_DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")


class Source(BaseModel):
    """One registry row. Field-level checks are here; the rules that link fields are in
    :func:`rule_problems`."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    source_id: str
    name: str = Field(min_length=1)
    kind: Kind
    homepage: str
    country: str
    languages: tuple[str, ...]
    license: str
    license_url: str = ""
    terms_url: str = ""
    checked_on: date
    quote_license: str = ""
    quote_bulk: str = ""
    quote_attribution: str = ""
    quote_terms: str = ""
    bulk_clause: Clause
    robots: Robots
    terms_automation: Clause
    tracking_required: Literal["yes", "no"]
    third_party_rule: str = ""
    access: tuple[str, ...] = ()
    est_articles_per_day: float | None = None
    archive_from: str = ""
    credit_line: str = ""
    status: Status
    reason_code: str = ""
    #: For a language edition: the source id of the publisher's main row (each edition is
    #: ruled on its own pages; the main row's verdict is never carried over).
    edition_of: str = ""
    reason: str = ""
    notes: str = ""

    @field_validator("source_id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _ID.match(v):
            raise ValueError("use lowercase letters, digits and underscores, like global_voices")
        return v

    @field_validator("homepage")
    @classmethod
    def _homepage(cls, v: str) -> str:
        if not _URL.match(v):
            raise ValueError("give the full address, starting with https://")
        return v

    @field_validator("license_url", "terms_url")
    @classmethod
    def _optional_url(cls, v: str) -> str:
        if v and not _URL.match(v):
            raise ValueError("give the full address, starting with https://, or leave it blank")
        return v

    @field_validator("country")
    @classmethod
    def _country(cls, v: str) -> str:
        if not _COUNTRY.match(v):
            raise ValueError("use a two-letter country code such as US, or INTL")
        return v

    @field_validator("languages", "access", mode="before")
    @classmethod
    def _split(cls, v: object) -> object:
        if isinstance(v, str):
            return tuple(p.strip() for p in v.split(";") if p.strip())
        return v

    @field_validator("languages")
    @classmethod
    def _languages(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        if not v:
            raise ValueError("list at least one language, such as en (separate several with ;)")
        bad = [x for x in v if not _LANG.match(x)]
        if bad:
            raise ValueError(f"not a language tag: {', '.join(bad)} (use codes like en or pt-BR)")
        return v

    @field_validator("access")
    @classmethod
    def _access(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        bad = [x for x in v if x not in ACCESS]
        if bad:
            raise ValueError(f"unknown access {', '.join(bad)}; use {', '.join(sorted(ACCESS))}")
        return v

    @field_validator("license")
    @classmethod
    def _license(cls, v: str) -> str:
        if v in KNOWN_LICENSES or v.startswith("LicenseRef-"):
            return v
        raise ValueError(
            f"unknown license {v!r}: use an SPDX id such as CC-BY-4.0, public-domain, "
            "NOASSERTION (no license named) or a LicenseRef- name"
        )

    @field_validator("reason_code")
    @classmethod
    def _reason_code(cls, v: str) -> str:
        if v and v not in REASON_CODES:
            raise ValueError(f"unknown reason code {v!r}; use one of {', '.join(REASON_CODES)}")
        return v

    @field_validator("est_articles_per_day", mode="before")
    @classmethod
    def _blank_number(cls, v: object) -> object:
        return None if v == "" else v

    @field_validator("est_articles_per_day")
    @classmethod
    def _per_day(cls, v: float | None) -> float | None:
        if v is not None and v < 0:
            raise ValueError("articles per day can't be negative")
        return v

    @field_validator("archive_from")
    @classmethod
    def _archive(cls, v: str) -> str:
        if v and not _YEAR_OR_DATE.match(v):
            raise ValueError("use a year or a date: 2005, 2005-09 or 2005-09-25")
        return v

    @field_validator(*QUOTE_FIELDS)
    @classmethod
    def _quote(cls, v: str) -> str:
        if len(v) > MAX_QUOTE:
            raise ValueError(f"keep quotes short: {len(v)} characters, at most {MAX_QUOTE}")
        if "\n" in v:
            raise ValueError("a quote must be on one line")
        return v

    # ---- what the evidence says, point by point ----

    @property
    def license_family(self) -> str:
        """``open``, ``restricted`` (NC or ND), ``none`` (no license named) or ``closed``."""
        if self.license in OPEN_LICENSES:
            return "open"
        if self.license in RESTRICTED_LICENSES:
            return "restricted"
        if self.license == NO_LICENSE or self.license.startswith("LicenseRef-republish"):
            return "none"
        return "closed"

    def failed_points(self) -> list[str]:
        """The points of the rule this source fails outright (which makes it ``exclude``)."""
        failed = []
        if self.license_family == "closed":
            failed.append("1: no license allows redistributing the full text")
        if self.bulk_clause == "forbids":
            failed.append("2: forbids bulk or automatic republishing")
        if self.tracking_required == "yes":
            failed.append("2: requires a tracking pixel or counter")
        if self.robots == "forbids":
            failed.append(
                "3: robots.txt forbids the pages or feeds used (ruling c: a site with no "
                "terms page passes point 3 only when its robots.txt allows them)"
            )
        if self.terms_automation == "forbids":
            failed.append("3: the terms forbid automated collection")
        return failed

    def open_points(self) -> list[str]:
        """The points on which the evidence is silent or unclear (which makes it ``pending``)."""
        open_ = []
        if self.license_family == "none":
            open_.append("1: no license is named")
        if self.license_family == "restricted" and self.bulk_clause != "allows":
            open_.append(
                "2: a NonCommercial or NoDerivatives license, silent on bulk use (ruling d: "
                "silence passes only under public domain, CC0, CC BY and CC BY-SA)"
            )
        if self.license_family == "none" and self.bulk_clause == "silent":
            open_.append(
                "2: bespoke republishing terms, silent on bulk use (ruling d: silence passes "
                "only where the license itself grants bulk use)"
            )
        if self.robots == "blocked":
            open_.append("3: the site refused scripted requests")
        if not self.third_party_rule:
            open_.append("4: no way to tell the source's own articles from third-party material")
        if not self.quote_license:
            open_.append("1: no quote for the license")
        return open_


def rule_problems(src: Source, today: date | None = None) -> list[str]:
    """Plain-language problems with one row, beyond the field checks."""
    today = today or date.today()
    out: list[str] = []
    if src.checked_on > today:
        out.append(f"checked_on {src.checked_on} is in the future")
    if src.bulk_clause in ("allows", "forbids") and not src.quote_bulk:
        out.append(f"bulk_clause is {src.bulk_clause}: give the exact words in quote_bulk")
    if src.terms_automation == "forbids" and not src.quote_terms:
        out.append("terms_automation is forbids: give the exact words in quote_terms")
    if src.license_family in ("open", "restricted") and not src.license_url:
        out.append("give license_url: the page where the license is stated")
    if src.tracking_required == "yes" and not (src.quote_bulk or src.quote_attribution):
        out.append("tracking_required is yes: quote the words that require it")
    failed = src.failed_points()
    open_ = src.open_points()
    if src.status == "include":
        if failed:
            out.append(f"status is include, but the source fails point {failed[0]}")
        if open_:
            out.append(f"status is include, but point {open_[0]} (that makes it pending)")
        if not src.credit_line:
            out.append("status is include: give the credit_line every row must carry")
        else:
            try:
                render_credit(
                    src.credit_line,
                    title="t",
                    authors=(),
                    source=src.name,
                    url="u",
                    license=src.license,
                )
            except ValueError as exc:
                out.append(str(exc))
        if not src.access:
            out.append("status is include: say how articles are collected in access")
    elif src.status == GATED_STATUS:
        out += _gated_problems(src, failed, open_)
    elif src.status == "exclude":
        if not src.reason:
            out.append("status is exclude: say why in reason")
        if not failed:
            out.append(
                "status is exclude, but no point fails outright; use pending if the evidence "
                "is only silent or unclear"
            )
    else:  # pending
        if failed:
            out.append(f"status is pending, but the source fails point {failed[0]}: exclude it")
        if "?" not in src.reason:
            out.append("status is pending: write the exact question to settle in reason")
    return out


def _gated_problems(src: Source, failed: list[str], open_: list[str]) -> list[str]:
    """The rules of ``include_gated``: a NonCommercial or NoDerivatives license, a written
    permission named with its date, the gated dataset named in ``reason``, a credit line, the
    ``rss`` route, and no open point beyond :data:`GATED_OPEN_POINTS`."""
    out: list[str] = []
    if failed:
        out.append(f"status is include_gated, but the source fails point {failed[0]}")
    if src.license_family != "restricted":
        out.append(
            "status is include_gated: only a NonCommercial or NoDerivatives license belongs in "
            "the gated companion (an open license goes to the open dataset as include)"
        )
    others = [p for p in open_ if not p.startswith(GATED_OPEN_POINTS)]
    if others:
        out.append(f"status is include_gated, but point {others[0]} (that makes it pending)")
    reason = src.reason.lower()
    if "written permission" not in reason or not _PERMISSION_DATE.search(src.reason):
        out.append(
            "status is include_gated: name the written permission and its date "
            "(YYYY-MM-DD) in reason"
        )
    if "gated" not in reason:
        out.append("status is include_gated: say in reason that it is for the gated dataset only")
    if "rss" not in src.access:
        out.append("status is include_gated: the route is the publisher's feed, access rss")
    if not src.credit_line:
        out.append("status is include_gated: give the credit_line every row must carry")
    else:
        try:
            render_credit(
                src.credit_line,
                title="t",
                authors=(),
                source=src.name,
                url="u",
                license=src.license,
            )
        except ValueError as exc:
            out.append(str(exc))
    return out


def read_registry(path: Path) -> tuple[list[dict[str, str]], bool]:
    """The registry's rows, and whether its header carries ``reason_code``. Both the current
    header (:data:`SOURCE_FIELDS`) and the one versions 0.1.x and 0.2.x ship
    (:data:`LEGACY_FIELDS`) are read; any other header is refused."""
    with Path(path).open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames not in (SOURCE_FIELDS, LEGACY_FIELDS):
            missing = [f for f in LEGACY_FIELDS if f not in (reader.fieldnames or [])]
            extra = [f for f in (reader.fieldnames or []) if f not in SOURCE_FIELDS]
            detail = []
            if missing:
                detail.append(f"missing {', '.join(missing)}")
            if extra:
                detail.append(f"unexpected {', '.join(extra)}")
            raise ValueError(
                f"{path}: the header must list the registry columns in order"
                + (f" ({'; '.join(detail)})" if detail else "")
            )
        return list(reader), reader.fieldnames == SOURCE_FIELDS


def read_rows(path: Path) -> list[dict[str, str]]:
    return read_registry(path)[0]


def parse_row(row: Mapping[str, str]) -> Source:
    return Source.model_validate(dict(row))


def _plain_errors(exc: ValidationError) -> list[str]:
    out = []
    for err in exc.errors():
        field = ".".join(str(p) for p in err["loc"]) or "row"
        msg = err["msg"].removeprefix("Value error, ")
        out.append(f"{field}: {msg}")
    return out


def reason_code_problems(src: Source) -> list[str]:
    """A registry that has the ``reason_code`` column needs a code on every row, and the code
    must fit the row: its status, and the field that the code names."""
    code = src.reason_code
    if not code:
        return [f"give reason_code, one of: {', '.join(REASON_CODES)}"]
    out = []
    if CODE_STATUS[code] != src.status:
        out.append(
            f"reason_code {code} goes with status {CODE_STATUS[code]}, but status is {src.status}"
        )
    needs: dict[str, tuple[bool, str]] = {
        "bulk_clause": (src.bulk_clause == "forbids", "bulk_clause forbids"),
        "tracker_required": (src.tracking_required == "yes", "tracking_required yes"),
        "terms_forbid_automation": (src.terms_automation == "forbids", "terms_automation forbids"),
        "robots_forbid": (src.robots == "forbids", "robots forbids"),
        "third_party_portal": (src.kind == "portal", "kind portal"),
        "rights_reserved": (src.license_family == "closed", "a license that reserves all rights"),
        "nc_or_nd": (
            src.license_family == "restricted",
            "a NonCommercial or NoDerivatives license",
        ),
        "written_permission_gated": (
            src.license_family == "restricted",
            "a NonCommercial or NoDerivatives license",
        ),
        "no_license": (src.license_family == "none", "license NOASSERTION (no license named)"),
        "refused_requests": (src.robots == "blocked", "robots blocked"),
        "released_with_english": (
            bool(src.edition_of),
            "edition_of: the rule ties an edition to its publisher's English version",
        ),
    }
    ok, what = needs.get(code, (True, ""))
    if not ok:
        out.append(f"reason_code {code} needs {what}")
    return out


def validate_sources(path: Path, today: date | None = None) -> tuple[list[Source], list[str]]:
    """Read and check the registry. Returns the valid rows and every problem found."""
    rows, coded = read_registry(path)
    sources: list[Source] = []
    problems: list[str] = []
    seen: dict[str, int] = {}
    homes: dict[str, int] = {}
    for line, row in enumerate(rows, start=2):
        label = f"{Path(path).name}, line {line} ({row.get('source_id') or '?'})"
        try:
            src = parse_row(row)
        except ValidationError as exc:
            problems += [f"{label}: {m}" for m in _plain_errors(exc)]
            continue
        if src.source_id in seen:
            problems.append(f"{label}: source_id is also on line {seen[src.source_id]}")
        seen.setdefault(src.source_id, line)
        if src.homepage in homes:
            problems.append(f"{label}: homepage is also on line {homes[src.homepage]}")
        homes.setdefault(src.homepage, line)
        problems += [f"{label}: {m}" for m in rule_problems(src, today)]
        if coded:
            problems += [f"{label}: {m}" for m in reason_code_problems(src)]
        sources.append(src)
    ids = {s.source_id for s in sources}
    for src in sources:
        if src.edition_of and src.edition_of not in ids:
            problems.append(
                f"{src.source_id}: edition_of names {src.edition_of!r}, not in the registry"
            )
        if src.edition_of == src.source_id:
            problems.append(f"{src.source_id}: edition_of names the row itself")
    return sources, problems


_QUOTE_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
    }
)


def normalize_for_match(text: str) -> str:
    """Fold typographic quotes, dashes and whitespace so a quote can be found on its page."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTE_MAP)
    return re.sub(r"\s+", " ", text).strip()


def check_quotes(
    sources: Iterable[Source], texts_for: Callable[[str], Mapping[str, str]]
) -> list[str]:
    """Every quote must appear verbatim on a saved page of its source."""
    problems = []
    for src in sources:
        quotes = [(f, getattr(src, f)) for f in QUOTE_FIELDS if getattr(src, f)]
        if not quotes:
            continue
        pages = {k: normalize_for_match(v) for k, v in texts_for(src.source_id).items()}
        if not pages:
            problems.append(f"{src.source_id}: no saved pages to check its quotes against")
            continue
        for field, quote in quotes:
            needle = normalize_for_match(quote)
            if not any(needle in page for page in pages.values()):
                problems.append(
                    f"{src.source_id}: {field} is not on any saved page of the source, "
                    f'word for word: "{quote[:80]}"'
                )
    return problems


def load_sources(path: Path) -> dict[str, Source]:
    """The registry as a dict by source_id; raises ValueError if any row has a problem."""
    sources, problems = validate_sources(path)
    if problems:
        raise ValueError(f"{path} has {len(problems)} problem(s); the first: {problems[0]}")
    return {s.source_id: s for s in sources}


#: Placeholders a registry credit line may use; each row's credit line is the template filled in.
CREDIT_FIELDS = ("title", "authors", "source", "url", "license")


def license_label(spdx: str) -> str:
    """A license as people write it: CC-BY-4.0 -> CC BY 4.0, public-domain -> Public domain."""
    if spdx == PUBLIC_DOMAIN:
        return "Public domain"
    if spdx == "CC0-1.0":
        return "CC0 1.0"
    if spdx.startswith("CC-"):
        parts = spdx[3:].split("-")
        version = [p for p in parts if p[0].isdigit() or p in ("US", "IGO")]
        terms = [p for p in parts if p not in version]
        return "CC " + "-".join(terms) + " " + " ".join(version)
    return spdx


def render_credit(
    template: str,
    *,
    title: str,
    authors: Iterable[str],
    source: str,
    url: str,
    license: str,
    translators: Iterable[str] = (),
) -> str:
    """Fill in a registry credit line for one article.

    ``{authors}`` becomes the bylines joined with commas, or the source's name when there is
    no byline; ``{license}`` becomes the license as people write it (CC BY 4.0). When the
    article names translators, ``{authors}`` is followed by ", translated by" and their names,
    set off by commas: "This story by A, translated by B, originally appeared on ...".
    """
    names = [a for a in authors if a.strip()]
    byline = ", ".join(names) if names else source
    named = [t for t in translators if t.strip()]
    if named:
        byline = f"{byline}, translated by {', '.join(named)}"
        after = template.split("{authors}", 1)[1][:1] if "{authors}" in template else ""
        if after and after not in ",;.:)":
            byline += ","
    values = {
        "title": title,
        "authors": byline,
        "source": source,
        "url": url,
        "license": license_label(license),
    }
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError(
            f"the credit line {template!r} uses an unknown placeholder ({exc}); "
            f"use {', '.join('{' + f + '}' for f in CREDIT_FIELDS)}"
        ) from exc
