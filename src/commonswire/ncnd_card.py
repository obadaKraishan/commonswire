"""The dataset card of CommonsWire's gated companion, its access terms and its gate.

The terms are written in plain words and make no legal claim. The gate text goes in the card's
YAML (``extra_gated_prompt`` and one checkbox): Hugging Face shows it only when the dataset is
public and gated, and with automatic approval it asks for nothing else. The same terms are in
``docs/nc-nd.md``.
"""

from __future__ import annotations

from collections.abc import Mapping

from commonswire import citation

DATASET = "obadakr/commonswire-nc-nd"
OPEN_DATASET = "https://huggingface.co/datasets/obadakr/commonswire"
FEEDS_PAGE = "https://statesnewsroom.com/rss-feeds/"
TAKEDOWN_FORM = "https://github.com/obadaKraishan/commonswire/issues/new?template=takedown.yml"
CODE = "https://github.com/obadaKraishan/commonswire"
OPEN_DOI = "10.5281/zenodo.24231835"
PERMISSION = (
    "Used with States Newsroom's written permission of 2026-11-23, on the condition that its "
    "stories are kept in a gated dataset whose users agree to research-only, noncommercial "
    "terms."
)

#: The access terms, one per line, in the order the gate shows them.
TERMS = (
    "Use the dataset only for research and teaching. Do not use it for any commercial "
    "purpose, including training or improving commercial AI systems.",
    "Do not share the dataset, or substantial parts of it, with others. Point them to this "
    "page so they can ask for access themselves.",
    "Keep each story's credit line and license with it. Do not share changed versions of the "
    "texts: each story's license does not allow sharing altered texts.",
    "Stories leave the dataset when their publisher asks. When a story is removed, please "
    "delete it from your copies too.",
    "Each story stays under CC BY-NC-ND 4.0. These terms add the condition its publisher set: "
    "research use only.",
)
CHECKBOX = "I agree to these terms"
BUTTON = "Agree and get access"


def terms_text() -> str:
    lines = [
        "CommonsWire NC-ND holds news stories that their publishers allow for research use, on "
        "conditions. To get access, you agree to these terms:",
        "",
    ]
    lines += [f"{i}. {t}" for i, t in enumerate(TERMS, 1)]
    return "\n".join(lines)


def _yaml_block(text: str, indent: str = "  ") -> str:
    return "\n".join(indent + line if line else "" for line in text.splitlines())


def _n(value: int) -> str:
    return f"{value:,}"


KIND_NAMES = {
    "state": ("state newsroom", "state newsrooms"),
    "national": ("Stateline (national stories)", "Stateline (national stories)"),
    "dc": ("the Washington, D.C., Bureau", "the Washington, D.C., Bureau"),
}


def _kinds(counts: Mapping[str, int], *, stories: bool = False) -> str:
    parts = []
    for kind in ("state", "national", "dc"):
        n = counts.get(kind, 0)
        one, many = KIND_NAMES[kind]
        if stories:
            label = {"state": "state newsrooms", "national": "Stateline", "dc": "D.C. Bureau"}
            parts.append(f"{label[kind]} {_n(n)}")
        elif n:
            parts.append(f"{n} {one if n == 1 else many}" if kind == "state" else one)
    if len(parts) > 1 and not stories:
        return ", ".join(parts[:-1]) + " and " + parts[-1]
    return ", ".join(parts)


