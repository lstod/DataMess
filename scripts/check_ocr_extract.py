#!/usr/bin/env python3
"""The ocr-extract work item's acceptance criteria, as assertions.

    scripts/check_ocr_extract.py                       offline: every label, no Docker, no key, no inboxes
    scripts/check_ocr_extract.py --label model -v      one label, with passing assertions printed
    DOCMESS_BIZDATA_ROOT=<BizData db98e8e> scripts/check_ocr_extract.py --full
                                                       also the tamper harness, Docker and pixel proofs

Three pipelines read the same scanned pages -- a vision model, Tesseract with label-anchored
rules, and a model reading Tesseract's output -- and ocr-compare scores them against the
answer key ocr-corpus committed. A score like that is only evidence if the pipelines were
handed the same pixels, if nothing they were tuned with was touched after a test page was
read, and if every paid call is on the ledger. This harness asserts those things, one
acceptance criterion at a time, under labels that match the plan's tasks:
``pixels, preflight, tesseract, regex, thresholds, prompts, sources, model, ledger, timing,
history, repo``.

**Offline by default.** The README runs every ``check_*.py`` with no flags. So the default
mode needs no ``ANTHROPIC_API_KEY``, no Docker and no test inboxes; it patches
``vision_extract.make_client`` and ``anthropic.Anthropic`` (when importable) to raise, so a
code path that tried to make a client fails loudly instead of spending; and it replaces
docker with fake executables on a scratch ``PATH``. What it cannot check yet -- an artifact a
later step writes -- it says in a ``skipped: <artifact> not present yet`` line printed outside
the table, and a skip is never counted as a pass.

**Nothing here writes in the repo.** It makes one scratch root, prints it, works inside it,
removes it last and asserts it is gone. In-process tests point ``ocr_preflight``'s paths at
scratch copies with ``ocr_preflight.relocate``; subprocess tests get scratch paths as
arguments. ``git status --porcelain`` is the same before and after.

**--full** is the tamper harness from the spec's Verification: a ``git worktree`` of HEAD with
the local test inboxes linked in, one refusal cause at a time with the ledger and timing
hashes compared, the positive control, and the Docker and pixel proofs. It refuses unless
``DOCMESS_BIZDATA_ROOT`` is set, because ``bizdata.py``'s fallback is a live checkout.

The constants below are restated from the spec, not imported, so this file can disagree with
the scripts it checks rather than agreeing with itself. The test run ids are the exception:
they are every run id of every evidence set in ``scorecard/ocr-compare/evidence-sets.json``,
read through ``evidence_sets.load()``, and the harness asserts that the load succeeds. Each run
is then held to its own set: its answer key, its rules, its pre-registration and the commit
that froze its guarded files.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import Checks, base_parser, run  # noqa: E402
import evidence_sets  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
OUT = REPO / "scorecard" / "ocr-compare"
OCR_ROOT = REPO / "corpus-ocr"
REGISTRY_REL = "scorecard/ocr-compare/evidence-sets.json"


def registered() -> tuple[list[dict[str, Any]], str]:
    """(every evidence set, '') or ([], load()'s refusal line)."""
    try:
        return evidence_sets.load(), ""
    except SystemExit as exc:
        return [], str(exc.code)


SETS, SETS_ERROR = registered()
TEST_RUN_IDS = tuple(rid for s in SETS for rid in evidence_sets.run_ids(s))
MODEL_TEST_RUN_IDS = tuple(rid for s in SETS for p in ("vision", "ocr_model") for rid in s["run_ids"][p])
SET_OF = {rid: s for s in SETS for rid in evidence_sets.run_ids(s)}
CURRENT = next((s for s in SETS if s["reproduce_at"] is None), None)

# Restated from the spec.
LABELS = ("pixels", "preflight", "tesseract", "regex", "thresholds", "prompts", "sources", "model", "ledger", "timing", "history", "repo")
FIXTURE_RUN_IDS = ("fixture-vision-1", "fixture-ocr-model-1", "fixture-ocr-regex-1")
STAGES = ("vision", "tesseract", "ocr_model", "ocr_regex")
GUARDED = (
    "scorecard/ocr-compare/thresholds.json",
    "scorecard/ocr-compare/pricing.json",
    "scorecard/ocr-compare/sources.json",
    "scorecard/ocr-compare/tesseract-image.json",
    "scorecard/ocr-compare/prompts",
    "docker/tesseract",
    "scripts/ocr_regex.py",
    "scripts/vision_extract.py",
    "scripts/tesseract_ocr.py",
    "scripts/ocr_preflight.py",
    "scripts/page_pixels.py",
    "scripts/tune_thresholds.py",
    "scripts/evidence_sets.py",
    REGISTRY_REL,
)
REGISTRY_SCHEMA = "docmess-ocr-evidence-sets/1"
FIXTURE_SEEDS = (42, 43, *range(9001, 9016))
TUNING_SEEDS = (42, 43, 9001)
TEST_SEEDS = (31001, 31002, 31003, 31004, 31005, 31006, 31008, 31009, 31010, 31011)
HOLDOUT = 7777
MODEL = "claude-sonnet-5-5"
IMAGE_TAG = "docmess-tesseract:5.5.0"
NEW_SCRIPTS = ("page_pixels.py", "ocr_preflight.py", "tesseract_ocr.py", "ocr_regex.py", "tune_thresholds.py", "vision_extract.py")
BIZDATA_SHA = "db98e8ea1b22f5e49fdcccdd8e7a498f9d16bd77"
UNSET_LINE = "error: DOCMESS_BIZDATA_ROOT is unset; point it at a BizData db98e8e tree"


# ------------------------------------------------------------------------------ helpers


def git(*args: str, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_or_none(path: Path) -> str | None:
    return sha256_file(path) if Path(path).is_file() else None


def skip(artifact: str) -> None:
    print(f"skipped: {artifact} not present yet")


def present(path: Path, artifact: str | None = None) -> bool:
    if Path(path).exists():
        return True
    skip(artifact or Path(path).resolve().relative_to(REPO.resolve()).as_posix())
    return False


def script(name: str, *args: str, env: dict[str, str] | None = None, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / name), *args], cwd=cwd, capture_output=True, text=True, env=env, timeout=1800)


def first_line(text: str | None) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""


def module(name: str):
    """The repo module, imported fresh from scripts/ (or None when the file does not exist yet)."""
    if not (SCRIPTS / f"{name}.py").is_file():
        return None
    return importlib.import_module(name)


def exits(fn: Callable[[], Any]) -> tuple[int | None, str]:
    """Call fn; return (exit code, message) if it raised SystemExit, else (None, '')."""
    try:
        fn()
    except SystemExit as exc:
        if isinstance(exc.code, int) or exc.code is None:
            return exc.code or 0, ""
        return 1, str(exc.code)
    return None, ""


@contextlib.contextmanager
def patched(obj: Any, name: str, value: Any) -> Iterator[None]:
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


@contextlib.contextmanager
def relocated(out: Path) -> Iterator[None]:
    """ocr_preflight's scorecard/ocr-compare paths pointed at a scratch copy for the block."""
    pf = module("ocr_preflight")
    pf.relocate(out)
    try:
        yield
    finally:
        pf.relocate(OUT)


@contextlib.contextmanager
def quiet() -> Iterator[io.StringIO]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        yield buf


def no_client(*_a: Any, **_k: Any) -> Any:
    raise RuntimeError("check_ocr_extract.py: a model client was constructed in a check")


ORIGINALS: dict[str, Any] = {}


def patch_clients() -> Callable[[], None]:
    """Make every way of constructing a client raise, for the whole run. Returns the undo."""
    undo: list[Callable[[], None]] = []
    vx = module("vision_extract")
    if vx is not None:
        old = ORIGINALS["make_client"] = vx.make_client
        vx.make_client = no_client
        undo.append(lambda: setattr(vx, "make_client", old))
    try:
        import anthropic  # noqa: F401

        old_a = anthropic.Anthropic
        anthropic.Anthropic = no_client
        undo.append(lambda: setattr(anthropic, "Anthropic", old_a))
    except ImportError:
        pass
    return lambda: [u() for u in reversed(undo)]


def validate_cli(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(REPO / "skills" / "extract-to-schema" / "scripts" / "validate.py"), str(path)],
                          cwd=REPO, capture_output=True, text=True, timeout=120)


def scratch_dir(scratch: Path, name: str) -> Path:
    path = scratch / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


# ------------------------------------------------------------------------------ labels


HOLDOUT_DIR = REPO / "corpus-holdout"


def holdout_scans() -> list[str]:
    import scan_key

    return [e["source_file"] for e in scan_key.scan_only(json.loads((HOLDOUT_DIR / "manifest.json").read_text()))]


def holdout_copy(root: Path, name: str) -> Path:
    """corpus-holdout as a scratch seed tree root/<name>/ (manifest, pages.sha256, inbox)."""
    tree = root / name
    tree.mkdir(parents=True)
    for f in ("manifest.json", "pages.sha256"):
        shutil.copy2(HOLDOUT_DIR / f, tree / f)
    shutil.copytree(HOLDOUT_DIR / "inbox", tree / "inbox")
    return tree


def calls_in(path: Path, attr: str) -> list[str]:
    """Names of the functions in path that contain a call to ``.attr(`` or ``attr(``."""
    import ast

    found = []
    tree = ast.parse(Path(path).read_text())
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call):
                    f = node.func
                    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
                    if name == attr:
                        found.append(fn.name)
    return found


def png_chunks(data: bytes) -> list[str]:
    out, i = [], 8
    while i < len(data):
        n = int.from_bytes(data[i : i + 4], "big")
        out.append(data[i + 4 : i + 8].decode("latin-1"))
        i += 12 + n
    return out


def check_pixels(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-1, AC-2, AC-4 and AC-5, on corpus-holdout (committed, so offline) and scratch copies."""
    if not present(SCRIPTS / "page_pixels.py"):
        return
    import degrade
    import scan_key
    from PIL import Image

    pp = module("page_pixels")
    pf = module("ocr_preflight")
    work = scratch_dir(scratch, "pixels")

    # AC-1: the only render is render_page, and only --provenance calls it.
    renders = {name: calls_in(SCRIPTS / name, "render") for name in NEW_SCRIPTS if (SCRIPTS / name).is_file()}
    flat = [(n, fn) for n, fns in renders.items() for fn in fns]
    checks.add("AC-1: the only pypdfium2 render( call in the new scripts is in page_pixels.render_page", flat == [("page_pixels.py", "render_page")], flat)
    callers = [(n, fn) for n in NEW_SCRIPTS if (SCRIPTS / n).is_file() for fn in calls_in(SCRIPTS / n, "render_page")]
    checks.add("AC-1: render_page is called only by the --provenance check", callers == [("page_pixels.py", "provenance")], callers)

    # AC-1: holdout text-layer pages re-render to corpus-holdout/pages.sha256 (through --provenance).
    root = work / "holdout"
    holdout_copy(root, str(HOLDOUT))
    with quiet() as buf:
        code, msg = exits(lambda: pp.provenance(root, [HOLDOUT]))
    n_lines = len((HOLDOUT_DIR / "pages.sha256").read_text().splitlines())
    checks.add(
        "AC-1: every corpus-holdout text-layer page re-renders at 200 DPI to its pages.sha256 line",
        code is None and "text-layer pages re-render" in buf.getvalue(),
        (buf.getvalue().strip() or msg)[:100] + f" ({n_lines} lines, {len(holdout_scans())} scans)",
    )

    # AC-1, AC-2 on one holdout scan.
    scan = HOLDOUT_DIR / "inbox" / holdout_scans()[0]
    a, b = scan_key.scan_pixels(scan), scan_key.scan_pixels(scan)
    checks.add("AC-1: scan_pixels on the same scan twice gives the same hash", scan_key.pixel_sha256(a) == scan_key.pixel_sha256(b), scan.name)
    checks.add("AC-1: scan_key.pixel_sha256 equals degrade.page_hash on the same image", scan_key.pixel_sha256(a) == degrade.page_hash(a), scan_key.pixel_sha256(a)[:16])
    checks.add("AC-1: the native image is 1654 px wide (200 DPI of A4)", a.size[0] == 1654, a.size)
    p1, p2 = pp.png_bytes(a), pp.png_bytes(a)
    checks.add("AC-2: png_bytes twice gives identical bytes", p1 == p2, f"{len(p1)} bytes")
    decoded = Image.open(io.BytesIO(p1))
    checks.add("AC-2: the decoded PNG's pixel_sha256 equals the scan_pixels hash", scan_key.pixel_sha256(decoded) == scan_key.pixel_sha256(a), decoded.mode)
    chunks = png_chunks(p1)
    checks.add("AC-2: the PNG has no dpi, text or time chunk", set(chunks) <= {"IHDR", "IDAT", "IEND"}, sorted(set(chunks)))

    # AC-4: two tampered copies; --provenance refuses, and the chained --pixels never runs.
    def provenance_then_pixels(corpus: Path, seed: int) -> subprocess.CompletedProcess:
        cmd = (
            f'"{sys.executable}" scripts/page_pixels.py --provenance --corpus-root "{corpus}" --seed {seed}'
            f' && "{sys.executable}" scripts/scan_key.py --pixels "{corpus}/{seed}"'
        )
        return subprocess.run(["/bin/sh", "-c", cmd], cwd=REPO, capture_output=True, text=True, timeout=600)

    root = work / "tamper-line"
    tree = holdout_copy(root, str(HOLDOUT))
    scanned = set(holdout_scans())
    lines = (tree / "pages.sha256").read_text().splitlines()
    i = next(k for k, line in enumerate(lines) if line.split("  ", 1)[1].rpartition("#")[0] not in scanned)
    digest, ref = lines[i].split("  ", 1)
    lines[i] = f"{'0' * 64}  {ref}"
    (tree / "pages.sha256").write_text("\n".join(lines) + "\n")
    done = provenance_then_pixels(root, HOLDOUT)
    want = f"error: provenance: {HOLDOUT}/{ref} renders {digest} != pages.sha256 {'0' * 64}"
    checks.add("AC-4: an altered text-layer pages.sha256 line exits non-zero", done.returncode != 0, done.returncode)
    checks.add("AC-4: ... with the exact provenance line", first_line(done.stderr) == want, first_line(done.stderr)[:110])
    checks.add("AC-4: ... and no scan-pixels.sha256 is written", not (tree / "scan-pixels.sha256").exists(), sorted(p.name for p in tree.iterdir()))

    root = work / "tamper-42"
    tree = holdout_copy(root, "42")
    done = provenance_then_pixels(root, 42)
    want = f"error: provenance: {root}/42/pages.sha256 differs from corpus/pages.sha256"
    checks.add("AC-4: a seed 42 pages.sha256 unequal to corpus/pages.sha256 exits non-zero", done.returncode != 0, done.returncode)
    checks.add("AC-4: ... with the exact provenance line", first_line(done.stderr) == want, first_line(done.stderr)[:110])
    checks.add("AC-4: ... and no scan-pixels.sha256 is written", not (tree / "scan-pixels.sha256").exists(), sorted(p.name for p in tree.iterdir()))

    # AC-5: a tuning page against thresholds.json["pages"] once that file exists.
    root = work / "fixture"
    tree = holdout_copy(root, "42")
    scan_key.write_pixel_hashes(tree)
    refs = scan_key.read_pixel_hashes(tree / "scan-pixels.sha256")
    name = holdout_scans()[0]
    out = scratch_dir(scratch, "pixels-out")
    with relocated(out):
        image = pp.verified_scan("tuning", 42, name, root)
        checks.add("AC-5: with no thresholds.json, a tuning page is checked against the scratch reference", scan_key.pixel_sha256(image) == refs[f"{name}#1"])
        pages = {f"42/{k}": v for k, v in refs.items()}
        pf.write_json(pf.THRESHOLDS, {"pages": pages})
        code, msg = exits(lambda: pp.verified_scan("tuning", 42, name, root))
        checks.add("AC-5: a thresholds.json pages line that matches passes", code is None, msg[:80])
        pages[f"42/{name}#1"] = "f" * 64
        pf.write_json(pf.THRESHOLDS, {"pages": pages})
        code, msg = exits(lambda: pp.verified_scan("smoke", 42, name, root))
        want = f"error: 42/{name}#1 pixels {refs[name + '#1']} != thresholds.json pages {'f' * 64}"
        checks.add("AC-5: a thresholds.json pages mismatch gives the P17 line and exit 1", code == 1 and msg == want, msg[:110])
        (tree / "inbox" / name).unlink()
        shutil.copy2(tree / "inbox" / holdout_scans()[1], tree / "inbox" / name)
        pf.write_json(pf.THRESHOLDS, {"pages": {f"42/{k}": v for k, v in refs.items()}})
        code, msg = exits(lambda: pp.verified_scan("tuning", 42, name, root))
        checks.add(
            "AC-5: a swapped scan gives scan_key.verified_page's line naming the page",
            code == 1 and first_line(msg).startswith(f"error: 42/inbox/{name} pixels sha256 "),
            first_line(msg)[:110],
        )


FAKE_IMAGE = "sha256:" + "a" * 64
COMPARE_COMMIT = "c" * 40
BENCH_RULES = "e" * 64


# ------------------------------------------------------------------------------ scratch registries


def pipeline_run_ids(prefix: str = "") -> dict[str, list[str]]:
    """Run ids shaped like a set's: two vision runs, two ocr-model runs, one regex run."""
    return {"vision": [f"{prefix}vision-1", f"{prefix}vision-2"], "ocr_model": [f"{prefix}ocr-model-1", f"{prefix}ocr-model-2"],
            "ocr_regex": [f"{prefix}ocr-regex-1"]}


def registry_entry(set_id: str, manifests_commit: str, prefix: str = "", **changes: Any) -> dict[str, Any]:
    """A scratch evidence set in the §4 key order: current, null commits, scored by compare_ocr.py with BENCH_RULES."""
    ids = pipeline_run_ids(prefix)
    entry = {
        "id": set_id,
        "scorer": "scripts/compare_ocr.py",
        "report": f"scorecard/ocr-compare/report-{set_id}.json",
        "rules_sha256": BENCH_RULES,
        "run_ids": ids,
        "slots": {rid: rid for p in ("vision", "ocr_model", "ocr_regex") for rid in ids[p]},
        "manifests_commit": manifests_commit,
        "combined_manifests_sha256": "0" * 64,
        "prereg_commit": None,
        "guarded_commit": None,
        "reproduce_at": None,
    }
    entry.update(changes)
    return entry


def write_registry(path: Path, sets: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": REGISTRY_SCHEMA, "sets": sets}, indent=2, ensure_ascii=False) + "\n")


def scratch_commit(root: Path, message: str, *rels: str) -> str:
    """Commit rels in the scratch repo at root (made on first use) and return its new HEAD. Never pushed."""
    if not (root / ".git").exists():
        git("init", "-q", cwd=root)
    git("add", "--", *rels, cwd=root)
    done = git("-c", "core.hooksPath=/dev/null", "-c", "user.name=check_ocr_extract", "-c", "user.email=scratch@invalid",
               "-c", "commit.gpgsign=false", "commit", "-q", "-m", message, "--", *rels, cwd=root)
    if done.returncode != 0:
        raise SystemExit(f"error: scratch commit in {root} failed: {first_line(done.stderr or done.stdout)}")
    return git("rev-parse", "HEAD", cwd=root).stdout.strip()


class Bench:
    """A scratch scorecard/ocr-compare plus a fixture tree, and probes that make a test run pass.

    Every refusal case starts from this passing baseline and changes exactly one thing, so the
    line it gets is that cause's own line and not an earlier check's. The bench root is a scratch
    repo whose one commit adds a registry with one current set (run ids shaped like the first
    set's, rules BENCH_RULES); that commit is the bench's A*, so P11b and P21b pass too.
    """

    def __init__(self, scratch: Path, name: str, reproduce_at: str | None = None) -> None:
        import scan_key

        self.root = scratch_dir(scratch, name)
        self.out = self.root / "ocr-compare"
        self.out.mkdir()
        self.current = registry_entry(name, module("ocr_preflight").manifests_commit(), reproduce_at=reproduce_at)
        write_registry(self.out / "evidence-sets.json", [self.current])
        self.guarded = scratch_commit(self.root, "Register the bench's evidence set", "ocr-compare/evidence-sets.json")
        self.fixtures = self.root / "fixtures"
        tree = holdout_copy(self.fixtures, "42")
        scan_key.write_pixel_hashes(tree)
        self.fixture_refs = scan_key.read_pixel_hashes(tree / "scan-pixels.sha256")
        self.fixture_names = holdout_scans()
        rules = SCRIPTS / "ocr_regex.py"
        self.thresholds = {
            "rules_sha256": sha256_file(rules) if rules.is_file() else "missing",
            "psm": {"chosen": 4},
            "pages": {f"42/{k}": v for k, v in self.fixture_refs.items()},
        }
        self.write("thresholds.json", self.thresholds)
        (self.out / "prompts").mkdir()
        (self.out / "prompts" / "vision-system.md").write_text("system\n")
        self.write("prompts/manifest.json", {"files": {"vision-system.md": sha256_file(self.out / "prompts" / "vision-system.md")}})
        self.write("tesseract-image.json", {"image_id": FAKE_IMAGE})
        (self.out / "calls.jsonl").write_text(json.dumps({"purpose": "tuning", "run_id": "fixture-vision-1"}) + "\n")
        (self.out / "timing.jsonl").write_text("")

    def write(self, rel: str, obj: Any) -> None:
        (self.out / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.out / rel).write_text(json.dumps(obj, indent=2) + "\n")

    def hashes(self) -> tuple[str | None, str | None]:
        return sha256_or_none(self.out / "calls.jsonl"), sha256_or_none(self.out / "timing.jsonl")

    @contextlib.contextmanager
    def probes(self, **override: Any) -> Iterator[Any]:
        """ocr_preflight relocated to this bench, with every outside-world probe passing unless overridden."""
        pf = module("ocr_preflight")
        base = {
            "uncommitted": lambda paths: [],
            "compare_rules": lambda scorer: subprocess.CompletedProcess([], 0, BENCH_RULES + "\n", ""),
            "last_commit": lambda paths: COMPARE_COMMIT if "scripts/compare_ocr.py" in paths else self.guarded,
            "on_origin": lambda sha: True,
            "image_id": lambda: FAKE_IMAGE,
        }
        base.update(override)
        with contextlib.ExitStack() as stack:
            stack.enter_context(relocated(self.out))
            for name, value in base.items():
                stack.enter_context(patched(pf, name, value))
            yield pf


def refusal(checks: Checks, bench: Bench, name: str, call: Callable[[], Any], want: str, second: str | None = None, **override: Any) -> None:
    """Assert call() exits 1 with exactly `want` as its first line (and `second` next), touching no row."""
    before = bench.hashes()
    with bench.probes(**override):
        code, msg = exits(call)
    lines = msg.splitlines()
    ok = code == 1 and bool(lines) and lines[0] == want and (second is None or (len(lines) > 1 and lines[1] == second))
    checks.add(name, ok, (lines[0] if lines else f"exit {code}, no message")[:110])
    checks.add(f"{name[:52]} ... ledger, timing unchanged", bench.hashes() == before)


def check_preflight(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """Each preflight cause alone, in-process against a passing baseline (AC-5..AC-8, AC-42)."""
    if not present(SCRIPTS / "ocr_preflight.py"):
        return
    real = (sha256_or_none(OUT / "calls.jsonl"), sha256_or_none(OUT / "timing.jsonl"))
    bench = Bench(scratch, "preflight")
    check_preflight_part1(bench, checks)
    check_preflight_part2(scratch, bench, checks)
    synthetic_registry(scratch, checks)
    checks.add("the repo's own calls.jsonl and timing.jsonl are untouched", (sha256_or_none(OUT / "calls.jsonl"), sha256_or_none(OUT / "timing.jsonl")) == real)


def check_preflight_part1(bench: Bench, checks: Checks) -> None:
    import scan_key

    pf = module("ocr_preflight")
    fx = bench.fixtures
    name0 = bench.fixture_names[0]

    with bench.probes() as p:
        ctx = p.preflight("test", "vision", [], None, "vision-1", False, None)
        checks.add("baseline: a test vision-1 preflight passes over 220 pages", len(ctx.pages) == 220, len(ctx.pages))
        checks.add(
            "baseline: it returns the four stamps",
            {"manifests_commit", "compare_rules_sha256", "compare_rules_commit", "guarded_commit"} <= set(ctx.stamps),
            sorted(ctx.stamps),
        )
        with quiet() as buf:
            ctx = p.preflight("tuning", "vision", [42], fx, "fixture-vision-1", False, None, dry_run=True)
            p.report_ok(ctx)
        checks.add("--dry-run verifies every page's pixels and prints 'preflight ok: <n> pages'", buf.getvalue().strip() == "preflight ok: 22 pages", buf.getvalue().strip())

    holdout = "error: seed 7777 is the opened holdout and is never used here"
    for purpose, rid in (("test", "vision-1"), ("tuning", "fixture-vision-1"), ("smoke", "smoke")):
        refusal(checks, bench, f"P1: seed 7777 refused for --purpose {purpose}", lambda pu=purpose, r=rid: pf.preflight(pu, "vision", [HOLDOUT], fx, r, False, None), holdout)
    refusal(checks, bench, "P2: --purpose test --seed 42", lambda: pf.preflight("test", "vision", [42], None, "vision-1", False, None),
            "error: seed 42 is a fixture seed; --purpose test takes only corpus-ocr seeds")
    refusal(checks, bench, "P3: --purpose tuning --seed 31001", lambda: pf.preflight("tuning", "vision", [31001], fx, "fixture-vision-1", False, None),
            "error: seed 31001 is not a fixture seed; --purpose tuning takes only FIXTURE_SEEDS")

    p20 = (
        ("ocr_model", "test", "vision-1", "--pipeline ocr_model", "ocr-model-1, ocr-model-2"),
        ("vision", "test", "ocr-model-2", "--pipeline vision", "vision-1, vision-2"),
        ("ocr_regex", "test", "ocr-regex-2", "ocr_regex.py", "ocr-regex-1"),
        ("vision", "test", "vision-3", "--pipeline vision", "vision-1, vision-2"),
        ("vision", "tuning", "vision-1", "--pipeline vision", "fixture-vision-<k>"),
        ("vision", "smoke", "fixture-vision-1", "--pipeline vision", "smoke"),
    )
    for pipe, purpose, rid, who, expected in p20:
        seeds = [31001] if purpose == "test" else [42]
        refusal(checks, bench, f"P20: {who} --purpose {purpose} --run-id {rid}",
                lambda pi=pipe, pu=purpose, r=rid, s=seeds: pf.preflight(pu, pi, s, fx, r, False, None),
                f"error: --run-id {rid} is not valid for --purpose {purpose} with {who}; expected {expected}")

    refusal(checks, bench, "P5: an unlisted test seed (31007)", lambda: pf.preflight("test", "vision", [31007], None, "vision-1", False, None),
            "error: seed 31007 is not a test seed in corpus-ocr/MANIFESTS.sha256")

    inside = REPO / "scorecard" / "smoke-runs"
    refusal(checks, bench, "P14: smoke --out inside the repo", lambda: pf.preflight("smoke", "vision", [42], fx, "smoke", False, None, out=inside),
            f"error: smoke outputs go outside the repo; --out {inside} is inside it")
    calls = bench.out / "calls.jsonl"
    saved = calls.read_bytes()
    calls.write_text("".join(json.dumps({"purpose": "smoke", "run_id": "smoke", "seed": 42}) + "\n" for _ in range(10)))
    refusal(checks, bench, "P14: a ledger that already has 10 smoke rows", lambda: pf.preflight("smoke", "vision", [42], fx, "smoke", False, None, out=bench.root / "smoke-runs"),
            "error: smoke calls would exceed 10 (10 already in calls.jsonl)")
    calls.write_bytes(saved)

    runs = bench.root / "runs"
    (runs / "fixture-vision-1").mkdir(parents=True)
    (runs / "fixture-vision-1" / "42.json").write_text("[]\n")
    refusal(checks, bench, "P15: an existing tuning output without --resume", lambda: pf.preflight("tuning", "vision", [42], fx, "fixture-vision-1", False, None, out=runs),
            f"error: {runs / 'fixture-vision-1' / '42.json'} exists; pass --resume to recover an interrupted run (pages already attempted are never redone)")
    with bench.probes() as p:
        code, _ = exits(lambda: p.preflight("tuning", "vision", [42], fx, "fixture-vision-1", True, None, out=runs))
    checks.add("P15: ... and --resume lets the same preflight pass", code is None)
    (bench.out / "runs" / "vision-1").mkdir(parents=True)
    (bench.out / "runs" / "vision-1" / "31001.json").write_text("[]\n")
    with bench.probes() as p:
        target = p.display(p.RUNS / "vision-1" / "31001.json")
    refusal(checks, bench, "P15: an existing test run output without --resume", lambda: pf.preflight("test", "vision", [31001], None, "vision-1", False, None),
            f"error: {target} exists; pass --resume to recover an interrupted run (pages already attempted are never redone)")
    shutil.rmtree(bench.out / "runs")
    (bench.out / "ocr" / "31001").mkdir(parents=True)
    with bench.probes() as p:
        target = p.display(p.OCR_DIR / "31001")
    refusal(checks, bench, "P15: an existing bulk ocr/<seed>/ without --resume", lambda: pf.preflight("test", "tesseract", [31001], None, None, False, "bulk"),
            f"error: {target} exists; pass --resume to recover an interrupted run (pages already attempted are never redone)")
    shutil.rmtree(bench.out / "ocr")

    ref = fx / "42" / "scan-pixels.sha256"
    saved = ref.read_bytes()
    ref.write_text("".join(line + "\n" for line in saved.decode().splitlines() if not line.endswith(f"  {name0}#1")))
    refusal(checks, bench, "P16: the scratch reference lacks a scanned page's line", lambda: pf.preflight("tuning", "vision", [42], fx, "fixture-vision-1", False, None),
            f"error: no pixel reference for 42/{name0}#1 in {ref}")
    ref.write_bytes(saved)
    pages = dict(bench.thresholds["pages"])
    del pages[f"42/{name0}#1"]
    bench.write("thresholds.json", {**bench.thresholds, "pages": pages})
    with bench.probes() as p:
        where = p.display(p.THRESHOLDS)
    refusal(checks, bench, "P16: thresholds.json pages lacks a scanned page's line", lambda: pf.preflight("smoke", "vision", [42], fx, "smoke", False, None, out=bench.root / "smoke-runs"),
            f"error: no pixel reference for 42/{name0}#1 in {where}")
    pages[f"42/{name0}#1"] = "f" * 64
    bench.write("thresholds.json", {**bench.thresholds, "pages": pages})
    refusal(checks, bench, "P17 (AC-5): a thresholds.json pages mismatch under --dry-run", lambda: pf.preflight("tuning", "vision", [42], fx, "fixture-vision-1", False, None, dry_run=True),
            f"error: 42/{name0}#1 pixels {bench.fixture_refs[name0 + '#1']} != thresholds.json pages {'f' * 64}")
    bench.write("thresholds.json", bench.thresholds)
    scan = fx / "42" / "inbox" / name0
    saved = scan.read_bytes()
    shutil.copy2(fx / "42" / "inbox" / bench.fixture_names[1], scan)
    swapped = scan_key.pixel_sha256(scan_key.scan_pixels(scan))
    refusal(checks, bench, "P17 (AC-5): a swapped scan under --dry-run", lambda: pf.preflight("tuning", "vision", [42], fx, "fixture-vision-1", False, None, dry_run=True),
            f"error: 42/inbox/{name0} pixels sha256 {swapped} != scan-pixels.sha256 {bench.fixture_refs[name0 + '#1']}")
    scan.write_bytes(saved)

    refusal(checks, bench, "P22: --mode timed --purpose tuning", lambda: pf.preflight("tuning", "tesseract", [42], fx, None, False, "timed"),
            "error: the timed pass runs once, for --purpose test only; --purpose tuning writes no timing.jsonl")
    (bench.out / "timing.jsonl").write_text(json.dumps({"kind": "gate", "poll_s": 60}) + "\n")
    refusal(checks, bench, "P22: --mode timed with a gate row already in timing.jsonl", lambda: pf.preflight("test", "tesseract", [], None, None, False, "timed"),
            "error: the timed pass runs once, for --purpose test only; timing.jsonl already has a gate row")
    (bench.out / "timing.jsonl").write_text("")


def synthesise_ocr(ocr_dir: Path, seed: int, refs: dict[str, str], image: str, psm: int) -> list[Path]:
    """One minimal OCR file per scanned page, made from the reference, the image record and the PSM."""
    out = []
    for key, digest in sorted(refs.items()):
        name = key.rpartition("#")[0]
        path = ocr_dir / str(seed) / f"{Path(name).stem}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"seed": seed, "source_file": name, "page": 1, "page_sha256": digest, "image_id": image, "psm": psm,
                                    "oem": 1, "dpi": 200, "text": "", "lines": [], "words": []}) + "\n")
        out.append(path)
    return out


