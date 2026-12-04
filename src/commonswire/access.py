"""The easy-access layer: plain files beside the Parquet files, for readers who do not use Parquet.

Every version from 0.3.2 on (:data:`FIRST_VERSION`) holds, on top of its Parquet files (which
stay the full release, and the only files the card's configurations point at):

- ``00_start_here_sample.csv``: about a thousand articles with every released column, the text
  included, each with its own license and credit line. A row is in the sample when the SHA-256
  of a fixed salt and its id falls under a fixed threshold, so the sample is a uniform random
  sample (not a balanced one), it grows as slowly as the corpus, and a row stays in it for as
  long as it is released (with its current text). The file opens with a UTF-8 byte order mark,
  so Excel shows every script;
- ``00_start_here_sample.xlsx``: the same rows in a workbook with a Read me sheet and a Fields
  sheet. A cell over Excel's 32,767 characters is cut with a visible mark and flagged in
  ``cut_in_excel``;
- ``codebook.csv``: every column of the article table and of ``index.csv``, ``changes.csv`` and
  ``sources.csv``, with its type, meaning and allowed values (taken from the version's own
  files);
- ``csv/<configuration>/<configuration>-YYYY.csv.gz``: every article as CSV, one file per
  configuration and publication year (UTC), rows sorted by id, gzip with a fixed level and no
  time stamp, so a year whose rows did not change keeps its bytes.

In the CSV files and the workbook a list (``authors``, ``translators``, ``near_duplicates`` and
the other list columns) is JSON text, a time is ``YYYY-MM-DDTHH:MM:SSZ`` (UTC) and an empty cell
has no value. :func:`write_layer` writes the files from a release's rows; :func:`problems`
checks them against the Parquet files row for row (each row's id, year, configuration and
the hash of its text), so a CSV can never say what its table does not.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import re
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from commonswire import xlsx

if TYPE_CHECKING:
    from commonswire.release import Release

#: The first version that carries the layer; ``release check`` fails on a later one without it.
FIRST_VERSION = (0, 3, 2)
SAMPLE_FILE = "00_start_here_sample.csv"
SAMPLE_BOOK = "00_start_here_sample.xlsx"
CODEBOOK_FILE = "codebook.csv"
CSV_DIR = "csv"
#: The sample rule: a row is in when the first 8 bytes of SHA-256(SALT + id), read as an
#: unsigned integer, fall under 2**64 // SAMPLE_ONE_IN (set so that 0.3.1 gives about 1,000).
SALT = "commonswire-start-here-1"
SAMPLE_ONE_IN = 297
THRESHOLD = 2**64 // SAMPLE_ONE_IN
GZIP_LEVEL = 6
BOM = "﻿"
CUT_FLAG = "cut_in_excel"
CUT_MARK = (
    " [... cut at Excel's limit of 32,767 characters; the whole text is in "
    "00_start_here_sample.csv and the Parquet files]"
)
CODEBOOK_HEADER = ("table", "column", "type", "meaning", "allowed_values")
#: On Kaggle, a configuration's plain CSV over this size is left out (Kaggle unpacks .gz).
KAGGLE_CSV_MAX = 500_000_000
KAGGLE_INPUT = "/kaggle/input/commonswire"
TIME_COLUMNS = frozenset({"published_at", "updated_at", "retrieved_at"})
INT_COLUMNS = frozenset({"n_links", "n_links_external"})
LIST_COLUMNS = frozenset(
    {
        "authors",
        "translators",
        "near_duplicates",
        "publisher_categories",
        "publisher_tags",
        "link_hosts",
        "other_versions",
    }
)
#: The columns of sources.csv whose values are a short fixed list (the codebook lists them).
SOURCE_VALUE_COLUMNS = (
    "kind",
    "status",
    "reason_code",
    "access",
    "bulk_clause",
    "robots",
    "terms_automation",
    "tracking_required",
)
_CSV_LIMIT = 2**31 - 1
_BATCH = 500


# --- Versions and the sample rule ----------------------------------------------------------


def version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


def wanted(version: str) -> bool:
    """Whether a version carries the layer (every version from 0.3.2 on)."""
    try:
        return version_tuple(version) >= FIRST_VERSION
    except ValueError:
        return False


def in_sample(row_id: str) -> bool:
    """The sample rule: depends on the id alone, so a row stays in while it is released."""
    digest = hashlib.sha256((SALT + row_id).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") < THRESHOLD


def csv_path(config: str, year: int) -> str:
    return f"{CSV_DIR}/{config}/{config}-{year}.csv.gz"


# --- Cells ---------------------------------------------------------------------------------


def cell(column: str, value: Any) -> str:
    """A value as the CSV files write it."""
    if value is None:
        return ""
    if column in LIST_COLUMNS:
        return json.dumps(list(value), ensure_ascii=False)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(value)


def row_cells(row: Mapping[str, Any], cols: Sequence[str]) -> list[str]:
    return [cell(c, row.get(c)) for c in cols]


def utf16_len(text: str) -> int:
    """A text's length as Excel counts it (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def cut(text: str) -> tuple[str, bool]:
    """A text within Excel's cell limit: as it is, or cut with :data:`CUT_MARK` at its end."""
    if utf16_len(text) <= xlsx.MAX_CELL:
        return text, False
    keep = xlsx.MAX_CELL - utf16_len(CUT_MARK)
    head = text[:keep]
    while utf16_len(head) > keep:
        head = head[:-1]
    return head + CUT_MARK, True


