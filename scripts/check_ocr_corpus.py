#!/usr/bin/env python3
"""The ocr-corpus work item's acceptance criteria, as assertions.

    scripts/check_ocr_corpus.py                  offline: index, key, history, pixels if inboxes exist
    scripts/check_ocr_corpus.py --seed 31004 -v  one seed, with passing assertions printed
    DOCMESS_BIZDATA_ROOT=<BizData db98e8e> scripts/check_ocr_corpus.py --regen
                                                 also regenerate every seed in scratch (~70 s)
    DOCMESS_BIZDATA_ROOT=<BizData db98e8e> scripts/check_ocr_corpus.py --regen --quick
                                                 manifests only

``corpus-ocr/`` is the answer key the OCR comparison is scored against, and it was committed
before anything was extracted. This harness asserts the things that make that claim checkable:
the index hashes everything it should, the scan-only key is the shape the scorers expect and
cannot be edited through, the history puts the manifest hash commit before every result, and
the pixels every pipeline reads are the pixels ``scan-pixels.sha256`` names.

**Offline by default.** The README runs every ``check_*.py`` with no flags, and regenerating a
corpus needs a BizData tree a reader may not have. So the default mode never reads
``DOCMESS_BIZDATA_ROOT``, and what it cannot check it says so in a ``skipped:`` line printed
outside the table -- a skip is never counted as a pass. ``--regen`` is the full proof and is
what the PR body carries. It refuses, as one failed assertion, unless the variable is set and
names a generator with the recorded sha256, because bizdata.py's fallback is a live checkout.

**Nothing here writes outside its own scratch root.** It makes one directory, prints it, works
inside it, removes it last and asserts it is gone. Tamper tests run on copies; the
HEAD-differing case runs in a scratch clone. ``corpus/`` is hashed before and after, because
the older checks in this directory rewrite it and this one must not.

It shells out to corpus.py and degrade.py directly, and the constants below are restated rather
than imported, so it can disagree with build_ocr_corpus.py rather than agreeing with itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import FIXTURE_SEEDS, Checks, base_parser, run  # noqa: E402

import evidence_sets  # noqa: E402
import scan_key  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
ROOT = REPO / "corpus-ocr"
INDEX = ROOT / "MANIFESTS.sha256"
EVIDENCE_DIR = REPO / "docs" / "evidence" / "ocr-corpus"
EVIDENCE_JSON = EVIDENCE_DIR / "pixel-measurements.json"
SCRIPTS = REPO / "scripts"
CALLS = REPO / "scorecard" / "ocr-compare" / "calls.jsonl"

# Restated from the spec, not imported from scan_key.py or build_ocr_corpus.py.
TEST_SEEDS = (31001, 31002, 31003, 31004, 31005, 31006, 31008, 31009, 31010, 31011)
REJECTED = {
    31007: "error: seed 31007 has only 7 clients with paid invoices among the 36 selected, "
    "and the composition needs 8 remittances."
}
BIZDATA_SHA = "db98e8ea1b22f5e49fdcccdd8e7a498f9d16bd77"
GENERATOR_SHA256 = "ec5f80e55d493bfa0aa2bbf5133a2638a367745116e26cf8a783463bcf54a6e1"
PERIOD = "2026-08"
HEADER_ORDER = [
    "docmess-ocr-corpus/1",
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
]
SEED_FILES = ("manifest.json", "pages.sha256", "scan-pixels.sha256")
PREVIEW_SEED = 31001
PREVIEW_PNGS = (
    "case-2-scan_20260814_120009.png",
    "case-7-scan_20260814_117667.png",
    "case-8-scan_20260814_114500.png",
)
N_SCANS_PER_SEED = 22
BUCKET_TOTALS = {1: 190, 2: 10, 7: 10, 8: 10}
BUCKET_1_TYPES = {"invoice": 136, "remittance": 38, "out_of_scope": 16}
FIELD_TOTALS = {1: 1958, 2: 130, 7: 80, 8: 130}
N_FIELDS = 2298
ENTRY_KEYS = {"seed", "source_file", "pages", "document_id", "document_type", "supersedes",
              "duplicate_of", "bucket", "fields"}
GITIGNORE_BLOCK = [
    "/corpus-ocr/*/*",
    "!/corpus-ocr/*/manifest.json",
    "!/corpus-ocr/*/pages.sha256",
    "!/corpus-ocr/*/scan-pixels.sha256",
]
GENERATOR_FILES = ["scripts/corpus.py", "scripts/documents.py", "scripts/degrade.py", "scripts/bizdata.py", "assets/"]
REGEN_PREFIX = "Regenerate corpus-ocr:"
UNSET_LINE = "error: DOCMESS_BIZDATA_ROOT is unset; point it at a BizData db98e8e tree"
DPI = 200

COMMITTED = [f"{s}/{n}" for s in TEST_SEEDS for n in SEED_FILES] + ["MANIFESTS.sha256"]
M_FILES = sorted(
    [f"corpus-ocr/{rel}" for rel in COMMITTED]
    + [f"docs/evidence/ocr-corpus/{PREVIEW_SEED}/{png}" for png in PREVIEW_PNGS]
    + ["docs/evidence/ocr-corpus/pixel-measurements.json"]
)


# ------------------------------------------------------------------------------ helpers


def git(*args: str, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hash_lines(path: Path) -> dict[str, str]:
    found = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (\S.*)", line)
        if match:
            found[match.group(2)] = match.group(1)
    return found


def script(name: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / name), *args], capture_output=True, text=True, cwd=REPO)


def installed_versions() -> dict[str, str]:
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


def header_versions(header: dict[str, str]) -> dict[str, str]:
    plat, _, py = header["platform"].partition(" python ")
    pdf, _, pdfium_v = header["pypdfium2"].partition(" pdfium ")
    pil, _, jpeg = header["pillow"].partition(" libjpeg-turbo ")
    return {"platform": plat, "python": py, "pypdfium2": pdf, "pdfium": pdfium_v, "pillow": pil, "libjpeg_turbo": jpeg}


def read_header(path: Path) -> tuple[list[str], dict[str, str], list[str]]:
    """(header keys in order, {key: value} with rejected joined, hash lines)."""
    keys: list[str] = []
    values: dict[str, Any] = {}
    hashes: list[str] = []
    for line in path.read_text().splitlines():
        if not line.startswith("# "):
            hashes.append(line)
            continue
        key, _, value = line[2:].partition(" ")
        if not keys or keys[-1] != key:
            keys.append(key)
        if key == "rejected":
            values.setdefault("rejected", []).append(value)
        else:
            values.setdefault(key, value)
    return keys, values, hashes


def scans_of(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted((d for d in manifest["documents"] if d.get("scanned")), key=lambda d: d["source_file"])


def measure_seed(seed_dir: Path) -> dict[str, Any]:
    """pixel-measurements.json's per-seed block, recomputed from the inbox."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c
    from PIL import Image

    manifest = json.loads((seed_dir / "manifest.json").read_text())
    pages = hash_lines(seed_dir / "pages.sha256")
    pixels = hash_lines(seed_dir / "scan-pixels.sha256")
    out = dict.fromkeys(
        ("scans", "one_dct_image", "native_size_is_200dpi", "native_equals_pdfium_bitmap",
         "native_equals_scan_pixels_line", "native_equals_pages_line", "render_equals_pages_line"),
        0,
    )
    widths: Counter[str] = Counter()
    for doc in scans_of(manifest):
        key = f"{doc['source_file']}#1"
        out["scans"] += 1
        pdf = pdfium.PdfDocument(seed_dir / "inbox" / doc["source_file"])
        try:
            page = pdf[0]
            objects = list(page.get_objects())
            native = bitmap = None
            if (len(pdf) == 1 and len(objects) == 1 and objects[0].type == pdfium_c.FPDF_PAGEOBJ_IMAGE
                    and objects[0].get_filters() == ["DCTDecode"]):
                native = Image.open(BytesIO(bytes(objects[0].get_data(decode_simple=False)))).convert("L")
                bitmap = objects[0].get_bitmap(render=False).to_pil().convert("L")
            render = page.render(scale=DPI / 72).to_pil().convert("L")
            w_pt, h_pt = page.get_size()
        finally:
            pdf.close()
        out["render_equals_pages_line"] += hashlib.sha256(render.tobytes()).hexdigest() == pages.get(key)
        if native is None:
            continue
        digest = hashlib.sha256(native.tobytes()).hexdigest()
        out["one_dct_image"] += 1
        out["native_size_is_200dpi"] += native.size == (round(w_pt * DPI / 72), round(h_pt * DPI / 72))
        out["native_equals_pdfium_bitmap"] += digest == hashlib.sha256(bitmap.tobytes()).hexdigest()
        out["native_equals_scan_pixels_line"] += digest == pixels.get(key)
        out["native_equals_pages_line"] += digest == pages.get(key)
        widths[str(render.width - native.width)] += 1
    return {**out, "render_width_minus_native_width": dict(sorted(widths.items()))}


