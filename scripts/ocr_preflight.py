#!/usr/bin/env python3
"""The guard every OCR-comparison runner calls before it reads a page, makes a client or starts a container.

    from ocr_preflight import preflight
    ctx = preflight("test", "vision", [], None, "vision-1", resume=False, mode=None)

Not a script: tesseract_ocr.py, ocr_regex.py and vision_extract.py import it and call
``preflight`` first, and each prints ``preflight ok: <n> pages`` under its own ``--dry-run``.

**What it protects.** A comparison of three pipelines is only worth reading if the three were
pointed at the same pixels, scored against an answer key nobody touched after seeing a result,
and run under rules, prompts and thresholds that were fixed before the first test page was read.
Every one of those is a property of the tree at the moment a run starts, so every one is checked
here, at that moment, rather than reconstructed afterwards. The checks run in one fixed order,
stop at the first failure, print exactly one ``error: ...`` line (a few pass ``scan_key``'s
own multi-line text through) and exit 1. Before the guard passes nothing has been read past
the reference files, no client or container exists, and no ledger or timing row is written.

The numbers P1..P24 are stable labels from the spec, not the order. The order is:
P1, P2, P3, P20, P4, P5, P6, P7, P8, P9, P24, P10, P11, P11b, P12, P21, P21b, P19, P18, P22,
P13, P14, P15, P16, P17, P23 -- cheap argument checks first, then the answer key, then the
pre-registered files and the commits that froze them, then run state, then the pages.

**Which comparison a test run belongs to** is not written here. The registry,
``scorecard/ocr-compare/evidence-sets.json`` (read through ``evidence_sets``), names every
evidence set; the current one supplies the test run ids, the run order, the scorer whose rules
are stamped on each row and the commit that froze the guarded files. So a new comparison is a
registry entry and its own scorer, and the registry and its loader are guarded files themselves.

**No environment test hooks.** Each thing the guard asks the outside world -- git, ``docker
image inspect``, the current scorer's ``--print-rules-sha256`` -- is one module function, so
check_ocr_extract.py can replace it in-process for one cause at a time. The paths under
``scorecard/ocr-compare/`` are module attributes that ``relocate`` rebinds for the same
reason (the registry, and the run ids read from it, included); every runner reads them as
``ocr_preflight.<NAME>`` at call time, never by copying.

It also holds the few helpers the runners share -- the ledger append that ``fsync``s, the
millisecond timestamps, the host load figures -- so there is one of each.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_sets  # noqa: E402
import scan_key  # noqa: E402
from checks import FIXTURE_SEEDS  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"

IMAGE_TAG = "docmess-tesseract:5.5.0"
MODEL = "claude-sonnet-5-5"
HOLDOUT_SEED = 7777
SMOKE_CAP = 10
PIPELINES = ("vision", "ocr_model", "ocr_regex", "tesseract")
OCR_PIPELINES = ("tesseract", "ocr_model", "ocr_regex")
PURPOSES = ("test", "tuning", "smoke")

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
    "scorecard/ocr-compare/evidence-sets.json",
)
TUNING_PREFIX = {"vision": "fixture-vision", "ocr_model": "fixture-ocr-model", "ocr_regex": "fixture-ocr-regex"}
FIX = "  fix"

# Built from the registry's current set by relocate(): {pipeline: test run ids}, and for each
# model pipeline with a <p>-1, <p>-2 pair, run 2 -> <p> (P18) and run 1 -> <p> (P19).
# All empty when no set is current, so P20 then accepts no test run id.
TEST_RUN_IDS: dict[str, tuple[str, ...]] = {}
P18_PREFIX: dict[str, str] = {}
P19_PREFIX: dict[str, str] = {}


def run_order(current: dict[str, Any] | None) -> tuple[dict[str, tuple[str, ...]], dict[str, str], dict[str, str]]:
    """(TEST_RUN_IDS, P18_PREFIX, P19_PREFIX) for an evidence set, or all empty for None."""
    ids = {p: tuple(current["run_ids"].get(p, ())) if current else () for p in evidence_sets.PIPELINES}
    p18, p19 = {}, {}
    for pipeline in ("vision", "ocr_model"):
        pair = ids[pipeline]
        if len(pair) == 2 and pair[0].endswith("-1") and pair[1] == pair[0][:-2] + "-2":
            p19[pair[0]] = p18[pair[1]] = pair[0][:-2]
    return ids, p18, p19


def relocate(out: Path) -> None:
    """Point every scorecard/ocr-compare path at ``out``. The check uses it on scratch copies."""
    global OUT, CALLS, TIMING, RUNS, OCR_DIR, THRESHOLDS, PRICING, SOURCES, IMAGE_JSON, PROMPTS, REGISTRY
    global TEST_RUN_IDS, P18_PREFIX, P19_PREFIX
    OUT = Path(out)
    CALLS = OUT / "calls.jsonl"
    TIMING = OUT / "timing.jsonl"
    RUNS = OUT / "runs"
    OCR_DIR = OUT / "ocr"
    THRESHOLDS = OUT / "thresholds.json"
    PRICING = OUT / "pricing.json"
    SOURCES = OUT / "sources.json"
    IMAGE_JSON = OUT / "tesseract-image.json"
    PROMPTS = OUT / "prompts"
    REGISTRY = evidence_sets.REGISTRY = OUT / "evidence-sets.json"
    # A registry load() refuses still names its run ids here, so a test run gets past P20 to the
    # refusal that explains it: P6 when the registry is uncommitted, P24 when it is committed.
    try:
        current = evidence_sets.current(manifests_commit())
    except SystemExit:
        current = evidence_sets.current_as_written()
    TEST_RUN_IDS, P18_PREFIX, P19_PREFIX = run_order(current)


# ------------------------------------------------------------------------------ shared helpers


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def display(path: Path) -> str:
    """A path relative to the repo when it is inside it, else absolute."""
    try:
        return Path(path).resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return str(path)


def inside_repo(path: Path) -> bool:
    try:
        Path(path).resolve().relative_to(REPO.resolve())
        return True
    except ValueError:
        return False


def utc_ms(ns: int) -> str:
    """UTC ISO with milliseconds from a ``time.time_ns()`` value, e.g. 2026-12-08T03:10:02.417Z."""
    stamp = datetime.fromtimestamp(ns // 1_000_000_000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{stamp}.{(ns // 1_000_000) % 1000:03d}Z"


def parse_ms(stamp: str) -> int:
    """The inverse of utc_ms, in integer milliseconds since the epoch."""
    head, _, frac = stamp.rstrip("Z").partition(".")
    base = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return int(base.timestamp()) * 1000 + int((frac or "0")[:3].ljust(3, "0"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    """Append one row and fsync it, so the row exists on disk before the caller's next step."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def write_json(path: Path, obj: Any) -> None:
    """Deterministic JSON (indent 2, keys in insertion order, trailing newline), written atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def host_load() -> tuple[float, list[dict[str, Any]]]:
    """(1-minute load, [{comm, pcpu}] for processes at >= 25 % CPU outside this process tree)."""
    load1 = round(os.getloadavg()[0], 2)
    try:
        out = subprocess.run(["ps", "-Ao", "pid=,ppid=,pcpu=,comm="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return load1, []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            try:
                rows.append((int(parts[0]), int(parts[1]), float(parts[2]), parts[3]))
            except ValueError:
                continue
    children: dict[int, list[int]] = {}
    for pid, ppid, _, _ in rows:
        children.setdefault(ppid, []).append(pid)
    own, todo = set(), [os.getpid()]
    while todo:
        pid = todo.pop()
        if pid not in own:
            own.add(pid)
            todo.extend(children.get(pid, []))
    others = [
        {"comm": Path(comm).name, "pcpu": pcpu}
        for pid, _, pcpu, comm in rows
        if pcpu >= 25 and pid not in own
    ]
    return load1, others


# ------------------------------------------------------------------------------ the probes
# One function per question the guard asks the outside world, so a check can replace one.


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)


def uncommitted(paths: tuple[str, ...] | list[str]) -> list[str]:
    """For each path (file or directory), its first untracked or HEAD-differing file, or the
    path itself when nothing under it is tracked. [] when every path is committed as it stands."""
    bad = []
    for path in paths:
        status = git("status", "--porcelain", "--untracked-files=all", "--", path).stdout.splitlines()
        if status:
            bad.append(status[0][3:].split(" -> ")[-1].strip().strip('"'))
        elif not git("ls-files", "--", path).stdout.strip():
            bad.append(path)
    return bad


def last_commit(paths: tuple[str, ...] | list[str]) -> str:
    """The newest commit in HEAD's history touching any of the paths, or ''."""
    return git("log", "-1", "--format=%H", "HEAD", "--", *paths).stdout.strip()


