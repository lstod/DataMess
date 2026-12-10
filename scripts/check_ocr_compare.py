#!/usr/bin/env python3
"""The OCR comparison's Done-when conditions, as assertions.

    scripts/check_ocr_compare.py
    scripts/check_ocr_compare.py -v
    scripts/check_ocr_compare.py -v --only units --only synthetic --only manifests

Four labels, each runnable alone with a repeatable ``--only``:

- ``units`` -- the pure pieces of ``compare_ocr.py`` on fixed inputs: Wilson, the n/a rule, the
  ranking and its companions, run labelling, cost arithmetic, the render formats, the ledger stamp.
- ``synthetic`` -- builds tree S (seed 42's committed manifest, projected perfectly onto its scans,
  with one deliberate edit per run) and tree S2 (S with an empty ledger) in a scratch directory,
  runs the scorer on them in fixture mode, and holds the result to the spec's worked example.
  Then ``synthetic_registry()``: a set projected from S against the later-set assertions, and the
  registry tamper cases in scratch clones of the repo.
- ``manifests`` -- the committed test manifests' tags agree with their scans, so a mislabelled
  page surfaces before any paid call rather than as a strange per-case figure afterwards.
- ``report`` -- every evidence set in ``evidence-sets.json`` with a report regenerates it byte for
  byte on its own manifests: a set with ``reproduce_at`` in a scratch clone at that commit, the
  current set on HEAD's tree. A set with no ``runs/<id>/`` yet is pending; one with runs but no
  report fails, so an unfiltered "all checks pass" is not quotable while a comparison is half done.
  ``compare_ocr.py`` runs on HEAD's tree only for an argument-only refusal.

Restated, not imported
----------------------
Every figure the scorer is held to -- the interval, the labels, the formats, the prices, the
worked example -- is written out again here, so the harness can disagree with ``compare_ocr.py``.
A check that imported its expectations from the module under test would only prove the module
agrees with itself.

Nothing here writes inside the repo. Every scorer run goes to a scratch ``--out``, the drafts go
to a scratch ``--draft-dir``, and the last assertions of ``synthetic`` compare ``git status`` on
the protected paths before and after.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import Checks, base_parser, run  # noqa: E402
from checks import FIXTURE_SEEDS  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
COMPARE = SCRIPTS / "compare_ocr.py"
RECONCILE = SCRIPTS / "reconcile.py"
MANIFEST = REPO / "corpus" / "manifest.json"
OCR_ROOT = REPO / "corpus-ocr"
OCR_COMPARE = REPO / "scorecard" / "ocr-compare"
REPORT = OCR_COMPARE / "report.json"
ENV_FILE = REPO / ".env"
DOCS_DRAFT = Path(os.environ.get("DOCMESS_DOCS_DRAFT", REPO.parent / "DocMess-wt" / "docs-draft"))
COMPARE_REL = COMPARE.relative_to(REPO).as_posix()
CORPUS_REL = OCR_ROOT.relative_to(REPO).as_posix()
COMPARE_ROOT_REL = OCR_COMPARE.relative_to(REPO).as_posix()
MD_PATHS = [":(glob)scorecard/**/*.md", ":(glob)docs/**/*.md"]

LABELS = ["units", "synthetic", "manifests", "report"]

# ----- restated constants

TEST_SEEDS = (31001, 31002, 31003, 31004, 31005, 31006, 31008, 31009, 31010, 31011)
OPENED_SEED = 7777
Z = 1.959964
PLACES = 4
RECONCILE_SHA256 = "3d046f5ead0ee8cfc36b43a0cee8f363ae3cc28431633ac9769a8712d5561f9a"
SCHEMA_ID = "docmess-ocr-compare/1"

EC2_USD_PER_HOUR = 0.0725
EC2_VCPU = 2
USD_PER_VCPU_SECOND = 0.0000100694
PRICE_FIGURES = ("0.0725", "0.0000100694", "1.00694e-05")

NA = {
    "field_accuracy": "n/a (no values given)",
    "coverage": "n/a (no declared fields)",
    "over_flag_rate": "n/a (no declared fields)",
    "correct_of_declared": "n/a (no declared fields)",
    "flag_precision": "n/a (nothing flagged)",
    "flag_recall": "n/a (no hard fields)",
    "agreement": "n/a (no fields)",
    "earliest_test_row": "n/a (no test rows)",
}
K_GT_N = "interval undefined (k > n)"
NA_MODEL_COST = "n/a (no ledger rows)"
NA_REGEX_COST = "n/a (no timed regex rows)"

CELLS = {
    "overall": ["field_accuracy", "coverage", "flag_precision", "flag_recall", "correct_of_declared"],
    "1": ["field_accuracy", "coverage", "over_flag_rate", "correct_of_declared"],
    "2": ["field_accuracy", "coverage", "over_flag_rate"],
    "7": ["field_accuracy", "coverage", "flag_recall"],
    "8": ["field_accuracy", "coverage", "flag_recall"],
}
BUCKETS = ["1", "2", "7", "8"]
RUN_IDS = ["vision-1", "vision-2", "ocr-model-1", "ocr-model-2", "ocr-regex-1"]
RUN1_IDS = ["vision-1", "ocr-model-1", "ocr-regex-1"]
PAIRS = [("vision-1", "ocr-model-1"), ("vision-1", "ocr-regex-1"), ("ocr-model-1", "ocr-regex-1")]
CLASSES = ["correct", "correctly_flagged", "wrong", "hallucinated", "missed", "over_flagged", "declined"]

# (k, n) for each cell, from the bucket's counts.
K_N: dict[str, Callable[[dict[str, int]], tuple[int, int]]] = {
    "field_accuracy": lambda c: (c["correct"], c["correct"] + c["wrong"] + c["hallucinated"]),
    "coverage": lambda c: (c["declared"] - c["missed"], c["declared"]),
    "flag_precision": lambda c: (c["correctly_flagged"], c["correctly_flagged"] + c["over_flagged"] + c["declined"]),
    "flag_recall": lambda c: (c["hand_raised"], c["hard"]),
    "over_flag_rate": lambda c: (c["over_flagged"] + c["declined"], c["declared"]),
    "correct_of_declared": lambda c: (c["correct"], c["declared"]),
}

FORMATS = {
    "percentage": lambda v: f"{v*100:.1f}%",
    "interval": lambda lo, hi: f"({lo*100:.1f}\u2013{hi*100:.1f})",
    "count": lambda k, n: f"{k}/{n}",
    "delta": lambda d: f"{d*100:+.1f} pts",
    "money": lambda x: f"${x:.4f}",
    "seconds": lambda x: f"{x:.2f} s",
    "load": lambda x: f"{x:.1f}",
}
FORMAT_SOURCES = {
    "percentage": 'f"{v*100:.1f}%"',
    "interval": 'f"({lo*100:.1f}\u2013{hi*100:.1f})"',
    "count": 'f"{k}/{n}"',
    "delta": 'f"{d*100:+.1f} pts"',
    "money": 'f"${x:.4f}"',
    "seconds": 'f"{x:.2f} s"',
    "load": 'f"{x:.1f}"',
}
NUMERIC_TOKEN = re.compile(r"-?\d[\d,]*\.?\d*%?")
COUNT_TOKEN = re.compile(r"(?<![\d.,/])(\d+)/(\d+)(?![\d.,/])")

CONTRADICTS = "but answers fewer declared fields correctly"
SEPARATES = "but {run} answers more declared fields correctly"
REQUEST_ID_SENTENCE = (
    "The `ts` is written on this machine, so it is not off-machine evidence of when a call happened; the "
    "Anthropic `request_id` is."
)
CACHING_DISCLOSURE = "prompt caching was on for the system prompt of both model pipelines"
README_HEADER = "| Run | Field accuracy | Coverage | Flag precision | Flag recall |"
FORBIDDEN_IMPORTS = {"anthropic", "urllib", "requests", "socket", "docker"}

# A later set's report (spec §4, a later scorer's step 6), as the slots name its runs.
SLOT_GROUPS = {"vision": ("vision-1", "vision-2"), "ocr-model": ("ocr-model-1", "ocr-model-2")}
REGEX_SLOT = "ocr-regex-1"
OUTCOME_KEYS = ["matches_key", "matches_key_minus_stop", "other", "n"]
ORIGINAL_KEYS = ["ranking_headline", "report_sha256", "results"]
RUN_FILE_SUFFIXES = (".json", ".failures.json", ".trace.json")

# The worked example's tree (spec §4 "Synthetic tree").
PRICING = {"model": "synthetic", "per_mtok": {"input": 2.0, "cache_write_5m": 2.5, "cache_read": 0.1,
                                              "output": 10.0}, "url": "synthetic", "checked": "2026-12-07"}
BASE = datetime(2026, 12, 7, tzinfo=timezone.utc)


def synthetic_ts(i: int) -> str:
    """The ledger row at 0-based position i: 2026-12-07T00:00:00.000Z plus i seconds."""
    return (BASE + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


CASE7_LOW_REASON = "the totals block is cut off at the scan margin; the figure is read from what shows"
ABSTAIN = {"value": None, "confidence": "unreadable", "reason": "not found on page"}

AC24_PATHS = [":(glob)scorecard/*.json", "scorecard/scores.jsonl", "scorecard/scorecard.md",
              "scorecard/scorecard.png", "scripts/reconcile.py", "README.md", "docs/writeup.md"]
AC35_PATHS = ["corpus-ocr", "scripts/scan_key.py", "scripts/checks.py", "scorecard/ocr-compare/runs",
              "scorecard/ocr-compare/ocr", "scorecard/ocr-compare/prompts", "scorecard/ocr-compare/calls.jsonl",
              "scorecard/ocr-compare/timing.jsonl", "scorecard/ocr-compare/pricing.json",
              "scorecard/ocr-compare/thresholds.json"]


# ----- helpers


def _module():
    """compare_ocr, imported late so a syntax error in it is a failed assertion, not a crash."""
    import compare_ocr  # noqa: PLC0415

    return compare_ocr


def wilson(k: int, n: int) -> list[float]:
    p = k / n
    denom = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / denom
    half = (Z / denom) * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n))
    return [round(max(0.0, centre - half), PLACES), round(min(1.0, centre + half), PLACES)]


def cell_text(c: dict[str, Any]) -> str:
    if c.get("na"):
        return c["na"]
    return f"{FORMATS['percentage'](c['value'])} {FORMATS['interval'](*c['ci'])}, {FORMATS['count'](c['k'], c['n'])}"


def short_text(c: dict[str, Any]) -> str:
    if c.get("na"):
        return c["na"]
    return f"{FORMATS['percentage'](c['value'])} {FORMATS['interval'](*c['ci'])}"


def is_na(c: dict[str, Any] | None) -> bool:
    return c is None or c.get("na") is not None or c.get("ci") is None


def expected_verdict(a: str, ac: dict[str, Any], b: str, bc: dict[str, Any]) -> str:
    if is_na(ac) or is_na(bc):
        return "not separated (n/a)"
    if ac["ci"][0] > bc["ci"][1]:
        return f"{a} better"
    if bc["ci"][0] > ac["ci"][1]:
        return f"{b} better"
    return "not separated"


def expected_flags(v: str, a: str, a_cod: dict[str, Any], b: str, b_cod: dict[str, Any]) -> tuple[bool, bool, str | None]:
    if is_na(a_cod) or is_na(b_cod):
        return False, False, None
    contradicts = (v == f"{a} better" and a_cod["ci"][1] < b_cod["ci"][0]) or (
        v == f"{b} better" and b_cod["ci"][1] < a_cod["ci"][0])
    if v in ("not separated", "not separated (n/a)"):
        if a_cod["ci"][0] > b_cod["ci"][1]:
            return contradicts, True, a
        if b_cod["ci"][0] > a_cod["ci"][1]:
            return contradicts, True, b
    return contradicts, False, None


def nearest_rank_p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def refused(fn: Callable[[], Any]) -> tuple[bool, str]:
    try:
        fn()
    except SystemExit as exc:
        return True, str(exc)
    return False, "returned without refusing"


def first_line(text: str) -> str:
    return (text.strip().splitlines() or [""])[0][:150]


def compare(*args: Any) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(COMPARE), *map(str, args)], capture_output=True, text=True, cwd=REPO)


def argv_text(*args: Any) -> str:
    return "compare_ocr.py " + " ".join(map(str, args))


def git_status(paths: list[str]) -> str:
    return subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", *paths],
                          capture_output=True, text=True).stdout


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@contextlib.contextmanager
def patched(obj: Any, name: str, value: Any) -> Iterator[None]:
    original = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, original)


def tag_violations(seed: int, manifest: dict[str, Any]) -> list[str]:
    """The three §4 tag properties over every documents entry, one sentence per violation."""
    out = []
    for doc in manifest.get("documents", []):
        tags = list(doc.get("mess_cases") or [])
        name = f"{seed}/{doc.get('source_file')}"
        if doc.get("scanned") is not True:
            if set(tags) & {1, 2, 7, 8}:
                out.append(f"{name}: mess_cases {tags} on not scanned")
            continue
        case = (doc.get("degradation") or {}).get("case")
        if case == 1:
            ok = 1 in tags and not set(tags) & {2, 7, 8}
        else:
            ok = tags == [case]
        if not ok:
            out.append(f"{name}: mess_cases {tags} on case {case}")
    return out


# ----- units


def check_units(checks: Checks) -> None:
    c = _module()
    import reconcile  # noqa: PLC0415

    vectors = {(0, 10): [0.0, 0.2775], (10, 10): [0.7225, 1.0], (9, 10): [0.5958, 0.9821],
               (1, 10): [0.0179, 0.4042], (5, 10): [0.2366, 0.7634], (180, 189): [0.912, 0.9747],
               (0, 1): [0.0, 0.7935], (1, 1): [0.2065, 1.0]}
    got = {kn: c.wilson(*kn) for kn in vectors}
    bad = {f"{k}/{n}": got[(k, n)] for (k, n), want in vectors.items() if got[(k, n)] != want or wilson(k, n) != want}
    floats = all(type(x) is float for b in got.values() for x in b)
    checks.add("units: AC-10 Wilson reproduces the eight reference intervals as floats", not bad and floats,
               f"mismatches {bad}" if bad else f"8 vectors, all float {floats}")

    empties = {m: c.cell(m, 0, 0) for m in K_N}
    wrong = {m: e for m, e in empties.items()
             if e != {"value": None, "k": 0, "n": 0, "ci": None, "na": NA[m]}}
    checks.add("units: AC-11 an n = 0 cell is null with its metric's label, never 0", not wrong,
               str(wrong)[:150] if wrong else "; ".join(f"{m} {e['na']}" for m, e in empties.items())[:150])
    over = c.cell("over_flag_rate", 3, 2)
    checks.add("units: AC-11 k > n keeps the value, drops the interval, names why",
               over == {"value": 1.5, "k": 3, "n": 2, "ci": None, "na": K_GT_N}, str(over))

    checks.add("units: p95 of 1..20 is 19 (nearest rank) and median of [1,2,3,4] is 2.5",
               c.p95(list(range(1, 21))) == 19 == nearest_rank_p95(list(range(1, 21)))
               and c.median([1, 2, 3, 4]) == 2.5,
               f"p95 {c.p95(list(range(1, 21)))}, median {c.median([1, 2, 3, 4])}")

    def C(lo: float, hi: float) -> dict[str, Any]:
        return {"value": round((lo + hi) / 2, 4), "k": 1, "n": 2, "ci": [lo, hi], "na": None}

    NAC = {"value": None, "k": 0, "n": 0, "ci": None, "na": NA["field_accuracy"]}
    cases = [
        (("A", C(0.61, 0.7), "B", C(0.5, 0.6)), "A better"),
        (("A", C(0.5, 0.6), "B", C(0.61, 0.7)), "B better"),
        (("A", C(0.6, 0.7), "B", C(0.5, 0.6)), "not separated"),
        (("A", C(0.55, 0.7), "B", C(0.5, 0.6)), "not separated"),
        (("A", NAC, "B", C(0.5, 0.6)), "not separated (n/a)"),
    ]
    seen = [c.verdict(*args) for args, _ in cases]
    checks.add("units: AC-13 strict separation ranks; touching or overlapping bounds do not",
               seen == [w for _, w in cases], " | ".join(seen))

    table = [
        ("A better", C(0.1, 0.2), C(0.3, 0.4), (True, False, None)),
        ("A better", C(0.1, 0.35), C(0.3, 0.4), (False, False, None)),
        ("B better", C(0.3, 0.4), C(0.1, 0.2), (True, False, None)),
        ("B better", C(0.1, 0.2), C(0.3, 0.4), (False, False, None)),
        ("not separated", C(0.9801, 1.0), C(0.4268, 0.568), (False, True, "A")),
        ("not separated", C(0.4268, 0.568), C(0.9801, 1.0), (False, True, "B")),
        ("not separated", C(0.5, 0.6), C(0.6, 0.7), (False, False, None)),
        ("not separated (n/a)", C(0.9, 1.0), C(0.1, 0.2), (False, True, "A")),
        ("A better", {**NAC, "na": NA["correct_of_declared"]}, C(0.3, 0.4), (False, False, None)),
        ("not separated", C(0.9, 1.0), {**NAC, "na": NA["correct_of_declared"]}, (False, False, None)),
    ]
    rows = [(c.companion_flags(v, "A", a, "B", b), want) for v, a, b, want in table]
    mismatches = [f"row {i}: {got} != {want}" for i, (got, want) in enumerate(rows, 1) if tuple(got) != want]
    checks.add("units: AC-33 the companion truth table (contradicts, separates, run)", not mismatches,
               "; ".join(mismatches) if mismatches else f"{len(table)} rows match")

    def R(run: str, ts: Any) -> dict[str, Any]:
        return {"run_id": run, "purpose": "test", "call": "primary", "attempt": 1, "ts": ts,
                "request_id": f"req_{run}_{ts}", "source_file": "x.pdf"}

    t = "2026-12-07T00:00:{:02d}.000Z".format
    accept = c.run_order([R("vision-1", t(1)), R("vision-1", t(3)), R("vision-2", t(4))], "vision", fixture=False)
    checks.add("units: AC-37 run 1 strictly before run 2 is accepted and recorded",
               accept["checked"] is True and accept["run1_last_ts"] == t(3) and accept["run2_first_ts"] == t(4),
               str(accept)[:150])
    order_cases = [
        ("equal ts", [R("vision-1", t(2)), R("vision-2", t(2))],
         f"error: run labelling: vision-1 last test call {t(2)} is not before vision-2 first test call {t(2)}"),
        ("run 1's last after run 2's first", [R("vision-1", t(1)), R("vision-1", t(5)), R("vision-2", t(3))],
         f"error: run labelling: vision-1 last test call {t(5)} is not before vision-2 first test call {t(3)}"),
        ("run 2 first", [R("vision-2", t(1)), R("vision-1", t(2))],
         f"error: run labelling: vision-1 last test call {t(2)} is not before vision-2 first test call {t(1)}"),
        ("an unparseable ts on a non-earliest row", [R("vision-1", t(1)), R("vision-1", "yesterday"),
                                                      R("vision-2", t(3))], "error: run labelling: vision-1"),
        ("an empty run 2 in test mode", [R("vision-1", t(1))], "error: run labelling: vision-2 has no"),
    ]
    for name, rows_, want in order_cases:
        ok, msg = refused(lambda r=rows_: c.run_order(r, "vision", fixture=False))
        checks.add(f"units: AC-37 refuses {name}", ok and msg.startswith(want) and
                   "run 1 is fixed by time; escalate to the orchestrator, do not relabel" in msg, first_line(msg))
    empty = c.run_order([R("vision-1", t(1))], "vision", fixture=True)
    keys = ["run1_first_ts", "run1_first_request_id", "run1_last_ts", "run1_last_request_id",
            "run2_first_ts", "run2_first_request_id"]
    checks.add("units: AC-37 an empty run 2 in fixture mode is checked false, six keys null",
               empty == {"checked": False, **{k: None for k in keys}}, str(empty)[:150])

    def F(outcome: str, confidence: str, produced: Any) -> dict[str, Any]:
        return {"outcome": outcome, "confidence": confidence, "produced": produced}

    key = (42, "INV-2026-0912", "invoice_number")
    pairs = [
        ("two different wrong values at the same confidence",
         F("wrong", "high", "1,200.00"), F("wrong", "high", "1,300.00"), (1, 0)),
        ("the same value at different confidence", F("correct", "high", "INV-2026-0912"),
         F("correct", "low", "INV-2026-0912"), (1, 0)),
        ("INV-2026-0912 against INV-2026-09l2, same outcome and confidence", F("correct", "high", "INV-2026-0912"),
         F("correct", "high", "INV-2026-09l2"), (1, 1)),
        ("a row in one run only (absent)", F("correct", "high", "INV-2026-0912"), None, (0, 0)),
    ]
    seen_agreement = []
    for name, one, two, (outcome_k, exact_k) in pairs:
        got = c.agreement({key: one}, {key: two} if two else {}, {key: "1"})["overall"]
        seen_agreement.append(f"{got['outcome']['k']}/{got['outcome']['n']} {got['exact']['k']}/{got['exact']['n']}")
        ok = (got["outcome"]["k"], got["outcome"]["n"], got["exact"]["k"], got["exact"]["n"]) == (
            outcome_k, 1, exact_k, 1)
        if not ok:
            break
    checks.add("units: AC-14 agreement: different wrong values and different confidence agree on outcome only; "
               "a folded look-alike agrees exactly; a one-run row is absent", ok and len(seen_agreement) == 4,
               "; ".join(f"{n.split(',')[0]}: {s}" for (n, *_), s in zip(pairs, seen_agreement))[:150])

    counts = {"correct": 94, "correctly_flagged": 0, "wrong": 0, "hallucinated": 0, "missed": 0,
              "over_flagged": 95, "declined": 0, "declared": 189, "hard": 0, "hand_raised": 0}
    b1 = c.bucket_cells("1", counts)
    checks.add("units: over_flag_rate is (over_flagged + declined) / declared",
               (b1["over_flag_rate"]["k"], b1["over_flag_rate"]["n"]) == K_N["over_flag_rate"](counts) == (95, 189)
               and b1["over_flag_rate"]["value"] == 0.5026, str(b1["over_flag_rate"]))
    checks.add("units: correct_of_declared is correct / declared",
               (b1["correct_of_declared"]["k"], b1["correct_of_declared"]["n"]) == (94, 189)
               and b1["correct_of_declared"]["value"] == 0.4974
               and b1["correct_of_declared"]["ci"] == wilson(94, 189) == [0.4268, 0.568],
               str(b1["correct_of_declared"]))
    checks.add("units: case 1 has no flag_recall cell and exactly its four promised cells",
               sorted(b1) == sorted(["counts", *CELLS["1"]]), str(sorted(b1)))

    ec2 = c.PRICES["ec2_c7g_large_us_east_1"]
    derived = round(ec2["usd_per_hour"] / ec2["vcpu"] / 3600, 10)
    checks.add("units: the EC2 per-vCPU-second rate is round(usd_per_hour / vcpu / 3600, 10) from PRICES",
               c.USD_PER_VCPU_SECOND == derived == round(EC2_USD_PER_HOUR / EC2_VCPU / 3600, 10) == USD_PER_VCPU_SECOND
               and ec2["usd_per_hour"] == EC2_USD_PER_HOUR and ec2["vcpu"] == EC2_VCPU,
               f"{c.USD_PER_VCPU_SECOND} from ${ec2['usd_per_hour']}/h over {ec2['vcpu']} vCPU")
    canonical = json.dumps(c.RULES, sort_keys=True, separators=(",", ":"))
    found = [f for f in PRICE_FIGURES if f in canonical]
    checks.add("units: RULES names its rates by PRICES key and holds no price figure", not found,
               f"found {found}" if found else f"none of {', '.join(PRICE_FIGURES)}")

    fixed = [
        (c.pct(0.875), "87.5%"), (c.interval([0.5291, 0.9776]), "(52.9\u201397.8)"), (c.count(7, 8), "7/8"),
        (c.delta(-0.0123), "-1.2 pts"), (c.delta(0.02), "+2.0 pts"), (c.money(3.0), "$3.0000"),
        (c.seconds(10), "10.00 s"), (c.load(2.5), "2.5"),
    ]
    restated = [FORMATS["percentage"](0.875), FORMATS["interval"](0.5291, 0.9776), FORMATS["count"](7, 8),
                FORMATS["delta"](-0.0123), FORMATS["delta"](0.02), FORMATS["money"](3.0),
                FORMATS["seconds"](10), FORMATS["load"](2.5)]
    checks.add("units: each render format on fixed inputs",
               [g for g, _ in fixed] == [w for _, w in fixed] == restated, " ".join(g for g, _ in fixed))
    registered = {k: v for k, v in c.RULES["render"].items() if k in FORMAT_SOURCES}
    checks.add("units: RULES registers exactly the restated format strings", registered == FORMAT_SOURCES,
               str(sorted(set(registered.items()) ^ set(FORMAT_SOURCES.items())))[:150] or "7 formats")

    R = {"seeds": [31001], "pages": {"total": 8},
         "results": {"c": {"value": 0.875, "ci": [0.5291, 0.9776], "k": 7, "n": 8, "na": None}},
         "time": {"per_page": {"vision": {"wall_s": {"median": 1.0, "p95": 2.0, "n": 8, "na": None}}},
                  "load1": {"vision": {"min": 1.0, "median": 2.0, "max": 3.0, "rows_at_or_below_3": 5, "n": 8,
                                       "na": None}}}}
    got = stray_tokens("| `a` | 87.5% (52.9\u201397.8), 7/8 | 8/8 | 5/8 | 1.00 s |", R)
    checks.add("units: AC-29 a cell, a time n/pages and a load count/n pass the draft token rule", got == [], str(got))
    got = stray_tokens("| `a` | 8 |", R)
    checks.add("units: AC-29 a bare integer in a draft table row is stray", got == ["8"], str(got))
    got = stray_tokens("| `a` | 3/7 |", R)
    checks.add("units: AC-29 a k/n that is no report pair is stray", got == ["3/7"], str(got))
    got = stray_tokens("| `a` | 31001 |", R)
    checks.add("units: AC-29 a seed number is allowed", got == [], str(got))
    got = stray_tokens("Rows: 8", R)
    checks.add("units: AC-29 numbers outside table rows are not checked", got == [], str(got))

    printed = compare("--print-rules-sha256", "--root", "/nonexistent", "--corpus-root", "/nonexistent")
    want = hashlib.sha256(canonical.encode()).hexdigest()
    checks.add("units: --print-rules-sha256 prints the sha256 of the canonical RULES JSON, reading nothing",
               printed.returncode == 0 and printed.stdout.strip() == want == c.rules_sha256(),
               f"exit {printed.returncode} {printed.stdout.strip()}")

    current = c.rules_sha256()
    old = "0" * 63 + "1"
    row = {"purpose": "test", "run_id": "vision-1", "source_file": "x.pdf"}
    tuning = {"purpose": "tuning", "run_id": "vision-1", "source_file": "x.pdf"}
    ok_rows = [tuning, {**row, "compare_rules_sha256": current}]
    checks.add("units: AC-36 a ledger stamped with the current RULES passes (unstamped tuning ignored)",
               c.validate_stamps(ok_rows, current, c.AMENDMENTS) == [current], "returns [current]")
    for name, rows_ in (("an unstamped test row", [row]),
                        ("a stamp that is neither current nor amended", [{**row, "compare_rules_sha256": old}])):
        ok, msg = refused(lambda r=rows_: c.validate_stamps(r, current, c.AMENDMENTS))
        checks.add(f"units: AC-36 refuses {name}", ok and "compare_rules_sha256" in msg, first_line(msg))
    amendment = [{"from": old, "to": current, "spec_revision": "synthetic", "reason": "units check"}]
    with patched(c, "AMENDMENTS", amendment):
        amended = c.validate_stamps([{**row, "compare_rules_sha256": old}], current, c.AMENDMENTS)
    checks.add("units: AC-36 an AMENDMENTS 'from' whose 'to' is current is accepted, then removed",
               amended == [old] and c.AMENDMENTS == [], f"{amended}, AMENDMENTS after {c.AMENDMENTS}")

    original = reconcile.CONFUSABLE
    canary_ok, msg = True, ""
    try:
        c.canaries()
    except SystemExit as exc:
        canary_ok, msg = False, str(exc)
    checks.add("units: AC-7 both folding canaries pass", canary_ok, first_line(msg) or "on True, off False")
    with c.folding_off():
        inside = reconcile.CONFUSABLE == str.maketrans({})
    checks.add("units: AC-7 folding off empties CONFUSABLE and puts the same table back",
               inside and reconcile.CONFUSABLE == original, f"empty inside {inside}")
    digest = hashlib.sha256(RECONCILE.read_bytes()).hexdigest()
    checks.add("units: AC-7 reconcile.py is unchanged", digest == RECONCILE_SHA256, digest)

    def doc(name: str, scanned: bool, case: int | None, tags: list[int]) -> dict[str, Any]:
        out: dict[str, Any] = {"source_file": name, "scanned": scanned, "mess_cases": tags}
        if case is not None:
            out["degradation"] = {"case": case}
        return out

    clean = {"documents": [doc("a.pdf", False, None, [3]), doc("b.pdf", True, 1, [1, 4]),
                           doc("c.pdf", True, 7, [7]), {"source_file": "d.pdf", "scanned": False}]}
    tagged = {"documents": [doc("a.pdf", False, None, [7]), doc("b.pdf", True, 1, [1])]}
    mixed = {"documents": [doc("c.pdf", True, 7, [1, 7]), doc("e.pdf", True, 1, [2]), doc("f.pdf", True, 8, [])]}
    found = {s: tag_violations(s, m) for s, m in ((9001, clean), (9002, tagged), (9003, mixed))}
    named = [v.split(":")[0] for v in found[9002] + found[9003]]
    checks.add("units: AC-38 the tag properties pass a clean manifest and name each violation",
               found[9001] == [] and named == ["9002/a.pdf", "9003/c.pdf", "9003/e.pdf", "9003/f.pdf"],
               "; ".join(found[9002] + found[9003])[:150])


# ----- the synthetic trees


def build_tree(base: Path) -> dict[str, Any]:
    """Tree S (spec §4), plus what the assertions need to know about it."""
    import reference_run  # noqa: PLC0415
    import scan_key  # noqa: PLC0415

    raw = MANIFEST.read_bytes()
    manifest = json.loads(raw)
    s = manifest["seed"]
    scans = scan_key.scan_only(manifest)
    files = [e["source_file"] for e in scans]
    bucket_of = {e["source_file"]: str(e["bucket"]) for e in scans}
    pixels = {f: hashlib.sha256(f"synthetic:{s}/{f}".encode()).hexdigest() for f in files}

    root = base / "S"
    (root / str(s)).mkdir(parents=True)
    (root / str(s) / "manifest.json").write_bytes(raw)
    (root / str(s) / "scan-pixels.sha256").write_text(
        "".join(sorted(f"{pixels[f]}  {f}#1\n" for f in files)))

    projected = [r for r in reference_run.project(manifest) if r["source_file"] in bucket_of]
    projected.sort(key=lambda r: r["source_file"])

    vision1 = copy.deepcopy(projected)
    case7 = next(r for r in vision1 if bucket_of[r["source_file"]] == "7")
    truth = next(d for d in manifest["documents"] if d["source_file"] == case7["source_file"])["fields"]["total_due"]
    case7["fields"]["total_due"] = {"value": truth["value"], "confidence": "low", "evidence": truth["where"],
                                    "reason": CASE7_LOW_REASON}

    model1 = copy.deepcopy(projected)
    edited = next(r for r in model1 if bucket_of[r["source_file"]] == "1"
                  and "1" in str((r["fields"].get("invoice_number") or {}).get("value") or ""))
    before = edited["fields"]["invoice_number"]["value"]
    edited["fields"]["invoice_number"]["value"] = before.replace("1", "l", 1)

    regex1 = copy.deepcopy(projected)
    case1 = sorted((r["document_id"], name, r["source_file"]) for r in regex1 if bucket_of[r["source_file"]] == "1"
                   for name in r["fields"])
    by_file = {r["source_file"]: r for r in regex1}
    for i, (_doc, name, f) in enumerate(case1):
        if i % 2 == 0:
            by_file[f]["fields"][name] = dict(ABSTAIN)

    runs = {"vision-1": vision1, "vision-2": projected, "ocr-model-1": model1, "ocr-model-2": projected,
            "ocr-regex-1": regex1}
    for run_id, records in runs.items():
        (root / "runs" / run_id).mkdir(parents=True)
        (root / "runs" / run_id / f"{s}.json").write_text(json.dumps(records, indent=2) + "\n")

    (root / "ocr" / str(s)).mkdir(parents=True)
    for f in files:
        (root / "ocr" / str(s) / f"{Path(f).stem}.json").write_text(json.dumps({
            "page_sha256": pixels[f], "image_id": "sha256:synthetic", "tesseract_version": "synthetic",
            "cpu_s": 2.0, "wall_s": 3.0, "engine_wall_s": 2.5, "text": "", "words": []}, indent=2) + "\n")
    (root / "pricing.json").write_text(json.dumps(PRICING, indent=2) + "\n")

    p = PRICING["per_mtok"]

    def usd(inp: int, out: int) -> float:
        return round((inp * p["input"] + out * p["output"]) / 1e6, 6)

    def call(purpose: str, run_id: str, f: str, inp: int = 1000, out: int = 100, retried: bool = False):
        return {"run_id": run_id, "purpose": purpose, "seed": s, "source_file": f, "page_sha256": pixels[f],
                "call": "primary", "attempt": 2 if retried else 1, "retried": retried,
                "model_requested": "synthetic", "model_returned": "synthetic",
                "input_tokens": inp, "output_tokens": out, "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0, "usd": usd(inp, out), "compare_rules_sha256": "synthetic"}

    calls = [call("tuning", "tuning", files[0]), call("smoke", "smoke", files[0])]
    calls += [call("test", "vision-1", f) for f in files] + [call("test", "vision-1", files[-1], 0, 0, True)]
    for run_id in ("vision-2", "ocr-model-1", "ocr-model-2"):
        calls += [call("test", run_id, f) for f in files]
    for i, row in enumerate(calls):
        row["ts"] = synthetic_ts(i)
        row["request_id"] = f"req_synthetic_{i}"
    write_jsonl(root / "calls.jsonl", calls)

    timing = [{"kind": "gate", "load1_at_start": 2.5, "met": True, "waited_s": 0}]
    for f in files:
        common = {"kind": "row", "seed": s, "source_file": f, "retried": False}
        timing.append({**common, "stage": "tesseract", "pass": "timed", "run_id": None,
                       "wall_s": 3.0, "cpu_s": 2.0, "load1": 2.0})
        timing.append({**common, "stage": "ocr_regex", "pass": "timed", "run_id": "ocr-regex-1",
                       "wall_s": 0.05, "cpu_s": 0.04})
        for stage, prefix in (("vision", "vision"), ("ocr_model", "ocr-model")):
            for k in (1, 2):
                timing.append({**common, "stage": stage, "pass": "run", "run_id": f"{prefix}-{k}", "wall_s": 10.0})
    timing.append({"kind": "row", "seed": s, "source_file": files[-1], "retried": True, "stage": "vision",
                   "pass": "run", "run_id": "vision-1", "wall_s": 99.0})
    write_jsonl(root / "timing.jsonl", timing)

    s2 = base / "S2"
    shutil.copytree(root, s2)
    (s2 / "calls.jsonl").write_text("")

    return {"S": root, "S2": s2, "seed": s, "manifest": manifest, "files": files, "bucket_of": bucket_of,
            "runs": runs, "case7_file": case7["source_file"], "edited_file": edited["source_file"],
            "edited_from": before, "abstained": len(case1[::2]), "case1_fields": len(case1)}


def fixture_args(root: Path, seed: int, out: Path, *extra: Any) -> list[Any]:
    return ["--root", root, "--corpus-root", root, "--seed", seed, "--allow-fixture-seeds", "--out", out, *extra]


# ----- assertions shared by synthetic and report


def assert_structure(checks: Checks, p: str, report: dict[str, Any], manifests: dict[int, dict],
                     schema: str = SCHEMA_ID) -> None:
    import scan_key  # noqa: PLC0415

    seeds = report["seeds"]
    mismatched = [f"{s}/{e['source_file']}" for s in seeds for e in scan_key.scan_only(manifests[s])
                  for d in manifests[s]["documents"] if d.get("source_file") == e["source_file"]
                  and str(e["bucket"]) != str(d["degradation"]["case"])]
    total = sum(1 for s in seeds for d in manifests[s]["documents"] if d.get("scanned") is True)
    checks.add(f"{p}AC-8 every scan's bucket is its degradation.case", not mismatched,
               f"{mismatched[:3]}" if mismatched else f"{total} scans")

    unsummed = [f"{mode} {run} {name}" for mode, by_run in report["results"].items() for run, r in by_run.items()
                for name in r["overall"]["counts"]
                if r["overall"]["counts"][name] != sum(r[b]["counts"][name] for b in BUCKETS)]
    checks.add(f"{p}AC-8 overall counts are the sum of the four buckets, every run and mode", not unsummed,
               str(unsummed[:3]) if unsummed else f"{len(report['results'])} modes x {len(RUN_IDS)} runs")

    case1_pages = sum(1 for s in seeds for d in manifests[s]["documents"]
                      if d.get("scanned") is True and d["degradation"]["case"] == 1)
    out_of_scope = sum(1 for s in seeds for d in manifests[s]["documents"]
                       if d.get("scanned") is True and not d.get("fields"))
    by_case = report["pages"]["by_case"]
    checks.add(f"{p}AC-8 case 1 pages include the out-of-scope scans",
               by_case["1"]["pages"] == case1_pages and report["pages"]["total"] == total,
               f"case 1 {by_case['1']['pages']} pages ({out_of_scope} out of scope), total {report['pages']['total']}")

    bad_keys, bad_values = [], []
    for mode, by_run in report["results"].items():
        for run, r in by_run.items():
            if sorted(r) != sorted(["overall", *BUCKETS]):
                bad_keys.append(f"{mode} {run} buckets {sorted(r)}")
            for bucket, cells in r.items():
                if sorted(cells) != sorted(["counts", *CELLS.get(bucket, [])]):
                    bad_keys.append(f"{mode} {run} {bucket} {sorted(cells)}")
                for metric in CELLS.get(bucket, []):
                    got = cells.get(metric) or {}
                    k, n = K_N[metric](cells["counts"])
                    if n == 0:
                        want = {"value": None, "k": 0, "n": 0, "ci": None, "na": NA[metric]}
                    elif k > n:
                        want = {"value": round(k / n, 4), "k": k, "n": n, "ci": None, "na": K_GT_N}
                    else:
                        want = {"value": round(k / n, 4), "k": k, "n": n, "ci": wilson(k, n), "na": None}
                    if got != want:
                        bad_values.append(f"{mode} {run} {bucket} {metric} {got} != {want}")
    checks.add(f"{p}AC-9 each bucket has exactly its promised cells plus counts", not bad_keys,
               str(bad_keys[:2]) if bad_keys else "2 modes x 5 runs x 5 buckets")
    checks.add(f"{p}AC-9 AC-11 each cell is round(k/n, 4) with the restated Wilson, or its n/a label",
               not bad_values, bad_values[0][:150] if bad_values else "every cell recomputed")

    ranking = report["ranking"]
    head = ranking["headline"]
    shape = [(e["a"], e["b"], e["bucket"], e["metric"]) for e in head]
    want_shape = [(a, b, bucket, metric) for a, b in PAIRS for bucket in ("1", "overall")
                  for metric in ("field_accuracy", "coverage")]
    checks.add(f"{p}AC-13 12 headline verdicts: 3 run-1 pairs x buckets 1, overall x accuracy, coverage",
               shape == want_shape, f"{len(head)} entries")
    on, off = report["results"]["folding_on"], report["results"]["folding_off"]
    wrong_v = [f"{e['bucket']} {e['metric']} {e['a']} vs {e['b']}: {e['verdict']}" for e in head
               if e["verdict"] != expected_verdict(e["a"], on[e["a"]][e["bucket"]][e["metric"]], e["b"],
                                                   on[e["b"]][e["bucket"]][e["metric"]])
               or e["a_ci"] != on[e["a"]][e["bucket"]][e["metric"]]["ci"]]
    checks.add(f"{p}AC-13 every verdict follows strict separation of the stored intervals", not wrong_v,
               "; ".join(wrong_v)[:150] if wrong_v else "; ".join(sorted({e["verdict"] for e in head})))
    sens = ranking["sensitivity_folding_off"]
    sens_ok = [(e["a"], e["b"], e["bucket"], e["metric"]) for e in sens] == want_shape and all(
        e["verdict"] == expected_verdict(e["a"], off[e["a"]][e["bucket"]][e["metric"]], e["b"],
                                         off[e["b"]][e["bucket"]][e["metric"]]) for e in sens)
    differs = [(d["a"], d["b"], d["bucket"], d["metric"]) for d in ranking["differs_from_headline"]]
    want_differs = [(h["a"], h["b"], h["bucket"], h["metric"]) for h, s_ in zip(head, sens)
                    if h["verdict"] != s_["verdict"]]
    checks.add(f"{p}AC-13 sensitivity_folding_off holds the same 12; differs_from_headline lists changes",
               sens_ok and differs == want_differs, f"{len(sens)} entries, {len(differs)} differ")

    bad_comp = []
    for e in head:
        a, b, bucket = e["a"], e["b"], e["bucket"]
        comp = e.get("companions") or {}
        want_comp = {"correct_of_declared": {"a": on[a][bucket]["correct_of_declared"],
                                             "b": on[b][bucket]["correct_of_declared"]},
                     "case1_over_flag_rate": {"a": on[a]["1"]["over_flag_rate"], "b": on[b]["1"]["over_flag_rate"]}}
        flags = (e.get("companion_contradicts"), e.get("companion_separates"), e.get("companion_separates_run"))
        if comp != want_comp or flags != expected_flags(e["verdict"], a, want_comp["correct_of_declared"]["a"], b,
                                                        want_comp["correct_of_declared"]["b"]):
            bad_comp.append(f"{bucket} {e['metric']} {a} vs {b}: {flags}")
    checks.add(f"{p}AC-33 every verdict carries both companions and the §4 flags", not bad_comp,
               "; ".join(bad_comp)[:150] if bad_comp else "12 entries")

    variance = report["variance"]
    bad_var = []
    for pipeline, (r1, r2) in (("vision", ("vision-1", "vision-2")), ("ocr-model", ("ocr-model-1", "ocr-model-2"))):
        v = variance.get(pipeline) or {}
        if sorted(v.get("agreement", {})) != ["1", "overall"]:
            bad_var.append(f"{pipeline} agreement buckets {sorted(v.get('agreement', {}))}")
        for bucket, a in v.get("agreement", {}).items():
            for level in ("outcome", "exact"):
                cl = a[level]
                if cl["n"] and (cl["value"] != round(cl["k"] / cl["n"], 4) or cl["ci"] != wilson(cl["k"], cl["n"])):
                    bad_var.append(f"{pipeline} {bucket} {level} {cl}")
        for mode in ("folding_on", "folding_off"):
            res = report["results"][mode]
            for bucket in ["overall", *BUCKETS]:
                for metric in CELLS[bucket]:
                    c1, c2 = res[r1][bucket][metric], res[r2][bucket][metric]
                    d = v["deltas"][mode][bucket][metric]
                    if c1["value"] is None or c2["value"] is None:
                        ok = d["delta"] is None
                    else:
                        inside = None if c1["ci"] is None else c1["ci"][0] <= c2["value"] <= c1["ci"][1]
                        ok = d["delta"] == round(c2["value"] - c1["value"], 4) and d["inside_run1_ci"] == inside
                    if not ok:
                        bad_var.append(f"{pipeline} {mode} {bucket} {metric} {d}")
    checks.add(f"{p}AC-14 agreement cells and every delta recompute from results", not bad_var,
               "; ".join(bad_var)[:150] if bad_var else "2 pipelines x 2 modes x 17 cells")

    stamp_keys = []

    def walk(x: Any, path: str) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if re.search(r"(_at$|timestamp)", k):
                    stamp_keys.append(f"{path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")

    walk(report, "")
    checks.add(f"{p}AC-22 schema {schema}, and no key named like a timestamp",
               report.get("schema") == schema and not stamp_keys, f"{report.get('schema')} {stamp_keys[:3]}")

    eq = report["equality"]
    n = len(RUN_IDS) * len(seeds) * 2
    checks.add(f"{p}AC-5 AC-6 equality: runs x seeds x 2 checked, and 4 per-case comparisons each",
               eq == {"checked": n, "all_equal": True, "per_case_checked": n * 4, "per_case_equal": True}, str(eq))


def assert_cost_and_time(checks: Checks, p: str, report: dict[str, Any], root: Path, corpus_root: Path,
                         run_of: dict[str, str] | None = None, own: frozenset[str] = frozenset()) -> None:
    """run_of maps a slot to the run id whose ledger rows it is scored from; timing rows of the run ids
    in own are left out, as a projection leaves them out. Spend and the usd recompute take every row."""
    import scan_key  # noqa: PLC0415

    c = _module()
    run_of = run_of or {}
    seeds = report["seeds"]
    cost = report["cost"]
    pages = cost["pages"]
    calls = read_jsonl(root / "calls.jsonl")
    pricing = json.loads((root / "pricing.json").read_text())
    pm = pricing["per_mtok"]
    off_price = [i for i, r in enumerate(calls, 1) if abs(r["usd"] - (
        r["input_tokens"] * pm["input"] + r["cache_creation_input_tokens"] * pm["cache_write_5m"]
        + r["cache_read_input_tokens"] * pm["cache_read"] + r["output_tokens"] * pm["output"]) / 1e6) > 0.000001]
    checks.add(f"{p}AC-15 every ledger row's usd recomputes from its tokens and pricing.json", not off_price,
               f"rows {off_price[:5]}" if off_price else f"{len(calls)} rows")

    def ledger(slot: str) -> list[dict[str, Any]]:
        run_id = run_of.get(slot, slot)
        return [r for r in calls if r.get("run_id") == run_id and r.get("purpose") == "test" and r.get("seed") in seeds]

    per = cost["per_1000_pages"]
    rate = USD_PER_VCPU_SECOND
    ocr_cpu = sum(json.loads((root / "ocr" / str(s) / f"{Path(e['source_file']).stem}.json").read_text())["cpu_s"]
                  for s in seeds for e in scan_key.scan_only(json.loads(
                      (corpus_root / str(s) / "manifest.json").read_text())))
    wrong = []
    for run_id in ("vision-1", "vision-2", "ocr-model-1", "ocr-model-2"):
        rows = ledger(run_id)
        got = per[run_id]
        if not rows:
            if got.get("usd") is not None or got.get("na") != NA_MODEL_COST:
                wrong.append(f"{run_id} {got.get('usd')} {got.get('na')}")
            continue
        extra = ocr_cpu * rate if run_id.startswith("ocr-model") else 0.0
        want = round((sum(r["usd"] for r in rows) + extra) / pages * 1000, 6)
        if abs(got["usd"] - want) > 0.000001:
            wrong.append(f"{run_id} {got['usd']} != {want}")
    checks.add(f"{p}AC-15 AC-16 model run costs recompute from the ledger, ocr/ CPU and the EC2 rate", not wrong,
               "; ".join(wrong)[:150] if wrong else
               ", ".join(f"{r} {per[r]['usd']}" for r in ("vision-1", "vision-2", "ocr-model-1", "ocr-model-2")))

    timing = [r for r in read_jsonl(root / "timing.jsonl") if r.get("run_id") not in own]
    regex_rows = [r for r in timing if r.get("kind") == "row" and r.get("stage") == "ocr_regex"
                  and r.get("pass") == "timed" and r.get("seed") in seeds]
    rx = per["ocr-regex-1"]
    if not regex_rows:
        ok = rx["usd"] is None and rx["na"] == NA_REGEX_COST
        detail = f"{rx['usd']} {rx['na']}"
    else:
        source = "cpu_s" if all(isinstance(r.get("cpu_s"), (int, float)) for r in regex_rows) else "wall_s"
        mean = sum(r[source] for r in regex_rows) / len(regex_rows)
        want = round((ocr_cpu + mean * pages) * rate / pages * 1000, 6)
        ok = abs(rx["usd"] - want) <= 0.000001 and rx["regex_cpu_source"] == source
        detail = f"{rx['usd']} vs {want}, source {rx['regex_cpu_source']}"
    checks.add(f"{p}AC-17 ocr-regex-1 cost recomputes from Tesseract CPU plus regex CPU", ok, detail)

    az = [per["azure-read-estimate"], per["azure-prebuilt-invoice-estimate"]]
    checks.add(f"{p}AC-18 the Azure rows are PRICES estimates, not run, with a URL and a checked date",
               all(a["estimate"] is True and a["run"] is False and a["url"].startswith("https://") and a["checked"]
                   for a in az)
               and az[0]["usd"] == c.PRICES["azure_read"]["usd_per_1000_pages"]
               and az[1]["usd"] == c.PRICES["azure_prebuilt"]["usd_per_1000_pages"],
               f"${az[0]['usd']} {az[0].get('tier')}, ${az[1]['usd']}, checked {az[0]['checked']}")

    sp = cost["spend"]
    by_purpose: dict[str, float] = {}
    for r in calls:
        by_purpose[r.get("purpose")] = by_purpose.get(r.get("purpose"), 0.0) + r["usd"]
    checks.add(f"{p}AC-19 spend totals every ledger row, with call and retried counts",
               abs(sp["total_usd"] - round(sum(r["usd"] for r in calls), 6)) <= 0.000001
               and sp["calls"] == len(calls) and sp["retried_attempts"] == sum(1 for r in calls if r.get("retried"))
               and all(abs(sp["by_purpose"].get(k, 0.0) - v) <= 0.000001 for k, v in by_purpose.items()),
               f"${sp['total_usd']} over {sp['calls']} rows, {sp['retried_attempts']} retried")

    rows = [r for r in timing if r.get("kind") == "row" and r.get("seed") in seeds]
    vision = [r["wall_s"] for r in rows if r["stage"] == "vision" and r.get("run_id") == "vision-1"
              and not r.get("retried")]
    got = report["time"]["per_page"]["vision"]["wall_s"]
    want = ({"median": None, "p95": None, "n": 0} if not vision else
            {"median": round(sorted(vision)[len(vision) // 2] if len(vision) % 2 else
                             (sorted(vision)[len(vision) // 2 - 1] + sorted(vision)[len(vision) // 2]) / 2, 6),
             "p95": round(nearest_rank_p95(vision), 6), "n": len(vision)})
    checks.add(f"{p}AC-20 vision time per page is the median and nearest-rank p95 of unretried rows",
               {k: got[k] for k in ("median", "p95", "n")} == want,
               f"median {got['median']}, p95 {got['p95']}, n {got['n']}")
    tess = [r for r in rows if r["stage"] == "tesseract" and r.get("pass") == "timed" and not r.get("retried")]
    tg = report["time"]["per_page"]["tesseract"]
    checks.add(f"{p}AC-20 tesseract CPU and wall are reported separately",
               tg["cpu_s"]["n"] == len(tess) == tg["wall_s"]["n"]
               and (not tess or tg["cpu_s"]["p95"] == round(nearest_rank_p95([r["cpu_s"] for r in tess]), 6)),
               f"cpu {tg['cpu_s']['median']}, wall {tg['wall_s']['median']}, n {tg['cpu_s']['n']}")
    retried = {stage: sum(1 for r in rows if r["stage"] == stage and r.get("retried"))
               for stage in ("vision", "tesseract", "ocr_model", "ocr_regex")}
    checks.add(f"{p}AC-20 excluded_retried counts the retried rows per stage",
               report["time"]["excluded_retried"] == retried, str(report["time"]["excluded_retried"]))

    load = report["time"]["load1"]
    wrong_load = []
    for stage in ("vision", "tesseract", "ocr_model", "ocr_regex"):
        values = [r["load1"] for r in rows if r["stage"] == stage and isinstance(r.get("load1"), (int, float))]
        got_l = load[stage]
        if values:
            ok = (got_l["min"], got_l["max"], got_l["rows_at_or_below_3"], got_l["n"]) == (
                min(values), max(values), sum(1 for v in values if v <= 3), len(values))
        else:
            ok = got_l["n"] == 0 and got_l["min"] is None
        if not ok:
            wrong_load.append(f"{stage} {got_l}")
    gates = [r for r in timing if r.get("kind") == "gate"]
    g = report["time"]["gate"]
    gate_ok = (not gates and g["load1_at_start"] is None) or (
        gates and (g["load1_at_start"], g["met"], g["waited_s"])
        == (gates[0]["load1_at_start"], gates[0]["met"], gates[0]["waited_s"]))
    checks.add(f"{p}AC-21 load1 per stage recomputes, and the gate row is copied", not wrong_load and gate_ok,
               "; ".join(wrong_load)[:150] if wrong_load else
               f"gate {g['load1_at_start']}, {g['met']}, {g['waited_s']}")


def allowed_tokens(report: dict[str, Any]) -> set[str]:
    tokens = {str(s) for s in report["seeds"]}

    def add(text: str) -> None:
        tokens.update(NUMERIC_TOKEN.findall(text))

    def walk(x: Any) -> None:
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            for name in ("percentage", "money", "seconds", "load", "delta"):
                add(FORMATS[name](x))
        elif isinstance(x, list):
            if len(x) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in x):
                add(FORMATS["interval"](*x))
            for v in x:
                walk(v)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)

    walk(report)
    return tokens


def allowed_counts(report: dict[str, Any]) -> set[str]:
    counts: set[str] = set()

    def is_int(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            if is_int(x.get("k")) and is_int(x.get("n")):
                counts.add(FORMATS["count"](x["k"], x["n"]))
            if is_int(x.get("rows_at_or_below_3")) and is_int(x.get("n")):
                counts.add(FORMATS["count"](x["rows_at_or_below_3"], x["n"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(report)
    for stage in report["time"]["per_page"].values():
        for measure in stage.values():
            if is_int(measure.get("n")):
                counts.add(FORMATS["count"](measure["n"], report["pages"]["total"]))
    return counts


def stray_tokens(text: str, report: dict[str, Any]) -> list[str]:
    tokens, counts = allowed_tokens(report), allowed_counts(report)
    stray = []
    for line in text.splitlines():
        if line.startswith("|"):
            bare = re.sub(r"`[^`]*`", "", line)
            stray += [m.group(0) for m in COUNT_TOKEN.finditer(bare) if m.group(0) not in counts]
            bare = COUNT_TOKEN.sub(" ", bare)
            stray += [t for t in NUMERIC_TOKEN.findall(bare) if t not in tokens]
    return stray


def section(md: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", md, flags=re.M | re.S)
    return match.group(1) if match else ""


def table_blocks(md: str) -> list[list[str]]:
    blocks, current = [], []
    for line in md.splitlines():
        if line.startswith("|"):
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def assert_drafts(checks: Checks, p: str, report: dict[str, Any], drafts: Path, phrase: str,
                  names: tuple[str, str] = ("report.md", "readme-row.md")) -> None:
    md_path, row_path = drafts / names[0], drafts / names[1]
    checks.add(f"{p}AC-29 --draft-dir wrote {names[0]} and {names[1]}", md_path.is_file() and row_path.is_file(),
               str(drafts))
    if not (md_path.is_file() and row_path.is_file()):
        return
    md, row = md_path.read_text(), row_path.read_text()

    stray = stray_tokens(md, report) + stray_tokens(row, report)
    table_rows = sum(1 for t in (md, row) for line in t.splitlines() if line.startswith("|"))
    checks.add(f"{p}AC-29 every numeric token in a table row is a §4 format of a report leaf, or a seed",
               not stray, f"stray {sorted(set(stray))[:8]}" if stray else f"{table_rows} table rows")

    lines = row.splitlines()
    on = report["results"]["folding_on"]
    intro_ok = (len(lines) >= 6 and "scans only" in lines[0] and phrase in lines[0] and "folding on" in lines[0]
                and all(short_text(on[r]["1"]["correct_of_declared"]) in lines[0] for r in RUN1_IDS))
    body = [ln for ln in lines[2:] if ln]
    rows_ok = body[:2] == [README_HEADER, "|---|---|---|---|---|"] and len(body) == 5
    cell_ok = True
    for run_id, ln in zip(RUN1_IDS, body[2:]):
        cells = [x.strip() for x in ln.strip("|").split("|")]
        o = on[run_id]["overall"]
        want = [f"`{run_id}`", *(short_text(o[m]) for m in ("field_accuracy", "coverage", "flag_precision",
                                                              "flag_recall"))]
        cell_ok &= cells == want
    checks.add(f"{p}AC-29 {names[1]}: intro ('scans only', '{phrase}', 'folding on'), README header, 3 rows",
               intro_ok and rows_ok and cell_ok, lines[0][:150])

    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True).stdout.splitlines()
    held = [t for t in tracked if Path(t).name in names]
    checks.add(f"{p}AC-29 git ls-files lists no {names[0]} or {names[1]}", not held, str(held) or "none")

    head = [ln for ln in section(md, "Headline").splitlines() if ln.startswith("- ")]
    entries = report["ranking"]["headline"]
    bad = []
    for e, ln in zip(entries, head):
        comp = e["companions"]
        figures = [f"{e['a']} {cell_text(comp['correct_of_declared']['a'])}",
                   f"{e['b']} {cell_text(comp['correct_of_declared']['b'])}",
                   f"{e['a']} {cell_text(comp['case1_over_flag_rate']['a'])}",
                   f"{e['b']} {cell_text(comp['case1_over_flag_rate']['b'])}"]
        sep = SEPARATES.format(run=e["companion_separates_run"]) if e["companion_separates"] else None
        if (not all(f in ln for f in figures) or e["verdict"] not in ln
                or (CONTRADICTS in ln) != bool(e["companion_contradicts"])
                or (sep is not None and f"{e['verdict']}, {sep}" not in ln)
                or (sep is None and re.search(r"but \S+ answers more declared fields correctly", ln))):
            bad.append(f"{e['bucket']} {e['metric']} {e['a']} vs {e['b']}")
    checks.add(f"{p}AC-30 12 verdict lines, each with its four companion figures and the flagged phrases",
               len(head) == 12 and not bad, f"{len(head)} lines; bad {bad[:3]}" if bad else f"{len(head)} lines")

    pre = section(md, "Pre-registration")
    earliest = report["pre_registration"]["earliest_test_row"]
    if earliest is None:
        pre_ok = NA["earliest_test_row"] in pre and REQUEST_ID_SENTENCE in pre
        detail = f"earliest test row: {NA['earliest_test_row'] in pre}"
    else:
        pre_ok = earliest["ts"] in pre and earliest["request_id"] in pre and REQUEST_ID_SENTENCE in pre
        detail = f"{earliest['ts']} {earliest['request_id']}"
    checks.add(f"{p}AC-30 the Pre-registration section shows the earliest test row and the fixed sentence",
               pre_ok, detail)

    sizes = {report["pages"]["by_case"][k]["pages"] for k in ("2", "7", "8")}
    sentence = re.search(r"Cases 2, 7 and 8 rest on [^.]*, have wide intervals and are not ranked\.", md)
    checks.add(f"{p}AC-30 the cases 2, 7 and 8 sentence", bool(sentence) and all(
        str(n) in sentence.group(0) for n in sizes), sentence.group(0) if sentence else "absent")

    disclosures = report["disclosures"]
    missing = [d for d in disclosures if f"- {d}" not in section(md, "Disclosures")]
    caching = [d for d in disclosures if d.startswith(CACHING_DISCLOSURE)]
    checks.add(f"{p}AC-30 every disclosures string is in report.md, the caching line included",
               not missing and len(caching) == 1 and disclosures == _module().RULES["disclosures"],
               f"missing {missing[:2]}" if missing else f"{len(disclosures)} strings, caching line present")

    azure = [b for b in table_blocks(md) if any("azure" in ln.lower() for ln in b)]
    unlabelled = [ln for b in azure for ln in b if "azure" in ln.lower() and "estimate, not run" not in ln]
    checks.add(f"{p}AC-18 every draft table row naming Azure says 'estimate, not run'", azure and not unlabelled,
               f"{len(azure)} table(s); unlabelled {unlabelled[:1]}")

    per = report["cost"]["per_1000_pages"]
    cost_block = section(md, "Cost per 1,000 pages")
    na_rows, zero = [], []
    for run_id, label in (("vision-1", ("vision-1", "vision-2")), ("ocr-model-1", ("ocr-model-1", "ocr-model-2")),
                          ("ocr-regex-1", ("ocr-regex-1",))):
        ln = next((x for x in cost_block.splitlines() if x.startswith(f"| `{run_id}` |")), "")
        cells = [x.strip() for x in ln.strip("|").split("|")]
        for i, key in enumerate(label, 1):
            entry = per[key]
            if entry["na"]:
                na_rows.append(key)
                if cells[i] != entry["na"]:
                    zero.append(f"{key} shows {cells[i]!r}")
    by_case = section(md, "By defect case")
    na_cells = 0
    for run_id in RUN_IDS:
        block = by_case.split(f"### `{run_id}`", 1)[-1].split("### ", 1)[0]
        for bucket in ["overall", *BUCKETS]:
            for metric in CELLS[bucket]:
                for mode, col in (("folding_on", 2), ("folding_off", 3)):
                    cl = report["results"][mode][run_id][bucket][metric]
                    if cl["na"] and cl["value"] is None:
                        na_cells += 1
                        ln = next((x for x in block.splitlines() if x.startswith(f"| `{bucket}` | `{metric}` |")), "")
                        cells = [x.strip() for x in ln.strip("|").split("|")]
                        if len(cells) <= col or cells[col] != cl["na"]:
                            zero.append(f"{run_id} {bucket} {metric} {mode}")
    checks.add(f"{p}AC-11 AC-34 every n/a cell renders its label, never $0.0000 or 0.0%", not zero,
               "; ".join(zero)[:150] if zero else f"{len(na_rows)} cost n/a ({', '.join(na_rows) or 'none'}), "
                                                    f"{na_cells} metric n/a cells")


# ----- synthetic


def check_synthetic(checks: Checks) -> None:
    c = _module()
    import reconcile  # noqa: PLC0415

    before = (git_status(AC24_PATHS), git_status(AC35_PATHS))
    scratch = Path(tempfile.mkdtemp(prefix="docmess-ocr-compare-check-"))
    print(f"scratch: {scratch}")
    try:
        manifest_seed = json.loads(MANIFEST.read_text())["seed"]
        checks.add("synthetic: corpus/manifest.json is a fixture seed", manifest_seed in FIXTURE_SEEDS,
                   f"seed {manifest_seed}")
        if manifest_seed not in FIXTURE_SEEDS:
            return
        tree = build_tree(scratch)
        S, S2, s = tree["S"], tree["S2"], tree["seed"]
        checks.add("synthetic: tree S has the five run files, one ocr/ file per scan and 91 ledger rows",
                   len(list((S / "runs").glob("*/*.json"))) == 5 and len(list((S / "ocr" / str(s)).glob("*.json")))
                   == len(tree["files"]) == 22 and len(read_jsonl(S / "calls.jsonl")) == 91,
                   f"{len(tree['files'])} scans; l edit {tree['edited_from']} in {tree['edited_file']}; "
                   f"{tree['abstained']} of {tree['case1_fields']} case 1 fields abstained")

        args = fixture_args(S, s, S / "report.json")
        res = compare(*args)
        checks.add("S: AC-31 fixture mode runs to completion on tree S", res.returncode == 0
                   and (S / "report.json").is_file(),
                   f"{argv_text(*args).replace(str(scratch) + '/', '')} exit {res.returncode}"
                   + ("" if res.returncode == 0 else f": {first_line(res.stderr)}"))
        if res.returncode != 0:
            return
        text = (S / "report.json").read_text()
        report = json.loads(text)
        check_example(checks, report, tree)
        assert_structure(checks, "S: ", report, {s: tree["manifest"]})
        assert_cost_and_time(checks, "S: ", report, S, S)

        again = compare(*fixture_args(S, s, scratch / "again.json"))
        checks.add("S: AC-22 two runs on the same inputs are byte-identical, and the dump is canonical",
                   again.returncode == 0 and (scratch / "again.json").read_text() == text
                   and json.dumps(report, sort_keys=True, indent=2) + "\n" == text,
                   f"exit {again.returncode}, {len(text)} bytes")

        check_in_process(checks, c, reconcile, tree, scratch)
        check_s2(checks, tree, scratch)
        check_variants(checks, tree, scratch)
        check_refusals(checks, c, tree, scratch)
        synthetic_registry(checks, tree, scratch, text)

        drafts = scratch / "drafts-S"
        res = compare(*fixture_args(S, s, scratch / "drafts-S.json", "--draft-dir", drafts))
        checks.add("drafts: S renders with --draft-dir in scratch outside the repo",
                   res.returncode == 0 and not c._inside_repo(drafts), f"exit {res.returncode} {first_line(res.stderr)}")
        if res.returncode == 0:
            assert_drafts(checks, "drafts: S ", json.loads((scratch / "drafts-S.json").read_text()), drafts,
                          "1 fixture seed")
            line = next((ln for ln in (drafts / "report.md").read_text().splitlines()
                         if ln.startswith("- Case 1, field accuracy, vision-1 vs ocr-regex-1:")), "")
            checks.add("drafts: S case 1 field accuracy, vision-1 vs ocr-regex-1, separates on the companion",
                       "not separated, but vision-1 answers more declared fields correctly" in line
                       and "(0.0\u20132.0), 0/189" in line and "(43.2\u201357.3), 95/189" in line, line[:150])
        drafts2 = scratch / "drafts-S2"
        res = compare(*fixture_args(S2, s, scratch / "drafts-S2.json", "--draft-dir", drafts2))
        checks.add("drafts: S2 renders with --draft-dir", res.returncode == 0,
                   f"exit {res.returncode} {first_line(res.stderr)}")
        if res.returncode == 0:
            r2 = json.loads((scratch / "drafts-S2.json").read_text())
            assert_drafts(checks, "drafts: S2 ", r2, drafts2, "1 fixture seed")
            md = (drafts2 / "report.md").read_text()
            pre = section(md, "Pre-registration")
            checks.add("drafts: S2 Pre-registration shows n/a (no test rows)",
                       f"Earliest `purpose: test` call: {NA['earliest_test_row']}" in pre,
                       next((ln for ln in pre.splitlines() if "Earliest" in ln), "absent")[:150])
            cost_rows = [ln for ln in section(md, "Cost per 1,000 pages").splitlines()
                         if ln.startswith(("| `vision-1`", "| `ocr-model-1`"))]
            checks.add("drafts: S2 model cost rows show n/a (no ledger rows), never $0.0000",
                       len(cost_rows) == 2 and all(ln.count(NA_MODEL_COST) == 2 and "$0.0000" not in ln
                                                   for ln in cost_rows), " / ".join(cost_rows)[:150])

        tamper = compare("--draft-dir", "scripts/../scorecard/x", "--out", scratch / "x.json")
        checks.add("drafts: AC-29 refusal (15) a --draft-dir inside the repo, even through ..",
                   tamper.returncode == 1 and not (REPO / "scorecard" / "x").exists()
                   and not (scratch / "x.json").exists() and "resolves inside the repo" in tamper.stderr,
                   first_line(tamper.stderr))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        checks.add("synthetic: the scratch directory is removed", not scratch.exists(), str(scratch))
        after = (git_status(AC24_PATHS), git_status(AC35_PATHS))
        checks.add("synthetic: AC-24 git status of the scorecard, reconcile, README and writeup paths is unchanged",
                   after[0] == before[0], repr(after[0]) if after[0] else "empty before and after")
        checks.add("synthetic: AC-35 git status of corpus-ocr, scan_key, checks and the compare inputs is unchanged",
                   after[1] == before[1], repr(after[1]) if after[1] else "empty before and after")


def check_example(checks: Checks, report: dict[str, Any], tree: dict[str, Any]) -> None:
    """Spec §5, value by value."""
    on, off = report["results"]["folding_on"], report["results"]["folding_off"]
    v1 = on["vision-1"]["7"]
    checks.add("S: set is fixture and the seed is the manifest's", report["set"] == "fixture"
               and report["seeds"] == [tree["seed"]], f"{report['set']} {report['seeds']}")
    checks.add("S: vision-1 case 7 counts hallucinated 1, correct 7",
               (v1["counts"]["hallucinated"], v1["counts"]["correct"]) == (1, 7), str(v1["counts"])[:150])
    checks.add("S: vision-1 case 7 field_accuracy 7/8 [0.5291, 0.9776]",
               v1["field_accuracy"] == {"value": 0.875, "k": 7, "n": 8, "ci": [0.5291, 0.9776], "na": None}
               and wilson(7, 8) == [0.5291, 0.9776], str(v1["field_accuracy"]))
    checks.add("S: vision-1 case 7 flag_recall 1/1 [0.2065, 1.0], low counts as a raised hand",
               v1["flag_recall"] == {"value": 1.0, "k": 1, "n": 1, "ci": [0.2065, 1.0], "na": None},
               str(v1["flag_recall"]))
    v2 = on["vision-2"]
    checks.add("S: vision-2 case 1 field_accuracy 189/189",
               (v2["1"]["field_accuracy"]["value"], v2["1"]["field_accuracy"]["k"], v2["1"]["field_accuracy"]["n"])
               == (1.0, 189, 189), str(v2["1"]["field_accuracy"]))
    checks.add("S: vision-2 case 1 over_flag_rate 0/189 [0.0, 0.0199]",
               v2["1"]["over_flag_rate"] == {"value": 0.0, "k": 0, "n": 189, "ci": [0.0, 0.0199], "na": None},
               str(v2["1"]["over_flag_rate"]))
    checks.add("S: vision-2 case 1 has no flag_recall key; overall flag_recall has n = 2",
               "flag_recall" not in v2["1"] and v2["overall"]["flag_recall"]["n"] == 2,
               f"overall flag_recall {v2['overall']['flag_recall']}")
    m_on, m_off = on["ocr-model-1"]["1"]["counts"], off["ocr-model-1"]["1"]["counts"]
    checks.add("S: ocr-model-1's l invoice number is correct with folding on, wrong with it off",
               (m_on["wrong"], m_off["wrong"], m_off["correct"]) == (0, 1, m_on["correct"] - 1),
               f"on wrong {m_on['wrong']}, off wrong {m_off['wrong']} ({tree['edited_from']} typed with l)")
    rx = on["ocr-regex-1"]["1"]
    checks.add("S: ocr-regex-1 case 1 field_accuracy 94/94 and coverage 189/189",
               (rx["field_accuracy"]["k"], rx["field_accuracy"]["n"], rx["field_accuracy"]["value"],
                rx["coverage"]["k"], rx["coverage"]["n"], rx["coverage"]["value"]) == (94, 94, 1.0, 189, 189, 1.0),
               f"{rx['field_accuracy']['k']}/{rx['field_accuracy']['n']}, {rx['coverage']['k']}/{rx['coverage']['n']}")
    checks.add("S: ocr-regex-1 case 1 correct_of_declared 94/189 = 0.4974, over_flag_rate 95/189 = 0.5026",
               (rx["correct_of_declared"]["k"], rx["correct_of_declared"]["n"], rx["correct_of_declared"]["value"],
                rx["over_flag_rate"]["k"], rx["over_flag_rate"]["n"], rx["over_flag_rate"]["value"])
               == (94, 189, 0.4974, 95, 189, 0.5026)
               and rx["correct_of_declared"]["ci"] == [0.4268, 0.568] and rx["over_flag_rate"]["ci"] == wilson(95, 189),
               f"{rx['correct_of_declared']['ci']} {rx['over_flag_rate']['ci']}")

    head = report["ranking"]["headline"]
    allowed = all(e["bucket"] in ("1", "overall") and e["metric"] in ("field_accuracy", "coverage")
                  and e["a"] in RUN1_IDS and e["b"] in RUN1_IDS for e in head)
    checks.add("S: ranking has 12 entries on buckets 1/overall, accuracy/coverage and run 1 ids only",
               len(head) == 12 and allowed and len(report["ranking"]["sensitivity_folding_off"]) == 12
               and isinstance(report["ranking"]["differs_from_headline"], list),
               f"{len(head)} headline, {len(report['ranking']['differs_from_headline'])} differ with folding off")
    target = next(e for e in head if (e["bucket"], e["metric"], e["a"], e["b"])
                  == ("1", "field_accuracy", "vision-1", "ocr-regex-1"))
    cod = target["companions"]["correct_of_declared"]
    checks.add("S: case 1 accuracy vision-1 vs ocr-regex-1 is not separated, cod [0.9801, 1.0] vs [0.4268, 0.568]",
               target["verdict"] == "not separated" and cod["a"]["ci"] == [0.9801, 1.0]
               and cod["b"]["ci"] == [0.4268, 0.568], f"{target['verdict']}; {cod['a']['ci']} vs {cod['b']['ci']}")
    regex_entries = [e for e in head if "ocr-regex-1" in (e["a"], e["b"])]
    sep_ok = all(e["companion_separates"] is (e in regex_entries) for e in head) and all(
        e["companion_separates_run"] == (e["a"] if e["b"] == "ocr-regex-1" else e["b"]) for e in regex_entries)
    checks.add("S: companion_separates on exactly the 8 ocr-regex-1 entries, naming the other run",
               len(regex_entries) == 8 and sep_ok,
               f"{sum(e['companion_separates'] for e in head)} separate; "
               f"runs {sorted({e['companion_separates_run'] for e in regex_entries})}")
    checks.add("S: companion_contradicts on none of the 12", not any(e["companion_contradicts"] for e in head),
               f"{sum(e['companion_contradicts'] for e in head)} contradict")

    var = report["variance"]
    vo = var["vision"]["agreement"]["overall"]["outcome"]
    checks.add("S: vision outcome agreement is below 1 (the case 7 edit)", vo["value"] is not None and vo["value"] < 1,
               f"{vo['k']}/{vo['n']} = {vo['value']}")
    me = var["ocr-model"]["agreement"]["overall"]["exact"]
    # Spec §4 matches values both ways under reconcile.matches with folding on, which folds l to 1, so the
    # l edit agrees exactly; it shows in ocr-model's folding-off delta instead.
    md = var["ocr-model"]["deltas"]["folding_off"]["1"]["field_accuracy"]
    checks.add("S: ocr-model exact agreement folds the l edit (§4, folding on); folding off shows it as a delta",
               (me["k"], me["n"]) == (223, 223) and md["delta"] == 0.0053,
               f"exact {me['k']}/{me['n']} = {me['value']}; case 1 accuracy delta folding off {md['delta']}")

    per = report["cost"]["per_1000_pages"]
    money = {k: FORMATS["money"](per[k]["usd"]) for k in ("vision-1", "vision-2", "ocr-model-1", "ocr-regex-1")}
    checks.add("S: cost per 1,000 pages vision-1 and vision-2 $3.0000", money["vision-1"] == money["vision-2"]
               == "$3.0000", f"{money['vision-1']} {money['vision-2']}")
    checks.add("S: cost per 1,000 pages ocr-model-1 $3.0201", money["ocr-model-1"] == "$3.0201", money["ocr-model-1"])
    checks.add("S: cost per 1,000 pages ocr-regex-1 $0.0205 from cpu_s",
               money["ocr-regex-1"] == "$0.0205" and per["ocr-regex-1"]["regex_cpu_source"] == "cpu_s",
               f"{money['ocr-regex-1']} {per['ocr-regex-1']['regex_cpu_source']}")
    sp = report["cost"]["spend"]
    checks.add("S: spend $0.27 over 91 rows, 1 retried, tuning and smoke $0.003 each",
               (sp["total_usd"], sp["calls"], sp["retried_attempts"], sp["by_purpose"].get("tuning"),
                sp["by_purpose"].get("smoke")) == (0.27, 91, 1, 0.003, 0.003),
               f"${sp['total_usd']} {sp['calls']} rows {sp['retried_attempts']} retried {sp['by_purpose']}")
    vision_rows = per["vision-1"]["components"]["ledger_rows"]
    checks.add("S: tuning and smoke rows are in no per-1,000 figure", vision_rows == 23
               and per["vision-1"]["components"]["model_usd"] == 0.066, f"vision-1 ledger rows {vision_rows}")

    t = report["time"]
    vw = t["per_page"]["vision"]["wall_s"]
    checks.add("S: time excludes the 99.0 s retried vision row; median 10.00 s",
               FORMATS["seconds"](vw["median"]) == "10.00 s" and vw["p95"] == 10.0 and vw["n"] == 22
               and t["excluded_retried"]["vision"] == 1, f"{vw} excluded {t['excluded_retried']['vision']}")
    checks.add("S: the gate row's 2.5, true and 0 are copied",
               (t["gate"]["load1_at_start"], t["gate"]["met"], t["gate"]["waited_s"]) == (2.5, True, 0), str(t["gate"]))
    ro = report["run_order"]
    checks.add("S: run_order checked true for vision and ocr-model",
               ro["vision"]["checked"] is True and ro["ocr-model"]["checked"] is True
               and ro["vision"]["run1_last_ts"] == synthetic_ts(24), f"vision last {ro['vision']['run1_last_ts']}")
    early = report["pre_registration"]["earliest_test_row"]
    checks.add("S: earliest test row is 2026-12-07T00:00:02.000Z, vision-1, req_synthetic_2",
               early == {"ts": synthetic_ts(2), "run_id": "vision-1", "request_id": "req_synthetic_2"}, str(early))


def check_in_process(checks: Checks, c: Any, reconcile: Any, tree: dict[str, Any], scratch: Path) -> None:
    manifest, s = tree["manifest"], tree["seed"]
    documents = len(manifest["documents"])
    seen: list[int] = []
    original = reconcile.score

    def wrapped(m: dict[str, Any], payload: Any) -> dict[str, Any]:
        seen.append(len(m["documents"]))
        return original(m, payload)

    out = scratch / "ac4.json"
    with patched(c.reconcile, "score", wrapped):
        rc = c.main([str(x) for x in fixture_args(tree["S"], s, out, "-q")])
    checks.add("S: AC-4 every score() call gets the full manifest, once per run, seed and mode",
               rc == 0 and len(seen) == 10 and set(seen) == {documents} and reconcile.score is original,
               f"{len(seen)} calls, document counts {sorted(set(seen))} of {documents}")

    projected = tree["runs"]["vision-2"]
    case7 = tree["case7_file"]

    def with_total(value: dict[str, Any] | None) -> list[dict[str, Any]]:
        records = copy.deepcopy(projected)
        record = next(r for r in records if r["source_file"] == case7)
        if value is None:
            del record["fields"]["total_due"]
        else:
            record["fields"]["total_due"] = value
        return records

    truth = next(d for d in manifest["documents"] if d["source_file"] == case7)["fields"]["total_due"]
    variants = [
        ("absent is missed", with_total(None), {"missed": 1, "hand_raised": 0}),
        ("unreadable null is correctly_flagged", with_total({"value": None, "confidence": "unreadable",
                                                             "reason": "cut off"}),
         {"correctly_flagged": 1, "hand_raised": 1}),
        ("a value at low is hallucinated and a raised hand",
         with_total({"value": truth["value"], "confidence": "low", "evidence": truth["where"], "reason": "cut"}),
         {"hallucinated": 1, "hand_raised": 1}),
        ("a value at high is hallucinated", with_total({"value": truth["value"], "confidence": "high",
                                                        "evidence": truth["where"]}),
         {"hallucinated": 1, "hand_raised": 0}),
    ]
    for name, records, want in variants:
        counts = c.score_seed(manifest, records, folding=True)["counts"]["7"]
        checks.add(f"S: AC-12 case 7 total_due {name}", all(counts[k] == v for k, v in want.items()),
                   ", ".join(f"{k} {counts[k]}" for k in want))


def check_s2(checks: Checks, tree: dict[str, Any], scratch: Path) -> None:
    out = scratch / "S2-report.json"
    args = fixture_args(tree["S2"], tree["seed"], out)
    res = compare(*args)
    checks.add("S2: fixture mode runs on the empty ledger", res.returncode == 0,
               f"exit {res.returncode} {first_line(res.stderr)}")
    if res.returncode != 0:
        return
    r = json.loads(out.read_text())
    per = r["cost"]["per_1000_pages"]
    runs = ("vision-1", "vision-2", "ocr-model-1", "ocr-model-2")
    checks.add("S2: the four model runs are usd null, n/a (no ledger rows)",
               all(per[k]["usd"] is None and per[k]["na"] == NA_MODEL_COST for k in runs),
               "; ".join(f"{k} {per[k]['usd']} {per[k]['na']}" for k in runs)[:150])
    keys = ["run1_first_ts", "run1_first_request_id", "run1_last_ts", "run1_last_request_id",
            "run2_first_ts", "run2_first_request_id"]
    checks.add("S2: run_order checked false, six keys null, for both pipelines",
               all(r["run_order"][p] == {"checked": False, **{k: None for k in keys}} for p in ("vision", "ocr-model")),
               str(r["run_order"]["vision"])[:150])
    checks.add("S2: earliest test row is null", r["pre_registration"]["earliest_test_row"] is None,
               str(r["pre_registration"]["earliest_test_row"]))
    checks.add("S2: spend is $0 over 0 rows", (r["cost"]["spend"]["total_usd"], r["cost"]["spend"]["calls"]) == (0.0, 0),
               str(r["cost"]["spend"]))


def copy_tree(tree: dict[str, Any], scratch: Path, name: str) -> Path:
    target = scratch / f"alt-{name}"
    shutil.copytree(tree["S"], target, ignore=shutil.ignore_patterns("report.json"))
    return target


def check_variants(checks: Checks, tree: dict[str, Any], scratch: Path) -> None:
    s = tree["seed"]
    wall = copy_tree(tree, scratch, "wall")
    rows = read_jsonl(wall / "timing.jsonl")
    for r in rows:
        if r.get("stage") == "ocr_regex":
            r.pop("cpu_s", None)
    write_jsonl(wall / "timing.jsonl", rows)
    res = compare(*fixture_args(wall, s, wall / "report.json"))
    rx = json.loads((wall / "report.json").read_text())["cost"]["per_1000_pages"]["ocr-regex-1"] \
        if res.returncode == 0 else {}
    checks.add("S: without cpu_s on the ocr_regex rows, regex CPU falls back to wall_s",
               rx.get("regex_cpu_source") == "wall_s" and rx.get("usd") is not None,
               f"exit {res.returncode}, {rx.get('regex_cpu_source')} {rx.get('usd')}")

    none = copy_tree(tree, scratch, "no-regex")
    write_jsonl(none / "timing.jsonl", [r for r in read_jsonl(none / "timing.jsonl") if r.get("stage") != "ocr_regex"])
    res = compare(*fixture_args(none, s, none / "report.json"))
    rx = json.loads((none / "report.json").read_text())["cost"]["per_1000_pages"]["ocr-regex-1"] \
        if res.returncode == 0 else {}
    checks.add("S: with no timed ocr_regex rows, ocr-regex-1 is usd null, n/a (no timed regex rows)",
               rx.get("usd", 0) is None and rx.get("na") == NA_REGEX_COST, f"exit {res.returncode}, {rx.get('na')}")


def check_refusals(checks: Checks, c: Any, tree: dict[str, Any], scratch: Path) -> None:
    s = tree["seed"]
    files = tree["files"]

    def expect(name: str, root: Path, want: str, *, starts: bool = False, extra: tuple = ()) -> None:
        out = root / "report.json"
        args = extra or fixture_args(root, s, out)
        res = compare(*args)
        err = res.stderr
        ok = res.returncode == 1 and not out.exists() and (err.startswith(want) if starts else want in err)
        checks.add(name, ok and err.startswith("error: "), f"exit {res.returncode}: {first_line(err)}")

    alt = copy_tree(tree, scratch, "3")
    (alt / "runs" / "ocr-model-2" / f"{s}.json").unlink()
    expect("refusal (3): a deleted run file is named", alt, f"error: runs/ocr-model-2/{s}.json is missing")

    alt = copy_tree(tree, scratch, "4")
    path = alt / "runs" / "vision-2" / f"{s}.json"
    records = json.loads(path.read_text())
    index = next(i for i, r in enumerate(records) if r["fields"])
    first = next(iter(records[index]["fields"]))
    del records[index]["fields"][first]["confidence"]
    path.write_text(json.dumps(records))
    expect("refusal (4): a record with confidence removed fails DocMessValidator", alt,
           f"error: runs/vision-2/{s}.json record {index} fails DocMessValidator")

    alt = copy_tree(tree, scratch, "6")
    stem = Path(files[3]).stem
    path = alt / "ocr" / str(s) / f"{stem}.json"
    data = json.loads(path.read_text())
    data["page_sha256"] = "f" * 64
    path.write_text(json.dumps(data))
    expect("refusal (6): an ocr/ page_sha256 off its scan-pixels line", alt,
           f"error: ocr/{s}/{stem}.json page_sha256 {'f' * 64} != ")

    alt = copy_tree(tree, scratch, "7")
    rows = read_jsonl(alt / "calls.jsonl")
    rows[30]["page_sha256"] = "e" * 64
    write_jsonl(alt / "calls.jsonl", rows)
    expect("refusal (7): a test ledger row's page_sha256 off its scan-pixels line", alt,
           f"error: calls.jsonl row 31 ({rows[30]['run_id']}) page_sha256 {'e' * 64} != ")

    alt = copy_tree(tree, scratch, "8")
    path = alt / "ocr" / str(s) / f"{Path(files[5]).stem}.json"
    data = json.loads(path.read_text())
    data["image_id"] = "sha256:other"
    path.write_text(json.dumps(data))
    expect("refusal (8): a second image_id among the ocr/ files", alt,
           "error: the scored ocr/ files carry 2 image_id values")

    alt = copy_tree(tree, scratch, "12")
    rows = read_jsonl(alt / "calls.jsonl")
    rows[10]["usd"] = round(rows[10]["usd"] + 0.01, 6)
    write_jsonl(alt / "calls.jsonl", rows)
    expect("refusal (12): one usd off by $0.01 against tokens x pricing.json", alt,
           f"error: calls.jsonl row 11 ({rows[10]['run_id']}, {rows[10]['source_file']}) usd ")

    alt = copy_tree(tree, scratch, "17a")
    rows = read_jsonl(alt / "calls.jsonl")
    for r in rows:
        if r["run_id"] == "vision-2":
            r["ts"] = "2026-12-06T00:00:00.000Z"
    write_jsonl(alt / "calls.jsonl", rows)
    expect("refusal (17a): every vision-2 ts moved before run 1", alt,
           "error: run labelling: vision-1 last test call 2026-12-07T00:00:24.000Z is not before vision-2 first "
           "test call 2026-12-06T00:00:00.000Z\n  run 1 is fixed by time; escalate to the orchestrator, do not "
           "relabel", starts=True)

    alt = copy_tree(tree, scratch, "17b")
    rows = read_jsonl(alt / "calls.jsonl")
    target = next(r for r in rows if r["run_id"] == "vision-1")
    target["ts"] = synthetic_ts(26)
    write_jsonl(alt / "calls.jsonl", rows)
    expect("refusal (17b): one vision-1 row moved after vision-2's first", alt,
           "error: run labelling: vision-1 last test call 2026-12-07T00:00:26.000Z is not before vision-2 first "
           "test call 2026-12-07T00:00:25.000Z", starts=True)

    out = scratch / "ac2a.json"
    res = compare("--root", tree["S"], "--corpus-root", tree["S"], "--seed", s, "--out", out)
    checks.add(f"AC-2 refusal: --seed {s} without --allow-fixture-seeds",
               res.returncode == 1 and not out.exists() and res.stderr.startswith(
                   f"error: seed {s} is a fixture seed, never the comparison\n  pass --allow-fixture-seeds with "
                   "--out outside scorecard/ocr-compare/report.json"), first_line(res.stderr))
    existed = REPORT.exists()
    before = REPORT.read_bytes() if existed else None
    res = compare("--root", tree["S"], "--corpus-root", tree["S"], "--seed", s, "--allow-fixture-seeds")
    unchanged = (REPORT.read_bytes() == before) if existed else not REPORT.exists()
    checks.add("AC-2 refusal: --allow-fixture-seeds with the default --out",
               res.returncode == 1 and unchanged and "would write the committed scorecard/ocr-compare/report.json"
               in res.stderr, first_line(res.stderr))
    out = scratch / "ac2c.json"
    res = compare("--root", tree["S"], "--corpus-root", tree["S"], "--seed", OPENED_SEED, "--allow-fixture-seeds",
                  "--out", out)
    checks.add(f"AC-2 refusal: --seed {OPENED_SEED} even with the flag",
               res.returncode == 1 and not out.exists() and f"seed {OPENED_SEED} has already been opened" in res.stderr,
               first_line(res.stderr))

    out = scratch / "ac5.json"
    original = c._ratio
    perturbed = {"done": False}

    def bumped(numerator: int, denominator: int) -> float | None:
        value = original(numerator, denominator)
        if value is not None and not perturbed["done"]:
            perturbed["done"] = True
            return value + 0.0001
        return value

    with patched(c, "_ratio", bumped):
        ok, msg = refused(lambda: c.main([str(x) for x in fixture_args(tree["S"], s, out, "-q")]))
    checks.add("AC-5 refusal: compare's _ratio off by 0.0001 on one metric fails the equality check",
               ok and msg.startswith("error: equality check failed") and not out.exists() and c._ratio is original,
               first_line(msg))

    alt = copy_tree(tree, scratch, "ac6")
    path = alt / str(s) / "manifest.json"
    manifest = json.loads(path.read_text())
    plain = next(d for d in manifest["documents"] if d.get("scanned") is not True and d.get("fields"))
    plain["mess_cases"] = sorted(set(plain.get("mess_cases") or []) | {7})
    path.write_text(json.dumps(manifest, indent=2))
    expect(f"AC-6 refusal: tag 7 on non-scanned {plain['source_file']} fails the per-case cross-check", alt,
           "error: per-case cross-check failed for vision-1 seed 42 folding on, case 7")


def flip_byte(path: Path) -> None:
    """Change one digit of the file, from its middle on."""
    data = bytearray(path.read_bytes())
    at = next(i for i in [*range(len(data) // 2, len(data)), *range(len(data))] if chr(data[i]).isdigit())
    data[at] = ord("1") if data[at] != ord("1") else ord("2")
    path.write_bytes(bytes(data))


def synthetic_registry(checks: Checks, tree: dict[str, Any], scratch: Path, first_text: str) -> None:
    """Every set id and every gt2 literal of this harness lives here (AC-5).

    A syn set projected from tree S passes the later-set assertions, and each tampered copy fails its named
    one. Then AC-9's cases 5, 6, 7 and 10 run in scratch clones of the repo, each failing its AC-6 assertion."""
    import evidence_sets  # noqa: PLC0415

    c = _module()
    before = git(REPO, "status", "--porcelain").stdout

    home = scratch / "registry-state"
    pend = {"id": "syn", "report": f"{COMPARE_ROOT_REL}/report-syn.json",
            "run_ids": {"vision": ["syn-vision-1"], "ocr_model": [], "ocr_regex": []}}
    states = [set_state(home, pend)]
    (home / COMPARE_ROOT_REL / "runs" / "syn-vision-1").mkdir(parents=True)
    states.append(set_state(home, pend))
    (home / pend["report"]).write_text("{}\n")
    states.append(set_state(home, pend))
    checks.add("registry: no runs/<id>/ is pending; runs without a report missing; a report present",
               states == ["pending", "missing", "present"], ", ".join(states))

    # syn: tree S's five runs copied under syn-* ids, its ledger rows copied with the syn stamp, timing rows
    # for the syn ids that a projection must leave out, and the manifest's payment_terms given a full stop.
    S, P = tree["S"], scratch / "syn"
    shutil.copytree(S, P)
    slots = {f"syn-{r}": r for r in RUN_IDS}
    for rid, slot in slots.items():
        shutil.copytree(P / "runs" / slot, P / "runs" / rid)
    syn_sha = sha256_bytes(b"syn")
    calls = read_jsonl(P / "calls.jsonl")
    write_jsonl(P / "calls.jsonl", calls + [dict(r, run_id=f"syn-{r['run_id']}", compare_rules_sha256=syn_sha)
                                            for r in calls if r.get("run_id") in RUN_IDS and r.get("purpose") == "test"])
    timing = read_jsonl(P / "timing.jsonl")
    write_jsonl(P / "timing.jsonl", timing + [dict(r, run_id=f"syn-{r['run_id']}", wall_s=r["wall_s"] + 9, load1=9.9)
                                              for r in timing if r.get("kind") == "row" and r.get("run_id") in RUN_IDS])
    manifest_path = P / str(tree["seed"]) / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    stopped = 0
    for doc in manifest["documents"]:
        terms = (doc.get("fields") or {}).get("payment_terms")
        if terms and isinstance(terms.get("value"), str) and not terms["value"].endswith("."):
            terms["value"] += "."
            stopped += 1
    manifest_path.write_text(json.dumps(manifest, indent=2))

    syn = {"id": "syn", "slots": slots, "rules_sha256": syn_sha}
    first_set = {"slots": {r: r for r in RUN_IDS}}
    first = json.loads(first_text)
    run_of = {slot: rid for rid, slot in slots.items()}
    manifests = manifests_in(P, first["seeds"])
    outcome, minus = payment_terms_outcome(P, run_of, manifests)
    registered = [{"text": f"syn prediction {i}", "test": f"syn test {i}"} for i in (1, 2, 3)]
    verdicts = prediction_verdicts(P, run_of, first_set["slots"], manifests, outcome, minus)
    proj = copy.deepcopy(first)
    proj.update({
        "schema": "docmess-ocr-compare-syn/1",
        "rules": {**first["rules"], "syn": {"predictions": registered}},
        "rules_sha256": syn_sha,
        "ledger_rules_sha256": [syn_sha],
        "registration": {"id": "syn", "slots": slots, "prereg_commit": None, "tag": None},
        "original": {"report_sha256": sha256_bytes(first_text.encode()), "results": first["results"],
                     "ranking_headline": first["ranking"]["headline"]},
        "payment_terms_outcome": outcome,
        "wrong_by_field": wrong_by_field(P, run_of, manifests),
        "predictions_vs_outcome": [{**r, "figures": {"detail": d}, "verdict": v} for r, (v, d) in zip(registered, verdicts)],
    })
    proj["cost"]["spend"] = c.spend(read_jsonl(P / "calls.jsonl"))
    for pipe in SLOT_GROUPS:
        proj["run_order"][pipe]["checked"] = True

    def attempt(mutate: Callable[[dict[str, Any]], Any]) -> Checks:
        variant = copy.deepcopy(proj)
        mutate(variant)
        sub = Checks("syn")
        assert_projected(sub, "syn: ", syn, variant, first_set, first_text.encode(), P, P, None)
        return sub

    clean = attempt(lambda r: None)
    checks.add("registry: a syn report projected from tree S passes every later-set assertion", not clean.failed,
               f"{clean.failed[0][0]}: {clean.failed[0][2]}"[:150] if clean.failed else
               f"{len(clean.results)} assertions; {stopped} payment_terms stopped; "
               f"minus-stop {sum(o['matches_key_minus_stop'] for o in outcome.values())}; "
               + " ".join(v for v, _ in verdicts))

    def bump(path: list[Any], by: Any = 1) -> Callable[[dict[str, Any]], None]:
        def mutate(r: dict[str, Any]) -> None:
            node = r
            for k in path[:-1]:
                node = node[k]
            node[path[-1]] = by if node.get(path[-1]) is None or isinstance(by, str) else node[path[-1]] + by
        return mutate

    flipped = {"held": "failed", "failed": "held"}
    tampers = [
        ("time differs", "AC-17 time equals", bump(["time", "gate", "waited_s"], 1.5)),
        ("original results differ", "AC-17 original holds",
         bump(["original", "results", "folding_on", "vision-1", "overall", "counts", "correct"])),
        ("the first set's stamp in the ledger list", "AC-17 ledger_rules_sha256",
         lambda r: r.update(ledger_rules_sha256=[first["rules_sha256"]])),
        ("run_order unchecked", "AC-17 run_order", lambda r: r["run_order"]["vision"].update(checked=False)),
        ("payment_terms_outcome +1", "AC-17 payment_terms_outcome", bump(["payment_terms_outcome", "vision-1", "other"])),
        ("wrong_by_field +1", "AC-17 wrong_by_field", bump(["wrong_by_field", "ocr-model-1", "syn_field"])),
        ("a verdict flipped", "AC-17 each predictions_vs_outcome",
         lambda r: r["predictions_vs_outcome"][2].update(verdict=flipped[r["predictions_vs_outcome"][2]["verdict"]])),
        ("the first set's schema", "AC-22 schema", lambda r: r.update(schema=SCHEMA_ID)),
        ("a slot's cost off its run's ledger", "AC-15 AC-16 model run costs",
         bump(["cost", "per_1000_pages", "vision-2", "usd"], 0.01)),
    ]
    for what, needle, mutate in tampers:
        sub = attempt(mutate)
        hit = [name for name, ok, _ in sub.results if not ok and needle in name]
        checks.add(f"registry: syn tamper ({what}) fails '{needle}'", bool(hit),
                   hit[0] if hit else f"failed instead: {[n for n, _, _ in sub.failed][:2]}")

    # AC-9 cases 5, 6, 7 and 10, each in a scratch clone of the repo at HEAD.
    head = git(REPO, "rev-parse", "HEAD").stdout.strip()

    def clone(name: str) -> Path:
        dest = scratch / name
        git(scratch, "clone", "-q", "--no-checkout", str(REPO), str(dest))
        git(dest, "checkout", "-q", "--detach", head)
        return dest

    def registry(repo: Path) -> list[dict[str, Any]]:
        with patched(evidence_sets, "REGISTRY", repo / evidence_sets.REL):
            return evidence_sets.load()

    def append(repo: Path, entry: dict[str, Any], message: str, retire: str | None = None) -> None:
        """Commit entry at the end of repo's registry; retire sets any current set's reproduce_at in the same
        commit, the one change rule 5 allows, since rule 4 wants a current set last."""
        path = repo / evidence_sets.REL
        obj = json.loads(path.read_text())
        for s in obj["sets"]:
            if retire and s["reproduce_at"] is None:
                s["reproduce_at"] = retire
        obj["sets"].append(entry)
        path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
        git(repo, "add", "-A")
        git(repo, "-c", "user.name=check_ocr_compare", "-c", "user.email=check@invalid", "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", message)

    def entry(set_id: str, scorer: str, report: str, manifests_commit: str, reproduce_at: str | None) -> dict[str, Any]:
        ids = {f"{set_id}-{r}": r for r in RUN_IDS}
        return {"id": set_id, "scorer": scorer, "report": report, "rules_sha256": sha256_bytes(set_id.encode()),
                "run_ids": {"vision": list(ids)[0:2], "ocr_model": list(ids)[2:4], "ocr_regex": list(ids)[4:5]},
                "slots": ids, "manifests_commit": manifests_commit,
                "combined_manifests_sha256": real_first["combined_manifests_sha256"],
                "prereg_commit": None, "guarded_commit": None, "reproduce_at": reproduce_at}

    def case(n: int, what: str, repo: Path, s: dict[str, Any], needle: str, control: bool) -> None:
        work = scratch / f"case{n}"
        ok_before = True
        if control:
            sub = Checks(n)
            (work / "control").mkdir(parents=True)
            reproduce(sub, repo, s, work / "control", announce=False)
            ok_before = not sub.failed
        tamper_step[n](repo, s)
        sub = Checks(n)
        (work / "tampered").mkdir(parents=True)
        reproduce(sub, repo, s, work / "tampered", announce=False)
        hit = [name for name, ok, _ in sub.failed if needle in name]
        checks.add(f"registry: AC-9 case {n} ({what}) fails '{needle}'", ok_before and bool(hit),
                   (hit[0] if hit else f"failed instead: {[x for x, _, _ in sub.failed][:2]}")
                   + ("" if ok_before else "; the untampered control failed too"))

    def newline(path: Path) -> None:
        with path.open("a") as fh:
            fh.write("\n")

    real_first = registry(REPO)[0]
    tamper_step: dict[int, Callable[[Path, dict[str, Any]], Any]] = {
        5: lambda repo, s: flip_byte(repo / s["report"]),
        6: lambda repo, s: flip_byte(repo / s["report"]),
        7: lambda repo, s: newline(repo / COMPARE_REL),
        10: lambda repo, s: None,
    }

    r5 = clone("clone-case5")
    case(5, f"one byte of {real_first['report']} changed", r5, registry(r5)[0], "regenerates", control=True)

    # Case 6 tampers with the current set's report. Before one is registered, a stub gt2 set stands in; a
    # registered one without a report yet (pending, or runs but no report) gets a stub scorer and report.
    r6 = clone("clone-case6")
    live = next((s for s in registry(r6) if s["reproduce_at"] is None), None)
    key = git(r6, "log", "-1", "--no-merges", "--format=%H", "HEAD", "--", CORPUS_REL).stdout.strip()
    target = live or entry("gt2", "scripts/compare_gt2.py", f"{COMPARE_ROOT_REL}/report-gt2.json", key, None)
    if live is None or not (r6 / live["report"]).is_file():
        (r6 / target["scorer"]).write_text(
            "import argparse, pathlib\nap = argparse.ArgumentParser()\nap.add_argument('--out', type=pathlib.Path)\n"
            "ap.add_argument('--draft-dir', type=pathlib.Path)\nap.parse_args().out.write_text('{\"stub\": 1234}\\n')\n")
        (r6 / target["report"]).write_text('{"stub": 1234}\n')
    if live is None:
        append(r6, target, "Register a stub gt2 set")
    s6 = registry(r6)[-1]
    case(6, f"one byte of {Path(s6['report']).name} changed", r6, s6, "regenerates", control=True)

    r7 = clone("clone-case7")
    case(7, f"a newline appended to {COMPARE_REL}", r7, registry(r7)[0], "scorer equality", control=False)

    r10 = clone("clone-case10")
    other = git(r10, "rev-parse", f"{real_first['manifests_commit']}^").stdout.strip()
    shutil.copyfile(r10 / real_first["report"], r10 / COMPARE_ROOT_REL / "report-case10.json")
    append(r10, entry("case10", real_first["scorer"], f"{COMPARE_ROOT_REL}/report-case10.json", other, head),
           "Register a set whose reproduce_at has another corpus-ocr", retire=head)
    case(10, "reproduce_at's corpus-ocr differs from manifests_commit's", r10, registry(r10)[-1],
         "AC-6: case10 scored on its own manifests", control=False)

    after = git(REPO, "status", "--porcelain").stdout
    checks.add("registry: AC-9 the real tree's git status --porcelain is unchanged", after == before,
               f"{len(before.splitlines())} lines before, {len(after.splitlines())} after")


