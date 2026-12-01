#!/usr/bin/env python3
"""Scan bank statements for unusual transactions and build a police list.

Takes bank statements as CSV, PDF (text or scanned) or screenshots/photos, plus optional
photos or PDFs of receipts. It flags:
  - repeated small payments to the same payee in a short window (possible splitting)
  - payments to the same payee that keep getting bigger (small -> large)
  - a large first payment to a payee not seen before
  - large cash withdrawals, and any cash withdrawal at a branch / over the counter
  - unusually large amounts compared with the rest of the statement
  - a burst of new payees in a few days
  - money in and then almost the same amount out within a few days

Output goes to a folder (default: private/flagged/):
  report.html               open in a browser: every transaction, flags, receipts, and a
                            "Police list" you tick, fill in and print or save as PDF
  flagged_transactions.csv  flagged rows
  all_transactions.csv      every row read, with the file it came from
  by_payee.csv              totals per flagged payee
  evidence/                 copies of your receipts and screenshots

Easiest use: put files in private/inbox/statements/ and private/inbox/receipts/, then run
  python3 scan_statement.py

Or name files directly:
  python3 scan_statement.py nov.pdf screenshot.png --receipt atm_slip.jpg --own "Jane Smith"

Nothing leaves your computer. Flags are prompts to check, not proof of fraud. Numbers read
from pictures (OCR) can be wrong: check them against the original.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Optional

import extract
from statement_transfers import (
    _find_header,
    extract_destination,
    is_own_account,
    is_transfer,
    parse_amount,
    parse_date,
)

CASH_PATTERN = re.compile(r"\b(ATM|BRANCH|OVER THE COUNTER|OTC|TELLER|CASH WITHDRAWAL|CASH WDL|CASH OUT|CASH)\b", re.IGNORECASE)
BRANCH_PATTERN = re.compile(r"\b(BRANCH|OVER THE COUNTER|OTC|TELLER)\b", re.IGNORECASE)
CARDLESS_PATTERN = re.compile(r"\bCARD\s?LESS\b", re.IGNORECASE)
WALLET_PATTERN = re.compile(r"\b(APPLE ?PAY|GOOGLE ?PAY|SAMSUNG ?PAY|GARMIN ?PAY|FITBIT ?PAY|DIGITAL WALLET|MOBILE WALLET)\b", re.IGNORECASE)
OVERSEAS_PATTERN = re.compile(
    r"\b(INTL|INTERNATIONAL|OVERSEAS|FOREIGN|FRGN|FX FEE|O/S|CURRENCY CONVERSION|INT'?L TXN FEE)\b"
    r"|\b(USD|EUR|GBP|NZD|SGD|IDR|THB|PHP|JPY|CNY|HKD|MYR|VND|INR|CAD|ZAR|AED|KRW|FJD|PGK)\s?\d", re.IGNORECASE)
SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}
DEFAULT_INBOX = Path("private/inbox")


@dataclass
class Config:
    large: Decimal = Decimal("1000")       # amounts at or above this are "large"
    small: Decimal = Decimal("500")        # amounts at or below this are "small"
    window_days: int = 30                  # window for repeated small payments
    repeat_min: int = 3                    # how many small payments make a pattern
    burst_days: int = 7
    burst_count: int = 5                   # new payees in burst_days
    passthrough_days: int = 3


@dataclass
class Row:
    idx: int
    when: date
    amount: Decimal                        # negative = money out
    description: str
    kind: str                              # transfer | cash | other
    payee_key: str
    payee_label: str
    own: bool
    channel: str                           # branch | atm | ""
    source: str = ""                       # file the row came from
    note: str = ""                         # e.g. "read from a picture - check"
    overseas: bool = False                 # description points to an overseas transaction
    wallet: bool = False                   # paid with a phone wallet (Apple/Google Pay)

    @property
    def outgoing(self) -> bool:
        return self.amount < 0


@dataclass
class Flag:
    rule: str
    severity: str
    reason: str


@dataclass
class Result:
    rows: list[Row]
    flags: dict[int, list[Flag]] = field(default_factory=dict)

    def flagged(self) -> list[Row]:
        return sorted(
            (r for r in self.rows if r.idx in self.flags),
            key=lambda r: (-max(SEVERITY_RANK[f.severity] for f in self.flags[r.idx]), r.when, r.idx),
        )

    def top_severity(self, idx: int) -> str:
        return max(self.flags[idx], key=lambda f: SEVERITY_RANK[f.severity]).severity


# ---------- reading ----------

def make_row(when: date, amount: Decimal, description: str, own_items: list[str],
             source: str = "", note: str = "") -> Row:
    overseas = bool(OVERSEAS_PATTERN.search(description))
    wallet = bool(WALLET_PATTERN.search(description))
    if CASH_PATTERN.search(description) and not is_transfer(description):
        if CARDLESS_PATTERN.search(description):
            channel = "cardless"
        elif BRANCH_PATTERN.search(description):
            channel = "branch"
        elif re.search(r"\bATM\b", description, re.I):
            channel = "atm"
        else:
            channel = ""
        label = {"branch": "Cash withdrawal at branch", "atm": "ATM withdrawal",
                 "cardless": "Cardless cash withdrawal"}.get(channel, "Cash withdrawal")
        return Row(0, when, amount, description, "cash", f"cash:{channel or 'other'}", label, False, channel,
                   source, note, overseas, wallet)
    if is_transfer(description):
        key, label = extract_destination(description)
        return Row(0, when, amount, description, "transfer", key, label,
                   is_own_account(description, own_items), "", source, note, overseas, wallet)
    return Row(0, when, amount, description, "other", "", description[:40], False, "", source, note,
               overseas, wallet)


def _csv_rows(path: Path, us_dates: bool, debits_positive: bool, own_items: list[str]) -> list[Row]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        table = list(csv.reader(fh))
    header_idx, roles = _find_header(table)

    rows: list[Row] = []
    for line_no, raw in enumerate(table[header_idx + 1:], start=header_idx + 2):
        if not any(c.strip() for c in raw):
            continue

        def cell(role: str) -> str:
            i = roles.get(role)
            return raw[i] if i is not None and i < len(raw) else ""

        when = parse_date(cell("date"), us_dates)
        if when is None:
            print(f"warning: {path.name} line {line_no}: unreadable date, skipped", file=sys.stderr)
            continue
        if "amount" in roles:
            amount = parse_amount(cell("amount"))
            if amount is not None and debits_positive:
                amount = -amount
        else:
            debit, credit = parse_amount(cell("debit")), parse_amount(cell("credit"))
            if debit is None and credit is None:
                continue
            amount = (-abs(debit) if debit else Decimal("0")) + (abs(credit) if credit else Decimal("0"))
        if amount is None or amount == 0:
            continue
        rows.append(make_row(when, amount, cell("desc").strip(), own_items, path.name))
    return rows


def _document_rows(path: Path, us_dates: bool, debits_positive: bool, own_items: list[str]) -> list[Row]:
    txns, method = extract.statement_from_file(path, us_dates)
    rows = []
    for t in txns:
        amount = -t.amount if debits_positive and t.sign_source == "explicit" else t.amount
        notes = []
        if method == "ocr":
            notes.append("read from a picture - check the numbers")
        if t.sign_source == "guess":
            notes.append("money in or out was guessed - check")
        rows.append(make_row(t.when, amount, t.description, own_items, path.name, "; ".join(notes)))
    return rows


def read_statements(paths: Iterable[Path], us_dates: bool = False, debits_positive: bool = False,
                    own_items: Iterable[str] = (), problems: Optional[list[str]] = None,
                    stats: Optional[dict[str, tuple[int, int]]] = None) -> list[Row]:
    """Read any mix of CSV, PDF and picture statements into one sorted list.

    Rows that appear in two overlapping statements (same date, amount and description)
    are kept once, preferring the copy that was not read from a picture. If `problems` is
    given, a file that cannot be read is noted there and skipped instead of stopping
    everything. `stats` receives {file name: (rows read, rows already seen elsewhere)}.
    """
    own_items = list(own_items)
    rows: list[Row] = []
    seen: dict[tuple, int] = {}
    order = {ext: i for i, ext in enumerate([".csv", ".pdf"])}
    for path in sorted(paths, key=lambda p: (order.get(p.suffix.lower(), 2), p.name)):
        try:
            if path.suffix.lower() in extract.CSV_EXT:
                new = _csv_rows(path, us_dates, debits_positive, own_items)
            else:
                new = _document_rows(path, us_dates, debits_positive, own_items)
        except (extract.MissingTool, ValueError) as exc:
            if problems is None:
                raise
            problems.append(f"{path.name}: {exc}")
            continue
        if not new and problems is not None:
            problems.append(f"{path.name}: no transactions found in this file")
        dupes = 0
        for r in new:
            key = (r.when, r.amount, re.sub(r"\W", "", r.description.lower()))
            if key not in seen:
                seen[key] = len(rows)
                rows.append(r)
            else:
                dupes += 1
                kept = rows[seen[key]]
                if "picture" in kept.note and "picture" not in r.note:
                    rows[seen[key]] = r
        if stats is not None:
            stats[path.name] = (len(new), dupes)
    rows.sort(key=lambda r: (r.when, r.description))
    for i, r in enumerate(rows):
        r.idx = i
    return rows


def read_rows(path: Path, us_dates: bool = False, debits_positive: bool = False,
              own_items: Iterable[str] = ()) -> list[Row]:
    return read_statements([path], us_dates, debits_positive, own_items)


def gather_inputs(paths: list[Path], receipt_paths: list[Path]) -> tuple[list[Path], list[Path], list[str]]:
    """Sort the given files and folders into statements and receipts.

    A folder may hold `statements/` and `receipts/` sub-folders. Files loose in a folder
    are sorted by content: something with several dated amounts is a statement.
    """
    statements: list[Path] = []
    receipts: list[Path] = list(receipt_paths)
    problems: list[str] = []

    def files_in(folder: Path) -> list[Path]:
        return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in extract.SUPPORTED_EXT)

    for p in paths:
        if p.is_dir():
            if (p / "statements").is_dir():
                statements += files_in(p / "statements")
            if (p / "receipts").is_dir():
                receipts += files_in(p / "receipts")
            for f in files_in(p):
                try:
                    (statements if extract.looks_like_statement(f) else receipts).append(f)
                except (extract.MissingTool, ValueError) as exc:
                    problems.append(f"{f.name}: {exc}")
        elif p.is_file():
            statements.append(p)
        else:
            problems.append(f"{p}: not found")
    return statements, receipts, problems


# ---------- rules ----------

def _flag(result: Result, row: Row, rule: str, severity: str, reason: str) -> None:
    existing = result.flags.setdefault(row.idx, [])
    if not any(f.rule == rule for f in existing):
        existing.append(Flag(rule, severity, reason))


def _external_payments(rows: list[Row]) -> list[Row]:
    """Outgoing transfers to other accounts."""
    return [r for r in rows if r.kind == "transfer" and not r.own and r.outgoing]


def _by_payee(rows: list[Row]) -> dict[str, list[Row]]:
    groups: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        groups[r.payee_key].append(r)
    for items in groups.values():
        items.sort(key=lambda r: (r.when, r.idx))
    return groups


def rule_repeated_small(res: Result, cfg: Config) -> None:
    small = [r for r in _external_payments(res.rows) if abs(r.amount) <= cfg.small]
    for items in _by_payee(small).values():
        for r in items:
            window = [x for x in items if 0 <= (x.when - r.when).days <= cfg.window_days]
            if len(window) >= cfg.repeat_min:
                for x in window:
                    _flag(res, x, "repeated small payments", "medium",
                          f"{len(window)} payments of {cfg.small} or less to {x.payee_label} "
                          f"within {cfg.window_days} days")


def rule_escalating(res: Result, cfg: Config) -> None:
    for items in _by_payee(_external_payments(res.rows)).values():
        if len(items) < 3:
            continue
        amounts = [abs(r.amount) for r in items]
        if all(a <= b for a, b in zip(amounts, amounts[1:])) and amounts[-1] >= 3 * amounts[0]:
            for r in items:
                _flag(res, r, "escalating payments", "high",
                      f"payments to {r.payee_label} rose from {amounts[0]:,.2f} to {amounts[-1]:,.2f}")


def rule_new_payee_large(res: Result, cfg: Config) -> None:
    seen: set[str] = set()
    for r in _external_payments(res.rows):
        if r.payee_key in seen:
            continue
        seen.add(r.payee_key)
        if abs(r.amount) >= cfg.large:
            severity = "high" if abs(r.amount) >= 2 * cfg.large else "medium"
            _flag(res, r, "large first payment to new payee", severity,
                  f"first payment seen to {r.payee_label} is {abs(r.amount):,.2f}")


def rule_cash(res: Result, cfg: Config) -> None:
    for r in res.rows:
        if r.kind != "cash" or not r.outgoing:
            continue
        if abs(r.amount) >= cfg.large:
            _flag(res, r, "large cash withdrawal", "high", f"cash withdrawal of {abs(r.amount):,.2f}")
        if r.channel == "branch":
            _flag(res, r, "cash withdrawn at branch", "medium", f"branch withdrawal of {abs(r.amount):,.2f}")


def rule_unusual_amount(res: Result, cfg: Config) -> None:
    out = [r for r in res.rows if r.outgoing and not r.own and r.kind in ("transfer", "cash")]
    if len(out) < 5:
        return
    values = [float(abs(r.amount)) for r in out]
    mean, sd = statistics.mean(values), statistics.pstdev(values)
    threshold = max(float(cfg.large), mean + 3 * sd)
    for r in out:
        if float(abs(r.amount)) > threshold:
            _flag(res, r, "unusual amount", "medium",
                  f"{abs(r.amount):,.2f} is well above this statement's typical outgoing amount ({mean:,.2f})")


def rule_new_payee_burst(res: Result, cfg: Config) -> None:
    first_times: list[Row] = []
    seen: set[str] = set()
    for r in _external_payments(res.rows):
        if r.payee_key not in seen:
            seen.add(r.payee_key)
            first_times.append(r)
    for r in first_times:
        window = [x for x in first_times if 0 <= (x.when - r.when).days <= cfg.burst_days]
        if len(window) >= cfg.burst_count:
            for x in window:
                _flag(res, x, "burst of new payees", "medium",
                      f"{len(window)} new payees within {cfg.burst_days} days")


def rule_pass_through(res: Result, cfg: Config) -> None:
    credits = [r for r in res.rows if r.amount > 0 and not r.own and abs(r.amount) >= cfg.small]
    for cr in credits:
        for out in res.rows:
            if not out.outgoing or out.own:
                continue
            gap = (out.when - cr.when).days
            if 0 <= gap <= cfg.passthrough_days and Decimal("0.8") * cr.amount <= abs(out.amount) <= Decimal("1.05") * cr.amount:
                _flag(res, cr, "money in then out", "medium",
                      f"{cr.amount:,.2f} came in and {abs(out.amount):,.2f} went out {gap} day(s) later")
                _flag(res, out, "money in then out", "medium",
                      f"{abs(out.amount):,.2f} went out {gap} day(s) after {cr.amount:,.2f} came in")


def rule_takeover_signs(res: Result, cfg: Config) -> None:
    """Signs the research links to app takeover or a cloned card cashed overseas."""
    for r in res.rows:
        if not r.outgoing or r.own:
            continue
        if r.channel == "cardless":
            _flag(res, r, "cardless cash withdrawal", "high",
                  "cash taken with a cardless code, no card used: a sign someone got into your banking app")
        if r.overseas and r.kind == "cash":
            _flag(res, r, "overseas cash withdrawal", "high",
                  "cash withdrawn overseas: a sign of a copied card")
        elif r.overseas:
            _flag(res, r, "overseas transaction", "medium", "overseas transaction")
        if r.wallet:
            _flag(res, r, "phone wallet payment", "medium",
                  "paid with a phone wallet (Apple/Google Pay): check your card wasn't added to someone else's phone")


def scan(rows: list[Row], cfg: Optional[Config] = None) -> Result:
    cfg = cfg or Config()
    res = Result(rows=rows)
    for rule in (rule_repeated_small, rule_escalating, rule_new_payee_large, rule_cash,
                 rule_unusual_amount, rule_new_payee_burst, rule_pass_through, rule_takeover_signs):
        rule(res, cfg)
    return res




# ---------- receipts ----------

def read_receipts(paths: Iterable[Path], us_dates: bool = False) -> tuple[list[extract.Receipt], list[str]]:
    receipts, problems = [], []
    for p in paths:
        try:
            receipts.append(extract.receipt_from_file(p, us_dates))
        except (extract.MissingTool, ValueError) as exc:
            problems.append(f"{p.name}: {exc}")
    return receipts, problems


def _receipt_links(receipt: extract.Receipt, rows: list[Row]) -> tuple[list[int], list[int]]:
    """(rows with the same date and amount, rows on the same date)."""
    if receipt.when is None:
        return [], []
    same_day = [r.idx for r in rows if r.when == receipt.when]
    same_amount = [r.idx for r in rows if r.when == receipt.when and receipt.total is not None
                   and abs(r.amount) == receipt.total]
    return same_amount, same_day


# ---------- output ----------

def write_folder(res: Result, out_dir: Path, receipts: Iterable[extract.Receipt] = (),
                 stats: Optional[dict[str, tuple[int, int]]] = None,
                 problems: Iterable[str] = ()) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    flagged = res.flagged()
    receipts = list(receipts)

    csv_path = out_dir / "flagged_transactions.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["severity", "date", "amount", "kind", "payee", "description", "reasons", "source", "check"])
        for r in flagged:
            w.writerow([res.top_severity(r.idx), r.when.isoformat(), f"{r.amount:.2f}", r.kind, r.payee_label,
                        r.description, "; ".join(f.reason for f in res.flags[r.idx]), r.source, r.note])

    all_path = out_dir / "all_transactions.csv"
    with all_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "amount", "kind", "payee", "description", "flagged", "source", "check"])
        for r in res.rows:
            w.writerow([r.when.isoformat(), f"{r.amount:.2f}", r.kind, r.payee_label, r.description,
                        res.top_severity(r.idx) if r.idx in res.flags else "", r.source, r.note])

    payee_path = out_dir / "by_payee.csv"
    payees: dict[str, list[Row]] = defaultdict(list)
    for r in flagged:
        payees[r.payee_key or r.payee_label].append(r)
    with payee_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["payee", "flagged_count", "total", "first", "last", "highest_severity"])
        for _, items in sorted(payees.items(), key=lambda kv: sum(x.amount for x in kv[1])):
            total = sum((x.amount for x in items), Decimal("0"))
            top = max((res.top_severity(x.idx) for x in items), key=lambda s: SEVERITY_RANK[s])
            w.writerow([items[0].payee_label, len(items), f"{total:.2f}",
                        min(x.when for x in items).isoformat(), max(x.when for x in items).isoformat(), top])

    evidence = []
    if receipts:
        (out_dir / "evidence").mkdir(exist_ok=True)
    for i, rc in enumerate(receipts, start=1):
        img = ""
        try:
            img = f"evidence/receipt-{i:02d}.jpg"
            extract.render_preview(rc.path, out_dir / img)
        except Exception as exc:  # a preview is a convenience; keep going without it
            print(f"warning: {rc.path.name}: could not make a preview ({exc})", file=sys.stderr)
            img = ""
        same_amount, same_day = _receipt_links(rc, res.rows)
        missing = [name for name, v in (("date", rc.when), ("total", rc.total)) if v is None]
        evidence.append({
            "id": i, "img": img, "file": rc.path.name, "merchant": rc.merchant,
            "date": rc.when.isoformat() if rc.when else "", "time": rc.time,
            "total": f"{rc.total:.2f}" if rc.total is not None else "", "card": rc.card_last4,
            "note": ("could not read the " + " or ".join(missing) + " - check") if missing else "read from a picture - check",
            "sameAmount": same_amount, "sameDay": same_day,
        })

    html_path = out_dir / "report.html"
    html_path.write_text(_render_html(res, evidence, stats or {}, list(problems)), encoding="utf-8")
    return {"report": html_path, "transactions": csv_path, "all": all_path, "payees": payee_path}


def _report_data(res: Result, evidence: list[dict], stats: dict, problems: list[str]) -> dict:
    rows = []
    for r in res.rows:
        flags = res.flags.get(r.idx, [])
        rows.append({
            "id": r.idx, "date": r.when.isoformat(), "amount": f"{r.amount:.2f}", "kind": r.kind,
            "channel": r.channel, "payee": r.payee_label, "desc": r.description, "source": r.source,
            "note": r.note, "own": r.own, "overseas": r.overseas, "wallet": r.wallet,
            "sev": res.top_severity(r.idx) if flags else "",
            "reasons": [f.reason for f in flags],
        })
    files = [{"name": n, "read": a, "dupes": b} for n, (a, b) in stats.items()]
    return {"rows": rows, "receipts": evidence, "generated": date.today().isoformat(),
            "files": files, "problems": problems}


def _render_html(res: Result, evidence: list[dict], stats: Optional[dict] = None,
                 problems: Optional[list[str]] = None) -> str:
    data = json.dumps(_report_data(res, evidence, stats or {}, problems or [])).replace("</", "<\\/")
    return (_TEMPLATE.replace("/*DATA*/null", data))


_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Statement review</title>
<style>
:root{--bg:#fff;--fg:#1d1d1f;--muted:#5f6368;--line:#dcdde0;--panel:#f5f6f7;--accent:#1a5fb4;
--high:#b42318;--medium:#b54708;--pick:#fff4d6}
@media (prefers-color-scheme: dark){:root{--bg:#121212;--fg:#ececec;--muted:#a0a4a8;--line:#33363a;
--panel:#1d1f22;--accent:#78aeed;--high:#f97066;--medium:#fdb022;--pick:#3a2f12}}
*{box-sizing:border-box}
body{font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;padding:16px;color:var(--fg);background:var(--bg)}
h1{font-size:22px;margin:0 0 4px} h2{font-size:18px;margin:28px 0 8px}
.muted{color:var(--muted)} .wrap{max-width:1200px;margin:0 auto}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0}
button,select,input,textarea{font:inherit;color:inherit}
button{background:var(--accent);color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer}
button.secondary{background:transparent;color:var(--accent);border:1px solid var(--accent)}
select,input,textarea{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:6px 8px}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:8px}
.scroll table{min-width:760px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{background:var(--panel);position:sticky;top:0}
td.num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
tr.picked td{background:var(--pick)}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;color:#fff;white-space:nowrap}
.badge.high{background:var(--high)} .badge.medium{background:var(--medium)}
.note{color:var(--medium);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px}
.card{border:1px solid var(--line);border-radius:8px;padding:10px;background:var(--panel)}
.card img{width:100%;max-height:260px;object-fit:contain;background:#fff;border-radius:4px}
.form{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}
.form label{display:flex;flex-direction:column;font-size:13px;color:var(--muted);gap:3px}
.form label input,.form label select,.form label textarea{color:var(--fg)}
.wide{grid-column:1/-1}
.warn{border:1px solid var(--medium);border-radius:8px;padding:8px 12px;margin:8px 0}
.files{font-size:13px;margin:4px 0 0;padding-left:18px}
details.add{margin:12px 0;border:1px solid var(--line);border-radius:8px;padding:10px 12px}
details.add summary{cursor:pointer;color:var(--accent)} details.add .form{margin:10px 0}
td input,td select{width:100%;min-width:0;padding:4px 6px} td .acts{display:flex;gap:6px;flex-wrap:wrap}
button.small{padding:3px 10px;font-size:13px}
.fixed{color:var(--accent);font-size:12px}
#police{display:none;background:#fff;color:#000;padding:24px;border:1px solid var(--line);border-radius:8px;margin-top:16px}
#police h1{font-size:20px} #police table{font-size:13px} #police th{background:#eee;color:#000;position:static}
#police .details th{width:38%}
#police td,#police th{border-bottom:1px solid #ccc} #police .ev{display:flex;gap:12px;margin:8px 0;page-break-inside:avoid}
#police .ev img{width:180px;max-height:240px;object-fit:contain;border:1px solid #ccc}
.sig{display:flex;gap:40px;margin-top:40px}.sig div{flex:1;border-top:1px solid #000;padding-top:4px;font-size:13px}
#letter{display:none;background:#fff;color:#000;padding:28px;border:1px solid var(--line);border-radius:8px;margin-top:16px;line-height:1.5}
#letter table{font-size:13px;margin:8px 0} #letter th{background:#eee;color:#000;position:static}
#letter td,#letter th{border-bottom:1px solid #ccc} #letter ol{padding-left:22px} #letter p{margin:8px 0}
#letter .from{text-align:right;font-size:14px} #letter .tip{background:#fff4d6;border:1px solid #e0b84f;border-radius:6px;padding:8px 12px;font-size:14px}
@media screen and (max-width:700px){#police table,#letter table{display:block;overflow-x:auto;max-width:100%}
#police,#letter{padding:14px}}
.today{border:2px solid var(--high);border-radius:10px;padding:10px 14px;margin:14px 0}
.today ol{margin:6px 0;padding-left:22px}
#diagnosis .card{margin:10px 0} #diagnosis h3{margin:0 0 4px;font-size:16px} #diagnosis ul{margin:6px 0;padding-left:20px}
@media print{body{padding:0;background:#fff}.no-print,#letter .tip{display:none!important}#police,#letter{display:none!important}
body.p-police #police,body.p-letter #letter{display:block!important;border:0;padding:0}}
</style></head>
<body><div class="wrap">

<div class="no-print">
<h1>Statement review</h1>
<p class="muted" id="summary"></p>
<p class="muted">Flags are prompts to check, not proof. Rows marked <span class="note">check</span> were read from a picture or
had to be guessed. Compare them with your original statement, and press <b>Fix</b> to correct anything read wrongly.</p>
<div id="filesPanel"></div>
<div class="today"><b>Do these today</b>
<ol>
  <li>Lock your card in your banking app, then call the fraud line on the back of your card.</li>
  <li>Tell the bank in writing that you dispute each withdrawal you didn't make. Use <b>Make bank letter</b> at the bottom of this page.</li>
  <li>Ask the bank to keep the ATM and branch CCTV now. It is only kept for a short time.</li>
  <li>Change your PIN and your banking and email passwords.</li>
  <li>Report it to police: cyber.gov.au (ReportCyber), the Police Assistance Line 131 444 in NSW and Victoria, or your local station.</li>
  <li>If cash was taken over a branch counter, call IDCARE on 1800 595 160 (free).</li>
</ol>
<span class="muted">Never give your PIN or a code to anyone who calls you, even if they say they are the bank or police.</span></div>

<h2>1. Tick the transactions you did not make</h2>
<div class="bar">
  <label>Show <select id="filter">
    <option value="cash">Cash withdrawals</option>
    <option value="flagged">Flagged</option>
    <option value="out">All money out</option>
    <option value="all">Everything</option>
    <option value="picked">Ticked only</option>
  </select></label>
  <input id="search" type="search" placeholder="Search description" aria-label="Search">
  <span id="pickedInfo" class="muted"></span>
</div>
<div class="scroll"><table>
<thead><tr><th>Not me</th><th>Date</th><th>Amount</th><th>Description</th><th>Why flagged</th><th>From file</th><th></th></tr></thead>
<tbody id="rows"></tbody></table></div>
<details class="add"><summary>Add a transaction that is missing</summary>
<div class="form">
  <label>Date<input type="date" id="addDate"></label>
  <label>Amount taken out<input id="addAmount" inputmode="decimal" placeholder="e.g. 500.00"></label>
  <label>Type<select id="addKind"><option value="cash">Cash withdrawal</option><option value="transfer">Transfer</option>
    <option value="other">Card / other</option></select></label>
  <label class="wide">Description, as on the statement<input id="addDesc" placeholder="e.g. ATM WITHDRAWAL 0231 CENTRAL ST PERTH"></label>
</div>
<button id="addBtn">Add it and tick "Not me"</button> <span id="addMsg" class="note"></span>
</details>
<div id="diagnosis"></div>

<h2>2. Receipts and screenshots</h2>
<p class="muted" id="evHelp"></p>
<div class="grid" id="evidence"></div>

<h2>3. Your details</h2>
<div class="form" id="form">
  <label>Full name<input data-k="name"></label>
  <label>Phone or email<input data-k="contact"></label>
  <label>Address<input data-k="address"></label>
  <label>Bank<input data-k="bank" placeholder="e.g. Commonwealth Bank"></label>
  <label>Account or card (last 4 digits only)<input data-k="last4" maxlength="4" inputmode="numeric"></label>
  <label>Do you still have the card?<select data-k="card"><option></option><option>Yes, it is still with me</option>
    <option>No, it was lost or stolen</option><option>Not sure</option></select></label>
  <label>Has anyone else used your card or known your PIN?<select data-k="pin"><option></option><option>No</option>
    <option>Yes (explain below)</option><option>Not sure</option></select></label>
  <label>Date you noticed<input data-k="noticed" type="date"></label>
  <label>Bank fraud reference number<input data-k="bankref"></label>
  <label>Police report number (if you have one)<input data-k="policeref"></label>
  <label class="wide">Where you were when these happened<textarea data-k="where" rows="3"
    placeholder="e.g. At work on site in Kalgoorlie 10-14 Nov, see receipts"></textarea></label>
  <label class="wide">Anything else (lost wallet, strange texts or calls, who might have access)<textarea data-k="other" rows="3"></textarea></label>
</div>

<div class="bar" style="margin-top:20px">
  <button id="make">Make police list</button>
  <button id="print" class="secondary" disabled>Print or save police list</button>
  <button id="makeLetter">Make bank letter</button>
  <button id="printLetter" class="secondary" disabled>Print or save letter</button>
  <button id="copyLetter" class="secondary" disabled>Copy letter text</button>
  <button id="csv" class="secondary">Download ticked rows (CSV)</button>
  <button id="clear" class="secondary">Start again</button>
</div>
</div>

<section id="police" aria-label="Police list"></section>
<section id="letter" aria-label="Bank dispute letter"></section>
</div>

<script>
const DATA = /*DATA*/null;
const KEY = "statement-review-v1:" + DATA.rows.length + ":" + (DATA.rows[0] ? DATA.rows[0].date : "");
let state = {notMe: {}, evidence: {}, form: {}, edits: {}, added: []};
try { const s = JSON.parse(localStorage.getItem(KEY) || "null"); if (s) state = Object.assign(state, s); } catch (e) {}
function save(){ try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {} }

const money = n => Math.abs(Number(n)).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
function el(tag, attrs, ...kids){
  const e = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs||{})) { if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v); }
  for (const k of kids.flat()) if (k != null) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
const fmtDate = iso => { if (!iso) return ""; const [y,m,d] = iso.split("-"); return `${d}/${m}/${y}`; };
const KIND_LABEL = {cash: "Cash withdrawal", transfer: "Transfer", other: "Card / other"};
function allRows(){
  const base = DATA.rows.map(r => state.edits[r.id] ? Object.assign({}, r, state.edits[r.id], {edited: true}) : r);
  const added = state.added.map(a => Object.assign({sev: "", reasons: [], note: "", channel: "", source: "added by me", added: true}, a));
  return base.concat(added).sort((a, b) => a.date < b.date ? -1 : a.date > b.date ? 1 : 0);
}
const picked = () => allRows().filter(r => state.notMe[r.id]);
function parseAmount(text){
  const t = String(text || "").replace(/[$,\s]/g, "");
  return /^\d+(\.\d{1,2})?$/.test(t) && Number(t) > 0 ? Number(t).toFixed(2) : null;
}

function filesPanel(){
  const box = document.getElementById("filesPanel"); box.replaceChildren();
  if (DATA.files.length) box.append(el("div", {class: "muted", text: "Files read:"}),
    el("ul", {class: "files"}, ...DATA.files.map(f => el("li", {text: `${f.name}: ${f.read} transactions` +
      (f.dupes ? ` (${f.dupes} also in another file, shown once)` : "")}))));
  if (DATA.problems.length) box.append(el("div", {class: "warn"}, el("b", {text: "Some files could not be read fully:"}),
    el("ul", {class: "files"}, ...DATA.problems.map(p => el("li", {text: p})))));
}

function kinds(rows){
  return {
    atm: rows.filter(r => r.kind === "cash" && r.channel !== "branch" && r.channel !== "cardless"),
    branch: rows.filter(r => r.channel === "branch"),
    takeover: rows.filter(r => r.channel === "cardless" || r.wallet || r.kind === "transfer"),
    overseas: rows.filter(r => r.overseas),
  };
}
const sumOf = rows => rows.reduce((s, r) => s + Math.abs(Number(r.amount)), 0);
function isoLocal(d){ return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
function addDays(n){ const d = new Date(); d.setDate(d.getDate() + n); return isoLocal(d); }

function renderDiagnosis(){
  const box = document.getElementById("diagnosis"); box.replaceChildren(el("h2", {text: "What probably happened"}));
  const p = picked();
  if (!p.length){ box.append(el("p", {class: "muted", text: "Tick the transactions you didn't make. This will then show the likely cause and what to ask your bank."})); return; }
  const k = kinds(p), card = state.form.card || "";
  const items = [];
  if (k.atm.length){
    const what = card.startsWith("Yes")
      ? "Looks like card skimming: your card was probably copied at an ATM or shop and your PIN filmed. A correct PIN does not prove you gave it away."
      : card.startsWith("No")
        ? "Your card is missing, so it may have been lost or stolen and used with your PIN. Tell the bank when you last had it."
        : "If you still have your card, this looks like card skimming (your card was copied). Answer \"Do you still have the card?\" in step 3.";
    items.push([`ATM withdrawals: ${k.atm.length} ($${money(sumOf(k.atm))})`, what, [
      "Ask the bank, for each one: the ATM's ID and address, the exact time, whether the card was read by chip or magnetic stripe, and whether the PIN was right.",
      "Ask whether other customers reported fraud at the same ATMs.",
      "Think back 1 to 6 weeks before the first one: list every ATM and servo where you used the card."]]);
  }
  if (k.overseas.length) items.push([`Overseas transactions: ${k.overseas.length} ($${money(sumOf(k.overseas))})`,
    "Money taken overseas while you were in Australia points to a copied card.", [
      "Your roster, site sign-in records or flight bookings prove you were not there.",
      "Turn off overseas use in your banking app's card settings."]]);
  if (k.branch.length) items.push([`Branch counter withdrawals: ${k.branch.length} ($${money(sumOf(k.branch))})`,
    "Looks like someone pretended to be you at a branch, using fake ID with your real details. This is identity theft.", [
      "Ask the bank for the withdrawal slip, the signature, the teller, and exactly what ID was shown and recorded.",
      "Call IDCARE on 1800 595 160 (free) and ask Equifax, Experian and illion for a credit ban.",
      "Branch withdrawals may come under different refund rules. Get free legal advice if the bank says no."]]);
  if (k.takeover.length) items.push([`Cardless cash, phone wallet or transfers: ${k.takeover.length} ($${money(sumOf(k.takeover))})`,
    "Looks like someone got into your banking app or phone number, or added your card to their phone.", [
      "Change your banking and email passwords now and log out other devices.",
      "Ask the bank for any changes to your phone, email, address, devices, limits or cards in the last 3 months.",
      "If your phone showed \"No service\" for no reason, call your phone company: it may be a SIM swap."]]);
  if (k.atm.length && k.branch.length) box.append(el("div", {class: "warn",
    text: "You have both ATM and branch withdrawals. That can mean two separate frauds, or one group with both your card details and your identity. Check your banking app for changed contact details and new devices."}));
  for (const [head, what, steps] of items)
    box.append(el("div", {class: "card"}, el("h3", {text: head}), el("p", {text: what}), el("ul", {}, ...steps.map(t => el("li", {text: t})))));
  box.append(el("p", {class: "muted", text: "This is a guide from what the statement shows, not proof. The bank can see exactly how each withdrawal was made."}));
}

function summary(){
  const flagged = DATA.rows.filter(r => r.sev).length;
  document.getElementById("summary").textContent =
    `${DATA.rows.length} transactions read, ${flagged} flagged, ${DATA.receipts.length} receipts or screenshots.`;
  const p = picked(); const total = p.reduce((s,r) => s + Math.abs(Number(r.amount)), 0);
  document.getElementById("pickedInfo").textContent = p.length ? `${p.length} ticked, total ${money(total)}` : "";
  renderDiagnosis();
}

function renderRows(){
  const f = document.getElementById("filter").value;
  const q = document.getElementById("search").value.trim().toLowerCase();
  const body = document.getElementById("rows"); body.replaceChildren();
  const list = allRows().filter(r => {
    if (q && !r.desc.toLowerCase().includes(q)) return false;
    if (f === "cash") return r.kind === "cash" && Number(r.amount) < 0;
    if (f === "flagged") return !!r.sev;
    if (f === "out") return Number(r.amount) < 0;
    if (f === "picked") return !!state.notMe[r.id];
    return true;
  });
  if (!list.length) body.append(el("tr", {}, el("td", {colspan: 7, class: "muted", text: "Nothing to show with this filter."})));
  for (const r of list){
    if (editing === r.id){ body.append(editorRow(r)); continue; }
    const box = el("input", {type: "checkbox", "aria-label": "Not me: " + r.desc});
    box.checked = !!state.notMe[r.id];
    box.addEventListener("change", () => { if (box.checked) state.notMe[r.id] = true; else delete state.notMe[r.id];
      tr.classList.toggle("picked", box.checked); save(); summary(); });
    const why = el("td", {}, r.sev ? el("span", {class: "badge " + r.sev, text: r.sev}) : null,
      ...r.reasons.map(x => el("div", {text: x})));
    const tr = el("tr", {class: state.notMe[r.id] ? "picked" : ""},
      el("td", {}, box), el("td", {text: fmtDate(r.date)}),
      el("td", {class: "num", text: (Number(r.amount) < 0 ? "-" : "+") + money(r.amount)}),
      el("td", {}, r.desc,
        r.edited ? el("div", {class: "fixed", text: "corrected by you"}) : r.note ? el("div", {class: "note", text: "check: " + r.note}) : null),
      why, el("td", {class: "muted", text: r.source}),
      el("td", {}, el("button", {class: "secondary small", type: "button", "aria-label": "Fix " + r.desc}, "Fix")));
    tr.lastChild.firstChild.addEventListener("click", () => { editing = r.id; renderRows(); });
    body.append(tr);
  }
}

let editing = null;
function editorRow(r){
  const date = el("input", {type: "date", value: r.date, "aria-label": "Date"});
  const amt = el("input", {value: money(r.amount).replace(/,/g, ""), inputmode: "decimal", "aria-label": "Amount"});
  const dir = el("select", {"aria-label": "Money in or out"}, el("option", {value: "out", text: "Out"}), el("option", {value: "in", text: "In"}));
  dir.value = Number(r.amount) < 0 ? "out" : "in";
  const desc = el("input", {value: r.desc, "aria-label": "Description"});
  const msg = el("div", {class: "note"});
  const saveBtn = el("button", {class: "small", type: "button"}, "Save");
  const cancel = el("button", {class: "secondary small", type: "button"}, "Cancel");
  const acts = el("div", {class: "acts"}, saveBtn, cancel);
  saveBtn.addEventListener("click", () => {
    const a = parseAmount(amt.value);
    if (!date.value || !a || !desc.value.trim()){ msg.textContent = "Enter a date, an amount like 500.00, and a description."; return; }
    const change = {date: date.value, amount: (dir.value === "out" ? "-" : "") + a, desc: desc.value.trim()};
    if (r.added){ Object.assign(state.added.find(x => x.id === r.id), change); }
    else state.edits[r.id] = change;
    editing = null; save(); renderRows(); summary();
  });
  cancel.addEventListener("click", () => { editing = null; renderRows(); });
  if (r.edited){ const undo = el("button", {class: "secondary small", type: "button"}, "Undo fix");
    undo.addEventListener("click", () => { delete state.edits[r.id]; editing = null; save(); renderRows(); summary(); }); acts.append(undo); }
  if (r.added){ const del = el("button", {class: "secondary small", type: "button"}, "Remove");
    del.addEventListener("click", () => { state.added = state.added.filter(x => x.id !== r.id); delete state.notMe[r.id];
      editing = null; save(); renderRows(); summary(); }); acts.append(del); }
  return el("tr", {class: "picked"}, el("td", {}), el("td", {}, date), el("td", {}, dir, amt),
    el("td", {colspan: 3}, desc, msg), el("td", {}, acts));
}

function addTransaction(){
  const msg = document.getElementById("addMsg");
  const date = document.getElementById("addDate").value, a = parseAmount(document.getElementById("addAmount").value);
  const desc = document.getElementById("addDesc").value.trim(), kind = document.getElementById("addKind").value;
  if (!date || !a || !desc){ msg.textContent = "Enter a date, an amount like 500.00, and a description."; return; }
  const id = "a" + Date.now();
  const channel = kind !== "cash" ? "" : /\bCARD\s?LESS\b/i.test(desc) ? "cardless"
    : /\b(BRANCH|OVER THE COUNTER|OTC|TELLER)\b/i.test(desc) ? "branch" : /\bATM\b/i.test(desc) ? "atm" : "";
  state.added.push({id, date, amount: "-" + a, desc, kind, channel, payee: desc.slice(0, 40),
    wallet: /\b(APPLE ?PAY|GOOGLE ?PAY|SAMSUNG ?PAY|DIGITAL WALLET|MOBILE WALLET)\b/i.test(desc),
    overseas: /\b(INTL|INTERNATIONAL|OVERSEAS|FOREIGN|FX FEE)\b/i.test(desc)});
  state.notMe[id] = true; save();
  for (const k of ["addDate", "addAmount", "addDesc"]) document.getElementById(k).value = "";
  msg.textContent = "Added and ticked.";
  document.getElementById("filter").value = "picked"; renderRows(); summary();
}

function renderEvidence(){
  const box = document.getElementById("evidence"); box.replaceChildren();
  document.getElementById("evHelp").textContent = DATA.receipts.length
    ? "Tick the ones that show where you really were, or that prove a transaction. Ticked items go into the police list."
    : "No receipts or screenshots were added. Put photos in private/inbox/receipts/ and run the scan again.";
  for (const ev of DATA.receipts){
    const include = el("input", {type: "checkbox"}); include.checked = !!state.evidence[ev.id];
    include.addEventListener("change", () => { if (include.checked) state.evidence[ev.id] = true; else delete state.evidence[ev.id]; save(); });
    const links = [];
    if (ev.sameAmount.length) links.push("Same date and amount as a transaction on your statement.");
    else if (ev.sameDay.length) links.push(`Same day as ${ev.sameDay.length} statement transaction(s).`);
    box.append(el("div", {class: "card"},
      ev.img ? el("img", {src: ev.img, alt: "Receipt " + ev.file}) : el("div", {class: "muted", text: "(no preview)"}),
      el("div", {}, el("b", {text: ev.merchant || ev.file})),
      el("div", {class: "muted", text: [fmtDate(ev.date), ev.time, ev.total ? "$" + money(ev.total) : "", ev.card ? "card ..." + ev.card : ""].filter(Boolean).join("  ·  ")}),
      ...links.map(t => el("div", {text: t})),
      el("div", {class: "note", text: ev.note}),
      el("label", {}, include, " Include in police list"),
      el("div", {class: "muted", text: ev.file})));
  }
}

function bindForm(){
  for (const input of document.querySelectorAll("#form [data-k]")){
    input.value = state.form[input.dataset.k] || "";
    const update = () => { state.form[input.dataset.k] = input.value; save(); renderDiagnosis(); };
    input.addEventListener("input", update); input.addEventListener("change", update);
  }
}

function makePolice(){
  const p = picked();
  if (!p.length){ alert("Tick at least one transaction you did not make first."); return; }
  const F = state.form, total = p.reduce((s,r) => s + Math.abs(Number(r.amount)), 0);
  const rowsT = el("table", {},
    el("thead", {}, el("tr", {}, ...["#","Date","Amount","Description (as on statement)","Type","Source document"].map(h => el("th", {text: h})))),
    el("tbody", {}, ...p.map((r,i) => el("tr", {},
      el("td", {text: i+1}), el("td", {text: fmtDate(r.date)}), el("td", {class: "num", text: "$" + money(r.amount)}),
      el("td", {text: r.desc}), el("td", {text: r.kind === "cash" ? (r.channel === "branch" ? "Branch cash withdrawal" : "Cash withdrawal") : KIND_LABEL[r.kind] || "Card / other"}),
      el("td", {text: r.source + (r.edited ? " (corrected by me)" : "")})))),
    el("tfoot", {}, el("tr", {}, el("td", {}), el("td", {}, el("b", {text: "Total"})),
      el("td", {class: "num"}, el("b", {text: "$" + money(total)})), el("td", {colspan: 3}))));
  const detail = [["Name", F.name], ["Contact", F.contact], ["Address", F.address], ["Bank", F.bank],
    ["Account / card (last 4)", F.last4], ["Card still with me", F.card], ["Anyone else used card or knew PIN", F.pin],
    ["Date noticed", fmtDate(F.noticed)], ["Bank fraud reference", F.bankref], ["Police report number", F.policeref]];
  const dates = p.map(r => r.date).sort();
  const evs = DATA.receipts.filter(e => state.evidence[e.id]);
  const police = document.getElementById("police");
  police.replaceChildren(...[
    el("h1", {text: "Unauthorised bank transactions"}),
    el("p", {text: `${p.length} transaction(s) between ${fmtDate(dates[0])} and ${fmtDate(dates[dates.length-1])}, total $${money(total)}. Prepared ${fmtDate(DATA.generated)}.`}),
    el("table", {class: "details"}, el("tbody", {}, ...detail.filter(([,v]) => v).map(([k,v]) => el("tr", {}, el("th", {text: k}), el("td", {text: v}))))),
    el("h2", {text: "Transactions I did not make or authorise"}), rowsT,
    F.where ? el("div", {}, el("h2", {text: "Where I was"}), el("p", {text: F.where})) : null,
    F.other ? el("div", {}, el("h2", {text: "Other information"}), el("p", {text: F.other})) : null,
    evs.length ? el("h2", {text: "Supporting evidence"}) : null,
    ...evs.map(e => el("div", {class: "ev"}, e.img ? el("img", {src: e.img, alt: e.file}) : null,
      el("div", {}, el("b", {text: e.merchant || e.file}),
        el("div", {text: [fmtDate(e.date), e.time, e.total ? "$" + money(e.total) : ""].filter(Boolean).join("  ·  ")}),
        ...p.filter(r => e.date && r.date === e.date).map(r => el("div", {text:
          `Same day as disputed transaction ${p.indexOf(r) + 1}: $${money(r.amount)} ${r.desc}`})),
        el("div", {text: "File: " + e.file})))),
    el("h2", {text: "Declaration"}),
    el("p", {text: "I did not make, authorise or benefit from the transactions listed above. The details in this list are true to the best of my knowledge. Amounts are copied from my bank statements; the original statements are available."}),
    el("div", {class: "sig"}, el("div", {text: "Signature"}), el("div", {text: "Date"}))].filter(Boolean));
  police.style.display = "block";
  document.getElementById("print").disabled = false;
  document.body.className = "p-police";
  police.scrollIntoView({behavior: "smooth"});
}

let letterText = "";
function makeLetter(){
  const p = picked();
  if (!p.length){ alert("Tick at least one transaction you did not make first."); return; }
  const F = state.form, k = kinds(p), total = sumOf(p), due = addDays(30), today = isoLocal(new Date());
  const types = [k.atm.length || k.overseas.length ? "ATM" : "", k.branch.length ? "branch" : "",
                 k.takeover.length ? "electronic" : ""].filter(Boolean).join(", ").replace(/, ([^,]*)$/, " and $1");
  const subject = `Formal complaint and dispute: unauthorised ${types} transactions, account ending ${F.last4 || "____"}`;
  const evs = DATA.receipts.filter(e => state.evidence[e.id]);
  let intro = "I did not make or authorise the transactions listed below.";
  if ((F.card || "").startsWith("Yes")) intro += " I still have my card.";
  if (F.pin === "No") intro += " I have not told anyone my PIN and have not written it down.";
  if (F.where) intro += " Where I was at the time: " + F.where.trim().replace(/\.?$/, ".");
  if (evs.length || F.where) intro += " My supporting evidence is attached.";
  const asks = [`Refund the full amount of $${money(total)}.`,
    "Preserve all CCTV footage for each of these transactions, and confirm in writing that you have done so."];
  if (k.atm.length || k.overseas.length) asks.push(
    "For each ATM withdrawal, give me the terminal ID, its location, the exact time, how the card was read (chip or magnetic stripe) and whether the PIN was correct.",
    "Tell me whether other fraud has been reported at these ATMs.");
  if (k.branch.length) asks.push("For each branch withdrawal, give me the withdrawal slip, the signature, the teller ID and the ID documents that were shown and recorded.");
  asks.push("Tell me about any changes to my contact details, devices, limits or cards in the past three months.",
    `Give me a written final response within 30 calendar days, that is by ${fmtDate(due)}, as required by ASIC RG 271.`);
  const pinPara = "If you say I am liable because the correct PIN was used, please tell me which PIN rule you say I broke and what evidence shows that caused the loss. A correct PIN is not conclusive on its own.";
  const afcaPara = "If I do not receive a fair response within 30 days, I will take this complaint to the Australian Financial Complaints Authority (AFCA).";
  const refs = [F.policeref ? "Police report number: " + F.policeref : "Police report number: ________",
                F.bankref ? "Bank case number: " + F.bankref : "Bank case number: ________"];
  const fromLines = [F.name, F.address, F.contact].filter(Boolean);
  const typeOf = r => r.channel === "branch" ? "Branch counter" : r.channel === "cardless" ? "Cardless cash" : r.kind === "cash" ? "ATM" : r.wallet ? "Phone wallet" : KIND_LABEL[r.kind] || "Other";

  const letter = document.getElementById("letter");
  letter.replaceChildren(...[
    el("div", {class: "tip"}, `The bank must answer in writing by ${fmtDate(due)}. If it says no or doesn't answer, complain to AFCA (free): afca.org.au or 1800 931 678. Keep a copy of this letter.`),
    el("div", {class: "from"}, ...fromLines.map(l => el("div", {text: l})), el("div", {text: fmtDate(today)})),
    el("p", {text: `To: ${F.bank || "[your bank]"}, Complaints and Fraud team`}),
    el("p", {}, el("b", {text: "Subject: " + subject})),
    el("p", {text: intro}),
    el("table", {},
      el("thead", {}, el("tr", {}, ...["#", "Date", "Amount", "Type", "Description (as on statement)"].map(h => el("th", {text: h})))),
      el("tbody", {}, ...p.map((r, i) => el("tr", {}, el("td", {text: i + 1}), el("td", {text: fmtDate(r.date)}),
        el("td", {class: "num", text: "$" + money(r.amount)}), el("td", {text: typeOf(r)}), el("td", {text: r.desc})))),
      el("tfoot", {}, el("tr", {}, el("td", {}), el("td", {}, el("b", {text: "Total"})), el("td", {class: "num"}, el("b", {text: "$" + money(total)})), el("td", {colspan: 2})))),
    el("p", {text: "I dispute these as unauthorised transactions under the ePayments Code and the Banking Code of Practice. Please:"}),
    el("ol", {}, ...asks.map(a => el("li", {text: a}))),
    el("p", {text: pinPara}), el("p", {text: afcaPara}),
    ...refs.map(r => el("p", {text: r})),
    evs.length ? el("p", {text: "Attached: " + evs.map(e => e.merchant || e.file).join("; ") + "."}) : null,
    el("p", {text: "Yours sincerely,"}), el("p", {text: F.name || "________________"})].filter(Boolean));

  letterText = [...fromLines, fmtDate(today), "", `To: ${F.bank || "[your bank]"}, Complaints and Fraud team`, "",
    "Subject: " + subject, "", intro, "",
    ...p.map((r, i) => `${i + 1}. ${fmtDate(r.date)}  $${money(r.amount)}  ${typeOf(r)}  ${r.desc}`),
    `Total: $${money(total)}`, "",
    "I dispute these as unauthorised transactions under the ePayments Code and the Banking Code of Practice. Please:",
    ...asks.map((a, i) => `${i + 1}. ${a}`), "", pinPara, "", afcaPara, "", ...refs,
    ...(evs.length ? ["", "Attached: " + evs.map(e => e.merchant || e.file).join("; ") + "."] : []),
    "", "Yours sincerely,", F.name || ""].join("\n");

  letter.style.display = "block";
  document.body.className = "p-letter";
  document.getElementById("printLetter").disabled = false;
  document.getElementById("copyLetter").disabled = false;
  letter.scrollIntoView({behavior: "smooth"});
}

function copyLetter(){
  const btn = document.getElementById("copyLetter");
  const done = () => { btn.textContent = "Copied"; setTimeout(() => { btn.textContent = "Copy letter text"; }, 2000); };
  const fallback = () => { const t = el("textarea", {}); t.value = letterText; document.body.append(t); t.select();
    try { document.execCommand("copy"); done(); } catch (e) { alert("Could not copy. Select the letter and copy it by hand."); } t.remove(); };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(letterText).then(done, fallback);
  else fallback();
}

function downloadCsv(){
  const esc = v => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [["date","amount","description","type","source"].join(",")]
    .concat(picked().map(r => [r.date, r.amount, r.desc, r.kind, r.source].map(esc).join(",")));
  const a = el("a", {href: URL.createObjectURL(new Blob([lines.join("\n")], {type: "text/csv"})), download: "not_me_transactions.csv"});
  document.body.append(a); a.click(); a.remove();
}

document.getElementById("filter").addEventListener("change", renderRows);
document.getElementById("search").addEventListener("input", renderRows);
document.getElementById("make").addEventListener("click", makePolice);
document.getElementById("print").addEventListener("click", () => { document.body.className = "p-police"; window.print(); });
document.getElementById("makeLetter").addEventListener("click", makeLetter);
document.getElementById("printLetter").addEventListener("click", () => { document.body.className = "p-letter"; window.print(); });
document.getElementById("copyLetter").addEventListener("click", copyLetter);
document.getElementById("csv").addEventListener("click", downloadCsv);
document.getElementById("clear").addEventListener("click", () => {
  if (!confirm("Clear all ticks, fixes, added rows and the details you typed?")) return;
  state = {notMe: {}, evidence: {}, form: {}, edits: {}, added: []}; editing = null; save(); bindForm(); renderRows(); renderEvidence(); summary();
  document.getElementById("police").style.display = "none";
  document.getElementById("letter").style.display = "none";
});
if (!DATA.rows.some(r => r.kind === "cash" && Number(r.amount) < 0)) document.getElementById("filter").value = "flagged";
document.getElementById("addBtn").addEventListener("click", addTransaction);
bindForm(); filesPanel(); renderRows(); renderEvidence(); summary();
</script>
</body></html>
"""


