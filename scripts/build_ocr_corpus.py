#!/usr/bin/env python3
"""Build corpus-ocr/, the OCR comparison's ten test seeds, or restore their ignored inboxes.

    DOCMESS_BIZDATA_ROOT=<BizData db98e8e> scripts/build_ocr_corpus.py
        [--out corpus-ocr] [--preview-seed 31001 --preview-dir docs/evidence/ocr-corpus/31001]
        [--evidence docs/evidence/ocr-corpus/pixel-measurements.json]
    DOCMESS_BIZDATA_ROOT=<BizData db98e8e> scripts/build_ocr_corpus.py --restore
        [--seed 31004 ...] [--root corpus-ocr] [--into DIR]

**Build** runs the unchanged corpus.py and degrade.py over seeds 31001 to 31011, one after
another, writes each seed's ``scan-pixels.sha256``, and then the index, ``MANIFESTS.sha256``,
that the manifest hash commit pins before anything is extracted. A seed corpus.py rejects is
recorded with the first line it printed, not skipped silently: 31007 is rejected, and the
comparison has ten seeds because of it, which a reader should be able to see. The same pass
banks the measurements behind the choice of pixels (``pixel-measurements.json``), from the tree
it just built, so the numbers that justify ``scan-pixels.sha256`` are an artifact rather than a
sentence in a spec.

**Restore** exists because build cannot rebuild a committed tree. Build refuses a non-empty
``--out``, and pointing corpus.py at ``corpus-ocr/<seed>`` would rewrite the committed manifest
in place. Restore regenerates each seed in scratch, insists the three committed files come out
byte-identical, and only then moves the ignored ``inbox/`` into place. It never writes a
committed file, so on a fresh clone ``git status`` is still empty afterwards.

Both modes refuse before reading anything from BizData unless ``DOCMESS_BIZDATA_ROOT`` is set
and points at a generator with the recorded sha256. bizdata.py's ``../BizData`` default is never
consulted here: that checkout is somebody else's working tree, and a corpus generated from
whatever it holds today is not the corpus the index describes. Each refusal has one fixed first
line, so a test can tell which guard fired.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_key  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"

BIZDATA_SHA = "db98e8ea1b22f5e49fdcccdd8e7a498f9d16bd77"
GENERATOR_SHA256 = "ec5f80e55d493bfa0aa2bbf5133a2638a367745116e26cf8a783463bcf54a6e1"
CANDIDATES = tuple(range(31001, 31012))
EXPECTED_REJECTED = {31007}
PERIOD = "2026-08"
PREVIEW_CASES = (2, 7, 8)

DEFAULT_OUT = REPO / "corpus-ocr"
DEFAULT_PREVIEW_SEED = 31001
DEFAULT_PREVIEW_DIR = REPO / "docs" / "evidence" / "ocr-corpus" / "31001"
DEFAULT_EVIDENCE = REPO / "docs" / "evidence" / "ocr-corpus" / "pixel-measurements.json"


# ------------------------------------------------------------------------------ the guards


def guard_bizdata() -> Path:
    """Guards (0) and (1). The variable first, before any path is built from it."""
    value = os.environ.get("DOCMESS_BIZDATA_ROOT")
    if not value:
        raise SystemExit(
            "error: DOCMESS_BIZDATA_ROOT is unset; point it at a BizData db98e8e tree\n"
            "  bizdata.py would fall back to ../BizData, a live working tree, so this refuses instead"
        )
    root = Path(value).expanduser()
    generator = root / "scripts" / "generator.py"
    actual = hashlib.sha256(generator.read_bytes()).hexdigest() if generator.is_file() else "missing"
    if actual != GENERATOR_SHA256:
        raise SystemExit(
            f"error: BizData generator {generator} sha256 {actual} != {GENERATOR_SHA256}\n"
            f"  point DOCMESS_BIZDATA_ROOT at a git archive of BizData {BIZDATA_SHA}"
        )
    return root


def _pins() -> dict[str, str]:
    pins = {}
    for line in (REPO / "requirements.txt").read_text().splitlines():
        match = re.match(r"^\s*(pillow|pypdfium2)==(\S+)", line, re.IGNORECASE)
        if match:
            pins[match.group(1).lower()] = match.group(2)
    return pins


def guard_pins() -> None:
    """Guard (2). Read at call time, so a monkeypatched PIL.__version__ is what gets compared."""
    import PIL
    import pypdfium2

    pins = _pins()
    for name, key, installed in (
        ("Pillow", "pillow", str(PIL.__version__)),
        ("pypdfium2", "pypdfium2", str(pypdfium2.version.PYPDFIUM_INFO)),
    ):
        pin = pins.get(key, "<none>")
        if installed != pin:
            raise SystemExit(
                f"error: installed {name} {installed} != requirements.txt pin {pin}\n"
                "  .venv/bin/pip install -r requirements.txt"
            )


def guard_clean_tree() -> None:
    """Guard (3), build only. MANIFESTS.sha256 names HEAD as the code that built it."""
    status = subprocess.run(
        ["git", "-C", str(REPO), "status", "--porcelain", "--", "scripts", "assets", "requirements.txt"],
        capture_output=True,
        text=True,
    )
    if status.returncode != 0 or status.stdout.strip():
        raise SystemExit(
            "error: uncommitted changes under scripts/ assets/ requirements.txt\n"
            "  the index records git HEAD as the code that built it, so commit first"
        )


def _not_empty(path: Path) -> bool:
    if path.is_dir():
        return any(path.iterdir())
    return path.exists() and (not path.is_file() or path.stat().st_size > 0)


def guard_empty(*paths: Path) -> None:
    """Guard (4). Never write over something that is already there."""
    for path in paths:
        if _not_empty(path):
            raise SystemExit(f"error: {path} exists and is not empty")


# ------------------------------------------------------------------------------ generation


def _script(name: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args], capture_output=True, text=True, cwd=REPO
    )


def _first_line(text: str) -> str:
    return next((ln for ln in text.splitlines() if ln.strip()), "").strip()


def generate(seed: int, target: Path, preview: Path | None = None) -> str | None:
    """corpus.py then degrade.py into target, then scan-pixels.sha256. Returns a rejection line or None."""
    made = _script("corpus.py", "--seed", str(seed), "--corpus", str(target))
    if made.returncode != 0:
        if target.exists():
            shutil.rmtree(target)
        return _first_line(made.stderr) or f"corpus.py exited {made.returncode}"
    args = ["--seed", str(seed), "--corpus", str(target)]
    if preview is not None:
        args += ["--preview", str(preview)]
    degraded = _script("degrade.py", *args)
    if degraded.returncode != 0:
        raise SystemExit(f"error: degrade.py failed on seed {seed}: {_first_line(degraded.stderr)}")
    scan_key.write_pixel_hashes(target)
    return None


# ------------------------------------------------------------------------------ the index


def versions() -> dict[str, str]:
    import PIL
    import pypdfium2
    from PIL import features

    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pypdfium2": str(pypdfium2.version.PYPDFIUM_INFO),
        "pdfium": str(pypdfium2.version.PDFIUM_INFO),
        "pillow": str(PIL.__version__),
        "libjpeg_turbo": str(features.version("libjpeg_turbo")),
    }


def write_index(out: Path, seeds: list[int], rejected: dict[int, str]) -> Path:
    head = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    v = versions()
    lines = [
        f"# {scan_key.INDEX_FORMAT}",
        f"# bizdata {BIZDATA_SHA}",
        f"# bizdata-generator-sha256 {GENERATOR_SHA256}",
        f"# docmess {head}",
        f"# period {PERIOD}",
        f"# platform {v['platform']} python {v['python']}",
        f"# pypdfium2 {v['pypdfium2']} pdfium {v['pdfium']}",
        f"# pillow {v['pillow']} libjpeg-turbo {v['libjpeg_turbo']}",
        "# seeds " + " ".join(str(s) for s in seeds),
        *(f"# rejected {s} {reason}" for s, reason in sorted(rejected.items())),
        f"# combined-manifests-sha256 {scan_key.combined_sha256(out, seeds)}",
    ]
    for seed in seeds:
        for name in scan_key.SEED_FILES:
            digest = hashlib.sha256((out / str(seed) / name).read_bytes()).hexdigest()
            lines.append(f"{digest}  {seed}/{name}")
    path = out / scan_key.INDEX_NAME
    path.write_text("\n".join(lines) + "\n")
    return path


# ------------------------------------------------------------------------------ the evidence


def measure_seed(seed_dir: Path) -> dict[str, Any]:
    """How each scan's stored image relates to the three hashes it could be checked against."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c
    from PIL import Image

    manifest = json.loads((seed_dir / "manifest.json").read_text())
    pages = scan_key.read_pixel_hashes(seed_dir / "pages.sha256")
    pixels = scan_key.read_pixel_hashes(seed_dir / scan_key.PIXELS_NAME)
    counts = dict.fromkeys(
        (
            "scans",
            "one_dct_image",
            "native_size_is_200dpi",
            "native_equals_pdfium_bitmap",
            "native_equals_scan_pixels_line",
            "native_equals_pages_line",
            "render_equals_pages_line",
        ),
        0,
    )
    widths: Counter[str] = Counter()
    for entry in scan_key.scan_only(manifest):
        key = f"{entry['source_file']}#1"
        counts["scans"] += 1
        document = pdfium.PdfDocument(seed_dir / "inbox" / entry["source_file"])
        try:
            page = document[0]
            objects = list(page.get_objects())
            one = (
                len(document) == 1
                and len(objects) == 1
                and objects[0].type == pdfium_c.FPDF_PAGEOBJ_IMAGE
                and objects[0].get_filters() == ["DCTDecode"]
            )
            native = bitmap = None
            if one:
                native = Image.open(BytesIO(bytes(objects[0].get_data(decode_simple=False)))).convert("L")
                bitmap = objects[0].get_bitmap(render=False).to_pil().convert("L")
            render = page.render(scale=scan_key.DPI / 72).to_pil().convert("L")
            w_pt, h_pt = page.get_size()
        finally:
            document.close()

        rendered = scan_key.pixel_sha256(render)
        counts["render_equals_pages_line"] += rendered == pages.get(key)
        if native is None:
            continue
        counts["one_dct_image"] += 1
        counts["native_size_is_200dpi"] += native.size == (
            round(w_pt * scan_key.DPI / 72),
            round(h_pt * scan_key.DPI / 72),
        )
        digest = scan_key.pixel_sha256(native)
        counts["native_equals_pdfium_bitmap"] += digest == scan_key.pixel_sha256(bitmap)
        counts["native_equals_scan_pixels_line"] += digest == pixels.get(key)
        counts["native_equals_pages_line"] += digest == pages.get(key)
        widths[str(render.width - native.width)] += 1
    return {**counts, "render_width_minus_native_width": dict(sorted(widths.items()))}


