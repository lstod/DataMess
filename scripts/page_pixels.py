#!/usr/bin/env python3
"""The one way a pipeline in the OCR comparison gets a page, and the check that its source is real.

    scripts/page_pixels.py --provenance --corpus-root /tmp/fx --seed 42 --seed 43 --seed 9001

Every pipeline -- vision, Tesseract, and the two field layers that read Tesseract's output --
has to be scored on the same pixels, or the comparison is between two different pictures of a
page. Those pixels are fixed by ocr-corpus's ruling (``.tollpoint/_ruling-scan-pixels.md``):
the JPEG an image-only PDF actually stores, decoded at its native 200 DPI size by
``scan_key.scan_pixels``. Nothing here re-derives them. This module only

- wraps ``scan_key.verified_page`` as ``verified_scan``, adding the fixture-page check against
  ``thresholds.json["pages"]`` once that file exists, so a tuning or smoke page is held to the
  hashes the thresholds were tuned on and not only to a scratch file written the same day;
- turns a verified page into PNG bytes, the same bytes for Tesseract's stdin and the model's
  image block, with nothing in the file a decoder could read differently;
- and runs the **provenance** check that has to pass before a scratch fixture tree's
  ``scan-pixels.sha256`` is written at all.

**Why the provenance check exists.** A fixture tree is regenerated into scratch, so its pixel
reference is written by the same run that will be checked against it -- self-referential on
its own. What anchors it is that the *text-layer* PDFs of the same regeneration re-render to
their ``pages.sha256`` lines, and that seed 42's ``pages.sha256`` is byte-equal to the one
committed under ``corpus/``. Those hashes are the corpus's own determinism contract, so a tree
that passes both is the corpus and not a lookalike. Scans cannot be checked that way:
degrade.py hashes a scan before its JPEG save, so no decode of the file ever equals its line.

**The render is provenance only.** ``render_page`` is the 200 DPI pypdfium2 render the corpus
hashes text-layer pages with. It is called by ``--provenance`` and by nothing else, and no
pipeline is ever fed it -- a render of a scan is a resample of the stored image (1655 px wide
against the stored 1654), which is exactly the difference the ruling exists to rule out.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_key  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
CORPUS_PAGES = REPO / "corpus" / "pages.sha256"
PURPOSES = ("test", "tuning", "smoke")


# ------------------------------------------------------------------------------ the pixels


def render_page(pdf: Path | bytes, index: int = 0):
    """Page ``index`` rendered at 200 DPI, L-mode -- how degrade.py hashes a text-layer page.

    Provenance only. A pipeline never sees this image.
    """
    import pypdfium2 as pdfium

    import degrade

    source = pdf if isinstance(pdf, (bytes, bytearray)) else str(pdf)
    document = pdfium.PdfDocument(source)
    try:
        return document[index].render(scale=degrade.DPI / 72).to_pil().convert("L")
    finally:
        document.close()


def png_bytes(image) -> bytes:
    """The page as PNG, with no dpi, text or time chunk, so two calls give the same bytes.

    ``optimize`` is off because it searches filter strategies and the result is not something
    to depend on; level 6 is zlib's default and is deterministic for a given input.
    """
    buf = BytesIO()
    image.save(buf, "PNG", optimize=False, compress_level=6)
    return buf.getvalue()


def _thresholds_pages() -> tuple[dict[str, str] | None, str]:
    import ocr_preflight as pf

    if not pf.THRESHOLDS.is_file():
        return None, pf.display(pf.THRESHOLDS)
    return json.loads(pf.THRESHOLDS.read_text()).get("pages", {}), pf.display(pf.THRESHOLDS)


def verified_scan(purpose: str, seed: int, source_file: str, corpus_root: Path | None = None):
    """The verified native page image, or SystemExit naming the page.

    ``test`` pages are checked against the committed ``corpus-ocr/<seed>/scan-pixels.sha256``.
    ``tuning`` and ``smoke`` pages are checked against ``<corpus_root>/<seed>/scan-pixels.sha256``
    and, once ``thresholds.json`` exists, against its ``pages`` line as well -- which is the
    fixture pages' committed reference after pre-registration commit A.
    """
    if purpose not in PURPOSES:
        raise SystemExit(f"error: --purpose {purpose} is not one of {PURPOSES}")
    if purpose == "test":
        return scan_key.verified_page(seed, source_file, Path(corpus_root) if corpus_root else scan_key.OCR_ROOT)
    if corpus_root is None:
        raise SystemExit(f"error: --purpose {purpose} needs --corpus-root, the scratch fixture tree")
    image = scan_key.verified_page(seed, source_file, Path(corpus_root))
    pages, where = _thresholds_pages()
    if pages is not None:
        key = f"{seed}/{source_file}#1"
        recorded = pages.get(key)
        if recorded is None:
            raise SystemExit(f"error: no pixel reference for {key} in {where}")
        actual = scan_key.pixel_sha256(image)
        if actual != recorded:
            raise SystemExit(f"error: {key} pixels {actual} != thresholds.json pages {recorded}")
    return image


# ------------------------------------------------------------------------------ provenance


def _pages_lines(path: Path) -> list[tuple[str, str, int]]:
    out = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        digest, _, ref = line.partition("  ")
        name, _, n = ref.rpartition("#")
        out.append((digest, name, int(n)))
    return out


def provenance(corpus_root: Path, seeds: list[int]) -> list[str]:
    """Check each seed's text-layer pages and seed 42's pages.sha256; SystemExit on the first miss."""
    corpus_root = Path(corpus_root)
    report = []
    for seed in seeds:
        tree = corpus_root / str(seed)
        manifest = json.loads((tree / "manifest.json").read_text())
        scanned = {e["source_file"] for e in scan_key.scan_only(manifest)}
        checked = 0
        for digest, name, n in _pages_lines(tree / "pages.sha256"):
            if name in scanned:
                continue
            pdf = tree / "inbox" / name
            actual = hashlib.sha256(render_page(pdf, n - 1).tobytes()).hexdigest() if pdf.is_file() else "missing"
            if actual != digest:
                raise SystemExit(f"error: provenance: {seed}/{name}#{n} renders {actual} != pages.sha256 {digest}")
            checked += 1
        if checked == 0:
            raise SystemExit(f"error: provenance: {seed} has no text-layer page in pages.sha256 to re-render")
        line = f"{seed}: {checked} text-layer pages re-render to pages.sha256"
        if seed == 42:
            if (tree / "pages.sha256").read_bytes() != CORPUS_PAGES.read_bytes():
                raise SystemExit(f"error: provenance: {tree / 'pages.sha256'} differs from corpus/pages.sha256")
            line += "; pages.sha256 equals corpus/pages.sha256"
        print(line)
        report.append(line)
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provenance", action="store_true", required=True, help="Check a scratch fixture tree.")
    ap.add_argument("--corpus-root", type=Path, required=True, help="The tree holding <seed>/ directories.")
    ap.add_argument("--seed", type=int, action="append", required=True, help="Repeatable.")
    args = ap.parse_args()
    provenance(args.corpus_root, args.seed)
    print("provenance ok: run scan_key.py --pixels on each seed next")
    return 0


if __name__ == "__main__":
    sys.exit(main())
