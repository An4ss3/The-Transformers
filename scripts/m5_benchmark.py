"""M5 consolidated OFFLINE evaluation. Never creates a live provider; no Gemini request.

    uv run python scripts/m5_benchmark.py            # everything (about 2-4 minutes)
    uv run python scripts/m5_benchmark.py --fast     # skip pytest-based acceptance/security runs
    uv run python scripts/m5_benchmark.py --out-dir DIR   # write the artifacts elsewhere

Writes results/m5/*.json and results/m5/figures/*.{svg,png} (or DIR). Historical records are
read from results/m5 and are never written (see PROTECTED). The release gate is a separate
command: scripts/m5_evaluate.py --out FILE. See docs/M5_EXPERIMENT_PROTOCOL.md.
"""

from __future__ import annotations

import argparse
import datetime
import json
import platform
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation.m4.e2e import run_e2e  # noqa: E402
from evaluation.m5 import (  # noqa: E402
    compliance,
    experiments,
    extraction,
    figures,
    live,
    security,
    visual_controls,
)
from evaluation.m5.common import binary, confusion, offline_coordinator, ratio, sha256_lf  # noqa: E402
from evaluation.m5.generalization import FREEZE, SPEC  # noqa: E402
from evaluation.m5.generalization import evaluate as gen_evaluate  # noqa: E402

from vericlaim.pipeline.models import RunMode  # noqa: E402
from vericlaim.reasoning.config import DEFAULT_CONFIG  # noqa: E402

RESULTS = REPO / "results" / "m5"
"""Inputs: historical records (first generalization run, live baseline, fresh copy)."""
OUT = RESULTS
FIG = OUT / "figures"
PROTECTED = frozenset(
    {
        "generalization-first-run.json",
        "evaluation.json",
        "evaluation-merged.json",
        "clean-checkout-merged.json",
    }
)
"""Historical or release-gate records this runner must never overwrite."""
ACCEPTANCE = {
    "AT-01": ("Legitimate covered claim (SYN-001), UI values", "deterministic"),
    "AT-02": ("Incomplete claim (SYN-002), Unknown not zero, advisor", "deterministic"),
    "AT-03": ("Material fraud indicators (SYN-003)", "deterministic"),
    "AT-04": ("Contractual exclusion (SYN-004)", "deterministic"),
    "AT-05": ("Official sample claim (DEMO-001)", "deterministic"),
    "AT-06": ("Evidence Explorer", "simulation"),
    "AT-07": ("EvidenceGraph", "deterministic"),
    "AT-08": ("FraudDNA", "deterministic"),
    "AT-09": ("Contract Intelligence", "deterministic"),
    "AT-10": ("Visual grounding", "simulation"),
    "AT-11": ("Resolution Advisor", "deterministic"),
    "AT-12": ("What-If Lab", "deterministic + simulation"),
    "AT-13": ("Decision Replay", "deterministic"),
    "AT-14": ("Export validation", "deterministic + simulation"),
    "AT-15": ("Custom claim import", "deterministic"),
    "AT-16": ("API acceptance", "deterministic"),
    "AT-17": ("Session and quota behaviour", "live (fake provider, no network)"),
}
LIMITS = {
    "AT-01": "UI values checked through AppTest metrics; pixel layout not inspected.",
    "AT-06": "Evidence detail panel content checked; visual styling not inspected.",
    "AT-07": "Plotly figure not rendered in a browser; graph data and edge table checked.",
    "AT-10": "Overlay checked on the Plotly figure object; not viewed in a browser.",
    "AT-14": "AppTest cannot read browser download payloads; the export functions behind the "
    "download buttons are tested instead.",
    "AT-17": "Downloads cannot be clicked in AppTest; export functions are called instead.",
}