def measure_previews(seed_dir: Path) -> list[dict[str, Any]]:
    from PIL import Image, ImageChops

    manifest = json.loads((seed_dir / "manifest.json").read_text())
    found = []
    for case in (2, 7, 8):
        name = manifest["mess_cases"][str(case)]["file"]
        before = Image.open(EVIDENCE_DIR / str(PREVIEW_SEED) / f"case-{case}-{Path(name).stem}.png").convert("L")
        diff = ImageChops.difference(before, scan_key.scan_pixels(seed_dir / "inbox" / name))
        total = before.width * before.height
        found.append({
            "seed": manifest["seed"], "case": case, "file": name,
            "pre_jpeg_vs_native": {
                "pixels_differing_fraction": round((total - diff.histogram()[0]) / total, 4),
                "max_abs_diff": diff.getextrema()[1],
            },
        })
    return found


# ------------------------------------------------------------------------------ per seed


def check_seed(seed: int, scratch: Path, args: Any, state: dict[str, Any], checks: Checks) -> None:
    seed_dir = ROOT / str(seed)
    checks.add(f"AC-1: corpus-ocr/{seed}/ exists", seed_dir.is_dir(), str(seed_dir.relative_to(REPO)))
    tracked = set(git("ls-files", "--", f"corpus-ocr/{seed}").stdout.splitlines())
    want = {f"corpus-ocr/{seed}/{n}" for n in SEED_FILES}
    checks.add("AC-1: manifest.json, pages.sha256 and scan-pixels.sha256 are tracked", tracked == want,
               f"{len(tracked)} tracked" + ("" if tracked == want else f": {sorted(tracked ^ want)}"))
    if not (seed_dir / "manifest.json").is_file():
        return
    manifest = json.loads((seed_dir / "manifest.json").read_text())
    checks.add("AC-1: the manifest's seed is its directory and its period is 2026-08",
               manifest.get("seed") == seed and manifest.get("period") == PERIOD,
               f"seed {manifest.get('seed')}, period {manifest.get('period')}")
    checks.add("AC-1: not a fixture seed and not 7777", seed not in FIXTURE_SEEDS and seed != 7777, str(seed))

    entries = scan_key.scan_only(manifest)
    by = Counter(e["bucket"] for e in entries)
    checks.add("AC-6: scan_only returns 22 entries, each with exactly the spec's keys",
               len(entries) == N_SCANS_PER_SEED and all(set(e) == ENTRY_KEYS for e in entries),
               f"{len(entries)} entries, buckets 1/2/7/8 = {by[1]}/{by[2]}/{by[7]}/{by[8]}")
    mapping = {n: [e["source_file"] for e in entries if e["bucket"] == n] for n in (2, 7, 8)}
    checks.add("AC-6: the bucket 2, 7 and 8 source_files are mess_cases[n].file",
               all(mapping[n] == [manifest["mess_cases"][str(n)]["file"]] for n in (2, 7, 8)),
               ", ".join(f"{n}: {mapping[n]}" for n in (2, 7, 8)))
    checks.add("AC-6: the 22 source_files are exactly mess_cases['1'].files",
               sorted(e["source_file"] for e in entries) == sorted(manifest["mess_cases"]["1"]["files"]),
               f"{len(manifest['mess_cases']['1']['files'])} listed")

    inbox = seed_dir / "inbox"
    if not inbox.is_dir():
        print(f"skipped: page pixels for seed {seed} (no inbox; build_ocr_corpus.py --restore --seed {seed})")
    else:
        check_pixels(seed, seed_dir, entries, state, checks)

    if args.regen and state["regen_problem"] is None:
        check_regen(seed, scratch, args.quick, state, checks)


def check_pixels(seed: int, seed_dir: Path, entries: list[dict], state: dict[str, Any], checks: Checks) -> None:
    import pypdfium2 as pdfium

    lines = hash_lines(seed_dir / "scan-pixels.sha256")
    equal_line = equal_bitmap = 0
    for e in entries:
        digest = scan_key.pixel_sha256(scan_key.scan_pixels(seed_dir / "inbox" / e["source_file"]))
        equal_line += digest == lines.get(f"{e['source_file']}#1")
        pdf = pdfium.PdfDocument(seed_dir / "inbox" / e["source_file"])
        try:
            bitmap = list(pdf[0].get_objects())[0].get_bitmap(render=False).to_pil().convert("L")
        finally:
            pdf.close()
        equal_bitmap += digest == hashlib.sha256(bitmap.tobytes()).hexdigest()
    checks.add("AC-9: every scan's scan_pixels hash equals its scan-pixels.sha256 line",
               equal_line == len(entries) == N_SCANS_PER_SEED, f"{equal_line} of {len(entries)}")
    checks.add("AC-9: ...and equals pdfium's get_bitmap(render=False) decode",
               equal_bitmap == len(entries), f"{equal_bitmap} of {len(entries)}")
    image = scan_key.verified_page(seed, entries[0]["source_file"])
    checks.add("AC-9: verified_page returns the page at native 200 DPI width",
               image.size[0] == 1654, f"{entries[0]['source_file']}: {image.size}")

    measured = measure_seed(seed_dir)
    state["measured"][seed] = measured
    committed = json.loads(EVIDENCE_JSON.read_text())["per_seed"].get(str(seed))
    checks.add("AC-17: pixel-measurements.json's block for this seed recomputes equal",
               measured == committed, json.dumps(measured)[:150] if measured != committed else "equal")
    if seed == PREVIEW_SEED:
        previews = measure_previews(seed_dir)
        state["previews"] = previews
        committed_previews = json.loads(EVIDENCE_JSON.read_text())["previews"]
        checks.add("AC-17: the three preview comparisons recompute equal", previews == committed_previews,
                   "; ".join(f"case {p['case']}: {p['pre_jpeg_vs_native']}" for p in previews))


