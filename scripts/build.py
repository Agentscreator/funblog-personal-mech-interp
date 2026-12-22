#!/usr/bin/env python3
"""Render data/posts.json + data/scores.json into a static site in site/."""
import hashlib
import json
import re
import shutil
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import urlparse

from fetch import md_html

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site"
CONFIG = json.loads((ROOT / "config.json").read_text())
CSS = ROOT / "scripts" / "style.css"
# Standalone pages linked in the header, not posts: never ranked, shelved, or searched.
CONSTITUTION = ROOT / "pages" / "constitution.md"
POLICY = ROOT / "pages" / "interpersonal-access-policy.md"
APPEAL = ROOT / "pages" / "appeal.md"  # folded under the policy title
PIANO = ROOT / "pages" / "piano.jpg"
# GitHub Pages lets browsers cache every file for 10 minutes, so right after a deploy a phone can mix
# old and new pages. Every internal link carries this build id, so each deploy gets fresh URLs and
# all pages reached from one page come from the same build.
BUILD = hashlib.sha256(b"".join(f.read_bytes() for f in [
    Path(__file__), CSS, CONSTITUTION, POLICY, APPEAL, PIANO, ROOT / "config.json", ROOT / "data" / "posts.json",
    ROOT / "data" / "scores.json", ROOT / "data" / "overrides.json", ROOT / "data" / "rankings.json"])).hexdigest()[:8]
# Old URLs that people may have bookmarked or shared.
REDIRECTS = {"personal.html": "index.html"}
# Author markers, as on an academic publications page. Every post is solo, so Joshua is both.
LEGEND = [("*", "equal contribution"), ("†", "principal investigator"), ("‡", "corresponding author")]
AUTHOR = "Joshua N. Brown"
MARKS = "†‡"

# (key, tab label, file, one-line explainer). Each is its own page under the shared Publications
# header, like a filter tab. "selected" (the landing page) is the top-scored work across every
# shelf; every other key is a shelf (a post category).
PAGES = [("selected", "Selected", "index.html", "My best work, across every shelf."),
         ("research", "Research", "research.html", "Experiments and simulations, with results."),
         ("perspectives", "Perspectives", "perspectives.html", "Arguments about AI: alignment, evaluation, and what it changes."),
         ("essays", "Essays", "essays.html", "Ideas on decisions, incentives and how to live."),
         ("fiction", "Fiction & Poetry", "fiction.html", "Stories, poems and parables.")]
SECTIONS = [k for k, *_ in PAGES[1:]]
LABELS = {k: label for k, label, *_ in PAGES}
FILES = {k: href for k, _, href, _ in PAGES}
SOURCE_NAMES = {"substack": "Substack", "lesswrong": "LessWrong", "site": "Original to this site"}


def load():
    posts = json.loads((ROOT / "data" / "posts.json").read_text())
    scores = json.loads((ROOT / "data" / "scores.json").read_text())
    overrides = json.loads((ROOT / "data" / "overrides.json").read_text()).get("posts", {})
    rankings = json.loads((ROOT / "data" / "rankings.json").read_text())["posts"]
    out = []
    for p in posts:
        s = scores[p["id"]]
        o = overrides.get(p["slug"], {})
        if o.get("hide"):
            continue
        if echoes_body(p):
            p["subtitle"] = ""
        p["category"] = o.get("category") or s["category"]
        if p["category"] not in SECTIONS:
            raise SystemExit(f"{p['slug']}: unknown category {p['category']!r}, expected one of {SECTIONS}")
        p["score"] = s["best"] + o.get("boost", 0)
        p["trending"] = s["trending"]
        p["engagement"] = s.get("engagement", 0)
        p["provisional"] = s["quality_source"] == "provisional"
        p["pin"] = bool(o.get("pin"))
        p["blurb"] = o.get("blurb") or s["blurb"] or p.get("subtitle") or ""
        p["abstract"] = o.get("abstract") or rankings.get(p["id"], {}).get("abstract") or excerpt(p)
        m = SERIES_RE.match(p["title"])
        p["series"], p["book"], p["book_title"] = (m["series"], int(m["n"]), m["sub"]) if m else (None, 0, "")
        out.append(p)
    return out


