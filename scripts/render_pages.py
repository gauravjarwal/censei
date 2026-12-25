"""Makes the page images the page viewer shows, and records where each word is printed.

Run once, when a report is added: uv run python -m scripts.render_pages
The results are in git, so nobody else needs the PDFs, which are 118 MB.
"""

import gzip
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pypdfium2 as pdfium
import yaml

DATA = Path("data")
WIDTH = 1100
QUALITY = 50


def words_on(page: pdfium.PdfPage) -> list[list[str | float]]:
    """Each word and its box, as shares of the page's width and height from the top left."""
    left, bottom, right, top = page.get_bbox()
    width, height = right - left, top - bottom
    text = page.get_textpage()
    words = []
    letters: list[int] = []
    count = text.count_chars()
    for i in range(count + 1):
        letter = text.get_text_range(i, 1) if i < count else " "
        if letter.strip():
            letters.append(i)
            continue
        if letters:
            boxes = [text.get_charbox(k) for k in letters]
            word = "".join(text.get_text_range(k, 1) for k in letters)
            box = (
                (min(b[0] for b in boxes) - left) / width,
                (top - max(b[3] for b in boxes)) / height,
                (max(b[2] for b in boxes) - left) / width,
                (top - min(b[1] for b in boxes)) / height,
            )
            words.append([word, *(round(side, 4) for side in box)])
        letters = []
    return words


def render(slug: str, sha256: str) -> str:
    source = DATA / "pdf" / f"{slug}.pdf"
    if hashlib.sha256(source.read_bytes()).hexdigest() != sha256:
        raise ValueError(f"{source} is not the file documents.yaml describes")
    folder = DATA / "pages" / slug
    folder.mkdir(parents=True, exist_ok=True)
    words = {}
    with pdfium.PdfDocument(source) as pdf:
        for number, page in enumerate(pdf, start=1):
            image = page.render(scale=WIDTH / page.get_width()).to_pil().convert("RGB")
            image.save(folder / f"{number:03}.webp", quality=QUALITY, method=6)
            if page.get_rotation() == 0 and (found := words_on(page)):
                words[number] = found
    if words:
        packed = json.dumps(words, ensure_ascii=False, separators=(",", ":")).encode()
        (folder / "words.json.gz").write_bytes(gzip.compress(packed, mtime=0))
    return f"{slug}: {number} pages, {len(words)} with known word positions"


def main() -> None:
    reports = yaml.safe_load((DATA / "documents.yaml").read_text())
    with ProcessPoolExecutor() as pool:
        for line in pool.map(
            render, [r["slug"] for r in reports], [r["pdf_sha256"] for r in reports]
        ):
            print(line)


if __name__ == "__main__":
    main()