def check_regen(seed: int, scratch: Path, quick: bool, state: dict[str, Any], checks: Checks) -> None:
    target = scratch / "regen" / str(seed)
    made = script("corpus.py", "--seed", str(seed), "--corpus", str(target), *(["--manifest-only"] if quick else []))
    checks.add("AC-2: corpus.py regenerates the seed in scratch", made.returncode == 0,
               (made.stderr.strip().splitlines() or ["exit 0"])[0][:120])
    if made.returncode != 0:
        return
    same = (target / "manifest.json").read_bytes() == (ROOT / str(seed) / "manifest.json").read_bytes()
    checks.add("AC-2: regenerated manifest.json is byte-identical to the committed one", same,
               "identical" if same else "differs")
    if quick:
        shutil.rmtree(target)
        return
    degraded = script("degrade.py", "--seed", str(seed), "--corpus", str(target))
    checks.add("AC-2: degrade.py degrades the regenerated seed", degraded.returncode == 0,
               (degraded.stderr.strip().splitlines() or ["exit 0"])[0][:120])
    if degraded.returncode == 0:
        same = (target / "pages.sha256").read_bytes() == (ROOT / str(seed) / "pages.sha256").read_bytes()
        checks.add("AC-2: regenerated pages.sha256 is byte-identical", same, "identical" if same else "differs")
        installed, recorded = installed_versions(), state["header_versions"]
        if installed != recorded:
            checks.add("AC-2: installed pixel libraries equal the index header, so pixels can be compared",
                       False, f"installed {installed} != header {recorded}")
        else:
            wrote = script("scan_key.py", "--pixels", str(target))
            same = wrote.returncode == 0 and (target / "scan-pixels.sha256").read_bytes() == (
                ROOT / str(seed) / "scan-pixels.sha256").read_bytes()
            checks.add("AC-2: regenerated scan-pixels.sha256 is byte-identical", same,
                       "identical" if same else (wrote.stderr.strip() or "differs")[:120])
    shutil.rmtree(target)


# ------------------------------------------------------------------------------ corpus-ocr


def check_index(checks: Checks) -> tuple[dict[str, str], dict]:
    present = sorted(p.name for p in ROOT.iterdir() if p.is_dir())
    checks.add("AC-1: corpus-ocr/ holds exactly the ten test seed directories",
               present == [str(s) for s in TEST_SEEDS], " ".join(present))
    checks.add("AC-1: corpus-ocr/31007/ does not exist", not (ROOT / "31007").exists(), "absent")
    checks.add("AC-1: no test seed is a fixture seed or 7777",
               not set(TEST_SEEDS) & {*FIXTURE_SEEDS, 7777}, f"{len(TEST_SEEDS)} seeds")
    listed = sorted(git("ls-files", "--", "corpus-ocr").stdout.splitlines())
    checks.add("AC-1/AC-4: git ls-files corpus-ocr lists exactly the 31 files",
               listed == sorted(f"corpus-ocr/{r}" for r in COMMITTED), f"{len(listed)} files")

    text = INDEX.read_bytes()
    try:
        text.decode("utf-8")
        utf8 = True
    except UnicodeDecodeError:
        utf8 = False
    keys, header, hashes = read_header(INDEX)
    checks.add("AC-5: MANIFESTS.sha256 is UTF-8, LF only, ends in a newline, no blank lines",
               utf8 and b"\r" not in text and text.endswith(b"\n") and b"\n\n" not in text,
               f"{len(text.splitlines())} lines")
    checks.add("AC-5: header keys are in the documented order", keys == HEADER_ORDER, " ".join(keys))
    checks.add("AC-5: # bizdata and # bizdata-generator-sha256 are db98e8e's",
               header.get("bizdata") == BIZDATA_SHA and header.get("bizdata-generator-sha256") == GENERATOR_SHA256,
               f"{header.get('bizdata', '')[:12]}, {header.get('bizdata-generator-sha256', '')[:12]}")
    checks.add("AC-5: # period is 2026-08 and # seeds are the ten test seeds",
               header.get("period") == PERIOD and header.get("seeds") == " ".join(map(str, TEST_SEEDS)),
               header.get("seeds", ""))
    checks.add("AC-3: # rejected 31007 carries corpus.py's reason verbatim",
               header.get("rejected") == [f"31007 {REJECTED[31007]}"], str(header.get("rejected"))[:120])

    recomputed = hashlib.sha256(b"".join((ROOT / str(s) / "manifest.json").read_bytes() for s in TEST_SEEDS)).hexdigest()
    checks.add("AC-5: # combined-manifests-sha256 equals its recomputation from the ten manifests",
               header.get("combined-manifests-sha256") == recomputed, recomputed)
    expected_lines = {f"{sha256_file(ROOT / r)}  {r}" for r in COMMITTED if r != "MANIFESTS.sha256"}
    checks.add("AC-5: 30 hash lines, each matching its file (shasum -c)",
               len(hashes) == 30 and set(hashes) == expected_lines,
               f"{len(hashes)} lines, {len(set(hashes) & expected_lines)} match")
    checks.add("AC-5: hash lines are in seed order, three per seed",
               [h.split("  ", 1)[1] for h in hashes] == [r for r in COMMITTED if r != "MANIFESTS.sha256"], "ordered")

    pins = dict(re.findall(r"^(pillow|pypdfium2)==(\S+)", (REPO / "requirements.txt").read_text(), re.M | re.I))
    versions = header_versions(header)
    checks.add("AC-5: # pypdfium2 and # pillow equal the requirements.txt pins",
               versions["pypdfium2"] == pins.get("pypdfium2") and versions["pillow"] == pins.get("pillow"),
               f"pypdfium2 {versions['pypdfium2']} pin {pins.get('pypdfium2')}, pillow {versions['pillow']} pin {pins.get('pillow')}")
    return header, versions


def find_m() -> str | None:
    """M: the oldest non-merge commit in HEAD's history that adds corpus-ocr/MANIFESTS.sha256."""
    added = git("log", "--no-merges", "--diff-filter=A", "--format=%H", "HEAD", "--", "corpus-ocr/MANIFESTS.sha256")
    found = added.stdout.split()
    return found[-1] if found else None


def find_e(cwd: Path = REPO) -> str | None:
    """E: the newest non-merge commit in HEAD's history touching corpus-ocr/ (scan_key.manifests_commit())."""
    return git("log", "-1", "--no-merges", "--format=%H", "HEAD", "--", "corpus-ocr", cwd=cwd).stdout.strip() or None


