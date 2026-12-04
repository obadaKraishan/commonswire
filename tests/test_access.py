"""The easy-access layer (commonswire.access, commonswire.xlsx), with invented articles only."""

from __future__ import annotations

import csv
import gzip
import io
import json
import zipfile
from collections import Counter
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest

from commonswire import access, citation, xlsx
from commonswire import release as rel
from commonswire.card03 import short_text_lines
from commonswire.cli import main
from commonswire.release import Release, rebuild, verify
from commonswire.release_pack import kaggle_folder
from commonswire.sources import parse_row
from commonswire.update import UpdateResult, file_changes, grouped_paths
from test_release import SENTENCE, article, build, corpus, series  # noqa: F401
from test_sources import row

MAIN = f"{{{xlsx.MAIN}}}"


@pytest.fixture
def everyone(monkeypatch):
    """Every row in the sample (the invented corpus has a handful of rows)."""
    monkeypatch.setattr(access, "THRESHOLD", 2**64)


def sheet_rows(path, n):
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read(f"xl/worksheets/sheet{n}.xml"))
    out = []
    for r in root.iter(f"{MAIN}row"):
        cells: list[str] = []
        for c in r.iter(f"{MAIN}c"):
            letters = "".join(ch for ch in c.get("r", "") if ch.isalpha())
            at = 0
            for ch in letters:
                at = at * 26 + ord(ch) - 64
            cells += [""] * (at - 1 - len(cells))  # an empty cell is not written
            t = c.find(f"{MAIN}is/{MAIN}t")
            v = c.find(f"{MAIN}v")
            cells.append(t.text if t is not None else (v.text if v is not None else ""))
        out.append(cells)
    return out


def sheet_names(path):
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("xl/workbook.xml"))
    return [s.get("name") for s in root.iter(f"{MAIN}sheet")]


# --- The rule, the cells, the cut ------------------------------------------------------------


def test_the_sample_rule_depends_on_the_id_alone_and_takes_about_one_in_297():
    ids = [f"cw_{i:016x}" for i in range(30_000)]
    picked = [i for i in ids if access.in_sample(i)]
    assert 60 <= len(picked) <= 145  # 30,000 / 297 is about 101
    assert picked == [i for i in ids if access.in_sample(i)]  # the same ids every time
    assert access.THRESHOLD == 2**64 // 297 and access.SALT == "commonswire-start-here-1"


def test_versions_from_0_3_2_carry_the_layer():
    assert not access.wanted("0.3.1") and not access.wanted("0.2.9")
    assert access.wanted("0.3.2") and access.wanted("0.4.0") and access.wanted("1.0.0")
    assert not access.wanted("not-a-version")


def test_cells_write_lists_as_json_times_in_utc_and_nothing_for_null():
    at = datetime(2026, 11, 30, 12, 0, 5, tzinfo=timezone.utc)
    assert access.cell("authors", ["Zoë Invented", "Ana"]) == '["Zoë Invented", "Ana"]'
    assert access.cell("near_duplicates", []) == "[]"
    assert access.cell("published_at", at) == "2026-11-30T12:00:05Z"
    assert access.cell("updated_at", None) == ""
    assert access.cell("n_links", 7) == "7"
    assert access.cell("title", "An invented title") == "An invented title"


def test_a_cell_over_excels_limit_is_cut_with_a_mark_counting_as_excel_does():
    short, cut = access.cut("x" * 100)
    assert (short, cut) == ("x" * 100, False)
    text, cut = access.cut("y" * 40_000)
    assert cut and text.endswith(access.CUT_MARK) and len(text) == xlsx.MAX_CELL
    # A character outside the Basic Multilingual Plane counts twice in Excel (UTF-16).
    text, cut = access.cut("\U0001f600" * 20_000)
    assert cut and access.utf16_len(text) <= xlsx.MAX_CELL
    assert access.utf16_len("\U0001f600") == 2


