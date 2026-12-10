#!/usr/bin/env python3
"""Score the gt2 OCR comparison: compare_ocr.py's scorer, unchanged, on the gt2 runs and the fixed key.

    scripts/compare_gt2.py                      score runs/gt2-*/, write scorecard/ocr-compare/report-gt2.json
    scripts/compare_gt2.py --draft-dir ../DocMess-wt/docs-draft/gt2
                                                also render report-gt2.md and readme-row-gt2.md there
    scripts/compare_gt2.py --print-rules-sha256 print sha256 of RULES_GT2 and exit 0; reads no inputs

The original comparison was scored against a key that declared every invoice's payment terms
without the full stop the page prints. gt2 re-runs the same five pipelines on the same 220 pages
against the fixed key, and this file scores them. It is not a second scorer: every number in the
report comes from ``compare_ocr``'s own functions, run on a projection of the gt2 runs.

The projection
--------------
``compare_ocr`` scores the five run ids it was written for. So the gt2 runs are given those names
in a temporary tree -- ``runs/<slot>/`` holds ``runs/<gt2 id>/``, ``calls.jsonl`` holds only the gt2
rows with ``run_id`` set to the slot, and ``timing.jsonl`` holds every row that is not a gt2 row,
because the time figures are carried over from the original timed pass. ``compare_ocr.RULES`` and
``compare_ocr.AMENDMENTS`` are set to ``RULES_GT2`` and ``AMENDMENTS_GT2`` for the scoring calls
and put back in ``finally``, so the ledger stamps are checked against the gt2 rules and the
report carries them. Then the real ledger's hashes and spend, the gt2 run ids and the additions
below go back in.

Rules before results
--------------------
``RULES_GT2`` is ``compare_ocr.RULES`` plus one key, ``gt2``: the registration, the fixed key, the
anchor, the display-only ``wrong_by_field``, the Tesseract reuse proof, the ``payment_terms``
outcome rule, the three predictions with their Tests, and the disclosures. Its sha256 is in the
registry entry and in every gt2 ledger row. ``compare_ocr`` copies some ``RULES`` keys into module
constants at import, so a changed original key would be silently ignored; importing this file
refuses one (G0).

Nothing is scored before the pre-registration is pushed, and nothing against another key. Before
reading any run, the registry as written must name ``gt2`` (G1) with this file's rules sha256 (G2)
and with the answer key HEAD scores against (G3), and the commit that registers it must be on an
origin branch (G4). These read the file directly, because ``evidence_sets.load()`` refuses a
registry whose current set is not on HEAD's key (its rule 4) before G3 could say why.

Nothing here calls a model, starts a container, opens a socket or decodes a pixel.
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
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_ocr  # noqa: E402
import evidence_sets  # noqa: E402
import reconcile  # noqa: E402
import scan_key  # noqa: E402

SET_ID = "gt2"
GROUND_TRUTH_COMMIT = "e094d7ec417b0e67bf781fb1c75c83cb823090db"  # E', the commit that regenerates corpus-ocr/
GROUND_TRUTH_COMBINED = "f41ff8d8996ef98db0e02de5235c3a1bda4796477f48105f16922bece49aa3d4"  # E''s # combined-manifests-sha256
OCR_REUSE_SHA256 = "765184aef71655386977fb533ab102cb987662ccd7ca2c4c2619a0e6fac494b1"  # sha256 of ocr-reuse.txt

REPO = compare_ocr.REPO
OCR_COMPARE = compare_ocr.OCR_COMPARE
DEFAULT_OUT = OCR_COMPARE / f"report-{SET_ID}.json"
BRANCH = "ocr-compare-gt2"
EVIDENCE = "../DocMess-wt/pr-evidence/ocr-gt2"
SLOTS = list(compare_ocr.RUN_IDS)
RUN_OF = {slot: f"{SET_ID}-{slot}" for slot in SLOTS}
VISION_SLOTS = ("vision-1", "vision-2")
OCR_MODEL_SLOTS = ("ocr-model-1", "ocr-model-2")
MODEL_SLOTS = (*VISION_SLOTS, *OCR_MODEL_SLOTS)
REGEX_SLOT = "ocr-regex-1"
RUN_FILE_SUFFIXES = (".json", ".failures.json", ".trace.json")
REFERENCE = {"vision-1": 62, "vision-2": 55, "ocr-model-1": 7, "ocr-model-2": 12}
REFERENCE_OF = 156

RULES_GT2: dict[str, Any] = copy.deepcopy(compare_ocr.RULES)
RULES_GT2[SET_ID] = {
    "registration": {
        "id": SET_ID,
        "run_ids": {
            "vision": [RUN_OF[s] for s in VISION_SLOTS],
            "ocr_model": [RUN_OF[s] for s in OCR_MODEL_SLOTS],
            "ocr_regex": [RUN_OF[REGEX_SLOT]],
        },
        "slots": {RUN_OF[s]: s for s in SLOTS},
    },
    "ground_truth": {
        "manifests_commit": GROUND_TRUTH_COMMIT,
        "combined_manifests_sha256": GROUND_TRUTH_COMBINED,
        "rule": "an invoice's payment_terms is the printed text including its full stop",
    },
    "anchor": {
        "primary": f"the push of R2 (the commit that registers evidence set {SET_ID}) to `refs/heads/{BRANCH}`, "
                   f"strictly before the earliest {SET_ID} test row",
        "secondary": f"tag `{BRANCH}-prereg`",
    },
    "wrong_by_field": "display-only: per slot, the count of `wrong` + `hallucinated` per field, over the scanned "
                      "documents, for every field with at least one, with folding on and the ranking unchanged",
    "ocr_reuse": {
        "evidence": f"{EVIDENCE}/ocr-reuse.txt",
        "sha256": OCR_REUSE_SHA256,
        "result": "220 of 220 equal on tsv_sha256, page_sha256, image_id, tesseract_version, psm, oem, dpi, text, "
                  "lines and words",
    },
    "payment_terms_outcome": (
        "Per slot, folding on. Over the scanned documents whose E' manifest declares `payment_terms`, take one row "
        "per document that has a record in the run's `<seed>.json`. `matches_key` = the value is not null and "
        "`reconcile.matches(key, value)`. `matches_key_minus_stop` = not `matches_key`, the value is not null, and "
        "`reconcile.matches(key[:-1], value)`, where `key` ends in `.`. `other` = the rest, null values included. "
        "`n` = the sum. This is `predictions-derivation.py`'s method."
    ),
    "predictions": [
        {
            "text": f"`{SET_ID}-ocr-regex-1/<seed>.json`, `<seed>.failures.json` and `<seed>.trace.json` are "
                    "byte-identical to `ocr-regex-1`'s for all 10 seeds (its `run.json` differs: id, times, "
                    "`git_head`, stamps, guarded fields, disclosures). So 0 of 156 `payment_terms` values match "
                    "the key.",
            "test": "held iff all 30 file pairs have equal sha256 and "
                    f"`payment_terms_outcome[\"{SET_ID}-ocr-regex-1\"][\"matches_key\"]` is 0; otherwise failed.",
        },
        {
            "text": f"Every {SET_ID} model run's `payment_terms` values that match the key minus its final stop are "
                    "scored `wrong`. On the original runs these were 62 (`vision-1`), 55 (`vision-2`), "
                    "7 (`ocr-model-1`) and 12 (`ocr-model-2`) of 156, per `predictions-derivation.txt` (sha256 "
                    f"recorded). These four numbers are the reference that the {SET_ID} counts are reported "
                    "beside, not point predictions.",
            "test": f"held iff, for each of the four {SET_ID} model runs, every value counted in "
                    "`matches_key_minus_stop` has class `wrong` (folding on); otherwise failed. Each run's "
                    f"{SET_ID} count and its difference from the reference are reported.",
        },
        {
            "text": f"Both {SET_ID} vision runs drop the stop on more `payment_terms` values than both {SET_ID} "
                    "ocr-model runs.",
            "test": f"held iff min(`{SET_ID}-vision-1`, `{SET_ID}-vision-2`) > max(`{SET_ID}-ocr-model-1`, "
                    f"`{SET_ID}-ocr-model-2`) on `payment_terms_outcome[<slot>][\"matches_key_minus_stop\"]`; "
                    "otherwise failed.",
        },
    ],
    "predictions_reference": {
        "counts": REFERENCE,
        "of": REFERENCE_OF,
        "evidence": f"{EVIDENCE}/predictions-derivation.txt",
        "sha256": "b1d5cdd1ef6b71ce57aee172ffcac23cfa26d64a1a0932a19f8f4a8055540c03",
    },
    "verdicts": "Each prediction's verdict is exactly `held` or `failed`, decided by its Test. A failed prediction "
                "is reported as failed in `predictions_vs_outcome`, the drafts and the PR body. It causes no re-run, "
                "re-score, relabelling, RULES change or edit to `compare_gt2.py`.",
    "gt2_disclosures": [
        "pre-registered, not blind, not held out; the direction was foreseeable from the committed outputs",
        "same 220 pages; frozen model, prompts, thresholds, Tesseract image and ocr_regex.py",
        f"time and Tesseract figures are carried over from the original timed pass; {SET_ID} pass:run timing rows "
        "are logged but not reported",
        "Tesseract OCR reused after a scratch re-run matched 220 of 220 files (see ocr_reuse)",
        "Azure, EC2 and Anthropic prices as in report.json",
        "thresholds.json was tuned on fixture keys from the unfixed generator and stays frozen",
        "the original corpus-ocr key (94bdc53) is now verifiable only by hash at its commit",
        "corpus/, corpus-holdout/ and the published DocMess scorecard are stale against the fixed generator "
        "(report-only)",
        "a vision re-run is a second stochastic sample",
        "guarded files changed after the fixture rehearsal (commit R): scorecard/ocr-compare/evidence-sets.json, "
        "scripts/evidence_sets.py, scripts/ocr_preflight.py",
    ],
}
AMENDMENTS_GT2: list[dict[str, Any]] = []

_changed = next((k for k in compare_ocr.RULES if RULES_GT2.get(k) != compare_ocr.RULES[k]), None)
if _changed is not None:
    raise SystemExit(f"error: RULES_GT2 changes an original RULES key ({_changed}); compare_ocr copies those at "
                     "import, so the change would be ignored\n  fix: RULES_GT2 may only add its own key")

FIX_GUARD = "nothing is scored until the registry, this file and origin agree; escalate to the orchestrator"


def rules_sha256() -> str:
    return hashlib.sha256(json.dumps(RULES_GT2, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------- G1 to G4


def guard() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """G1 to G4 on the registry as written, then load()'s rules. Returns (this set's entry, every set)."""
    try:
        written = json.loads(Path(evidence_sets.REGISTRY).read_text(encoding="utf-8"))["sets"]
    except (OSError, ValueError, KeyError, TypeError):
        written = []
    entry = next((s for s in written if isinstance(s, dict) and s.get("id") == SET_ID), None)
    if entry is None:
        raise compare_ocr.refuse(f"evidence set {SET_ID} is not registered in {evidence_sets.REL}", FIX_GUARD)
    if entry.get("rules_sha256") != rules_sha256():
        raise compare_ocr.refuse(
            f"RULES_GT2 sha256 {rules_sha256()} != evidence set {SET_ID} rules_sha256 {entry.get('rules_sha256')}",
            FIX_GUARD)
    key = scan_key.manifests_commit()
    if entry.get("manifests_commit") != key:
        raise compare_ocr.refuse(
            f"manifests_commit() {key} != evidence set {SET_ID} manifests_commit {entry.get('manifests_commit')}; "
            "nothing is scored against another key", FIX_GUARD)
    added = evidence_sets.added_by(SET_ID)
    on_origin = added and subprocess.run(
        ["git", "-C", str(REPO), "for-each-ref", "--contains", added, "--format=%(refname)", "refs/remotes/origin/"],
        capture_output=True, text=True).stdout.strip()
    if not on_origin:
        raise compare_ocr.refuse(
            f"commit {added or 'none'} (which registers evidence set {SET_ID}) is not on any origin branch; nothing "
            "is scored before the pre-registration is pushed", FIX_GUARD)
    sets = evidence_sets.load()
    return next(s for s in sets if s["id"] == SET_ID), sets


# ------------------------------------------------------------------------------------ projection


def project(root: Path, tree: Path) -> dict[str, Any]:
    """Step 4: the tree compare_ocr scores. Returns the projected ledger and timing hashes and row counts."""
    slot_of = {rid: slot for slot, rid in RUN_OF.items()}
    for slot, rid in RUN_OF.items():
        shutil.copytree(root / "runs" / rid, tree / "runs" / slot)
    shutil.copytree(root / "ocr", tree / "ocr")
    for name in ("pricing.json", "thresholds.json"):
        if (root / name).is_file():
            shutil.copyfile(root / name, tree / name)

    calls_path = compare_ocr._required(root, "calls.jsonl")
    timing_path = compare_ocr._required(root, "timing.jsonl")
    calls = [{**row, "run_id": slot_of[row["run_id"]]} for row in compare_ocr._read_jsonl(calls_path)
             if row.get("run_id") in slot_of]
    compare_ocr._read_jsonl(timing_path)
    timing = [line for line in timing_path.read_text().splitlines()
              if line.strip() and json.loads(line).get("run_id") not in slot_of]
    out = {}
    for name, lines in (("calls", [json.dumps(row) for row in calls]), ("timing", timing)):
        path = tree / f"{name}.jsonl"
        path.write_text("".join(f"{line}\n" for line in lines))
        out[f"{name}_jsonl_sha256"] = sha256_file(path)
        out[f"{name}_rows"] = len(lines)
    return out


def annotate(code: Any) -> str:
    """A refusal raised on the projection names slots; the second line says which gt2 run each one is."""
    text = str(code)
    first, _, rest = text.partition("\n")
    named = [slot for slot in SLOTS if slot in text] or SLOTS
    note = "  (" + "; ".join(f"{SET_ID} projection: {slot} is {RUN_OF[slot]}" for slot in named) + ")"
    return "\n".join([first, note, *([rest] if rest else [])])


def score(tree: Path, corpus_root: Path, seeds: list[int], fixture: bool) -> tuple[dict[int, dict], dict[str, Any]]:
    """Step 5: compare_ocr's own pipeline on the projection, under the gt2 rules, restored afterwards."""
    saved = compare_ocr.RULES, compare_ocr.AMENDMENTS
    compare_ocr.RULES, compare_ocr.AMENDMENTS = RULES_GT2, AMENDMENTS_GT2
    try:
        manifests, provenance = compare_ocr.load_manifests(corpus_root, seeds, fixture)
        inputs = compare_ocr.read_inputs(tree, corpus_root, seeds, manifests, fixture)
        order = {p: compare_ocr.run_order(inputs["scored_rows"], p, fixture) for p in compare_ocr.MODEL_PIPELINES}
        report = compare_ocr.build_report(tree, corpus_root, seeds, manifests, provenance, inputs, order, fixture)
    except SystemExit as exc:
        raise SystemExit(annotate(exc.code)) from None
    finally:
        compare_ocr.RULES, compare_ocr.AMENDMENTS = saved
    return manifests, report