def on_origin(sha: str) -> bool:
    """True when some origin/* branch contains sha."""
    out = git("branch", "-r", "--contains", sha).stdout.splitlines()
    return any(line.strip().startswith("origin/") and "->" not in line for line in out)


def manifests_commit() -> str:
    return scan_key.manifests_commit()


def load_test_manifests(corpus_root: Path) -> dict[int, dict]:
    return scan_key.load_test_manifests(corpus_root, require_committed=True)


def compare_rules(scorer: str) -> subprocess.CompletedProcess:
    """``<scorer> --print-rules-sha256``, the rules the current evidence set will be scored with."""
    return subprocess.run(
        [sys.executable, str(REPO / scorer), "--print-rules-sha256"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
    )


def image_id() -> str | None:
    """The local image's config sha256, or None when it is absent. TimeoutExpired propagates."""
    out = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE_TAG],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None


# After the probes, because reading the registry's current set asks manifests_commit().
relocate(REPO / "scorecard" / "ocr-compare")


# ------------------------------------------------------------------------------ the guard


@dataclass
class Preflight:
    purpose: str
    pipeline: str
    run_id: str | None
    seeds: list[int]
    corpus_root: Path
    manifests: dict[int, dict]
    pages: list[dict[str, Any]]
    stamps: dict[str, Any] = field(default_factory=dict)
    image_id: str | None = None


