"""Verify a committed revision in an isolated local clone with a fresh environment."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parents[1]


def _run(command: list[str], cwd: Path, *, capture: bool = False) -> str:
    return (
        subprocess.run(  # noqa: S603
            command, cwd=cwd, check=True, text=True, capture_output=capture
        ).stdout
        or ""
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD", help="committed revision to verify")
    parser.add_argument("--out", type=Path, required=True, help="new JSON report path")
    args = parser.parse_args(argv)
    git, uv = shutil.which("git"), shutil.which("uv")
    if not git or not uv:
        parser.error("git and uv must be installed")
    output = args.out.resolve()
    if output.exists():
        parser.error("--out already exists")
    try:
        revision = _run(
            [git, "rev-parse", "--verify", "--end-of-options", f"{args.ref}^{{commit}}"],
            REPO,
            capture=True,
        ).strip()
        with TemporaryDirectory(prefix="vericlaim-m5-checkout-") as directory:
            clone = Path(directory) / "checkout"
            _run(
                [git, "clone", "--no-hardlinks", "--no-checkout", "--", str(REPO), str(clone)], REPO
            )
            _run([git, "checkout", "--detach", revision], clone)
            _run([uv, "sync", "--locked"], clone)
            _run([uv, "run", "--no-sync", "ruff", "check", "."], clone)
            _run([uv, "run", "--no-sync", "ruff", "format", "--check", "."], clone)
            _run(
                [
                    uv,
                    "run",
                    "--no-sync",
                    "pytest",
                    "-p",
                    "no:cacheprovider",
                    "-q",
                    "--cov=vericlaim",
                    "--cov-branch",
                    "--cov-report=json:.coverage.json",
                ],
                clone,
            )
            _run(
                [uv, "run", "--no-sync", "python", "scripts/m5_evaluate.py", "--out", str(output)],
                clone,
            )
            totals = json.loads((clone / ".coverage.json").read_text(encoding="utf-8"))["totals"]
            print(f"Branch-aware coverage: {totals['percent_covered_display']}%")
            if _run([git, "status", "--porcelain=v1"], clone, capture=True):
                raise RuntimeError("verification modified the checkout")
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"Fresh checkout verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"Verified committed revision: {revision}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
