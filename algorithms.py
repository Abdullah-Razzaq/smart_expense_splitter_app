"""Pure logic: splitting an expense, simplifying debts and reading receipts.

Nothing in this file touches Flask or the database, so each function can be
tried on its own from a Python shell.
"""
import heapq
import os
import re
import shutil
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from PIL import Image, ImageOps

try:
    import pytesseract
except ImportError:  # the Python package is missing; manual entry still works
    pytesseract = None

MAX_AMOUNT = Decimal("1000000000")
TOLERANCE = Decimal("0.01")


# ---------------------------------------------------------------------------
# Money helpers. Sums are done in whole cents so no money is lost to rounding.
# ---------------------------------------------------------------------------
def to_decimal(value):
    """Turn user input into a finite Decimal, or raise ValueError."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("Enter a number.")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError("Enter a number.") from None
    if not number.is_finite() or abs(number) > MAX_AMOUNT:
        raise ValueError("Enter a number up to 1,000,000,000.")
    return number


def to_cents(value):
    """4500.5 -> 450050"""
    amount = to_decimal(value)
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------------------
# Splitting one expense
# ---------------------------------------------------------------------------
def compute_splits(amount, split_type, entries):
    """Work out what each person owes for one expense.

    entries is a list of (user_id, value). The value is ignored for 'equal',
    is a money amount for 'exact' and a percentage for 'percent'.
    Returns {user_id: owed_amount}. The shares always add up to the amount.
    Raises ValueError with a readable message if the split is invalid.
    """
    total = to_cents(amount)
    if total <= 0:
        raise ValueError("Amount must be greater than zero.")
    if not entries:
        raise ValueError("Choose at least one person to split with.")

    if split_type == "equal":
        base, extra = divmod(total, len(entries))
        # The first `extra` people carry one more cent each: 100 / 3 = 33.34 + 33.33 + 33.33
        cents = {uid: base + (1 if i < extra else 0) for i, (uid, _) in enumerate(entries)}

    elif split_type == "exact":
        values = {uid: to_decimal(value) for uid, value in entries}
        if any(value < 0 for value in values.values()):
            raise ValueError("Shares cannot be negative.")
        entered = sum(values.values())
        target = Decimal(total) / 100
        if abs(entered - target) > TOLERANCE:
            raise ValueError(f"Shares add up to {entered:,.2f}, but the expense is {target:,.2f}.")
        cents = {uid: to_cents(str(value)) for uid, value in values.items()}
        # A difference within the tolerance goes to the largest share.
        largest = max(cents, key=cents.get)
        cents[largest] += total - sum(cents.values())

    elif split_type == "percent":
        percents = {uid: to_decimal(value) for uid, value in entries}
        if any(p < 0 or p > 100 for p in percents.values()):
            raise ValueError("Each percentage must be between 0 and 100.")
        entered = sum(percents.values())
        if abs(entered - 100) > TOLERANCE:
            raise ValueError(f"Percentages add up to {entered:,.2f}%, but they must total 100%.")
        raw = {uid: total * p / entered for uid, p in percents.items()}
        cents = {uid: int(value) for uid, value in raw.items()}
        # Hand leftover cents to whoever lost the most by rounding down.
        leftover = total - sum(cents.values())
        by_fraction = sorted(raw, key=lambda uid: raw[uid] - cents[uid], reverse=True)
        for uid in by_fraction[:leftover]:
            cents[uid] += 1

    else:
        raise ValueError("Split type must be equal, exact or percent.")

    return {uid: value / 100 for uid, value in cents.items() if value > 0}


# ---------------------------------------------------------------------------
# Debt simplification (greedy min-cash-flow)
# ---------------------------------------------------------------------------
def simplify_debts(balances: dict[int, float]) -> list[dict]:
    """Turn net balances into a short list of payments.

    1. Put debtors (< -0.01) and creditors (> 0.01) into two max-heaps.
    2. Take the largest debtor and the largest creditor.
    3. Transfer min(debt, credit). At least one of them reaches zero and drops out.
    4. Put back whoever still has a balance and repeat.

    Each payment clears at least one person, so n people need at most n - 1
    payments. With heaps the work is O(n log n).
    """
    debtors, creditors = [], []
    for user_id, balance in balances.items():
        cents = round(balance * 100)
        # heapq is a min-heap, so amounts are stored negated to pop the largest first.
        if cents < -1:
            heapq.heappush(debtors, (cents, user_id))
        elif cents > 1:
            heapq.heappush(creditors, (-cents, user_id))

    payments = []
    while debtors and creditors:
        debt, debtor = heapq.heappop(debtors)
        credit, creditor = heapq.heappop(creditors)
        debt, credit = -debt, -credit

        transfer = min(debt, credit)
        payments.append({"from_id": debtor, "to_id": creditor, "amount": round(transfer / 100, 2)})

        if debt > transfer:
            heapq.heappush(debtors, (-(debt - transfer), debtor))
        if credit > transfer:
            heapq.heappush(creditors, (-(credit - transfer), creditor))
    return payments


# ---------------------------------------------------------------------------
# Receipt OCR
# ---------------------------------------------------------------------------
OCR_MISSING_MESSAGE = (
    "Automatic scanning is off because Tesseract OCR is not installed on this computer. "
    "Fill in the details yourself, or paste the receipt text."
)

# 1,234.50 | 1234.50 | 1234 | 12,50 (comma as the decimal mark)
NUMBER = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+[.,]\d{1,2}|\d+)(?![\d%])"
DECIMAL_NUMBER = re.compile(r"(?<![\d.,/-])(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}(?![\d.%/-])")

# Checked in this order: the most specific label wins.
TOTAL_LABELS = [
    re.compile(r"\bgrand\s*t[o0]tal\b", re.I),
    re.compile(r"\bnet\s*(?:t[o0]tal|amount|payable)\b", re.I),
    re.compile(r"\b(?:amount|total|balance)\s*(?:due|payable)\b", re.I),
    re.compile(r"(?<!sub)(?<!sub[\s-])\bt[o0]tal\b(?!\s*(?:items?|qty|quantity|tax|gst|discount|savings?|saved))", re.I),
]

CATEGORY_KEYWORDS = {
    "Food": ["cafe", "coffee", "burger", "pizza", "mart", "restaurant", "bakery", "bakers", "grill",
             "biryani", "karahi", "bbq", "tikka", "kitchen", "foods", "food", "grocery", "groceries",
             "supermarket", "hypermarket", "chai", "tea", "juice", "kfc", "mcdonald", "mcdonald's", "dhaba"],
    "Transport": ["uber", "fuel", "careem", "petrol", "diesel", "taxi", "bus", "indrive", "yango", "toll",
                  "parking", "pso", "shell", "train", "railway", "airline", "ticket", "filling station",
                  "gas station", "daewoo", "faisal movers"],
    "Utilities": ["electric", "electricity", "gas", "wifi", "wi-fi", "internet", "broadband", "water bill",
                  "lesco", "iesco", "k-electric", "sngpl", "ssgc", "ptcl", "nayatel", "stormfiber"],
    "Entertainment": ["cinema", "movie", "netflix", "spotify", "concert", "bowling", "arcade", "museum"],
    "Shopping": ["clothing", "garments", "fashion", "shoes", "electronics", "mall", "boutique", "store",
                 "stationery", "pharmacy"],
    "Rent": ["rent", "lease", "landlord", "tenant"],
}

NOT_A_MERCHANT = re.compile(
    r"^(?:(?:sales|tax|cash|customer|original|duplicate)\s+)*(?:receipt|invoice|bill|copy)\b|^welcome\b"
    r"|^(?:tel|phone|ph|date|time|address|ntn|strn|gst|order|table|cashier)\b", re.I)


def _parse_number(text):
    if re.fullmatch(r"\d+,\d{1,2}", text):
        text = text.replace(",", ".")
    return float(text.replace(",", ""))


def _find_amount(lines):
    for label in TOTAL_LABELS:
        found = []
        for i, line in enumerate(lines):
            match = label.search(line)
            if not match:
                continue
            numbers = re.findall(NUMBER, line[match.end():])
            # Some receipts print the figure on the line below the label.
            if not numbers and i + 1 < len(lines) and re.fullmatch(
                    rf"\W*(?:rs|pkr|usd|eur|gbp)?\W*{NUMBER}\W*", lines[i + 1], re.I):
                numbers = re.findall(NUMBER, lines[i + 1])
            if numbers:
                found.append(_parse_number(numbers[-1]))
        found = [value for value in found if value > 0]
        if found:
            return max(found)

    decimals = [_parse_number(n) for line in lines for n in DECIMAL_NUMBER.findall(line)]
    decimals = [value for value in decimals if value > 0]
    return max(decimals) if decimals else None


def _find_title(lines):
    for line in lines:
        cleaned = re.sub(r"^[^\w]+|[^\w.)']+$", "", line).strip()
        letters = sum(ch.isalpha() for ch in cleaned)
        if letters >= 3 and letters >= len(cleaned) * 0.5 and not NOT_A_MERCHANT.search(cleaned):
            return (cleaned.title() if cleaned.isupper() else cleaned)[:100]
    return None


def _find_category(title, text):
    def hits(source, words):
        return sum(bool(re.search(rf"\b{re.escape(w)}s?\b", source, re.I)) for w in words)

    # The merchant name is the strongest clue, so it counts three times.
    scores = {category: hits(text, words) + 3 * hits(title or "", words)
              for category, words in CATEGORY_KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "Other"


def _find_date(text):
    candidates = []
    for y, m, d in re.findall(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", text):
        candidates.append((int(y), int(m), int(d)))
    for d, m, y in re.findall(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", text):
        candidates.append((int(y), int(m), int(d)))
    for y, m, d in candidates:
        try:
            found = date(y, m, d)
        except ValueError:
            continue
        if found <= date.today():
            return found.isoformat()
    return None


def parse_receipt_text(text: str) -> dict:
    """Pull amount, title, category and date out of plain receipt text with regex."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = _find_title(lines)
    amount = _find_amount(lines)
    return {
        "success": True,
        "amount": amount,
        "title": title,
        "category": _find_category(title, text),
        "date": _find_date(text),
        "raw_text": text.strip(),
    }


