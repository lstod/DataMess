#!/usr/bin/env python3
"""Validate extraction records against the DocMess contract. Bundled with the Skill.

    python scripts/validate.py extractions.json
    python scripts/validate.py extractions.json --quiet     one line per failure, no summary
    python scripts/validate.py --sign-check checked.json extractions.json
                                                            also write the sign-checked records

Exits 0 if every record holds, non-zero otherwise, naming the JSON pointer of each breach.

This runs inside Cowork's sandbox, so it imports the standard library and ``jsonschema`` and
nothing else. There is no import of anything from the DocMess repository, because at the point
this executes the repository is not there -- the Skill is a zip that was uploaded, and this
file and the schema beside it are all of it.

Why a bundled script rather than a paragraph in SKILL.md
--------------------------------------------------------
Because a rule stated in a prompt is a rule the model may decline to follow, and nothing will
notice. A rule enforced by a non-zero exit code is a rule.

The fingerprint on the first line -- ``docmess-validate/1`` -- exists for a specific failure
that is otherwise invisible. **A Skill uploaded as a bare SKILL.md ships without its bundled
scripts, and a capable model asked to run a validator that is not there will write one instead
of failing.** The substitute works. It validates something, it prints something plausible, it
exits 0, and the transcript reads as a clean run. It is not this contract, and the difference
does not show up until the scorecard is inexplicably good.

So there is one string in the output that a reimplementation would have no reason to produce,
and ``check_schema.py`` asserts on it rather than on the exit code alone. If you are reading
this because that assertion failed: the Skill was packaged wrongly. Zip the *directory*.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterator

FINGERPRINT = "docmess-validate/1"

try:
    from jsonschema import Draft202012Validator, ValidationError, validators
except ImportError:  # pragma: no cover
    sys.exit(f"{FINGERPRINT} error: jsonschema is not installed. pip install jsonschema")

SCHEMA = Path(__file__).resolve().parent.parent / "schema" / "extraction.schema.json"


def _pages_ascending(
    validator: Any, value: Any, instance: Any, schema: Any
) -> Iterator[ValidationError]:
    """The one rule JSON Schema cannot express, as a keyword.

    There is no draft 2020-12 spelling of "the second element of this array is not less than
    the first" -- no keyword compares two instance locations, and ``$data`` never landed. The
    choice was a custom keyword or moving the rule into prose, and prose is not a contract.

    The cost is that unknown keywords are *ignored* by design, so a stock Draft202012Validator
    passes ``[4, 3]`` silently. Anything validating this schema has to go through the extended
    validator below. ``check_schema.py`` asserts that a stock validator does not catch it, so
    that the day somebody swaps them a test explains why that is wrong.
    """
    if value is not True:
        return
    if not isinstance(instance, list) or len(instance) != 2:
        return  # type, minItems and maxItems already own those
    first, last = instance
    if any(isinstance(p, bool) or not isinstance(p, int) for p in (first, last)):
        return
    if last < first:
        yield ValidationError(
            f"page range runs backwards: last page {last} precedes first page {first}"
        )


DocMessValidator = validators.extend(
    Draft202012Validator, {"pagesAscending": _pages_ascending}
)


def parse_money(value: Any) -> Decimal | None:
    """A money string as a Decimal, or None if it is not money. A verbatim copy of the scorer's.

    The scorer is ``reconcile.as_decimal`` in the DocMess repository, which this file cannot
    import. Two parsers that disagree on ``"1.234,56"`` would let the sign check and the scorer
    read different numbers off the same field, so ``check_sign.py`` holds this copy to the
    original on every money string in the answer keys and the runs. Anything in the repository
    passes ``reconcile.as_decimal`` itself as ``sign_check``'s ``parse``.
    """
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    if not isinstance(value, str):
        return None
    text = value.strip().replace(" ", "").replace("\u00a0", "")
    text = re.sub(r"^[A-Z]{0,3}[£$€]?", "", text)
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d{2}", text):  # 1.234,56
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


SIGN_FIELD = "retainer_credit"


def _figure(fields: dict[str, Any], name: str, parse: Callable[[Any], Any]) -> Decimal | None:
    """The figure a field asserts, or None if it asserts none: absent, unreadable, null, or not
    a finite amount. ``Decimal("nan") > 0`` raises, so NaN and Infinity count as not read."""
    field = fields.get(name)
    if not isinstance(field, dict) or field.get("confidence") == "unreadable" or field.get("value") is None:
        return None
    try:
        amount = parse(field["value"])
    except (ArithmeticError, ValueError, TypeError):
        return None
    if not isinstance(amount, Decimal) or not amount.is_finite():
        return None
    return amount


def sign_check(
    records: list[dict[str, Any]], parse: Callable[[Any], Any] | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Protect the sign of an invoice's retainer credit. Returns (checked records, changes).

    The invoice prints the credit negative, on a line reading "Less retainer applied on
    account -9,814.23", and its own arithmetic is ``subtotal + credit == net``. A reading that
    drops the minus sign is still the right amount, and nothing else in the contract notices.
    So, for each invoice whose credit was read:

    - **A, the arithmetic proves the sign.** Subtotal and net were read and ``subtotal - |credit|
      == net`` to the cent: the credit is ``-|credit|``. Only a positive credit changes, and only
      its sign; confidence, evidence and reason stay as they were.
    - **B, the arithmetic contradicts the reading.** Subtotal and net were read and neither sign
      reconciles: one of the three figures is wrong and this cannot say which. The value stays and
      the credit is marked ``low``, with the sums in the reason.
    - **C, the arithmetic cannot be checked.** Subtotal or net was not read and the credit is
      positive. A retainer credit on an invoice is never positive, so it is marked ``low``. The
      value stays: without the arithmetic there is no proof of what it should be.

    Nothing is derived. No figure that was not read is filled in, and no value other than the
    credit's sign is ever changed, which is the same line ``SKILL.md`` draws for the total.

    ``parse`` reads every money string; it defaults to ``parse_money``. The input is not mutated.
    """
    parse = parse or parse_money
    checked = copy.deepcopy(records)
    changes: list[dict[str, Any]] = []
    for index, record in enumerate(checked):
        if not isinstance(record, dict) or record.get("document_type") != "invoice":
            continue
        fields = record.get("fields")
        if not isinstance(fields, dict):
            continue
        credit = _figure(fields, SIGN_FIELD, parse)
        if credit is None:
            continue
        subtotal = _figure(fields, "subtotal", parse)
        net = _figure(fields, "net_amount", parse)
        size = abs(credit)
        note = None
        if subtotal is not None and net is not None:
            if subtotal - size == net:
                if credit <= 0:
                    continue
                part = "A"
            elif subtotal + size == net:
                continue
            else:
                part = "B"
                note = (
                    f"sign check B: subtotal {format(subtotal, 'f')} less {format(size, 'f')} is not net "
                    f"{format(net, 'f')}, and neither is subtotal plus {format(size, 'f')}; check all three figures"
                )
        elif credit > 0:
            unread = [name for name, amount in (("subtotal", subtotal), ("net_amount", net)) if amount is None]
            part = "C"
            note = (
                "sign check C: a retainer credit on an invoice is never positive, and the arithmetic cannot "
                f"be checked because {' and '.join(unread)} {'is' if len(unread) == 1 else 'are'} not read"
            )
        else:
            continue

        field = fields[SIGN_FIELD]
        before = (field.get("value"), field.get("confidence"))
        if part == "A":
            field["value"] = format(-size, "f")
        else:
            reason = field.get("reason")
            if field.get("confidence") == "low" and isinstance(reason, str) and note in reason:
                continue
            field["confidence"] = "low"
            field["reason"] = f"{reason} {note}" if reason else note
        changes.append({
            "index": index,
            "source_file": record.get("source_file"),
            "document_id": record.get("document_id"),
            "part": part,
            "field": SIGN_FIELD,
            "value_before": before[0],
            "value_after": field.get("value"),
            "confidence_before": before[1],
            "confidence_after": field.get("confidence"),
            "note": note,
        })
    return checked, changes


