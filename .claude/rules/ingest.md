---
paths:
  - "src/censei/ingest/**"
  - "src/censei/ontology/**"
  - "data/**"
---

# Ingestion and ontology

- `pdf_page` is always the 1-based page of the PDF file. Never store a markdown marker as a page.
- Identify a table by its title, never by its statement number.
- A value that fails a check is kept and marked `failed`. Never correct or drop it silently.
- The reports contradict themselves in places. That is real content, not a parsing bug. Check the footnotes first: some gaps are explained there (Madhya Pradesh p17, one town declassified).
- Every ontology relationship needs the page that states it. Nothing from general knowledge.
- Loading the same document twice must change nothing.
