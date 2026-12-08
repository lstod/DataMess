#!/usr/bin/env python3
"""Choose Tesseract's page-segmentation mode and layer B's two confidence thresholds, on fixture pages only.

    scripts/tune_thresholds.py --corpus-root $SCRATCH --seed 42 --seed 43 --seed 9001 [--resume]

Layer B (``ocr_regex.py``) turns a Tesseract word confidence into ``high``, ``low`` or
``unreadable`` with two numbers, and Tesseract itself has a layout mode to pick. Both are
choices, and a choice made after looking at a test page is a choice tuned on the test. So this
runs once, before pre-registration commit A, over the three regenerated fixture seeds (66
scanned pages in scratch), and writes everything an offline check needs to recompute it into
``scorecard/ocr-compare/thresholds.json``.

**The order is fixed, so no step is tuned against a later one.**

1. The rules are frozen first. ``rules_sha256_at_sweep`` -- the sha256 of ``scripts/ocr_regex.py``
   -- is recorded before any page is OCRed, and the run refuses if the file changes before
   ``thresholds.json`` is written.
2. PSM sweep. Each candidate in {3, 4, 6, 11} OCRs the 66 pages through ``tesseract_ocr``'s sweep
   mode, into scratch. A PSM's score is the number of declared fields whose rule value
   ``reconcile.matches`` the manifest's, ignoring confidence. The highest wins; a tie goes to 3,
   then to the lowest number.
3. Thresholds, on the chosen PSM only. The population is declared fields where a rule found a
   value; "right" is ``reconcile.matches``. Stage 1 picks ``t_high`` in 0..100 step 5 to minimise
   silent errors (wrong and ``c >= t_high``) plus needless flags (right and ``c < t_high``),
   equally weighted because the Skill scores a needless flag exactly like a wrong value; a tie
   goes to the lowest. Stage 2 holds ``t_high`` and picks ``t_low`` in 0..t_high step 5 to
   minimise right values withheld minus wrong values withheld (``c < t_low``); a tie goes to the
   lowest.

It also writes the chosen PSM's 66 OCR files to ``scorecard/ocr-compare/ocr/<seed>/``, re-runs
the determinism pairs at the chosen PSM into ``tesseract-image.json``, and records the pixel
references and their provenance. ``thresholds.json`` is written once; an existing one is never
overwritten.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_preflight as pf  # noqa: E402
import ocr_regex  # noqa: E402
import reconcile  # noqa: E402
import scan_key  # noqa: E402
import tesseract_ocr  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
RULES = REPO / "scripts" / "ocr_regex.py"
CORPUS_PAGES = REPO / "corpus" / "pages.sha256"
SCHEMA = "docmess-ocr-thresholds/1"
CANDIDATES = (3, 4, 6, 11)
T_HIGH = tuple(range(0, 101, 5))
TUNING_COUNT = 3
BIZDATA_SNAPSHOT = "db98e8ea1b22f5e49fdcccdd8e7a498f9d16bd77"
OUTCOMES = ("correct", "wrong", "over_flagged", "correctly_flagged", "declined", "missed", "hallucinated")
PSM_RULE = "max fields matched; tie -> 3, then lowest"
AGGREGATOR = "min word conf over the value's words"
GRID = {"t_high": "0..100 step 5", "t_low": "0..t_high step 5"}
OBJECTIVE = "stage 1 min(silent+needless), tie lowest t_high; stage 2 min(right_withheld-wrong_withheld), tie lowest t_low"


def fail(line: str) -> None:
    raise SystemExit(line)


def rules_sha256() -> str:
    return pf.sha256_file(RULES)


# ------------------------------------------------------------------------------ pure: tables and choices


def page_key(seed: int, source_file: str) -> str:
    return f"{seed}/{source_file}#1"


def match_table(pages: list[dict[str, Any]], ocr_by_key: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per declared field on each page: the rule's value and c, or nulls where no rule matched."""
    rows = []
    for page in pages:
        entry = page["entry"]
        key = page_key(page["seed"], entry["source_file"])
        ocr = ocr_by_key[key]
        found = ocr_regex.extract(entry["document_type"], ocr) if entry["document_type"] in ocr_regex.RULES else {}
        words = ocr.get("words", [])
        for field, declared in entry["fields"].items():
            hit = found.get(field)
            value = hit["value"] if hit else None
            c = min(words[j]["conf"] for j in hit["word_idx"]) if hit else None
            rows.append(
                {
                    "page": key,
                    "field": field,
                    "declared": declared.get("value"),
                    "value": value,
                    "c": c,
                    "matched": value is not None and reconcile.matches(declared.get("value"), value),
                }
            )
    return rows