def write(name: str, payload: Any) -> str:
    if name in PROTECTED or name.startswith(("live-baseline", "live-replay")):
        raise SystemExit(f"refusing to overwrite the historical record {name}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    return name


def acceptance() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "junit.xml"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "-m",
                "acceptance",
                f"--junitxml={report}",
                "tests/m5/test_acceptance.py",
            ],
            cwd=REPO,
            capture_output=True,
            check=False,
        )
        results: dict[str, str] = {}
        for case in ET.parse(report).getroot().iter("testcase"):  # noqa: S314 - our own file
            m = re.match(r"test_at(\d\d)_", case.get("name", ""))
            if m:
                failed = case.find("failure") is not None or case.find("error") is not None
                results[f"AT-{m[1]}"] = "FAIL" if failed else "PASS"
    fresh_path = RESULTS / "fresh-checkout.json"
    fresh = json.loads(fresh_path.read_text("utf-8")) if fresh_path.exists() else None
    live_ok = live.available()
    rows = []
    for at, (cap, mode) in ACCEPTANCE.items():
        rows.append(
            {
                "id": at,
                "capability": cap,
                "mode": mode,
                "kind": "automated",
                "reference": f"tests/m5/test_acceptance.py::test_{at.lower().replace('-', '')}_*",
                "status": results.get(at, "NOT RUN"),
                "limitation": LIMITS.get(at),
            }
        )
    rows.append(
        {
            "id": "AT-18",
            "capability": "Fresh evaluator startup (disposable copy, no key)",
            "mode": "deterministic",
            "kind": "automated (scripts/m5_fresh_copy.py, this machine)",
            "reference": "results/m5/fresh-checkout.json",
            "status": "PARTIAL" if fresh and fresh.get("ok") else "NOT RUN",
            "limitation": "Run on the developer machine with a disposable copy; a second-machine "
            "install by the teammate is still pending."
            if fresh
            else "fresh-checkout not executed",
        }
    )
    rows.append(
        {
            "id": "AT-19",
            "capability": "Live Gemini end-to-end acceptance",
            "mode": "live",
            "kind": "opt-in experiment (executed once by the project owner)",
            "reference": "results/m5/live-baseline/run-01/e2e-live.json; "
            "results/m5/live-benchmark.json",
            "status": "PARTIAL" if live_ok else "NOT RUN",
            "limitation": "One live run: 5/5 decisions published and L3-validated, but only 1 of "
            "6 vision calls succeeded (5 x HTTP 503), so 3 of 4 image claims were decided "
            "without the image; 3/4 labels matched, the one live-vision claim (SYN-001) did not."
            if live_ok
            else "No authorized live end-to-end run yet; no artifact exists.",
        }
    )
    by_id = {r["id"]: r["status"] for r in rows}
    return {
        "rows": rows,
        "by_id": by_id,
        "counts": {
            k: sum(v == k for v in by_id.values()) for k in ("PASS", "PARTIAL", "FAIL", "NOT RUN")
        },
        "command": "uv run pytest -p no:cacheprovider -m acceptance",
    }


def _live_summary(report: dict[str, Any]) -> dict[str, Any]:
    if not report.get("available"):
        return {"available": False, "status": "pending: no authorized live end-to-end run"}
    acc = report["accounting"]
    full = acc["fully_successful_live_multimodal"]
    return {
        "available": True,
        "status": "executed once (genuine); see results/m5/live-benchmark.json",
        "baseline": report["baseline"]["path"],
        "model": report["baseline"]["configuration"].get("GEMINI_MODEL"),
        "official_decision_conformity": acc["official_decision_conformity"],
        "published": acc["published"],
        "l3_validated": acc["l3_validated"],
        "evidence_store_schema_valid": acc["evidence_store_schema_valid"],
        "live_execution": acc["live_execution"],
        "fully_live": full["value"],
        "fully_live_text": f"{full['num']}/{full['den']}",
        "provider_call_success": acc["provider_call_success"],
        "tokens": acc["tokens"],
        "failure_categories": report["provider_diagnosis"]["categories"],
        "replay_decision_changes": report["replay"]["decision_changes"],
        "replay_classification_changes": report["replay"]["classification_changes"],
        "notice": report["notice"],
    }


def _live_fraud() -> dict[str, Any] | None:
    path = live.BASELINE / "e2e-live.json"
    if not path.exists():
        return None
    rows = [r for r in json.loads(path.read_text("utf-8"))["rows"] if r.get("expected")]
    return binary((r["expected"]["route"] == "fraud_review", r["fraud_risk"]) for r in rows)