def check_preflight_part2(scratch: Path, bench: Bench, checks: Checks) -> None:
    import scan_key

    pf = module("ocr_preflight")
    vision1 = lambda: pf.preflight("test", "vision", [], None, "vision-1", False, None)  # noqa: E731

    # P4: a one-byte manifest edit, in a scratch copy of corpus-ocr.
    copy = bench.root / "corpus-ocr"
    shutil.copytree(OCR_ROOT, copy)
    target = copy / "31004" / "manifest.json"
    recorded = sha256_file(target)
    raw = bytearray(target.read_bytes())
    raw[-2] = ord(" ") if raw[-2] != ord(" ") else ord("\t")
    target.write_bytes(bytes(raw))
    refusal(checks, bench, "P4: a one-byte manifest edit", lambda: pf.preflight("test", "vision", [], copy, "vision-1", False, None),
            "error: corpus-ocr does not match corpus-ocr/MANIFESTS.sha256",
            second=f"  31004/manifest.json: sha256 {sha256_file(target)} != recorded {recorded}")

    # P6: one case per guarded path.
    for path in GUARDED:
        refusal(checks, bench, f"P6: {path} uncommitted", vision1,
                f"error: {path} is not committed (untracked or differs from HEAD); commit A must hold it before a test run",
                uncommitted=lambda paths, p=path: [p] if p in paths else [])

    # P7, P8.
    rules = SCRIPTS / "ocr_regex.py"
    actual = sha256_file(rules) if rules.is_file() else "missing"
    bench.write("thresholds.json", {**bench.thresholds, "rules_sha256": "0" * 64})
    refusal(checks, bench, "P7: rules_sha256 differs from scripts/ocr_regex.py", vision1,
            f"error: scripts/ocr_regex.py sha256 {actual} != thresholds.json rules_sha256 {'0' * 64}")
    bench.write("thresholds.json", bench.thresholds)
    prompt = bench.out / "prompts" / "vision-system.md"
    want = sha256_file(prompt)
    prompt.write_text("system, edited\n")
    refusal(checks, bench, "P8: a prompt file differs from prompts/manifest.json", vision1,
            f"error: prompts/vision-system.md sha256 {sha256_file(prompt)} != prompts/manifest.json {want}")
    prompt.write_text("system\n")

    # P9..P13, P21: the provenance stamps.
    def raise_exit() -> str:
        raise SystemExit("error: no commit in HEAD's history touches corpus-ocr/")

    refusal(checks, bench, "P9: manifests_commit made to fail", vision1,
            "error: cannot compute scan_key.manifests_commit(): error: no commit in HEAD's history touches corpus-ocr/", manifests_commit=raise_exit)
    refusal(checks, bench, "P9: manifests_commit returning empty", vision1,
            "error: cannot compute scan_key.manifests_commit(): it returned an empty string", manifests_commit=lambda: "")
    refusal(checks, bench, "P10: an uncommitted compare_ocr.py", vision1, "error: scripts/compare_ocr.py has uncommitted changes",
            uncommitted=lambda paths: ["scripts/compare_ocr.py"] if "scripts/compare_ocr.py" in paths else [])
    refusal(checks, bench, "P11: --print-rules-sha256 exits 1", vision1, "error: scripts/compare_ocr.py --print-rules-sha256 failed: exit 1: boom",
            compare_rules=lambda scorer: subprocess.CompletedProcess([], 1, "", "boom\n"))
    refusal(checks, bench, "P11: --print-rules-sha256 prints no sha256", vision1,
            "error: scripts/compare_ocr.py --print-rules-sha256 failed: printed 'rules', not 64 hex characters",
            compare_rules=lambda scorer: subprocess.CompletedProcess([], 0, "rules\n", ""))
    refusal(checks, bench, "P12: the last compare_ocr.py commit is not on origin", vision1,
            f"error: commit {COMPARE_COMMIT} (last to touch scripts/compare_ocr.py) is not on any origin branch; push it first",
            on_origin=lambda sha: sha != COMPARE_COMMIT)
    refusal(checks, bench, "P21: A* (last guarded commit) is not on origin", vision1,
            f"error: commit {bench.guarded} (last to touch a pre-registered path) is not on any origin branch; push it first",
            on_origin=lambda sha: sha != bench.guarded)
    other = "sha256:" + "b" * 64
    bulk = lambda: pf.preflight("test", "tesseract", [], None, None, False, "bulk")  # noqa: E731
    refusal(checks, bench, "P13: a changed image ID", bulk, f"error: {IMAGE_TAG} is {other}, tesseract-image.json records {FAKE_IMAGE}", image_id=lambda: other)
    refusal(checks, bench, "P13: no image", bulk, f"error: {IMAGE_TAG} is missing, tesseract-image.json records {FAKE_IMAGE}", image_id=lambda: None)

    def timeout() -> str:
        raise subprocess.TimeoutExpired(["docker", "image", "inspect"], 30)

    refusal(checks, bench, "P13: docker image inspect timing out", bulk,
            f"error: {IMAGE_TAG} is missing (docker image inspect timed out after 30 s), tesseract-image.json records {FAKE_IMAGE}", image_id=timeout)
    seen: list[tuple[list[str], dict]] = []

    def record(argv: list[str], **kw: Any) -> subprocess.CompletedProcess:
        seen.append((argv, kw))
        return subprocess.CompletedProcess(argv, 1, "", "Error: No such image\n")

    with patched(pf.subprocess, "run", record):
        found = pf.image_id()
    checks.add(
        "P13: the real inspect call is 'docker image inspect' on the tag with timeout=30",
        found is None and len(seen) == 1 and seen[0][0][:3] == ["docker", "image", "inspect"] and seen[0][0][-1] == IMAGE_TAG and seen[0][1].get("timeout") == 30,
        [(a, k.get("timeout")) for a, k in seen],
    )
    def no_docker() -> str:
        raise RuntimeError("docker asked")

    with bench.probes(image_id=no_docker) as p:
        code, msg = exits(vision1)
    checks.add("P13: a vision preflight never asks docker", code is None, msg[:80])

    # P19, P18: run order.
    calls = bench.out / "calls.jsonl"
    saved = calls.read_bytes()
    calls.write_bytes(saved + (json.dumps({"purpose": "test", "run_id": "vision-2", "seed": 31001}) + "\n").encode())
    for resume in (False, True):
        refusal(checks, bench, f"P19: vision-1 once vision-2 has test rows (resume={resume})",
                lambda r=resume: pf.preflight("test", "vision", [], None, "vision-1", r, None),
                "error: run vision-1 refused: calls.jsonl already has purpose:test rows for vision-2; run 1 must finish before run 2 starts")
    calls.write_bytes(saved)
    calls.write_bytes(saved + (json.dumps({"purpose": "test", "run_id": "ocr-model-2", "seed": 31001}) + "\n").encode())
    refusal(checks, bench, "P19: ocr-model-1 once ocr-model-2 has test rows",
            lambda: pf.preflight("test", "ocr_model", [], None, "ocr-model-1", False, None),
            "error: run ocr-model-1 refused: calls.jsonl already has purpose:test rows for ocr-model-2; run 1 must finish before run 2 starts")
    calls.write_bytes(saved)

    vision2 = lambda: pf.preflight("test", "vision", [], None, "vision-2", False, None)  # noqa: E731
    refusal(checks, bench, "P18: vision-1 has no run.json", vision2,
            "error: run vision-2 refused: vision-1 is not finished (runs/vision-1/run.json has no finished_at); finish or resume vision-1 first")
    bench.write("runs/vision-1/run.json", {"run_id": "vision-1", "started_at": "2026-12-08T00:00:00.000Z"})
    refusal(checks, bench, "P18: vision-1's run.json lacks finished_at", vision2,
            "error: run vision-2 refused: vision-1 is not finished (runs/vision-1/run.json has no finished_at); finish or resume vision-1 first")
    bench.write("runs/vision-1/run.json", {"run_id": "vision-1", "finished_at": "2026-12-08T01:00:00.000Z"})
    manifests = scan_key.load_test_manifests()
    for seed, manifest in manifests.items():
        names = [e["source_file"] for e in scan_key.scan_only(manifest)]
        bench.write(f"runs/vision-1/{seed}.json", [{"source_file": n} for n in names[:-1]])
        bench.write(f"runs/vision-1/{seed}.failures.json", [{"source_file": names[-1], "kind": "api_error"}])
    with bench.probes() as p:
        code, msg = exits(vision2)
    checks.add("P18: vision-2 passes once vision-1 covers all 220 pages exactly once", code is None, msg[:100])
    (bench.out / "runs" / "vision-1" / "31004.json").unlink()
    (bench.out / "runs" / "vision-1" / "31004.failures.json").unlink()
    refusal(checks, bench, "P18: vision-1's records plus failures cover fewer than 220", vision2,
            "error: run vision-2 refused: vision-1 is not finished (records plus failures cover 198 of 220 pages); finish or resume vision-1 first")
    refusal(checks, bench, "P18: ocr-model-1 has no run.json", lambda: pf.preflight("test", "ocr_model", [], None, "ocr-model-2", False, None),
            "error: run ocr-model-2 refused: ocr-model-1 is not finished (runs/ocr-model-1/run.json has no finished_at); finish or resume ocr-model-1 first")
    shutil.rmtree(bench.out / "runs")

    # P23: five details, for --pipeline ocr_model and ocr_regex.py, over 22 synthesised files.
    refs = scan_key.read_pixel_hashes(OCR_ROOT / "31001" / "scan-pixels.sha256")
    files = synthesise_ocr(bench.out / "ocr", 31001, refs, FAKE_IMAGE, 4)
    checks.add("P23: 22 OCR files synthesised for seed 31001", len(files) == 22, len(files))
    for pipe, rid in (("ocr_model", "ocr-model-1"), ("ocr_regex", "ocr-regex-1")):
        call = lambda pi=pipe, r=rid: pf.preflight("test", pi, [31001], None, r, False, None)  # noqa: E731
        with bench.probes() as p:
            code, msg = exits(call)
        checks.add(f"P23 baseline: {pipe} passes with all 22 OCR files usable", code is None, msg[:100])
        victim = files[3]
        name = json.loads(victim.read_text())["source_file"]
        saved = victim.read_bytes()
        with bench.probes() as p:
            shown = p.display(victim)
        head = f"error: no usable OCR for 31001/{name}#1: {shown} "
        cases = (
            ("one file removed", None, "is missing"),
            ("one file not JSON", b"{not json\n", "is not valid JSON"),
            ("one page_sha256 altered", {"page_sha256": "0" * 64}, f"page_sha256 {'0' * 64} != reference {refs[name + '#1']}"),
            ("one image_id altered", {"image_id": "sha256:" + "9" * 64}, f"image_id sha256:{'9' * 64} != tesseract-image.json {FAKE_IMAGE}"),
            ("one psm unequal to psm.chosen", {"psm": 6}, "psm 6 != thresholds.json psm.chosen 4"),
        )
        for label, change, detail in cases:
            if change is None:
                victim.unlink()
            elif isinstance(change, bytes):
                victim.write_bytes(change)
            else:
                victim.write_text(json.dumps({**json.loads(saved), **change}) + "\n")
            refusal(checks, bench, f"P23 ({pipe}): {label}", call, head + detail)
            victim.write_bytes(saved)
    shutil.rmtree(bench.out / "ocr")
    fx = bench.fixtures
    for pipe, rid in (("ocr_model", "fixture-ocr-model-1"), ("ocr_regex", "fixture-ocr-regex-1")):
        with bench.probes() as p:
            dry = exits(lambda pi=pipe, r=rid: p.preflight("tuning", pi, [42], fx, r, False, None, dry_run=True))
            real = exits(lambda pi=pipe, r=rid: p.preflight("tuning", pi, [42], fx, r, False, None))
        checks.add(
            f"P23 ({pipe}): skipped under --dry-run, applied without it (no OCR files present)",
            dry[0] is None and real[0] == 1 and real[1].endswith("is missing"),
            f"dry {dry[0]}, real {real[1][:60]}",
        )


def synthetic_registry(scratch: Path, checks: Checks) -> None:
    """AC-4's load() refusals and AC-14's preflight cases, on scratch registries committed in scratch repos.

    The one place a set id or a later set's run ids are written out (AC-5); everything else reads
    them from the registry. Each preflight case is a --dry-run against a bench whose registry has
    retired its first set and appended a gt2-like current one, as R2 will.
    """
    pf = module("ocr_preflight")

    def repo(name: str) -> tuple[Path, Path, str]:
        """A scratch repo with a corpus-ocr commit (its manifests_commit()), and where its registry goes."""
        root = scratch_dir(scratch, f"registry-{name}")
        (root / "corpus-ocr").mkdir()
        (root / "corpus-ocr" / "MANIFESTS.sha256").write_text(f"# {name}\n")
        return root, root / REGISTRY_REL, scratch_commit(root, "Add corpus-ocr", "corpus-ocr/MANIFESTS.sha256")

    def commit(root: Path, sets: list[dict[str, Any]], message: str = "Register") -> str:
        write_registry(root / REGISTRY_REL, sets)
        return scratch_commit(root, message, REGISTRY_REL)

    def refuses(label: str, path: Path, rule: int, needle: str) -> None:
        with patched(evidence_sets, "REGISTRY", path):
            code, msg = exits(evidence_sets.load)
        line = first_line(msg)
        checks.add(f"AC-4: load() refuses {label} with its rule {rule} line",
                   code == 1 and line.startswith(f"error: {REGISTRY_REL}: rule {rule}: ") and needle in line, line[:110] or f"exit {code}")

    # AC-4: the seven refusals, then a legal append.
    root, path, e = repo("canonical")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schema": REGISTRY_SCHEMA, "sets": [registry_entry("first", e)]}) + "\n")
    scratch_commit(root, "Register", REGISTRY_REL)
    refuses("a non-canonical file", path, 1, "not canonical")
    root, path, e = repo("unknown-key")
    commit(root, [registry_entry("first", e, extra=1)])
    refuses("an unknown key", path, 1, "unknown key 'extra'")
    root, path, e = repo("duplicate")
    commit(root, [registry_entry("first", e, reproduce_at=e), registry_entry("gt2", e)])
    refuses("a duplicate run id", path, 2, "run id vision-1 is in evidence set first and in evidence set gt2")
    root, path, e = repo("two-current")
    commit(root, [registry_entry("first", e), registry_entry("gt2", e, "gt2-")])
    refuses("two current sets", path, 4, "2 sets are current")
    root, path, e = repo("other-key")
    commit(root, [registry_entry("gt2", "1" * 40, "gt2-")])
    refuses("a current set whose manifests_commit is not manifests_commit()", path, 4, f"records manifests_commit {'1' * 40}, but manifests_commit() is {e}")
    root, path, e = repo("named")
    first = commit(root, [registry_entry("first", e)])
    (root / "later.txt").write_text("a commit after the registry\n")
    r2 = scratch_commit(root, "Later", "later.txt")
    commit(root, [registry_entry("first", e, reproduce_at=r2), registry_entry("gt2", e, "gt2-", prereg_commit=r2)], "Register gt2")
    refuses("a new entry naming a commit after the registry's first", path, 3, f"names prereg_commit {r2}, which is not a strict ancestor of commit {first}")
    root, path, e = repo("edited")
    commit(root, [registry_entry("first", e)])
    edited = commit(root, [registry_entry("first", e, rules_sha256="f" * 64)], "Edit")
    refuses("a committed entry edited later", path, 5, f"commit {edited} changes committed evidence set first (rules_sha256)")
    root, path, e = repo("append")
    commit(root, [registry_entry("first", e)])
    added = commit(root, [registry_entry("first", e, reproduce_at=e), registry_entry("gt2", e, "gt2-")], "Register gt2")
    with patched(evidence_sets, "REGISTRY", path):
        code, msg = exits(evidence_sets.load)
        live = evidence_sets.current() if code is None else None
        derived = (evidence_sets.prereg_commit(live), evidence_sets.guarded_commit(live)) if live else None
    checks.add("AC-4: reproduce_at null -> sha in the commit appending gt2 loads; gt2 is current, its commits derived as that commit",
               code is None and bool(live) and live["id"] == "gt2" and derived == (added, added), first_line(msg)[:110] or derived)

    # AC-14: the preflight with gt2 current, and with no current set.
    bench = Bench(scratch, "registry-gt2")
    mc, first = bench.current["manifests_commit"], bench.guarded
    gt2 = registry_entry("gt2", mc, "gt2-")
    write_registry(bench.out / "evidence-sets.json", [{**bench.current, "reproduce_at": first}, gt2])
    bench.guarded = scratch_commit(bench.root, "Register gt2", "ocr-compare/evidence-sets.json")
    none = Bench(scratch, "registry-none", reproduce_at=COMPARE_COMMIT)

    def dry(pipeline: str, run_id: str | None, mode: str | None = None) -> Callable[[], Any]:
        return lambda: pf.preflight("test", pipeline, [31001], None, run_id, False, mode, dry_run=True)

    def cases() -> None:
        got: dict[str, Any] = {}

        def baseline() -> None:
            with quiet() as buf:
                got["ctx"] = pf.preflight("test", "vision", [31001], None, "gt2-vision-1", False, None, dry_run=True)
                pf.report_ok(got["ctx"])
            got["out"] = buf.getvalue().strip()

        with bench.probes():
            code, msg = exits(baseline)
        stamps = got["ctx"].stamps if "ctx" in got else {}
        checks.add("AC-14 baseline: with gt2 current, a gt2-vision-1 test --dry-run passes, stamped with gt2's rules and A*",
                   code is None and got.get("out") == "preflight ok: 22 pages" and stamps.get("compare_rules_sha256") == BENCH_RULES
                   and stamps.get("guarded_commit") == bench.guarded, first_line(msg)[:110] or got.get("out"))

        who = {"vision": "--pipeline vision", "ocr_model": "--pipeline ocr_model", "ocr_regex": "ocr_regex.py"}
        for pipeline, rid in zip(who, (ids[0] for ids in bench.current["run_ids"].values())):
            refusal(checks, bench, f"AC-14 P20: {rid} with gt2 current", dry(pipeline, rid),
                    f"error: --run-id {rid} is not valid for --purpose test with {who[pipeline]}; expected {', '.join(gt2['run_ids'][pipeline])}")
        refusal(checks, bench, "AC-14 P11b: the scorer prints a rules sha256 gt2 did not register", dry("vision", "gt2-vision-1"),
                f"error: scripts/compare_ocr.py --print-rules-sha256 printed {'f' * 64}, but evidence set gt2 records {BENCH_RULES}",
                compare_rules=lambda scorer: subprocess.CompletedProcess([], 0, "f" * 64 + "\n", ""))
        refusal(checks, bench, "AC-14 P21: the registry commit (A*) is not pushed", dry("vision", "gt2-vision-1"),
                f"error: commit {bench.guarded} (last to touch a pre-registered path) is not on any origin branch; push it first",
                on_origin=lambda sha: sha != bench.guarded)
        refusal(checks, bench, "AC-14 P21b: A* is not gt2's guarded_commit", dry("vision", "gt2-vision-1"),
                f"error: A* {first} is not evidence set gt2's guarded_commit {bench.guarded}",
                last_commit=lambda paths: COMPARE_COMMIT if "scripts/compare_ocr.py" in paths else first)

        calls = bench.out / "calls.jsonl"
        saved = calls.read_bytes()
        calls.write_bytes(saved + (json.dumps({"purpose": "test", "run_id": "gt2-vision-2", "seed": 31001}) + "\n").encode())
        refusal(checks, bench, "AC-14 P19: gt2-vision-1 once gt2-vision-2 has test rows", dry("vision", "gt2-vision-1"),
                "error: run gt2-vision-1 refused: calls.jsonl already has purpose:test rows for gt2-vision-2; run 1 must finish before run 2 starts")
        calls.write_bytes(saved)
        bench.write("runs/ocr-model-1/run.json", {"run_id": "ocr-model-1", "finished_at": "2026-12-08T01:00:00.000Z"})
        refusal(checks, bench, "AC-14 P18: gt2-ocr-model-2 before gt2-ocr-model-1 finished (the first set's run does not count)",
                dry("ocr_model", "gt2-ocr-model-2"),
                "error: run gt2-ocr-model-2 refused: gt2-ocr-model-1 is not finished (runs/gt2-ocr-model-1/run.json has no finished_at); finish or resume gt2-ocr-model-1 first")
        shutil.rmtree(bench.out / "runs")
        (bench.out / "timing.jsonl").write_text(json.dumps({"kind": "gate", "poll_s": 60}) + "\n")
        refusal(checks, bench, "AC-14 P22: a timed pass with a gate row already in timing.jsonl", dry("tesseract", None, "timed"),
                "error: the timed pass runs once, for --purpose test only; timing.jsonl already has a gate row")
        (bench.out / "timing.jsonl").write_text("")

        # An uncommitted gt3 entry naming R2, with gt2 retired: P6; committed but not pushed: load()'s rule 3, raised at P24.
        gt3 = registry_entry("gt3", mc, "gt3-", prereg_commit=bench.guarded)
        write_registry(bench.out / "evidence-sets.json", [{**bench.current, "reproduce_at": first}, {**gt2, "reproduce_at": bench.guarded}, gt3])

        def scratch_uncommitted(paths: Any) -> list[str]:
            dirty = git("status", "--porcelain", "--", "ocr-compare/evidence-sets.json", cwd=bench.root).stdout.strip()
            return [REGISTRY_REL] if REGISTRY_REL in paths and dirty else []

        refusal(checks, bench, "AC-14 P6: an uncommitted registry (a gt3 entry naming R2)", dry("vision", "gt3-vision-1"),
                f"error: {REGISTRY_REL} is not committed (untracked or differs from HEAD); commit A must hold it before a test run",
                uncommitted=scratch_uncommitted)
        scratch_commit(bench.root, "Register gt3", "ocr-compare/evidence-sets.json")
        refusal(checks, bench, "AC-14 P24: the gt3 entry committed, not pushed, raises load()'s rule 3", dry("vision", "gt3-vision-1"),
                f"error: {REGISTRY_REL}: rule 3: evidence set gt3 names prereg_commit {bench.guarded}, which is not a strict ancestor of "
                f"commit {first}, the first to add the registry; only sets that predate the registry may name commits")
        git("reset", "-q", "--hard", bench.guarded, cwd=bench.root)

        refusal(checks, none, "AC-14 P24: tesseract_ocr.py --mode bulk --purpose test with no current set", dry("tesseract", None, "bulk"),
                f"error: no evidence set in {REGISTRY_REL} is current for manifests_commit {mc}; register one before a test run")
        refusal(checks, none, "AC-14 P20: a model-pipeline test run with no current set", dry("vision", "vision-1"),
                "error: --run-id vision-1 is not valid for --purpose test with --pipeline vision; expected no run id")

    made: list[Any] = []
    with patched(module("vision_extract"), "make_client", lambda *a, **k: made.append(a)):
        cases()
    checks.add("AC-14: no preflight case constructed a model client", not made, len(made))


OCR_PAGE_SH = """#!/bin/sh
# Runs the pinned command on the verified PNG from stdin. No preprocessing, no config variables, no word lists.
set -eu
start=$(date +%s%N)
tesseract stdin stdout --dpi 200 --oem 1 --psm "$PSM" -l eng tsv
end=$(date +%s%N)
echo "DOCMESS_ENGINE_WALL_NS=$((end - start))" >&2
echo "DOCMESS_CPU_USEC=$(awk '/^usage_usec/ {print $2}' /sys/fs/cgroup/cpu.stat)" >&2
"""
DOCKERFILE_LINES = (
    "FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0",
    "ENV OMP_THREAD_LIMIT=1",
    'ENTRYPOINT ["/usr/local/bin/ocr-page"]',
)
CANNED_TSV = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    "1\t1\t0\t0\t0\t0\t0\t0\t1654\t2339\t-1\t\n"
    "5\t1\t1\t1\t1\t1\t210\t340\t120\t30\t96.5\tInvoice\n"
    "5\t1\t1\t1\t1\t2\t340\t342\t130\t30\t95.1\tnumber\n"
    "5\t1\t1\t1\t1\t3\t1180\t338\t300\t30\t91.0\tINV-2026-1500\n"
    "5\t1\t2\t1\t1\t1\t210\t402\t160\t30\t88.25\tBILL\n"
    "5\t1\t2\t1\t1\t2\t380\t402\t60\t30\t87.0\tTO\n"
)
OCR_KEYS = {"ts", "seed", "source_file", "page", "page_sha256", "tesseract_version", "image_id", "psm", "oem", "dpi", "attempts",
            "tsv_sha256", "wall_s", "engine_wall_s", "cpu_s", "load1", "text", "lines", "words"}
