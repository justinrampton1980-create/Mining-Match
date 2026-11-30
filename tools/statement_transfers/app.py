#!/usr/bin/env python3
"""Statement checker app: a small web page on your own computer.

Run it (or double-click the Start file for your system), and your browser opens a page
where you drop in bank statements (PDF, CSV, screenshots) and receipt photos. It reads
them, flags unusual transactions, and opens the review page where you tick what was not
you and make the police list.

Everything stays on this computer: the page is only reachable from this computer
(127.0.0.1), and your files are kept in private/app/ until you delete them.

  python3 app.py               start and open the browser
  python3 app.py --no-browser  start without opening the browser
  python3 app.py --port 8765   choose the port
"""

from __future__ import annotations

import argparse
import html
import mimetypes
import re
import secrets
import shutil
import sys
import threading
import webbrowser
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import extract  # noqa: E402
from scan_statement import Config, run_scan  # noqa: E402

DATA_DIR = HERE / "private" / "app"
MAX_UPLOAD = 300 * 1024 * 1024          # 300 MB per scan
SCAN_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
SCAN_LOCK = threading.Lock()            # one OCR job at a time keeps the computer responsive


# ---------- page parts ----------

CSS = """
:root{--bg:#fff;--fg:#1d1d1f;--muted:#5f6368;--line:#dcdde0;--panel:#f5f6f7;--accent:#1a5fb4;--warn:#b54708;--drop:#eef4fc}
@media (prefers-color-scheme: dark){:root{--bg:#121212;--fg:#ececec;--muted:#a0a4a8;--line:#33363a;--panel:#1d1f22;
--accent:#78aeed;--warn:#fdb022;--drop:#18222e}}
*{box-sizing:border-box}
body{font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;padding:16px;color:var(--fg);background:var(--bg)}
.wrap{max-width:860px;margin:0 auto} h1{font-size:26px;margin:8px 0 4px} h2{font-size:19px;margin:28px 0 8px}
.muted{color:var(--muted)} a{color:var(--accent)}
.drop{display:block;border:2px dashed var(--line);border-radius:12px;padding:22px;text-align:center;background:var(--panel);cursor:pointer}
.drop.over{border-color:var(--accent);background:var(--drop)}
.drop b{display:block;font-size:17px;margin-bottom:4px} .drop input{display:none}
ul.picked{list-style:none;padding:0;margin:8px 0 0;font-size:14px;text-align:left}
ul.picked li{display:flex;justify-content:space-between;gap:8px;border-bottom:1px solid var(--line);padding:4px 0;word-break:break-all}
ul.picked button{background:none;border:0;color:var(--accent);cursor:pointer;font:inherit;padding:0 4px}
label.field{display:block;margin:12px 0} label.field span{display:block;font-size:14px;color:var(--muted);margin-bottom:4px}
textarea,input[type=text],input[type=number]{width:100%;font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px}
button.go{background:var(--accent);color:#fff;border:0;border-radius:8px;padding:12px 22px;font:inherit;font-size:17px;cursor:pointer}
button.go:disabled{opacity:.6;cursor:wait}
button.link{background:none;border:0;color:var(--accent);cursor:pointer;font:inherit;padding:0}
.warn{border:1px solid var(--warn);border-radius:10px;padding:10px 14px;margin:12px 0;white-space:pre-wrap}
.scans{list-style:none;padding:0} .scans li{display:flex;justify-content:space-between;align-items:center;gap:12px;
border-bottom:1px solid var(--line);padding:8px 0;flex-wrap:wrap}
details{margin:12px 0} summary{cursor:pointer;color:var(--accent)}
.grid2{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}
#busy{display:none;margin-top:14px}
"""


def page(title: str, body: str) -> bytes:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body><div class='wrap'>{body}</div></body></html>").encode("utf-8")


