#!/usr/bin/env python3
"""Score the sign-checked gt2 runs: the gt2 scorer, unchanged, on runs/gt2s-*/ and the same key.

    scripts/compare_gt2s.py                        score runs/gt2s-*/, write scorecard/ocr-compare/report-gt2s.json
    scripts/compare_gt2s.py --draft-dir ../DocMess-wt/docs-draft/sign-check
                                                   also render report-gt2s.md and readme-rows-gt2s.md there
    scripts/compare_gt2s.py --print-rules-sha256   print sha256 of RULES_SIGN and exit 0; reads no inputs
    scripts/compare_gt2s.py --rehearse-identity --out <outside the repo>
                                                   the same projection on the gt2 runs themselves, no rule applied
    scripts/compare_gt2s.py --scorecard-report-only --out <outside the repo>
                                                   the check on the extractions behind scorecard/*.json, report-only

gt2 left one real model error standing: a reading of the invoice's retainer credit that drops the
printed minus sign. ``sign_check`` in the Skill's ``validate.py`` protects that sign from the
invoice's own arithmetic, and ``scripts/sign_check.py`` applied it to the five gt2 runs as the
derived runs ``gt2s-*``. This file scores them.

It is not a third scorer. ``compare_gt2.project`` builds the gt2 projection exactly as it does for
gt2 -- the gt2 runs under ``compare_ocr``'s slot names, with the gt2 ledger rows, because the check
made no call -- and then each slot's run is swapped for its derived run. ``compare_gt2.score`` scores
that under ``RULES_GT2``, so the case 7 rule, the folding table, the intervals and the ranking are
gt2's. What this file adds is the before and after: the credit errors, the change each part made,
the transitions between outcome classes, and the verdicts on the predictions.

Rules before results
--------------------
``RULES_SIGN`` holds the rule's text, its value format and reasons, the error definition, the
must-hold, the predictions with their Tests, the report-only procedure and the disclosures. It was
committed with the function, ``sign_check.py`` and this file, and tagged ``sign-check-prereg``, before
any gt2s file existed. Nothing is scored unless (S1) the tag is on origin at the commit it names
here, (S2) ``RULES_SIGN``'s sha256 is the one ``sign-check-prereg.json`` recorded and that file is as
the tag has it, (S3) ``sign_check.py`` and this file are as the tag has them, (S4) every derived run
names that tag commit and rules sha, and (S5) every derived seed file is exactly what the tag's
function makes of its gt2 source. The counting and the verdicts live here, so they are frozen with
the rule.

Nothing here calls a model, starts a container, opens a socket (beyond ``git ls-remote``) or decodes
a pixel.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_gt2  # noqa: E402
import compare_ocr  # noqa: E402
import reconcile  # noqa: E402
import scan_key  # noqa: E402
import sign_check  # noqa: E402

SET_ID = "gt2s"
REPO = compare_ocr.REPO
OCR_COMPARE = compare_ocr.OCR_COMPARE
DEFAULT_OUT = OCR_COMPARE / f"report-{SET_ID}.json"
GT2_REPORT = OCR_COMPARE / "report-gt2.json"
PREREG = REPO / sign_check.PREREG
TAG = sign_check.TAG
SLOTS = list(compare_gt2.SLOTS)
SOURCE_OF = dict(compare_gt2.RUN_OF)
DERIVED_OF = {slot: sign_check.derived_id(rid) for slot, rid in SOURCE_OF.items()}
VISION_SLOTS = compare_gt2.VISION_SLOTS
OCR_MODEL_SLOTS = compare_gt2.OCR_MODEL_SLOTS
REGEX_SLOT = compare_gt2.REGEX_SLOT
FIELD = "retainer_credit"
RULES_GT2_SHA256 = "1845b1263427f19ce6610477a1f3b60259053785449d63cbd4f54e96f4297340"
SCORECARD_SOURCES = [
    {"scorecard": "scorecard/reference-perfect.json", "extraction": "reference_run.py --perfect", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/reference-flawed.json", "extraction": "reference_run.py --flawed", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/cowork-01.json", "extraction": "docs/evidence/step-5/extractions.json", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/cowork-01-fixed.json", "extraction": "docs/evidence/step-5/extractions.json", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/cowork-02.json", "extraction": "docs/evidence/step-5/cowork-02/extractions.json", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/cowork-03.json", "extraction": "docs/evidence/step-5/cowork-03/extractions.json", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/cowork-04.json", "extraction": "docs/evidence/step-5/cowork-04/extractions.json", "manifest": "corpus/manifest.json"},
    {"scorecard": "scorecard/holdout-01.json", "extraction": "docs/evidence/step-5/holdout-01/extractions.json", "manifest": "corpus-holdout/manifest.json"},
    {"scorecard": "scorecard/holdout-01-fixed.json", "extraction": "docs/evidence/step-5/holdout-01/extractions.json", "manifest": "corpus-holdout/manifest-corrected.json"},
]

RULES_SIGN: dict[str, Any] = {
    "id": SET_ID,
    "question": "show how the sign of retainer_credit is protected, for example with a schema check or a second "
                "read of the field (MJ Insight round 3, question 3)",
    "tag": TAG,
    "function": "sign_check(records, parse) in skills/extract-to-schema/scripts/validate.py, as the tag has it",
    "parser": "reconcile.as_decimal, passed as parse; validate.py's parse_money is a verbatim copy held to it",
    "scope": "records with document_type == \"invoice\"; only their retainer_credit field is ever changed",
    "has_value": "a figure has a value when its field is present, its confidence is not unreadable, its value is not "
                 "null, and parse(value) is a finite Decimal (not None, NaN, sNaN or Infinity)",
    "parts": {
        "A": "subtotal (s) and net_amount (n) have values and s - |c| == n exactly: if c > 0 the value becomes "
             "format(-abs(c), \"f\"); confidence, evidence and reason unchanged. If c <= 0 nothing changes.",
        "B": "s and n have values, s - |c| != n and s + |c| != n (any sign of c, zero included): value unchanged, "
             "confidence low, the B note set as reason or appended after one space; evidence kept.",
        "C": "s or n lacks a value and c > 0: value unchanged, confidence low, the C note set as reason or appended "
             "after one space; evidence kept.",
        "none": "otherwise no change: a credit with no value, a non-invoice, a credit <= 0 with s or n missing, and a "
                "positive credit for which only s + |c| == n holds (counted as positive left unflagged).",
    },
    "notes": {
        "B": "sign check B: subtotal {s} less {|c|} is not net {n}, and neither is subtotal plus {|c|}; check all "
             "three figures",
        "C": "sign check C: a retainer credit on an invoice is never positive, and the arithmetic cannot be checked "
             "because {names} {is|are} not read",
        "numbers": "format(x, \"f\") of the parsed Decimals; names in the order subtotal, net_amount, joined by \" and \"",
    },
    "change": "recorded only when a part alters the record (A: value; B, C: confidence or reason)",
    "runs": {DERIVED_OF[s]: SOURCE_OF[s] for s in SLOTS},
    "slots": {DERIVED_OF[s]: s for s in SLOTS},
    "scoring": "compare_gt2.project() unchanged on the gt2 runs, then each runs/<slot>/ replaced by runs/<gt2s id>/ "
               "(sign-check.json left out); compare_gt2.score() unchanged, under RULES_GT2; the gt2 ledger rows, "
               "because the check made no call, so cost and time are gt2's",
    "rules_gt2_sha256": RULES_GT2_SHA256,
    "frozen": {
        "scorecard/ocr-compare/report.json": "8463641276844ed5f2621bfc3e50649fe1ee98c4357389ad0e6253358a6c1224",
        "scorecard/ocr-compare/report-gt2.json": "ba0a0325171a24ddf70ad48c1fae6d227df78c07f243d7c98adbf25b6815e9ad",
        "scorecard/ocr-compare/calls.jsonl": "82dd315cd6664c7fc4ac6cf1a1d8a747eeb1da5fb88f821e539673de8e91b70c",
        "gt2_runs": {"files": 115, "combined_sha256": "c7197149b5c880954f475ff876cb6584b0903fe93bdeef0fdd92ab9760193d13",
                     "combined": "sha256 of the lines '<sha256>  <path>\\n' for `git ls-files "
                                 "'scorecard/ocr-compare/runs/gt2-*'`, sorted by path"},
    },
    "error_definition": "retainer_credit errors = wrong + hallucinated retainer_credit rows from reconcile.score over "
                        "the scanned documents, folding on (compare_gt2.wrong_by_field's definition)",
    "case7": "on case 7 the totals block is cropped and the credit is not declared, so any credit a run gives there is "
             "hallucinated whatever its value or confidence; no part can remove it. Counted separately.",
    "transitions": "for each change, reconcile.score's outcome class for that document's retainer_credit before -> "
                   "after; correct_to_over_flagged and wrong_to_correct are read from them",
    "must_hold": {
        "text": "no field whose value matches the key before matches it no longer after, on any of the five runs",
        "test": "held iff correct_to_wrong (changes whose value_before matches the declared key and value_after does "
                "not, by reconcile.matches) is 0 for every slot; otherwise failed",
        "basis": "true by construction: only part A changes a value, only from c > 0 to -|c|, and every declared credit "
                 "is negative (asserted by check_sign.py on every key); reported as such, not as a finding",
    },
    "predictions": [
        {"id": "P1", "text": "each gt2s vision run has at most 2 retainer_credit errors",
         "test": "held iff errors[gt2s] <= 2 for vision-1 and vision-2; otherwise failed"},
        {"id": "P2", "text": "each gt2s ocr-model run's retainer_credit errors fall by at least 80% from its gt2 run's",
         "test": "held iff 5 * errors[gt2s] <= errors[gt2] for ocr-model-1 and ocr-model-2; otherwise failed"},
        {"id": "P3", "text": "regex is unchanged",
         "test": "held iff errors[gt2s] == errors[gt2] for ocr-regex-1; otherwise failed"},
    ],
    "verdicts": "Each prediction's and the must-hold's verdict is exactly held or failed, decided by its Test. A failed "
                "one is reported as failed. It causes no re-run, re-score, relabelling, rule change or edit to "
                "validate.py, sign_check.py or compare_gt2s.py.",
    "report_only_scorecard": {
        "sources": SCORECARD_SOURCES,
        "procedure": "for each source: the extraction (reference_run.py into a temporary file for the references) "
                     "and the manifest; reconcile.score in-process over all declared documents. Before = the "
                     "extraction as is; its retainer_credit outcome counts must equal the committed scorecard file's, "
                     "else refuse. After = the tag's sign_check with reconcile.as_decimal, then reconcile.score. "
                     "Reported: outcome counts before and after, A/B/C change counts, correct_to_wrong (0 by "
                     "construction), correct_to_over_flagged, wrong_to_correct. Nothing under scorecard/, corpus/ or "
                     "corpus-holdout/ is written; scores.jsonl is not appended.",
    },
    "disclosures": [
        "the sign failure was known before the rule was written (gt2 report, wrong_by_field); the rule comes from the "
        "invoice's own arithmetic (check_corpus.py: subtotal + credit == net) and the document definition (the credit "
        "is printed and declared negative), not from the list of errors",
        "deterministic post-processing of existing outputs; no model call, so a new paid run would add only model "
        "run-to-run variance",
        "parts B and C add low flags, which moves flag precision; reported beside gt2",
        "case 7 credits are outside the rule's reach (hallucinated whatever the sign)",
        "the must-hold is true by construction and is not evidence",
        "cost and time in report-gt2s.json are gt2's; this is not a new run",
        "same 220 pages, same key and scorer as gt2; not blind",
        "Cowork does not run the check by default: SKILL.md is unchanged and the check is the opt-in "
        "validate.py --sign-check",
    ],
}

if compare_gt2.rules_sha256() != RULES_GT2_SHA256:
    raise SystemExit(f"error: RULES_GT2 sha256 is {compare_gt2.rules_sha256()}, not {RULES_GT2_SHA256}\n"
                     "  fix: RULES_GT2 is never edited; escalate")


def rules_sha256() -> str:
    return hashlib.sha256(json.dumps(RULES_SIGN, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def refuse(message: str) -> SystemExit:
    return sign_check.refuse(message)


# ------------------------------------------------------------------------------------- S1 to S5


def guard_tag() -> str:
    """S1 to S3. Returns the tag commit. Reads no run."""
    local = sign_check.tag_commit()
    if local is None:
        raise refuse(f"S1: tag {TAG} does not exist in this clone")
    remote = {}
    for line in sign_check.ls_remote().splitlines():
        sha, _, ref = line.partition("\t")
        remote[ref.strip()] = sha.strip()
    pushed = remote.get(f"refs/tags/{TAG}^{{}}") or remote.get(f"refs/tags/{TAG}")
    if pushed != local:
        raise refuse(f"S1: tag {TAG} is {local} here but {pushed or 'absent'} on origin")
    try:
        prereg = json.loads(PREREG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise refuse(f"S2: {sign_check.PREREG} is missing or not JSON") from None
    if prereg.get("rules_sha256") != rules_sha256():
        raise refuse(f"S2: RULES_SIGN sha256 {rules_sha256()} != {sign_check.PREREG} {prereg.get('rules_sha256')}")
    if sign_check.git("diff", "--quiet", local, "--", sign_check.PREREG).returncode != 0:
        raise refuse(f"S2: {sign_check.PREREG} differs from tag {TAG}")
    for path in ("scripts/sign_check.py", "scripts/compare_gt2s.py"):
        if sign_check.git("diff", "--quiet", local, "--", path).returncode != 0:
            raise refuse(f"S3: {path} differs from tag {TAG}")
    return local


def guard_runs(root: Path, commit: str, function: Callable[..., Any]) -> dict[str, dict[str, Any]]:
    """S4 and S5. Returns each slot's sign-check.json."""
    stamps = {}
    for slot in SLOTS:
        src, dst = root / "runs" / SOURCE_OF[slot], root / "runs" / DERIVED_OF[slot]
        try:
            stamp = json.loads((dst / "sign-check.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise refuse(f"S4: runs/{DERIVED_OF[slot]}/sign-check.json is missing or not JSON") from None
        if stamp.get("tag_commit") != commit or stamp.get("rules_sha256") != rules_sha256() \
                or stamp.get("source_run") != SOURCE_OF[slot]:
            raise refuse(f"S4: runs/{DERIVED_OF[slot]}/sign-check.json names tag commit {stamp.get('tag_commit')}, "
                         f"rules {stamp.get('rules_sha256')}, source {stamp.get('source_run')}")
        texts, _ = sign_check.derive(src, function)
        for name, text in texts.items():
            path = dst / name
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                raise refuse(f"S5: runs/{DERIVED_OF[slot]}/{name} is not what the tag's sign_check makes of "
                             f"runs/{SOURCE_OF[slot]}/{name}")
        for path in src.iterdir():
            if path.is_file() and path.name not in texts and \
                    sign_check.sha256_file(path) != sign_check.sha256_file(dst / path.name):
                raise refuse(f"S5: runs/{DERIVED_OF[slot]}/{path.name} is not a byte copy of its gt2 source")
        stamps[slot] = stamp
    return stamps


# ------------------------------------------------------------------------------------ projection


def project(root: Path, tree: Path, run_of: dict[str, str]) -> dict[str, Any]:
    """compare_gt2's projection, then each slot's run swapped for run_of[slot]."""
    projection = compare_gt2.project(root, tree)
    for slot in SLOTS:
        shutil.rmtree(tree / "runs" / slot)
        shutil.copytree(root / "runs" / run_of[slot], tree / "runs" / slot)
        (tree / "runs" / slot / "sign-check.json").unlink(missing_ok=True)
    projection["runs"] = {slot: run_of[slot] for slot in SLOTS}
    return projection


# ------------------------------------------------------------------------------------- additions


def scored(root: Path, run_id: str, manifests: dict[int, dict]) -> dict[int, tuple[list[dict], list[dict]]]:
    out = {}
    for seed, manifest in sorted(manifests.items()):
        records = compare_ocr.load_records(root / "runs" / run_id / f"{seed}.json", f"runs/{run_id}/{seed}.json")
        out[seed] = (records, reconcile.score(manifest, copy.deepcopy(records))["fields"])
    return out


def credit_errors(rows_by_seed: dict[int, tuple[list[dict], list[dict]]], manifests: dict[int, dict]) -> tuple[int, int]:
    """(errors, of which case 7 hallucinated), over scanned documents."""
    errors = case7 = 0
    for seed, (_, rows) in rows_by_seed.items():
        scans = {e["document_id"]: str(e["bucket"]) for e in scan_key.scan_only(manifests[seed]) if e["document_id"]}
        for row in rows:
            if row["field"] == FIELD and row["document_id"] in scans and row["outcome"] in ("wrong", "hallucinated"):
                errors += 1
                if scans[row["document_id"]] == "7" and row["outcome"] == "hallucinated":
                    case7 += 1
    return errors, case7


def outcome_of(rows: list[dict], document_id: Any) -> str:
    return next((r["outcome"] for r in rows if r["document_id"] == document_id and r["field"] == FIELD), "unscored")


def declared_credit(manifest: dict, document_id: Any) -> Any:
    for doc in manifest["documents"]:
        if doc.get("document_id") == document_id and FIELD in doc.get("fields", {}):
            return doc["fields"][FIELD].get("value")
    return None


def other_changes(before: list[dict], after: list[dict], changed: set[int]) -> int:
    """Fields or envelope keys that differ anywhere except a recorded retainer_credit change."""
    if len(before) != len(after):
        return abs(len(before) - len(after)) + 1
    n = 0
    for index, (b, a) in enumerate(zip(before, after)):
        for key in set(b) | set(a):
            if key != "fields" and b.get(key) != a.get(key):
                n += 1
        bf, af = b.get("fields") or {}, a.get("fields") or {}
        for name in set(bf) | set(af):
            if bf.get(name) != af.get(name) and not (name == FIELD and index in changed):
                n += 1
    return n


def positives_left(records: list[dict]) -> int:
    """Invoices whose credit still has a positive value at high confidence after the check."""
    n = 0
    for r in records:
        if r.get("document_type") != "invoice":
            continue
        c = sign_check_figure(r.get("fields") or {})
        if c is not None and c > 0 and (r["fields"][FIELD].get("confidence") == "high"):
            n += 1
    return n


def sign_check_figure(fields: dict) -> Any:
    field = fields.get(FIELD)
    if not isinstance(field, dict) or field.get("confidence") == "unreadable" or field.get("value") is None:
        return None
    amount = reconcile.as_decimal(field["value"])
    return amount if amount is not None and amount.is_finite() else None


def compare_runs(manifests: dict[int, dict], before: dict[int, tuple[list[dict], list[dict]]],
                 after: dict[int, tuple[list[dict], list[dict]]], changes_by_seed: dict[int, list[dict]],
                 identity: bool) -> dict[str, Any]:
    """Every before/after figure for one slot."""
    parts = {"A": 0, "B": 0, "C": 0}
    transitions: dict[str, Counter] = {"A": Counter(), "B": Counter(), "C": Counter()}
    c2w = c2o = w2c = part_c_low = other = 0
    for seed, manifest in sorted(manifests.items()):
        b_records, b_rows = before[seed]
        a_records, a_rows = after[seed]
        changes = changes_by_seed.get(seed, [])
        other += other_changes(b_records, a_records, {c["index"] for c in changes})
        for c in changes:
            parts[c["part"]] += 1
            move = f"{outcome_of(b_rows, c['document_id'])} -> {outcome_of(a_rows, c['document_id'])}"
            transitions[c["part"]][move] += 1
            key = declared_credit(manifest, c["document_id"])
            if key is not None and c["value_before"] is not None and reconcile.matches(key, c["value_before"]) \
                    and not (c["value_after"] is not None and reconcile.matches(key, c["value_after"])):
                c2w += 1
            if move == "correct -> over_flagged":
                c2o += 1
            if move == "wrong -> correct":
                w2c += 1
            if c["part"] == "C" and c["confidence_after"] == "low":
                part_c_low += 1
    e_before, c7_before = credit_errors(before, manifests)
    e_after, c7_after = credit_errors(after, manifests)
    return {
        "errors": {"gt2": e_before, "gt2s": e_after},
        "case7": {"gt2": c7_before, "gt2s": c7_after},
        "parts": parts,
        "transitions": {p: dict(sorted(t.items())) for p, t in transitions.items()},
        "correct_to_wrong": c2w,
        "correct_to_over_flagged": c2o,
        "wrong_to_correct": w2c,
        "part_c_low": part_c_low,
        "positive_left_unflagged": None if identity else sum(positives_left(a[0]) for a in after.values()),
        "other_fields_changed": other,
    }


def verdicts(per_slot: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    err = {s: per_slot[s]["errors"] for s in SLOTS}
    held = [
        all(err[s]["gt2s"] <= 2 for s in VISION_SLOTS),
        all(5 * err[s]["gt2s"] <= err[s]["gt2"] for s in OCR_MODEL_SLOTS),
        err[REGEX_SLOT]["gt2s"] == err[REGEX_SLOT]["gt2"],
    ]
    figures = [
        {s: err[s] for s in VISION_SLOTS},
        {s: {**err[s], "fall": None if not err[s]["gt2"] else round(1 - err[s]["gt2s"] / err[s]["gt2"], 4)}
         for s in OCR_MODEL_SLOTS},
        {REGEX_SLOT: err[REGEX_SLOT]},
    ]
    predictions = [{"prediction": p["id"], "text": p["text"], "test": p["test"], "figures": f,
                    "verdict": "held" if h else "failed"}
                   for p, f, h in zip(RULES_SIGN["predictions"], figures, held)]
    c2w = {s: per_slot[s]["correct_to_wrong"] for s in SLOTS}
    must = {"text": RULES_SIGN["must_hold"]["text"], "test": RULES_SIGN["must_hold"]["test"],
            "basis": RULES_SIGN["must_hold"]["basis"], "figures": c2w,
            "verdict": "held" if all(v == 0 for v in c2w.values()) else "failed"}
    return predictions, must


def additions(report: dict[str, Any], root: Path, manifests: dict[int, dict], run_of: dict[str, str],
              changes_of: dict[str, dict[int, list[dict]]], identity: bool) -> dict[str, Any]:
    per_slot = {}
    for slot in SLOTS:
        before = scored(root, SOURCE_OF[slot], manifests)
        after = before if run_of[slot] == SOURCE_OF[slot] else scored(root, run_of[slot], manifests)
        per_slot[slot] = compare_runs(manifests, before, after, changes_of.get(slot, {}), identity)
    pick = lambda key: {s: per_slot[s][key] for s in SLOTS}  # noqa: E731
    report["retainer_credit_errors"] = pick("errors")
    report["case7_hallucinated_credit"] = pick("case7")
    for key in ("parts", "transitions", "correct_to_wrong", "correct_to_over_flagged", "wrong_to_correct",
                "part_c_low", "positive_left_unflagged", "other_fields_changed"):
        report[key] = pick(key)
    gt2 = json.loads(GT2_REPORT.read_bytes())
    report["gt2_results"] = gt2["results"]
    report["gt2_report_sha256"] = sign_check.sha256_file(GT2_REPORT)
    report["predictions_vs_outcome"], report["must_hold"] = verdicts(per_slot)
    return report


# ---------------------------------------------------------------------------------- the pipeline


def seeds_for(args: argparse.Namespace) -> list[int]:
    seeds = sorted(set(args.seed)) if args.seed else sorted(set(compare_ocr.default_seeds(args.corpus_root, False)))
    compare_ocr.check_seeds(seeds, False)
    return seeds


def build(args: argparse.Namespace, run_of: dict[str, str], changes_of: dict[str, dict[int, list[dict]]],
          identity: bool) -> dict[str, Any]:
    seeds = seeds_for(args)
    compare_gt2.guard()
    tree = Path(tempfile.mkdtemp(prefix=f"docmess-compare-{SET_ID}-"))
    try:
        projection = project(args.root, tree, run_of)
        manifests, report = compare_gt2.score(tree, args.corpus_root, seeds, False)
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    earliest = report["pre_registration"].get("earliest_test_row") or {}
    if earliest.get("run_id") in SOURCE_OF:
        earliest["run_id"] = SOURCE_OF[earliest["run_id"]]
    report["schema"] = f"docmess-ocr-compare-{SET_ID}/1"
    report["registration"] = {"id": SET_ID, "slots": {run_of[s]: s for s in SLOTS}, "identity_rehearsal": identity}
    report["inputs"]["projection"] = projection
    report["inputs"]["compare_gt2s_py_sha256"] = sign_check.sha256_file(Path(__file__).resolve())
    report["inputs"]["calls_jsonl_sha256"] = sign_check.sha256_file(args.root / "calls.jsonl")
    return additions(report, args.root, manifests, run_of, changes_of, identity)


def score_derived(args: argparse.Namespace) -> dict[str, Any]:
    commit = guard_tag()
    function = sign_check.tag_function()
    stamps = guard_runs(args.root, commit, function)
    changes_of = {slot: {int(seed): s["changes"] for seed, s in stamps[slot]["seeds"].items()} for slot in SLOTS}
    report = build(args, DERIVED_OF, changes_of, identity=False)
    report["sign_check"] = {"rules": RULES_SIGN, "rules_sha256": rules_sha256(), "tag": TAG, "tag_commit": commit,
                            "prereg_sha256": sign_check.sha256_file(PREREG)}
    return report


def rehearse_identity(args: argparse.Namespace) -> dict[str, Any]:
    report = build(args, SOURCE_OF, {}, identity=True)
    report["sign_check"] = {"rules": RULES_SIGN, "rules_sha256": rules_sha256(), "tag": None, "tag_commit": None,
                            "prereg_sha256": None}
    return report


# ------------------------------------------------------------------------------- report-only scorecard


def scorecard_report_only(args: argparse.Namespace) -> dict[str, Any]:
    commit = guard_tag()
    function = sign_check.tag_function()
    out: dict[str, Any] = {"schema": "docmess-sign-check-scorecard/1", "tag": TAG, "tag_commit": commit,
                           "rules_sha256": rules_sha256(), "procedure": RULES_SIGN["report_only_scorecard"]["procedure"],
                           "runs": []}
    with tempfile.TemporaryDirectory(prefix="docmess-sign-scorecard-") as tmp:
        for source in SCORECARD_SOURCES:
            committed = json.loads((REPO / source["scorecard"]).read_text(encoding="utf-8"))
            manifest = json.loads((REPO / source["manifest"]).read_text(encoding="utf-8"))
            if source["extraction"].startswith("reference_run.py"):
                path = Path(tmp) / (source["extraction"].split("--")[1] + ".json")
                done = subprocess.run([sys.executable, str(REPO / "scripts" / "reference_run.py"),
                                       "--" + source["extraction"].split("--")[1], "--out", str(path)],
                                      capture_output=True, text=True, cwd=REPO)
                if done.returncode != 0:
                    raise refuse(f"reference_run.py failed for {source['scorecard']}: {done.stderr.strip()[:200]}")
            else:
                path = REPO / source["extraction"]
            payload = json.loads(path.read_text(encoding="utf-8"))
            records = payload["documents"] if isinstance(payload, dict) else payload
            before_rows = reconcile.score(manifest, copy.deepcopy(records))["fields"]
            counted = lambda rows: dict(sorted(Counter(r["outcome"] for r in rows if r["field"] == FIELD).items()))  # noqa: E731
            if counted(before_rows) != counted(committed["fields"]):
                raise refuse(f"{source['scorecard']}: retainer_credit outcomes recomputed from {source['extraction']} "
                             f"{counted(before_rows)} != committed {counted(committed['fields'])}")
            checked, changes = function(records, parse=reconcile.as_decimal)
            after_rows = reconcile.score(manifest, copy.deepcopy(checked))["fields"]
            figures = compare_runs({0: manifest}, {0: (records, before_rows)}, {0: (checked, after_rows)},
                                   {0: changes}, identity=False)
            out["runs"].append({
                **source,
                "retainer_credit_before": counted(before_rows),
                "retainer_credit_after": counted(after_rows),
                "parts": figures["parts"],
                "transitions": figures["transitions"],
                "correct_to_wrong": figures["correct_to_wrong"],
                "correct_to_wrong_basis": "0 by construction",
                "correct_to_over_flagged": figures["correct_to_over_flagged"],
                "wrong_to_correct": figures["wrong_to_correct"],
                "other_fields_changed": figures["other_fields_changed"],
            })
    return out


# ------------------------------------------------------------------------------------------ drafts


def pct_or(c: dict[str, Any]) -> str:
    return compare_ocr.short_text(c)


def render_report_md(report: dict[str, Any]) -> str:
    """report-gt2s.md: the sign check's figures, then compare_ocr's report.md of this report under a legend."""
    rules = report["sign_check"]["rules"]
    on, before = report["results"]["folding_on"], report["gt2_results"]["folding_on"]
    words, text = compare_ocr.bucket_words, compare_ocr.cell_text
    L = [
        "# OCR comparison gt2s: the gt2 runs after the retainer credit sign check",
        "",
        f"Rendered from `report-{SET_ID}.json` (`{report['schema']}`) by `scripts/compare_gt2s.py`. The rules "
        f"(`RULES_SIGN`, sha256 `{report['sign_check']['rules_sha256']}`) were tagged `{TAG}` "
        f"(`{report['sign_check']['tag_commit']}`) before any gt2s file existed. Scoring is gt2's: "
        f"`{report['rules_sha256']}`. Intervals are Wilson 95%.",
        "",
        "## The rule",
        "",
        *[f"- **{p}.** {rules['parts'][p]}" for p in ("A", "B", "C", "none")],
        f"- Has a value: {rules['has_value']}.",
        "",
        "## Disclosures",
        "",
        *[f"- {d}" for d in rules["disclosures"]],
        "",
        "## Predictions and the must-hold",
        "",
        rules["verdicts"],
        "",
    ]
    for p in report["predictions_vs_outcome"]:
        L += [f"- {p['prediction']}: {p['verdict']}. {p['text']}.", f"  - Test: {p['test']}",
              f"  - Figures: `{json.dumps(p['figures'], sort_keys=True)}`"]
    m = report["must_hold"]
    L += [f"- Must-hold: {m['verdict']}. {m['text']}.", f"  - Test: {m['test']}", f"  - Basis: {m['basis']}",
          f"  - Figures: `{json.dumps(m['figures'], sort_keys=True)}`", ""]
    L += ["## retainer_credit errors, before and after", "", rules["error_definition"] + ".", "",
          "| Run | gt2 | gt2s | of which case 7 (gt2 / gt2s) | A | B | C | correct to wrong | correct to over-flagged "
          "| wrong to correct | positive left unflagged |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in SLOTS:
        e, c7, pa = report["retainer_credit_errors"][s], report["case7_hallucinated_credit"][s], report["parts"][s]
        L.append(f"| `{DERIVED_OF[s]}` | {e['gt2']} | {e['gt2s']} | {c7['gt2']} / {c7['gt2s']} | {pa['A']} | {pa['B']} "
                 f"| {pa['C']} | {report['correct_to_wrong'][s]} | {report['correct_to_over_flagged'][s]} "
                 f"| {report['wrong_to_correct'][s]} | {report['positive_left_unflagged'][s]} |")
    L += ["", "## Transitions by part", "", rules["transitions"] + ".", ""]
    for s in SLOTS:
        for p in ("A", "B", "C"):
            t = report["transitions"][s][p]
            if t:
                L.append(f"- `{DERIVED_OF[s]}` {p}: " + ", ".join(f"{k} {v}" for k, v in t.items()))
    L += ["", "## gt2s against gt2, by defect case", "", "Folding on. Each line gives gt2s, then gt2.", ""]
    for s in SLOTS:
        for bucket, metrics in compare_gt2.RULES_GT2["cells"].items():
            for metric in metrics:
                L.append(f"- `{s}` {words(bucket)}, {compare_ocr.METRIC_WORDS.get(metric, metric)}: "
                         f"{text(on[s][bucket][metric])}; gt2 {text(before[s][bucket][metric])}")
    L += ["", "## Slot legend", "", "compare_ocr.py's sections below name each run by its slot:", "",
          *[f"- `{s}` is `{DERIVED_OF[s]}`" for s in SLOTS], "", "---", ""]
    return "\n".join(L) + "\n" + compare_ocr.render_report_md(report)


def render_readme_rows(report: dict[str, Any]) -> str:
    """The three rows for the README's OCR table, and the sentence that goes under it."""
    on = report["results"]["folding_on"]
    lines = []
    for s in ("vision-1", "ocr-model-1", "ocr-regex-1"):
        o = on[s]["overall"]
        lines.append(f"| `{s}` + sign check | {pct_or(o['field_accuracy'])} | {pct_or(o['coverage'])} | "
                     f"{pct_or(o['flag_precision'])} | {pct_or(o['flag_recall'])} |")
    lines += ["", f"The `+ sign check` rows are the same outputs after an arithmetic check on the sign of "
              f"`retainer_credit`, pre-registered under the tag `{TAG}`, with no new model call: "
              f"[report-gt2s.json](scorecard/ocr-compare/report-gt2s.json)."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------- entry point


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=OCR_COMPARE,
                    help="Holds runs/, ocr/, calls.jsonl, timing.jsonl, pricing.json, thresholds.json.")
    ap.add_argument("--corpus-root", type=Path, default=compare_ocr.DEFAULT_CORPUS)
    ap.add_argument("--seed", type=int, action="append", help="Repeatable. Default: corpus-ocr/MANIFESTS.sha256.")
    ap.add_argument("--out", type=Path, default=None, help=f"Default: {compare_ocr._display(DEFAULT_OUT)}.")
    ap.add_argument("--draft-dir", type=Path, default=None, help="Render the drafts here. Must be outside the repo.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--print-rules-sha256", action="store_true")
    mode.add_argument("--rehearse-identity", action="store_true")
    mode.add_argument("--scorecard-report-only", action="store_true")
    ap.add_argument("-q", "--quiet", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_rules_sha256:
        print(rules_sha256())
        return 0
    for flag, path in (("--draft-dir", args.draft_dir),
                       ("--out", args.out if (args.rehearse_identity or args.scorecard_report_only) else None)):
        if path is not None and compare_ocr._inside_repo(path):
            raise refuse(f"{flag} {path} resolves inside the repo; this mode writes outside it")
    if (args.rehearse_identity or args.scorecard_report_only) and args.out is None:
        raise refuse("--out is required (outside the repo) in this mode")

    if args.scorecard_report_only:
        out = scorecard_report_only(args)
        text = json.dumps(out, sort_keys=True, indent=2) + "\n"
        compare_ocr.write_atomic(args.out, text)
        if not args.quiet:
            print(args.out)
            print(f"  sha256 {hashlib.sha256(text.encode()).hexdigest()}")
            for r in out["runs"]:
                print(f"  {r['scorecard']}: before {r['retainer_credit_before']} after {r['retainer_credit_after']} "
                      f"parts {r['parts']} correct_to_wrong {r['correct_to_wrong']}")
        return 0

    report = rehearse_identity(args) if args.rehearse_identity else score_derived(args)
    out_path = args.out or DEFAULT_OUT
    text = json.dumps(report, sort_keys=True, indent=2) + "\n"
    compare_ocr.write_atomic(out_path, text)
    if args.draft_dir is not None:
        written = json.loads(text)
        compare_ocr.write_atomic(args.draft_dir / f"report-{SET_ID}.md", render_report_md(written))
        compare_ocr.write_atomic(args.draft_dir / f"readme-rows-{SET_ID}.md", render_readme_rows(written))
    if not args.quiet:
        print(compare_ocr._display(out_path))
        print(f"  rules_sha256 {report['rules_sha256']} (scoring), sign rules {report['sign_check']['rules_sha256']}")
        for s in SLOTS:
            e = report["retainer_credit_errors"][s]
            print(f"  {s:<12} retainer_credit errors gt2 {e['gt2']} -> {DERIVED_OF[s] if not args.rehearse_identity else 'same'} "
                  f"{e['gt2s']}; parts {report['parts'][s]}")
        for p in report["predictions_vs_outcome"]:
            print(f"  {p['prediction']}: {p['verdict']}")
        print(f"  must-hold: {report['must_hold']['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
