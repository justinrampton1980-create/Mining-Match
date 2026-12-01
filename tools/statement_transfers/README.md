# Statement transfers

Standalone scripts that read your bank statements (CSV, PDF, screenshots) and receipts. `statement_transfers.py` reads a CSV export of your bank statement, finds the
transfers that went to other accounts, and groups them by who received the money.

They are separate from the Mining Match platform. They run locally, send nothing anywhere,
and CSV needs only Python 3.9+ (PDFs and pictures need the packages in `requirements.txt`).

## The app (easiest way)

0. Read **START HERE.txt** for the short version.
1. Install Python from https://www.python.org/downloads/ (on Windows, tick "Add python.exe to PATH").
2. To read screenshots, photos and scanned PDFs, also install Tesseract:
   Windows https://github.com/UB-Mannheim/tesseract/wiki, Mac `brew install tesseract`,
   Linux `sudo apt install tesseract-ocr`. Normal PDFs and CSV work without it.
3. Double-click **Start (Windows).bat**, **Start (Mac).command** or run `./start_linux.sh`.
   The first run sets up a private Python environment in `private/venv` (needs internet). Your browser opens the app. Keep the black window open while you use it.
4. Drop in your statements and any receipts, then press **Check my statements**.
5. On the review page: tick **Not me** on what you didn't do, press **Fix** on anything read
   wrongly, add anything missing, tick the receipts that show where you were, fill in your
   details, then **Make police list** and **Print or save police list**.
6. Read **What probably happened**. Based on what you ticked, it says whether this looks like card
   skimming (ATM withdrawals while you still had the card), someone using fake ID at a branch, or a
   banking app or phone takeover (cardless cash, Apple/Google Pay, transfers), and what to ask the bank.
   It's a guide, not proof.
7. Press **Make bank letter**. It's a formal dispute letter, filled in with your ticked transactions and
   details, that asks the bank to refund you, keep the CCTV and hand over the records that matter for
   each type of withdrawal. It also shows the 30-day date the bank must answer by. Print it, save it
   as PDF, or **Copy letter text** into an email. If the bank says no, complain to AFCA (free):
   afca.org.au, 1800 931 678.

The page also flags **cardless cash** and **overseas** withdrawals (high) and **phone wallet** payments
(medium).

