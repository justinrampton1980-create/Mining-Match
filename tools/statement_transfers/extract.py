"""Read PDF statements, screenshots and photos of receipts.

Text PDFs are read directly. Scanned PDFs, screenshots and photos go through OCR
(Tesseract), so numbers read from pictures should always be checked by eye.

Only `statement_from_file`, `receipt_from_file` and `looks_like_statement` are used by
the rest of the tool. Everything runs locally.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".heic", ".heif"}
PDF_EXT = {".pdf"}
CSV_EXT = {".csv"}
SUPPORTED_EXT = IMAGE_EXT | PDF_EXT | CSV_EXT

INSTALL_HINT = (
    "Reading pictures and scanned PDFs needs Tesseract OCR.\n"
    "  Windows: install from https://github.com/UB-Mannheim/tesseract/wiki\n"
    "  Mac:     brew install tesseract\n"
    "  Linux:   sudo apt install tesseract-ocr\n"
    "then:      pip install -r requirements.txt"
)


class MissingTool(RuntimeError):
    """A library or program needed for this file type is not installed."""


# ---------- getting text out of files ----------

def open_image(path: Path):
    try:
        from PIL import Image
    except ImportError as exc:
        raise MissingTool("Reading pictures needs Pillow: pip install -r requirements.txt") from exc
    if path.suffix.lower() in {".heic", ".heif"}:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError as exc:
            raise MissingTool("iPhone photos (.heic) need pillow-heif: pip install pillow-heif, "
                              "or set the phone camera to 'Most Compatible' (JPEG)") from exc
    return Image.open(path)


WINDOWS_TESSERACT = (
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
)


def _point_at_tesseract(pytesseract) -> None:
    """The Windows installer does not always add Tesseract to PATH; look in its usual folder."""
    import shutil
    if shutil.which("tesseract") is None:
        for candidate in WINDOWS_TESSERACT:
            if candidate.exists():
                pytesseract.pytesseract.tesseract_cmd = str(candidate)
                return


def ocr_available() -> tuple[bool, str]:
    """(True, "") if pictures can be read, else (False, what to install)."""
    try:
        import pytesseract
        import PIL  # noqa: F401
    except ImportError:
        return False, INSTALL_HINT
    _point_at_tesseract(pytesseract)
    try:
        pytesseract.get_tesseract_version()
    except Exception:
        return False, INSTALL_HINT
    return True, ""


def ocr_image(img) -> str:
    try:
        import pytesseract
        from PIL import ImageOps, ImageStat
    except ImportError as exc:
        raise MissingTool(INSTALL_HINT) from exc
    _point_at_tesseract(pytesseract)

    img = ImageOps.exif_transpose(img)
    gray = img.convert("L")
    if ImageStat.Stat(gray).mean[0] < 110:          # dark-mode screenshot: white text on black
        gray = ImageOps.invert(gray)
    if gray.width < 1600:
        scale = 1600 / gray.width
        gray = gray.resize((int(gray.width * scale), int(gray.height * scale)))
    gray = ImageOps.autocontrast(gray)
    try:
        return pytesseract.image_to_string(gray, config="--psm 6")
    except pytesseract.TesseractNotFoundError as exc:
        raise MissingTool(INSTALL_HINT) from exc


def pdf_text(path: Path) -> tuple[str, str]:
    """Return (text, method). Pages with no text layer are OCR'd."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise MissingTool("Reading PDFs needs pdfplumber: pip install -r requirements.txt") from exc

    pages: list[str] = []
    method = "text"
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            if len(text.strip()) < 40:               # scanned page
                text = _ocr_pdf_page(path, i)
                method = "ocr"
            pages.append(text)
    return "\n".join(pages), method


def _ocr_pdf_page(path: Path, index: int) -> str:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise MissingTool("Reading scanned PDFs needs pypdfium2: pip install -r requirements.txt") from exc
    doc = pdfium.PdfDocument(str(path))
    try:
        return ocr_image(doc[index].render(scale=3).to_pil())
    finally:
        doc.close()


_TEXT_CACHE: dict[tuple, tuple[str, str]] = {}


def file_text(path: Path) -> tuple[str, str]:
    """Text of a PDF or picture, and how it was read ("text" or "ocr"). Cached per file."""
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    if key not in _TEXT_CACHE:
        _TEXT_CACHE[key] = _file_text(path)
    return _TEXT_CACHE[key]


def _file_text(path: Path) -> tuple[str, str]:
    ext = path.suffix.lower()
    if ext in PDF_EXT:
        return pdf_text(path)
    if ext in IMAGE_EXT:
        return ocr_image(open_image(path)), "ocr"
    raise ValueError(f"{path.name}: unsupported file type {ext}")


