import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from scan_statement import Config, read_rows, scan, write_folder

HERE = Path(__file__).parent
HEADER = "Date,Description,Debit,Credit\n"


def run(lines: str, cfg: Config | None = None, own=()):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "s.csv"
        path.write_text(HEADER + lines, encoding="utf-8")
        rows = read_rows(path, own_items=own)
    return scan(rows, cfg)


def reasons_for(res, text):
    for r in res.rows:
        if r.description == text:
            return [f.rule for f in res.flags.get(r.idx, [])]
    raise AssertionError(f"no row {text!r}")


class RowClassificationTests(unittest.TestCase):
    def test_kinds(self):
        res = run(
            "2026-01-01,PAY TO Sam Lee,10.00,\n"
            "2026-01-02,ATM WITHDRAWAL 0231,20.00,\n"
            "2026-01-03,BRANCH CASH WITHDRAWAL,30.00,\n"
            "2026-01-04,POS WOOLWORTHS,40.00,\n"
        )
        kinds = {r.description: (r.kind, r.channel) for r in res.rows}
        self.assertEqual(kinds["PAY TO Sam Lee"], ("transfer", ""))
        self.assertEqual(kinds["ATM WITHDRAWAL 0231"], ("cash", "atm"))
        self.assertEqual(kinds["BRANCH CASH WITHDRAWAL"], ("cash", "branch"))
        self.assertEqual(kinds["POS WOOLWORTHS"][0], "other")


class RuleTests(unittest.TestCase):
    def test_repeated_small_payments(self):
        res = run(
            "2026-01-01,PAY TO Sam Lee REF 1,180.00,\n"
            "2026-01-02,PAY TO Sam Lee REF 2,190.00,\n"
            "2026-01-03,PAY TO Sam Lee REF 3,220.00,\n"
            "2026-01-04,PAY TO Bob Ray,50.00,\n"
        )
        self.assertIn("repeated small payments", reasons_for(res, "PAY TO Sam Lee REF 1"))
        self.assertNotIn("repeated small payments", reasons_for(res, "PAY TO Bob Ray"))

    def test_escalating_payments(self):
        res = run(
            "2026-01-01,PAY TO Sam Lee REF 1,200.00,\n"
            "2026-01-05,PAY TO Sam Lee REF 2,450.00,\n"
            "2026-01-09,PAY TO Sam Lee REF 3,900.00,\n"
        )
        self.assertIn("escalating payments", reasons_for(res, "PAY TO Sam Lee REF 3"))

    def test_steady_payments_not_escalating(self):
        res = run(
            "2026-01-01,PAY TO Rent Co,500.00,\n"
            "2026-02-01,PAY TO Rent Co,500.00,\n"
            "2026-03-01,PAY TO Rent Co,500.00,\n"
        )
        for r in res.rows:
            self.assertNotIn("escalating payments", [f.rule for f in res.flags.get(r.idx, [])])

    def test_large_first_payment_to_new_payee(self):
        res = run("2026-01-01,TRANSFER TO A/C 4455667788,1500.00,\n")
        self.assertIn("large first payment to new payee", reasons_for(res, "TRANSFER TO A/C 4455667788"))

    def test_large_cash_and_branch(self):
        res = run(
            "2026-01-01,BRANCH CASH WITHDRAWAL,2500.00,\n"
            "2026-01-02,ATM WITHDRAWAL,100.00,\n"
        )
        self.assertEqual(
            reasons_for(res, "BRANCH CASH WITHDRAWAL"),
            ["large cash withdrawal", "cash withdrawn at branch"],
        )
        self.assertEqual(reasons_for(res, "ATM WITHDRAWAL"), [])

    def test_money_in_then_out(self):
        res = run(
            "2026-01-01,SALARY,,1000.00\n"
            "2026-01-02,PAY TO Chris Vale,950.00,\n"
        )
        self.assertIn("money in then out", reasons_for(res, "PAY TO Chris Vale"))

    def test_own_accounts_not_flagged_as_payees(self):
        res = run(
            "2026-01-01,TRANSFER TO SAVINGS 063-000 87654321,1500.00,\n",
            own=["87654321"],
        )
        self.assertEqual(reasons_for(res, "TRANSFER TO SAVINGS 063-000 87654321"), [])


class SampleAndOutputTests(unittest.TestCase):
    def test_sample_flags(self):
        rows = read_rows(HERE / "sample_scan.csv", own_items=["Jane Smith", "87654321"])
        res = scan(rows)
        rules_by_desc = {r.description: {f.rule for f in res.flags.get(r.idx, [])} for r in rows}
        self.assertIn("escalating payments", rules_by_desc["PAY TO Sam Lee REF 5"])
        self.assertIn("repeated small payments", rules_by_desc["PAY TO Sam Lee REF 1"])
        self.assertIn("large cash withdrawal", rules_by_desc["BRANCH CASH WITHDRAWAL 044 HIGH ST"])
        self.assertIn("cash withdrawn at branch", rules_by_desc["BRANCH CASH WITHDRAWAL 044 HIGH ST"])
        self.assertIn("large first payment to new payee", rules_by_desc["TRANSFER TO A/C 4455667788 quick loan"])
        self.assertEqual(rules_by_desc["POS WOOLWORTHS 1234"], set())
        self.assertEqual(rules_by_desc["OSKO PAYMENT 083-004 98765432 Jane Smith"], set())

    def test_folder_outputs(self):
        res = scan(read_rows(HERE / "sample_scan.csv"))
        with tempfile.TemporaryDirectory() as d:
            files = write_folder(res, Path(d) / "out")
            for f in files.values():
                self.assertTrue(f.exists())
            html = files["report"].read_text(encoding="utf-8")
            self.assertIn("Statement review", html)
            self.assertIn("rose from", html)


if __name__ == "__main__":
    unittest.main()
