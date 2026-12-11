#!/usr/bin/env python3
"""The retainer credit sign check, as assertions.

    scripts/check_sign.py            every label
    scripts/check_sign.py -v         print the passing assertions too

``sign_check`` in the Skill's ``validate.py`` changes the sign of an invoice's retainer credit
when the invoice's own arithmetic proves it, and flags the credit when the arithmetic contradicts
it or cannot be done. The labels:

    function    parts A, B and C and every no-change case, on synthetic invoices built from key-like
                values; every output passes the validator; the input is never mutated
    property    5,000 seeded random records: the only value ever changed is a positive invoice credit,
                to exactly -|c|, and nothing outside that field changes at all
    parity      validate.py's bundled parse_money against reconcile.as_decimal on every field string
                in the answer keys and the gt2 runs; the keys' own invariants (credit negative,
                subtotal + credit == net); validate.py imports only the standard library and jsonschema
    cli         validate.py without the flag prints what 2de693f's prints on every gt2 run file;
                --sign-check writes OUT and OUT.changes.json, and refuses on a breach
    refusals    sign_check.py and compare_gt2s.py refuse, on synthetic run directories only
    frozen      report.json, report-gt2.json, calls.jsonl and the gt2 runs hash as RULES_SIGN pinned
    prereg      sign-check-prereg.json against RULES_SIGN and the tag (skipped before it exists)
    derived     every runs/gt2s-* file is what the tag's function makes of its gt2 source
                (skipped while there are none)
    recount     report-gt2s.json's errors, parts, correct_to_wrong and verdicts, recounted here
                without compare_gt2s.py's code (skipped while there is no report)

Before the tag is pushed, nothing here applies the rule to a gt2 run or a scorecard extraction:
the parity and cli labels parse and validate those files but never call ``sign_check`` on them.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import io
import json
import random
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import Checks, base_parser, run  # noqa: E402

import compare_gt2  # noqa: E402
import compare_gt2s  # noqa: E402
import reconcile  # noqa: E402
import scan_key  # noqa: E402
import sign_check  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SKILL_SCRIPTS = REPO / "skills" / "extract-to-schema" / "scripts"
VALIDATOR = SKILL_SCRIPTS / "validate.py"
OCR_COMPARE = REPO / "scorecard" / "ocr-compare"
BASE = "2de693f7c93f7a1c5bb515957ace841e8e60c218"
KEYS = sorted((REPO / "corpus-ocr").glob("*/manifest.json")) + [
    REPO / "corpus" / "manifest.json",
    REPO / "corpus-holdout" / "manifest.json",
    REPO / "corpus-holdout" / "manifest-corrected.json",
]
SLOTS = list(compare_gt2.SLOTS)
RECOUNT_LINE = "AC-12: recount agrees with report-gt2s.json (errors, parts, correct_to_wrong, verdicts)"
FIXTURE_STRINGS = [
    "1.234,56", "-1.234,56", "10.000,00", "7264.77", "-7264.77", "50,189.52", "EUR 1.234,56", "£1,200.00",
    "0.00", "-0", "1200.0", " 42 ", "\u00a01 234.56", "nan", "-inf", "inf", "snan", "abc", "", "1e3", None, 12, 3.5,
]

sys.path.insert(0, str(SKILL_SCRIPTS))
import validate  # noqa: E402


def field(value: Any, confidence: str = "high", reason: str | None = None) -> dict[str, Any]:
    if confidence == "unreadable":
        return {"value": None, "confidence": "unreadable", "reason": reason or "cropped"}
    out = {"value": value, "confidence": confidence, "evidence": "page 1, totals block"}
    if confidence == "low":
        out["reason"] = reason or "faint"
    return out


def invoice(s: Any = "50189.52", c: Any = "7264.77", n: Any = "42924.75", *, doc_type: str = "invoice",
            **overrides: dict[str, Any] | None) -> dict[str, Any]:
    fields = {}
    for name, value in (("subtotal", s), ("retainer_credit", c), ("net_amount", n)):
        if value is not None:
            fields[name] = field(value) if isinstance(value, str) else value
    fields["total_due"] = field("51509.70")
    for name, value in overrides.items():
        if value is None:
            fields.pop(name, None)
        else:
            fields[name] = value
    return {"source_file": "scan_x.pdf", "pages": [1, 1], "document_type": doc_type, "document_id": "INV-1",
            "supersedes": None, "duplicate_of": None, "fields": fields}


def credit(record: dict[str, Any]) -> dict[str, Any]:
    return record["fields"]["retainer_credit"]


def schema_validator() -> Any:
    return validate.DocMessValidator(json.loads(validate.SCHEMA.read_text()))


def valid(records: list[dict[str, Any]]) -> list[str]:
    v = schema_validator()
    return [validate.describe(e, i) for i, r in enumerate(records) for e in v.iter_errors(r)]


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------ function


B_NOTE = ("sign check B: subtotal 50189.52 less 7264.77 is not net 42942.75, and neither is subtotal plus 7264.77; "
          "check all three figures")


def check_function(checks: Checks) -> None:
    fn = validate.sign_check
    outputs: list[dict[str, Any]] = []

    def one(record: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        before = copy.deepcopy(record)
        out, changes = fn([record], parse=reconcile.as_decimal)
        if record != before:
            checks.add("the input is not mutated", False, record["document_id"])
        outputs.append(out[0])
        return out[0], changes

    r = invoice()
    out, changes = one(r)
    checks.add("AC-2: A, the spec example becomes -7264.77, high, evidence and reason unchanged",
               credit(out) == {**credit(r), "value": "-7264.77"}, credit(out))
    checks.add("AC-2: A records one change with every key", len(changes) == 1 and changes[0] == {
        "index": 0, "source_file": "scan_x.pdf", "document_id": "INV-1", "part": "A", "field": "retainer_credit",
        "value_before": "7264.77", "value_after": "-7264.77", "confidence_before": "high", "confidence_after": "high",
        "note": None}, changes)
    checks.add("AC-1: the input is not mutated", credit(r)["value"] == "7264.77", credit(r)["value"])
    out, changes = one(invoice("10.000,00", "1.234,56", "8.765,44"))
    checks.add("AC-2: A on a 1.234,56 invoice gives -1234.56", credit(out)["value"] == "-1234.56" and
               [c["part"] for c in changes] == ["A"], credit(out)["value"])
    out, changes = one(invoice(c="-7264.77"))
    checks.add("AC-2: an already negative credit that reconciles is unchanged", credit(out)["value"] == "-7264.77"
               and not changes, changes)
    out, changes = one(invoice("100.00", "0.00", "100.00"))
    checks.add("AC-2: a zero credit with subtotal == net is unchanged", credit(out)["value"] == "0.00" and not changes,
               changes)
    out, changes = one(invoice(c=field("7264.77", "low", "smudged")))
    checks.add("AC-2: A keeps a low credit low with its reason", credit(out) == {**field("7264.77", "low", "smudged"),
               "value": "-7264.77"} and changes[0]["part"] == "A", credit(out))

    out, changes = one(invoice(n="42942.75"))
    checks.add("AC-3: B keeps the value, sets low and the exact note, keeps evidence",
               credit(out) == {"value": "7264.77", "confidence": "low", "evidence": "page 1, totals block",
                               "reason": B_NOTE} and changes[0]["part"] == "B" and changes[0]["note"] == B_NOTE,
               credit(out))
    out, changes = one(invoice(n="42942.75", c=field("7264.77", "low", "smudged")))
    checks.add("AC-3: B appends its note after one space to an existing reason",
               credit(out)["reason"] == "smudged " + B_NOTE and changes[0]["confidence_before"] == "low", credit(out))
    out, changes = one(invoice(c="-7264.77", n="42942.75"))
    checks.add("AC-3: B flags a negative credit when neither sign reconciles",
               credit(out)["value"] == "-7264.77" and credit(out)["confidence"] == "low"
               and changes[0]["part"] == "B", credit(out))
    out, changes = one(invoice("100.00", "0.00", "90.00"))
    checks.add("AC-3: B flags a zero credit when subtotal != net",
               credit(out)["confidence"] == "low" and changes[0]["part"] == "B", credit(out))

    c_note = "sign check C: a retainer credit on an invoice is never positive, and the arithmetic cannot be checked because "
    out, changes = one(invoice(n=field(None, "unreadable")))
    checks.add("AC-4: C with net unreadable: value kept, low, the exact note",
               credit(out) == {**credit(invoice()), "confidence": "low", "reason": c_note + "net_amount is not read"}
               and changes[0]["part"] == "C", credit(out))
    out, changes = one(invoice(s=None))
    checks.add("AC-4: C with subtotal missing names subtotal",
               credit(out)["reason"] == c_note + "subtotal is not read", credit(out).get("reason"))
    out, changes = one(invoice(s=None, n=None))
    checks.add("AC-4: C with both missing names both, 'are'",
               credit(out)["reason"] == c_note + "subtotal and net_amount are not read", credit(out).get("reason"))
    out, changes = one(invoice(n=None, c=field("7264.77", "low", "smudged")))
    checks.add("AC-4: C on a credit already low appends, stays low, records the change",
               credit(out)["reason"] == "smudged " + c_note + "net_amount is not read" and credit(out)["confidence"] == "low"
               and len(changes) == 1, credit(out))

    cases = [
        ("a credit with no field", invoice(c=None)),
        ("a credit marked unreadable", invoice(c=field(None, "unreadable"))),
        ("a non-invoice carrying the same three fields", invoice(doc_type="statement")),
        ("a negative credit with net missing", invoice(c="-7264.77", n=None)),
        ("a zero credit with subtotal missing", invoice(s=None, c="0.00")),
        ("a positive credit where only s + |c| == n", invoice("100.00", "10.00", "110.00")),
        ("a nan credit", invoice(c="nan")),
        ("an inf credit", invoice(c="inf")),
        ("a -inf credit", invoice(c="-inf")),
        ("an snan credit", invoice(c="snan")),
        ("a credit that is not money", invoice(c="see attached")),
    ]
    for label, record in cases:
        try:
            out, changes = one(record)
            checks.add(f"AC-5: no change for {label}", out == record and not changes, changes)
        except Exception as exc:  # noqa: BLE001 - a crash is the failure being tested for
            checks.add(f"AC-5: no change for {label}", False, f"{type(exc).__name__}: {exc}")
    for label, record, unread in (("nan subtotal", invoice(s="nan"), "subtotal is not read"),
                                  ("-inf net", invoice(n="-inf"), "net_amount is not read"),
                                  ("snan net", invoice(n="snan"), "net_amount is not read")):
        try:
            out, changes = one(record)
            checks.add(f"AC-5: a {label} counts as not read, so a positive credit gets C",
                       credit(out).get("reason") == c_note + unread and changes[0]["part"] == "C", credit(out))
        except Exception as exc:  # noqa: BLE001
            checks.add(f"AC-5: a {label} counts as not read, so a positive credit gets C", False, f"{type(exc).__name__}: {exc}")

    batch = [invoice(), invoice(n="42942.75"), invoice(n=None), invoice(doc_type="remittance")]
    once, first = fn(batch, parse=reconcile.as_decimal)
    twice, second = fn(once, parse=reconcile.as_decimal)
    checks.add("running the check twice changes nothing the second time", twice == once and not second, second)
    checks.add("indexes in a batch point at the changed records", [c["index"] for c in first] == [0, 1, 2], first)
    checks.add("the default parser gives the same result as reconcile.as_decimal on the batch",
               fn(batch) == (once, first), "")
    problems = valid(outputs + once)
    checks.add("AC-6: every output above passes the extended validator", not problems and len(outputs) > 20,
               problems[:2] or f"{len(outputs) + len(once)} records")


# ------------------------------------------------------------------------------------------ property


def money(rng: random.Random) -> str:
    cents = rng.randint(0, 10_000_000)
    text = f"{cents // 100}.{cents % 100:02d}"
    if rng.random() < 0.3:
        whole = f"{cents // 100:,}".replace(",", ".")
        text = f"{whole},{cents % 100:02d}"
    return text


def random_record(rng: random.Random) -> dict[str, Any]:
    doc_type = rng.choice(["invoice"] * 6 + ["remittance", "statement", "sow"])
    s = Decimal(rng.randint(0, 10_000_000)) / 100
    c = Decimal(rng.randint(0, 2_000_000)) / 100
    shape = rng.random()
    n = s - c if shape < 0.5 else s + c if shape < 0.6 else s - c + Decimal(rng.randint(1, 5000)) / 100
    texts = {"subtotal": format(s, "f"), "retainer_credit": format(rng.choice([c, c, -c]), "f"), "net_amount": format(n, "f")}
    if rng.random() < 0.2:
        texts = {k: money(rng) for k in texts}
    fields: dict[str, Any] = {}
    for name, text in texts.items():
        roll = rng.random()
        if roll < 0.08:
            continue
        if roll < 0.14:
            fields[name] = field(None, "unreadable")
        elif roll < 0.18:
            fields[name] = field(rng.choice(["nan", "inf", "-inf", "n/a", "snan", "1.2.3"]))
        else:
            fields[name] = field(text, rng.choice(["high", "high", "low"]))
    fields["total_due"] = field(money(rng))
    fields["payment_terms"] = field("Net 30 days from date of issue.")
    return {"source_file": f"scan_{rng.randint(0, 9999)}.pdf", "pages": [1, 1], "document_type": doc_type,
            "document_id": f"D-{rng.randint(0, 99999)}", "supersedes": None, "duplicate_of": None, "fields": fields}


def check_property(checks: Checks) -> None:
    rng = random.Random(20261211)
    records = [random_record(rng) for _ in range(5000)]
    before = copy.deepcopy(records)
    after, changes = validate.sign_check(records, parse=reconcile.as_decimal)
    checks.add("the property input is not mutated", records == before, "")
    bad_other, bad_value, bad_part = [], [], []
    for i, (b, a) in enumerate(zip(before, after)):
        if {k: v for k, v in b.items() if k != "fields"} != {k: v for k, v in a.items() if k != "fields"}:
            bad_other.append(i)
        names = set(b["fields"]) | set(a["fields"])
        if b["document_type"] != "invoice" and b != a:
            bad_other.append(i)
        for name in names:
            if name != "retainer_credit" and b["fields"].get(name) != a["fields"].get(name):
                bad_other.append(i)
        bc, ac = b["fields"].get("retainer_credit"), a["fields"].get("retainer_credit")
        if bc is not None and bc.get("value") != ac.get("value"):
            c = reconcile.as_decimal(bc["value"])
            if not (b["document_type"] == "invoice" and c is not None and c.is_finite() and c > 0
                    and ac["value"] == format(-c, "f") and ac["confidence"] == bc["confidence"]):
                bad_value.append(i)
    by_index = {c["index"]: c for c in changes}
    for i, c in by_index.items():
        b, a = credit(before[i]), credit(after[i])
        if c["part"] in "BC" and (a["value"] != b["value"] or a["confidence"] != "low"):
            bad_part.append(i)
        if c["part"] == "A" and a["value"] == b["value"]:
            bad_part.append(i)
    changed = {i for i, (b, a) in enumerate(zip(before, after)) if b != a}
    parts = {p: sum(1 for c in changes if c["part"] == p) for p in "ABC"}
    checks.add("AC-12: property, no field other than retainer_credit and no envelope key changes", not bad_other,
               bad_other[:5] or f"{len(records)} records")
    checks.add("AC-12: property, a changed value is always a positive invoice credit become format(-c, 'f')",
               not bad_value, bad_value[:5])
    checks.add("AC-12: property, B and C never change a value and always end low; A always changes it",
               not bad_part, bad_part[:5])
    checks.add("property, the changed records are exactly the recorded changes", changed == set(by_index),
               sorted(changed ^ set(by_index))[:5])
    checks.add("property, the seed exercises all three parts", all(parts[p] > 100 for p in "ABC"), parts)
    problems = [p for i in sorted(changed) for p in valid([after[i]])]
    checks.add("AC-6: property, every changed record passes the validator", not problems, problems[:2])


# -------------------------------------------------------------------------------------------- parity


def strings(value: Any) -> Iterator[Any]:
    if isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)
    else:
        yield value


def field_values(documents: list[dict[str, Any]]) -> Iterator[Any]:
    for doc in documents:
        for f in (doc.get("fields") or {}).values():
            if isinstance(f, dict):
                yield f.get("value")


def same(a: Any, b: Any) -> bool:
    return str(a) == str(b)


def parse_or_error(parse: Any, value: Any) -> Any:
    try:
        return parse(value)
    except Exception as exc:  # noqa: BLE001 - both parsers must fail the same way
        return f"raises {type(exc).__name__}"


def check_parity(checks: Checks) -> None:
    values: list[Any] = list(FIXTURE_STRINGS)
    for key in KEYS:
        values += list(field_values(json.loads(key.read_text())["documents"]))
    for path in sorted(OCR_COMPARE.glob("runs/gt2-*/[0-9]*.json")):
        if path.name.count(".") == 1:
            values += list(field_values(json.loads(path.read_text())))
    distinct = {json.dumps(v) for v in values}
    differ = [v for v in map(json.loads, distinct)
              if not same(parse_or_error(validate.parse_money, v), parse_or_error(reconcile.as_decimal, v))]
    checks.add("AC-7: parse_money == reconcile.as_decimal on every field value in the 13 keys, the gt2 runs and the "
               "fixtures", not differ and len(distinct) > 1000, differ[:5] or f"{len(distinct)} distinct values")

    bad = []
    invoices = 0
    for key in KEYS:
        for doc in json.loads(key.read_text())["documents"]:
            if doc.get("document_type") != "invoice" or "retainer_credit" not in doc["fields"]:
                continue
            invoices += 1
            f = doc["fields"]
            c = reconcile.as_decimal(f["retainer_credit"]["value"])
            if c is None or c >= 0:
                bad.append(f"{key.parent.name}/{doc['document_id']} credit {f['retainer_credit']['value']}")
            if "subtotal" in f and "net_amount" in f and \
                    reconcile.as_decimal(f["subtotal"]["value"]) + c != reconcile.as_decimal(f["net_amount"]["value"]):
                bad.append(f"{key.parent.name}/{doc['document_id']} arithmetic")
    checks.add("AC-7: on all 13 keys every declared invoice credit is negative and subtotal + credit == net",
               not bad and invoices == 35 * len(KEYS), bad[:3] or f"{invoices} invoices with a credit")

    tree = ast.parse(VALIDATOR.read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    foreign = sorted(m for m in imported if m not in sys.stdlib_module_names and m != "jsonschema")
    checks.add("AC-1: validate.py imports only the standard library and jsonschema", not foreign, foreign or sorted(imported))


# ----------------------------------------------------------------------------------------------- cli


def check_cli(checks: Checks) -> None:
    with tempfile.TemporaryDirectory(prefix="docmess-sign-cli-") as tmp:
        old = Path(tmp) / "base" / "scripts" / "validate.py"
        old.parent.mkdir(parents=True)
        (Path(tmp) / "base" / "schema").mkdir()
        old.write_text(subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:skills/extract-to-schema/scripts/validate.py"],
                                      capture_output=True, text=True, check=True).stdout)
        (Path(tmp) / "base" / "schema" / "extraction.schema.json").write_bytes(validate.SCHEMA.read_bytes())
        differ, n = [], 0
        for path in sorted(OCR_COMPARE.glob("runs/gt2-*/[0-9]*.json")):
            if path.name.count(".") != 1:
                continue
            n += 1
            a = subprocess.run([sys.executable, str(VALIDATOR), str(path)], capture_output=True, text=True)
            b = subprocess.run([sys.executable, str(old), str(path)], capture_output=True, text=True)
            if (a.returncode, a.stdout) != (b.returncode, b.stdout):
                differ.append(path.relative_to(OCR_COMPARE).as_posix())
        checks.add(f"AC-1: without --sign-check, validate.py prints what {BASE[:7]}'s does on every gt2 run file",
                   not differ and n == 50, differ[:3] or f"{n} files")

        records = [invoice(), invoice(n="42942.75"), invoice(doc_type="remittance")]
        src, out = Path(tmp) / "in.json", Path(tmp) / "out.json"
        src.write_text(json.dumps(records))
        done = subprocess.run([sys.executable, str(VALIDATOR), str(src), "--sign-check", str(out)],
                              capture_output=True, text=True)
        expect, changes = validate.sign_check(records)
        last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
        checks.add("AC-8: --sign-check exits 0 and prints the summary line",
                   done.returncode == 0 and last == f"sign-check: 2 changes (A 1, B 1, C 0) -> {out}", last or done.stderr[-120:])
        checks.add("AC-8: OUT holds the checked records and OUT.changes.json the changes",
                   out.is_file() and json.loads(out.read_text()) == expect
                   and json.loads(Path(str(out) + ".changes.json").read_text()) == changes, "")
        bad = Path(tmp) / "bad.json"
        bad.write_text(json.dumps([{**invoice(), "document_type": "receipt"}]))
        out2 = Path(tmp) / "out2.json"
        done = subprocess.run([sys.executable, str(VALIDATOR), str(bad), "--sign-check", str(out2)],
                              capture_output=True, text=True)
        checks.add("AC-8: on a breach it exits 1 and writes no OUT", done.returncode == 1 and not out2.exists(),
                   done.returncode)
        done = subprocess.run([sys.executable, str(VALIDATOR), str(src)], capture_output=True, text=True)
        checks.add("AC-8: without the flag nothing is written and no sign-check line is printed",
                   done.returncode == 0 and "sign-check" not in done.stdout, done.stdout.strip()[-80:])


# ------------------------------------------------------------------------------------------ refusals


class FakeGit:
    """Stands in for git so each refusal can be reached without touching the repo or origin."""

    def __init__(self, tag: str | None = "a" * 40, branches: str = "refs/remotes/origin/x", dirty: tuple[str, ...] = ()):
        self.tag, self.branches, self.dirty = tag, branches, dirty

    def __call__(self, *args: str) -> subprocess.CompletedProcess:
        if args[0] == "rev-parse":
            return subprocess.CompletedProcess(args, 0 if self.tag else 1, (self.tag or "") + "\n", "")
        if args[0] == "for-each-ref":
            return subprocess.CompletedProcess(args, 0, self.branches + "\n", "")
        if args[0] == "diff":
            return subprocess.CompletedProcess(args, 1 if args[-1] in self.dirty else 0, "", "")
        raise AssertionError(f"unexpected git {args}")


@contextlib.contextmanager
def patched(module: Any, **values: Any) -> Iterator[None]:
    saved = {k: getattr(module, k) for k in values}
    for k, v in values.items():
        setattr(module, k, v)
    try:
        yield
    finally:
        for k, v in saved.items():
            setattr(module, k, v)


def refused(call: Any) -> str | None:
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            call()
    except SystemExit as exc:
        text = str(exc.code)
        return text if text.startswith("error:") else None
    return None


def listing(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def synthetic_root(tmp: Path) -> Path:
    root = tmp / "root"
    for rid in ("gt2-vision-1",):
        d = root / "runs" / rid
        d.mkdir(parents=True)
        (d / "1.json").write_text(sign_check.dump([invoice(), invoice(n=None), invoice(doc_type="remittance")]))
        (d / "1.failures.json").write_text("[]\n")
        (d / "run.json").write_text('{"run_id": "gt2-vision-1"}\n')
    return root


def check_refusals(checks: Checks) -> None:
    a = "a" * 40
    remote_ok = lambda: f"{a}\trefs/tags/{sign_check.TAG}\n{a}\trefs/tags/{sign_check.TAG}^{{}}\n"  # noqa: E731
    cases = [
        ("sign_check.py: the tag is missing locally", FakeGit(tag=None), remote_ok),
        ("sign_check.py: the tag is elsewhere on origin", FakeGit(), lambda: f"{'b' * 40}\trefs/tags/{sign_check.TAG}^{{}}\n"),
        ("sign_check.py: the tag is not on origin at all", FakeGit(), lambda: ""),
        ("sign_check.py: the tag commit is on no origin branch", FakeGit(branches=""), remote_ok),
        ("sign_check.py: validate.py differs from the tag", FakeGit(dirty=(sign_check.VALIDATE,)), remote_ok),
        ("sign_check.py: sign_check.py differs from the tag", FakeGit(dirty=("scripts/sign_check.py",)), remote_ok),
        ("sign_check.py: compare_gt2s.py differs from the tag", FakeGit(dirty=("scripts/compare_gt2s.py",)), remote_ok),
    ]
    for label, fake, remote in cases:
        with patched(sign_check, git=fake, ls_remote=remote):
            checks.add(f"AC-10: {label}", refused(sign_check.guard) is not None, refused(sign_check.guard))
    with patched(sign_check, git=FakeGit(), ls_remote=remote_ok):
        checks.add("AC-10: the guard passes when everything holds (control)", sign_check.guard() == a, "")

    with tempfile.TemporaryDirectory(prefix="docmess-sign-refuse-") as tmp:
        root = synthetic_root(Path(tmp))
        with patched(sign_check, guard=lambda: a):
            before = listing(root)
            why = refused(lambda: sign_check.main(["--root", str(root), "--run", "vision-1"]))
            checks.add("AC-10: sign_check.py refuses a source that is not a gt2 run", why is not None and listing(root) == before, why)
            (root / "runs" / "gt2s-vision-1").mkdir()
            before = listing(root)
            why = refused(lambda: sign_check.main(["--root", str(root), "--run", "gt2-vision-1"]))
            checks.add("AC-10: sign_check.py refuses when the output directory exists", why is not None and listing(root) == before, why)
            (root / "runs" / "gt2s-vision-1").rmdir()

        stamp = {"tag": sign_check.TAG, "tag_commit": a, "rules_sha256": compare_gt2s.rules_sha256(),
                 "validate_py_sha256": "x", "sign_check_py_sha256": "y"}
        parts = sign_check.write_run(root, "gt2-vision-1", validate.sign_check, stamp)
        dst = root / "runs" / "gt2s-vision-1"
        texts, _ = sign_check.derive(root / "runs" / "gt2-vision-1", validate.sign_check)
        checks.add("write_run (synthetic): checked seed file, byte copies, sidecar",
                   parts == {"A": 1, "B": 0, "C": 1} and (dst / "1.json").read_text() == texts["1.json"]
                   and (dst / "1.failures.json").read_bytes() == b"[]\n" and (dst / "run.json").is_file()
                   and json.loads((dst / "sign-check.json").read_text())["source_run"] == "gt2-vision-1", parts)

        slots = {"vision-1": "gt2-vision-1"}
        with patched(compare_gt2s, SLOTS=["vision-1"], SOURCE_OF=slots, DERIVED_OF={"vision-1": "gt2s-vision-1"}):
            ok = refused(lambda: compare_gt2s.guard_runs(root, a, validate.sign_check))
            checks.add("compare_gt2s S4/S5 pass on a faithful synthetic derived run (control)", ok is None, ok)
            why = refused(lambda: compare_gt2s.guard_runs(root, "c" * 40, validate.sign_check))
            checks.add("AC-10: compare_gt2s S4 refuses a sign-check.json naming another tag commit", why is not None, why)
            text = (dst / "1.json").read_text()
            (dst / "1.json").write_text(text.replace("-7264.77", "7264.77", 1))
            why = refused(lambda: compare_gt2s.guard_runs(root, a, validate.sign_check))
            checks.add("AC-10: compare_gt2s S5 refuses an edited derived seed file", why is not None and "S5" in why, why)
            (dst / "1.json").write_text(text)
            (dst / "1.failures.json").write_text("[1]\n")
            why = refused(lambda: compare_gt2s.guard_runs(root, a, validate.sign_check))
            checks.add("AC-10: compare_gt2s S5 refuses a derived file that is not a byte copy", why is not None and "S5" in why, why)

        prereg = Path(tmp) / "prereg.json"
        for label, fake, remote, rules in (
            ("S1 the tag is missing", FakeGit(tag=None), remote_ok, compare_gt2s.rules_sha256()),
            ("S1 the tag is elsewhere on origin", FakeGit(), lambda: f"{'b' * 40}\trefs/tags/{sign_check.TAG}\n",
             compare_gt2s.rules_sha256()),
            ("S2 the prereg file records another rules sha", FakeGit(), remote_ok, "0" * 64),
            ("S2 the prereg file differs from the tag", FakeGit(dirty=(sign_check.PREREG,)), remote_ok, compare_gt2s.rules_sha256()),
            ("S3 compare_gt2s.py differs from the tag", FakeGit(dirty=("scripts/compare_gt2s.py",)), remote_ok, compare_gt2s.rules_sha256()),
            ("S3 sign_check.py differs from the tag", FakeGit(dirty=("scripts/sign_check.py",)), remote_ok, compare_gt2s.rules_sha256()),
        ):
            prereg.write_text(json.dumps({"rules_sha256": rules}))
            with patched(sign_check, git=fake, ls_remote=remote), patched(compare_gt2s, PREREG=prereg):
                why = refused(compare_gt2s.guard_tag)
                checks.add(f"AC-10: compare_gt2s {label}", why is not None, why)
        prereg.write_text(json.dumps({"rules_sha256": compare_gt2s.rules_sha256()}))
        with patched(sign_check, git=FakeGit(), ls_remote=remote_ok), patched(compare_gt2s, PREREG=prereg):
            checks.add("compare_gt2s S1-S3 pass when everything holds (control)", compare_gt2s.guard_tag() == a, "")

        for mode in ("--scorecard-report-only", "--rehearse-identity"):
            why = refused(lambda: compare_gt2s.main([mode, "--out", str(REPO / "scorecard" / "x.json")]))
            checks.add(f"AC-10: compare_gt2s {mode} refuses an --out inside the repo", why is not None
                       and not (REPO / "scorecard" / "x.json").exists(), why)


# ------------------------------------------------------------------------------- frozen, prereg, derived


def check_frozen(checks: Checks) -> None:
    pinned = compare_gt2s.RULES_SIGN["frozen"]
    for name in ("scorecard/ocr-compare/report.json", "scorecard/ocr-compare/report-gt2.json",
                 "scorecard/ocr-compare/calls.jsonl"):
        checks.add(f"AC-13: {name} is byte-identical to the pinned hash", sha(REPO / name) == pinned[name], sha(REPO / name)[:16])
    files = sorted(subprocess.run(["git", "-C", str(REPO), "ls-files", "scorecard/ocr-compare/runs/gt2-*"],
                                  capture_output=True, text=True).stdout.split())
    combined = hashlib.sha256("".join(f"{sha(REPO / p)}  {p}\n" for p in files).encode()).hexdigest()
    checks.add("AC-13: the 115 gt2 run files are byte-identical to the pinned combined hash",
               len(files) == pinned["gt2_runs"]["files"] and combined == pinned["gt2_runs"]["combined_sha256"],
               f"{len(files)} files, {combined[:16]}")
    checks.add("AC-13: RULES_GT2 is unchanged", compare_gt2.rules_sha256() == compare_gt2s.RULES_GT2_SHA256,
               compare_gt2.rules_sha256()[:16])
    # The list is check_ocr_extract.py AC-38's, which stays red here because the rule lives in validate.py.
    ac38_paths = ["corpus/", "corpus-holdout/", "scorecard/scores.jsonl", "skills/", "scripts/reconcile.py", "scripts/degrade.py"]
    d = subprocess.run(["git", "-C", str(REPO), "diff", "--exit-code", "--stat", "2de693f", "--", *ac38_paths,
                        f":(exclude){sign_check.VALIDATE}"], capture_output=True, text=True)
    checks.add("AC-13: check_ocr_extract AC-38's paths equal 2de693f except skills/extract-to-schema/scripts/validate.py",
               d.returncode == 0, d.stdout.strip()[:120] or "no diff")


def check_prereg(checks: Checks) -> None:
    path = REPO / sign_check.PREREG
    if not path.is_file():
        checks.add("skipped: no sign-check-prereg.json yet", True, "")
        return
    prereg = json.loads(path.read_text())
    checks.add("AC-9: sign-check-prereg.json records RULES_SIGN's sha256", prereg.get("rules_sha256") == compare_gt2s.rules_sha256(),
               prereg.get("rules_sha256", "")[:16])
    tag = sign_check.tag_commit()
    if tag is None:
        checks.add("skipped: tag sign-check-prereg is not in this clone", True, "")
        return
    at_tag = subprocess.run(["git", "-C", str(REPO), "show", f"{sign_check.TAG}:{sign_check.PREREG}"],
                            capture_output=True, text=True).stdout
    checks.add("AC-9: sign-check-prereg.json is as the tag has it", at_tag == path.read_text(), "")
    for name, key in ((sign_check.VALIDATE, "validate_py_sha256"), ("scripts/sign_check.py", "sign_check_py_sha256"),
                      ("scripts/compare_gt2s.py", "compare_gt2s_py_sha256")):
        blob = subprocess.run(["git", "-C", str(REPO), "show", f"{sign_check.TAG}:{name}"], capture_output=True).stdout
        checks.add(f"AC-9: the prereg file's {key} is the tag's {name}", prereg.get(key) == hashlib.sha256(blob).hexdigest(),
                   prereg.get(key, "")[:16])
    listed = subprocess.run(["git", "-C", str(REPO), "ls-tree", "-r", "--name-only", sign_check.TAG],
                            capture_output=True, text=True).stdout.split()
    checks.add("AC-9: the tagged commit holds no runs/gt2s-* path", not [p for p in listed if "/runs/gt2s-" in p], "")


def check_derived(checks: Checks) -> None:
    present = sorted(p.name for p in (OCR_COMPARE / "runs").glob("gt2s-*"))
    if not present:
        checks.add("skipped: no runs/gt2s-* yet", True, "")
        return
    checks.add("AC-11: the five derived runs exist", present == sorted(sign_check.derived_id(compare_gt2.RUN_OF[s]) for s in SLOTS), present)
    tag = sign_check.tag_commit()
    if not checks.add("AC-11: the tag is in this clone (the recompute needs it)", tag is not None, ""):
        return
    function = sign_check.tag_function()
    prereg = json.loads((REPO / sign_check.PREREG).read_text())
    for slot in SLOTS:
        src = OCR_COMPARE / "runs" / compare_gt2.RUN_OF[slot]
        dst = OCR_COMPARE / "runs" / sign_check.derived_id(compare_gt2.RUN_OF[slot])
        texts, seeds = sign_check.derive(src, function)
        wrong = [n for n, t in texts.items() if not (dst / n).is_file() or (dst / n).read_text(encoding="utf-8") != t]
        copies = [p.name for p in src.iterdir() if p.is_file() and p.name not in texts and sha(p) != sha(dst / p.name)]
        extra = sorted({p.name for p in dst.iterdir()} - {p.name for p in src.iterdir()} - {"sign-check.json"})
        stamp = json.loads((dst / "sign-check.json").read_text())
        hashes = [s for s, v in stamp["seeds"].items() if v["source_sha256"] != sha(src / f"{s}.json")
                  or v["output_sha256"] != sha(dst / f"{s}.json") or v["changes"] != seeds[s]["changes"]]
        checks.add(f"AC-11: {dst.name} seed files equal the tag's function on {src.name}", not wrong and len(texts) == 10, wrong[:3])
        checks.add(f"AC-11: {dst.name} other files are byte copies, nothing extra", not copies and not extra, copies + extra)
        checks.add(f"AC-11: {dst.name}/sign-check.json hashes, changes, tag and rules are right",
                   not hashes and stamp["tag_commit"] == tag and stamp["rules_sha256"] == prereg["rules_sha256"]
                   and stamp["source_run"] == src.name, hashes[:3])


# ------------------------------------------------------------------------------------------- recount


def recount_slot(slot: str) -> dict[str, Any]:
    """Errors, parts and correct_to_wrong for one slot, from the files alone."""
    src = OCR_COMPARE / "runs" / compare_gt2.RUN_OF[slot]
    dst = OCR_COMPARE / "runs" / sign_check.derived_id(compare_gt2.RUN_OF[slot])
    stamp = json.loads((dst / "sign-check.json").read_text())
    errors = {"gt2": 0, "gt2s": 0}
    parts = {"A": 0, "B": 0, "C": 0}
    c2w = 0
    for seed in stamp["seeds"]:
        manifest = json.loads((REPO / "corpus-ocr" / seed / "manifest.json").read_text())
        scanned = {e["document_id"] for e in scan_key.scan_only(manifest) if e["document_id"]}
        for label, d in (("gt2", src), ("gt2s", dst)):
            rows = reconcile.score(manifest, json.loads((d / f"{seed}.json").read_text()))["fields"]
            errors[label] += sum(1 for r in rows if r["field"] == "retainer_credit" and r["document_id"] in scanned
                                 and r["outcome"] in ("wrong", "hallucinated"))
        keyed = {doc["document_id"]: doc["fields"].get("retainer_credit", {}).get("value") for doc in manifest["documents"]}
        for c in stamp["seeds"][seed]["changes"]:
            parts[c["part"]] += 1
            key = keyed.get(c["document_id"])
            if key is not None and c["value_before"] is not None and reconcile.matches(key, c["value_before"]) \
                    and not (c["value_after"] is not None and reconcile.matches(key, c["value_after"])):
                c2w += 1
    return {"errors": errors, "parts": parts, "correct_to_wrong": c2w}


def check_recount(checks: Checks) -> None:
    path = OCR_COMPARE / "report-gt2s.json"
    if not path.is_file():
        checks.add("skipped: no report-gt2s.json yet", True, "")
        return
    report = json.loads(path.read_text())
    mine = {s: recount_slot(s) for s in SLOTS}
    err = {s: mine[s]["errors"] for s in SLOTS}
    verdicts = [
        "held" if all(err[s]["gt2s"] <= 2 for s in ("vision-1", "vision-2")) else "failed",
        "held" if all(5 * err[s]["gt2s"] <= err[s]["gt2"] for s in ("ocr-model-1", "ocr-model-2")) else "failed",
        "held" if err["ocr-regex-1"]["gt2s"] == err["ocr-regex-1"]["gt2"] else "failed",
    ]
    must = "held" if all(mine[s]["correct_to_wrong"] == 0 for s in SLOTS) else "failed"
    theirs = [p["verdict"] for p in report["predictions_vs_outcome"]]
    agree = (all(report["retainer_credit_errors"][s] == err[s] for s in SLOTS)
             and all(report["parts"][s] == mine[s]["parts"] for s in SLOTS)
             and all(report["correct_to_wrong"][s] == mine[s]["correct_to_wrong"] for s in SLOTS)
             and theirs == verdicts and report["must_hold"]["verdict"] == must)
    gt2 = json.loads((OCR_COMPARE / "report-gt2.json").read_text())
    checks.add("AC-15: the gt2 counts equal report-gt2.json's wrong_by_field",
               all(err[s]["gt2"] == gt2["wrong_by_field"][s].get("retainer_credit", 0) for s in SLOTS),
               {s: err[s]["gt2"] for s in SLOTS})
    checks.add("AC-15: other_fields_changed is 0 for every run", all(report["other_fields_changed"][s] == 0 for s in SLOTS),
               report["other_fields_changed"])
    checks.add("AC-16: the report is scored under RULES_GT2", report["rules_sha256"] == compare_gt2s.RULES_GT2_SHA256,
               report["rules_sha256"][:16])
    checks.add(RECOUNT_LINE, agree, f"errors {err}; parts {[mine[s]['parts'] for s in SLOTS]}; verdicts {verdicts} must {must}")


# ---------------------------------------------------------------------------------------------- main


LABELS = {
    "function": check_function, "property": check_property, "parity": check_parity, "cli": check_cli,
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
    sys.exit(main())