TIMING_ROW_KEYS = {"kind", "ts", "pass", "run_id", "stage", "seed", "source_file", "page_sha256", "wall_s", "load1", "other_jobs", "retried", "retry_count"}
IMAGE_KEYS = {"tag", "image_id", "base", "tesseract_version", "packages", "input_mode", "cpu_source", "ocr_page_sh_sha256", "oem", "lang", "dpi", "determinism", "recorded_at"}


def docker_lists(path: Path) -> list[list[Any]]:
    """Every list literal in path that starts with the string "docker", as values or names."""
    import ast

    out = []
    for node in ast.walk(ast.parse(Path(path).read_text())):
        if isinstance(node, ast.List) and node.elts and isinstance(node.elts[0], ast.Constant) and node.elts[0].value == "docker":
            out.append([e.value if isinstance(e, ast.Constant) else ast.unparse(e) for e in node.elts])
    return out


def fake_docker(bindir: Path, log: Path, run_body: str, kill_body: str, extra: str = "") -> None:
    """A docker on PATH that logs its argv and does run_body / kill_body by subcommand."""
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / "docker").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        'name=""; prev=""\n'
        'for a in "$@"; do [ "$prev" = "--name" ] && name="$a"; prev="$a"; done\n'
        'case "$1" in\n'
        f"  run) {run_body} ;;\n"
        f"  kill) {kill_body} ;;\n"
        f"{extra}"
        "esac\n"
        "exit 99\n"
    )
    (bindir / "docker").chmod(0o755)


@contextlib.contextmanager
def on_path(bindir: Path) -> Iterator[None]:
    old = os.environ.get("PATH", "")
    os.environ["PATH"] = f"{bindir}:{old}"
    try:
        yield
    finally:
        os.environ["PATH"] = old