def card(info: Mapping[str, object]) -> str:
    """The card of one version. ``info`` holds the counts the build computed (no story text,
    title or name): version, rows, rows_by_kind, sources_by_kind, first_pull, last_pull,
    left_out, third_party_dropped, windows (min, median, max days and the feeds counted) and
    rows_with_near_duplicates."""
    version = str(info["version"])
    rows = int(info["rows"])  # type: ignore[arg-type]
    by_kind: Mapping[str, int] = info["sources_by_kind"]  # type: ignore[assignment]
    rows_by_kind: Mapping[str, int] = info["rows_by_kind"]  # type: ignore[assignment]
    left: Mapping[str, int] = info["left_out"]  # type: ignore[assignment]
    win: Mapping[str, object] = info["windows"]  # type: ignore[assignment]
    first, last = info["first_pull"], info["last_pull"]
    n_sources = sum(by_kind.values())
    size = "n<1K" if rows < 1000 else ("1K<n<10K" if rows < 10_000 else "10K<n<100K")
    out = [
        "---",
        "pretty_name: CommonsWire NC-ND",
        "language:",
        "- en",
        "license: cc-by-nc-nd-4.0",
        "tags:",
        "- news",
        "- journalism",
        "- communication-research",
        "size_categories:",
        f"- {size}",
        "configs:",
        "- config_name: default",
        "  data_files:",
        "  - split: train",
        '    path: "data/stories.parquet"',
        "extra_gated_heading: Access to CommonsWire NC-ND",
        "extra_gated_prompt: |-",
        _yaml_block(terms_text()),
        "extra_gated_fields:",
        f"  {CHECKBOX}: checkbox",
        f"extra_gated_button_content: {BUTTON}",
        "---",
        "",
        f"# CommonsWire NC-ND {version}",
        "",
        "CommonsWire's gated companion: full-text news stories under NonCommercial or "
        "NoDerivatives licenses whose publishers allow research use in writing. The open "
        f"[CommonsWire]({OPEN_DATASET}) dataset holds only openly licensed stories. These "
        "stories are kept apart, behind the terms below, and never enter the open dataset, its "
        "Kaggle mirror or its Zenodo record.",
        "",
        PERMISSION,
        "",
        "## Terms of access",
        "",
        terms_text(),
        "",
        "Access is approved automatically once you tick the box. Hugging Face shares your "
        "username and email address with the dataset's maintainer when you ask for access, as "
        "it does for every gated dataset. Nothing else is asked.",
        "",
        "## What it holds",
        "",
        f"- **{_n(rows)} stories** from the feeds of {n_sources} newsrooms of States Newsroom, "
        f"a nonprofit news network: {_kinds(by_kind)}. The feeds are listed on [States "
        f"Newsroom's feeds page]({FEEDS_PAGE}).",
        f"- Stories by kind of newsroom: {_kinds(rows_by_kind, stories=True)}.",
        (
            f"- Collected on {first}, the first pull."
            if first == last
            else f"- Collected from {first} to {last}."
        )
        + " Nothing published before the first pull is in the dataset, except what the feeds "
        "still carried that day.",
        "- Each story is under CC BY-NC-ND 4.0, with the credit line its newsroom's "
        "republishing guidelines ask for: the newsroom, its web address and the author.",
        "",
        "## Fields",
        "",
        "One configuration, `default`, one file, `data/stories.parquet`:",
        "",
        "| Field | What it holds |",
        "|---|---|",
        "| `id` | `cw_` and 16 hex digits of the SHA-256 of the story's address, as in "
        "CommonsWire |",
        "| `source_id` | the newsroom (its row in `sources.csv`) |",
        "| `kind` | the newsroom's kind (`news`) |",
        "| `title` | the headline |",
        "| `authors` | the bylines, as the feed gives them |",
        "| `published_at` | the publication time (UTC) |",
        "| `retrieved_at` | when the text was read from the feed (UTC) |",
        "| `language` | `en` |",
        "| `url` | the story's address on its newsroom's site |",
        "| `license`, `license_url` | `CC-BY-NC-ND-4.0` and its legal text |",
        "| `credit_line` | the credit to keep with the story |",
        "| `text` | the full text as the feed gives it, in plain paragraphs; photos, captions "
        "and embeds are left out |",
        "| `content_hash` | the SHA-256 of `text` |",
        "| `status` | `live`, or `changed` when the newsroom edited the story after it was "
        "first collected (the new text replaces the old) |",
        "| `near_duplicates` | ids of stories from other newsrooms with nearly the same text |",
        "| `publisher_categories` | the newsroom's own categories for the story |",
        "| `n_links`, `n_links_external`, `link_hosts` | the links in the story's text |",
        "| `feed` | the feed the story came from |",
        "| `other_feeds` | other feeds that also carried it |",
        "",
        "`sources.csv` holds the newsrooms' rows of CommonsWire's source registry; "
        "`changes.csv` lists each story's new and changed days with the hash of each text.",
        "",
        "## How it is collected",
        "",
        "- Once a day, from each newsroom's own feed: one request per feed, at least 2 seconds "
        "apart, with the CommonsWire user agent, robots.txt honored, and conditional requests, "
        "so an unchanged feed sends nothing.",
        "- The full text comes from the feed itself. No article page is fetched.",
        "- A story in more than one feed is kept once, under the newsroom of its address; the "
        "other feeds are recorded.",
        "- Stories from other outlets (a republished story, or a note naming another outlet as "
        f"the source) are left out: {_n(int(info['third_party_dropped']))} so far "  # type: ignore[call-overload]
        "(by id, in the maintainer's store).",
        f"- Stories with no byline are held back, since the guidelines ask for the author: "
        f"{_n(left.get('held_no_byline', 0))} so far.",
        "- If a newsroom edits a story, the next version carries the new text, marked "
        "`changed`; the earlier hashes are kept in the maintainer's store.",
        "",
        "## Removals",
        "",
        f"- A newsroom, a writer or a person named in a story can ask for its removal with "
        f"CommonsWire's [takedown and correction form]({TAKEDOWN_FORM}), or States Newsroom can "
        "ask the maintainer directly. The story leaves the next version.",
        "- If you keep a copy, please delete removed stories from it too: `changes.csv` and "
        "the ids of the latest version say what is still in the dataset.",
        "",
        "## Limitations",
        "",
        f"- Nothing before the first pull ({first}). A feed carries only its latest stories: "
        f"on the first pull the feeds reached back {win.get('min')} to {win.get('max')} days "
        f"(median {win.get('median')}). A day the collection missed is caught up only as far "
        "as the feeds still reach.",
        "- The stories are those the newsrooms put in their republishing feeds. The feeds also "
        "carry some partner stories (bylined or noted as another outlet's): those are left out "
        f"({_n(int(info['third_party_dropped']))} so far).",  # type: ignore[call-overload]
        "- News stories name people. The dataset adds nothing to what was published and "
        "infers nothing about anyone.",
        "",
        "## How to cite",
        "",
        citation.PAPER_FIRST,
        "",
        citation.paper_apa(),
        "",
        "To name the exact data you used, also cite the companion and its version, and "
        "CommonsWire:",
        "",
        f"Kraishan, O. (2026). *CommonsWire NC-ND: CommonsWire's gated companion* (Version "
        f"{version}) [Data set]. Hugging Face. https://huggingface.co/datasets/{DATASET}",
        "",
        "Kraishan, O. (2026). *CommonsWire: A full-text corpus of openly licensed news* [Data "
        f"set]. Hugging Face. {OPEN_DATASET}. Code and registry: https://doi.org/{OPEN_DOI}",
        "",
        "## Contact",
        "",
        f"Questions: the [issue tracker]({CODE}/issues) of CommonsWire's code, or this "
        "dataset's Community tab.",
        "",
    ]
    return "\n".join(out)
