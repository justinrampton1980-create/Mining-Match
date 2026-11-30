import http.client
import re
import shutil
import tempfile
import threading
import unittest
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import app

CSV = (b"Date,Description,Debit,Credit\n"
       b"2026-01-01,ATM WITHDRAWAL 0231,500.00,\n"
       b"2026-01-02,BRANCH CASH WITHDRAWAL,2500.00,\n")


def multipart(fields: dict, files: list) -> tuple[str, bytes]:
    boundary = uuid.uuid4().hex
    out = b""
    for k, v in fields.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
    for field, name, data in files:
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\n"
                f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return f"multipart/form-data; boundary={boundary}", out


class HelperTests(unittest.TestCase):
    def test_parse_form_keeps_binary_bytes(self):
        blob = bytes(range(256)) * 4 + b"\r\n--not-a-boundary\r\n"
        ctype, body = multipart({"token": "abc", "own": "Jane\nSmith"}, [("receipts", "r.jpg", blob)])
        fields, files = app.parse_form(ctype, body)
        self.assertEqual(fields, {"token": "abc", "own": "Jane\nSmith"})
        self.assertEqual(files, [("receipts", "r.jpg", blob)])

    def test_safe_name(self):
        taken = set()
        self.assertEqual(app.safe_name("../../etc/passwd", taken), "passwd")
        self.assertEqual(app.safe_name("C:\\Users\\me\\Nov Statement.PDF", taken), "Nov Statement.pdf")
        self.assertEqual(app.safe_name("Nov Statement.pdf", taken), "Nov Statement (2).pdf")
        self.assertEqual(app.safe_name("<script>.png", taken), "_script_.png")


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.old_dir = app.DATA_DIR
        app.DATA_DIR = Path(cls.tmp)
        cls.handler = type("H", (app.Handler,), {"token": "test-token"})
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.handler)
        cls.handler.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        app.DATA_DIR = cls.old_dir
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.handler.port, timeout=60)
        h = {"Host": f"127.0.0.1:{self.handler.port}"}
        h.update(headers or {})
        conn.request(method, path, body=body, headers=h)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def test_home_page(self):
        resp, data = self.request("GET", "/")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"Check my statements", data)
        self.assertIn(b'value="test-token"', data)

    def test_rejects_other_hosts_and_sites(self):
        resp, _ = self.request("GET", "/", headers={"Host": "evil.example"})
        self.assertEqual(resp.status, 403)
        ctype, body = multipart({"token": "test-token"}, [("statements", "s.csv", CSV)])
        resp, _ = self.request("POST", "/scan", body, {"Content-Type": ctype, "Origin": "https://evil.example"})
        self.assertEqual(resp.status, 403)
        ctype, body = multipart({"token": "wrong"}, [("statements", "s.csv", CSV)])
        resp, _ = self.request("POST", "/scan", body, {"Content-Type": ctype})
        self.assertEqual(resp.status, 403)

    def test_scan_view_and_delete(self):
        ctype, body = multipart({"token": "test-token", "own": "Jane Smith"},
                                [("statements", "nov.csv", CSV), ("statements", "notes.docx", b"x")])
        resp, _ = self.request("POST", "/scan", body, {"Content-Type": ctype,
                                                        "Origin": f"http://127.0.0.1:{self.handler.port}"})
        self.assertEqual(resp.status, 303)
        location = resp.getheader("Location")
        scan_id = re.match(r"^/scans/([^/]+)/report\.html$", location).group(1)

        resp, page = self.request("GET", location)
        self.assertEqual(resp.status, 200)
        self.assertIn(b"Back to the app", page)
        self.assertIn(b"BRANCH CASH WITHDRAWAL", page)
        self.assertIn(b"notes.docx: this type of file can't be read", page)

        resp, _ = self.request("GET", f"/scans/{scan_id}/../../app.py")
        self.assertEqual(resp.status, 404)
        resp, data = self.request("GET", f"/scans/{scan_id}/all_transactions.csv")
        self.assertEqual(resp.status, 200)
        self.assertIn("attachment", resp.getheader("Content-Disposition"))

        resp, home = self.request("GET", "/")
        self.assertIn(scan_id.encode(), home)
        resp, _ = self.request("POST", f"/scans/{scan_id}/delete", b"token=test-token",
                               {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(resp.status, 303)
        self.assertFalse((app.DATA_DIR / scan_id).exists())

    def test_scan_without_statements(self):
        ctype, body = multipart({"token": "test-token"}, [])
        resp, page = self.request("POST", "/scan", body, {"Content-Type": ctype})
        self.assertEqual(resp.status, 200)
        self.assertIn(b"Add at least one bank statement", page)


if __name__ == "__main__":
    unittest.main()