def check_tesseract(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-13, AC-14, AC-16, AC-45 (T12); AC-15, AC-17, AC-18, AC-19 and the modes (T13)."""
    if not present(SCRIPTS / "tesseract_ocr.py"):
        return
    to = module("tesseract_ocr")
    work = scratch_dir(scratch, "tesseract")

    # AC-13
    dockerfile = REPO / "docker" / "tesseract" / "Dockerfile"
    text = dockerfile.read_text()
    lines = text.splitlines()
    checks.add("AC-13: the Dockerfile has the digest-pinned FROM, OMP_THREAD_LIMIT=1 and the entrypoint", all(x in lines for x in DOCKERFILE_LINES))
    checks.add("AC-13: the Dockerfile pins tesseract-ocr=5.5.0-1+b1 tesseract-ocr-eng=1:4.1.0-2", "tesseract-ocr=5.5.0-1+b1 tesseract-ocr-eng=1:4.1.0-2" in text)
    checks.add("AC-13: the Dockerfile opens with the decision comment", lines[0].startswith("# Why this exists, and why in Docker") and all(t in text for t in ("Tesseract", "requirements.txt", "Azure", "Gate 1", "2026-12-07")))

    # AC-14
    sh = (REPO / "docker" / "tesseract" / "ocr-page.sh").read_bytes()
    image_json = OUT / "tesseract-image.json"
    fallback = image_json.is_file() and json.loads(image_json.read_text()).get("input_mode", "stdin") != "stdin"
    checks.add("AC-14: ocr-page.sh is byte-equal to the spec text", sh == OCR_PAGE_SH.encode() or fallback, hashlib.sha256(sh).hexdigest()[:16])
    forbidden = [t for t in ("--user-words", "--user-patterns", "tessedit", "convert", "mogrify", "magick") if t in sh.decode()]
    forbidden += ["-c"] if re.search(r"(^|\s)-c(\s|$)", sh.decode()) else []
    checks.add("AC-14: ocr-page.sh has no -c, word list, tessedit or image-processing command, comments included", not forbidden, forbidden)
    if present(image_json):
        recorded = json.loads(image_json.read_text()).get("ocr_page_sh_sha256")
        checks.add("AC-14: ocr-page.sh sha256 equals tesseract-image.json ocr_page_sh_sha256", recorded == hashlib.sha256(sh).hexdigest(), recorded)
    page_ops = ("resize", "rotate", "crop", "filter", "point", "transform", "thumbnail", "quantize", "convert", "reduce", "transpose", "paste", "putpixel", "save")
    found = []
    for name in NEW_SCRIPTS:
        if (SCRIPTS / name).is_file():
            found += [(name, fn, op) for op in page_ops for fn in calls_in(SCRIPTS / name, op)]
    allowed = {("page_pixels.py", "png_bytes", "save"), ("page_pixels.py", "render_page", "convert")}
    checks.add("AC-14: no PIL page operation in the new scripts but png_bytes' save (and the provenance render's L mode)", set(found) <= allowed, sorted(set(found) - allowed))
    imports = [n for n in NEW_SCRIPTS if (SCRIPTS / n).is_file() and re.search(r"ImageOps|ImageFilter|ImageEnhance|ImageDraw", (SCRIPTS / n).read_text())]
    checks.add("AC-14: no new script imports ImageOps, ImageFilter, ImageEnhance or ImageDraw", not imports, imports)

    # AC-16
    name = "docmess-tess-bulk-31001-scan_20260814_119189-a1"
    want = ["docker", "run", "--rm", "-i", "--network", "none", "--cpus=2", "-e", "OMP_THREAD_LIMIT=1", "-e", "PSM=4", "--name", name, IMAGE_TAG]
    checks.add("AC-16: docker_argv is exactly the spec's command line", to.docker_argv(name, 4) == want, " ".join(to.docker_argv(name, 4))[:110])
    checks.add("AC-16: container names are docmess-tess-<pass>-<seed>-<stem>-a<k>", to.container_name("timed", 31001, "scan_20260814_119189.pdf", 3) == "docmess-tess-timed-31001-scan_20260814_119189-a3")
    subs: list[tuple[str, str]] = []
    for script_name in NEW_SCRIPTS:
        if (SCRIPTS / script_name).is_file():
            for lst in docker_lists(SCRIPTS / script_name):
                sub = lst[1] if len(lst) > 1 else ""
                sub = f"{sub} {lst[2]}" if sub == "image" and len(lst) > 2 else sub
                subs.append((script_name, sub))
                if sub == "kill":
                    checks.add(f"AC-16: {script_name}'s docker kill takes only the attempt's own name", lst[2:] == ["name"], lst)
                if sub == "image inspect":
                    checks.add(f"AC-16: {script_name}'s docker image inspect is on the image tag", lst[-1] in ("IMAGE_TAG", "pf.IMAGE_TAG"), lst)
    checks.add("AC-16: the new scripts invoke no docker subcommand but build, image inspect, run and kill",
               {s for _, s in subs} <= {"build", "image inspect", "run", "kill"}, sorted({s for _, s in subs}))

    # AC-45: hangs on attempts 1 and 2, success on 3.
    from PIL import Image

    pp = module("page_pixels")
    png = pp.png_bytes(Image.new("L", (40, 20), 255))
    tsv = work / "canned.tsv"
    tsv.write_text(CANNED_TSV)
    log = work / "docker-1.log"
    fake_docker(
        work / "bin1",
        log,
        run_body=f'case "$name" in *-a1|*-a2) exec sleep 5 ;; esac; cat > /dev/null; cat "{tsv}"; '
        'echo DOCMESS_ENGINE_WALL_NS=1500000000 >&2; echo DOCMESS_CPU_USEC=1400000 >&2; exit 0',
        kill_body="exit 0",
    )
    waits: list[float] = []
    with on_path(work / "bin1"):
        page = to.run_page(png, 31001, "scan_20260814_119189.pdf", 4, "timed", timeout=2, sleep=waits.append)
    got = log.read_text().splitlines()
    base = "docmess-tess-timed-31001-scan_20260814_119189-a"
    expect = [" ".join(to.docker_argv(base + "1", 4)[1:]), f"kill {base}1", " ".join(to.docker_argv(base + "2", 4)[1:]), f"kill {base}2", " ".join(to.docker_argv(base + "3", 4)[1:])]
    checks.add("AC-45: attempts are named -a1, -a2, -a3, with docker kill only on -a1 and -a2", got == expect, [g.split()[-1] if g.startswith("kill") else g.split()[-2] for g in got])
    checks.add("AC-45: the backoff waits are 5 s and 10 s", waits == [5, 10], waits)
    with relocated(work / "out1"):
        record = to.ocr_record(page, 31001, "scan_20260814_119189.pdf", "0" * 64, 4)
        row = to.timed_row(page, 31001, "scan_20260814_119189.pdf", "0" * 64, record["tsv_sha256"])
    checks.add("AC-45: the page is written with attempts: 3", record["attempts"] == 3, record["attempts"])
    checks.add("AC-45: its timed row has retried: true and retry_count: 2", row["retried"] is True and row["retry_count"] == 2, (row["retried"], row["retry_count"]))
    checks.add("AC-45: the engine wall and container CPU come from the successful attempt", record["engine_wall_s"] == 1.5 and record["cpu_s"] == 1.4, (record["engine_wall_s"], record["cpu_s"]))

    # AC-45: run and kill both always hang.
    log = work / "docker-2.log"
    fake_docker(work / "bin2", log, run_body="exec sleep 5", kill_body="exec sleep 5")
    waits = []
    err = io.StringIO()
    with on_path(work / "bin2"), contextlib.redirect_stderr(err):
        code, _ = exits(lambda: to.run_page(png, 31001, "scan_20260814_119189.pdf", 4, "bulk", timeout=2, kill_timeout=1, sleep=waits.append))
    got = log.read_text().splitlines()
    base = "docmess-tess-bulk-31001-scan_20260814_119189-a"
    expect = [x for k in range(1, 5) for x in (" ".join(to.docker_argv(f"{base}{k}", 4)[1:]), f"kill {base}{k}")]
    checks.add("AC-45: four run and four kill lines, each kill on its own -a<k>, nothing else", got == expect, f"{len(got)} lines")
    line = first_line(err.getvalue())
    checks.add(
        "AC-45: each kill times out and counts toward its attempt; S4 line and exit 3",
        code == 3 and line.startswith("error: docker run for 31001/scan_20260814_119189.pdf failed 4 times (attempt 4 timed out after 2 s; docker kill timed out after 1 s); stopping"),
        f"exit {code}: {line[:90]}",
    )
    checks.add("AC-45: waits 5, 10, 20 s and never escalates", waits == [5, 10, 20], waits)
    check_tesseract_modes(work, to, checks)


FAKE_ID = "sha256:" + "c" * 64
DPKG = "tesseract-ocr\t5.5.0-1+b1\ntesseract-ocr-eng\t1:4.1.0-2\nlibtesseract5\t5.5.0-1+b1\nlibleptonica6\t1.84.1-4\ncoreutils\t9.7-3\n"


def canned_docker(work: Path, name: str) -> tuple[Path, Path]:
    """A fake docker that answers run with the canned TSV, dpkg-query with packages, inspect with FAKE_ID."""
    tsv, dpkg, log = work / "canned.tsv", work / "dpkg.txt", work / f"{name}.log"
    tsv.write_text(CANNED_TSV)
    dpkg.write_text(DPKG)
    fake_docker(
        work / name,
        log,
        run_body=f'case "$*" in *"--entrypoint dpkg-query"*) cat "{dpkg}"; exit 0 ;; esac; cat > /dev/null; cat "{tsv}"; '
        'echo DOCMESS_ENGINE_WALL_NS=1500000000 >&2; echo DOCMESS_CPU_USEC=1400000 >&2; exit 0',
        kill_body="exit 0",
        extra=f'  image) [ "$2" = inspect ] && echo "{FAKE_ID}" && exit 0 ;;\n',
    )
    return work / name, log


def check_tesseract_modes(work: Path, to: Any, checks: Checks) -> None:
    """T13: --record-image argv and keys, OCR file keys, sweep and determinism on fake docker; the evidence files."""
    bench = Bench(work, "modes")
    bindir, log = canned_docker(work, "bin3")
    pf = module("ocr_preflight")
    with relocated(bench.out), on_path(bindir), quiet():
        rec = to.record_image("stdin", "cgroup cpu.stat", sleep=lambda s: None)
    got = log.read_text().splitlines()
    want = [f"run --rm --network none --name docmess-tess-rec-a1 --entrypoint dpkg-query {IMAGE_TAG} -W", f"image inspect --format {{{{.Id}}}} {IMAGE_TAG}"]
    checks.add("--record-image: the dpkg-query run, then docker image inspect, exactly", got == want, got)
    checks.add("AC-15: --record-image writes the §4.4 keys", set(rec) == IMAGE_KEYS, sorted(set(rec) ^ IMAGE_KEYS))
    checks.add(
        "AC-15: image_id from inspect, tesseract_version 'tesseract 5.5.0', the two pinned packages",
        rec["image_id"] == FAKE_ID and rec["tesseract_version"] == "tesseract 5.5.0"
        and rec["packages"].get("tesseract-ocr") == "5.5.0-1+b1" and rec["packages"].get("tesseract-ocr-eng") == "1:4.1.0-2",
        (rec["tesseract_version"], rec["packages"]),
    )
    checks.add("AC-14: --record-image records ocr-page.sh's sha256", rec["ocr_page_sh_sha256"] == sha256_file(REPO / "docker" / "tesseract" / "ocr-page.sh"))

    # A sweep over the 22 fixture pages, and the determinism pairs, through the canned docker.
    log.write_text("")
    with relocated(bench.out), on_path(bindir), quiet():
        ctx = pf.preflight("tuning", "tesseract", [42], bench.fixtures, None, False, "sweep")
        n = to.ocr_pages(ctx, 6, "sweep", bench.root / "psm6", False, sleep=lambda s: None)
        files = sorted((bench.root / "psm6" / "42").glob("*.json"))
        ocr = json.loads(files[0].read_text())
        pairs = to.determinism(ctx, 3, sleep=lambda s: None)
    runs = [x for x in log.read_text().splitlines() if x.startswith("run ")]
    checks.add("sweep: 22 fixture pages OCR'd into --out, one container each (+4 determinism runs)", n == 22 and len(files) == 22 and len(runs) == 22 + 4, (n, len(files), len(runs)))
    checks.add("AC-18: an OCR file has exactly the §4.4 keys", set(ocr) == OCR_KEYS, sorted(set(ocr) ^ OCR_KEYS))
    checks.add("AC-18: ts is UTC ISO with milliseconds", re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", ocr["ts"]) is not None, ocr["ts"])
    checks.add("AC-18: text is '\\n'.join of the line texts, and lines group words by (block, par, line)",
               ocr["text"] == "\n".join(x["text"] for x in ocr["lines"]) and [x["text"] for x in ocr["lines"]] == ["Invoice number INV-2026-1500", "BILL TO"], repr(ocr["text"]))
    checks.add("AC-18: lines carry n, x, y and integer word confidences", ocr["lines"][0] == {"n": 1, "x": 210, "y": 338, "text": "Invoice number INV-2026-1500", "confs": [96, 95, 91]}, ocr["lines"][0])
    checks.add("AC-18: page_sha256 is the page's reference, psm/oem/dpi 6/1/200, image_id recorded",
               ocr["page_sha256"] == bench.fixture_refs[ocr["source_file"] + "#1"] and (ocr["psm"], ocr["oem"], ocr["dpi"]) == (6, 1, 200) and ocr["image_id"] == FAKE_ID)
    checks.add("AC-18: cpu_s > 0 and wall_s >= engine_wall_s > 0 hold when the container reports them", ocr["cpu_s"] > 0 and ocr["engine_wall_s"] > 0, (ocr["wall_s"], ocr["engine_wall_s"], ocr["cpu_s"]))
    checks.add("--determinism: the case 2 and case 8 pages twice each at PSM 3, appended",
               [p["psm"] for p in pairs] == [3, 3] and all(p["equal"] and len(p["tsv_sha256"]) == 2 for p in pairs) and "-det-42-" in log.read_text(), [p["page"] for p in pairs])

    done = script("tesseract_ocr.py", "--purpose", "test", "--psm", "6", "--dry-run")
    checks.add("AC-18: tesseract_ocr.py --purpose test --psm 6 is rejected by the argument parser (exit 2)", done.returncode == 2 and "psm" in done.stderr, first_line(done.stderr.splitlines()[-1] if done.stderr else ""))

    # The evidence, once it exists.
    image_json = OUT / "tesseract-image.json"
    if present(image_json):
        rec = json.loads(image_json.read_text())
        checks.add("AC-15: tesseract-image.json has the §4.4 keys and tesseract 5.5.0", set(rec) >= IMAGE_KEYS and str(rec.get("tesseract_version", "")).startswith("tesseract 5.5.0"), sorted(IMAGE_KEYS - set(rec)))
        checks.add("AC-15: image_id is a config sha256", re.fullmatch(r"sha256:[0-9a-f]{64}", str(rec.get("image_id"))) is not None, rec.get("image_id"))
        det = rec.get("determinism", [])
        thresholds = OUT / "thresholds.json"
        chosen = json.loads(thresholds.read_text())["psm"]["chosen"] if thresholds.is_file() else None
        psms = {p.get("psm") for p in det}
        checks.add("AC-17: determinism pairs at PSM 3 (and the chosen PSM once thresholds.json exists) are equal within each pair",
                   bool(det) and all(p.get("equal") and len(set(p.get("tsv_sha256", []))) == 1 for p in det) and 3 in psms and (chosen is None or chosen in psms), [(p.get("page"), p.get("psm"), p.get("equal")) for p in det])
    check_ocr_evidence(checks)


def check_ocr_evidence(checks: Checks) -> None:
    """AC-18 over the committed ocr/ files and AC-19 over the timed rows."""
    import scan_key

    ocr_dir = OUT / "ocr"
    if not present(ocr_dir) or not present(OUT / "thresholds.json"):
        return
    t = json.loads((OUT / "thresholds.json").read_text())
    image = json.loads((OUT / "tesseract-image.json").read_text()).get("image_id") if (OUT / "tesseract-image.json").is_file() else None
    problems: list[str] = []
    counted = {}
    for seed_dir in sorted(p for p in ocr_dir.iterdir() if p.is_dir()):
        seed = int(seed_dir.name)
        if seed in TUNING_SEEDS:
            refs = {k.split("/", 1)[1]: v for k, v in t["pages"].items() if k.startswith(f"{seed}/")}
        else:
            refs = scan_key.read_pixel_hashes(OCR_ROOT / str(seed) / "scan-pixels.sha256")
        files = sorted(seed_dir.glob("*.json"))
        counted[seed] = len(files)
        if len(files) != len(refs):
            problems.append(f"{seed}: {len(files)} files for {len(refs)} pages")
        for f in files:
            o = json.loads(f.read_text())
            key = f"{o.get('source_file')}#1"
            bad = [
                why for why, ok in (
                    ("keys", OCR_KEYS <= set(o)),
                    ("ts", re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", str(o.get("ts"))) is not None),
                    ("page_sha256", o.get("page_sha256") == refs.get(key)),
                    ("cpu_s", (o.get("cpu_s") or 0) > 0),
                    ("wall_s", (o.get("wall_s") or 0) >= (o.get("engine_wall_s") or 0) > 0),
                    ("image_id", o.get("image_id") == image),
                    ("psm/oem/dpi", (o.get("psm"), o.get("oem"), o.get("dpi")) == (t["psm"]["chosen"], 1, 200)),
                    ("text", o.get("text") == "\n".join(x["text"] for x in o.get("lines", []))),
                ) if not ok
            ]
            if bad:
                problems.append(f"{seed}/{f.name}: {bad}")
    checks.add("AC-18: every committed OCR file has the §4.4 keys, its reference hash, bounds and psm/oem/dpi", not problems, problems[:3] or counted)
    timing = OUT / "timing.jsonl"
    if present(timing):
        rows = [json.loads(x) for x in timing.read_text().splitlines() if x.strip()]
        timed = [r for r in rows if r.get("stage") == "tesseract" and r.get("pass") == "timed"]
        mismatched = []
        for r in timed:
            bulk = ocr_dir / str(r["seed"]) / f"{Path(r['source_file']).stem}.json"
            if not r.get("tsv_matches_bulk") or not bulk.is_file():
                mismatched.append(r["source_file"])
        checks.add("AC-19: every tesseract timed row has tsv_matches_bulk: true, against an existing bulk file", bool(timed) and not mismatched, mismatched[:3] or len(timed))


def check_timing(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """The load gate's boundary, the timed rows' keys and stage names (T13); AC-35 on timing.jsonl."""
    if not present(SCRIPTS / "tesseract_ocr.py"):
        return
    to = module("tesseract_ocr")
    work = scratch_dir(scratch, "timing")

    def clock(values: list[float]) -> Callable[[], tuple[float, float, float]]:
        it = iter(values)
        last = [values[0]]

        def load() -> tuple[float, float, float]:
            last[0] = next(it, last[0])
            return (last[0], 0.0, 0.0)

        return load

    sleeps: list[float] = []
    gate = to.load_gate(getload=clock([3.5, 3.2, 3.0]), sleep=sleeps.append)
    checks.add("timing: the gate polls every 60 s until load1 <= 3.0 (3.0 meets it)", gate["met"] is True and gate["waited_s"] == 120 and sleeps == [60, 60], (gate["waited_s"], sleeps))
    sleeps = []
    gate = to.load_gate(getload=clock([3.0]), sleep=sleeps.append)
    checks.add("timing: a load of exactly 3.0 at the start passes with no wait", gate["met"] is True and gate["waited_s"] == 0 and sleeps == [])
    sleeps = []
    gate = to.load_gate(getload=clock([3.01]), sleep=sleeps.append)
    checks.add("timing: 3.01 never meets it; the gate gives up after 7200 s", gate["met"] is False and gate["waited_s"] == 7200 and len(sleeps) == 120, (gate["waited_s"], len(sleeps)))
    checks.add("timing: the gate row has poll_s 60, max_wait_s 7200, threshold 3.0, waited_s, met, load1_at_start",
               {k: gate[k] for k in ("kind", "poll_s", "max_wait_s", "threshold")} == {"kind": "gate", "poll_s": 60, "max_wait_s": 7200, "threshold": 3.0} and {"waited_s", "met", "load1_at_start"} <= set(gate))

    run = to.PageRun(CANNED_TSV.encode(), 1, 1_765_000_000_000_000_000, 2_000_000_000, 1_500_000_000, 1_400_000, 1.0)
    row = to.timed_row(run, 31001, "scan_x.pdf", "0" * 64, hashlib.sha256(CANNED_TSV.encode()).hexdigest())
    checks.add("timing: a tesseract row has the row keys plus cpu_s, engine_wall_s and tsv_matches_bulk",
               set(row) == TIMING_ROW_KEYS | {"cpu_s", "engine_wall_s", "tsv_matches_bulk"} and row["stage"] in STAGES and row["pass"] == "timed" and row["run_id"] is None,
               sorted(set(row) ^ (TIMING_ROW_KEYS | {"cpu_s", "engine_wall_s", "tsv_matches_bulk"})))
    checks.add("timing: tsv_matches_bulk compares with the bulk file's tsv_sha256", row["tsv_matches_bulk"] is True and to.timed_row(run, 31001, "scan_x.pdf", "0" * 64, "x")["tsv_matches_bulk"] is False)
    checks.add("timing: other_jobs is a list of {comm, pcpu}", isinstance(row["other_jobs"], list) and all(set(j) == {"comm", "pcpu"} for j in row["other_jobs"]))

    if present(SCRIPTS / "ocr_regex.py"):
        bench = Bench(work, "timed")
        bindir, _ = canned_docker(work, "bin")
        bench.write("tesseract-image.json", {"image_id": FAKE_ID, "input_mode": "stdin"})
        pf = module("ocr_preflight")
        with relocated(bench.out), on_path(bindir), quiet():
            ctx = pf.preflight("tuning", "tesseract", [42], bench.fixtures, None, False, "sweep")
            ctx.pages = ctx.pages[:3]
            bench.write("thresholds.json", {**bench.thresholds, "thresholds": {"t_high": 85, "t_low": 40}})
            to.timed(ctx, sleep=lambda s: None)
            rows = pf.read_jsonl(pf.TIMING)
        stages = [r.get("stage", r.get("kind")) for r in rows]
        checks.add("timing: the timed pass writes the gate row, then a tesseract and an ocr_regex row per page",
                   stages == ["gate", "tesseract", "ocr_regex", "tesseract", "ocr_regex", "tesseract", "ocr_regex"], stages)
        rx = rows[2]
        checks.add("timing: an ocr_regex row has the row keys and a process_time cpu_s >= 0",
                   set(rx) == TIMING_ROW_KEYS | {"cpu_s"} and rx["cpu_s"] >= 0 and rx["pass"] == "timed", sorted(set(rx) ^ (TIMING_ROW_KEYS | {"cpu_s"})))
    check_timing_evidence(checks)


def check_timing_evidence(checks: Checks) -> None:
    """AC-35 over the committed timing.jsonl."""
    import scan_key

    timing = OUT / "timing.jsonl"
    if not present(timing):
        return
    rows = [json.loads(x) for x in timing.read_text().splitlines() if x.strip()]
    gates = [r for r in rows if r.get("kind") == "gate"]
    checks.add("AC-35: exactly one gate row with poll_s 60, max_wait_s 7200, threshold 3.0",
               len(gates) == 1 and all(gates[0].get(k) == v for k, v in (("poll_s", 60), ("max_wait_s", 7200), ("threshold", 3.0))) and {"waited_s", "met", "load1_at_start"} <= set(gates[0]))
    data = [r for r in rows if r.get("kind") == "row"]
    pages = {(s, e["source_file"]) for s, m in scan_key.load_test_manifests(require_committed=False).items() for e in scan_key.scan_only(m)}
    for stage in ("tesseract", "ocr_regex"):
        got = [(r["seed"], r["source_file"]) for r in data if r.get("stage") == stage and r.get("pass") == "timed"]
        ok_cpu = all((r.get("cpu_s") or 0) > 0 if stage == "tesseract" else (r.get("cpu_s") is not None and r["cpu_s"] >= 0) for r in data if r.get("stage") == stage)
        checks.add(f"AC-35: one {stage} timed row per test page, with cpu_s", sorted(got) == sorted(pages) and ok_cpu, f"{len(got)} rows, {len(pages)} pages")
    for rid in MODEL_TEST_RUN_IDS:
        got = [(r["seed"], r["source_file"]) for r in data if r.get("run_id") == rid and r.get("pass") == "run"]
        if got:
            checks.add(f"AC-35: one {rid} run row per test page", sorted(got) == sorted(pages), f"{len(got)} rows")
        else:
            skip(f"timing.jsonl rows for {rid}")
    checks.add("AC-35: no stage name outside vision, tesseract, ocr_model, ocr_regex", {r.get("stage") for r in data} <= set(STAGES), sorted({str(r.get("stage")) for r in data}))
    checks.add("AC-35: no fixture seed, fixture-* or smoke run id", not [r for r in data if r.get("seed") in FIXTURE_SEEDS or str(r.get("run_id") or "").startswith(("fixture-", "smoke"))])
    checks.add("AC-35: every row has ts, wall_s, load1, other_jobs, retried and retry_count",
               all({"ts", "wall_s", "load1", "other_jobs", "retried", "retry_count"} <= set(r) for r in data))


FIELD_LISTS = {
    "invoice": ["invoice_number", "client_name", "engagement_ref", "purchase_order", "billing_period", "issue_date", "due_date",
                "subtotal", "retainer_credit", "net_amount", "tax_amount", "total_due", "payment_terms"],
    "remittance": ["remittance_ref", "client_name", "payment_date", "amount_paid", "invoices_settled"],
    "out_of_scope": [],
}
NOT_FOUND = {"value": None, "confidence": "unreadable", "reason": "not found on page"}


def expected_mapping(value: Any, c: float, t: dict[str, Any], rule_id: str) -> tuple[str, bool, str | None]:
    """(confidence, value kept, reason) per spec §4.5, restated."""
    if c >= t["t_high"]:
        return "high", True, None
    if c >= t["t_low"]:
        return "low", True, f"OCR word confidence {c:.0f} is below the high threshold {t['t_high']} (thresholds.json); read by rule {rule_id}"
    return "unreadable", False, f"OCR word confidence {c:.0f} is below the readable threshold {t['t_low']} (thresholds.json)"


def _money_text(v: str) -> str:
    d = Decimal(v)
    return f"{'-' if d < 0 else ''}{abs(d):,.2f}"


def _long_date(iso: str) -> str:
    from datetime import date

    return date.fromisoformat(iso).strftime("%d %B %Y")


def synthetic_page(entry: dict[str, Any], seed: int, page_sha256: str, image: str, psm: int) -> dict[str, Any]:
    """An OCR file for a scan entry: the printed layout of documents.py, with varied word confidences."""
    from datetime import date

    f = {k: v.get("value") for k, v in entry["fields"].items()}
    rows: list[tuple[int, int, str]] = []  # (x, y, text) per OCR line
    t = entry["document_type"]
    if t == "invoice":
        rows += [(180, 100, "INVOICE"), (180, 300, "BILL TO"), (180, 340, f.get("client_name") or "")]
        meta = [("Invoice number", f.get("invoice_number")), ("Engagement", f.get("engagement_ref")), ("Purchase order", f.get("purchase_order")),
                ("Billing period", date.fromisoformat(f["billing_period"] + "-01").strftime("%B %Y") if f.get("billing_period") else None),
                ("Issue date", _long_date(f["issue_date"]) if f.get("issue_date") else None),
                ("Payment due", _long_date(f["due_date"]) if f.get("due_date") else None)]
        rows += [(900, 300 + 40 * i, f"{label} {value}") for i, (label, value) in enumerate(meta) if value]
        rows += [(180, 700, "Consulting services 1 12,000.00")]
        if entry["bucket"] != 7:
            totals = [("Subtotal", "subtotal"), ("Less retainer applied on account", "retainer_credit"), ("Net", "net_amount"), ("VAT at 20%", "tax_amount"), ("TOTAL DUE", "total_due")]
            rows += [(800, 1000 + 40 * i, f"{label} {_money_text(f[key])}") for i, (label, key) in enumerate(totals) if f.get(key)]
            if f.get("payment_terms"):
                rows += [(180, 1300, f"Payment terms: {f['payment_terms']}.")]
    elif t == "remittance":
        rows += [(180, 100, "REMITTANCE"), (180, 300, "PAYMENT RECEIVED FROM"), (180, 340, f.get("client_name") or ""),
                 (900, 300, f"Advice number {f.get('remittance_ref')}"), (900, 340, f"Payment date {_long_date(f['payment_date'])}"),
                 (180, 500, "INVOICE ISSUED SETTLED (GBP)")]
        rows += [(180, 540 + 30 * i, f"{inv} 01 July 2026 1,000.00") for i, inv in enumerate(f.get("invoices_settled") or [])]
        rows += [(900, 800, f"TOTAL PAID {_money_text(f['amount_paid'])}")]
    else:
        rows += [(180, 100, "Thank you for your custom"), (180, 140, "Total 12.50")]
    words, lines = [], []
    for n, (x, y, text) in enumerate(r for r in rows if r[2].strip()):
        confs = []
        cx = x
        for k, token in enumerate(text.split()):
            conf = float(30 + (len(token) * 37 + (n + 1) * 13 + k * 7) % 70)
            words.append({"text": token, "conf": conf, "bbox": [cx, y, 20 * len(token), 30], "block": n + 1, "par": 1, "line": 1, "word": k + 1})
            confs.append(round(conf))
            cx += 20 * len(token) + 15
        lines.append({"n": n + 1, "x": x, "y": y, "text": text, "confs": confs})
    return {"ts": "2026-12-07T00:00:00.000Z", "seed": seed, "source_file": entry["source_file"], "page": 1, "page_sha256": page_sha256,
            "tesseract_version": "tesseract 5.5.0", "image_id": image, "psm": psm, "oem": 1, "dpi": 200, "attempts": 1, "tsv_sha256": "0" * 64,
            "wall_s": 1.0, "engine_wall_s": 0.9, "cpu_s": 0.8, "load1": 1.0, "text": "\n".join(x["text"] for x in lines), "lines": lines, "words": words}


def recompute_layer_b(records: list[dict], trace: dict, ocr_dir: Path, seed: int, t: dict[str, Any], entries: dict[str, dict]) -> list[str]:
    """AC-22 from the OCR files, the trace and the thresholds alone. Returns the problems."""
    problems = []
    for rec in records:
        name = rec["source_file"]
        path = ocr_dir / str(seed) / f"{Path(name).stem}.json"
        if trace["ocr_sha256"].get(name) != sha256_file(path):
            problems.append(f"{name}: trace ocr_sha256 differs from the OCR file")
        words = json.loads(path.read_text())["words"]
        want = FIELD_LISTS[rec["document_type"]]
        if list(rec["fields"]) != want:
            problems.append(f"{name}: fields {list(rec['fields'])} != static list")
        e = entries[name]
        if (rec["document_type"], rec["document_id"], rec["pages"], rec["supersedes"], rec["duplicate_of"]) != (e["document_type"], e["document_id"], [1, 1], None, None):
            problems.append(f"{name}: envelope differs from scan_only")
        for field, out in rec["fields"].items():
            tr = trace["fields"][name][field]
            if field == "invoices_settled" and not (out["value"] is None or isinstance(out["value"], list)):
                problems.append(f"{name}: invoices_settled is {type(out['value']).__name__}")
            if tr["rule_id"] is None:
                if out != NOT_FOUND or tr["word_idx"]:
                    problems.append(f"{name}.{field}: no rule but not the not-found shape")
                continue
            c = min(words[i]["conf"] for i in tr["word_idx"])
            conf, kept, reason = expected_mapping(out.get("value"), c, t, tr["rule_id"])
            if out["confidence"] != conf or (out["value"] is not None) != kept or out.get("reason") != reason:
                problems.append(f"{name}.{field}: c {c:.0f} gives {conf}, record says {out['confidence']}")
    return problems


def check_regex(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-21, AC-22, AC-23 on synthetic OCR (T14); AC-22 and AC-23 against committed runs (T19)."""
    if not present(SCRIPTS / "ocr_regex.py"):
        return
    import scan_key

    rx = module("ocr_regex")
    pf = module("ocr_preflight")

    # AC-21
    manifest = json.loads((REPO / "corpus" / "manifest.json").read_text())
    union: dict[str, set[str]] = {"invoice": set(), "remittance": set(), "out_of_scope": set()}
    for e in scan_key.scan_only(manifest):
        if e["bucket"] != 7:
            union.setdefault(e["document_type"], set()).update(e["fields"])
    sizes = {k: len(v) for k, v in union.items()}
    checks.add("AC-21: the declared-field union on non-case-7 scans is 13 invoice, 5 remittance, 0 out_of_scope", sizes == {"invoice": 13, "remittance": 5, "out_of_scope": 0}, sizes)
    checks.add("AC-21: ocr_regex.FIELD_LISTS equals that union, per type", {k: set(v) for k, v in rx.FIELD_LISTS.items()} == union and all(len(v) == len(set(v)) for v in rx.FIELD_LISTS.values()))
    checks.add("AC-21: ... and equals the spec's lists in order", {k: list(v) for k, v in rx.FIELD_LISTS.items()} == FIELD_LISTS)

    # Synthetic fixture seed 42: the committed corpus/ manifest, made-up pixel references, OCR built from the layout.
    work = scratch_dir(scratch, "regex")
    entries = scan_key.scan_only(manifest)
    refs = {f"{e['source_file']}#1": hashlib.sha256(e["source_file"].encode()).hexdigest() for e in entries}

    def tree(root: Path, emptied: bool) -> Path:
        (root / "42").mkdir(parents=True)
        m = json.loads(json.dumps(manifest))
        if emptied:
            for doc in m["documents"]:
                doc["fields"] = {}
        (root / "42" / "manifest.json").write_text(json.dumps(m, indent=2) + "\n")
        (root / "42" / "scan-pixels.sha256").write_text("".join(f"{v}  {k}\n" for k, v in sorted(refs.items())))
        return root

    fx, fx_empty, ocr = tree(work / "fx", False), tree(work / "fx-empty", True), work / "ocr"
    for e in entries:
        path = ocr / "42" / f"{Path(e['source_file']).stem}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(synthetic_page(e, 42, refs[e["source_file"] + "#1"], FAKE_IMAGE, 4), indent=1) + "\n")
    out = work / "ocr-compare"
    out.mkdir()
    t = {"t_high": 85, "t_low": 40}
    (out / "thresholds.json").write_text(json.dumps({"thresholds": t, "psm": {"chosen": 4}, "pages": {f"42/{k}": v for k, v in refs.items()}}) + "\n")
    (out / "tesseract-image.json").write_text(json.dumps({"image_id": FAKE_IMAGE}) + "\n")

    def main_with(argv: list[str]) -> tuple[int | None, str]:
        old = sys.argv
        sys.argv = ["ocr_regex.py", *argv]
        try:
            with relocated(out), patched(pf, "image_id", lambda: FAKE_IMAGE), quiet() as buf:
                code, msg = exits(rx.main)
            return code, msg or buf.getvalue()
        finally:
            sys.argv = old

    base = ["--purpose", "tuning", "--run-id", "fixture-ocr-regex-1", "--ocr-root", str(ocr), "--seed", "42"]
    runs = {}
    for label, root in (("a", fx), ("b", fx), ("empty", fx_empty)):
        code, msg = main_with([*base, "--corpus-root", str(root), "--out", str(work / label)])
        runs[label] = work / label / "fixture-ocr-regex-1"
        checks.add(f"ocr_regex.py tuning run '{label}' over 22 synthetic pages exits 0", code in (None, 0), msg.strip()[-90:])
    a = runs["a"]
    files = sorted(p.name for p in a.iterdir())
    checks.add("the run writes <seed>.json, .failures.json and .trace.json, and no run.json under --out", files == ["42.failures.json", "42.json", "42.trace.json"], files)
    records = json.loads((a / "42.json").read_text())
    trace = json.loads((a / "42.trace.json").read_text())
    by_name = {e["source_file"]: e for e in entries}
    problems = recompute_layer_b(records, trace, ocr, 42, t, by_name)
    checks.add("AC-22: every record has its static fields, the not-found shape, and the §4.5 mapping of c (recomputed)", not problems and len(records) == 22, problems[:3] or len(records))
    done = validate_cli(a / "42.json")
    checks.add("the layer B records pass validate.py from the command line", done.returncode == 0 and done.stdout.startswith("docmess-validate/1"), first_line(done.stdout)[-60:])
    oos = [r for r in records if r["document_type"] == "out_of_scope"]
    checks.add("AC-22: out_of_scope records have fields == {}", bool(oos) and all(r["fields"] == {} for r in oos), len(oos))
    flags = {}
    right = wrong = 0
    for r in records:
        for field, out_f in r["fields"].items():
            flags[out_f["confidence"]] = flags.get(out_f["confidence"], 0) + 1
            if out_f["value"] is not None:
                declared = by_name[r["source_file"]]["fields"].get(field, {}).get("value")
                right, wrong = (right + 1, wrong) if out_f["value"] == declared else (right, wrong + 1)
    checks.add("the stub rules read the synthetic layout's values (every kept value equals the page's)", wrong == 0 and right > 0, f"{right} right, {wrong} wrong, {flags}")
    case7 = next(r for r in records if by_name[r["source_file"]]["bucket"] == 7)
    missing = [k for k in ("subtotal", "retainer_credit", "net_amount", "tax_amount", "total_due", "payment_terms") if case7["fields"][k] == NOT_FOUND]
    checks.add("the case 7 page gives 'not found on page' for the five totals fields and payment_terms", len(missing) == 6, missing)
    same = all((runs["a"] / n).read_bytes() == (runs["b"] / n).read_bytes() for n in files)
    checks.add("AC-23: a second run over the same OCR is byte-identical", same)
    same = all((runs["a"] / n).read_bytes() == (runs["empty"] / n).read_bytes() for n in files)
    checks.add("AC-23: a manifest copy with every fields emptied gives byte-identical output", same)

    # P23 wired into the runner, before anything is written.
    victim = ocr / "42" / f"{Path(entries[5]['source_file']).stem}.json"
    saved = victim.read_bytes()
    victim.unlink()
    code, msg = main_with([*base, "--corpus-root", str(fx), "--out", str(work / "refused")])
    checks.add("P23: ocr_regex.py refuses a missing OCR file with the exact line, writing nothing",
               code == 1 and msg == f"error: no usable OCR for 42/{entries[5]['source_file']}#1: {victim} is missing" and not (work / "refused").exists(), msg[:100])
    victim.write_bytes(saved)
    code, msg = main_with(["--purpose", "test", "--run-id", "ocr-regex-1", "--out", str(work / "x")])
    checks.add("--out is refused for --purpose test", code == 2, code)
    check_regex_evidence(checks)


def check_regex_evidence(checks: Checks) -> None:
    """AC-22 and AC-23 against the committed ocr-regex-1 and fixture-ocr-regex-1 runs."""
    import scan_key

    rx = module("ocr_regex")
    t_path = OUT / "thresholds.json"
    for rid in ("fixture-ocr-regex-1", "ocr-regex-1"):
        run_dir = OUT / "runs" / rid
        if not present(run_dir) or not present(t_path):
            continue
        t = json.loads(t_path.read_text())["thresholds"]
        for path in sorted(run_dir.glob("[0-9]*.json")):
            if not re.fullmatch(r"\d+\.json", path.name):
                continue
            seed = int(path.stem)
            trace_path = run_dir / f"{seed}.trace.json"
            checks.add(f"AC-22: {rid}/{seed}.json has a trace beside it", trace_path.is_file())
            if not trace_path.is_file():
                continue
            if seed in FIXTURE_SEEDS:
                m = None
                print(f"skipped: AC-23 rebuild of {rid}/{seed} -- fixture manifests are scratch only (--full regenerates them)")
            else:
                m = scan_key.load_test_manifests(require_committed=False)[seed]
            records, trace = json.loads(path.read_text()), json.loads(trace_path.read_text())
            entries = {e["source_file"]: e for e in scan_key.scan_only(m)} if m else {r["source_file"]: {**r, "bucket": None} for r in records}
            problems = recompute_layer_b(records, trace, OUT / "ocr", seed, t, entries)
            checks.add(f"AC-22: {rid}/{seed}: static fields, not-found shape and the mapping recomputed without ocr_regex", not problems, problems[:2])
            if m:
                ocr_by_file = {n: json.loads((OUT / "ocr" / str(seed) / f"{Path(n).stem}.json").read_text()) for n in entries}
                again, _ = rx.build_records(list(entries.values()), ocr_by_file, t)
                emptied = [{**e, "fields": {}} for e in entries.values()]
                blank, _ = rx.build_records(emptied, ocr_by_file, t)
                checks.add(f"AC-23: {rid}/{seed}: build_records reproduces the committed records, with fields emptied too",
                           again == records and blank == records)


THRESHOLDS_KEYS = ["schema", "written_at", "tuning_seeds", "substitutions", "bizdata_snapshot", "provenance", "pages", "image_id",
                   "rules_sha256_at_sweep", "rules_sha256", "psm", "aggregator", "grid", "objective", "thresholds", "table",
                   "fixture_outcomes", "field_lists"]
PSM_KEYS = ["candidates", "rule", "chosen", "scores", "tsv_sha256", "match_table"]
OUTCOME_KEYS = ["correct", "wrong", "over_flagged", "correctly_flagged", "declined", "missed", "hallucinated"]
PSM_CANDIDATES = [3, 4, 6, 11]


def restated_choice(scores: dict[str, int]) -> int:
    """§4.5: the highest score; a tie goes to 3, then the lowest number."""
    best = max(scores.values())
    tied = [int(p) for p, s in scores.items() if s == best]
    return 3 if 3 in tied else min(tied)


def restated_tune(rows: list[dict[str, Any]]) -> tuple[dict[str, int], list[dict[str, int]]]:
    """§4.5's grid and two-stage objective, by brute force over the match table rows."""
    found = [(r["c"], bool(r["matched"])) for r in rows if r["value"] is not None]
    table, best = [], None
    for t in range(0, 101, 5):
        silent = len([1 for c, ok in found if not ok and c >= t])
        needless = len([1 for c, ok in found if ok and c < t])
        table.append({"t_high": t, "silent": silent, "needless": needless})
        if best is None or silent + needless < best[0]:
            best = (silent + needless, t)
    t_high, low = best[1], None
    for t in range(0, t_high + 1, 5):
        right_w = len([1 for c, ok in found if ok and c < t])
        wrong_w = len([1 for c, ok in found if not ok and c < t])
        if low is None or right_w - wrong_w < low[0]:
            low = (right_w - wrong_w, t)
    return {"t_high": t_high, "t_low": low[1]}, table


def thresholds_findings(t: dict[str, Any], ocr_dir: Path, rules_sha: str, refs: dict[str, str] | None) -> list[tuple[str, bool, Any]]:
    """AC-3 and AC-20 over a thresholds.json, recomputed from its own tables. refs: the scratch scan-pixels lines, if known."""
    import reconcile

    out: list[tuple[str, bool, Any]] = []
    out.append(("AC-20: thresholds.json has exactly the §4.5 keys, in order", list(t) == THRESHOLDS_KEYS, sorted(set(t) ^ set(THRESHOLDS_KEYS))))
    psm = t.get("psm", {})
    out.append(("AC-20: psm has candidates, rule, chosen, scores, tsv_sha256 and match_table", list(psm) == PSM_KEYS and psm.get("candidates") == PSM_CANDIDATES, list(psm)))
    pages = t.get("pages", {})
    fmt = all(re.fullmatch(r"\d+/[^/#]+\.pdf#1", k) and re.fullmatch(r"[0-9a-f]{64}", v) for k, v in pages.items())
    out.append(("AC-3: thresholds.json pages has 66 '<seed>/<file>#1' entries of 64 hex", len(pages) == 66 and fmt, len(pages)))
    seeds = {int(k.split("/")[0]) for k in pages}
    out.append(("AC-3: the pages cover exactly the tuning seeds, 22 each", seeds == set(t.get("tuning_seeds", [])) and all(sum(1 for k in pages if k.startswith(f"{s}/")) == 22 for s in seeds), sorted(seeds)))
    if refs is not None:
        out.append(("AC-3: each page equals its scratch scan-pixels.sha256 line", pages == refs, len(set(pages.items()) ^ set(refs.items()))))
    out.append(("AC-20: rules_sha256_at_sweep == rules_sha256 == sha256 of the committed ocr_regex.py",
                t.get("rules_sha256_at_sweep") == t.get("rules_sha256") == rules_sha, (str(t.get("rules_sha256"))[:12], rules_sha[:12])))
    tables = psm.get("match_table", {})
    out.append(("AC-20: there is a match table and a tsv_sha256 map for each candidate",
                sorted(tables) == sorted(map(str, PSM_CANDIDATES)) and sorted(psm.get("tsv_sha256", {})) == sorted(map(str, PSM_CANDIDATES)), sorted(tables)))
    if sorted(tables) != sorted(map(str, PSM_CANDIDATES)):
        return out
    shapes = all(set(r) == {"page", "field", "declared", "value", "c", "matched"} and r["page"] in pages and ((r["value"] is None) == (r["c"] is None)) for rows in tables.values() for r in rows)
    same_rows = len({tuple((r["page"], r["field"]) for r in rows) for rows in tables.values()}) == 1
    out.append(("AC-20: every match table lists the same declared fields on the 66 pages, value and c null together", shapes and same_rows, {p: len(r) for p, r in tables.items()}))
    remat = [f"{p}:{r['page']}:{r['field']}" for p, rows in tables.items() for r in rows
             if r["matched"] != (r["value"] is not None and reconcile.matches(r["declared"], r["value"]))]
    out.append(("AC-20: each row's matched is reconcile.matches(declared, value)", not remat, remat[:2]))
    scores = {p: len([1 for r in rows if r["matched"]]) for p, rows in tables.items()}
    out.append(("AC-20: psm.scores are recomputed exactly from psm.match_table", psm.get("scores") == scores, scores))
    out.append(("AC-20: psm.chosen follows the tie rule (max; tie -> 3, then lowest)", psm.get("chosen") == restated_choice(scores), psm.get("chosen")))
    chosen = str(psm.get("chosen"))
    want, table = restated_tune(tables.get(chosen, []))
    out.append(("AC-20: thresholds are recomputed exactly from the chosen PSM's match table (stage 1, then stage 2)", t.get("thresholds") == want, (t.get("thresholds"), want)))
    out.append(("AC-20: table is recomputed exactly over the grid t_high 0..100 step 5", t.get("table") == table, len(t.get("table", []))))
    out.append(("AC-20: grid, objective and aggregator are the §4.5 text",
                (t.get("grid"), t.get("objective"), t.get("aggregator"), psm.get("rule")) == (
                    {"t_high": "0..100 step 5", "t_low": "0..t_high step 5"},
                    "stage 1 min(silent+needless), tie lowest t_high; stage 2 min(right_withheld-wrong_withheld), tie lowest t_low",
                    "min word conf over the value's words", "max fields matched; tie -> 3, then lowest"), ""))
    files = {}
    for key in pages:
        seed, name = key.split("/", 1)
        f = ocr_dir / seed / f"{Path(name[:-2]).stem}.json"
        files[key] = json.loads(f.read_text()).get("tsv_sha256") if f.is_file() else None
    out.append(("AC-20: the chosen PSM's tsv_sha256 entries equal the committed ocr/<fixture>/ files'", psm["tsv_sha256"].get(chosen) == files, sum(1 for v in files.values() if v)))
    outcomes = t.get("fixture_outcomes", {})
    out.append(("fixture_outcomes has reconcile's seven classes", list(outcomes) == OUTCOME_KEYS and all(isinstance(v, int) for v in outcomes.values()), outcomes))
    out.append(("field_lists are the spec's", t.get("field_lists") == FIELD_LISTS, {k: len(v) for k, v in t.get("field_lists", {}).items()}))
    prov = t.get("provenance", {})
    out.append(("provenance has pages_sha256_sha256 and scan_pixels_sha256 per tuning seed, and 42's equals corpus/pages.sha256",
                sorted(prov) == sorted(map(str, t.get("tuning_seeds", []))) and all({"pages_sha256_sha256", "scan_pixels_sha256"} <= set(v) for v in prov.values())
                and prov.get("42", {}).get("equals_corpus_pages_sha256") is True, sorted(prov)))
    return out


def synthetic_tsv(entry: dict[str, Any], seed: int, index: int, psm: int) -> bytes:
    """Tesseract TSV of the synthetic layout, with PSM-dependent misreads so the candidates score differently.

    PSM 6's misreads carry confidence 20 and every other word is at least 30, so its thresholds are 25 and 25."""
    page = synthetic_page(entry, seed, "0" * 64, FAKE_IMAGE, psm)
    misread = {3: (3, "1", "7"), 4: (3, "1", "7"), 6: (5, "2", "3"), 11: (2, "0", "8")}[psm]
    rows = ["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"]
    for w in page["words"]:
        text = w["text"]
        if index % misread[0] == 1 and re.fullmatch(r"-?[\d,]+\.\d\d", text) and misread[1] in text:
            text = text.replace(misread[1], misread[2])
            w = {**w, "conf": 20.0} if psm == 6 else w
        if psm == 11 and w["block"] % 4 == 0:
            continue
        rows.append("\t".join(map(str, [5, 1, w["block"], w["par"], w["line"], w["word"], *w["bbox"], w["conf"], text])))
    return ("\n".join(rows) + "\n").encode()


@contextlib.contextmanager
def env_set(**values: str | None) -> Iterator[None]:
    old = {k: os.environ.get(k) for k in values}
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def check_thresholds(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-20's recomputation on synthetic tables and on a full offline run; AC-3's count and format (T15)."""
    if not present(SCRIPTS / "tune_thresholds.py"):
        return
    import scan_key

    tt = module("tune_thresholds")
    pf = module("ocr_preflight")
    to = module("tesseract_ocr")
    pp = module("page_pixels")

    # The choices, on synthetic tables.
    for scores, want in (({"3": 5, "4": 5, "6": 2, "11": 5}, 3), ({"3": 4, "4": 7, "6": 7, "11": 1}, 4), ({"3": 1, "4": 1, "6": 1, "11": 9}, 11), ({"3": 0, "4": 0, "6": 0, "11": 0}, 3)):
        checks.add(f"AC-20: choose_psm({scores}) is {want}", tt.choose_psm(scores) == want == restated_choice(scores), tt.choose_psm(scores))
    hand = [{"value": "x", "c": c, "matched": ok} for c, ok in ((90, True), (80, True), (60, False), (50, False), (40, True))] + [{"value": None, "c": None, "matched": False}]
    got, _ = tt.tune(hand)
    checks.add("AC-20: a hand-worked table gives t_high 65 (lowest of four ties) and t_low 65", got == {"t_high": 65, "t_low": 65}, got)
    got, _ = tt.tune([{"value": "x", "c": 100.0, "matched": True}] * 3)
    checks.add("AC-20: an all-right table gives 0 and 0 (every t_high ties)", got == {"t_high": 0, "t_low": 0}, got)
    x, rows = 12345, []
    for _ in range(300):
        x = (1103515245 * x + 12345) % 2**31
        c = round((x >> 8) % 1000 / 10, 1)
        rows.append({"value": None if x % 11 == 0 else "v", "c": None if x % 11 == 0 else c, "matched": (x >> 4) % 6 != 0 if c > 60 else (x >> 4) % 5 == 0})
    got = tt.tune(rows)
    checks.add("AC-20: tune() equals the brute-force restatement on 300 pseudo-random rows (non-trivial thresholds)",
               got == restated_tune(rows) and got[0]["t_high"] > 0, got[0])
    tables = {str(p): [dict(r, matched=r["matched"] and (i + p) % 4 != 0) for i, r in enumerate(rows)] for p in PSM_CANDIDATES}
    scores = tt.psm_scores(tables)
    checks.add("AC-20: psm_scores counts matched rows per candidate", scores == {p: sum(1 for r in t if r["matched"]) for p, t in tables.items()}, scores)

    # A whole run, offline: the fixture trees are corpus/ copies, docker and the pixels are patched.
    work = scratch_dir(scratch, "thresholds")
    manifest = json.loads((REPO / "corpus" / "manifest.json").read_text())
    entries = scan_key.scan_only(manifest)
    index = {e["source_file"]: (e, i) for i, e in enumerate(entries)}
    fx = work / "fx"
    refs: dict[str, str] = {}
    for seed in TUNING_SEEDS:
        tree = fx / str(seed)
        tree.mkdir(parents=True)
        (tree / "manifest.json").write_text(json.dumps({**manifest, "seed": seed}, indent=2) + "\n")
        shutil.copyfile(REPO / "corpus" / "pages.sha256", tree / "pages.sha256")
        lines = {f"{e['source_file']}#1": hashlib.sha256(f"{seed}/{e['source_file']}".encode()).hexdigest() for e in entries}
        (tree / "scan-pixels.sha256").write_text("".join(f"{v}  {k}\n" for k, v in sorted(lines.items())))
        refs.update({f"{seed}/{k}": v for k, v in lines.items()})
    subs = [{"seed": 9001, "note": "synthetic substitution record"}]
    (work / "subs.json").write_text(json.dumps(subs) + "\n")
    det3 = [{"page": "42/x#1", "psm": 3, "tsv_sha256": ["1" * 64, "1" * 64], "equal": True}]

    def bench(name: str) -> Path:
        out = work / name
        out.mkdir()
        (out / "tesseract-image.json").write_text(json.dumps({"image_id": FAKE_IMAGE, "input_mode": "stdin", "determinism": det3}, indent=2) + "\n")
        return out

    calls: list[tuple[int, str]] = []

    def fake_run(png: bytes, seed: int, source_file: str, psm: int, pass_: str, **_: Any) -> Any:
        calls.append((psm, pass_))
        entry, i = index[source_file]
        return to.PageRun(synthetic_tsv(entry, seed, i, psm), 1, 1_765_000_000_000_000_000, 2_000_000, 1_500_000, 900_000, 1.0)

    def run_tt(out: Path, argv: list[str], **override: Any) -> tuple[int | None, str]:
        with contextlib.ExitStack() as st:
            st.enter_context(relocated(out))
            st.enter_context(env_set(DOCMESS_BIZDATA_ROOT=override.pop("bizdata", f"/nonexistent/bizdata-{BIZDATA_SHA}"), X=None))
            st.enter_context(patched(pf, "image_id", lambda: FAKE_IMAGE))
            st.enter_context(patched(to, "run_page", fake_run))
            st.enter_context(patched(pp, "verified_scan", lambda purpose, seed, name, root=None: (seed, name)))
            st.enter_context(patched(pp, "png_bytes", lambda image: f"{image[0]}/{image[1]}".encode()))
            for k, v in override.items():
                st.enter_context(patched(tt, k, v))
            buf = st.enter_context(quiet())
            code, msg = exits(lambda: tt.main(argv, sleep=lambda s: None))
        return code, msg or buf.getvalue()

    argv = ["--corpus-root", str(fx), "--seed", "42", "--seed", "43", "--seed", "9001", "--substitutions", str(work / "subs.json")]
    out = bench("run")
    code, msg = run_tt(out, [*argv, "--work", str(work / "sweep")])
    lines = msg.splitlines()
    checks.add("tune_thresholds.py over 3 synthetic seeds exits 0 and prints OK, the chosen PSM, the scores and the thresholds",
               code in (None, 0) and "OK" in lines and any(x.startswith("psm chosen ") for x in lines) and any(x.startswith("thresholds {") for x in lines), (lines or [msg])[-1][:90])
    t_path = out / "thresholds.json"
    if not t_path.is_file():
        checks.add("thresholds.json is written", False, msg[-200:])
        return
    t = json.loads(t_path.read_text())
    for name, ok, detail in thresholds_findings(t, out / "ocr", sha256_file(SCRIPTS / "ocr_regex.py"), refs):
        checks.add(name, ok, detail)
    checks.add("the sweep ran 66 pages at each of 3, 4, 6, 11 before the determinism pairs",
               [c for c in calls if c[1].startswith("sweep")] == [(p, f"sweep{p}") for p in PSM_CANDIDATES for _ in range(66)], len(calls))
    checks.add("the misreads make PSM 6 the winner on the synthetic pages, with thresholds 25 and 25",
               t["psm"]["chosen"] == 6 and t["thresholds"] == {"t_high": 25, "t_low": 25}, (t["psm"]["scores"], t["thresholds"]))
    checks.add("schema, tuning_seeds, substitutions, bizdata_snapshot and image_id are recorded",
               (t["schema"], t["tuning_seeds"], t["substitutions"], t["bizdata_snapshot"], t["image_id"]) == ("docmess-ocr-thresholds/1", [42, 43, 9001], subs, BIZDATA_SHA, FAKE_IMAGE))
    checks.add("provenance scan_pixels_sha256 is each scratch scan-pixels.sha256's hash",
               all(t["provenance"][str(s)]["scan_pixels_sha256"] == sha256_file(fx / str(s) / "scan-pixels.sha256") for s in TUNING_SEEDS))
    image = json.loads((out / "tesseract-image.json").read_text())
    det = image["determinism"]
    checks.add("AC-17: the chosen PSM's determinism pairs are appended after the PSM 3 pairs, and are equal",
               det[:1] == det3 and len(det) == 3 and all(d["psm"] == 6 and d["equal"] and d["page"].startswith("42/") for d in det[1:]), [d["psm"] for d in det])
    ocr_files = sorted((out / "ocr").glob("*/*.json"))
    psms = {json.loads(f.read_text())["psm"] for f in ocr_files}
    checks.add("AC-18: 66 tuning OCR files are written under ocr/<seed>/, at the chosen PSM", len(ocr_files) == 66 and psms == {6}, (len(ocr_files), psms))
    by_page = {(r["page"], r["field"]): r for r in t["psm"]["match_table"]["6"]}
    expected = {}
    for seed in TUNING_SEEDS:
        for e in entries:
            for field, d in e["fields"].items():
                expected[(f"{seed}/{e['source_file']}#1", field)] = d.get("expected_confidence", "high")
    th = t["thresholds"]
    correct = sum(1 for k, r in by_page.items() if r["matched"] and r["c"] >= th["t_high"] and expected[k] != "unreadable")
    wrong = sum(1 for k, r in by_page.items() if r["value"] is not None and not r["matched"] and r["c"] >= th["t_low"] and expected[k] != "unreadable")
    fo = t["fixture_outcomes"]
    checks.add("fixture_outcomes' correct and wrong are recomputed from the chosen match table and the manifests",
               (fo["correct"], fo["wrong"]) == (correct, wrong) and set(by_page) == set(expected), ((fo["correct"], fo["wrong"]), (correct, wrong)))
    declared = len(expected)
    static = sum(len(FIELD_LISTS[e["document_type"]]) - len([f for f in e["fields"] if f in FIELD_LISTS[e["document_type"]]]) for e in entries) * 3
    checks.add("fixture_outcomes covers every declared field once, plus each undeclared static-list field", sum(fo.values()) == declared + static, (sum(fo.values()), declared, static))

    # Refusals.
    code, msg = run_tt(out, [*argv, "--work", str(work / "sweep2")])
    checks.add("an existing thresholds.json is never overwritten", code == 1 and first_line(msg).startswith("error: ") and "thresholds.json exists" in first_line(msg) and t_path.read_text() == json.dumps(t, indent=2, ensure_ascii=False) + "\n", first_line(msg)[:90])
    out2 = bench("changed")
    hashes = iter(["a" * 64] + ["b" * 64] * 50)
    code, msg = run_tt(out2, [*argv, "--work", str(work / "sweep3")], rules_sha256=lambda: next(hashes))
    checks.add("a change to ocr_regex.py during the sweep is refused, and nothing is written",
               code == 1 and first_line(msg).startswith("error: scripts/ocr_regex.py changed during the sweep") and not (out2 / "thresholds.json").exists() and not (out2 / "ocr").exists(), first_line(msg)[:90])
    code, msg = run_tt(bench("unset"), argv, bizdata="")
    checks.add("an unset DOCMESS_BIZDATA_ROOT is refused with its line", code == 1 and first_line(msg) == UNSET_LINE, first_line(msg)[:90])
    code, msg = run_tt(bench("two"), ["--corpus-root", str(fx), "--seed", "42", "--seed", "43"])
    checks.add("fewer than three tuning seeds is an argument error (exit 2)", code == 2, code)

    # The committed thresholds.json, once step 4 has written it.
    real = OUT / "thresholds.json"
    if present(real):
        committed = subprocess.run(["git", "show", "HEAD:scripts/ocr_regex.py"], cwd=REPO, capture_output=True)
        rules_sha = hashlib.sha256(committed.stdout).hexdigest() if committed.returncode == 0 else sha256_file(SCRIPTS / "ocr_regex.py")
        for name, ok, detail in thresholds_findings(json.loads(real.read_text()), OUT / "ocr", rules_sha, None):
            checks.add(f"{name} [committed]", ok, detail)


PROMPT_SOURCES = ("skills/extract-to-schema/SKILL.md", "schema/extraction.schema.json", "skills/classify-document/SKILL.md")
WHAT_TO_RETURN = """## What to return

The harness that called you supplies the record envelope (`source_file`, `pages`, `document_type`,
`document_id`, `supersedes`, `duplicate_of`) from upstream classification and validates your output with
this Skill's own validator (`docmess-validate/1`). You cannot run scripts here. Return exactly one JSON
object, `{"fields": {…}}`, and nothing before or after it. If the validator rejects it, you will be shown
its failure lines once. Fix the record; do not argue with the validator.
"""
VOCABULARY_INTRO = ("These are the names a field may have on each type. It is a vocabulary, not a list to fill: the rules above "
                    "decide which fields a document asserts, and where they disagree with this list, the rules win.")
VISION_USER = "source_file: {f}\npages: [1, 1]\ndocument_type: {t}\n\nThe image is the page image stored in this file, scanned at 200 DPI. Return the JSON object."
OCR_USER_HEAD = "source_file: {f}\npages: [1, 1]\ndocument_type: {t}\n\nTesseract 5.5.0 output, one OCR line per row: y, x, text | word confidences in order:\n"
OCR_ANCHOR = "## The shape of a field"
OCR_HEADING = "## Your input is OCR output, not the page"
PROMPT_NAMES = ["vision-system.md", "ocr-model-system.md", "vision-user.txt", "ocr-model-user.txt"]


def prompt_findings(root: Path) -> list[tuple[str, bool, Any]]:
    """AC-24 over a prompts directory, against the sources as committed."""
    out: list[tuple[str, bool, Any]] = []
    names = sorted(p.name for p in root.iterdir())
    out.append(("AC-24: prompts/ holds the four prompt files and manifest.json", names == sorted([*PROMPT_NAMES, "manifest.json"]), names))
    if names != sorted([*PROMPT_NAMES, "manifest.json"]):
        return out
    vision = (root / "vision-system.md").read_text()
    ocr = (root / "ocr-model-system.md").read_text()
    skill = (REPO / PROMPT_SOURCES[0]).read_text().splitlines(keepends=True)
    head = "".join(skill[4:152]) + WHAT_TO_RETURN + "".join(skill[166:])
    out.append(("AC-24: vision-system.md is SKILL.md without lines 1-4, with 153-166 replaced by the §4.7 'What to return' text",
                vision.startswith(head.rstrip("\n") + "\n") and "## Validate before you hand anything back" not in vision, len(head)))
    rest = vision[len(head.rstrip("\n")) + 1:]
    headings = re.findall(r"(?m)^## .*$", rest)
    out.append(("AC-24: ... followed by the envelope, vocabulary and schema sections, in that order",
                headings == ["## The record envelope", "## Field vocabulary by document type", "## The schema"], headings))
    envelope = "".join((REPO / PROMPT_SOURCES[2]).read_text().splitlines(keepends=True)[21:32])
    out.append(("AC-24: the envelope section holds classify-document/SKILL.md:22-32 and one sentence on the harness supplying it",
                rest.startswith("\n## The record envelope\n\n" + envelope + "\n") and "harness" in rest.split("## Field vocabulary")[0].split("```")[-1], ""))
    vocab = rest.split("## Field vocabulary by document type\n\n", 1)[-1].split("\n## The schema")[0]
    listed = {t: re.findall(r"`([a-z_]+)`", line.split(":", 1)[1]) for line in vocab.splitlines() if line.startswith("- `") for t in [line[3:].split("`")[0]]}
    out.append(("AC-24: the vocabulary section starts with the exact §4.7 sentence and lists the three static lists",
                vocab.startswith(VOCABULARY_INTRO + "\n\n") and {k: v for k, v in listed.items() if k != "out_of_scope"} == {k: v for k, v in FIELD_LISTS.items() if v}
                and "out_of_scope" in listed, {k: len(v) for k, v in listed.items()}))
    schema = (REPO / PROMPT_SOURCES[1]).read_text()
    out.append(("AC-24: the schema section is schema/extraction.schema.json byte-equal, in a json fence, last",
                vision.endswith("\n## The schema\n\n```json\n" + schema + ("" if schema.endswith("\n") else "\n") + "```\n"), len(schema)))
    start = ocr.find(OCR_HEADING)
    end = ocr.find(OCR_ANCHOR)
    section = ocr[start:end] if 0 <= start < end else ""
    out.append(("AC-24: ocr-model-system.md is vision-system.md plus exactly one section, inserted before '## The shape of a field'",
                bool(section) and ocr.replace(section, "", 1) == vision and ocr.count(OCR_HEADING) == 1, len(section)))
    numbers = set(re.findall(r"\d+", section))
    out.append(("AC-24: the OCR section says the lines are the view of a page it cannot see, and gives no threshold or number",
                "cannot see the page" in section and "look at the page" in section and numbers <= {"0", "100"}, sorted(numbers)))
    out.append(("AC-24: the user templates are the §4.7 text and neither includes document_id",
                (root / "vision-user.txt").read_text().rstrip("\n") == VISION_USER
                and (root / "ocr-model-user.txt").read_text().rstrip("\n") == OCR_USER_HEAD + "{lines}"
                and all("document_id" not in (root / n).read_text() for n in ("vision-user.txt", "ocr-model-user.txt")), ""))
    manifest = json.loads((root / "manifest.json").read_text())
    out.append(("AC-24: prompts/manifest.json hashes match the four files",
                manifest.get("files") == {n: sha256_file(root / n) for n in PROMPT_NAMES}, sorted(manifest.get("files", {}))))
    want = git("log", "-1", "--format=%H", "--", *PROMPT_SOURCES).stdout.strip()
    out.append(("AC-24: sources_commit equals git log -1 --format=%H -- <the three sources>", manifest.get("sources_commit") == want and bool(want), want[:12]))
    shown = {p: hashlib.sha256(subprocess.run(["git", "show", f"{want}:{p}"], cwd=REPO, capture_output=True).stdout).hexdigest() for p in PROMPT_SOURCES}
    out.append(("AC-24: each source sha256 equals that of git show <sources_commit>:<path>", manifest.get("sources") == shown, sorted(manifest.get("sources", {}))))
    return out


def check_prompts(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-24: the prompts rebuild byte-identically from the sources; the dirty-source refusal (T16)."""
    if not present(SCRIPTS / "vision_extract.py"):
        return
    vx = module("vision_extract")
    work = scratch_dir(scratch, "prompts")
    runs = []
    for name in ("a", "b"):
        done = script("vision_extract.py", "--write-prompts", "--out", str(work / name))
        runs.append(done)
        checks.add(f"--write-prompts --out <scratch>/{name} exits 0 and lists 5 files", done.returncode == 0 and len(done.stdout.splitlines()) == 5, first_line(done.stderr or done.stdout)[:90])
    same = sorted(p.name for p in (work / "a").iterdir()) == sorted(p.name for p in (work / "b").iterdir()) and all(
        (work / "a" / p.name).read_bytes() == (work / "b" / p.name).read_bytes() for p in (work / "a").iterdir())
    checks.add("AC-24: --write-prompts regenerates the prompts byte-identically", same)
    built = vx.build_prompts()
    checks.add("AC-24: the written files equal build_prompts() from the sources, byte for byte",
               all((work / "a" / n).read_text() == built[n] for n in PROMPT_NAMES))
    for name, ok, detail in prompt_findings(work / "a"):
        checks.add(name, ok, detail)

    refused = work / "refused"
    with patched(vx, "dirty_sources", lambda: ["skills/extract-to-schema/SKILL.md"]), quiet() as buf:
        code, msg = exits(lambda: vx.main(["--write-prompts", "--out", str(refused)]))
    line = first_line(msg or buf.getvalue())
    checks.add("AC-24: a dirty prompt source writes nothing and exits 1 with its line",
               code == 1 and line == "error: prompt sources differ from HEAD: skills/extract-to-schema/SKILL.md" and not refused.exists(), line[:90])

    committed = OUT / "prompts"
    if present(committed / "manifest.json"):
        for name, ok, detail in prompt_findings(committed):
            checks.add(f"{name} [committed]", ok, detail)
        checks.add("AC-24: the committed prompts equal a fresh rebuild [committed]", all((committed / n).read_text() == built[n] for n in PROMPT_NAMES))


# ------------------------------------------------------------------------------ the model runner, offline


MODEL_ROW_KEYS = ["ts", "ts_end", "wall_s", "run_id", "pipeline", "purpose", "seed", "source_file", "page", "page_sha256", "call", "attempt",
                  "retried", "http_status", "error_type", "request_id", "model_requested", "model_returned", "input_tokens", "output_tokens",
                  "cache_creation_input_tokens", "cache_read_input_tokens", "usd", "stop_reason", "max_tokens", "temperature",
                  "system_prompt_sha256", "user_prompt_sha256", "ocr_sha256", "validate_ok", "validate_errors", "envelope_keys_ignored", "load1",
                  "manifests_commit", "compare_rules_sha256"]
RUN_JSON_KEYS = ["run_id", "pipeline", "purpose", "seeds", "started_at", "finished_at", "git_head", "thresholds_sha256", "pixel_reference_sha256",
                 "prompt_sha256s", "image_id", "model_requested", "models_returned", "params", "sdk", "counts", "disclosures"]
RUN_JSON_TEST_KEYS = ["manifests_commit", "compare_rules_sha256", "compare_rules_commit", "guarded_commit", "rehearsal_commit", "guarded_changes_after_rehearsal"]
COUNT_KEYS = ["pages", "records", "failures_by_kind", "repairs", "retried_attempts", "resumed"]
DISCLOSURES = ["one API call per page (plus at most one repair turn), not the Cowork fan-out with classification",
               "document_type, document_id and the envelope are stamped from the manifest for every pipeline"]
CACHING = "prompt caching was on for the system prompt; usd is the cached cost; the uncached cost is recomputable from the four token columns and pricing.json"
STUB_MODEL = "claude-sonnet-5-5-20261201"
S1_LINE = "error: smoke cap: this attempt would be smoke row 11; stopping"
S3_LINE = "error: three consecutive api_error pages; stopping"
USAGE = {"input_tokens": 2010, "output_tokens": 410, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 6012}


def error_line(text: str) -> str:
    """The first 'error: ' line of a run's output (progress lines come before it)."""
    return next((x for x in (text or "").splitlines() if x.startswith("error: ")), "")


def load_validate() -> Any:
    spec = importlib.util.spec_from_file_location("docmess_validate_check", REPO / "skills" / "extract-to-schema" / "scripts" / "validate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ocr_turn(f: str, t: str, ocr: dict[str, Any]) -> str:
    """§4.7's layer A user turn, restated: header, then y=0340 x=0210 | text | confs per OCR line."""
    lines = "\n".join(f"y={ln['y']:04d} x={ln['x']:04d} | {ln['text']} | {' '.join(map(str, ln['confs']))}" for ln in ocr["lines"])
    return OCR_USER_HEAD.format(f=f, t=t) + lines


class Stub:
    """A transport: scripted replies in order, then valid ones built from the declared fields. Records every request."""

    def __init__(self, vx: Any, entries: dict[str, dict], script: list[Any] | None = None, model: str = STUB_MODEL) -> None:
        self.vx, self.entries, self.script, self.model = vx, entries, list(script or []), model
        self.requests: list[dict[str, Any]] = []

    def valid(self, name: str) -> str:
        e = self.entries.get(name, {"fields": {}})
        return json.dumps({"fields": {k: {"value": d["value"], "confidence": "high", "evidence": "page 1, stub"} for k, d in e["fields"].items() if d.get("value") is not None}})

    def ok(self, text: str, model: str | None = None) -> Any:
        return self.vx.Reply(200, text, model or self.model, dict(USAGE), "end_turn", "req_stub")

    def __call__(self, request: dict[str, Any]) -> Any:
        self.requests.append(json.loads(json.dumps(request)))
        name = request["messages"][0]["content"][-1]["text"].split("\n", 1)[0].removeprefix("source_file: ")
        step = self.script.pop(0) if self.script else None
        if step is None:
            return self.ok(self.valid(name))
        if isinstance(step, int):
            return self.vx.Reply(step, error_type="overloaded_error" if step == 529 else "api_error", request_id="req_err")
        if isinstance(step, tuple):
            return self.vx.Reply(step[0], error_type="rate_limit_error", retry_after=step[1])
        if isinstance(step, dict):
            return self.ok(step.get("text", self.valid(name)), step.get("model"))
        return self.ok(step)


class ModelBench:
    """A scratch scorecard/ocr-compare with real prompts, pricing and a seed 42 fixture tree, OCR included."""

    def __init__(self, scratch: Path, name: str) -> None:
        import scan_key

        vx = module("vision_extract")
        self.vx = vx
        self.root = scratch_dir(scratch, name)
        self.out = self.root / "ocr-compare"
        with patched(vx, "dirty_sources", lambda: []):
            vx.write_prompts(self.out / "prompts")
        shutil.copyfile(OUT / "pricing.json", self.out / "pricing.json")
        self.write("tesseract-image.json", {"image_id": FAKE_IMAGE})
        manifest = json.loads((REPO / "corpus" / "manifest.json").read_text())
        self.entries = {e["source_file"]: e for e in scan_key.scan_only(manifest)}
        self.names = sorted(self.entries)
        self.fx = self.root / "fx"
        (self.fx / "42").mkdir(parents=True)
        (self.fx / "42" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        self.refs = {f"{n}#1": hashlib.sha256(f"42/{n}".encode()).hexdigest() for n in self.names}
        (self.fx / "42" / "scan-pixels.sha256").write_text("".join(f"{v}  {k}\n" for k, v in sorted(self.refs.items())))
        self.write("thresholds.json", {"rules_sha256": sha256_file(SCRIPTS / "ocr_regex.py"), "thresholds": {"t_high": 85, "t_low": 40},
                                       "psm": {"chosen": 4}, "pages": {f"42/{k}": v for k, v in self.refs.items()}})
        for n in self.names:
            path = self.out / "ocr" / "42" / f"{Path(n).stem}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(synthetic_page(self.entries[n], 42, self.refs[f"{n}#1"], FAKE_IMAGE, 4), indent=1) + "\n")
        (self.out / "calls.jsonl").write_text("")
        self.manifest = json.loads((self.out / "prompts" / "manifest.json").read_text())

    def write(self, rel: str, obj: Any) -> None:
        (self.out / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.out / rel).write_text(json.dumps(obj, indent=2) + "\n")

    def stub(self, script: list[Any] | None = None, model: str = STUB_MODEL) -> Stub:
        return Stub(self.vx, self.entries, script, model)

    def rows(self) -> list[dict[str, Any]]:
        return [json.loads(x) for x in (self.out / "calls.jsonl").read_text().splitlines() if x.strip()]

    def run(self, argv: list[str], stub: Stub, sleeps: list[float] | None = None, relocate_to: Path | None = None) -> tuple[int | None, str]:
        pf = module("ocr_preflight")
        pp = module("page_pixels")
        from PIL import Image

        def scan(purpose: str, seed: int, name: str, root: Any = None) -> Any:
            return Image.new("L", (16, 12), color=sum(name.encode()) % 256)

        with contextlib.ExitStack() as st:
            if relocate_to is None:
                st.enter_context(relocated(self.out))
            st.enter_context(patched(pf, "image_id", lambda: FAKE_IMAGE))
            st.enter_context(patched(pp, "verified_scan", scan))
            buf = st.enter_context(quiet())
            code, msg = exits(lambda: self.vx.main(argv, transport=stub, sleep=(sleeps.append if sleeps is not None else (lambda s: None))))
        return code, (msg + "\n" + buf.getvalue()) if msg else buf.getvalue()

    def tuning(self, pipeline: str, run_id: str, *extra: str) -> list[str]:
        return ["--pipeline", pipeline, "--purpose", "tuning", "--run-id", run_id, "--corpus-root", str(self.fx), "--seed", "42",
                "--out", str(self.root / "runs"), *extra]


def row_findings(rows: list[dict[str, Any]], pricing: dict[str, Any]) -> list[str]:
    """AC-30 over ledger rows: every key, wall_s from ts and ts_end within 1 ms, usd by formula within $0.000001."""
    pf = module("ocr_preflight")
    p = pricing["per_mtok"]
    problems = []
    for r in rows:
        if list(r) != MODEL_ROW_KEYS and set(MODEL_ROW_KEYS) - set(r):
            problems.append(f"keys missing {sorted(set(MODEL_ROW_KEYS) - set(r))}")
        wall = (pf.parse_ms(r["ts_end"]) - pf.parse_ms(r["ts"])) / 1000
        if abs(wall - r["wall_s"]) > 0.001:
            problems.append(f"{r['source_file']}: wall_s {r['wall_s']} != {wall}")
        cost = (r["input_tokens"] * p["input"] + r["cache_creation_input_tokens"] * p["cache_write_5m"] + r["cache_read_input_tokens"] * p["cache_read"]
                + r["output_tokens"] * p["output"]) / 1e6
        if abs(cost - r["usd"]) > 1e-6:
            problems.append(f"{r['source_file']}: usd {r['usd']} != {cost}")
    return problems


def check_model(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-25 (T16, T17), AC-27 (T17), AC-8 S1, AC-10, AC-29, AC-31 and AC-28 (T18), with a stub transport."""
    if not present(SCRIPTS / "vision_extract.py"):
        return
    import scan_key

    vx = module("vision_extract")
    pp = module("page_pixels")
    from PIL import Image

    # AC-25: the request shape, on a synthetic page.
    bench = ModelBench(scratch, "model-request")
    prompts = vx.load_prompts(bench.out / "prompts")
    name = next(n for n in bench.names if bench.entries[n]["document_type"] == "invoice")
    image = Image.new("L", (40, 30), color=200)
    png = pp.png_bytes(image)
    page = {"seed": 42, "entry": bench.entries[name], "page_sha256": scan_key.pixel_sha256(image), "png": png}
    req = vx.build_request(page, "vision", prompts)
    checks.add("AC-25: model claude-sonnet-5-5, max_tokens 4096, no temperature and no thinking",
               req.get("model") == MODEL and req.get("max_tokens") == 4096 and "temperature" not in req and "thinking" not in req, sorted(req))
    checks.add("AC-25: one system text block, the committed prompt, with cache_control ephemeral",
               req["system"] == [{"type": "text", "text": prompts["vision-system.md"], "cache_control": {"type": "ephemeral"}}])
    content = req["messages"][0]["content"]
    img = [b for b in content if b["type"] == "image"]
    decoded = Image.open(io.BytesIO(base64.b64decode(img[0]["source"]["data"]))) if img else None
    checks.add("AC-25: vision has one image/png base64 block whose decoded pixels hash to page_sha256",
               len(img) == 1 and img[0]["source"]["type"] == "base64" and img[0]["source"]["media_type"] == "image/png"
               and scan_key.pixel_sha256(decoded) == page["page_sha256"])
    texts = [b["text"] for b in content if b["type"] == "text"]
    checks.add("AC-25: ... then the vision-user.txt text, and no text block contains document_id",
               texts == [VISION_USER.format(f=name, t="invoice")] and len(req["messages"]) == 1 and not any("document_id" in t for t in texts), texts[0][:60].replace("\n", "\\n") if texts else None)
    ocr = json.loads((bench.out / "ocr" / "42" / f"{Path(name).stem}.json").read_text())
    req = vx.build_request({"seed": 42, "entry": bench.entries[name], "page_sha256": "0" * 64, "ocr": ocr}, "ocr_model", prompts)
    content = req["messages"][0]["content"]
    checks.add("AC-25: layer A sends the text block only, the OCR user turn, under ocr-model-system.md",
               [b["type"] for b in content] == ["text"] and content[0]["text"] == ocr_turn(name, "invoice", ocr)
               and req["system"][0]["text"] == prompts["ocr-model-system.md"] and "document_id" not in content[0]["text"])

    # AC-25: the constructor, through a patch of anthropic itself (never the network, never .env).
    import types

    made: list[dict[str, Any]] = []
    fake = types.ModuleType("anthropic")
    fake.Anthropic = lambda **kw: made.append(kw) or "client"
    saved = sys.modules.get("anthropic")
    sys.modules["anthropic"] = fake
    try:
        with patched(vx, "load_key", lambda: "test-key-not-real"):
            ORIGINALS["make_client"]()
    finally:
        if saved is None:
            sys.modules.pop("anthropic", None)
        else:
            sys.modules["anthropic"] = saved
    checks.add("AC-25: the client is constructed with max_retries=0 and timeout=300",
               len(made) == 1 and made[0].get("max_retries") == 0 and made[0].get("timeout") == 300, sorted(made[0]) if made else made)
    checks.add("anthropic is imported lazily: vision_extract imports no anthropic at module level",
               not re.search(r"(?m)^(import anthropic|from anthropic)", (SCRIPTS / "vision_extract.py").read_text()))
    check_model_runs(scratch, checks)
    check_model_evidence(checks)


def check_model_runs(scratch: Path, checks: Checks) -> None:
    """The runner's call path and control logic, end to end with a stub transport (T17, T18)."""
    validate = load_validate()
    vx = module("vision_extract")

    # AC-27 (i): non-JSON, then valid.
    bench = ModelBench(scratch, "model-repair")
    stub = bench.stub(["Sure! Here is the record you asked for."])
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "2"), stub)
    rows = bench.rows()
    first = bench.names[0]
    run_dir = bench.root / "runs" / "fixture-vision-1"
    records = json.loads((run_dir / "42.json").read_text()) if (run_dir / "42.json").is_file() else []
    repair = stub.requests[1]["messages"] if len(stub.requests) > 1 else []
    want = "Your reply was not one JSON object: Expecting value: line 1 column 1 (char 0). Return only the JSON object."
    checks.add("AC-27: a non-JSON reply gets one repair turn in the same conversation, with the JSON error text",
               code in (None, 0) and len(repair) == 3 and repair[1] == {"role": "assistant", "content": "Sure! Here is the record you asked for."}
               and repair[2] == {"role": "user", "content": want}, (code, msg.strip()[-80:]))
    page_rows = [(r["call"], r["attempt"], r["validate_ok"]) for r in rows if r["source_file"] == first]
    checks.add("AC-27: ... the ledger has primary (validate_ok false) then repair (validate_ok true), and the record is written",
               page_rows == [("primary", 1, False), ("repair", 1, True)] and [r["source_file"] for r in records] == bench.names[:2], page_rows)
    info = json.loads((run_dir / "run.json").read_text()) if (run_dir / "run.json").is_file() else {}
    checks.add("AC-28: a finished tuning run.json has the §4.10 keys, finished_at, and the three model disclosures",
               list(info) == RUN_JSON_KEYS and info.get("finished_at") and info.get("disclosures") == [*DISCLOSURES, CACHING], sorted(set(info) ^ set(RUN_JSON_KEYS)))
    checks.add("AC-28: run.json counts match: 2 pages, 2 records, 1 repair, no failures; params carry cache_control ephemeral",
               info.get("counts") == {"pages": 2, "records": 2, "failures_by_kind": {}, "repairs": 1, "retried_attempts": 0, "resumed": 0}
               and info.get("params", {}).get("cache_control") == "ephemeral" and info.get("models_returned") == [STUB_MODEL], info.get("counts"))
    last = {}
    for r in rows:
        last[r["source_file"]] = r
    checks.add("AC-28: a page has a record exactly when its last ledger row has validate_ok true",
               {n for n, r in last.items() if r["validate_ok"]} == {r["source_file"] for r in records})

    # AC-27 (ii): invalid twice -> a failures entry, no record, no third call.
    bench = ModelBench(scratch, "model-invalid")
    inv = next(n for n in bench.names if bench.entries[n]["document_type"] == "invoice")
    k = bench.names.index(inv)
    bad = json.dumps({"fields": {"total_due": {"value": None, "confidence": "unreadable", "evidence": "page 1", "reason": "cropped"}}})
    stub = bench.stub([None] * k + [bad, bad])
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", str(k + 1)), stub)
    e = bench.entries[inv]
    record = {"source_file": inv, "pages": [1, 1], "document_type": "invoice", "document_id": e["document_id"], "supersedes": None, "duplicate_of": None,
              "fields": json.loads(bad)["fields"]}
    validator = validate.DocMessValidator(json.loads((REPO / "schema" / "extraction.schema.json").read_text()))
    errs = sorted(validator.iter_errors(record), key=lambda x: [str(p) for p in x.absolute_path])
    want = "\n".join([f"{validate.FINGERPRINT}  1 records  <in-process>", *[f"  FAIL  {validate.describe(x, 0)}" for x in errs],
                      "Fix the record; return only the corrected JSON object."])
    got = stub.requests[k + 1]["messages"][2]["content"] if len(stub.requests) > k + 1 else ""
    checks.add("AC-27: a schema failure's repair turn is validate.py's fingerprint line and describe() lines, then the fix sentence",
               got == want and "FAIL  $[0].fields.total_due: this shape is not one of the three legal ones" in got, got.splitlines()[1][:80] if got else None)
    run_dir = bench.root / "runs" / "fixture-vision-1"
    failures = json.loads((run_dir / "42.failures.json").read_text()) if (run_dir / "42.failures.json").is_file() else []
    records = json.loads((run_dir / "42.json").read_text()) if (run_dir / "42.json").is_file() else []
    checks.add("AC-27: invalid twice gives a validation failures entry and no record, after exactly two calls for the page",
               code in (None, 0) and len(stub.requests) == k + 2 and [f["kind"] for f in failures] == ["validation"] and inv not in [r["source_file"] for r in records]
               and failures[0]["ledger_ts"] == [r["ts"] for r in bench.rows() if r["source_file"] == inv], (len(stub.requests), [f["kind"] for f in failures]))

    # AC-8: S1, from 7 smoke rows.
    bench = ModelBench(scratch, "model-smoke")
    (bench.out / "calls.jsonl").write_text("".join(json.dumps({"purpose": "smoke", "run_id": "smoke", "seed": 42, "source_file": f"old{i}.pdf", "ts": "2026-12-07T00:00:00.000Z"}) + "\n" for i in range(7)))
    stub = bench.stub([529, "not json", 529, 529, 529])
    sleeps: list[float] = []
    argv = ["--pipeline", "vision", "--purpose", "smoke", "--run-id", "smoke", "--corpus-root", str(bench.fx), "--seed", "42", "--limit", "2", "--out", str(bench.root / "smoke-runs")]
    code, msg = bench.run(argv, stub, sleeps)
    rows = bench.rows()
    new = [(r["call"], r["attempt"], r["http_status"]) for r in rows[7:]]
    checks.add("AC-8: S1 -- from 7 smoke rows, rows 8, 9 and 10 are logged, then the S1 line, after 3 calls, exit 1",
               code == 1 and error_line(msg) == S1_LINE and len(stub.requests) == 3 and new == [("primary", 1, 529), ("primary", 2, 200), ("repair", 1, 529)]
               and sum(1 for r in rows if r["purpose"] == "smoke") == 10, (code, error_line(msg)[:60], len(stub.requests), new))

    # AC-29: retry-after, backoff, api_error, S3.
    bench = ModelBench(scratch, "model-retry")
    stub = bench.stub([(429, 7.0)] + [529] * 7 + [529] * 8 + [503] * 8)
    sleeps = []
    with patched(vx, "jitter", lambda: 0.5):
        code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "4"), stub, sleeps)
    rows = bench.rows()
    checks.add("AC-29: a 429 with retry-after 7 waits 7 s; 529s without it wait 5*2^(k-1) s (+ jitter < 1 s), capped at 300",
               sleeps[:7] == [7.0, 10.5, 20.5, 40.5, 80.5, 160.5, 300.5], sleeps[:7])
    checks.add("AC-29: each failed attempt is a retried: true row with zero tokens", len(rows) == 24 and all(r["retried"] and not any(r[t] for t in USAGE) and r["usd"] == 0 for r in rows), len(rows))
    run_dir = bench.root / "runs" / "fixture-vision-1"
    failures = json.loads((run_dir / "42.failures.json").read_text()) if (run_dir / "42.failures.json").is_file() else []
    checks.add("AC-29: after 8 failed attempts each page gets an api_error entry; three in a row print S3 and exit 2",
               code == 2 and error_line(msg) == S3_LINE and [f["kind"] for f in failures] == ["api_error"] * 3 and len(stub.requests) == 24, (code, error_line(msg)[:60]))
    info = json.loads((run_dir / "run.json").read_text()) if (run_dir / "run.json").is_file() else {}
    checks.add("AC-28: a stopped run still writes run.json, with finished_at null and its counts",
               info.get("finished_at") is None and info.get("counts", {}).get("failures_by_kind") == {"api_error": 3} and info["counts"]["retried_attempts"] == 24)
    stub = bench.stub()
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "3", "--resume"), stub)
    checks.add("AC-29: an api_error page is never called again (--resume makes zero calls over the three)", code in (None, 0) and stub.requests == [], (code, len(stub.requests)))
    bench4 = ModelBench(scratch, "model-4xx")
    stub = bench4.stub([400])
    code, msg = bench4.run(bench4.tuning("vision", "fixture-vision-1", "--limit", "2"), stub)
    checks.add("§4.8: any other 4xx stops the run immediately, after logging its row", code == 1 and error_line(msg).startswith("error: HTTP 400") and len(stub.requests) == 1 and len(bench4.rows()) == 1, error_line(msg)[:70])
    bench5 = ModelBench(scratch, "model-prefix")
    stub = bench5.stub([{"model": "claude-opus-5"}])
    code, msg = bench5.run(bench5.tuning("vision", "fixture-vision-1", "--limit", "2"), stub)
    checks.add("§4.8: a model_returned not starting claude-sonnet-5-5 stops the run after its row is logged",
               code == 4 and error_line(msg) == "error: model_returned claude-opus-5 does not start with claude-sonnet-5-5; stopping" and len(bench5.rows()) == 1, error_line(msg)[:80])

    # AC-10: the four resume states, then a deleted record.
    bench = ModelBench(scratch, "model-resume")
    n0, n1, n2, n3 = bench.names[:4]
    run_dir = bench.root / "runs" / "fixture-vision-1"

    def seeded(name: str, ts: str, ok: bool | None, run_id: str = "fixture-vision-1", pipeline: str = "vision", purpose: str = "tuning") -> dict[str, Any]:
        return {**{k: None for k in MODEL_ROW_KEYS}, "ts": ts, "ts_end": ts, "run_id": run_id, "pipeline": pipeline, "purpose": purpose, "seed": 42,
                "source_file": name, "call": "primary", "attempt": 1, "retried": False, "http_status": 200, "validate_ok": ok}

    ledger = [seeded(n2, "2026-12-07T01:00:00.000Z", True), seeded(n3, "2026-12-07T01:01:00.000Z", False), seeded(n3, "2026-12-07T01:01:30.000Z", False),
              seeded(n1, "2026-12-07T01:02:00.000Z", False)]
    (bench.out / "calls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ledger))
    e2 = bench.entries[n2]
    run_dir.mkdir(parents=True)
    (run_dir / "42.json").write_text(json.dumps([{"source_file": n2, "pages": [1, 1], "document_type": e2["document_type"], "document_id": e2["document_id"],
                                                  "supersedes": None, "duplicate_of": None, "fields": {}}], indent=2) + "\n")
    (run_dir / "42.failures.json").write_text(json.dumps([{"source_file": n3, "page_sha256": bench.refs[f"{n3}#1"], "kind": "validation", "detail": "x",
                                                           "ledger_ts": ["2026-12-07T01:01:00.000Z", "2026-12-07T01:01:30.000Z"]}], indent=2) + "\n")
    stub = bench.stub()
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "4", "--resume"), stub)
    called = [r["messages"][0]["content"][-1]["text"].split("\n", 1)[0].removeprefix("source_file: ") for r in stub.requests]
    failures = json.loads((run_dir / "42.failures.json").read_text())
    interrupted = [f for f in failures if f["kind"] == "interrupted"]
    info = json.loads((run_dir / "run.json").read_text())
    checks.add("AC-10: --resume calls exactly the page with no ledger row", code in (None, 0) and called == [n0], (code, called))
    checks.add("AC-10: the page with a primary row but no outcome gets an interrupted entry carrying its ledger ts, and is not called",
               [f["source_file"] for f in interrupted] == [n1] and interrupted[0]["ledger_ts"] == ["2026-12-07T01:02:00.000Z"], [f["source_file"] for f in interrupted])
    checks.add("AC-10: run.json resumed counts both (1 interrupted + 1 called)", info["counts"]["resumed"] == 2, info["counts"])
    records = json.loads((run_dir / "42.json").read_text())
    (run_dir / "42.json").write_text(json.dumps([r for r in records if r["source_file"] != n2], indent=2) + "\n")
    before = bench.rows()
    stub = bench.stub()
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "4", "--resume"), stub)
    info = json.loads((run_dir / "run.json").read_text())
    after = json.loads((run_dir / "42.json").read_text()) + json.loads((run_dir / "42.failures.json").read_text())
    checks.add("AC-10: after a record is deleted, --resume calls nothing, stops with the removed-outcome line (exit 1), reports resumed 0, and the gap stays visible",
               code == 1 and error_line(msg) == removed_line(f"42/{n2}#1", "fixture-vision-1", "vision") and stub.requests == [] and bench.rows() == before
               and info["counts"]["resumed"] == 0 and n2 not in [x["source_file"] for x in after], (code, error_line(msg)[:70], len(stub.requests), info["counts"]["resumed"]))

    # The ledger key is (run_id, pipeline, seed, source_file): both smoke pipelines share the run id smoke.
    bench = ModelBench(scratch, "model-smoke-pipelines")
    x = bench.names[0]
    (bench.out / "calls.jsonl").write_text(json.dumps(seeded(x, "2026-12-07T01:00:00.000Z", True, "smoke", "vision", "smoke")) + "\n")
    stub = bench.stub()
    out = bench.root / "smoke-runs-ocr"
    code, msg = bench.run(["--pipeline", "ocr_model", "--purpose", "smoke", "--run-id", "smoke", "--corpus-root", str(bench.fx), "--seed", "42",
                           "--limit", "1", "--out", str(out)], stub)
    records = json.loads((out / "smoke" / "42.json").read_text()) if (out / "smoke" / "42.json").is_file() else []
    failures = json.loads((out / "smoke" / "42.failures.json").read_text()) if (out / "smoke" / "42.failures.json").is_file() else []
    mine = [(r["pipeline"], r["call"], r["attempt"]) for r in bench.rows() if r["run_id"] == "smoke" and r["source_file"] == x]
    checks.add("ledger key: a vision smoke row for page X does not count as the ocr_model smoke run's; the ocr_model run calls the stub once for X and writes its record",
               code in (None, 0) and len(stub.requests) == 1 and [b["type"] for b in stub.requests[0]["messages"][0]["content"]] == ["text"]
               and [r["source_file"] for r in records] == [x] and failures == [] and mine == [("vision", "primary", 1), ("ocr_model", "primary", 1)],
               (code, len(stub.requests), [r["source_file"] for r in records], [f["kind"] for f in failures], mine))

    # A page with this run's rows and no outcome that is not the last page attempted is never skipped silently.
    bench = ModelBench(scratch, "model-removed")
    m0, m1, m2 = bench.names[:3]
    (bench.out / "calls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [seeded(m0, "2026-12-07T01:00:00.000Z", True),
                                                                                  seeded(m1, "2026-12-07T01:01:00.000Z", True)]))
    before = bench.rows()
    stub = bench.stub()
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "3", "--resume"), stub)
    run_dir = bench.root / "runs" / "fixture-vision-1"
    written = sorted(p.name for p in run_dir.glob("42*.json")) if run_dir.is_dir() else []
    lines = msg.splitlines()
    checks.add("AC-10: rows but no outcome on a page that is not the last attempted stops the run (exit 1) before any call or write, naming the page",
               code == 1 and error_line(msg) == removed_line(f"42/{m0}#1", "fixture-vision-1", "vision") and f"  42/{m0}#1" in lines and f"  42/{m1}#1" not in lines
               and stub.requests == [] and bench.rows() == before and written == [], (code, error_line(msg)[:70], len(stub.requests), written))
    (bench.out / "calls.jsonl").write_text(json.dumps(seeded(m1, "2026-12-07T01:01:00.000Z", True)) + "\n")
    shutil.rmtree(run_dir, ignore_errors=True)
    stub = bench.stub()
    code, msg = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "3", "--resume"), stub)
    failures = json.loads((run_dir / "42.failures.json").read_text()) if (run_dir / "42.failures.json").is_file() else []
    called = [r["messages"][0]["content"][-1]["text"].split("\n", 1)[0].removeprefix("source_file: ") for r in stub.requests]
    checks.add("AC-10: ... while the last page attempted alone gets its interrupted entry and the pages with no rows are called",
               code in (None, 0) and [(f["source_file"], f["kind"]) for f in failures] == [(m1, "interrupted")] and called == [m0, m2], (code, called, [f["kind"] for f in failures]))

    check_model_test(scratch, checks)