def measure_previews(seed_dir: Path, preview_dir: Path) -> list[dict[str, Any]]:
    """degrade.py's pre-JPEG page against the JPEG the PDF holds, for cases 2, 7 and 8."""
    from PIL import Image, ImageChops

    manifest = json.loads((seed_dir / "manifest.json").read_text())
    found = []
    for case in PREVIEW_CASES:
        name = manifest["mess_cases"][str(case)]["file"]
        before = Image.open(preview_dir / f"case-{case}-{Path(name).stem}.png").convert("L")
        native = scan_key.scan_pixels(seed_dir / "inbox" / name)
        if before.size != native.size:
            raise SystemExit(f"error: preview {before.size} and stored image {native.size} differ in size for {name}")
        diff = ImageChops.difference(before, native)
        histogram = diff.histogram()
        total = before.width * before.height
        found.append(
            {
                "seed": manifest["seed"],
                "case": case,
                "file": name,
                "pre_jpeg_vs_native": {
                    "pixels_differing_fraction": round((total - histogram[0]) / total, 4),
                    "max_abs_diff": diff.getextrema()[1],
                },
            }
        )
    return found


def measurements(out: Path, seeds: list[int], preview_seed: int, preview_dir: Path) -> dict[str, Any]:
    per_seed = {str(s): measure_seed(out / str(s)) for s in seeds}
    totals = {
        key: sum(m[key] for m in per_seed.values())
        for key in (
            "scans",
            "native_equals_scan_pixels_line",
            "native_equals_pdfium_bitmap",
            "native_equals_pages_line",
            "render_equals_pages_line",
        )
    }
    return {
        "format": "docmess-ocr-pixels/1",
        "generated_by": "scripts/build_ocr_corpus.py",
        "versions": versions(),
        "per_seed": per_seed,
        "previews": measure_previews(out / str(preview_seed), preview_dir),
        "totals": totals,
    }


