#!/usr/bin/env python3
"""Layer B: label-anchored rules over Tesseract's words, with confidence from the words' own scores.

    scripts/ocr_regex.py --purpose test   --run-id ocr-regex-1 [--resume] [--dry-run]
    scripts/ocr_regex.py --purpose tuning --run-id fixture-ocr-regex-1 --corpus-root /tmp/fx --seed 42 --seed 43 --seed 9001
    scripts/ocr_regex.py --purpose tuning --run-id fixture-ocr-regex-1 --corpus-root /tmp/fx --ocr-root /tmp/fx/psm3 --seed 42 --out /tmp/r

The comparison's no-model baseline. It reads ``ocr/<seed>/<stem>.json`` -- Tesseract's words,
boxes and confidences for one verified page -- finds each printed label from ``documents.py``
(``Invoice number``, ``Purchase order``, ``TOTAL DUE``, ...), and reads the value to its right on
the same OCR line, or on the words level with it when Tesseract put the two columns in
different blocks. Client names are the line under ``BILL TO`` or ``PAYMENT RECEIVED FROM``;
``invoices_settled`` is every ``INV-dddd-dddd`` between the remittance's table header and
``TOTAL PAID``.

**It never reads declared fields.** Which fields it tries is a static list per document type,
restated below, not the manifest's ``fields`` -- a baseline that only looked for what the answer
key says is there would be scored on knowing the answer. The manifest supplies the envelope
(``source_file``, ``document_type``, ``document_id``), stamped for every pipeline alike.

**Confidence is the OCR's, mapped by thresholds tuned on fixture pages only.** ``c`` is the
lowest Tesseract confidence among the words the rule consumed for the value (label words
excluded). ``c >= t_high`` is ``high``; ``t_low <= c < t_high`` is ``low`` with the reason
naming both; below ``t_low`` the value is withheld as ``unreadable``. A label that is not on the
page gives ``unreadable`` with ``"not found on page"`` -- the case 7 crop's totals block.

**Frozen.** ``thresholds.json`` records this file's sha256 before the PSM sweep, and the preflight
refuses a test run if the file has changed since. Beside each records file it writes a
``<seed>.trace.json`` naming, per field, the rule and the indices of the words it consumed, so
the mapping can be recomputed from the OCR file without importing this module.

Output: ``runs/<run_id>/<seed>.json`` (records), ``<seed>.failures.json`` and
``<seed>.trace.json``, and ``run.json`` for runs written to the committed ``runs/``. ``--out``
(tuning only) is scratch for rule development and carries no ``run.json``, so two invocations
over the same OCR are byte-identical with ``diff -r``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_preflight as pf  # noqa: E402

FIELD_LISTS: dict[str, tuple[str, ...]] = {
    "invoice": (
        "invoice_number", "client_name", "engagement_ref", "purchase_order", "billing_period", "issue_date",
        "due_date", "subtotal", "retainer_credit", "net_amount", "tax_amount", "total_due", "payment_terms",
    ),
    "remittance": ("remittance_ref", "client_name", "payment_date", "amount_paid", "invoices_settled"),
    "out_of_scope": (),
}

# (field, printed label, kind). The label is what documents.py draws; the kind picks the reader.
# A field may have more than one rule; they are tried in order and the first that reads a value wins.
RULES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "invoice": (
        ("invoice_number", "Invoice number", "ident"),
        ("client_name", "BILL TO", "next_line"),
        ("engagement_ref", "Engagement", "ident"),
        ("purchase_order", "Purchase order", "ident"),
        ("purchase_order", "Please quote", "quoted"),
        ("billing_period", "Billing period", "period"),
        ("issue_date", "Issue date", "date"),
        ("due_date", "Payment due", "date"),
        ("subtotal", "Subtotal", "money"),
        ("retainer_credit", "Less retainer applied on account", "credit"),
        ("net_amount", "Net", "money"),
        ("tax_amount", "VAT at 20%", "money"),
        ("total_due", "TOTAL DUE", "money"),
        ("payment_terms", "Payment terms:", "terms"),
    ),
    "remittance": (
        ("remittance_ref", "Advice number", "ident"),
        ("client_name", "PAYMENT RECEIVED FROM", "next_line"),
        ("payment_date", "Payment date", "date"),
        ("amount_paid", "TOTAL PAID", "money"),
        ("invoices_settled", "INVOICE ... SETTLED", "settled"),
    ),
    "out_of_scope": (),
}
# The printed prefix of each reference, as documents.py numbers them.
IDENT_PREFIX = {"invoice_number": "INV", "engagement_ref": "SOW", "purchase_order": "PO", "remittance_ref": "REM"}
EDGE_JUNK = ".,;:'\"‘’“”`_|~*-–—−"
NOT_FOUND = {"value": None, "confidence": "unreadable", "reason": "not found on page"}
NEXT_LINE_GAP_PX = 60
DASHES = "–—−"


# ------------------------------------------------------------------------------ normalisers


def norm_money(text: str) -> str | None:
    """'1,234.56', '-1,234.56', '−1,234.56' or '1.234,56' -> '1234.56' (a decimal string); else None."""
    t = re.sub(f"[{DASHES}]", "-", text.replace(" ", "").strip())
    t = t.rstrip(".;:-_") if not re.search(r"[.,]\d{2}$", t) else t
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})*,\d{2}", t):
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    return t if re.fullmatch(r"-?\d+\.\d{2}", t) else None


def _calendar_text(text: str) -> str:
    """Stray stops and commas between the parts ('31, August 2026', 'July.2026') read as spaces."""
    return " ".join(re.sub(r"[.,]", " ", text).split())


def norm_date(text: str) -> str | None:
    """'05 July 2026' -> '2026-07-05'."""
    try:
        return datetime.strptime(_calendar_text(text), "%d %B %Y").date().isoformat()
    except ValueError:
        return None


def norm_period(text: str) -> str | None:
    """'June 2026' -> '2026-06'."""
    try:
        return datetime.strptime(_calendar_text(text), "%B %Y").strftime("%Y-%m")
    except ValueError:
        return None


def norm_terms(text: str) -> str | None:
    """The text after 'Payment terms:' up to its first full stop, without the stop."""
    t = text.strip()
    t = t.split(".", 1)[0] if "." in t else t
    return t.strip() or None


def norm_ident(text: str, prefix: str | None = None) -> str | None:
    t = text.strip().strip(EDGE_JUNK)
    if not re.fullmatch(r"[A-Z]{2,4}-[A-Z0-9]+(-[A-Z0-9]+)*", t):
        return None
    return t if prefix is None or t.startswith(prefix + "-") else None


# ------------------------------------------------------------------------------ the mapping


def map_confidence(value: Any, c: float, thresholds: dict[str, Any], rule_id: str, evidence: str) -> dict[str, Any]:
    """§4.5: c against t_high and t_low."""
    t_high, t_low = thresholds["t_high"], thresholds["t_low"]
    if c >= t_high:
        return {"value": value, "confidence": "high", "evidence": evidence}
    if c >= t_low:
        return {
            "value": value,
            "confidence": "low",
            "evidence": evidence,
            "reason": f"OCR word confidence {c:.0f} is below the high threshold {t_high} (thresholds.json); read by rule {rule_id}",
        }
    return {"value": None, "confidence": "unreadable", "reason": f"OCR word confidence {c:.0f} is below the readable threshold {t_low} (thresholds.json)"}


# ------------------------------------------------------------------------------ the rules


def _tok(text: str) -> str:
    return re.sub(r"[^a-z0-9%]", "", text.lower())


def _near(got: str, want: str) -> bool:
    """Equal, or one edit apart when the label word has at least four letters ('rumber', 'paymnt')."""
    if got == want:
        return True
    if len(want) < 4 or abs(len(got) - len(want)) > 1:
        return False
    if len(got) == len(want):
        return sum(a != b for a, b in zip(got, want)) == 1
    short, long_ = sorted((got, want), key=len)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


class Page:
    """An OCR file's words, with the line each belongs to and that line's number."""

    def __init__(self, ocr: dict[str, Any]) -> None:
        self.words = ocr.get("words", [])
        self.keys = [(w["block"], w["par"], w["line"]) for w in self.words]
        self.members: dict[tuple[int, int, int], list[int]] = {}
        for j, key in enumerate(self.keys):
            self.members.setdefault(key, []).append(j)
        order = {key: n for n, key in enumerate(self.members, start=1)}
        self.line_n = [order[k] for k in self.keys]
        self.toks = [_tok(w["text"]) for w in self.words]

    def line(self, i: int) -> list[int]:
        return self.members[self.keys[i]]

    def label_hits(self, label: str) -> list[list[int]]:
        """Every run of consecutive same-line words spelling the label, in page order.

        A label word may be one OCR edit off, and a multi-word label may come out as one word ('BILLTO').
        """
        want = [_tok(t) for t in label.split()]
        joined = "".join(want)
        hits = []
        for run in self.members.values():
            for pos in range(len(run) - len(want) + 1):
                idx = run[pos : pos + len(want)]
                if all(_near(self.toks[j], w) for j, w in zip(idx, want)):
                    hits.append(idx)
            if len(want) > 1:
                hits += [[j] for j in run if self.toks[j] == joined]
        return sorted(hits)

    def right_of(self, label: list[int]) -> list[int]:
        """Words after the label on its OCR line; else the words level with it to its right.

        Punctuation-only specks ('*', '~', '=') are not words for this purpose.
        """
        last = self.words[label[-1]]
        run = self.line(label[-1])
        same = [j for j in run[run.index(label[-1]) + 1 :] if self.toks[j]]
        if same:
            return same
        top, height = self.words[label[0]]["bbox"][1], self.words[label[0]]["bbox"][3]
        edge = last["bbox"][0] + last["bbox"][2]
        level = [
            j for j, w in enumerate(self.words)
            if self.toks[j] and self.keys[j] != self.keys[label[0]] and w["bbox"][0] > edge
            and top - height / 2 <= w["bbox"][1] + w["bbox"][3] / 2 <= top + height * 1.5
        ]
        if not level:
            return []
        nearest = min(level, key=lambda j: self.words[j]["bbox"][0])
        return sorted((j for j in level if self.keys[j] == self.keys[nearest]), key=lambda j: self.words[j]["bbox"][0])

    def next_line(self, label: list[int]) -> list[int]:
        """The words of the first OCR line under the label, starting at the label's left edge."""
        head = self.words[label[0]]
        left, bottom = head["bbox"][0], head["bbox"][1] + head["bbox"][3]
        starts = [j for j, w in enumerate(self.words) if w["bbox"][1] >= bottom - 2 and abs(w["bbox"][0] - left) <= NEXT_LINE_GAP_PX]
        if not starts:
            return []
        first = min(starts, key=lambda j: (self.words[j]["bbox"][1], self.words[j]["bbox"][0]))
        run = sorted(self.line(first), key=lambda j: self.words[j]["bbox"][0])
        run = run[run.index(first) :]
        out = [run[0]]
        for j in run[1:]:
            prev = self.words[out[-1]]["bbox"]
            if self.words[j]["bbox"][0] - (prev[0] + prev[2]) > NEXT_LINE_GAP_PX:
                break
            out.append(j)
        return out