def _fail(line: str) -> None:
    raise SystemExit(line)


def _who(pipeline: str) -> str:
    return "ocr_regex.py" if pipeline == "ocr_regex" else f"--pipeline {pipeline}"


def _check_run_id(purpose: str, pipeline: str, run_id: str | None) -> None:
    if purpose == "smoke":
        expected, ok = "smoke", run_id == "smoke" and pipeline in ("vision", "ocr_model")
    elif purpose == "test":
        ids = TEST_RUN_IDS.get(pipeline, ())
        expected, ok = ", ".join(ids) or "no run id", run_id in ids
    else:
        prefix = TUNING_PREFIX.get(pipeline, "")
        expected = f"{prefix}-<k>" if prefix else "no run id"
        ok = bool(prefix) and run_id is not None and re.fullmatch(rf"{re.escape(prefix)}-\d+", run_id) is not None
    if not ok:
        _fail(f"error: --run-id {run_id} is not valid for --purpose {purpose} with {_who(pipeline)}; expected {expected}")


def reference_path(purpose: str, seed: int, corpus_root: Path) -> Path:
    return Path(corpus_root) / str(seed) / scan_key.PIXELS_NAME


def references(purpose: str, seed: int, corpus_root: Path) -> tuple[dict[str, str], Path]:
    path = reference_path(purpose, seed, corpus_root)
    return (scan_key.read_pixel_hashes(path) if path.is_file() else {}), path


def _coverage(run_dir: Path, manifests: dict[int, dict]) -> tuple[int, int]:
    """(pages covered exactly once by records plus failures, scan pages in total)."""
    covered = total = 0
    for seed, manifest in manifests.items():
        names = [e["source_file"] for e in scan_key.scan_only(manifest)]
        total += len(names)
        seen: list[str] = []
        for suffix in (".json", ".failures.json"):
            path = run_dir / f"{seed}{suffix}"
            if path.is_file():
                seen += [r.get("source_file") for r in json.loads(path.read_text())]
        covered += sum(1 for n in names if seen.count(n) == 1)
    return covered, total


