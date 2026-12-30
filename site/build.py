#!/usr/bin/env python3
"""Build the D.J.U.A.C. Official League Archives static site.

    python site/build.py            # data/ + content/ -> _site/

Standard library only. All statistics come from the JSON bundle in data/ (exported from the
private data repository); optional narrative markdown comes from content/. Nothing is hardcoded
per season or per owner, so a new season is: export -> copy into data/ -> build.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tokens  # noqa: E402

REPO = HERE.parent
PLACEHOLDER = "In the works"
SITE_URL = "https://nchemby1996.github.io/dxuac-league-history/"

# Main navigation: PRIMARY shows in the bar (the first NAV_PHONE of them on phones); "All pages" lists every group.
NAV_GROUPS = [
    ("Now", [("This Season", "this-season/index.html"), ("Newsletter", "newsletter/index.html")]),
    ("Archive", [("Seasons", "seasons/index.html"), ("Champions", "champions/index.html"), ("Owners", "owners/index.html")]),
    ("Numbers", [("Record Book", "records/index.html"), ("Stat Lab", "stat-lab/index.html"), ("Head-to-Head", "head-to-head/index.html")]),
    ("Stories", [("Storylines", "storylines/index.html"), ("Lore", "lore/index.html"), ("About", "about/index.html")]),
]
NAV = [("Home", "index.html")] + [item for _, items in NAV_GROUPS for item in items]
NAV_PRIMARY = ["This Season", "Newsletter", "Seasons", "Champions", "Owners", "Record Book", "Stat Lab"]
NAV_PHONE = 2


def e(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def target_svg(letter: str, cls: str = "", label: str | None = None) -> str:
    """The brand mark: the defending champion's initial inside a red target reticle."""
    a11y = f'role="img" aria-label="{e(label)}"' if label else 'aria-hidden="true"'
    return (f'<svg class="{cls}" viewBox="0 0 64 64" {a11y}>'
            '<circle cx="32" cy="32" r="29" fill="#FFE14D" stroke="#0B0B0B" stroke-width="3"/>'
            '<circle cx="32" cy="32" r="21" fill="none" stroke="#D7261E" stroke-width="3"/>'
            '<path d="M32 1v12M32 51v12M1 32h12M51 32h12" stroke="#0B0B0B" stroke-width="3"/>'
            f'<text x="32" y="42" text-anchor="middle" font-family="Anton, Impact, Arial Black, sans-serif" font-size="30" fill="#D7261E">{e(letter)}</text></svg>')


def favicon_svg(letter: str) -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<circle cx="32" cy="32" r="30" fill="#FFE14D" stroke="#0B0B0B" stroke-width="4"/>'
            '<circle cx="32" cy="32" r="21" fill="none" stroke="#D7261E" stroke-width="4"/>'
            '<path d="M32 0v14M32 50v14M0 32h14M50 32h14" stroke="#0B0B0B" stroke-width="4"/>'
            f'<text x="32" y="44" text-anchor="middle" font-family="Impact, Arial Black, sans-serif" font-weight="900" font-size="32" fill="#D7261E">{e(letter)}</text></svg>')


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ---------------------------------------------------------------------------- formatting

def fmt_pts(v) -> str:
    if v is None:
        return "–"
    v = float(v)
    return f"{v:,.0f}" if v.is_integer() else f"{v:,.2f}".rstrip("0").rstrip(".")


def fmt_pct(v) -> str:
    """Sports-style win percentage: .585"""
    if v is None:
        return "–"
    s = f"{float(v):.3f}"
    return s[1:] if s.startswith("0") else s


def fmt_num(v, digits=2) -> str:
    if v is None:
        return "–"
    if isinstance(v, int) or float(v).is_integer():
        return f"{int(float(v)):,}"
    return f"{float(v):,.{digits}f}"


def fmt_signed(v, digits=1) -> str:
    if v is None:
        return "–"
    return f"{float(v):+.{digits}f}"


def record_str(w, l, t=0) -> str:
    return f"{w}–{l}" + (f"–{t}" if t else "")


def ordinal(n) -> str:
    if n is None:
        return "–"
    n = int(n)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


# ---------------------------------------------------------------------------- tiny markdown

def markdown(text: str) -> str:
    """Headings, paragraphs, lists, **bold**, *italic*, [links](url). Enough for narrative content."""
    def inline(s):
        s = e(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*", r"<em>\1</em>", s)
        s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', s)
        return s
    out, para, items = [], [], []
    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>"); para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>"); items.clear()
    for line in text.splitlines():
        s = line.strip()
        if not s:
            flush(); continue
        m = re.match(r"(#{1,4})\s+(.*)", s)
        if m:
            flush(); lvl = min(len(m.group(1)) + 1, 4); out.append(f"<h{lvl}>{inline(m.group(2))}</h{lvl}>"); continue
        if re.match(r"[-*]\s+", s):
            if para:
                flush()
            items.append(re.sub(r"^[-*]\s+", "", s)); continue
        if items:
            flush()
        para.append(s)
    flush()
    return "\n".join(out)


# ---------------------------------------------------------------------------- data

def render_graphics(body: str, content_dir: Path, prefix: str) -> str:
    """Replace {{g:ID|caption}} with a reaction figure. Alt text and file come from graphics/index.json."""
    idx_path = content_dir / "newsletter" / "graphics" / "index.json"
    lib = {g["id"]: g for g in json.loads(idx_path.read_text(encoding="utf-8"))["graphics"]} if idx_path.exists() else {}

    def sub(m):
        gid, cap = m.group(1), m.group(2)
        g = lib.get(gid)
        if not g:
            raise SystemExit(f"newsletter graphic '{gid}' is not in graphics/index.json")
        return (f'<figure class="reaction"><img src="{prefix}{g["file"]}" alt="{e(g["alt"])}" loading="lazy">'
                f'<figcaption>{e(cap)}</figcaption></figure>')
    return re.sub(r"\{\{g:([a-z_]+)\|([^}]*)\}\}", sub, body)


def load_issues(content_dir: Path) -> list[dict]:
    """Newsletter issues: content/newsletter/*.html, each starting with <!--meta {json} -->."""
    out = []
    for p in (content_dir / "newsletter").glob("*.html"):
        t = p.read_text(encoding="utf-8")
        m = re.match(r"\s*<!--meta (\{.*?\}) -->\s*", t, re.S)
        if not m:
            continue
        meta = json.loads(m.group(1))
        meta["slug"], meta["body"] = p.stem, render_graphics(t[m.end():], content_dir, "../graphics/")
        out.append(meta)
    out.sort(key=lambda x: (x["season"], x["week"]), reverse=True)
    return out


class Data:
    def __init__(self, data_dir: Path, content_dir: Path):
        load = lambda n: json.loads((data_dir / n).read_text(encoding="utf-8"))
        self.meta = load("meta.json")
        self.owners = load("owners.json")
        self.seasons = load("seasons.json")
        self.matchups = load("matchups.json")
        self.career = {c["owner_id"]: c for c in load("career_stats.json")}
        self.team_seasons = load("team_seasons.json")
        self.h2h = load("head_to_head.json")
        self.records = load("records.json")
        self.draft = load("draft_picks.json")
        self.classes = load("draft_classes.json")
        self.trades = load("trades.json")
        self.coverage = load("coverage.json")
        self.storylines = load("storylines.json") if (data_dir / "storylines.json").exists() else []
        self.advanced = load("advanced_stats.json") if (data_dir / "advanced_stats.json").exists() else None
        self.intra = load("intra_owner.json") if (data_dir / "intra_owner.json").exists() else None
        self.content_dir = content_dir
        self.owner = {o["owner_id"]: o for o in self.owners}
        self.season = {s["season"]: s for s in self.seasons}
        # The season in progress (weekly, from the newsletter season tables); absent between seasons.
        self.current = load("current_season.json") if (data_dir / "current_season.json").exists() else None
        if self.current and self.current["season"] in self.season:
            self.current = None  # the archive already has it
        self._apply_redactions()

    def _apply_redactions(self):
        path = self.content_dir / "redactions.json"
        cfg = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        by_name = {k: v for k, v in (cfg.get("team_names_by_name") or {}).items()}
        by_key = {k: v for k, v in (cfg.get("team_names_by_season_owner") or {}).items()}
        self.redacted = 0
        if not by_name and not by_key:
            return

        def fix(season, owner_id, name):
            new = by_key.get(f"{season}:{owner_id}") or by_name.get(name)
            if new is not None:
                self.redacted += 1
                return new
            return name

        for s in self.seasons:
            for row in s["standings"]:
                row["team_name"] = fix(s["season"], row["owner_id"], row["team_name"])
            for k in ("champion", "runner_up", "top_seed", "most_points"):
                if s.get(k):
                    s[k]["team_name"] = fix(s["season"], s[k]["owner_id"], s[k]["team_name"])
        for yr, games in self.matchups.items():
            for g in games:
                for side in (g["home"], g["away"]):
                    side["team_name"] = fix(int(yr), side["owner_id"], side["team_name"])
        for yr, picks in self.draft.items():
            for p in picks:
                p["team_name"] = fix(int(yr), p["owner_id"], p["team_name"])
        for t in self.team_seasons:
            t["team_name"] = fix(t["season"], t["owner_id"], t["team_name"])

    def name(self, owner_id) -> str:
        o = self.owner.get(owner_id)
        return o["name"] if o else (owner_id or "Unknown")

    def letter(self, season: int) -> str:
        """The champion's first initial: the letter the league is named for the following season."""
        return self.name(self.season[season]["champion"]["owner_id"])[:1].upper()

    @property
    def current_letter(self) -> str:
        return self.letter(self.meta["last_season"])

    def content(self, *parts) -> str | None:
        path = self.content_dir.joinpath(*parts)
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return markdown(path.read_text(encoding="utf-8"))
        return None


def owner_slug(d: Data, owner_id: str) -> str:
    return slug(d.name(owner_id))


# ---------------------------------------------------------------------------- page shell

ICON_SEARCH = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>'
ICON_SUN = '<svg class="theme-icon-light" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
ICON_MOON = '<svg class="theme-icon-dark" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
ICON_TROPHY = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4zM17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/></svg>'


class Site:
    def __init__(self, d: Data, out: Path):
        self.d, self.out, self.pages = d, out, []
        # Content hash on each asset link: a page never renders with a stylesheet or script cached from an older deploy.
        self.v = {n: hashlib.sha256((out / "assets" / n).read_bytes()).hexdigest()[:10] for n in ("style.css", "app.js", "search-index.js")}

    def write(self, rel_path: str, title: str, body: str, active: str | None = None,
              crumbs: list[tuple[str, str | None]] | None = None, description: str = ""):
        depth = rel_path.count("/")
        root = "../" * depth
        hrefs = dict(NAV)
        def nav_item(label, cls=""):
            cur = ' aria-current="page"' if label == active else ""
            return f'<li{cls}><a href="{root}{hrefs[label]}"{cur}>{e(label)}</a></li>'
        nav = "".join(nav_item(label, "" if i < NAV_PHONE else ' class="nav-wide"') for i, label in enumerate(NAV_PRIMARY))
        groups = "".join(f'<div><p class="nav-group">{e(g)}</p><ul>{"".join(nav_item(label) for label, _ in items)}</ul></div>'
                         for g, items in NAV_GROUPS)
        # mark "All pages" as current when the active page has no visible link of its own in the bar
        in_menu = "" if active in (None, "Home") or active in NAV_PRIMARY[:NAV_PHONE] else (
            " has-current-phone" if active in NAV_PRIMARY else " has-current")
        crumb_html = ""
        if crumbs:
            parts = [f'<li><a href="{root}index.html">Home</a></li>']
            for label, href in crumbs:
                parts.append(f'<li><a href="{root}{href}">{e(label)}</a></li>' if href
                             else f'<li><span aria-current="page">{e(label)}</span></li>')
            crumb_html = f'<nav class="breadcrumb" aria-label="Breadcrumb"><ol>{"".join(parts)}</ol></nav>'
        last = self.d.meta["last_season"]
        doc = f"""<!DOCTYPE html>
<html lang="en" data-root="{root}" data-search-v="{self.v["search-index.js"]}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} · D.{self.d.current_letter}.U.A.C. League Archives</title>
<meta name="description" content="{e(description or 'The Official League Archives of the D.J.U.A.C. fantasy football league, ' + str(self.d.meta['first_season']) + '–' + str(last) + '.')}">
<meta name="color-scheme" content="light dark">
<script>(function(){{var d=document.documentElement;d.classList.add("js");try{{var t=localStorage.getItem("djuac-theme");if(t)d.setAttribute("data-theme",t);}}catch(e){{}}}})();</script>
<link rel="stylesheet" href="{root}assets/style.css?v={self.v["style.css"]}">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<meta name="theme-color" content="#FFE14D">
<meta property="og:site_name" content="D.J.U.A.C. Official League Archives">
<meta property="og:title" content="{e(title)} · D.{self.d.current_letter}.U.A.C. League Archives">
<meta property="og:description" content="Defeat {self.d.current_letter} Under All Circumstances. Every result, every grudge, every letter since {self.d.meta['first_season']}.">
<meta property="og:image" content="{SITE_URL}assets/og.png">
<meta name="twitter:card" content="summary_large_image">
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
<header class="masthead">
  <div class="container bar">
    <a class="brand" href="{root}index.html" aria-label="D.{self.d.current_letter}.U.A.C. Official League Archives, home">{target_svg(self.d.current_letter, "brand-target")}<span class="brand-mark">D.<span class="brand-letter">{self.d.current_letter}</span>.U.A.C.</span><span class="brand-sub">Official League Archives</span></a>
    <a class="search-btn" href="{root}search/index.html" data-open-search>{ICON_SEARCH}<span class="label">Search</span><kbd>Ctrl K</kbd></a>
    <button class="icon-btn" id="theme-toggle" type="button" aria-label="Toggle theme">{ICON_SUN}{ICON_MOON}</button>
  </div>
  <nav class="nav" aria-label="Main"><div class="container nav-row"><ul class="nav-bar">{nav}</ul>
  <details class="nav-all{in_menu}" data-nav-all><summary>All pages</summary><div class="nav-panel">{groups}</div></details></div></nav>
</header>
<main id="main" tabindex="-1"><div class="container">
{crumb_html}
{body}
</div></main>
<footer class="site-footer"><div class="container">
  <p><strong>Defeat {self.d.current_letter} Under All Circumstances.</strong> Kept by The Ledger. ESPN league history {self.d.meta['first_season']}–{last}; results are ESPN official scores.
  <a href="{root}about/index.html">How the record was built</a> · <a href="{root}lore/index.html">The Sword, the Shitter and the letter</a>.</p>
</div></footer>
<dialog class="cmdk" id="cmdk" aria-label="Search the archives">
  <div class="cmdk-head">{ICON_SEARCH}<input class="cmdk-input" id="cmdk-input" type="search" role="combobox" aria-expanded="true" aria-controls="cmdk-list" aria-autocomplete="list" placeholder="Search owners, teams, seasons, players…" autocomplete="off" spellcheck="false"></div>
  <ul class="cmdk-list" id="cmdk-list" role="listbox" aria-label="Results"></ul>
  <div class="cmdk-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> navigate</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div>
</dialog>
<script src="{root}assets/app.js?v={self.v["app.js"]}" defer></script>
</body>
</html>
"""
        path = self.out / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc, encoding="utf-8")
        self.pages.append(rel_path)
        return root


# ---------------------------------------------------------------------------- components

def badge(text, kind="outline", title=None) -> str:
    t = f' title="{e(title)}"' if title else ""
    return f'<span class="badge badge-{kind}"{t}>{e(text)}</span>'


def quality_badge(q) -> str:
    if q == "ESPN_RESCORED":
        return badge("ESPN rescored", "rescored", "ESPN recomputed player points; values do not reconcile with team scores")
    return badge("Verified", "verified", "Player points reconcile with team scores")


def placeholder(what: str) -> str:
    return (f'<div class="placeholder" role="note">{badge(PLACEHOLDER, "secondary")}'
            f'<p>{e(what)} is still being written. The Ledger only publishes what it can prove. Everything else on this page comes straight from the data.</p></div>')


