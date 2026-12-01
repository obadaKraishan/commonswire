# Release layout

How `commonswire release build --version X.Y.Z` lays out a dataset version
(`data/release/X.Y.Z/`, never committed). The same rows and registry give the same bytes.

## Sources per version series
Each series has a fixed list of sources (`SERIES` in `src/commonswire/release.py`), so a source
collected later cannot slip into an older series:

| Series | Sources |
|---|---|
| 0.1.x | English Wikinews, 360info, The Public Record, Balkan Diskurs, Factly, Alt News |
| 0.2.x | the 0.1.x sources and Global Voices (0.2.0 published on 2026-11-14) |
| 0.3.x | the 0.2.x sources, SciDev.Net, Africa Is a Country and the language editions (0.3.0 published on 2026-11-25) |

Series 0.2 adds one column, `translators`, after `authors`; series 0.1 keeps the 18 columns
version 0.1.0 was published with, and `release check` refuses files whose columns are not
their series' columns.

## Configurations
One configuration per license class (`docs/licenses.md`), so a user can take only what their
own use allows. `by` is the default.

| Configuration | Licenses | Rows in 0.1.0 | Rows in 0.2.0 |
|---|---|---|---|
| `by` | CC BY 2.5, 3.0 and 4.0 | 42,882 | 144,444 |
| `by-sa` | CC BY-SA 4.0 | 2,749 | 2,749 |
| `pd` | Public domain (Wikinews before 2005-09-25) | 1,954 | 1,954 |
| `nc-nd` | NonCommercial or NoDerivatives | not built | not built; no source in version 1 has these licenses |

Released rows are releasable, not third-party, not removed at their source and not on the
takedown list (`data/takedowns.csv`). Exact duplicates are dropped and near-duplicates flagged,
computed within the version's own sources.

## Files
```text
data/<configuration>/train-NNNNN-of-NNNNN.parquet   the rows (zstd; 50,000 rows a file at most)
index.csv                                           id, source, configuration, URL, license,
                                                    content hash, publication time; no text
sources.csv                                         the registry: every source, its evidence, status
LICENSES.md                                         the licenses in this version, what users must do
README.md                                           the dataset card (Hugging Face metadata on top)
manifest.json                                       row counts; size and SHA-256 of every file
```

A version built by `commonswire update` (from 0.2.1 on) adds three keys to `manifest.json`,
so the next update needs no state of its own:
- `held_rows`: every held row's id, source, publication day and reason (no address, no
  name). Held rows are not released, so this is the only record of them.
- `third_party_dropped`: the count of third-party posts dropped so far.
- `update`: the version it was built from, the window (30 days), the new, changed, removed and
  taken-down counts per source, and the run's requests per host and day.

Its card has a "This update" section with the same counts. `held_rows_not_released`,
`exact_duplicates_dropped`, `removed_rows_not_released` and `taken_down_rows_not_released`
add the update's counts to the previous version's, so they keep counting from the first build.

`release kaggle` copies these files under flat names (`commonswire-by.parquet`, ...) into
`data/release/X.Y.Z-kaggle/` with `dataset-metadata.json` and a plain cover image.

## The easy-access layer (from 0.3.2)
Every version from 0.3.2 on (`commonswire.access`) also holds plain files for readers who do not
use Parquet. The Parquet files stay the full release and the only files the card's
configurations point at. `release build`, `release build-from` and `update` write the layer,
and `release check` fails when one of its files is missing or says what its Parquet rows do
not.

```text
00_start_here_sample.csv                    about a thousand articles, every column, the text
                                            included; UTF-8 with a byte order mark (Excel)
00_start_here_sample.xlsx                   the same rows; sheets Read me, Sample, Fields
codebook.csv                                every column of every file: type, meaning, values
csv/<configuration>/<configuration>-YYYY.csv.gz   every article as CSV, one file per
                                            configuration and publication year (UTC)
```

- **The sample's rule:** a row is in when the first 8 bytes of SHA-256 of the salt
  `commonswire-start-here-1` and its id, read as an unsigned integer, fall under
  2^64 / 297. That gives about 1,000 of 0.3.1's 297,372 rows. The sample is uniform, not
  balanced by publisher, language or year. It depends on the id alone, so it grows as slowly
  as the corpus, and a row stays in it while it is released (with its current text). Rows are
  sorted by id, and each keeps its own `license`, `license_url` and `credit_line`.
- **The workbook:** a cell over Excel's 32,767 characters (counted as Excel counts them) is cut,
  ending with a visible mark, and its row has `cut_in_excel` = 1. The CSV keeps the whole text.
