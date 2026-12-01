"""Build the website's legal pages from the documents in docs/.

    docs/PRIVACY_POLICY.md   -> web/privacy.html, served at /privacy
    docs/CANDIDATE_TERMS.md  -> web/terms.html,   served at /terms

Each document is written and reviewed in Markdown; this turns its published part (from its main
heading up to the appendices, which are notes for the lawyer) into a plain HTML page. The pages need
no JavaScript, so they can be linked from emails and read anywhere.

    python -m legal_pages          rebuild both pages after editing a document
    python -m legal_pages --check  exit 1 if a page is out of date (the tests do this too)

While a document still has [placeholders], its page says it is a draft and highlights them.
candidate_terms_version() reads "Version N." from the candidate terms: the version candidates accept.
Only the Markdown the policy uses is understood: headings, paragraphs, bullet lists (one level of
nesting), tables and **bold**. Anything else shows as plain text.
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STOP = "# Appendix"
PLACEHOLDER = re.compile(r"\[[^\]\n]+\]")


class Page:
    def __init__(self, source: str, output: str, heading: str, title: str, description: str):
        self.source, self.output = ROOT / "docs" / source, ROOT / "web" / output
        self.heading, self.title, self.description = heading, title, description


PRIVACY = Page("PRIVACY_POLICY.md", "privacy.html", "# Privacy policy", "Privacy policy",
               "How Mining Match collects, uses and protects personal information.")
TERMS = Page("CANDIDATE_TERMS.md", "terms.html", "# Candidate terms of use", "Candidate terms",
             "The terms for using Mining Match to find work.")
PAGES = (PRIVACY, TERMS)
# Kept for the privacy page's tests and anything that still refers to them.
SOURCE, OUTPUT, START = PRIVACY.source, PRIVACY.output, PRIVACY.heading


def published_part(markdown: str, heading: str = START) -> str:
    lines = markdown.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    except StopIteration:
        raise ValueError(f"no '{heading}' heading") from None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith(STOP)), len(lines))
    return "\n".join(lines[start:end]).strip()


def _inline(text: str) -> str:
    """Escape, then **bold**, [placeholders], email addresses and *.gov.au links."""
    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = PLACEHOLDER.sub(lambda m: f'<span class="placeholder">{m.group(0)}</span>', out)
    out = re.sub(r"(?<![\w./-])((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.gov\.au)(?![\w/])",
                 r'<a href="https://\1">\1</a>', out)
    return out


def _table(rows: list[str]) -> str:
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    head, body = cells[0], [r for r in cells[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
    parts = ['<div class="scroll-x"><table class="data">',
             "<thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>"]
    parts += ["<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in body]
    parts.append("</tbody></table></div>")
    return "\n".join(parts)


def _list(items: list[tuple[int, str]]) -> str:
    """items: (indent, text). Indented items become a list inside the item above them."""
    out, open_sub = ["<ul>"], False
    for i, (indent, text) in enumerate(items):
        if indent:
            if not open_sub:
                out[-1] = out[-1].removesuffix("</li>") + "<ul>"
                open_sub = True
            out.append(f"<li>{_inline(text)}</li>")
            continue
        if open_sub:
            out.append("</ul></li>")
            open_sub = False
        out.append(f"<li>{_inline(text)}</li>")
    if open_sub:
        out.append("</ul></li>")
    out.append("</ul>")
    return "\n".join(out)


def to_html(markdown: str) -> str:
    """The body of the policy (no page frame)."""
    blocks, para, items, table = [], [], [], []

    def flush():
        if para:
            blocks.append("<p>" + "<br>\n".join(_inline(line) for line in para) + "</p>")
            para.clear()
        if items:
            blocks.append(_list(items))
            items.clear()
        if table:
            blocks.append(_table(table))
            table.clear()

    for raw in markdown.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        bullet = re.match(r"^(\s*)- (.*)$", line)
        if not stripped or stripped == "---":
            flush()
        elif stripped.startswith("#"):
            flush()
            level = len(stripped) - len(stripped.lstrip("#"))
            text = stripped[level:].strip()
            tag = "h1" if level == 1 else "h2" if level == 2 else "h3"
            slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"^\d+\.\s*", "", text).lower()).strip("-")
            blocks.append(f'<{tag} id="{slug}">{_inline(text)}</{tag}>')
        elif stripped.startswith("|"):
            if para or items:
                flush()
            table.append(stripped)
        elif bullet:
            if para or table:
                flush()
            items.append((1 if bullet.group(1) else 0, bullet.group(2)))
        else:
            if items or table:
                flush()
            para.append(stripped)
    flush()
    return "\n".join(blocks)


def version_of(markdown: str, heading: str) -> int:
    """The N in a "Version N." line of the published part."""
    m = re.search(r"^Version (\d+)\.", published_part(markdown, heading), re.MULTILINE)
    if not m:
        raise ValueError(f"no 'Version N.' line under '{heading}'")
    return int(m.group(1))


def candidate_terms_version() -> int:
    """The current version of the candidate terms: what sign-up and the accept screen record."""
    return version_of(TERMS.source.read_text(encoding="utf-8"), TERMS.heading)


def build(markdown: str, page: Page = PRIVACY) -> str:
    """The whole page."""
    policy = published_part(markdown, page.heading)
    draft = bool(PLACEHOLDER.search(policy))
    subject = "These candidate terms haven’t" if page is TERMS else f"This {page.title.lower()} hasn’t"
    notice = (f'<p class="notice warn" role="note"><strong>Draft.</strong> {subject} been finalised yet. '
              'Highlighted parts are still to be filled in.</p>\n' if draft else "")
    return f"""<!doctype html>
<!-- Built from docs/{page.source.name} by python/legal_pages.py. Edit the document there, then run
     `python -m legal_pages` in python/. Don't edit this file by hand. -->
<html lang="en-AU">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="theme-color" content="#1f2b33">
  <meta name="description" content="{page.description}">
  <title>{page.title} | Mining Match</title>
  <link rel="icon" href="/assets/icon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/assets/app.css">
</head>
<body>
  <a class="skip" href="#main">Skip to content</a>
  <header class="topbar">
    <a class="brand" href="/">Mining Match</a>
  </header>
  <main id="main" class="policy">
    <article class="panel">
{notice}{to_html(policy)}
    </article>
    <p class="small"><a href="/">Back to Mining Match</a></p>
  </main>
</body>
</html>
"""


def main(argv: list[str]) -> int:
    stale = 0
    for page in PAGES:
        markdown = page.source.read_text(encoding="utf-8")
        built = build(markdown, page)
        current = page.output.read_text(encoding="utf-8") if page.output.exists() else None
        name = page.output.relative_to(ROOT)
        if "--check" in argv:
            if current != built:
                print(f"{name} is out of date: run `python -m legal_pages` in python/.")
                stale += 1
            else:
                print(f"{name} is up to date.")
            continue
        page.output.write_text(built, encoding="utf-8")
        draft = PLACEHOLDER.search(published_part(markdown, page.heading))
        print(f"Wrote {name}" + (" (draft: placeholders remain)" if draft else ""))
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
