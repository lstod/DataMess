#!/usr/bin/env python3
"""The OCR comparison's answer key: which fields are on a scan, and which pixels a scan is.

    scripts/scan_key.py --verify                        corpus-ocr/ against its MANIFESTS.sha256
    scripts/scan_key.py --verify --committed --pixels-too
    scripts/scan_key.py --verify --root /tmp/c          a scratch build, before it is committed
    scripts/scan_key.py --pixels /tmp/fixtures/42       write scan-pixels.sha256 for any seed dir

Importable, and imported by every pipeline in the comparison, so that there is one answer to
each of three questions rather than one per script.

**Which fields count.** The comparison is about scans, and a manifest declares every document.
``scan_only(manifest)`` keeps the documents whose ``scanned`` is true and files each under one
bucket, ``degradation.case``. Not under the document's own ``mess_cases``: the case 2, 7 and 8
scans carry only ``[2]``, ``[7]`` and ``[8]``, the out-of-scope scans carry ``[1, 10]``, and a
field counted under every tag it carries would be counted twice in some buckets and missing
from others. ``degradation.case`` is the one tag that puts every scan in exactly one place. The
fields themselves come back verbatim, because the hashed manifest has to stay the only answer
key -- a filter that rewrote a value would be a second one.

**Whether the answer key moved.** ``corpus-ocr/MANIFESTS.sha256`` was committed before any
extraction ran. ``verify`` and ``load_test_manifests`` recompute every hash it lists, and with
``require_committed`` also insist the files are the ones in HEAD, so a manifest edited after
the results were seen is refused rather than quietly scored against.

**Which pixels a scan is.** Not the 200 DPI render and not ``pages.sha256``. degrade.py hashes
the degraded image *before* Pillow saves it into the PDF as a JPEG, so no decode of the file
can ever equal that line, and a pdfium render of the page is 1655 px wide where the stored
image is 1654 -- a resample of the thing being measured. ``scan_pixels`` returns the JPEG the
PDF actually holds, decoded at its native size, which is exactly 200 DPI, agrees with pdfium's
own decoder, and is identical across regenerations of a seed even though the PDF bytes are not
(``.tollpoint`` ruling, 2026-12-07). Every pipeline reads its page through ``verified_page``,
which checks it against ``scan-pixels.sha256`` first.

Pillow and pypdfium2 are imported inside the pixel functions only, so the answer-key half of
this module loads with the standard library alone.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import FIXTURE_SEEDS  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OCR_ROOT = REPO / "corpus-ocr"
INDEX_NAME = "MANIFESTS.sha256"
PIXELS_NAME = "scan-pixels.sha256"
SEED_FILES = ("manifest.json", "pages.sha256", PIXELS_NAME)

# 31007 is missing on purpose: corpus.py rejects it (too few paying clients for the eight
# remittances). The seeds are outside FIXTURE_SEEDS and are not 7777, which has been looked at.
TEST_SEEDS: tuple[int, ...] = (31001, 31002, 31003, 31004, 31005, 31006, 31008, 31009, 31010, 31011)
NEVER_TEST = frozenset((*FIXTURE_SEEDS, 7777))
BUCKETS = (1, 2, 7, 8)
DPI = 200

INDEX_FORMAT = "docmess-ocr-corpus/1"
# The header, in the order it is written. "rejected" may repeat and may be absent.
HEADER_KEYS = (
    "bizdata",
    "bizdata-generator-sha256",
    "docmess",
    "period",
    "platform",
    "pypdfium2",
    "pillow",
    "seeds",
    "rejected",
    "combined-manifests-sha256",
)
FIX = "the answer key changed after the manifest hash commit: git checkout -- corpus-ocr/ (or disclose a regeneration commit)"
BIZDATA_HINT = "<BizData db98e8e>"

_HASH_LINE = re.compile(r"^([0-9a-f]{64})  (\S.*)$")


# --------------------------------------------------------------------------- the scan-only key


def scan_only(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """One entry per scanned document, sorted by source_file. Pure: nothing read, nothing mutated.

    The envelope keys are the ones a record carries, so a scorer can join on them directly, plus
    ``bucket``. Everything is deep-copied, so a caller that edits a returned field has edited
    its own copy and not the answer key.
    """
    out: list[dict[str, Any]] = []
    for doc in manifest["documents"]:
        scanned = doc.get("scanned") is True
        degradation = doc.get("degradation")
        name = doc.get("source_file")
        if scanned and not degradation:
            raise ValueError(f"{name}: scanned with no degradation block")
        if degradation and not scanned:
            raise ValueError(f"{name}: has a degradation block but is not marked scanned")
        if not scanned:
            continue
        case = degradation.get("case")
        if case not in BUCKETS:
            raise ValueError(f"{name}: degradation.case {case!r} is not one of {BUCKETS}")
        if list(doc.get("pages", [])) != [1, 1]:
            raise ValueError(f"{name}: pages {doc.get('pages')!r}, and every scan is one page")
        out.append(
            copy.deepcopy(
                {
                    "seed": manifest["seed"],
                    "source_file": name,
                    "pages": [1, 1],
                    "document_id": doc.get("document_id"),
                    "document_type": doc.get("document_type"),
                    "supersedes": doc.get("supersedes"),
                    "duplicate_of": doc.get("duplicate_of"),
                    "bucket": case,
                    "fields": doc.get("fields", {}),
                }
            )
        )
    out.sort(key=lambda e: e["source_file"])
    return out


# ------------------------------------------------------------------------------ the index


def read_index(path: Path = OCR_ROOT / INDEX_NAME) -> dict[str, Any]:
    """Parse MANIFESTS.sha256. ValueError on anything that is not exactly the documented format."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: not UTF-8 ({exc})") from None
    if "\r" in text:
        raise ValueError(f"{path}: CR line endings")
    if not text.endswith("\n"):
        raise ValueError(f"{path}: no trailing newline")
    lines = text[:-1].split("\n")
    if lines[0] != f"# {INDEX_FORMAT}":
        raise ValueError(f"{path}: first line is {lines[0]!r}, not '# {INDEX_FORMAT}'")

    index: dict[str, Any] = {"format": INDEX_FORMAT, "rejected": {}, "files": {}}
    order: list[str] = []
    for n, line in enumerate(lines[1:], start=2):
        if not line:
            raise ValueError(f"{path}: line {n} is blank")
        if line.startswith("# "):
            if index["files"]:
                raise ValueError(f"{path}: line {n} is a header line after the hash lines")
            key, _, value = line[2:].partition(" ")
            if key not in HEADER_KEYS or not value:
                raise ValueError(f"{path}: line {n} has an unknown or empty header {key!r}")
            if key == "rejected":
                seed, _, reason = value.partition(" ")
                if not seed.isdigit() or not reason:
                    raise ValueError(f"{path}: line {n} is not '# rejected <seed> <reason>'")
                index["rejected"][int(seed)] = reason
            elif key in index:
                raise ValueError(f"{path}: line {n} repeats {key!r}")
            else:
                index[key] = value
            if not order or order[-1] != key:
                order.append(key)
            continue
        match = _HASH_LINE.match(line)
        if not match:
            raise ValueError(f"{path}: line {n} is neither a header nor a sha256 line")
        digest, rel = match.groups()
        if rel in index["files"]:
            raise ValueError(f"{path}: line {n} lists {rel} twice")
        index["files"][rel] = digest

    expected = [k for k in HEADER_KEYS if k in order]
    missing = [k for k in HEADER_KEYS if k != "rejected" and k not in order]
    if missing:
        raise ValueError(f"{path}: header lacks {missing}")
    if order != expected:
        raise ValueError(f"{path}: header keys out of order: {order}")

    try:
        index["seeds"] = [int(s) for s in index["seeds"].split()]
    except ValueError:
        raise ValueError(f"{path}: '# seeds' is not a list of integers") from None
    if not re.fullmatch(r"[0-9a-f]{64}", index["combined-manifests-sha256"]):
        raise ValueError(f"{path}: '# combined-manifests-sha256' is not a sha256")
    index["combined"] = index["combined-manifests-sha256"]
    index["versions"] = _parse_versions(index, path)
    return index


