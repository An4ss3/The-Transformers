"""M5.8 security matrix: each threat maps to the automated tests that exercise it.

``evaluate()`` runs exactly those tests (pytest, JUnit XML) and records PASS/FAIL per row.
All of them are offline; providers are mocked.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from vericlaim.pipeline.coordinator import REPO_ROOT

M2, M3, M4, M5 = "tests/m2/", "tests/m3/", "tests/m4/", "tests/m5/"
MATRIX: list[dict[str, Any]] = [
    # --- input security ----------------------------------------------------------------------
    {
        "area": "input",
        "threat": "Invalid claim JSON / non-claim content",
        "mitigation": "Strict UTF-8 JSON parsing; normalizer returns invalid_input",
        "tests": [
            M4 + "test_uploads.py::test_limits_and_duplicates_are_enforced",
            M4 + "test_uploads.py::test_invalid_claim_content_is_invalid_input",
        ],
    },
    {
        "area": "input",
        "threat": "Duplicate JSON keys, NaN",
        "mitigation": "JSON loader rejects duplicates and non-finite numbers",
        "tests": [M2 + "test_normalizer.py::test_json_safety_rejects_duplicate_keys_and_nan"],
    },
    {
        "area": "input",
        "threat": "Invalid or ambiguous dates",
        "mitigation": "ISO dates only in contracts; ambiguous document dates refused",
        "tests": [
            "tests/unit/test_claim.py::test_invalid_date_rejected",
            M2 + "test_document_agent.py::test_ambiguous_or_impossible_dates_rejected",
        ],
    },
    {
        "area": "input",
        "threat": "Negative or invalid amounts",
        "mitigation": "Non-negative amount types",
        "tests": [
            "tests/unit/test_claim.py::test_negative_amount_rejected",
            "tests/unit/test_claim.py::test_negative_deductible_rejected",
            "tests/unit/test_decision.py::test_negative_eligible_amount_rejected",
        ],
    },
    {
        "area": "input",
        "threat": "Missing or unknown policy",
        "mitigation": "Unresolved policy is never scored or covered",
        "tests": [
            M3 + "test_crosscheck_and_fraud.py::test_missing_documents_and_policy_never_score",
            "tests/m2/test_form_agent.py::test_policy_register_facts_are_separate_evidence",
        ],
    },
    {
        "area": "input",
        "threat": "Unsupported domain",
        "mitigation": "Domain enum (auto only)",
        "tests": ["tests/unit/test_claim.py::test_invalid_domain_rejected"],
    },
    {
        "area": "input",
        "threat": "Path traversal",
        "mitigation": "Containment in attachment roots; plain upload names",
        "tests": [
            M2 + "test_attachments.py::test_path_traversal_rejected",
            M4 + "test_uploads.py::test_unsafe_attachment_names_are_rejected",
        ],
    },
    {
        "area": "input",
        "threat": "Absolute paths and external URLs",
        "mitigation": "Refused by normalizer and AttachmentLoader; never fetched",
        "tests": [
            M2 + "test_attachments.py::test_absolute_paths_and_uris_rejected",
            M4 + "test_uploads.py::test_references_outside_the_upload_are_never_read",
        ],
    },
    {
        "area": "input",
        "threat": "Unsafe SVG (scripts, external or local resources)",
        "mitigation": "SVG sanitizer; rendering with no resource access",
        "tests": [
            M2 + "test_vision_agent.py::test_active_or_external_svg_content_is_rejected",
            M2 + "test_vision_agent.py::test_svg_cannot_reference_local_or_remote_resources",
            M2 + "test_vision_agent.py::test_svg_next_to_a_real_local_file_is_still_rejected",
        ],
    },
    {
        "area": "input",
        "threat": "Oversized files",
        "mitigation": "Per-kind byte limits before and during reads; upload limits",
        "tests": [
            M2 + "test_attachments.py::test_oversized_file_rejected",
            M2 + "test_vision_agent.py::test_malformed_or_oversized_svg_is_rejected",
        ],
    },
    {
        "area": "input",
        "threat": "Image decompression bombs",
        "mitigation": "Pixel limit checked before decoding",
        "tests": [
            M2 + "test_vision_agent.py::test_decompression_bombs_are_rejected_before_decoding"
        ],
    },
    {
        "area": "input",
        "threat": "Corrupted or empty documents",
        "mitigation": "Explicit extraction errors, no guessed values",
        "tests": [M2 + "test_document_agent.py::test_corrupted_and_empty_pdf"],
    },
    # --- AI extraction security -------------------------------------------------------------
    {
        "area": "ai_extraction",
        "threat": "Prompt injection in document content",
        "mitigation": "Document text never changes configuration or rules; AI values need a verbatim quote",
        "tests": [
            M2 + "test_m2_security.py::test_document_text_cannot_change_configuration",
            M2
            + "test_document_agent.py::test_ai_fallback_rejects_injected_values_without_supporting_quote",
            M5 + "test_security_m5.py::test_document_instructions_do_not_change_the_decision",
        ],
    },
    {
        "area": "ai_extraction",
        "threat": "Hallucinated quotations",
        "mitigation": "Quotes must occur in the document",
        "tests": [
            M2 + "test_document_agent.py::test_ai_fallback_rejects_quotes_absent_from_the_document"
        ],
    },
    {
        "area": "ai_extraction",
        "threat": "Invalid structured model output",
        "mitigation": "Strict schema validation; invalid output produces no evidence",
        "tests": [
            M2 + "test_gemini_provider.py::test_invalid_responses_are_rejected",
            M2
            + "test_vision_generation_schema.py::test_schema_invalid_output_produces_no_evidence",
            M2 + "test_vision_agent.py::test_invalid_provider_output_produces_no_evidence",
        ],
    },
    {
        "area": "ai_extraction",
        "threat": "Invented damage categories or part codes",
        "mitigation": "Closed vocabularies after generation",
        "tests": [
            M2
            + "test_vision_generation_schema.py::test_invalid_values_are_rejected_after_generation",
            M2
            + "test_vision_generation_schema.py::test_invalid_view_and_visible_part_codes_rejected",
        ],
    },
    {
        "area": "ai_extraction",
        "threat": "Invalid bounding boxes",
        "mitigation": "Rectangle and range checks; box only for visible damage",
        "tests": [
            M2 + "test_vision_agent.py::test_inconsistent_vision_fields_are_rejected",
            M2 + "test_vision_agent.py::test_invalid_provider_output_produces_no_evidence",
        ],
    },
    {
        "area": "ai_extraction",
        "threat": "Provider timeout, rate limiting, unavailability",
        "mitigation": "Bounded retries; explicit degraded state; no simulated substitution",
        "tests": [
            M2 + "test_gemini_provider.py::test_retry_limit_is_enforced",
            M5
            + "test_security_m5.py::test_provider_failures_degrade_without_simulated_substitution",
        ],
    },
    {
        "area": "ai_extraction",
        "threat": "Budget exhaustion",
        "mitigation": "Hard global attempt cap; refused calls are not sent",
        "tests": [
            M2
            + "test_gemini_provider.py::test_budget_charges_failed_attempts_and_never_exceeds_cap",
            M4 + "test_release_checks.py::test_live_benchmark_budget_is_global",
        ],
    },
    # --- reasoning integrity ----------------------------------------------------------------
    {
        "area": "reasoning",
        "threat": "Fabricated evidence IDs",
        "mitigation": "TrustGate L2 referential check",
        "tests": [
            "tests/unit/test_trustgate.py::test_invented_citation_rejected",
            "tests/unit/test_trustgate.py::test_dangling_reasoning_reference_rejected",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Duplicate evidence",
        "mitigation": "Unique IDs enforced in store and snapshot",
        "tests": [
            "tests/integration/test_snapshot.py::test_reload_rejects_duplicate_evidence_ids",
            "tests/unit/test_trustgate.py::test_store_duplicates_and_dangling_refs_reported",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Irrelevant but existing citations / wrong clause",
        "mitigation": "TrustGate L3 citation catalog",
        "tests": [
            M3 + "test_judge_and_trustgate.py::test_l3_rejects_an_unrelated_existing_citation",
            M3
            + "test_judge_and_trustgate.py::test_l3_rejects_unknown_rules_and_missing_required_clause",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Unsupported coverage",
        "mitigation": "L3 recomputes coverage conditions",
        "tests": [
            M3 + "test_judge_and_trustgate.py::test_l3_rejects_coverage_flip",
            M3 + "test_judge_and_trustgate.py::test_l3_rejects_unsupported_contractual_conclusion",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Altered fraud contribution",
        "mitigation": "L3 recomputes the index from configured weights",
        "tests": [
            M3 + "test_judge_and_trustgate.py::test_l3_rejects_an_altered_fraud_contribution"
        ],
    },
    {
        "area": "reasoning",
        "threat": "Incorrect eligible amount",
        "mitigation": "L3 recomputes min(declared, documented) - deductible",
        "tests": [M3 + "test_judge_and_trustgate.py::test_l3_rejects_altered_eligible_amount"],
    },
    {
        "area": "reasoning",
        "threat": "Invalid automatic routing",
        "mitigation": "L3 route checks (concern, prerequisites, contested exclusion)",
        "tests": [
            M3
            + "test_judge_and_trustgate.py::test_l3_rejects_automatic_when_prerequisites_are_missing",
            M5 + "test_regressions.py::test_l3_rejects_automatic_contested_exclusion",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Snapshot mutation or tampering",
        "mitigation": "Frozen models and content digest",
        "tests": [
            "tests/integration/test_snapshot.py::test_nested_data_cannot_be_mutated",
            "tests/integration/test_snapshot.py::test_tampering_is_detected",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Unsupported duplicate-history metadata",
        "mitigation": "Reuse context verified against snapshot evidence; unverifiable issue not scored",
        "tests": [
            M3 + "test_closure.py::test_fabricated_reuse_issue_is_not_scored_and_fails_safe",
            M3 + "test_closure.py::test_fabricated_reuse_signal_is_rejected_by_l3",
        ],
    },
    {
        "area": "reasoning",
        "threat": "Arbiter reading raw files",
        "mitigation": "BlindJudge accepts only the validated snapshot",
        "tests": [
            "tests/integration/test_snapshot.py::test_blind_judge_rejects_anything_but_a_snapshot",
            M3 + "test_judge_and_trustgate.py::test_judge_rejects_raw_inputs",
        ],
    },
    # --- application security ---------------------------------------------------------------
    {
        "area": "application",
        "threat": "Hypothetical decision publication",
        "mitigation": "published requires decided, L3-validated, not hypothetical",
        "tests": [M4 + "test_release_checks.py::test_hypothetical_result_is_never_publishable"],
    },
    {
        "area": "application",
        "threat": "Simulated output presented as genuine",
        "mitigation": "Markers in evidence, run, filenames; example refuses simulated runs",
        "tests": [
            M4 + "test_pipeline.py::test_simulation_markers_propagate",
            M4 + "test_release_checks.py::test_simulated_run_cannot_become_the_example",
        ],
    },
    {
        "area": "application",
        "threat": "Session data leakage",
        "mitigation": "Per-session run store; run IDs random",
        "tests": [
            M5 + "test_security_m5.py::test_sessions_do_not_share_runs",
            M4 + "test_pipeline.py::test_runs_are_isolated_and_storage_is_bounded",
        ],
    },
    {
        "area": "application",
        "threat": "Credential leakage",
        "mitigation": "SecretStr; output scans; repository key scan",
        "tests": [
            M4 + "test_pipeline.py::test_secret_never_appears_in_outputs",
            M2 + "test_m2_security.py::test_configured_key_never_reaches_outputs",
            "tests/security/test_config_and_secrets.py::test_repository_sources_contain_no_api_keys",
        ],
    },
    {
        "area": "application",
        "threat": "Repeated inference on UI reruns",
        "mitigation": "Provider created only on explicit Analyze",
        "tests": [
            M4 + "test_release_checks.py::test_ui_reruns_never_call_the_provider_again",
            M5 + "test_acceptance.py::test_at17_session_and_quota",
        ],
    },
    {
        "area": "application",
        "threat": "Unsafe rendering of untrusted content",
        "mitigation": "All dynamic text Markdown-escaped; HTML only for static CSS",
        "tests": [
            M5 + "test_security_m5.py::test_untrusted_text_is_never_rendered_as_markdown",
            M4 + "test_cli_and_static.py::test_ui_never_calls_the_judge_or_renders_untrusted_html",
        ],
    },
    {
        "area": "application",
        "threat": "Oversized API requests and invalid run IDs",
        "mitigation": "64 KiB body limit; run ID pattern",
        "tests": [M4 + "test_api.py::test_errors_are_structured"],
    },
    {
        "area": "application",
        "threat": "Public network exposure",
        "mitigation": "Streamlit and API bind to 127.0.0.1",
        "tests": [M4 + "test_cli_and_static.py::test_streamlit_and_api_default_to_localhost"],
    },
    {
        "area": "application",
        "threat": "No network access in default runs",
        "mitigation": "Socket guards in tests",
        "tests": [
            M2 + "test_m2_security.py::test_default_runs_make_no_network_request",
            M3 + "test_service_replay_whatif.py::test_m3_makes_no_network_call",
        ],
    },
]


def run_tests(node_ids: list[str]) -> dict[str, str]:
    """Run pytest on the node IDs; return {node_id: passed|failed|skipped|not_found}."""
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
                f"--junitxml={report}",
                *node_ids,
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if not report.exists():
            return dict.fromkeys(node_ids, "not_run")
        outcome: dict[str, str] = {}
        for case in ET.parse(report).getroot().iter("testcase"):  # noqa: S314 - our own file
            module = case.get("classname", "").replace(".", "/") + ".py"
            name = case.get("name", "").split("[")[0]
            key = f"{module}::{name}"
            state = "passed"
            if case.find("failure") is not None or case.find("error") is not None:
                state = "failed"
            elif case.find("skipped") is not None:
                state = "skipped"
            if outcome.get(key) != "failed":
                outcome[key] = state
    return {n: outcome.get(n, "not_found") for n in node_ids}


def evaluate() -> dict[str, Any]:
    nodes = sorted({t for row in MATRIX for t in row["tests"]})
    results = run_tests(nodes)
    rows = []
    for row in MATRIX:
        states = {t: results[t] for t in row["tests"]}
        status = "PASS" if all(s == "passed" for s in states.values()) else "FAIL"
        rows.append({**row, "results": states, "status": status})
    return {
        "scope": "Local single-user prototype. These tests check specific threats; they do not "
        "prove the absence of other vulnerabilities, and prompt-injection resistance is not "
        "complete immunity.",
        "threats": len(rows),
        "passed": sum(r["status"] == "PASS" for r in rows),
        "tests_run": len(nodes),
        "rows": rows,
    }
