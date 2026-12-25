---
name: add-document
description: Add a census report to the system and check that it loaded correctly. Use when given a new PDF or markdown report.
---

# Add a document

Markdown reports work now. Reading a PDF without markdown needs the OCR extra, which isn't built yet.

1. Load it with `make ingest`.
2. Add its PDF to `scripts/render_pages.py` and run that once, so the page viewer has its pages.
3. Read the load report: tables found, values loaded, rows that failed a check.
4. Open five citations across the document and compare each page by eye.
5. Look for measures or places the ontology doesn't know. Add them with the page that states them.
6. Add at least three golden questions for it, answers read from the PDF.
