# Statement transfers

A small, standalone script that reads a CSV export of your bank statement, finds the
transfers that went to other accounts, and groups them by who received the money.

It is separate from the Mining Match platform. It runs locally, sends nothing anywhere,
and needs only Python 3.9+ (no packages).

## Use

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

## What counts as a transfer

A row is a transfer when its description contains a word such as `TRANSFER`, `TFR`, `PAYID`,
`PAY TO`, `OSKO`, `NPP`, `EFT`, `ACH`, `WIRE` or `SWIFT`. Edit `TRANSFER_PATTERN` in
`statement_transfers.py` to match how your bank words things. Direct debits (bills) are not
counted by default.

The destination is taken from the first match of: BSB + account number, `A/C <number>`,
IBAN, PayID (email or mobile), or the name after `TO` / `PAY TO`. Rows with none of these are
grouped by their first few words.

## Limits

- It reads CSV only. For PDF statements, export CSV or copy the rows into a CSV first.
- Column names are detected from common bank headings (Date, Description/Narrative/Details,
  Amount or Debit/Credit). If yours are different, add them to the lists at the top of the
  script.
- Matching is text-based, so a transfer whose description has no account or name shows up
  under its description text.
- Check the output against your statement before relying on it.

## Tests

```
python3 -m unittest test_statement_transfers
```