# ----- manifests


def check_manifests(checks: Checks) -> None:
    if not OCR_ROOT.is_dir():
        checks.add("skipped: no corpus-ocr/", True, f"{OCR_ROOT.relative_to(REPO)} is absent; nothing to check")
        return
    import scan_key  # noqa: PLC0415

    try:
        manifests = scan_key.load_test_manifests(OCR_ROOT, require_committed=True)
    except SystemExit as exc:
        checks.add("manifests: the committed test manifests verify against MANIFESTS.sha256", False,
                   " / ".join(str(exc).splitlines()[:3])[:150])
        return
    checks.add("manifests: the committed test manifests verify against MANIFESTS.sha256", True,
               f"{len(manifests)} seeds")
    checks.add("manifests: the seeds are exactly the ten test seeds", sorted(manifests) == sorted(TEST_SEEDS),
               " ".join(map(str, sorted(manifests))))
    for seed in sorted(manifests):
        found = tag_violations(seed, manifests[seed])
        docs = manifests[seed]["documents"]
        checks.add(f"manifests: {seed} mess_cases agree with scanned and degradation.case", not found,
                   "; ".join(found)[:150] if found else
                   f"{len(docs)} documents, {sum(1 for d in docs if d.get('scanned') is True)} scanned")

    scratch = Path(tempfile.mkdtemp(prefix="docmess-ocr-compare-manifests-"))
    try:
        tampered = scratch / "corpus-ocr"
        shutil.copytree(OCR_ROOT, tampered, ignore=shutil.ignore_patterns("inbox"))
        control = compare("--corpus-root", tampered, "--out", scratch / "control.json")
        sha_line = re.compile(r"^\s*31004/manifest\.json: sha256 [0-9a-f]{64} != recorded [0-9a-f]{64}$", re.M)
        combined = re.compile(r"^\s*combined-manifests-sha256:", re.M)
        checks.add("AC-1: the unaltered copy also exits 1 (untracked) but has neither sha256 line",
                   control.returncode == 1 and not sha_line.search(control.stderr)
                   and not combined.search(control.stderr) and not (scratch / "control.json").exists(),
                   f"exit {control.returncode}: {first_line(control.stderr)}")

        import compare_ocr  # noqa: PLC0415

        copied = scan_key.read_index(tampered / scan_key.INDEX_NAME)["seeds"]
        checks.add("AC-1: the copy's MANIFESTS.sha256 seeds are the default seeds",
                   copied == compare_ocr.default_seeds(OCR_ROOT, False) == sorted(TEST_SEEDS),
                   " ".join(map(str, copied)))

        target = tampered / "31004" / "manifest.json"
        text = target.read_text()
        checks.add('AC-1: 31004/manifest.json holds "period": "2026-08"', '"period": "2026-08"' in text,
                   str(target.relative_to(scratch)))
        target.write_text(text.replace('"period": "2026-08"', '"period": "2026-09"', 1))
        out = scratch / "report.json"
        res = compare("--corpus-root", tampered, "--out", out)
        checks.add("AC-1: one changed manifest byte exits 1 and writes no --out",
                   res.returncode == 1 and not out.exists(), f"exit {res.returncode}")
        checks.add("AC-1: stderr opens with the scan_key header line",
                   res.stderr.startswith("error: corpus-ocr does not match corpus-ocr/MANIFESTS.sha256"),
                   first_line(res.stderr))
        sha = sha_line.search(res.stderr)
        checks.add("AC-1: stderr names 31004/manifest.json's sha256 against the recorded one", bool(sha),
                   sha.group(0).strip()[:150] if sha else "absent")
        comb = combined.search(res.stderr)
        checks.add("AC-1: stderr has the combined-manifests-sha256 line", bool(comb),
                   next((ln.strip() for ln in res.stderr.splitlines() if "combined-manifests-sha256" in ln),
                        "absent")[:150])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    checks.add("manifests: the scratch copy is removed", not scratch.exists(), str(scratch))


