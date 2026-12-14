#!/usr/bin/env python3
"""Score the gt2 runs after sign check v2: the gt2 scorer, unchanged, on runs/gt2c-*/ and the same key.

    scripts/compare_gt2c.py                        score runs/gt2c-*/, write scorecard/ocr-compare/report-gt2c.json
    scripts/compare_gt2c.py --draft-dir ../DocMess-wt/docs-draft/sign-check-v2
                                                   also render report-gt2c.md and readme-rows-gt2c.md there
    scripts/compare_gt2c.py --print-rules-sha256   print sha256 of RULES_SIGN_V2 and exit 0; reads no inputs
    scripts/compare_gt2c.py --rehearse-identity --out <outside the repo>
                                                   the same projection on the gt2s runs, no rule applied
    scripts/compare_gt2c.py --scorecard-report-only --out <outside the repo>
                                                   the check on the extractions behind scorecard/*.json, report-only

Round 3's sign check fixed the sign of the retainer credit and cost flag precision: part A corrects
the sign and leaves the credit ``low``, so a credit the model doubted and the arithmetic proved is
still an over-flag. Part A+ of ``sign_check_v2`` in the Skill's ``validate.py`` clears that ``low``
when the invoice's own arithmetic confirms the value and the subtotal and net are themselves
unflagged. ``scripts/sign_check_v2.py`` applied it to the five gt2 runs as ``gt2c-*``. This file
scores them.

It is not a third scorer. ``compare_gt2.project`` builds the gt2 projection exactly as it does for
gt2, each slot's run is swapped for its gt2c run, and ``compare_gt2.score`` scores that under
``RULES_GT2``. What this file adds is flag precision and recall gt2 against gt2s against gt2c, the
accuracy identity, the change each part made, the transitions between outcome classes, the flags
A+ cleared and why the model had raised them, and the verdicts.

Rules before results
--------------------
``RULES_SIGN_V2`` holds the rule, the must-hold, the identity and the predictions with their Tests,
the reason table, the report-only items and the disclosures. It was committed with the function,
``sign_check_v2.py`` and this file, and tagged ``sign-check-v2-prereg``, before any gt2c file
existed. Nothing is scored unless (S1) the tag is on origin at the commit it names here, (S2)
``RULES_SIGN_V2``'s sha256 is the one ``sign-check-v2-prereg.json`` recorded and that file is as the
tag has it, (S3) ``sign_check_v2.py`` and this file are as the tag has them, (S4) every gt2c run
names that tag commit, rules sha and source, and (S5) every gt2c seed file is exactly what the
tag's function makes of its gt2 source.

Nothing here calls a model, starts a container, opens a socket (beyond ``git ls-remote``) or decodes
a pixel.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_gt2  # noqa: E402
import compare_gt2s  # noqa: E402
import compare_ocr  # noqa: E402
import reconcile  # noqa: E402
import scan_key  # noqa: E402
import sign_check_v2 as applier  # noqa: E402

SET_ID = "gt2c"
REPO = compare_ocr.REPO
OCR_COMPARE = compare_ocr.OCR_COMPARE
DEFAULT_OUT = OCR_COMPARE / f"report-{SET_ID}.json"
GT2_REPORT = OCR_COMPARE / "report-gt2.json"
GT2S_REPORT = OCR_COMPARE / "report-gt2s.json"
PREREG = REPO / applier.PREREG
TAG = applier.TAG
SLOTS = list(compare_gt2.SLOTS)
SOURCE_OF = dict(compare_gt2.RUN_OF)
GT2S_OF = dict(compare_gt2s.DERIVED_OF)
DERIVED_OF = {slot: applier.derived_id(rid) for slot, rid in SOURCE_OF.items()}
VISION_SLOTS = compare_gt2.VISION_SLOTS
OCR_MODEL_SLOTS = compare_gt2.OCR_MODEL_SLOTS
REGEX_SLOT = compare_gt2.REGEX_SLOT
FIELD = "retainer_credit"
FIGURES = ("subtotal", FIELD, "net_amount")
PARTS = ("A", "A+", "B", "C")
BUCKETS = ["overall", "1", "2", "7", "8"]
SIDECARS = ("sign-check.json", applier.SIDECAR)
RULES_GT2_SHA256 = "1845b1263427f19ce6610477a1f3b60259053785449d63cbd4f54e96f4297340"
RULES_SIGN_SHA256 = "3f68cb12581f9dd66bc2b4a563bb03a55ba9a194553e27d9cdc3d85c3eeb9cbc"
REASON_KINDS = [
    ("sign", ["minus", "negative", "sign", "parenthes"]),
    ("digits", ["faint", "smudge", "blur", "legib", "digit", "speckl", "noise", "degrad", "unclear", "partial",
                "ocr", "confidence"]),
    ("line", ["which line", "label", "line item", "applied", "description", "retainer line"]),
]
ADDITIONS = ("sign_check_v2", "gt2_report_sha256", "gt2s_report_sha256", "flags", "accuracy", "parts", "transitions",
             "transitions_unmatched", "cleared", "cleared_wrong", "cleared_reasons", "low_subtotal_net",
             "case7_counts", "predictions_vs_outcome", "must_hold", "accuracy_identity")
SEEN_BEFORE_TAG = {"scorecard/reference-perfect.json": "seen before the tag (0 changes)"}

RULES_SIGN_V2: dict[str, Any] = {
    "id": SET_ID,
    "question": "How would you clear a low flag once the arithmetic confirms the value, what does it do to the flag "
                "precision of the three pipelines, and how is the check wired into the Cowork runs by default? "
                "(MJ Insight round 4, question 2)",
    "tag": TAG,
    "function": "sign_check_v2(records, parse) in skills/extract-to-schema/scripts/validate.py, as the tag has it: "
                "round 3's sign_check(records, parse), unchanged, then part A+ on its output",
    "parser": "reconcile.as_decimal, passed as parse; validate.py's parse_money is a verbatim copy held to it",
    "scope": "records with document_type == \"invoice\"; only their retainer_credit field is ever changed",
    "has_value": "a figure has a value when its field is present, its confidence is not unreadable, its value is not "
                 "null, and parse(value) is a finite Decimal (not None, NaN, sNaN or Infinity)",
    "parts": {
        **compare_gt2s.RULES_SIGN["parts"],
        "A+": "after A, B and C: the credit's confidence is low and it has a value c, subtotal (s) and net_amount (n) "
              "have values, neither s's nor n's confidence is low or unreadable, and s - |c| == n exactly: "
              "confidence becomes high, reason is removed, value and evidence are unchanged.",
    },
    "parts_abc_from": f"compare_gt2s.RULES_SIGN['parts'], RULES_SIGN sha256 {RULES_SIGN_SHA256}",
    "change": {
        "abc": "round 3's change records, unchanged",
        "A+": "{index, source_file, document_id, part: \"A+\", field: \"retainer_credit\", value_before, value_after "
              "(equal), confidence_before: \"low\", confidence_after: \"high\", note, reason_before}; note = "
              "\"confirmed by arithmetic: subtotal {s} less {|c|} is net {n}\" with format(x, \"f\") of the parsed "
              "Decimals; reason_before the removed reason verbatim, null if none",
        "order": "round 3's changes then A+'s, stably sorted by index: a credit A negated and A+ cleared has two "
                 "changes, A then A+",
        "idempotent": "a low credit whose reason already holds the exact B or C note gets no new change, so a second "
                      "pass records none",
    },
    "runs": {DERIVED_OF[s]: {"gt2": SOURCE_OF[s], "gt2s": GT2S_OF[s]} for s in SLOTS},
    "slots": {DERIVED_OF[s]: s for s in SLOTS},
    "scoring": "compare_gt2.project() unchanged on the gt2 runs, then each runs/<slot>/ replaced by runs/<gt2c id>/ "
               "(sign-check-v2.json left out); compare_gt2.score() unchanged, under RULES_GT2; the gt2 ledger rows, "
               "because the check made no call, so cost and time are gt2's. Folding on; cells are compare_ocr's "
               "(k, n, value, Wilson 95% ci).",
    "rules_gt2_sha256": RULES_GT2_SHA256,
    "rules_sign_sha256": RULES_SIGN_SHA256,
    "frozen": {
        "scorecard/ocr-compare/report.json": "8463641276844ed5f2621bfc3e50649fe1ee98c4357389ad0e6253358a6c1224",
        "scorecard/ocr-compare/report-gt2.json": "ba0a0325171a24ddf70ad48c1fae6d227df78c07f243d7c98adbf25b6815e9ad",
        "scorecard/ocr-compare/report-gt2s.json": "5404b493405dce0fbd40ed415c54efbf31eb9081c66841c9eb23f87e6b0ea463",
        "scorecard/ocr-compare/calls.jsonl": "82dd315cd6664c7fc4ac6cf1a1d8a747eeb1da5fb88f821e539673de8e91b70c",
        "scorecard/ocr-compare/sign-check-prereg.json": "04cf72ebb55274de37847adebc8b86a839ea47f83873c58e3ce9551e14d3e5b4",
        "scripts/sign_check.py": "f4388d857091aded8f31200f6dd716a5702c6f1ed6caf9b8c9530e54ae11e48d",
        "scripts/compare_gt2s.py": "7c4758a7668beeafabbfb153d42728e2649ca13393a8b16800a74f6097e22d9e",
        "scripts/check_sign.py": "f7c171c3d3ee88f224609cd0ccf10ddb4adfff7fbd77497b8985cb118df0cf8c",
        "gt2_runs": {"files": 115, "combined_sha256": "c7197149b5c880954f475ff876cb6584b0903fe93bdeef0fdd92ab9760193d13"},
        "gt2s_runs": {"files": 120, "combined_sha256": "a65b53692d66058fa14a1449d1de28e2363515d99beecfee9b42965311859465"},
        "combined": "sha256 of the lines '<sha256>  <path>\\n' for `git ls-files 'scorecard/ocr-compare/runs/<set>-*'`, "
                    "sorted by path",
        "tag sign-check-prereg": "432c2a4, unchanged on origin",
    },
    "flags": "per slot, for gt2 (report-gt2.json), gt2s (report-gt2s.json) and gt2c (this report), folding on: "
             "overall flag_precision and flag_recall, and case 1's over_flag_rate, as the cells",
    "accuracy": "per slot, field_accuracy cells for overall and cases 1, 2, 7, 8, gt2s and gt2c",
    "join": "a change joins its score row when its record (by index) is the one reconcile.score scored for its "
            "document_id (the first record not marked duplicate_of with that document_id) and its source_file is "
            "that manifest document's source_file or one of its also_filed_as; changes that do not join are listed "
            "in transitions_unmatched",
    "transitions": "for each joined change, reconcile.score's outcome class for that document's retainer_credit: for "
                   "A, B, C in the gt2 file against the gt2s file; for A+ in the gt2s file against the gt2c file",
    "must_hold": {
        "id": "M2",
        "text": "A+ never clears a flag on a value the key says is wrong, on any of the five runs",
        "judge": "each A+ change is judged against the manifest document with its record's document_id (or, for a "
                 "record marked duplicate_of, that document): it is wrong if there is no such document, the document "
                 "declares no retainer_credit, or the declared value does not reconcile.matches the cleared value",
        "test": "held iff cleared_wrong is empty for every slot; otherwise failed",
        "basis": "evidence, not true by construction: A+ changes no value, but it clears the flag on whatever value "
                 "the arithmetic agrees with, and subtotal and net can both be wrong in a way that reconciles",
    },
    "identity": {
        "id": "I1",
        "text": "A+ changes confidence only",
        "test": "held iff for every slot (a) every record's every field value is equal in the gt2s and gt2c files, "
                "(b) wrong and hallucinated counts are equal in gt2s and gt2c for overall and cases 1, 2, 7, 8, and "
                "(c) for each of those buckets, field_accuracy k and n in gt2c each exceed gt2s's by exactly the "
                "number of joined A+ transitions into correct from documents in that bucket; otherwise failed",
    },
    "predictions": [
        {"id": "P1", "text": "vision's flag precision returns to at least 17/17 and 15/15",
         "test": "held iff for vision-1 k == n and k >= 17, and for vision-2 k == n and k >= 15 (gt2c, overall); "
                 "otherwise failed"},
        {"id": "P2", "text": "OCR plus model's over-flags drop by at least 6 and 5",
         "test": "held iff flag precision (n - k) in gt2c <= (n - k) in gt2s - 6 for ocr-model-1 and - 5 for "
                 "ocr-model-2; otherwise failed"},
        {"id": "P3", "text": "regex is unchanged",
         "test": "held iff ocr-regex-1's flag precision k and n are equal in gt2s and gt2c; otherwise failed"},
        {"id": "P4", "text": "flag recall is unchanged on every run",
         "test": "held iff flag recall k and n are equal in gt2s and gt2c for all five slots; otherwise failed"},
    ],
    "verdicts": "Each prediction's, the must-hold's and the identity's verdict is exactly held or failed, decided by "
                "its Test. A failed one is reported as failed. It causes no re-run, re-score, relabelling, rule "
                "change or edit to validate.py, sign_check_v2.py or compare_gt2c.py.",
    "reason_table": {
        "kinds": {kind: words for kind, words in REASON_KINDS},
        "match": "case-insensitive substring, first kind in the order sign, digits, line whose any word is in the "
                 "removed reason; otherwise other (a null reason is other)",
        "use": "reported for every cleared flag, never used to gate A+",
    },
    "report_only": {
        "low_subtotal_net": "on the gt2c files, a low subtotal or net_amount on an invoice whose three figures have "
                            "values and reconcile (s - |c| == n) and whose other two figures are neither low nor "
                            "unreadable: would_clear; right_by_key when reconcile.matches the declared value of that "
                            "field on the key's document (document_id, or duplicate_of)",
        "case7_counts": "case 7's seven class counts, gt2s and gt2c, and whether they are equal",
        "transitions_unmatched": "changes that do not join their score row",
        "scorecard": {
            "sources": compare_gt2s.SCORECARD_SOURCES,
            "procedure": "for each source: the extraction (reference_run.py into a temporary file for the "
                         "references) and the manifest; reconcile.score in-process over all declared documents. "
                         "Before = the extraction as is; its retainer_credit outcome counts must equal the committed "
                         "scorecard file's, else refuse. Middle = the tag's sign_check, after = the tag's "
                         "sign_check_v2, both with reconcile.as_decimal, then reconcile.score. Reported: outcome "
                         "counts before and after, A, A+, B, C counts, the A+ transitions (middle -> after), "
                         "cleared_wrong and each removed reason with its kind. Nothing under scorecard/, corpus/ or "
                         "corpus-holdout/ is written; scores.jsonl is not appended.",
            "seen_before_tag": SEEN_BEFORE_TAG,
        },
    },
    "disclosures": [
        "the rule was written after seeing round 3's flag counts (report-gt2s.json: vision-1 17/17 -> 17/27, "
        "vision-2 15/15 -> 15/24, ocr-model-1 19/71 -> 19/77, ocr-model-2 19/70 -> 19/75, ocr-regex-1 10/92 -> "
        "10/93) and its A transitions wrong -> over_flagged (10, 9, 6, 5, 0); P1 and P2 are set from them; no "
        "reason string or A+ figure on a real run was read before the tag",
        "A+ clears a low whatever the model doubted, including doubts that are not about the digits or the sign "
        "(which line is the retainer); every removed reason is kept in the change and reported by kind, not gated",
        "the must-hold is evidence only on keyed runs: the five gt2 runs and the scorecard replay have a key; in a "
        "Cowork run on new paperwork nothing checks a cleared credit",
        "A+ can clear a wrong credit when subtotal and net are both wrong in a way that reconciles; M2 reports it",
        "field accuracy moves: each cleared over-flag adds one to field accuracy's k and n (I1), because the scorer "
        "leaves a matching low out of field accuracy",
        "deterministic post-processing of existing outputs; no model call; cost and time in report-gt2c.json are "
        "gt2's; this is not a new run",
        "same 220 pages, same key and scorer as gt2 and gt2s; not blind",
        "from this commit Cowork runs the check by default: SKILL.md tells the model to run validate.py --sign-check "
        "and hand in checked.json; no fresh Cowork run was done, so that wording is unexercised",
        "build-extraction-workbook's SKILL.md still names extractions.json; extract-to-schema's SKILL.md says to use "
        "checked.json in its place",
        "low subtotal and net fields are never cleared; how many would be is report-only",
        "a no-peek slip before the tag: a CLI smoke test of validate.py --sign-check ran sign_check_v2 once on a byte "
        "copy of reference_run.py --perfect output (sha256 4ddcadc5...), the extraction behind "
        "scorecard/reference-perfect.json; only the three summary lines were printed, 0 changes in A, A+, B and C. "
        "The committed key fixed that outcome in advance: its 35 invoice credits are all high and negative, so none is "
        "low for A+ or positive for A, and the figures reconcile, so B and C don't fire. No other replay row, gt2 or "
        "gt2s file was run through the rule before the tag; from then on CLI and smoke tests used synthetic files only",
    ],
}

if compare_gt2.rules_sha256() != RULES_GT2_SHA256:
    raise SystemExit(f"error: RULES_GT2 sha256 is {compare_gt2.rules_sha256()}, not {RULES_GT2_SHA256}\n"
                     "  fix: RULES_GT2 is never edited; escalate")
if compare_gt2s.rules_sha256() != RULES_SIGN_SHA256:
    raise SystemExit(f"error: RULES_SIGN sha256 is {compare_gt2s.rules_sha256()}, not {RULES_SIGN_SHA256}\n"
                     "  fix: RULES_SIGN is never edited; escalate")


def rules_sha256() -> str:
    return hashlib.sha256(json.dumps(RULES_SIGN_V2, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def refuse(message: str) -> SystemExit:
    return applier.refuse(message)


# ------------------------------------------------------------------------------------- S1 to S5


def guard_tag() -> str:
    """S1 to S3. Returns the tag commit. Reads no run."""
    local = applier.tag_commit()
    if local is None:
        raise refuse(f"S1: tag {TAG} does not exist in this clone")
    remote = {}
    for line in applier.ls_remote().splitlines():
        sha, _, ref = line.partition("\t")
        remote[ref.strip()] = sha.strip()
    pushed = remote.get(f"refs/tags/{TAG}^{{}}") or remote.get(f"refs/tags/{TAG}")
    if pushed != local:
        raise refuse(f"S1: tag {TAG} is {local} here but {pushed or 'absent'} on origin")
    try:
        prereg = json.loads(PREREG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise refuse(f"S2: {applier.PREREG} is missing or not JSON") from None
    if prereg.get("rules_sha256") != rules_sha256():
        raise refuse(f"S2: RULES_SIGN_V2 sha256 {rules_sha256()} != {applier.PREREG} {prereg.get('rules_sha256')}")
    if applier.git("diff", "--quiet", local, "--", applier.PREREG).returncode != 0:
        raise refuse(f"S2: {applier.PREREG} differs from tag {TAG}")
    for path in ("scripts/sign_check_v2.py", "scripts/compare_gt2c.py"):
        if applier.git("diff", "--quiet", local, "--", path).returncode != 0:
            raise refuse(f"S3: {path} differs from tag {TAG}")
    return local


def guard_runs(root: Path, commit: str, function: Callable[..., Any]) -> dict[str, dict[str, Any]]:
    """S4 and S5. Returns each slot's sign-check-v2.json."""
    stamps = {}
    for slot in SLOTS:
        src, dst = root / "runs" / SOURCE_OF[slot], root / "runs" / DERIVED_OF[slot]
        try:
            stamp = json.loads((dst / applier.SIDECAR).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise refuse(f"S4: runs/{DERIVED_OF[slot]}/{applier.SIDECAR} is missing or not JSON") from None
        if stamp.get("tag_commit") != commit or stamp.get("rules_sha256") != rules_sha256() \
                or stamp.get("source_run") != SOURCE_OF[slot]:
            raise refuse(f"S4: runs/{DERIVED_OF[slot]}/{applier.SIDECAR} names tag commit {stamp.get('tag_commit')}, "
                         f"rules {stamp.get('rules_sha256')}, source {stamp.get('source_run')}")
        texts, _ = applier.derive(src, function)
        for name, text in texts.items():
            path = dst / name
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                raise refuse(f"S5: runs/{DERIVED_OF[slot]}/{name} is not what the tag's sign_check_v2 makes of "
                             f"runs/{SOURCE_OF[slot]}/{name}")
        for path in src.iterdir():
            if path.is_file() and path.name not in texts and \
                    applier.sha256_file(path) != applier.sha256_file(dst / path.name):
                raise refuse(f"S5: runs/{DERIVED_OF[slot]}/{path.name} is not a byte copy of its gt2 source")
        stamps[slot] = stamp
    return stamps


def tag_module() -> ModuleType:
    """validate.py exactly as the tag has it: sign_check and sign_check_v2 both."""
    done = applier.git("show", f"{TAG}:{applier.VALIDATE}")
    if done.returncode != 0:
        raise refuse(f"cannot read {applier.VALIDATE} at {TAG}: {done.stderr.strip()[:200]}")
    with tempfile.TemporaryDirectory(prefix="docmess-sign-v2-") as tmp:
        path = Path(tmp) / "validate_at_tag.py"
        path.write_text(done.stdout, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("docmess_validate_v2_module_at_tag", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------------------------ projection


def project(root: Path, tree: Path, run_of: dict[str, str]) -> dict[str, Any]:
    """compare_gt2's projection, then each slot's run swapped for run_of[slot], sidecars left out."""
    projection = compare_gt2.project(root, tree)
    for slot in SLOTS:
        shutil.rmtree(tree / "runs" / slot)
        shutil.copytree(root / "runs" / run_of[slot], tree / "runs" / slot)
        for name in SIDECARS:
            (tree / "runs" / slot / name).unlink(missing_ok=True)
    projection["runs"] = {slot: run_of[slot] for slot in SLOTS}
    return projection


# ------------------------------------------------------------------------------------- additions


def figure(fields: dict, name: str) -> Any:
    """``has_value``: the parsed Decimal, or None."""
    field = fields.get(name)
    if not isinstance(field, dict) or field.get("confidence") == "unreadable" or field.get("value") is None:
        return None
    amount = reconcile.as_decimal(field["value"])
    return amount if amount is not None and amount.is_finite() else None


def reason_kind(reason: Any) -> str:
    text = str(reason or "").lower()
    for kind, words in REASON_KINDS:
        if any(word in text for word in words):
            return kind
    return "other"


def scored_index(records: list[dict], manifest: dict) -> dict[Any, int]:
    """document_id -> index of the record reconcile.score scored for it."""
    truth = {e["document_id"] for e in manifest["documents"] if e["document_id"]}
    out: dict[Any, int] = {}
    for index, record in enumerate(records):
        if record.get("duplicate_of"):
            continue
        key = record.get("document_id")
        if key and key in truth and key not in out:
            out[key] = index
    return out


def file_names(doc: dict) -> set[str]:
    also = doc.get("also_filed_as") or []
    return {doc.get("source_file"), *([also] if isinstance(also, str) else also)}


def joins(change: dict, records: list[dict], manifest: dict) -> bool:
    doc = next((d for d in manifest["documents"] if d.get("document_id") == change["document_id"]), None)
    if doc is None or scored_index(records, manifest).get(change["document_id"]) != change["index"]:
        return False
    return change["source_file"] in file_names(doc)


def key_document(record: dict, manifest: dict) -> dict | None:
    """The manifest document a record stands for: its document_id, or the one it duplicates."""
    key = record.get("duplicate_of") or record.get("document_id")
    return next((d for d in manifest["documents"] if key and d.get("document_id") == key), None)


def outcome_of(rows: list[dict], document_id: Any) -> str:
    return next((r["outcome"] for r in rows if r["document_id"] == document_id and r["field"] == FIELD), "unscored")


def values_differ(a: list[dict], b: list[dict]) -> int:
    """Field values (and records) that differ between two files of one seed."""
    if len(a) != len(b):
        return abs(len(a) - len(b)) + 1
    n = 0
    for x, y in zip(a, b):
        xf, yf = x.get("fields") or {}, y.get("fields") or {}
        for name in set(xf) | set(yf):
            if (xf.get(name) or {}).get("value") != (yf.get(name) or {}).get("value"):
                n += 1
    return n


def low_subtotal_net(records: list[dict], manifest: dict) -> dict[str, dict[str, int]]:
    out = {name: {"would_clear": 0, "right_by_key": 0} for name in ("subtotal", "net_amount")}
    for record in records:
        if record.get("document_type") != "invoice" or not isinstance(record.get("fields"), dict):
            continue
        fields = record["fields"]
        s, c, n = (figure(fields, name) for name in FIGURES)
        if s is None or c is None or n is None or s - abs(c) != n:
            continue
        for name in ("subtotal", "net_amount"):
            others = [x for x in FIGURES if x != name]
            if fields[name].get("confidence") != "low" or \
                    any(fields[x].get("confidence") in ("low", "unreadable") for x in others):
                continue
            out[name]["would_clear"] += 1
            doc = key_document(record, manifest)
            declared = (doc or {}).get("fields", {}).get(name)
            if declared is not None and reconcile.matches(declared.get("value"), fields[name].get("value")):
                out[name]["right_by_key"] += 1
    return out


def judge_cleared(change: dict, records: list[dict], manifest: dict) -> Any:
    """None if the key agrees with the cleared value, else the declared value (or None-marker)."""
    record = records[change["index"]]
    doc = key_document(record, manifest)
    declared = (doc or {}).get("fields", {}).get(FIELD)
    if declared is not None and change["value_after"] is not None \
            and reconcile.matches(declared.get("value"), change["value_after"]):
        return None
    return {"declared": None if declared is None else declared.get("value"),
            "document": None if doc is None else doc.get("document_id")}


def compare_slot(seeds: dict[int, dict], gt2: dict, gt2s: dict, gt2c: dict,
                 changes_by_seed: dict[int, list[dict]]) -> dict[str, Any]:
    """Every additions figure for one slot. Each run argument maps seed -> (records, full score rows)."""
    parts = {p: 0 for p in PARTS}
    transitions: dict[str, Counter] = {p: Counter() for p in PARTS}
    into_correct = Counter()
    unmatched, wrong, reasons = [], [], []
    low_sn = {name: {"would_clear": 0, "right_by_key": 0} for name in ("subtotal", "net_amount")}
    differ = 0
    for seed, manifest in sorted(seeds.items()):
        bucket_of = {e["document_id"]: str(e["bucket"]) for e in scan_key.scan_only(manifest) if e["document_id"]}
        records = gt2c[seed][0]
        differ += values_differ(gt2s[seed][0], records)
        for name, figures in low_subtotal_net(records, manifest).items():
            for k, v in figures.items():
                low_sn[name][k] += v
        for c in changes_by_seed.get(seed, []):
            parts[c["part"]] += 1
            if c["part"] == "A+":
                verdict = judge_cleared(c, records, manifest)
                if verdict is not None:
                    wrong.append({"seed": seed, "source_file": c["source_file"], "document_id": c["document_id"],
                                  "value": c["value_after"], **verdict})
                kind = reason_kind(c.get("reason_before"))
                reasons.append({"seed": seed, "source_file": c["source_file"], "document_id": c["document_id"],
                                "reason": c.get("reason_before"), "kind": kind})
            if not joins(c, records, manifest):
                unmatched.append({"seed": seed, "index": c["index"], "source_file": c["source_file"],
                                  "document_id": c["document_id"], "part": c["part"]})
                continue
            before, after = (gt2s, gt2c) if c["part"] == "A+" else (gt2, gt2s)
            move = f"{outcome_of(before[seed][1], c['document_id'])} -> {outcome_of(after[seed][1], c['document_id'])}"
            transitions[c["part"]][move] += 1
            if c["part"] == "A+" and move.endswith("-> correct") and c["document_id"] in bucket_of:
                into_correct[bucket_of[c["document_id"]]] += 1
                into_correct["overall"] += 1
    kinds = Counter(r["kind"] for r in reasons)
    return {
        "parts": parts,
        "transitions": {p: dict(sorted(t.items())) for p, t in transitions.items()},
        "transitions_unmatched": unmatched,
        "cleared": parts["A+"],
        "cleared_wrong": wrong,
        "cleared_reasons": {"kinds": {k: kinds.get(k, 0) for k in ("sign", "digits", "line", "other")},
                            "reasons": reasons},
        "low_subtotal_net": low_sn,
        "into_correct": {b: into_correct.get(b, 0) for b in BUCKETS},
        "values_differ": differ,
    }


def flag_cells(results: dict[str, Any], slot: str) -> dict[str, Any]:
    on = results["folding_on"][slot]
    return {"flag_precision": on["overall"]["flag_precision"], "flag_recall": on["overall"]["flag_recall"],
            "over_flag_rate_case1": on["1"]["over_flag_rate"]}


def verdicts(report: dict[str, Any], per_slot: dict[str, dict[str, Any]], gt2s_results: dict[str, Any]) -> None:
    flags = report["flags"]
    fp = {s: {v: (flags[s][v]["flag_precision"]["k"], flags[s][v]["flag_precision"]["n"]) for v in ("gt2s", "gt2c")}
          for s in SLOTS}
    fr = {s: {v: (flags[s][v]["flag_recall"]["k"], flags[s][v]["flag_recall"]["n"]) for v in ("gt2s", "gt2c")}
          for s in SLOTS}
    over = {s: {v: fp[s][v][1] - fp[s][v][0] for v in ("gt2s", "gt2c")} for s in SLOTS}
    floor = {"vision-1": 17, "vision-2": 15}
    drop = {"ocr-model-1": 6, "ocr-model-2": 5}
    held = [
        all(fp[s]["gt2c"][0] == fp[s]["gt2c"][1] and fp[s]["gt2c"][0] >= floor[s] for s in VISION_SLOTS),
        all(over[s]["gt2c"] <= over[s]["gt2s"] - drop[s] for s in OCR_MODEL_SLOTS),
        fp[REGEX_SLOT]["gt2s"] == fp[REGEX_SLOT]["gt2c"],
        all(fr[s]["gt2s"] == fr[s]["gt2c"] for s in SLOTS),
    ]
    figures = [
        {s: {"gt2c_k_n": list(fp[s]["gt2c"])} for s in VISION_SLOTS},
        {s: {"over_flags_gt2s": over[s]["gt2s"], "over_flags_gt2c": over[s]["gt2c"]} for s in OCR_MODEL_SLOTS},
        {REGEX_SLOT: {v: list(fp[REGEX_SLOT][v]) for v in ("gt2s", "gt2c")}},
        {s: {v: list(fr[s][v]) for v in ("gt2s", "gt2c")} for s in SLOTS},
    ]
    report["predictions_vs_outcome"] = [
        {"prediction": p["id"], "text": p["text"], "test": p["test"], "figures": f, "verdict": "held" if h else "failed"}
        for p, f, h in zip(RULES_SIGN_V2["predictions"], figures, held)]
    m = RULES_SIGN_V2["must_hold"]
    report["must_hold"] = {"id": m["id"], "text": m["text"], "test": m["test"], "basis": m["basis"],
                           "figures": {s: len(per_slot[s]["cleared_wrong"]) for s in SLOTS},
                           "verdict": "held" if all(not per_slot[s]["cleared_wrong"] for s in SLOTS) else "failed"}
    on_s, on_c = gt2s_results["folding_on"], report["results"]["folding_on"]
    checks = {}
    for s in SLOTS:
        a = per_slot[s]["values_differ"] == 0
        b = all(on_s[s][bk]["counts"][x] == on_c[s][bk]["counts"][x]
                for bk in BUCKETS for x in ("wrong", "hallucinated"))
        c = all(on_c[s][bk]["field_accuracy"][x] - on_s[s][bk]["field_accuracy"][x] == per_slot[s]["into_correct"][bk]
                for bk in BUCKETS for x in ("k", "n"))
        checks[s] = {"a_values_equal": a, "b_wrong_hallucinated_equal": b, "c_accuracy_moves_by_cleared": c,
                     "into_correct": per_slot[s]["into_correct"]}
    i = RULES_SIGN_V2["identity"]
    report["accuracy_identity"] = {
        "id": i["id"], "text": i["text"], "test": i["test"], "figures": checks,
        "verdict": "held" if all(v["a_values_equal"] and v["b_wrong_hallucinated_equal"]
                                 and v["c_accuracy_moves_by_cleared"] for v in checks.values()) else "failed"}


def additions(report: dict[str, Any], root: Path, manifests: dict[int, dict],
              changes_of: dict[str, dict[int, list[dict]]]) -> dict[str, Any]:
    gt2_results = json.loads(GT2_REPORT.read_bytes())["results"]
    gt2s_results = json.loads(GT2S_REPORT.read_bytes())["results"]
    per_slot = {}
    for slot in SLOTS:
        gt2 = compare_gt2s.scored(root, SOURCE_OF[slot], manifests)
        gt2s = compare_gt2s.scored(root, GT2S_OF[slot], manifests)
        gt2c = compare_gt2s.scored(root, DERIVED_OF[slot], manifests)
        per_slot[slot] = compare_slot(manifests, gt2, gt2s, gt2c, changes_of.get(slot, {}))
    report["gt2_report_sha256"] = applier.sha256_file(GT2_REPORT)
    report["gt2s_report_sha256"] = applier.sha256_file(GT2S_REPORT)
    report["flags"] = {s: {"gt2": flag_cells(gt2_results, s), "gt2s": flag_cells(gt2s_results, s),
                           "gt2c": flag_cells(report["results"], s)} for s in SLOTS}
    report["accuracy"] = {s: {b: {"gt2s": gt2s_results["folding_on"][s][b]["field_accuracy"],
                                  "gt2c": report["results"]["folding_on"][s][b]["field_accuracy"]} for b in BUCKETS}
                          for s in SLOTS}
    for key in ("parts", "transitions", "transitions_unmatched", "cleared", "cleared_wrong", "cleared_reasons",
                "low_subtotal_net"):
        report[key] = {s: per_slot[s][key] for s in SLOTS}
    classes = compare_ocr.CLASSES
    report["case7_counts"] = {}
    for s in SLOTS:
        before = {x: gt2s_results["folding_on"][s]["7"]["counts"][x] for x in classes}
        after = {x: report["results"]["folding_on"][s]["7"]["counts"][x] for x in classes}
        report["case7_counts"][s] = {"gt2s": before, "gt2c": after, "equal": before == after}
    verdicts(report, per_slot, gt2s_results)
    return report


# ---------------------------------------------------------------------------------- the pipeline


def build(args: argparse.Namespace, run_of: dict[str, str], identity: bool) -> tuple[dict[int, dict], dict[str, Any]]:
    seeds = compare_gt2s.seeds_for(args)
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
    report["inputs"]["compare_gt2c_py_sha256"] = applier.sha256_file(Path(__file__).resolve())
    report["inputs"]["calls_jsonl_sha256"] = applier.sha256_file(args.root / "calls.jsonl")
    return manifests, report


def score_derived(args: argparse.Namespace) -> dict[str, Any]:
    commit = guard_tag()
    function = applier.tag_function()
    stamps = guard_runs(args.root, commit, function)
    changes_of = {slot: {int(seed): s["changes"] for seed, s in stamps[slot]["seeds"].items()} for slot in SLOTS}
    manifests, report = build(args, DERIVED_OF, identity=False)
    report["sign_check_v2"] = {"rules": RULES_SIGN_V2, "rules_sha256": rules_sha256(), "tag": TAG,
                               "tag_commit": commit, "prereg_sha256": applier.sha256_file(PREREG)}
    return additions(report, args.root, manifests, changes_of)


def rehearse_identity(args: argparse.Namespace) -> dict[str, Any]:
    """The gt2s runs through this file's projection, no rule: compare_ocr's report and a results comparison only."""
    _, report = build(args, GT2S_OF, identity=True)
    gt2s = json.loads(GT2S_REPORT.read_bytes())
    present = [k for k in ADDITIONS if k in report]
    report["identity"] = {"results_equal_gt2s": report["results"] == gt2s["results"], "additions_present": present,
                          "gt2s_report_sha256": applier.sha256_file(GT2S_REPORT)}
    return report


# ------------------------------------------------------------------------------- report-only scorecard


def scorecard_report_only(args: argparse.Namespace) -> dict[str, Any]:
    commit = guard_tag()
    module = tag_module()
    out: dict[str, Any] = {"schema": "docmess-sign-check-v2-scorecard/1", "tag": TAG, "tag_commit": commit,
                           "rules_sha256": rules_sha256(),
                           "procedure": RULES_SIGN_V2["report_only"]["scorecard"]["procedure"], "runs": []}
    counted = lambda rows: dict(sorted(Counter(r["outcome"] for r in rows if r["field"] == FIELD).items()))  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="docmess-sign-v2-scorecard-") as tmp:
        for source in compare_gt2s.SCORECARD_SOURCES:
            committed = json.loads((REPO / source["scorecard"]).read_text(encoding="utf-8"))
            manifest = json.loads((REPO / source["manifest"]).read_text(encoding="utf-8"))
            if source["extraction"].startswith("reference_run.py"):
                flag = source["extraction"].split("--")[1]
                path = Path(tmp) / (flag + ".json")
                done = subprocess.run([sys.executable, str(REPO / "scripts" / "reference_run.py"),
                                       "--" + flag, "--out", str(path)], capture_output=True, text=True, cwd=REPO)
                if done.returncode != 0:
                    raise refuse(f"reference_run.py failed for {source['scorecard']}: {done.stderr.strip()[:200]}")
            else:
                path = REPO / source["extraction"]
            payload = json.loads(path.read_text(encoding="utf-8"))
            records = payload["documents"] if isinstance(payload, dict) else payload
            before_rows = reconcile.score(manifest, copy.deepcopy(records))["fields"]
            if counted(before_rows) != counted(committed["fields"]):
                raise refuse(f"{source['scorecard']}: retainer_credit outcomes recomputed from {source['extraction']} "
                             f"{counted(before_rows)} != committed {counted(committed['fields'])}")
            middle, _ = module.sign_check(records, parse=reconcile.as_decimal)
            after, changes = module.sign_check_v2(records, parse=reconcile.as_decimal)
            middle_rows = reconcile.score(manifest, copy.deepcopy(middle))["fields"]
            after_rows = reconcile.score(manifest, copy.deepcopy(after))["fields"]
            parts = {p: sum(1 for c in changes if c["part"] == p) for p in PARTS}
            moves: Counter = Counter()
            unmatched, wrong, reasons = [], [], []
            for c in changes:
                if c["part"] != "A+":
                    continue
                verdict = judge_cleared(c, after, manifest)
                if verdict is not None:
                    wrong.append({"source_file": c["source_file"], "document_id": c["document_id"],
                                  "value": c["value_after"], **verdict})
                reasons.append({"source_file": c["source_file"], "document_id": c["document_id"],
                                "reason": c.get("reason_before"), "kind": reason_kind(c.get("reason_before"))})
                if joins(c, after, manifest):
                    moves[f"{outcome_of(middle_rows, c['document_id'])} -> "
                          f"{outcome_of(after_rows, c['document_id'])}"] += 1
                else:
                    unmatched.append({"index": c["index"], "source_file": c["source_file"],
                                      "document_id": c["document_id"]})
            out["runs"].append({
                **source,
                "label": SEEN_BEFORE_TAG.get(source["scorecard"]),
                "retainer_credit_before": counted(before_rows),
                "retainer_credit_after": counted(after_rows),
                "parts": parts,
                "a_plus_transitions": dict(sorted(moves.items())),
                "a_plus_unmatched": unmatched,
                "cleared_wrong": wrong,
                "cleared_reasons": reasons,
            })
    return out


# ------------------------------------------------------------------------------------------ drafts


def render_report_md(report: dict[str, Any]) -> str:
    """report-gt2c.md: sign check v2's figures, then compare_ocr's report.md of this report under a legend."""
    block = report["sign_check_v2"]
    rules = block["rules"]
    text = compare_ocr.cell_text
    L = [
        "# OCR comparison gt2c: the gt2 runs after sign check v2",
        "",
        f"Rendered from `report-{SET_ID}.json` (`{report['schema']}`) by `scripts/compare_gt2c.py`. The rules "
        f"(`RULES_SIGN_V2`, sha256 `{block['rules_sha256']}`) were tagged `{TAG}` (`{block['tag_commit']}`) before "
        f"any gt2c file existed. Scoring is gt2's: `{report['rules_sha256']}`. Folding on. Intervals are Wilson 95%.",
        "",
        "## The rule",
        "",
        *[f"- **{p}.** {rules['parts'][p]}" for p in ("A", "B", "C", "none", "A+")],
        f"- Has a value: {rules['has_value']}.",
        "",
        "## Disclosures",
        "",
        *[f"- {d}" for d in rules["disclosures"]],
        "",
        "## Verdicts",
        "",
        rules["verdicts"],
        "",
    ]
    for p in report["predictions_vs_outcome"]:
        L += [f"- {p['prediction']}: {p['verdict']}. {p['text']}.", f"  - Test: {p['test']}",
              f"  - Figures: `{json.dumps(p['figures'], sort_keys=True)}`"]
    for key in ("must_hold", "accuracy_identity"):
        m = report[key]
        L += [f"- {m['id']}: {m['verdict']}. {m['text']}.", f"  - Test: {m['test']}",
              f"  - Figures: `{json.dumps(m['figures'], sort_keys=True)}`"]
    L += ["", "## Flag precision, flag recall and case 1 over-flag rate", "",
          "| Run | Metric | gt2 | gt2s | gt2c |", "|---|---|---|---|---|"]
    for s in SLOTS:
        for metric in ("flag_precision", "flag_recall", "over_flag_rate_case1"):
            f = report["flags"][s]
            L.append(f"| `{s}` | {metric.replace('_', ' ')} | {text(f['gt2'][metric])} | {text(f['gt2s'][metric])} "
                     f"| {text(f['gt2c'][metric])} |")
    L += ["", "## Field accuracy, gt2s and gt2c", "", "| Run | Bucket | gt2s | gt2c |", "|---|---|---|---|"]
    for s in SLOTS:
        for b in BUCKETS:
            a = report["accuracy"][s][b]
            L.append(f"| `{s}` | {compare_ocr.bucket_words(b)} | {text(a['gt2s'])} | {text(a['gt2c'])} |")
    L += ["", "## Parts, cleared flags and transitions", "", rules["transitions"] + ".", "",
          "| Run | A | A+ | B | C | cleared wrong | unmatched | sign | digits | line | other |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in SLOTS:
        pa, k = report["parts"][s], report["cleared_reasons"][s]["kinds"]
        L.append(f"| `{DERIVED_OF[s]}` | {pa['A']} | {pa['A+']} | {pa['B']} | {pa['C']} "
                 f"| {len(report['cleared_wrong'][s])} | {len(report['transitions_unmatched'][s])} "
                 f"| {k['sign']} | {k['digits']} | {k['line']} | {k['other']} |")
    L.append("")
    for s in SLOTS:
        for p in PARTS:
            t = report["transitions"][s][p]
            if t:
                L.append(f"- `{DERIVED_OF[s]}` {p}: " + ", ".join(f"{k} {v}" for k, v in t.items()))
    L += ["", "## Report only", "", rules["report_only"]["low_subtotal_net"] + ".", "",
          "| Run | low subtotal would clear | right by key | low net would clear | right by key | case 7 equal |",
          "|---|---|---|---|---|---|"]
    for s in SLOTS:
        ln = report["low_subtotal_net"][s]
        L.append(f"| `{s}` | {ln['subtotal']['would_clear']} | {ln['subtotal']['right_by_key']} "
                 f"| {ln['net_amount']['would_clear']} | {ln['net_amount']['right_by_key']} "
                 f"| {report['case7_counts'][s]['equal']} |")
    L += ["", "## Removed reasons", ""]
    for s in SLOTS:
        for r in report["cleared_reasons"][s]["reasons"]:
            L.append(f"- `{DERIVED_OF[s]}` seed {r['seed']} {r['document_id']} ({r['kind']}): {r['reason']}")
    L += ["", "## Slot legend", "", "compare_ocr.py's sections below name each run by its slot:", "",
          *[f"- `{s}` is `{DERIVED_OF[s]}`" for s in SLOTS], "", "---", ""]
    return "\n".join(L) + "\n" + compare_ocr.render_report_md(report)


def render_readme_rows(report: dict[str, Any]) -> str:
    """The three rows for the README's OCR table, and the sentence that goes under them."""
    on = report["results"]["folding_on"]
    short = compare_ocr.short_text
    lines = []
    for s in ("vision-1", "ocr-model-1", "ocr-regex-1"):
        o = on[s]["overall"]
        lines.append(f"| `{s}` + sign check v2 | {short(o['field_accuracy'])} | {short(o['coverage'])} | "
                     f"{short(o['flag_precision'])} | {short(o['flag_recall'])} |")
    lines += ["", f"The three `+ sign check v2` rows are the same outputs after sign check v2, which also clears the "
              f"low flag on a retainer credit the invoice's own arithmetic confirms, pre-registered under the tag "
              f"`{TAG}`, with no new model call: [report-gt2c.json](scorecard/ocr-compare/report-gt2c.json)."]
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
                      f"parts {r['parts']} cleared_wrong {len(r['cleared_wrong'])}"
                      + (f" [{r['label']}]" if r["label"] else ""))
        return 0

    if args.rehearse_identity:
        report = rehearse_identity(args)
        compare_ocr.write_atomic(args.out, json.dumps(report, sort_keys=True, indent=2) + "\n")
        same, present = report["identity"]["results_equal_gt2s"], report["identity"]["additions_present"]
        if same and not present:
            print("identity: results equal report-gt2s.json, no additions")
            return 0
        print(f"identity: results equal report-gt2s.json {same}; additions present {present}")
        return 1

    report = score_derived(args)
    out_path = args.out or DEFAULT_OUT
    text = json.dumps(report, sort_keys=True, indent=2) + "\n"
    compare_ocr.write_atomic(out_path, text)
    if args.draft_dir is not None:
        written = json.loads(text)
        compare_ocr.write_atomic(args.draft_dir / f"report-{SET_ID}.md", render_report_md(written))
        compare_ocr.write_atomic(args.draft_dir / f"readme-rows-{SET_ID}.md", render_readme_rows(written))
    if not args.quiet:
        print(compare_ocr._display(out_path))
        print(f"  rules_sha256 {report['rules_sha256']} (scoring), sign rules v2 {report['sign_check_v2']['rules_sha256']}")
        for s in SLOTS:
            f = report["flags"][s]
            fp = " -> ".join(f"{f[v]['flag_precision']['k']}/{f[v]['flag_precision']['n']}" for v in ("gt2", "gt2s", "gt2c"))
            print(f"  {s:<12} flag precision {fp}; parts {report['parts'][s]}; cleared wrong "
                  f"{len(report['cleared_wrong'][s])}")
        for p in report["predictions_vs_outcome"]:
            print(f"  {p['prediction']}: {p['verdict']}")
        print(f"  M2 must-hold: {report['must_hold']['verdict']}")
        print(f"  I1 identity: {report['accuracy_identity']['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