def header_at(commit: str, cwd: Path = REPO) -> dict[str, str] | None:
    """The first value of each `# key` line of corpus-ocr/MANIFESTS.sha256 at commit, or None if it has none."""
    shown = git("show", f"{commit}:corpus-ocr/MANIFESTS.sha256", cwd=cwd)
    if shown.returncode:
        return None
    values: dict[str, str] = {}
    for line in shown.stdout.splitlines():
        if line.startswith("# "):
            key, _, value = line[2:].partition(" ")
            values.setdefault(key, value)
    return values


def strict_ancestor(a: str, b: str, cwd: Path = REPO) -> bool:
    return bool(a) and a != b and git("merge-base", "--is-ancestor", a, b, cwd=cwd).returncode == 0


def generator_diff(a: str, b: str, cwd: Path = REPO) -> list[str]:
    diff = git("diff", "--name-only", a, b, "--", *GENERATOR_FILES, cwd=cwd)
    return diff.stdout.split() if diff.returncode == 0 else [f"git diff failed: {diff.stderr.strip()[:80]}"]


def key_problems(commit: str, combined: str | None, cwd: Path = REPO) -> list[str]:
    """The index at commit records combined (when given), a # docmess that is a strict ancestor of commit, and no
    generator change between the two."""
    header = header_at(commit, cwd)
    if header is None:
        return [f"{commit[:12]} has no corpus-ocr/MANIFESTS.sha256"]
    out = []
    if combined is not None and header.get("combined-manifests-sha256") != combined:
        out.append(f"combined {header.get('combined-manifests-sha256', '')[:12]} != registered {combined[:12]}")
    docmess = header.get("docmess", "")
    if not strict_ancestor(docmess, commit, cwd):
        out.append(f"# docmess {docmess[:12]} is not a strict ancestor of {commit[:12]}")
    else:
        changed = generator_diff(docmess, commit, cwd)
        if changed:
            out.append(f"generators differ between # docmess {docmess[:12]} and {commit[:12]}: {changed[:3]}")
    return out


def stale_generators(cwd: Path = REPO) -> tuple[str, list[str]]:
    """(HEAD's index # docmess, the generator files HEAD changes since it)."""
    docmess = (header_at("HEAD", cwd) or {}).get("docmess", "")
    return docmess, generator_diff(docmess, "HEAD", cwd) if docmess else ["no # docmess at HEAD"]


def row_problems(rows: list[dict[str, Any]], sets: list[dict[str, Any]]) -> list[str]:
    """Every purpose:test row belongs to a registered set and carries that set's manifests_commit."""
    out = []
    for number, row in enumerate(rows, 1):
        if row.get("purpose") != "test":
            continue
        s = evidence_sets.set_of(row.get("run_id"), sets)
        if s is None:
            out.append(f"row {number}: run_id {row.get('run_id')!r} is in no evidence set")
        elif row.get("manifests_commit") != s["manifests_commit"]:
            out.append(f"row {number} ({row.get('run_id')}): manifests_commit {str(row.get('manifests_commit'))[:12]} "
                       f"!= set {s['id']}'s {s['manifests_commit'][:12]}")
    return out


def descent_problems(sets: list[dict[str, Any]], m: str, cwd: Path = REPO) -> tuple[int, list[str]]:
    """runs/<id>/ commits descend from their set's manifests_commit (from M for a run id in no set, such as a
    fixture run), and ocr/<test seed>/ commits from M. Returns (commits checked, problems)."""
    listed = git("ls-tree", "-d", "--name-only", "HEAD", "scorecard/ocr-compare/runs/", cwd=cwd).stdout.split()
    targets = [(path, (evidence_sets.set_of(Path(path).name, sets) or {}).get("manifests_commit", m)) for path in listed]
    targets += [(f"scorecard/ocr-compare/ocr/{s}", m) for s in TEST_SEEDS]
    checked, out = 0, []
    for path, base in targets:
        for commit in git("rev-list", "--no-merges", "HEAD", "--", path, cwd=cwd).stdout.split():
            checked += 1
            if git("merge-base", "--is-ancestor", base, commit, cwd=cwd).returncode != 0:
                out.append(f"{path} at {commit[:12]} does not descend from {base[:12]}")
    return checked, out


def check_docmess(header: dict[str, str], checks: Checks) -> None:
    e = find_e()
    docmess = header.get("docmess", "")
    checks.add("AC-5: # docmess is a strict ancestor of manifests_commit() (E)",
               e is not None and strict_ancestor(docmess, e), f"{docmess[:12]} -> {(e or 'no E')[:12]}")
    if e is not None:
        changed = generator_diff(docmess, e)
        checks.add("AC-5: generators and assets are unchanged between # docmess and E", not changed,
                   " ".join(changed)[:120] or "no diff")
    docmess, changed = stale_generators()
    checks.add("AC-7: HEAD's generator files equal those at the index's # docmess", not changed,
               f"changed since {docmess[:12]}: {' '.join(changed)[:100]}" if changed else f"none changed since {docmess[:12]}")


def check_sets(sets: list[dict[str, Any]] | None, checks: Checks) -> None:
    if sets is None:
        return
    for s in sets:
        problems = key_problems(s["manifests_commit"], s["combined_manifests_sha256"])
        checks.add(f"AC-7: set {s['id']}: its manifests_commit's index has its combined sha, a strict-ancestor "
                   "# docmess and unchanged generators", not problems,
                   "; ".join(problems)[:150] if problems else
                   f"{s['manifests_commit'][:12]}, combined {s['combined_manifests_sha256'][:12]}")


def check_history(sets: list[dict[str, Any]] | None, checks: Checks) -> None:
    m = find_m()
    checks.add("AC-11: a commit in HEAD's history adds corpus-ocr/MANIFESTS.sha256 (M)", m is not None,
               (m or "none")[:12])
    if m is None:
        return

    status = [ln.split("\t", 1) for ln in git("show", "--name-status", "--format=", m).stdout.splitlines() if ln]
    checks.add("AC-11: M adds exactly the 31 corpus-ocr files, the 3 previews and the evidence JSON",
               all(s == "A" for s, _ in status) and sorted(p for _, p in status) == M_FILES,
               f"{len(status)} paths, statuses {sorted({s for s, _ in status})}")

    touching = git("rev-list", "--no-merges", "HEAD", "--", "corpus-ocr").stdout.split()
    unindexed = [c[:12] for c in touching
                 if not git("show", "--format=", "--name-only", c, "--", "corpus-ocr/MANIFESTS.sha256").stdout.strip()]
    checks.add("AC-11: every commit touching corpus-ocr/ modifies MANIFESTS.sha256", not unindexed,
               f"{len(touching)} commits" + (f"; not: {unindexed}" if unindexed else ""))
    unprefixed = [c[:12] for c in touching
                  if c != m and not git("log", "-1", "--format=%s", c).stdout.startswith(REGEN_PREFIX)]
    checks.add("AC-11: every corpus-ocr/ commit other than M is a 'Regenerate corpus-ocr:' commit",
               not unprefixed, "only M" if len(touching) == 1 else f"{len(touching) - 1} others; bad: {unprefixed}")

    commits = git("rev-list", "--no-merges", "HEAD", "--", "scorecard/ocr-compare").stdout.split()
    bad = [c[:12] for c in commits if git("merge-base", "--is-ancestor", m, c).returncode != 0]
    checks.add("AC-11: every commit touching scorecard/ocr-compare/ descends from M", not bad, str(bad) if bad else "all do")
    if sets is not None:
        checked, problems = descent_problems(sets, m)
        checks.add("AC-7: runs/<id>/ commits descend from their set's manifests_commit, ocr/<test seed>/ from M",
                   not problems, "; ".join(problems)[:150] if problems else f"{checked} commits")

    if CALLS.is_file() and sets is not None:
        rows, broken = [], 0
        for line in CALLS.read_text().splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                broken += 1
        problems = row_problems(rows, sets)
        tests = sum(1 for r in rows if r.get("purpose") == "test")
        checks.add("AC-7: every calls.jsonl purpose:test row is in a set and has that set's manifests_commit",
                   not problems and not broken,
                   "; ".join(problems)[:150] if problems else f"{tests} test rows, {broken} unparseable")

    remote = git("branch", "-r", "--contains", m).stdout.split()
    checks.add("AC-11: M is on a remote-tracking branch", bool(remote), " ".join(remote) or "on no remote-tracking branch")