def test_the_workbook_writer_keeps_excels_limits_and_writes_the_same_bytes(tmp_path):
    rows = [["id", "text", "n"], ["a", "one\x01two", 3], ["b", "_x0041_ stays", None]]
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    assert xlsx.write_workbook(a, [xlsx.DataSheet("Sheet", rows)]) == {"Sheet": 3}
    xlsx.write_workbook(b, [xlsx.DataSheet("Sheet", rows)])
    assert a.read_bytes() == b.read_bytes()
    got = sheet_rows(a, 1)
    assert got[1] == ["a", "one_x0001_two", "3"] and got[2] == ["b", "_x005F_x0041_ stays"]
    with pytest.raises(xlsx.WorkbookError, match="over Excel's 32,767"):
        xlsx.write_workbook(tmp_path / "c.xlsx", [xlsx.DataSheet("S", [["z" * 40_000]])])
    with pytest.raises(ValueError, match="cannot name a sheet"):
        xlsx.write_workbook(tmp_path / "d.xlsx", [xlsx.DataSheet("a/b", rows)])
    with pytest.raises(ValueError, match="different names"):
        xlsx.write_workbook(tmp_path / "e.xlsx", [xlsx.DataSheet("S", []), xlsx.DataSheet("s", [])])
    assert xlsx.column_name(0) == "A" and xlsx.column_name(26) == "AA"


# --- The layer of a built version -----------------------------------------------------------


def test_a_version_carries_the_layer_and_passes_its_checks(tmp_path, series, everyone):  # noqa: F811
    corpus(tmp_path)
    r, out, m = build(tmp_path)
    cols = list(rel.columns("9.9.0"))
    names = [f["path"] for f in m["files"]]
    assert names[0] == access.SAMPLE_FILE  # first in the file list
    assert {access.SAMPLE_BOOK, access.CODEBOOK_FILE} <= set(names)
    years = sorted(p for p in names if p.startswith("csv/"))
    assert years == [
        "csv/by-sa/by-sa-2026.csv.gz",
        "csv/by/by-2026.csv.gz",
        "csv/pd/pd-2018.csv.gz",
    ]
    info = m["access"]
    rows = sum(len(v) for v in r.rows.values())
    assert info["sample_rows"] == rows and info["csv_files"] == 3 and info["rows"] == rows
    assert list(m)[-2:] == ["access", "files"]
    assert verify(out) == []

    raw = (out / access.SAMPLE_FILE).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    sample = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    assert sample[0] == cols and len(sample) == rows + 1
    assert [x[0] for x in sample[1:]] == sorted(x[0] for x in sample[1:])
    licenses = {x[cols.index("license")] for x in sample[1:]}
    assert len(licenses) == 3  # each row keeps its own license
    assert all(x[cols.index("credit_line")] for x in sample[1:])
    assert json.loads(sample[1][cols.index("authors")]) is not None

    gz = (out / "csv/by/by-2026.csv.gz").read_bytes()
    assert gz[3] == 0 and gz[4:8] == b"\x00\x00\x00\x00"  # no file name, no time stamp
    lines = list(csv.reader(io.StringIO(gzip.decompress(gz).decode(), newline="")))
    assert lines[0] == cols and [x[0] for x in lines[1:]] == sorted(x[0] for x in lines[1:])

    book = out / access.SAMPLE_BOOK
    assert sheet_names(book) == ["Read me", "Sample", "Fields"]
    got = sheet_rows(book, 2)
    assert got[0] == [*cols, access.CUT_FLAG] and len(got) == rows + 1
    read_me = [x[0] for x in sheet_rows(book, 1) if x]
    assert "a uniform random sample" in " ".join(read_me)
    # How to cite: the paper first, then the data set and its version.
    cite = read_me[read_me.index("How to cite:") :]
    assert cite == [
        "How to cite:",
        citation.PAPER_FIRST,
        citation.paper_apa(markdown=False),
        citation.DATASET_NEXT,
        citation.apa("9.9.0", markdown=False),
    ]
    assert "arXiv:2612.05772" in cite[2] and "https://doi.org/10.48550/arXiv.2612.05772" in cite[2]

    code = list(csv.reader(io.StringIO((out / access.CODEBOOK_FILE).read_text())))
    assert code[0] == list(access.CODEBOOK_HEADER)
    tables = Counter(x[0] for x in code[1:])
    assert tables["articles"] == len(cols) and tables["index.csv"] == 7
    assert tables["sources.csv"] == len(next(csv.reader((out / "sources.csv").open())))
    kinds = next(x for x in code if x[:2] == ["articles", "kind"])
    assert kinds[4] == "fact-check; news"  # the version's own values
    lists = next(x for x in code if x[:2] == ["articles", "authors"])
    assert "JSON text" in lists[2]

    card = (out / "README.md").read_text()
    assert card.index("## Start here") < card.index("## About this version")
    assert access.r_lines() in card and access.python_lines() in card
    assert "configs:" in card and "csv/" not in card.split("---", 2)[1]  # configs: Parquet only


