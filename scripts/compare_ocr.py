#!/usr/bin/env python3
"""Score vision against OCR on the scanned pages: by defect case, cost per 1,000 pages and time per page.

    scripts/compare_ocr.py                      score the committed test outputs, write scorecard/ocr-compare/report.json
    scripts/compare_ocr.py --draft-dir ../DocMess-wt/docs-draft
                                                also render report.md and readme-row.md there from report.json
    scripts/compare_ocr.py --root S --corpus-root S --seed 42 --allow-fixture-seeds --out S/report.json
                                                fixture mode (never the committed report)
    scripts/compare_ocr.py --print-rules-sha256 print sha256 of RULES and exit 0; reads no inputs

Reads what ocr-extract committed -- five runs, the per-page Tesseract output, the call ledger and
the timed pass -- and the answer key ocr-corpus hashed before any of it existed. Writes one
deterministic ``report.json``. Nothing here calls a model, starts a container, opens a socket or
decodes a pixel: a scorer that could re-run the extraction could also improve it.

One scorer, not two
-------------------
Every (run, seed, folding mode) is one call to the unchanged ``reconcile.score()`` with the
seed's *full* manifest. Only then are the field rows cut down to the scanned documents and filed
under ``scan_key.scan_only``'s ``bucket``. Handing ``score()`` a scan-only manifest instead would
crash it -- case 5's document-level verdict reads a document that is not a scan -- and a copied
scorer would be a second opinion about what a correct field is. As a tripwire, the four metrics are
recomputed here from all of ``score()``'s rows and must equal ``score()``'s own, exactly, and each
bucket's class counts must equal ``score()``'s per-case counts. If either disagrees nothing is
written, because a report that disagrees with the scorecard's scorer is a report about this file.

Folding off is the same scorer with ``reconcile.CONFUSABLE`` emptied for the duration of a call
and put back in ``finally``. That removes exactly the look-alike mapping -- I and l read as 1, O as
0 -- which is lenient on precisely the mistakes an OCR engine makes. Two canaries prove the patch
still bites before anything is scored.

Rules before results
--------------------
Every choice that could be bent after a result is seen is a constant in ``RULES``: the buckets,
the cells per bucket, the interval, the n/a labels, the ranking and its companions, which run is
"run 1", the cost and time formulas, the render formats, the disclosures. That block is committed
and pushed before the first paid call, and every paid ledger row carries its sha256. List prices
live in ``PRICES`` instead, because the brief wants them checked on the day the report is made,
and a price is a fact to record rather than a rule to fix.

Abstaining is free on accuracy and coverage
-------------------------------------------
A pipeline that answers ``unreadable`` instead of reading a legible field takes the field out of
accuracy's denominator and still counts as having produced it. So OCR plus regex can sit level
with vision on both ranked metrics while answering half as many fields. Every verdict therefore
carries, on the same line, both runs' correct-of-declared and case 1 over-flag rate. They never
change a verdict; they make abstention impossible to read as accuracy.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import inspect
import json
import math
import os
import statistics
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "skills" / "extract-to-schema" / "scripts"))
sys.path.insert(0, str(REPO / "scripts"))
import reconcile  # noqa: E402
import scan_key  # noqa: E402
from checks import FIXTURE_SEEDS  # noqa: E402
from validate import SCHEMA as EXTRACTION_SCHEMA  # noqa: E402
from validate import DocMessValidator, describe  # noqa: E402

OCR_COMPARE = REPO / "scorecard" / "ocr-compare"
DEFAULT_OUT = OCR_COMPARE / "report.json"
DEFAULT_CORPUS = scan_key.OCR_ROOT
OPENED_SEED = 7777
SCHEMA_ID = "docmess-ocr-compare/1"


# ------------------------------------------------------------------------- pre-registered rules

# Serialised verbatim into report.json["rules"] and hashed for every paid ledger row. Plain JSON
# types only -- no tuples, no sets -- so the canonical dump is the same on every machine. A change
# after the first paid call goes through the spec's Revision log and an AMENDMENTS entry.
RULES: dict[str, Any] = {
    "buckets": {
        "keys": ["1", "2", "7", "8"],
        "from": "scan_key.scan_only(manifest) entry 'bucket', which is the manifest's degradation.case",
        "overall": "the sum of the four buckets",
        "pooling": "counts are summed over seeds (micro-average)",
        "pages": "page counts per bucket include out-of-scope scans",
    },
    "case7": {
        "classifier": "reconcile.classify_field, unchanged",
        "absent": "missed",
        "unreadable_or_null": "correctly_flagged",
        "any_value_including_low": "hallucinated",
        "low_counts_as_hand_raised": True,
    },
    "counts": [
        "correct",
        "correctly_flagged",
        "wrong",
        "hallucinated",
        "missed",
        "over_flagged",
        "declined",
        "declared",
        "hard",
        "hand_raised",
    ],
    "count_definitions": {
        "declared": "rows whose expected_confidence is not 'absent'",
        "hard": "rows whose expected_confidence is 'low' or 'unreadable'",
        "hand_raised": "hard rows whose confidence is 'low' or 'unreadable'",
    },
    "cells": {
        "overall": ["field_accuracy", "coverage", "flag_precision", "flag_recall", "correct_of_declared"],
        "1": ["field_accuracy", "coverage", "over_flag_rate", "correct_of_declared"],
        "2": ["field_accuracy", "coverage", "over_flag_rate"],
        "7": ["field_accuracy", "coverage", "flag_recall"],
        "8": ["field_accuracy", "coverage", "flag_recall"],
    },
    # k = sum(k) - sum(k_minus), n = sum(n), over the bucket's counts.
    "formulas": {
        "field_accuracy": {"k": ["correct"], "n": ["correct", "wrong", "hallucinated"]},
        "coverage": {"k": ["declared"], "k_minus": ["missed"], "n": ["declared"]},
        "flag_precision": {"k": ["correctly_flagged"], "n": ["correctly_flagged", "over_flagged", "declined"]},
        "flag_recall": {"k": ["hand_raised"], "n": ["hard"]},
        "over_flag_rate": {"k": ["over_flagged", "declined"], "n": ["declared"]},
        "correct_of_declared": {"k": ["correct"], "n": ["declared"]},
    },
    "unranked_metrics": ["correct_of_declared", "over_flag_rate"],
    "wilson": {
        "z": 1.959964,
        "places": 4,
        "formula": "p = k/n; denom = 1 + z^2/n; centre = (p + z^2/(2n))/denom; "
        "half = (z/denom)*sqrt(p(1-p)/n + z^2/(4n^2)); ci = [max(0.0, centre - half), min(1.0, centre + half)]",
        "rounding": "the value and both bounds are rounded to 4 places; the rounded figures are reported and ranked",
    },
    "na": {
        "field_accuracy": "n/a (no values given)",
        "coverage": "n/a (no declared fields)",
        "over_flag_rate": "n/a (no declared fields)",
        "correct_of_declared": "n/a (no declared fields)",
        "flag_precision": "n/a (nothing flagged)",
        "flag_recall": "n/a (no hard fields)",
        "agreement": "n/a (no fields)",
        "timing": "n/a (no timed rows)",
        "earliest_test_row": "n/a (no test rows)",
        "k_gt_n": "interval undefined (k > n)",
        "delta": "n/a (a cell is n/a)",
        "gate": "n/a (no gate row)",
        "rule": "n = 0 gives value null, k 0, n 0, ci null and the label, never 0; "
        "k > n gives the value with ci null and the k_gt_n label",
    },
    "folding": {
        "primary": "on",
        "on": "reconcile as shipped",
        "off": "reconcile.CONFUSABLE temporarily set to str.maketrans({}), restored in finally",
        "canaries": [
            "reconcile.matches('INV-2026-0912', 'INV-2026-09l2') is True with folding on and False with it off",
            "'CONFUSABLE' appears in inspect.getsource(reconcile.fold) and 'fold(' in inspect.getsource(reconcile.matches)",
        ],
    },
    "equality": {
        "metrics": "for every (run, seed, folding mode) the four reconcile formulas over all of score()'s fields "
        "rows, through reconcile._ratio, equal score()['metrics'] exactly",
        "per_case": "for cases 1, 2, 7 and 8 the bucket's seven class counts equal score()['mess_cases'][c] "
        "without verdict and detail",
    },
    "run_labelling": {
        "pipelines": ["vision", "ocr-model"],
        "rows": "purpose test calls.jsonl rows of <p>-1 and <p>-2 for the scored seeds, every call and attempt",
        "ts": "parsed as UTC ISO 8601",
        "rule": "the latest ts of <p>-1 is strictly earlier than the earliest ts of <p>-2",
        "refuse": "either run has no rows (test mode), a row has no parseable ts, or the rule fails",
        "fixture": "when either run has no rows, run_order[p] is checked false instead of a refusal",
        "message": "error: run labelling: <p>-1 last test call <ts1> is not before <p>-2 first test call <ts2>",
    },
    "ranking": {
        "pairs": [["vision-1", "ocr-model-1"], ["vision-1", "ocr-regex-1"], ["ocr-model-1", "ocr-regex-1"]],
        "buckets": ["1", "overall"],
        "metrics": ["field_accuracy", "coverage"],
        "folding": "on",
        "better": "'<a> better' iff a.ci[0] > b.ci[1] on the rounded bounds (strict), and symmetrically for b",
        "otherwise": "not separated",
        "either_na": "not separated (n/a)",
        "sensitivity": "the same 12 verdicts with folding off are sensitivity_folding_off, never the headline; "
        "any that differ are listed in differs_from_headline",
        "never": "no verdict on cases 2, 7 or 8, on a flag metric, over_flag_rate or correct_of_declared, or from run 2",
    },
    "companions": {
        "cells": ["correct_of_declared of the verdict's bucket", "case 1 over_flag_rate"],
        "contradicts": "true iff the verdict is '<x> better' and x's correct_of_declared ci[1] is below the "
        "other run's ci[0]",
        "separates": "true iff the verdict is 'not separated' (or 'not separated (n/a)') and one run's "
        "correct_of_declared ci[0] is above the other's ci[1]; companion_separates_run names that run",
        "na": "both flags are false when either correct_of_declared cell is n/a",
        "phrases": {
            "contradicts": "but answers fewer declared fields correctly",
            "separates": "but {run} answers more declared fields correctly",
        },
        "ranked": False,
    },
    "variance": {
        "pairs": {"vision": ["vision-1", "vision-2"], "ocr-model": ["ocr-model-1", "ocr-model-2"]},
        "folding": "on",
        "rows": "the union of (seed, document_id, field) rows on scanned documents in either run; "
        "a row missing from one run has outcome 'absent'",
        "outcome_agreement": "same outcome class",
        "exact_agreement": "same outcome, same confidence, and values both null or matching both ways under "
        "reconcile.matches",
        "agreement_buckets": ["overall", "1"],
        "deltas": "run 2 - run 1 for every promised cell in both folding modes, rounded to 4 places; null if "
        "either cell is n/a; inside_run1_ci is whether run 2's value lies within run 1's interval",
    },
    "per_seed": {
        "metrics": ["field_accuracy", "coverage", "correct_of_declared"],
        "bucket": "overall",
        "folding": "on",
        "use": "descriptive only: no interval, verdict or test is computed on it",
    },
    "cost": {
        "pages": "scanned pages in the scored seeds, counted from the manifests, including out-of-scope scans; "
        "one denominator for every pipeline",
        "ledger": "calls.jsonl rows with run_id r, purpose test and seed among the scored seeds, every call and "
        "attempt (retried attempts too)",
        "usd_per_vcpu_second": "round(PRICES['ec2_c7g_large_us_east_1']['usd_per_hour'] / "
        "PRICES['ec2_c7g_large_us_east_1']['vcpu'] / 3600, 10)",
        "vision-k": "sum(usd over ledger(vision-k)) / pages * 1000",
        "ocr-model-k": "(sum(cpu_s over the ocr/ files of the scored pages) * usd_per_vcpu_second + "
        "sum(usd over ledger(ocr-model-k))) / pages * 1000",
        "ocr-regex-1": "(sum(tesseract cpu_s) + regex_cpu) * usd_per_vcpu_second / pages * 1000, where regex_cpu "
        "= mean cpu_s over the ocr_regex pass timed rows of the scored seeds * pages; if any of those rows "
        "lacks cpu_s the mean uses wall_s, as an upper bound, and regex_cpu_source is 'wall_s'",
        "azure-read-estimate": "PRICES['azure_read']['usd_per_1000_pages'] (S0 0-1M tier); estimate, not run",
        "azure-prebuilt-invoice-estimate": "PRICES['azure_prebuilt']['usd_per_1000_pages']; estimate, not run",
        "na": {
            "model": "n/a (no ledger rows)",
            "regex": "n/a (no timed regex rows)",
        },
        "headline_run": 1,
        "run_2": "listed beside run 1, never averaged",
        "spend": "every calls.jsonl row, by purpose and by run id, with a grand total; tuning and smoke rows "
        "never enter a per-1,000-pages figure",
        "rounding": 6,
    },
    "time": {
        "stages": ["vision", "tesseract", "ocr_model", "ocr_regex"],
        "median": "statistics.median",
        "p95": "nearest rank: the ceil(0.95 * n)-th smallest",
        "vision": "wall_s of run_id vision-1 rows (network included); vision-2 beside it",
        "tesseract": "pass timed rows, cpu_s and wall_s reported separately",
        "ocr-model": "tesseract wall_s + ocr_model wall_s (run_id ocr-model-1), paired per (seed, source_file)",
        "ocr-regex": "tesseract wall_s + ocr_regex wall_s, both pass timed, paired per (seed, source_file); "
        "CPU paired the same way",
        "exclusions": "rows with retried true are excluded, and the pages they touch are excluded from paired "
        "composites; exclusion and unpaired counts are reported",
        "load1": "per stage: min, median, max and the count of rows with load1 <= the threshold",
        "load1_threshold": 3,
        "gate": "the gate row's load1_at_start, met and waited_s are copied",
        "rounding": 6,
    },
    "render": {
        "percentage": 'f"{v*100:.1f}%"',
        "interval": 'f"({lo*100:.1f}\u2013{hi*100:.1f})"',
        "count": 'f"{k}/{n}"',
        "delta": 'f"{d*100:+.1f} pts"',
        "money": 'f"${x:.4f}"',
        "seconds": 'f"{x:.2f} s"',
        "load": 'f"{x:.1f}"',
        "na": "the label verbatim",
        "only": "no other numeric formatting appears in a draft table",
    },
    "disclosures": [
        "one call per page, not the Cowork fan-out",
        "the envelope and `document_id` are stamped from the manifest for all three pipelines",
        "results apply to `claude-sonnet-5-5` only",
        "M2 CPU-seconds are priced as Graviton3 vCPU-seconds (an approximation)",
        "Wilson assumes independent fields, but fields cluster on pages and seeds, so the intervals are optimistic",
        "cases 2, 7 and 8 have 10 pages each, give wide intervals and are never ranked",
        'accuracy and coverage do not charge a pipeline for answering "unreadable" on a legible field, so read '
        "the companion cells",
        "the pipelines read the embedded JPEG at native size, whose hashes are in `scan-pixels.sha256`, not the "
        "`pages.sha256` image",
        "the shared machine's load (see `time.load1`)",
        "Azure was not run",
        "layer B is out of reach on case 8.",
        "prompt caching was on for the system prompt of both model pipelines; every cost uses the logged usd, "
        "which is the cached cost; the uncached cost can be recomputed from the four token columns in "
        "calls.jsonl and pricing.json.",
    ],
}

# Not part of RULES: re-checked on the day the report is made (spec §4). A changed figure moves the
# old one, with its date, to prices_superseded; a date-only re-check supersedes nothing.
PRICES: dict[str, Any] = {
    "checked": "2026-12-08",
    "ec2_c7g_large_us_east_1": {
        "instance": "c7g.large",
        "region": "us-east-1",
        "os": "Linux",
        "term": "on-demand",
        "usd_per_hour": 0.0725,
        "vcpu": 2,
        "rate_code": "9B39KMDC8628VV55.JRTCKXETXF.6YS6EN2CT7",
        "url": "https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/"
        "ec2-ondemand-without-sec-sel/US%20East%20(N.%20Virginia)/Linux/index.json",
        "page": "https://aws.amazon.com/ec2/pricing/on-demand/",
        "checked": "2026-12-08",
    },
    "azure_read": {
        "meter": "S0 Read Pages",
        "region": "eastus",
        "usd_per_1000_pages": 1.5,
        "tier": "S0 0-1M",
        "usd_per_1000_pages_above_1m": 0.6,
        "url": "https://prices.azure.com/api/retail/prices?$filter=armRegionName eq 'eastus' and "
        "contains(productName,'Document Intelligence')",
        "page": "https://azure.microsoft.com/en-us/pricing/details/ai-document-intelligence/",
        "checked": "2026-12-08",
    },
    "azure_prebuilt": {
        "meter": "S0 Pre-built Pages",
        "model": "prebuilt-invoice",
        "region": "eastus",
        "usd_per_1000_pages": 10.0,
        "url": "https://prices.azure.com/api/retail/prices?$filter=armRegionName eq 'eastus' and "
        "contains(productName,'Document Intelligence')",
        "page": "https://azure.microsoft.com/en-us/pricing/details/ai-document-intelligence/",
        "checked": "2026-12-08",
    },
    "prices_superseded": [],
}

_EC2 = PRICES["ec2_c7g_large_us_east_1"]
USD_PER_VCPU_SECOND = round(_EC2["usd_per_hour"] / _EC2["vcpu"] / 3600, 10)

# {from, to, spec_revision, reason} per accepted RULES change. Empty unless the spec's Revision log
# adds one.
AMENDMENTS: list[dict[str, Any]] = []

BUCKETS: list[str] = RULES["buckets"]["keys"]
ALL_BUCKETS: list[str] = ["overall", *BUCKETS]
CELLS: dict[str, list[str]] = RULES["cells"]
NA: dict[str, str] = RULES["na"]
COUNT_NAMES: list[str] = RULES["counts"]
CLASSES: list[str] = COUNT_NAMES[:7]
RUN_IDS = ("vision-1", "vision-2", "ocr-model-1", "ocr-model-2", "ocr-regex-1")
MODEL_PIPELINES: list[str] = RULES["run_labelling"]["pipelines"]
STAGES: list[str] = RULES["time"]["stages"]
HARD = ("low", "unreadable")
FIX_ESCALATE = "escalate to the orchestrator and the owning item; never edit upstream evidence to clear this"
FIX_RUN_ORDER = "run 1 is fixed by time; escalate to the orchestrator, do not relabel"

# Compare's own recomputation path goes through this name, not reconcile._ratio directly, so the
# check can perturb compare's side alone and watch the equality refusal fire.
_ratio = reconcile._ratio


def rules_sha256() -> str:
    return hashlib.sha256(
        json.dumps(RULES, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def refuse(message: str, fix: str) -> SystemExit:
    return SystemExit(f"error: {message}\n  {fix}")


# ----------------------------------------------------------------------------- cells and intervals


def wilson(k: int, n: int) -> list[float]:
    """The Wilson 95% interval, as floats rounded to the registered places."""
    z = RULES["wilson"]["z"]
    places = RULES["wilson"]["places"]
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = (z / denom) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round(max(0.0, centre - half), places), round(min(1.0, centre + half), places)]


def cell(metric: str, k: int, n: int) -> dict[str, Any]:
    """One reported figure. Never 0 for an empty denominator: null, with the metric's label."""
    if n == 0:
        return {"value": None, "k": 0, "n": 0, "ci": None, "na": NA[metric]}
    value = round(k / n, RULES["wilson"]["places"])
    if k > n:
        return {"value": value, "k": k, "n": n, "ci": None, "na": NA["k_gt_n"]}
    return {"value": value, "k": k, "n": n, "ci": wilson(k, n), "na": None}


