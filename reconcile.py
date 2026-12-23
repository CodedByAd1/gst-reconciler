"""Match a purchase register (CSV) against a GSTR-2B file (JSON).

Usage: python reconcile.py books.csv gstr2b.json > result.csv
"""
import csv
import io
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

TAXES = ("igst", "cgst", "sgst")
AMOUNTS = ("taxable", *TAXES, "total")
FIELDS = ("gstin", "number", "date", *AMOUNTS)
TOLERANCE = Decimal("1")  # rupees; covers invoices rounded to the nearest rupee
GSTIN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3}")


def normalise_number(number):
    # Keep the split between groups: 1/11 and 11/1 are different invoices.
    groups = re.findall(r"[A-Z]+|[0-9]+", str(number).upper())
    return "-".join(g.lstrip("0") or "0" if g.isdigit() else g for g in groups)


def make_invoice(row):
    """Validate one invoice, given as a mapping with the FIELDS keys."""
    gstin = str(row["gstin"]).strip().upper()
    if not GSTIN.fullmatch(gstin):
        raise ValueError(f"invalid GSTIN {gstin!r}")
    number = str(row["number"]).strip()
    if not normalise_number(number):
        raise ValueError("invoice number is empty")
    invoice = {
        "gstin": gstin,
        "number": number,
        "date": datetime.strptime(str(row["date"]).strip().replace("/", "-"), "%d-%m-%Y").date(),
    }
    for field in AMOUNTS:
        text = str(row[field]).replace(",", "").strip()
        if not text and field in TAXES:
            text = "0"  # registers leave the tax that does not apply blank
        try:
            invoice[field] = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"invalid {field} {text!r}") from None
        if not invoice[field].is_finite():
            raise ValueError(f"invalid {field} {text!r}")
    return invoice


def decode(content, name):
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{name}: not a UTF-8 text file (in Excel, save as 'CSV UTF-8')") from None


def load_books(content):
    """Parse the bytes of a purchase register CSV."""
    reader = csv.DictReader(io.StringIO(decode(content, "purchase register"), newline=""), restval="")
    invoices = []
    try:
        missing = [f for f in FIELDS if f not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"missing columns: {', '.join(missing)}")
        for row in reader:
            invoices.append(make_invoice(row))
    except (ValueError, csv.Error) as e:
        raise ValueError(f"purchase register, line {reader.line_num}: {e}") from None
    return invoices


def load_gstr2b(content):
    """Parse the bytes of a GSTR-2B JSON file.

    Return (B2B invoices, names of non-empty sections that were not read).
    """
    text = decode(content, "GSTR-2B")
    try:
        return parse_gstr2b(json.loads(text, parse_float=Decimal))
    except json.JSONDecodeError:
        raise ValueError("GSTR-2B: not a valid JSON file") from None
    except (KeyError, TypeError, AttributeError, RecursionError) as e:
        raise ValueError(f"GSTR-2B: unexpected file layout ({type(e).__name__}: {e})") from None


def parse_gstr2b(doc):
    # The API nests the statement under data.data; accept any depth of "data".
    while isinstance(doc, dict) and "docdata" not in doc:
        doc = doc.get("data")
    if not isinstance(doc, dict):
        raise ValueError("GSTR-2B: no 'docdata' section, is this a GSTR-2B JSON file?")
    docdata = doc["docdata"]
    invoices = []
    for supplier in docdata.get("b2b", []):
        for inv in supplier["inv"]:
            # The API sample has tax per item; fall back to amounts on the invoice.
            lines = inv.get("items") or [inv]
            row = {"gstin": supplier["ctin"], "number": inv["inum"], "date": inv["dt"], "total": inv["val"]}
            row["taxable"] = sum(line["txval"] for line in lines)
            for tax in TAXES:
                row[tax] = sum(line.get(tax, 0) for line in lines)
            try:
                invoices.append(make_invoice(row))
            except ValueError as e:
                raise ValueError(f"GSTR-2B, invoice {inv['inum']}: {e}") from None
    return invoices, [name for name, rows in docdata.items() if name != "b2b" and rows]


def differences(book, filed):
    diffs = [f for f in AMOUNTS if abs(book[f] - filed[f]) > TOLERANCE]
    return diffs if book["date"] == filed["date"] else ["date", *diffs]


def reconcile(books, filed):
    """Return a list of (status, book invoice, GSTR-2B invoice, differing fields)."""
    groups = defaultdict(lambda: ([], []))
    for side, invoices in enumerate((books, filed)):
        for inv in invoices:
            groups[inv["gstin"], normalise_number(inv["number"])][side].append(inv)

    results = []
    for (gstin, number), (ours, theirs) in groups.items():
        # Every copy is compared with every other, so a crafted file could exhaust memory.
        if len(ours) * len(theirs) > 10_000:
            raise ValueError(f"invoice {number} from {gstin} is repeated too many times")
        # Numbers can repeat (duplicates, a new year's series): pair the closest first.
        pairs = sorted(
            ((differences(b, t), i, j) for i, b in enumerate(ours) for j, t in enumerate(theirs)),
            key=lambda pair: len(pair[0]),
        )
        used_ours, used_theirs = set(), set()
        for diffs, i, j in pairs:
            if i in used_ours or j in used_theirs:
                continue
            used_ours.add(i)
            used_theirs.add(j)
            results.append(("mismatched" if diffs else "matched", ours[i], theirs[j], diffs))
        results += [("missing_in_2b", b, None, []) for i, b in enumerate(ours) if i not in used_ours]
        results += [("missing_in_books", None, t, []) for j, t in enumerate(theirs) if j not in used_theirs]
    return results


def report(books_content, gstr2b_content):
    """Reconcile two files' bytes. Return (printable rows, sections not checked)."""
    books = load_books(books_content)
    filed, skipped = load_gstr2b(gstr2b_content)
    rows = []
    for status, book, theirs, diffs in reconcile(books, filed):
        inv = book or theirs
        rows.append({
            "status": status,
            "gstin": inv["gstin"],
            "number": inv["number"],
            "date": inv["date"].strftime("%d-%m-%Y"),
            "total": str(inv["total"]),
            "differences": "; ".join(f"{f}: books {book[f]}, 2B {theirs[f]}" for f in diffs),
        })
    return rows, skipped


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        rows, skipped = report(*(Path(p).read_bytes() for p in sys.argv[1:]))
    except (OSError, ValueError) as e:
        sys.exit(f"error: {e}")
    if skipped:
        print(f"warning: GSTR-2B sections not checked: {', '.join(skipped)}", file=sys.stderr)
    out = csv.DictWriter(
        sys.stdout, ["status", "gstin", "number", "date", "total", "differences"], lineterminator="\n"
    )
    out.writeheader()
    out.writerows(rows)


if __name__ == "__main__":
    main()