def _parse_versions(index: dict[str, Any], path: Path) -> dict[str, str]:
    """The platform and pixel-library builds the pixel hashes were made with."""
    found = {}
    for key, pattern in (
        ("platform", r"(?P<platform>\S+) python (?P<python>\S+)"),
        ("pypdfium2", r"(?P<pypdfium2>\S+) pdfium (?P<pdfium>\S+)"),
        ("pillow", r"(?P<pillow>\S+) libjpeg-turbo (?P<libjpeg_turbo>\S+)"),
    ):
        match = re.fullmatch(pattern, index[key])
        if not match:
            raise ValueError(f"{path}: '# {key}' is {index[key]!r}")
        found.update(match.groupdict())
    return found


def combined_sha256(root: Path, seeds) -> str:
    """sha256 of the seeds' manifest.json bytes, concatenated in the given order."""
    digest = hashlib.sha256()
    for seed in seeds:
        digest.update((Path(root) / str(seed) / "manifest.json").read_bytes())
    return digest.hexdigest()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


def _committed_problems(root: Path, rels: list[str]) -> list[str]:
    """`not tracked` and `differs from HEAD` lines for the listed files, relative to root."""
    try:
        inside = root.resolve().relative_to(REPO.resolve())
    except ValueError:
        return [f"{rel}: not tracked in the DocMess repo" for rel in rels]
    paths = {rel: (inside / rel).as_posix() for rel in rels}
    tracked = set(_git("ls-files", "--", *paths.values()).stdout.splitlines())
    changed = set(_git("diff", "--name-only", "HEAD", "--", *paths.values()).stdout.splitlines())
    problems = []
    for rel, path in paths.items():
        if path not in tracked:
            problems.append(f"{rel}: not tracked in the DocMess repo")
        elif path in changed:
            problems.append(f"{rel}: differs from HEAD")
    return problems