def check_committed_refusal(scratch: Path, checks: Checks) -> None:
    """HEAD-differing and untracked files, in a scratch clone so the real tree is never touched."""
    clone = scratch / "clone"
    git("clone", "-q", "--no-checkout", str(REPO), str(clone), cwd=scratch)
    git("checkout", "-q", "HEAD", "--", "scripts", "corpus-ocr", cwd=clone)
    probe = (
        "import json,sys;sys.path.insert(0,sys.argv[1]);import scan_key as k\n"
        "p=k.verify(k.OCR_ROOT,True)\n"
        "try:\n k.load_test_manifests();r=False\n"
        "except SystemExit:\n r=True\n"
        "print(json.dumps([p,r]))"
    )

    def ask() -> tuple[list[str], bool]:
        out = subprocess.run([sys.executable, "-c", probe, str(clone / "scripts")], capture_output=True, text=True)
        return tuple(json.loads(out.stdout)) if out.returncode == 0 else ([out.stderr.strip()[-120:]], False)

    root = clone / "corpus-ocr"
    p = root / "31004" / "manifest.json"
    edited = p.read_bytes().replace(b'"period": "2026-08"', b'"period": "2026-09"', 1)
    p.write_bytes(edited)
    index = (root / "MANIFESTS.sha256").read_text()
    combined = hashlib.sha256(b"".join((root / str(s) / "manifest.json").read_bytes() for s in TEST_SEEDS)).hexdigest()
    old = scan_key.read_index(INDEX)
    (root / "MANIFESTS.sha256").write_text(
        index.replace(old["files"]["31004/manifest.json"], hashlib.sha256(edited).hexdigest()).replace(old["combined"], combined)
    )
    problems, refused = ask()
    want = ["31004/manifest.json: differs from HEAD", "MANIFESTS.sha256: differs from HEAD"]
    checks.add("AC-11: load_test_manifests refuses a re-hashed file that differs from HEAD",
               sorted(problems) == sorted(want) and refused, "; ".join(problems)[:150])

    git("checkout", "-q", "HEAD", "--", "corpus-ocr", cwd=clone)
    git("rm", "-q", "--cached", "corpus-ocr/31004/pages.sha256", cwd=clone)
    problems, refused = ask()
    checks.add("AC-11: load_test_manifests refuses a listed file that is not tracked",
               problems == ["31004/pages.sha256: not tracked in the DocMess repo"] and refused, "; ".join(problems)[:150])


def check_gitignore(checks: Checks) -> None:
    lines = (REPO / ".gitignore").read_text().splitlines()
    at = next((i for i in range(len(lines)) if lines[i:i + 4] == GITIGNORE_BLOCK), None)
    checks.add("AC-4: .gitignore holds the four-line corpus-ocr block after a comment",
               at is not None and at >= 2 and all(lines[j].startswith("#") for j in (at - 2, at - 1)),
               f"at line {at + 1}" if at is not None else "absent")
    inbox = git("check-ignore", "-q", "--no-index", "corpus-ocr/31001/inbox/x.pdf")
    checks.add("AC-4: an inbox file is ignored", inbox.returncode == 0, f"exit {inbox.returncode}")
    paths = [f"corpus-ocr/{r}" for r in COMMITTED] + [p for p in M_FILES if p.startswith("docs/")]
    matched = [p for p in paths if git("check-ignore", "-q", "--no-index", p).returncode != 1]
    checks.add("AC-4: check-ignore --no-index exits 1 for the 31 files, the PNGs and the JSON", not matched,
               f"{len(paths)} paths" + (f"; matched: {matched[:3]}" if matched else ""))


def check_key(manifests: dict[int, dict], checks: Checks) -> None:
    entries = [e for s in TEST_SEEDS for e in scan_key.scan_only(manifests[s])]
    by = Counter(e["bucket"] for e in entries)
    types = Counter(e["document_type"] for e in entries if e["bucket"] == 1)
    checks.add("AC-6: 220 scans, buckets 1/2/7/8 = 190/10/10/10",
               len(entries) == 220 and dict(by) == BUCKET_TOTALS, f"{len(entries)}: {dict(sorted(by.items()))}")
    checks.add("AC-6: bucket 1 is 136 invoices, 38 remittances, 16 out_of_scope; 2, 7, 8 are invoices",
               dict(types) == BUCKET_1_TYPES and all(e["document_type"] == "invoice" for e in entries if e["bucket"] != 1),
               str(dict(types)))
    fields = Counter()
    for e in entries:
        fields[e["bucket"]] += len(e["fields"])
    checks.add("AC-6: 2298 fields, 1958/130/80/130 by bucket",
               sum(fields.values()) == N_FIELDS and dict(fields) == FIELD_TOTALS, str(dict(sorted(fields.items()))))
    hard = Counter((e["bucket"], name, f.get("expected_confidence"))
                   for e in entries for name, f in e["fields"].items() if f.get("expected_confidence", "high") != "high")
    want = {(7, "total_due", "unreadable"): 10, (8, "payment_terms", "low"): 10}
    checks.add("AC-6: the only non-high fields are 10 total_due unreadable (7) and 10 payment_terms low (8)",
               dict(hard) == want, str(dict(hard)))
    checks.add("AC-6: every entry has exactly the spec's keys", all(set(e) == ENTRY_KEYS for e in entries),
               f"{len(entries)} entries")


