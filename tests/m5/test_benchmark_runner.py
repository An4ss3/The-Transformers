"""The renamed M5 benchmark runner (scripts/m5_benchmark.py) really runs, offline.

It is executed end to end (``--fast``) into a temporary directory, so the committed
results/m5 artifacts are not touched, and it must refuse to overwrite historical records.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vericlaim.pipeline.coordinator import REPO_ROOT

RESULTS = REPO_ROOT / "results" / "m5"
needs_history = pytest.mark.skipif(
    not (RESULTS / "generalization-first-run.json").exists(),
    reason="historical first generalization run not present",
)


@needs_history
def test_benchmark_runs_offline_into_a_separate_directory(
    tmp_path: Path, no_external_network: list
) -> None:
    import scripts.m5_benchmark as bench

    protected = {
        p.name: p.read_bytes() for p in RESULTS.iterdir() if p.is_file() and p.suffix == ".json"
    }
    try:
        assert bench.main(["--fast", "--out-dir", str(tmp_path)]) == 0
    finally:
        bench.OUT, bench.FIG = bench.RESULTS, bench.RESULTS / "figures"
    summary = json.loads((tmp_path / "benchmark-summary.json").read_text("utf-8"))
    assert summary["generalization_all"]["scenarios"] == 44
    assert summary["generalization_all"]["full_success"]["den"] == 44
    assert summary["visual_controls"]["controls"] == 16
    manifest = json.loads((tmp_path / "experiment-manifest.json").read_text("utf-8"))
    assert manifest["external_gemini_requests"] == 0
    assert manifest["command"].startswith("uv run python scripts/m5_benchmark.py")
    assert (tmp_path / "figures" / "fraud-prf.png").exists()
    for name, data in protected.items():  # nothing under results/m5 was rewritten
        assert (RESULTS / name).read_bytes() == data, name


def test_benchmark_refuses_to_write_historical_records(tmp_path: Path) -> None:
    import scripts.m5_benchmark as bench

    saved = bench.OUT
    bench.OUT = tmp_path
    try:
        for name in [*sorted(bench.PROTECTED), "live-baseline/x.json", "live-replay/x.json"]:
            with pytest.raises(SystemExit, match="refusing to overwrite"):
                bench.write(name, {"x": 1})
    finally:
        bench.OUT = saved
    assert list(tmp_path.iterdir()) == []