def test_the_same_rows_give_the_same_layer_and_a_new_row_moves_no_other(
    tmp_path,
    series,  # noqa: F811
):
    corpus(tmp_path)
    _, a, ma = build(tmp_path, "a")
    _, b, mb = build(tmp_path, "b")
    assert ma == mb
    for f in ma["files"]:
        assert (a / f["path"]).read_bytes() == (b / f["path"]).read_bytes(), f["path"]
    rows_dir = tmp_path / "data" / "interim" / "rows"
    with (rows_dir / "gamma.jsonl").open("a") as fh:
        fh.write(json.dumps(article("gamma", 9, "An invented later record.", days=-3000)) + "\n")
    _, _, mc = build(tmp_path, "c")
    before = {f["path"]: f["sha256"] for f in ma["files"]}
    after = {f["path"]: f["sha256"] for f in mc["files"]}
    changed = file_changes(ma["files"], mc["files"])
    assert "csv/pd/pd-2018.csv.gz" in changed["changed"]
    assert after["csv/by/by-2026.csv.gz"] == before["csv/by/by-2026.csv.gz"]  # same year, bytes


def test_a_long_text_is_cut_in_the_workbook_only(tmp_path, series, everyone):  # noqa: F811
    corpus(tmp_path)
    rows_dir = tmp_path / "data" / "interim" / "rows"
    long = article("alpha", 8, SENTENCE * 200, days=9)
    with (rows_dir / "alpha.jsonl").open("a") as fh:
        fh.write(json.dumps(long) + "\n")
    _, out, m = build(tmp_path)
    assert m["access"]["sample_cut_cells"] == 1 and m["access"]["sample_cut_rows"] == 1
    assert m["access"]["texts_over_excel_cell_limit"] == 1
    cols = list(rel.columns("9.9.0"))
    got = {x[0]: x for x in sheet_rows(out / access.SAMPLE_BOOK, 2)[1:]}
    assert got[long["id"]][cols.index("text")].endswith(access.CUT_MARK)
    assert got[long["id"]][-1] == "1"
    sample = (out / access.SAMPLE_FILE).read_text(encoding="utf-8-sig")
    assert SENTENCE * 200 in sample.replace("\r\n", "\n")  # the CSV keeps the whole text
    assert verify(out) == []


def test_a_text_stored_in_another_unicode_form_is_written_and_checked_as_stored(
    tmp_path,
    series,  # noqa: F811
    everyone,
):
    """content_hash is the hash of the text in NFC; a text stored decomposed (NFD) is written
    to the CSV files as it is stored, and checked against the stored text, byte for byte."""
    import hashlib
    import unicodedata

    corpus(tmp_path)
    nfd = unicodedata.normalize("NFD", "An invented café opened on an invented corner.")
    odd = article("alpha", 7, nfd, days=8)
    assert hashlib.sha256(nfd.encode()).hexdigest() != odd["content_hash"]
    with (tmp_path / "data" / "interim" / "rows" / "alpha.jsonl").open("a") as fh:
        fh.write(json.dumps(odd) + "\n")
    _, out, _ = build(tmp_path)
    assert verify(out) == []
    text = gzip.decompress((out / "csv/by/by-2026.csv.gz").read_bytes()).decode()
    assert nfd in text and unicodedata.normalize("NFC", nfd) not in text


def test_the_checks_catch_a_missing_wrong_or_extra_file(tmp_path, series, everyone):  # noqa: F811
    corpus(tmp_path)
    _, out, m = build(tmp_path)
    assert access.problems(out, m) == []
    # A text that differs from the Parquet files.
    path = out / "csv/by/by-2026.csv.gz"
    good = path.read_bytes()
    text = gzip.decompress(good).decode()
    path.write_bytes(gzip.compress(text.replace("invented", "changed", 1).encode(), mtime=0))
    assert any("text differs from the Parquet files" in p for p in access.problems(out, m))
    assert any("differs from the manifest" in p for p in verify(out))
    path.write_bytes(good)
    # A missing file, and a listed year with no rows.
    (out / "csv/pd/pd-2018.csv.gz").rename(tmp_path / "away.gz")
    assert any("pd-2018.csv.gz (easy-access layer) is missing" in p for p in verify(out))
    (tmp_path / "away.gz").rename(out / "csv/pd/pd-2018.csv.gz")
    extra = {**m, "files": [*m["files"], {"path": "csv/pd/pd-1999.csv.gz"}]}
    assert access.problems(out, extra) == [
        "csv/pd/pd-1999.csv.gz: no rows of this version belong in it"
    ]
    # A card that does not open with Start here.
    card = out / "README.md"
    card.write_text("# CommonsWire\n\n## Something else\n")
    assert any("does not open with '## Start here'" in p for p in access.problems(out, m))