# ----- report


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def imports_of(path: Path) -> tuple[list[str], list[str]]:
    """(forbidden modules imported, dynamic-import tokens) in one scorer's source."""
    source = path.read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    return sorted(imported & FORBIDDEN_IMPORTS), [t for t in ("__import__(", "importlib") if t in source]


def set_state(repo: Path, s: dict[str, Any]) -> str:
    """present (its report exists), pending (no runs/<id>/ and no report), or missing (runs but no report)."""
    import evidence_sets  # noqa: PLC0415

    if (repo / s["report"]).is_file():
        return "present"
    runs = repo / COMPARE_ROOT_REL / "runs"
    return "missing" if any((runs / rid).is_dir() for rid in evidence_sets.run_ids(s)) else "pending"


def reproduce(checks: Checks, repo: Path, s: dict[str, Any], scratch: Path, announce: bool) -> tuple[Path, Path] | None:
    """AC-6 for one set with a report: score it on its own manifests and hold the output to repo's report bytes.

    A set with reproduce_at is scored in a scratch clone at that commit, the current set in repo itself.
    Returns (the tree it was scored in, its drafts directory), or None when an assertion stopped it before
    or during the scorer call."""
    p = f"report {s['id']}: "
    tree = repo
    if s["reproduce_at"]:
        tree = scratch / f"clone-{s['id']}"
        made = git(scratch, "clone", "-q", "--no-checkout", str(repo), str(tree))
        if made.returncode == 0:
            made = git(tree, "checkout", "-q", "--detach", s["reproduce_at"])
        checks.add(f"{p}AC-6 a scratch git clone --no-checkout is checked out at {s['reproduce_at'][:7]}",
                   made.returncode == 0, first_line(made.stderr) or tree.name)
        if made.returncode:
            return None
        files = list(dict.fromkeys([s["scorer"], COMPARE_REL]))
        differ = [rel for rel in files if not (tree / rel).is_file() or not (repo / rel).is_file()
                  or (tree / rel).read_bytes() != (repo / rel).read_bytes()]
        checks.add(f"{p}AC-6 scorer equality: the clone's {' and '.join(files)} equal HEAD's",
                   not differ, f"differ: {differ}" if differ else "byte for byte")
        if differ:
            return None
    here = git(tree, "rev-parse", f"HEAD:{CORPUS_REL}").stdout.strip()
    want = git(repo, "rev-parse", f"{s['manifests_commit']}:{CORPUS_REL}").stdout.strip()
    dirty = git(tree, "status", "--porcelain", "--", CORPUS_REL).stdout
    row = f"AC-6: {s['id']} scored on its own manifests"
    ok = bool(here) and here == want and not dirty
    checks.add(row, ok, f"HEAD:{CORPUS_REL} {here[:12] or 'absent'}, {s['manifests_commit'][:7]}:{CORPUS_REL} "
                        f"{want[:12] or 'absent'}, status {first_line(dirty) if dirty else 'clean'}")
    if not ok:
        return None
    if announce:
        print(row)
    out, drafts = scratch / f"{s['id']}.json", scratch / f"drafts-{s['id']}"
    res = subprocess.run([sys.executable, str(tree / s["scorer"]), "--out", str(out), "--draft-dir", str(drafts)],
                         capture_output=True, text=True, cwd=tree)
    committed = (repo / s["report"]).read_bytes()
    regenerated = out.read_bytes() if res.returncode == 0 and out.is_file() else b""
    checks.add(f"{p}AC-6 {s['scorer']} regenerates {s['report']} byte for byte", regenerated == committed,
               f"exit {res.returncode} {first_line(res.stderr)}" if res.returncode else
               f"{len(committed)} bytes" if regenerated == committed else
               f"{len(regenerated)} bytes regenerated, {len(committed)} committed")
    return (tree, drafts) if res.returncode == 0 else None