SIGN_CHECK_RULES = "sign-check-v2"


def sign_check_v2(
    records: list[dict[str, Any]], parse: Callable[[Any], Any] | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The sign check, then clear the ``low`` the arithmetic confirms. Returns (checked records, changes).

    ``sign_check`` runs first, unchanged: parts A, B and C above. Then:

    - **A+, the arithmetic confirms the value.** The credit is ``low``, subtotal and net were read
      and neither is ``low`` or ``unreadable``, and ``subtotal - |credit| == net`` to the cent. The
      sum confirms the digits and the sign, which is what the ``low`` doubted, so the credit
      becomes ``high``: evidence kept, reason removed, because a ``high`` carries none. The change
      records the sums and the removed reason, so nothing the reading said is lost.

    A flagged subtotal or net cannot vouch for the credit: the sum would rest on a figure the
    reading itself doubted. A credit B or C flagged is never cleared, because its figures don't
    reconcile or were not all read. A ``low`` credit whose reason already holds the B or C note
    gets no second change from ``sign_check``, so running the check twice changes nothing.

    The changes are ``sign_check``'s and A+'s in record order, so a credit read positive and
    flagged gets two: A, then A+. The input is not mutated.
    """
    parse = parse or parse_money
    checked, changes = sign_check(records, parse)
    for index, record in enumerate(checked):
        if not isinstance(record, dict) or record.get("document_type") != "invoice":
            continue
        fields = record.get("fields")
        if not isinstance(fields, dict):
            continue
        field = fields.get(SIGN_FIELD)
        if not isinstance(field, dict) or field.get("confidence") != "low":
            continue
        credit = _figure(fields, SIGN_FIELD, parse)
        subtotal = _figure(fields, "subtotal", parse)
        net = _figure(fields, "net_amount", parse)
        if credit is None or subtotal is None or net is None:
            continue
        if any(fields[name].get("confidence") in ("low", "unreadable") for name in ("subtotal", "net_amount")):
            continue
        size = abs(credit)
        if subtotal - size != net:
            continue
        reason = field.pop("reason", None)
        field["confidence"] = "high"
        changes.append({
            "index": index,
            "source_file": record.get("source_file"),
            "document_id": record.get("document_id"),
            "part": "A+",
            "field": SIGN_FIELD,
            "value_before": field.get("value"),
            "value_after": field.get("value"),
            "confidence_before": "low",
            "confidence_after": "high",
            "note": (
                f"confirmed by arithmetic: subtotal {format(subtotal, 'f')} less {format(size, 'f')} "
                f"is net {format(net, 'f')}"
            ),
            "reason_before": reason,
        })
    changes.sort(key=lambda change: change["index"])
    return checked, changes


def _same_file(a: Path, b: Path) -> bool:
    if a.resolve() == b.resolve():
        return True
    try:
        return a.exists() and b.exists() and a.samefile(b)
    except OSError:
        return False


def load(path: Path) -> list[dict[str, Any]]:
    """Accept a bare list, or an object with a ``documents`` or ``records`` key.

    Three shapes because a run may hand back any of them, and rejecting a valid extraction over
    its envelope would teach the model to reshape its output until the validator stopped
    complaining -- which is the opposite of what this is for.
    """
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{FINGERPRINT} error: {path} is not valid JSON -- {exc}")

    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("documents", "records", "extractions"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    raise SystemExit(f"{FINGERPRINT} error: {path} is neither a record nor a list of records")


def describe(error: ValidationError, index: int) -> str:
    """A pointer a person can act on, and the contract sentence behind the breach.

    A raw jsonschema message names the keyword that fired, which is accurate and unhelpful:
    "'reason' is a required property" does not say that unreadable means the figure was not
    read and something has to say why. The mapping below turns the keyword back into the rule.
    """
    pointer = error.json_path.replace("$", f"$[{index}]", 1)
    detail = error.message

    field = None
    parts = list(error.absolute_path)
    if len(parts) >= 2 and parts[0] == "fields":
        field = str(parts[1])

    if error.validator == "required" and field:
        missing = detail.split("'")[1] if "'" in detail else "a property"
        if missing == "reason":
            detail = (
                "reason is required. An unreadable field has to say why it could not be read, "
                "and a low has to state the inference the reading depends on"
            )
        elif missing == "evidence":
            detail = (
                "evidence is required on any field that carries a value. It is where on the "
                "page the figure was read, precise enough for a person to go and look"
            )
        elif missing == "value":
            detail = "value is required, and is null only when confidence is unreadable"
    elif error.validator == "not" and field:
        detail = (
            "this shape is not one of the three legal ones: high takes evidence and no reason, "
            "low takes both, unreadable takes reason and no evidence"
        )
    elif error.validator == "enum" and error.absolute_path and error.absolute_path[-1] == "confidence":
        detail = f"{detail}. confidence is one of three words and never a number"
    elif error.validator == "enum" and list(error.absolute_path) == ["fields"]:
        detail = f"{detail} -- this field name is not in the schema's vocabulary"
    elif error.validator == "maxProperties":
        detail = (
            "an out_of_scope document carries no fields. Do not force-fit it to the schema"
        )
    elif error.validator == "pagesAscending":
        detail = f"{detail}. pages is [first, last], inclusive and 1-based"

    return f"{pointer}: {detail}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate DocMess extraction records.")
    ap.add_argument("path", type=Path, help="extractions.json, or any file holding records")
    ap.add_argument("--quiet", "-q", action="store_true", help="Failures only.")
    ap.add_argument(
        "--sign-check",
        type=Path,
        metavar="OUT",
        help="If every record holds, also apply the retainer credit sign check (sign-check-v2: A, B, C, "
        "then A+, which clears the low flag the arithmetic confirms) and write the checked records to "
        "OUT and the list of changes to OUT.changes.json. OUT must be a new file, not the input.",
    )
    args = ap.parse_args()

    changes_path = None
    if args.sign_check is not None:
        changes_path = args.sign_check.with_name(args.sign_check.name + ".changes.json")
        if _same_file(args.sign_check, args.path):
            raise SystemExit(
                f"{FINGERPRINT} error: --sign-check OUT is the input file {args.path}; "
                "write the checked records to a new file"
            )
        if _same_file(changes_path, args.path):
            raise SystemExit(
                f"{FINGERPRINT} error: {args.path} is the change list --sign-check OUT would write; "
                "write the checked records to a new file"
            )

    if not SCHEMA.is_file():
        raise SystemExit(
            f"{FINGERPRINT} error: no schema at {SCHEMA}.\n"
            "This Skill was packaged without its schema/ directory. Zip the Skill directory, "
            "not the SKILL.md."
        )
    if not args.path.is_file():
        raise SystemExit(f"{FINGERPRINT} error: no such file: {args.path}")

    validator = DocMessValidator(json.loads(SCHEMA.read_text()))
    records = load(args.path)

    failures: list[str] = []
    bad_records = 0
    for index, record in enumerate(records):
        errors = sorted(validator.iter_errors(record), key=lambda e: list(e.absolute_path))
        if errors:
            bad_records += 1
            failures.extend(describe(error, index) for error in errors)

    rules = f" +{SIGN_CHECK_RULES}" if args.sign_check is not None else ""
    print(f"{FINGERPRINT}{rules}  {len(records)} records  {args.path}")
    if failures:
        for line in failures:
            print(f"  FAIL  {line}")
        print(
            f"\n{bad_records} of {len(records)} records break the contract "
            f"({len(failures)} breaches). Fix the records, not the validator."
        )
        if args.sign_check is not None:
            for stale in (args.sign_check, changes_path):
                if stale.is_file():
                    stale.unlink()
                    print(f"{SIGN_CHECK_RULES}: not applied; removed stale {stale}")
        return 1

    if not args.quiet:
        flagged = sum(
            1
            for r in records
            for f in (r.get("fields") or {}).values()
            if isinstance(f, dict) and f.get("confidence") in ("low", "unreadable")
        )
        fields = sum(len(r.get("fields") or {}) for r in records)
        print(f"  ok    {fields} fields, {flagged} flagged for review, 0 breaches")

    if args.sign_check is not None:
        checked, changes = sign_check_v2(records)
        args.sign_check.write_text(json.dumps(checked, indent=2) + "\n")
        changes_path.write_text(json.dumps(changes, indent=2) + "\n")
        parts = {p: sum(1 for c in changes if c["part"] == p) for p in ("A", "A+", "B", "C")}
        print(
            f"{SIGN_CHECK_RULES}: A+ {parts['A+']} cleared (confirmed by arithmetic); "
            f"{len(changes)} changes in {changes_path}"
        )
        print(
            f"sign-check: {parts['A'] + parts['B'] + parts['C']} changes "
            f"(A {parts['A']}, B {parts['B']}, C {parts['C']}) -> {args.sign_check}"
        )
        breaches = [
            describe(error, index)
            for index, record in enumerate(checked)
            for error in sorted(validator.iter_errors(record), key=lambda e: list(e.absolute_path))
        ]
        if breaches:
            for line in breaches:
                print(f"  FAIL  {line}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
