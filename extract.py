"""Read invoices (PDF, PNG, JPEG, WebP) into a purchase register CSV with Claude.

Usage: uv run extract.py INVOICE_OR_FOLDER OUT.csv

Every invoice is a paid API call. Check the "check" column before reconciling.
"""
import base64
import csv
import sys
from pathlib import Path

import anthropic
from pydantic import BaseModel, Field

from reconcile import FIELDS, TAXES, TOLERANCE, make_invoice

MODEL = "claude-opus-5-6"
PROMPT = """Read this Indian GST purchase invoice and fill in the fields.
Copy what is printed. Do not calculate, correct or guess a value.
Use null for a field that is not printed or that you cannot read with confidence."""


class InvoiceFields(BaseModel):
    gstin: str | None = Field(description="GSTIN of the supplier who issued the invoice, not of the buyer")
    number: str | None = Field(description="Invoice number exactly as printed, not an order or challan number")
    date: str | None = Field(description="Invoice date as DD-MM-YYYY. Printed dates are day first")
    taxable: str | None = Field(description="Total taxable value of the invoice, digits and decimal point only")
    igst: str | None = Field(description="Total IGST amount, not the rate, digits and decimal point only")
    cgst: str | None = Field(description="Total CGST amount, not the rate, digits and decimal point only")
    sgst: str | None = Field(description="Total SGST or UTGST amount, not the rate, digits and decimal point only")
    total: str | None = Field(description="Final invoice total including tax, digits and decimal point only")


def content_block(content):
    for magic, media_type in (
        (b"%PDF-", "application/pdf"), (b"\x89PNG\r\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
    ):
        if content.startswith(magic):
            break
    else:
        if content[:4] != b"RIFF" or content[8:12] != b"WEBP":
            raise ValueError("not a PDF, PNG, JPEG or WebP file")
        media_type = "image/webp"
    data = base64.standard_b64encode(content).decode()
    kind = "document" if media_type == "application/pdf" else "image"
    return {"type": kind, "source": {"type": "base64", "media_type": media_type, "data": data}}


def extract(content, client, model=MODEL):
    """Return (fields as printed, token usage) for one invoice's bytes."""
    block = content_block(content)
    response = client.messages.parse(
        model=model,
        max_tokens=8000,
        output_config={"effort": "medium"},
        output_format=InvoiceFields,
        messages=[{"role": "user", "content": [block, {"type": "text", "text": PROMPT}]}],
    )
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise ValueError(f"the model gave no usable answer ({response.stop_reason})")
    return response.parsed_output.model_dump(), response.usage


def valid_gstin_checksum(gstin):
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    total = 0
    for i, char in enumerate(gstin[:14]):
        product = digits.index(char) * (1 + i % 2)
        total += product // 36 + product % 36
    return gstin[14] == digits[-total % 36]


def check(fields):
    """Return what a person should look at, or an empty string."""
    try:
        invoice = make_invoice({f: "" if fields[f] is None else fields[f] for f in FIELDS})
    except ValueError as e:
        return str(e)
    problems = []
    if not valid_gstin_checksum(invoice["gstin"]):
        problems.append("GSTIN check digit is wrong")
    if not any(invoice[t] for t in TAXES):
        problems.append("no tax found")
    if abs(invoice["taxable"] + sum(invoice[t] for t in TAXES) - invoice["total"]) > TOLERANCE:
        problems.append("taxable value and tax do not add up to the total")
    return "; ".join(problems)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    source, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    files = sorted(p for p in source.iterdir() if p.is_file()) if source.is_dir() else [source]
    client = anthropic.Anthropic()
    done = failed = 0
    # "x": never overwrite a register someone may have corrected by hand.
    with open(out_path, "x", newline="", encoding="utf-8-sig") as f:
        try:
            out = csv.DictWriter(f, [*FIELDS, "file", "check"])
            out.writeheader()
            for path in files:
                try:
                    fields, _ = extract(path.read_bytes(), client)
                except (ValueError, anthropic.BadRequestError) as e:
                    failed += 1
                    print(f"{path.name}: skipped, {e}", file=sys.stderr)
                    continue
                out.writerow({**fields, "file": path.name, "check": check(fields)})
                f.flush()  # keep what has been paid for if a later call fails
                done += 1
                print(f"{path.name}: {check(fields) or 'ok'}", file=sys.stderr)
        finally:
            if not done:  # an empty file would block the next try
                f.close()
                out_path.unlink()
    if failed:
        sys.exit(f"{failed} of {len(files)} files were not read")


if __name__ == "__main__":
    try:
        main()
    except (OSError, anthropic.AnthropicError) as e:
        sys.exit(f"error: {e}")
    except TypeError as e:  # what the SDK raises when it finds no credentials
        if "authentication" not in str(e):
            raise
        sys.exit("error: no Claude API credentials found, see README.md")