def _read(page: Page, kind: str, candidates: list[int], field: str = "") -> tuple[Any, list[int]] | None:
    """Parse the value of a kind from the candidate words; (value, consumed word indices) or None."""
    words = page.words
    if kind == "ident":
        for j in candidates[:2]:
            value = norm_ident(words[j]["text"], IDENT_PREFIX.get(field))
            if value:
                return value, [j]
        return None
    if kind == "quoted":
        # 'Please quote INV-2026-0912 and PO-63883 with payment.': the reference after 'and'.
        for n, j in enumerate(candidates[:-1]):
            if page.toks[j] == "and":
                nxt = candidates[n + 1]
                value = norm_ident(words[nxt]["text"], IDENT_PREFIX.get(field))
                return (value, [nxt]) if value else None
        return None
    if kind in ("money", "credit"):
        for j in candidates:
            value = norm_money(words[j]["text"])
            if value:
                if kind == "credit" and not value.startswith("-"):
                    value = "-" + value
                return value, [j]
        return None
    if kind in ("date", "period"):
        width = 3 if kind == "date" else 2
        reader = norm_date if kind == "date" else norm_period
        for start in range(min(3, len(candidates))):
            for end in range(start + 1, min(start + width, len(candidates)) + 1):
                idx = candidates[start:end]
                value = reader(" ".join(words[j]["text"] for j in idx))
                if value:
                    return value, idx
        return None
    if kind == "terms":
        idx: list[int] = []
        for j in candidates:
            idx.append(j)
            if "." in words[j]["text"]:
                break
        value = norm_terms(" ".join(words[j]["text"] for j in idx))
        return (value, idx) if value else None
    if kind == "next_line":
        idx = list(candidates)
        while idx and not re.search(r"[A-Za-z0-9]", words[idx[-1]]["text"]):
            idx.pop()
        value = " ".join(words[j]["text"] for j in idx).strip()
        return (value, idx) if value else None
    raise ValueError(kind)