def verify(root: Path = OCR_ROOT, require_committed: bool = False) -> list[str]:
    """Every way root disagrees with its MANIFESTS.sha256, as fixed sentences. [] when fine."""
    root = Path(root)
    index_path = root / INDEX_NAME
    if not index_path.is_file():
        return [f"{INDEX_NAME}: missing"]
    try:
        index = read_index(index_path)
    except ValueError as exc:
        return [f"{INDEX_NAME}: malformed: {exc}"]

    problems: list[str] = []
    for rel, recorded in index["files"].items():
        path = root / rel
        if not path.is_file():
            problems.append(f"{rel}: missing")
            continue
        actual = _sha256(path)
        if actual != recorded:
            problems.append(f"{rel}: sha256 {actual} != recorded {recorded}")

    seeds = index["seeds"]
    try:
        combined = combined_sha256(root, seeds)
    except OSError:
        combined = "uncomputable (a listed manifest is missing)"
    if combined != index["combined"]:
        problems.append(f"combined-manifests-sha256: {combined} != recorded {index['combined']}")

    present = sorted(int(p.name) for p in root.iterdir() if p.is_dir() and p.name.isdigit())
    for seed in present:
        if seed not in seeds:
            problems.append(f"{seed}: seed directory not in # seeds")
    for seed in seeds:
        if seed not in present:
            problems.append(f"{seed}: listed in # seeds but missing")
    for seed in sorted(set(present) | set(seeds)):
        manifest = root / str(seed) / "manifest.json"
        if manifest.is_file():
            try:
                declared = json.loads(manifest.read_text()).get("seed")
            except (ValueError, AttributeError):
                declared = "unreadable"
            if declared != seed:
                problems.append(f"{seed}/manifest.json: seed {declared} != directory {seed}")
    for seed in sorted(set(present) | set(seeds)):
        if seed in NEVER_TEST:
            problems.append(f"{seed}: fixture seed or 7777, never a test seed")

    if require_committed:
        problems += _committed_problems(root, [*index["files"], INDEX_NAME])
    return problems


def load_test_manifests(root: Path = OCR_ROOT, require_committed: bool = True) -> dict[int, dict]:
    """{seed: manifest} for the test seeds, or SystemExit naming everything that moved."""
    root = Path(root)
    problems = verify(root, require_committed=require_committed)
    if problems:
        raise SystemExit(
            "error: corpus-ocr does not match corpus-ocr/MANIFESTS.sha256\n  "
            + "\n  ".join(problems)
            + f"\n  {FIX}"
        )
    index = read_index(root / INDEX_NAME)
    return {seed: json.loads((root / str(seed) / "manifest.json").read_text()) for seed in index["seeds"]}


