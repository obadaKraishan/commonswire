"""How to cite CommonsWire: the one definition the card (series 0.3 on), the Kaggle page and
the citation files follow.

The paper comes first: the data paper on arXiv, which describes version 0.3.0. The data set's
citation follows it, APA 7 with the version used and the Hugging Face address, to name the
exact data. The Zenodo DOI is the code's and the source registry's (no article text), every
version, and is given beside them, never in their place.
"""

from __future__ import annotations

AUTHOR_APA = "Kraishan, O."
FAMILY, GIVEN = "Kraishan", "Obada"
AFFILIATION = "College of Media and Communication, Texas Tech University"
ORCID = "https://orcid.org/0009-0007-7180-8620"
TITLE = "CommonsWire: A full-text corpus of openly licensed news"
PUBLISHER = "Hugging Face"
HF_URL = "https://huggingface.co/datasets/obadakr/commonswire"
KAGGLE_URL = "https://www.kaggle.com/datasets/obadakraishan/commonswire"
REPO = "https://github.com/obadaKraishan/commonswire"
#: The code and the source registry on Zenodo, all versions (it resolves to the latest).
ZENODO_ALL_VERSIONS = "10.5281/zenodo.24231835"
#: The year a version was published, when it is not the year of its data's last day.
YEAR = 2026

#: The data paper on arXiv (v1 submitted 2026-12-03), with its title as arXiv gives it.
PAPER_ID = "2612.05772"
PAPER_URL = f"https://arxiv.org/abs/{PAPER_ID}"
PAPER_DOI = f"10.48550/arXiv.{PAPER_ID}"
PAPER_TITLE = (
    "CommonsWire: A Maintained, Rights-Checked Corpus of Openly Licensed News in 50 Languages"
)
#: The title in sentence case, as APA 7 asks.
PAPER_TITLE_APA = (
    "CommonsWire: A maintained, rights-checked corpus of openly licensed news in 50 languages"
)
PAPER_PRIMARY_CLASS = "cs.CL"
PAPER_YEAR = 2026

#: The words before the paper's citation and before the data set's, wherever both are given.
PAPER_FIRST = "If you use CommonsWire, please cite the paper:"
DATASET_NEXT = "To name the exact data you used, also cite the dataset and its version:"


def paper_apa(markdown: bool = True) -> str:
    """The paper's citation (APA 7, an arXiv preprint); the title in italics when ``markdown``."""
    title = f"*{PAPER_TITLE_APA}*" if markdown else PAPER_TITLE_APA
    return (
        f"{AUTHOR_APA} ({PAPER_YEAR}). {title} (arXiv:{PAPER_ID}). arXiv. "
        f"https://doi.org/{PAPER_DOI}"
    )


def paper_bibtex() -> str:
    """The paper's BibTeX entry (``@misc`` with arXiv's eprint fields)."""
    fields = [
        ("author", f"{FAMILY}, {GIVEN}"),
        ("title", "{CommonsWire}: " + PAPER_TITLE.split(": ", 1)[1]),
        ("year", str(PAPER_YEAR)),
        ("eprint", PAPER_ID),
        ("archivePrefix", "arXiv"),
        ("primaryClass", PAPER_PRIMARY_CLASS),
        ("doi", PAPER_DOI),
        ("url", PAPER_URL),
    ]
    width = max(len(k) for k, _ in fields)
    body = ",\n".join(f"  {k.ljust(width)} = {{{v}}}" for k, v in fields)
    return f"@misc{{kraishan{PAPER_YEAR}commonswirepaper,\n{body}\n}}"


def apa(version: str, year: int = YEAR, markdown: bool = True) -> str:
    """The data set's citation (APA 7); the title in italics when ``markdown``."""
    title = f"*{TITLE}*" if markdown else TITLE
    return f"{AUTHOR_APA} ({year}). {title} (Version {version}) [Data set]. {PUBLISHER}. {HF_URL}"


def bibtex(version: str, year: int = YEAR) -> str:
    """The data set's BibTeX entry (``@misc``, which every BibTeX style reads)."""
    fields = [
        ("author", f"{FAMILY}, {GIVEN}"),
        ("title", "{CommonsWire}: A full-text corpus of openly licensed news"),
        ("year", str(year)),
        ("version", version),
        ("publisher", PUBLISHER),
        ("note", "Data set"),
        ("url", HF_URL),
    ]
    width = max(len(k) for k, _ in fields)
    body = ",\n".join(f"  {k.ljust(width)} = {{{v}}}" for k, v in fields)
    return f"@misc{{kraishan{year}commonswire,\n{body}\n}}"


def software_sentence() -> str:
    """The sentence on the code and the source registry on Zenodo (all versions)."""
    return (
        "The code and the source registry that build CommonsWire (no article text) are "
        f"archived on Zenodo: https://doi.org/{ZENODO_ALL_VERSIONS} (all versions; it resolves "
        "to the latest)."
    )


def credit_request() -> str:
    """What the newsrooms ask of anyone who uses their articles."""
    return (
        "Please also credit the newsrooms: keep each article's `credit_line` with any of its "
        "text you share, as its license asks."
    )