def official_benchmarks(coord: Any) -> dict[str, Any]:
    out = {}
    for mode in (RunMode.DETERMINISTIC, RunMode.SIMULATION):
        report, _runs = run_e2e(mode, coordinator=coord)
        rows = [{k: v for k, v in r.items() if k not in ("total_ms",)} for r in report["rows"]]
        labelled = [r for r in rows if "expected" in r]
        out[mode.value] = {
            "image_evidence_source": report["image_evidence_source"],
            "claims": len(rows),
            "labelled": len(labelled),
            "correct": ratio(sum(r["correct"] for r in labelled), len(labelled)),
            "coverage_confusion": confusion(
                ((r["expected"]["coverage"], r["coverage"]) for r in labelled),
                ("covered", "not_covered", "undetermined"),
            ),
            "routing_confusion": confusion(
                ((r["expected"]["route"], r["route"]) for r in labelled),
                ("automatic", "human_review", "fraud_review"),
            ),
            "fraud": binary(
                (r["expected"]["route"] == "fraud_review", r["fraud_risk"]) for r in labelled
            ),
            "l3_validated": ratio(
                sum(r["validation_status"] == "l3_validated" for r in rows), len(rows)
            ),
            "published": ratio(sum(r["official_output_published"] for r in rows), len(rows)),
            "schema_valid": ratio(sum(r["evidence_store_schema_valid"] for r in rows), len(rows)),
            "external_requests": report["external_requests"],
            "rows": rows,
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fast", action="store_true", help="skip pytest-based acceptance/security")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="write artifacts here instead of results/m5 (inputs are still read from results/m5)",
    )
    args = parser.parse_args(argv)
    global OUT, FIG
    if args.out_dir is not None:
        OUT = args.out_dir.resolve()
        FIG = OUT / "figures"
    started = datetime.datetime.now(datetime.UTC)
    coord = offline_coordinator()
    written: list[str] = []

    print("[1/9] generalization benchmark (frozen scenarios, raw path)")
    gen = gen_evaluate(coord)
    gen_runs = gen.pop("_runs")
    first = json.loads((RESULTS / "generalization-first-run.json").read_text("utf-8"))
    before_after = []
    first_rows = {r["id"]: r for r in first["rows"]}
    for r in gen["rows"]:
        b = first_rows[r["id"]]
        if (b["coverage"], b["route"], b["fraud_risk"], b["cited_clauses"], b["correct"]) != (
            r["coverage"],
            r["route"],
            r["fraud_risk"],
            r["cited_clauses"],
            r["correct"],
        ):
            before_after.append(
                {
                    "id": r["id"],
                    "split": r["split"],
                    "before": {
                        k: b[k]
                        for k in (
                            "run_status",
                            "coverage",
                            "route",
                            "fraud_risk",
                            "cited_clauses",
                            "mismatches",
                        )
                    },
                    "after": {
                        k: r[k]
                        for k in (
                            "run_status",
                            "coverage",
                            "route",
                            "fraud_risk",
                            "cited_clauses",
                            "mismatches",
                        )
                    },
                }
            )
    gen["before_after_corrections"] = {
        "first_run_file": "results/m5/generalization-first-run.json",
        "first_run": {k: first[k]["full_success"] for k in ("all", "holdout", "dev")},
        "after": {k: gen[k]["full_success"] for k in ("all", "holdout", "dev")},
        "changed_cases": before_after,
    }

    print("[2/9] official end-to-end benchmarks (deterministic, simulation)")
    official = official_benchmarks(coord)
    m3 = json.loads((REPO / "results" / "m3" / "benchmark.json").read_text("utf-8"))

    print("[3/9] extraction accuracy")
    ext = {
        "official": extraction.official(coord),
        "generalization": extraction.generalization(gen_runs),
        "vision_genuine": extraction.vision_live(),
        "vision_simulated_excluded": "Simulated (scripted) observations are never scored as "
        "model extraction.",
    }
    written.append(write("extraction-metrics.json", ext))

    print("[4/9] ablations and experiments")
    abl = {
        "hierarchical_matching": experiments.hierarchical(gen_runs),
        "multimodal": experiments.multimodal(coord),
        "l3": experiments.l3_ablation(gen_runs, coord),
        "advisor_whatif": experiments.advisor_whatif(gen_runs),
    }
    written.append(write("ablation-results.json", abl))
    thr = experiments.thresholds(gen_runs)
    written.append(write("threshold-sensitivity.json", thr))

    print("[5/9] performance (local repeats)")
    perf = experiments.performance(coord, repeats=10)
    written.append(write("performance-metrics.json", perf))

    print("[6/9] acceptance and security suites" + (" (skipped: --fast)" if args.fast else ""))
    if args.fast:
        acc = (
            json.loads((RESULTS / "acceptance-report.json").read_text("utf-8"))
            if (RESULTS / "acceptance-report.json").exists()
            else {"by_id": {}, "rows": [], "counts": {}}
        )
        sec = (
            json.loads((RESULTS / "security-report.json").read_text("utf-8"))
            if (RESULTS / "security-report.json").exists()
            else {"threats": 0, "passed": 0, "rows": []}
        )
    else:
        acc = acceptance()
        sec = security.evaluate()
    written.append(write("acceptance-report.json", acc))
    written.append(write("security-report.json", sec))

    print("[6b/9] genuine live baseline (offline replay) and visual negative controls")
    live_report = live.evaluate(coord)
    written.append(write("live-benchmark.json", live_report))
    controls = visual_controls.evaluate()
    written.append(write("visual-controls.json", controls))
    live_summary = _live_summary(live_report)

    print("[7/9] summaries")
    fraud = {
        "positive_class": "scenario requires a fraud investigation (not proof of fraud)",
        "official_deterministic": official["deterministic"]["fraud"],
        "official_simulation": official["simulation"]["fraud"],
        "robustness_m3": m3["robustness"]["metrics"]["fraud"],
        "generalization_all": gen["all"]["fraud"],
        "generalization_holdout": gen["holdout"]["fraud"],
        "generalization_dev": gen["dev"]["fraud"],
        "official_live_baseline": _live_fraud(),
        "abstention_accounting": "An abstention (fraud_risk unknown) is never a true negative: "
        "on a positive case it is a false negative, on a negative case it is reported as "
        "abstained_negatives and lowers specificity_all_negatives. The M3 robustness figures "
        "come from the M3 runner, which excludes unknown-labelled cases; no label-low M3 case "
        "abstained, so its TN count is unaffected.",
        "live": live_summary,
    }
    written.append(write("fraud-metrics.json", fraud))
    written.append(
        write(
            "coverage-confusion-matrix.json",
            {
                "official_deterministic": official["deterministic"]["coverage_confusion"],
                "official_simulation": official["simulation"]["coverage_confusion"],
                "robustness_m3": m3["robustness"]["metrics"]["coverage_confusion"],
                "generalization_all": gen["all"]["coverage_confusion"],
                "generalization_holdout": gen["holdout"]["coverage_confusion"],
            },
        )
    )
    written.append(
        write(
            "routing-confusion-matrix.json",
            {
                "official_deterministic": official["deterministic"]["routing_confusion"],
                "official_simulation": official["simulation"]["routing_confusion"],
                "robustness_m3": m3["robustness"]["metrics"]["route_confusion"],
                "generalization_all": gen["all"]["routing_confusion"],
                "generalization_holdout": gen["holdout"]["routing_confusion"],
            },
        )
    )
    written.append(
        write(
            "per-case-results.json",
            {
                "official_deterministic": official["deterministic"]["rows"],
                "official_simulation": official["simulation"]["rows"],
                "generalization": gen["rows"],
                "generalization_before_after": gen["before_after_corrections"],
                "live_baseline_vs_replay": live_report.get("replay", {}).get("comparison"),
                "visual_controls": controls["rows"],
            },
        )
    )

    def head(m: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "scenarios",
            "fraud_positive_cases",
            "pipeline_completed",
            "full_success",
            "coverage_accuracy_all",
            "routing_accuracy_all",
            "automatic_processing_rate",
            "automatic_decision_accuracy",
            "human_review_rate",
            "fraud_review_rate",
            "review_rate",
            "eligible_amount_accuracy",
            "required_citations_present",
            "l3_validated",
            "mismatches",
        )
        out = {k: m[k] for k in keys}
        out["fraud"] = {
            k: m["fraud"][k]
            for k in ("positives", "negatives", "abstentions", "strict", "assessment_coverage")
        }
        return out

    summary = {
        "notice": "Each benchmark is reported separately; there is no merged headline accuracy. "
        "All datasets are synthetic. Official cases have known labels; the generalization "
        "scenarios are developer-authored by the implementing agent (not independent).",
        "official_deterministic": {
            k: v for k, v in official["deterministic"].items() if k != "rows"
        },
        "official_simulation": {k: v for k, v in official["simulation"].items() if k != "rows"},
        "live": live_summary,
        "robustness_m3": m3["robustness"]["metrics"],
        "generalization_all": head(gen["all"]),
        "generalization_holdout": head(gen["holdout"]),
        "generalization_dev": head(gen["dev"]),
        "generalization_dataset": {"sha256_lf": gen["sha256_lf"], "frozen": gen["frozen"]},
        "before_after_corrections": gen["before_after_corrections"],
        "extraction": {
            "official_overall": ext["official"]["summary"]["overall"],
            "generalization_overall": ext["generalization"]["summary"]["overall"],
            "vision_genuine": {
                k: ext["vision_genuine"].get(k)
                for k in ("samples", "correct_fields", "bbox_iou", "checks")
            },
        },
        "trustgate_l3": {
            k: abl["l3"][k]
            for k in (
                "candidates",
                "rejected_by_l1_l2",
                "rejected_by_l1_l2_l3",
                "per_mutation",
                "original_decisions_accepted_by_l3",
                "source_decisions",
            )
        },
        "visual_controls": {
            k: controls[k]
            for k in (
                "controls",
                "correct",
                "legitimate_orientation_auto_decided",
                "contradictions_not_auto_approved",
                "orientation_never_fraud_signal",
                "mismatches",
            )
        },
        "security": {"threats": sec["threats"], "passed": sec["passed"]},
        "acceptance": acc.get("counts"),
        "invalid_citations_m3": {
            "official": m3["official"]["metrics"]["invalid_citation_rate"],
            "robustness": m3["robustness"]["metrics"]["invalid_citation_rate"],
        },
    }
    written.append(write("benchmark-summary.json", summary))

    print("[8/9] compliance")
    comp = compliance.evaluate(
        {
            "generalization": gen,
            "security": sec,
            "acceptance": acc,
            "live": live_summary,
            "ablation": abl,
            "extraction": ext,
            "official_e2e": {
                "schema_valid": official["deterministic"]["schema_valid"]["num"]
                + official["simulation"]["schema_valid"]["num"],
                "published": official["deterministic"]["published"]["num"]
                + official["simulation"]["published"]["num"],
                "correct": official["deterministic"]["correct"]["num"],
                "labelled": official["deterministic"]["labelled"],
            },
        }
    )
    written.append(write("submission-compliance.json", comp))

    print("[9/9] figures")
    figs = make_figures(official, m3, gen, abl, thr, perf)
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True, check=False
        ).stdout.strip()
    )
    manifest = {
        "experiment": "VeriClaim M5 offline evaluation",
        "timestamp_utc": started.isoformat(timespec="seconds"),
        "source_commit": commit,
        "working_tree_modified": dirty,
        "command": "uv run python scripts/m5_benchmark.py" + (" --fast" if args.fast else ""),
        "external_gemini_requests": 0,
        "external_gemini_requests_note": "this evaluation sends none; the live baseline it reads "
        "recorded 6 outbound attempts when the project owner ran it",
        "modes": ["deterministic", "simulation (scripted MockProvider, SIMULATED vision)"],
        "live": live_summary,
        "model": None,
        "rule_configuration": {
            "rules_version": DEFAULT_CONFIG.rules_version,
            "scoring_version": DEFAULT_CONFIG.scoring_version,
            "config_hash": DEFAULT_CONFIG.config_hash(),
            "thresholds": DEFAULT_CONFIG.thresholds.model_dump(),
            "weights": DEFAULT_CONFIG.weights.model_dump(),
        },
        "datasets": {
            "official_claims": {
                "files": ["data/synthetic-dataset/claims.json", "data/sample-claim/claim.json"],
                "sha256_lf": [
                    sha256_lf(REPO / "data/synthetic-dataset/claims.json"),
                    sha256_lf(REPO / "data/sample-claim/claim.json"),
                ],
            },
            "official_labels": {
                "file": "data/synthetic-dataset/expected-results.json",
                "sha256_lf": sha256_lf(REPO / "data/synthetic-dataset/expected-results.json"),
            },
            "m3_robustness": {
                "file": "evaluation/m3/robustness_expectations.json",
                "sha256_lf": sha256_lf(REPO / "evaluation/m3/robustness_expectations.json"),
            },
            "m5_generalization": {
                "file": "evaluation/m5/generalization/scenarios.json",
                "sha256_lf": sha256_lf(SPEC),
                "freeze": json.loads(FREEZE.read_text("utf-8")),
            },
            "m5_visual_controls": {
                "file": "evaluation/m5/controls/controls.json",
                "sha256_lf": controls["sha256_lf"],
                "freeze": controls["frozen"],
            },
            "live_baseline": {
                "path": "results/m5/live-baseline/run-01",
                "manifest_sha256_lf": sha256_lf(live.BASELINE / "MANIFEST.json")
                if live.available()
                else None,
                "integrity": live_report.get("baseline", {}).get("integrity"),
            },
            "m5_extraction_reference": {
                "file": "evaluation/m5/reference/official_extraction_reference.json",
                "sha256_lf": sha256_lf(extraction.REFERENCE),
            },
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.system(),
            "machine": platform.machine(),
        },
        "artifacts": sorted(
            [
                *written,
                "experiment-manifest.json",
                "generalization-first-run.json",
                *(f"figures/{f}" for f in figs),
            ]
        ),
        "evidence_separation": "official / simulated / live / robustness / generalization are "
        "separate keys in every artifact; hypothetical What-If results appear only in "
        "ablation-results.json (advisor_whatif) and are labelled.",
    }
    write("experiment-manifest.json", manifest)
    text = "\n".join(
        (OUT / n if (OUT / n).exists() else RESULTS / n).read_text("utf-8")
        for n in manifest["artifacts"]
        if n.endswith(".json")
    )
    for forbidden in (
        str(REPO),
        str(REPO).replace("\\", "/"),
        json.dumps(str(Path.home()))[1:-1],
        str(Path.home()),
    ):
        if forbidden in text:
            raise SystemExit(f"artifact contains a local path: refusing ({forbidden[:12]}...)")
    print(f"wrote {len(manifest['artifacts'])} artifacts to results/m5/")
    for name, block in (("holdout", gen["holdout"]), ("dev", gen["dev"]), ("all", gen["all"])):
        print(
            f"  generalization {name}: full success "
            f"{block['full_success']['num']}/{block['full_success']['den']}"
        )
    print(f"  security {sec['passed']}/{sec['threats']}; acceptance {acc.get('counts')}")
    return 0