def render_preview(path: Path, out: Path, max_side: int = 1600) -> Path:
    """Save a JPEG copy of a picture or the first page of a PDF, for the evidence folder."""
    if path.suffix.lower() in PDF_EXT:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(path))
        try:
            img = doc[0].render(scale=2).to_pil()
        finally:
            doc.close()
    else:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(open_image(path))
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    img.save(out, "JPEG", quality=85)
    return out


# ---------- dates and amounts ----------

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_DAYNAME = r"(?:(?:Mon|Tue|Tues|Wed|Thu|Thur|Thurs|Fri|Sat|Sun)[a-z]*,?\s+)?"


def _date_patterns(anchor: str) -> list[re.Pattern]:
    return [
        re.compile(anchor + r"(?P<y>20\d{2})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b"),
        re.compile(anchor + r"(?P<a>\d{1,2})[/.-](?P<b>\d{1,2})[/.-](?P<y>\d{4}|\d{2})(?![\d.])"),
        re.compile(anchor + _DAYNAME + r"(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s-]+(?P<mon>" + _MON +
                   r")(?:[\s,-]+(?P<y>20\d{2}|\d{2}(?![\d.,:])))?", re.IGNORECASE),
        re.compile(anchor + _DAYNAME + r"(?P<mon>" + _MON + r")\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?"
                   r"(?:,?\s+(?P<y>20\d{2}))?\b", re.IGNORECASE),
    ]


DATE_AT_START = _date_patterns(r"^\s*")
DATE_ANYWHERE = _date_patterns(r"(?<![\d/])")

MONEY = re.compile(
    r"(?<![\w.,])(?P<s1>[-+−–])?\s?\$?\s?(?P<s2>[-+−–])?(?P<p>\()?"
    r"(?P<num>\d{1,3}(?:,\d{3})+\.\d{2}|\d+\.\d{2})(?P<p2>\))?"
    r"(?:\s?(?P<crdr>CR|DR|Cr|Dr)\b)?(?P<trail>-(?!\d))?(?![\d%])"
)

TIME = re.compile(r"\b((?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s?[AaPp][Mm])?)\b")


@dataclass
class Money:
    value: Decimal          # signed when the text said so, otherwise positive
    explicit: bool          # the text carried a sign, brackets, CR or DR
    start: int
    end: int


def find_money(text: str) -> list[Money]:
    found = []
    for m in MONEY.finditer(text):
        try:
            value = Decimal(m.group("num").replace(",", ""))
        except InvalidOperation:
            continue
        sign = m.group("s1") or m.group("s2")
        negative = (sign in ("-", "−", "–") or (m.group("p") and m.group("p2"))
                    or (m.group("crdr") or "").upper() == "DR" or bool(m.group("trail")))
        explicit = bool(sign or (m.group("p") and m.group("p2")) or m.group("crdr") or m.group("trail"))
        found.append(Money(-value if negative else value, explicit, m.start(), m.end()))
    return found


def _build_date(groups: dict, year: Optional[int], us_dates: bool) -> tuple[Optional[date], bool]:
    """Return (date, year_was_written)."""
    y = groups.get("y")
    explicit_year = y is not None
    if y is not None:
        y = int(y)
        if y < 100:
            y += 2000
    else:
        y = year or date.today().year
    try:
        if groups.get("mon"):
            month = MONTHS[groups["mon"][:3].lower()]
            return date(y, month, int(groups["d"])), explicit_year
        if groups.get("a"):
            a, b = int(groups["a"]), int(groups["b"])
            day, month = (b, a) if us_dates else (a, b)
            if month > 12 and day <= 12:       # clearly the other way round
                day, month = month, day
            return date(y, month, day), explicit_year
        return date(y, int(groups["m"]), int(groups["d"])), explicit_year
    except (ValueError, KeyError):
        return None, False


def match_date_start(line: str, year: Optional[int], us_dates: bool = False):
    """Date at the start of a line -> (date, rest_of_line, year_written) or (None, line, False)."""
    for pat in DATE_AT_START:
        m = pat.match(line)
        if m:
            d, explicit = _build_date(m.groupdict(), year, us_dates)
            if d:
                return d, line[m.end():], explicit
    return None, line, False


def find_dates(text: str, year: Optional[int] = None, us_dates: bool = False) -> list[date]:
    out = []
    for pat in DATE_ANYWHERE:
        for m in pat.finditer(text):
            d, _ = _build_date(m.groupdict(), year, us_dates)
            if d:
                out.append((m.start(), d))
    return [d for _, d in sorted(out)]