def check_purity(manifests: dict[int, dict], checks: Checks) -> None:
    manifest = manifests[31004]
    before = json.dumps(manifest, sort_keys=True)
    first, second = scan_key.scan_only(manifest), scan_key.scan_only(manifest)
    checks.add("AC-7: two calls return equal results", first == second, f"{len(first)} entries")
    checks.add("AC-7: the input is unchanged by the calls", json.dumps(manifest, sort_keys=True) == before, "same json.dumps")
    entry = next(e for e in first if e["fields"])
    name = next(iter(entry["fields"]))
    entry["fields"][name]["value"] = "mutated"
    entry["fields"]["added"] = {"value": "x"}
    entry["seed"] = -1
    checks.add("AC-7: mutating a returned entry leaves the input and later calls unchanged",
               json.dumps(manifest, sort_keys=True) == before and scan_key.scan_only(manifest) == second, f"edited {name}")

    def synthetic(**change: Any) -> dict[str, Any]:
        doc = {"document_id": "INV-1", "document_type": "invoice", "source_file": "scan_1.pdf", "pages": [1, 1],
               "supersedes": None, "duplicate_of": None, "fields": {}, "scanned": True,
               "degradation": {"case": 1, "crop_below_pt": None, "annotate_at_pt": None, "annotation": None}}
        for key, value in change.items():
            if value is None:
                doc.pop(key)
            else:
                doc[key] = value
        return {"seed": 1, "documents": [doc]}

    checks.add("AC-7: a well-formed synthetic scan is accepted", len(scan_key.scan_only(synthetic())) == 1, "1 entry")
    for label, change in (
        ("scanned with no degradation", {"degradation": None}),
        ("degradation.case 5", {"degradation": {"case": 5}}),
        ("pages [1, 2]", {"pages": [1, 2]}),
    ):
        try:
            scan_key.scan_only(synthetic(**change))
            raised = "nothing"
        except ValueError as exc:
            raised = f"ValueError: {exc}"
        checks.add(f"AC-7: ValueError for {label}", raised.startswith("ValueError"), raised[:110])


def tamper_copy(scratch: Path, name: str) -> Path:
    copy = scratch / name
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns("inbox"))
    return copy


def check_tamper(scratch: Path, checks: Checks) -> None:
    loaded = scan_key.load_test_manifests()
    checks.add("AC-8: load_test_manifests() on the committed tree returns the ten manifests",
               sorted(loaded) == list(TEST_SEEDS) and all(loaded[s]["seed"] == s for s in loaded), str(sorted(loaded)))
    index = scan_key.read_index(INDEX)
    refusals = []

    a = tamper_copy(scratch, "tamper-byte")
    p = a / "31004" / "manifest.json"
    data = bytearray(p.read_bytes())
    data[data.index(b"2026-08")] = ord("3")
    p.write_bytes(bytes(data))
    want = {
        f"31004/manifest.json: sha256 {sha256_file(p)} != recorded {index['files']['31004/manifest.json']}",
        f"combined-manifests-sha256: {scan_key.combined_sha256(a, TEST_SEEDS)} != recorded {index['combined']}",
    }
    got = scan_key.verify(a, require_committed=False)
    checks.add("AC-8: one changed byte in 31004/manifest.json gives exactly its line and the combined line",
               set(got) == want and len(got) == 2, "; ".join(got)[:150])
    refusals.append(a)

    b = tamper_copy(scratch, "tamper-combined")
    text = (b / "MANIFESTS.sha256").read_text().replace(index["combined"], "0" * 64)
    (b / "MANIFESTS.sha256").write_text(text)
    got = scan_key.verify(b, require_committed=False)
    checks.add("AC-8: an altered combined line gives only the combined line",
               got == [f"combined-manifests-sha256: {index['combined']} != recorded {'0' * 64}"], "; ".join(got)[:150])
    refusals.append(b)

    c = tamper_copy(scratch, "tamper-rename")
    (c / "31004").rename(c / "9001")
    lines = (c / "MANIFESTS.sha256").read_text().splitlines(keepends=True)
    lines = [ln.replace(" 31004 ", " 9001 ") if ln.startswith("# seeds ") else ln for ln in lines]
    (c / "MANIFESTS.sha256").write_text("".join(lines))
    want = {
        "31004/manifest.json: missing",
        "31004/pages.sha256: missing",
        "31004/scan-pixels.sha256: missing",
        "9001/manifest.json: seed 31004 != directory 9001",
        "9001: fixture seed or 7777, never a test seed",
    }
    got = scan_key.verify(c, require_committed=False)
    checks.add("AC-8: 31004 renamed to 9001 gives exactly the five spec lines and no combined line",
               set(got) == want and len(got) == 5, "; ".join(got)[:150])
    refusals.append(c)

    clean = tamper_copy(scratch, "untouched")
    got = scan_key.verify(clean, require_committed=True)
    want = {f"{r}: not tracked in the DocMess repo" for r in COMMITTED}
    checks.add("AC-8: an unaltered copy with require_committed=True gives 31 'not tracked' lines",
               set(got) == want and len(got) == 31, f"{len(got)} lines: {got[0] if got else ''}")
    checks.add("AC-8: an unaltered copy passes with require_committed=False",
               scan_key.verify(clean, require_committed=False) == [], "[]")

    refused = []
    for copy in refusals:
        try:
            scan_key.load_test_manifests(copy, require_committed=False)
            refused.append(f"{copy.name}: returned")
        except SystemExit as exc:
            msg = str(exc)
            ok = msg.startswith("error: corpus-ocr does not match corpus-ocr/MANIFESTS.sha256\n") and msg.endswith(scan_key.FIX)
            refused.append(f"{copy.name}: {'refused' if ok else 'wrong message'}")
    checks.add("AC-8: load_test_manifests raises SystemExit on each altered copy",
               all(r.endswith(": refused") for r in refused), ", ".join(refused))


def check_pixel_refusals(scratch: Path, seed: int | None, checks: Checks) -> None:
    """AC-9's refusals: a non-scan PDF, a swapped scan, a missing inbox."""
    hinted = scratch / "no-inbox"
    (hinted / "31004").mkdir(parents=True)
    try:
        scan_key.verified_page(31004, "scan_x.pdf", root=hinted)
        msg = "returned"
    except SystemExit as exc:
        msg = str(exc)
    checks.add("AC-9: verified_page with no inbox exits with the regeneration hint",
               msg.startswith("error: no inbox at ") and "build_ocr_corpus.py --restore --seed 31004" in msg,
               msg.splitlines()[0][:110])
    if seed is None:
        return

    seed_dir = ROOT / str(seed)
    manifest = json.loads((seed_dir / "manifest.json").read_text())
    scans = [d["source_file"] for d in scans_of(manifest)]
    other = next(d["source_file"] for d in manifest["documents"]
                 if not d.get("scanned") and d["source_file"].endswith(".pdf"))
    try:
        scan_key.scan_pixels(seed_dir / "inbox" / other)
        raised = "nothing"
    except ValueError as exc:
        raised = f"ValueError: {exc}"
    checks.add("AC-9: scan_pixels raises ValueError on a non-scan inbox PDF", raised.startswith("ValueError"),
               raised[:110])

    swapped = scratch / "swapped"
    (swapped / str(seed) / "inbox").mkdir(parents=True)
    shutil.copyfile(seed_dir / "scan-pixels.sha256", swapped / str(seed) / "scan-pixels.sha256")
    shutil.copyfile(seed_dir / "inbox" / scans[1], swapped / str(seed) / "inbox" / scans[0])
    shutil.copyfile(seed_dir / "inbox" / scans[1], swapped / str(seed) / "inbox" / scans[1])
    try:
        scan_key.verified_page(seed, scans[0], root=swapped)
        msg = "returned"
    except SystemExit as exc:
        msg = str(exc).splitlines()[0]
    checks.add("AC-9: verified_page refuses a scan PDF swapped for another", msg.startswith("error: "), msg[:110])
    image = scan_key.verified_page(seed, scans[1], root=swapped)
    checks.add("AC-9: verified_page on a scratch tree returns the unswapped page", image.size[0] == 1654, str(image.size))