def test_a_version_from_0_3_2_without_the_layer_fails_its_check(tmp_path, series, monkeypatch):  # noqa: F811
    monkeypatch.setattr(access, "FIRST_VERSION", (10, 0, 0))
    corpus(tmp_path)
    _, out, m = build(tmp_path)  # 9.9.0, before the (patched) first version: no layer
    assert "access" not in m and not (out / access.SAMPLE_FILE).exists()
    assert "## Start here" not in (out / "README.md").read_text()
    assert verify(out) == []
    monkeypatch.setattr(access, "FIRST_VERSION", (0, 3, 2))
    found = verify(out)
    assert any("no 'access' block" in p for p in found)
    assert any(f"{access.SAMPLE_FILE} (easy-access layer) is missing" in p for p in found)


def test_rebuild_writes_a_version_again_with_the_layer(tmp_path, series, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(access, "FIRST_VERSION", (10, 0, 0))
    corpus(tmp_path)
    _, out, m = build(tmp_path)
    new, found = rebuild(out, tmp_path / "again", layer=True)
    assert found == [] and "access" in new
    for f in m["files"]:
        if f["path"] not in ("README.md",):
            assert (tmp_path / "again" / f["path"]).read_bytes() == (out / f["path"]).read_bytes()
    assert "## Start here" in (tmp_path / "again" / "README.md").read_text()
    with pytest.raises(rel.ReleaseError, match="not empty"):
        rebuild(out, tmp_path / "again")
    code = main(["release", "rebuild", "--from", str(out), "--out", str(tmp_path / "cli")])
    said = capsys.readouterr().out
    assert code == 0 and "easy-access layer: no" in said and "all checks passed" in said
    code = main(
        ["release", "rebuild", "--from", str(out), "--out", str(tmp_path / "cli2"), "--layer"]
    )
    said = capsys.readouterr().out
    assert code == 0 and "easy-access layer: 6 files" in said and "layer: yes" in said
    assert main(["release", "rebuild", "--from", str(out), "--out", str(tmp_path / "cli")]) == 2


# --- Kaggle -----------------------------------------------------------------------------------


def test_the_kaggle_folder_carries_the_layer_as_plain_files(tmp_path, series, everyone, capsys):  # noqa: F811
    corpus(tmp_path)
    _, out, m = build(tmp_path)
    k = kaggle_folder(out, tmp_path / "k")
    meta = json.loads((k / "dataset-metadata.json").read_text())
    paths = [r["path"] for r in meta["resources"]]
    assert paths[:6] == [
        access.SAMPLE_FILE,
        access.SAMPLE_BOOK,
        access.CODEBOOK_FILE,
        "commonswire-by.csv",
        "commonswire-by-sa.csv",
        "commonswire-pd.csv",
    ]
    assert "README.md" not in paths and not any(p.endswith(".gz") for p in paths)
    assert sorted(p.name for p in k.iterdir()) == sorted(
        [*paths, "dataset-metadata.json", "dataset-cover-image.png"]
    )
    plain = list(csv.reader((k / "commonswire-pd.csv").open(newline="")))
    assert (
        plain[0] == list(rel.columns("9.9.0"))
        and len(plain) == m["rows_by_configuration"]["pd"] + 1
    )
    desc = meta["description"]
    assert (
        desc.index("## Start here")
        < desc.index("## About this version")
        < desc.index("## How to cite")
    )
    assert "/kaggle/input/commonswire" in desc and "commonswire-by-sa.csv" in desc
    assert (k / access.SAMPLE_FILE).read_bytes() == (out / access.SAMPLE_FILE).read_bytes()
    # Over the limit, a configuration stays Parquet only, and the description says where its
    # CSV files are; a CSV left out must not linger in the folder.
    small = kaggle_folder(out, tmp_path / "small", csv_limit=10)
    names = {p.name for p in small.iterdir()}
    assert not any(n.startswith("commonswire-") and n.endswith(".csv") for n in names)
    desc = json.loads((small / "dataset-metadata.json").read_text())["description"]
    flat = " ".join(desc.split())
    assert "`by`, `by-sa` and `pd` are here as Parquet only" in flat
    assert "in `csv/by/`, `csv/by-sa/` and `csv/pd/` at https://huggingface.co" in flat
    with pytest.raises(FileExistsError, match="leaves by's CSV out"):
        kaggle_folder(out, k, overwrite=True, csv_limit=10)
    target = tmp_path / "cli-k"
    code = main(
        ["release", "kaggle", "--version", "9.9.0", "--path", str(out), "--out", str(target)]
    )
    assert code == 0 and (target / access.SAMPLE_FILE).exists()


def test_the_python_lines_stack_every_article_with_its_publisher(tmp_path, series):  # noqa: F811
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    corpus(tmp_path)
    r, out, _ = build(tmp_path)
    scope: dict[str, object] = {}
    exec(access.python_lines(base=str(out)), scope)
    x = scope["x"]
    assert isinstance(x, pd.DataFrame)
    assert len(x) == sum(len(v) for v in r.rows.values())
    assert set(x["configuration"]) == {"by", "by-sa", "pd"}
    assert set(x["publisher"]) == {"Alpha News", "Beta Record", "Gamma Checks"}


# --- The card's Global Voices sentence -------------------------------------------------------


def test_short_text_lines_name_the_site_and_give_count_and_denominator():
    registry = {
        "gv": parse_row(row(source_id="gv", name="Global Voices", languages="en")),
        "gv_fr": parse_row(
            row(
                source_id="gv_fr", name="Global Voices en français", languages="fr", edition_of="gv"
            )
        ),
        "wn_zh": parse_row(
            row(source_id="wn_zh", name="Wikinews in Chinese", languages="zh", edition_of="wn")
        ),
        "wn": parse_row(row(source_id="wn", name="Wikinews (English)", languages="en")),
    }
    release = Release("9.9.0", ("gv", "gv_fr", "wn_zh"), {}, rel.Checks())
    f = {
        "short_by_source": Counter({"gv": 33_123, "gv_fr": 10, "wn_zh": 2_494}),
        "median_words": {"gv": 50, "gv_fr": 300, "wn_zh": 5},
    }
    by_src = Counter({"gv": 101_583, "gv_fr": 50_000, "wn_zh": 9_976})
    text = " ".join(short_text_lines(release, registry, f, by_src).split())
    assert "- 33,123 of the 101,583 rows of Global Voices' English site (33%) have fewer" in text
    assert "2,494 of the 9,976 rows of Wikinews in Chinese (25%)" in text
    assert "gv_fr" not in text and "en français" not in text  # under one in ten: no line
    assert "% of the Global Voices rows" not in text


# --- The weekly pull request's description ---------------------------------------------------


def test_the_update_summary_lists_the_new_and_changed_files():
    before = [{"path": "index.csv", "sha256": "a"}, {"path": "README.md", "sha256": "b"}]
    after = [
        {"path": "index.csv", "sha256": "a2"},
        {"path": "README.md", "sha256": "b"},
        {"path": access.SAMPLE_FILE, "sha256": "c"},
        *({"path": f"csv/by/by-{y}.csv.gz", "sha256": str(y)} for y in (2004, 2005, 2026)),
    ]
    files = file_changes(before, after)
    assert files == {
        "new": [
            access.SAMPLE_FILE,
            "csv/by/by-2004.csv.gz",
            "csv/by/by-2005.csv.gz",
            "csv/by/by-2026.csv.gz",
        ],
        "changed": ["index.csv"],
        "removed": [],
    }
    assert grouped_paths(files["new"]) == (
        "`00_start_here_sample.csv`, `csv/by/` (3 files, by-2004.csv.gz to by-2026.csv.gz)"
    )
    res = UpdateResult(from_version="0.3.1", version="0.3.2", dry_run=False)
    res.files = files
    md = res.markdown()
    assert "Files against 0.3.1: 4 new, 1 changed, 0 removed." in md
    assert "- new: `00_start_here_sample.csv`, `csv/by/` (3 files" in md
    assert res.summary()["files"] == files