def preflight(
    purpose: str,
    pipeline: str,
    seeds: list[int] | None,
    corpus_root: Path | None,
    run_id: str | None,
    resume: bool,
    mode: str | None,
    *,
    dry_run: bool = False,
    out: Path | None = None,
    ocr_root: Path | None = None,
    limit: int | None = None,
) -> Preflight:
    """Run every applicable check in the fixed order; SystemExit with the first failure's line."""
    if purpose not in PURPOSES:
        _fail(f"error: --purpose {purpose} is not one of {', '.join(PURPOSES)}")
    seeds = list(seeds or [])

    # P1, P2, P3: the seed is one this purpose may use.
    if HOLDOUT_SEED in seeds:
        _fail(f"error: seed {HOLDOUT_SEED} is the opened holdout and is never used here")
    for seed in seeds:
        if purpose == "test" and seed in FIXTURE_SEEDS:
            _fail(f"error: seed {seed} is a fixture seed; --purpose test takes only corpus-ocr seeds")
        if purpose != "test" and seed not in FIXTURE_SEEDS:
            _fail(f"error: seed {seed} is not a fixture seed; --purpose {purpose} takes only FIXTURE_SEEDS")

    # P20: the run id fits the purpose and pipeline.
    if pipeline != "tesseract" or run_id is not None:
        _check_run_id(purpose, pipeline, run_id)

    stamps: dict[str, Any] = {}
    if purpose == "test":
        corpus_root = Path(corpus_root) if corpus_root else scan_key.OCR_ROOT
        # P4: the answer key is the committed one.
        manifests = load_test_manifests(corpus_root)
        # P5
        for seed in seeds:
            if seed not in manifests:
                _fail(f"error: seed {seed} is not a test seed in corpus-ocr/MANIFESTS.sha256")
        seeds = seeds or list(manifests)
        manifests = {s: manifests[s] for s in seeds}

        # P6: every pre-registered file is committed as it stands.
        bad = uncommitted(GUARDED)
        if bad:
            _fail(f"error: {bad[0]} is not committed (untracked or differs from HEAD); commit A must hold it before a test run")
        # P7: the rules are the ones the thresholds were tuned with.
        rules = sha256_file(SCRIPTS / "ocr_regex.py") if (SCRIPTS / "ocr_regex.py").is_file() else "missing"
        recorded = json.loads(THRESHOLDS.read_text()).get("rules_sha256") if THRESHOLDS.is_file() else "missing"
        if rules != recorded:
            _fail(f"error: scripts/ocr_regex.py sha256 {rules} != thresholds.json rules_sha256 {recorded}")
        # P8: the prompts are the ones their manifest names.
        manifest_path = PROMPTS / "manifest.json"
        files = json.loads(manifest_path.read_text()).get("files", {}) if manifest_path.is_file() else {}
        if not files:
            _fail("error: prompts/manifest.json sha256 missing != prompts/manifest.json missing")
        for name, digest in files.items():
            actual = sha256_file(PROMPTS / name) if (PROMPTS / name).is_file() else "missing"
            if actual != digest:
                _fail(f"error: prompts/{name} sha256 {actual} != prompts/manifest.json {digest}")
        # P9
        try:
            stamps["manifests_commit"] = manifests_commit()
        except (SystemExit, Exception) as exc:  # noqa: BLE001 - any failure is the refusal
            _fail(f"error: cannot compute scan_key.manifests_commit(): {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}")
        if not stamps["manifests_commit"]:
            _fail("error: cannot compute scan_key.manifests_commit(): it returned an empty string")
        # P24: an evidence set is registered for this answer key; a registry load() refuses stops here too.
        current = evidence_sets.current(stamps["manifests_commit"])
        if current is None:
            _fail(f"error: no evidence set in {evidence_sets.REL} is current for manifests_commit {stamps['manifests_commit']}; "
                  "register one before a test run")
        scorer = current["scorer"]
        # P10
        if uncommitted([scorer]):
            _fail(f"error: {scorer} has uncommitted changes")
        # P11
        try:
            done = compare_rules(scorer)
            printed = (done.stdout or "").strip()
            if done.returncode != 0:
                detail = f"exit {done.returncode}" + (f": {(done.stderr or '').strip().splitlines()[0]}" if (done.stderr or "").strip() else "")
            elif not re.fullmatch(r"[0-9a-f]{64}", printed):
                detail = f"printed {printed[:80]!r}, not 64 hex characters"
            else:
                detail = ""
        except (OSError, subprocess.TimeoutExpired) as exc:
            detail = f"{type(exc).__name__}: {exc}"
        if detail:
            _fail(f"error: {scorer} --print-rules-sha256 failed: {detail}")
        # P11b: the rules are the ones the set registered.
        if printed != current["rules_sha256"]:
            _fail(f"error: {scorer} --print-rules-sha256 printed {printed}, but evidence set {current['id']} records {current['rules_sha256']}")
        stamps["compare_rules_sha256"] = printed
        # P12
        sha = last_commit([scorer])
        if not sha or not on_origin(sha):
            _fail(f"error: commit {sha or '<none>'} (last to touch {scorer}) is not on any origin branch; push it first")
        stamps["compare_rules_commit"] = sha
        # P21
        astar = last_commit(GUARDED)
        if not astar or not on_origin(astar):
            _fail(f"error: commit {astar or '<none>'} (last to touch a pre-registered path) is not on any origin branch; push it first")
        # P21b: A* is the commit that froze the current set's guarded files.
        frozen = evidence_sets.guarded_commit(current)
        if astar != frozen:
            _fail(f"error: A* {astar} is not evidence set {current['id']}'s guarded_commit {frozen}")
        stamps["guarded_commit"] = astar
        # P19: run 1 never starts once run 2 has begun.
        if run_id in P19_PREFIX:
            p = P19_PREFIX[run_id]
            if any(r.get("purpose") == "test" and r.get("run_id") == f"{p}-2" for r in read_jsonl(CALLS)):
                _fail(f"error: run {p}-1 refused: calls.jsonl already has purpose:test rows for {p}-2; run 1 must finish before run 2 starts")
        # P18: run 2 starts only after run 1 finished over every page.
        if run_id in P18_PREFIX:
            p = P18_PREFIX[run_id]
            run_json = RUNS / f"{p}-1" / "run.json"
            info = json.loads(run_json.read_text()) if run_json.is_file() else {}
            if not info.get("finished_at"):
                _fail(f"error: run {p}-2 refused: {p}-1 is not finished (runs/{p}-1/run.json has no finished_at); finish or resume {p}-1 first")
            all_manifests = load_test_manifests(corpus_root)
            covered, total = _coverage(RUNS / f"{p}-1", all_manifests)
            if covered != total:
                _fail(f"error: run {p}-2 refused: {p}-1 is not finished (records plus failures cover {covered} of {total} pages); finish or resume {p}-1 first")
    else:
        if not seeds:
            _fail(f"error: --purpose {purpose} needs --seed (fixture seeds only)")
        if corpus_root is None:
            _fail(f"error: --purpose {purpose} needs --corpus-root, the scratch fixture tree")
        corpus_root = Path(corpus_root)
        manifests = {}
        for seed in seeds:
            path = corpus_root / str(seed) / "manifest.json"
            if not path.is_file():
                _fail(f"error: no manifest at {display(path)}; regenerate seed {seed} into --corpus-root first")
            manifests[seed] = json.loads(path.read_text())

    # P22: the timed pass runs once, for the test purpose only.
    if pipeline == "tesseract" and mode == "timed":
        if purpose != "test":
            _fail(f"error: the timed pass runs once, for --purpose test only; --purpose {purpose} writes no timing.jsonl")
        if any(r.get("kind") == "gate" for r in read_jsonl(TIMING)):
            _fail("error: the timed pass runs once, for --purpose test only; timing.jsonl already has a gate row")

    # P13: the image is the recorded one.
    found_image = None
    if pipeline in OCR_PIPELINES:
        recorded = json.loads(IMAGE_JSON.read_text()).get("image_id") if IMAGE_JSON.is_file() else None
        try:
            found_image = image_id()
            shown = found_image or "missing"
        except subprocess.TimeoutExpired:
            found_image, shown = None, "missing (docker image inspect timed out after 30 s)"
        except OSError as exc:
            found_image, shown = None, f"missing ({exc})"
        if found_image is None or found_image != recorded:
            _fail(f"error: {IMAGE_TAG} is {shown}, tesseract-image.json records {recorded or 'missing'}")
        stamps["image_id"] = found_image

    # P14: smoke stays outside the repo and under its cap.
    if purpose == "smoke":
        if out is None or inside_repo(out):
            _fail(f"error: smoke outputs go outside the repo; --out {out} is inside it")
        n = sum(1 for r in read_jsonl(CALLS) if r.get("purpose") == "smoke")
        if n >= SMOKE_CAP:
            _fail(f"error: smoke calls would exceed {SMOKE_CAP} ({n} already in calls.jsonl)")

    # P15: an existing output is never overwritten.
    if not resume:
        targets: list[Path] = []
        if pipeline == "tesseract":
            if mode == "bulk":
                targets = [OCR_DIR / str(s) for s in seeds]
        elif run_id is not None:
            targets = [Path(out or RUNS) / run_id / f"{s}.json" for s in seeds]
        for target in targets:
            if target.exists():
                _fail(f"error: {display(target)} exists; pass --resume to recover an interrupted run (pages already attempted are never redone)")

    # P16: every scanned page has a pixel reference.
    pages: list[dict[str, Any]] = []
    thresholds_pages = json.loads(THRESHOLDS.read_text()).get("pages", {}) if purpose != "test" and THRESHOLDS.is_file() else None
    for seed in seeds:
        refs, ref_path = references(purpose, seed, corpus_root)
        for entry in scan_key.scan_only(manifests[seed]):
            key = f"{entry['source_file']}#1"
            if key not in refs:
                _fail(f"error: no pixel reference for {seed}/{key} in {display(ref_path)}")
            if thresholds_pages is not None and f"{seed}/{key}" not in thresholds_pages:
                _fail(f"error: no pixel reference for {seed}/{key} in {display(THRESHOLDS)}")
            pages.append({"seed": seed, "entry": entry, "page_sha256": refs[key]})
    if limit is not None:
        pages = pages[:limit]

    # P17: under --dry-run, every page's pixels now; in a run, each page as it is used.
    if dry_run:
        import page_pixels

        for page in pages:
            page_pixels.verified_scan(purpose, page["seed"], page["entry"]["source_file"], corpus_root)

    # P23: layer A and layer B read only OCR made from these pixels by the recorded image.
    if pipeline in ("ocr_model", "ocr_regex") and not dry_run:
        check_ocr_inputs(pages, ocr_root)

    return Preflight(purpose, pipeline, run_id, seeds, corpus_root, manifests, pages, stamps, found_image)