def list_scans() -> list[dict]:
    scans = []
    if DATA_DIR.exists():
        for d in sorted(DATA_DIR.iterdir(), reverse=True):
            if d.is_dir() and SCAN_ID.match(d.name):
                report = d / "review" / "report.html"
                inbox = d / "inbox"
                files = [p.name for p in inbox.rglob("*") if p.is_file()] if inbox.exists() else []
                scans.append({"id": d.name, "ok": report.exists(), "files": files,
                              "when": datetime.strptime(d.name[:15], "%Y%m%d-%H%M%S")})
    return scans


def home_page(token: str, message: str = "") -> bytes:
    ok, hint = extract.ocr_available()
    ocr_note = "" if ok else (
        "<div class='warn'><b>Pictures and scanned PDFs can't be read yet.</b> Normal PDFs and CSV files work. "
        "To read screenshots, photos and scanned pages, install Tesseract:\n" + html.escape(hint) + "</div>")
    msg = f"<div class='warn'>{message}</div>" if message else ""
    scans = list_scans()
    if scans:
        items = "".join(
            f"<li><span>{s['when']:%d %b %Y, %I:%M %p} &middot; {len(s['files'])} file(s)"
            f"{'' if s['ok'] else ' &middot; <i>no report</i>'}</span><span>"
            + (f"<a href='/scans/{s['id']}/report.html'>Open</a> &nbsp; " if s["ok"] else "")
            + f"<form method='post' action='/scans/{s['id']}/delete' style='display:inline' "
              f"onsubmit=\"return confirm('Delete this scan and the copies of its files?')\">"
              f"<input type='hidden' name='token' value='{token}'><button class='link'>Delete</button></form></span></li>"
            for s in scans)
        previous = f"<h2>Earlier scans</h2><ul class='scans'>{items}</ul>"
    else:
        previous = ""
    body = f"""
<h1>Statement checker</h1>
<p class="muted">Find withdrawals and transfers you didn't make, and make a list for the police or your bank.
Your files stay on this computer.</p>
{msg}{ocr_note}
<form id="f" method="post" action="/scan" enctype="multipart/form-data">
<input type="hidden" name="token" value="{token}">
<h2>1. Bank statements</h2>
<label class="drop" id="dropS"><b>Drop statements here, or click to choose</b>
<span class="muted">PDF (normal or scanned), CSV, or screenshots of your banking app</span>
<input type="file" name="statements" multiple accept=".pdf,.csv,image/*,.heic,.heif"><ul class="picked"></ul></label>

<h2>2. Receipts and proof of where you were <span class="muted">(optional)</span></h2>
<label class="drop" id="dropR"><b>Drop receipts here, or click to choose</b>
<span class="muted">Photos, screenshots or PDFs: shop receipts, ATM slips, fuel dockets, timesheets</span>
<input type="file" name="receipts" multiple accept=".pdf,image/*,.heic,.heif"><ul class="picked"></ul></label>

<h2>3. Your own accounts <span class="muted">(optional)</span></h2>
<label class="field"><span>Your name and your other account numbers, one per line. Transfers between your own
accounts are then not treated as suspicious.</span>
<textarea name="own" rows="3" placeholder="Jane Smith&#10;063-000 87654321"></textarea></label>

<details><summary>More settings</summary>
<div class="grid2">
<label class="field"><span>Large amount</span><input type="number" name="large" value="1000" min="1" step="1"></label>
<label class="field"><span>Small amount</span><input type="number" name="small" value="500" min="1" step="1"></label>
<label class="field"><span>Days to look for repeated payments</span><input type="number" name="window" value="30" min="1" max="365"></label>
</div>
<label><input type="checkbox" name="us_dates" value="1"> Dates are written month first (US style, 11/30/2026)</label>
</details>

<p><button class="go" id="go" type="submit">Check my statements</button></p>
<div id="busy" class="muted">Reading your files. Screenshots and scanned pages take longer, sometimes a minute or two.
Keep this page open.</div>
</form>
{previous}
<script>
for (const id of ["dropS", "dropR"]) {{
  const zone = document.getElementById(id), input = zone.querySelector("input"), list = zone.querySelector("ul");
  let files = new DataTransfer();
  const show = () => {{
    input.files = files.files; list.replaceChildren();
    [...files.files].forEach((f, i) => {{
      const li = document.createElement("li"); li.append(f.name);
      const rm = document.createElement("button"); rm.type = "button"; rm.textContent = "remove";
      rm.addEventListener("click", e => {{ e.preventDefault(); const n = new DataTransfer();
        [...files.files].forEach((g, j) => j !== i && n.items.add(g)); files = n; show(); }});
      li.append(rm); list.append(li);
    }});
  }};
  const add = fl => {{ for (const f of fl) files.items.add(f); show(); }};
  input.addEventListener("change", () => {{ const picked = [...input.files]; input.value = ""; add(picked); }});
  zone.addEventListener("dragover", e => {{ e.preventDefault(); zone.classList.add("over"); }});
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", e => {{ e.preventDefault(); zone.classList.remove("over"); add(e.dataTransfer.files); }});
}}
document.getElementById("f").addEventListener("submit", e => {{
  if (!document.querySelector("#dropS input").files.length) {{ e.preventDefault(); alert("Add at least one bank statement first."); return; }}
  document.getElementById("go").disabled = true; document.getElementById("busy").style.display = "block";
}});
</script>"""
    return page("Statement checker", body)


