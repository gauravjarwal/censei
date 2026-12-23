---
name: add-document
description: Add a census report to the system and check that it loaded correctly. Use when given a new PDF or markdown report.
---

# Add a document

The commands arrive in phase 2 (markdown) and the OCR extra (PDF). If one doesn't exist yet, say so.

1. Load it with `make ingest`.
2. Read the load report: tables found, values loaded, rows that failed a check.
3. Open five citations across the document and compare each page by eye.
4. Look for measures or places the ontology doesn't know. Add them with the page that states them.
5. Add at least three golden questions for it, answers read from the PDF.