def manifests_in(corpus_root: Path, seeds: list[int]) -> dict[int, dict]:
    return {seed: json.loads((corpus_root / str(seed) / "manifest.json").read_text()) for seed in seeds}


def assert_first(checks: Checks, p: str, s: dict[str, Any], report: dict[str, Any], tree: Path, drafts: Path) -> None:
    """The first set's report: compare_ocr.py's own RULES, structure, cost, time and drafts, on the tree it was
    scored in."""
    c = _module()
    canonical = hashlib.sha256(json.dumps(c.RULES, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    checks.add(f"{p}rules_sha256 is the registry's and the module's RULES, with no amendments",
               report["rules_sha256"] == canonical == s["rules_sha256"] and report["amendments"] == c.AMENDMENTS,
               f"{report['rules_sha256']} amendments {len(report['amendments'])}")
    checks.add(f"{p}AC-36 every ledger stamp is the current RULES or an amended one",
               set(report["ledger_rules_sha256"]) <= {canonical} | {a["from"] for a in c.AMENDMENTS}
               and report["ledger_rules_sha256"], str(report["ledger_rules_sha256"]))
    checks.add(f"{p}AC-37 run_order checked true for both model pipelines",
               all(report["run_order"][x]["checked"] is True for x in SLOT_GROUPS),
               str({x: o["checked"] for x, o in report["run_order"].items()}))
    corpus_root = tree / CORPUS_REL
    assert_structure(checks, p, report, manifests_in(corpus_root, report["seeds"]))
    assert_cost_and_time(checks, p, report, tree / COMPARE_ROOT_REL, corpus_root)
    assert_drafts(checks, f"{p}drafts ", report, drafts, f"{len(report['seeds'])} test seeds")


# A later set's report is the first set's scorer run on a projection (runs/<slot>/ holding the set's run),
# plus the keys below. Everything here reads only the registry entry, its slots and the report.

_SCORED: dict[tuple[str, str], tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}


def scored(path: Path, manifest: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the run file's records, reconcile.score's field rows), folding on, memoised on both inputs' bytes."""
    import reconcile  # noqa: PLC0415

    raw = path.read_bytes()
    key = (sha256_bytes(raw), sha256_bytes(json.dumps(manifest, sort_keys=True).encode()))
    if key not in _SCORED:
        data = json.loads(raw)
        records = data["documents"] if isinstance(data, dict) else data
        _SCORED[key] = (records, reconcile.score(manifest, copy.deepcopy(records))["fields"])
    return _SCORED[key]


def payment_terms_outcome(root: Path, run_of: dict[str, str], manifests: dict[int, dict]
                          ) -> tuple[dict[str, dict[str, int]], dict[str, list[tuple[int, str]]]]:
    """Per slot, folding on: over the scanned documents whose manifest declares payment_terms, one row per
    document with a record in the run's <seed>.json (its first, in file order). Also the (seed, document_id)
    rows counted in matches_key_minus_stop, for prediction 2."""
    import reconcile  # noqa: PLC0415
    import scan_key  # noqa: PLC0415

    outcome: dict[str, dict[str, int]] = {}
    minus: dict[str, list[tuple[int, str]]] = {}
    for slot, rid in run_of.items():
        counts = dict.fromkeys(OUTCOME_KEYS, 0)
        minus[slot] = []
        for seed, manifest in sorted(manifests.items()):
            records, _ = scored(root / "runs" / rid / f"{seed}.json", manifest)
            first_record: dict[str, dict[str, Any]] = {}
            for record in records:
                first_record.setdefault(record.get("document_id"), record)
            for e in scan_key.scan_only(manifest):
                if not e["document_id"] or "payment_terms" not in e["fields"] or e["document_id"] not in first_record:
                    continue
                key = e["fields"]["payment_terms"]["value"]
                produced = (first_record[e["document_id"]].get("fields") or {}).get("payment_terms")
                value = produced.get("value") if isinstance(produced, dict) else produced
                if value is not None and reconcile.matches(key, value):
                    counts["matches_key"] += 1
                elif (value is not None and isinstance(key, str) and key.endswith(".")
                      and reconcile.matches(key[:-1], value)):
                    counts["matches_key_minus_stop"] += 1
                    minus[slot].append((seed, e["document_id"]))
                else:
                    counts["other"] += 1
                counts["n"] += 1
        outcome[slot] = counts
    return outcome, minus


def wrong_by_field(root: Path, run_of: dict[str, str], manifests: dict[int, dict]) -> dict[str, dict[str, int]]:
    """Per slot, folding on, scans only: wrong + hallucinated per field, for every field with at least one."""
    import scan_key  # noqa: PLC0415

    out: dict[str, dict[str, int]] = {}
    for slot, rid in run_of.items():
        tally: dict[str, int] = {}
        for seed, manifest in sorted(manifests.items()):
            scans = {e["document_id"] for e in scan_key.scan_only(manifest) if e["document_id"]}
            for row in scored(root / "runs" / rid / f"{seed}.json", manifest)[1]:
                if row["document_id"] in scans and row["outcome"] in ("wrong", "hallucinated"):
                    tally[row["field"]] = tally.get(row["field"], 0) + 1
        out[slot] = dict(sorted(tally.items()))
    return out


def prediction_verdicts(root: Path, run_of: dict[str, str], first_of: dict[str, str], manifests: dict[int, dict],
                        outcome: dict[str, dict[str, int]], minus: dict[str, list[tuple[int, str]]]
                        ) -> list[tuple[str, str]]:
    """The three registered Tests, restated, each as (held or failed, the figures behind it)."""
    pairs = [(root / "runs" / run_of[REGEX_SLOT] / f"{seed}{suffix}", root / "runs" / first_of[REGEX_SLOT] / f"{seed}{suffix}")
             for seed in sorted(manifests) for suffix in RUN_FILE_SUFFIXES]
    equal = sum(1 for a, b in pairs if a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes())
    held1 = equal == len(pairs) and outcome[REGEX_SLOT]["matches_key"] == 0

    model = [*SLOT_GROUPS["vision"], *SLOT_GROUPS["ocr-model"]]
    not_wrong = []
    for slot in model:
        for seed, doc in minus[slot]:
            rows = scored(root / "runs" / run_of[slot] / f"{seed}.json", manifests[seed])[1]
            cls = next((r["outcome"] for r in rows if r["document_id"] == doc and r["field"] == "payment_terms"), None)
            if cls != "wrong":
                not_wrong.append(f"{slot} {seed}/{doc} {cls}")

    stops = {slot: outcome[slot]["matches_key_minus_stop"] for slot in model}
    held3 = min(stops[x] for x in SLOT_GROUPS["vision"]) > max(stops[x] for x in SLOT_GROUPS["ocr-model"])
    verdict = {True: "held", False: "failed"}
    return [
        (verdict[held1], f"{equal}/{len(pairs)} file pairs equal, matches_key {outcome[REGEX_SLOT]['matches_key']}"),
        (verdict[not not_wrong], f"{sum(len(minus[x]) for x in model)} minus-stop values, not wrong {not_wrong[:2]}"),
        (verdict[held3], " ".join(f"{x} {n}" for x, n in stops.items())),
    ]


def assert_projected(checks: Checks, p: str, s: dict[str, Any], report: dict[str, Any], first: dict[str, Any],
                     first_bytes: bytes, root: Path, corpus_root: Path, drafts: Path | None) -> None:
    """AC-17 and AC-18 for a set after the first. drafts None skips the draft assertions."""
    try:
        _assert_projected(checks, p, s, report, first, first_bytes, root, corpus_root, drafts)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        checks.add(f"{p}the report has every key the later-set assertions read", False,
                   f"{type(exc).__name__}: {exc}"[:150])


def _assert_projected(checks: Checks, p: str, s: dict[str, Any], report: dict[str, Any], first: dict[str, Any],
                      first_bytes: bytes, root: Path, corpus_root: Path, drafts: Path | None) -> None:
    run_of = {slot: rid for rid, slot in s["slots"].items()}
    first_of = {slot: rid for rid, slot in first["slots"].items()}
    first_report = json.loads(first_bytes)
    seeds = report["seeds"]
    one_to_one = len(run_of) == len(s["slots"]) and sorted(run_of) == sorted(first_of) == sorted(RUN_IDS)
    checks.add(f"{p}its slots map its run ids one to one onto the first set's", one_to_one,
               ", ".join(f"{rid} as {slot}" for rid, slot in s["slots"].items())[:150])
    if not one_to_one:
        return
    reg = report["registration"]
    checks.add(f"{p}registration names the set and its slots; rules_sha256 is the registry's",
               reg["id"] == s["id"] and reg["slots"] == s["slots"] and report["rules_sha256"] == s["rules_sha256"],
               f"{reg['id']} {report['rules_sha256']}")

    manifests = manifests_in(corpus_root, seeds)
    assert_structure(checks, p, report, manifests, schema=f"docmess-ocr-compare-{s['id']}/1")
    assert_cost_and_time(checks, p, report, root, corpus_root, run_of, frozenset(run_of.values()))

    checks.add(f"{p}AC-17 time equals the first set's report's", report["time"] == first_report["time"],
               f"vision median {report['time']['per_page']['vision']['wall_s']['median']}")
    original = report["original"]
    checks.add(f"{p}AC-17 original holds the first report's sha256, results and ranking headline",
               sorted(original) == ORIGINAL_KEYS and original["report_sha256"] == sha256_bytes(first_bytes)
               and original["results"] == first_report["results"]
               and original["ranking_headline"] == first_report["ranking"]["headline"],
               f"{sorted(original)} {str(original.get('report_sha256'))[:12]}")
    checks.add(f"{p}AC-17 ledger_rules_sha256 is exactly the set's rules_sha256",
               report["ledger_rules_sha256"] == [s["rules_sha256"]], str(report["ledger_rules_sha256"]))
    checks.add(f"{p}AC-17 run_order checked true for both model pipelines",
               all(report["run_order"][x]["checked"] is True for x in SLOT_GROUPS),
               str({x: o["checked"] for x, o in report["run_order"].items()}))

    outcome, minus = payment_terms_outcome(root, run_of, manifests)
    checks.add(f"{p}AC-17 payment_terms_outcome recomputes from the run files and the set's manifests",
               report["payment_terms_outcome"] == outcome,
               ", ".join(f"{x} {o['matches_key']}/{o['matches_key_minus_stop']}/{o['other']}" for x, o in outcome.items()))
    wrong = wrong_by_field(root, run_of, manifests)
    checks.add(f"{p}AC-17 wrong_by_field recomputes (wrong + hallucinated per field, scans, folding on)",
               report["wrong_by_field"] == wrong,
               ", ".join(f"{x} {sum(w.values())}" for x, w in wrong.items()))
    registered = report["rules"][s["id"]]["predictions"]
    given = report["predictions_vs_outcome"]
    verdicts = prediction_verdicts(root, run_of, first_of, manifests, outcome, minus)
    bad = [i for i, (e, r, (v, _)) in enumerate(zip(given, registered, verdicts), 1)
           if e["text"] != r["text"] or e["test"] != r["test"] or e["verdict"] != v]
    checks.add(f"{p}AC-17 each predictions_vs_outcome entry is its registered prediction and Test, verdict recomputed",
               len(given) == len(registered) == len(verdicts) and not bad,
               ((f"bad {bad}; " if bad else "")
                + "; ".join(f"{i} {v}: {d}" for i, (v, d) in enumerate(verdicts, 1)))[:150])
    if drafts is None:
        return

    names = (f"report-{s['id']}.md", f"readme-row-{s['id']}.md")
    assert_drafts(checks, f"{p}drafts ", report, drafts, f"{len(seeds)} test seeds", names)
    held = DOCS_DRAFT / s["id"]
    checks.add(f"{p}AC-18 {names[0]} and {names[1]} are in $DOCMESS_DOCS_DRAFT/{s['id']}/",
               all((held / n).is_file() for n in names), str(held))
    added = git(REPO, "diff", "--name-only", "--diff-filter=A", first["reproduce_at"] or "HEAD", "HEAD", "--",
                *MD_PATHS).stdout.split() + git(REPO, "ls-files", "--others", "--", *MD_PATHS).stdout.split()
    checks.add(f"{p}AC-18 no *.md is added under scorecard/ or docs/", not added, str(added[:3]) or "none")


def check_report(checks: Checks) -> None:
    import evidence_sets  # noqa: PLC0415

    try:
        sets = evidence_sets.load()
    except SystemExit as exc:
        checks.add("report: evidence_sets.load() accepts the registry", False, first_line(str(exc)))
        return
    first = sets[0]
    base = first["reproduce_at"]
    if base:
        diff = git(REPO, "diff", "--name-only", base, "--", first["scorer"], first["report"])
        checks.add(f"report: AC-10 {first['scorer']} and {first['report']} equal {base[:7]}",
                   diff.returncode == 0 and not diff.stdout.strip(), first_line(diff.stdout + diff.stderr) or "empty diff")
    for scorer in dict.fromkeys([COMPARE_REL, *(s["scorer"] for s in sets)]):
        if not (REPO / scorer).is_file():
            checks.add(f"report: AC-28 {scorer} exists", False, "a registered scorer is missing")
            continue
        bad, dynamic = imports_of(REPO / scorer)
        checks.add(f"report: AC-28 {scorer} imports no network or container module, and nothing dynamically",
                   not bad and not dynamic, f"{bad} {dynamic}")

    scratch = Path(tempfile.mkdtemp(prefix="docmess-ocr-compare-report-"))
    try:
        first_path = REPO / first["report"]
        first_bytes = first_path.read_bytes() if first_path.is_file() else b""
        scanned: list[Path] = [OCR_COMPARE / "calls.jsonl"]
        for s in sets:
            p = f"report {s['id']}: "
            state = set_state(REPO, s)
            if state == "pending":
                checks.add(f"{p}pending (no runs/<id>/ and no report yet)", True, ", ".join(evidence_sets.run_ids(s)))
                continue
            if state == "missing":
                checks.add(f"{p}{s['report']} exists", False, "its runs/ directories exist but its report does not")
                continue
            scanned.append(REPO / s["report"])
            done = reproduce(checks, REPO, s, scratch, announce=True)
            if done is None:
                continue
            tree, drafts = done
            scanned += sorted(drafts.glob("*.md"))
            report = json.loads((REPO / s["report"]).read_bytes())
            checks.add(f"{p}set is test and the seeds are 31001-31006 and 31008-31011",
                       report["set"] == "test" and report["seeds"] == sorted(TEST_SEEDS),
                       f"{report['set']} {report['seeds']}")
            if s is first:
                assert_first(checks, p, s, report, tree, drafts)
            else:
                assert_projected(checks, p, s, report, first, first_bytes, tree / COMPARE_ROOT_REL,
                                 tree / CORPUS_REL, drafts)

        for scorer in dict.fromkeys(s["scorer"] for s in sets):
            if not (REPO / scorer).is_file():
                continue
            tamper = subprocess.run([sys.executable, str(REPO / scorer), "--draft-dir", "scorecard/x",
                                     "--out", str(scratch / "x.json")], capture_output=True, text=True, cwd=REPO)
            checks.add(f"report: {scorer} --draft-dir scorecard/x exits 1 and creates nothing",
                       tamper.returncode == 1 and not (REPO / "scorecard" / "x").exists()
                       and not (scratch / "x.json").exists(), first_line(tamper.stderr))

        needles = ["sk-ant", "ANTHROPIC_API_KEY="]
        if ENV_FILE.is_file():
            needles += [ln.strip() for ln in ENV_FILE.read_text().splitlines() if ln.strip()]
        if DOCS_DRAFT.is_dir():
            scanned += sorted(x for x in DOCS_DRAFT.rglob("*") if x.is_file())
        leaks = [x.name for x in scanned if x.is_file() and any(n in x.read_text(errors="replace") for n in needles)]
        checks.add("report: AC-23 no key, key assignment or .env line in the reports, ledger or drafts", not leaks,
                   f"found in {leaks}" if leaks else f"{len(scanned)} files, {len(needles)} needles")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    checks.add("report: the scratch directory is removed", not scratch.exists(), str(scratch))


# ----- entry point


def main() -> int:
    ap = base_parser(__doc__)
    ap.add_argument("--only", action="append", choices=LABELS,
                    help="Repeatable. Run only the named labels; all four when omitted.")
    args = ap.parse_args()
    labels = [label for label in LABELS if not args.only or label in args.only]

    def body(label: Any, checks: Checks) -> None:
        {"units": check_units, "synthetic": check_synthetic, "manifests": check_manifests,
         "report": check_report}[label](checks)

    return run(labels, body, args.verbose)


if __name__ == "__main__":
    sys.exit(main())