def check_previews(manifests: dict[int, dict], checks: Checks) -> None:
    from PIL import Image

    folder = EVIDENCE_DIR / str(PREVIEW_SEED)
    tracked = sorted(Path(p).name for p in git("ls-files", "--", str(folder.relative_to(REPO))).stdout.splitlines())
    checks.add("AC-10: docs/evidence/ocr-corpus/31001/ tracks exactly the three case PNGs",
               tracked == sorted(PREVIEW_PNGS), ", ".join(tracked))
    manifest = manifests[PREVIEW_SEED]
    pages = hash_lines(ROOT / str(PREVIEW_SEED) / "pages.sha256")
    for case, png in zip((2, 7, 8), PREVIEW_PNGS):
        file = manifest["mess_cases"][str(case)]["file"]
        stem_ok = png == f"case-{case}-{Path(file).stem}.png"
        digest = hashlib.sha256(Image.open(folder / png).convert("L").tobytes()).hexdigest() if (folder / png).is_file() else "missing"
        checks.add(f"AC-10: case {case}'s PNG is mess_cases[{case}].file and hashes to its pages.sha256 line",
                   stem_ok and digest == pages.get(f"{file}#1"), f"{png}: {digest[:16]}")


def check_evidence(header_vers: dict[str, str], state: dict[str, Any], checks: Checks) -> None:
    tracked = git("ls-files", "--error-unmatch", str(EVIDENCE_JSON.relative_to(REPO)))
    checks.add("AC-17: pixel-measurements.json is tracked", tracked.returncode == 0, str(EVIDENCE_JSON.relative_to(REPO)))
    data = json.loads(EVIDENCE_JSON.read_text())
    checks.add("AC-17: format and generator are as documented",
               data.get("format") == "docmess-ocr-pixels/1" and data.get("generated_by") == "scripts/build_ocr_corpus.py",
               data.get("format", ""))
    checks.add("AC-17: versions equal the index header", data.get("versions") == header_vers, str(data.get("versions"))[:120])
    totals = data.get("totals", {})
    want = {"scans": 220, "native_equals_scan_pixels_line": 220, "native_equals_pdfium_bitmap": 220,
            "native_equals_pages_line": 0, "render_equals_pages_line": 0}
    checks.add("AC-17: totals are 220/220/220/0/0", totals == want, str(totals))
    per_seed = data.get("per_seed", {})
    summed = {k: sum(v[k] for v in per_seed.values()) for k in want}
    checks.add("AC-17: per_seed covers the ten seeds and sums to the totals",
               sorted(per_seed) == [str(s) for s in TEST_SEEDS] and summed == totals, f"{len(per_seed)} seeds")
    previews = data.get("previews", [])
    checks.add("AC-17: every preview's pixels_differing_fraction is > 0",
               len(previews) == 3 and all(p["pre_jpeg_vs_native"]["pixels_differing_fraction"] > 0 for p in previews),
               ", ".join(str(p["pre_jpeg_vs_native"]["pixels_differing_fraction"]) for p in previews))
    measured = state["measured"]
    if sorted(measured) == list(TEST_SEEDS) and state["previews"] is not None:
        rebuilt = {
            "format": "docmess-ocr-pixels/1",
            "generated_by": "scripts/build_ocr_corpus.py",
            "versions": installed_versions(),
            "per_seed": {str(s): measured[s] for s in TEST_SEEDS},
            "previews": state["previews"],
            "totals": {k: sum(measured[s][k] for s in TEST_SEEDS) for k in want},
        }
        checks.add("AC-17: the whole file recomputes equal from the ten inboxes", rebuilt == data,
                   "equal" if rebuilt == data else "differs")


def check_corpus_unchanged(before: dict[str, str], checks: Checks) -> None:
    after = {p: sha256_file(REPO / p) for p in before}
    head = git("diff", "--quiet", "HEAD", "--", *before)
    checks.add("AC-13: corpus/manifest.json and pages.sha256 are unchanged and equal HEAD",
               after == before and head.returncode == 0, "unchanged" if after == before else "CHANGED")


def synthetic_registry(scratch: Path, sets: list[dict[str, Any]], checks: Checks) -> None:
    """Every set id and every gt2 literal of this harness lives here (AC-5): the registry-driven assertions on
    synthetic rows and sets, then a generator fix and a regenerated index committed in a scratch clone."""
    before = git("status", "--porcelain").stdout
    first = sets[0]
    head = git("rev-parse", "HEAD").stdout.strip()
    gt2_ids = [f"gt2-{r}" for r in ("vision-1", "vision-2", "ocr-model-1", "ocr-model-2", "ocr-regex-1")]
    gt2 = next((s for s in sets if s["id"] == "gt2"), None) or {
        "id": "gt2", "run_ids": {"vision": gt2_ids[:2], "ocr_model": gt2_ids[2:4], "ocr_regex": gt2_ids[4:]},
        "manifests_commit": head}
    both = sets if gt2 in sets else [*sets, gt2]
    gt2_commit = gt2["manifests_commit"]
    own = first["run_ids"]["vision"][0]

    def row(run_id: str, commit: str, purpose: str = "test") -> dict[str, Any]:
        return {"purpose": purpose, "run_id": run_id, "manifests_commit": commit}

    clean = row_problems([row(own, first["manifests_commit"]), row(gt2_ids[0], gt2_commit),
                          row("fixture-vision-1", "0" * 40, "fixture")], both)
    checks.add("registry: rows of two sets, each on its own manifests_commit, and a fixture row pass", not clean,
               "; ".join(clean)[:150] or "3 rows")
    for case, what, rows in (
        (2, "a gt2 row on the original manifests_commit", [row(gt2_ids[0], first["manifests_commit"])]),
        (3, "an original row on gt2's manifests_commit", [row(own, gt2_commit)]),
        (None, "a test row whose run id is in no set", [row("gt3-vision-1", head)]),
    ):
        found = row_problems(rows, both)
        label = f"AC-9 case {case}: " if case else ""
        checks.add(f"registry: {label}{what} fails the AC-7 row assertion", len(found) == 1, "; ".join(found)[:150])

    found = key_problems(first["manifests_commit"], "0" * 64)
    checks.add("registry: a registered combined sha that the index does not record fails",
               len(found) == 1 and found[0].startswith("combined "), "; ".join(found)[:150])
    docmess = (header_at(first["manifests_commit"]) or {}).get("docmess", "")
    found = key_problems(docmess, None)
    checks.add("registry: a manifests_commit with no index fails", found == [f"{docmess[:12]} has no corpus-ocr/MANIFESTS.sha256"],
               "; ".join(found)[:150])
    _, found = descent_problems([dict(first, manifests_commit=head)], find_m() or head)
    checks.add("registry: a set whose manifests_commit is newer than its runs fails the descent assertion",
               bool(found) and all("does not descend from" in f for f in found), f"{len(found)}: {found[0][:120] if found else ''}")

    clone = scratch / "registry-clone"
    git("clone", "-q", "--no-checkout", str(REPO), str(clone), cwd=scratch)
    git("checkout", "-q", "--detach", head, cwd=clone)

    def commit(message: str) -> str:
        git("add", "-A", cwd=clone)
        git("-c", "user.name=check_ocr_corpus", "-c", "user.email=check@invalid", "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", message, cwd=clone)
        return git("rev-parse", "HEAD", cwd=clone).stdout.strip()

    rows = [json.loads(x) for x in (clone / CALLS.relative_to(REPO)).read_text().splitlines() if x.strip()]
    m = find_m() or head

    def state() -> list[str]:
        e = find_e(clone) or ""
        out = [f"stale: {stale_generators(clone)[1]}"] if stale_generators(clone)[1] else []
        out += [f"E: {p}" for p in key_problems(e, None, clone)]
        out += [f"set {s['id']}: {p}" for s in sets for p in key_problems(s["manifests_commit"], s["combined_manifests_sha256"], clone)]
        out += row_problems(rows, sets) + descent_problems(sets, m, clone)[1]
        return out

    with (clone / "scripts" / "documents.py").open("a") as fh:
        fh.write("# a generator fix\n")
    g = commit("Fix the corpus generator: scratch")
    at_g = state()
    checks.add("registry: after a scratch generator commit only the staleness assertion fails",
               len(at_g) == 1 and at_g[0].startswith("stale: ") and "'scripts/documents.py'" in at_g[0],
               "; ".join(at_g)[:150])
    index = clone / "corpus-ocr" / "MANIFESTS.sha256"
    old = (header_at("HEAD", clone) or {}).get("docmess", "")
    index.write_text(index.read_text().replace(f"# docmess {old}\n", f"# docmess {g}\n", 1))
    commit("Regenerate corpus-ocr: scratch")
    at_e = state()
    checks.add("registry: a scratch 'Regenerate corpus-ocr:' commit with # docmess at the fix clears it, "
               "with no set current", not at_e and find_e(clone) != first["manifests_commit"], "; ".join(at_e)[:150] or "none")

    shutil.rmtree(clone, ignore_errors=True)
    after = git("status", "--porcelain").stdout
    checks.add("registry: the real tree's git status --porcelain is unchanged", after == before,
               f"{len(before.splitlines())} lines before, {len(after.splitlines())} after")


