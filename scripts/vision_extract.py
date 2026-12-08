#!/usr/bin/env python3
"""Layer A and the vision model: one call per scanned page, every attempt on the ledger.

    scripts/vision_extract.py --write-prompts [--out DIR]
    scripts/vision_extract.py --pipeline vision    --purpose smoke  --run-id smoke --corpus-root /tmp/fx --seed 42 --limit 2 --out /tmp/fx/smoke-runs
    scripts/vision_extract.py --pipeline vision    --purpose tuning --run-id fixture-vision-1 --corpus-root /tmp/fx --seed 42 --seed 43 --seed 9001
    scripts/vision_extract.py --pipeline ocr_model --purpose test   --run-id ocr-model-1 [--resume] [--dry-run]

Two of the comparison's three pipelines are a model reading a page: ``vision`` sends the
verified page image, ``ocr_model`` (layer A) sends Tesseract's lines for the same pixels and
never the image. Both get the extract-to-schema Skill as their system prompt, built once by
``--write-prompts`` and committed, and both are validated by the Skill's own ``validate.py``.

**One primary call per page, ever.** Before each page the runner reads ``calls.jsonl``; a page
with any row for its ``(run_id, pipeline, seed, source_file)`` is never called again, so a
disappointing answer cannot be re-rolled. The pipeline is part of the key because both smoke
runs share the run id ``smoke``. ``--resume`` is crash recovery only: it calls pages with no row at
all, and gives the page a crash left without an outcome (the last page the run attempted) an
``interrupted`` failures entry. Any other page with rows but no outcome had its outcome removed;
the run stops before calling anything rather than skip it or paper over it. An
invalid reply gets exactly one ``repair`` turn in the same conversation -- the JSON error, or
``validate.py``'s fingerprint and ``describe()`` lines -- and a second failure is a failures
entry, not a third call.

**Every attempt is a row, written first.** Each attempt is appended to ``calls.jsonl`` and
``fsync``ed before its record or failures entry exists, with its tokens and ``usd`` priced from
``pricing.json``. HTTP 429/529/5xx and connection errors are retried up to 8 attempts per call,
honouring ``retry-after`` and otherwise waiting ``min(300, 5*2^(k-1))`` s plus jitter; any other
4xx stops the run. Three consecutive ``api_error`` pages stop it (S3, exit 2). A returned model
that does not start ``claude-sonnet-5-5``, or a test call whose ``model_returned`` differs from
the first test row's, stops it after the row is logged (S2, exit 4). Smoke runs check the
10-row cap before every attempt (S1, exit 1).

**No client until it is needed.** ``anthropic`` is imported only by ``make_client``, which reads
the key from ``.env`` without printing it; ``--dry-run`` and ``--write-prompts`` never make one.
The transport is a parameter of the runner, so the offline check drives it with a stub.
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_preflight as pf  # noqa: E402
import ocr_regex  # noqa: E402
import page_pixels  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MODEL = "claude-sonnet-5-5"
MAX_TOKENS = 4096
MAX_ATTEMPTS = 8
RETRYABLE = (429, 500, 502, 503, 504, 529)
MAX_IMAGE_B64 = 10 * 1024 * 1024
SKILL = "skills/extract-to-schema/SKILL.md"
SCHEMA = "schema/extraction.schema.json"
CLASSIFY = "skills/classify-document/SKILL.md"
SOURCES = (SKILL, SCHEMA, CLASSIFY)
VALIDATE_PY = REPO / "skills" / "extract-to-schema" / "scripts" / "validate.py"
PROMPT_FILES = ("vision-system.md", "ocr-model-system.md", "vision-user.txt", "ocr-model-user.txt")
SYSTEM_FILE = {"vision": "vision-system.md", "ocr_model": "ocr-model-system.md"}
USER_FILE = {"vision": "vision-user.txt", "ocr_model": "ocr-model-user.txt"}
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
ENVELOPE = ("source_file", "pages", "document_type", "document_id", "supersedes", "duplicate_of")

WHAT_TO_RETURN = """## What to return