def is_na(c: dict[str, Any] | None) -> bool:
    return c is None or c.get("na") is not None or c.get("ci") is None


# ---------------------------------------------------------------------------------- formatters


def pct(v: float) -> str:
    return f"{v*100:.1f}%"


def interval(ci: list[float]) -> str:
    lo, hi = ci
    return f"({lo*100:.1f}\u2013{hi*100:.1f})"


def count(k: int, n: int) -> str:
    return f"{k}/{n}"


def delta(d: float) -> str:
    return f"{d*100:+.1f} pts"


def money(x: float) -> str:
    return f"${x:.4f}"


def seconds(x: float) -> str:
    return f"{x:.2f} s"


def load(x: float) -> str:
    return f"{x:.1f}"


def cell_text(c: dict[str, Any]) -> str:
    """`value (lo–hi), k/n`, or the n/a label verbatim."""
    if c.get("na"):
        return c["na"]
    return f"{pct(c['value'])} {interval(c['ci'])}, {count(c['k'], c['n'])}"


def short_text(c: dict[str, Any]) -> str:
    """`value (lo–hi)`, or the n/a label: the README row's cell."""
    if c.get("na"):
        return c["na"]
    return f"{pct(c['value'])} {interval(c['ci'])}"


# ---------------------------------------------------------------------------------- the scoring