# ------------------------------------------------------------------------------ run.json, shared


def pixel_reference_sha256(purpose: str) -> str | None:
    """sha256 of corpus-ocr/MANIFESTS.sha256 for test, of thresholds.json for tuning and smoke."""
    if purpose == "test":
        return sha256_file(scan_key.OCR_ROOT / scan_key.INDEX_NAME)
    return sha256_file(THRESHOLDS) if THRESHOLDS.is_file() else None


def rehearsal_fields(guarded_commit: str | None) -> dict[str, Any]:
    """R (the first commit adding runs/fixture-*) and the guarded files changed between R and A*."""
    found = git("log", "--diff-filter=A", "--format=%H", "HEAD", "--", "scorecard/ocr-compare/runs/fixture-*").stdout.split()
    r = found[-1] if found else None
    changed: list[str] = []
    if r and guarded_commit:
        changed = sorted(git("diff", "--name-only", r, guarded_commit, "--", *GUARDED).stdout.split())
    return {"rehearsal_commit": r, "guarded_changes_after_rehearsal": changed}


def disclosures(guarded_changes: list[str] | None, model: bool) -> list[str]:
    out = [
        "one API call per page (plus at most one repair turn), not the Cowork fan-out with classification",
        "document_type, document_id and the envelope are stamped from the manifest for every pipeline",
    ]
    if model:
        out.append(
            "prompt caching was on for the system prompt; usd is the cached cost; "
            "the uncached cost is recomputable from the four token columns and pricing.json"
        )
    if guarded_changes:
        out.append(f"guarded files changed after the fixture rehearsal (commit R): {', '.join(guarded_changes)}")
    return out


