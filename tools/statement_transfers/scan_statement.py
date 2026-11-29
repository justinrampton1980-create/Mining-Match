#!/usr/bin/env python3
"""Scan a bank statement CSV for unusual transactions and write a review folder.

Looks at every row and flags:
  - repeated small payments to the same payee in a short window (possible splitting)
  - payments to the same payee that keep getting bigger (small -> large)
  - a large first payment to a payee not seen before in the statement
  - large cash withdrawals, and any cash withdrawal at a branch / over the counter
  - unusually large amounts compared with the rest of the statement
  - a burst of new payees in a few days
  - money in and then almost the same amount out within a few days

Output goes to a folder (default: private/flagged/):
  report.html            open in a browser: flagged rows, sorted by severity
  flagged_transactions.csv
  by_payee.csv           totals per payee, for every payee that was flagged

Nothing leaves your computer. Flags are prompts to check, not proof of fraud.

Example:
  python3 scan_statement.py private/statement.csv --own 063-000-12345678 --own "Jane Smith"
"""

from __future__ import annotations

import argparse
import csv
import html
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Optional

from statement_transfers import (
    _find_header,
    extract_destination,
    is_own_account,
    is_transfer,
    parse_amount,
    parse_date,
)

CASH_PATTERN = re.compile(r"\b(ATM|BRANCH|OVER THE COUNTER|OTC|TELLER|CASH WITHDRAWAL|CASH WDL|CASH)\b", re.IGNORECASE)
BRANCH_PATTERN = re.compile(r"\b(BRANCH|OVER THE COUNTER|OTC|TELLER)\b", re.IGNORECASE)
SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}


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

def read_rows(path: Path, us_dates: bool = False, debits_positive: bool = False,
              own_items: Iterable[str] = ()) -> list[Row]:
    own_items = list(own_items)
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
        description = cell("desc").strip()
        if when is None:
            print(f"warning: line {line_no}: unreadable date, skipped", file=sys.stderr)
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

        if CASH_PATTERN.search(description) and not is_transfer(description):
            kind = "cash"
            channel = "branch" if BRANCH_PATTERN.search(description) else "atm" if re.search(r"\bATM\b", description, re.I) else ""
            payee_key = f"cash:{channel or 'other'}"
            payee_label = {"branch": "Cash withdrawal at branch", "atm": "ATM withdrawal"}.get(channel, "Cash withdrawal")
            own = False
        elif is_transfer(description):
            kind = "transfer"
            channel = ""
            payee_key, payee_label = extract_destination(description)
            own = is_own_account(description, own_items)
        else:
            kind, channel, payee_key, payee_label, own = "other", "", "", description[:40], False

        rows.append(Row(len(rows), when, amount, description, kind, payee_key, payee_label, own, channel))

    rows.sort(key=lambda r: (r.when, r.idx))
    for i, r in enumerate(rows):
        r.idx = i
    return rows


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


def scan(rows: list[Row], cfg: Optional[Config] = None) -> Result:
    cfg = cfg or Config()
    res = Result(rows=rows)
    for rule in (rule_repeated_small, rule_escalating, rule_new_payee_large, rule_cash,
                 rule_unusual_amount, rule_new_payee_burst, rule_pass_through):
        rule(res, cfg)
    return res


# ---------- output ----------

def _severity_of(res: Result, idx: int) -> str:
    return res.top_severity(idx)


def write_folder(res: Result, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    flagged = res.flagged()

    csv_path = out_dir / "flagged_transactions.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["severity", "date", "amount", "kind", "payee", "description", "reasons"])
        for r in flagged:
            w.writerow([
                _severity_of(res, r.idx), r.when.isoformat(), f"{r.amount:.2f}", r.kind,
                r.payee_label, r.description, "; ".join(f.reason for f in res.flags[r.idx]),
            ])

    payee_path = out_dir / "by_payee.csv"
    payees: dict[str, list[Row]] = defaultdict(list)
    for r in flagged:
        payees[r.payee_key].append(r)
    with payee_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["payee", "flagged_count", "total", "first", "last", "highest_severity"])
        for key, items in sorted(payees.items(), key=lambda kv: sum(x.amount for x in kv[1])):
            total = sum((x.amount for x in items), Decimal("0"))
            top = max((_severity_of(res, x.idx) for x in items), key=lambda s: SEVERITY_RANK[s])
            w.writerow([items[0].payee_label, len(items), f"{total:.2f}",
                        min(x.when for x in items).isoformat(), max(x.when for x in items).isoformat(), top])

    html_path = out_dir / "report.html"
    html_path.write_text(_render_html(res, flagged), encoding="utf-8")
    return {"report": html_path, "transactions": csv_path, "payees": payee_path}