def removed_line(key: str, run_id: str, pipeline: str) -> str:
    return (f"error: {key} has ledger rows for run {run_id} ({pipeline}) but no record or failures entry, "
            f"and is not the last page the run attempted; a removed outcome is never re-called; stopping")


def check_model_test(scratch: Path, checks: Checks) -> None:
    """AC-31's S2 on a purpose:test run, through the preflight bench (220 pages, every probe passing)."""
    vx = module("vision_extract")
    bench = Bench(scratch, "model-s2")
    with patched(vx, "dirty_sources", lambda: []):
        vx.write_prompts(bench.out / "prompts")
    shutil.copyfile(OUT / "pricing.json", bench.out / "pricing.json")
    import scan_key

    entries = {e["source_file"]: e for m in scan_key.load_test_manifests(require_committed=False).values() for e in scan_key.scan_only(m)}
    mb = ModelBench.__new__(ModelBench)
    mb.vx, mb.entries, mb.out = vx, entries, bench.out
    stub = Stub(vx, entries, [{"model": "claude-sonnet-5-5-a"}, {"model": "claude-sonnet-5-5-b"}])
    with bench.probes():
        code, msg = mb.run(["--pipeline", "vision", "--purpose", "test", "--run-id", "vision-1"], stub, relocate_to=bench.out)
    rows = [r for r in pf_rows(bench.out) if r.get("purpose") == "test"]
    checks.add("AC-31: a second test call returning a different model_returned logs its row, prints S2, makes no further call, exits 4",
               code == 4 and error_line(msg) == "error: model_returned claude-sonnet-5-5-b != claude-sonnet-5-5-a (first purpose:test row); stopping"
               and len(stub.requests) == 2 and [r["model_returned"] for r in rows] == ["claude-sonnet-5-5-a", "claude-sonnet-5-5-b"], (code, error_line(msg)[:70], len(stub.requests)))
    checks.add("AC-12: purpose:test rows carry manifests_commit and compare_rules_sha256 from the preflight stamps",
               bool(rows) and all(r["manifests_commit"] and re.fullmatch(r"[0-9a-f]{64}", r["compare_rules_sha256"] or "") for r in rows), rows[0]["compare_rules_sha256"][:12] if rows else None)
    timing = [json.loads(x) for x in (bench.out / "timing.jsonl").read_text().splitlines() if x.strip()]
    checks.add("§4.10: a test run writes a pass: run timing row for each finished page (none for the page S2 stopped), wall_s the attempts' sum",
               len(timing) == 1 and all(t["pass"] == "run" and t["stage"] == "vision" and t["run_id"] == "vision-1" and t["retried"] is False for t in timing)
               and timing[0]["wall_s"] == round(rows[0]["wall_s"], 3), len(timing))
    info = json.loads((bench.out / "runs" / "vision-1" / "run.json").read_text()) if (bench.out / "runs" / "vision-1" / "run.json").is_file() else {}
    want = RUN_JSON_KEYS[:7] + RUN_JSON_TEST_KEYS + RUN_JSON_KEYS[7:]
    checks.add("AC-28: a test run.json has the §4.10 keys including the test stamps, R and the guarded changes",
               list(info) == want and info.get("guarded_commit") == bench.guarded and info.get("compare_rules_commit") == COMPARE_COMMIT, sorted(set(info) ^ set(want)))