# ------------------------------------------------------------------------------ the modes


def build(out: Path, preview_seed: int, preview_dir: Path, evidence: Path) -> int:
    guard_clean_tree()
    guard_empty(out, preview_dir, evidence)

    existed = {p: p.exists() for p in (out, preview_dir, evidence)}
    try:
        out.mkdir(parents=True, exist_ok=True)
        accepted: list[int] = []
        rejected: dict[int, str] = {}
        for seed in CANDIDATES:
            started = time.monotonic()
            reason = generate(seed, out / str(seed), preview_dir if seed == preview_seed else None)
            if reason is None:
                accepted.append(seed)
                print(f"{seed}  built in {time.monotonic() - started:.1f}s", flush=True)
            else:
                rejected[seed] = reason
                print(f"{seed}  rejected: {reason}", flush=True)

        if tuple(accepted) != scan_key.TEST_SEEDS or set(rejected) != EXPECTED_REJECTED:
            raise SystemExit(
                f"error: accepted {accepted} and rejected {sorted(rejected)}, expected "
                f"{list(scan_key.TEST_SEEDS)} and {sorted(EXPECTED_REJECTED)}\n"
                "  the generator or its BizData input is not the one the spec measured"
            )
        index = write_index(out, accepted, rejected)
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(measurements(out, accepted, preview_seed, preview_dir), indent=2) + "\n")
    except BaseException:
        for path, was in existed.items():
            if path.is_dir():
                shutil.rmtree(path)
                if was:
                    path.mkdir()
            elif path.exists() and not was:
                path.unlink()
        raise

    print(f"{index}: {len(accepted)} seeds, rejected {sorted(rejected)}")
    print(f"{evidence}")
    return 0


