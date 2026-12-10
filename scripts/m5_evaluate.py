"""Run the M5 release evaluation without credentials or external inference."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation.m5.runner import evaluate  # noqa: E402


def _source_revision() -> dict[str, str | bool | None]:
    git = shutil.which("git")
    if git is None:
        return {"commit": None, "worktree_clean": None}
    rev = subprocess.run(  # noqa: S603
        [git, "rev-parse", "--verify", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if rev.returncode:
        return {"commit": None, "worktree_clean": None}
    status = subprocess.run(  # noqa: S603
        [git, "status", "--porcelain=v1"], cwd=REPO, capture_output=True, text=True, check=True
    )
    return {"commit": rev.stdout.strip(), "worktree_clean": not status.stdout}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new JSON report file")
    parser.add_argument(
        "--latency-repetitions",
        type=int,
        default=10,
        metavar="N",
        help="measured passes per mode after warm-up, 0 skips timing",
    )
    parser.add_argument(
        "--from-handoffs",
        type=Path,
        metavar="DIR",
        help="optionally re-evaluate saved live handoffs without calling Gemini",
    )
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("--out already exists; choose a new path to preserve previous results")
    if args.latency_repetitions < 0:
        parser.error("--latency-repetitions must be nonnegative")
    try:
        report = evaluate(
            repetitions=args.latency_repetitions,
            live_handoffs=args.from_handoffs,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"M5 evaluation could not run: {exc}\n")
    report["source"] = _source_revision()
    report["runtime"] = {"system": platform.system(), "python": platform.python_version()}
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
    print(f"M5 offline gates: {'PASS' if report['offline_passed'] else 'FAIL'}")
    for name, status in report["release_checks"].items():
        print(f"  {name}: {'SKIPPED' if status is None else 'PASS' if status else 'FAIL'}")
    print(f"Report: {args.out}")
    return 0 if report["offline_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