def pf_rows(out: Path) -> list[dict[str, Any]]:
    path = out / "calls.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.is_file() else []


def check_ledger(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-30, AC-34 and AC-43 on stub rows (T17); the committed-ledger assertions arrive with T19."""
    if not present(SCRIPTS / "vision_extract.py"):
        return
    bench = ModelBench(scratch, "ledger")
    pricing = json.loads((bench.out / "pricing.json").read_text())
    code_v, msg_v = bench.run(bench.tuning("vision", "fixture-vision-1", "--limit", "3"), bench.stub([529, "nope"]))
    code_o, msg_o = bench.run(bench.tuning("ocr_model", "fixture-ocr-model-1", "--limit", "3"), bench.stub())
    rows = bench.rows()
    checks.add("stub runs: vision (a 529, a repair: 5 rows) and ocr_model (3 rows) over 3 pages each exit 0", code_v in (None, 0) and code_o in (None, 0) and len(rows) == 8,
               (code_v, code_o, len(rows), (msg_v or msg_o).strip()[-60:]))
    checks.add("AC-30: every row has every §4.9 key, in order", all(list(r) == MODEL_ROW_KEYS for r in rows), sorted(set(MODEL_ROW_KEYS) ^ set(rows[0])) if rows else None)
    problems = row_findings(rows, pricing)
    checks.add("AC-30: wall_s equals ts_end - ts within 1 ms and usd equals the §4.9 formula within $0.000001", not problems and any(r["usd"] > 0 for r in rows), problems[:2])
    checks.add("AC-30: temperature is 'default', max_tokens 4096, model_requested claude-sonnet-5-5 on every row",
               all((r["temperature"], r["max_tokens"], r["model_requested"]) == ("default", 4096, MODEL) for r in rows))
    checks.add("AC-12: non-test rows have manifests_commit and compare_rules_sha256 null", all(r["manifests_commit"] is None and r["compare_rules_sha256"] is None for r in rows))
    files = bench.manifest["files"]
    checks.add("AC-43: each row's system_prompt_sha256 is prompts/manifest.json's hash for its pipeline's system prompt",
               all(r["system_prompt_sha256"] == files["vision-system.md" if r["pipeline"] == "vision" else "ocr-model-system.md"] for r in rows))
    layer_a = [r for r in rows if r["pipeline"] == "ocr_model"]
    bad = []
    for r in layer_a:
        path = bench.out / "ocr" / "42" / f"{Path(r['source_file']).stem}.json"
        ocr = json.loads(path.read_text())
        turn = ocr_turn(r["source_file"], bench.entries[r["source_file"]]["document_type"], ocr)
        if r["ocr_sha256"] != sha256_file(path) or r["user_prompt_sha256"] != hashlib.sha256(turn.encode()).hexdigest():
            bad.append(r["source_file"])
    checks.add("AC-34: each layer A row's ocr_sha256 is its OCR file's, and the user turn rebuilt from that file matches user_prompt_sha256",
               len(layer_a) == 3 and not bad, bad[:2])
    vision = [r for r in rows if r["pipeline"] == "vision"]
    checks.add("vision rows carry ocr_sha256 null, and the user turn hash of the vision template",
               all(r["ocr_sha256"] is None and r["user_prompt_sha256"] == hashlib.sha256(VISION_USER.format(f=r["source_file"], t=bench.entries[r["source_file"]]["document_type"]).encode()).hexdigest() for r in vision))
    check_ledger_evidence(checks)


# ------------------------------------------------------------------------------ evidence, once it exists


def ledger_rows() -> list[dict[str, Any]]:
    path = OUT / "calls.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.is_file() else []


def test_pages() -> dict[int, list[dict[str, Any]]]:
    import scan_key

    return {s: scan_key.scan_only(m) for s, m in scan_key.load_test_manifests(require_committed=False).items()}


def run_info(run_id: str) -> dict[str, Any] | None:
    path = OUT / "runs" / run_id / "run.json"
    return json.loads(path.read_text()) if path.is_file() else None


def ms(stamp: str) -> int:
    return module("ocr_preflight").parse_ms(stamp)


def commit_time(sha: str) -> int:
    return int(git("show", "-s", "--format=%ct", sha).stdout.strip() or 0) * 1000


def ancestor(a: str, b: str) -> bool:
    return bool(a and b) and git("merge-base", "--is-ancestor", a, b).returncode == 0


def on_origin(sha: str) -> bool:
    return bool(sha) and any(x.strip().startswith("origin/") for x in git("branch", "-r", "--contains", sha).stdout.splitlines())


def commit_names() -> dict[str, str]:
    """A, A* and R per spec §3, from HEAD's history ('' when not there yet)."""
    a = git("log", "--diff-filter=A", "--format=%H", "--", "scorecard/ocr-compare/thresholds.json").stdout.split()
    r = git("log", "--diff-filter=A", "--format=%H", "--", "scorecard/ocr-compare/runs/fixture-*").stdout.split()
    return {"A": a[-1] if a else "", "A*": git("log", "-1", "--format=%H", "--", *GUARDED).stdout.strip(), "R": r[-1] if r else ""}


def check_ledger_evidence(checks: Checks) -> None:
    """AC-36 always; AC-10, AC-12, AC-30, AC-31, AC-32, AC-33 and AC-42 over the committed calls.jsonl."""
    tracked = git("ls-files", "scorecard/ocr-compare", "docker").stdout.split()
    if tracked:
        hits = [p for p in tracked if (REPO / p).is_file() and b"sk-ant-" in (REPO / p).read_bytes()]
        checks.add("AC-36: no tracked file under scorecard/ocr-compare/ or docker/ contains sk-ant-", not hits, hits[:3])
    else:
        skip("tracked files under scorecard/ocr-compare/ and docker/ (AC-36)")
    rows = ledger_rows()
    if not present(OUT / "calls.jsonl"):
        return
    env = REPO / ".env"
    if env.is_file():
        values = [line.split("=", 1)[1].strip().strip("'\"") for line in env.read_text().splitlines() if line.strip().removeprefix("export ").startswith("ANTHROPIC_API_KEY=")]
        leaked = [p for p in tracked if values and values[0] and (REPO / p).is_file() and values[0].encode() in (REPO / p).read_bytes()]
        checks.add("AC-36: no tracked file holds the .env key value (the value is never printed)", not leaked, f"{len(leaked)} files")
    else:
        skip(".env (AC-36 value scan)")

    pricing = json.loads((OUT / "pricing.json").read_text())
    problems = row_findings(rows, pricing)
    checks.add("AC-30: every committed ledger row has every §4.9 key; wall_s and usd recompute", not problems, problems[:2] or len(rows))
    infos = {rid: run_info(rid) for rid in TEST_RUN_IDS}

    def own_stamps(run_id: Any, item: dict[str, Any]) -> bool:
        """item's manifests_commit and compare_rules_sha256 are those of run_id's evidence set."""
        s = SET_OF.get(run_id)
        return bool(s) and (item.get("manifests_commit"), item.get("compare_rules_sha256")) == (s["manifests_commit"], s["rules_sha256"])

    bad12 = [r["ts"] for r in rows if r.get("purpose") == "test" and not (
        own_stamps(r.get("run_id"), r) and own_stamps(r.get("run_id"), infos.get(r.get("run_id")) or {}))]
    bad12 += [r["ts"] for r in rows if r.get("purpose") != "test" and (r.get("manifests_commit") is not None or r.get("compare_rules_sha256") is not None)]
    checks.add("AC-12: test rows carry their evidence set's manifests_commit and rules sha, as their run.json does; other rows null", not bad12, bad12[:2])
    bad_runs = [rid for rid, info in infos.items() if info and not own_stamps(rid, info)]
    checks.add("AC-12: every test run.json carries its evidence set's manifests_commit and compare_rules_sha256", not bad_runs, bad_runs[:3])
    ok200 = [r for r in rows if r.get("http_status") == 200]
    checks.add("AC-31: every HTTP 200 row's model_returned starts claude-sonnet-5-5", all(str(r.get("model_returned")).startswith(MODEL) for r in ok200))
    models = {r["model_returned"] for r in ok200 if r.get("purpose") == "test"}
    checks.add("AC-31: all purpose:test HTTP 200 rows share one model_returned", len(models) <= 1, sorted(models))
    ordered = sorted(rows, key=lambda r: ms(r["ts"]))
    overlaps = [a["ts"] for a, b in zip(ordered, ordered[1:]) if ms(a["ts_end"]) > ms(b["ts"])]
    checks.add("AC-32: sorted by ts, every row's ts_end is at or before the next row's ts", not overlaps, overlaps[:2])
    smoke = [r for r in rows if r.get("purpose") == "smoke"]
    test_seeds = set(test_pages())
    checks.add("AC-33: at most 10 smoke rows, all on fixture seeds", len(smoke) <= 10 and all(r["seed"] in FIXTURE_SEEDS for r in smoke), len(smoke))
    checks.add("AC-33: tuning rows are on fixture seeds, test rows on MANIFESTS.sha256 seeds",
               all(r["seed"] in FIXTURE_SEEDS for r in rows if r.get("purpose") == "tuning") and all(r["seed"] in test_seeds for r in rows if r.get("purpose") == "test"))
    checks.add("AC-33: no runs/smoke* path is tracked", not git("ls-files", "scorecard/ocr-compare/runs/smoke*").stdout.strip())
    spend: dict[str, float] = {}
    for r in rows:
        spend[r["purpose"]] = round(spend.get(r["purpose"], 0) + r["usd"], 6)
    print(f"usd by purpose: {json.dumps(spend)}")

    keys: dict[tuple, list[dict]] = {}
    for r in rows:
        if r.get("run_id") in (*MODEL_TEST_RUN_IDS, *FIXTURE_RUN_IDS[:2]):
            keys.setdefault((r["run_id"], r.get("pipeline"), r["seed"], r["source_file"]), []).append(r)
    bad10 = []
    for key, group in keys.items():
        group.sort(key=lambda r: ms(r["ts"]))
        prim = [r for r in group if r["call"] == "primary"]
        reps = [r for r in group if r["call"] == "repair"]
        if [r["attempt"] for r in prim] != list(range(1, len(prim) + 1)) or sum(1 for r in prim if not r["retried"]) > 1:
            bad10.append(f"{key}: primary attempts {[r['attempt'] for r in prim]}")
        if sum(1 for r in reps if r["attempt"] == 1) > 1 or (reps and not any(r["validate_ok"] is False for r in prim)):
            bad10.append(f"{key}: repair without a failed primary, or twice")
    checks.add("AC-10: per page, one primary attempt 1, consecutive attempts, at most one non-retried primary and one repair after a failed primary", not bad10, bad10[:2])
    for rid in MODEL_TEST_RUN_IDS:
        mine = {(s, n) for (r, _, s, n) in keys if r == rid}
        if mine:
            want = {(s, e["source_file"]) for s, es in test_pages().items() for e in es}
            checks.add(f"AC-10: every test page of {rid} has its primary row", mine == want, f"{len(mine)} of {len(want)}")
    for first, second in run_pairs():
        one = [ms(r["ts"]) for r in rows if r.get("purpose") == "test" and r.get("run_id") == first]
        two = [ms(r["ts"]) for r in rows if r.get("purpose") == "test" and r.get("run_id") == second]
        if one and two:
            checks.add(f"AC-42: every {first} test row is earlier than every {second} test row", max(one) < min(two))
        else:
            skip(f"purpose:test rows for both {first} and {second} (AC-42)")


def run_pairs() -> list[tuple[str, str]]:
    """(run 1, run 2) for each model pipeline of each evidence set that has two runs."""
    return [tuple(s["run_ids"][p]) for s in SETS for p in ("vision", "ocr_model") if len(s["run_ids"][p]) == 2]


def check_model_evidence(checks: Checks) -> None:
    """AC-26, AC-28, AC-34, AC-43 and AC-44 over the committed runs."""
    import scan_key

    runs = OUT / "runs"
    if not present(runs):
        return
    rows = ledger_rows()
    pages = test_pages()
    fixture_skip = False
    for run_dir in sorted(p for p in runs.iterdir() if p.is_dir()):
        for path in sorted(run_dir.glob("*.json")):
            if not re.fullmatch(r"\d+\.json", path.name):
                continue
            done = validate_cli(path)
            checks.add(f"AC-26: {run_dir.name}/{path.name} passes validate.py (exit 0, fingerprint line)", done.returncode == 0 and done.stdout.startswith("docmess-validate/1"), first_line(done.stdout)[:60])
            seed = int(path.stem)
            if seed not in pages:
                fixture_skip = True
                continue
            entries = {e["source_file"]: e for e in pages[seed]}
            bad = [r["source_file"] for r in json.loads(path.read_text())
                   if r["source_file"] not in entries or (r["pages"], r["document_type"], r["document_id"], r["supersedes"], r["duplicate_of"]) != (
                       entries[r["source_file"]]["pages"], entries[r["source_file"]]["document_type"], entries[r["source_file"]]["document_id"], None, None)]
            checks.add(f"AC-26: {run_dir.name}/{path.name} envelopes equal scan_only's", not bad, bad[:2])
    if fixture_skip:
        print("skipped: AC-26 envelope comparison for fixture seeds -- fixture manifests are scratch only (--full regenerates them)")

    t_sha = sha256_or_none(OUT / "thresholds.json")
    image = json.loads((OUT / "tesseract-image.json").read_text()).get("image_id") if (OUT / "tesseract-image.json").is_file() else None
    manifest = json.loads((OUT / "prompts" / "manifest.json").read_text()).get("files", {}) if (OUT / "prompts" / "manifest.json").is_file() else {}
    names = commit_names()
    for rid in TEST_RUN_IDS:
        info = run_info(rid)
        if info is None:
            skip(f"scorecard/ocr-compare/runs/{rid}/run.json")
            continue
        model = rid in MODEL_TEST_RUN_IDS
        want = RUN_JSON_KEYS[:7] + RUN_JSON_TEST_KEYS + RUN_JSON_KEYS[7:]
        checks.add(f"AC-28: {rid}/run.json has the §4.10 keys", set(want) <= set(info), sorted(set(want) - set(info)))
        disc = [*DISCLOSURES, *([CACHING] if model else [])]
        changed = info.get("guarded_changes_after_rehearsal") or []
        if changed:
            disc.append(f"guarded files changed after the fixture rehearsal (commit R): {', '.join(changed)}")
        checks.add(f"AC-28: {rid}/run.json has the disclosures that apply to it", info.get("disclosures") == disc, len(info.get("disclosures", [])))
        n_rec, kinds, cover_bad, last_bad = 0, {}, [], []
        for seed, entries in pages.items():
            recs = json.loads((OUT / "runs" / rid / f"{seed}.json").read_text()) if (OUT / "runs" / rid / f"{seed}.json").is_file() else []
            fails = json.loads((OUT / "runs" / rid / f"{seed}.failures.json").read_text()) if (OUT / "runs" / rid / f"{seed}.failures.json").is_file() else []
            n_rec += len(recs)
            for f in fails:
                kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
            seen = [x["source_file"] for x in recs + fails]
            if sorted(seen) != sorted(e["source_file"] for e in entries):
                cover_bad.append(seed)
            if model:
                for e in entries:
                    mine = sorted((r for r in rows if r.get("run_id") == rid and r["seed"] == seed and r["source_file"] == e["source_file"]), key=lambda r: ms(r["ts"]))
                    has = e["source_file"] in [x["source_file"] for x in recs]
                    if bool(mine and mine[-1].get("validate_ok") is True) != has:
                        last_bad.append(e["source_file"])
        checks.add(f"AC-28: {rid}: records plus failures cover every scan_only page once, per seed", not cover_bad, cover_bad[:3])
        if model:
            checks.add(f"AC-28: {rid}: a page has a record exactly when its last ledger row has validate_ok true", not last_bad, last_bad[:2])
        counts = info.get("counts", {})
        checks.add(f"AC-28: {rid}/run.json counts match the files", counts.get("records") == n_rec and counts.get("failures_by_kind") == dict(sorted(kinds.items()))
                   and counts.get("pages") == sum(len(e) for e in pages.values()), counts)
        checks.add(f"AC-43: {rid}/run.json thresholds_sha256 is the committed thresholds.json's", info.get("thresholds_sha256") == t_sha)
        if rid not in SET_OF[rid]["run_ids"]["vision"]:
            checks.add(f"AC-43: {rid}/run.json image_id is tesseract-image.json's", info.get("image_id") == image, info.get("image_id"))
        if names["R"]:
            checks.add(f"AC-44: {rid}/run.json rehearsal_commit is R and is an ancestor of its git_head",
                       info.get("rehearsal_commit") == names["R"] and ancestor(names["R"], info.get("git_head", "")))
            diff = sorted(git("diff", "--name-only", names["R"], info.get("guarded_commit") or "HEAD", "--", *GUARDED).stdout.split())
            checks.add(f"AC-44: {rid}/run.json guarded_changes_after_rehearsal is git diff --name-only R <guarded_commit>", changed == diff, diff)

    test_rows = [r for r in rows if r.get("purpose") == "test"]
    if test_rows:
        bad = [r["ts"] for r in test_rows if r["system_prompt_sha256"] != manifest.get("vision-system.md" if r["pipeline"] == "vision" else "ocr-model-system.md")]
        checks.add("AC-43: every purpose:test row's system_prompt_sha256 is prompts/manifest.json's for its pipeline", not bad, bad[:2])
    layer_a_ids = {rid for s in SETS for rid in s["run_ids"]["ocr_model"]}
    layer_a = [r for r in rows if r.get("run_id") in layer_a_ids]
    if layer_a:
        entries = {(s, e["source_file"]): e for s, es in pages.items() for e in es}
        bad = []
        for r in layer_a:
            path = OUT / "ocr" / str(r["seed"]) / f"{Path(r['source_file']).stem}.json"
            if not path.is_file() or r["ocr_sha256"] != sha256_file(path):
                bad.append(r["source_file"])
                continue
            e = entries[(r["seed"], r["source_file"])]
            if r["user_prompt_sha256"] != hashlib.sha256(ocr_turn(r["source_file"], e["document_type"], json.loads(path.read_text())).encode()).hexdigest():
                bad.append(r["source_file"])
        checks.add("AC-34: each ocr-model row's ocr_sha256 is the committed OCR file's, and its rebuilt user turn matches", not bad, bad[:2])
        for s in SETS:
            pair = s["run_ids"]["ocr_model"]
            per: dict[tuple, set] = {}
            for r in layer_a:
                if r["run_id"] in pair:
                    per.setdefault((r["seed"], r["source_file"]), set()).add((r["ocr_sha256"], r["system_prompt_sha256"]))
            if per:
                checks.add(f"AC-34: {' and '.join(pair)} used the same ocr_sha256 and system_prompt_sha256 per page", all(len(v) == 1 for v in per.values()))
    else:
        skip("ocr-model ledger rows (AC-34)")

    if not names["R"]:
        skip("rehearsal commit R (AC-44)")
        return
    seeds = json.loads((OUT / "thresholds.json").read_text()).get("tuning_seeds", list(TUNING_SEEDS)) if (OUT / "thresholds.json").is_file() else list(TUNING_SEEDS)
    checks.add("AC-44: R descends from A", ancestor(names["A"], names["R"]), (names["A"][:9], names["R"][:9]))
    if test_rows:
        checks.add("AC-44: R's committer time is earlier than the earliest purpose:test ledger ts", commit_time(names["R"]) < min(ms(r["ts"]) for r in test_rows))
    held = set(git("ls-tree", "-r", "--name-only", names["R"], "--", "scorecard/ocr-compare/runs").stdout.split())
    want = {f"scorecard/ocr-compare/runs/{rid}/{s}.json" for rid in FIXTURE_RUN_IDS for s in seeds}
    checks.add("AC-44: R holds runs/fixture-{vision,ocr-model,ocr-regex}-1/ for the tuning seeds", want <= held, sorted(want - held)[:2])
    r_calls = [json.loads(x) for x in git("show", f"{names['R']}:scorecard/ocr-compare/calls.jsonl").stdout.splitlines() if x.strip()]
    checks.add("AC-44: R holds purpose:tuning ledger rows for fixture-vision-1 and fixture-ocr-model-1",
               all(any(r.get("purpose") == "tuning" and r.get("run_id") == rid for r in r_calls) for rid in FIXTURE_RUN_IDS[:2]))
    after = git("log", "--format=%H", f"{names['R']}..HEAD", "--", "scorecard/ocr-compare/runs/fixture-*").stdout.split()
    checks.add("AC-44: no runs/fixture-* path is modified after R", not after, after[:2])


def check_sources(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-41: pricing.json and sources.json carry the keys, prices and quotes."""
    pricing, sources = OUT / "pricing.json", OUT / "sources.json"
    if not present(pricing) or not present(sources):
        return
    p = json.loads(pricing.read_text())
    checks.add("AC-41: pricing.json model is claude-sonnet-5-5", p.get("model") == MODEL, p.get("model"))
    prices = p.get("per_mtok", {})
    checks.add(
        "AC-41: pricing.json has the four per_mtok prices",
        set(prices) == {"input", "cache_write_5m", "cache_read", "output"} and all(isinstance(v, (int, float)) for v in prices.values()),
        prices,
    )
    checks.add(
        "AC-41: pricing.json has url, checked and source_quote",
        all(p.get(k) for k in ("url", "checked", "source_quote")),
        {k: bool(p.get(k)) for k in ("url", "checked", "source_quote")},
    )
    s = json.loads(sources.read_text())
    ids = sorted(e.get("id") for e in s)
    want = sorted(["anthropic_pricing", "vision_token_formula", "vision_resize_cap", "image_size_limit", "pypi_anthropic"])
    checks.add("AC-41: sources.json has the five entries", ids == want, ids)
    checks.add(
        "AC-41: each source has a url, a fetched date and a non-empty quote",
        all(e.get("url") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(e.get("fetched", ""))) and e.get("quote") for e in s),
        [e.get("id") for e in s if not (e.get("url") and e.get("fetched") and e.get("quote"))],
    )


GENERATORS = ("scripts/corpus.py", "scripts/documents.py")
GENERATOR_FIX = "Fix the corpus generator:"


def manifests_anchor() -> str:
    """M: the commit that first adds corpus-ocr/MANIFESTS.sha256 ('' when not there)."""
    m = git("log", "--no-merges", "--diff-filter=A", "--format=%H", "--", "corpus-ocr/MANIFESTS.sha256").stdout.split()
    return m[-1] if m else ""


def check_history(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-38's diffs against main and M."""
    paths = ["corpus/", "corpus-holdout/", "scorecard/scores.jsonl", "skills/", "scripts/reconcile.py", "scripts/degrade.py"]
    diff = git("diff", "--exit-code", "--stat", "main", "--", *paths)
    checks.add("AC-38: corpus, holdout, scores, Skills, reconcile and degrade equal main", diff.returncode == 0, diff.stdout.strip()[:120] or "no diff")
    bad = []
    for sha in git("log", "--format=%H", "main..HEAD", "--", *GENERATORS).stdout.split():
        touched = set(git("show", "--name-only", "--format=", sha).stdout.split())
        if not touched <= set(GENERATORS) or not git("show", "-s", "--format=%s", sha).stdout.startswith(GENERATOR_FIX):
            bad.append(sha[:9])
    checks.add(f"AC-38: every commit after main touching corpus.py or documents.py touches only those and has a '{GENERATOR_FIX}' subject", not bad, bad[:3])
    m = manifests_anchor()
    diff = git("diff", "--exit-code", "--stat", m, "--", "scripts/scan_key.py") if m else None
    checks.add("AC-38: scripts/scan_key.py equals M", bool(m) and diff.returncode == 0, f"M {m[:9]}" + ("" if diff is None else f" {diff.stdout.strip()[:80]}"))
    check_history_evidence(checks)


def check_history_evidence(checks: Checks) -> None:
    """AC-11 per evidence set: A, then each set's pre-registration and guarded commits, in order, frozen,
    pushed, and earlier than anything the set's test runs wrote."""
    checks.add("AC-8: evidence-sets.json loads under rules 1 to 5", not SETS_ERROR, SETS_ERROR[:110] or len(SETS))
    names = commit_names()
    a = names["A"]
    if not a:
        skip("commit A, the first commit adding scorecard/ocr-compare/thresholds.json (AC-11)")
        return
    m = manifests_anchor()
    checks.add("AC-11: commit A descends from M", ancestor(m, a), (m[:9], a[:9]))
    test_rows = [r for r in ledger_rows() if r.get("purpose") == "test"]
    for s in SETS:
        pre, frozen_at = evidence_sets.prereg_commit(s), evidence_sets.guarded_commit(s)
        checks.add(f"AC-11: {s['id']}: prereg_commit and guarded_commit descend from its manifests_commit",
                   ancestor(s["manifests_commit"], pre) and ancestor(s["manifests_commit"], frozen_at), (str(pre)[:9], str(frozen_at)[:9]))
        checks.add(f"AC-11: {s['id']}: prereg_commit is on an origin branch", on_origin(pre or ""), str(pre)[:9])
        ids = evidence_sets.run_ids(s)
        when = [ms(r["ts"]) for r in test_rows if r.get("run_id") in ids]
        when += [ms(i["started_at"]) for i in (run_info(rid) for rid in ids) if i]
        if when:
            checks.add(f"AC-11: {s['id']}: prereg_commit's committer time is earlier than every test ts and started_at of the set",
                       bool(pre) and commit_time(pre) < min(when), str(pre)[:9])
    if CURRENT:
        frozen_at = evidence_sets.guarded_commit(CURRENT) or ""
        checks.add(f"AC-11: {CURRENT['id']} (current): git diff --quiet <guarded_commit> HEAD -- <guarded paths>",
                   bool(frozen_at) and git("diff", "--quiet", frozen_at, "HEAD", "--", *GUARDED).returncode == 0, frozen_at[:9])
    else:
        skip("a current evidence set (AC-11: its guarded paths frozen to HEAD)")
    frozen = git("log", "--format=%H", f"{a}..HEAD", "--", "scorecard/ocr-compare/thresholds.json", "scripts/ocr_regex.py").stdout.split()
    checks.add("AC-11: thresholds.json and ocr_regex.py are unchanged since A", not frozen, frozen[:2])
    a_ms = commit_time(a)
    stamps = []
    if test_rows:
        stamps.append(("the earliest purpose:test ledger ts", min(ms(r["ts"]) for r in test_rows)))
    infos = {rid: run_info(rid) for rid in TEST_RUN_IDS}
    stamps += [(f"{rid}/run.json started_at", ms(i["started_at"])) for rid, i in infos.items() if i]
    ocr_ts, bad_ts = [], []
    for seed in TEST_SEEDS:
        for f in sorted((OUT / "ocr" / str(seed)).glob("*.json")):
            ts = json.loads(f.read_text()).get("ts", "")
            if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", ts):
                bad_ts.append(f.name)
            else:
                ocr_ts.append(ms(ts))
    for f in sorted((OUT / "ocr").glob("*/*.json")) if (OUT / "ocr").is_dir() else []:
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", json.loads(f.read_text()).get("ts", "")):
            bad_ts.append(f.name)
    if ocr_ts:
        stamps.append(("the earliest ts in ocr/<test seed>/", min(ocr_ts)))
    if (OUT / "ocr").is_dir():
        checks.add("AC-11: every OCR file has a millisecond ts", not bad_ts, sorted(set(bad_ts))[:2])
    if stamps:
        late = [what for what, t in stamps if not a_ms < t]
        checks.add("AC-11: commit A's committer time is earlier than every test ledger ts, run.json started_at and test OCR ts", not late, late[:2])
    else:
        skip("test ledger rows, test run.json files and test OCR files (AC-11 ordering)")
    for rid, info in infos.items():
        if not info:
            continue
        s = SET_OF[rid]
        pre, frozen_at = evidence_sets.prereg_commit(s) or "", evidence_sets.guarded_commit(s) or ""
        head, crc = info.get("git_head", ""), info.get("compare_rules_commit", "")
        checks.add(f"AC-11: {rid}: compare_rules_commit is its set's prereg_commit and an ancestor of git_head", crc == pre and ancestor(crc, head), crc[:9])
        checks.add(f"AC-11: {rid}: guarded_commit is its set's, git_head descends from it, with no guarded change between them",
                   info.get("guarded_commit") == frozen_at and ancestor(frozen_at, head) and git("diff", "--quiet", frozen_at, head, "--", *GUARDED).returncode == 0,
                   (str(info.get("guarded_commit"))[:9], frozen_at[:9]))


def check_repo(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """AC-39's static half; AC-37 only when asked for by name (PR-open mode)."""
    text = Path(__file__).read_text()
    checks.add("AC-39: the harness is Checks/base_parser/run, not a test framework", "from checks import Checks, base_parser, run" in text and "py" "test" not in text)
    roots = len(re.findall(r"tempfile\.mkdtemp\(prefix=", text))
    checks.add("AC-39: the harness makes exactly one scratch root", roots == 1, f"{roots} mkdtemp calls")
    if "repo" not in (args.label or []):
        print("skipped: AC-37 requirements.txt pin commit P not present yet (PR-open mode: --label repo)")
        return


CHECKS: dict[str, Callable[[Path, Any, dict, Checks], None]] = {
    "pixels": check_pixels,
    "preflight": check_preflight,
    "tesseract": check_tesseract,
    "regex": check_regex,
    "thresholds": check_thresholds,
    "prompts": check_prompts,
    "sources": check_sources,
    "model": check_model,
    "ledger": check_ledger,
    "timing": check_timing,
    "history": check_history,
    "repo": check_repo,
}


def main() -> int:
    ap = base_parser(__doc__)
    ap.add_argument("--label", action="append", choices=LABELS, help="Repeatable. Every label when omitted.")
    ap.add_argument("--full", action="store_true", help="Also the tamper harness, Docker and pixel proofs.")
    args = ap.parse_args()
    labels = [lbl for lbl in LABELS if lbl in (args.label or LABELS)]
    if args.full:
        labels.append("full")

    scratch = Path(tempfile.mkdtemp(prefix="docmess"))
    print(f"scratch: {scratch}")
    state: dict[str, Any] = {"status_before": git("status", "--porcelain").stdout}
    undo = patch_clients()

    def body(label: Any, checks: Checks) -> None:
        try:
            if label == "full":
                check_full(scratch, args, state, checks)
            else:
                CHECKS[label](scratch, args, state, checks)
        finally:
            if label == labels[-1]:
                undo()
                shutil.rmtree(scratch, ignore_errors=True)
                checks.add("AC-39: the check's scratch root is removed", not scratch.exists(), str(scratch))
                after = git("status", "--porcelain").stdout
                checks.add("AC-39: git status --porcelain is unchanged by the check", after == state["status_before"], f"{len(after.splitlines())} porcelain lines")

    try:
        return run(labels, body, args.verbose)
    finally:
        undo()
        shutil.rmtree(scratch, ignore_errors=True)


# ------------------------------------------------------------------------------ --full: the tamper harness

def step7(s: dict[str, Any] | None) -> tuple:
    """Step 7's five test commands with the evidence set's first run ids; () with no set, when every one would stop at P20 or P24."""
    if s is None:
        return ()
    ids = s["run_ids"]
    return (
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "test", "--run-id", ids["vision"][0])),
        ("vision_extract.py", ("--pipeline", "ocr_model", "--purpose", "test", "--run-id", ids["ocr_model"][0])),
        ("ocr_regex.py", ("--purpose", "test", "--run-id", ids["ocr_regex"][0])),
        ("tesseract_ocr.py", ("--purpose", "test", "--mode", "bulk")),
        ("tesseract_ocr.py", ("--purpose", "test", "--mode", "timed")),
    )


def next_run_id(ids: list[str]) -> str:
    """The run id after a set's last one for a pipeline (vision-2 -> vision-3): never valid."""
    return f"{ids[-1].rpartition('-')[0]}-{len(ids) + 1}"


STEP7 = step7(CURRENT)
OCR_STEP7 = STEP7[1:]
MARK = "tamper-harness:"
PATCHED_DETAIL = "manifests_commit made to fail"
COMPARE_DETAIL = "tamper harness"
OTHER_IMAGE = "sha256:" + "9" * 64
NO_HOOKS = ("-c", "core.hooksPath=/dev/null")

# Run inside the worktree: its own scripts/ first on sys.path, the client constructor made to
# raise (and counted), the named ocr_preflight probes replaced, then one runner's main().
LAUNCHER = '''
import importlib, json, subprocess, sys
from pathlib import Path

scripts, name, patches, argv = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3]), sys.argv[4:]
sys.path.insert(0, str(scripts))
made = []


def no_client(*_a, **_k):
    made.append(1)
    raise RuntimeError("tamper harness: a model client was constructed")


try:
    import anthropic
    anthropic.Anthropic = no_client
except ImportError:
    pass
import ocr_preflight as pf
import vision_extract
vision_extract.make_client = no_client


def fail_commit():
    raise RuntimeError(%(patched)r)


def timeout():
    raise subprocess.TimeoutExpired(["docker", "image", "inspect"], 30)


if "image_id" in patches:
    value = patches["image_id"]
    pf.image_id = timeout if value == "timeout" else (lambda: value)
if "manifests_commit" in patches:
    pf.manifests_commit = fail_commit
if "compare_rules" in patches:
    pf.compare_rules = lambda scorer: subprocess.CompletedProcess([], 1, "", %(compare)r + "\\n")
if "record_inspect" in patches:
    seen = []
    pf.subprocess.run = lambda argv, **kw: seen.append([argv, kw.get("timeout")]) or subprocess.CompletedProcess(argv, 1, "", "")
    pf.image_id()
    print(json.dumps(seen))
    sys.exit(0)
code = 0
try:
    if name == "vision_extract.py":
        code = vision_extract.main(argv)
    else:
        sys.argv = [str(scripts / name), *argv]
        code = importlib.import_module(name[:-3]).main()
except SystemExit as exc:
    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    if exc.code is not None and not isinstance(exc.code, int):
        print(exc.code, file=sys.stderr)
print(%(mark)r + " client constructions " + str(len(made)), file=sys.stderr)
sys.exit(code or 0)
''' % {"patched": PATCHED_DETAIL, "compare": COMPARE_DETAIL, "mark": MARK}

DOCKER_WRAPPER = """#!/bin/sh
echo "$*" >> "{log}"
if [ "$1" = image ] && [ "$2" = inspect ]; then
  exec "{real}" "$@"
fi
echo "tamper harness: docker $1 is not allowed here" >&2
exit 99
"""


class Tamper:
    """The worktree, its strip and restore, and one runner launch with the hashes compared."""

    def __init__(self, base: Path, wt: Path, fixtures: Path, checks: Checks) -> None:
        self.base, self.wt, self.fixtures, self.checks = base, wt, fixtures, checks
        self.out = wt / "scorecard" / "ocr-compare"
        self.head = git("rev-parse", "HEAD", cwd=wt).stdout.strip()
        self.launcher = base / "launch.py"
        self.launcher.write_text(LAUNCHER)
        bindir = base / "bin"
        bindir.mkdir()
        self.docker_log = base / "docker.log"
        self.docker_log.write_text("")
        real = shutil.which("docker") or "/nonexistent/docker"
        (bindir / "docker").write_text(DOCKER_WRAPPER.format(log=self.docker_log, real=real))
        (bindir / "docker").chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        self.env.update(PATH=f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}", PYTHONDONTWRITEBYTECODE="1")
        self.manifests = {s: json.loads((wt / "corpus-ocr" / str(s) / "manifest.json").read_text()) for s in TEST_SEEDS}

    # -- state

    def link_inboxes(self) -> None:
        for seed in TEST_SEEDS:
            link = self.wt / "corpus-ocr" / str(seed) / "inbox"
            if link.is_symlink() or link.is_file():
                link.unlink()
            elif link.is_dir():
                shutil.rmtree(link)
            link.symlink_to((OCR_ROOT / str(seed) / "inbox").resolve(), target_is_directory=True)

    def strip(self) -> None:
        """The spec's four items: test runs, test-seed OCR, timing.jsonl, purpose:test ledger rows."""
        for rid in TEST_RUN_IDS:
            shutil.rmtree(self.out / "runs" / rid, ignore_errors=True)
        for seed in TEST_SEEDS:
            shutil.rmtree(self.out / "ocr" / str(seed), ignore_errors=True)
        (self.out / "timing.jsonl").unlink(missing_ok=True)
        calls = self.out / "calls.jsonl"
        if calls.is_file():
            kept = [line for line in calls.read_text().splitlines(keepends=True) if line.strip() and json.loads(line).get("purpose") != "test"]
            calls.write_text("".join(kept))

    def restore(self) -> None:
        git(*NO_HOOKS, "checkout", "-q", "--detach", self.head, cwd=self.wt)
        git("checkout", "--", ".", cwd=self.wt)
        self.strip()
        self.link_inboxes()

    def hashes(self) -> tuple[str | None, str | None]:
        return sha256_or_none(self.out / "calls.jsonl"), sha256_or_none(self.out / "timing.jsonl")

    def commit(self, rel: str, edit: Callable[[Path], None], message: str) -> str:
        """A local commit on the worktree's detached HEAD. Never pushed."""
        edit(self.wt / rel)
        git("add", "--", rel, cwd=self.wt)
        git(*NO_HOOKS, "-c", "user.name=check_ocr_extract --full", "-c", "user.email=tamper@invalid", "-c", "commit.gpgsign=false",
            "commit", "-q", "--no-verify", "-m", message, "--", rel, cwd=self.wt)
        return git("rev-parse", "HEAD", cwd=self.wt).stdout.strip()

    # -- launching

    def launch(self, name: str, argv: tuple[str, ...] | list[str], patches: dict[str, Any] | None = None) -> tuple[int, str, list[str], int]:
        done = subprocess.run(
            [sys.executable, str(self.launcher), str(self.wt / "scripts"), name, json.dumps(patches or {}), *argv],
            cwd=self.wt, capture_output=True, text=True, env=self.env, timeout=3600,
        )
        lines = done.stderr.splitlines()
        marks = [line for line in lines if line.startswith(MARK)]
        made = int(marks[-1].split()[-1]) if marks else -1
        return done.returncode, done.stdout, [line for line in lines if not line.startswith(MARK)], made

    def refuse(self, label: str, name: str, argv: tuple[str, ...] | list[str], want: str, second: str | None = None,
               patches: dict[str, Any] | None = None, prefix: bool = False) -> None:
        """Assert exit 1, `want` as the first error line (and `second` next), no client, no row."""
        before = self.hashes()
        code, _, err, made = self.launch(name, argv, patches)
        i = next((k for k, line in enumerate(err) if line.startswith("error: ")), None)
        got = err[i] if i is not None else ""
        nxt = err[i + 1] if i is not None and i + 1 < len(err) else None
        match = got.startswith(want) if prefix else got == want
        ok = code == 1 and match and (second is None or nxt == second)
        who = f"{name} {' '.join(argv)}"
        self.checks.add(f"{label}: {who}", ok, (got or f"exit {code}: {(err or [''])[0]}")[:110])
        self.checks.add(f"{label}: {who[:40]} ... ledger, timing unchanged, no client", self.hashes() == before and made == 0, made)

    def each(self, label: str, commands: tuple, want: str | Callable[[str, tuple], str], extra: tuple[str, ...] = ("--dry-run",), **kw: Any) -> None:
        for name, argv in commands:
            line = want(name, argv) if callable(want) else want
            self.refuse(label, name, (*argv, *extra), line, **kw)


def regenerate_fixtures(wt: Path, fixtures: Path, seeds: list[int], checks: Checks) -> bool:
    """§4.12 steps 1 and 2 into scratch, from the worktree's scripts."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    steps = []
    for seed in seeds:
        steps.append(["scripts/corpus.py", "--seed", str(seed), "--corpus", str(fixtures / str(seed))])
        steps.append(["scripts/degrade.py", "--seed", str(seed), "--corpus", str(fixtures / str(seed))])
    steps.append(["scripts/page_pixels.py", "--provenance", "--corpus-root", str(fixtures), *[a for s in seeds for a in ("--seed", str(s))]])
    steps += [["scripts/scan_key.py", "--pixels", str(fixtures / str(s))] for s in seeds]
    for argv in steps:
        done = subprocess.run([sys.executable, *argv], cwd=wt, capture_output=True, text=True, env=env, timeout=3600)
        if done.returncode != 0:
            checks.add(f"AC-3: scratch regeneration: {' '.join(argv[:2])}", False, first_line(done.stderr or done.stdout)[:110])
            return False
    checks.add("AC-3: the tuning fixtures regenerate into scratch (corpus, degrade, --provenance, --pixels)", True, seeds)
    return True


def full_pixels(fixtures: Path, t: dict[str, Any], checks: Checks) -> None:
    """AC-1 and AC-3 on the regeneration, and on corpus-holdout's text-layer pages."""
    import degrade
    import scan_key

    pp = module("page_pixels")
    scans = set(holdout_scans())
    bad = []
    for line in (HOLDOUT_DIR / "pages.sha256").read_text().splitlines():
        if not line.strip():
            continue
        digest, _, ref = line.partition("  ")
        name, _, n = ref.rpartition("#")
        if name not in scans and hashlib.sha256(pp.render_page(HOLDOUT_DIR / "inbox" / name, int(n) - 1).tobytes()).hexdigest() != digest:
            bad.append(ref)
    checks.add("AC-1 (--full): every corpus-holdout non-scan re-renders at 200 DPI to its pages.sha256 line", not bad, bad[:2])

    pages = t.get("pages", {})
    fresh, lines, twice, hashed = {}, {}, [], []
    for seed in t.get("tuning_seeds", []):
        tree = fixtures / str(seed)
        for key, digest in scan_key.read_pixel_hashes(tree / scan_key.PIXELS_NAME).items():
            lines[f"{seed}/{key}"] = digest
        for entry in scan_key.scan_only(json.loads((tree / "manifest.json").read_text())):
            a = scan_key.scan_pixels(tree / "inbox" / entry["source_file"])
            b = scan_key.scan_pixels(tree / "inbox" / entry["source_file"])
            fresh[f"{seed}/{entry['source_file']}#1"] = scan_key.pixel_sha256(a)
            if scan_key.pixel_sha256(a) != scan_key.pixel_sha256(b):
                twice.append(entry["source_file"])
            if scan_key.pixel_sha256(a) != degrade.page_hash(a):
                hashed.append(entry["source_file"])
    checks.add("AC-1 (--full): scan_pixels twice gives the same hash on every regenerated scan", not twice and bool(fresh), twice[:2])
    checks.add("AC-1 (--full): pixel_sha256 equals degrade.page_hash on every regenerated scan", not hashed and bool(fresh), hashed[:2])
    checks.add("AC-3 (--full): thresholds.json pages has 66 entries", len(pages) == 66, len(pages))
    checks.add("AC-3 (--full): every pages entry equals a fresh pixel_sha256(scan_pixels(...)) of the regeneration", fresh == pages,
               sorted(k for k in set(fresh) | set(pages) if fresh.get(k) != pages.get(k))[:2])
    checks.add("AC-3 (--full): every pages entry equals the regenerated scan-pixels.sha256 line", lines == pages,
               sorted(k for k in set(lines) | set(pages) if lines.get(k) != pages.get(k))[:2])


SNIPPET_DETERMINISM = """
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, "scripts")
import ocr_preflight as pf, page_pixels, tesseract_ocr
root = Path(sys.argv[1])
ctx = pf.preflight("tuning", "tesseract", [42], root, None, True, "det")
name = tesseract_ocr.determinism_pages(ctx.manifests[42])[0]
png = page_pixels.png_bytes(page_pixels.verified_scan("tuning", 42, name, root))
record = tesseract_ocr.image_record()
mode = record.get("input_mode", "stdin")
hashes = [hashlib.sha256(tesseract_ocr.run_page(png, 42, name, 3, "det", input_mode=mode).tsv).hexdigest() for _ in range(2)]
recorded = [p["tsv_sha256"] for p in record.get("determinism", []) if p["page"] == f"42/{name}#1" and p["psm"] == 3]
print(json.dumps({"page": f"42/{name}#1", "hashes": hashes, "recorded": recorded}))
"""

SNIPPET_SWEEP = """
import json, sys
from pathlib import Path
sys.path.insert(0, "scripts")
import ocr_preflight as pf, tesseract_ocr, tune_thresholds
root, work, seeds = Path(sys.argv[1]), Path(sys.argv[2]), [int(s) for s in sys.argv[3:]]
ctx = pf.preflight("tuning", "tesseract", seeds, root, None, True, "sweep")
out = {}
for psm in tune_thresholds.CANDIDATES:
    d = work / f"psm{psm}"
    tesseract_ocr.ocr_pages(ctx, psm, f"sweep{psm}", d, False)
    ocr = {tune_thresholds.page_key(p["seed"], p["entry"]["source_file"]): json.loads(pf.ocr_file(d, p["seed"], p["entry"]["source_file"]).read_text()) for p in ctx.pages}
    out[str(psm)] = {"tsv_sha256": {k: o["tsv_sha256"] for k, o in ocr.items()}, "match_table": tune_thresholds.match_table(ctx.pages, ocr)}
print(json.dumps(out))
"""


def snippet(wt: Path, code: str, *argv: str) -> tuple[int, Any, str]:
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    done = subprocess.run([sys.executable, "-c", code, *argv], cwd=wt, capture_output=True, text=True, env=env, timeout=4 * 3600)
    last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    try:
        return done.returncode, json.loads(last), done.stderr
    except ValueError:
        return done.returncode, None, done.stderr or done.stdout


def full_docker(wt: Path, base: Path, fixtures: Path, t: dict[str, Any], image: dict[str, Any], checks: Checks) -> None:
    """AC-15's inspect, AC-17's re-run of one determinism pair, AC-20's re-OCR at all four PSMs."""
    try:
        found = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE_TAG], capture_output=True, text=True, timeout=30)
        found_id = found.stdout.strip() if found.returncode == 0 else f"missing ({first_line(found.stderr)})"
    except (OSError, subprocess.TimeoutExpired) as exc:
        found_id = f"missing ({type(exc).__name__})"
    checks.add("AC-15: docker image inspect's Id equals tesseract-image.json image_id", found_id == image.get("image_id"), found_id[:80])
    checks.add("AC-15: tesseract_version starts 'tesseract 5.5.0'", str(image.get("tesseract_version", "")).startswith("tesseract 5.5.0"), image.get("tesseract_version"))
    if found_id != image.get("image_id"):
        return

    code, got, err = snippet(wt, SNIPPET_DETERMINISM, str(fixtures))
    ok = code == 0 and got is not None and got["hashes"][0] == got["hashes"][1] and all(r == got["hashes"] for r in got["recorded"]) and bool(got["recorded"])
    checks.add("AC-17 (--full): one determinism pair re-run at PSM 3 gives equal tsv_sha256, equal to the recorded pair", ok,
               (got or {}).get("page") if got else first_line(err)[:100])

    seeds = [str(s) for s in t.get("tuning_seeds", [])]
    code, got, err = snippet(wt, SNIPPET_SWEEP, str(fixtures), str(base / "sweep"), *seeds)
    if code != 0 or got is None:
        checks.add("AC-20 (--full): the re-OCR of all four PSMs ran", False, first_line(err)[:110])
        return
    psm = t.get("psm", {})
    for k in ("3", "4", "6", "11"):
        checks.add(f"AC-20 (--full): PSM {k}'s TSV hashes are reproduced by the scratch regeneration", got.get(k, {}).get("tsv_sha256") == psm.get("tsv_sha256", {}).get(k))
        same = json.loads(json.dumps(got.get(k, {}).get("match_table"))) == psm.get("match_table", {}).get(k)
        checks.add(f"AC-20 (--full): PSM {k}'s match table is reproduced", same)