@contextlib.contextmanager
def folding_off() -> Iterator[None]:
    """reconcile with the look-alike table emptied, and put back whatever happens."""
    original = reconcile.CONFUSABLE
    reconcile.CONFUSABLE = str.maketrans({})
    try:
        yield
    finally:
        reconcile.CONFUSABLE = original


def canaries() -> None:
    """Refusal 11: prove the patch still changes what reconcile does, before trusting it."""
    on = reconcile.matches("INV-2026-0912", "INV-2026-09l2")
    with folding_off():
        off = reconcile.matches("INV-2026-0912", "INV-2026-09l2")
    fold_src = "CONFUSABLE" in inspect.getsource(reconcile.fold)
    matches_src = "fold(" in inspect.getsource(reconcile.matches)
    if on is not True or off is not False or not fold_src or not matches_src:
        raise refuse(
            f"folding canary failed: matches with folding on {on!r}, off {off!r}; "
            f"fold reads CONFUSABLE {fold_src}; matches calls fold( {matches_src}",
            "reconcile.py changed how it folds look-alikes; revise the spec before scoring folding off",
        )


def row_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    out = {name: 0 for name in COUNT_NAMES}
    for row in rows:
        out[row["outcome"]] += 1
        expected = row["expected_confidence"]
        if expected != "absent":
            out["declared"] += 1
        if expected in HARD:
            out["hard"] += 1
            if row.get("confidence") in HARD:
                out["hand_raised"] += 1
    return out


def bucket_cells(bucket: str, counts: dict[str, int]) -> dict[str, Any]:
    """The bucket's raw counts plus exactly its registered cells."""
    out: dict[str, Any] = {"counts": dict(counts)}
    for metric in CELLS[bucket]:
        formula = RULES["formulas"][metric]
        k = sum(counts[x] for x in formula["k"]) - sum(counts[x] for x in formula.get("k_minus", []))
        n = sum(counts[x] for x in formula["n"])
        out[metric] = cell(metric, k, n)
    return out