def failure_page(message: str, problems: list[str]) -> bytes:
    items = "".join(f"<li>{html.escape(p)}</li>" for p in problems)
    return page("Could not read the statements", f"""
<h1>Could not read the statements</h1>
<div class="warn">{html.escape(message)}</div>
{f'<h2>Details</h2><ul>{items}</ul>' if items else ''}
<p>If your bank's PDF has an unusual layout, a screenshot of the transaction list often works instead.</p>
<p><a href="/">&larr; Back</a></p>""")


BACK_BAR = ("<div class='no-print' style='display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;"
            "margin-bottom:8px;font-size:14px'><a href='/' style='color:var(--accent)'>&larr; Back to the app</a>"
            "<span class='muted'>Files: <a href='all_transactions.csv' style='color:var(--accent)'>all transactions</a>"
            " &middot; <a href='flagged_transactions.csv' style='color:var(--accent)'>flagged</a></span></div>")


# ---------- uploads ----------

def safe_name(name: str, taken: set[str]) -> str:
    base = Path(name.replace("\\", "/")).name
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .") or "file"
    stem, ext = Path(base).stem[:80], Path(base).suffix.lower()
    candidate, n = f"{stem}{ext}", 1
    while candidate.lower() in taken:
        n += 1
        candidate = f"{stem} ({n}){ext}"
    taken.add(candidate.lower())
    return candidate