def check_corpus_ocr(scratch: Path, args: Any, state: dict[str, Any], checks: Checks) -> None:
    try:
        sets = evidence_sets.load()
        loaded = f"{len(sets)} set(s): {', '.join(s['id'] for s in sets)}"
    except SystemExit as exc:
        sets, loaded = None, str(exc).splitlines()[0][:150]
    checks.add("AC-7: evidence_sets.load() accepts the registry", sets is not None, loaded)
    header, header_vers = check_index(checks)
    check_docmess(header, checks)
    check_sets(sets, checks)
    check_gitignore(checks)
    manifests = {s: json.loads((ROOT / str(s) / "manifest.json").read_text()) for s in TEST_SEEDS}
    check_key(manifests, checks)
    check_purity(manifests, checks)
    check_tamper(scratch, checks)
    with_inbox = next((s for s in state["labels"] if (ROOT / str(s) / "inbox").is_dir()), None)
    check_pixel_refusals(scratch, with_inbox, checks)
    check_previews(manifests, checks)
    check_evidence(header_vers, state, checks)
    check_history(sets, checks)
    check_committed_refusal(scratch, checks)
    if sets is not None:
        synthetic_registry(scratch, sets, checks)

    if args.regen:
        problem = state["regen_problem"]
        checks.add("regen: DOCMESS_BIZDATA_ROOT is set and its generator.py has the recorded sha256",
                   problem is None, problem or f"{GENERATOR_SHA256[:16]}")
        if problem is None:
            target = scratch / "31007"
            made = script("corpus.py", "--seed", "31007", "--manifest-only", "--corpus", str(target))
            first = next((ln for ln in made.stderr.splitlines() if ln.strip()), "")
            checks.add("AC-3: corpus.py rejects 31007 with the recorded reason and creates nothing",
                       made.returncode != 0 and first == REJECTED[31007] == scan_key.read_index(INDEX)["rejected"][31007]
                       and not target.exists(), first[:120])
    check_corpus_unchanged(state["corpus_before"], checks)


# ------------------------------------------------------------------------------ entry point


def regen_problem() -> str | None:
    """Read DOCMESS_BIZDATA_ROOT only here, only under --regen, before any path is resolved."""
    value = os.environ.get("DOCMESS_BIZDATA_ROOT")
    if not value:
        return f"{UNSET_LINE} (the recorded generator sha256 is {GENERATOR_SHA256})"
    generator = Path(value).expanduser() / "scripts" / "generator.py"
    actual = sha256_file(generator) if generator.is_file() else "missing"
    if actual != GENERATOR_SHA256:
        return (f"BizData generator {generator} sha256 {actual} != {GENERATOR_SHA256}; "
                f"fix: point DOCMESS_BIZDATA_ROOT at a git archive of BizData {BIZDATA_SHA}")
    return None


def main() -> int:
    ap = base_parser(__doc__)
    ap.add_argument("--regen", action="store_true", help="Also regenerate every seed in scratch (needs BizData db98e8e).")
    ap.add_argument("--quick", action="store_true", help="With --regen: manifests only.")
    args = ap.parse_args()
    if args.quick and not args.regen:
        ap.error("--quick applies to --regen only")
    seeds = args.seed or list(TEST_SEEDS)
    if any(s not in TEST_SEEDS for s in seeds):
        ap.error(f"--seed must be one of {TEST_SEEDS}")

    scratch = Path(tempfile.mkdtemp(prefix="docmess-ocr-corpus-check-"))
    print(f"scratch: {scratch}")
    if not args.regen:
        print("skipped: regeneration (AC-2, AC-3 re-run) -- pass --regen with DOCMESS_BIZDATA_ROOT at BizData db98e8e")
    elif args.quick:
        print("skipped: pages.sha256 and scan-pixels.sha256 regeneration (--quick regenerates manifests only)")

    state: dict[str, Any] = {
        "labels": seeds,
        "measured": {},
        "previews": None,
        "regen_problem": regen_problem() if args.regen else None,
        "corpus_before": {p: sha256_file(REPO / p) for p in ("corpus/manifest.json", "corpus/pages.sha256")},
        "header_versions": header_versions(read_header(INDEX)[1]) if INDEX.is_file() else {},
    }

    def body(label: Any, checks: Checks) -> None:
        if label != "corpus-ocr":
            check_seed(label, scratch, args, state, checks)
            return
        try:
            check_corpus_ocr(scratch, args, state, checks)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
            checks.add("AC-13: the check's scratch root is removed", not scratch.exists(), str(scratch))

    try:
        return run([*seeds, "corpus-ocr"], body, args.verbose)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