def recompute_metrics(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    """reconcile's four formulas over every row it returned, through compare's own _ratio."""
    c = {name: 0 for name in CLASSES}
    for row in rows:
        c[row["outcome"]] += 1
    declared = sum(1 for r in rows if r["expected_confidence"] != "absent")
    hard = sum(1 for r in rows if r["expected_confidence"] in HARD)
    raised = sum(1 for r in rows if r["expected_confidence"] in HARD and r.get("confidence") in HARD)
    return {
        "field_accuracy": _ratio(c["correct"], c["correct"] + c["wrong"] + c["hallucinated"]),
        "coverage": _ratio(declared - c["missed"], declared),
        "flag_precision": _ratio(
            c["correctly_flagged"], c["correctly_flagged"] + c["over_flagged"] + c["declined"]
        ),
        "flag_recall": _ratio(raised, hard),
    }


def score_seed(
    manifest: dict[str, Any],
    records: list[dict[str, Any]] | dict[str, Any],
    folding: bool = True,
    label: str = "",
) -> dict[str, Any]:
    """One reconcile.score() call on the full manifest, cut to scans and bucketed.

    Raises refusal 9 or 10 if compare's reading of the rows disagrees with score()'s own.
    """
    with contextlib.nullcontext() if folding else folding_off():
        result = reconcile.score(manifest, records)
    where = label or f"seed {manifest.get('seed')} folding {'on' if folding else 'off'}"

    rows = result["fields"]
    mine = recompute_metrics(rows)
    for metric, theirs in result["metrics"].items():
        if mine.get(metric) != theirs:
            raise refuse(
                f"equality check failed for {where}: {metric} recomputed {mine.get(metric)!r} "
                f"!= score() {theirs!r}",
                "reconcile.py's formulas no longer match compare_ocr.py's; revise the spec before scoring",
            )

    bucket_of = {
        e["document_id"]: str(e["bucket"]) for e in scan_key.scan_only(manifest) if e["document_id"]
    }
    kept = [r for r in rows if r["document_id"] in bucket_of]
    grouped: dict[str, list[dict[str, Any]]] = {b: [] for b in BUCKETS}
    for row in kept:
        grouped[bucket_of[row["document_id"]]].append(row)
    counts = {b: row_counts(grouped[b]) for b in BUCKETS}
    counts["overall"] = {name: sum(counts[b][name] for b in BUCKETS) for name in COUNT_NAMES}

    for case in BUCKETS:
        theirs = {k: v for k, v in result["mess_cases"][case].items() if k not in ("verdict", "detail")}
        ours = {name: counts[case][name] for name in CLASSES}
        if ours != theirs:
            raise refuse(
                f"per-case cross-check failed for {where}, case {case}: bucket {ours} != score() mess_cases {theirs}",
                "a scan's mess_cases tags disagree with its degradation.case; run check_ocr_compare.py "
                "--only manifests and escalate to ocr-corpus",
            )
    return {"counts": counts, "rows": kept, "bucket_of": bucket_of, "metrics": result["metrics"]}


def pool(per_seed: list[dict[str, dict[str, int]]]) -> dict[str, dict[str, int]]:
    return {
        b: {name: sum(s[b][name] for s in per_seed) for name in COUNT_NAMES} for b in ALL_BUCKETS
    }


def run_cells(pooled: dict[str, dict[str, int]]) -> dict[str, Any]:
    return {b: bucket_cells(b, pooled[b]) for b in ALL_BUCKETS}


# ------------------------------------------------------------------------- ranking and companions


def verdict(a: str, a_cell: dict[str, Any], b: str, b_cell: dict[str, Any]) -> str:
    """Strict non-overlap of the rounded intervals, or no verdict at all."""
    if is_na(a_cell) or is_na(b_cell):
        return RULES["ranking"]["either_na"]
    if a_cell["ci"][0] > b_cell["ci"][1]:
        return f"{a} better"
    if b_cell["ci"][0] > a_cell["ci"][1]:
        return f"{b} better"
    return RULES["ranking"]["otherwise"]


def companion_flags(
    verdict_text: str, a: str, a_cod: dict[str, Any], b: str, b_cod: dict[str, Any]
) -> tuple[bool, bool, str | None]:
    """(companion_contradicts, companion_separates, companion_separates_run). Never a verdict."""
    if is_na(a_cod) or is_na(b_cod):
        return False, False, None
    contradicts = (verdict_text == f"{a} better" and a_cod["ci"][1] < b_cod["ci"][0]) or (
        verdict_text == f"{b} better" and b_cod["ci"][1] < a_cod["ci"][0]
    )
    if verdict_text.startswith(RULES["ranking"]["otherwise"]):
        if a_cod["ci"][0] > b_cod["ci"][1]:
            return contradicts, True, a
        if b_cod["ci"][0] > a_cod["ci"][1]:
            return contradicts, True, b
    return contradicts, False, None


def ranking(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    on, off = results["folding_on"], results["folding_off"]
    rule = RULES["ranking"]
    headline, sensitivity, differs = [], [], []
    for a, b in rule["pairs"]:
        for bucket in rule["buckets"]:
            for metric in rule["metrics"]:
                ac, bc = on[a][bucket][metric], on[b][bucket][metric]
                v = verdict(a, ac, b, bc)
                cod_a, cod_b = on[a][bucket]["correct_of_declared"], on[b][bucket]["correct_of_declared"]
                contradicts, separates, sep_run = companion_flags(v, a, cod_a, b, cod_b)
                headline.append(
                    {
                        "bucket": bucket,
                        "metric": metric,
                        "a": a,
                        "b": b,
                        "a_ci": ac["ci"],
                        "b_ci": bc["ci"],
                        "verdict": v,
                        "companions": {
                            "correct_of_declared": {"a": cod_a, "b": cod_b},
                            "case1_over_flag_rate": {
                                "a": on[a]["1"]["over_flag_rate"],
                                "b": on[b]["1"]["over_flag_rate"],
                            },
                        },
                        "companion_contradicts": contradicts,
                        "companion_separates": separates,
                        "companion_separates_run": sep_run,
                    }
                )
                oa, ob = off[a][bucket][metric], off[b][bucket][metric]
                v_off = verdict(a, oa, b, ob)
                sensitivity.append(
                    {"bucket": bucket, "metric": metric, "a": a, "b": b,
                     "a_ci": oa["ci"], "b_ci": ob["ci"], "verdict": v_off}
                )
                if v_off != v:
                    differs.append(
                        {"bucket": bucket, "metric": metric, "a": a, "b": b,
                         "headline": v, "folding_off": v_off}
                    )
    return {"headline": headline, "sensitivity_folding_off": sensitivity, "differs_from_headline": differs}


# --------------------------------------------------------------------------- variance and spread


def agreement(
    one: dict[tuple, dict[str, Any]], two: dict[tuple, dict[str, Any]], bucket_of: dict[tuple, str]
) -> dict[str, Any]:
    out = {}
    for bucket in RULES["variance"]["agreement_buckets"]:
        keys = sorted(k for k in set(one) | set(two) if bucket == "overall" or bucket_of[k] == bucket)
        outcome = exact = 0
        for key in keys:
            r1, r2 = one.get(key), two.get(key)
            o1 = r1["outcome"] if r1 else "absent"
            o2 = r2["outcome"] if r2 else "absent"
            if o1 != o2:
                continue
            outcome += 1
            if r1 is None or r2 is None or r1.get("confidence") != r2.get("confidence"):
                continue
            v1, v2 = r1.get("produced"), r2.get("produced")
            if (v1 is None and v2 is None) or (
                v1 is not None and v2 is not None and reconcile.matches(v1, v2) and reconcile.matches(v2, v1)
            ):
                exact += 1
        out[bucket] = {
            "outcome": cell("agreement", outcome, len(keys)),
            "exact": cell("agreement", exact, len(keys)),
        }
    return out


def deltas(run1: dict[str, Any], run2: dict[str, Any]) -> dict[str, Any]:
    places = RULES["wilson"]["places"]
    out: dict[str, Any] = {}
    for bucket in ALL_BUCKETS:
        out[bucket] = {}
        for metric in CELLS[bucket]:
            c1, c2 = run1[bucket][metric], run2[bucket][metric]
            if c1["value"] is None or c2["value"] is None:
                out[bucket][metric] = {"delta": None, "inside_run1_ci": None, "na": NA["delta"]}
                continue
            inside = None if c1["ci"] is None else c1["ci"][0] <= c2["value"] <= c1["ci"][1]
            out[bucket][metric] = {
                "delta": round(c2["value"] - c1["value"], places),
                "inside_run1_ci": inside,
                "na": None,
            }
    return out


def variance(scored: dict[str, Any], results: dict[str, Any], seeds: list[int]) -> dict[str, Any]:
    out = {}
    for pipeline, (r1, r2) in RULES["variance"]["pairs"].items():
        one, two, bucket_of = {}, {}, {}
        for seed in seeds:
            for run, target in ((r1, one), (r2, two)):
                s = scored["folding_on"][run][seed]
                for row in s["rows"]:
                    key = (seed, row["document_id"], row["field"])
                    target[key] = row
                    bucket_of[key] = s["bucket_of"][row["document_id"]]
        out[pipeline] = {
            "runs": [r1, r2],
            "agreement": agreement(one, two, bucket_of),
            "deltas": {
                mode: deltas(results[mode][r1], results[mode][r2]) for mode in ("folding_on", "folding_off")
            },
        }
    return out


def per_seed_spread(scored: dict[str, Any], seeds: list[int]) -> dict[str, Any]:
    metrics = RULES["per_seed"]["metrics"]
    out: dict[str, Any] = {}
    for run in RUN_IDS:
        entry: dict[str, Any] = {}
        for seed in seeds:
            cells = bucket_cells("overall", scored["folding_on"][run][seed]["counts"]["overall"])
            entry[str(seed)] = {m: cells[m]["value"] for m in metrics}
        for name, pick in (("min", min), ("max", max)):
            entry[name] = {}
            for m in metrics:
                values = [entry[str(s)][m] for s in seeds if entry[str(s)][m] is not None]
                entry[name][m] = pick(values) if values else None
        out[run] = entry
    return out


# ------------------------------------------------------------------------------- run labelling


def parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _parsed(rows: list[dict[str, Any]]) -> list[tuple[datetime, dict[str, Any]]]:
    out = []
    for row in rows:
        when = parse_ts(row.get("ts"))
        if when is None:
            raise refuse(
                f"run labelling: {row.get('run_id')} test call ({row.get('source_file')}) has no parseable "
                f"ts: {row.get('ts')!r}",
                FIX_RUN_ORDER,
            )
        out.append((when, row))
    return out


def run_order(rows: list[dict[str, Any]], pipeline: str, fixture: bool) -> dict[str, Any]:
    """Refusal 17: every run 1 test call strictly before run 2's first. Rows are already seed-filtered."""
    one, two = f"{pipeline}-1", f"{pipeline}-2"
    r1 = [r for r in rows if r.get("purpose") == "test" and r.get("run_id") == one]
    r2 = [r for r in rows if r.get("purpose") == "test" and r.get("run_id") == two]
    keys = ("run1_first_ts", "run1_first_request_id", "run1_last_ts", "run1_last_request_id",
            "run2_first_ts", "run2_first_request_id")
    if not r1 or not r2:
        if fixture:
            return {"checked": False, **{k: None for k in keys}}
        missing = one if not r1 else two
        raise refuse(f"run labelling: {missing} has no purpose: test call for the scored seeds", FIX_RUN_ORDER)
    p1, p2 = _parsed(r1), _parsed(r2)
    first1 = min(p1, key=lambda x: x[0])
    last1 = max(p1, key=lambda x: x[0])
    first2 = min(p2, key=lambda x: x[0])
    if not last1[0] < first2[0]:
        raise refuse(
            f"run labelling: {one} last test call {last1[1]['ts']} is not before {two} first test call "
            f"{first2[1]['ts']}",
            FIX_RUN_ORDER,
        )
    return {
        "checked": True,
        "run1_first_ts": first1[1]["ts"],
        "run1_first_request_id": first1[1].get("request_id"),
        "run1_last_ts": last1[1]["ts"],
        "run1_last_request_id": last1[1].get("request_id"),
        "run2_first_ts": first2[1]["ts"],
        "run2_first_request_id": first2[1].get("request_id"),
    }


def earliest_test_row(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    tests = [r for r in rows if r.get("purpose") == "test"]
    if not tests:
        return None
    when, row = min(_parsed(tests), key=lambda x: x[0])
    return {"ts": row["ts"], "run_id": row.get("run_id"), "request_id": row.get("request_id")}


def validate_stamps(rows: list[dict[str, Any]], rules_sha: str, amendments: list[dict[str, Any]]) -> list[str]:
    """Refusal 14. Every paid test row attests the rules it ran under. Returns the distinct stamps."""
    allowed = {rules_sha} | {a.get("from") for a in amendments if a.get("to") == rules_sha}
    seen = set()
    for number, row in enumerate(rows, 1):
        if row.get("purpose") != "test":
            continue
        stamp = row.get("compare_rules_sha256")
        if stamp not in allowed:
            raise refuse(
                f"calls.jsonl row {number} ({row.get('run_id')}, {row.get('source_file')}) has "
                f"compare_rules_sha256 {stamp!r}, which is neither the current RULES sha256 {rules_sha} "
                "nor an AMENDMENTS 'from' whose 'to' is current",
                "the call ran under other rules; escalate to the orchestrator (a RULES change needs a spec "
                "revision and an AMENDMENTS entry)",
            )
        seen.add(stamp)
    return sorted(seen)


# ------------------------------------------------------------------------------- cost and time


def _r(x: float) -> float:
    return round(x, RULES["cost"]["rounding"])


def model_run_cost(
    ledger_rows: list[dict[str, Any]], pages: int, tess_cpu_s: float | None = None
) -> dict[str, Any]:
    components: dict[str, Any] = {"ledger_rows": len(ledger_rows)}
    if tess_cpu_s is not None:
        components["tesseract_cpu_s"] = _r(tess_cpu_s)
        components["tesseract_usd"] = _r(tess_cpu_s * USD_PER_VCPU_SECOND)
    if not ledger_rows:
        components["model_usd"] = None
        return {"usd": None, "na": RULES["cost"]["na"]["model"], "components": components,
                "estimate": False, "run": True}
    model_usd = sum(float(r.get("usd") or 0) for r in ledger_rows)
    components["model_usd"] = _r(model_usd)
    total = model_usd + (tess_cpu_s * USD_PER_VCPU_SECOND if tess_cpu_s is not None else 0.0)
    return {"usd": _r(total / pages * 1000), "na": None, "components": components,
            "estimate": False, "run": True}


def regex_cost(tess_cpu_s: float, regex_rows: list[dict[str, Any]], pages: int) -> dict[str, Any]:
    components: dict[str, Any] = {"tesseract_cpu_s": _r(tess_cpu_s), "timed_regex_rows": len(regex_rows)}
    if not regex_rows:
        components["regex_cpu_s"] = None
        return {"usd": None, "na": RULES["cost"]["na"]["regex"], "components": components,
                "regex_cpu_source": None, "estimate": False, "run": True}
    if all(isinstance(r.get("cpu_s"), (int, float)) for r in regex_rows):
        source, values = "cpu_s", [float(r["cpu_s"]) for r in regex_rows]
    else:
        source, values = "wall_s", [float(r["wall_s"]) for r in regex_rows]
    regex_cpu = sum(values) / len(values) * pages
    components["regex_cpu_s"] = _r(regex_cpu)
    usd = (tess_cpu_s + regex_cpu) * USD_PER_VCPU_SECOND / pages * 1000
    return {"usd": _r(usd), "na": None, "components": components, "regex_cpu_source": source,
            "estimate": False, "run": True}


def azure_estimates() -> dict[str, Any]:
    out = {}
    for name, key in (("azure-read-estimate", "azure_read"), ("azure-prebuilt-invoice-estimate", "azure_prebuilt")):
        price = PRICES[key]
        out[name] = {
            "usd": price["usd_per_1000_pages"],
            "na": None,
            "estimate": True,
            "run": False,
            "prices_key": key,
            "url": price["url"],
            "checked": price["checked"],
        }
    out["azure-read-estimate"]["tier"] = PRICES["azure_read"]["tier"]
    return out


def spend(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_purpose: dict[str, float] = {"test": 0.0, "tuning": 0.0, "smoke": 0.0}
    by_run: dict[str, float] = {}
    for row in rows:
        usd = float(row.get("usd") or 0)
        purpose = row.get("purpose") or "(none)"
        run = row.get("run_id") or "(none)"
        by_purpose[purpose] = by_purpose.get(purpose, 0.0) + usd
        by_run[run] = by_run.get(run, 0.0) + usd
    return {
        "by_purpose": {k: _r(v) for k, v in by_purpose.items()},
        "by_run": {k: _r(v) for k, v in by_run.items()},
        "total_usd": _r(sum(float(r.get("usd") or 0) for r in rows)),
        "calls": len(rows),
        "retried_attempts": sum(1 for r in rows if r.get("retried") is True),
    }


def median(values: list[float]) -> float:
    return statistics.median(values)


def p95(values: list[float]) -> float:
    """Nearest rank: the ceil(0.95 n)-th smallest, always an observed value."""
    ordered = sorted(values)
    rank = -(-95 * len(ordered) // 100)
    return ordered[rank - 1]


def stat(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"median": None, "p95": None, "n": 0, "na": NA["timing"]}
    places = RULES["time"]["rounding"]
    return {"median": round(median(values), places), "p95": round(p95(values), places),
            "n": len(values), "na": None}


def _seed_of(row: dict[str, Any]) -> int | None:
    try:
        return int(row.get("seed"))
    except (TypeError, ValueError):
        return None


def time_summary(timing: list[dict[str, Any]], seeds: list[int]) -> dict[str, Any]:
    rows = [r for r in timing if r.get("kind") == "row" and _seed_of(r) in seeds]
    retried = lambda r: r.get("retried") is True  # noqa: E731
    places = RULES["time"]["rounding"]

    def walls(stage: str, run_id: str | None = None, timed: bool = False) -> list[float]:
        return [
            float(r["wall_s"]) for r in rows
            if r.get("stage") == stage and not retried(r)
            and (run_id is None or r.get("run_id") == run_id)
            and (not timed or r.get("pass") == "timed")
        ]

    def by_page(stage: str, run_id: str | None = None, timed: bool = False) -> dict[tuple, list[dict]]:
        out: dict[tuple, list[dict]] = {}
        for r in rows:
            if r.get("stage") != stage:
                continue
            if run_id is not None and r.get("run_id") != run_id:
                continue
            if timed and r.get("pass") != "timed":
                continue
            out.setdefault((_seed_of(r), r.get("source_file")), []).append(r)
        return out

    tess_rows = [r for r in rows if r.get("stage") == "tesseract" and r.get("pass") == "timed" and not retried(r)]
    tess_pages = by_page("tesseract", timed=True)

    def paired(other: dict[tuple, list[dict]], key: str) -> tuple[list[float], int, int]:
        values, excluded, unpaired = [], 0, 0
        for page in sorted(set(tess_pages) | set(other), key=lambda p: (p[0] or 0, p[1] or "")):
            a, b = tess_pages.get(page, []), other.get(page, [])
            if any(retried(r) for r in a + b):
                excluded += 1
                continue
            if not a or not b:
                unpaired += 1
                continue
            parts = [r.get(key) for r in a + b]
            if any(not isinstance(x, (int, float)) for x in parts):
                unpaired += 1
                continue
            values.append(round(sum(float(x) for x in parts), places))
        return values, excluded, unpaired

    model_pages = by_page("ocr_model", run_id="ocr-model-1")
    regex_pages = by_page("ocr_regex", timed=True)
    model_wall, model_excl, model_unpaired = paired(model_pages, "wall_s")
    regex_wall, regex_excl, regex_unpaired = paired(regex_pages, "wall_s")
    regex_cpu, _, _ = paired(regex_pages, "cpu_s")

    load_out = {}
    threshold = RULES["time"]["load1_threshold"]
    for stage in STAGES:
        values = [float(r["load1"]) for r in rows
                  if r.get("stage") == stage and isinstance(r.get("load1"), (int, float))]
        if not values:
            load_out[stage] = {"min": None, "median": None, "max": None, "rows_at_or_below_3": 0,
                               "n": 0, "na": NA["timing"]}
        else:
            load_out[stage] = {"min": min(values), "median": round(median(values), places), "max": max(values),
                               "rows_at_or_below_3": sum(1 for v in values if v <= threshold),
                               "n": len(values), "na": None}

    gates = [r for r in timing if r.get("kind") == "gate"]
    if gates:
        g = gates[0]
        gate = {"load1_at_start": g.get("load1_at_start"), "met": g.get("met"), "waited_s": g.get("waited_s"),
                "na": None}
    else:
        gate = {"load1_at_start": None, "met": None, "waited_s": None, "na": NA["gate"]}

    return {
        "per_page": {
            "vision": {"wall_s": stat(walls("vision", "vision-1"))},
            "vision-2": {"wall_s": stat(walls("vision", "vision-2"))},
            "tesseract": {
                "cpu_s": stat([float(r["cpu_s"]) for r in tess_rows if isinstance(r.get("cpu_s"), (int, float))]),
                "wall_s": stat([float(r["wall_s"]) for r in tess_rows]),
            },
            "ocr-model": {"wall_s": stat(model_wall)},
            "ocr-regex": {"wall_s": stat(regex_wall), "cpu_s": stat(regex_cpu)},
        },
        "excluded_retried": {stage: sum(1 for r in rows if r.get("stage") == stage and retried(r))
                             for stage in STAGES},
        "excluded_pages": {"ocr-model": model_excl, "ocr-regex": regex_excl},
        "unpaired_pages": {"ocr-model": model_unpaired, "ocr-regex": regex_unpaired},
        "load1": load_out,
        "gate": gate,
    }


# ---------------------------------------------------------------------------------- the inputs


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _display(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return str(path)


def _inside_repo(path: Path) -> bool:
    try:
        Path(path).resolve().relative_to(REPO.resolve())
        return True
    except ValueError:
        return False


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise refuse(f"{_display(path)} line {number} is not JSON ({exc})", FIX_ESCALATE) from None
        if not isinstance(row, dict):
            raise refuse(f"{_display(path)} line {number} is not an object", FIX_ESCALATE)
        rows.append(row)
    return rows


def _required(root: Path, name: str) -> Path:
    path = root / name
    if not path.is_file():
        raise refuse(f"{name} is missing under {_display(root)}", FIX_ESCALATE)
    return path


def default_seeds(corpus_root: Path, fixture: bool) -> list[int]:
    index = corpus_root / scan_key.INDEX_NAME
    try:
        return scan_key.read_index(index)["seeds"]
    except (OSError, ValueError):
        if fixture:
            raise refuse(f"fixture mode needs --seed (no readable {_display(index)})",
                         "pass --seed <s> for each fixture seed") from None
        scan_key.load_test_manifests(corpus_root, require_committed=True)
        raise refuse(f"no seeds in {_display(index)}", FIX_ESCALATE) from None


def check_seeds(seeds: list[int], fixture: bool) -> None:
    """Refusal 2, before any manifest is read."""
    for seed in seeds:
        if seed == OPENED_SEED:
            raise refuse(
                f"seed {seed} has already been opened, so it is never scored, in either mode",
                "score the test seeds listed in corpus-ocr/MANIFESTS.sha256",
            )
        if seed in FIXTURE_SEEDS and not fixture:
            raise refuse(
                f"seed {seed} is a fixture seed, never the comparison",
                "pass --allow-fixture-seeds with --out outside scorecard/ocr-compare/report.json",
            )


def load_manifests(corpus_root: Path, seeds: list[int], fixture: bool) -> tuple[dict[int, dict], dict[str, Any]]:
    """Refusal 1 (test mode) or the fixture loading rule. Returns the manifests and their provenance."""
    if fixture:
        manifests = {}
        for seed in seeds:
            path = corpus_root / str(seed) / "manifest.json"
            if not path.is_file():
                raise refuse(f"no manifest at {_display(path)}", "build the fixture tree first")
            manifest = json.loads(path.read_text())
            if manifest.get("seed") != seed:
                raise refuse(f"{_display(path)} has seed {manifest.get('seed')!r}, not its directory {seed}",
                             "a fixture manifest must sit in the directory named after its seed")
            manifests[seed] = manifest
        combined = hashlib.sha256()
        for seed in seeds:
            combined.update((corpus_root / str(seed) / "manifest.json").read_bytes())
        provenance = {
            "combined_sha256": combined.hexdigest(),
            "per_seed": {str(s): _sha256_file(corpus_root / str(s) / "manifest.json") for s in seeds},
            "bizdata_sha": None,
            "verified": False,
        }
        return manifests, provenance

    loaded = scan_key.load_test_manifests(corpus_root, require_committed=True)
    for seed in seeds:
        if seed not in loaded:
            raise refuse(f"seed {seed} is not in {_display(corpus_root / scan_key.INDEX_NAME)}",
                         "score only the seeds the manifest hash commit lists")
    index = scan_key.read_index(corpus_root / scan_key.INDEX_NAME)
    provenance = {
        "combined_sha256": index["combined"],
        "per_seed": {str(s): index["files"].get(f"{s}/manifest.json") for s in seeds},
        "bizdata_sha": index.get("bizdata"),
        "verified": True,
    }
    return {s: loaded[s] for s in seeds}, provenance


def load_records(path: Path, label: str) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    if isinstance(data, dict) and isinstance(data.get("documents"), list):
        return data["documents"]
    if isinstance(data, list):
        return data
    raise refuse(f"{label} is neither a list of records nor {{\"documents\": [...]}}", FIX_ESCALATE)


def read_inputs(
    root: Path,
    corpus_root: Path,
    seeds: list[int],
    manifests: dict[int, dict],
    fixture: bool,
) -> dict[str, Any]:
    """Refusals 3 to 8 and 12 to 14, in that order. Nothing is scored until all of them pass."""
    # (3) every run id has a file for every seed
    run_paths = {}
    for run_id in RUN_IDS:
        for seed in seeds:
            path = root / "runs" / run_id / f"{seed}.json"
            if not path.is_file():
                raise refuse(f"runs/{run_id}/{seed}.json is missing under {_display(root)}",
                             "every run id needs a file for every scored seed; " + FIX_ESCALATE)
            run_paths[(run_id, seed)] = path

    # (4) every record passes the extraction contract
    validator = DocMessValidator(json.loads(EXTRACTION_SCHEMA.read_text()))
    records = {}
    for (run_id, seed), path in run_paths.items():
        label = f"runs/{run_id}/{seed}.json"
        found = load_records(path, label)
        for index, record in enumerate(found):
            errors = sorted(validator.iter_errors(record), key=lambda e: list(e.absolute_path))
            if errors:
                raise refuse(f"{label} record {index} fails DocMessValidator: {describe(errors[0], index)}",
                             FIX_ESCALATE)
        records[(run_id, seed)] = found

    # the pixel reference: scan-pixels.sha256 (verified through MANIFESTS.sha256 in test mode)
    thresholds_path = root / "thresholds.json"
    thresholds_pages: dict[str, str] = {}
    if fixture and thresholds_path.is_file():
        thresholds_pages = json.loads(thresholds_path.read_text()).get("pages", {}) or {}
    reference: dict[tuple[int, str], str] = {}
    scans: dict[int, list[dict[str, Any]]] = {}
    for seed in seeds:
        ref_path = corpus_root / str(seed) / scan_key.PIXELS_NAME
        if not ref_path.is_file():
            raise refuse(f"{_display(ref_path)} is missing", "the pixel reference comes from ocr-corpus")
        lines = scan_key.read_pixel_hashes(ref_path)
        scans[seed] = scan_key.scan_only(manifests[seed])
        for entry in scans[seed]:
            key = f"{entry['source_file']}#1"
            if key not in lines:
                raise refuse(f"{_display(ref_path)} has no line for {key}", "the pixel reference comes from ocr-corpus")
            reference[(seed, entry["source_file"])] = lines[key]

    def pixel_problem(seed: int, source_file: str, actual: Any) -> str | None:
        recorded = reference[(seed, source_file)]
        if actual != recorded:
            return f"{_display(corpus_root / str(seed) / scan_key.PIXELS_NAME)} {recorded}"
        extra = thresholds_pages.get(f"{seed}/{source_file}#1")
        if extra is not None and actual != extra:
            return f"{_display(thresholds_path)} pages[{seed}/{source_file}#1] {extra}"
        return None

    # (5) (6) (8) the Tesseract output of every scanned page
    ocr = {}
    ocr_lines = []
    for seed in seeds:
        for entry in scans[seed]:
            stem = Path(entry["source_file"]).stem
            rel = f"ocr/{seed}/{stem}.json"
            path = root / rel
            if not path.is_file():
                raise refuse(f"{rel} is missing under {_display(root)} (scanned page {entry['source_file']})",
                             FIX_ESCALATE)
            data = json.loads(path.read_text())
            problem = pixel_problem(seed, entry["source_file"], data.get("page_sha256"))
            if problem:
                raise refuse(f"{rel} page_sha256 {data.get('page_sha256')} != {problem}",
                             "the OCR output was not made from the hashed pixels; " + FIX_ESCALATE)
            if not isinstance(data.get("cpu_s"), (int, float)):
                raise refuse(f"{rel} has no numeric cpu_s", FIX_ESCALATE)
            ocr[(seed, entry["source_file"])] = data
            ocr_lines.append(f"{_sha256_file(path)}  {rel}")
    image_ids = sorted({str(d.get("image_id")) for d in ocr.values()})
    if len(image_ids) != 1:
        raise refuse(f"the scored ocr/ files carry {len(image_ids)} image_id values: {image_ids}",
                     "every page must come from one Tesseract image; " + FIX_ESCALATE)
    versions = sorted({str(d.get("tesseract_version")) for d in ocr.values()})

    # the ledger and its price list
    calls_path = _required(root, "calls.jsonl")
    pricing_path = _required(root, "pricing.json")
    timing_path = _required(root, "timing.jsonl")
    calls = _read_jsonl(calls_path)
    pricing = json.loads(pricing_path.read_text())
    per_mtok = pricing.get("per_mtok") or {}

    # (12) every row's usd recomputes from its tokens
    for number, row in enumerate(calls, 1):
        try:
            recomputed = (
                (row.get("input_tokens") or 0) * per_mtok["input"]
                + (row.get("cache_creation_input_tokens") or 0) * per_mtok["cache_write_5m"]
                + (row.get("cache_read_input_tokens") or 0) * per_mtok["cache_read"]
                + (row.get("output_tokens") or 0) * per_mtok["output"]
            ) / 1e6
        except (KeyError, TypeError) as exc:
            raise refuse(f"pricing.json per_mtok cannot price calls.jsonl row {number}: {exc}", FIX_ESCALATE) from None
        logged = row.get("usd")
        if not isinstance(logged, (int, float)) or abs(float(logged) - recomputed) > 0.000001:
            raise refuse(
                f"calls.jsonl row {number} ({row.get('run_id')}, {row.get('source_file')}) usd {logged!r} != "
                f"{recomputed:.6f} recomputed from its tokens and pricing.json",
                FIX_ESCALATE,
            )

    scored_rows = [r for r in calls if _seed_of(r) in seeds]
    test_rows = [r for r in scored_rows if r.get("purpose") == "test"]

    # (7) every paid test row was made from the hashed pixels
    for number, row in enumerate(calls, 1):
        if row.get("purpose") != "test" or _seed_of(row) not in seeds:
            continue
        key = (_seed_of(row), row.get("source_file"))
        if key not in reference:
            raise refuse(f"calls.jsonl row {number} names {row.get('source_file')}, not a scanned page of seed "
                         f"{key[0]}", FIX_ESCALATE)
        problem = pixel_problem(key[0], key[1], row.get("page_sha256"))
        if problem:
            raise refuse(f"calls.jsonl row {number} ({row.get('run_id')}) page_sha256 {row.get('page_sha256')} "
                         f"!= {problem}", "the call was not made on the hashed pixels; " + FIX_ESCALATE)

    # (13) timing stage names
    timing = _read_jsonl(timing_path)
    for number, row in enumerate(timing, 1):
        if row.get("kind") == "row" and row.get("stage") not in STAGES:
            raise refuse(f"timing.jsonl row {number} has stage {row.get('stage')!r}, not one of {STAGES}",
                         FIX_ESCALATE)

    # (14) the stamp, test mode only
    if fixture:
        stamps = sorted({r.get("compare_rules_sha256") for r in calls
                         if r.get("purpose") == "test" and r.get("compare_rules_sha256")})
    else:
        stamps = validate_stamps(calls, rules_sha256(), AMENDMENTS)

    return {
        "records": records,
        "run_paths": run_paths,
        "scans": scans,
        "ocr": ocr,
        "ocr_listing": sorted(ocr_lines),
        "image_id": image_ids[0],
        "tesseract_version": versions[0] if len(versions) == 1 else versions,
        "calls": calls,
        "scored_rows": scored_rows,
        "test_rows": test_rows,
        "pricing": pricing,
        "timing": timing,
        "stamps": stamps,
        "paths": {
            "calls": calls_path,
            "timing": timing_path,
            "pricing": pricing_path,
            "thresholds": thresholds_path if thresholds_path.is_file() else None,
        },
    }


# ------------------------------------------------------------------------------- the report


def pages_block(manifests: dict[int, dict], seeds: list[int]) -> dict[str, Any]:
    by_case = {b: {"pages": 0, "documents_with_fields": 0, "declared": 0, "hard": 0} for b in BUCKETS}
    for seed in seeds:
        for entry in scan_key.scan_only(manifests[seed]):
            b = by_case[str(entry["bucket"])]
            b["pages"] += 1
            if entry["fields"]:
                b["documents_with_fields"] += 1
            b["declared"] += len(entry["fields"])
            b["hard"] += sum(1 for f in entry["fields"].values() if f.get("expected_confidence") in HARD)
    return {"total": sum(b["pages"] for b in by_case.values()), "by_case": by_case}


def build_report(
    root: Path,
    corpus_root: Path,
    seeds: list[int],
    manifests: dict[int, dict],
    provenance: dict[str, Any],
    inputs: dict[str, Any],
    order: dict[str, Any],
    fixture: bool,
) -> dict[str, Any]:
    canaries()
    scored: dict[str, dict[str, dict[int, Any]]] = {"folding_on": {}, "folding_off": {}}
    for mode in scored:
        for run in RUN_IDS:
            scored[mode][run] = {
                seed: score_seed(manifests[seed], inputs["records"][(run, seed)], folding=mode == "folding_on",
                                 label=f"{run} seed {seed} {mode.replace('_', ' ')}")
                for seed in seeds
            }
    results = {
        mode: {run: run_cells(pool([scored[mode][run][s]["counts"] for s in seeds])) for run in RUN_IDS}
        for mode in scored
    }
    checked = len(RUN_IDS) * len(seeds) * 2

    pages = pages_block(manifests, seeds)
    total_pages = pages["total"]
    tess_cpu = sum(float(d["cpu_s"]) for d in inputs["ocr"].values())

    def ledger(run_id: str) -> list[dict[str, Any]]:
        return [r for r in inputs["test_rows"] if r.get("run_id") == run_id]

    regex_rows = [r for r in inputs["timing"] if r.get("kind") == "row" and r.get("stage") == "ocr_regex"
                  and r.get("pass") == "timed" and _seed_of(r) in seeds]
    per_1000 = {
        "vision-1": model_run_cost(ledger("vision-1"), total_pages),
        "vision-2": model_run_cost(ledger("vision-2"), total_pages),
        "ocr-model-1": model_run_cost(ledger("ocr-model-1"), total_pages, tess_cpu_s=tess_cpu),
        "ocr-model-2": model_run_cost(ledger("ocr-model-2"), total_pages, tess_cpu_s=tess_cpu),
        "ocr-regex-1": regex_cost(tess_cpu, regex_rows, total_pages),
        **azure_estimates(),
    }
    anthropic = {k: inputs["pricing"].get(k) for k in ("model", "per_mtok", "url", "checked")}
    prices = {
        "anthropic": anthropic,
        "ec2_c7g_large_us_east_1": {**PRICES["ec2_c7g_large_us_east_1"], "usd_per_vcpu_second": USD_PER_VCPU_SECOND},
        "azure_read": dict(PRICES["azure_read"]),
        "azure_prebuilt": dict(PRICES["azure_prebuilt"]),
        "checked": PRICES["checked"],
        "prices_superseded": list(PRICES["prices_superseded"]),
    }

    requested = sorted({str(r.get("model_requested")) for r in inputs["test_rows"] if r.get("model_requested")})
    returned = sorted({str(r.get("model_returned")) for r in inputs["test_rows"] if r.get("model_returned")})
    paths = inputs["paths"]
    report_inputs = {
        "manifests": provenance,
        "pixel_reference": (
            "scan-pixels.sha256 via MANIFESTS.sha256" if not fixture
            else "scan-pixels.sha256 (fixture)" + (" and thresholds.json pages" if paths["thresholds"] else "")
        ),
        "runs": {run: {str(s): _sha256_file(inputs["run_paths"][(run, s)]) for s in seeds} for run in RUN_IDS},
        "ocr_files": len(inputs["ocr"]),
        "ocr_listing_sha256": hashlib.sha256(("\n".join(inputs["ocr_listing"]) + "\n").encode()).hexdigest(),
        "image_id": inputs["image_id"],
        "tesseract_version": inputs["tesseract_version"],
        "calls_jsonl_sha256": _sha256_file(paths["calls"]),
        "timing_jsonl_sha256": _sha256_file(paths["timing"]),
        "pricing_json_sha256": _sha256_file(paths["pricing"]),
        "thresholds_json_sha256": _sha256_file(paths["thresholds"]) if paths["thresholds"] else None,
        "reconcile_py_sha256": _sha256_file(REPO / "scripts" / "reconcile.py"),
        "compare_ocr_py_sha256": _sha256_file(Path(__file__).resolve()),
        "model_requested": requested[0] if len(requested) == 1 else (requested or None),
        "models_returned": returned,
    }

    return {
        "schema": SCHEMA_ID,
        "set": "fixture" if fixture else "test",
        "seeds": list(seeds),
        "rules": RULES,
        "rules_sha256": rules_sha256(),
        "amendments": AMENDMENTS,
        "ledger_rules_sha256": inputs["stamps"],
        "pre_registration": {"earliest_test_row": earliest_test_row(inputs["test_rows"])},
        "run_order": order,
        "inputs": report_inputs,
        "pages": pages,
        "equality": {"checked": checked, "all_equal": True, "per_case_checked": checked * len(BUCKETS),
                     "per_case_equal": True},
        "results": results,
        "ranking": ranking(results),
        "variance": variance(scored, results, seeds),
        "per_seed": per_seed_spread(scored, seeds),
        "cost": {"pages": total_pages, "prices": prices, "per_1000_pages": per_1000,
                 "spend": spend(inputs["calls"])},
        "time": time_summary(inputs["timing"], seeds),
        "disclosures": RULES["disclosures"],
    }


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    try:
        with handle:
            handle.write(text)
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise


# -------------------------------------------------------------------------------------- drafts

METRIC_WORDS = {
    "field_accuracy": "field accuracy",
    "coverage": "coverage",
    "flag_precision": "flag precision",
    "flag_recall": "flag recall",
    "over_flag_rate": "over-flag rate",
    "correct_of_declared": "correct of declared",
}
REQUEST_ID_SENTENCE = (
    "The `ts` is written on this machine, so it is not off-machine evidence of when a call happened; the "
    "Anthropic `request_id` is."
)


def seed_phrase(report: dict[str, Any]) -> str:
    n = len(report["seeds"])
    return f"{n} {report['set']} seed" + ("s" if n != 1 else "")


def bucket_words(bucket: str) -> str:
    return "Overall" if bucket == "overall" else f"Case {bucket}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def headline_line(entry: dict[str, Any]) -> str:
    phrases = RULES["companions"]["phrases"]
    words = entry["verdict"]
    if entry["companion_contradicts"]:
        words += ", " + phrases["contradicts"]
    if entry["companion_separates"]:
        words += ", " + phrases["separates"].format(run=entry["companion_separates_run"])
    cod, over = entry["companions"]["correct_of_declared"], entry["companions"]["case1_over_flag_rate"]
    a, b = entry["a"], entry["b"]
    return (
        f"- {bucket_words(entry['bucket'])}, {METRIC_WORDS[entry['metric']]}, {a} vs {b}: {words}. "
        f"Correct of declared: {a} {cell_text(cod['a'])}; {b} {cell_text(cod['b'])}. "
        f"Case 1 over-flag rate: {a} {cell_text(over['a'])}; {b} {cell_text(over['b'])}."
    )


def cases_sentence(report: dict[str, Any]) -> str:
    sizes = [report["pages"]["by_case"][c]["pages"] for c in ("2", "7", "8")]
    if len(set(sizes)) == 1:
        size = f"{sizes[0]} page{'s' if sizes[0] != 1 else ''} each"
    else:
        size = f"{sizes[0]}, {sizes[1]} and {sizes[2]} pages"
    return f"Cases 2, 7 and 8 rest on {size}, have wide intervals and are not ranked."


def render_report_md(report: dict[str, Any]) -> str:
    """report.md from report.json alone, every number through the registered formats."""
    L: list[str] = []
    results = report["results"]
    on, off = results["folding_on"], results["folding_off"]
    seeds_text = ", ".join(str(s) for s in report["seeds"])
    L += [
        "# OCR comparison: vision against OCR on scanned pages",
        "",
        f"Scans only, {seed_phrase(report)} ({seeds_text}), {report['pages']['total']} scanned pages. "
        f"Rendered from `report.json` (`{report['schema']}`, set `{report['set']}`) by "
        "`scripts/compare_ocr.py`; every figure below comes from that file. Intervals are Wilson 95%.",
        "",
        "## Headline",
        "",
        "Run 1, folding on, case 1 and overall, field accuracy and coverage. A pipeline is called better only "
        "when its interval lies strictly above the other's. Each line also carries both runs' correct of "
        "declared (the verdict's bucket) and case 1 over-flag rate. Neither is ranked; both are there so that "
        "answering \"unreadable\" cannot pass as accuracy.",
        "",
    ]
    L += [headline_line(e) for e in report["ranking"]["headline"]]
    differs = report["ranking"]["differs_from_headline"]
    L += [
        "",
        "With folding off, "
        + ("no verdict changes." if not differs else "these verdicts change: " + "; ".join(
            f"{bucket_words(d['bucket'])} {METRIC_WORDS[d['metric']]} {d['a']} vs {d['b']}: "
            f"{d['headline']} becomes {d['folding_off']}" for d in differs) + "."),
        "",
        "## By defect case",
        "",
        "Folding on is primary; folding off scores the same output without the look-alike mapping.",
        "",
    ]
    for run in RUN_IDS:
        rows = [
            [f"`{bucket}`", f"`{metric}`", cell_text(on[run][bucket][metric]), cell_text(off[run][bucket][metric])]
            for bucket in ALL_BUCKETS for metric in CELLS[bucket]
        ]
        L += [f"### `{run}`", ""] + _table(["Bucket", "Metric", "Folding on", "Folding off"], rows) + [""]
    L += [cases_sentence(report), ""]

    L += ["## Flagging", ""]
    flag_cells = [("7", "flag_recall"), ("8", "flag_recall"), ("overall", "flag_recall"),
                  ("overall", "flag_precision"), ("1", "over_flag_rate"), ("2", "over_flag_rate")]
    rows = [[f"`{run}`", f"`{b}`", f"`{m}`", cell_text(on[run][b][m]), cell_text(off[run][b][m])]
            for run in RUN_IDS for b, m in flag_cells]
    L += _table(["Run", "Bucket", "Metric", "Folding on", "Folding off"], rows) + [""]

    L += ["## Run-to-run variance", "",
          "Folding on, over the union of the two runs' field rows on scanned documents. Outcome agreement is the "
          "same outcome class; exact agreement also needs the same confidence and matching values.", ""]
    rows = []
    for pipeline, v in report["variance"].items():
        for bucket, a in v["agreement"].items():
            rows.append([f"`{pipeline}`", f"`{bucket}`", cell_text(a["outcome"]), cell_text(a["exact"])])
    L += _table(["Pipeline", "Bucket", "Outcome agreement", "Exact agreement"], rows) + [""]

    def delta_text(d: dict[str, Any]) -> tuple[str, str]:
        if d["delta"] is None:
            return d["na"], d["na"]
        inside = "n/a (no interval)" if d["inside_run1_ci"] is None else ("yes" if d["inside_run1_ci"] else "no")
        return delta(d["delta"]), inside

    rows = []
    for pipeline, v in report["variance"].items():
        for bucket in ALL_BUCKETS:
            for metric in CELLS[bucket]:
                d_on, in_on = delta_text(v["deltas"]["folding_on"][bucket][metric])
                d_off, in_off = delta_text(v["deltas"]["folding_off"][bucket][metric])
                rows.append([f"`{pipeline}`", f"`{bucket}`", f"`{metric}`", d_on, in_on, d_off, in_off])
    L += ["The second run minus the first, per promised cell:", ""]
    L += _table(["Pipeline", "Bucket", "Metric", "Delta, folding on", "Inside the first run's interval",
                 "Delta, folding off", "Inside the first run's interval, folding off"], rows) + [""]

    L += ["Per-seed spread, overall and folding on, descriptive only (no interval, no verdict):", ""]
    rows = []
    for run, spread in report["per_seed"].items():
        for metric in RULES["per_seed"]["metrics"]:
            lo, hi = spread["min"][metric], spread["max"][metric]
            rows.append([f"`{run}`", f"`{metric}`",
                         pct(lo) if lo is not None else NA[metric], pct(hi) if hi is not None else NA[metric]])
    L += _table(["Run", "Metric", "Lowest seed", "Highest seed"], rows) + [""]

    cost = report["cost"]
    per = cost["per_1000_pages"]

    def usd_text(entry: dict[str, Any]) -> str:
        return entry["na"] if entry.get("na") else money(entry["usd"])

    L += ["## Cost per 1,000 pages", "",
          f"One denominator for every pipeline: the {cost['pages']} scanned pages of the scored seeds. Run 1 is "
          "the headline; run 2 is beside it, never averaged.", ""]
    rows = [
        [f"`vision-1`", usd_text(per["vision-1"]), usd_text(per["vision-2"]), "logged usd of every test call"],
        [f"`ocr-model-1`", usd_text(per["ocr-model-1"]), usd_text(per["ocr-model-2"]),
         "Tesseract CPU plus the logged usd of every test call"],
        [f"`ocr-regex-1`", usd_text(per["ocr-regex-1"]), "", "Tesseract CPU plus regex CPU "
         f"(`{per['ocr-regex-1'].get('regex_cpu_source') or 'none'}`)"],
        [f"`azure-read-estimate`", usd_text(per["azure-read-estimate"]), "", "estimate, not run"],
        [f"`azure-prebuilt-invoice-estimate`", usd_text(per["azure-prebuilt-invoice-estimate"]), "",
         "estimate, not run"],
    ]
    L += _table(["Pipeline", "Per thousand pages", "Second run", "Basis"], rows) + [""]
    ec2 = cost["prices"]["ec2_c7g_large_us_east_1"]
    tess_cpu = report["time"]["per_page"]["tesseract"]["cpu_s"]
    L += [
        f"- CPU is priced as `{ec2['instance']}` {ec2['region']} {ec2['os']} {ec2['term']} vCPU-seconds: "
        f"{money(ec2['usd_per_hour'])} per hour over {ec2['vcpu']} vCPU, {ec2['usd_per_vcpu_second']} per "
        f"vCPU-second, checked {ec2['checked']} ({ec2['url']}).",
        f"- Azure Read is the {cost['prices']['azure_read']['tier']} tier and prebuilt invoice the "
        f"\"{cost['prices']['azure_prebuilt']['meter']}\" meter, both checked "
        f"{cost['prices']['azure_read']['checked']} ({cost['prices']['azure_read']['url']}). "
        "Neither was run.",
        f"- The model is priced from `pricing.json` ({cost['prices']['anthropic'].get('url')}, checked "
        f"{cost['prices']['anthropic'].get('checked')}).",
        "- Timed Tesseract CPU per page, median: "
        + (seconds(tess_cpu["median"]) if tess_cpu["na"] is None else tess_cpu["na"]) + ".",
    ]
    if cost["prices"]["prices_superseded"]:
        L.append(f"- Superseded prices: {json.dumps(cost['prices']['prices_superseded'], sort_keys=True)}.")
    L.append("")

    t = report["time"]

    def stat_cells(s: dict[str, Any]) -> list[str]:
        if s["na"]:
            return [s["na"], s["na"], count(s["n"], report["pages"]["total"])]
        return [seconds(s["median"]), seconds(s["p95"]), count(s["n"], report["pages"]["total"])]

    pp = t["per_page"]
    rows = [
        ["`vision-1`", "wall", *stat_cells(pp["vision"]["wall_s"])],
        ["`vision-2`", "wall", *stat_cells(pp["vision-2"]["wall_s"])],
        ["`tesseract`", "CPU", *stat_cells(pp["tesseract"]["cpu_s"])],
        ["`tesseract`", "wall", *stat_cells(pp["tesseract"]["wall_s"])],
        ["`ocr-model-1`", "wall, Tesseract plus model", *stat_cells(pp["ocr-model"]["wall_s"])],
        ["`ocr-regex-1`", "wall, Tesseract plus regex", *stat_cells(pp["ocr-regex"]["wall_s"])],
        ["`ocr-regex-1`", "CPU, Tesseract plus regex", *stat_cells(pp["ocr-regex"]["cpu_s"])],
    ]
    L += ["## Time per page and machine load", "",
          "Sequential on the shared M2; vision includes the network. Retried rows are excluded, and so are the "
          "pages they touch from the paired figures.", ""]
    L += _table(["Stage", "Measure", "Median", "`p95`", "Pages measured"], rows) + [""]
    L += [
        "- Retried rows excluded: " + ", ".join(f"`{k}` {v}" for k, v in t["excluded_retried"].items()) + ".",
        "- Pages excluded from paired figures: " + ", ".join(f"`{k}` {v}" for k, v in t["excluded_pages"].items())
        + "; unpaired: " + ", ".join(f"`{k}` {v}" for k, v in t["unpaired_pages"].items()) + ".",
        "",
    ]
    rows = []
    for stage, s in t["load1"].items():
        if s["na"]:
            rows.append([f"`{stage}`", s["na"], s["na"], s["na"], count(s["rows_at_or_below_3"], s["n"])])
        else:
            rows.append([f"`{stage}`", load(s["min"]), load(s["median"]), load(s["max"]),
                         count(s["rows_at_or_below_3"], s["n"])])
    L += _table(["Stage", "Lowest `load1`", "Median `load1`", "Highest `load1`", "Rows at or below the threshold"],
                rows) + [""]
    g = t["gate"]
    L += [
        f"The threshold is a one-minute load average of {RULES['time']['load1_threshold']}. "
        + (g["na"] if g["na"] else
           f"The timed pass's gate: load {load(g['load1_at_start'])} at start, met {g['met']}, "
           f"waited {seconds(g['waited_s'])}."),
        "",
    ]

    sp = cost["spend"]
    L += ["## Spend", "", "Every call in `calls.jsonl`, including tuning, smoke and retried attempts.", ""]
    L += _table(["Purpose", "USD"], [[f"`{k}`", money(v)] for k, v in sp["by_purpose"].items()]) + [""]
    L += _table(["Run", "USD"], [[f"`{k}`", money(v)] for k, v in sp["by_run"].items()]) + [""]
    L += [f"Total {money(sp['total_usd'])} over {sp['calls']} calls, {sp['retried_attempts']} of them retried "
          "attempts. Tuning and smoke calls are in no per-1,000-pages figure.", ""]

    pre = report["pre_registration"]["earliest_test_row"]
    L += ["## Pre-registration", "",
          f"- `rules_sha256`: `{report['rules_sha256']}`",
          f"- `ledger_rules_sha256`: " + (", ".join(f"`{x}`" for x in report["ledger_rules_sha256"]) or "none"),
          f"- Amendments: {len(report['amendments'])}"]
    if pre is None:
        L.append(f"- Earliest `purpose: test` call: {NA['earliest_test_row']}")
    else:
        L.append(f"- Earliest `purpose: test` call: `{pre['ts']}`, `{pre['run_id']}`, request_id "
                 f"`{pre['request_id']}`")
    for pipeline, o in report["run_order"].items():
        if not o["checked"]:
            L.append(f"- Run order, `{pipeline}`: not checked ({NA['earliest_test_row']} for one of its runs)")
        else:
            L.append(f"- Run order, `{pipeline}`: run 1 from `{o['run1_first_ts']}` (`{o['run1_first_request_id']}`) "
                     f"to `{o['run1_last_ts']}` (`{o['run1_last_request_id']}`), before run 2's first call "
                     f"`{o['run2_first_ts']}` (`{o['run2_first_request_id']}`)")
    L += ["", REQUEST_ID_SENTENCE, ""]

    L += ["## Disclosures", ""] + [f"- {d}" for d in report["disclosures"]] + [""]

    inp = report["inputs"]
    man = inp["manifests"]
    L += ["## Inputs and hashes", "",
          f"- Manifests: combined sha256 `{man['combined_sha256']}`, verified {man['verified']}, BizData "
          f"`{man['bizdata_sha']}`",
          *[f"- Manifest `{s}`: `{h}`" for s, h in man["per_seed"].items()],
          f"- Pixel reference: {inp['pixel_reference']}",
          f"- Tesseract output: {inp['ocr_files']} files, listing sha256 `{inp['ocr_listing_sha256']}`, image "
          f"`{inp['image_id']}`, version `{inp['tesseract_version']}`",
          f"- `calls.jsonl` `{inp['calls_jsonl_sha256']}`; `timing.jsonl` `{inp['timing_jsonl_sha256']}`; "
          f"`pricing.json` `{inp['pricing_json_sha256']}`; `thresholds.json` `{inp['thresholds_json_sha256']}`",
          f"- `reconcile.py` `{inp['reconcile_py_sha256']}`; `compare_ocr.py` `{inp['compare_ocr_py_sha256']}`",
          f"- Model requested `{inp['model_requested']}`, returned "
          + (", ".join(f"`{m}`" for m in inp["models_returned"]) or "none"),
          *[f"- Run `{run}` seed `{s}`: `{h}`" for run, by in inp["runs"].items() for s, h in by.items()],
          ""]
    return "\n".join(L)


README_HEADER = "| Run | Field accuracy | Coverage | Flag precision | Flag recall |"


def render_readme_row(report: dict[str, Any]) -> str:
    """A separate table for directly under the README's scorecard, never rows appended to it."""
    on = report["results"]["folding_on"]
    runs = ("vision-1", "ocr-model-1", "ocr-regex-1")
    case1 = "; ".join(f"`{r}` {short_text(on[r]['1']['correct_of_declared'])}" for r in runs)
    lines = [
        f"OCR comparison on scans only, {seed_phrase(report)}, folding on, overall, with Wilson 95% intervals. "
        f"Case 1 correct of declared, which these columns do not charge for abstaining: {case1}.",
        "",
        README_HEADER,
        "|---|---|---|---|---|",
    ]
    for run in runs:
        o = on[run]["overall"]
        lines.append(
            f"| `{run}` | {short_text(o['field_accuracy'])} | {short_text(o['coverage'])} | "
            f"{short_text(o['flag_precision'])} | {short_text(o['flag_recall'])} |"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------- entry point


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=OCR_COMPARE,
                    help="Holds runs/, ocr/, calls.jsonl, timing.jsonl, pricing.json, optionally thresholds.json.")
    ap.add_argument("--corpus-root", type=Path, default=DEFAULT_CORPUS,
                    help="Holds <seed>/manifest.json, <seed>/scan-pixels.sha256 and MANIFESTS.sha256.")
    ap.add_argument("--seed", type=int, action="append",
                    help="Repeatable. Default: the seeds in <corpus-root>/MANIFESTS.sha256.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Written atomically.")
    ap.add_argument("--draft-dir", type=Path, default=None,
                    help="Also render report.md and readme-row.md here. Must be outside the repo.")
    ap.add_argument("--allow-fixture-seeds", action="store_true",
                    help="Fixture mode: never the committed report.")
    ap.add_argument("--print-rules-sha256", action="store_true",
                    help="Print the sha256 of RULES and exit 0, reading no input.")
    ap.add_argument("-q", "--quiet", action="store_true", help="Print nothing on success.")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_rules_sha256:
        print(rules_sha256())
        return 0

    fixture = args.allow_fixture_seeds
    # (15), (16) and (2): the argument-only refusals, before any manifest is read.
    if args.draft_dir is not None and _inside_repo(args.draft_dir):
        raise refuse(
            f"--draft-dir {args.draft_dir} resolves inside the repo ({args.draft_dir.resolve()})",
            "drafts are held for review outside git: --draft-dir /Users/mikaylastewart/Brain/Liam/DocMess-wt/docs-draft",
        )
    if fixture and args.out.resolve() == DEFAULT_OUT.resolve():
        raise refuse(
            f"--allow-fixture-seeds would write the committed {_display(DEFAULT_OUT)}",
            "pass --out with a scratch path; a fixture report is never the committed one",
        )
    seeds = sorted(set(args.seed)) if args.seed else None
    if seeds is not None:
        check_seeds(seeds, fixture)
    else:
        seeds = sorted(set(default_seeds(args.corpus_root, fixture)))
        check_seeds(seeds, fixture)

    # (1), then the root inputs.
    manifests, provenance = load_manifests(args.corpus_root, seeds, fixture)
    inputs = read_inputs(args.root, args.corpus_root, seeds, manifests, fixture)
    # (17)
    order = {p: run_order(inputs["scored_rows"], p, fixture) for p in MODEL_PIPELINES}

    report = build_report(args.root, args.corpus_root, seeds, manifests, provenance, inputs, order, fixture)
    text = json.dumps(report, sort_keys=True, indent=2) + "\n"
    write_atomic(args.out, text)

    if args.draft_dir is not None:
        written = json.loads(text)
        write_atomic(args.draft_dir / "report.md", render_report_md(written))
        write_atomic(args.draft_dir / "readme-row.md", render_readme_row(written))

    if not args.quiet:
        print(_display(args.out))
        print(f"  set {report['set']}, seeds {' '.join(map(str, seeds))}, {report['pages']['total']} scanned pages")
        print(f"  rules_sha256 {report['rules_sha256']}")
        print(f"  equality {report['equality']['checked']} checked, per case {report['equality']['per_case_checked']}")
        for entry in report["ranking"]["headline"]:
            print(f"  {entry['bucket']:<7} {entry['metric']:<14} {entry['a']} vs {entry['b']}: {entry['verdict']}")
        if args.draft_dir is not None:
            print(f"  drafts in {args.draft_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
