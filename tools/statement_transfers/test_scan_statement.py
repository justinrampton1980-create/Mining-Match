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


class FolderWorkflowTests(unittest.TestCase):
    def test_csv_inbox_dedupes_and_reports(self):
        import json
        import re as _re
        from scan_statement import gather_inputs, read_statements
        csv_text = HEADER + "2026-01-01,ATM WITHDRAWAL 0231,500.00,\n2026-01-02,BRANCH CASH WITHDRAWAL,2500.00,\n"
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "inbox"
            (inbox / "statements").mkdir(parents=True)
            (inbox / "statements" / "a.csv").write_text(csv_text, encoding="utf-8")
            (inbox / "statements" / "b.csv").write_text(csv_text, encoding="utf-8")   # overlapping export
            statements, receipts, problems = gather_inputs([inbox], [])
            self.assertEqual(len(statements), 2)
            self.assertEqual((receipts, problems), ([], []))
            stats = {}
            rows = read_statements(statements, stats=stats, problems=[])
            self.assertEqual(len(rows), 2)
            self.assertEqual(stats, {"a.csv": (2, 0), "b.csv": (2, 2)})
            files = write_folder(scan(rows), Path(d) / "out")
            page = files["report"].read_text(encoding="utf-8")
            data = json.loads(_re.search(r"const DATA = (.*?);\n", page).group(1))
            self.assertEqual(len(data["rows"]), 2)
            self.assertEqual(data["rows"][1]["sev"], "high")
            self.assertIn("Make police list", page)
            self.assertTrue(files["all"].exists())

    def test_unreadable_file_is_reported_not_fatal(self):
        from scan_statement import read_statements
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.csv"
            bad.write_text("nothing useful here\n", encoding="utf-8")
            problems = []
            self.assertEqual(read_statements([bad], problems=problems), [])
            self.assertEqual(len(problems), 1)


@unittest.skipUnless(
    __import__("shutil").which("tesseract") and __import__("importlib").util.find_spec("pytesseract"),
    "Tesseract OCR not installed")
class FullInboxTests(unittest.TestCase):
    def test_all_formats_and_evidence(self):
        import make_samples
        from scan_statement import gather_inputs, read_receipts, read_statements
        with tempfile.TemporaryDirectory() as d:
            make_samples.make_all(Path(d) / "inbox")
            statements, receipt_files, problems = gather_inputs([Path(d) / "inbox"], [])
            self.assertEqual(problems, [])
            rows = read_statements(statements, own_items=["Jane Smith"])
            receipts, _ = read_receipts(receipt_files)
            files = write_folder(scan(rows), Path(d) / "out", receipts)
            self.assertEqual(len(rows), 12)    # 8 from the PDFs + 4 from the screenshots, duplicates dropped
            self.assertEqual({r.source for r in rows}, {"november_statement.pdf", "app_screenshot.png"})
            self.assertTrue((Path(d) / "out" / "evidence" / "receipt-01.jpg").exists())
            self.assertIn("GOLDFIELDS SERVO", files["report"].read_text(encoding="utf-8"))


class TakeoverSignTests(unittest.TestCase):
    def test_cardless_overseas_and_wallet(self):
        res = run(
            "2026-01-01,CARDLESS CASH WITHDRAWAL 7-ELEVEN,200.00,\n"
            "2026-01-02,ATM WITHDRAWAL BANGKOK THB 5000.00 INTL,250.00,\n"
            "2026-01-03,APPLE PAY JB HI FI PERTH,1299.00,\n"
            "2026-01-04,ATM WITHDRAWAL 0231 CENTRAL ST,100.00,\n"
        )
        rows = {r.description: r for r in res.rows}
        self.assertEqual(rows["CARDLESS CASH WITHDRAWAL 7-ELEVEN"].channel, "cardless")
        self.assertIn("cardless cash withdrawal", reasons_for(res, "CARDLESS CASH WITHDRAWAL 7-ELEVEN"))
        self.assertTrue(rows["ATM WITHDRAWAL BANGKOK THB 5000.00 INTL"].overseas)
        self.assertIn("overseas cash withdrawal", reasons_for(res, "ATM WITHDRAWAL BANGKOK THB 5000.00 INTL"))
        self.assertTrue(rows["APPLE PAY JB HI FI PERTH"].wallet)
        self.assertIn("phone wallet payment", reasons_for(res, "APPLE PAY JB HI FI PERTH"))
        self.assertEqual(reasons_for(res, "ATM WITHDRAWAL 0231 CENTRAL ST"), [])
        self.assertFalse(rows["ATM WITHDRAWAL 0231 CENTRAL ST"].overseas)

    def test_money_in_is_not_flagged(self):
        res = run("2026-01-01,REFUND APPLE PAY KMART,,20.00\n")
        self.assertEqual(reasons_for(res, "REFUND APPLE PAY KMART"), [])