def manifests_commit(root: Path = OCR_ROOT) -> str:
    """The newest non-merge commit in HEAD's history that touched corpus-ocr/ (E, the effective one)."""
    try:
        rel = Path(root).resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        raise SystemExit(f"error: {root} is not inside the DocMess repo at {REPO}") from None
    found = _git("log", "-1", "--no-merges", "--format=%H", "HEAD", "--", rel).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", found):
        raise SystemExit(
            f"error: no commit in HEAD's history touches {rel}/\n"
            "  the manifest hash commit has to exist before anything is extracted"
        )
    return found


# ------------------------------------------------------------------------------ the pixels


def _not_a_scan(pdf: Path | bytes, why: str) -> ValueError:
    name = pdf.name if isinstance(pdf, Path) else f"<{len(pdf)} bytes>"
    return ValueError(f"{name} is not a corpus scan: {why}")


def scan_pixels(pdf: Path | bytes):
    """The image a scanned PDF stores, decoded at native size, as an L-mode PIL image.

    A scan is one page holding one page object, a JPEG image (``DCTDecode``). Anything else is
    refused rather than rendered, because rendering is a resample and a text-layer PDF has no
    stored scan to return. The size check pins the image to exactly 200 DPI of the page.
    """
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c
    from PIL import Image

    source = Path(pdf) if isinstance(pdf, (str, Path)) else bytes(pdf)
    document = pdfium.PdfDocument(source)
    try:
        if len(document) != 1:
            raise _not_a_scan(source, f"{len(document)} pages, not 1")
        page = document[0]
        objects = list(page.get_objects())
        if len(objects) != 1:
            raise _not_a_scan(source, f"{len(objects)} page objects, not one image")
        image_object = objects[0]
        if image_object.type != pdfium_c.FPDF_PAGEOBJ_IMAGE:
            raise _not_a_scan(source, f"its one page object is type {image_object.type}, not an image")
        filters = image_object.get_filters()
        if filters != ["DCTDecode"]:
            raise _not_a_scan(source, f"image filters {filters}, not ['DCTDecode']")
        raw = bytes(image_object.get_data(decode_simple=False))
        w_pt, h_pt = page.get_size()
    finally:
        document.close()

    image = Image.open(BytesIO(raw)).convert("L")
    expected = (round(w_pt * DPI / 72), round(h_pt * DPI / 72))
    if image.size != expected:
        raise _not_a_scan(source, f"image is {image.size}, not {expected} ({DPI} DPI of the page)")
    return image


def pixel_sha256(image) -> str:
    """sha256 of the L-mode pixels -- the same function as degrade.page_hash."""
    return hashlib.sha256(image.convert("L").tobytes()).hexdigest()


def write_pixel_hashes(corpus_dir: Path) -> Path:
    """Write corpus_dir/scan-pixels.sha256: one line per scan, sorted, `{sha256}  {file}#1`."""
    corpus_dir = Path(corpus_dir)
    manifest = json.loads((corpus_dir / "manifest.json").read_text())
    lines = [
        f"{pixel_sha256(scan_pixels(corpus_dir / 'inbox' / e['source_file']))}  {e['source_file']}#1"
        for e in scan_only(manifest)
    ]
    out = corpus_dir / PIXELS_NAME
    out.write_text("".join(f"{line}\n" for line in lines))
    return out


def read_pixel_hashes(path: Path) -> dict[str, str]:
    """{"<source_file>#1": sha256} from a scan-pixels.sha256 file."""
    found = {}
    for line in Path(path).read_text().splitlines():
        match = _HASH_LINE.match(line)
        if match:
            found[match.group(2)] = match.group(1)
    return found