def parse_form(content_type: str, body: bytes) -> tuple[dict[str, str], list[tuple[str, str, bytes]]]:
    """Return (fields, files) from a multipart/form-data body. files: (field, filename, data)."""
    msg = BytesParser(policy=policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    fields: dict[str, str] = {}
    files: list[tuple[str, str, bytes]] = []
    if not msg.is_multipart():
        return fields, files
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        data = part.get_payload(decode=True) or b""
        if filename is not None:
            if filename and data:
                files.append((name, filename, data))
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files


def number(text: str, default: Decimal) -> Decimal:
    try:
        value = Decimal(text)
        return value if value > 0 else default
    except (InvalidOperation, TypeError):
        return default


# ---------- server ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "StatementChecker"
    token: str = ""           # set per server; protects the forms from other websites
    port: int = 0

    def log_message(self, fmt, *args):   # keep the terminal quiet; no file names in logs
        pass

    # -- checks --
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None or origin == "null":
            return True
        o = urlsplit(origin)
        return o.hostname in {"127.0.0.1", "localhost"} and o.port == self.port

    def _send(self, status: int, body: bytes, ctype: str = "text/html; charset=utf-8", extra: Optional[dict] = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, where: str):
        self._send(HTTPStatus.SEE_OTHER, b"", extra={"Location": where})

    def _not_found(self):
        self._send(HTTPStatus.NOT_FOUND, page("Not found", "<h1>Not found</h1><p><a href='/'>Back</a></p>"))

    # -- GET --
    def do_GET(self):
        if not self._host_ok():
            return self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain")
        path = unquote(urlsplit(self.path).path)
        if path == "/":
            return self._send(HTTPStatus.OK, home_page(self.token))
        m = re.match(r"^/scans/([^/]+)/(.+)$", path)
        if m and SCAN_ID.match(m.group(1)):
            return self._serve_scan_file(m.group(1), m.group(2))
        self._not_found()

    do_HEAD = do_GET

    def _serve_scan_file(self, scan_id: str, rel: str):
        root = (DATA_DIR / scan_id / "review").resolve()
        target = (root / rel).resolve()
        if root not in target.parents or not target.is_file():
            return self._not_found()
        data = target.read_bytes()
        if target.name == "report.html":
            data = data.replace(b'<body><div class="wrap">', b'<body><div class="wrap">' + BACK_BAR.encode(), 1)
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        extra = {"Content-Disposition": f'attachment; filename="{target.name}"'} if target.suffix == ".csv" else None
        self._send(HTTPStatus.OK, data, ctype, extra)

    # -- POST --
    def do_POST(self):
        if not self._host_ok() or not self._origin_ok():
            return self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            return self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                              home_page(self.token, "Those files are too big together (over 300 MB). Try fewer at a time."))
        body = self.rfile.read(length)
        ctype = self.headers.get("Content-Type", "")
        if ctype.startswith("multipart/form-data"):
            fields, files = parse_form(ctype, body)
        else:
            from urllib.parse import parse_qs
            fields = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
            files = []
        if not secrets.compare_digest(fields.get("token", ""), self.token):
            return self._send(HTTPStatus.FORBIDDEN, home_page(self.token, "The page was out of date. Please try again."))

        path = urlsplit(self.path).path
        if path == "/scan":
            return self._scan(fields, files)
        m = re.match(r"^/scans/([^/]+)/delete$", path)
        if m and SCAN_ID.match(m.group(1)):
            shutil.rmtree(DATA_DIR / m.group(1), ignore_errors=True)
            return self._redirect("/")
        self._not_found()

    def _scan(self, fields: dict[str, str], files: list[tuple[str, str, bytes]]):
        scan_id = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        folder = DATA_DIR / scan_id
        saved: dict[str, list[Path]] = {"statements": [], "receipts": []}
        problems: list[str] = []
        taken: set[str] = set()
        for field_name, filename, data in files:
            if field_name not in saved:
                continue
            name = safe_name(filename, taken)
            if Path(name).suffix.lower() not in extract.SUPPORTED_EXT:
                problems.append(f"{name}: this type of file can't be read (use PDF, CSV or a picture)")
                continue
            dest = folder / "inbox" / field_name / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            saved[field_name].append(dest)
        if not saved["statements"]:
            shutil.rmtree(folder, ignore_errors=True)
            return self._send(HTTPStatus.OK, home_page(self.token, "Add at least one bank statement."))

        own = [line.strip() for line in fields.get("own", "").splitlines() if line.strip()]
        cfg = Config(large=number(fields.get("large", ""), Decimal("1000")),
                     small=number(fields.get("small", ""), Decimal("500")),
                     window_days=int(number(fields.get("window", ""), Decimal("30"))))
        with SCAN_LOCK:
            out = run_scan(saved["statements"], saved["receipts"], folder / "review", own, cfg,
                           us_dates=fields.get("us_dates") == "1", problems=problems)
        if not out.ok:
            return self._send(HTTPStatus.OK, failure_page(out.message, out.problems))
        self._redirect(f"/scans/{scan_id}/report.html")


def serve(port: int, open_browser: bool) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handler = type("BoundHandler", (Handler,), {"token": secrets.token_urlsafe(24)})
    server = None
    for p in [port] + list(range(port + 1, port + 20)):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), handler)
            handler.port = p
            break
        except OSError:
            continue
    if server is None:
        sys.exit(f"Could not start: ports {port}-{port + 19} are all busy.")
    url = f"http://127.0.0.1:{handler.port}/"
    print(f"Statement checker is running at {url}")
    print("Leave this window open while you use it. Close it (or press Ctrl+C) to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    serve(args.port, not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