The harness that called you supplies the record envelope (`source_file`, `pages`, `document_type`,
`document_id`, `supersedes`, `duplicate_of`) from upstream classification and validates your output with
this Skill's own validator (`docmess-validate/1`). You cannot run scripts here. Return exactly one JSON
object, `{"fields": {…}}`, and nothing before or after it. If the validator rejects it, you will be shown
its failure lines once. Fix the record; do not argue with the validator.
"""
ENVELOPE_SENTENCE = "The harness supplies this envelope for every record, from upstream classification; you return only `fields`."
VOCABULARY_INTRO = (
    "These are the names a field may have on each type. It is a vocabulary, not a list to fill: the rules above "
    "decide which fields a document asserts, and where they disagree with this list, the rules win."
)
OCR_SECTION = """## Your input is OCR output, not the page

You cannot see the page. What you are given instead is Tesseract's reading of it, and those OCR lines are
your view of the page. Each line gives its pixel position on the page, y then x, then its text, then each
word's Tesseract confidence from 0 to 100, in word order. Every rule below applies to that text as it would
to the page. Where this Skill says "look at the page", read the OCR lines.

"""
HEADER = "source_file: {f}\npages: [1, 1]\ndocument_type: {t}\n\n"
VISION_USER = HEADER + "The image is the page image stored in this file, scanned at 200 DPI. Return the JSON object.\n"
OCR_USER = HEADER + "Tesseract 5.5.0 output, one OCR line per row: y, x, text | word confidences in order:\n{lines}\n"


def stop(line: str, code: int) -> None:
    print(line, file=sys.stderr)
    raise SystemExit(code)


def sha256_text(text: str) -> str:
    return pf.sha256_bytes(text.encode("utf-8"))


# ------------------------------------------------------------------------------ prompts


def dirty_sources() -> list[str]:
    """The prompt sources that are untracked or differ from HEAD."""
    return pf.uncommitted(SOURCES)


def sources_commit() -> str:
    """The newest commit touching any of the three sources -- never HEAD."""
    return pf.git("log", "-1", "--format=%H", "--", *SOURCES).stdout.strip()


def _lines(path: str, first: int, last: int, starts: tuple[str, str]) -> list[str]:
    lines = (REPO / path).read_text(encoding="utf-8").splitlines(keepends=True)
    if not (lines[first - 1].startswith(starts[0]) and lines[last - 1].startswith(starts[1])):
        raise SystemExit(f"error: {path}:{first}-{last} no longer starts {starts[0]!r} and ends {starts[1]!r}; the prompt recipe needs updating")
    return lines


def build_prompts() -> dict[str, str]:
    """The four prompt files' text, from the three sources as they stand."""
    skill = _lines(SKILL, 153, 168, ("## Validate before you hand anything back", "## Do not"))
    body = "".join(skill[4:152]) + WHAT_TO_RETURN + "".join(skill[166:])
    envelope = _lines(CLASSIFY, 22, 32, ("```json", "```"))[21:32]
    vocabulary = "".join(
        f"- `{t}`: " + (", ".join(f"`{f}`" for f in names) if names else "none; `fields` is `{}`") + "\n"
        for t, names in ocr_regex.FIELD_LISTS.items()
    )
    schema = (REPO / SCHEMA).read_text(encoding="utf-8")
    tail = (
        "\n## The record envelope\n\n" + "".join(envelope) + "\n" + ENVELOPE_SENTENCE + "\n"
        "\n## Field vocabulary by document type\n\n" + VOCABULARY_INTRO + "\n\n" + vocabulary
        + "\n## The schema\n\n```json\n" + schema + ("" if schema.endswith("\n") else "\n") + "```\n"
    )
    vision = body.rstrip("\n") + "\n" + tail
    anchor = "## The shape of a field"
    if vision.count(anchor) != 1:
        raise SystemExit(f"error: {SKILL} has {vision.count(anchor)} '{anchor}' headings; the OCR section needs exactly one anchor")
    return {
        "vision-system.md": vision,
        "ocr-model-system.md": vision.replace(anchor, OCR_SECTION + anchor, 1),
        "vision-user.txt": VISION_USER,
        "ocr-model-user.txt": OCR_USER,
    }