def report_ok(ctx: Preflight) -> None:
    """The --dry-run success line every runner prints."""
    print(f"preflight ok: {len(ctx.pages)} pages")


def ocr_file(ocr_root: Path, seed: int, source_file: str) -> Path:
    return Path(ocr_root) / str(seed) / f"{Path(source_file).stem}.json"


def check_ocr_inputs(pages: list[dict[str, Any]], ocr_root: Path | None = None) -> None:
    """P23 over every page: the OCR file exists, parses, and names these pixels and this image."""
    root = Path(ocr_root) if ocr_root else OCR_DIR
    recorded_image = json.loads(IMAGE_JSON.read_text()).get("image_id") if IMAGE_JSON.is_file() else None
    chosen = None
    if root.resolve() == OCR_DIR.resolve() and THRESHOLDS.is_file():
        chosen = json.loads(THRESHOLDS.read_text()).get("psm", {}).get("chosen")
    for page in pages:
        seed, name = page["seed"], page["entry"]["source_file"]
        path = ocr_file(root, seed, name)
        head = f"error: no usable OCR for {seed}/{name}#1: {display(path)} "
        if not path.is_file():
            _fail(head + "is missing")
        try:
            ocr = json.loads(path.read_text())
            if not isinstance(ocr, dict):
                raise ValueError("not an object")
        except ValueError:
            _fail(head + "is not valid JSON")
        if ocr.get("page_sha256") != page["page_sha256"]:
            _fail(head + f"page_sha256 {ocr.get('page_sha256')} != reference {page['page_sha256']}")
        if ocr.get("image_id") != recorded_image:
            _fail(head + f"image_id {ocr.get('image_id')} != tesseract-image.json {recorded_image}")
        if chosen is not None and ocr.get("psm") != chosen:
            _fail(head + f"psm {ocr.get('psm')} != thresholds.json psm.chosen {chosen}")


if __name__ == "__main__":  # pragma: no cover - a module, not a script
    sys.exit("ocr_preflight.py is imported by the OCR runners, not run directly.")
