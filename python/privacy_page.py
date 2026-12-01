"""Build the website's privacy page (web/privacy.html) from docs/PRIVACY_POLICY.md.

The policy is written and reviewed in the Markdown file; this turns its published part (from
"# Privacy policy" up to the appendices, which are notes for the lawyer) into a plain HTML page
served at /privacy. It needs no JavaScript, so it can be linked from emails and read anywhere.

    python -m privacy_page          rebuild web/privacy.html after editing the policy
    python -m privacy_page --check  exit 1 if web/privacy.html is out of date (the tests do this too)

While the policy still has [placeholders], the page says it is a draft and highlights them.
Only the Markdown the policy uses is understood: headings, paragraphs, bullet lists (one level of
nesting), tables and **bold**. Anything else shows as plain text.
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "PRIVACY_POLICY.md"
OUTPUT = ROOT / "web" / "privacy.html"
START = "# Privacy policy"
STOP = "# Appendix"
PLACEHOLDER = re.compile(r"\[[^\]\n]+\]")


def published_part(markdown: str) -> str:
    lines = markdown.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == START)
    except StopIteration:
        raise ValueError(f"{SOURCE.name} has no '{START}' heading") from None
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


def build(markdown: str) -> str:
    """The whole page."""
    policy = published_part(markdown)
    draft = bool(PLACEHOLDER.search(policy))
    notice = ('<p class="notice warn" role="note"><strong>Draft.</strong> This privacy policy hasn’t been '
              'finalised yet. Highlighted parts are still to be filled in.</p>\n' if draft else "")
    return f"""<!doctype html>
<!-- Built from docs/PRIVACY_POLICY.md by python/privacy_page.py. Edit the policy there, then run
     `python -m privacy_page` in python/. Don't edit this file by hand. -->
<html lang="en-AU">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="theme-color" content="#1f2b33">
  <meta name="description" content="How Mining Match collects, uses and protects personal information.">
  <title>Privacy policy | Mining Match</title>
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
    page = build(SOURCE.read_text(encoding="utf-8"))
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else None
    if "--check" in argv:
        if current != page:
            print(f"{OUTPUT.relative_to(ROOT)} is out of date: run `python -m privacy_page` in python/.")
            return 1
        print(f"{OUTPUT.relative_to(ROOT)} is up to date.")
        return 0
    OUTPUT.write_text(page, encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}" + (" (draft: placeholders remain)" if PLACEHOLDER.search(published_part(
        SOURCE.read_text(encoding="utf-8"))) else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
