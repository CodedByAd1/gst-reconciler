# GST invoice reconciler

Compares your purchase register with GSTR-2B and lists invoices that are matched, mismatched or missing.

**Live demo:** https://gst-reconciler-rho.vercel.app (try it with the files in `sample/`)

```
uv run uvicorn app:app --reload                                 # web page at http://localhost:8000
uv run reconcile.py sample/books.csv sample/gstr2b.json          # command line
uv run python -m unittest                                        # tests
npx vercel@latest deploy --prod                                  # deploy
```

Needs [uv](https://docs.astral.sh/uv/), which installs the rest. Sample data is synthetic. Keep real files in `data/`, which is left out of git and deploys.

- Invoices match on GSTIN + invoice number, ignoring case, separators and leading zeros.
- Amounts may differ by up to ₹1. Dates must be equal.
- Only the B2B section is read. Other non-empty sections, such as credit notes and amendments, trigger a warning.

The GSTR-2B layout follows [Vayana's API sample](https://docs.enriched-api.vayana.com/routes/basic/gstn/apis/returns/Gstr-Download-Lite-Api/gstr-2b/). It has not been checked against a file downloaded from the GST portal.