def write_prompts(out: Path) -> list[Path]:
    """--write-prompts: the four files and manifest.json, or nothing if a source is dirty."""
    dirty = dirty_sources()
    if dirty:
        stop(f"error: prompt sources differ from HEAD: {', '.join(dirty)}", 1)
    texts = build_prompts()
    manifest = {
        "files": {name: sha256_text(text) for name, text in texts.items()},
        "sources": {path: pf.sha256_file(REPO / path) for path in SOURCES},
        "sources_commit": sources_commit(),
    }
    written = []
    for name, text in texts.items():
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(text, encoding="utf-8")
        written.append(out / name)
    pf.write_json(out / "manifest.json", manifest)
    return [*written, out / "manifest.json"]


def load_prompts(root: Path | None = None) -> dict[str, str]:
    root = Path(root or pf.PROMPTS)
    return {name: (root / name).read_text(encoding="utf-8") for name in PROMPT_FILES}


# ------------------------------------------------------------------------------ the request


def ocr_lines(ocr: dict[str, Any]) -> str:
    return "\n".join(f"y={ln['y']:04d} x={ln['x']:04d} | {ln['text']} | {' '.join(str(c) for c in ln['confs'])}" for ln in ocr["lines"])


def user_text(page: dict[str, Any], pipeline: str, prompts: dict[str, str]) -> str:
    entry = page["entry"]
    template = prompts[USER_FILE[pipeline]].rstrip("\n")
    fill = {"f": entry["source_file"], "t": entry["document_type"]}
    if pipeline == "ocr_model":
        fill["lines"] = ocr_lines(page["ocr"])
    return template.format(**fill)


def build_request(page: dict[str, Any], pipeline: str, prompts: dict[str, str] | None = None) -> dict[str, Any]:
    """The messages.create kwargs for one page. Pure apart from reading the committed prompts."""
    prompts = prompts or load_prompts()
    content: list[dict[str, Any]] = []
    if pipeline == "vision":
        data = base64.standard_b64encode(page["png"]).decode("ascii")
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}})
    content.append({"type": "text", "text": user_text(page, pipeline, prompts)})
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": prompts[SYSTEM_FILE[pipeline]], "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}],
    }


# ------------------------------------------------------------------------------ the client


@dataclass
class Reply:
    """One attempt's outcome, whatever the transport. status None is a connection error or timeout."""

    status: int | None
    text: str = ""
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    stop_reason: str | None = None
    request_id: str | None = None
    error_type: str | None = None
    retry_after: float | None = None


Transport = Callable[[dict[str, Any]], Reply]


def load_key() -> str:
    """ANTHROPIC_API_KEY from .env (or the environment). Never printed."""
    env = REPO / ".env"
    if env.is_file():
        for line in env.read_text().splitlines():
            key, _, value = line.strip().partition("=")
            if key.strip().removeprefix("export ").strip() == "ANTHROPIC_API_KEY" and value.strip():
                return value.strip().strip("'\"")
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    raise SystemExit("error: ANTHROPIC_API_KEY is not in .env or the environment\n  fix: add it to .env (never commit it)")


def make_client() -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=load_key(), max_retries=0, timeout=300)


def anthropic_transport(client: Any) -> Transport:
    import anthropic

    def send(request: dict[str, Any]) -> Reply:
        try:
            msg = client.messages.create(**request)
        except anthropic.APIStatusError as exc:
            headers = exc.response.headers
            after = headers.get("retry-after")
            try:
                wait = float(after) if after is not None else None
            except ValueError:
                wait = None
            return Reply(exc.status_code, request_id=headers.get("request-id"), error_type=type(exc).__name__, retry_after=wait)
        except anthropic.APIConnectionError as exc:
            return Reply(None, error_type=type(exc).__name__)
        text = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
        usage = {k: int(getattr(msg.usage, k, 0) or 0) for k in TOKEN_KEYS}
        return Reply(200, text, msg.model, usage, msg.stop_reason, getattr(msg, "_request_id", None))

    return send


