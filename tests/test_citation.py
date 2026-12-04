"""How to cite CommonsWire: one definition, followed by the citation files."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from commonswire import citation

ROOT = Path(__file__).resolve().parents[1]


def test_the_apa_citation_and_the_bibtex_entry():
    assert citation.apa("0.3.0") == (
        "Kraishan, O. (2026). *CommonsWire: A full-text corpus of openly licensed news* "
        "(Version 0.3.0) [Data set]. Hugging Face. "
        "https://huggingface.co/datasets/obadakr/commonswire"
    )
    assert "*" not in citation.apa("0.3.0", markdown=False)
    bib = citation.bibtex("0.3.0")
    assert bib.startswith("@misc{kraishan2026commonswire,\n") and bib.endswith("\n}")
    assert "version   = {0.3.0}" in bib and "{CommonsWire}: A full-text" in bib
    assert citation.ZENODO_ALL_VERSIONS in citation.software_sentence()
    assert "no article text" in citation.software_sentence()
    assert "credit_line" in citation.credit_request()


def test_the_papers_apa_citation_and_bibtex_entry():
    assert citation.paper_apa() == (
        "Kraishan, O. (2026). *CommonsWire: A maintained, rights-checked corpus of openly "
        "licensed news in 50 languages* (arXiv:2612.05772). arXiv. "
        "https://doi.org/10.48550/arXiv.2612.05772"
    )
    assert "*" not in citation.paper_apa(markdown=False)
    assert citation.PAPER_TITLE_APA.lower() == citation.PAPER_TITLE.lower()
    bib = citation.paper_bibtex()
    assert bib.startswith("@misc{kraishan2026commonswirepaper,\n") and bib.endswith("\n}")
    for field in (
        "eprint        = {2612.05772}",
        "archivePrefix = {arXiv}",
        "primaryClass  = {cs.CL}",
        "doi           = {10.48550/arXiv.2612.05772}",
        "url           = {https://arxiv.org/abs/2612.05772}",
        "title         = {{CommonsWire}: A Maintained, Rights-Checked Corpus",
    ):
        assert field in bib, field
    # A key of its own: both entries can sit in one .bib file.
    assert "kraishan2026commonswire," in citation.bibtex("0.3.0")
    assert "kraishan2026commonswire," not in bib


def test_citation_cff_and_zenodo_json_carry_the_orcid_and_the_title():
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    # The software, the paper and the data set.
    assert cff.count(f'orcid: "{citation.ORCID}"') == 3
    preferred = cff[cff.index("preferred-citation:") : cff.index("references:")]
    assert f'title: "{citation.PAPER_TITLE}"' in preferred
    assert f"doi: {citation.PAPER_DOI}" in preferred
    assert f'url: "{citation.PAPER_URL}"' in preferred
    assert f'value: "arXiv:{citation.PAPER_ID}"' in preferred
    assert "status: preprint" in preferred
    references = cff[cff.index("references:") :]
    assert f'title: "{citation.TITLE}"' in references
    assert f'url: "{citation.HF_URL}"' in references
    assert 'version: "0.3.0"' in references
    zen = json.loads((ROOT / ".zenodo.json").read_text(encoding="utf-8"))
    assert zen["creators"][0]["orcid"] == citation.ORCID.removeprefix("https://orcid.org/")
    # The software's own DOI and identifiers stay.
    assert f"doi: {citation.ZENODO_ALL_VERSIONS}" in cff[: cff.index("preferred-citation:")]
    assert "value: 10.5281/zenodo.24540438" in cff


def test_citation_cff_parses():
    yaml = pytest.importorskip("yaml")  # in the publish group, not the dev group
    cff = yaml.safe_load((ROOT / "CITATION.cff").read_text(encoding="utf-8"))
    assert cff["cff-version"] == "1.2.0" and cff["type"] == "software"
    paper = cff["preferred-citation"]
    assert paper["type"] == "article" and paper["title"] == citation.PAPER_TITLE
    assert paper["doi"] == citation.PAPER_DOI and paper["year"] == citation.PAPER_YEAR
    assert paper["authors"][0]["orcid"] == citation.ORCID
    [data] = cff["references"]
    assert data["type"] == "data" and data["title"] == citation.TITLE
    assert data["url"] == citation.HF_URL and data["version"] == "0.3.0"
    assert cff["doi"] == citation.ZENODO_ALL_VERSIONS


def test_the_readme_cites_the_paper_first():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    cite = readme[readme.index("## How to cite") :].split("\n## ", 1)[0]
    assert cite.split("\n")[1] == citation.PAPER_FIRST
    # The quoted citations read as one line each: no "> " marks, no <> around addresses.
    quoted = " ".join(
        re.sub(r"<(https://[^>]+)>", r"\1", x.removeprefix("> "))
        for x in cite.splitlines()
        if x.startswith("> ")
    )
    assert citation.paper_apa() in quoted and citation.apa("0.3.0") in quoted
    order = [
        cite.index(x)
        for x in (
            "(arXiv:2612.05772)",
            citation.paper_bibtex(),
            citation.DATASET_NEXT,
            "*CommonsWire: A full-text corpus of openly licensed news*",
            citation.ZENODO_ALL_VERSIONS,
            "credit_line",
        )
    ]
    assert order == sorted(order)
    badges = readme.split("\n\n", 2)[1]
    assert citation.PAPER_URL in badges and citation.ZENODO_ALL_VERSIONS in badges
