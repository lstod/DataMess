#!/usr/bin/env python3
"""Tesseract 5.5.0, in its digest-pinned image, over the verified scan pixels.

    scripts/tesseract_ocr.py --record-image --determinism --corpus-root /tmp/fx --seed 42
    scripts/tesseract_ocr.py --mode sweep --purpose tuning --psm 3 --corpus-root /tmp/fx --seed 42 --out /tmp/fx/psm3
    scripts/tesseract_ocr.py --mode bulk  --purpose test [--resume] [--dry-run]
    scripts/tesseract_ocr.py --mode timed --purpose test [--dry-run]

**Why in Docker.** ``requirements.txt`` keeps every system binary out of the Python install,
and Tesseract is one. So the engine lives in ``docker/tesseract/`` -- a Debian image pinned by
digest, with the two Tesseract packages pinned by version -- and this script is the only thing
that talks to it. Each page is one ``docker run`` of the fixed entrypoint ``ocr-page.sh``,
which runs one fixed command line and nothing else: no preprocessing, no config variables, no
word lists. What goes in on stdin is ``page_pixels.png_bytes`` of the page ``verified_scan``
just checked against its reference, so the engine sees the same pixels as the vision model.

**What may hang, and what is done about it.** A container can wedge and the daemon can go
away; neither may block a run forever on a shared machine. Every ``docker run`` has a timeout,
and a failed attempt -- a timeout, docker's own exit codes 125/126/127, or a daemon-connection
error -- is followed by ``docker kill`` on *that attempt's own name* only (30 s timeout), a
backoff of 5, 10, 20 s, and a fresh name ``...-a<k+1>``. Four failures stop the run (S4,
exit 3). Nothing else is ever killed, removed, inspected or pruned. A non-zero exit from
Tesseract itself is not a docker problem and is not retried.

**Modes.** ``--record-image`` writes ``tesseract-image.json`` (packages, image ID, the
entrypoint's hash); ``--determinism`` runs two seed 42 pages twice at PSM 3. ``sweep`` OCRs
fixture pages at a given PSM into scratch, for rule development and ``tune_thresholds.py``.
``bulk`` writes ``ocr/<seed>/<stem>.json`` for the test pages at the PSM ``thresholds.json``
chose -- there is no ``--psm`` for the test purpose. ``timed`` runs once, after a load gate,
one container at a time, and writes the Tesseract and layer B timing rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_preflight as pf  # noqa: E402
import page_pixels  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OCR_PAGE_SH = REPO / "docker" / "tesseract" / "ocr-page.sh"
BASE = "debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0"
ATTEMPTS = 4
DOCKER_FAILURE_CODES = (125, 126, 127)
DAEMON_ERRORS = ("Cannot connect to the Docker daemon", "error during connect")
PACKAGES = ("tesseract-ocr", "tesseract-ocr-eng", "libtesseract5", "liblept5", "libleptonica6")
PSM_CANDIDATES = (3, 4, 6, 11)
GATE = {"poll_s": 60, "max_wait_s": 7200, "threshold": 3.0}


def stop(line: str, code: int) -> None:
    print(line, file=sys.stderr)
    raise SystemExit(code)


# ------------------------------------------------------------------------------ one container


def docker_argv(name: str, psm: int, mount: Path | None = None) -> list[str]:
    """The one ``docker run`` command line. ``mount`` is the pre-declared fallback input mode only."""
    argv = ["docker", "run", "--rm", "-i", "--network", "none", "--cpus=2", "-e", "OMP_THREAD_LIMIT=1", "-e", f"PSM={psm}"]
    if mount is not None:
        argv += ["-v", f"{mount}:/in:ro"]
    return argv + ["--name", name, pf.IMAGE_TAG]


def container_name(pass_: str, seed: int | str, source_file: str, attempt: int) -> str:
    return f"docmess-tess-{pass_}-{seed}-{Path(source_file).stem}-a{attempt}"


def kill_own(name: str, kill_timeout: float) -> str:
    """docker kill on the name this process created for the attempt; '' or why it failed."""
    try:
        done = subprocess.run(["docker", "kill", name], capture_output=True, text=True, timeout=kill_timeout)
    except subprocess.TimeoutExpired:
        return f"; docker kill timed out after {kill_timeout:g} s"
    except OSError as exc:
        return f"; docker kill failed ({exc})"
    if done.returncode != 0 and "No such container" not in done.stderr:
        return f"; docker kill exited {done.returncode}"
    return ""


def with_attempts(
    what: str,
    names: Callable[[int], str],
    attempt: Callable[[str], subprocess.CompletedProcess],
    *,
    kill_timeout: float,
    sleep: Callable[[float], None],
) -> tuple[subprocess.CompletedProcess, int]:
    """Run attempt(name) up to four times under fresh names; S4 when docker keeps failing."""
    cause = ""
    for k in range(1, ATTEMPTS + 1):
        name = names(k)
        try:
            done = attempt(name)
        except subprocess.TimeoutExpired as exc:
            cause = f"attempt {k} timed out after {exc.timeout:g} s"
        except OSError as exc:
            cause = f"attempt {k} could not start docker ({exc})"
        else:
            stderr = done.stderr.decode("utf-8", "replace") if isinstance(done.stderr, bytes) else (done.stderr or "")
            daemon = next((d for d in DAEMON_ERRORS if d in stderr), None)
            if done.returncode in DOCKER_FAILURE_CODES or daemon:
                cause = f"attempt {k}: docker exit {done.returncode}" + (f", {daemon}" if daemon else "")
            elif done.returncode != 0:
                last = stderr.strip().splitlines()[-1] if stderr.strip() else ""
                stop(f"error: docker run for {what} failed {k} times (tesseract exit {done.returncode}: {last}); stopping", 3)
            else:
                return done, k
        cause += kill_own(name, kill_timeout)
        if k < ATTEMPTS:
            sleep(5 * 2 ** (k - 1))
    stop(f"error: docker run for {what} failed {ATTEMPTS} times ({cause}); stopping", 3)
    raise AssertionError("unreachable")


@dataclass
class PageRun:
    tsv: bytes
    attempts: int
    ts_ns: int
    wall_ns: int
    engine_wall_ns: int | None
    cpu_usec: int | None
    load1: float

    @property
    def retried(self) -> bool:
        return self.attempts > 1


def run_page(
    png: bytes,
    seed: int,
    source_file: str,
    psm: int,
    pass_: str,
    *,
    input_mode: str = "stdin",
    timeout: float = 300,
    kill_timeout: float = 30,
    sleep: Callable[[float], None] = time.sleep,
) -> PageRun:
    """One page through the container: the PNG bytes in, Tesseract's TSV and timings out."""
    timing: dict[str, int] = {}
    load1 = round(os.getloadavg()[0], 2)

    def attempt(name: str) -> subprocess.CompletedProcess:
        if input_mode == "mount":
            with tempfile.TemporaryDirectory(prefix="docmess") as tmp:
                (Path(tmp) / "page.png").write_bytes(png)
                timing["ts"] = time.time_ns()
                try:
                    return subprocess.run(docker_argv(name, psm, Path(tmp)), input=b"", capture_output=True, timeout=timeout)
                finally:
                    timing["end"] = time.time_ns()
        timing["ts"] = time.time_ns()
        try:
            return subprocess.run(docker_argv(name, psm), input=png, capture_output=True, timeout=timeout)
        finally:
            timing["end"] = time.time_ns()

    done, attempts = with_attempts(
        f"{seed}/{source_file}",
        lambda k: container_name(pass_, seed, source_file, k),
        attempt,
        kill_timeout=kill_timeout,
        sleep=sleep,
    )
    found: dict[str, int | None] = {"DOCMESS_ENGINE_WALL_NS": None, "DOCMESS_CPU_USEC": None}
    for line in done.stderr.decode("utf-8", "replace").splitlines():
        key, _, value = line.strip().partition("=")
        if key in found:
            found[key] = int(value) if value.strip().isdigit() else None
    return PageRun(done.stdout, attempts, timing["ts"], timing["end"] - timing["ts"], found["DOCMESS_ENGINE_WALL_NS"], found["DOCMESS_CPU_USEC"], load1)


