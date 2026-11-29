#!/usr/bin/env python3
"""Find transfers in a bank statement that went to other accounts.

Reads a CSV export from your bank, keeps the rows whose description looks like a
transfer, works out who the money went to (BSB + account number, IBAN, PayID, or the
name after "to"), leaves out transfers to accounts you list as your own, and groups
the rest by destination.

Nothing is sent anywhere. The script only reads the file you give it.

Examples:
  python statement_transfers.py statement.csv
  python statement_transfers.py statement.csv --own 063-000-12345678 --own "Jane Smith"
  python statement_transfers.py statement.csv --out transfers.csv --include-incoming
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Optional

DATE_KEYS = ("date", "transaction date", "posted", "posting date", "value date", "booking date")
DESC_KEYS = (
    "description", "narrative", "details", "memo", "payee", "transaction details",
    "particulars", "transaction description", "text",
)
AMOUNT_KEYS = ("amount", "transaction amount", "value")
DEBIT_KEYS = ("debit", "debit amount", "withdrawal", "withdrawals", "money out")
CREDIT_KEYS = ("credit", "credit amount", "deposit", "deposits", "money in")

DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y")
DATE_FORMATS_US = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%d %b %Y", "%d %B %Y")

# Words that mark a row as a transfer. Edit this list to match how your bank labels things.
TRANSFER_PATTERN = re.compile(
    r"\b(TRANSFER|TFR|TRF|PAYID|PAY ID|PAYTO|PAY TO|EFT|FAST|NPP|OSKO|ACH|"
    r"INTERNET TRANSFER|ONLINE TRANSFER|BANK TRANSFER|"
    r"TO A/C|TO ACCOUNT|WIRE|SWIFT)\b",
    re.IGNORECASE,
)
BSB_ACCOUNT = re.compile(r"\b(\d{3}-?\d{3})\s*[/ ]\s*(\d{5,10})\b")
IBAN = re.compile(r"\b([A-Z]{2}\d{2}[A-Z0-9]{10,30})\b")
ACCOUNT_LABEL = re.compile(r"\b(?:A/C|ACC|ACCT|ACCOUNT)\s*(?:NO\.?|NUMBER|#)?[:#]?\s*(\d{5,12})\b", re.IGNORECASE)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE = re.compile(r"\b(?:\+?61|0)4\d{2}[ -]?\d{3}[ -]?\d{3}\b")
TO_NAME = re.compile(r"\b(?:TO|PAY TO|PAYTO)\s+([A-Za-z][A-Za-z&'.\- ]{1,40}?)(?:\s{2,}|\s+(?:REF|REFERENCE|DESC|ON|\d)|$)", re.IGNORECASE)


@dataclass
class Transfer:
    when: date
    amount: Decimal          # negative = money out, positive = money in
    description: str
    destination_key: str
    destination_label: str
    own: bool = False
    raw: dict = field(default_factory=dict)

    @property
    def outgoing(self) -> bool:
        return self.amount < 0


@dataclass
class Group:
    key: str
    label: str
    count: int = 0
    total: Decimal = Decimal("0")
    first: Optional[date] = None
    last: Optional[date] = None

    def add(self, t: Transfer) -> None:
        self.count += 1
        self.total += t.amount
        self.first = t.when if self.first is None or t.when < self.first else self.first
        self.last = t.when if self.last is None or t.when > self.last else self.last


# ---------- parsing helpers ----------

def parse_amount(text: object) -> Optional[Decimal]:
    """Turn '1,234.50', '-12.00', '(12.00)', '12.00 DR' or '$5' into a Decimal."""
    s = str(text or "").strip()
    if not s:
        return None
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    upper = s.upper()
    if upper.endswith("DR"):
        negative, s = True, s[:-2]
    elif upper.endswith("CR"):
        s = s[:-2]
    s = re.sub(r"[^\d.\-]", "", s)
    if s in ("", "-", "."):
        return None
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return -abs(value) if negative else value


def parse_date(text: object, us_dates: bool = False) -> Optional[date]:
    s = str(text or "").strip()
    for fmt in (DATE_FORMATS_US if us_dates else DATE_FORMATS):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def is_transfer(description: str) -> bool:
    return bool(TRANSFER_PATTERN.search(description or ""))


def extract_destination(description: str) -> tuple[str, str]:
    """Return (key, label) for the party the money went to.

    The key is used for grouping, so it should be the same for every payment to the
    same account. The label is what a person would read.
    """
    text = " ".join((description or "").split())

    m = BSB_ACCOUNT.search(text)
    if m:
        bsb = m.group(1).replace("-", "")
        acct = m.group(2)
        return f"bsb:{bsb}-{acct}", f"BSB {bsb[:3]}-{bsb[3:]} acct {acct}"

    m = IBAN.search(text)
    if m:
        return f"iban:{m.group(1)}", f"IBAN {m.group(1)}"

    m = ACCOUNT_LABEL.search(text)
    if m:
        return f"acct:{m.group(1)}", f"Account {m.group(1)}"

    m = EMAIL.search(text)
    if m:
        return f"payid:{m.group(0).lower()}", f"PayID {m.group(0).lower()}"

    m = PHONE.search(text)
    if m:
        digits = re.sub(r"\D", "", m.group(0))
        return f"payid:{digits}", f"PayID {m.group(0)}"

    m = TO_NAME.search(text)
    if m:
        name = " ".join(m.group(1).split()).title()
        return f"name:{name.lower()}", name

    cleaned = " ".join(text.split()[:6]) or "(no description)"
    return f"desc:{cleaned.lower()}", cleaned


def is_own_account(description: str, own_items: Iterable[str]) -> bool:
    """True if any of your own account numbers or names appears in the description.

    Spaces, dashes and slashes are ignored, so '063-000 12345678' matches '12345678'.
    """
    haystack = re.sub(r"[^a-z0-9]", "", (description or "").lower())
    for item in own_items:
        needle = re.sub(r"[^a-z0-9]", "", item.lower())
        if needle and needle in haystack:
            return True
    return False


# ---------- reading the statement ----------

def _find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]]:
    """Find the header row (banks often add a few lines above it) and map column roles."""
    for idx, row in enumerate(rows):
        cells = [c.strip().lower() for c in row]
        roles: dict[str, int] = {}
        for i, cell in enumerate(cells):
            if cell in DATE_KEYS and "date" not in roles:
                roles["date"] = i
            elif cell in DESC_KEYS and "desc" not in roles:
                roles["desc"] = i
            elif cell in AMOUNT_KEYS and "amount" not in roles:
                roles["amount"] = i
            elif cell in DEBIT_KEYS and "debit" not in roles:
                roles["debit"] = i
            elif cell in CREDIT_KEYS and "credit" not in roles:
                roles["credit"] = i
        if "date" in roles and "desc" in roles and ("amount" in roles or "debit" in roles or "credit" in roles):
            return idx, roles
    raise ValueError(
        "Could not find a header row with a date, a description and an amount column. "
        "Check the file, or rename the columns to one of the expected names."
    )


def read_statement(
    path: Path,
    us_dates: bool = False,
    debits_positive: bool = False,
    own_items: Iterable[str] = (),
) -> list[Transfer]:
    own_items = list(own_items)
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    header_idx, roles = _find_header(rows)

    transfers: list[Transfer] = []
    for line_no, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if not any(c.strip() for c in row):
            continue

        def cell(role: str) -> str:
            i = roles.get(role)
            return row[i] if i is not None and i < len(row) else ""

        when = parse_date(cell("date"), us_dates)
        if when is None:
            print(f"warning: line {line_no}: unreadable date, skipped", file=sys.stderr)
            continue

        if "amount" in roles:
            amount = parse_amount(cell("amount"))
            if amount is not None and debits_positive:
                amount = -amount
        else:
            debit = parse_amount(cell("debit"))
            credit = parse_amount(cell("credit"))
            if debit is None and credit is None:
                continue
            amount = (-abs(debit) if debit else Decimal("0")) + (abs(credit) if credit else Decimal("0"))

        if amount is None:
            print(f"warning: line {line_no}: unreadable amount, skipped", file=sys.stderr)
            continue

        description = cell("desc").strip()
        if not is_transfer(description):
            continue

        key, label = extract_destination(description)
        transfers.append(Transfer(
            when=when,
            amount=amount,
            description=description,
            destination_key=key,
            destination_label=label,
            own=is_own_account(description, own_items),
            raw={"line": line_no},
        ))
    return transfers


def group_by_destination(transfers: Iterable[Transfer]) -> list[Group]:
    groups: dict[str, Group] = {}
    for t in transfers:
        g = groups.setdefault(t.destination_key, Group(key=t.destination_key, label=t.destination_label))
        g.add(t)
    return sorted(groups.values(), key=lambda g: g.total)


# ---------- output ----------

def print_report(transfers: list[Transfer], include_incoming: bool) -> None:
    shown = [t for t in transfers if include_incoming or t.outgoing]
    external = [t for t in shown if not t.own]
    own = [t for t in shown if t.own]

    print(f"Transfer rows found: {len(shown)}  (to your own accounts: {len(own)}, to others: {len(external)})")
    print()
    groups = group_by_destination(external)
    if not groups:
        print("No transfers to other accounts found.")
    else:
        print(f"{'Destination':<42} {'Count':>5} {'Total':>14}  {'First':<10} {'Last':<10}")
        print("-" * 88)
        for g in groups:
            print(f"{g.label[:42]:<42} {g.count:>5} {g.total:>14,.2f}  {g.first!s:<10} {g.last!s:<10}")
        grand = sum((g.total for g in groups), Decimal("0"))
        print("-" * 88)
        print(f"{'Total to other accounts':<48} {grand:>14,.2f}")

    if own:
        own_total = sum((t.amount for t in own), Decimal("0"))
        print()
        print(f"Excluded as your own accounts: {len(own)} rows, total {own_total:,.2f}")


def write_csv(transfers: list[Transfer], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "amount", "direction", "own_account", "destination", "description"])
        for t in transfers:
            w.writerow([
                t.when.isoformat(), f"{t.amount:.2f}", "out" if t.outgoing else "in",
                "yes" if t.own else "no", t.destination_label, t.description,
            ])


# ---------- command line ----------

def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("statement", type=Path, help="CSV export from your bank")
    p.add_argument("--own", action="append", default=[],
                   help="one of your account numbers or names (repeatable); transfers to these are excluded from the report")
    p.add_argument("--include-incoming", action="store_true", help="also list money coming in")
    p.add_argument("--us-dates", action="store_true", help="read dates as month/day (default is day/month)")
    p.add_argument("--debits-positive", action="store_true",
                   help="the bank shows money out as positive numbers; flip the sign")
    p.add_argument("--out", type=Path, help="also write every transfer row to this CSV file")
    args = p.parse_args(argv)

    if not args.statement.exists():
        print(f"error: {args.statement} not found", file=sys.stderr)
        return 2
    short = [o for o in args.own if len(re.sub(r"[^a-z0-9]", "", o.lower())) < 4]
    if short:
        print(f"warning: --own values are very short and may match too much: {short}", file=sys.stderr)

    try:
        transfers = read_statement(args.statement, args.us_dates, args.debits_positive, args.own)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print_report(transfers, args.include_incoming)
    if args.out:
        write_csv(transfers, args.out)
        print(f"\nWrote {len(transfers)} rows to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
