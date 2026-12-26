---
name: add-document
description: Add a census report to the system and check that it loaded correctly. Use when given a new PDF or markdown report.
---

# Add a document

Markdown reports work now. Reading a PDF without markdown needs the OCR extra, which isn't built yet.

1. Put the markdown in `data/markdown/<slug>.md` and describe the report in `data/documents.yaml`: title, pages, how its page markers map to PDF pages. Then run `make ingest`.
2. Run `uv run python -m scripts.render_pages` once, so the page viewer has its pages. It needs the PDF, and reads the list from `data/documents.yaml`.
3. Read the load report: tables found, values loaded, rows that failed a check.
4. Open five citations across the document and compare each page by eye.
5. Look for measures or places the ontology doesn't know. Add them with the page that states them.
6. Add at least three golden questions for it, answers read from the PDF.