def restore(root: Path, seeds: list[int] | None, into: Path | None) -> int:
    problems = scan_key.verify(root)
    if problems:
        raise SystemExit(f"error: {root} does not match its MANIFESTS.sha256\n  " + "\n  ".join(problems))
    index = scan_key.read_index(root / scan_key.INDEX_NAME)
    chosen = seeds or index["seeds"]
    unknown = [s for s in chosen if s not in index["seeds"]]
    if unknown:
        raise SystemExit(f"error: {unknown} not in {root}/{scan_key.INDEX_NAME}'s # seeds")

    base = into if into is not None else root
    targets = {seed: base / str(seed) / "inbox" for seed in chosen}
    guard_empty(*targets.values())

    scratch = Path(tempfile.mkdtemp(prefix="docmess-ocr-restore-"))
    try:
        for seed in chosen:
            reason = generate(seed, scratch / str(seed))
            if reason is not None:
                raise SystemExit(f"error: corpus.py rejected seed {seed} on regeneration: {reason}")
            for name in scan_key.SEED_FILES:
                if (scratch / str(seed) / name).read_bytes() != (root / str(seed) / name).read_bytes():
                    raise SystemExit(f"error: regenerated {seed}/{name} differs from {root}/{seed}/{name}")

        for seed in chosen:
            target = targets[seed]
            guard_empty(target)
            if target.exists():
                target.rmdir()
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(scratch / str(seed) / "inbox"), str(target))
            if into is not None:
                shutil.copyfile(root / scan_key.INDEX_NAME, into / scan_key.INDEX_NAME)
                for name in scan_key.SEED_FILES:
                    shutil.copyfile(root / str(seed) / name, into / str(seed) / name)
            files = sum(1 for _ in target.iterdir())
            print(f"{seed}  inbox restored at {target} ({files} files); {', '.join(scan_key.SEED_FILES)} match")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--restore", action="store_true", help="Regenerate the ignored inboxes of a committed tree.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--preview-seed", type=int, default=DEFAULT_PREVIEW_SEED)
    ap.add_argument("--preview-dir", type=Path, default=DEFAULT_PREVIEW_DIR)
    ap.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    ap.add_argument("--seed", type=int, action="append", help="With --restore. Repeatable; all seeds when omitted.")
    ap.add_argument("--root", type=Path, default=scan_key.OCR_ROOT, help="With --restore. Default corpus-ocr/.")
    ap.add_argument("--into", type=Path, help="With --restore: build a complete tree here instead of in --root.")
    args = ap.parse_args()

    guard_bizdata()
    guard_pins()
    if args.restore:
        return restore(args.root, args.seed, args.into)
    if args.seed or args.into:
        ap.error("--seed and --into apply to --restore only")
    if args.preview_seed not in scan_key.TEST_SEEDS:
        ap.error(f"--preview-seed must be one of {scan_key.TEST_SEEDS}")
    return build(args.out, args.preview_seed, args.preview_dir, args.evidence)


if __name__ == "__main__":
    sys.exit(main())
