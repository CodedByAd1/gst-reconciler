"""Measure extraction accuracy, cost and time on the synthetic invoices.

Usage: uv run make_invoices.py
       uv run evaluate.py [LIMIT] [MODEL]

Every invoice is a paid API call.
"""
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

import anthropic

from extract import MODEL, check, extract
from make_invoices import OUT
from reconcile import AMOUNTS, FIELDS, TAXES

# USD per million tokens (input, output), from the Claude API price list, December 2026
PRICES = {"claude-opus-5-6": (4, 20), "claude-sonnet-5-6": (2, 10), "claude-haiku-5-5": (0.10, 0.50)}


def is_correct(field, got, want):
    got = (got or "").strip()
    if field not in AMOUNTS:
        return got == want
    if not got and field in TAXES:
        got = "0"  # a tax that does not apply is not printed
    try:
        return Decimal(got.replace(",", "")) == Decimal(want)
    except InvalidOperation:
        return False


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    model = sys.argv[2] if len(sys.argv) > 2 else MODEL
    if model not in PRICES:
        sys.exit(f"no price known for {model}, choose from: {', '.join(PRICES)}")
    with open(OUT / "truth.csv", newline="", encoding="utf-8") as f:
        truths = list(csv.DictReader(f))[:limit]
    client = anthropic.Anthropic()

    def run(truth):
        start = time.perf_counter()
        try:
            fields, usage = extract((OUT / truth["file"]).read_bytes(), client, model)
        except ValueError as e:  # an unusable answer counts as every field wrong
            print(f"{truth['file']}: {e}")
            return dict.fromkeys(FIELDS), 0, time.perf_counter() - start
        cost = (usage.input_tokens * PRICES[model][0] + usage.output_tokens * PRICES[model][1]) / 1e6
        return fields, cost, time.perf_counter() - start

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, truths))

    wrong = {field: 0 for field in FIELDS}
    unflagged = 0
    for truth, (fields, _, _) in zip(truths, results):
        errors = [f for f in FIELDS if not is_correct(f, fields[f], truth[f])]
        for field in errors:
            wrong[field] += 1
            print(f"{truth['file']} {field}: got {fields[field]!r}, want {truth[field]!r}")
        unflagged += bool(errors) and not check(fields)

    n = len(truths)
    print(f"\n{model}, {n} synthetic invoices")
    for field in FIELDS:
        print(f"  {field:8} {n - wrong[field]}/{n}")
    total_fields = n * len(FIELDS)
    print(f"  all      {(total_fields - sum(wrong.values())) / total_fields:.1%} of fields")
    print(f"  invoices with an error that check() missed: {unflagged}")
    print(f"  cost     ${sum(r[1] for r in results) / n:.4f} per invoice")
    print(f"  time     {sorted(r[2] for r in results)[n // 2]:.1f} s median per invoice")
    # Paid results are worth keeping.
    (OUT / f"results-{model}.json").write_text(json.dumps(
        [{"file": t["file"], "fields": r[0], "cost": r[1], "seconds": r[2]} for t, r in zip(truths, results)],
        indent=1), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except (OSError, anthropic.AnthropicError) as e:
        sys.exit(f"error: {e}")
    except TypeError as e:  # what the SDK raises when it finds no credentials
        if "authentication" not in str(e):
            raise
        sys.exit("error: no Claude API credentials found, see README.md")