def full_positive(h: Tamper, checks: Checks) -> None:
    """AC-9: each step 7 command on the stripped tree passes over 220 pages and writes nothing."""
    h.restore()
    status = git("status", "--porcelain", "--untracked-files=all", cwd=h.wt).stdout
    for name, argv in STEP7:
        before = h.hashes()
        code, out, err, made = h.launch(name, (*argv, "--dry-run"))
        last = out.strip().splitlines()[-1] if out.strip() else ""
        who = f"{name} {' '.join(argv)} --dry-run"
        checks.add(f"AC-9: {who} exits 0 with 'preflight ok: 220 pages'", code == 0 and last == "preflight ok: 220 pages", (last or first_line("\n".join(err)))[:100])
        after = git("status", "--porcelain", "--untracked-files=all", cwd=h.wt).stdout
        checks.add(f"AC-9: {who[:40]} ... no client, ledger and timing unchanged, nothing written",
                   made == 0 and h.hashes() == before and after == status, made)


def full_test_scope(h: Tamper, checks: Checks) -> None:
    """AC-5 and AC-6: P17, P4, P5, P6 per guarded path, P7, P8, P23."""
    import scan_key

    out = h.out
    # AC-5: one test inbox PDF symlink swapped for another seed's file.
    h.restore()
    name0 = scan_key.scan_only(h.manifests[31001])[0]["source_file"]
    other = OCR_ROOT / "31002" / "inbox" / scan_key.scan_only(h.manifests[31002])[0]["source_file"]
    link = h.wt / "corpus-ocr" / "31001" / "inbox"
    real = (OCR_ROOT / "31001" / "inbox").resolve()
    link.unlink()
    link.mkdir()
    for f in sorted(real.iterdir()):
        (link / f.name).symlink_to(other.resolve() if f.name == name0 else f)
    swapped = scan_key.pixel_sha256(scan_key.scan_pixels(other))
    ref = scan_key.read_pixel_hashes(h.wt / "corpus-ocr" / "31001" / "scan-pixels.sha256")[f"{name0}#1"]
    h.each("AC-5 P17: a swapped test inbox PDF", STEP7, f"error: 31001/inbox/{name0} pixels sha256 {swapped} != scan-pixels.sha256 {ref}")
    shutil.rmtree(link)

    # AC-5: one thresholds.json pages line altered, for a tuning dry-run.
    h.restore()
    t = json.loads((out / "thresholds.json").read_text())
    fx = scan_key.scan_only(json.loads((h.fixtures / "42" / "manifest.json").read_text()))[0]["source_file"]
    key = f"42/{fx}#1"
    real_ref = t["pages"][key]
    t["pages"][key] = "f" * 64
    (out / "thresholds.json").write_text(json.dumps(t, indent=2) + "\n")
    tuning_out = h.base / "tuning-out"
    tuning = (
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "tuning", "--run-id", "fixture-vision-1", "--out", str(tuning_out))),
        ("vision_extract.py", ("--pipeline", "ocr_model", "--purpose", "tuning", "--run-id", "fixture-ocr-model-1", "--out", str(tuning_out))),
        ("ocr_regex.py", ("--purpose", "tuning", "--run-id", "fixture-ocr-regex-1", "--out", str(tuning_out))),
        ("tesseract_ocr.py", ("--purpose", "tuning", "--mode", "sweep", "--psm", "3")),
    )
    h.each("AC-5 P17: an altered thresholds.json pages line", tuning, f"error: {key} pixels {real_ref} != thresholds.json pages {'f' * 64}",
           extra=("--corpus-root", str(h.fixtures), "--seed", "42", "--dry-run"))

    # AC-6 P4: a one-byte manifest edit.
    h.restore()
    target = h.wt / "corpus-ocr" / "31004" / "manifest.json"
    recorded = sha256_file(target)
    raw = bytearray(target.read_bytes())
    raw[-2] = ord(" ") if raw[-2] != ord(" ") else ord("\t")
    target.write_bytes(bytes(raw))
    h.each("AC-6 P4: a one-byte manifest edit", STEP7, "error: corpus-ocr does not match corpus-ocr/MANIFESTS.sha256",
           second=f"  31004/manifest.json: sha256 {sha256_file(target)} != recorded {recorded}")

    # AC-6 P5
    h.restore()
    h.each("AC-6 P5: an unlisted seed", STEP7, "error: seed 31007 is not a test seed in corpus-ocr/MANIFESTS.sha256", extra=("--seed", "31007", "--dry-run"))

    # AC-6 P6: one case per guarded path.
    edits = {"scorecard/ocr-compare/prompts": "scorecard/ocr-compare/prompts/vision-system.md", "docker/tesseract": "docker/tesseract/Dockerfile"}
    for path in GUARDED:
        h.restore()
        rel = edits.get(path, path)
        with (h.wt / rel).open("ab") as fh:
            fh.write(b"\n")
        h.each(f"AC-6 P6: {path}", STEP7, f"error: {rel} is not committed (untracked or differs from HEAD); commit A must hold it before a test run")

    # AC-6 P7, P8: committed on the detached HEAD, so P6 passes.
    h.restore()

    def zero_rules(p: Path) -> None:
        data = json.loads(p.read_text())
        data["rules_sha256"] = "0" * 64
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    h.commit("scorecard/ocr-compare/thresholds.json", zero_rules, "tamper harness: P7")
    actual = sha256_file(h.wt / "scripts" / "ocr_regex.py")
    h.each("AC-6 P7: rules_sha256 differs from scripts/ocr_regex.py", STEP7, f"error: scripts/ocr_regex.py sha256 {actual} != thresholds.json rules_sha256 {'0' * 64}")
    h.restore()
    manifest = json.loads((out / "prompts" / "manifest.json").read_text())["files"]
    h.commit("scorecard/ocr-compare/prompts/vision-system.md", lambda p: p.write_bytes(p.read_bytes() + b"\n"), "tamper harness: P8")
    new = sha256_file(out / "prompts" / "vision-system.md")
    h.each("AC-6 P8: a prompt file differs from prompts/manifest.json", STEP7,
           f"error: prompts/vision-system.md sha256 {new} != prompts/manifest.json {manifest['vision-system.md']}")

    # AC-6 P23: in-process without --dry-run, over 22 OCR files synthesised for seed 31001.
    h.restore()
    image_id = json.loads((out / "tesseract-image.json").read_text()).get("image_id")
    refs = scan_key.read_pixel_hashes(h.wt / "corpus-ocr" / "31001" / "scan-pixels.sha256")
    files = synthesise_ocr(out / "ocr", 31001, refs, image_id, json.loads((out / "thresholds.json").read_text())["psm"]["chosen"])
    checks.add("AC-6 P23: 22 OCR files synthesised for seed 31001", len(files) == 22, len(files))
    victim = files[0]
    vname = json.loads(victim.read_text())["source_file"]
    saved = victim.read_bytes()
    head = f"error: no usable OCR for 31001/{vname}#1: scorecard/ocr-compare/ocr/31001/{victim.name} "
    cases = (
        ("one file removed", None, "is missing"),
        ("one page_sha256 altered", {"page_sha256": "0" * 64}, f"page_sha256 {'0' * 64} != reference {refs[vname + '#1']}"),
        ("one image_id altered", {"image_id": OTHER_IMAGE}, f"image_id {OTHER_IMAGE} != tesseract-image.json {image_id}"),
    )
    p23 = tuple((name, (*argv, "--seed", "31001")) for name, argv in STEP7[1:3])
    for label, change, detail in cases:
        if change is None:
            victim.unlink()
        else:
            victim.write_text(json.dumps({**json.loads(saved), **change}) + "\n")
        h.each(f"AC-6 P23: {label}", p23, head + detail, extra=())
        victim.write_bytes(saved)


