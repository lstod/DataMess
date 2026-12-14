#!/usr/bin/env python3
"""Sign check v2, as assertions.

    scripts/check_sign_v2.py            every label
    scripts/check_sign_v2.py -v         print the passing assertions too

``sign_check_v2`` in the Skill's ``validate.py`` runs round 3's ``sign_check`` unchanged and then
part A+: a ``low`` retainer credit the invoice's own arithmetic confirms, beside an unflagged
subtotal and net, becomes ``high``. The labels:

    function    A+ and every case where it must not fire, on synthetic invoices; round 3's functions
                keep their text; every output passes the validator; the input is never mutated
    property    5,000 seeded random records: v2's output is v1's except on its A+ changes, and A+
                clears exactly the records that meet its precondition
    cli         the --sign-check refusals, the +sign-check-v2 fingerprint, the two summary lines,
                stale output removed on a breach
    skill       SKILL.md runs the check and hands in checked.json, the harness prompts don't move,
                the zip equals the directory
    refusals    sign_check_v2.py and compare_gt2c.py refuse, on synthetic run directories only
    frozen      round 3's evidence, the rules, the files not to be edited, AC-38's paths
    prereg      sign-check-v2-prereg.json against RULES_SIGN_V2 and the tag (skipped before it exists)
    derived     every runs/gt2c-* file is what the tag's function makes of its gt2 source
                (skipped while there are none)
    recount     report-gt2c.json's parts, cleared flags, transitions, class counts and verdicts,
                recounted here without compare_gt2c.py's counting (skipped while there is no report)

Before the tag is pushed, nothing here applies the rule to a gt2, gt2s or scorecard file, and
nothing reads a reason string from one.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import random
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_sign import FakeGit, credit, field, invoice, listing, patched, random_record, refused, sha, valid  # noqa: E402
from checks import Checks, base_parser, run  # noqa: E402

import compare_gt2  # noqa: E402
import compare_gt2c  # noqa: E402
import compare_gt2s  # noqa: E402
import compare_ocr  # noqa: E402
import reconcile  # noqa: E402
import scan_key  # noqa: E402
import sign_check_v2 as applier  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO / "skills" / "extract-to-schema"
SKILL_MD = SKILL_DIR / "SKILL.md"
ZIP = REPO / "skills" / "extract-to-schema.zip"
VALIDATOR = SKILL_DIR / "scripts" / "validate.py"
OCR_COMPARE = REPO / "scorecard" / "ocr-compare"
BASE = "7cb72936881a9b71c61c2625eb0a46c5ba614cc3"
ROUND3_TAG = "sign-check-prereg"
ROUND3_COMMIT = "432c2a42693667ea106c583eb8fdff6e7b328178"
SLOTS = list(compare_gt2.SLOTS)
BUCKETS = ["overall", "1", "2", "7", "8"]
CLASSES = compare_ocr.CLASSES
COMMAND = "python scripts/validate.py --sign-check checked.json extractions.json"
RECOUNT_LINE = ("AC-12: recount agrees with report-gt2c.json (parts, cleared, cleared_wrong, A+ transitions, class "
                "counts, gt2/gt2s cells, verdicts)")
B_NOTE = ("sign check B: subtotal 50189.52 less 7264.77 is not net 42942.75, and neither is subtotal plus 7264.77; "
          "check all three figures")
C_NOTE = ("sign check C: a retainer credit on an invoice is never positive, and the arithmetic cannot be checked "
          "because net_amount is not read")
NOT_EDITED = ["scripts/compare_gt2.py", "scripts/compare_ocr.py", "scripts/reconcile.py",
              "scorecard/ocr-compare/evidence-sets.json", "scorecard/scores.jsonl", "schema/",
              "scorecard/ocr-compare/prompts/"]
AC38_PATHS = ["corpus/", "corpus-holdout/", "scorecard/scores.jsonl", "skills/", "scripts/reconcile.py",
              "scripts/degrade.py"]
CHANGED_SKILL_PATHS = ["skills/extract-to-schema/scripts/validate.py", "skills/extract-to-schema/SKILL.md",
                       "skills/extract-to-schema.zip"]

sys.path.insert(0, str(SKILL_DIR / "scripts"))
import validate  # noqa: E402


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


def figure(fields: dict, name: str) -> Any:
    f = fields.get(name)
    if not isinstance(f, dict) or f.get("confidence") == "unreadable" or f.get("value") is None:
        return None
    x = reconcile.as_decimal(f["value"])
    return x if x is not None and x.is_finite() else None


def a_plus_applies(record: dict) -> bool:
    """§4.1's precondition, written again here, on a record after round 3's parts."""
    if not isinstance(record, dict) or record.get("document_type") != "invoice":
        return False
    fields = record.get("fields")
    if not isinstance(fields, dict) or not isinstance(fields.get("retainer_credit"), dict):
        return False
    if fields["retainer_credit"].get("confidence") != "low":
        return False
    s, c, n = (figure(fields, x) for x in ("subtotal", "retainer_credit", "net_amount"))
    if s is None or c is None or n is None:
        return False
    if any(fields[x].get("confidence") in ("low", "unreadable") for x in ("subtotal", "net_amount")):
        return False
    return s - abs(c) == n


# ------------------------------------------------------------------------------------------ function


def function_sources(source: str) -> dict[str, str]:
    tree = ast.parse(source)
    return {n.name: ast.get_source_segment(source, n) for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name in ("parse_money", "_figure", "sign_check")}


def check_function(checks: Checks) -> None:
    at_tag = git("show", f"{ROUND3_TAG}:{applier.VALIDATE}").stdout
    mine, theirs = function_sources(VALIDATOR.read_text()), function_sources(at_tag)
    checks.add("AC-1: parse_money, _figure and sign_check have the same source text as at sign-check-prereg",
               len(theirs) == 3 and mine == theirs, sorted(k for k in theirs if mine.get(k) != theirs[k]))
    checks.add("AC-1: SIGN_CHECK_RULES is 'sign-check-v2' and sign_check_v2 exists",
               getattr(validate, "SIGN_CHECK_RULES", None) == "sign-check-v2" and callable(getattr(validate, "sign_check_v2", None)), "")
    tree = ast.parse(VALIDATOR.read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    foreign = sorted(m for m in imported if m not in sys.stdlib_module_names and m != "jsonschema")
    checks.add("AC-1: validate.py imports only the standard library and jsonschema", not foreign, foreign)

    fn = validate.sign_check_v2
    outputs: list[dict[str, Any]] = []
    cleared: list[dict[str, Any]] = []

    def one(record: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        before = copy.deepcopy(record)
        out, changes = fn([record], parse=reconcile.as_decimal)
        checks.add(f"the input is not mutated ({record['document_id']})", record == before, "")
        outputs.append(out[0])
        return out[0], changes

    note = "confirmed by arithmetic: subtotal 50189.52 less 7264.77 is net 42924.75"
    r = invoice(c=field("-7264.77", "low", "r"))
    out, changes = one(r)
    cleared.append(out)
    checks.add("AC-2: A+ on the spec example: -7264.77 high, evidence kept, no reason",
               credit(out) == {"value": "-7264.77", "confidence": "high", "evidence": "page 1, totals block"}, credit(out))
    checks.add("AC-2: A+ records one change with every key, the note and reason_before", changes == [{
        "index": 0, "source_file": "scan_x.pdf", "document_id": "INV-1", "part": "A+", "field": "retainer_credit",
        "value_before": "-7264.77", "value_after": "-7264.77", "confidence_before": "low", "confidence_after": "high",
        "note": note, "reason_before": "r"}], changes)
    checks.add("AC-2: nothing but the credit changes", {k: v for k, v in out["fields"].items() if k != "retainer_credit"}
               == {k: v for k, v in r["fields"].items() if k != "retainer_credit"}, "")
    out, changes = one(invoice(c=field("7264.77", "low", "smudged")))
    cleared.append(out)
    checks.add("AC-2: a positive low credit gets A then A+, ending -7264.77 high",
               [c["part"] for c in changes] == ["A", "A+"] and credit(out)["value"] == "-7264.77"
               and credit(out)["confidence"] == "high" and changes[1]["reason_before"] == "smudged", changes)
    out, changes = one(invoice(c=field("-7264.77", "low", "smudged")))
    checks.add("AC-2: an already negative low credit gets A+ only", [c["part"] for c in changes] == ["A+"], changes)

    low, unread = field("50189.52", "low", "faint"), field(None, "unreadable")
    lc = field("-7264.77", "low", "r")
    cases = [
        ("the subtotal is low", invoice(s=low, c=lc)),
        ("the subtotal is unreadable", invoice(s=unread, c=lc)),
        ("the net is low", invoice(n=field("42924.75", "low", "faint"), c=lc)),
        ("the net is unreadable", invoice(n=unread, c=lc)),
        ("the subtotal is missing", invoice(s=None, c=lc)),
        ("the net is missing", invoice(n=None, c=lc)),
        ("the subtotal is not a finite amount", invoice(s="nan", c=lc)),
        ("the net is not money", invoice(n="see over", c=lc)),
        ("the credit is high", invoice(c="-7264.77")),
        ("the credit is unreadable", invoice(c=unread)),
        ("the record is not an invoice", invoice(c=lc, doc_type="statement")),
    ]
    for label, record in cases:
        try:
            out, changes = one(record)
            checks.add(f"AC-3: no A+ when {label}", not any(c["part"] == "A+" for c in changes)
                       and credit(out).get("confidence") == record["fields"].get("retainer_credit", {}).get("confidence"),
                       changes)
        except Exception as exc:  # noqa: BLE001 - a crash is the failure being tested for
            checks.add(f"AC-3: no A+ when {label}", False, f"{type(exc).__name__}: {exc}")
    out, changes = one(invoice(n="42942.75", c=lc))
    checks.add("AC-3: figures that don't reconcile get B, not A+",
               [c["part"] for c in changes] == ["B"] and credit(out)["confidence"] == "low", changes)

    out, changes = one(invoice("10.000,00", field("1.234,56", "low", "faint"), "8.765,44"))
    checks.add("AC-4: a 1.234,56 invoice gets A then A+ with value -1234.56",
               [c["part"] for c in changes] == ["A", "A+"] and credit(out) == {
                   "value": "-1234.56", "confidence": "high", "evidence": "page 1, totals block"}, credit(out))

    out, changes = one(invoice(n="42942.75", c=field("7264.77", "low", B_NOTE)))
    checks.add("AC-5: a low credit already carrying the exact B note gets no change", not changes and credit(out)["reason"] == B_NOTE, changes)
    out, changes = one(invoice(n=None, c=field("7264.77", "low", C_NOTE)))
    checks.add("AC-5: a low credit already carrying the exact C note gets no change", not changes and credit(out)["reason"] == C_NOTE, changes)
    batch = [invoice(c=field("7264.77", "low", "x")), invoice(n="42942.75"), invoice(n=None), invoice(c=lc),
             invoice(c=lc, doc_type="remittance")]
    once, first = fn(batch, parse=reconcile.as_decimal)
    twice, second = fn(once, parse=reconcile.as_decimal)
    checks.add("AC-5: a second pass records no changes and changes nothing", twice == once and not second, second)
    checks.add("AC-5: changes are stably sorted by index, A before A+",
               [(c["index"], c["part"]) for c in first] == [(0, "A"), (0, "A+"), (1, "B"), (2, "C"), (3, "A+")], first)
    checks.add("the default parser gives the same result as reconcile.as_decimal", fn(batch) == (once, first), "")

    problems = valid(outputs + once)
    checks.add("AC-6: every output above passes the extended validator", not problems and len(outputs) > 15,
               problems[:2] or f"{len(outputs) + len(once)} records")
    checks.add("AC-6: a cleared credit has the high shape (value, confidence, evidence; no reason)",
               all(set(credit(o)) == {"value", "confidence", "evidence"} for o in cleared), "")


# ------------------------------------------------------------------------------------------ property


def check_property(checks: Checks) -> None:
    rng = random.Random(20261214)
    records = [random_record(rng) for _ in range(5000)]
    for r in records:
        roll = rng.random()
        if roll < 0.3 and isinstance(r["fields"].get("retainer_credit"), dict) and r["fields"]["retainer_credit"].get("confidence") == "high":
            r["fields"]["retainer_credit"] = field(r["fields"]["retainer_credit"]["value"], "low", rng.choice(["faint", "minus?", "which line"]))
    before = copy.deepcopy(records)
    v1, c1 = validate.sign_check(records, parse=reconcile.as_decimal)
    v2, c2 = validate.sign_check_v2(records, parse=reconcile.as_decimal)
    checks.add("AC-7: the property input is not mutated", records == before, "")
    plus = {c["index"]: c for c in c2 if c["part"] == "A+"}
    other = [i for i in range(len(records)) if i not in plus and v1[i] != v2[i]]
    checks.add("AC-7: v2's output equals v1's except on A+ changes", not other, other[:5] or f"{len(plus)} A+ changes")
    bad = []
    for i, c in plus.items():
        a, b = credit(v1[i]), credit(v2[i])
        rest_equal = {k: v for k, v in v1[i].items() if k != "fields"} == {k: v for k, v in v2[i].items() if k != "fields"} \
            and {k: v for k, v in v1[i]["fields"].items() if k != "retainer_credit"} == \
            {k: v for k, v in v2[i]["fields"].items() if k != "retainer_credit"}
        if not (a_plus_applies(v1[i]) and rest_equal and a.get("confidence") == "low"
                and b == {k: v for k, v in {**a, "confidence": "high"}.items() if k != "reason"}
                and c["reason_before"] == a.get("reason") and c["value_before"] == c["value_after"] == a["value"]):
            bad.append(i)
    checks.add("AC-7: each A+ moves low to high, removes only reason, and meets the precondition", not bad, bad[:5])
    missed = [i for i, r in enumerate(v1) if a_plus_applies(r) and i not in plus]
    checks.add("AC-7: every record of v1's output that meets the precondition is cleared", not missed, missed[:5])
    order = [c for c in c1] + [c for c in c2 if c["part"] == "A+"]
    checks.add("AC-7: v2's changes are v1's then A+'s, stably sorted by index",
               c2 == sorted(order, key=lambda c: c["index"]), "")
    changed = sorted({i for i, (b, a) in enumerate(zip(before, v2)) if b != a})
    problems = [p for i in changed for p in valid([v2[i]])]
    checks.add("AC-7: every changed record validates", not problems, problems[:2])
    checks.add("AC-7: the seed exercises A+ and every round 3 part",
               len(plus) > 100 and all(sum(1 for c in c1 if c["part"] == p) > 50 for p in "ABC"),
               {p: sum(1 for c in c2 if c["part"] == p) for p in ("A", "A+", "B", "C")})


# ----------------------------------------------------------------------------------------------- cli


def validate_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(VALIDATOR), *args], capture_output=True, text=True)


def check_cli(checks: Checks) -> None:
    with tempfile.TemporaryDirectory(prefix="docmess-sign-v2-cli-") as tmp:
        t = Path(tmp)
        records = [invoice(c=field("7264.77", "low", "faint")), invoice(n="42942.75"), invoice(c=field("-7264.77", "low", "r")),
                   invoice(doc_type="remittance")]
        src = t / "in.json"
        src.write_text(json.dumps(records))
        (t / "sub").mkdir()
        (t / "link.json").symlink_to(src)
        changes_named = t / "out.json.changes.json"
        changes_named.write_text(json.dumps(records))
        same = "--sign-check OUT is the input file"
        for label, path, out, words in (
            ("the same path", src, src, same),
            ("another spelling of it", src, t / "sub" / ".." / "in.json", same),
            ("a symlink to it", src, t / "link.json", same),
            ("PATH being OUT.changes.json", changes_named, t / "out.json", "is the change list --sign-check OUT would write"),
        ):
            before = {p: p.read_bytes() for p in t.iterdir() if p.is_file()}
            names = listing(t)
            done = validate_cli(str(path), "--sign-check", str(out))
            after = {p: p.read_bytes() for p in t.iterdir() if p.is_file()}
            checks.add(f"AC-8: refuses {label}, exit 1, writes and removes nothing",
                       done.returncode == 1 and words in done.stderr and listing(t) == names and after == before,
                       done.stderr.strip()[-120:])
        changes_named.unlink()

        out = t / "out.json"
        done = validate_cli(str(src), "--sign-check", str(out))
        lines = done.stdout.strip().splitlines()
        expect, changes = validate.sign_check_v2(records)
        checks.add("AC-8: with the flag the first line names +sign-check-v2",
                   lines[:1] == [f"docmess-validate/1 +sign-check-v2  4 records  {src}"], lines[:1])
        checks.add("AC-8: the sign-check-v2 line, then round 3's line last",
                   done.returncode == 0 and lines[-2:] == [
                       f"sign-check-v2: A+ 2 cleared (confirmed by arithmetic); 4 changes in {out}.changes.json",
                       f"sign-check: 2 changes (A 1, B 1, C 0) -> {out}"], lines[-2:])
        checks.add("AC-8: OUT and OUT.changes.json equal sign_check_v2's",
                   json.loads(out.read_text()) == expect and json.loads(Path(f"{out}.changes.json").read_text()) == changes, "")
        done = validate_cli(str(src))
        checks.add("AC-8: without the flag the fingerprint line is unchanged and no sign-check line is printed",
                   done.returncode == 0 and done.stdout.splitlines()[0] == f"docmess-validate/1  4 records  {src}"
                   and "sign-check" not in done.stdout, done.stdout.splitlines()[:1])

        bad = t / "bad.json"
        bad.write_text(json.dumps([{**invoice(), "document_type": "receipt"}]))
        fresh = t / "fresh.json"
        done = validate_cli(str(bad), "--sign-check", str(fresh))
        checks.add("AC-8: a breach exits 1 and writes no OUT", done.returncode == 1 and not fresh.exists()
                   and not Path(f"{fresh}.changes.json").exists(), done.returncode)
        done = validate_cli(str(bad), "--sign-check", str(out))
        checks.add("AC-8: a breach removes a stale OUT and OUT.changes.json, a line for each",
                   done.returncode == 1 and not out.exists() and not Path(f"{out}.changes.json").exists()
                   and f"sign-check-v2: not applied; removed stale {out}" in done.stdout
                   and f"sign-check-v2: not applied; removed stale {out}.changes.json" in done.stdout,
                   done.stdout.strip()[-160:])


# --------------------------------------------------------------------------------------------- skill


def check_skill(checks: Checks) -> None:
    now = SKILL_MD.read_text().splitlines()
    base = git("show", f"{BASE}:skills/extract-to-schema/SKILL.md").stdout.splitlines()
    moved = [i + 1 for i, (a, b) in enumerate(zip(base, now)) if a != b]
    checks.add("AC-18: SKILL.md differs from 7cb7293 only in lines 155 to 166",
               len(now) == len(base) and moved and all(155 <= i <= 166 for i in moved), moved)
    text = SKILL_MD.read_text()
    for needle in (COMMAND, "checked.json", "checked.json.changes.json", "+sign-check-v2", "sign-check-v2:", "workbook"):
        checks.add(f"AC-18: SKILL.md contains {needle!r}", needle in text, "")
    checks.add("AC-18: line 153 is the heading, 167 blank, 168 '## Do not'",
               now[152].startswith("## Validate before you hand anything back") and now[166] == "" and now[167].startswith("## Do not"), "")
    done = subprocess.run([sys.executable, "-c",
                           "import sys,pathlib;sys.path.insert(0,'scripts');import vision_extract as v;b=v.build_prompts();"
                           "bad=[n for n in ['vision-system.md','ocr-model-system.md','vision-user.txt','ocr-model-user.txt'] "
                           "if pathlib.Path('scorecard/ocr-compare/prompts',n).read_text()!=b[n]];print(bad)"],
                          capture_output=True, text=True, cwd=REPO)
    checks.add("AC-18: vision_extract.build_prompts() equals the four committed prompt files",
               done.returncode == 0 and done.stdout.strip() == "[]", (done.stdout + done.stderr).strip()[-160:])
    done = subprocess.run(["bash", str(REPO / "scripts" / "package_skill.sh"), "extract-to-schema"],
                          capture_output=True, text=True, cwd=REPO)
    checks.add("AC-18: package_skill.sh extract-to-schema exits 0", done.returncode == 0, done.stderr.strip()[-160:])

    tracked = git("ls-files", "skills/extract-to-schema/").stdout.split()
    want = {p.replace("skills/", "", 1): (REPO / p).read_bytes() for p in tracked}
    if not checks.add("AC-19: skills/extract-to-schema.zip is kept", ZIP.is_file(), ""):
        return
    with zipfile.ZipFile(ZIP) as z:
        names = z.namelist()
        have = {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}
    checks.add("AC-19: the zip's file entries are the tracked Skill files, byte for byte", have == want,
               sorted(set(have) ^ set(want))[:4] or [n for n in want if have.get(n) != want[n]][:4])
    checks.add("AC-19: no __MACOSX, .DS_Store or __pycache__ entry",
               not [n for n in names if any(x in n for x in ("__MACOSX", ".DS_Store", "__pycache__"))], "")


# ------------------------------------------------------------------------------------------ refusals


def synthetic_root(tmp: Path) -> Path:
    root = tmp / "root"
    d = root / "runs" / "gt2-vision-1"
    d.mkdir(parents=True)
    records = [invoice(c=field("7264.77", "low", "faint")), invoice(n=None), invoice(doc_type="remittance")]
    (d / "1.json").write_text(applier.dump(records))
    (d / "1.failures.json").write_text("[]\n")
    (d / "run.json").write_text('{"run_id": "gt2-vision-1"}\n')
    return root


def check_refusals(checks: Checks) -> None:
    a = "a" * 40
    tag = applier.TAG
    remote_ok = lambda: f"{a}\trefs/tags/{tag}\n{a}\trefs/tags/{tag}^{{}}\n"  # noqa: E731
    cases = [
        ("the tag is missing locally", FakeGit(tag=None), remote_ok),
        ("the tag is elsewhere on origin", FakeGit(), lambda: f"{'b' * 40}\trefs/tags/{tag}^{{}}\n"),
        ("the tag is not on origin at all", FakeGit(), lambda: ""),
        ("the tag commit is on no origin branch", FakeGit(branches=""), remote_ok),
        ("validate.py differs from the tag", FakeGit(dirty=(applier.VALIDATE,)), remote_ok),
        ("sign_check_v2.py differs from the tag", FakeGit(dirty=("scripts/sign_check_v2.py",)), remote_ok),
        ("compare_gt2c.py differs from the tag", FakeGit(dirty=("scripts/compare_gt2c.py",)), remote_ok),
    ]
    for label, fake, remote in cases:
        with patched(applier, git=fake, ls_remote=remote):
            why = refused(applier.guard)
            checks.add(f"AC-10: sign_check_v2.py refuses when {label}", why is not None, why)
    with patched(applier, git=FakeGit(), ls_remote=remote_ok):
        checks.add("AC-10: sign_check_v2.py's guard passes when everything holds (control)", applier.guard() == a, "")

    with tempfile.TemporaryDirectory(prefix="docmess-sign-v2-refuse-") as tmp:
        root = synthetic_root(Path(tmp))
        with patched(applier, guard=lambda: a):
            before = listing(root)
            why = refused(lambda: applier.main(["--root", str(root), "--run", "vision-1"]))
            checks.add("AC-10: sign_check_v2.py refuses a source that is not a gt2 run", why is not None and listing(root) == before, why)
            (root / "runs" / "gt2c-vision-1").mkdir()
            before = listing(root)
            why = refused(lambda: applier.main(["--root", str(root), "--run", "gt2-vision-1"]))
            checks.add("AC-10: sign_check_v2.py refuses when the output directory exists", why is not None and listing(root) == before, why)
            (root / "runs" / "gt2c-vision-1").rmdir()

        stamp = {"tag": tag, "tag_commit": a, "rules_sha256": compare_gt2c.rules_sha256(),
                 "validate_py_sha256": "x", "sign_check_v2_py_sha256": "y"}
        parts = applier.write_run(root, "gt2-vision-1", validate.sign_check_v2, stamp)
        dst = root / "runs" / "gt2c-vision-1"
        texts, _ = applier.derive(root / "runs" / "gt2-vision-1", validate.sign_check_v2)
        checks.add("write_run (synthetic): checked seed file, byte copies, sidecar",
                   parts == {"A": 1, "A+": 1, "B": 0, "C": 1} and (dst / "1.json").read_text() == texts["1.json"]
                   and (dst / "1.failures.json").read_bytes() == b"[]\n" and (dst / "run.json").is_file()
                   and json.loads((dst / applier.SIDECAR).read_text())["schema"] == "docmess-sign-check-v2/1", parts)

        slots = {"vision-1": "gt2-vision-1"}
        with patched(compare_gt2c, SLOTS=["vision-1"], SOURCE_OF=slots, DERIVED_OF={"vision-1": "gt2c-vision-1"}):
            ok = refused(lambda: compare_gt2c.guard_runs(root, a, validate.sign_check_v2))
            checks.add("compare_gt2c S4/S5 pass on a faithful synthetic gt2c run (control)", ok is None, ok)
            why = refused(lambda: compare_gt2c.guard_runs(root, "c" * 40, validate.sign_check_v2))
            checks.add("AC-10: compare_gt2c S4 refuses a sign-check-v2.json naming another tag commit", why is not None and "S4" in why, why)
            text = (dst / "1.json").read_text()
            (dst / "1.json").write_text(text.replace('"high"', '"low"', 1))
            why = refused(lambda: compare_gt2c.guard_runs(root, a, validate.sign_check_v2))
            checks.add("AC-10: compare_gt2c S5 refuses an edited gt2c seed file", why is not None and "S5" in why, why)
            (dst / "1.json").write_text(text)
            (dst / "1.failures.json").write_text("[1]\n")
            why = refused(lambda: compare_gt2c.guard_runs(root, a, validate.sign_check_v2))
            checks.add("AC-10: compare_gt2c S5 refuses a gt2c file that is not a byte copy", why is not None and "S5" in why, why)

        prereg = Path(tmp) / "prereg.json"
        good = compare_gt2c.rules_sha256()
        for label, fake, remote, rules in (
            ("S1 the tag is missing", FakeGit(tag=None), remote_ok, good),
            ("S1 the tag is elsewhere on origin", FakeGit(), lambda: f"{'b' * 40}\trefs/tags/{tag}\n", good),
            ("S2 the prereg file records another rules sha", FakeGit(), remote_ok, "0" * 64),
            ("S2 the prereg file differs from the tag", FakeGit(dirty=(applier.PREREG,)), remote_ok, good),
            ("S3 compare_gt2c.py differs from the tag", FakeGit(dirty=("scripts/compare_gt2c.py",)), remote_ok, good),
            ("S3 sign_check_v2.py differs from the tag", FakeGit(dirty=("scripts/sign_check_v2.py",)), remote_ok, good),
        ):
            prereg.write_text(json.dumps({"rules_sha256": rules}))
            with patched(applier, git=fake, ls_remote=remote), patched(compare_gt2c, PREREG=prereg):
                why = refused(compare_gt2c.guard_tag)
                checks.add(f"AC-10: compare_gt2c {label}", why is not None and label[:2] in why, why)
        prereg.write_text(json.dumps({"rules_sha256": good}))
        with patched(applier, git=FakeGit(), ls_remote=remote_ok), patched(compare_gt2c, PREREG=prereg):
            checks.add("compare_gt2c S1-S3 pass when everything holds (control)", compare_gt2c.guard_tag() == a, "")

        inside = REPO / "scorecard" / "x.json"
        for mode in ("--scorecard-report-only", "--rehearse-identity"):
            why = refused(lambda: compare_gt2c.main([mode, "--out", str(inside)]))
            checks.add(f"AC-10: compare_gt2c {mode} refuses an --out inside the repo", why is not None and not inside.exists(), why)


# ------------------------------------------------------------------------------- frozen, prereg, derived


def combined(pattern: str) -> tuple[int, str]:
    files = sorted(git("ls-files", pattern).stdout.split())
    return len(files), hashlib.sha256("".join(f"{sha(REPO / p)}  {p}\n" for p in files).encode()).hexdigest()


def check_frozen(checks: Checks) -> None:
    pinned = compare_gt2c.RULES_SIGN_V2["frozen"]
    for name, digest in pinned.items():
        if isinstance(digest, str) and "/" in name and not name.startswith("tag"):
            checks.add(f"AC-13: {name} is byte-identical to the pinned hash", sha(REPO / name) == digest, sha(REPO / name)[:16])
    for key, pattern in (("gt2_runs", "scorecard/ocr-compare/runs/gt2-*"), ("gt2s_runs", "scorecard/ocr-compare/runs/gt2s-*")):
        n, h = combined(pattern)
        checks.add(f"AC-13: the {pinned[key]['files']} {key.split('_')[0]} run files are byte-identical",
                   n == pinned[key]["files"] and h == pinned[key]["combined_sha256"], f"{n} files, {h[:16]}")
    checks.add("AC-13: RULES_GT2, compare_ocr.RULES and RULES_SIGN are unchanged",
               (compare_gt2.rules_sha256(), compare_ocr.rules_sha256(), compare_gt2s.rules_sha256()) == (
                   "1845b1263427f19ce6610477a1f3b60259053785449d63cbd4f54e96f4297340",
                   "583711b9b3ec1d654876057ff31b6d155a9e6e3ea9e5e2e5c4a39e5370de9fe1",
                   "3f68cb12581f9dd66bc2b4a563bb03a55ba9a194553e27d9cdc3d85c3eeb9cbc"), "")
    checks_at_base = [p for p in git("ls-tree", "--name-only", BASE, "scripts/").stdout.split()
                      if Path(p).name.startswith("check_") and p.endswith(".py")]
    d = git("diff", "--stat", BASE, "--", *NOT_EDITED, *checks_at_base)
    checks.add("AC-13: the files §3 says are not edited equal 7cb7293", d.returncode == 0 and not d.stdout.strip(),
               d.stdout.strip()[:160] or "no diff")
    d = git("diff", "--stat", BASE, "--", *AC38_PATHS, *[f":(exclude){p}" for p in CHANGED_SKILL_PATHS])
    checks.add("AC-13: every AC-38 path equals 7cb7293 except validate.py, SKILL.md and extract-to-schema.zip",
               d.returncode == 0 and not d.stdout.strip(), d.stdout.strip()[:160] or "no diff")
    local = git("rev-parse", "-q", "--verify", f"refs/tags/{ROUND3_TAG}^{{commit}}").stdout.strip()
    remote = git("ls-remote", "origin", f"refs/tags/{ROUND3_TAG}^{{}}").stdout.split()
    checks.add("AC-13: sign-check-prereg is still at 432c2a4, here and on origin",
               local == ROUND3_COMMIT and remote[:1] == [ROUND3_COMMIT], f"{local[:7]} / {remote[:1]}")


def check_prereg(checks: Checks) -> None:
    path = REPO / applier.PREREG
    if not path.is_file():
        checks.add("skipped: no sign-check-v2-prereg.json yet", True, "")
        return
    prereg = json.loads(path.read_text())
    checks.add("AC-9: sign-check-v2-prereg.json records RULES_SIGN_V2's sha256",
               prereg.get("rules_sha256") == compare_gt2c.rules_sha256(), prereg.get("rules_sha256", "")[:16])
    if applier.tag_commit() is None:
        checks.add("skipped: tag sign-check-v2-prereg is not in this clone", True, "")
        return
    at_tag = git("show", f"{applier.TAG}:{applier.PREREG}").stdout
    checks.add("AC-9: sign-check-v2-prereg.json is as the tag has it", at_tag == path.read_text(), "")
    for name, key in ((applier.VALIDATE, "validate_py_sha256"), ("scripts/sign_check_v2.py", "sign_check_v2_py_sha256"),
                      ("scripts/compare_gt2c.py", "compare_gt2c_py_sha256")):
        blob = subprocess.run(["git", "-C", str(REPO), "show", f"{applier.TAG}:{name}"], capture_output=True).stdout
        checks.add(f"AC-9: the prereg file's {key} is the tag's {name}", prereg.get(key) == hashlib.sha256(blob).hexdigest(),
                   prereg.get(key, "")[:16])
    listed = git("ls-tree", "-r", "--name-only", applier.TAG).stdout.split()
    checks.add("AC-9: the tagged commit holds no runs/gt2c-* path", not [p for p in listed if "/runs/gt2c-" in p], "")
    for path_name in ("scripts/check_sign_v2.py", "skills/extract-to-schema/SKILL.md", "skills/extract-to-schema.zip"):
        checks.add(f"AC-9: the tagged commit holds {path_name}", path_name in listed, "")


def check_derived(checks: Checks) -> None:
    present = sorted(p.name for p in (OCR_COMPARE / "runs").glob("gt2c-*"))
    if not present:
        checks.add("skipped: no runs/gt2c-* yet", True, "")
        return
    checks.add("AC-11: the five gt2c runs exist", present == sorted(applier.derived_id(compare_gt2.RUN_OF[s]) for s in SLOTS), present)
    tag = applier.tag_commit()
    if not checks.add("AC-11: the tag is in this clone (the recompute needs it)", tag is not None, ""):
        return
    function = applier.tag_function()
    prereg = json.loads((REPO / applier.PREREG).read_text())
    for slot in SLOTS:
        src = OCR_COMPARE / "runs" / compare_gt2.RUN_OF[slot]
        dst = OCR_COMPARE / "runs" / applier.derived_id(compare_gt2.RUN_OF[slot])
        texts, seeds = applier.derive(src, function)
        wrong = [n for n, t in texts.items() if not (dst / n).is_file() or (dst / n).read_text(encoding="utf-8") != t]
        copies = [p.name for p in src.iterdir() if p.is_file() and p.name not in texts and sha(p) != sha(dst / p.name)]
        extra = sorted({p.name for p in dst.iterdir()} - {p.name for p in src.iterdir()} - {applier.SIDECAR})
        stamp = json.loads((dst / applier.SIDECAR).read_text())
        hashes = [s for s, v in stamp["seeds"].items() if v["source_sha256"] != sha(src / f"{s}.json")
                  or v["output_sha256"] != sha(dst / f"{s}.json") or v["changes"] != seeds[s]["changes"]]
        checks.add(f"AC-11: {dst.name} seed files equal the tag's function on {src.name}", not wrong and len(texts) == 10, wrong[:3])
        checks.add(f"AC-11: {dst.name} other files are byte copies, nothing extra", not copies and not extra, copies + extra)
        checks.add(f"AC-11: {dst.name}/{applier.SIDECAR} hashes, changes, tag and rules are right",
                   not hashes and stamp["tag_commit"] == tag and stamp["rules_sha256"] == prereg["rules_sha256"]
                   and stamp["source_run"] == src.name and stamp["validate_py_sha256"] == prereg.get("validate_py_sha256"),
                   hashes[:3])


# ------------------------------------------------------------------------------------------- recount


def recount_slot(slot: str) -> dict[str, Any]:
    """Parts, cleared flags, A+ transitions and the class counts gt2c should have, from the files alone."""
    gt2s_dir = OCR_COMPARE / "runs" / compare_gt2s.DERIVED_OF[slot]
    gt2c_dir = OCR_COMPARE / "runs" / applier.derived_id(compare_gt2.RUN_OF[slot])
    stamp = json.loads((gt2c_dir / applier.SIDECAR).read_text())
    parts = Counter()
    moves: Counter = Counter()
    shift = {b: Counter() for b in BUCKETS}
    into_correct = Counter()
    wrong = 0
    values_equal = True
    for seed, block in stamp["seeds"].items():
        manifest = json.loads((REPO / "corpus-ocr" / seed / "manifest.json").read_text())
        docs = {d["document_id"]: d for d in manifest["documents"] if d.get("document_id")}
        bucket = {e["document_id"]: str(e["bucket"]) for e in scan_key.scan_only(manifest) if e["document_id"]}
        before = json.loads((gt2s_dir / f"{seed}.json").read_text())
        after = json.loads((gt2c_dir / f"{seed}.json").read_text())
        values_equal &= len(before) == len(after) and all(
            {k: (v or {}).get("value") for k, v in (b.get("fields") or {}).items()}
            == {k: (v or {}).get("value") for k, v in (a.get("fields") or {}).items()} for b, a in zip(before, after))
        rows_b = {r["document_id"]: r["outcome"] for r in reconcile.score(manifest, copy.deepcopy(before))["fields"]
                  if r["field"] == "retainer_credit"}
        rows_a = {r["document_id"]: r["outcome"] for r in reconcile.score(manifest, copy.deepcopy(after))["fields"]
                  if r["field"] == "retainer_credit"}
        first: dict[str, int] = {}
        for i, r in enumerate(after):
            if not r.get("duplicate_of") and r.get("document_id") in docs:
                first.setdefault(r["document_id"], i)
        for c in block["changes"]:
            parts[c["part"]] += 1
            if c["part"] != "A+":
                continue
            record = after[c["index"]]
            doc = docs.get(record.get("duplicate_of") or record.get("document_id"))
            declared = (doc or {}).get("fields", {}).get("retainer_credit")
            if declared is None or not reconcile.matches(declared["value"], c["value_after"]):
                wrong += 1
            doc = docs.get(c["document_id"])
            also = (doc or {}).get("also_filed_as") or []
            names = {(doc or {}).get("source_file"), *([also] if isinstance(also, str) else also)}
            if doc is None or first.get(c["document_id"]) != c["index"] or c["source_file"] not in names:
                continue
            x, y = rows_b.get(c["document_id"], "unscored"), rows_a.get(c["document_id"], "unscored")
            moves[f"{x} -> {y}"] += 1
            if c["document_id"] in bucket:
                for b in (bucket[c["document_id"]], "overall"):
                    shift[b][x] -= 1
                    shift[b][y] += 1
                    into_correct[b] += y == "correct"
    return {"parts": {p: parts.get(p, 0) for p in ("A", "A+", "B", "C")}, "moves": dict(sorted(moves.items())),
            "shift": shift, "into_correct": into_correct, "wrong": wrong, "values_equal": values_equal}


def check_recount(checks: Checks) -> None:
    path = OCR_COMPARE / "report-gt2c.json"
    if not path.is_file():
        checks.add("skipped: no report-gt2c.json yet", True, "")
        return
    report = json.loads(path.read_text())
    gt2 = json.loads((OCR_COMPARE / "report-gt2.json").read_text())
    gt2s = json.loads((OCR_COMPARE / "report-gt2s.json").read_text())
    need = ["schema", "sign_check_v2", "gt2_report_sha256", "gt2s_report_sha256", "flags", "accuracy", "parts",
            "transitions", "transitions_unmatched", "cleared", "cleared_wrong", "cleared_reasons", "low_subtotal_net",
            "case7_counts", "predictions_vs_outcome", "must_hold", "accuracy_identity"]
    checks.add("AC-15: report-gt2c.json holds every key of §4.4", all(k in report for k in need),
               [k for k in need if k not in report])
    checks.add("AC-16: the report is scored under RULES_GT2", report["rules_sha256"] == compare_gt2s.RULES_GT2_SHA256,
               report["rules_sha256"][:16])
    checks.add("AC-16: case7_counts is reported for every slot", sorted(report["case7_counts"]) == sorted(SLOTS), "")
    checks.add("AC-15: the gt2 and gt2s report hashes are the frozen ones",
               report["gt2_report_sha256"] == sha(OCR_COMPARE / "report-gt2.json")
               and report["gt2s_report_sha256"] == sha(OCR_COMPARE / "report-gt2s.json"), "")
    cells_ok = all(
        report["flags"][s][v] == {"flag_precision": src["results"]["folding_on"][s]["overall"]["flag_precision"],
                                  "flag_recall": src["results"]["folding_on"][s]["overall"]["flag_recall"],
                                  "over_flag_rate_case1": src["results"]["folding_on"][s]["1"]["over_flag_rate"]}
        for s in SLOTS for v, src in (("gt2", gt2), ("gt2s", gt2s), ("gt2c", report)))
    cells_ok &= all(report["accuracy"][s][b]["gt2s"] == gt2s["results"]["folding_on"][s][b]["field_accuracy"]
                    for s in SLOTS for b in BUCKETS)
    checks.add("AC-15: the report's gt2 and gt2s cells equal report-gt2.json's and report-gt2s.json's", cells_ok, "")

    mine = {s: recount_slot(s) for s in SLOTS}
    on_s, on_c = gt2s["results"]["folding_on"], report["results"]["folding_on"]
    counts_ok = all(on_c[s][b]["counts"][x] == on_s[s][b]["counts"][x] + mine[s]["shift"][b].get(x, 0)
                    for s in SLOTS for b in BUCKETS for x in CLASSES)
    fp = {s: {v: (report["flags"][s][v]["flag_precision"]["k"], report["flags"][s][v]["flag_precision"]["n"])
              for v in ("gt2s", "gt2c")} for s in SLOTS}
    fr = {s: {v: (report["flags"][s][v]["flag_recall"]["k"], report["flags"][s][v]["flag_recall"]["n"])
              for v in ("gt2s", "gt2c")} for s in SLOTS}
    over = {s: {v: fp[s][v][1] - fp[s][v][0] for v in fp[s]} for s in SLOTS}
    verdicts = [
        all(fp[s]["gt2c"][0] == fp[s]["gt2c"][1] and fp[s]["gt2c"][0] >= m for s, m in (("vision-1", 17), ("vision-2", 15))),
        all(over[s]["gt2c"] <= over[s]["gt2s"] - m for s, m in (("ocr-model-1", 6), ("ocr-model-2", 5))),
        fp["ocr-regex-1"]["gt2s"] == fp["ocr-regex-1"]["gt2c"],
        all(fr[s]["gt2s"] == fr[s]["gt2c"] for s in SLOTS),
    ]
    verdicts = ["held" if v else "failed" for v in verdicts]
    must = "held" if all(mine[s]["wrong"] == 0 for s in SLOTS) else "failed"
    identity = "held" if all(
        mine[s]["values_equal"]
        and all(on_s[s][b]["counts"][x] == on_c[s][b]["counts"][x] for b in BUCKETS for x in ("wrong", "hallucinated"))
        and all(on_c[s][b]["field_accuracy"][x] - on_s[s][b]["field_accuracy"][x] == mine[s]["into_correct"].get(b, 0)
                for b in BUCKETS for x in ("k", "n"))
        for s in SLOTS) else "failed"
    agree = (counts_ok and cells_ok
             and all(report["parts"][s] == mine[s]["parts"] for s in SLOTS)
             and all(report["cleared"][s] == mine[s]["parts"]["A+"] for s in SLOTS)
             and all(len(report["cleared_wrong"][s]) == mine[s]["wrong"] for s in SLOTS)
             and all(report["transitions"][s]["A+"] == mine[s]["moves"] for s in SLOTS)
             and [p["verdict"] for p in report["predictions_vs_outcome"]] == verdicts
             and report["must_hold"]["verdict"] == must and report["accuracy_identity"]["verdict"] == identity)
    checks.add(RECOUNT_LINE, agree,
               f"counts {counts_ok}; parts {[mine[s]['parts'] for s in SLOTS]}; verdicts {verdicts} M2 {must} I1 {identity}")


# ---------------------------------------------------------------------------------------------- main


LABELS = {
    "function": check_function, "property": check_property, "cli": check_cli, "skill": check_skill,
    "refusals": check_refusals, "frozen": check_frozen, "prereg": check_prereg, "derived": check_derived,
    "recount": check_recount,
}


def body(label: Any, checks: Checks) -> None:
    LABELS[label](checks)


def main() -> int:
    ap = base_parser(__doc__)
    ap.add_argument("--only", choices=sorted(LABELS), action="append")
    args = ap.parse_args()
    if args.seed:
        ap.error("the sign check does not vary by seed; --seed is not meaningful here")
    return run(args.only or list(LABELS), body, args.verbose)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", "0")
    sys.exit(main())
