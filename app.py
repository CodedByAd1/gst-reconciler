"""Web page for the reconciler. Run: uv run uvicorn app:app --reload"""
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse

from reconcile import report

MAX_BYTES = 4 * 1024 * 1024  # both files together; Vercel rejects request bodies over 4.5 MB
app = FastAPI(title="GST invoice reconciler")


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(Path(__file__).parent / "index.html")


@app.post("/reconcile")
def reconcile_files(books: UploadFile, gstr2b: UploadFile):
    if books.size + gstr2b.size > MAX_BYTES:
        raise HTTPException(413, "The files are too large.")
    try:
        rows, skipped = report(books.file.read(), gstr2b.file.read())
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"rows": rows, "skipped": skipped}