def _locate_tesseract():
    """Return the tesseract program's path, or None if it is not installed."""
    candidates = [
        os.environ.get("TESSERACT_CMD"),
        shutil.which("tesseract"),
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",  # the Windows installer skips PATH
    ]
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def parse_receipt(image_path: str) -> dict:
    """Read a receipt image. Never raises: failures come back as a message."""
    command = _locate_tesseract()
    if pytesseract is None or command is None:
        return {"success": False, "ocr_available": False, "message": OCR_MISSING_MESSAGE}

    try:
        pytesseract.pytesseract.tesseract_cmd = command
        with Image.open(image_path) as original:
            image = ImageOps.exif_transpose(original)      # undo phone-camera rotation
            image = ImageOps.autocontrast(image.convert("L"))  # grayscale, stronger contrast
            if image.width < 1000:                         # small text reads better enlarged
                scale = 1000 / image.width
                image = image.resize((1000, max(1, round(image.height * scale))))
            text = pytesseract.image_to_string(image, timeout=30)
    except pytesseract.TesseractNotFoundError:
        return {"success": False, "ocr_available": False, "message": OCR_MISSING_MESSAGE}
    except Exception as error:  # bad language data, timeout, unreadable image...
        print(f"Receipt OCR failed: {error}")
        return {"success": False, "ocr_available": True,
                "message": "This receipt could not be read. Fill in the details yourself."}

    if not text.strip():
        return {"success": False, "ocr_available": True,
                "message": "No text found in this image. Try a sharper, closer photo."}
    return parse_receipt_text(text)