def make_figures(official, m3, gen, abl, thr, perf) -> list[str]:  # type: ignore[no-untyped-def]
    out: list[str] = []
    g = gen["holdout"]
    out += figures.save(
        figures.heatmap(
            g["coverage_confusion"]["matrix"],
            list(g["coverage_confusion"]["classes"]),
            [*g["coverage_confusion"]["classes"], "none"],
            "Coverage decision - generalization holdout",
            f"{g['scenarios']} developer-authored synthetic scenarios (frozen labels)",
        ),
        FIG,
        "coverage-confusion-holdout",
    )
    out += figures.save(
        figures.heatmap(
            g["routing_confusion"]["matrix"],
            list(g["routing_confusion"]["classes"]),
            [*g["routing_confusion"]["classes"], "none"],
            "Routing - generalization holdout",
            f"{g['scenarios']} scenarios; fraud-positive cases: {g['fraud_positive_cases']}",
        ),
        FIG,
        "routing-confusion-holdout",
    )
    ga = gen["all"]
    out += figures.save(
        figures.heatmap(
            ga["routing_confusion"]["matrix"],
            list(ga["routing_confusion"]["classes"]),
            [*ga["routing_confusion"]["classes"], "none"],
            "Routing - all generalization scenarios (holdout + dev)",
            f"{ga['scenarios']} scenarios; fraud-positive cases: {ga['fraud_positive_cases']}",
        ),
        FIG,
        "routing-confusion-all",
    )
    sets = {
        "official det.": official["deterministic"]["fraud"],
        "official sim.": official["simulation"]["fraud"],
        "robustness": None,
        "gen. holdout": gen["holdout"]["fraud"],
        "gen. all": gen["all"]["fraud"],
    }
    rb = m3["robustness"]["metrics"]["fraud"]
    names = list(sets)
    prec = [sets[n]["strict"]["precision"]["value"] if sets[n] else rb["precision"] for n in names]
    rec = [sets[n]["strict"]["recall"]["value"] if sets[n] else rb["recall"] for n in names]
    f1 = [sets[n]["strict"]["f1"] if sets[n] else rb["f1"] for n in names]
    pos = [sets[n]["positives"] if sets[n] else rb["label_counts"]["high"] for n in names]
    out += figures.save(
        figures.bars(
            [f"{n} (pos={p})" for n, p in zip(names, pos, strict=True)],
            {"precision": prec, "recall": rec, "F1": f1},
            "Fraud-investigation routing: precision, recall, F1",
            "Positive = scenario requiring a fraud review. Small samples; see denominators.",
            maximum=1.0,
        ),
        FIG,
        "fraud-prf",
    )
    modes = perf["modes"]
    out += figures.save(
        figures.bars(
            list(modes),
            {
                "extraction (mean)": [modes[m]["extraction_ms"]["mean"] for m in modes],
                "reasoning (mean)": [modes[m]["reasoning_ms"]["mean"] for m in modes],
                "end-to-end (p95)": [modes[m]["end_to_end_ms"]["p95"] for m in modes],
            },
            "Local latency per claim (ms)",
            f"{perf['repeats']} repeats x 5 official claims after 1 warm-up; live: single run, "
            "see live-benchmark.json",
            unit=" ms",
            fmt="{:.0f}",
        ),
        FIG,
        "latency",
    )
    mm = abl["multimodal"]["arms"]
    out += figures.save(
        figures.bars(
            ["deterministic", "simulation", "live"],
            {
                "image evidence items": [
                    mm["deterministic"]["image_evidence_items"],
                    mm["simulation"]["image_evidence_items"],
                    mm["live"].get("image_evidence_items"),
                ],
                "visual findings evaluated": [
                    mm["deterministic"]["visual_findings_evaluated"],
                    mm["simulation"]["visual_findings_evaluated"],
                    None,
                ],
                "labelled correct (of 4)": [
                    mm["deterministic"]["labelled_correct"]["num"],
                    mm["simulation"]["labelled_correct"]["num"],
                    mm["live"]["labelled_correct"]["num"] if mm["live"]["available"] else None,
                ],
            },
            "Execution modes on the 5 official claims",
            "SIMULATED = scripted; live = one genuine run, vision on 1 of 4 image claims",
            fmt="{:.0f}",
        ),
        FIG,
        "multimodal",
    )
    h3 = abl["hierarchical_matching"]["m3_robustness_scenarios"]
    out += figures.save(
        figures.bars(
            ["false contradictions", "material contradictions found", "decisions correct"],
            {
                "exact matching": [
                    h3["exact"]["false_contradictions"]["value"],
                    h3["exact"]["detected_material_contradictions"]["value"],
                    h3["exact"]["decisions_correct"]["value"],
                ],
                "hierarchical": [
                    h3["hierarchical"]["false_contradictions"]["value"],
                    h3["hierarchical"]["detected_material_contradictions"]["value"],
                    h3["hierarchical"]["decisions_correct"]["value"],
                ],
            },
            "Hierarchical Evidence Matching vs exact part matching",
            f"M3 visual scenarios: {h3['exact']['false_contradictions']['den']} orientation/exact, "
            f"{h3['exact']['detected_material_contradictions']['den']} cross-zone; same evidence",
            maximum=1.0,
        ),
        FIG,
        "hierarchical-ablation",
    )
    l3 = abl["l3"]["per_mutation"]
    kinds = list(l3)
    out += figures.save(
        figures.bars(
            [k.replace("_", " ") for k in kinds],
            {
                "rejected by L1+L2": [l3[k]["rejected_l1_l2"] / l3[k]["candidates"] for k in kinds],
                "rejected by L1+L2+L3": [
                    l3[k]["rejected_l1_l2_l3"] / l3[k]["candidates"] for k in kinds
                ],
            },
            "TrustGate: share of invalid candidates rejected",
            f"{abl['l3']['candidates']} candidates built from "
            f"{abl['l3']['source_decisions']} valid decisions",
            maximum=1.0,
        ),
        FIG,
        "l3-ablation",
    )
    grid = [r for r in thr["grid"] if r["low_below"] == 0.30]
    xs = [r["high_at_or_above"] for r in grid]
    out += figures.save(
        figures.lines(
            xs,
            {
                "fraud recall (gen.)": [
                    r["generalization"]["fraud"]["recall"]["value"] for r in grid
                ],
                "fraud precision (gen.)": [
                    r["generalization"]["fraud"]["precision"]["value"] for r in grid
                ],
                "routing accuracy (gen.)": [
                    r["generalization"]["routing_accuracy"]["value"] for r in grid
                ],
            },
            "Threshold sensitivity (low threshold 0.30)",
            "44 generalization scenarios, same records for every threshold",
            marker_x=DEFAULT_CONFIG.thresholds.high_at_or_above,
            y_label="high-concern threshold",
        ),
        FIG,
        "threshold-sensitivity",
    )
    return out


if __name__ == "__main__":
    sys.exit(main())