def _csv_bytes(rows: Iterable[Sequence[str]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


class _Sink(io.RawIOBase):
    """A file that counts and hashes what is written to it."""

    def __init__(self, fh: io.BufferedWriter) -> None:
        self.fh = fh
        self.sha = hashlib.sha256()
        self.n = 0

    def writable(self) -> bool:
        return True

    def write(self, b: Any) -> int:  # type: ignore[override]
        data = bytes(b)
        self.fh.write(data)
        self.sha.update(data)
        self.n += len(data)
        return len(data)


# --- Facts about a release, for the card and the manifest ----------------------------------


def _all_rows(release: Release) -> Iterator[tuple[str, dict]]:
    from commonswire.release import CONFIGURATIONS

    for config in CONFIGURATIONS:
        for r in release.rows.get(config, []):
            yield config, r


def facts(release: Release) -> dict[str, Any]:
    """What the card's "Start here" and the manifest say about the layer, from the rows alone
    (no file, no timing): the same rows give the same facts."""
    from commonswire.release import CONFIGURATIONS, columns

    cols = columns(release.version)
    years: dict[str, Counter[int]] = {c: Counter() for c in CONFIGURATIONS}
    over = 0
    sample = []
    for config, r in _all_rows(release):
        years[config][r["published_at"].year] += 1
        if utf16_len(r["text"]) > xlsx.MAX_CELL:
            over += 1
        if in_sample(r["id"]):
            sample.append(r)
    long_cells = [
        sum(1 for c in cols if utf16_len(cell(c, r.get(c))) > xlsx.MAX_CELL) for r in sample
    ]
    n_by = len(release.rows.get("by", []))
    return {
        "first_version": ".".join(str(x) for x in FIRST_VERSION),
        "sample_rows": len(sample),
        "sample_rule": (
            f"SHA-256 of '{SALT}' and the id; first 8 bytes as an unsigned integer below "
            f"2**64 // {SAMPLE_ONE_IN}"
        ),
        "sample_cut_cells": sum(long_cells),
        "sample_cut_rows": sum(1 for n in long_cells if n),
        "csv_files": sum(len(v) for v in years.values()),
        "csv_years": {c: [min(v), max(v)] if v else [] for c, v in years.items() if v or c == "by"},
        "rows_per_csv_file_max": max((n for v in years.values() for n in v.values()), default=0),
        "texts_over_excel_cell_limit": over,
        "by_shards": max(1, -(-n_by // 50_000)),
        "rows": sum(len(v) for v in release.rows.values()),
    }


# --- The codebook --------------------------------------------------------------------------

_TYPES = {"id": "string", "string": "string", "url": "string", "integer": "integer"}


def _type(table: str, name: str, kaggle_type: str) -> str:
    if table == "articles" and name in LIST_COLUMNS:
        return "list of strings (JSON text in the CSV files and the workbook)"
    if kaggle_type == "datetime":
        if table == "sources.csv":
            return "date (YYYY-MM-DD)"
        return "timestamp, UTC (YYYY-MM-DDTHH:MM:SSZ in the CSV files)"
    if kaggle_type == "decimal":
        return "number"
    if table == "articles" and name in INT_COLUMNS:
        return "integer (empty when not known)"
    return _TYPES.get(kaggle_type, kaggle_type)


def _values(values: Iterable[str], limit: int = 60) -> str:
    got = sorted({v for v in values if v})
    if not got:
        return ""
    if len(got) > limit:
        return f"{len(got)} values (free text)"
    return "; ".join(got)


def _read_csv(data: bytes) -> list[dict[str, str]]:
    csv.field_size_limit(_CSV_LIMIT)
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def codebook_rows(
    release: Release, sources_csv: bytes, changes_csv: bytes | None
) -> list[list[str]]:
    """The codebook: one line per column of each table, its values from the version's files."""
    from commonswire.release import columns
    from commonswire.release_pack import (
        CHANGE_COLUMNS,
        INDEX_COLUMNS,
        ROW_COLUMNS,
        SOURCE_COLUMNS,
    )

    cols = columns(release.version)
    rows = [r for _, r in _all_rows(release)]
    seen: dict[str, Counter[str]] = defaultdict(Counter)
    for r in rows:
        for c in ("kind", "language", "license", "license_url", "status"):
            seen[c][r[c]] += 1
    configs = sorted({c for c, _ in _all_rows(release)})
    article_values = {
        "id": "cw_ and 16 lowercase hex digits",
        "source_id": f"one of the {len({r['source_id'] for r in rows})} sources with rows in "
        "this version (sources.csv)",
        "content_hash": "64 lowercase hex digits",
        "n_links": "0 or more; empty when not known",
        "n_links_external": "0 or more; empty when not known",
        **{c: _values(seen[c]) for c in seen},
    }
    by_name = {c[0]: c for c in ROW_COLUMNS}
    out = [list(CODEBOOK_HEADER)]
    for name in cols:
        _, kt, meaning = by_name[name]
        out.append(
            ["articles", name, _type("articles", name, kt), meaning, article_values.get(name, "")]
        )
    out.append(
        [
            SAMPLE_BOOK,
            CUT_FLAG,
            "integer",
            "1 when a cell of the row was cut at Excel's limit of 32,767 characters (the cut "
            "cell ends with a mark; the whole text is in the CSV and Parquet files), else 0",
            "0; 1",
        ]
    )
    for name, kt, meaning in INDEX_COLUMNS:
        values = {
            "configuration": "; ".join(configs),
            "license": article_values["license"],
            "id": article_values["id"],
            "content_hash": article_values["content_hash"],
        }.get(name, "")
        out.append(["index.csv", name, _type("index.csv", name, kt), meaning, values])
    if changes_csv is not None:
        changes = _read_csv(changes_csv)
        header = list(changes[0]) if changes else [c[0] for c in CHANGE_COLUMNS]
        by_change = {c[0]: c for c in CHANGE_COLUMNS}
        for name in header:
            _, kt, meaning = by_change.get(name, (name, "string", ""))
            values = {
                "change": _values(r.get("change", "") for r in changes),
                "version": _values(r.get("version", "") for r in changes),
                "id": article_values["id"],
            }.get(name, "")
            out.append(["changes.csv", name, _type("changes.csv", name, kt), meaning, values])
    sources = _read_csv(sources_csv)
    header = list(sources[0]) if sources else [c[0] for c in SOURCE_COLUMNS]
    by_source = {c[0]: c for c in SOURCE_COLUMNS}
    for name in header:
        _, kt, meaning = by_source.get(name, (name, "string", ""))
        values = _values(r.get(name, "") for r in sources) if name in SOURCE_VALUE_COLUMNS else ""
        out.append(["sources.csv", name, _type("sources.csv", name, kt), meaning, values])
    return out


# --- The workbook --------------------------------------------------------------------------


def read_me_rows(version: str, info: Mapping[str, Any]) -> list[list[str]]:
    from commonswire import citation

    return [
        [f"CommonsWire {version}: a sample of {info['sample_rows']:,} articles"],
        [""],
        [
            "CommonsWire is a full-text corpus of news articles whose publishers allow their text "
            "to be shared again. Each row is one article: its body text as published, its "
            "metadata, its license and the credit line its publisher asks for."
        ],
        [""],
        [
            "Each row has its own license (license, license_url): the licenses differ from row "
            "to row. Keep each article's credit_line with its text wherever you use or share "
            "it, and say if you changed the text."
        ],
        [""],
        [
            f"This workbook is a sample: {info['sample_rows']:,} of the {info['rows']:,} "
            "articles of this version, a uniform random sample by article id (every article "
            "has the same chance), not a balanced one by publisher, language or year. The rows "
            "are sorted by id."
        ],
        [
            f"Excel holds at most 32,767 characters in a cell: {info['sample_cut_cells']:,} "
            f"cells of this sample were cut, each ending with a mark ({CUT_FLAG} = 1). The "
            f"whole texts are in {SAMPLE_FILE} and in the Parquet files."
        ],
        [
            "Lists (authors, translators and the other list columns) are written as JSON text; "
            "times are UTC. The Fields sheet says what each column holds; codebook.csv covers "
            "every file."
        ],
        [""],
        [f"The whole corpus: {citation.HF_URL} (Parquet files, and CSV files by year in csv/)."],
        [f"The same files on Kaggle: {citation.KAGGLE_URL}"],
        [f"Code and the source registry: {citation.REPO}"],
        [""],
        ["How to cite:"],
        [citation.PAPER_FIRST],
        [citation.paper_apa(markdown=False)],
        [citation.DATASET_NEXT],
        [citation.apa(version, markdown=False)],
    ]


def _book_rows(sample: list[dict], cols: Sequence[str]) -> tuple[Iterator[list[object]], list[int]]:
    cuts = [0]

    def gen() -> Iterator[list[object]]:
        yield [*cols, CUT_FLAG]
        for r in sample:
            out: list[object] = []
            flag = 0
            for c in cols:
                v = r.get(c)
                if c in INT_COLUMNS and v is not None:
                    out.append(int(v))
                    continue
                text, was_cut = cut(cell(c, v))
                if was_cut:
                    flag = 1
                    cuts[0] += 1
                out.append(text)
            out.append(flag)
            yield out

    return gen(), cuts


# --- Writing ------------------------------------------------------------------------------


def _entry(out: Path, name: str) -> dict[str, Any]:
    path = out / name
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return {"path": name, "bytes": path.stat().st_size, "sha256": h.hexdigest()}


def _write_bytes(out: Path, name: str, data: bytes) -> dict[str, Any]:
    path = out / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return {"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def write_gz_csv(path: Path, header: Sequence[str], rows: Iterable[Sequence[str]]) -> int:
    """Write rows as a gzipped CSV with no time stamp and no file name in its header (the same
    rows give the same bytes); returns the rows written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    n = 0
    with tmp.open("wb") as fh:
        sink = _Sink(fh)  # type: ignore[arg-type]
        with gzip.GzipFile(
            filename="", mode="wb", compresslevel=GZIP_LEVEL, fileobj=sink, mtime=0
        ) as gz:
            gz.write(_csv_bytes([list(header)]))
            batch: list[Sequence[str]] = []
            for row in rows:
                batch.append(row)
                n += 1
                if len(batch) >= _BATCH:
                    gz.write(_csv_bytes(batch))
                    batch = []
            if batch:
                gz.write(_csv_bytes(batch))
    os.replace(tmp, path)
    return n


def write_layer(
    release: Release, out: Path, sources_csv: bytes, changes_csv: bytes | None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Write the layer's files under ``out`` from the release's rows; return their manifest
    entries (path, bytes, SHA-256) and the facts the manifest keeps under ``access``."""
    from commonswire.release import columns

    cols = columns(release.version)
    info = facts(release)
    entries: list[dict[str, Any]] = []

    sample = sorted((r for _, r in _all_rows(release) if in_sample(r["id"])), key=lambda r: r["id"])
    body = _csv_bytes([list(cols), *(row_cells(r, cols) for r in sample)])
    entries.append(_write_bytes(out, SAMPLE_FILE, BOM.encode("utf-8") + body))

    book = codebook_rows(release, sources_csv, changes_csv)
    entries.append(_write_bytes(out, CODEBOOK_FILE, _csv_bytes(book)))

    rows, cuts = _book_rows(sample, cols)
    fields = [["column", "type", "meaning", "allowed_values"]] + [
        r[1:] for r in book[1:] if r[0] in ("articles", SAMPLE_BOOK)
    ]
    tmp = out / (SAMPLE_BOOK + ".part")
    xlsx.write_workbook(
        tmp,
        [
            xlsx.DataSheet(
                "Read me", read_me_rows(release.version, info), header=False, widths=(120,)
            ),
            xlsx.DataSheet("Sample", rows, widths=tuple(18 for _ in range(len(cols) + 1))),
            xlsx.DataSheet("Fields", fields, widths=(24, 30, 80, 60)),
        ],
    )
    os.replace(tmp, out / SAMPLE_BOOK)
    if cuts[0] != info["sample_cut_cells"]:
        raise RuntimeError(f"cut {cuts[0]} cells, but counted {info['sample_cut_cells']}")
    entries.append(_entry(out, SAMPLE_BOOK))

    groups: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for config, r in _all_rows(release):
        groups[(config, r["published_at"].year)].append(r)
    for (config, year), rs in sorted(groups.items()):
        name = csv_path(config, year)
        rs.sort(key=lambda r: r["id"])
        write_gz_csv(out / name, cols, (row_cells(r, cols) for r in rs))
        entries.append(_entry(out, name))
    return entries, info


# --- Checks --------------------------------------------------------------------------------


def _parquet_rows(out: Path, manifest: Mapping[str, Any]) -> dict[str, tuple[str, int, str, str]]:
    """id -> (configuration, publication year, content hash, SHA-256 of the text as stored),
    from the Parquet files. ``content_hash`` is the hash of the text in Unicode NFC
    (:func:`commonswire.schema.text_hash`), and some texts are stored in another form, so the
    CSV files are checked against the stored text's own hash: byte for byte."""
    import pyarrow.parquet as pq

    got: dict[str, tuple[str, int, str, str]] = {}
    cols = ["id", "published_at", "content_hash", "text"]
    for config, names in manifest["configurations"].items():
        for name in names:
            for batch in pq.ParquetFile(out / name).iter_batches(batch_size=2_000, columns=cols):
                ids, times, hashes, texts = (batch.column(c).to_pylist() for c in cols)
                for rid, at, h, text in zip(ids, times, hashes, texts, strict=True):
                    raw = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    got[rid] = (config, at.year, h, raw)
    return got


def _reader(fh: io.TextIOBase) -> Iterator[list[str]]:
    csv.field_size_limit(_CSV_LIMIT)
    return csv.reader(fh)


def _check_rows(
    name: str,
    lines: Iterator[list[str]],
    cols: Sequence[str],
    want: Mapping[str, tuple[str, int, str, str]],
    ids: set[str],
) -> list[str]:
    problems: list[str] = []
    header = next(lines, None)
    if header != list(cols):
        return [f"{name}: its columns are not the version's columns"]
    i_id, i_text, i_hash = cols.index("id"), cols.index("text"), cols.index("content_hash")
    seen = 0
    for row in lines:
        seen += 1
        rid = row[i_id] if len(row) == len(cols) else "?"
        if len(row) != len(cols):
            problems.append(f"{name}: line {seen + 1} has {len(row)} cells, not {len(cols)}")
        elif rid not in ids:
            problems.append(f"{name}: {rid} does not belong in this file")
        elif row[i_hash] != want[rid][2]:
            problems.append(f"{name}: {rid}'s content_hash differs from the Parquet files")
        elif hashlib.sha256(row[i_text].encode("utf-8")).hexdigest() != want[rid][3]:
            problems.append(f"{name}: {rid}'s text differs from the Parquet files")
        if len(problems) >= 5:
            problems.append(f"{name}: stopped after 5 problems")
            return problems
    if seen != len(ids):
        problems.append(f"{name}: {seen} rows, but the Parquet files have {len(ids)}")
    return problems


def _sheet_ids(path: Path, sheet: int) -> tuple[list[str], int]:
    """The first column of a workbook sheet (after its header) and the count of rows whose
    last cell is 1 (the cut flag)."""
    from xml.etree import ElementTree

    main = f"{{{xlsx.MAIN}}}"
    ids: list[str] = []
    flagged = 0
    with zipfile.ZipFile(path) as z, z.open(f"xl/worksheets/sheet{sheet}.xml") as fh:
        head = fh.read(4096)
        if b"<!DOCTYPE" in head:
            raise ValueError(f"{path.name}: a sheet declares a document type")
        for _, el in ElementTree.iterparse(io.BytesIO(head + fh.read()), events=("end",)):
            if el.tag != f"{main}row":
                continue
            if el.get("r") == "1":
                el.clear()
                continue
            cells = el.findall(f"{main}c")
            first = cells[0].find(f"{main}is/{main}t") if cells else None
            ids.append(first.text or "" if first is not None else "")
            last = cells[-1].find(f"{main}v") if cells else None
            if last is not None and last.text == "1":
                flagged += 1
            el.clear()
    return ids, flagged


def problems(out: Path, manifest: Mapping[str, Any]) -> list[str]:
    """The layer's checks: its files are there and listed, one CSV per configuration and year
    with rows and none other, every CSV row matches its Parquet row (id, year, configuration,
    the hash of its text), the sample is exactly the rule's rows, the workbook holds the same
    ids and the cut count the manifest gives, and the card opens with "Start here"."""
    from commonswire.release import columns

    found: list[str] = []
    listed = {f["path"] for f in manifest.get("files", [])}
    info = manifest.get("access")
    if not isinstance(info, Mapping):
        found.append("manifest.json has no 'access' block (the easy-access layer's facts)")
        info = {}
    cols = list(columns(manifest["version"]))
    want = _parquet_rows(out, manifest)
    by_file: dict[str, set[str]] = defaultdict(set)
    for rid, (config, year, _, _) in want.items():
        by_file[csv_path(config, year)].add(rid)
    names = [SAMPLE_FILE, SAMPLE_BOOK, CODEBOOK_FILE, *sorted(by_file)]
    for name in names:
        if name not in listed:
            found.append(f"{name} (easy-access layer) is not in the manifest")
        if not (out / name).exists():
            found.append(f"{name} (easy-access layer) is missing")
    extra = sorted(p for p in listed if p.startswith(CSV_DIR + "/") and p not in by_file)
    found += [f"{p}: no rows of this version belong in it" for p in extra]
    if found:
        return found
    for name, ids in sorted(by_file.items()):
        with gzip.open(out / name, "rt", encoding="utf-8", newline="") as fh:
            found += _check_rows(name, _reader(fh), cols, want, ids)
    sample_ids = {rid for rid in want if in_sample(rid)}
    raw = (out / SAMPLE_FILE).read_bytes()
    if not raw.startswith(BOM.encode("utf-8")):
        found.append(f"{SAMPLE_FILE} does not begin with a UTF-8 byte order mark")
    text = raw.decode("utf-8-sig")
    lines = _reader(io.StringIO(text, newline=""))
    found += _check_rows(SAMPLE_FILE, lines, cols, want, sample_ids)
    if info.get("sample_rows") != len(sample_ids):
        found.append(
            f"manifest.json: access.sample_rows is {info.get('sample_rows')}, the rule gives "
            f"{len(sample_ids)}"
        )
    try:
        book_ids, flagged = _sheet_ids(out / SAMPLE_BOOK, 2)
    except (OSError, KeyError, ValueError, SyntaxError) as exc:
        found.append(f"{SAMPLE_BOOK} cannot be read: {exc}")
    else:
        if book_ids != sorted(sample_ids):
            found.append(f"{SAMPLE_BOOK}: its Sample sheet does not hold the sample's ids")
        cut_rows = info.get("sample_cut_rows", 0)
        if flagged != cut_rows:
            found.append(
                f"{SAMPLE_BOOK}: {flagged} rows flagged as cut, the manifest counts {cut_rows}"
            )
    card = out / "README.md"
    if card.exists():
        heads = re.findall(r"^## (.+)$", card.read_text(encoding="utf-8"), re.M)
        if heads and heads[0].strip() != "Start here":
            found.append("README.md does not open with '## Start here' (the easy-access layer)")
    return found


# --- Kaggle ---------------------------------------------------------------------------------


def kaggle_csv_name(config: str) -> str:
    return f"commonswire-{config}.csv"


def _gz_size(path: Path) -> int:
    n = 0
    with gzip.open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            n += len(chunk)
    return n


def kaggle_csvs(
    release_dir: Path, manifest: Mapping[str, Any], folder: Path, *, limit: int = KAGGLE_CSV_MAX
) -> dict[str, int | None]:
    """Write one plain CSV per configuration into the Kaggle folder (its year files in order,
    one header), unless it would pass ``limit`` bytes. Returns configuration -> bytes written,
    or None when left out."""
    paths = sorted(f["path"] for f in manifest["files"] if f["path"].startswith(CSV_DIR + "/"))
    by_config: dict[str, list[str]] = defaultdict(list)
    for p in paths:
        by_config[p.split("/")[1]].append(p)
    out: dict[str, int | None] = {}
    for config, names in sorted(by_config.items()):
        header = b""
        total = 0
        for name in names:
            with gzip.open(release_dir / name, "rb") as fh:
                header = fh.readline()
            total += _gz_size(release_dir / name) - len(header)
        total += len(header)
        target = folder / kaggle_csv_name(config)
        if total > limit:
            if target.exists():
                raise FileExistsError(
                    f"{target} is there, but this pack leaves {config}'s CSV out (over "
                    f"{limit:,} bytes); move it away, so it is not uploaded by mistake"
                )
            out[config] = None
            continue
        with target.open("wb") as dst:
            dst.write(header)
            for name in names:
                with gzip.open(release_dir / name, "rb") as fh:
                    fh.readline()
                    for chunk in iter(lambda fh=fh: fh.read(1 << 20), b""):
                        dst.write(chunk)
        out[config] = target.stat().st_size
    return out


# --- "Start here" -------------------------------------------------------------------------


def _join_and(parts: list[str]) -> str:
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else "".join(parts)


def r_lines() -> str:
    """Three lines of base R (no package) that stack every article of the three configurations
    from the gzipped CSV files and add each row's publisher from sources.csv."""
    return "\n".join(
        [
            'f <- list.files("csv", pattern = "\\\\.csv\\\\.gz$", recursive = TRUE, '
            "full.names = TRUE)",
            'x <- do.call(rbind, lapply(f, function(p) cbind(read.csv(p, encoding = "UTF-8", '
            'na.strings = ""), configuration = basename(dirname(p)))))',
            's <- read.csv("sources.csv", encoding = "UTF-8", na.strings = ""); s$publisher <- '
            'sub(" (English)", "", s$name[match(ifelse(is.na(s$edition_of), s$source_id, '
            's$edition_of), s$source_id)], fixed = TRUE); x <- merge(x, s[c("source_id", '
            '"publisher")], by = "source_id", all.x = TRUE)',
        ]
    )


def python_lines(kaggle: bool = False, base: str | None = None) -> str:
    """Three lines of Python (pandas) that do the same from the Parquet files. ``base`` replaces
    the folder (tests run the lines against a local copy)."""
    if kaggle:
        where = base or KAGGLE_INPUT
        first = f'import re, pandas as pd; from pathlib import Path; d = Path("{where}")'
        stack = (
            "x = pd.concat([pd.read_parquet(p).assign(configuration=re.match("
            'r"commonswire-(by-sa|by|pd)", p.name).group(1)) for p in '
            'sorted(d.glob("commonswire-*.parquet"))], ignore_index=True)'
        )
        sources = 'pd.read_csv(d / "sources.csv", keep_default_na=False)'
    else:
        where = base or "."
        first = f'import pandas as pd; from pathlib import Path; d = Path("{where}")'
        stack = (
            "x = pd.concat([pd.read_parquet(p).assign(configuration=p.parent.name) for p in "
            'sorted(d.glob("data/*/*.parquet"))], ignore_index=True)'
        )
        sources = 'pd.read_csv(d / "sources.csv", keep_default_na=False)'
    return "\n".join(
        [
            first + "; " + stack,
            f's = {sources}; s["publisher"] = s["edition_of"].where(s["edition_of"] != "", '
            's["source_id"]).map(s.set_index("source_id")["name"]).str.removesuffix(" (English)")',
            'x = x.merge(s[["source_id", "publisher"]], on="source_id", how="left")',
        ]
    )


def start_here(
    version: str,
    info: Mapping[str, Any],
    *,
    kaggle: bool = False,
    kaggle_csv: Mapping[str, int | None] | None = None,
) -> str:
    """The "Start here" section (Markdown, its heading included), for the card or, with
    ``kaggle``, for the Kaggle description (flat file names, the configurations' plain CSVs)."""
    from commonswire import citation

    rows, sample = int(info["rows"]), int(info["sample_rows"])
    years = info.get("csv_years") or {}
    by_years = years.get("by") or [0, 0]
    last = by_years[1]
    over = int(info.get("texts_over_excel_cell_limit", 0))
    cut_cells = int(info.get("sample_cut_cells", 0))
    shards = int(info.get("by_shards", 1))
    parquet = (
        ("commonswire-by-00000.parquet" if shards > 1 else "commonswire-by.parquet")
        if kaggle
        else f"data/by/train-00000-of-{shards:05d}.parquet"
    )
    year_csv = f"csv/by/by-{last}.csv.gz"
    lines = [
        "## Start here",
        "**Which file.**",
        f"- **To look at articles in Excel or another spreadsheet:** `{SAMPLE_FILE}`: "
        f"{sample:,} of the {rows:,} articles, with every column and the whole text. It is a "
        "uniform random sample by article id (every article has the same chance), not a "
        f"balanced one by publisher, language or year. The same rows in Excel: `{SAMPLE_BOOK}`, "
        "with a Read me sheet and a Fields sheet. Each row keeps its own `license`, "
        "`license_url` and `credit_line`: the licenses differ from row to row, and the credit "
        "line stays with the text.",
    ]
    if kaggle:
        kept = [c for c, n in (kaggle_csv or {}).items() if n is not None]
        gone = [c for c, n in (kaggle_csv or {}).items() if n is None]
        line = "- **For every article without Parquet:** "
        if kept:
            line += (
                ", ".join(f"`{kaggle_csv_name(c)}`" for c in kept)
                + " (plain CSV, one per configuration)."
            )
        if gone:
            line += (
                (" " if kept else "")
                + _join_and([f"`{c}`" for c in gone])
                + (" is" if len(gone) == 1 else " are")
                + " here as Parquet only (a plain CSV would pass 500 MB); the gzipped CSV "
                "files, one per configuration and publication year, are on Hugging Face, in "
                + _join_and([f"`csv/{c}/`" for c in gone])
                + f" at {citation.HF_URL}."
            )
        lines.append(line)
        lines.append(
            f"- **For analysis:** the Parquet files (`{parquet}` and the rest; `commonswire-by-sa"
            ".parquet`, `commonswire-pd.parquet`), the full release. Parquet is a compressed file "
            "format for tables that keeps each column's type; R (arrow), Python (pandas) and "
            "DuckDB read it directly."
        )
    else:
        lines += [
            f"- **For all {rows:,} articles without Parquet:** the gzipped CSV files in `csv/`, "
            f"one per configuration and publication year (`{year_csv}`; "
            f"{int(info['csv_files']):,} files).",
            f"- **For analysis:** the Parquet files in `data/` (`{parquet}` and the rest; one "
            "folder per configuration), the full release, which the dataset viewer and "
            "`load_dataset` read. Parquet is a compressed file format for tables that keeps each "
            "column's type; R (arrow), Python (pandas) and DuckDB read it directly.",
        ]
    lines += [
        f"- **What a column means:** `{CODEBOOK_FILE}` (every column of every file: its type, "
        "meaning and allowed values).",
        "- **Which articles, without text:** `index.csv`. **What changed, version by version:** "
        "`changes.csv`. **The publishers and the evidence for their licenses:** `sources.csv`.",
        "",
        (
            f"On Kaggle the files are in `{KAGGLE_INPUT}/` (or use the Download button)."
            if kaggle
            else "Every file is on the Files and versions tab, or download them all with "
            f"`hf download {citation.HF_URL.rsplit('/datasets/', 1)[1]} --repo-type dataset "
            "--local-dir commonswire`."
        ),
        "",
        "**Opening the files.**",
        f"- **Excel:** open `{SAMPLE_BOOK}`. For a CSV file, use Data > From Text/CSV and choose "
        "UTF-8" + ("" if kaggle else "; unzip a `.csv.gz` file first") + ". A cell holds at "
        f"most 32,767 characters: {over:,} "
        + ("article" if over == 1 else "articles")
        + " of this version "
        + ("has a longer text" if over == 1 else "have longer texts")
        + (
            f", and the workbook cuts {cut_cells:,} "
            + ("cell" if cut_cells == 1 else "cells")
            + " of the sample with a visible mark"
            if cut_cells
            else " (none of them is in the sample, so the workbook cuts nothing)"
        )
        + ". Read long texts in R, Python or Stata.",
        "- **SPSS:** File > Import Data > CSV Data, on "
        + ("a CSV file" if kaggle else "an unzipped CSV file")
        + ", with the encoding UTF-8.",
        '- **Stata:** `import delimited using "'
        + (kaggle_csv_name("pd") if kaggle else f"by-{last}.csv")
        + '", varnames(1) encoding(utf-8) bindquote(strict) maxquotedrows(unlimited)`'
        + ("" if kaggle else ", on an unzipped CSV file")
        + " (texts hold line breaks inside quotes).",
        "- **R:** "
        + (
            f'`arrow::read_parquet("{KAGGLE_INPUT}/{parquet}")` reads a Parquet file; '
            f'`read.csv("{KAGGLE_INPUT}/{kaggle_csv_name("pd")}", encoding = "UTF-8", '
            'na.strings = "")` reads a CSV.'
            if kaggle
            else f'`read.csv("{year_csv}", encoding = "UTF-8", na.strings = "")` reads a '
            f'gzipped CSV as it is; `arrow::read_parquet("{parquet}")` reads a Parquet file.'
        ),
        "- **Python:** "
        + (
            f'`pandas.read_parquet("{KAGGLE_INPUT}/{parquet}")`.'
            if kaggle
            else f'`pandas.read_parquet("{parquet}")`, or `pandas.read_csv("{year_csv}", '
            "keep_default_na=False)`."
        ),
        "",
        "In the CSV files and the workbook, times are UTC (`2026-11-30T12:00:00Z`), a list "
        "(`authors`, `translators`, `near_duplicates` and the other list columns) is JSON text "
        f'(`["A", "B"]`), and an empty cell has no value. `{SAMPLE_FILE}` begins with a byte '
        "order mark, so Excel shows every script.",
        "",
    ]
    if kaggle:
        lines += [
            "**Every article in one table, with each row's publisher**, in Python (pandas), "
            "from the Parquet files:",
            "",
            "```python",
            python_lines(kaggle=True),
            "```",
            "",
            "In R, read one file at a time with `arrow::read_parquet`; three lines of base R "
            "that stack every configuration from the CSV files by year are on the dataset card "
            f"on Hugging Face ({citation.HF_URL}).",
        ]
    else:
        lines += [
            "**Every article in one table, with each row's publisher.** Run these in the folder "
            "you downloaded. In R (base R, no package), from the CSV files:",
            "",
            "```r",
            r_lines(),
            "```",
            "",
            "In Python (pandas), from the Parquet files:",
            "",
            "```python",
            python_lines(),
            "```",
        ]
    lines += [
        "",
        "`x` has one row per article and two more columns: `configuration` (`by`, `by-sa` or "
        "`pd`) and `publisher` (the publisher's name from `sources.csv`; a language edition "
        "takes its main site's name, without the language that name may carry). Stacking every "
        "article takes several gigabytes of memory; read one file to start small.",
    ]
    return _wrap_prose(lines)


def _wrap_prose(lines: list[str]) -> str:
    """Prose wrapped as the card wraps it; code blocks kept as they are."""
    from commonswire.release_text import _wrap

    out, code = [], False
    for line in lines:
        if line.startswith("```"):
            code = not code
            out.append(line)
        else:
            out.append(line if code or not line else _wrap(line))
    return "\n".join(out)