def full_stamps(h: Tamper, checks: Checks) -> None:
    """AC-7: P9, P10, P11, P12, P21 and P13."""
    h.restore()
    h.each("AC-7 P9: manifests_commit made to fail", STEP7, f"error: cannot compute scan_key.manifests_commit(): {PATCHED_DETAIL}",
           patches={"manifests_commit": True})
    scorer = CURRENT["scorer"]
    h.restore()
    with (h.wt / scorer).open("ab") as fh:
        fh.write(b"\n")
    h.each("AC-7 P10: an uncommitted scorer", STEP7, f"error: {scorer} has uncommitted changes")
    h.restore()
    h.each("AC-7 P11: --print-rules-sha256 made to fail", STEP7, f"error: {scorer} --print-rules-sha256 failed: exit 1: {COMPARE_DETAIL}",
           patches={"compare_rules": True})

    comment = lambda p: p.write_bytes(p.read_bytes() + b"# tamper harness: an unpushed local commit\n")  # noqa: E731
    h.restore()
    sha = h.commit(scorer, comment, "tamper harness: P12")
    h.each("AC-7 P12: the last scorer commit is not on origin", STEP7,
           f"error: commit {sha} (last to touch {scorer}) is not on any origin branch; push it first")
    checks.add("AC-7 P12: the local commit is on no origin branch (never pushed)", not on_origin(sha), sha[:9])
    h.restore()
    sha = h.commit("scripts/tune_thresholds.py", comment, "tamper harness: P21")
    h.each("AC-7 P21: a local, unpushed commit to scripts/tune_thresholds.py (so P6-P8 pass)", STEP7,
           f"error: commit {sha} (last to touch a pre-registered path) is not on any origin branch; push it first")
    checks.add("AC-7 P21: the local commit is on no origin branch (never pushed)", not on_origin(sha), sha[:9])

    h.restore()
    recorded = json.loads((h.out / "tesseract-image.json").read_text()).get("image_id")
    h.each("AC-7 P13: a changed image ID", OCR_STEP7, f"error: {IMAGE_TAG} is {OTHER_IMAGE}, tesseract-image.json records {recorded}",
           patches={"image_id": OTHER_IMAGE})
    h.each("AC-7 P13: docker image inspect timing out", OCR_STEP7,
           f"error: {IMAGE_TAG} is missing (docker image inspect timed out after 30 s), tesseract-image.json records {recorded}",
           patches={"image_id": "timeout"})
    code, out, _, _ = h.launch("vision_extract.py", (), {"record_inspect": True})
    seen = json.loads(out.strip().splitlines()[-1]) if code == 0 and out.strip() else []
    checks.add("AC-7 P13: the real inspect call is 'docker image inspect' on the tag with timeout=30",
               len(seen) == 1 and seen[0][0][:3] == ["docker", "image", "inspect"] and seen[0][0][-1] == IMAGE_TAG and seen[0][1] == 30, seen)


def full_run_scope(h: Tamper, checks: Checks) -> None:
    """AC-8: P1, P2, P3, P14, P15, P20, P22. AC-42: P18 and P19."""
    fx = ("--corpus-root", str(h.fixtures))
    smoke_out = str(h.base / "smoke-runs")
    tuning_out = str(h.base / "tuning-out")
    h.restore()
    holdout = "error: seed 7777 is the opened holdout and is never used here"
    h.each("AC-8 P1: seed 7777 (test)", STEP7, holdout, extra=("--seed", "7777", "--dry-run"))
    h.each("AC-8 P2: --purpose test --seed 42", STEP7, "error: seed 42 is a fixture seed; --purpose test takes only corpus-ocr seeds", extra=("--seed", "42", "--dry-run"))
    p3 = (
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "tuning", "--run-id", "fixture-vision-1", "--out", tuning_out)),
        ("vision_extract.py", ("--pipeline", "ocr_model", "--purpose", "tuning", "--run-id", "fixture-ocr-model-1", "--out", tuning_out)),
        ("ocr_regex.py", ("--purpose", "tuning", "--run-id", "fixture-ocr-regex-1", "--out", tuning_out)),
        ("tesseract_ocr.py", ("--purpose", "tuning", "--mode", "sweep", "--psm", "3")),
    )
    h.each("AC-8 P3: --purpose tuning --seed 31001", p3, "error: seed 31001 is not a fixture seed; --purpose tuning takes only FIXTURE_SEEDS",
           extra=(*fx, "--seed", "31001", "--dry-run"))
    h.each("AC-8 P1: seed 7777 (tuning)", p3, holdout, extra=(*fx, "--seed", "7777", "--dry-run"))

    smoke = tuple(("vision_extract.py", ("--pipeline", p, "--purpose", "smoke", "--run-id", "smoke", *fx, "--seed", "42")) for p in ("vision", "ocr_model"))
    h.each("AC-8 P1: seed 7777 (smoke)", smoke, holdout, extra=("--seed", "7777", "--dry-run"))
    inside = h.wt / "scorecard" / "smoke-runs"
    h.each("AC-8 P14: smoke --out inside the repo", smoke, f"error: smoke outputs go outside the repo; --out {inside} is inside it", extra=("--out", str(inside), "--dry-run"))
    calls = h.out / "calls.jsonl"
    have = sum(1 for r in pf_rows(h.out) if r.get("purpose") == "smoke")
    with calls.open("a") as fh:
        fh.writelines(json.dumps({"purpose": "smoke", "run_id": "smoke", "seed": 42, "source_file": "tamper.pdf"}) + "\n" for _ in range(10 - have))
    h.each("AC-8 P14: a ledger that already has 10 smoke rows", smoke, "error: smoke calls would exceed 10 (10 already in calls.jsonl)", extra=("--out", smoke_out, "--dry-run"))

    seeded = {f"runs/{argv[argv.index('--run-id') + 1]}/31001.json": (name, argv) for name, argv in STEP7[:3]}
    seeded["ocr/31001"] = STEP7[3]
    for rel, (name, argv) in seeded.items():
        h.restore()
        target = h.out / rel
        if rel.startswith("ocr/"):
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("[]\n")
        h.refuse("AC-8 P15: an existing output without --resume", name, (*argv, "--seed", "31001", "--dry-run"),
                 f"error: scorecard/ocr-compare/{rel} exists; pass --resume to recover an interrupted run (pages already attempted are never redone)")

    h.restore()
    v, o, r = (CURRENT["run_ids"][p] for p in ("vision", "ocr_model", "ocr_regex"))
    p20 = (
        ("vision_extract.py", ("--pipeline", "ocr_model", "--purpose", "test", "--run-id", v[0]), "--pipeline ocr_model", ", ".join(o)),
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "test", "--run-id", o[-1]), "--pipeline vision", ", ".join(v)),
        ("ocr_regex.py", ("--purpose", "test", "--run-id", next_run_id(r)), "ocr_regex.py", ", ".join(r)),
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "test", "--run-id", next_run_id(v)), "--pipeline vision", ", ".join(v)),
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "tuning", "--run-id", v[0], *fx, "--seed", "42", "--out", tuning_out), "--pipeline vision", "fixture-vision-<k>"),
        ("vision_extract.py", ("--pipeline", "vision", "--purpose", "smoke", "--run-id", "fixture-vision-1", *fx, "--seed", "42", "--out", smoke_out), "--pipeline vision", "smoke"),
    )
    for name, argv, who, expected in p20:
        rid, purpose = argv[argv.index("--run-id") + 1], argv[argv.index("--purpose") + 1]
        h.refuse("AC-8 P20", name, (*argv, "--dry-run"), f"error: --run-id {rid} is not valid for --purpose {purpose} with {who}; expected {expected}")

    h.restore()
    (h.out / "timing.jsonl").write_text(json.dumps({"kind": "gate", "poll_s": 60}) + "\n")
    h.refuse("AC-8 P22: --mode timed with a gate row already in timing.jsonl", STEP7[4][0], (*STEP7[4][1], "--dry-run"), "error: the timed pass runs once, for --purpose test only; timing.jsonl already has a gate row")
    h.restore()
    h.refuse("AC-8 P22: --mode timed --purpose tuning", "tesseract_ocr.py", ("--purpose", "tuning", "--mode", "timed", *fx, "--seed", "42", "--dry-run"),
             "error: the timed pass runs once, for --purpose test only; --purpose tuning writes no timing.jsonl")

    # AC-42: run order, on seeded copies.
    import scan_key

    for pipe in ("vision", "ocr_model"):
        if len(CURRENT["run_ids"][pipe]) != 2:
            continue
        p = CURRENT["run_ids"][pipe][0][:-2]
        run2 = ("--pipeline", pipe, "--purpose", "test", "--run-id", f"{p}-2", "--dry-run")
        run1 = ("--pipeline", pipe, "--purpose", "test", "--run-id", f"{p}-1", "--dry-run")
        h.restore()
        run_dir = h.out / "runs" / f"{p}-1"
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text(json.dumps({"run_id": f"{p}-1", "started_at": "2026-12-08T00:00:00.000Z"}) + "\n")
        h.refuse(f"AC-42 P18: {p}-1's run.json lacks finished_at", "vision_extract.py", run2,
                 f"error: run {p}-2 refused: {p}-1 is not finished (runs/{p}-1/run.json has no finished_at); finish or resume {p}-1 first")
        h.restore()
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text(json.dumps({"run_id": f"{p}-1", "started_at": "2026-12-08T00:00:00.000Z", "finished_at": "2026-12-08T01:00:00.000Z"}) + "\n")
        total = 0
        for seed, manifest in h.manifests.items():
            names = [e["source_file"] for e in scan_key.scan_only(manifest)]
            total += len(names)
            (run_dir / f"{seed}.json").write_text(json.dumps([{"source_file": n} for n in names]) + "\n")
        removed = len(scan_key.scan_only(h.manifests[31004]))
        (run_dir / "31004.json").unlink()
        h.refuse(f"AC-42 P18: one seed's {p}-1 records removed", "vision_extract.py", run2,
                 f"error: run {p}-2 refused: {p}-1 is not finished (records plus failures cover {total - removed} of {total} pages); finish or resume {p}-1 first")
        h.restore()
        with (h.out / "calls.jsonl").open("a") as fh:
            fh.write(json.dumps({"purpose": "test", "run_id": f"{p}-2", "seed": 31001, "source_file": "tamper.pdf"}) + "\n")
        line = f"error: run {p}-1 refused: calls.jsonl already has purpose:test rows for {p}-2; run 1 must finish before run 2 starts"
        h.refuse(f"AC-42 P19: {p}-1 once {p}-2 has test rows", "vision_extract.py", run1, line)
        h.refuse(f"AC-42 P19: {p}-1 once {p}-2 has test rows, with --resume", "vision_extract.py", (*run1, "--resume"), line)


def check_full(scratch: Path, args: Any, state: dict, checks: Checks) -> None:
    """The spec's tamper harness, plus the Docker and pixel proofs. First real run: T34."""
    if not os.environ.get("DOCMESS_BIZDATA_ROOT"):
        checks.add("--full: DOCMESS_BIZDATA_ROOT is set", False, UNSET_LINE)
        return
    for need in (OUT / "thresholds.json", OUT / "tesseract-image.json", OUT / "prompts" / "manifest.json"):
        if not need.is_file():
            checks.add(f"--full: {need.relative_to(REPO).as_posix()} is present", False, "required by --full")
            return
    missing = [s for s in TEST_SEEDS if not (OCR_ROOT / str(s) / "inbox").is_dir()]
    checks.add("--full: every local corpus-ocr/<seed>/inbox is present", not missing, missing)
    if missing:
        return
    t = json.loads((OUT / "thresholds.json").read_text())
    image = json.loads((OUT / "tesseract-image.json").read_text())
    real = (sha256_or_none(OUT / "calls.jsonl"), sha256_or_none(OUT / "timing.jsonl"))
    base = scratch_dir(scratch, "full")
    wt, fixtures = base / "wt", base / "fixtures"
    added = git(*NO_HOOKS, "worktree", "add", "--detach", str(wt), "HEAD")
    checks.add("--full: git worktree add <scratch>/wt HEAD", added.returncode == 0, first_line(added.stderr)[:100])
    if added.returncode != 0:
        return
    try:
        h = Tamper(base, wt, fixtures, checks)
        h.restore()
        seeds = [int(s) for s in t.get("tuning_seeds", [])]
        if regenerate_fixtures(wt, fixtures, seeds, checks):
            full_pixels(fixtures, t, checks)
            if STEP7:
                full_positive(h, checks)
                full_test_scope(h, checks)
                full_stamps(h, checks)
                full_run_scope(h, checks)
            else:
                skip("a current evidence set (--full: the positive control and the test-run tamper cases launch its run ids)")
            logged = [line for line in h.docker_log.read_text().splitlines() if line.strip()]
            checks.add("AC-6, AC-9: the runners asked docker for nothing but 'image inspect'", all(line.startswith("image inspect") for line in logged),
                       sorted({line.split()[0] for line in logged}))
            full_docker(wt, base, fixtures, t, image, checks)
    finally:
        git("worktree", "remove", "--force", str(wt))
        git("worktree", "prune")
        listed = git("worktree", "list", "--porcelain").stdout
        checks.add("--full: the tamper worktree is removed", not wt.exists() and str(wt) not in listed, str(wt))
    checks.add("--full: the repo's own calls.jsonl and timing.jsonl are untouched", (sha256_or_none(OUT / "calls.jsonl"), sha256_or_none(OUT / "timing.jsonl")) == real)


if __name__ == "__main__":
    sys.exit(main())