def parse_tsv(tsv: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """(words, lines, text) from Tesseract's TSV. Lines group words by (block, par, line), in TSV order."""
    words: list[dict[str, Any]] = []
    rows = tsv.decode("utf-8", "replace").splitlines()
    for row in rows[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        text = "\t".join(cols[11:]).strip()
        if not text:
            continue
        left, top, width, height = (int(c) for c in cols[6:10])
        words.append(
            {
                "text": text,
                "conf": float(cols[10]),
                "bbox": [left, top, width, height],
                "block": int(cols[2]),
                "par": int(cols[3]),
                "line": int(cols[4]),
                "word": int(cols[5]),
            }
        )
    lines: list[dict[str, Any]] = []
    index: dict[tuple[int, int, int], dict[str, Any]] = {}
    for w in words:
        key = (w["block"], w["par"], w["line"])
        if key not in index:
            index[key] = {"n": len(lines) + 1, "x": w["bbox"][0], "y": w["bbox"][1], "text": "", "confs": [], "_words": []}
            lines.append(index[key])
        line = index[key]
        line["_words"].append(w["text"])
        line["confs"].append(round(w["conf"]))
        line["x"] = min(line["x"], w["bbox"][0])
        line["y"] = min(line["y"], w["bbox"][1])
    for line in lines:
        line["text"] = " ".join(line.pop("_words"))
    return words, lines, "\n".join(line["text"] for line in lines)


def image_record() -> dict[str, Any]:
    return json.loads(pf.IMAGE_JSON.read_text()) if pf.IMAGE_JSON.is_file() else {}


def ocr_record(run: PageRun, seed: int, source_file: str, page_sha256: str, psm: int) -> dict[str, Any]:
    """The §4.4 OCR file for one page."""
    image = image_record()
    words, lines, text = parse_tsv(run.tsv)
    return {
        "ts": pf.utc_ms(run.ts_ns),
        "seed": seed,
        "source_file": source_file,
        "page": 1,
        "page_sha256": page_sha256,
        "tesseract_version": image.get("tesseract_version"),
        "image_id": image.get("image_id"),
        "psm": psm,
        "oem": 1,
        "dpi": 200,
        "attempts": run.attempts,
        "tsv_sha256": hashlib.sha256(run.tsv).hexdigest(),
        "wall_s": round(run.wall_ns / 1e9, 3),
        "engine_wall_s": None if run.engine_wall_ns is None else round(run.engine_wall_ns / 1e9, 3),
        "cpu_s": None if run.cpu_usec is None else round(run.cpu_usec / 1e6, 3),
        "load1": run.load1,
        "text": text,
        "lines": lines,
        "words": words,
    }


def timed_row(run: PageRun, seed: int, source_file: str, page_sha256: str, bulk_tsv_sha256: str | None) -> dict[str, Any]:
    """The timed pass's tesseract row. wall_s and cpu_s are the successful attempt's only."""
    load1, others = pf.host_load()
    return {
        "kind": "row",
        "ts": pf.utc_ms(run.ts_ns),
        "pass": "timed",
        "run_id": None,
        "stage": "tesseract",
        "seed": seed,
        "source_file": source_file,
        "page_sha256": page_sha256,
        "wall_s": round(run.wall_ns / 1e9, 3),
        "cpu_s": None if run.cpu_usec is None else round(run.cpu_usec / 1e6, 3),
        "engine_wall_s": None if run.engine_wall_ns is None else round(run.engine_wall_ns / 1e9, 3),
        "load1": load1,
        "other_jobs": others,
        "retried": run.retried,
        "retry_count": run.attempts - 1,
        "tsv_matches_bulk": hashlib.sha256(run.tsv).hexdigest() == bulk_tsv_sha256,
    }


def regex_row(ocr: dict[str, Any], entry: dict[str, Any], thresholds: dict[str, Any], seed: int, page_sha256: str) -> dict[str, Any]:
    """Layer B on one page, timed in-process around the rules and the mapping only."""
    import ocr_regex

    ts = time.time_ns()
    wall0, cpu0 = time.perf_counter(), time.process_time()
    ocr_regex.build_records([entry], {entry["source_file"]: ocr}, thresholds)
    wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
    load1, others = pf.host_load()
    return {
        "kind": "row",
        "ts": pf.utc_ms(ts),
        "pass": "timed",
        "run_id": None,
        "stage": "ocr_regex",
        "seed": seed,
        "source_file": entry["source_file"],
        "page_sha256": page_sha256,
        "wall_s": round(wall, 6),
        "cpu_s": round(cpu, 6),
        "load1": load1,
        "other_jobs": others,
        "retried": False,
        "retry_count": 0,
    }


def load_gate(
    getload: Callable[[], tuple[float, float, float]] = os.getloadavg,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Wait, polling every 60 s for up to 7200 s, until the 1-minute load is <= 3.0."""
    start = getload()[0]
    waited, load = 0, start
    while load > GATE["threshold"] and waited < GATE["max_wait_s"]:
        sleep(GATE["poll_s"])
        waited += GATE["poll_s"]
        load = getload()[0]
    return {
        "kind": "gate",
        "ts": pf.utc_ms(time.time_ns()),
        **GATE,
        "waited_s": waited,
        "met": load <= GATE["threshold"],
        "load1_at_start": round(start, 2),
    }


# ------------------------------------------------------------------------------ modes


def record_image(input_mode: str, cpu_source: str, *, sleep: Callable[[float], None] = time.sleep, kill_timeout: float = 30) -> dict[str, Any]:
    """Write tesseract-image.json from the image itself: its packages and its config sha256."""

    def attempt(name: str) -> subprocess.CompletedProcess:
        argv = ["docker", "run", "--rm", "--network", "none", "--name", name, "--entrypoint", "dpkg-query", pf.IMAGE_TAG, "-W"]
        return subprocess.run(argv, capture_output=True, text=True, timeout=60)

    done, _ = with_attempts("image/dpkg-query", lambda k: f"docmess-tess-rec-a{k}", attempt, kill_timeout=kill_timeout, sleep=sleep)
    # dpkg-query -W names multi-arch packages <name>:<arch> (libtesseract5:arm64).
    installed = {name.split(":")[0]: v for name, v in (line.split("\t", 1) for line in done.stdout.splitlines() if "\t" in line)}
    packages = {p: installed[p].strip() for p in PACKAGES if p in installed}
    found = pf.image_id()
    if not found:
        raise SystemExit(f"error: docker image inspect found no {pf.IMAGE_TAG}; build it first:\n  docker build -t {pf.IMAGE_TAG} docker/tesseract")
    version = packages.get("tesseract-ocr", "").split("-")[0]
    record = {
        "tag": pf.IMAGE_TAG,
        "image_id": found,
        "base": BASE,
        "tesseract_version": f"tesseract {version}",
        "packages": packages,
        "input_mode": input_mode,
        "cpu_source": cpu_source,
        "ocr_page_sh_sha256": pf.sha256_file(OCR_PAGE_SH),
        "oem": 1,
        "lang": "eng",
        "dpi": 200,
        "determinism": [],
        "recorded_at": pf.utc_ms(time.time_ns()),
    }
    pf.write_json(pf.IMAGE_JSON, record)
    print(f"{pf.display(pf.IMAGE_JSON)}: {found}, {record['tesseract_version']}, input {input_mode}")
    return record


def determinism_pages(manifest: dict[str, Any]) -> list[str]:
    """Seed 42's first case 2 page and first case 8 page."""
    import scan_key

    scans = scan_key.scan_only(manifest)
    return [next(e["source_file"] for e in scans if e["bucket"] == case) for case in (2, 8)]


def determinism(ctx: pf.Preflight, psm: int, *, sleep: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    """Run the case 2 and case 8 pages twice each at psm, and append the pairs to tesseract-image.json."""
    record = image_record()
    pairs = []
    for name in determinism_pages(ctx.manifests[42]):
        png = page_pixels.png_bytes(page_pixels.verified_scan(ctx.purpose, 42, name, ctx.corpus_root))
        hashes = [hashlib.sha256(run_page(png, 42, name, psm, "det", input_mode=record.get("input_mode", "stdin"), sleep=sleep).tsv).hexdigest() for _ in range(2)]
        pairs.append({"page": f"42/{name}#1", "psm": psm, "tsv_sha256": hashes, "equal": hashes[0] == hashes[1]})
        print(f"determinism 42/{name}#1 psm {psm}: {'equal' if hashes[0] == hashes[1] else 'DIFFERENT'}")
    record["determinism"] = [*record.get("determinism", []), *pairs]
    pf.write_json(pf.IMAGE_JSON, record)
    return pairs


def ocr_pages(ctx: pf.Preflight, psm: int, pass_: str, out: Path, resume: bool, *, sleep: Callable[[float], None] = time.sleep) -> int:
    """sweep and bulk: verify each page, OCR it, write <out>/<seed>/<stem>.json. Returns pages written."""
    mode = image_record().get("input_mode", "stdin")
    written = 0
    for page in ctx.pages:
        seed, name = page["seed"], page["entry"]["source_file"]
        target = pf.ocr_file(out, seed, name)
        if resume and target.is_file():
            continue
        png = page_pixels.png_bytes(page_pixels.verified_scan(ctx.purpose, seed, name, ctx.corpus_root))
        run = run_page(png, seed, name, psm, pass_, input_mode=mode, sleep=sleep)
        pf.write_json(target, ocr_record(run, seed, name, page["page_sha256"], psm))
        written += 1
    return written


def timed(ctx: pf.Preflight, *, sleep: Callable[[float], None] = time.sleep) -> None:
    """The single timed pass: the gate row, then a tesseract row and an ocr_regex row per page."""
    thresholds = json.loads(pf.THRESHOLDS.read_text())
    psm = thresholds["psm"]["chosen"]
    mode = image_record().get("input_mode", "stdin")
    gate = load_gate(sleep=sleep)
    pf.append_jsonl(pf.TIMING, gate)
    print(f"load gate: met {gate['met']} after {gate['waited_s']} s")
    for page in ctx.pages:
        seed, entry = page["seed"], page["entry"]
        name = entry["source_file"]
        bulk = pf.ocr_file(pf.OCR_DIR, seed, name)
        bulk_sha = json.loads(bulk.read_text()).get("tsv_sha256") if bulk.is_file() else None
        png = page_pixels.png_bytes(page_pixels.verified_scan(ctx.purpose, seed, name, ctx.corpus_root))
        run = run_page(png, seed, name, psm, "timed", input_mode=mode, sleep=sleep)
        pf.append_jsonl(pf.TIMING, timed_row(run, seed, name, page["page_sha256"], bulk_sha))
        ocr = ocr_record(run, seed, name, page["page_sha256"], psm)
        pf.append_jsonl(pf.TIMING, regex_row(ocr, entry, thresholds, seed, page["page_sha256"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--record-image", action="store_true", help="Write tesseract-image.json from the built image.")
    ap.add_argument("--determinism", action="store_true", help="Seed 42 case 2 and case 8 pages twice each at PSM 3.")
    ap.add_argument("--input-mode", choices=("stdin", "mount"), default="stdin", help="With --record-image: how the PNG reaches the container.")
    ap.add_argument("--cpu-source", default="cgroup cpu.stat", help="With --record-image: where the container's CPU figure comes from.")
    ap.add_argument("--mode", choices=("sweep", "bulk", "timed"))
    ap.add_argument("--purpose", choices=pf.PURPOSES)
    ap.add_argument("--psm", type=int, help="Only with --mode sweep --purpose tuning.")
    ap.add_argument("--corpus-root", type=Path, help="The scratch fixture tree (tuning); corpus-ocr/ for test.")
    ap.add_argument("--seed", type=int, action="append", help="Repeatable. Every test seed when omitted (test).")
    ap.add_argument("--out", type=Path, help="With --mode sweep: where the OCR files go (scratch).")
    ap.add_argument("--resume", action="store_true", help="bulk: OCR only pages with no OCR file yet.")
    ap.add_argument("--dry-run", action="store_true", help="Run the preflight and verify every page's pixels; nothing else.")
    args = ap.parse_args()

    if args.psm is not None and (args.purpose != "tuning" or args.mode != "sweep"):
        ap.error("--psm exists only with --mode sweep --purpose tuning; the test PSM comes from thresholds.json psm.chosen")
    if args.record_image or args.determinism:
        if args.mode:
            ap.error("--record-image and --determinism take no --mode")
        if args.record_image:
            ctx = None
            record_image(args.input_mode, args.cpu_source)
        if args.determinism:
            ctx = pf.preflight("tuning", "tesseract", args.seed or [42], args.corpus_root, None, True, "det")
            if 42 not in ctx.seeds:
                ap.error("--determinism runs on seed 42")
            determinism(ctx, 3)
        return 0
    if not args.mode or not args.purpose:
        ap.error("--mode and --purpose are required (or --record-image / --determinism)")
    if args.mode == "sweep":
        if args.purpose != "tuning":
            ap.error("--mode sweep is for --purpose tuning")
        if args.psm not in PSM_CANDIDATES:
            ap.error(f"--mode sweep needs --psm, one of {PSM_CANDIDATES}")
        if not args.dry_run and args.out is None:
            ap.error("--mode sweep needs --out (scratch)")
    elif args.purpose != "test" and args.mode == "bulk":
        ap.error("--mode bulk is for --purpose test")

    ctx = pf.preflight(args.purpose, "tesseract", args.seed, args.corpus_root, None, args.resume, args.mode, dry_run=args.dry_run)
    if args.dry_run:
        pf.report_ok(ctx)
        return 0
    if args.mode == "sweep":
        n = ocr_pages(ctx, args.psm, "sweep", args.out, args.resume)
        print(f"sweep psm {args.psm}: {n} pages -> {args.out}")
    elif args.mode == "bulk":
        psm = json.loads(pf.THRESHOLDS.read_text())["psm"]["chosen"]
        n = ocr_pages(ctx, psm, "bulk", pf.OCR_DIR, args.resume)
        print(f"bulk psm {psm}: {n} pages -> {pf.display(pf.OCR_DIR)}")
    else:
        timed(ctx)
        print(f"timed: {len(ctx.pages)} pages -> {pf.display(pf.TIMING)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