def guess_year(text: str) -> int:
    years = Counter(int(y) for y in re.findall(r"\b(20[0-9]{2})\b", text) if 2000 <= int(y) <= date.today().year + 1)
    return years.most_common(1)[0][0] if years else date.today().year


# ---------- statements ----------

SKIP = re.compile(
    r"\b(opening balance|closing balance|balance (?:brought|carried) forward|brought forward|"
    r"carried forward|total (?:debits|credits|deposits|withdrawals)|statement period|account summary|"
    r"page \d+ of \d+|transaction details|date\s+(?:transaction|description|details))\b",
    re.IGNORECASE,
)
OPENING = re.compile(r"\b(opening balance|brought forward)\b", re.IGNORECASE)
CREDIT_WORDS = re.compile(
    r"\b(DEPOSIT|SALARY|WAGES|PAYROLL|TRANSFER FROM|FROM|REFUND|REVERSAL|INTEREST PAID|"
    r"CREDIT INTEREST|CASHBACK|DIRECT CREDIT|RECEIVED|MONEY IN)\b", re.IGNORECASE)
DEBIT_WORDS = re.compile(
    r"\b(WITHDRAWAL|WDL|ATM|PURCHASE|POS|EFTPOS|PAYMENT|TRANSFER TO|TO|FEE|BPAY|DIRECT DEBIT|"
    r"CARD|VISA|MASTERCARD|CASH OUT|MONEY OUT)\b", re.IGNORECASE)


def fix_ocr(line: str) -> str:
    """Undo common OCR misreads of money signs: '-$' read as a cent sign, '~$', or 'S' for '$'."""
    line = line.replace("|", " ")
    line = re.sub(r"\s*¢\s*(?=\d)", " -$", line)
    line = re.sub(r"~\s*\$", "-$", line)
    line = re.sub(r"(?<=[-+])\s?S(?=\d)", "$", line)
    return " ".join(line.split())


@dataclass
class ParsedTxn:
    when: date
    description: str
    amount: Decimal           # negative = money out
    balance: Optional[Decimal]
    sign_source: str          # explicit | balance | keyword | guess
    source: str


@dataclass
class _Block:
    when: date
    parts: list
    monies: list
    extra: int = 0


def parse_statement_text(text: str, source: str = "", us_dates: bool = False,
                         year_hint: Optional[int] = None) -> list[ParsedTxn]:
    lines = [fix_ocr(l) for l in text.splitlines()]
    lines = [l for l in lines if l]
    year = year_hint or guess_year(text)

    # Banking-app screenshots put the date on its own line as a heading.
    dated = [match_date_start(l, year, us_dates) for l in lines]
    dated_count = sum(1 for d, _, _ in dated if d)
    dated_with_money = sum(1 for d, rest, _ in dated if d and find_money(rest))
    app_layout = dated_count > 0 and dated_with_money < 0.3 * dated_count

    blocks: list[_Block] = []
    opening: Optional[Decimal] = None
    current_date: Optional[date] = None
    last_month: Optional[int] = None
    cur: Optional[_Block] = None
    pending: list[str] = []

    for line in lines:
        if SKIP.search(line):
            if OPENING.search(line):
                m = find_money(line)
                if m:
                    opening = m[-1].value
            cur, pending = None, []
            continue

        d, rest, explicit_year = match_date_start(line, year, us_dates)
        if d and not explicit_year and last_month is not None:
            if d.month < last_month - 6:          # Dec -> Jan
                year += 1
                d = d.replace(year=year)
            elif d.month > last_month + 6:        # newest first, Jan -> Dec
                year -= 1
                d = d.replace(year=year)
        if d:
            last_month = d.month
            if explicit_year:
                year = d.year

        monies = find_money(rest if d else line)
        if d:
            current_date = d
            if not monies and (app_layout or len(rest.strip()) < 3):
                cur, pending = None, []
                continue
            cur = _Block(d, [rest], monies)
            blocks.append(cur)
            pending = []
        elif monies:
            if cur is not None and not cur.monies:
                cur.parts.append(line)
                cur.monies = monies
            elif current_date is not None:
                cur = _Block(current_date, pending + [line], monies)
                blocks.append(cur)
                pending = []
        else:
            if cur is not None and not cur.monies and cur.extra < 3:
                cur.parts.append(line)
                cur.extra += 1
            elif cur is not None and not app_layout and cur.extra < 2:
                cur.parts.append(line)
                cur.extra += 1
            elif app_layout:
                pending = (pending + [line])[-2:]

    blocks = [b for b in blocks if b.monies]
    ups = sum(1 for a, b in zip(blocks, blocks[1:]) if b.when > a.when)
    downs = sum(1 for a, b in zip(blocks, blocks[1:]) if b.when < a.when)
    if downs > ups:                               # newest first: walk oldest first for balances
        blocks.reverse()

    txns: list[ParsedTxn] = []
    prev_balance = opening
    for b in blocks:
        amount_m = b.monies[-2] if len(b.monies) >= 2 else b.monies[0]
        balance = b.monies[-1].value if len(b.monies) >= 2 else None
        description = _clean_description(" ".join(b.parts))
        value = abs(amount_m.value)

        if amount_m.explicit:
            amount, how = amount_m.value, "explicit"
        elif balance is not None and prev_balance is not None and abs(abs(balance - prev_balance) - value) <= Decimal("0.01"):
            amount, how = (value if balance > prev_balance else -value), "balance"
        elif CREDIT_WORDS.search(description) and not re.search(r"\bTRANSFER TO\b", description, re.I):
            amount, how = value, "keyword"
        elif DEBIT_WORDS.search(description):
            amount, how = -value, "keyword"
        else:
            amount, how = -value, "guess"

        if balance is not None:
            prev_balance = balance
        elif prev_balance is not None:
            prev_balance += amount
        txns.append(ParsedTxn(b.when, description or "(no description)", amount, balance, how, source))
    return txns


