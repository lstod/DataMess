#!/usr/bin/env python3
"""The OCR evidence sets: every comparison ocr-compare has registered, and what each was fixed against.

    import evidence_sets
    evidence_sets.current()              # the set a new test run belongs to, or None
    evidence_sets.set_of("vision-1")     # the set a run id belongs to, or None
    evidence_sets.prereg_commit(s), evidence_sets.guarded_commit(s)

Not a script: ocr_preflight.py and the OCR checks import it.

**What it protects.** A comparison is evidence only against the answer key it was run on and
the rules that were fixed before its first call. Once the key is corrected, a second comparison
has to sit beside the first rather than replace it, and each must stay checkable against its own
key and its own commits. ``scorecard/ocr-compare/evidence-sets.json`` lists every such
comparison -- an evidence set -- with its scorer, report, rules hash, run ids, answer key and
commits. The preflight takes the current set's run ids and scorer from it, and the checks verify
every set with the same rules, so a new comparison is one appended entry and its own scorer,
never a branch in code.

**The rules**, checked every time the file is read (``load``); the first broken one is the
refusal, as ``error: scorecard/ocr-compare/evidence-sets.json: rule <n>: <detail>``:

1. The file is canonical (``json.dumps(obj, indent=2, ensure_ascii=False)`` plus a newline),
   ``schema`` matches, and every key is known, present and in order.
2. Set ids and run ids are unique.
3. A null ``prereg_commit`` or ``guarded_commit`` means the commit that adds the entry. A
   non-null one must be a strict ancestor of the commit that first adds the file, so only sets
   that predate the registry may name commits; every later set gets them from git.
4. At most one set is current (``reproduce_at`` null). It is the last entry, and its
   ``manifests_commit`` is ``manifests_commit()``.
5. A committed entry never changes, except ``reproduce_at`` going from null to a sha, once, in a
   commit that appends a new entry.

Rules 3 and 5 read the history of the repo the file sits in, so a scratch registry committed in
a scratch repo is checked exactly as the real one is. ``REGISTRY`` follows
``ocr_preflight.relocate()``. Standard library and git only.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

REPO = Path(__file__).resolve().parent.parent
REL = "scorecard/ocr-compare/evidence-sets.json"
REGISTRY = REPO / REL
SCHEMA = "docmess-ocr-evidence-sets/1"
KEYS = ("id", "scorer", "report", "rules_sha256", "run_ids", "slots", "manifests_commit", "combined_manifests_sha256",
        "prereg_commit", "guarded_commit", "reproduce_at")
PIPELINES = ("vision", "ocr_model", "ocr_regex")
COMMIT_KEYS = ("prereg_commit", "guarded_commit")

# relocate() runs once per scratch bench in the checks, and rules 3 and 5 cost a dozen git calls,
# so a registry already verified at the same bytes, HEAD and key is not walked again.
_verified: set[tuple[str, bytes, str, str]] = set()
_added: dict[tuple[str, str, str, str], str | None] = {}


# ------------------------------------------------------------------------------ helpers


def _refuse(rule: int, detail: str) -> NoReturn:
    raise SystemExit(f"error: {REL}: rule {rule}: {detail}")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def _hex(value: Any, n: int) -> bool:
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{n}}}", value) is not None


def _name(s: Any) -> str:
    return str(s.get("id")) if isinstance(s, dict) else "?"


def _where() -> tuple[Path | None, str, str]:
    """(top level, REGISTRY's path inside it, HEAD) of the repo REGISTRY sits in; (None, '', '') outside one."""
    path = Path(REGISTRY).resolve()
    if not path.parent.is_dir():
        return None, "", ""
    done = _git(path.parent, "rev-parse", "--show-toplevel", "HEAD")
    lines = done.stdout.splitlines() if done.returncode == 0 else []
    if len(lines) != 2:
        return None, "", ""
    top = Path(lines[0]).resolve()
    return top, path.relative_to(top).as_posix(), lines[1]


def run_ids(s: dict[str, Any]) -> list[str]:
    """A set's run ids, in pipeline order."""
    return [rid for p in PIPELINES for rid in s["run_ids"][p]]


# ------------------------------------------------------------------------------ the rules


def _set_problem(s: Any) -> str:
    """Rule 1 for one entry: '' when its keys and value shapes are the §4 ones."""
    if not isinstance(s, dict):
        return "not an object"
    unknown = [k for k in s if k not in KEYS]
    if unknown:
        return f"unknown key {unknown[0]!r}"
    missing = [k for k in KEYS if k not in s]
    if missing:
        return f"lacks key {missing[0]!r}"
    if tuple(s) != KEYS:
        return "keys are not in the order " + ", ".join(KEYS)
    for k in ("id", "scorer", "report"):
        if not isinstance(s[k], str) or not s[k]:
            return f"{k} is not a non-empty string"
    if not _hex(s["rules_sha256"], 64) or not _hex(s["combined_manifests_sha256"], 64):
        return "rules_sha256 and combined_manifests_sha256 must be 64 hex characters"
    if not _hex(s["manifests_commit"], 40):
        return "manifests_commit must be a 40-hex commit"
    for k in (*COMMIT_KEYS, "reproduce_at"):
        if s[k] is not None and not _hex(s[k], 40):
            return f"{k} must be null or a 40-hex commit"
    ids = s["run_ids"]
    if not isinstance(ids, dict) or list(ids) != list(PIPELINES):
        return "run_ids must have exactly the keys " + ", ".join(PIPELINES)
    if not all(isinstance(v, list) and all(isinstance(r, str) and r for r in v) for v in ids.values()):
        return "each run_ids value must be a list of non-empty strings"
    slots = s["slots"]
    if not isinstance(slots, dict) or list(slots) != run_ids(s) or not all(isinstance(v, str) and v for v in slots.values()):
        return "slots must map each run id, in run_ids order, to a non-empty slot name"
    return ""


def _shape(raw: bytes) -> list[dict[str, Any]]:
    """Rule 1."""
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        _refuse(1, f"not JSON ({exc})")
    if (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8") != raw:
        _refuse(1, "not canonical; the bytes must equal json.dumps(obj, indent=2, ensure_ascii=False) plus a newline")
    if not isinstance(obj, dict) or list(obj) != ["schema", "sets"]:
        _refuse(1, f"the top level must be an object with exactly the keys schema, sets; it has {list(obj) if isinstance(obj, dict) else type(obj).__name__}")
    if obj["schema"] != SCHEMA:
        _refuse(1, f"schema {obj['schema']!r} != {SCHEMA!r}")
    if not isinstance(obj["sets"], list):
        _refuse(1, "sets is not a list")
    for i, s in enumerate(obj["sets"]):
        problem = _set_problem(s)
        if problem:
            _refuse(1, f"set {i} ({_name(s)}): {problem}")
    return obj["sets"]


def _unique(sets: list[dict[str, Any]]) -> None:
    """Rule 2."""
    seen: set[str] = set()
    for s in sets:
        if s["id"] in seen:
            _refuse(2, f"evidence set id {s['id']} appears twice")
        seen.add(s["id"])
    owner: dict[str, str] = {}
    for s in sets:
        for rid in run_ids(s):
            if rid in owner:
                _refuse(2, f"run id {rid} is in evidence set {owner[rid]} and in evidence set {s['id']}")
            owner[rid] = s["id"]


def _named_commits(sets: list[dict[str, Any]], top: Path | None, rel: str, head: str) -> None:
    """Rule 3: only a set that predates the registry may name its commits."""
    if top is None:
        _refuse(3, "the registry is not inside a git repository with a commit, so no commit it names can be checked")
    added = _git(top, "log", "--diff-filter=A", "--format=%H", "HEAD", "--", rel).stdout.split()
    first = added[-1] if added else ""
    for s in sets:
        for k in COMMIT_KEYS:
            sha = s[k]
            if sha is None:
                continue
            known = _git(top, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0
            if first:
                ok = known and sha != first and _git(top, "merge-base", "--is-ancestor", sha, first).returncode == 0
                anchor = f"commit {first}, the first to add the registry"
            else:
                ok = known and _git(top, "merge-base", "--is-ancestor", sha, head).returncode == 0
                anchor = f"HEAD {head} (the registry is not committed yet)"
            if not ok:
                _refuse(3, f"evidence set {s['id']} names {k} {sha}, which is not a strict ancestor of {anchor}; "
                           "only sets that predate the registry may name commits")


def _current(sets: list[dict[str, Any]], manifests_commit: str) -> None:
    """Rule 4."""
    live = [i for i, s in enumerate(sets) if s["reproduce_at"] is None]
    if len(live) > 1:
        _refuse(4, f"{len(live)} sets are current (reproduce_at null): {', '.join(sets[i]['id'] for i in live)}; at most one may be")
    if not live:
        return
    s = sets[live[0]]
    if live[0] != len(sets) - 1:
        _refuse(4, f"evidence set {s['id']} is current (reproduce_at null) but is not the last entry")
    if s["manifests_commit"] != manifests_commit:
        _refuse(4, f"current evidence set {s['id']} records manifests_commit {s['manifests_commit']}, "
                   f"but manifests_commit() is {manifests_commit or '<none>'}")


def _versions(raw: bytes, top: Path, rel: str) -> list[tuple[str, list[Any]]]:
    """(label, sets) for every committed version of the registry in HEAD's history, oldest first, then the
    working tree when it differs from HEAD's."""
    out: list[tuple[str, list[Any]]] = []
    last = None
    for sha in _git(top, "log", "--reverse", "--format=%H", "HEAD", "--", rel).stdout.split():
        shown = subprocess.run(["git", "-C", str(top), "show", f"{sha}:{rel}"], capture_output=True)
        if shown.returncode != 0:
            _refuse(5, f"commit {sha} removes the registry")
        try:
            sets = json.loads(shown.stdout.decode("utf-8"))["sets"]
            if not isinstance(sets, list):
                raise TypeError("sets is not a list")
        except (UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
            _refuse(5, f"commit {sha} holds a registry whose entries cannot be read ({exc})")
        out.append((f"commit {sha}", sets))
        last = shown.stdout
    if raw != last:
        out.append(("the working tree", json.loads(raw.decode("utf-8"))["sets"]))
    return out


def _immutable(raw: bytes, top: Path, rel: str) -> None:
    """Rule 5, over each pair of consecutive versions."""
    versions = _versions(raw, top, rel)
    for (_, before), (label, after) in zip(versions, versions[1:]):
        if len(after) < len(before):
            gone = [_name(s) for s in before[len(after):]]
            _refuse(5, f"{label} removes evidence set {gone[0]}")
        for i, old in enumerate(before):
            new = after[i]
            if new == old:
                continue
            if not isinstance(old, dict) or not isinstance(new, dict) or new.get("id") != old.get("id"):
                _refuse(5, f"{label} replaces evidence set {_name(old)} with {_name(new)} at position {i}")
            changed = [k for k in dict.fromkeys([*old, *new]) if old.get(k) != new.get(k)]
            once = changed == ["reproduce_at"] and old.get("reproduce_at") is None and new.get("reproduce_at") is not None
            if not (once and len(after) > len(before)):
                _refuse(5, f"{label} changes committed evidence set {old['id']} ({', '.join(changed)}); a committed entry is "
                           "immutable except reproduce_at going from null to a sha in a commit that appends a new entry")


# ------------------------------------------------------------------------------ the interface


def load(manifests_commit: str | None = None) -> list[dict[str, Any]]:
    """Every set, oldest first, once rules 1 to 5 hold; SystemExit with the first broken rule's line.

    manifests_commit is the answer key's commit for rule 4; by default the newest non-merge commit
    touching corpus-ocr/ in the registry's own repo, which is scan_key.manifests_commit() there."""
    path = Path(REGISTRY)
    if not path.is_file():
        _refuse(1, f"{REL if path.resolve() == (REPO / REL).resolve() else path} is missing")
    raw = path.read_bytes()
    sets = _shape(raw)
    _unique(sets)
    top, rel, head = _where()
    if manifests_commit is None:
        manifests_commit = _git(top, "log", "-1", "--no-merges", "--format=%H", "HEAD", "--", "corpus-ocr").stdout.strip() if top else ""
    key = (str(path.resolve()), raw, head, manifests_commit)
    if key not in _verified:
        _named_commits(sets, top, rel, head)
        _current(sets, manifests_commit)
        _immutable(raw, top, rel)
        _verified.add(key)
    return sets


def current(manifests_commit: str | None = None) -> dict[str, Any] | None:
    """The set a new test run belongs to (reproduce_at null), or None. load()'s refusals propagate."""
    return next((s for s in load(manifests_commit) if s["reproduce_at"] is None), None)


def current_as_written() -> dict[str, Any] | None:
    """The last entry with reproduce_at null as the file stands, with no rule checked, or None.

    Only for naming run ids before the guard reaches its registry check; load() decides."""
    try:
        sets = json.loads(Path(REGISTRY).read_text(encoding="utf-8"))["sets"]
        live = [s for s in sets if isinstance(s, dict) and s.get("reproduce_at") is None and isinstance(s.get("run_ids"), dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return live[-1] if live else None


def set_of(run_id: str, sets: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The set whose run_ids hold run_id, or None."""
    return next((s for s in (load() if sets is None else sets) if run_id in run_ids(s)), None)


def added_by(set_id: str) -> str | None:
    """The commit that adds the entry: the oldest result of
    ``git log --reverse --format=%H -S '"id": "<id>"' -- <registry>``. None while it is uncommitted."""
    top, rel, head = _where()
    if top is None:
        return None
    key = (str(top), rel, head, set_id)
    if key not in _added:
        found = _git(top, "log", "--reverse", "--format=%H", "-S", f'"id": "{set_id}"', "--", rel).stdout.split()
        _added[key] = found[0] if found else None
    return _added[key]


def prereg_commit(s: dict[str, Any]) -> str | None:
    return s["prereg_commit"] or added_by(s["id"])


def guarded_commit(s: dict[str, Any]) -> str | None:
    return s["guarded_commit"] or added_by(s["id"])


if __name__ == "__main__":  # pragma: no cover - a module, not a script
    sys.exit("evidence_sets.py is imported by ocr_preflight.py and the OCR checks, not run directly.")
