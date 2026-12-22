# content/ — optional narrative

Season stories for 2007–2025 are in `seasons/`, written only from verified league data. Every claim is logged with its
source in the private data workflow. Owner legacies and the league-history essay are still to come; until a file
exists, a page shows an "In the works" placeholder.

| File | Appears on |
|---|---|
| `home.md` | Home page, "The story so far" |
| `this-season.md` | The season-in-progress page (`seasons/<year>/`), "The season so far"; rewritten every Wednesday |
| `motw.json` | Matchup of the Week log on the season-in-progress page |
| `newsletter/<year>-week-NN.html` | The Ledger issues |
| `seasons/<YEAR>.md` (e.g. `seasons/2014.md`) | That season's page, above the tabs |
| `owners/<OWNER_ID>.md` (e.g. `owners/OWNER_006.md`) | That owner's page, above the tabs |
| `redactions.json` | Optional team-name masking (see below) |

Markdown supported: `#` headings, paragraphs, `-` lists, `**bold**`, `*italic*`, `[links](url)`.
Narratives are facts-first: no predictions or private owner analysis belong here.

Layout the build applies to narratives and issues (nothing to change in the files):

- Season, owner and home stories show the opening paragraphs, with the rest under "Keep reading". A closing heading plus
  list ("By the numbers", "Career at a glance") moves to a side column.
- Newsletter issues from 2026 Week 16 on (`STRUCTURED_FROM` in `site/build.py`; earlier issues keep their original
  layout on purpose) get a contents list and an anchor for every `<h2>`. A `<div class="kicker">` directly above an `<h2>`
  labels that section; a kicker with no `<h2>` under it ("Quick hits") becomes the heading. Headings containing results,
  standings, bracket, "at a glance" or "the slate" are listed under "Scores and slate". The "Week N:" title prefix is
  shown as a label, and `<p class="nl-foot">` folds under "Sources and method".

## Team-name redactions

```json
{
  "team_names_by_name": { "Exact ESPN team name": "Replacement" },
  "team_names_by_season_owner": { "2015:OWNER_002": "Replacement" }
}
```

Applied at build time everywhere a team name appears (standings, results, drafts, search).
The data bundle in `data/` is never edited.