- **Cells:** in the CSV files and the workbook, a list (`authors`, `translators`,
  `near_duplicates` and the other list columns) is JSON text, a time is `YYYY-MM-DDTHH:MM:SSZ`
  (UTC), and an empty cell has no value. Line ends are LF.
- **The same bytes for the same rows:** each year file's rows are sorted by id and gzipped at
  level 6 with no time stamp and no file name, and the workbook's parts carry a fixed time. A
  year whose rows did not change keeps its bytes, so a weekly version replaces only the years
  that changed.
- **The codebook** takes each column's meaning from the card's Fields (`ROW_COLUMNS`,
  `INDEX_COLUMNS`, `CHANGE_COLUMNS` and `SOURCE_COLUMNS` in `release_pack.py`), and its allowed
  values from the version's own files, so it cannot fall out of step with them.
- **The manifest** lists every file of the layer with its size and SHA-256, and keeps its facts
  under `access`: the sample's rows and rule, the cut cells and rows, the year files, and the
  rows whose text is over Excel's limit. Timings are printed, never written there.
- **The card** opens with "Start here", right after its first paragraph:
  - which file for which need;
  - what Parquet is;
  - how to open the files in Excel, SPSS, Stata, R and Python;
  - three lines of base R and three of pandas that stack the three configurations into one
    table with each row's publisher from `sources.csv`.

  The version's own lines follow under "About this version".
- **On Kaggle** (`release kaggle`):
  - the start-here CSV is first, and there is no `README.md` (the description carries the
    card's text, opening with the same "Start here" in Kaggle's file names);
  - there are no `.gz` files, since Kaggle unpacks them on upload. Instead there is one plain
    CSV per configuration (`commonswire-by-sa.csv`), its year files in order, unless it
    would pass 500 MB. That configuration (`by`) stays Parquet only on Kaggle, and the
    description points to its CSV files on Hugging Face.
- `release rebuild --from DIR --out DIR [--layer]` writes a written version again with this
  code, from its own files and with no request. That is how the layer was tested on 0.3.1
  before the first weekly version carried it.

**Zenodo** archives a GitHub release of the repository (code and registry milestones only, not
every dataset version): the code and the source registry, **no article text and no index of the
articles**. Its metadata is `.zenodo.json`, which Zenodo reads in place of `CITATION.cff`.
`release zenodo --version X.Y.Z` checks that file (the fields Zenodo needs, in the forms its
deposit metadata accepts, links to the dataset on Hugging Face and Kaggle, and agreement with
`CITATION.cff`) and checks that the release archive carries neither the request log
(`.gitattributes`: `export-ignore`) nor any collected data. The fallback, a deposit by hand on
Zenodo's website, is `release zenodo --version X.Y.Z --website`: it writes
`data/release/X.Y.Z-zenodo/` with the code (`git archive`), `sources.csv`, the card,
`LICENSES.md`, the manifest and `zenodo-metadata.json`.

## Columns
| Column | Type | Notes |
|---|---|---|
| `id` | string | `cw_` and 16 hex digits of the SHA-256 of the canonical URL |
| `source_id` | string | as in `sources.csv` |
| `kind` | string | `news` or `fact-check` in 0.1.0 and 0.2.0 |
| `title` | string | as published |
| `authors` | list of strings | bylines as published |
| `translators` | list of strings | from series 0.2: the translators the source names, apart from the writers (empty for every source but Global Voices); the credit line names them |
| `published_at`, `updated_at`, `retrieved_at` | timestamp (UTC; whole seconds, stored in milliseconds) | `updated_at` may be null |
| `language` | string | `en` |
| `section` | string | the source's own section, if any |
| `url` | string | the article at its source |
| `license` | string | SPDX id or `public-domain` |
| `license_url` | string | the license's legal text (the Public Domain Mark for public domain) |
| `credit_line` | string | the attribution to keep with the text; exactly the source's template filled in |
| `text` | string | body text, words unchanged, paragraphs separated by a blank line |
| `content_hash` | string | SHA-256 of the text in Unicode NFC form, encoded as UTF-8 (the text itself is kept as published, not always in NFC) |
| `status` | string | `live` or `changed` |
| `near_duplicates` | list of strings | ids of rows in other sources with character 5-gram Jaccard of 0.6 or more |

Not released: `releasable` and `hold_reason` (only releasable rows are published),
`third_party` (always false), and `codings` (empty until coded variables exist).

## Checks before and after writing
Before: every row validates against the schema, is releasable and not third-party, and its
credit line is exactly its source's template filled in; a failing row stops the build. After
(`release check`): every file matches its size and SHA-256, every id appears once, every row is
in its license's configuration, every credit line re-renders from the release's own
`sources.csv`, and the rows per source match the corpus report.