def _settled(page: Page) -> tuple[list[str], list[int], list[int]] | None:
    """(invoice numbers, their word indices, the header label's indices) between the header and TOTAL PAID."""
    def level(a: int, b: int) -> bool:
        wa, wb = page.words[a]["bbox"], page.words[b]["bbox"]
        return abs(wa[1] - wb[1]) <= max(wa[3], wb[3])

    settled = [j for j, t in enumerate(page.toks) if t.startswith("settled")]
    header = next((h for h in page.label_hits("INVOICE") if any(level(h[0], j) for j in settled)), None)
    if header is None:
        return None
    top = page.words[header[0]]["bbox"][1] + page.words[header[0]]["bbox"][3]
    total = page.label_hits("TOTAL PAID")
    bottom = page.words[total[0][0]]["bbox"][1] if total else float("inf")
    found = [
        j for j, w in enumerate(page.words)
        if top <= w["bbox"][1] < bottom and re.fullmatch(r"INV-\d{4}-\d{4}", w["text"].strip().strip(EDGE_JUNK))
    ]
    found.sort(key=lambda j: (page.words[j]["bbox"][1], page.words[j]["bbox"][0]))
    return ([page.words[j]["text"].strip().strip(EDGE_JUNK) for j in found], found, header) if found else None


def extract(document_type: str, ocr: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{field: {"value", "word_idx", "rule_id", "label", "at"}} for the fields a rule found."""
    page = Page(ocr)
    out: dict[str, dict[str, Any]] = {}
    for field, label, kind in RULES[document_type]:
        if field in out:
            continue
        rule_id = f"{document_type}.{field}" + (f".{kind}" if kind == "quoted" else "")
        if kind == "settled":
            hit = _settled(page)
            if hit:
                out[field] = {"value": hit[0], "word_idx": hit[1], "rule_id": rule_id, "label": label}
            continue
        for occurrence in page.label_hits(label):
            candidates = page.next_line(occurrence) if kind == "next_line" else page.right_of(occurrence)
            got = _read(page, kind, candidates, field)
            if got:
                out[field] = {"value": got[0], "word_idx": got[1], "rule_id": rule_id, "label": label.rstrip(":")}
                break
    return out


def evidence(page: Page, word_idx: list[int], label: str) -> str:
    first = page.words[word_idx[0]]
    return f"page 1, OCR line {page.line_n[word_idx[0]]} at x={first['bbox'][0]} y={first['bbox'][1]} px (label '{label}')"


def build_records(
    scan_entries: list[dict[str, Any]],
    ocr_by_file: dict[str, dict[str, Any]],
    thresholds: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    """(records, trace fields) for the entries. Pure; reads only each entry's envelope, never its fields."""
    t = thresholds.get("thresholds", thresholds)
    records, trace = [], {}
    for entry in sorted(scan_entries, key=lambda e: e["source_file"]):
        name, doc_type = entry["source_file"], entry["document_type"]
        ocr = ocr_by_file[name]
        page = Page(ocr)
        found = extract(doc_type, ocr)
        fields: dict[str, Any] = {}
        fields_trace: dict[str, Any] = {}
        for field in FIELD_LISTS[doc_type]:
            hit = found.get(field)
            if hit is None:
                fields[field] = dict(NOT_FOUND)
                fields_trace[field] = {"rule_id": None, "word_idx": []}
                continue
            c = min(page.words[j]["conf"] for j in hit["word_idx"])
            fields[field] = map_confidence(hit["value"], c, t, hit["rule_id"], evidence(page, hit["word_idx"], hit["label"]))
            fields_trace[field] = {"rule_id": hit["rule_id"], "word_idx": list(hit["word_idx"])}
        records.append(
            {
                "source_file": name,
                "pages": [1, 1],
                "document_type": doc_type,
                "document_id": None if doc_type == "out_of_scope" else entry["document_id"],
                "supersedes": None,
                "duplicate_of": None,
                "fields": fields,
            }
        )
        trace[name] = fields_trace
    return records, trace


# ------------------------------------------------------------------------------ the run


def run_seed(ctx: pf.Preflight, seed: int, thresholds: dict[str, Any], ocr_root: Path, out_dir: Path, resume: bool) -> int:
    """Write <seed>.json, .failures.json and .trace.json. Returns the number of records."""
    entries = [p["entry"] for p in ctx.pages if p["seed"] == seed]
    target = out_dir / f"{seed}.json"
    if resume and target.is_file() and (out_dir / f"{seed}.trace.json").is_file():
        return len(json.loads(target.read_text()))
    ocr_by_file, ocr_sha = {}, {}
    for entry in entries:
        path = pf.ocr_file(ocr_root, seed, entry["source_file"])
        raw = path.read_bytes()
        ocr_by_file[entry["source_file"]] = json.loads(raw)
        ocr_sha[entry["source_file"]] = pf.sha256_bytes(raw)
    records, trace = build_records(entries, ocr_by_file, thresholds)
    pf.write_json(target, records)
    pf.write_json(out_dir / f"{seed}.failures.json", [])
    pf.write_json(out_dir / f"{seed}.trace.json", {"ocr_sha256": dict(sorted(ocr_sha.items())), "fields": trace})
    return len(records)


def run_json(ctx: pf.Preflight, started: int, counts: dict[str, Any]) -> dict[str, Any]:
    head = pf.git("rev-parse", "HEAD").stdout.strip()
    test = ctx.purpose == "test"
    info: dict[str, Any] = {
        "run_id": ctx.run_id,
        "pipeline": "ocr_regex",
        "purpose": ctx.purpose,
        "seeds": ctx.seeds,
        "started_at": pf.utc_ms(started),
        "finished_at": pf.utc_ms(time.time_ns()),
        "git_head": head,
    }
    if test:
        info.update({k: ctx.stamps.get(k) for k in ("manifests_commit", "compare_rules_sha256", "compare_rules_commit", "guarded_commit")})
        info.update(pf.rehearsal_fields(ctx.stamps.get("guarded_commit")))
    info.update(
        {
            "thresholds_sha256": pf.sha256_file(pf.THRESHOLDS) if pf.THRESHOLDS.is_file() else None,
            "pixel_reference_sha256": pf.pixel_reference_sha256(ctx.purpose),
            "prompt_sha256s": None,
            "image_id": json.loads(pf.IMAGE_JSON.read_text()).get("image_id") if pf.IMAGE_JSON.is_file() else None,
            "model_requested": None,
            "models_returned": [],
            "params": {"field_lists": {k: len(v) for k, v in FIELD_LISTS.items()}, "rules_sha256": pf.sha256_file(Path(__file__))},
            "sdk": None,
            "counts": counts,
            "disclosures": pf.disclosures(info.get("guarded_changes_after_rehearsal"), model=False),
        }
    )
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--purpose", choices=("test", "tuning"), required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--corpus-root", type=Path, help="The scratch fixture tree (tuning).")
    ap.add_argument("--seed", type=int, action="append", help="Repeatable. Every test seed when omitted (test).")
    ap.add_argument("--ocr-root", type=Path, help="Tuning only: a scratch OCR tree in place of scorecard/ocr-compare/ocr.")
    ap.add_argument("--out", type=Path, help="Tuning only: a scratch directory in place of scorecard/ocr-compare/runs.")
    ap.add_argument("--resume", action="store_true", help="Process only seeds with no records file yet.")
    ap.add_argument("--dry-run", action="store_true", help="Run the preflight and verify every page's pixels; nothing else.")
    args = ap.parse_args()
    if args.purpose == "test" and (args.ocr_root or args.out):
        ap.error("--ocr-root and --out are tuning-only (scratch rule development)")

    started = time.time_ns()
    ctx = pf.preflight(args.purpose, "ocr_regex", args.seed, args.corpus_root, args.run_id, args.resume, None,
                       dry_run=args.dry_run, out=args.out, ocr_root=args.ocr_root)
    if args.dry_run:
        pf.report_ok(ctx)
        return 0
    if pf.THRESHOLDS.is_file():
        thresholds = json.loads(pf.THRESHOLDS.read_text())["thresholds"]
    else:
        thresholds = {"t_high": 0, "t_low": 0}
        print("note: no thresholds.json yet; mapping with t_high 0 and t_low 0 (rule development only)")
    out_dir = (args.out or pf.RUNS) / args.run_id
    total = 0
    for seed in ctx.seeds:
        total += run_seed(ctx, seed, thresholds, args.ocr_root or pf.OCR_DIR, out_dir, args.resume)
    if args.out is None:
        counts = {"pages": len(ctx.pages), "records": total, "failures_by_kind": {}, "repairs": 0, "retried_attempts": 0, "resumed": 0}
        pf.write_json(out_dir / "run.json", run_json(ctx, started, counts))
    print(f"{args.run_id}: {total} records over {len(ctx.seeds)} seeds -> {pf.display(out_dir)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
