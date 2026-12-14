#!/usr/bin/env python3
"""Apply sign check v2 to the gt2 runs, as derived runs beside them.

    scripts/sign_check_v2.py                       the five gt2 runs -> runs/gt2c-<pipeline>-<n>/
    scripts/sign_check_v2.py --run gt2-vision-1    one of them

The check is ``sign_check_v2`` in the Skill's ``validate.py``: round 3's sign check (parts A, B
and C) and then part A+, which clears the ``low`` on a retainer credit the arithmetic confirms.
It is deterministic post-processing of what a pipeline already returned, with no model call. It
was pre-registered, with its predictions, under the tag ``sign-check-v2-prereg`` before any of
this ran, and this script uses the function exactly as the tag has it -- loaded from the tag's
blob, not from the working tree -- with ``reconcile.as_decimal`` as its money parser, the one the
scorer uses.

Each derived run holds the checked ``<seed>.json`` (same format as its source), byte copies of
every other file in the source directory (``run.json``, ``.failures.json``, ``.trace.json``),
and ``sign-check-v2.json``, which records the tag, the hashes and every change. A gt2 run is
never written to, and neither is a gt2s run.

Before it opens any run file, this refuses unless the tag is on origin at the commit it names
locally, that commit is on an origin branch, and ``validate.py``, this file and
``compare_gt2c.py`` are exactly as the tag has them. So nothing is applied before the
pre-registration is pushed, and nothing is applied with a rule edited after it.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reconcile  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OCR_COMPARE = REPO / "scorecard" / "ocr-compare"
REGISTRY = OCR_COMPARE / "evidence-sets.json"
PREREG = "scorecard/ocr-compare/sign-check-v2-prereg.json"
TAG = "sign-check-v2-prereg"
VALIDATE = "skills/extract-to-schema/scripts/validate.py"
FROZEN = (VALIDATE, "scripts/sign_check_v2.py", "scripts/compare_gt2c.py")
SOURCE_SET = "gt2"
SIDECAR = "sign-check-v2.json"
PARTS = ("A", "A+", "B", "C")
SEED_FILE = re.compile(r"\d+\.json")
FIX = "  fix: nothing is applied before the pre-registration is pushed, or with a rule changed after it; escalate"


def refuse(message: str) -> SystemExit:
    return SystemExit(f"error: {message}\n{FIX}")


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ls_remote() -> str:
    """``git ls-remote origin`` for the tag, peeled. A function so the check can stand in for origin."""
    done = git("ls-remote", "origin", f"refs/tags/{TAG}", f"refs/tags/{TAG}^{{}}")
    if done.returncode != 0:
        raise refuse(f"git ls-remote origin failed: {done.stderr.strip()[:200]}")
    return done.stdout


def tag_commit() -> str | None:
    done = git("rev-parse", "-q", "--verify", f"refs/tags/{TAG}^{{commit}}")
    return done.stdout.strip() or None


def guard() -> str:
    """The tag, its push, and the frozen files. Returns the tag's commit. Reads no run."""
    local = tag_commit()
    if local is None:
        raise refuse(f"tag {TAG} does not exist in this clone")
    remote = {}
    for line in ls_remote().splitlines():
        sha, _, ref = line.partition("\t")
        remote[ref.strip()] = sha.strip()
    pushed = remote.get(f"refs/tags/{TAG}^{{}}") or remote.get(f"refs/tags/{TAG}")
    if pushed != local:
        raise refuse(f"tag {TAG} is {local} here but {pushed or 'absent'} on origin")
    branches = git("for-each-ref", "--contains", local, "--format=%(refname)", "refs/remotes/origin/").stdout.split()
    if not branches:
        raise refuse(f"tag {TAG}'s commit {local} is on no origin branch")
    for path in FROZEN:
        if git("diff", "--quiet", local, "--", path).returncode != 0:
            raise refuse(f"{path} differs from tag {TAG} (committed or in the working tree)")
    return local