_CSS = """
body{font-family:system-ui,sans-serif;margin:16px;color:#1d1d1f;background:#fff}
h1{font-size:20px} table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}
th{background:#f4f4f5;position:sticky;top:0}
td.num{text-align:right;white-space:nowrap}
.badge{padding:2px 8px;border-radius:10px;font-size:12px;color:#fff;white-space:nowrap}
.high{background:#b42318}.medium{background:#b54708}.low{background:#667085}
.summary span{margin-right:16px}
@media (prefers-color-scheme: dark){body{background:#111;color:#eee}th{background:#222}th,td{border-color:#333}}
"""


def _render_html(res: Result, flagged: list[Row]) -> str:
    counts = {s: sum(1 for r in flagged if res.top_severity(r.idx) == s) for s in SEVERITY_RANK}
    rows_html = []
    for r in flagged:
        sev = res.top_severity(r.idx)
        reasons = "<br>".join(html.escape(f.reason) for f in res.flags[r.idx])
        rows_html.append(
            f"<tr><td><span class='badge {sev}'>{sev}</span></td>"
            f"<td>{r.when.isoformat()}</td>"
            f"<td class='num'>{r.amount:,.2f}</td>"
            f"<td>{html.escape(r.payee_label)}</td>"
            f"<td>{html.escape(r.description)}</td>"
            f"<td>{reasons}</td></tr>"
        )
    body = "\n".join(rows_html) or "<tr><td colspan='6'>Nothing flagged.</td></tr>"
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Statement review</title><style>{_CSS}</style></head><body>
<h1>Statement review</h1>
<p class="summary"><span><b>{len(res.rows)}</b> rows scanned</span>
<span><b>{len(flagged)}</b> flagged</span>
<span class="badge high">{counts['high']} high</span>
<span class="badge medium">{counts['medium']} medium</span></p>
<p>Flags are prompts to check the transaction, not proof of wrongdoing.</p>
<table><thead><tr><th>Severity</th><th>Date</th><th>Amount</th><th>Payee</th>
<th>Description</th><th>Why flagged</th></tr></thead><tbody>
{body}
</tbody></table></body></html>
"""


# ---------- command line ----------

def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("statement", type=Path, help="CSV export from your bank")
    p.add_argument("--own", action="append", default=[], help="one of your account numbers or names (repeatable)")
    p.add_argument("--out-dir", type=Path, default=Path("private/flagged"), help="where to write the review folder")
    p.add_argument("--large", type=Decimal, default=Decimal("1000"), help="amount treated as large")
    p.add_argument("--small", type=Decimal, default=Decimal("500"), help="amount treated as small")
    p.add_argument("--window-days", type=int, default=30, help="window for repeated small payments")
    p.add_argument("--us-dates", action="store_true", help="read dates as month/day")
    p.add_argument("--debits-positive", action="store_true", help="bank shows money out as positive numbers")
    args = p.parse_args(argv)

    if not args.statement.exists():
        print(f"error: {args.statement} not found", file=sys.stderr)
        return 2
    try:
        rows = read_rows(args.statement, args.us_dates, args.debits_positive, args.own)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    cfg = Config(large=args.large, small=args.small, window_days=args.window_days)
    res = scan(rows, cfg)
    files = write_folder(res, args.out_dir)
    flagged = res.flagged()
    print(f"Scanned {len(rows)} rows. Flagged {len(flagged)}.")
    for r in flagged[:25]:
        print(f"  [{res.top_severity(r.idx):<6}] {r.when}  {r.amount:>12,.2f}  {r.payee_label[:40]:<40}  "
              f"{res.flags[r.idx][0].reason}")
    if len(flagged) > 25:
        print(f"  ... and {len(flagged) - 25} more in the report")
    print(f"\nReview folder: {args.out_dir.resolve()}")
    print(f"Open: {files['report'].resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
