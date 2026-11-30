#!/usr/bin/env python3
"""Make fake sample files (PDF statement, scanned PDF, app screenshots, receipt photo).

Used by the tests, and handy for trying the tool without real bank data:
  python3 make_samples.py private/demo
  python3 scan_statement.py private/demo
All names, numbers and places are made up.
"""

from __future__ import annotations

import sys
from pathlib import Path

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# date, description, debit, credit, balance
STATEMENT_ROWS = [
    ("01 Nov", "SALARY ACME MINING PTY LTD", "", "3,000.00", "5,450.00"),
    ("03 Nov", "EFTPOS WOOLWORTHS KALGOORLIE", "84.16", "", "5,365.84"),
    ("05 Nov", "ATM WITHDRAWAL 0231 CENTRAL ST PERTH", "500.00", "", "4,865.84"),
    ("06 Nov", "ATM WITHDRAWAL 0231 CENTRAL ST PERTH", "500.00", "", "4,365.84"),
    ("07 Nov", "BRANCH CASH WITHDRAWAL 044 HAY ST PERTH", "2,000.00", "", "2,365.84"),
    ("08 Nov", "PAY TO Sam Lee REF 1", "200.00", "", "2,165.84"),
    ("10 Nov", "TRANSFER TO A/C 4455667788", "1,500.00", "", "665.84"),
    ("12 Nov", "REFUND KMART ONLINE", "", "50.00", "715.84"),
]
OPENING = "2,450.00"


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(FONT_BOLD if bold else FONT, size)
    except OSError:
        return ImageFont.load_default()


def text_pdf(path: Path) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, h - 50, "Example Bank - Everyday Account")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 68, "Statement period 01 Nov 2026 to 30 Nov 2026")
    c.drawString(40, h - 82, "Account holder: Jane Smith")
    y = h - 120
    c.setFont("Helvetica-Bold", 10)
    for x, label in ((40, "Date"), (100, "Transaction"), (360, "Debit"), (430, "Credit"), (500, "Balance")):
        c.drawString(x, y, label)
    c.setFont("Helvetica", 10)
    y -= 18
    c.drawString(100, y, "Opening balance")
    c.drawRightString(550, y, OPENING)
    for d, desc, debit, credit, bal in STATEMENT_ROWS:
        y -= 16
        c.drawString(40, y, d)
        c.drawString(100, y, desc)
        if debit:
            c.drawRightString(400, y, debit)
        if credit:
            c.drawRightString(470, y, credit)
        c.drawRightString(550, y, bal)
    y -= 24
    c.drawString(100, y, "Closing balance")
    c.drawRightString(550, y, STATEMENT_ROWS[-1][4])
    c.drawString(40, 40, "Page 1 of 1")
    c.save()
    return path


def statement_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (1700, 1100), "white")
    d = ImageDraw.Draw(img)
    f, fb = _font(26), _font(30, bold=True)
    d.text((60, 40), "Example Bank - Everyday Account", font=fb, fill="black")
    d.text((60, 90), "Statement period 01 Nov 2026 to 30 Nov 2026", font=f, fill="black")
    y = 170
    for x, label in ((60, "Date"), (220, "Transaction"), (1000, "Debit"), (1200, "Credit"), (1420, "Balance")):
        d.text((x, y), label, font=fb, fill="black")
    y += 50
    d.text((220, y), "Opening balance", font=f, fill="black")
    d.text((1420, y), OPENING, font=f, fill="black")
    for date_, desc, debit, credit, bal in STATEMENT_ROWS:
        y += 48
        d.text((60, y), date_, font=f, fill="black")
        d.text((220, y), desc, font=f, fill="black")
        if debit:
            d.text((1000, y), debit, font=f, fill="black")
        if credit:
            d.text((1200, y), credit, font=f, fill="black")
        d.text((1420, y), bal, font=f, fill="black")
    return img


def scanned_pdf(path: Path) -> Path:
    statement_image().save(path, "PDF", resolution=150)
    return path


def app_screenshot(path: Path, dark: bool = False) -> Path:
    from PIL import Image, ImageDraw
    bg, fg, sub = ("#111111", "#f2f2f2", "#9a9a9a") if dark else ("white", "#111111", "#666666")
    img = Image.new("RGB", (1000, 1500), bg)
    d = ImageDraw.Draw(img)
    f, fb, fs = _font(36), _font(40, bold=True), _font(30)
    d.text((50, 60), "Transactions", font=_font(52, bold=True), fill=fg)
    y = 180
    items = [
        ("Thu 13 Nov 2026", [("ATM Withdrawal Central St Perth", "-$400.00"),
                             ("Coles Kalgoorlie", "-$62.35")]),
        ("Fri 14 Nov 2026", [("Branch Cash Withdrawal Hay St Perth", "-$1,500.00"),
                             ("Transfer from Mum", "+$200.00")]),
    ]
    for header, rows in items:
        d.text((50, y), header, font=fs, fill=sub)
        y += 70
        for desc, amt in rows:
            d.text((50, y), desc, font=f, fill=fg)
            w = d.textlength(amt, font=fb)
            d.text((950 - w, y), amt, font=fb, fill=fg)
            y += 90
        y += 30
    img.save(path)
    return path


def receipt_photo(path: Path) -> Path:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (700, 1000), "#fbfaf5")
    d = ImageDraw.Draw(img)
    f, fb = _font(32), _font(36, bold=True)
    lines = [
        ("GOLDFIELDS SERVO", fb), ("Hannan St Kalgoorlie WA", f), ("TAX INVOICE", f), ("", f),
        ("Date 05/11/2026 Time 14:32", f), ("", f),
        ("Unleaded 91 45.20", f), ("Pie and coffee 12.50", f), ("", f),
        ("TOTAL $57.70", fb), ("EFTPOS CARD ****1234", f), ("APPROVED", f),
    ]
    y = 60
    for text, font in lines:
        d.text((50, y), text, font=font, fill="#111111")
        y += 60
    img.save(path, "JPEG", quality=92)
    return path


def make_all(folder: Path) -> dict[str, Path]:
    (folder / "statements").mkdir(parents=True, exist_ok=True)
    (folder / "receipts").mkdir(parents=True, exist_ok=True)
    return {
        "text_pdf": text_pdf(folder / "statements" / "november_statement.pdf"),
        "scanned_pdf": scanned_pdf(folder / "statements" / "november_scanned.pdf"),
        "screenshot": app_screenshot(folder / "statements" / "app_screenshot.png"),
        "screenshot_dark": app_screenshot(folder / "statements" / "app_screenshot_dark.png", dark=True),
        "receipt": receipt_photo(folder / "receipts" / "servo_receipt.jpg"),
    }


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "private/demo")
    for name, p in make_all(out).items():
        print(f"{name:16} {p}")