def how_to_read(text: str) -> str:
    """Method note for a page, folded so it doesn't sit between the title and the content."""
    return f'<details class="fold note"><summary>How to read this page</summary><p>{text}</p></details>'


def section_head(hid: str, title: str, desc: str = "", link: str = "") -> str:
    """Major section opener: heavy rule, heading, optional one-line description and a link to the full page."""
    return (f'<div class="section-head"><div><h2 id="{hid}">{title}</h2>' + (f'<p class="section-desc">{desc}</p>' if desc else "")
            + "</div>" + (f'<p class="section-link">{link}</p>' if link else "") + "</div>")


def story_html(story: str, shown: int = 3) -> str:
    """A narrative: the first `shown` blocks, the rest behind "Keep reading". A closing heading + list
    ("By the numbers", "Career at a glance") moves to a side column, where it can be scanned."""
    blocks = [b for b in story.split("\n") if b.strip()]
    aside = ""
    if len(blocks) > 3 and blocks[-1].startswith("<ul>") and re.match(r"<h[34]>", blocks[-2]):
        aside = f'<aside class="glance">{blocks[-2]}{blocks[-1]}</aside>'
        blocks = blocks[:-2]
    while shown > 1 and re.match(r"<h[2-4]>", blocks[min(shown, len(blocks)) - 1]):
        shown -= 1  # never leave a heading as the last visible line
    head, rest = blocks[:shown], blocks[shown:]
    if len(rest) < 2:
        head, rest = blocks, []
    more = f'<details class="fold keep-reading"><summary>Keep reading</summary>{"".join(rest)}</details>' if rest else ""
    return f'<div class="story{" has-aside" if aside else ""}"><div class="prose">{"".join(head)}{more}</div>{aside}</div>'


