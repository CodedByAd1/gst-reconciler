"""Make synthetic invoices with known answers, to measure extraction.

Usage: uv run make_invoices.py [COUNT]     writes data/synthetic/
"""
import csv
import random
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from extract import valid_gstin_checksum
from reconcile import FIELDS

OUT = Path(__file__).parent / "data" / "synthetic"
CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
STATES = ("07", "09", "21", "24", "27", "29", "33")
FIRMS = ("Test Traders", "Sample Steel Works", "Demo Electricals", "Example Paper Mart", "Mock Textiles")
ITEMS = ("Copper wire", "A4 paper ream", "Steel bracket", "Cotton fabric", "LED panel", "Packing tape")


def money(value):
    return value.quantize(Decimal("0.01"))


def grouped(value):
    """1234567.80 -> 12,34,567.80"""
    whole, paise = f"{value:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"{tail}.{paise}"


def make_gstin(rng, state):
    letters = "".join(rng.choices(CHARS[10:], k=5))
    body = f"{state}{letters}{rng.randrange(10000):04}{rng.choice(CHARS[10:])}{rng.randint(1, 9)}Z"
    return next(body + c for c in CHARS if valid_gstin_checksum(body + c))


def make_one(rng):
    """Return (true fields, page image)."""
    state = rng.choice(STATES)
    buyer_state = state if rng.random() < 0.6 else rng.choice([s for s in STATES if s != state])
    day = date(2026, 4, 1) + timedelta(days=rng.randrange(240))
    lines = [(rng.choice(ITEMS), rng.randint(1, 40), money(Decimal(rng.randint(2000, 900000)) / 100))
             for _ in range(rng.randint(1, 6))]
    rate = rng.choice((5, 18, 40))
    taxable = sum(qty * price for _, qty, price in lines)
    truth = dict.fromkeys(("igst", "cgst", "sgst"), Decimal("0.00"))
    if state == buyer_state:
        truth["cgst"] = truth["sgst"] = money(taxable * rate / 200)
    else:
        truth["igst"] = money(taxable * rate / 100)
    serial = rng.randint(1, 9999)
    truth |= {
        "gstin": make_gstin(rng, state),
        "number": rng.choice((f"INV/26-27/{serial:04}", f"{serial}", f"TS-{serial:05}", f"GST{serial}/26")),
        "date": day.strftime("%d-%m-%Y"),
        "taxable": taxable,
        "total": taxable + sum(truth.values()),
    }

    page = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(page)

    def text(x, y, value, size=26, anchor="la"):
        draw.text((x, y), value, "black", ImageFont.load_default(size), anchor)

    text(80, 80, rng.choice(FIRMS), 48)
    text(80, 150, f"{rng.choice(('GSTIN', 'GSTIN/UIN', 'GST No.'))}: {truth['gstin']}")
    text(1160, 80, "TAX INVOICE", 34, "ra")
    printed_day = day.strftime(rng.choice(("%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d.%m.%y")))
    meta = [
        f"{rng.choice(('Invoice No.', 'Bill No', 'Inv #'))}: {truth['number']}",
        f"{rng.choice(('Date', 'Invoice Date', 'Dated'))}: {printed_day}",
        # Look-alikes that must not be picked up.
        f"PO No.: PO-{rng.randint(1000, 9999)}",
        f"Due Date: {(day + timedelta(days=30)).strftime('%d-%m-%Y')}",
    ]
    rng.shuffle(meta)
    for i, line in enumerate(meta):
        text(1160, 150 + 40 * i, line, anchor="ra")
    text(80, 330, "Bill To: Synthetic Buyer Pvt Ltd")
    text(80, 370, f"GSTIN: {make_gstin(rng, buyer_state)}")

    y = 470
    for x, heading in ((80, "Description"), (640, "Qty"), (900, "Rate"), (1160, "Amount")):
        text(x, y, heading, anchor="la" if x == 80 else "ra")
    draw.line((80, y + 40, 1160, y + 40), "black", 2)
    for name, qty, price in lines:
        y += 55
        for x, value in ((80, name), (640, str(qty)), (900, grouped(price)), (1160, grouped(qty * price))):
            text(x, y, value, anchor="la" if x == 80 else "ra")
    draw.line((80, y + 50, 1160, y + 50), "black", 2)
    summary = [(rng.choice(("Taxable Value", "Sub Total")), taxable)]
    if truth["igst"]:
        summary.append((f"IGST @ {rate}%", truth["igst"]))
    else:
        summary += [(f"CGST @ {rate / 2:g}%", truth["cgst"]), (f"SGST @ {rate / 2:g}%", truth["sgst"])]
    summary.append((rng.choice(("Grand Total", "Invoice Total")), truth["total"]))
    y += 30
    for label, value in summary:
        y += 50
        text(900, y, label, anchor="ra")
        text(1160, y, grouped(value), anchor="ra")
    text(80, 1640, "Synthetic test data. Not a real invoice.", 20)
    return {f: str(truth[f]) for f in FIELDS}, page


def photograph(page, rng):
    """Tilt, blur and dim the page like a phone photo."""
    page = page.rotate(rng.uniform(-3, 3), Image.Resampling.BICUBIC, expand=True, fillcolor=(120, 110, 100))
    page = page.filter(ImageFilter.GaussianBlur(rng.uniform(0.5, 1.6)))
    dark, light = rng.randint(30, 80), rng.randint(170, 235)
    return page.point([dark + (light - dark) * v // 255 for v in range(256)] * 3)


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    rng = random.Random(1)  # same invoices every time, so results can be compared
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "truth.csv", "w", newline="", encoding="utf-8") as f:
        out = csv.DictWriter(f, ["file", *FIELDS])
        out.writeheader()
        for i in range(count):
            truth, page = make_one(rng)
            # A quarter are clean PDFs, the rest look like phone photos.
            if i % 4 == 0:
                name = f"{i:03}.pdf"
                page.save(OUT / name, resolution=150)
            else:
                name = f"{i:03}.jpg"
                photograph(page, rng).save(OUT / name, quality=rng.randint(35, 85))
            out.writerow({"file": name, **truth})
    print(f"{count} invoices written to {OUT}")


if __name__ == "__main__":
    main()
