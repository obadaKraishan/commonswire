"""Excel workbooks (.xlsx) of plain data sheets, written with the standard library.

The easy-access layer's workbook (:mod:`commonswire.access`) is written here: sheets of rows,
each cell a string, a number or empty, with a bold, frozen header row and set column widths.
Every part carries the same fixed time, so the same rows give the same bytes. Text is stored
as inline strings; the characters XML cannot hold are written as ``_xHHHH_``, as Excel does.
Excel's limits are enforced, never worked around: a sheet over 1,048,576 rows or a cell over
32,767 characters stops the write (the caller cuts long cells first, with a visible mark).
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT = "application/vnd.openxmlformats-officedocument.spreadsheetml"
#: Excel's limits: rows a sheet, characters a cell, columns a sheet, characters a sheet name.
MAX_ROWS, MAX_CELL, MAX_COLUMNS, MAX_SHEET_NAME = 1_048_576, 32_767, 16_384, 31
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # the same bytes for the same rows
_LOOKS_ESCAPED = re.compile(r"_(x[0-9A-Fa-f]{4}_)")
_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_MARGINS = (
    '<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>'
)
_STYLES = (
    f'<styleSheet xmlns="{MAIN}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/>'
    '</font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
    "</styleSheet>"
)


class WorkbookError(ValueError):
    """A sheet passes one of Excel's limits."""


@dataclass(frozen=True)
class DataSheet:
    """One sheet: rows of cells (str, int, float, or None and "" for an empty cell). The first
    row is a bold, frozen header when ``header`` is true."""

    name: str
    rows: Iterable[Sequence[object]]
    header: bool = True
    widths: tuple[float, ...] = ()


def column_name(index: int) -> str:
    """The letters of a column: 0 is A, 25 is Z, 26 is AA."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def encode(text: str) -> str:
    """Text as a workbook stores it: one kind of line break, and the characters XML cannot hold
    written as ``_xHHHH_`` (a literal ``_xHHHH_`` is protected the same way)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _LOOKS_ESCAPED.sub(r"_x005F_\1", text)
    return _NOT_XML.sub(lambda m: f"_x{ord(m.group()):04X}_", text)


def check_name(name: str) -> None:
    if not name or len(name) > MAX_SHEET_NAME or re.search(r"[\[\]:*?/\\]", name):
        raise ValueError(f"{name!r} cannot name a sheet (1 to 31 characters, none of []:*?/\\)")
    if name.startswith("'") or name.endswith("'") or name.casefold() == "history":
        raise ValueError(f"{name!r} cannot name a sheet")


def _cell(ref: str, value: object, style: int) -> str:
    if value is None or value == "":
        return ""
    s = f' s="{style}"' if style else ""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"{s}><v>{value!r}</v></c>'
    text = escape(encode(str(value)))
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def write_workbook(path: str | Path, sheets: Sequence[DataSheet]) -> dict[str, int]:
    """Write the sheets to ``path``, row by row; the first sheet opens. Returns the rows written
    per sheet (the header included)."""
    names = [s.name for s in sheets]
    for name in names:
        check_name(name)
    if not sheets or len({n.casefold() for n in names}) != len(names):
        raise ValueError(f"give one or more sheets with different names: {names}")
    path = Path(path)
    declaration = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    counts: dict[str, int] = {}

    def part(archive: zipfile.ZipFile, name: str, xml: str) -> None:
        info = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, declaration + xml)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        overrides = "".join(
            f'<Override PartName="/xl/worksheets/sheet{n}.xml" '
            f'ContentType="{_CONTENT}.worksheet+xml"/>'
            for n in range(1, len(sheets) + 1)
        )
        part(
            archive,
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_CONTENT}.sheet.main+xml"/>'
            f'{overrides}<Override PartName="/xl/styles.xml" '
            f'ContentType="{_CONTENT}.styles+xml"/></Types>',
        )
        part(
            archive,
            "_rels/.rels",
            f'<Relationships xmlns="{_PACKAGE_REL}"><Relationship Id="rId1" '
            f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        part(
            archive,
            "xl/workbook.xml",
            f'<workbook xmlns="{MAIN}" xmlns:r="{_REL}"><bookViews><workbookView activeTab="0"/>'
            "</bookViews><sheets>"
            + "".join(
                f'<sheet name={quoteattr(name)} sheetId="{n}" r:id="rId{n}"/>'
                for n, name in enumerate(names, start=1)
            )
            + "</sheets></workbook>",
        )
        part(
            archive,
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{_PACKAGE_REL}">'
            + "".join(
                f'<Relationship Id="rId{n}" Type="{_REL}/worksheet" '
                f'Target="worksheets/sheet{n}.xml"/>'
                for n in range(1, len(sheets) + 1)
            )
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_REL}/styles" '
            'Target="styles.xml"/></Relationships>',
        )
        part(archive, "xl/styles.xml", _STYLES)
        for n, sheet in enumerate(sheets, start=1):
            info = zipfile.ZipInfo(f"xl/worksheets/sheet{n}.xml", date_time=_FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            with archive.open(info, "w", force_zip64=True) as out:
                tab = ' tabSelected="1"' if n == 1 else ""
                view = f'<sheetView{tab} workbookViewId="0">'
                if sheet.header:
                    view += '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
                    view += 'state="frozen"/>'
                cols = "".join(
                    f'<col min="{i}" max="{i}" width="{w:g}" customWidth="1"/>'
                    for i, w in enumerate(sheet.widths, start=1)
                )
                out.write(
                    (
                        f'{declaration}<worksheet xmlns="{MAIN}" xmlns:r="{_REL}"><sheetViews>'
                        f"{view}</sheetView></sheetViews>"
                        f"{f'<cols>{cols}</cols>' if cols else ''}<sheetData>"
                    ).encode()
                )
                number = 0
                for number, row in enumerate(sheet.rows, start=1):
                    if number > MAX_ROWS:
                        raise WorkbookError(
                            f"{path.name}, sheet {sheet.name!r}: more than {MAX_ROWS:,} rows, "
                            "Excel's limit"
                        )
                    if len(row) > MAX_COLUMNS:
                        raise WorkbookError(
                            f"{path.name}, sheet {sheet.name!r}, row {number}: {len(row):,} "
                            f"columns, over Excel's {MAX_COLUMNS:,}"
                        )
                    style = 1 if sheet.header and number == 1 else 0
                    cells = []
                    for i, value in enumerate(row):
                        if isinstance(value, str) and len(value) > MAX_CELL:
                            raise WorkbookError(
                                f"{path.name}, sheet {sheet.name!r}, row {number}: a cell of "
                                f"{len(value):,} characters, over Excel's {MAX_CELL:,}; cut it "
                                "first"
                            )
                        cells.append(_cell(f"{column_name(i)}{number}", value, style))
                    out.write(f'<row r="{number}">{"".join(cells)}</row>'.encode())
                out.write(f"</sheetData>{_MARGINS}</worksheet>".encode())
                counts[sheet.name] = number
    return counts