# Titles like "The Listening Country, Book 2: Mostly You" mark one book of a series.
SERIES_RE = re.compile(r"^(?P<series>.+?),\s*Book\s+(?P<n>\d+)\s*:\s*(?P<sub>.+)$")


def series_books(posts):
    books = {}
    for p in posts:
        if p["series"]:
            books.setdefault(p["series"], []).append(p)
    return {name: sorted(bs, key=lambda p: p["book"]) for name, bs in books.items() if len(bs) > 1}


def echoes_body(p):
    # Substack's RSS feed fills a missing subtitle with the post's opening text, which would then
    # show twice on the post page. Drop it when it is just the start of the body.
    sub = [w.strip(".,:;!?…").lower() for w in p.get("subtitle", "").split()]
    body = [w.strip(".,:;!?…").lower() for w in p.get("text", "").split()[:len(sub)]]
    return bool(sub) and sub == body


def shelf(posts, cat):
    # Newest first, like a publications list; pinned posts still lead.
    pool = [p for p in posts if p["category"] == cat]
    newest = sorted(pool, key=lambda p: p["date"], reverse=True)
    return sorted(newest, key=lambda p: not p["pin"])


def excerpt(p, limit=70):
    # Stand-in abstract for posts not yet ranked: the subtitle plus the opening prose, skipping
    # short heading lines like "TL;DR" or "Prologue".
    words = p["subtitle"].split() if p.get("subtitle") else []
    for line in p.get("text", "").splitlines():
        if len(words) >= limit:
            break
        if len(line.split()) >= 8:
            words += line.split()
    text = " ".join(words[:limit])
    return text + ("…" if len(words) > limit else "")


def bibtex(p):
    word = next((w for w in p["slug"].split("-") if w not in {"the", "a", "an", "on", "of", "how", "in"}), "post")
    key = f"brown{p['date'][:4]}{word}"
    venue = ", ".join(SOURCE_NAMES[s] for s in venues(p))
    return (f"@misc{{{key},\n  author = {{Brown, Joshua N.}},\n  title = {{{p['title']}}},\n"
            f"  year = {{{p['date'][:4]}}},\n  howpublished = {{{venue}}},\n  url = {{{p['url']}}}\n}}")


def venues(p):
    return [p["source"]] + [a["source"] for a in p.get("also_on", [])]


def origins(p):
    # Copies elsewhere. A native post's own URL is this site, so it isn't listed as an origin.
    return [(s, u) for s, u in [(p["source"], p["url"])] + [(a["source"], a["url"]) for a in p.get("also_on", [])]
            if s != "site"]


def byline():
    names = dict(LEGEND)
    marks = "".join(f'<span class="mark" title="{names[m]}">{m}</span>' for m in MARKS)
    return f'{AUTHOR}<sup class="marks">{marks}</sup>'


def fmt_date(d):
    return date.fromisoformat(d).strftime("%b %-d, %Y")


def short_date(d):
    return date.fromisoformat(d).strftime("%b %Y")


def minutes(p):
    return max(1, round(p["words"] / 230))


def link(rel, href):
    # Link the home page by its folder, not index.html, so it matches the URL people land on.
    base = (rel or "./") if href == "index.html" else rel + href
    return f"{base}?v={BUILD}"