def _display(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return str(path)


def verified_page(seed: int, source_file: str, root: Path = OCR_ROOT):
    """scan_pixels(root/<seed>/inbox/<source_file>), refused unless it hashes to its line.

    ``root`` may be a scratch fixture tree. The reference is root/<seed>/scan-pixels.sha256.
    """
    root = Path(root)
    inbox = root / str(seed) / "inbox"
    if not inbox.is_dir():
        where = "" if root.resolve() == OCR_ROOT.resolve() else f" --root {root}"
        raise SystemExit(
            f"error: no inbox at {_display(inbox)}\n"
            f"  DOCMESS_BIZDATA_ROOT={BIZDATA_HINT} .venv/bin/python scripts/build_ocr_corpus.py "
            f"--restore --seed {seed}{where}"
        )
    reference = root / str(seed) / PIXELS_NAME
    key = f"{source_file}#1"
    recorded = read_pixel_hashes(reference).get(key) if reference.is_file() else None
    if recorded is None:
        raise SystemExit(f"error: {_display(reference)} has no line for {key}")
    image = scan_pixels(inbox / source_file)
    actual = pixel_sha256(image)
    if actual != recorded:
        raise SystemExit(
            f"error: {seed}/inbox/{source_file} pixels sha256 {actual} != {PIXELS_NAME} {recorded}\n"
            "  the page is not the one the answer key was hashed against; restore the inbox with "
            "build_ocr_corpus.py --restore"
        )
    return image


# ------------------------------------------------------------------------------ the CLI


def _cli_verify(root: Path, committed: bool, pixels_too: bool) -> int:
    problems = verify(root, require_committed=committed)
    try:
        index = read_index(root / INDEX_NAME)
        seeds = index["seeds"]
    except (OSError, ValueError):
        index, seeds = None, []

    claimed: set[str] = set()
    ok = not problems
    for seed in seeds:
        own = [p for p in problems if p.startswith((f"{seed}/", f"{seed}:"))]
        claimed.update(own)
        counts = ""
        try:
            manifest = json.loads((root / str(seed) / "manifest.json").read_text())
            scans = scan_only(manifest)
            by = Counter(e["bucket"] for e in scans)
            counts = f"{len(scans)} scans, buckets 1/2/7/8 = " + "/".join(str(by[b]) for b in BUCKETS)
        except (OSError, ValueError) as exc:
            own.append(f"{seed}/manifest.json: {exc}")
            scans = []
        note = ""
        if pixels_too and scans:
            inbox = root / str(seed) / "inbox"
            if inbox.is_dir():
                recorded = read_pixel_hashes(root / str(seed) / PIXELS_NAME) if (root / str(seed) / PIXELS_NAME).is_file() else {}
                for entry in scans:
                    key = f"{entry['source_file']}#1"
                    try:
                        actual = pixel_sha256(scan_pixels(inbox / entry["source_file"]))
                    except (OSError, ValueError) as exc:
                        actual = f"unreadable ({exc})"
                    if recorded.get(key) != actual:
                        own.append(f"{seed}/inbox/{entry['source_file']}: pixels {actual} != {PIXELS_NAME} {recorded.get(key)}")
                note = f", {len(scans)} pages' pixels checked"
            else:
                note = ", no inbox so pixels not checked"
        ok &= not own
        print(f"{seed}  {counts}{note}  " + ("ok" if not own else "PROBLEMS:\n    " + "\n    ".join(own)))

    rest = [p for p in problems if p not in claimed]
    for problem in rest:
        print(f"{INDEX_NAME}  {problem}")
    if index is not None and not rest:
        print(f"combined-manifests-sha256 {index['combined']} over {len(seeds)} seeds")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true", help="Check a tree against its MANIFESTS.sha256.")
    mode.add_argument("--pixels", type=Path, metavar="DIR", help="Write DIR/scan-pixels.sha256.")
    ap.add_argument("--root", type=Path, default=OCR_ROOT, help="With --verify. Default corpus-ocr/.")
    ap.add_argument("--committed", action="store_true", help="With --verify: also require the files to equal HEAD.")
    ap.add_argument("--pixels-too", action="store_true", help="With --verify: hash every present inbox's scans.")
    args = ap.parse_args()

    if args.pixels:
        out = write_pixel_hashes(args.pixels)
        print(f"{out}: {len(out.read_text().splitlines())} scan pixel hashes")
        return 0
    return _cli_verify(args.root, args.committed, args.pixels_too)


if __name__ == "__main__":
    sys.exit(main())