def tag_function(tag: str = TAG) -> Callable[..., tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
    """``sign_check_v2`` exactly as the tag has it, so later edits to validate.py change no evidence."""
    done = git("show", f"{tag}:{VALIDATE}")
    if done.returncode != 0:
        raise refuse(f"cannot read {VALIDATE} at {tag}: {done.stderr.strip()[:200]}")
    return load_function(done.stdout)


def load_function(source: str) -> Callable[..., Any]:
    with tempfile.TemporaryDirectory(prefix="docmess-sign-v2-") as tmp:
        path = Path(tmp) / "validate_at_tag.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("docmess_validate_v2_at_tag", path)
        module: ModuleType = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module.sign_check_v2


def source_runs() -> list[str]:
    sets = json.loads(REGISTRY.read_text(encoding="utf-8"))["sets"]
    entry = next((s for s in sets if s.get("id") == SOURCE_SET), None)
    if entry is None:
        raise refuse(f"evidence set {SOURCE_SET} is not in {REGISTRY.relative_to(REPO)}")
    return [rid for ids in entry["run_ids"].values() for rid in ids]


def derived_id(run_id: str) -> str:
    return "gt2c-" + run_id[len("gt2-"):]


def dump(records: list[dict[str, Any]]) -> str:
    """The gt2 runs' own format, so an unchanged record is unchanged byte for byte."""
    return json.dumps(records, indent=2, ensure_ascii=False) + "\n"


def derive(src: Path, function: Callable[..., Any]) -> tuple[dict[str, str], dict[str, Any]]:
    """Every output file's text for one run, and its seeds block. Pure: reads src, writes nothing."""
    texts: dict[str, str] = {}
    seeds: dict[str, Any] = {}
    for path in sorted(src.iterdir()):
        if not path.is_file() or not SEED_FILE.fullmatch(path.name):
            continue
        records = json.loads(path.read_text(encoding="utf-8"))
        checked, changes = function(records, parse=reconcile.as_decimal)
        text = dump(checked)
        texts[path.name] = text
        seeds[path.stem] = {
            "source_sha256": sha256_file(path),
            "output_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "changes": changes,
        }
    return texts, seeds


def write_run(root: Path, run_id: str, function: Callable[..., Any], stamp: dict[str, Any]) -> dict[str, int]:
    src, dst = root / "runs" / run_id, root / "runs" / derived_id(run_id)
    texts, seeds = derive(src, function)
    tmp = Path(tempfile.mkdtemp(prefix=f".{dst.name}.", dir=dst.parent))
    try:
        for path in sorted(src.iterdir()):
            if path.is_file() and path.name not in texts:
                shutil.copyfile(path, tmp / path.name)
        for name, text in texts.items():
            (tmp / name).write_text(text, encoding="utf-8")
        sidecar = {"schema": "docmess-sign-check-v2/1", "source_run": run_id, **stamp, "seeds": seeds}
        (tmp / SIDECAR).write_text(json.dumps(sidecar, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.rename(dst)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    changes = [c for s in seeds.values() for c in s["changes"]]
    return {p: sum(1 for c in changes if c["part"] == p) for p in PARTS}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", action="append", help="A gt2 run id. Repeatable. Default: all five.")
    ap.add_argument("--root", type=Path, default=OCR_COMPARE, help="Holds runs/. Default: scorecard/ocr-compare.")
    args = ap.parse_args(argv)

    commit = guard()
    allowed = source_runs()
    runs = args.run or allowed
    for run_id in runs:
        if run_id not in allowed:
            raise refuse(f"{run_id} is not a run of evidence set {SOURCE_SET} ({', '.join(allowed)})")
        if not (args.root / "runs" / run_id).is_dir():
            raise refuse(f"runs/{run_id}/ is missing under {args.root}")
        if (args.root / "runs" / derived_id(run_id)).exists():
            raise refuse(f"runs/{derived_id(run_id)}/ already exists; a derived run is written once")

    prereg = json.loads((REPO / PREREG).read_text(encoding="utf-8"))
    stamp = {
        "tag": TAG,
        "tag_commit": commit,
        "rules_sha256": prereg["rules_sha256"],
        "validate_py_sha256": sha256_file(REPO / VALIDATE),
        "sign_check_v2_py_sha256": sha256_file(Path(__file__).resolve()),
    }
    function = tag_function()
    for run_id in runs:
        parts = write_run(args.root, run_id, function, stamp)
        print(f"{derived_id(run_id)}: " + ", ".join(f"{p} {parts[p]}" for p in PARTS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