def page(title, body, *, description="", canonical="", depth=0, rel=None):
    rel = "../" * depth if rel is None else rel
    canon = f'<link rel="canonical" href="{escape(canonical)}">' if canonical else ""
    links = " · ".join([
        f'<a href="{escape(u)}" rel="me noopener">{escape(n)}</a>' for n, u in CONFIG["links"].items()] + [
        f'<a href="{link(rel, "constitution.html")}">Constitution</a>'])
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<meta name="description" content="{escape(description)}">
{canon}
<link rel="icon" href="data:,">
<link rel="stylesheet" href="{link(rel, 'style.css')}">
</head>
<body>
<main>
<header>
  <a class="home" href="{link(rel, "index.html")}">joshua/</a>
  <p class="links">{links}</p>
</header>
{body}
</main>
</body>
</html>
"""


# Pinned posts jump the rubric order, so they say so: readers can tell placement was chosen, not scored.
PIN_TAG = ' <span class="pinned" title="Pinned by the author: placed first, ahead of its rubric rank.">Pinned</span>'


def entry(p, rel=""):
    href = link(rel + "posts/", escape(p["slug"]) + ".html")
    venue = ", ".join(SOURCE_NAMES[s] for s in venues(p))
    actions = [f'<a href="{href}">Read</a>'] + [
        f'<a href="{escape(u)}" rel="noopener">{SOURCE_NAMES[s]} ↗</a>' for s, u in origins(p)]
    return f"""<li class="pub">
  <h4><a href="{href}">{escape(p['title'])}</a>{PIN_TAG if p["pin"] else ""}</h4>
  <p class="authors">{byline()}</p>
  <p class="venue"><em>{venue}</em>, {fmt_date(p['date'])} · {minutes(p)} min read</p>
  <div class="actions">
    <details><summary>Abstract</summary><p>{escape(p["abstract"])}</p></details>
    <details><summary>BibTeX</summary><pre>{escape(bibtex(p))}</pre></details>
    {" ".join(actions)}
  </div>
</li>"""


def series_entry(name, books, rel=""):
    # One card for a whole series on Selected: the title opens Book 1, and each book has its own link.
    first = books[0]
    href = link(rel + "posts/", escape(first["slug"]) + ".html")
    venue = ", ".join(SOURCE_NAMES[s] for s in venues(first))
    when = short_date(first["date"]) if short_date(first["date"]) == short_date(books[-1]["date"]) \
        else f'{short_date(first["date"])} – {short_date(books[-1]["date"])}'
    kind = {2: "duology", 3: "trilogy"}.get(len(books), f"{len(books)} books")
    listing = " · ".join(f'<a href="{link(rel + "posts/", escape(b["slug"]) + ".html")}">Book {b["book"]}: '
                         f'{escape(b["book_title"])}</a>' for b in books)
    pinned = any(b["pin"] for b in books)
    return f"""<li class="pub">
  <h4><a href="{href}">{escape(name)}</a>{PIN_TAG if pinned else ""}</h4>
  <p class="authors">{byline()}</p>
  <p class="venue"><em>{venue}</em>, {when} · A {kind} · {sum(minutes(b) for b in books)} min read</p>
  <p class="books">{listing}</p>
  <div class="actions">
    <details><summary>Abstract</summary><p>{escape(first["abstract"])}</p></details>
    <a href="{href}">Start with Book 1</a>
  </div>
</li>"""


def card(p, rel=""):
    return series_entry(p["series_name"], p["books"], rel) if p.get("books") else entry(p, rel)


def section(key, posts, by_year):
    label, intro = next((l, i) for k, l, _, i in PAGES if k == key)
    if by_year:
        groups, out = {}, []
        for p in posts:
            groups.setdefault(p["date"][:4], []).append(p)
        for year, ps in groups.items():
            out.append(f'<h3 class="year">{year}</h3>\n<ul class="pubs">{"".join(entry(p) for p in ps)}</ul>')
        items = "\n".join(out)
    else:
        items = f'<ul class="pubs">{"".join(card(p) for p in posts)}</ul>'
    return f"""<section id="{key}" class="shelf-list">
