# CommonsWire NC-ND: the gated companion

CommonsWire NC-ND (`obadakr/commonswire-nc-nd` on Hugging Face) is CommonsWire's gated
companion: full-text news stories under NonCommercial or NoDerivatives licenses whose
publishers allow research use in writing.

**Status (2026-11-30):**
- Version 0.1.0 is on Hugging Face, **private**: 3,946 stories from 41 newsrooms, taken from
  the first pull on 2026-11-30. Its gate is set to automatic approval.
- The daily pull runs each morning.
- The dataset stays private until its first publisher has reviewed the access terms below
  and the maintainer opens it.

## Why a separate dataset
Hugging Face gates a whole repository, not part of one. The open CommonsWire dataset, its Kaggle
mirror and its Zenodo record stay open to anyone. Stories that may be used only under
conditions therefore go to a separate, gated dataset, and never enter the open one.

## The permission
The first sources are the newsrooms of States Newsroom, a nonprofit news network: its state
newsrooms, Stateline (its national desk) and its Washington, D.C., Bureau. Their stories are
under CC BY-NC-ND 4.0. **They are used with States Newsroom's written permission of
2026-11-23, on the condition that the stories are kept in a gated dataset whose users agree to
research-only, noncommercial terms.**

In the source registry (`data/sources.csv`, `docs/sources.md`), each of these newsrooms has
the status `include_gated` and the reason code `written_permission_gated`, with the route
`rss`. The status means that the source is collected only for the gated companion.

## The guard: the open dataset never holds these stories
- `commonswire update` (the weekly update of the open dataset) stops before any request if a
  source of the version it builds is `include_gated` in the current registry, or is not
  `include` in the series' registry.
- `commonswire release build` refuses such a source.
- `commonswire release check` fails in each of these cases:
  - on a row whose source is not `include` in the version's own registry, or is
    `include_gated` in the current registry;
  - on any NonCommercial or NoDerivatives row;
  - on any configuration other than `by`, `by-sa` and `pd`;
  - with `--forbid-ids FILE`, on any id of the companion (each build writes the companion's
    ids next to its folder).