# ------------------------------------------------------------------------------- step 6 additions


class Scored:
    """Each gt2 run's records and reconcile.score() field rows per seed, folding on, computed once."""

    def __init__(self, root: Path, manifests: dict[int, dict]) -> None:
        self.root, self.manifests = root, manifests
        self._done: dict[tuple[str, int], tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}

    def __call__(self, slot: str, seed: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if (slot, seed) not in self._done:
            rid = RUN_OF[slot]
            records = compare_ocr.load_records(self.root / "runs" / rid / f"{seed}.json", f"runs/{rid}/{seed}.json")
            rows = reconcile.score(self.manifests[seed], copy.deepcopy(records))["fields"]
            self._done[(slot, seed)] = (records, rows)
        return self._done[(slot, seed)]


def payment_terms_outcome(scored: Scored) -> tuple[dict[str, dict[str, int]], dict[str, list[tuple[int, str]]]]:
    """RULES_GT2[SET_ID]["payment_terms_outcome"], per slot; also the (seed, document_id) of each
    matches_key_minus_stop row, for prediction 2."""
    outcome: dict[str, dict[str, int]] = {}
    minus: dict[str, list[tuple[int, str]]] = {}
    for slot in SLOTS:
        counts = {"matches_key": 0, "matches_key_minus_stop": 0, "other": 0, "n": 0}
        minus[slot] = []
        for seed, manifest in sorted(scored.manifests.items()):
            records, _ = scored(slot, seed)
            first: dict[Any, dict[str, Any]] = {}
            for record in records:
                first.setdefault(record.get("document_id"), record)
            for e in scan_key.scan_only(manifest):
                if not e["document_id"] or "payment_terms" not in e["fields"] or e["document_id"] not in first:
                    continue
                key = e["fields"]["payment_terms"]["value"]
                produced = (first[e["document_id"]].get("fields") or {}).get("payment_terms")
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


def wrong_by_field(scored: Scored) -> dict[str, dict[str, int]]:
    """RULES_GT2[SET_ID]["wrong_by_field"]: per slot, wrong + hallucinated field rows per field, scans only."""
    out = {}
    for slot in SLOTS:
        tally: dict[str, int] = {}
        for seed, manifest in sorted(scored.manifests.items()):
            scans = {e["document_id"] for e in scan_key.scan_only(manifest) if e["document_id"]}
            for row in scored(slot, seed)[1]:
                if row["document_id"] in scans and row["outcome"] in ("wrong", "hallucinated"):
                    tally[row["field"]] = tally.get(row["field"], 0) + 1
        out[slot] = dict(sorted(tally.items()))
    return out


def predictions_vs_outcome(scored: Scored, original_of: dict[str, str], outcome: dict[str, dict[str, int]],
                           minus: dict[str, list[tuple[int, str]]]) -> list[dict[str, Any]]:
    """Each registered prediction with its Test applied: the figures behind it and `held` or `failed`."""
    root, seeds = scored.root, sorted(scored.manifests)
    pairs = [(root / "runs" / RUN_OF[REGEX_SLOT] / f"{seed}{suffix}", root / "runs" / original_of[REGEX_SLOT] / f"{seed}{suffix}")
             for seed in seeds for suffix in RUN_FILE_SUFFIXES]
    equal = sum(1 for a, b in pairs if a.is_file() and b.is_file() and sha256_file(a) == sha256_file(b))
    regex_key = outcome[REGEX_SLOT]["matches_key"]

    per_run = {}
    for slot in MODEL_SLOTS:
        not_wrong = []
        for seed, doc in minus[slot]:
            rows = scored(slot, seed)[1]
            cls = next((r["outcome"] for r in rows if r["document_id"] == doc and r["field"] == "payment_terms"), None)
            if cls != "wrong":
                not_wrong.append(f"{seed}/{doc} {cls}")
        n = outcome[slot]["matches_key_minus_stop"]
        per_run[slot] = {"run_id": RUN_OF[slot], "matches_key_minus_stop": n, "reference": REFERENCE[slot],
                         "difference": n - REFERENCE[slot], "not_wrong": not_wrong}
    stops = {slot: outcome[slot]["matches_key_minus_stop"] for slot in MODEL_SLOTS}

    held = [
        equal == len(pairs) and regex_key == 0,
        all(not r["not_wrong"] for r in per_run.values()),
        min(stops[s] for s in VISION_SLOTS) > max(stops[s] for s in OCR_MODEL_SLOTS),
    ]
    figures = [
        {"file_pairs": len(pairs), "equal_sha256": equal, "matches_key": regex_key, "run_id": RUN_OF[REGEX_SLOT]},
        per_run,
        {"matches_key_minus_stop": stops, "vision_min": min(stops[s] for s in VISION_SLOTS),
         "ocr_model_max": max(stops[s] for s in OCR_MODEL_SLOTS)},
    ]
    return [{"prediction": i, "text": p["text"], "test": p["test"], "figures": f, "verdict": "held" if h else "failed"}
            for i, (p, f, h) in enumerate(zip(RULES_GT2[SET_ID]["predictions"], figures, held), 1)]


def finish(report: dict[str, Any], manifests: dict[int, dict], root: Path, entry: dict[str, Any],
           first: dict[str, Any], projection: dict[str, Any]) -> dict[str, Any]:
    """Step 6, on the report compare_ocr built from the projection."""
    original_path = REPO / first["report"]
    if not original_path.is_file():
        raise compare_ocr.refuse(f"{first['report']} is missing (evidence set {first['id']}'s report)",
                                 compare_ocr.FIX_ESCALATE)
    original = json.loads(original_path.read_bytes())

    report["schema"] = f"docmess-ocr-compare-{SET_ID}/1"
    report["registration"] = {"id": SET_ID, "slots": RULES_GT2[SET_ID]["registration"]["slots"],
                              "prereg_commit": evidence_sets.prereg_commit(entry), "tag": f"{BRANCH}-prereg"}
    inputs = report["inputs"]
    inputs["projection"] = projection
    inputs["calls_jsonl_sha256"] = sha256_file(root / "calls.jsonl")
    inputs["timing_jsonl_sha256"] = sha256_file(root / "timing.jsonl")
    inputs["compare_gt2_py_sha256"] = sha256_file(Path(__file__).resolve())
    report["cost"]["spend"] = compare_ocr.spend(compare_ocr._read_jsonl(root / "calls.jsonl"))
    earliest = report["pre_registration"]["earliest_test_row"]
    if earliest is not None:
        earliest["run_id"] = RUN_OF.get(earliest["run_id"], earliest["run_id"])

    scored = Scored(root, manifests)
    outcome, minus = payment_terms_outcome(scored)
    report["payment_terms_outcome"] = outcome
    report["wrong_by_field"] = wrong_by_field(scored)
    original_of = {slot: rid for rid, slot in first["slots"].items()}
    report["predictions_vs_outcome"] = predictions_vs_outcome(scored, original_of, outcome, minus)
    report["original"] = {"report_sha256": sha256_file(original_path), "results": original["results"],
                          "ranking_headline": original["ranking"]["headline"]}
    return report


# ------------------------------------------------------------------------------------------ drafts


def render_report_md(report: dict[str, Any]) -> str:
    """report-gt2.md: the gt2 additions, then compare_ocr's report.md of this report under a slot legend."""
    g = report["rules"][SET_ID]
    on = report["results"]["folding_on"]
    before = report["original"]["results"]["folding_on"]
    words, text = compare_ocr.bucket_words, compare_ocr.cell_text
    L = [
        f"# OCR comparison {SET_ID}: the five pipelines re-scored on the fixed key",
        "",
        f"Rendered from `report-{SET_ID}.json` (`{report['schema']}`) by `scripts/compare_gt2.py`. The key is "
        f"`{g['ground_truth']['manifests_commit']}`, where {g['ground_truth']['rule']}. The original set's figures "
        "are on the original key. Every figure below comes from that file.",
        "",
        f"## {SET_ID} disclosures",
        "",
        *[f"- {d}" for d in g["gt2_disclosures"]],
        "",
        "## Predictions vs outcome",
        "",
        g["verdicts"],
        "",
    ]
    for p in report["predictions_vs_outcome"]:
        L += [f"- Prediction {p['prediction']}: {p['verdict']}. {p['text']}",
              f"  - Test: {p['test']}",
              f"  - Figures: `{json.dumps(p['figures'], sort_keys=True)}`"]
    L += ["", f"## {SET_ID} vs original", "", "Folding on. Each line gives this set's figure, then the original set's.",
          ""]
    for e, o in zip(report["ranking"]["headline"], report["original"]["ranking_headline"]):
        L.append(f"- {words(e['bucket'])}, {compare_ocr.METRIC_WORDS[e['metric']]}, {e['a']} vs {e['b']}: "
                 f"{e['verdict']}; original: {o['verdict']}")
    for slot in SLOTS:
        for bucket in ("1", "overall"):
            for metric in ("field_accuracy", "coverage"):
                L.append(f"- `{slot}` {words(bucket)}, {compare_ocr.METRIC_WORDS[metric]}: "
                         f"{text(on[slot][bucket][metric])}; original {text(before[slot][bucket][metric])}")
    L += ["", "## Wrong answers by field", "", g["wrong_by_field"][0].upper() + g["wrong_by_field"][1:] + ".", ""]
    for slot in SLOTS:
        tally = report["wrong_by_field"][slot]
        L.append(f"- `{slot}` (`{RUN_OF[slot]}`): " + (", ".join(f"`{f}` {n}" for f, n in tally.items()) or "none"))
    L += ["", "## payment_terms outcome", "", g["payment_terms_outcome"], ""]
    for slot in SLOTS:
        o = report["payment_terms_outcome"][slot]
        L.append(f"- `{slot}`: " + ", ".join(f"`{k}` {o[k]}" for k in ("matches_key", "matches_key_minus_stop",
                                                                         "other", "n")))
    L += ["", "## Slot legend", "", "compare_ocr.py's sections below name each run by its slot:", "",
          *[f"- `{slot}` is `{RUN_OF[slot]}`" for slot in SLOTS], "", "---", ""]
    return "\n".join(L) + "\n" + compare_ocr.render_report_md(report)


# ------------------------------------------------------------------------------------- entry point


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=OCR_COMPARE,
                    help="Holds runs/, ocr/, calls.jsonl, timing.jsonl, pricing.json, optionally thresholds.json.")
    ap.add_argument("--corpus-root", type=Path, default=compare_ocr.DEFAULT_CORPUS,
                    help="Holds <seed>/manifest.json, <seed>/scan-pixels.sha256 and MANIFESTS.sha256.")
    ap.add_argument("--seed", type=int, action="append",
                    help="Repeatable. Default: the seeds in <corpus-root>/MANIFESTS.sha256.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Written atomically.")
    ap.add_argument("--draft-dir", type=Path, default=None,
                    help=f"Also render report-{SET_ID}.md and readme-row-{SET_ID}.md here. Must be outside the repo.")
    ap.add_argument("--allow-fixture-seeds", action="store_true",
                    help="Fixture mode: never the committed report.")
    ap.add_argument("--print-rules-sha256", action="store_true",
                    help="Print the sha256 of RULES_GT2 and exit 0, reading no input.")
    ap.add_argument("-q", "--quiet", action="store_true", help="Print nothing on success.")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_rules_sha256:
        print(rules_sha256())
        return 0

    fixture = args.allow_fixture_seeds
    if args.draft_dir is not None and compare_ocr._inside_repo(args.draft_dir):
        raise compare_ocr.refuse(
            f"--draft-dir {args.draft_dir} resolves inside the repo ({args.draft_dir.resolve()})",
            f"drafts are held for review outside git: --draft-dir ../DocMess-wt/docs-draft/{SET_ID}",
        )
    if fixture and args.out.resolve() == DEFAULT_OUT.resolve():
        raise compare_ocr.refuse(
            f"--allow-fixture-seeds would write the committed {compare_ocr._display(DEFAULT_OUT)}",
            "pass --out with a scratch path; a fixture report is never the committed one",
        )
    seeds = sorted(set(args.seed)) if args.seed else None
    if seeds is not None:
        compare_ocr.check_seeds(seeds, fixture)
    else:
        seeds = sorted(set(compare_ocr.default_seeds(args.corpus_root, fixture)))
        compare_ocr.check_seeds(seeds, fixture)

    entry, sets = guard()
    for rid in RUN_OF.values():
        for seed in seeds:
            if not (args.root / "runs" / rid / f"{seed}.json").is_file():
                raise compare_ocr.refuse(f"runs/{rid}/{seed}.json is missing under {compare_ocr._display(args.root)}",
                                         "every run id needs a file for every scored seed; " + compare_ocr.FIX_ESCALATE)

    tree = Path(tempfile.mkdtemp(prefix=f"docmess-compare-{SET_ID}-"))
    try:
        projection = project(args.root, tree)
        manifests, report = score(tree, args.corpus_root, seeds, fixture)
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    report = finish(report, manifests, args.root, entry, sets[0], projection)
    text = json.dumps(report, sort_keys=True, indent=2) + "\n"
    compare_ocr.write_atomic(args.out, text)

    if args.draft_dir is not None:
        written = json.loads(text)
        compare_ocr.write_atomic(args.draft_dir / f"report-{SET_ID}.md", render_report_md(written))
        compare_ocr.write_atomic(args.draft_dir / f"readme-row-{SET_ID}.md", compare_ocr.render_readme_row(written))

    if not args.quiet:
        print(compare_ocr._display(args.out))
        print(f"  set {report['set']} ({SET_ID}), seeds {' '.join(map(str, seeds))}, "
              f"{report['pages']['total']} scanned pages")
        print(f"  rules_sha256 {report['rules_sha256']}")
        for p in report["predictions_vs_outcome"]:
            print(f"  prediction {p['prediction']}: {p['verdict']}")
        for h in report["ranking"]["headline"]:
            print(f"  {h['bucket']:<7} {h['metric']:<14} {h['a']} vs {h['b']}: {h['verdict']}")
        if args.draft_dir is not None:
            print(f"  drafts in {args.draft_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