def _clean_description(text: str) -> str:
    text = MONEY.sub(" ", text)
    text = re.sub(r"(?<!\w)\$(?!\w)", " ", text)
    return " ".join(text.split()).strip(" -|")


def statement_from_file(path: Path, us_dates: bool = False) -> tuple[list[ParsedTxn], str]:
    text, method = file_text(path)
    return parse_statement_text(text, path.name, us_dates), method


def looks_like_statement(path: Path) -> bool:
    if path.suffix.lower() in CSV_EXT:
        return True
    txns, _ = statement_from_file(path)
    return len(txns) >= 4


# ---------- receipts ----------

TOTAL_LINE = re.compile(
    r"\b(TOTAL|AMOUNT DUE|BALANCE DUE|AMOUNT PAID|AMOUNT|PAID|CHARGED|PURCHASE|EFTPOS|"
    r"WITHDRAWAL|AMOUNT DISPENSED|CASH OUT|CASH)\b", re.IGNORECASE)
SUBTOTAL = re.compile(r"\bSUB\s?-?TOTAL\b", re.IGNORECASE)
CARD = re.compile(r"(?:[*Xx•#]{2,}[\s-]?)+(\d{4})\b")
CARD_LINE = re.compile(r"\b([CG].RD|ACCT|VISA|MASTERCARD|DEBIT|EFTPOS|PAN)\b", re.IGNORECASE)
MASKED_NUMBER = re.compile(r"[\dXx*#•]{4,}(\d{4})\b")   # OCR often reads '*' as 4 or 7
NOT_MERCHANT = re.compile(r"\b(TAX INVOICE|RECEIPT|CUSTOMER COPY|MERCHANT COPY|WELCOME|ABN|THANK)\b", re.IGNORECASE)


@dataclass
class Receipt:
    path: Path
    text: str
    method: str
    merchant: str
    when: Optional[date]
    time: str
    total: Optional[Decimal]
    card_last4: str


def parse_receipt_text(text: str, path: Path, method: str = "ocr", us_dates: bool = False) -> Receipt:
    lines = [" ".join(l.split()) for l in text.splitlines() if l.strip()]

    merchant = ""
    for l in lines[:8]:
        if len(re.findall(r"[A-Za-z]", l)) >= 3 and not NOT_MERCHANT.search(l) and not find_money(l):
            merchant = l[:60]
            break

    dates = find_dates(text, guess_year(text), us_dates)
    times = TIME.findall(text)

    total = None
    for l in lines:
        if TOTAL_LINE.search(l) and not SUBTOTAL.search(l):
            m = find_money(l)
            if m:
                total = abs(m[-1].value)
                if re.search(r"\bTOTAL\b", l, re.IGNORECASE):
                    break
    if total is None:
        amounts = [abs(m.value) for l in lines for m in find_money(l)]
        total = max(amounts) if amounts else None

    card = CARD.search(text)
    last4 = card.group(1) if card else ""
    if not last4:
        for l in lines:
            m = MASKED_NUMBER.search(l) if CARD_LINE.search(l) else None
            if m:
                last4 = m.group(1)
                break
    return Receipt(path, text, method, merchant, dates[0] if dates else None,
                   times[0] if times else "", total, last4)


def receipt_from_file(path: Path, us_dates: bool = False) -> Receipt:
    text, method = file_text(path)
    return parse_receipt_text(text, path, method, us_dates)