The app only runs on your computer (http://127.0.0.1:8765) and can't be reached from other
devices. Each scan keeps copies of your files in `private/app/` until you press **Delete**
next to it on the start page.

## From the command line

### Scan statements and make a police list (`scan_statement.py`)

Works with **PDF statements** (normal or scanned), **CSV exports**, **screenshots of your
banking app** (light or dark mode) and **photos or PDFs of receipts**. Everything runs on
your own computer.

### Set up once

1. Install Python 3.9 or newer.
2. Install Tesseract, the program that reads text from pictures:
   - Windows: the installer from https://github.com/UB-Mannheim/tesseract/wiki
   - Mac: `brew install tesseract`
   - Linux: `sudo apt install tesseract-ocr`
3. In this folder run `pip install -r requirements.txt`.

CSV statements work without steps 2 and 3.

### Each time

1. Run `python3 scan_statement.py` once. It creates `private/inbox/statements/` and
   `private/inbox/receipts/`.
2. Put your statements (PDF, CSV, screenshots) in `statements/`, and receipts, ATM slips or
   anything showing where you were in `receipts/`. Overlapping statements are fine:
   duplicate rows are kept once.
3. Run `python3 scan_statement.py --own "Your Name"` again.
4. Open `private/flagged/report.html` in a browser, then:
   - **Tick "Not me"** on every transaction you did not make. The list starts on cash
     withdrawals; switch the filter to see flagged rows, all money out, or everything.
   - **Tick the receipts** that show where you really were.
   - **Fill in your details** (name, bank, last 4 digits, where you were).
   - Press **Make police list**, then **Print or save as PDF**.

Your ticks and details are remembered in that browser, so you can come back to it.

The police list has your details, a numbered table of the transactions (date, amount,
description exactly as on the statement, source file), the total, where you were, the
receipts you ticked with pictures, and a declaration with signature and date lines.

Other options: name files directly (`python3 scan_statement.py nov.pdf shot.png --receipt slip.jpg`),
`--out-dir`, `--us-dates`, `--large`, `--small`, `--window-days`.

Files written to `private/flagged/`:

- `report.html`: the review page and police list
- `flagged_transactions.csv`, `all_transactions.csv`, `by_payee.csv`
- `evidence/`: copies of your receipts

### What it flags

| Rule | Severity | Meaning |
|---|---|---|
| Repeated small payments | medium | several payments of `--small` or less to one payee within `--window-days` |
| Escalating payments | high | payments to one payee keep rising, last at least 3x the first |
| Large first payment to new payee | medium / high | first payment to a payee is at least `--large` (high at 2x) |
| Large cash withdrawal | high | cash withdrawal of `--large` or more |
| Cash withdrawn at branch | medium | any branch / over-the-counter withdrawal |
| Unusual amount | medium | outgoing amount far above the statement's typical amount |
| Burst of new payees | medium | five or more new payees within 7 days |
| Money in then out | medium | money in, and almost the same amount out within 3 days |

Defaults: `--large 1000`, `--small 500`, `--window-days 30`. Flags are prompts to check, not
proof. The list you give police is the rows **you** tick, flagged or not.

### Check before you hand it over

- Numbers read from pictures can be wrong. Those rows are marked **check** in the report.
  Compare them with the original statement.
- PDFs don't always say whether money went in or out. The tool works it out from the
  balance column, then from words like WITHDRAWAL or DEPOSIT. Rows where it had to guess are
  marked **check**.
- Bank layouts differ. If a statement reads badly, send a sample with names and account
  numbers blacked out.

### Try it with fake data

```
python3 make_samples.py private/demo
python3 scan_statement.py private/demo --out-dir private/demo-review
```

### Tests

```
python3 -m unittest test_statement_transfers test_scan_statement test_extract test_app
```

PDF and picture tests are skipped automatically if those libraries or Tesseract aren't
installed.

---

## Transfers summary (`statement_transfers.py`, CSV only)

### Use

1. Export your statement as CSV from your bank's website or app.
2. Put it in `tools/statement_transfers/private/` (that folder is git-ignored, so real
   statements are never committed).
3. Run:

```
cd tools/statement_transfers
python3 statement_transfers.py private/statement.csv \
  --own 063-000-12345678 --own "Jane Smith" --out private/transfers.csv
```

- `--own` (repeatable): your own account numbers or names. Transfers that mention them are
  listed as "own" and left out of the totals to other accounts.
- `--include-incoming`: also show money coming in.
- `--us-dates`: read dates as month/day instead of day/month.
- `--debits-positive`: use if your bank shows money out as positive numbers.
- `--out`: write every transfer row to a CSV file.

Try it on the sample file first:

```
python3 statement_transfers.py sample_statement.csv --own 063-000-12345678 --own 87654321 --own "Jane Smith"
```

### What counts as a transfer

A row is a transfer when its description contains a word such as `TRANSFER`, `TFR`, `PAYID`,
`PAY TO`, `OSKO`, `NPP`, `EFT`, `ACH`, `WIRE` or `SWIFT`. Edit `TRANSFER_PATTERN` in
`statement_transfers.py` to match how your bank words things. Direct debits (bills) are not
counted by default.

The destination is taken from the first match of: BSB + account number, `A/C <number>`,
IBAN, PayID (email or mobile), or the name after `TO` / `PAY TO`. Rows with none of these are
grouped by their first few words.

### Limits

- It reads CSV only. For PDF statements, export CSV or copy the rows into a CSV first.
- Column names are detected from common bank headings (Date, Description/Narrative/Details,
  Amount or Debit/Credit). If yours are different, add them to the lists at the top of the
  script.
- Matching is text-based, so a transfer whose description has no account or name shows up
  under its description text.
- Check the output against your statement before relying on it.

### Tests

```
python3 -m unittest test_statement_transfers
```