<h2>{label} <span class="count">{len(posts)}</span></h2>
<p class="intro">{escape(intro)}</p>
{items}
</section>"""


SELECTED_FLOOR = 40


def featured(posts):
    # Best work regardless of shelf; these also stay on their own shelf. Unread posts can't be featured.
    # Below 40 on the rubric doesn't belong on Selected.
    # A series shows as one card, ranked by its best book.
    books = series_books(posts)
    pool, seen = [], set()
    for p in posts:
        if p["series"] in books:
            if p["series"] in seen:
                continue
            seen.add(p["series"])
            bs = books[p["series"]]
            best = max(bs, key=lambda b: b["score"])
            p = {"series_name": p["series"], "books": bs, "score": best["score"], "date": bs[0]["date"],
                 "pin": any(b["pin"] for b in bs), "provisional": all(b["provisional"] for b in bs)}
        pool.append(p)
    pool = [p for p in pool if (not p["provisional"] and p["score"] >= SELECTED_FLOOR) or p["pin"]]
    return sorted(pool, key=lambda p: (not p["pin"], -p["score"], p["date"]))[:CONFIG.get("featured_count", 6)]


SEARCH_JS = """
(function () {
  var form = document.getElementById("search"), input = document.getElementById("q");
  var shelf = document.querySelector("section.shelf-list"), out = document.getElementById("results");
  var index = null, loading = null;
  form.hidden = false;
  function load() {
    if (!loading) loading = fetch(form.dataset.index).then(function (r) { return r.json(); })
      .then(function (d) { index = d; });
    return loading;
  }
  function esc(s) {
    return s.replace(/[&<>"]/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; });
  }
  function mark(s, terms) {
    var re = new RegExp("(" + terms.map(function (t) { return t.replace(/[.*+?^${}()|[\\]\\\\]/g, "\\\\$&"); }).join("|") + ")", "gi");
    return esc(s).replace(re, "<mark>$1</mark>");
  }
  function snippet(text, terms) {
    var low = text.toLowerCase(), at = -1;
    for (var i = 0; i < terms.length && at < 0; i++) at = low.indexOf(terms[i]);
    if (at < 0) return "";
    var a = Math.max(0, text.lastIndexOf(" ", Math.max(0, at - 90)) + 1), b = text.indexOf(" ", at + 110);
    if (b < 0) b = text.length;
    return (a > 0 ? "… " : "") + text.slice(a, b) + (b < text.length ? " …" : "");
  }
  function run() {
    var q = input.value.trim();
    var url = new URL(location.href);
    if (q) url.searchParams.set("q", q); else url.searchParams.delete("q");
    history.replaceState(null, "", url);
    if (!q) { out.hidden = true; shelf.hidden = false; return; }
    if (!index) { load().then(run); return; }
    var terms = q.toLowerCase().split(/\\s+/).filter(Boolean);
    var hits = index.map(function (p) {
      var title = p.title.toLowerCase(), about = (p.blurb + " " + p.abstract).toLowerCase(), body = p.text.toLowerCase();
      var score = 0;
      for (var i = 0; i < terms.length; i++) {
        var t = terms[i], inBody = body.indexOf(t) >= 0;
        if (title.indexOf(t) < 0 && about.indexOf(t) < 0 && !inBody) return null;
        score += (title.indexOf(t) >= 0 ? 10 : 0) + (about.indexOf(t) >= 0 ? 4 : 0) + (inBody ? 1 : 0);
      }
      return {p: p, score: score};
    }).filter(Boolean).sort(function (a, b) { return b.score - a.score || (a.p.date < b.p.date ? 1 : -1); });
    var items = hits.map(function (h) {
      var p = h.p, snip = snippet(p.text, terms);
      return '<li class="pub"><h4><a href="' + esc(p.href) + '">' + mark(p.title, terms) + '</a></h4>' +
        '<p class="authors">' + form.dataset.byline + '</p>' +
        '<p class="venue"><em>' + esc(p.shelf) + '</em>, ' + esc(p.when) + ' · ' + p.minutes + ' min read</p>' +
        (snip ? '<p class="snippet">' + mark(snip, terms) + '</p>' : '') + '</li>';
    }).join("");
    out.innerHTML = '<h2>Search <span class="count">' + hits.length + '</span></h2>' +
      '<p class="intro">' + (hits.length ? hits.length + (hits.length === 1 ? " piece matches " : " pieces match ") : "Nothing matches ") +
      "\\u201c" + esc(q) + "\\u201d across every shelf.</p>" + (items ? '<ul class="pubs">' + items + "</ul>" : "");
    out.hidden = false; shelf.hidden = true;
  }
  input.addEventListener("focus", load);
  input.addEventListener("input", run);
  input.addEventListener("keydown", function (e) { if (e.key === "Escape") { input.value = ""; run(); } });
  form.addEventListener("submit", function (e) { e.preventDefault(); input.blur(); });
  var start = new URL(location.href).searchParams.get("q");
  if (start) { input.value = start; run(); }
})();
"""


def search_index(posts):
    # Everything the search box looks at, loaded only once someone starts typing.
    return [{"title": p["title"], "href": link("posts/", p["slug"] + ".html"), "shelf": LABELS[p["category"]],
             "when": fmt_date(p["date"]), "date": p["date"], "minutes": minutes(p), "blurb": p["blurb"],
             "abstract": p["abstract"], "text": " ".join(p.get("text", "").split())}
            for p in sorted(posts, key=lambda p: p["date"], reverse=True)]


def publications(groups, key):
    legend = "".join(f'<span><span class="mark">{m}</span> {escape(t)}</span>' for m, t in LEGEND)
    here = ' aria-current="page"'
    filters = "".join(f'<li><a href="{link("", href)}"{here if k == key else ""}>{escape(label)} '
                      f'<span class="count">{len(groups[k])}</span></a></li>' for k, label, href, _ in PAGES)
    body = f"""<h1>Publications</h1>
<p class="legend">{legend}</p>
<nav aria-label="Shelves"><ul class="filters">{filters}</ul></nav>
<form id="search" class="search" role="search" hidden data-index="{link("", "search.json")}" data-byline="{escape(byline())}">
  <input id="q" type="search" placeholder="Search every piece" aria-label="Search every piece" autocomplete="off">
</form>
{section(key, groups[key], by_year=key != "selected")}
<section id="results" aria-live="polite" hidden></section>
<script>{SEARCH_JS}</script>"""
    title = "Publications" if key == "selected" else f"{LABELS[key]} · Publications"
    return page(f"{title} · {CONFIG['site_title']}", body, description=CONFIG["tagline"])


def build_post(p, prev, nxt, books=()):
    series = ""
    if books:
        parts = [f'<span aria-current="page">Book {b["book"]}</span>' if b is p else
                 f'<a href="{link("", escape(b["slug"]) + ".html")}">Book {b["book"]}</a>' for b in books]
        series = f'<p class="series">{escape(p["series"])}: {" · ".join(parts)}</p>'
    sub = f'<p class="subtitle">{escape(p["subtitle"])}</p>' if p.get("subtitle") else ""
    orig = " · ".join(f'<a href="{escape(u)}">{SOURCE_NAMES[s]}</a>' for s, u in origins(p))
    shelf = LABELS[p["category"]]
    nav = []
    if prev:
        nav.append(f'''<a class="prev" href="{link("", escape(prev["slug"]) + ".html")}">
  <span class="dir">← Newer in {shelf}</span><span class="title">{escape(prev["title"])}</span></a>''')
    if nxt:
        nav.append(f'''<a class="next" href="{link("", escape(nxt["slug"]) + ".html")}">
  <span class="dir">Older in {shelf} →</span><span class="title">{escape(nxt["title"])}</span></a>''')
    body = f"""<article>
  <a class="shelf" href="{link("../", FILES[p['category']])}">{shelf}</a>
  {series}
  <h1>{escape(p['title'])}</h1>
  {sub}
  <p class="authors">{byline()}</p>
  <p class="meta">{fmt_date(p['date'])} · {minutes(p)} min read</p>
  <div class="prose">{p['html']}</div>
  {f'<p class="meta">Also on {orig} ↗</p>' if orig else ""}
</article>
<nav class="pager" aria-label="More in {shelf}">{"".join(nav)}</nav>"""
    return page(f"{p['title']} · {CONFIG['site_title']}", body,
                description=p["blurb"], canonical=p["url"], depth=1)


def build_constitution():
    body = f"""<article class="constitution">
  <h1>Constitution</h1>
  <div class="prose">
  <figure><img src="{link("", "piano.jpg")}" width="1394" height="1162" alt="Two small boys side by side at an upright piano, both reaching for the keys">
  <figcaption>My brother and me at the piano, about four years old.</figcaption></figure>
  {md_html(CONSTITUTION.read_text())}
  <p class="related">See also: <a href="{link("", "interpersonal-access-policy.html")}">Interpersonal Access Policy</a></p></div>
</article>"""
    return page(f"Constitution · {CONFIG['site_title']}", body,
                description="What I believe: how I spend my effort, how I treat people, and what I think is coming.",
                canonical=f"{CONFIG['base_url'].rstrip('/')}/constitution.html")


def build_policy():
    body = f"""<article class="constitution">
  <a class="shelf" href="{link("", "constitution.html")}">Constitution</a>
  <h1>Interpersonal Access Policy</h1>
  <details class="appeal"><summary>Click here for instructions on making an appeal</summary><div class="prose">{md_html(APPEAL.read_text())}</div></details>
  <div class="prose">{md_html(POLICY.read_text())}</div>
</article>"""
    return page(f"Interpersonal Access Policy · {CONFIG['site_title']}", body,
                description="How access to my personal communication channels is granted, limited, or withdrawn.",
                canonical=f"{CONFIG['base_url'].rstrip('/')}/interpersonal-access-policy.html")


def main():
    posts = load()
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "posts").mkdir(parents=True)
    shutil.copy(CSS, OUT / "style.css")
    (OUT / "search.json").write_text(json.dumps(search_index(posts), ensure_ascii=False, separators=(",", ":")))
    (OUT / ".nojekyll").write_text("")
    groups = {"selected": featured(posts), **{cat: shelf(posts, cat) for cat in SECTIONS}}
    for key, _, href, _ in PAGES:
        (OUT / href).write_text(publications(groups, key))
    shutil.copy(PIANO, OUT / PIANO.name)
    (OUT / "constitution.html").write_text(build_constitution())
    (OUT / "interpersonal-access-policy.html").write_text(build_policy())
    for old, new in REDIRECTS.items():
        new = link("", new)
        (OUT / old).write_text(f'<!doctype html><meta charset="utf-8"><title>Moved</title>'
                               f'<meta http-equiv="refresh" content="0; url={new}"><a href="{new}">Moved here</a>')
    # GitHub Pages serves this for a missing URL at any depth, so links must be absolute.
    root = urlparse(CONFIG["base_url"]).path.rstrip("/") + "/"
    (OUT / "404.html").write_text(page(f"Not found · {CONFIG['site_title']}", f"""<p class="intro">There's nothing at this address.</p>
<p><a class="back" href="{link(root, "index.html")}">See all publications →</a></p>""", rel=root))
    books = series_books(posts)
    for cat in SECTIONS:
        seq = shelf(posts, cat)
        for i, p in enumerate(seq):
            prev = seq[i - 1] if i > 0 else None
            nxt = seq[i + 1] if i + 1 < len(seq) else None
            (OUT / "posts" / f"{p['slug']}.html").write_text(build_post(p, prev, nxt, books.get(p["series"], ())))
    print(f"built {len(posts)} posts -> {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