# ---------- one complete scan ----------

@dataclass
class ScanOutcome:
    ok: bool
    message: str                            # one-line summary or the reason it failed
    files: dict[str, Path] = field(default_factory=dict)
    stats: dict[str, tuple[int, int]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    result: Optional[Result] = None
    receipts: list = field(default_factory=list)


def run_scan(statements: list[Path], receipt_files: list[Path], out_dir: Path,
             own_items: Iterable[str] = (), cfg: Optional[Config] = None, us_dates: bool = False,
             debits_positive: bool = False, problems: Optional[list[str]] = None) -> ScanOutcome:
    """Read statements and receipts, flag, and write the review folder."""
    problems = list(problems or [])
    if not statements:
        return ScanOutcome(False, "No statements were given. Supported: " + ", ".join(sorted(extract.SUPPORTED_EXT)),
                           problems=problems)
    stats: dict[str, tuple[int, int]] = {}
    rows = read_statements(statements, us_dates, debits_positive, own_items, problems, stats)
    receipts, more = read_receipts(receipt_files, us_dates)
    problems += more
    if not rows:
        return ScanOutcome(False, "No transactions could be read from the statements.", stats=stats,
                           problems=problems, receipts=receipts)
    res = scan(rows, cfg or Config())
    files = write_folder(res, out_dir, receipts, stats, problems)
    msg = (f"Read {len(rows)} transactions from {len(stats)} statement file(s) and "
           f"{len(receipts)} receipt(s). Flagged {len(res.flagged())}.")
    return ScanOutcome(True, msg, files, stats, problems, res, receipts)


# ---------- command line ----------

def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("inputs", nargs="*", type=Path,
                   help=f"statement files (CSV, PDF, screenshots) or folders; default {DEFAULT_INBOX}")
    p.add_argument("--receipt", action="append", default=[], type=Path,
                   help="a receipt photo, screenshot or PDF (repeatable)")
    p.add_argument("--own", action="append", default=[], help="one of your account numbers or names (repeatable)")
    p.add_argument("--out-dir", type=Path, default=Path("private/flagged"), help="where to write the review folder")
    p.add_argument("--large", type=Decimal, default=Decimal("1000"), help="amount treated as large")
    p.add_argument("--small", type=Decimal, default=Decimal("500"), help="amount treated as small")
    p.add_argument("--window-days", type=int, default=30, help="window for repeated small payments")
    p.add_argument("--us-dates", action="store_true", help="read dates as month/day")
    p.add_argument("--debits-positive", action="store_true", help="bank shows money out as positive numbers")
    args = p.parse_args(argv)

    inputs = args.inputs or [DEFAULT_INBOX]
    if not args.inputs and not DEFAULT_INBOX.exists():
        for sub in ("statements", "receipts"):
            (DEFAULT_INBOX / sub).mkdir(parents=True, exist_ok=True)
        print(f"Made {DEFAULT_INBOX.resolve()}/statements and /receipts.\n"
              "Put your statements (PDF, CSV or screenshots) and receipt photos there, then run this again.")
        return 0

    statements, receipt_files, problems = gather_inputs(inputs, args.receipt)
    if not statements:
        for msg in problems:
            print(f"warning: {msg}", file=sys.stderr)
        where = ", ".join(str(p.resolve()) for p in inputs)
        print(f"error: no statements found in {where}\n"
              f"Supported: {', '.join(sorted(extract.SUPPORTED_EXT))}", file=sys.stderr)
        return 2

    cfg = Config(large=args.large, small=args.small, window_days=args.window_days)
    out = run_scan(statements, receipt_files, args.out_dir, args.own, cfg, args.us_dates,
                   args.debits_positive, problems)
    for msg in out.problems:
        print(f"warning: {msg}", file=sys.stderr)
    if not out.ok:
        print(f"error: {out.message}", file=sys.stderr)
        return 1
    res, files = out.result, out.files
    flagged = res.flagged()
    print(f"Read {len(res.rows)} transactions from {len(out.stats)} statement file(s) and {len(out.receipts)} receipt(s).")
    for name, (n, dupes) in out.stats.items():
        extra = f" ({dupes} already in another file, kept once)" if dupes else ""
        print(f"  {name}: {n} transactions{extra}")
    print(f"Flagged {len(flagged)}.")
    for r in flagged[:25]:
        print(f"  [{res.top_severity(r.idx):<6}] {r.when}  {r.amount:>12,.2f}  {r.payee_label[:40]:<40}  "
              f"{res.flags[r.idx][0].reason}")
    if len(flagged) > 25:
        print(f"  ... and {len(flagged) - 25} more in the report")
    print(f"\nOpen this in your browser to tick the ones that were not you and make the police list:\n  {files['report'].resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