- The weekly update of the open dataset uses series 0.3's frozen registry
  (`data/series/0.3/sources.csv`, a byte copy of 0.3.0's), so the registry can change without
  stopping it.

## How the stories are collected
These limits were promised to the publisher, and the collector keeps them:

- **Once a day.** A second pull on the same day is refused before any request.
- **One request per feed.** The feeds are the ones listed on
  [States Newsroom's feeds page](https://statesnewsroom.com/rss-feeds/): each state newsroom's
  `/feed/localFeed`, Stateline's, and the D.C. Bureau's.
  - The requests are conditional (`If-None-Match` and `If-Modified-Since` from the last
    answer), so an unchanged feed sends nothing back.
  - Each host's robots.txt is read once per pull and honored.
- **At least 2 seconds between any two requests,** to any of the network's hosts. The
  requests carry the CommonsWire user agent and are never retried.
- **The full text comes from the feed itself.** No article page is ever fetched. A feed whose
  items carry no full text is reported, never worked around.
- **A refusal stops the pull.** A refusal is a 401, 403, 429 or 451 answer, a bot-check page,
  or a web page served instead of the feed.
  - It also sets a latch: no later pull sends anything until the maintainer has talked to the
    publisher and cleared it (`commonswire nc-nd clear-refusal --note ...`).
  - Other failures (a missing feed, a server error, a timeout) mark that feed as failed for
    the day, and the pull goes on.
- **The only other pages read:**
  - the feeds page, once;
  - each host's robots.txt;
  - one republishing page (Stateline's).

  Nothing else on their sites is read.

The collector runs on the maintainer's computer, never on GitHub. This keeps the stories out of
any public repository's logs or artifacts. A scheduled job starts it each morning:
- one pull a day;
- one dated line of counts in the store's run log;
- on a stop, a dated line and a notice on that computer, and no retry.

### Missed days
A feed carries only its latest stories, so a missed day is caught up only as far as the feeds
still reach the next day.
- On the first pull (2026-11-30), each feed held 75 to 100 stories, reaching back 24 to 70
  days (median 42).
- A missed day therefore costs nothing unless the pull stops for longer than the shortest
  window, about three weeks.
- A feed that publishes faster has a shorter window, so the windows are measured again in
  each version's card.

The feeds are meant to carry only each newsroom's own stories. On the first pull they also
carried 113 partner stories (2.8% of the items with full text), bylined or noted as another
outlet's. These were left out.

## The store
The store is the folder `data/nc-nd/`. It is gitignored and lies outside every path the open
dataset reads. It holds:
- `feeds.json`: the feed list, built from the saved feeds page by `commonswire nc-nd feeds`;
- `raw/<day>/<source>.xml.gz`: each feed answer, written once and never edited;
- `stories.jsonl`: one line per story, with its text, its hash and every earlier hash, the
  feeds that carried it, and the raw answer it was read from;
- `third_party.csv`: the ids of stories left out as another outlet's, with the reason;
- `takedowns.csv`: the ids removed on request;
- `state.json`: the validators of each feed, the last pull's day and the refusal latch;
- `runs/<day>.json`, `runs.log` and `logs/usage_log.csv`: each pull in counts, and its
  requests.

A copy goes to the maintainer's data drive each week.

## The rows
Each row has CommonsWire's columns where they fit, plus `feed` (the feed the story came from)
and `other_feeds`:

- the text as the feed gives it, in plain paragraphs, words unchanged (photos, captions and
  embeds are left out);
- the license `CC-BY-NC-ND-4.0` and its legal text;
- the credit line its newsroom's republishing guidelines ask for (the newsroom, its web address
  and the author), as the registry's template filled in;
- the SHA-256 of the text (`content_hash`).

Special cases:
- **A story in more than one feed** is kept once, under the newsroom whose web address the
  story's address is on. The other feeds are recorded in `other_feeds`.
- **Another outlet's story** is left out and counted. This covers an address under `/repub/`,
  an address on no newsroom's host, a byline that names another newsroom, and a paragraph
  saying the story was first published elsewhere.
- **A story with no byline** is stored but held back, since the guidelines ask for the author.
- **A story edited at its source** gets the new text, with status `changed`. The earlier hash
  stays in the store, and `changes.csv` lists each new and changed day.
- **Removals** come by CommonsWire's takedown form, or from the publisher asking the
  maintainer directly. The story's id goes on the store's takedown list and leaves the next
  version.

## Versions
- `commonswire nc-nd build --version V` writes one version from the store. It holds:
  - `data/stories.parquet`;
  - `README.md` (the card, with the gate);
  - `sources.csv` (the newsrooms' registry rows);
  - `changes.csv`;
  - `manifest.json` (every file's size and SHA-256, and the counts).

  The same store gives the same bytes.
- `commonswire nc-nd check --version V` checks:
  - every file against the manifest;
  - each row's license, license link and credit line;
  - that no row is another outlet's or was taken down;
  - each text against its item, re-read from the saved feed answer by hash.
- **0.1.0** is the first build. It is private, and may be rebuilt before it goes public.

### The weekly route (designed, not built)
Once the terms are approved and the companion is public, a weekly version will reach Hugging
Face the way the open dataset's does:
- each Monday, the maintainer's computer builds the next version from the store;
- it opens a **draft pull request** on the companion with a pull-request-only token;
- the maintainer reads the counts and merges it.

The stories never pass through GitHub. This route is built only after the terms are approved.

## The access terms
The terms below go in three places:
- the card's gate (`extra_gated_prompt`, with one required checkbox);
- this page;
- the note to the publisher for review.

They take effect when the dataset is public. Access is approved automatically once the box is
ticked. Hugging Face shares the requester's username and email address with the dataset's
maintainer, as it does for every gated dataset; nothing else is asked.

> CommonsWire NC-ND holds news stories that their publishers allow for research use, on
> conditions. To get access, you agree to these terms:
>
> 1. Use the dataset only for research and teaching. Do not use it for any commercial purpose,
>    including training or improving commercial AI systems.
> 2. Do not share the dataset, or substantial parts of it, with others. Point them to this page
>    so they can ask for access themselves.
> 3. Keep each story's credit line and license with it. Do not share changed versions of the
>    texts: each story's license does not allow sharing altered texts.
> 4. Stories leave the dataset when their publisher asks. When a story is removed, please
>    delete it from your copies too.
> 5. Each story stays under CC BY-NC-ND 4.0. These terms add the condition its publisher set:
>    research use only.

## Commands
```text
commonswire nc-nd feeds --page SAVED_FEEDS_PAGE --read-on DAY [--use SOURCE=URL]
commonswire nc-nd pull [--verbose]
commonswire nc-nd status
commonswire nc-nd build --version 0.1.0
commonswire nc-nd check --version 0.1.0
commonswire nc-nd robots-evidence --day DAY
commonswire nc-nd clear-refusal --note "..."
commonswire release check --version 0.3.0 --forbid-ids data/nc-nd/release/0.1.0.ids.txt
```
