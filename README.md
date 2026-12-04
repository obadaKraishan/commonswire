# CommonsWire

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24231835.svg)](https://doi.org/10.5281/zenodo.24231835)
[![arXiv](https://img.shields.io/badge/arXiv-2612.05772-b31b1b.svg)](https://arxiv.org/abs/2612.05772)

CommonsWire is a full-text corpus of news that may legally be redistributed. It collects
articles only from sources whose own pages allow their text to be shared unchanged (public
domain and Creative Commons licenses), and it keeps each article's license and credit line on
its row. A new version comes about every week: an automatic run on GitHub Actions
(`commonswire update`) builds and checks it, and the maintainer approves it before it is
published. The
variables that communication and journalism researchers usually code by
hand (topic, frame, the types of sources quoted, and tone) are planned for a later version.

**Status:** published and updated weekly (series 0.3 since version 0.3.0, published on
2026-11-25), no coded variables yet. The dataset card on Hugging Face gives the current
version, its row counts and what changed in the last update.

## The dataset
- **Hugging Face:** <https://huggingface.co/datasets/obadakr/commonswire>
- **Kaggle (a mirror):** <https://www.kaggle.com/datasets/obadakraishan/commonswire>, updated
  about once a month, so it can be a few weekly versions behind Hugging Face.

Version 0.3.0 holds the full text of 297,287 articles (2001 to 2026) in 50 languages from nine
publishers: Global Voices (in English and 46 other languages; about two thirds of the rows),
Wikinews (closed archives in seven languages), the fact-checkers Factly and Alt News,
SciDev.Net, The Public Record, Africa Is a Country, 360info, and Balkan Diskurs (in English and
Bosnian). There is one configuration per license class: `by` (CC BY, nearly every row),
`by-sa` (CC BY-SA) and `pd` (public domain). Every row carries its license, a link to the
license and the credit line its publisher asks for. Where the source names translators,
`translators` lists them apart from the writers in `authors`, and the credit line names them
("This story by A, translated by B, originally appeared on Global Voices: ..."). A Global Voices
story in another language is released only with its English version, and `other_versions`
links the versions of a story. `changes.csv` records when each article came in, changed or
left. The dataset card (on Hugging Face; `docs/data-card.md` holds version 0.3.0's and
0.2.0's) has the details and the limits. Earlier versions stay available on Hugging Face:
0.1.0 (47,585 articles from six sources) under the tag `v0.1.0`, 0.2.0 (the first with seven
sources) under `v0.2.0`, 0.3.0 under `v0.3.0`, and each weekly version as the commit that
merged it.

```python
from datasets import load_dataset

articles = load_dataset("obadakr/commonswire", "by", split="train")
print(articles[0]["title"], articles[0]["credit_line"])
```

## What it is
- **Full text, not links.** Each row holds the article's body text as published, without
  photos, captions, video, audio or embeds.
- **Rights checked per source.** A source's articles enter only when its own pages give a
  license or public-domain statement that allows redistribution, do not forbid bulk or
  automatic reuse, and do not forbid automated collection. Wire copy, partner stories and other
  third-party material are always left out. `data/sources.csv` records the evidence for every
  source it checked: the pages read, the date, and short exact quotes.
- **Each row carries its own license and credit line.** Users can take only the license
  classes their own use allows (public domain, CC BY or CC BY-SA). See `docs/licenses.md`.
- **Updated every week.** Every Monday an automatic run on GitHub Actions builds the next
  version from the published one and checks it. It reaches Hugging Face as a pull request on
  the dataset, and is published when the maintainer merges it (`docs/automation.md`). The
  Kaggle mirror follows about once a month. Each update asks every source that still
  publishes for what it published or edited in the last 30 days. An article corrected at its source, however old, gets its new text and the status
  `changed`. An article of those 30 days removed at its source, or any article taken down on
  request, is left out of the next version. For older articles, each update compares every
  source's post count per year with the version before and leaves out an article whose page
  is gone (from the update of 2026-11-30; the one before records the first counts).

## What it is not
- It is **not every news outlet.** Most news sites do not allow redistribution, and they are
  not in CommonsWire.
- It is **not a scraper of copyrighted sites**, and it never works around a block. It sends one
  request at a time, follows robots.txt, and names itself in every request.
- It does **not profile people.** No one's gender, race, ethnicity, religion or other personal
  attribute is inferred, and there are no person-level tables.

## Using the code
CommonsWire needs Python 3.10 or later and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/obadaKraishan/commonswire
cd commonswire
uv sync --extra corpus
uv run commonswire --help
uv run commonswire sources check        # validate the source registry
uv run commonswire validate FILE.jsonl  # validate a file of articles
```

Collecting and building the corpus (needs the `corpus` extra: `uv sync --extra corpus`):

```bash
uv run commonswire backfill SOURCE      # a source's whole archive, resumable
uv run commonswire build SOURCE         # rows from the saved archive, with no requests
uv run commonswire page-bylines SOURCE  # bylines from article pages, each page fetched once
uv run commonswire wikinews-dump --download
uv run commonswire dedup                # exact duplicates dropped, near-duplicates flagged
uv run commonswire daily                # new, changed and removed articles since the last run
uv run commonswire corpus-report        # counts only
uv run commonswire store                # Parquet by source and year
uv run commonswire listing-bylines SOURCE  # bylines from a paged story listing
```

Building a dataset version from the built rows (no requests):

```bash
uv run commonswire release build --version 0.2.0   # data/release/0.2.0/
uv run commonswire release check --version 0.2.0   # files, hashes, counts, credit lines
uv run commonswire release kaggle --version 0.2.0  # a folder for the Kaggle mirror
uv run commonswire release zenodo --version 0.2.0  # checks .zenodo.json for Zenodo's GitHub route
```

The weekly update, from a published version to the next one, built and checked (it uploads
nothing; `docs/automation.md`):

```bash
uv run commonswire update --from data/release/0.2.0 --out data/release/0.2.1 --dry-run
```

## How to cite
If you use CommonsWire, please cite the paper:

> Kraishan, O. (2026). *CommonsWire: A maintained, rights-checked corpus of openly licensed
> news in 50 languages* (arXiv:2612.05772). arXiv. <https://doi.org/10.48550/arXiv.2612.05772>

```bibtex
@misc{kraishan2026commonswirepaper,
  author        = {Kraishan, Obada},
  title         = {{CommonsWire}: A Maintained, Rights-Checked Corpus of Openly Licensed News in 50 Languages},
  year          = {2026},
  eprint        = {2612.05772},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CL},
  doi           = {10.48550/arXiv.2612.05772},
  url           = {https://arxiv.org/abs/2612.05772}
}
```

To name the exact data you used, also cite the dataset and its version:

> Kraishan, O. (2026). *CommonsWire: A full-text corpus of openly licensed news* (Version
> 0.3.0) [Data set]. Hugging Face. <https://huggingface.co/datasets/obadakr/commonswire>

For a weekly version, put its own number in place of 0.3.0 (the card and `manifest.json` give
it). The dataset card of each version gives its own BibTeX entry.

The code and the source registry are archived on Zenodo, with no article text:

> Kraishan, Obada. *CommonsWire: code and source registry, no article text*. Zenodo.
> <https://doi.org/10.5281/zenodo.24231835>

This DOI stands for all versions and resolves to the latest; each version also has its own DOI,
listed on the Zenodo record. Version 0.3.0's is
<https://doi.org/10.5281/zenodo.24540438>. GitHub's "Cite this repository" reads
`CITATION.cff`, which gives the paper first and the dataset under its references.

Please also credit the newsrooms: keep each article's `credit_line` with any of its text you
share, as its license asks.

## Takedowns and corrections
Publishers, writers and people named in an article can ask for it to be removed or corrected
with the [takedown and correction form](https://github.com/obadaKraishan/commonswire/issues/new?template=takedown.yml).
An article taken down is listed by id in `data/takedowns.csv` and left out of every later
version. If a publisher, a writer or a person named in an article asks for it to be removed
from every version, the dataset and its Kaggle mirror are created again without it, so that no
version still holds it.

Earlier versions stay in the dataset's history on Hugging Face (each minor release under its
tag, each weekly version as a commit), and the Kaggle mirror keeps its earlier versions. They
still hold the rows that later versions withdrew or removed. Each version's `changes.csv`
lists those rows: drop them from your copy.

## License
The code and the reference tables are licensed under the Apache License 2.0 (see `LICENSE` and
`NOTICE`). Article texts keep their sources' own licenses, recorded on every row.