def table(headers: list[tuple[str, str]], rows: list[str], caption: str = "", sortable=True, cls="") -> str:
    """headers: (label, kind) kind in {'text','num','none'}; rows: prebuilt <tr> strings."""
    ths = []
    for label, kind in headers:
        num = " class=\"num\"" if kind == "num" else ""
        sort = f' data-sort="{kind}"' if sortable and kind in ("text", "num") else ""
        ths.append(f'<th scope="col"{num}{sort}>{label}</th>')
    cap = f"<caption>{caption}</caption>" if caption else ""
    classes = " ".join(c for c in ("sortable" if sortable else "", cls) if c)
    tall = " tall" if len(rows) > 40 else ""  # only very long tables scroll inside their own box
    return (f'<div class="table-wrap{tall}"><table class="{classes}">{cap}<thead><tr>{"".join(ths)}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def expandable(headers, rows: list[str], shown: int = 5, sortable=False, cls="") -> str:
    """A leaderboard table that shows `shown` rows and expands to all rows on click."""
    if len(rows) <= shown:
        return table(headers, rows, sortable=sortable, cls=cls)
    marked = [r if i < shown else r.replace("<tr>", '<tr class="row-more">', 1) for i, r in enumerate(rows)]
    btn = (f'<button type="button" class="expand-btn" data-expand aria-expanded="false" '
           f'data-more="Show top {len(rows)}" data-less="Show top {shown}">Show top {len(rows)}</button>')
    return f'<div class="expandable">{table(headers, marked, sortable=sortable, cls=cls)}{btn}</div>'


def tabs(prefix: str, panels: list[tuple[str, str, str]]) -> str:
    """panels: (id, label, html). Without JS every panel renders stacked with its heading."""
    tl = "".join(f'<button role="tab" type="button" id="tab-{pid}" aria-controls="{pid}" aria-selected="false">{e(label)}</button>'
                 for pid, label, _ in panels)
    body = "".join(f'<section class="tab-panel" role="tabpanel" id="{pid}" aria-labelledby="tab-{pid}" tabindex="0">'
                   f'<h2 class="sr-only-when-tabs">{e(label)}</h2>{content}</section>' for pid, label, content in panels)
    return f'<div data-tabs="{prefix}"><div class="tabs-list" role="tablist" aria-label="Sections">{tl}</div>{body}</div>'


def stat_card(label, value, sub="") -> str:
    return (f'<div class="card stat"><div class="label">{e(label)}</div><div class="value">{value}</div>'
            + (f'<div class="sub">{sub}</div>' if sub else "") + "</div>")


def card(title, content, desc="", flush=False, footer="") -> str:
    head = f'<div class="card-header"><h3 class="card-title">{title}</h3>' + (f'<p class="card-desc">{desc}</p>' if desc else "") + "</div>"
    foot = f'<div class="card-footer">{footer}</div>' if footer else ""
    return f'<div class="card">{head}<div class="card-content{" flush" if flush else ""}">{content}</div>{foot}</div>'


# ---------------------------------------------------------------------------- helpers over data

def owner_link(d: Data, root: str, owner_id, team_name=None) -> str:
    if not owner_id or owner_id not in d.owner:
        return e(d.name(owner_id))
    link = f'<a href="{root}owners/{owner_slug(d, owner_id)}/index.html">{e(d.name(owner_id))}</a>'
    if team_name:
        link += f'<span class="team-name">{e(team_name)}</span>'
    return link


def this_season_href(d: "Data", root: str = "") -> str:
    """Link target for the season in progress (its season page), or the running story when there is none."""
    return f"{root}seasons/{d.current['season']}/index.html" if d.current else f"{root}this-season/index.html"


def season_link(root: str, season, anchor="") -> str:
    return f'<a href="{root}seasons/{season}/index.html{anchor}">{season}</a>'


def round_names(weeks: list[int]) -> dict[int, str]:
    names = ["Championship", "Semifinals", "Quarterfinals", "Wild Card"]
    ordered = sorted(set(weeks), reverse=True)
    return {w: (names[i] if i < len(names) else f"Round of week {w}") for i, w in enumerate(ordered)}


def title_game(d: Data, season: int):
    games = [g for g in d.matchups.get(str(season), []) if g["tier"] == "WINNERS_BRACKET"]
    if not games:
        return None
    final_week = max(g["week"] for g in games)
    s = d.season[season]
    ids = {s["champion"]["owner_id"], s["runner_up"]["owner_id"]}
    for g in games:
        if g["week"] == final_week and {g["home"]["owner_id"], g["away"]["owner_id"]} == ids:
            return g
    return None


def game_line(d: Data, root: str, g: dict) -> str:
    sides = []
    for side in (g["away"], g["home"]):
        won = g["winner_owner_id"] == side["owner_id"] and not g["tie"]
        cls = "w" if won else ("" if g["tie"] else "l")
        adj = f' <span class="adj" title="Commissioner adjustment">({fmt_signed(side["adjustment"], 0)} adj.)</span>' if side["adjustment"] else ""
        sides.append(f'<div class="{cls}">{owner_link(d, root, side["owner_id"])} <span class="team-name">{e(side["team_name"])}</span></div>'
                     f'<div class="score {cls}">{fmt_pts(side["score"])}{adj}</div>')
    return f'<div class="game">{"".join(sides)}</div>'


# ---------------------------------------------------------------------------- pages

def page_home(site: Site):
    d = site.d
    last = d.meta["last_season"]
    latest = d.season[last]
    champ_id = latest["champion"]["owner_id"]
    champ_row = next(r for r in latest["standings"] if r["owner_id"] == champ_id)
    games = sum(len(v) for v in d.matchups.values())
    tg = title_game(d, last)
    tg_line = ""
    if tg:
        winner = tg["home"] if tg["home"]["owner_id"] == champ_id else tg["away"]
        loser = tg["away"] if winner is tg["home"] else tg["home"]
        tg_line = f'Beat {e(d.name(loser["owner_id"]))} {fmt_pts(winner["score"])}–{fmt_pts(loser["score"])} in the title game.'
    root = ""
    latest_html = hero_cta = ""
    if getattr(d, "issues", None):
        li = d.issues[0]
        hero_cta = f'<a class="btn" href="newsletter/{e(li["slug"])}/index.html">Read the Week {li["week"]} Ledger</a>'
        older = "".join(f'<li><a href="newsletter/{e(i["slug"])}/index.html"><span class="meta">Week {i["week"]}</span>{e(issue_headline(i))}</a></li>'
                        for i in d.issues[1:4])
        latest_html = f"""<section class="section lead" aria-labelledby="latest-title">
  <div><div class="kicker">Latest from The Ledger · Week {li["week"]}</div>
  <h2 id="latest-title"><a href="newsletter/{e(li["slug"])}/index.html">{e(issue_headline(li))}</a></h2><p class="lede">{e(li["summary"])}</p>
  <p class="lead-links"><a href="newsletter/{e(li["slug"])}/index.html">Read Week {li["week"]} →</a><a href="{this_season_href(d)}">The season so far →</a></p></div>
  <aside><h3>Earlier issues</h3><ul class="link-list">{older}</ul><p class="small"><a href="newsletter/index.html">All issues →</a></p></aside>
</section>"""
    banner = "".join(
        f'<a href="seasons/{s["season"]}/index.html"><span class="ltr" title="The letter for the following season">{d.letter(s["season"])}</span><div class="yr">{s["season"]}</div>'
        f'<div class="who">{e(d.name(s["champion"]["owner_id"]))}</div><div class="team-name">{e(s["champion"]["team_name"])}</div></a>'
        for s in sorted(d.seasons, key=lambda s: -s["season"]))
    # quick records: rank-1 entries from a curated set of record names (only if present)
    wanted = ["Most championships", "Most first-round byes", "Best regular-season win %",
              "Highest single-week score (era-adjusted)", "Longest winning streak (regular season)", "Most trades"]
    recs = {r["record"]: r for r in d.records}
    quick = []
    for name in wanted:
        r = recs.get(name)
        if not r:
            continue
        top = r["entries"][0]
        val = fmt_pct(top["value"]) if "%" in name else fmt_num(top["value"], 1)
        quick.append(f'<a class="card stat" href="records/index.html#{slug(r["category"] + "-" + name)}">'
                     f'<div class="label">{e(name)}</div><div class="value">{val}</div>'
                     f'<div class="sub">{e(top["owner_name"])}{" · " + e(top["context"]) if top["context"] else ""}</div></a>')
    story = d.content("home.md")
    titles = sorted((c for c in d.career.values() if c["titles"]), key=lambda c: (-c["titles"], c["owner_name"]))
    featured_ids = ["SL-DYNASTY-OWNER_006", "SL-FINALS-OWNER_009"]
    active = [x for x in d.storylines if x["status"] == "Active"]
    featured = [x for x in d.storylines if x["storyline_id"] in featured_ids]
    featured += [x for x in active if x not in featured][: max(0, 3 - len(featured))]
    stories_html = "".join(story_card(d, root, x, compact=True) for x in featured[:3])
    title_rows = "".join(f'<li>{owner_link(d, root, c["owner_id"])}<span class="tabular">{c["titles"]}</span></li>' for c in titles)
    body = f"""
<section class="hero" aria-labelledby="hero-title">
  <div class="hero-grid">
    <div>
      <div class="kicker">Est. {d.meta['first_season']} · Defeat {d.current_letter} Under All Circumstances</div>
      <h1 id="hero-title">The Official League Archives</h1>
      <p class="lede">{len(d.seasons)} seasons, {len(d.owners)} owners, {games:,} games. Every result, every grudge, every letter, rebuilt from ESPN's own data and kept by The Ledger.</p>
      <p class="hero-cta">{hero_cta}<a class="btn btn-ghost" href="https://fantasy.espn.com/football/league?leagueId=46009" target="_blank" rel="noopener">Go to the league on ESPN <span aria-hidden="true">↗</span></a></p>
    </div>
    <div class="hero-champ">
      {target_svg(d.current_letter, "hero-target")}
      <div class="kicker">{last} Champion · Holder of the Sword</div>
      <div class="name"><a href="owners/{owner_slug(d, champ_id)}/index.html">{e(d.name(champ_id))}</a></div>
      <div>{e(latest['champion']['team_name'])}</div>
      <p class="small">{record_str(champ_row['wins'], champ_row['losses'], champ_row['ties'])} regular season · {ordinal(champ_row['seed'])} seed. {tg_line}</p>
    </div>
  </div>
</section>
{latest_html}
<section class="section" aria-labelledby="banner-title">
  {section_head("banner-title", "Every champion, every letter", "The Sword's lineage.", '<a href="champions/index.html">All champions →</a>')}
  <nav class="banner" aria-label="Champions by season">{banner}</nav>
</section>
<section class="section" aria-labelledby="quick-title">
  {section_head("quick-title", "The record shows", "", '<a href="records/index.html">Full record book →</a>')}
  <div class="strip strip-3">{''.join(quick)}</div>
</section>
<section class="section" aria-labelledby="stories-title">
  {section_head("stories-title", "Storylines to know", "Somebody is still mad about these.", f'<a href="storylines/index.html">All {len(d.storylines)} storylines →</a>')}
  <div class="grid md-3">{stories_html}</div>
</section>
<section class="section section-ruled" aria-label="League history">
  <div class="story has-aside"><div>{story_html(story, 4) if story else placeholder('The league history narrative')}</div>
  <aside class="glance"><h3>Title count</h3><ol class="tally">{title_rows}</ol></aside></div>
</section>
"""
    site.write("index.html", "Home", body, active="Home")


def page_champions(site: Site):
    d = site.d
    root = "../"
    rows = []
    for s in sorted(d.seasons, key=lambda s: -s["season"]):
        c = s["champion"]
        row = next(r for r in s["standings"] if r["owner_id"] == c["owner_id"])
        tg = title_game(d, s["season"])
        score = ""
        if tg:
            w = tg["home"] if tg["home"]["owner_id"] == c["owner_id"] else tg["away"]
            l = tg["away"] if w is tg["home"] else tg["home"]
            score = f"{fmt_pts(w['score'])}–{fmt_pts(l['score'])}"
        rows.append(f'<tr><td data-v="{s["season"]}">{season_link(root, s["season"])}</td>'
                    f'<td>{owner_link(d, root, c["owner_id"], c["team_name"])}</td>'
                    f'<td class="num">{record_str(row["wins"], row["losses"], row["ties"])}</td>'
                    f'<td class="num">{row["seed"] or "–"}</td>'
                    f'<td>{owner_link(d, root, s["runner_up"]["owner_id"], s["runner_up"]["team_name"])}</td>'
                    f'<td class="num">{score}</td></tr>')
    trows = []
    for c in sorted((c for c in d.career.values() if c["finals"]), key=lambda c: (-c["titles"], -c["finals"], c["owner_name"])):
        years = " ".join(badge(str(y), "champion") for y in c["title_years"])
        trows.append(f'<tr><th scope="row">{owner_link(d, root, c["owner_id"])}</th><td class="num">{c["titles"]}</td>'
                     f'<td class="num">{c["runner_ups"]}</td><td class="num">{c["finals"]}</td>'
                     f'<td class="num">{fmt_pct(c["title_conversion"]) if c["finals"] else "–"}</td>'
                     f'<td><div class="badges">{years or "<span class=muted>–</span>"}</div></td></tr>')
    body = f"""
<div class="page-head"><div class="kicker">Honor roll</div><h1>Champions</h1>
<p class="lede">Every D.J.U.A.C. champion and runner-up since {d.meta['first_season']}. The title-game score is ESPN's official result.</p></div>
<div class="stack-lg">
{table([("Season", "num"), ("Champion", "text"), ("Reg. season", "num"), ("Seed", "num"), ("Runner-up", "text"), ("Title game", "num")], rows)}
<section><h2>Titles by owner</h2>
<p class="muted small">Owners who reached at least one championship game. Conversion = titles ÷ championship-game appearances.</p>
{table([("Owner", "text"), ("Titles", "num"), ("Runner-up", "num"), ("Finals", "num"), ("Conversion", "num"), ("Title years", "none")], trows)}
</section></div>"""
    site.write("champions/index.html", "Champions", body, active="Champions", crumbs=[("Champions", None)])


def page_seasons_index(site: Site):
    d = site.d
    root = "../"
    cards = []
    for s in sorted(d.seasons, key=lambda s: -s["season"]):
        cards.append(f'<a class="card season-card" href="{s["season"]}/index.html"><div class="yr">{s["season"]}</div>'
                     f'<div><div class="who">{e(d.name(s["champion"]["owner_id"]))}</div><div class="team-name">{e(s["champion"]["team_name"])}</div>'
                     f'<div class="small muted">Beat {e(d.name(s["runner_up"]["owner_id"]))} in the final</div></div></a>')
    cur = d.current
    live = ""
    if cur:
        top = cur["standings"][0]
        live = (f'<a class="card season-card is-live" href="{cur["season"]}/index.html"><div class="yr">{cur["season"]}</div>'
                f'<div><div class="who">In progress: the season so far</div>'
                f'<div class="small">{"No. 1 seed" if top["espn_seed"] == 1 else "Leader"}: {e(d.name(top["owner_id"]))}, {record_str(top["wins"], top["losses"], top["ties"])}. Updated every Wednesday.</div></div></a>')
    body = f"""<div class="page-head"><div class="kicker">Archive</div><h1>Seasons</h1>
<p class="lede">{len(d.seasons)} completed seasons, each listed with its champion. Open one for standings, the bracket, every weekly result, the draft board and (from 2018) trades.</p></div>
{live}
<h2 class="sr-only">Completed seasons</h2>
<div class="grid sm-2 lg-3">{''.join(cards)}</div>"""
    site.write("seasons/index.html", "Seasons", body, active="Seasons", crumbs=[("Seasons", None)])


def page_season(site: Site, s: dict, prev_s, next_s):
    d = site.d
    yr = s["season"]
    root = "../../"
    st = s["settings"]
    games = d.matchups.get(str(yr), [])
    reg = [g for g in games if g["phase"] == "REGULAR_SEASON"]
    post = [g for g in games if g["phase"] != "REGULAR_SEASON"]

    # settings summary
    lineup = ", ".join(f'{x["count"]} {x["slot"]}' for x in st["lineup"] if x["slot"] not in ("Bench", "IR"))
    ppr = {1: "Full PPR", 0.5: "Half PPR", 0: "Non-PPR"}.get(st["points_per_reception"], f'{st["points_per_reception"]} PPR')
    settings = [f'{st["teams"]} teams', f'{st["regular_season_weeks"]}-week regular season', f'{st["playoff_teams"]} playoff teams',
                ppr, f'{st["divisions"]} division{"s" if st["divisions"] != 1 else ""}',
                f'{st["draft_type"].title()} draft', f'FAAB ${st["faab_budget"]}' if st["faab"] else "No FAAB"]
    settings_html = (f'<details class="fold note"><summary>League settings</summary><p>{e(" · ".join(settings))}</p>'
                     f'<p>Starting lineup: {e(lineup)}. Bench: {st["bench"]}.</p></details>')

    # standings
    rows = []
    for r in s["standings"]:
        b = []
        if r["champion"]: b.append(badge("Champion", "champion"))
        if r["runner_up"]: b.append(badge("Runner-up", "runnerup"))
        if r["first_round_bye"]: b.append(badge("Bye", "bye", "First-round bye"))
        cls = ' class="is-champion"' if r["champion"] else ""
        rows.append(f'<tr{cls}><td class="num">{r["final_rank"]}</td><td>{owner_link(d, root, r["owner_id"], r["team_name"])}</td>'
                    f'<td class="num" data-v="{r["wins"] + 0.5 * (r["ties"] or 0)}">{record_str(r["wins"], r["losses"], r["ties"])}</td>'
                    f'<td class="num">{fmt_pts(r["points_for"])}</td><td class="num">{fmt_pts(r["points_against"])}</td>'
                    f'<td class="num">{fmt_num(r["scoring_index"], 1)}</td><td class="num">{fmt_pct(r["allplay_pct"])}</td>'
                    f'<td class="num">{fmt_signed(r["luck"])}</td><td class="num">{r["seed"] or "–"}</td>'
                    f'<td><div class="badges">{"".join(b)}</div></td></tr>')
    standings = table([("Final", "num"), ("Owner / team", "text"), ("W–L", "num"), ("PF", "num"), ("PA", "num"),
                       ("Index", "num"), ("All-play", "num"), ("Luck", "num"), ("Seed", "num"), ("", "none")], rows,
                      caption="Final = ESPN final rank. W–L, PF and PA are regular season only. Index = points per game vs league average (100). Luck = wins above all-play expectation.")

    # playoffs
    wb = [g for g in post if g["tier"] == "WINNERS_BRACKET"]
    names = round_names([g["week"] for g in wb])
    by_week = defaultdict(list)
    for g in wb:
        by_week[g["week"]].append(g)
    bracket = "".join(card(f'{names[w]} <span class="muted small">· week {w}</span>', "".join(game_line(d, root, g) for g in by_week[w]), flush=True)
                      for w in sorted(by_week))
    consol = [g for g in post if g["tier"] != "WINNERS_BRACKET"]
    cons_html = ""
    if consol:
        cw = defaultdict(list)
        for g in consol:
            cw[(g["tier"], g["week"])].append(g)
        label = {"WINNERS_CONSOLATION_LADDER": "Consolation", "LOSERS_CONSOLATION_LADDER": "Losers' bracket"}
        cons_html = ('<details style="margin-top:1rem"><summary>Consolation games</summary><div class="weeks" style="margin-top:1rem">'
                     + "".join(card(f'{label.get(t, t.title())} · week {w}', "".join(game_line(d, root, g) for g in gs), flush=True)
                               for (t, w), gs in sorted(cw.items(), key=lambda x: (x[0][1], x[0][0])))
                     + "</div></details>")
    byes = [r for r in s["standings"] if r["first_round_bye"]]
    playoffs = (f'<p class="muted small">Winners bracket only. First-round byes: '
                + (", ".join(e(d.name(r["owner_id"])) for r in byes) or "none") + ".</p>"
                + f'<div class="bracket">{bracket}</div>' + cons_html)

    # weekly results
    rw = defaultdict(list)
    for g in reg:
        rw[g["week"]].append(g)
    weekly = '<div class="weeks">' + "".join(card(f"Week {w}", "".join(game_line(d, root, g) for g in rw[w]), flush=True) for w in sorted(rw)) + "</div>"
    if any(side["adjustment"] for g in games for side in (g["home"], g["away"])):
        weekly = '<p class="muted small">Scores are ESPN official results; "adj." marks a commissioner adjustment.</p>' + weekly

    # top performances
    perf = []
    for g in reg:
        for side, opp in ((g["home"], g["away"]), (g["away"], g["home"])):
            perf.append((side, opp, g))
    def prow(side, opp, g, val):
        res = "W" if g["winner_owner_id"] == side["owner_id"] else ("T" if g["tie"] else "L")
        return (f'<tr><td>{owner_link(d, root, side["owner_id"], side["team_name"])}</td><td class="num">{g["week"]}</td>'
                f'<td class="num">{val}</td><td>{res} vs {e(d.name(opp["owner_id"]))}</td></tr>')
    raw = lambda x: x[0]["raw_points"] if x[0]["raw_points"] is not None else x[0]["score"]
    hi = sorted(perf, key=lambda x: -(raw(x) or 0))[:25]
    lo = sorted(perf, key=lambda x: (raw(x) or 0))[:25]
    margins = sorted(reg, key=lambda g: -(g["margin"] or 0))[:25]
    hdr = [("Owner / team", "none"), ("Week", "none"), ("Points", "none"), ("Result", "none")]
    margin_rows = []
    for g in margins:
        w = g["home"] if g["winner_owner_id"] == g["home"]["owner_id"] else g["away"]
        l = g["away"] if w is g["home"] else g["home"]
        margin_rows.append(f'<tr><td>{owner_link(d, root, w["owner_id"], w["team_name"])}</td><td class="num">{g["week"]}</td>'
                           f'<td class="num">{fmt_pts(g["margin"])}</td><td>{fmt_pts(w["score"])}–{fmt_pts(l["score"])} vs {e(d.name(l["owner_id"]))}</td></tr>')
    top = ('<div class="grid lg-3">'
           + card("Highest scores", expandable(hdr, [prow(*x, fmt_pts(raw(x))) for x in hi]), "Points actually scored, regular season", flush=True)
           + card("Lowest scores", expandable(hdr, [prow(*x, fmt_pts(raw(x))) for x in lo]), "Points actually scored, regular season", flush=True)
           + card("Biggest blowouts", expandable([("Winner", "none"), ("Week", "none"), ("Margin", "none"), ("Score", "none")], margin_rows), "Official margin, regular season", flush=True)
           + "</div>")

    # draft
    picks = d.draft.get(str(yr), [])
    q = s["player_points_quality"]
    drows = []
    for p in picks:
        k = " " + badge("Keeper", "outline") if p["keeper"] else ""
        drows.append(f'<tr><td class="num">{p["round"]}</td><td class="num">{p["overall"]}</td>'
                     f'<td>{owner_link(d, root, p["owner_id"])}</td><td>{e(p["player"])}{k}</td><td>{e(p["position"])}</td>'
                     f'<td class="num">{fmt_pts(p["season_points"])}</td><td class="num">{fmt_signed(p["vor"], 0)}</td>'
                     f'<td class="num">{p["value_rank"] or "–"}</td><td class="num">{fmt_signed(p["pick_surplus"], 0) if p["pick_surplus"] is not None else "–"}</td></tr>')
    draft_note = ("Player points for this season were recomputed by ESPN and don't reconcile with team scores, so values below are indicative only and this draft is excluded from draft records."
                  if q == "ESPN_RESCORED" else "Player points reconcile with team scores for this season.")
    draft = (f'<div class="badges" style="margin-bottom:.5rem">{quality_badge(q)}</div><p class="small muted">{draft_note} '
             'VOR = season points minus replacement level at the position. Surplus = overall pick − value rank (positive = outperformed the slot).</p>'
             + table([("Rd", "num"), ("Pick", "num"), ("Owner", "text"), ("Player", "text"), ("Pos", "text"), ("Pts", "num"),
                      ("VOR", "num"), ("Value rank", "num"), ("Surplus", "num")], drows))

    panels = [("standings", "Standings", standings), ("playoffs", "Playoffs", playoffs), ("results", "Weekly results", weekly),
              ("top", "Top performances", top), ("draft", "Draft board", draft)]
    trades = [t for t in d.trades if t["season"] == yr]
    if s["trades_available"]:
        trows = [f'<tr><td class="num">{t["week"]}</td><td>{owner_link(d, root, t["owner_a_id"])}</td><td>{owner_link(d, root, t["owner_b_id"])}</td>'
                 f'<td class="num">{t["players_moved"]}</td><td>{e(t["detail"])}</td></tr>' for t in sorted(trades, key=lambda t: t["week"])]
        trade_html = ('<p class="small muted">Trades are derived from week-to-week roster movement (a player moving directly between two teams with no waiver or free-agent add). Week = first week the players appear on their new rosters.</p>'
                      + (table([("Week", "num"), ("Team A", "text"), ("Team B", "text"), ("Players", "num"), ("Detail", "none")], trows)
                         if trows else '<p>No trades this season.</p>'))
        panels.append(("trades", f"Trades ({len(trades)})", trade_html))
    else:
        panels.append(("trades", "Trades", '<div class="placeholder">' + badge("Not available", "unavailable") +
                       '<p>ESPN does not serve trade or transaction history for seasons before 2018.</p></div>'))

    story = d.content("seasons", f"{yr}.md")
    champ = s["champion"]
    facts = "".join([
        stat_card("Champion", owner_link(d, root, champ["owner_id"]), e(champ["team_name"])),
        stat_card("Runner-up", owner_link(d, root, s["runner_up"]["owner_id"]), e(s["runner_up"]["team_name"])),
        stat_card("Most points", owner_link(d, root, s["most_points"]["owner_id"]), fmt_pts(s["most_points"]["points_for"])),
    ])
    pager = ('<nav class="pager" aria-label="Season navigation">'
             + (f'<a href="../{prev_s}/index.html">← {prev_s}</a>' if prev_s else "<span></span>")
             + (f'<a href="../{next_s}/index.html">{next_s} →</a>' if next_s else "<span></span>") + "</nav>")
    body = f"""
<div class="page-head"><div class="kicker">Season archive</div><h1>The {yr} Season</h1></div>
<div class="strip strip-3">{facts}</div>
{settings_html}
<section class="section-sm" aria-label="Season story">{story_html(story, 3) if story else placeholder('The ' + str(yr) + ' season story')}</section>
{tabs('season', panels)}
{pager}"""
    site.write(f"seasons/{yr}/index.html", f"{yr} Season", body, active="Seasons",
               crumbs=[("Seasons", "seasons/index.html"), (str(yr), None)],
               description=f"D.J.U.A.C. {yr}: standings, playoffs, results and draft.")


def owners_sorted(d: Data):
    return sorted(d.owners, key=lambda o: (not o["active"], -(d.career.get(o["owner_id"], {}).get("titles") or 0),
                                           -o["seasons_played"], o["name"]))


def page_owners_index(site: Site):
    d = site.d
    root = "../"
    rows = []
    for o in owners_sorted(d):
        c = d.career.get(o["owner_id"], {})
        rows.append(f'<tr><th scope="row">{owner_link(d, root, o["owner_id"])} {badge("Active", "active") if o["active"] else ""}</th>'
                    f'<td class="num" data-v="{o["first_season"]}">{o["first_season"]}–{o["last_season"]}</td><td class="num">{o["seasons_played"]}</td>'
                    f'<td class="num" data-v="{c.get("wins", 0)}">{record_str(c.get("wins", 0), c.get("losses", 0), c.get("ties", 0))}</td>'
                    f'<td class="num">{fmt_pct(c.get("win_pct"))}</td><td class="num">{c.get("titles", 0)}</td><td class="num">{c.get("finals", 0)}</td>'
                    f'<td class="num">{c.get("byes", 0)}</td><td class="num">{fmt_num(c.get("avg_scoring_index"), 1)}</td>'
                    f'<td class="num">{fmt_num(c.get("avg_finish"), 1)}</td></tr>')
    body = f"""<div class="page-head"><div class="kicker">The membership</div><h1>Owners</h1>
<p class="lede">All {len(d.owners)} owners in league history, tracked by permanent owner ID regardless of team name. Active = played in {d.meta['last_season']}.</p></div>
{table([("Owner", "text"), ("Span", "num"), ("Seasons", "num"), ("Record", "num"), ("Win %", "num"), ("Titles", "num"), ("Finals", "num"),
        ("Byes", "num"), ("Avg index", "num"), ("Avg finish", "num")], rows,
       caption="Record and win % are regular season. Avg index = average scoring index (100 = league average). Byes = first-round playoff byes.")}"""
    site.write("owners/index.html", "Owners", body, active="Owners", crumbs=[("Owners", None)])


def page_owner(site: Site, o: dict):
    d = site.d
    oid = o["owner_id"]
    root = "../../"
    c = d.career.get(oid, {})
    seasons = sorted((t for t in d.team_seasons if t["owner_id"] == oid), key=lambda t: -t["season"])

    stats = "".join([
        stat_card("Regular season", record_str(c.get("wins", 0), c.get("losses", 0), c.get("ties", 0)), f'{fmt_pct(c.get("win_pct"))} win pct'),
        stat_card("Championships", str(c.get("titles", 0)), f'{c.get("finals", 0)} finals · {c.get("runner_ups", 0)} runner-up'),
        stat_card("First-round byes", str(c.get("byes", 0)), f'{c.get("semifinals", 0)} semifinals'),
        stat_card("Playoff record", record_str(c.get("wb_wins", 0), c.get("wb_losses", 0)), f'{c.get("playoff_appearances", 0)} winners-bracket entries'),
        stat_card("Scoring index", fmt_num(c.get("avg_scoring_index"), 1), "100 = league average"),
        stat_card("Luck", fmt_signed(c.get("luck")), "wins vs all-play expectation"),
    ])

    srows = []
    for t in seasons:
        b = []
        if t["champion"]: b.append(badge("Champion", "champion"))
        if t["runner_up"]: b.append(badge("Runner-up", "runnerup"))
        if t["first_round_bye"]: b.append(badge("Bye", "bye"))
        cls = ' class="is-champion"' if t["champion"] else ""
        srows.append(f'<tr{cls}><td class="num" data-v="{t["season"]}">{season_link(root, t["season"])}</td><td>{e(t["team_name"])}</td>'
                     f'<td class="num" data-v="{t["win_pct"]}">{record_str(t["wins"], t["losses"], t["ties"])}</td>'
                     f'<td class="num">{fmt_pts(t["points_for"])}</td><td class="num">{fmt_num(t["scoring_index"], 1)}</td>'
                     f'<td class="num">{fmt_signed(t["luck"])}</td><td class="num">{t["seed"] or "–"}</td>'
                     f'<td class="num" data-v="{t["final_rank"]}">{ordinal(t["final_rank"])} / {t["league_size"]}</td>'
                     f'<td><div class="badges">{"".join(b)}</div></td></tr>')
    seasons_html = table([("Season", "num"), ("Team name", "text"), ("W–L", "num"), ("PF", "num"), ("Index", "num"), ("Luck", "num"),
                          ("Seed", "num"), ("Finish", "num"), ("", "none")], srows)

    hrows = []
    for h in sorted((h for h in d.h2h if h["owner_id"] == oid), key=lambda h: (-h["games"], h["opp_owner_name"])):
        hrows.append(f'<tr><th scope="row">{owner_link(d, root, h["opp_owner_id"])}</th><td class="num">{h["games"]}</td>'
                     f'<td class="num" data-v="{h["reg_w"]}">{record_str(h["reg_w"], h["reg_l"], h["reg_t"])}</td>'
                     f'<td class="num" data-v="{h["playoff_w"]}">{record_str(h["playoff_w"], h["playoff_l"])}</td>'
                     f'<td class="num">{fmt_pct(h["win_pct"])}</td><td class="num">{fmt_pts(h["points_for"])}</td>'
                     f'<td class="num">{fmt_pts(h["points_against"])}</td><td class="num">{e(h["last_meeting"])}</td></tr>')
    h2h_html = table([("Opponent", "text"), ("Games", "num"), ("Regular", "num"), ("Playoffs", "num"), ("Win %", "num"),
                      ("PF", "num"), ("PA", "num"), ("Last met", "text")], hrows,
                     caption="Regular season plus winners-bracket games; consolation games excluded.")

    picks = [dict(p, season=int(yr)) for yr, ps in d.draft.items() for p in ps if p["owner_id"] == oid]
    verified = [p for p in picks if p["quality"] == "VERIFIED" and p["vor_z"] is not None]
    def pick_rows(ps):
        return [f'<tr><td class="num">{season_link(root, p["season"], "#draft")}</td><td class="num">{p["round"]}.{p["round_pick"]:02d}</td>'
                f'<td>{e(p["player"])}</td><td>{e(p["position"])}</td><td class="num">{fmt_pts(p["season_points"])}</td>'
                f'<td class="num">{fmt_signed(p["vor"], 0)}</td></tr>' for p in ps]
    ph = [("Season", "none"), ("Pick", "none"), ("Player", "none"), ("Pos", "none"), ("Pts", "none"), ("VOR", "none")]
    best = sorted(verified, key=lambda p: -p["vor_z"])[:8]
    worst = sorted((p for p in verified if p["round"] <= 4), key=lambda p: p["vor_z"])[:8]
    crows = [f'<tr><td class="num">{season_link(root, c2["season"], "#draft")}</td><td class="num">{c2["class_rank"]} / {c2["teams"]}</td>'
             f'<td class="num">{fmt_num(c2["class_vor"], 0)}</td><td class="num">{fmt_num(c2["class_index"], 2)}</td><td>{e(c2["best_pick"])}</td>'
             f'<td>{quality_badge(c2["quality"])}</td></tr>'
             for c2 in sorted((x for x in d.classes if x["owner_id"] == oid), key=lambda x: -x["season"])]
    draft_html = ('<p class="small muted">Best and worst picks use seasons with verified player scoring only (ESPN-rescored seasons excluded). Worst picks are limited to rounds 1–4.</p>'
                  '<div class="grid lg-3" style="grid-template-columns:repeat(auto-fit,minmax(18rem,1fr))">'
                  + card("Best picks", table(ph, pick_rows(best), sortable=False) if best else '<p class="muted" style="padding:1rem">No verified picks.</p>', "Highest value over replacement", flush=True)
                  + card("Worst early picks", table(ph, pick_rows(worst), sortable=False) if worst else '<p class="muted" style="padding:1rem">No verified picks.</p>', "Lowest value, rounds 1–4", flush=True)
                  + "</div><h3 style=\"margin-top:1.5rem\">Draft classes</h3>"
                  + table([("Season", "num"), ("Class rank", "num"), ("Class VOR", "num"), ("Class index", "num"), ("Best pick", "text"), ("Quality", "none")], crows))

    held = []
    for r in d.records:
        for en in r["entries"]:
            if en["owner_id"] == oid and en["rank"] <= 5:
                held.append((r, en))
    rrows = [f'<tr><td>{e(r["category"])}</td><td><a href="{root}records/index.html#{slug(r["category"] + "-" + r["record"])}">{e(r["record"])}</a></td>'
             f'<td class="num">{badge("Record holder", "champion") if en["rank"] == 1 else ordinal(en["rank"])}</td>'
             f'<td class="num">{fmt_record_value(r["record"], en["value"])}</td><td>{e(en["context"])}</td></tr>'
             for r, en in sorted(held, key=lambda x: (x[1]["rank"], x[0]["category"]))]
    records_html = (table([("Category", "text"), ("Record", "text"), ("Rank", "none"), ("Value", "none"), ("Context", "none")], rrows)
                    if rrows else '<p class="muted">No top-5 record book entries.</p>')

    my_trades = [t for t in d.trades if oid in (t["owner_a_id"], t["owner_b_id"])]
    trows = [f'<tr><td class="num">{season_link(root, t["season"], "#trades")}</td><td class="num">{t["week"]}</td>'
             f'<td>{owner_link(d, root, t["owner_b_id"] if t["owner_a_id"] == oid else t["owner_a_id"])}</td><td>{e(t["detail"])}</td></tr>'
             for t in sorted(my_trades, key=lambda t: (-t["season"], t["week"]))]
    trades_html = ('<p class="small muted">2018 onward; earlier trade history is not available from ESPN.</p>'
                   + (table([("Season", "num"), ("Week", "num"), ("With", "text"), ("Detail", "none")], trows) if trows else "<p>No trades since 2018.</p>"))

    titles = "".join(badge(str(y), "champion") for y in c.get("title_years", []))
    titles = f'<div class="badges"><strong class="small">Champion</strong>{titles}</div>' if titles else ""
    stat_lab_link = ""
    if d.advanced and any(x["owner_id"] == oid for x in d.advanced["owners"]):
        stat_lab_link = (f'<p class="small">Luck, Lineup IQ, win probability and positional DNA: '
                         f'<a href="{root}stat-lab/index.html#owner-{owner_slug(d, oid)}">see {e(o["name"])}\'s scouting card</a>.</p>')
    bio = d.content("owners", f"{oid}.md")
    intra_html = owner_intra_html(d, root, oid)
    my_stories = [x for x in d.storylines if oid in (x.get("participating_owner_ids") or [])]
    stories_html = ('<div class="grid md-2" style="margin-top:1rem">' + "".join(story_card(d, root, x) for x in my_stories) + "</div>"
                    if my_stories else '<p class="muted" style="margin-top:1rem">No registered storylines yet.</p>')
    body = f"""
<div class="page-head"><div class="kicker">Owner profile</div><h1>{e(o['name'])}</h1>
<p class="lede">{o['seasons_played']} season{'s' if o['seasons_played'] != 1 else ''}, {o['first_season']}–{o['last_season']}{' · active' if o['active'] else ''}.</p>
{titles}</div>
<div class="strip strip-6">{stats}</div>
<section class="section-sm" aria-label="Owner biography">{story_html(bio, 3) if bio else placeholder('The ' + o['name'] + ' legacy profile')}{stat_lab_link}</section>
{tabs('owner', [('seasons', 'Seasons', seasons_html), ('h2h', 'Head-to-head', h2h_html), ('draft', 'Draft', draft_html),
                *([('records', f'Records ({len(rrows)})', records_html)] if rrows else []),
                *([('trades', f'Trades ({len(my_trades)})', trades_html)] if my_trades else []),
                *([('stories', f'Storylines ({len(my_stories)})', stories_html)] if my_stories else [])] + ([('statlab', 'Stat Lab', intra_html)] if intra_html else []))}"""
    site.write(f"owners/{owner_slug(d, oid)}/index.html", o["name"], body, active="Owners",
               crumbs=[("Owners", "owners/index.html"), (o["name"], None)],
               description=f"{o['name']}: D.J.U.A.C. career record, seasons, head-to-head and draft history.")


def fmt_record_value(record: str, value) -> str:
    if value is None:
        return "–"
    if "%" in record and abs(float(value)) <= 1:
        return fmt_pct(value)
    if "drafter" in record.lower():
        return fmt_num(value, 2)
    return fmt_num(value, 2 if abs(float(value)) < 10 else 1)


def page_records(site: Site):
    d = site.d
    root = "../"
    cats = []
    for r in d.records:
        if r["category"] not in cats:
            cats.append(r["category"])
    sections = []
    for cat in cats:
        cards = []
        for r in (x for x in d.records if x["category"] == cat):
            rows = [f'<tr><td class="num">{en["rank"]}</td><td>{owner_link(d, root, en["owner_id"]) if en["owner_id"] else e(en["owner_name"])}'
                    + (f'<span class="team-name">{e(en["context"])}</span>' if en["context"] else "") +
                    f'</td><td class="num">{fmt_record_value(r["record"], en["value"])}</td></tr>'
                    for en in r["entries"]]
            cards.append(f'<div class="record-cat" id="{slug(cat + "-" + r["record"])}">'
                         + card(e(r["record"]), expandable([("#", "none"), ("Owner", "none"), ("Value", "none")], rows, cls="board"),
                                e(r["definition"]) if r["definition"] else "", flush=True) + "</div>")
        sections.append((f"cat-{slug(cat)}", cat, f'<div class="grid md-2 lg-3">{"".join(cards)}</div>'))
    body = f"""<div class="page-head"><div class="kicker">Official</div><h1>The Record Book</h1>
<p class="lede">The top five for every record, up to 25 on a click.</p></div>
{how_to_read("Results use ESPN official scores; scoring records use points actually scored, so commissioner penalties don't create false record lows. "
             "Cross-era scoring records use indexes (score ÷ league average × 100) because 2007's scoring scale was several times larger. "
             "Draft records use every season except 2018, when ESPN re-scored player points. Trade records cover 2018 onward.")}
{tabs('records', sections)}"""
    site.write("records/index.html", "Record Book", body, active="Record Book", crumbs=[("Record Book", None)])


def owner_intra_html(d: "Data", root: str, oid: str) -> str:
    """Stat Lab tab on an owner page: season trends, splits, rivalry breakdowns, player habits."""
    f = d.intra
    if not f or oid not in f["player_habits"]:
        return ""
    v = lambda x, k="num1": _sl_val(x, k)
    sg = lambda x: fmt_signed(x, 2) if x is not None else "–"
    # trends
    tr = sorted((t for t in f["trends"] if t["owner_id"] == oid), key=lambda t: -t["season"])
    trows = [f'<tr><td class="num">{season_link(root, t["season"]) if t["season"] in d.season else t["season"]}</td>'
             f'<td class="num">{record_str(t["wins"], t["losses"], t["ties"])}</td><td class="num">{t["expected_wins"]:.1f}</td>'
             f'<td class="num">{sg(t["luck"])}</td><td class="num">{v(t["avg_week_index"])}</td><td class="num">{v(t["volatility_sd"])}</td>'
             f'<td class="num">{v(t.get("lineup_iq"))}</td><td class="num">{v(t.get("bench_left_pg"))}</td><td class="num">{sg(t.get("pop_pg"))}</td>'
             f'<td class="num">{v(t.get("pickup_share"), "pct")}</td>'
             + "".join(f'<td class="num">{v(t.get(f"pos_{p}_index"), "idx")}</td>' for p in ("QB", "RB", "WR", "TE")) + "</tr>" for t in tr]
    sl = f["trend_slopes"].get(oid, {})
    slope_bits = []
    if sl.get("lineup_iq_per_season") is not None:
        slope_bits.append(f'Lineup IQ {fmt_signed(sl["lineup_iq_per_season"], 2)} per season (2019 on)')
    if sl.get("pop_per_season") is not None:
        slope_bits.append(f'points vs projection {fmt_signed(sl["pop_per_season"], 2)}/g per season')
    if sl.get("avg_index_per_season") is not None:
        slope_bits.append(f'scoring index {fmt_signed(sl["avg_index_per_season"], 2)} per season (all seasons)')
    trends = card("Season by season", table([("Season", "num"), ("W–L", "text"), ("xW", "num"), ("Luck", "num"), ("Index", "num"), ("Volatility", "num"),
                                             ("Lineup IQ", "num"), ("Bench/g", "num"), ("Vs proj/g", "num"), ("Pickups", "num"),
                                             ("QB", "num"), ("RB", "num"), ("WR", "num"), ("TE", "num")], trows),
                  "Regular season. Lineup, projection, pickup and positional columns start in 2019. Positional columns: 100 = that season's league average."
                  + (" Trend: " + "; ".join(slope_bits) + "." if slope_bits else ""), flush=True)
    # splits
    sp = [x for x in f["splits"] if x["owner_id"] == oid]
    labels = list(dict.fromkeys(x["split"] for x in sp))
    srows = []
    for lab in labels:
        c = next((x for x in sp if x["split"] == lab and x["scope"] == "career"), {"games": 0})
        n = next((x for x in sp if x["split"] == lab and x["scope"] == "2026"), {"games": 0})
        def cell(x):
            return (f'{record_str(x["wins"], x["losses"], x["ties"])} <span class="muted small">({fmt_pct(x["win_pct"])}, luck {fmt_signed(x["luck"], 1)}, idx {x["avg_week_index"]:.0f})</span>'
                    if x.get("games") else "–")
        srows.append(f'<tr><td>{e(lab)}</td><td class="num">{cell(c)}</td><td class="num">{cell(n)}</td></tr>')
    cur = d.current["season"] if d.current else 2026
    splits = card("Situational splits", table([("Situation", "text"), ("Career 2007–2025", "none"), (str(cur), "none")], srows, sortable=False),
                  "Regular season. Idx = average weekly score index. 'Winning record' uses each opponent's final record that season.", flush=True)
    # rivalries
    rv = sorted((r for r in f["rivalries"] if r["owner_id"] == oid), key=lambda r: r["opp_name"])
    rrows = [f'<tr><td>{owner_link(d, root, r["opp_owner_id"])}</td><td class="num">{record_str(r["wins"], r["losses"], r["ties"])}</td>'
             f'<td class="num">{sg(r["luck"])}</td><td class="num">{sg(r["avg_margin"])}</td><td class="num">{sg(r["plays_up"])}</td>'
             f'<td class="num">{sg(r["opp_heater"])}</td><td class="num">{v(r.get("lineup_iq"))}</td><td class="num">{sg(r.get("pop_pg"))}</td>'
             f'<td class="num">{sg(r.get("wins_over_projection"))}</td><td class="num">{r.get("upsets_won", 0) or 0}</td></tr>' for r in rv]
    rivals = card("Rivalry breakdowns", table([("Opponent", "text"), ("W–L", "text"), ("Luck", "num"), ("Margin/g", "num"), ("Plays up", "num"),
                                               ("Opp. heater", "num"), ("Lineup IQ", "num"), ("Vs proj/g", "num"), ("W over proj", "num"), ("Upsets", "num")], rrows),
                  f"Regular season, 2007–{cur}, against today's owners. Plays up: this owner's weekly index in these games minus their own season average. "
                  "Opp. heater: the same for the opponent. Lineup and projection columns cover 2019 on.", flush=True)
    # habits
    h = f["player_habits"][oid]
    def lst(items, fmt):
        return "<ol class='small sl-sup'>" + "".join(f"<li>{fmt(x)}</li>" for x in items) + "</ol>" if items else '<p class="small muted">None.</p>'
    habits = (f'<div class="grid md-2">'
              + card("Most started", lst(h["most_started"], lambda x: f'<strong>{e(x["player"])}</strong> · {x["starts"]} starts, {x["seasons"]} season{"s" if x["seasons"] != 1 else ""}, {fmt_pts(x["points"])} pts'),
                     "Quarterbacks, running backs, receivers and tight ends, regular season, 2019 on.")
              + card("Best pickups", lst(h["best_pickups"], lambda x: f'<strong>{e(x["player"])}</strong> ({x["season"]}) · {fmt_pts(x["points"])} pts in {x["starts"]} starts'),
                     "Starter points from a player added off waivers or free agency, one season.")
              + card("Loyalty", lst(h["loyal"], lambda x: f'<strong>{e(x["player"])}</strong> · started in {x["seasons"]} seasons ({x["starts"]} starts)'),
                     "Players this owner has started in three or more seasons.")
              + card("Benched blowups", lst(h["benched_blowups"], lambda x: f'<strong>{e(x["player"])}</strong> · {fmt_pts(x["points"])} on the bench, {x["season"]} week {x["week"]}'
                                            + (f' ({x["result"]})' if x["result"] else "") + (" · <span class='sl-hot'>best lineup would have won</span>" if x["in_lineup_cost_loss"] else "")),
                     f'{h["benched_blowup_count"]} times a benched player scored 25+; {h["benched_blowups_in_lineup_cost_losses"]} came in losses the best lineup would have won.')
              + "</div>")
    return (f'<div class="sl-stack">{trends}{splits}{rivals}</div><h3 style="margin-top:1.5rem">Player habits</h3>{habits}'
            f'<p class="small" style="margin-top:1rem">League-wide comparisons: <a href="{root}stat-lab/index.html">the Stat Lab</a>.</p>')


# ---------------------------------------------------------------------------- stat lab

def _sl_val(v, kind):
    if v is None:
        return "–"
    if kind == "signed":
        return fmt_signed(v, 2)
    if kind == "signed1":
        return fmt_signed(v, 1)
    if kind == "pct":
        return f"{float(v) * 100:.0f}%"
    if kind == "idx":
        v = float(v)
        cls = "sl-hot" if v >= 110 else ("sl-cold" if v <= 90 else "")
        return f'<span class="{cls}">{v:.0f}</span>' if cls else f"{v:.0f}"
    if kind == "num1":
        return f"{float(v):.1f}"
    return fmt_num(v)


# (key, label, kind, higher_is_better) used for superlatives on the scouting cards
SL_SUPERLATIVES = [
    ("luck", "Luckiest", "Unluckiest", "signed", "wins vs all-play expectation"),
    ("lineup_iq", "Best Lineup IQ", "Worst Lineup IQ", "num1", "share of best-possible points started"),
    ("bench_left_pg", "Fewest bench points left", "Most bench points left", "num1", "points per game", False),
    ("pop_pg", "Biggest overachiever vs projections", "Biggest underachiever vs projections", "signed", "points per game vs ESPN projection"),
    ("wins_over_projection", "Most wins over projection", "Fewest wins over projection", "signed", "wins vs pre-game win probability"),
    ("volatility_sd", "Most volatile", "Steadiest", "num1", "SD of weekly score index"),
    ("playoff_index_delta", "Biggest playoff riser", "Biggest playoff shrinker", "signed1", "playoff vs regular-season scoring index"),
    ("opp_heater_index", "Opponents run hottest against", "Opponents run coldest against", "signed", "opponent index vs their own average"),
    ("pickup_share", "Most waiver-built", "Most draft-built", "pct", "share of starter points from pickups"),
]


def page_stat_lab(site: Site):
    d = site.d
    a = d.advanced
    root = "../"
    by_scope = {sc: [o for o in a["owners"] if o["scope"] == sc] for sc in ("career", "2026")}
    ls = a["lineup_seasons"]
    arch_ls = [y for y in ls if y < 2026]
    lineup_span = f"{arch_ls[0]}–{arch_ls[-1]}"
    cur = d.current["season"] if d.current else 2026
    wk = d.current.get("through_week") if d.current else None

    def olink(o):
        return owner_link(d, root, o["owner_id"])

    def rows_for(scope, cols):
        out = []
        for o in sorted(by_scope[scope], key=lambda o: o["owner_name"]):
            tds = "".join(f'<td class="num">{_sl_val(o.get(k), kind)}</td>' if kind != "text" else f"<td>{e(o.get(k) or '–')}</td>"
                          for k, kind in cols)
            out.append(f"<tr><td>{olink(o)}</td>{tds}</tr>")
        return out

    def rec(o, w, l):
        return record_str(o.get(w) or 0, o.get(l) or 0)

    def scope_panel(scope):
        own = by_scope[scope]
        era = "2007–2025" if scope == "career" else str(cur)
        lera = lineup_span if scope == "career" else str(cur)
        # luck
        lr = []
        for o in sorted(own, key=lambda o: o["owner_name"]):
            close = f'{o["close_w"]}–{o["close_l"]}'
            lr.append(f'<tr><td>{olink(o)}</td><td class="num">{record_str(o["wins"], o["losses"], o["ties"])}</td>'
                      f'<td class="num">{o["expected_wins"]:.1f}</td><td class="num">{fmt_signed(o["luck"], 2)}</td>'
                      f'<td class="num">{o["median_w"]}–{o["median_l"]}</td><td class="num">{o["bad_beats"]}</td><td class="num">{o["robberies"]}</td>'
                      f'<td class="num">{close}</td><td class="num">{fmt_signed(o["opp_heater_index"], 2)}</td></tr>')
        luck = card("Luck and schedule", table([("Owner", "text"), ("Record", "text"), ("xW", "num"), ("Luck", "num"), ("Median rec.", "text"),
                                                ("Bad beats", "num"), ("Robberies", "num"), ("Close games", "text"), ("Opp. heater", "num")], lr),
                    f"Regular season, {era}. xW = expected wins from the all-play record. Luck = wins minus xW. "
                    "Bad beat: a loss with a top-third score. Robbery: a win with a bottom-third score. "
                    "Close games: decided by under 10 points" + (" (2008 on)" if scope == "career" else "") + ". "
                    "Opp. heater: how far opponents ran above (+) their own weekly average against this team.", flush=True)
        # lineup + projections
        lu = []
        for o in sorted(own, key=lambda o: o["owner_name"]):
            lu.append(f'<tr><td>{olink(o)}</td><td class="num">{_sl_val(o["lineup_iq"], "num1")}</td><td class="num">{_sl_val(o["bench_left_pg"], "num1")}</td>'
                      f'<td class="num">{o["perfect_lineups"]}</td><td class="num">{o["lineup_cost_losses"]}</td>'
                      f'<td class="num">{fmt_signed(o["pop_pg"], 2)}</td><td class="num">{_sl_val(o["proj_beat_rate"], "pct")}</td>'
                      f'<td class="num">{rec(o, "fav_w", "fav_l")}</td><td class="num">{rec(o, "dog_w", "dog_l")}</td>'
                      f'<td class="num">{o["upsets_25"]}</td><td class="num">{fmt_signed(o["wins_over_projection"], 2)}</td></tr>')
        lineup = card("Lineup IQ and win probability", table([("Owner", "text"), ("Lineup IQ", "num"), ("Bench left/g", "num"), ("Perfect", "num"),
                                                              ("Lineup-cost L", "num"), ("Pts vs proj/g", "num"), ("Beat proj", "num"),
                                                              ("As favorite", "text"), ("As underdog", "text"), ("Upsets", "num"), ("W over proj", "num")], lu),
                      f"Regular season, {lera}. Lineup IQ = starters' points ÷ best possible lineup × 100. "
                      "Lineup-cost L: losses the best possible lineup would have won. Favorite / underdog is set by pre-game win probability "
                      "from both lineups' ESPN projections; an upset is a win at 25% or lower. W over proj = wins minus the sum of pre-game win probabilities.", flush=True)
        # consistency
        cols = [("avg_week_index", "num1"), ("volatility_sd", "num1"), ("boom_rate", "pct"), ("bust_rate", "pct"), ("floor_p10", "num1"), ("ceiling_p90", "num1")]
        heads = [("Owner", "text"), ("Avg index", "num"), ("Volatility", "num"), ("Boom", "num"), ("Bust", "num"), ("Floor", "num"), ("Ceiling", "num")]
        if scope == "career":
            cols += [("playoff_week_index", "num1"), ("playoff_index_delta", "signed1")]
            heads += [("Playoff index", "num"), ("Playoff Δ", "num")]
        cons = card("Consistency and clutch", table(heads, rows_for(scope, cols)),
                    f"Weekly score index (score ÷ that week's league average × 100), regular season, {era}. Boom = 120+, bust = 80 or below; "
                    "floor and ceiling are the 10th and 90th percentile weeks." + (" Playoff index covers every winners-bracket game, 2007–2025." if scope == "career" else ""), flush=True)
        # positional DNA
        pcols = [(f"pos_{p}_index", "idx") for p in ("QB", "RB", "WR", "TE", "K", "DST")]
        dna = card("Positional DNA", table([("Owner", "text"), ("QB", "num"), ("RB", "num"), ("WR", "num"), ("TE", "num"), ("K", "num"), ("D/ST", "num")],
                                           rows_for(scope, pcols)),
                   f"Starter points per game from each position ÷ the league's per-team average × 100, {lera}. Flex points count at the player's position. "
                   '<span class="sl-hot">110+</span> marks a strength, <span class="sl-cold">90 or below</span> a weakness.', flush=True)
        # roster building
        if scope == "career":
            rb = card("How the points were built", table([("Owner", "text"), ("Drafted", "num"), ("Pickups", "num"), ("Trades", "num")],
                                                         rows_for(scope, [("draft_share", "pct"), ("pickup_share", "pct"), ("trade_share", "pct")])),
                      f"Share of regular-season starter points, {lera}, by how the player reached the team.", flush=True)
            kr = card("Kryptonite and favorite victim", table([("Owner", "text"), ("Kryptonite", "text"), ("Record", "text"), ("Favorite victim", "text"), ("Record", "text")],
                                                              rows_for(scope, [("kryptonite", "text"), ("kryptonite_record", "text"), ("favorite_victim", "text"), ("favorite_victim_record", "text")])),
                      "Worst and best all-time head-to-head record, regular season and winners bracket, minimum 8 games.", flush=True)
            extra = f'<div class="grid md-2" style="margin-top:1rem">{rb}{kr}</div>'
        else:
            extra = '<div style="margin-top:1rem">' + card("Built off the wire", table([("Owner", "text"), ("Pickup share", "num")],
                                                           rows_for(scope, [("pickup_share", "pct")])),
                                        f"Share of {cur} starter points from players added off waivers or free agency.", flush=True) + "</div>"
        return (f'<div class="sl-stack">{luck}{lineup}{cons}{dna}</div>{extra}')

    # scouting cards
    car = by_scope["career"]
    cur_by = {o["owner_id"]: o for o in by_scope["2026"]}

    def superlatives(o):
        out = []
        for item in SL_SUPERLATIVES:
            key, best, worst, kind, sub = item[:5]
            hib = item[5] if len(item) > 5 else True
            vals = [x for x in car if x.get(key) is not None]
            if len(vals) < 3 or o.get(key) is None:
                continue
            hi = max(vals, key=lambda x: x[key])
            lo = min(vals, key=lambda x: x[key])
            if o["owner_id"] == hi["owner_id"]:
                out.append((best if hib else worst, _sl_val(o[key], kind), sub))
            elif o["owner_id"] == lo["owner_id"]:
                out.append((worst if hib else best, _sl_val(o[key], kind), sub))
        return out

    cards = []
    for o in sorted(car, key=lambda o: o["owner_name"]):
        c26 = cur_by.get(o["owner_id"], {})
        pos = {p: o.get(f"pos_{p}_index") for p in ("QB", "RB", "WR", "TE")}
        strong = max(pos, key=lambda p: pos[p] or 0)
        weak = min(pos, key=lambda p: pos[p] or 999)
        tiles = "".join([
            stat_card("Luck", fmt_signed(o["luck"], 1), f'{o["wins"]} W vs {o["expected_wins"]:.1f} expected'),
            stat_card("Lineup IQ", _sl_val(o["lineup_iq"], "num1"), f'{_sl_val(o["bench_left_pg"], "num1")} bench pts left/g'),
            stat_card("Vs projection", fmt_signed(o["pop_pg"], 1), "points per game"),
            stat_card("Underdog record", rec(o, "dog_w", "dog_l"), f'favorite {rec(o, "fav_w", "fav_l")}'),
            stat_card("Volatility", _sl_val(o["volatility_sd"], "num1"), f'boom {_sl_val(o["boom_rate"], "pct")} · bust {_sl_val(o["bust_rate"], "pct")}'),
            stat_card("Playoff Δ", fmt_signed(o.get("playoff_index_delta"), 1), "playoff vs regular-season index"),
        ])
        sup = superlatives(o)
        sup_html = ("".join(f'<li><strong>{e(t)}</strong> <span class="muted">({v}, {e(sb)})</span></li>' for t, v, sb in sup)
                    if sup else '<li class="muted">No league-best or league-worst marks among the active owners.</li>')
        line26 = ""
        if c26:
            line26 = (f'<p class="small"><strong>{cur}:</strong> {record_str(c26["wins"], c26["losses"], c26["ties"])} vs {c26["expected_wins"]:.1f} expected '
                      f'(luck {fmt_signed(c26["luck"], 1)}), Lineup IQ {_sl_val(c26["lineup_iq"], "num1")}, '
                      f'{fmt_signed(c26["pop_pg"], 1)} pts/g vs projection, {c26["lineup_cost_losses"]} lineup-cost loss{"es" if c26["lineup_cost_losses"] != 1 else ""}.</p>')
        body = (f'<div class="strip sl-tiles">{tiles}</div>'
                f'<p class="small"><strong>Positional DNA:</strong> best at {strong} ({pos[strong]:.0f}), thinnest at {weak} ({pos[weak]:.0f}). '
                f'<strong>Kryptonite:</strong> {e(o["kryptonite"])} ({e(o["kryptonite_record"])}). <strong>Favorite victim:</strong> {e(o["favorite_victim"])} ({e(o["favorite_victim_record"])}).</p>'
                f'{line26}<ul class="sl-sup">{sup_html}</ul>')
        cards.append(f'<div id="owner-{owner_slug(d, o["owner_id"])}" class="sl-card">' + card(olink(o), body, f'{o["seasons"]} seasons · {record_str(o["wins"], o["losses"], o["ties"])} career') + "</div>")

    # league hall
    def game_rows(items, cols):
        out = []
        for g in items:
            out.append(f'<tr><td class="num">{season_link(root, g["season"])}</td><td class="num">{g["week"]}</td><td>{e(g["owner"])}</td><td>{e(g["opponent"])}</td>'
                       + "".join(f'<td class="num">{c(g)}</td>' for c in cols) + "</tr>")
        return out
    ups = card("Biggest upsets", table([("Season", "num"), ("Wk", "num"), ("Winner", "text"), ("Over", "text"), ("Win prob", "num"), ("Score", "text")],
                                       game_rows(a["biggest_upsets"], [lambda g: f'{g["win_prob"] * 100:.0f}%', lambda g: f'{fmt_pts(g["score"])}–{fmt_pts(g["opp_score"])}'])),
               f"Regular-season wins with the lowest pre-game win probability, {lineup_span}.", flush=True)
    ben = card("Most points left on the bench", table([("Season", "num"), ("Wk", "num"), ("Owner", "text"), ("Vs", "text"), ("Left", "num"), ("Result", "text")],
                                                     game_rows(a["most_bench_points_left"], [lambda g: fmt_pts(g["bench_left"]),
                                                                                             lambda g: ("W " if g["score"] > g["opp_score"] else "L ") + f'{fmt_pts(g["score"])}–{fmt_pts(g["opp_score"])}'])),
               f"Best possible lineup minus the lineup started, regular season, {lineup_span}.", flush=True)

    # rivalry + split extremes from the intra-owner file
    extremes = ""
    if d.intra:
        rv = [r for r in d.intra["rivalries"] if r["games"] >= 10]
        def rlist(items, val):
            return "<ol class='small sl-sup'>" + "".join(
                f'<li><strong>{owner_link(d, root, r["owner_id"])}</strong> vs {owner_link(d, root, r["opp_owner_id"])}: {val(r)}</li>' for r in items) + "</ol>"
        up = sorted(rv, key=lambda r: -r["plays_up"])[:5]
        iq = sorted((r for r in rv if (r.get("lineup_games") or 0) >= 6 and r.get("lineup_iq") is not None), key=lambda r: r["lineup_iq"])[:5]
        lucky = sorted(rv, key=lambda r: -r["luck"])[:5]
        spl = {(x["owner_id"], x["split"]): x for x in d.intra["splits"] if x["scope"] == "career"}
        swing = []
        for o in by_scope["career"]:
            aw, al = spl.get((o["owner_id"], "After a win")), spl.get((o["owner_id"], "After a loss"))
            f1, f2 = spl.get((o["owner_id"], "First half of the season")), spl.get((o["owner_id"], "Second half of the season"))
            if aw and al and aw["games"] and al["games"]:
                swing.append((o, aw["win_pct"] - al["win_pct"], aw, al, f2["win_pct"] - f1["win_pct"], f1, f2))
        bounce = sorted(swing, key=lambda x: x[1])[:5]
        late = sorted(swing, key=lambda x: -x[4])[:5]
        extremes = f"""<p class="small muted">Regular season, 2007–{cur}, today's owners, pairs with 10+ meetings. Per-owner detail is on each owner's page, Stat Lab tab.</p>
<div class="grid md-3">
{card("Plays up for this one", rlist(up, lambda r: f'{fmt_signed(r["plays_up"], 1)} index vs own average ({record_str(r["wins"], r["losses"], r["ties"])})'), "Weekly index in these games minus the owner's own season average.")}
{card("Worst lineups in a matchup", rlist(iq, lambda r: f'Lineup IQ {r["lineup_iq"]:.1f} in {r["lineup_games"]} games'), "Lowest Lineup IQ against one opponent, 2019 on, 6+ games.")}
{card("Luckiest matchups", rlist(lucky, lambda r: f'{fmt_signed(r["luck"], 2)} wins of luck ({record_str(r["wins"], r["losses"], r["ties"])})'), "Wins minus all-play expected wins, in these games only.")}
{card("Best bounce-back", "<ol class='small sl-sup'>" + "".join(f'<li><strong>{owner_link(d, root, o["owner_id"])}</strong>: {fmt_pct(al["win_pct"])} after a loss, {fmt_pct(aw["win_pct"])} after a win</li>' for o, _, aw, al, *_ in bounce) + "</ol>", "Win percentage the week after a loss vs the week after a win, career.")}
{card("Second-half risers", "<ol class='small sl-sup'>" + "".join(f'<li><strong>{owner_link(d, root, o["owner_id"])}</strong>: {fmt_pct(f1["win_pct"])} first half, {fmt_pct(f2["win_pct"])} second half</li>' for o, _, _, _, _, f1, f2 in late) + "</ol>", "Win percentage by half of the regular season, career.")}
</div>"""
    cal = a["win_prob_model"]["calibration"]
    cal_rows = [f'<tr><td>{e(c["bucket"])}</td><td class="num">{c["games"]}</td><td class="num">{c["mean_win_prob"] * 100:.0f}%</td><td class="num">{c["actual_win_rate"] * 100:.0f}%</td></tr>' for c in cal]
    method = card("Does the win-probability model work?", table([("Win prob", "text"), ("Games", "num"), ("Predicted", "num"), ("Actual", "num")], cal_rows, sortable=False),
                  f'Fitted on {a["win_prob_model"]["fit_games"]} regular-season team-games, {lineup_span}. Teams given about 25% won about 25% of the time.', flush=True)

    defs = card('Definitions', ('<ul class="small sl-defs">'
      '<li><strong>All-play:</strong> each week every team plays every other team. Expected wins add up the share of the league a team outscored each week.</li>'
      '<li><strong>Median record:</strong> a win for beating more than half the league that week.</li>'
      '<li><strong>Weekly score index:</strong> score ÷ that week’s league average × 100, so 2007’s giant scoring scale compares fairly.</li>'
      '<li><strong>Best possible lineup:</strong> solved exactly from the full roster that week (IR excluded) under that season’s lineup rules.</li>'
      '<li><strong>Win probability:</strong> 1 ÷ (1 + e<sup>−b × gap</sup>), where gap is the difference between the two lineups’ ESPN projections as set.</li>'
      '<li><strong>Positional DNA:</strong> 100 = league average; flex points count at the player’s real position.</li>'
      '<li><strong>Pickups vs drafted:</strong> by the latest draft, waiver or free-agent move bringing the player to that team; anything else counts as a trade.</li>'
      '</ul>'))
    boards = tabs('sl', [('sl-career', 'Career', scope_panel('career')), ('sl-current', str(cur), scope_panel('2026'))])
    scouting = f"""<p class="small muted">Superlatives compare the 12 active owners on career numbers.</p><div class="grid md-2">{''.join(cards)}</div>"""
    panels = [("leaderboards", "Leaderboards", boards), ("scouting", "Scouting cards", scouting)]
    if extremes:
        panels.append(("rivalries", "Rivalries", extremes))
    panels += [("hall", "Upsets and bench disasters", f'<div class="grid md-2">{ups}{ben}</div>'),
               ("method", "Method", f'<div class="grid md-2">{method}{defs}</div>')]
    note = how_to_read(f"Luck, consistency and close-game stats use every season since 2007. Lineup IQ, projections, win probability and positional DNA use {lineup_span}: "
                       "before 2018 ESPN kept no weekly bench points or projections, and in 2018 it re-scored player points. "
                       "2023 Week 1 had no ESPN projections, so it's left out of the projection stats.")
    body = f"""<div class="page-head"><div class="kicker">Next Gen</div><h1>The Stat Lab</h1>
<p class="lede">Ignore the standings for a minute. Who's been lucky, who sets bad lineups, who wins when ESPN says they shouldn't, and where each team gets its points.
Covers the 12 active owners: career figures from the archive, plus {cur}{f' through Week {wk}' if wk else ' so far'}.</p></div>
{note}
{tabs('statlab', panels)}"""
    site.write("stat-lab/index.html", "Stat Lab", body, active="Stat Lab", crumbs=[("Stat Lab", None)],
               description="D.J.U.A.C. advanced stats: luck, Lineup IQ, win probability, positional DNA and scouting cards for every active owner.")


STORY_CATEGORY_LABELS = {
    "championship_drought": "Championship droughts", "dynasty": "Dynasties", "repeat_champion": "Repeat champions",
    "repeat_finalist": "Bridesmaids", "title_game_rematch": "Title-game rematches", "playoff_rivalry": "Playoff rivalries",
    "lopsided_series": "Lopsided series", "top_seed_fate": "Top-seed fate", "underdog_champion": "Underdog champions",
    "playoff_collapse": "Playoff collapses", "redemption": "Redemption arcs", "dominant_season": "Dominant seasons",
    "streak": "Streaks", "trade_partnership": "Trade partnerships", "trade_activity": "Trade activity",
    "draft_loyalty": "Draft loyalty", "membership": "Membership", "franchise_lineage": "Franchise lineage",
    "first_titles": "First titles", "schedule_luck": "Schedule luck", "regular_season_byes": "Regular-season byes",
    "perennial_contender": "Perennial contenders", "playoff_performance": "Playoff performances", "trade_saga": "Trade sagas",
    "big_bids": "Biggest bids", "draft_hits": "Draft hits", "scoring": "Scoring",
    "season_pattern": "Same story every season", "namesakes": "Namesakes",
}
STATUS_KIND = {"Active": "primary", "Developing": "accent", "Dormant": "secondary", "Resolved": "outline", "Historical": "outline"}


def story_card(d: Data, root: str, st: dict, compact=False, show_category=True) -> str:
    owners = ", ".join(owner_link(d, root, oid) for oid in st.get("participating_owner_ids") or [])
    seasons = st.get("relevant_seasons") or []
    span = (f"{min(seasons)}–{max(seasons)}" if len(seasons) > 1 else str(seasons[0])) if seasons else ""
    category = STORY_CATEGORY_LABELS.get(st["category"], st["category"].replace("_", " ").title())
    meta = " · ".join(e(x) for x in (category if show_category else "", span) if x)
    head = f'<div class="story-meta">{badge(st["status"], STATUS_KIND.get(st["status"], "outline"))}<span class="meta">{meta}</span></div>'
    body = f'{head}<p style="margin:.5rem 0">{e(st["description"])}</p>'
    if owners:
        body += f'<p class="small muted" style="margin:.25rem 0">Owners: {owners}</p>'
    if not compact:
        events = [ev for ev in st.get("supporting_events") or [] if ev.get("description")][:6]
        if events:
            body += f'<details class="fold evidence"><summary>The evidence ({len(events)})</summary><ul class="small">' + "".join(
                f'<li><a href="{root}seasons/{ev["season"]}/index.html">{ev["season"]}</a>{" wk " + str(ev["week"]) if ev.get("week") else ""}: {e(ev["description"])}</li>'
                for ev in events) + "</ul></details>"
        if st.get("potential_future_developments"):
            body += f'<p class="small muted" style="margin:.5rem 0 0"><strong>What to watch:</strong> {e(st["potential_future_developments"])}</p>'
    return f'<div id="{slug(st["storyline_id"])}">' + card(e(st["title"]), body) + "</div>"


def page_storylines(site: Site):
    d = site.d
    root = "../"
    order = ["Active", "Developing", "Dormant", "Resolved", "Historical"]
    cats = []
    for st in d.storylines:
        if st["category"] not in cats:
            cats.append(st["category"])
    counts = {k: sum(1 for x in d.storylines if x["status"] == k) for k in order}
    filters = ('<nav class="toc" aria-label="Filter storylines by status">'
               + '<button type="button" class="badge badge-primary" data-story-filter="all" aria-pressed="true">All ' + str(len(d.storylines)) + '</button>'
               + "".join(f'<button type="button" class="badge badge-outline" data-story-filter="{k}" aria-pressed="false">{k} {n}</button>' for k, n in counts.items() if n)
               + "</nav>")
    sections = []
    for cat in cats:
        items = sorted((x for x in d.storylines if x["category"] == cat), key=lambda x: (order.index(x["status"]) if x["status"] in order else 9, x["title"]))
        cards = "".join(f'<div data-story-status="{e(x["status"])}">{story_card(d, root, x, show_category=False)}</div>' for x in items)
        sections.append(f'<section data-story-section class="section" id="cat-{slug(cat)}"><h2>{e(STORY_CATEGORY_LABELS.get(cat, cat.replace("_", " ").title()))}</h2>'
                        f'<div class="grid md-2">{cards}</div></section>')
    script = """<script>
document.querySelectorAll('[data-story-filter]').forEach(function(b){b.addEventListener('click',function(){
 var f=b.getAttribute('data-story-filter');
 document.querySelectorAll('[data-story-filter]').forEach(function(x){x.className='badge '+(x===b?'badge-primary':'badge-outline');x.setAttribute('aria-pressed',x===b);});
 document.querySelectorAll('[data-story-status]').forEach(function(c){c.hidden=!(f==='all'||c.getAttribute('data-story-status')===f);});
 document.querySelectorAll('[data-story-section]').forEach(function(s){s.hidden=!s.querySelector('[data-story-status]:not([hidden])');});
});});
</script>"""
    body = f"""<div class="page-head"><div class="kicker">Registry</div><h1>Storylines</h1>
<p class="lede">{len(d.storylines)} storylines found in {d.meta['first_season']}–{d.meta['last_season']}: droughts, dynasties, rivalries, collapses and comebacks.
Status is as of the end of {d.meta['last_season']}.</p></div>
{how_to_read("Each storyline is built from the data and lists its supporting games. <strong>Active</strong> storylines involve current owners and are still open. <strong>Developing</strong> ones involve newer owners. "
             "<strong>Dormant</strong>, <strong>Resolved</strong> and <strong>Historical</strong> are closed or paused. Written features come after the next season.")}
{filters}{''.join(sections)}{script}"""
    site.write("storylines/index.html", "Storylines", body, active="Storylines", crumbs=[("Storylines", None)],
               description="D.J.U.A.C. storyline registry: droughts, dynasties, rivalries, collapses and comebacks.")


def page_h2h(site: Site):
    d = site.d
    root = "../"
    owners = sorted(d.owners, key=lambda o: (-o["seasons_played"], o["name"]))
    core = {o["owner_id"] for o in owners if o["seasons_played"] >= 4}
    cell = {(h["owner_id"], h["opp_owner_id"]): h for h in d.h2h}
    def occ(oid):
        return "" if oid in core else " occasional"
    head = "".join(f'<th scope="col" class="{occ(o["owner_id"]).strip()}"><a href="{root}owners/{owner_slug(d, o["owner_id"])}/index.html">{e(o["name"])}</a></th>' for o in owners)
    rows = []
    for a in owners:
        tds = []
        for b in owners:
            cls = occ(b["owner_id"]).strip()
            if a["owner_id"] == b["owner_id"]:
                tds.append(f'<td class="self {cls}" aria-label="Same owner">—</td>'); continue
            h = cell.get((a["owner_id"], b["owner_id"]))
            if not h:
                tds.append(f'<td class="{cls}"><span class="muted">·</span></td>'); continue
            w, l, t = h["reg_w"] + h["playoff_w"], h["reg_l"] + h["playoff_l"], h["reg_t"]
            pct = (w + 0.5 * t) / max(w + l + t, 1)
            tone = "pos" if pct > 0.5 else ("neg" if pct < 0.5 else "")
            weight = min(abs(pct - 0.5) * 1.1, 0.45) + 0.06
            style = f' style="--w:{weight:.2f}"' if tone else ""
            tds.append(f'<td class="{tone} {cls}"{style} title="{e(a["name"])} vs {e(b["name"])}: {w}–{l}{"–" + str(t) if t else ""} ({h["games"]} games)">{record_str(w, l, t)}</td>')
        rows.append(f'<tr class="{occ(a["owner_id"]).strip()}"><th scope="row" class="sticky-col">{owner_link(d, root, a["owner_id"])}</th>{"".join(tds)}</tr>')
    body = f"""<div class="page-head"><div class="kicker">Rivalries</div><h1>Head-to-Head Matrix</h1>
<p class="lede">Each cell is the row owner's record against the column owner: regular season plus winners-bracket games (consolation excluded).
Green = winning record, red = losing record; darker = more lopsided.</p></div>
<p><label class="switch"><input type="checkbox" id="core-toggle"> Show owners with fewer than 4 seasons</label></p>
<div class="table-wrap"><table class="matrix core-only"><thead><tr><th scope="col" class="sticky-col">Owner</th>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p class="small muted" style="margin-top:.75rem">Full head-to-head detail (points for and against, last meeting) is on each owner's page.</p>"""
    site.write("head-to-head/index.html", "Head-to-Head", body, active="Head-to-Head", crumbs=[("Head-to-Head", None)])


def issue_headline(i: dict) -> str:
    """The issue title without its "Week N:" prefix, which every page already shows beside it."""
    return re.sub(rf"^Week {i['week']}:\s*", "", i["title"])


NL_REFERENCE = re.compile(r"results|standings|bracket|at a glance|the slate", re.I)


# Issues before this one keep the layout they were published in, so the archive shows how The Ledger evolved.
# Their styles are the .nl-classic block in style.css.
STRUCTURED_FROM = (2026, 16)


def structure_issue(body: str) -> tuple[str, str, str]:
    """Give an issue's flat HTML a structure at build time, so the weekly content files stay as they are.

    Returns (lede, contents nav, article). Each heading, with the kicker above it, opens its own section with an
    anchor. A kicker with no heading of its own ("Quick hits") becomes the heading. Results, standings, brackets
    and the slate are listed apart from the stories. The closing source note is folded."""
    lede = ""
    m = re.match(r'\s*<p class="lede">(.*?)</p>', body, re.S)
    if m:
        lede, body = re.sub(r"^Week \d+\.\s*", "", m.group(1)), body[m.end():]
    body = re.sub(r"<table.*?</table>", lambda t: f'<div class="table-wrap">{t.group(0)}</div>', body, flags=re.S)
    body = re.sub(r'<p class="nl-foot">(.*?)</p>',
                  r'<details class="fold note nl-foot"><summary>Sources and method</summary><p>\1</p></details>', body, flags=re.S)
    parts = [p for p in re.split(r'(?=<div class="kicker">|<h2>)', body) if p.strip()]
    sections, links, used, kicker = [], {"story": [], "ref": []}, set(), ""
    for part in parts:
        k = re.match(r'<div class="kicker">(.*?)</div>\s*(.*)', part, re.S)
        h = re.match(r"<h2>(.*?)</h2>\s*(.*)", part, re.S)
        if k and not k.group(2).strip():
            kicker = k.group(1); continue
        if not (k or h):
            sections.append(part); continue
        title, rest = (k or h).groups()
        base = hid = slug(html.unescape(re.sub(r"<[^>]+>", "", title))) or "section"
        n = 2
        while hid in used:
            hid = f"{base}-{n}"; n += 1
        used.add(hid)
        ref = bool(NL_REFERENCE.search(title))
        cls = "nl-section" + (" nl-ref" if ref else "") + (" nl-hits" if title == "Quick hits" else "")
        links["ref" if ref else "story"].append(f'<li><a href="#{hid}">{title}</a></li>')
        sections.append(f'<section class="{cls}" aria-labelledby="{hid}">' + (f'<div class="kicker">{kicker}</div>' if kicker else "")
                        + f'<h2 id="{hid}">{title}</h2>{rest}</section>')
        kicker = ""
    nav = "".join(f'<div class="nl-toc-{key}"><h2>{label}</h2><ul>{"".join(links[key])}</ul></div>'
                  for key, label in (("story", "In this issue"), ("ref", "Scores and slate")) if links[key])
    return lede, f'<nav class="nl-toc" aria-label="In this issue">{nav}</nav>', "".join(sections)


def page_newsletter_index(site: Site):
    issues = site.d.issues
    if issues:
        def item(i, cls, tag):
            return (f'<li class="{cls}"><a href="{e(i["slug"])}/index.html"><span class="meta">Week {i["week"]} · {e(i["date_label"])}</span>'
                    f'<{tag}>{e(issue_headline(i))}</{tag}><p>{e(i["summary"])}</p></a></li>')
        listing = '<ul class="issues">' + "".join(item(i, "issue is-latest" if n == 0 else "issue", "h2") for n, i in enumerate(issues)) + "</ul>"
    else:
        listing = placeholder("The first issue")
    body = f"""<div class="page-head"><div class="kicker">The Ledger</div><h1>The weekly newsletter</h1>
<p class="lede">Every week of the current season, newest first. Results, streaks, records and the occasional lineup crime.</p></div>
{listing}"""
    site.write("newsletter/index.html", "Newsletter", body, active="Newsletter", crumbs=[("Newsletter", None)],
               description="The Ledger's weekly D.J.U.A.C. newsletter archive.")


def page_newsletter_issue_classic(site: Site, i: dict, newer, older):
    """The original single-column issue page (2026 Weeks 11 to 15)."""
    nav = ""
    if older:
        nav += f'<a href="../{e(older["slug"])}/index.html">← Week {older["week"]}</a>'
    nav += '<a href="../index.html">All issues</a>'
    if newer:
        nav += f'<a href="../{e(newer["slug"])}/index.html">Week {newer["week"]} →</a>'
    body = f"""<div class="nl-classic"><div class="page-head"><div class="kicker">The Ledger · Week {i["week"]} · {e(i["date_label"])}</div><h1>{e(i["title"])}</h1></div>
<article>{i["body"]}</article>
<p class="small" style="display:flex;gap:1.5rem;margin-top:1.5rem">{nav}</p></div>"""
    site.write(f"newsletter/{i['slug']}/index.html", f"Week {i['week']}: {i['title']}", body, active="Newsletter",
               crumbs=[("Newsletter", "newsletter/index.html"), (f"Week {i['week']}", None)], description=i["summary"])


def page_newsletter_issue(site: Site, i: dict, newer, older):
    if (i["season"], i["week"]) < STRUCTURED_FROM:
        return page_newsletter_issue_classic(site, i, newer, older)
    def link(x, label):
        return (f'<a href="../{e(x["slug"])}/index.html"><span class="meta">{label}</span>{e(issue_headline(x))}</a>' if x else "<span></span>")
    pager = (f'<nav class="pager pager-issues" aria-label="Issues">{link(older, "← Week " + str(older["week"]) if older else "")}'
             f'{link(newer, "Week " + str(newer["week"]) + " →" if newer else "")}</nav>')
    lede, toc, article = structure_issue(i["body"])
    body = f"""<div class="page-head nl-head"><div class="kicker">The Ledger · Week {i["week"]} · {e(i["date_label"])}</div><h1>{e(issue_headline(i))}</h1>
{f'<p class="lede">{lede}</p>' if lede else ""}</div>
<div class="nl-layout">{toc}<article class="prose nl">{article}</article></div>
{pager}"""
    site.write(f"newsletter/{i['slug']}/index.html", f"Week {i['week']}: {issue_headline(i)}", body, active="Newsletter",
               crumbs=[("Newsletter", "newsletter/index.html"), (f"Week {i['week']}", None)], description=i["summary"])


def motw_log_html(site: Site, root: str) -> str:
    """Matchup of the Week log (content/motw.json), linked to each week's newsletter issue."""
    mp = site.d.content_dir / "motw.json"
    if not mp.exists():
        return ""
    log = json.loads(mp.read_text(encoding="utf-8"))
    yr = site.d.current["season"] if site.d.current else site.d.meta["last_season"] + 1
    rows = []
    for r in log:
        wk = r["week"]
        slug_ = f"{yr}-week-{wk:02d}"
        link = f'<a href="{root}newsletter/{slug_}/index.html">{wk}</a>' if (site.d.content_dir / "newsletter" / f"{slug_}.html").exists() else str(wk)
        res = r.get("result")
        if res:
            hi, lo = sorted([(res["home"], res["home_score"]), (res["away"], res["away_score"])], key=lambda x: -x[1])
            outcome = f'{e(hi[0])} {fmt_num(hi[1])}, {e(lo[0])} {fmt_num(lo[1])}'
        else:
            outcome = "Not played yet"
        a, b = r["pick"]
        rows.append(f'<tr><td class="num" data-v="{wk}">{link}</td><td>{e(a)} v. {e(b)}</td>'
                    f'<td class="num">{r["score"]["total"]:.1f}</td><td>{outcome}</td>'
                    f'<td>{e(r["also_considered"]["pair"][0])} v. {e(r["also_considered"]["pair"][1])}</td></tr>')
    return table([("Week", "num"), ("Pick", "text"), ("Score", "num"), ("Result", "text"), ("Also considered", "text")], rows,
                 caption="Each week's pick, scored out of 100 on stakes, team quality, series history, streaks and projection gap. Weeks 1 to 10 were scored after the fact from the same ESPN data and the same formula; series history counts meetings through 2025.")


def page_this_season(site: Site):
    d = site.d
    if d.current:
        # The season page is the home of the season in progress; keep the old address working.
        target = f'../seasons/{d.current["season"]}/index.html'
        body = (f'<meta http-equiv="refresh" content="0; url={target}"><div class="page-head"><h1>The season so far</h1>'
                f'<p class="lede">This page has moved to <a href="{target}">the {d.current["season"]} season page</a>.</p></div>')
        site.write("this-season/index.html", "The Season So Far", body, active="This Season", crumbs=[("This Season", None)])
        return
    story = d.content("this-season.md")
    motw = motw_log_html(site, "../")
    if motw:
        motw = '<section class="section"><h2>Matchup of the Week log</h2>' + motw + "</section>"
    body = f"""<div class="page-head"><div class="kicker">The season so far</div><h1>The current season</h1>
<p class="lede">The Ledger's running account of the season in progress. Rewritten every Wednesday.</p></div>
<div class="prose nl" style="max-width:52rem">{story or placeholder("The season so far")}</div>
{motw}"""
    site.write("this-season/index.html", "The Season So Far", body, active="This Season", crumbs=[("This Season", None)],
               description="The Ledger's running account of the season in progress.")


def page_current_season(site: Site):
    """The season in progress: same shape as an archive season page, rebuilt every week from current_season.json."""
    d = site.d
    cur = d.current
    yr = cur["season"]
    root = "../../"
    teams = {t["owner_id"]: t["team_name"] for t in cur["teams"]}
    games = []
    for g in cur["games"]:
        gg = dict(g)
        gg["home"] = {**g["home"], "team_name": teams[g["home"]["owner_id"]], "adjustment": 0}
        gg["away"] = {**g["away"], "team_name": teams[g["away"]["owner_id"]], "adjustment": 0}
        games.append(gg)
    wk = cur["through_week"]
    issues = {i["week"]: i for i in getattr(d, "issues", []) if i.get("season") == yr}

    # standings
    rows = []
    for i, r in enumerate(cur["standings"], 1):
        seed = r["espn_seed"] or i
        b = badge("Bye line", "bye", "Seeds 1–4 earned first-round byes in 2023–2025") if seed <= 4 else ""
        rows.append(f'<tr><td class="num">{seed}</td><td>{owner_link(d, root, r["owner_id"], teams[r["owner_id"]])}</td>'
                    f'<td class="num" data-v="{r["wins"] + 0.5 * r["ties"]}">{record_str(r["wins"], r["losses"], r["ties"])}</td>'
                    f'<td class="num">{fmt_pts(r["points_for"])}</td><td class="num">{fmt_pts(r["points_against"])}</td>'
                    f'<td class="num" data-v="{(1 if r["streak"][:1] == "W" else -1) * int(r["streak"][1:] or 0)}">{e(r["streak"])}</td>'
                    f'<td><div class="badges">{b}</div></td></tr>')
    seed_note = "ESPN's seeds" if cur["standings"][0]["espn_seed"] else "Ranked by win percentage, then points for"
    standings = table([("Seed", "num"), ("Owner / team", "text"), ("W–L", "num"), ("PF", "num"), ("PA", "num"), ("Streak", "num"), ("", "none")],
                      rows, caption=f"After week {wk} of {cur['regular_season_weeks']}. {seed_note}. Seeds 1–4 earned first-round byes in each of the last three seasons.")

    # the race: rank after every week
    weeks = sorted(int(w) for w in cur["standings_by_week"])
    pos = {w: {r["owner_id"]: (r["espn_seed"] or r["calc_rank"]) for r in cur["standings_by_week"][str(w)]} for w in weeks}
    race_rows = []
    for r in cur["standings"]:
        oid = r["owner_id"]
        cells = "".join(f'<td class="num{" top" if pos[w][oid] <= 4 else ""}">{pos[w][oid]}</td>' for w in weeks)
        race_rows.append(f'<tr><td>{owner_link(d, root, oid)}</td>{cells}</tr>')
    race = table([("Owner", "text")] + [(f"Wk {w}", "num") for w in weeks], race_rows, cls="compact",
                 caption="Position after each week. Weeks where ESPN's seeds were captured use them; the rest rank by win percentage, then points for.")

    # weekly results, newest first, each linked to its newsletter issue when there is one
    rw = defaultdict(list)
    for g in games:
        rw[g["week"]].append(g)
    def week_title(w):
        nxt = issues.get(w + 1)
        link = f' <a class="small" href="{root}newsletter/{e(nxt["slug"])}/index.html">The Ledger →</a>' if nxt else ""
        return f"Week {w}{link}"
    weekly = '<div class="weeks">' + "".join(card(week_title(w), "".join(game_line(d, root, g) for g in rw[w]), flush=True) for w in sorted(rw, reverse=True)) + "</div>"

    # top performances
    perf = [(g[a], g[b], g) for g in games for a, b in (("home", "away"), ("away", "home"))]
    def prow(side, opp, g):
        res = "W" if g["winner_owner_id"] == side["owner_id"] else ("T" if g["tie"] else "L")
        return (f'<tr><td>{owner_link(d, root, side["owner_id"], side["team_name"])}</td><td class="num">{g["week"]}</td>'
                f'<td class="num">{fmt_pts(side["score"])}</td><td>{res} vs {e(d.name(opp["owner_id"]))}</td></tr>')
    hi = sorted(perf, key=lambda x: -x[0]["score"])[:25]
    lo = sorted(perf, key=lambda x: x[0]["score"])[:25]
    margin_rows = []
    for g in sorted(games, key=lambda g: -g["margin"])[:25]:
        w = g["home"] if g["winner_owner_id"] == g["home"]["owner_id"] else g["away"]
        l = g["away"] if w is g["home"] else g["home"]
        margin_rows.append(f'<tr><td>{owner_link(d, root, w["owner_id"], w["team_name"])}</td><td class="num">{g["week"]}</td>'
                           f'<td class="num">{fmt_pts(g["margin"])}</td><td>{fmt_pts(w["score"])}–{fmt_pts(l["score"])} vs {e(d.name(l["owner_id"]))}</td></tr>')
    player_rows = [f'<tr><td>{e(p["player"])} <span class="muted small">{e(p["position"])}</span></td><td>{owner_link(d, root, p["owner_id"])}</td>'
                   f'<td class="num">{p["week"]}</td><td class="num">{fmt_pts(p["points"])}</td></tr>' for p in cur["top_player_performances"]]
    hdr = [("Owner / team", "none"), ("Week", "none"), ("Points", "none"), ("Result", "none")]
    top = ('<div class="grid lg-2">'
           + card("Highest scores", expandable(hdr, [prow(*x) for x in hi]), "Team scores", flush=True)
           + card("Lowest scores", expandable(hdr, [prow(*x) for x in lo]), "Team scores", flush=True)
           + card("Biggest blowouts", expandable([("Winner", "none"), ("Week", "none"), ("Margin", "none"), ("Score", "none")], margin_rows), "Winning margin", flush=True)
           + card("Best individual games", expandable([("Player", "none"), ("Owner", "none"), ("Week", "none"), ("Points", "none")], player_rows), "Points scored in a starting slot", flush=True)
           + "</div>")

    panels = [("standings", "Standings", standings), ("race", "The race", race), ("results", "Weekly results", weekly),
              ("top", "Top performances", top)]
    trows = []
    for t in cur["trades"]:
        a, b = t["teams"]
        trows.append(f'<tr><td class="num">{t["scoring_period"]}</td><td>{owner_link(d, root, a["owner_id"])}<div class="small muted">gets {e(", ".join(a["received"]))}</div></td>'
                     f'<td>{owner_link(d, root, b["owner_id"])}<div class="small muted">gets {e(", ".join(b["received"]))}</div></td></tr>')
    panels.append(("trades", f"Trades ({len(trows)})", table([("Week", "num"), ("Team A", "text"), ("Team B", "text")], trows,
                                                             caption="Trades ESPN has processed. Week = the first week the players count for their new team.")
                   if trows else "<p>No trades processed yet this season.</p>"))
    motw = motw_log_html(site, root)
    if motw:
        panels.append(("motw", "Matchup of the Week", motw))

    leader = cur["standings"][0]
    most = max(cur["standings"], key=lambda r: r["points_for"])
    story = d.content("this-season.md")
    if story:  # the story is written with links relative to a one-level page; this page sits two levels down
        story = story.replace('href="../', f'href="{root}')
    latest = d.issues[0] if getattr(d, "issues", None) else None
    facts = "".join([
        stat_card("No. 1 seed" if leader["espn_seed"] == 1 else "Leader", owner_link(d, root, leader["owner_id"]),
                  f'{record_str(leader["wins"], leader["losses"], leader["ties"])} after week {wk} of {cur["regular_season_weeks"]}'),
        stat_card("Most points", owner_link(d, root, most["owner_id"]), fmt_pts(most["points_for"])),
    ] + ([stat_card("Latest Ledger", f'<a href="{root}newsletter/{e(latest["slug"])}/index.html">Week {latest["week"]}</a>', e(issue_headline(latest)))] if latest else []))
    pager = ('<nav class="pager" aria-label="Season navigation">'
             + (f'<a href="../{max(d.season)}/index.html">← {max(d.season)}</a>' if d.season else "<span></span>") + "<span></span></nav>")
    body = f"""
<div class="page-head"><div class="kicker">Season in progress · updated every Wednesday</div><h1>The {yr} Season</h1></div>
<div class="strip strip-3">{facts}</div>
<section class="section-sm" aria-labelledby="so-far"><h2 id="so-far">The season so far</h2>{story_html(story, 2) if story else placeholder('The ' + str(yr) + ' season story')}</section>
{tabs('season', panels)}
<p class="small muted" style="margin-top:1rem">Results, standings and player points come from ESPN as of week {wk}. The record book, leaderboards and career stats cover {d.meta['first_season']}–{d.meta['last_season']} and take in {yr} once its games are added to the archive.</p>
{pager}"""
    site.write(f"seasons/{yr}/index.html", f"{yr} Season", body, active="This Season",
               crumbs=[("Seasons", "seasons/index.html"), (str(yr), None)],
               description=f"D.J.U.A.C. {yr}, in progress: standings, every result, top performances and trades, updated weekly.")


def page_search(site: Site):
    body = """<div class="page-head search-page"><div class="kicker">Find anything</div><h1>Search</h1>
<p class="lede">Owners, season team names, seasons and every drafted player. Tip: press <kbd>Ctrl</kbd> <kbd>K</kbd> (or <kbd>⌘</kbd> <kbd>K</kbd>) on any page.</p>
<label class="sr-only" for="search-page-input">Search the archives</label>
<input class="input" id="search-page-input" type="search" role="combobox" aria-expanded="true" aria-controls="search-page-list" aria-autocomplete="list" placeholder="Try “Josh Book”, “Moosey”, “2016” or “McCaffrey”" autocomplete="off">
<ul class="cmdk-list" id="search-page-list" role="listbox" aria-label="Results"></ul>
<noscript><p>Search needs JavaScript. Browse <a href="../owners/index.html">owners</a> or <a href="../seasons/index.html">seasons</a> instead.</p></noscript></div>"""
    site.write("search/index.html", "Search", body, crumbs=[("Search", None)])



def page_lore(site: Site):
    d = site.d
    root = "../"
    seasons = sorted(d.season)
    tiles = []
    for yr in seasons:
        if yr == seasons[0]:
            tiles.append(f'<div class="tile"><div class="yr">{yr}</div><div class="nm">The first season</div><div class="by">No champion yet</div></div>')
            continue
        prev = yr - 1 if (yr - 1) in d.season else max(y for y in seasons if y < yr)
        ltr = d.letter(prev)
        tiles.append(f'<div class="tile"><div class="yr">{yr}</div><div class="nm">D.<span>{e(ltr)}</span>.U.A.C.</div>'
                     f'<div class="by">after {e(d.name(d.season[prev]["champion"]["owner_id"]))} won {prev}</div></div>')
    holder = d.name(d.season[seasons[-1]]["champion"]["owner_id"])
    tiles.append(f'<div class="tile next"><div class="yr">{d.current["season"] if d.current else "Next season"}</div><div class="nm">D.<span>{e(d.current_letter)}</span>.U.A.C.</div>'
                 f'<div class="by">{e(holder)} holds the Sword</div></div>')
    story = d.content("lore.md") or ""
    grid = '<div class="letter-grid" aria-label="The league name, season by season">' + "".join(tiles) + "</div>"
    marker = next((m for m in ("<h3>The Sword</h3>", "<h2>The Sword</h2>") if m in story), None)
    if marker:
        story = story.replace(marker, grid + marker, 1)
    else:
        story += grid
    body = f"""<div class="page-head"><div class="kicker">League lore</div><h1>The Sword, the Shitter and the Letter</h1>
<p class="lede">The traditions the box scores don't show, kept on file by The Ledger.</p></div>
<div class="prose">{story}</div>"""
    site.write("lore/index.html", "Lore", body, active="Lore", crumbs=[("Lore", None)],
               description="The D.J.U.A.C. letter, the Sword and the Golden Shitter.")

def page_about(site: Site):
    d = site.d
    rows = [f'<tr><td class="num">{season_link("../", c["season"])}</td><td class="num">{c["teams"]}</td>'
            f'<td class="num">{c["regular_season_games"]}</td><td class="num">{c["postseason_games"]}</td><td class="num">{c["draft_picks"]}</td>'
            f'<td>{quality_badge(c["player_points"])}</td>'
            f'<td>{badge(str(c["trade_count"]) + " trades", "verified") if c["trades"] == "Available" else badge("Not available", "unavailable")}</td></tr>'
            for c in d.coverage]
    notes = "".join(f"<li>{e(n)}</li>" for n in d.meta["notes"])
    last = d.meta["last_season"]
    body = f"""<div class="page-head"><div class="kicker">Methodology</div><h1>About the Archives</h1>
<p class="lede">How the record was built, what it covers and where ESPN left holes. The Ledger shows its work.</p></div>
<div class="stack prose">
<section><h2>Source</h2>
<p>Everything here comes from ESPN's own league history for the D.J.U.A.C. (ESPN Fantasy Football), {d.meta['first_season']}–{last}.
The data was extracted programmatically, stored unchanged, then normalized and cross-checked: computed regular-season records match ESPN's season records for all 195 team-seasons,
every championship-game winner matches ESPN's final rank 1, and every season's draft has teams × rounds picks.</p>
<p>Owners are tracked by a permanent owner ID tied to the displayed owner name, never by team name, so a single owner's history stays together through every rename.
The {d.meta['last_season'] + 1} season is in progress. Its <a href="{this_season_href(d, '../')}">season page</a> (standings, every result, top performances, trades and the running season story) and the <a href="../newsletter/index.html">weekly newsletter</a> update every Wednesday from ESPN. The record book, leaderboards and career stats cover {d.meta['first_season']}–{last} and take in {d.meta['last_season'] + 1} once its games are added to the archive.</p></section>
<section><h2>Method notes</h2><ul>{notes}</ul></section>
<section><h2>Definitions</h2><ul>
<li><strong>Regular-season stats</strong> exclude every postseason game.</li>
<li><strong>Playoff appearance</strong> means any winners-bracket entry. Nearly every team has qualified since 2012, so this is mostly ceremonial. <strong>First-round byes</strong> (a top seed that skipped the first winners-bracket round) are the meaningful measure.</li>
<li><strong>Playoff record</strong> counts winners-bracket games only. Consolation games are excluded.</li>
<li><strong>Scoring index</strong> = points per game ÷ that season's league points per game × 100 (100 = average). The <strong>weekly index</strong> compares a score to that week's league mean. Indexes make eras comparable.</li>
<li><strong>All-play record</strong>: each week a team "plays" every other team; wins = teams it outscored.</li>
<li><strong>Luck</strong> = actual regular-season wins − expected wins from the all-play win rate.</li>
<li><strong>Draft value (VOR)</strong> = a player's league-scored season total minus replacement level at his position. Replacement level is the (teams × starting slots + 1)th best player at the position that season, drafted or not. Flex slots are split RB 45% / WR 45% / TE 10%.</li>
<li><strong>Class index</strong> = an owner's total draft-class value in standard deviations against that season's other classes.</li>
</ul></section>
<section><h2>Known limitations</h2><ul>
<li><strong>Trades and transactions before 2018 are not available.</strong> ESPN no longer serves them for those seasons. 2018 onward, trades are derived from week-to-week roster movement, because ESPN's own trade records are incomplete.</li>
<li><strong>Weekly rosters before 2018 are partial.</strong> ESPN returns only season-end rosters for 2007–2017.</li>
<li><strong>Player points for 2018 were recomputed by ESPN.</strong> They don't reconcile with team scores, so 2018 draft values are flagged <em>ESPN rescored</em> and left out of draft records. Before 2017, ESPN's weekly lineups omit some starters, but the player points present are genuine. Team scores are authoritative everywhere.</li>
<li><strong>2007 used a much larger scoring scale</strong> (around 667 points per team-game, with punters and head coaches in the lineup). Use indexes, not raw points, to compare across eras.</li>
<li><strong>2008 had 11 teams</strong>, so some weeks included byes.</li>
<li><strong>2020 data notes:</strong> one team-week (Jesse Christman, week 6) has no starters in ESPN's data and scored 0. Weeks 11–12 include four −60 commissioner penalties. One changed a result: in week 11 Josh Book outscored Nate Hemby 143.5–109.5, and the penalty made it an 83.5–109.5 loss. The other three were losses either way.</li>
</ul></section>
<section><h2>Coverage by season</h2></section></div>
{table([("Season", "num"), ("Teams", "num"), ("Reg. games", "num"), ("Postseason", "num"), ("Draft picks", "num"), ("Player points", "none"), ("Trades", "none")], rows)}
<div class="stack prose section-sm">
<section><h2>What's public</h2>
<p>This site publishes league facts only: results, standings, drafts, trades, records and owners' displayed names. It contains no ESPN account identifiers, no raw ESPN data, and no predictions or strategic analysis.</p></section>
</div>"""
    site.write("about/index.html", "About & Methodology", body, active="About", crumbs=[("About", None)])


def page_404(site: Site):
    body = """<div class="page-head"><div class="kicker">404</div><h1>Page not found</h1>
<p class="lede">That page isn't in the archives. Try <a href="index.html">the home page</a> or <a href="search/index.html">search</a>.</p></div>"""
    site.write("404.html", "Not found", body)


# ---------------------------------------------------------------------------- search index & assets

def search_index(d: Data) -> list[dict]:
    idx = []
    for o in d.owners:
        c = d.career.get(o["owner_id"], {})
        idx.append({"t": "owner", "l": o["name"], "s": f'{o["first_season"]}–{o["last_season"]} · {c.get("titles", 0)} titles',
                    "u": f'owners/{owner_slug(d, o["owner_id"])}/index.html', "w": 4})
    for s in sorted(d.seasons, key=lambda s: -s["season"]):
        idx.append({"t": "season", "l": f'{s["season"]} season', "s": f'Champion: {d.name(s["champion"]["owner_id"])}',
                    "u": f'seasons/{s["season"]}/index.html', "k": str(s["season"]), "w": 3})
    if d.current:
        cur = d.current
        idx.append({"t": "season", "l": f'{cur["season"]} season', "s": f'In progress · week {cur["through_week"]}',
                    "u": f'seasons/{cur["season"]}/index.html', "k": f'{cur["season"]} this season current', "w": 4})
    seen = set()
    for s in d.seasons:
        for r in s["standings"]:
            key = (r["team_name"].lower(), r["owner_id"])
            years = [x["season"] for x in d.seasons for y in x["standings"] if y["owner_id"] == r["owner_id"] and y["team_name"].lower() == key[0]]
            if key in seen:
                continue
            seen.add(key)
            span = f"{min(years)}" if len(years) == 1 else f"{min(years)}–{max(years)}"
            idx.append({"t": "team", "l": r["team_name"], "s": f'{d.name(r["owner_id"])} · {span}',
                        "u": f'owners/{owner_slug(d, r["owner_id"])}/index.html', "w": 2})
    players = {}
    for yr, picks in d.draft.items():
        for p in picks:
            pid = p["player_id"] if p["player_id"] is not None else p["player"]
            ent = players.setdefault(pid, {"name": p["player"], "pos": p["position"], "picks": []})
            ent["picks"].append((int(yr), p["round"], p["owner_id"]))
    for ent in players.values():
        ent["picks"].sort(reverse=True)
        yr, rnd, oid = ent["picks"][0]
        more = f' · drafted {len(ent["picks"])}×' if len(ent["picks"]) > 1 else ""
        idx.append({"t": "player", "l": ent["name"], "s": f'{ent["pos"]} · {yr} Rd {rnd} by {d.name(oid)}{more}',
                    "u": f"seasons/{yr}/index.html#draft", "k": " ".join(d.name(x[2]) for x in ent["picks"])})
    for i in getattr(d, "issues", []):
        idx.append({"t": "newsletter", "l": f'Week {i["week"]}: {i["title"]}', "s": "The Ledger · " + i["date_label"],
                    "u": f'newsletter/{i["slug"]}/index.html', "w": 3, "k": i["summary"]})
    for label, href in NAV[1:] + [("Search", "search/index.html")]:
        idx.append({"t": "page", "l": label, "u": href, "w": 1})
    return idx


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#16285f"/><path d="M10 7h12v6a6 6 0 0 1-12 0V7z" fill="#f9b916"/><path d="M13 22h6v3h-6z" fill="#f9b916"/><path d="M16 19v3" stroke="#f9b916" stroke-width="2"/></svg>"""


def build(data_dir: Path, content_dir: Path, out: Path) -> Site:
    d = Data(data_dir, content_dir)
    d.issues = load_issues(content_dir)
    global NAV
    NAV = [(label, this_season_href(d) if label == "This Season" else href) for label, href in NAV]
    if out.exists():
        shutil.rmtree(out)
    (out / "assets").mkdir(parents=True)
    (out / "assets" / "style.css").write_text(tokens.css() + "\n" + (HERE / "assets" / "style.css").read_text(encoding="utf-8"), encoding="utf-8")
    shutil.copy(HERE / "assets" / "app.js", out / "assets" / "app.js")
    (out / "assets" / "favicon.svg").write_text(favicon_svg(d.current_letter), encoding="utf-8")
    shutil.copytree(HERE / "assets" / "fonts", out / "assets" / "fonts")
    if (HERE / "assets" / "og.png").exists():
        shutil.copy(HERE / "assets" / "og.png", out / "assets" / "og.png")
    (out / "assets" / "design-tokens.json").write_text(json.dumps(tokens.as_json(), indent=2) + "\n", encoding="utf-8")
    (out / "assets" / "search-index.js").write_text(
        "window.DJUAC_SEARCH=" + json.dumps(search_index(d), ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    gsrc = content_dir / "newsletter" / "graphics"
    if gsrc.exists():
        shutil.copytree(gsrc, out / "newsletter" / "graphics", ignore=shutil.ignore_patterns("*.json"))
    (out / ".nojekyll").write_text("", encoding="utf-8")

    site = Site(d, out)
    page_home(site)
    page_champions(site)
    page_seasons_index(site)
    ordered = sorted(d.season)
    for i, yr in enumerate(ordered):
        nxt = ordered[i + 1] if i + 1 < len(ordered) else (d.current["season"] if d.current else None)
        page_season(site, d.season[yr], ordered[i - 1] if i else None, nxt)
    if d.current:
        page_current_season(site)
    page_owners_index(site)
    for o in d.owners:
        page_owner(site, o)
    page_records(site)
    if d.advanced:
        page_stat_lab(site)
    page_h2h(site)
    page_storylines(site)
    page_lore(site)
    page_newsletter_index(site)
    for k, iss in enumerate(d.issues):
        page_newsletter_issue(site, iss, d.issues[k - 1] if k else None, d.issues[k + 1] if k + 1 < len(d.issues) else None)
    page_this_season(site)
    page_search(site)
    page_about(site)
    page_404(site)
    return site


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, default=REPO / "data")
    ap.add_argument("--content", type=Path, default=REPO / "content")
    ap.add_argument("--out", type=Path, default=REPO / "_site")
    args = ap.parse_args(argv)
    site = build(args.data, args.content, args.out)
    print(f"built {len(site.pages)} pages into {args.out}"
          + (f" ({site.d.redacted} team-name redactions applied)" if site.d.redacted else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