def psm_scores(tables: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    return {psm: sum(1 for r in rows if r["matched"]) for psm, rows in tables.items()}


def choose_psm(scores: dict[str, int]) -> int:
    """Highest score; a tie goes to 3, then to the lowest number."""
    best = max(scores.values())
    tied = sorted(int(p) for p, s in scores.items() if s == best)
    return 3 if 3 in tied else tied[0]


def _found(rows: list[dict[str, Any]]) -> list[tuple[float, bool]]:
    return [(r["c"], r["matched"]) for r in rows if r["value"] is not None]


def stage1(rows: list[dict[str, Any]]) -> tuple[int, list[dict[str, int]]]:
    """(t_high, table): min silent + needless over the grid, the lowest t_high on a tie."""
    found = _found(rows)
    table = []
    for t in T_HIGH:
        silent = sum(1 for c, right in found if not right and c >= t)
        needless = sum(1 for c, right in found if right and c < t)
        table.append({"t_high": t, "silent": silent, "needless": needless})
    best = min(table, key=lambda r: (r["silent"] + r["needless"], r["t_high"]))
    return best["t_high"], table


def stage2(rows: list[dict[str, Any]], t_high: int) -> int:
    """t_low <= t_high: min right_withheld - wrong_withheld, the lowest t_low on a tie."""
    found = _found(rows)

    def cost(t: int) -> int:
        withheld = [right for c, right in found if c < t]
        return sum(withheld) - (len(withheld) - sum(withheld))

    return min(range(0, t_high + 1, 5), key=lambda t: (cost(t), t))


def tune(rows: list[dict[str, Any]]) -> tuple[dict[str, int], list[dict[str, int]]]:
    t_high, table = stage1(rows)
    return {"t_high": t_high, "t_low": stage2(rows, t_high)}, table


def fixture_outcomes(pages: list[dict[str, Any]], records: list[dict[str, Any]]) -> dict[str, int]:
    """reconcile's classes over the layer B records at the chosen thresholds.

    Declared fields go through ``reconcile.classify_field``; a static-list field the page does not
    declare is ``declined`` when it carries no value and ``hallucinated`` when it does, as
    ``reconcile.score`` counts it.
    """
    counts = {k: 0 for k in OUTCOMES}
    by_file = {(r["_seed"], r["source_file"]): r for r in records}
    for page in pages:
        entry = page["entry"]
        produced = by_file[(page["seed"], entry["source_file"])]["fields"]
        for field, declared in entry["fields"].items():
            counts[reconcile.classify_field(declared, produced.get(field))] += 1
        for field, out in produced.items():
            if field not in entry["fields"]:
                counts["declined" if out.get("value") is None or out.get("confidence") == "unreadable" else "hallucinated"] += 1
    return counts


# ------------------------------------------------------------------------------ inputs recorded


def pixel_pages(corpus_root: Path, seeds: list[int]) -> dict[str, str]:
    """The 66 references, copied from each seed's scratch scan-pixels.sha256."""
    pages = {}
    for seed in seeds:
        for key, digest in sorted(scan_key.read_pixel_hashes(corpus_root / str(seed) / scan_key.PIXELS_NAME).items()):
            pages[f"{seed}/{key}"] = digest
    return pages


def provenance(corpus_root: Path, seeds: list[int]) -> dict[str, dict[str, Any]]:
    out = {}
    for seed in seeds:
        tree = corpus_root / str(seed)
        entry: dict[str, Any] = {"pages_sha256_sha256": pf.sha256_file(tree / "pages.sha256")}
        if seed == 42:
            entry["equals_corpus_pages_sha256"] = (tree / "pages.sha256").read_bytes() == CORPUS_PAGES.read_bytes()
        entry["scan_pixels_sha256"] = pf.sha256_file(tree / scan_key.PIXELS_NAME)
        out[str(seed)] = entry
    return out


def load_substitutions(path: Path | None) -> list[Any]:
    if path is None or not path.is_file():
        return []
    data = json.loads(path.read_text())
    return data.get("substitutions", []) if isinstance(data, dict) else data


def bizdata_snapshot() -> str:
    root = os.environ.get("DOCMESS_BIZDATA_ROOT")
    if not root:
        fail("error: DOCMESS_BIZDATA_ROOT is unset; point it at a BizData db98e8e tree")
    found = re.search(r"([0-9a-f]{40})", Path(root).name)
    if not found or found.group(1) != BIZDATA_SNAPSHOT:
        fail(f"error: DOCMESS_BIZDATA_ROOT {root} is not the BizData {BIZDATA_SNAPSHOT[:7]} snapshot the fixtures are regenerated from")
    return found.group(1)


# ------------------------------------------------------------------------------ the run


def sweep(ctx: pf.Preflight, work: Path, resume: bool, at_sweep: str, *, sleep: Callable[[float], None] = time.sleep) -> dict[str, dict[str, dict[str, Any]]]:
    """OCR every page at every candidate into work/psm<k>/; {psm: {page key: OCR file}}."""
    ocr: dict[str, dict[str, dict[str, Any]]] = {}
    for psm in CANDIDATES:
        out = work / f"psm{psm}"
        n = tesseract_ocr.ocr_pages(ctx, psm, f"sweep{psm}", out, resume, sleep=sleep)
        print(f"sweep psm {psm}: {n} pages OCRed, {len(ctx.pages) - n} reused -> {out}")
        frozen(at_sweep, "the sweep")
        ocr[str(psm)] = {
            page_key(p["seed"], p["entry"]["source_file"]): json.loads(pf.ocr_file(out, p["seed"], p["entry"]["source_file"]).read_text())
            for p in ctx.pages
        }
    return ocr


def frozen(at_sweep: str, when: str) -> None:
    now = rules_sha256()
    if now != at_sweep:
        fail(f"error: scripts/ocr_regex.py changed during {when} (sha256 {now} != rules_sha256_at_sweep {at_sweep}); thresholds.json not written")


def main(argv: list[str] | None = None, *, sleep: Callable[[float], None] = time.sleep) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus-root", type=Path, required=True, help="The scratch fixture tree, with scan-pixels.sha256 per seed.")
    ap.add_argument("--seed", type=int, action="append", required=True, help="The three tuning seeds (42 and two more).")
    ap.add_argument("--sweep", action="store_true", help="The default and only mode; accepted for the spec's spelling.")
    ap.add_argument("--work", type=Path, help="Where the sweep's OCR files go (scratch). Default <corpus-root>/sweep.")
    ap.add_argument("--resume", action="store_true", help="Reuse sweep OCR files already in --work.")
    ap.add_argument("--substitutions", type=Path, help="Seed substitutions recorded at regeneration. Default $X/substitutions.json if present.")
    args = ap.parse_args(argv)

    seeds = list(dict.fromkeys(args.seed))
    if len(seeds) != TUNING_COUNT or 42 not in seeds:
        ap.error(f"tuning takes exactly {TUNING_COUNT} seeds, 42 among them; got {seeds}")
    at_sweep = rules_sha256()
    print(f"rules_sha256_at_sweep {at_sweep}")
    snapshot = bizdata_snapshot()
    subs_path = args.substitutions or (Path(os.environ["X"]) / "substitutions.json" if os.environ.get("X") else None)
    substitutions = load_substitutions(subs_path)
    if pf.THRESHOLDS.exists():
        fail(f"error: {pf.display(pf.THRESHOLDS)} exists; it is written once, before commit A, and never overwritten")
    for seed in seeds:
        if (pf.OCR_DIR / str(seed)).exists():
            fail(f"error: {pf.display(pf.OCR_DIR / str(seed))} exists; the tuning OCR files are written once")

    ctx = pf.preflight("tuning", "tesseract", seeds, args.corpus_root, None, args.resume, "sweep")
    work = args.work or Path(args.corpus_root) / "sweep"
    ocr = sweep(ctx, work, args.resume, at_sweep, sleep=sleep)

    tables = {psm: match_table(ctx.pages, ocr[psm]) for psm in ocr}
    scores = psm_scores(tables)
    chosen = choose_psm(scores)
    thresholds, table = tune(tables[str(chosen)])
    frozen(at_sweep, "tuning")

    entries = {p["seed"]: [] for p in ctx.pages}
    for p in ctx.pages:
        entries[p["seed"]].append(p["entry"])
    records = []
    for seed, seed_entries in entries.items():
        by_file = {e["source_file"]: ocr[str(chosen)][page_key(seed, e["source_file"])] for e in seed_entries}
        recs, _ = ocr_regex.build_records(seed_entries, by_file, thresholds)
        records += [{**r, "_seed": seed} for r in recs]
    outcomes = fixture_outcomes(ctx.pages, records)

    for p in ctx.pages:
        src = pf.ocr_file(work / f"psm{chosen}", p["seed"], p["entry"]["source_file"])
        dst = pf.ocr_file(pf.OCR_DIR, p["seed"], p["entry"]["source_file"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    tesseract_ocr.determinism(ctx, chosen, sleep=sleep)
    frozen(at_sweep, "tuning")

    image = tesseract_ocr.image_record().get("image_id")
    result = {
        "schema": SCHEMA,
        "written_at": pf.utc_ms(time.time_ns()),
        "tuning_seeds": seeds,
        "substitutions": substitutions,
        "bizdata_snapshot": snapshot,
        "provenance": provenance(ctx.corpus_root, seeds),
        "pages": pixel_pages(ctx.corpus_root, seeds),
        "image_id": image,
        "rules_sha256_at_sweep": at_sweep,
        "rules_sha256": rules_sha256(),
        "psm": {
            "candidates": list(CANDIDATES),
            "rule": PSM_RULE,
            "chosen": chosen,
            "scores": scores,
            "tsv_sha256": {psm: {k: o["tsv_sha256"] for k, o in pages.items()} for psm, pages in ocr.items()},
            "match_table": tables,
        },
        "aggregator": AGGREGATOR,
        "grid": GRID,
        "objective": OBJECTIVE,
        "thresholds": thresholds,
        "table": table,
        "fixture_outcomes": outcomes,
        "field_lists": {k: list(v) for k, v in ocr_regex.FIELD_LISTS.items()},
    }
    pf.write_json(pf.THRESHOLDS, result)
    if rules_sha256() != at_sweep:
        pf.THRESHOLDS.unlink()
        frozen(at_sweep, "the write of thresholds.json")
    print("OK")
    print(f"psm chosen {chosen}; scores {json.dumps(scores)}")
    print(f"thresholds {json.dumps(thresholds)}; fixture outcomes {json.dumps(outcomes)}")
    print(f"{pf.display(pf.THRESHOLDS)}: {len(result['pages'])} pages; {pf.display(pf.OCR_DIR)}: {len(ctx.pages)} OCR files at psm {chosen}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