# ------------------------------------------------------------------------------ parsing and validation


FENCE = re.compile(r"\A\s*```[A-Za-z]*[ \t]*\n(.*?)\n?```\s*\Z", re.S)


def load_validator() -> tuple[Any, Any]:
    """(validate module, DocMessValidator on the schema). The Skill's own validator, not a copy."""
    spec = importlib.util.spec_from_file_location("docmess_validate", VALIDATE_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, module.DocMessValidator(json.loads((REPO / SCHEMA).read_text()))


@dataclass
class Parsed:
    record: dict[str, Any] | None
    kind: str | None  # None, "invalid_json" or "validation"
    detail: str
    repair: str
    errors: int | None
    ignored: list[str]


def stamp(entry: dict[str, Any], fields: Any) -> dict[str, Any]:
    record = {
        "source_file": entry["source_file"],
        "pages": list(entry["pages"]),
        "document_type": entry["document_type"],
        "document_id": None if entry["document_type"] == "out_of_scope" else entry["document_id"],
        "supersedes": None,
        "duplicate_of": None,
    }
    if fields is not None:
        record["fields"] = fields
    return record


def parse_reply(text: str, stop_reason: str | None, entry: dict[str, Any], validate: Any, validator: Any) -> Parsed:
    """Strip one fence, parse, take fields, stamp the envelope from scan_only, validate."""
    if stop_reason == "max_tokens":
        error = f"the reply stopped at max_tokens ({MAX_TOKENS}) before it was complete"
        return Parsed(None, "invalid_json", error, f"Your reply was not one JSON object: {error}. Return only the JSON object.", None, [])
    fenced = FENCE.match(text)
    body = fenced.group(1) if fenced else text
    try:
        obj = json.loads(body)
        if not isinstance(obj, dict):
            raise ValueError(f"it is a JSON {type(obj).__name__}, not an object")
    except ValueError as exc:
        return Parsed(None, "invalid_json", str(exc), f"Your reply was not one JSON object: {exc}. Return only the JSON object.", None, [])
    ignored = sorted(k for k in obj if k in ENVELOPE)
    record = stamp(entry, obj.get("fields"))
    errors = sorted(validator.iter_errors(record), key=lambda e: [str(p) for p in e.absolute_path])
    if not errors:
        return Parsed(record, None, "", "", 0, ignored)
    lines = [f"{validate.FINGERPRINT}  1 records  <in-process>"] + [f"  FAIL  {validate.describe(e, 0)}" for e in errors]
    return Parsed(None, "validation", "; ".join(validate.describe(e, 0) for e in errors),
                  "\n".join(lines) + "\nFix the record; return only the corrected JSON object.", len(errors), ignored)


# ------------------------------------------------------------------------------ the runner


def jitter() -> float:
    return random.random()


def backoff(k: int) -> float:
    return min(300, 5 * 2 ** (k - 1)) + jitter()


def usd(usage: dict[str, int], prices: dict[str, float]) -> float:
    return round(
        (usage.get("input_tokens", 0) * prices["input"] + usage.get("cache_creation_input_tokens", 0) * prices["cache_write_5m"]
         + usage.get("cache_read_input_tokens", 0) * prices["cache_read"] + usage.get("output_tokens", 0) * prices["output"]) / 1e6,
        8,
    )


def sdk_versions() -> dict[str, str | None]:
    out = {}
    for name in ("anthropic", "httpx", "pydantic"):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out


class Runner:
    """One model run over the preflighted pages, sequentially, with the ledger as the source of truth."""

    def __init__(self, ctx: pf.Preflight, transport: Transport, out_dir: Path, ocr_root: Path | None, resume: bool,
                 *, sleep: Callable[[float], None] = time.sleep) -> None:
        self.ctx, self.send, self.out_dir, self.resume, self.sleep = ctx, transport, out_dir, resume, sleep
        self.pipeline = ctx.pipeline
        self.ocr_root = Path(ocr_root) if ocr_root else pf.OCR_DIR
        self.prompts = load_prompts()
        self.system_sha = sha256_text(self.prompts[SYSTEM_FILE[self.pipeline]])
        self.prices = json.loads(pf.PRICING.read_text())["per_mtok"]
        self.validate, self.validator = load_validator()
        self.test = ctx.purpose == "test"
        self.counts: dict[str, Any] = {"pages": len(ctx.pages), "records": 0, "failures_by_kind": {}, "repairs": 0, "retried_attempts": 0, "resumed": 0}
        self.models: list[str] = []
        self.consecutive_api = 0
        self.outputs: dict[int, tuple[list[dict], list[dict]]] = {}

    # -- the ledger

    def row(self, page: dict[str, Any], call: str, k: int, reply: Reply, ts: int, end: int, extra: dict[str, Any]) -> dict[str, Any]:
        ok = reply.status == 200
        usage = {key: (reply.usage.get(key, 0) if ok else 0) for key in TOKEN_KEYS}
        ts_s, end_s = pf.utc_ms(ts), pf.utc_ms(end)
        out = {
            "ts": ts_s,
            "ts_end": end_s,
            "wall_s": (pf.parse_ms(end_s) - pf.parse_ms(ts_s)) / 1000,
            "run_id": self.ctx.run_id,
            "pipeline": self.pipeline,
            "purpose": self.ctx.purpose,
            "seed": page["seed"],
            "source_file": page["entry"]["source_file"],
            "page": 1,
            "page_sha256": page["page_sha256"],
            "call": call,
            "attempt": k,
            "retried": not ok,
            "http_status": reply.status,
            "error_type": reply.error_type,
            "request_id": reply.request_id,
            "model_requested": MODEL,
            "model_returned": reply.model if ok else None,
            **usage,
            "usd": usd(usage, self.prices),
            "stop_reason": reply.stop_reason if ok else None,
            "max_tokens": MAX_TOKENS,
            "temperature": "default",
            "system_prompt_sha256": self.system_sha,
            "user_prompt_sha256": page["user_sha256"],
            "ocr_sha256": page.get("ocr_sha256"),
            "validate_ok": None,
            "validate_errors": None,
            "envelope_keys_ignored": [],
            "load1": round(os.getloadavg()[0], 2),
            "manifests_commit": self.ctx.stamps.get("manifests_commit") if self.test else None,
            "compare_rules_sha256": self.ctx.stamps.get("compare_rules_sha256") if self.test else None,
        }
        out.update(extra)
        pf.append_jsonl(pf.CALLS, out)
        page["rows"].append(out)
        if not ok:
            self.counts["retried_attempts"] += 1
        return out

    def smoke_cap(self) -> None:
        if self.ctx.purpose == "smoke" and sum(1 for r in pf.read_jsonl(pf.CALLS) if r.get("purpose") == "smoke") >= pf.SMOKE_CAP:
            stop("error: smoke cap: this attempt would be smoke row 11; stopping", 1)

    def model_checks(self, row: dict[str, Any]) -> None:
        got = row["model_returned"] or ""
        if got not in self.models:
            self.models.append(got)
        if not got.startswith(MODEL):
            stop(f"error: model_returned {got} does not start with {MODEL}; stopping", 4)
        if self.test:
            first = next(r["model_returned"] for r in pf.read_jsonl(pf.CALLS) if r.get("purpose") == "test" and r.get("http_status") == 200)
            if got != first:
                stop(f"error: model_returned {got} != {first} (first purpose:test row); stopping", 4)

    def call(self, page: dict[str, Any], name: str, request: dict[str, Any]) -> tuple[Reply, int, int, int] | None:
        """One logical call: up to 8 attempts. (reply, attempt, ts, ts_end) on HTTP 200, None when they run out."""
        where = f"{page['seed']}/{page['entry']['source_file']}#1"
        for k in range(1, MAX_ATTEMPTS + 1):
            self.smoke_cap()
            ts = time.time_ns()
            reply = self.send(request)
            end = time.time_ns()
            if reply.status == 200:
                return reply, k, ts, end
            self.row(page, name, k, reply, ts, end, {})
            if reply.status is not None and reply.status not in RETRYABLE:
                stop(f"error: HTTP {reply.status} ({reply.error_type}) on {where}, {name} attempt {k}; stopping", 1)
            if k < MAX_ATTEMPTS:
                self.sleep(reply.retry_after if reply.retry_after is not None else backoff(k))
        return None

    # -- one page

    def outcome(self, seed: int) -> tuple[list[dict], list[dict]]:
        if seed not in self.outputs:
            records = failures = []
            if self.resume:
                path = self.out_dir / f"{seed}.json"
                records = json.loads(path.read_text()) if path.is_file() else []
                path = self.out_dir / f"{seed}.failures.json"
                failures = json.loads(path.read_text()) if path.is_file() else []
            self.outputs[seed] = (list(records), list(failures))
        return self.outputs[seed]

    def persist(self, seed: int) -> None:
        records, failures = self.outputs[seed]
        records.sort(key=lambda r: r["source_file"])
        pf.write_json(self.out_dir / f"{seed}.json", records)
        pf.write_json(self.out_dir / f"{seed}.failures.json", failures)

    def fail(self, page: dict[str, Any], kind: str, detail: str) -> None:
        _, failures = self.outcome(page["seed"])
        failures.append({"source_file": page["entry"]["source_file"], "page_sha256": page["page_sha256"], "kind": kind,
                         "detail": detail, "ledger_ts": [r["ts"] for r in page["rows"]]})
        self.persist(page["seed"])

    def timing(self, page: dict[str, Any]) -> None:
        if not self.test or not page["rows"]:
            return
        load1, others = pf.host_load()
        rows = page["rows"]
        retried = [r for r in rows if r["retried"]]
        pf.append_jsonl(pf.TIMING, {
            "kind": "row", "ts": rows[0]["ts"], "pass": "run", "run_id": self.ctx.run_id, "stage": self.pipeline,
            "seed": page["seed"], "source_file": page["entry"]["source_file"], "page_sha256": page["page_sha256"],
            "wall_s": round(sum(r["wall_s"] for r in rows if not r["retried"]), 3), "load1": load1, "other_jobs": others,
            "retried": bool(retried), "retry_count": len(retried),
        })

    def attempt_page(self, page: dict[str, Any]) -> str:
        """primary, then at most one repair. Returns the outcome kind ('record' or a failures kind)."""
        entry = page["entry"]
        if self.pipeline == "vision":
            page["png"] = page_pixels.png_bytes(page_pixels.verified_scan(self.ctx.purpose, page["seed"], entry["source_file"], self.ctx.corpus_root))
            size = len(base64.standard_b64encode(page["png"]))
            if size > MAX_IMAGE_B64:
                stop(f"error: {page['seed']}/{entry['source_file']}#1 is {size} bytes of base64, over the 10 MB image limit; stopping", 1)
        else:
            raw = pf.ocr_file(self.ocr_root, page["seed"], entry["source_file"]).read_bytes()
            page["ocr"], page["ocr_sha256"] = json.loads(raw), pf.sha256_bytes(raw)
        request = build_request(page, self.pipeline, self.prompts)
        page["user_sha256"] = sha256_text(request["messages"][0]["content"][-1]["text"])

        got = self.call(page, "primary", request)
        if got is None:
            self.fail(page, "api_error", f"primary: {MAX_ATTEMPTS} attempts failed")
            return "api_error"
        parsed = self.logged(page, "primary", got)
        if parsed.record is None:
            self.counts["repairs"] += 1
            repair = {**request, "messages": [*request["messages"], {"role": "assistant", "content": got[0].text}, {"role": "user", "content": parsed.repair}]}
            again = self.call(page, "repair", repair)
            if again is None:
                self.fail(page, "api_error", f"repair: {MAX_ATTEMPTS} attempts failed")
                return "api_error"
            parsed = self.logged(page, "repair", again)
            if parsed.record is None:
                self.fail(page, parsed.kind, parsed.detail)
                return parsed.kind
        records, _ = self.outcome(page["seed"])
        records.append(parsed.record)
        self.persist(page["seed"])
        return "record"

    def logged(self, page: dict[str, Any], name: str, got: tuple[Reply, int, int, int]) -> Parsed:
        reply, k, ts, end = got
        parsed = parse_reply(reply.text, reply.stop_reason, page["entry"], self.validate, self.validator)
        row = self.row(page, name, k, reply, ts, end, {"validate_ok": parsed.record is not None, "validate_errors": parsed.errors,
                                                     "envelope_keys_ignored": parsed.ignored})
        self.model_checks(row)
        return parsed

    # -- the run

    def run(self) -> None:
        ledger = [r for r in pf.read_jsonl(pf.CALLS) if r.get("run_id") == self.ctx.run_id and r.get("pipeline") == self.pipeline]
        seen: dict[tuple[int, str], list[dict]] = {}
        for r in ledger:
            seen.setdefault((r.get("seed"), r.get("source_file")), []).append(r)
        last = max(ledger, key=lambda r: r["ts"]) if ledger else None
        last_key = (last["seed"], last["source_file"]) if last else None
        pages = sorted(self.ctx.pages, key=lambda p: (p["seed"], p["entry"]["source_file"]))

        def resolved(seed: int, name: str) -> bool:
            records, failures = self.outcome(seed)
            return any(r["source_file"] == name for r in records + failures)

        removed = [f"{p['seed']}/{p['entry']['source_file']}#1" for p in pages
                   if (key := (p["seed"], p["entry"]["source_file"])) in seen and key != last_key and not resolved(*key)]
        if removed:
            stop(f"error: {removed[0]} has ledger rows for run {self.ctx.run_id} ({self.pipeline}) but no record or failures entry, "
                 f"and is not the last page the run attempted; a removed outcome is never re-called; stopping"
                 + "".join(f"\n  {k}" for k in removed), 1)
        for page in pages:
            seed, name = page["seed"], page["entry"]["source_file"]
            page = {**page, "rows": []}
            if resolved(seed, name):
                continue
            rows = seen.get((seed, name))
            if rows:
                page["rows"] = rows
                self.fail(page, "interrupted", "ledger rows but no record or failures entry (a crash after the call); never called again")
                self.counts["resumed"] += 1
                continue
            if self.resume:
                self.counts["resumed"] += 1
            kind = self.attempt_page(page)
            self.timing(page)
            self.consecutive_api = self.consecutive_api + 1 if kind == "api_error" else 0
            print(f"{seed}/{name}#1: {kind}")
            if self.consecutive_api >= 3:
                stop("error: three consecutive api_error pages; stopping", 2)
        for seed in sorted({p["seed"] for p in self.ctx.pages}):
            self.outcome(seed)
            self.persist(seed)

    def tally(self) -> None:
        self.counts["records"] = sum(len(r) for r, _ in self.outputs.values())
        kinds: dict[str, int] = {}
        for _, failures in self.outputs.values():
            for f in failures:
                kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
        self.counts["failures_by_kind"] = dict(sorted(kinds.items()))


def run_json(runner: Runner, started: int, finished: bool) -> dict[str, Any]:
    ctx = runner.ctx
    info: dict[str, Any] = {
        "run_id": ctx.run_id,
        "pipeline": ctx.pipeline,
        "purpose": ctx.purpose,
        "seeds": ctx.seeds,
        "started_at": pf.utc_ms(started),
        "finished_at": pf.utc_ms(time.time_ns()) if finished else None,
        "git_head": pf.git("rev-parse", "HEAD").stdout.strip(),
    }
    if runner.test:
        info.update({k: ctx.stamps.get(k) for k in ("manifests_commit", "compare_rules_sha256", "compare_rules_commit", "guarded_commit")})
        info.update(pf.rehearsal_fields(ctx.stamps.get("guarded_commit")))
    manifest = json.loads((pf.PROMPTS / "manifest.json").read_text()).get("files", {}) if (pf.PROMPTS / "manifest.json").is_file() else {}
    runner.tally()
    info.update(
        {
            "thresholds_sha256": pf.sha256_file(pf.THRESHOLDS) if pf.THRESHOLDS.is_file() else None,
            "pixel_reference_sha256": pf.pixel_reference_sha256(ctx.purpose),
            "prompt_sha256s": {n: manifest.get(n) for n in (SYSTEM_FILE[ctx.pipeline], USER_FILE[ctx.pipeline])},
            "image_id": (json.loads(pf.IMAGE_JSON.read_text()).get("image_id") if pf.IMAGE_JSON.is_file() else None) if ctx.pipeline == "ocr_model" else None,
            "model_requested": MODEL,
            "models_returned": sorted(runner.models),
            "params": {"max_tokens": MAX_TOKENS, "temperature": "default", "thinking": None, "cache_control": "ephemeral",
                       "max_attempts": MAX_ATTEMPTS, "backoff": "retry-after, else min(300, 5*2^(k-1)) s + up to 1 s jitter",
                       "repair_turns": 1, "client": {"max_retries": 0, "timeout": 300}},
            "sdk": sdk_versions(),
            "counts": runner.counts,
            "disclosures": pf.disclosures(info.get("guarded_changes_after_rehearsal"), model=True),
        }
    )
    return info


def main(argv: list[str] | None = None, *, transport: Transport | None = None, sleep: Callable[[float], None] = time.sleep) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write-prompts", action="store_true", help="Build prompts/ from the Skill, the schema and classify-document.")
    ap.add_argument("--pipeline", choices=("vision", "ocr_model"))
    ap.add_argument("--purpose", choices=pf.PURPOSES)
    ap.add_argument("--run-id")
    ap.add_argument("--corpus-root", type=Path, help="The scratch fixture tree (tuning, smoke).")
    ap.add_argument("--seed", type=int, action="append", help="Repeatable. Every test seed when omitted (test).")
    ap.add_argument("--ocr-root", type=Path, help="ocr_model, tuning or smoke: OCR files in place of scorecard/ocr-compare/ocr.")
    ap.add_argument("--out", type=Path, help="--write-prompts: where the prompts go. smoke (required) and tuning: in place of runs/.")
    ap.add_argument("--limit", type=int, help="smoke and tuning: only the first N pages.")
    ap.add_argument("--resume", action="store_true", help="Crash recovery: call only pages with no ledger row.")
    ap.add_argument("--dry-run", action="store_true", help="Run the preflight and verify every page's pixels; no client.")
    args = ap.parse_args(argv)

    if args.write_prompts:
        out = args.out or pf.PROMPTS
        for path in write_prompts(out):
            print(f"{pf.display(path)}  {pf.sha256_file(path)}")
        return 0
    if not (args.pipeline and args.purpose and args.run_id):
        ap.error("--pipeline, --purpose and --run-id are required (or --write-prompts)")
    if args.purpose == "test" and (args.out or args.ocr_root or args.limit is not None):
        ap.error("--out, --ocr-root and --limit are not for --purpose test; a test run covers every page in runs/")
    if args.ocr_root and args.pipeline != "ocr_model":
        ap.error("--ocr-root is for --pipeline ocr_model")

    started = time.time_ns()
    ctx = pf.preflight(args.purpose, args.pipeline, args.seed, args.corpus_root, args.run_id, args.resume, None,
                       dry_run=args.dry_run, out=args.out, ocr_root=args.ocr_root, limit=args.limit)
    if args.dry_run:
        pf.report_ok(ctx)
        return 0
    if transport is None:
        transport = anthropic_transport(make_client())
    out_dir = (args.out or pf.RUNS) / ctx.run_id
    runner = Runner(ctx, transport, out_dir, args.ocr_root, args.resume, sleep=sleep)
    finished = False
    try:
        runner.run()
        finished = True
    finally:
        pf.write_json(out_dir / "run.json", run_json(runner, started, finished))
    print(f"{ctx.run_id}: {runner.counts['records']} records, failures {runner.counts['failures_by_kind']} -> {pf.display(out_dir)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
