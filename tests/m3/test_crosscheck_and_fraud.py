from __future__ import annotations

from decimal import Decimal

import pytest
from evaluation.m3.scenarios import REAR_OK

from tests.m3.helpers import add_document, base_collision, contract, official
from vericlaim.consistency.crosscheck import ReferenceEntry, ReferenceIndex
from vericlaim.consistency.hierarchy import MatchLevel, match_part_to_zone, match_parts
from vericlaim.core.enums import AssessmentStatus, FraudRisk
from vericlaim.reasoning.analysis import analyze
from vericlaim.reasoning.config import DEFAULT_CONFIG, FraudWeights, ReasoningConfig


def _a(store, config=DEFAULT_CONFIG, index=None):
    _, a = analyze(
        store.claim_id, (*store.evidences, *contract().evidence()), config, reference_index=index
    )
    return a


def _rule(store, rule, **kw):
    return _a(store, **kw).crosscheck.get(rule)


# --- FIN-001 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("declared", "documented", "outcome", "eligible"),
    [
        (1200, 1200, "consistent", False),
        (1250, 1200, "consistent", False),
        (1450, 1200, "ambiguous", False),
        (3000, 1200, "contradictory", True),
        (1200, 1000, "ambiguous", False),
    ],
)
def test_financial_materiality(
    declared: float, documented: float, outcome: str, eligible: bool
) -> None:
    f = _rule(base_collision("F", declared=declared, doc_amount=documented).store(), "FIN-001")
    assert f.outcome.value == outcome
    assert f.fraud_eligible is eligible


def test_currency_mismatch_and_missing_currency_are_not_compared() -> None:
    usd = _rule(base_collision("F", doc_currency="USD").store(), "FIN-001")
    assert usd.outcome.value == "not_evaluable"
    assert "comparable currency" in usd.missing_prerequisites[0]
    b = base_collision("F", doc=False)
    add_document(b, "att-1", 1200, None, "2026-05-12", ["rear_bumper"], "R-1")
    none = _rule(b.store(), "FIN-001")
    assert none.outcome.value == "not_evaluable"
    assert "never assumed" in none.explanation


def test_conflicting_totals_are_ambiguous_and_block() -> None:
    b = add_document(
        base_collision("F", doc=False),
        "att-1",
        None,
        "EUR",
        "2026-05-12",
        ["rear_bumper"],
        "R-1",
        conflicting=True,
    )
    f = _rule(b.store(), "FIN-001")
    assert (f.outcome.value, f.blocking, f.fraud_eligible) == ("ambiguous", True, False)


# --- TMP ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("doc_date", "outcome"),
    [("2026-05-10", "consistent"), ("2026-05-09", "ambiguous"), ("2026-04-20", "contradictory")],
)
def test_estimate_chronology(doc_date: str, outcome: str) -> None:
    assert _rule(base_collision("T", doc_date=doc_date).store(), "TMP-001").outcome.value == outcome


def test_policy_period_outside_is_contractual_not_fraud() -> None:
    a = _a(base_collision("T", incident_date="2027-03-01", doc_date="2027-03-02").store())
    period = a.crosscheck.get("TMP-002")
    assert period.outcome.value == "contradictory"
    assert not period.fraud_eligible
    assert a.fraud.score == 0.0


# --- visual hierarchy --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("observed", "claimed", "level"),
    [
        ("left_front_door", "left_front_door", MatchLevel.EXACT),
        ("right_rear_door", "left_front_door", MatchLevel.ORIENTATION),
        ("left_front_fender", "left_front_door", MatchLevel.ZONE),
        ("right_front_fender", "left_front_door", MatchLevel.CROSS_ZONE),
        ("front_bumper", "rear_bumper", MatchLevel.CROSS_ZONE),
        ("left_headlight", "right_headlight", MatchLevel.ORIENTATION),
    ],
)
def test_part_hierarchy_levels(observed: str, claimed: str, level: MatchLevel) -> None:
    assert match_parts(observed, claimed) is level


def test_zone_matching() -> None:
    assert match_part_to_zone("left_rear_door", "left_side") is MatchLevel.ZONE
    assert match_part_to_zone("right_rear_door", "left_side") is MatchLevel.ORIENTATION
    assert match_part_to_zone("hood", "rear") is MatchLevel.CROSS_ZONE


def _orientation_store(resolved: bool):
    zones = ["left_side"] if resolved else None
    return (
        base_collision("V", zones=zones, doc_parts=["left_front_door"])
        .image(
            "att-2",
            "good",
            ["right_rear_door"],
            [("right_rear_door", "damage_visible", "crack", "moderate")],
        )
        .store()
    )


def test_isolated_orientation_mismatch_is_never_a_fraud_signal() -> None:
    for resolved in (True, False):
        a = _a(_orientation_store(resolved))
        vis = a.crosscheck.get("VIS-001")
        assert vis.outcome.value == "ambiguous"
        assert not vis.fraud_eligible
        assert vis.details["orientation_resolved"] is resolved
        assert vis.blocking is not resolved
        assert a.fraud.score == 0.0
        assert any("orientation" in lim for lim in vis.limitations)


def test_original_observation_is_preserved_not_relabelled() -> None:
    store = _orientation_store(True)
    a = _a(store)
    assert a.crosscheck.get("VIS-001").details["pairs"][0]["observed"] == "right_rear_door"
    obs = next(e for e in store.evidences if e.evidence_id.endswith("obs-right-rear-door"))
    assert obs.attributes["damage_part"] == "right_rear_door"


def test_naive_exact_matching_flags_the_orientation_case() -> None:
    naive = ReasoningConfig(visual_matching="exact")
    vis = _a(_orientation_store(True), config=naive).crosscheck.get("VIS-001")
    assert vis.outcome.value == "contradictory"


def test_cross_zone_contradiction_with_visible_claimed_region_is_material() -> None:
    store = (
        base_collision("V", zones=["rear"])
        .image(
            "att-2",
            "good",
            ["rear_bumper", "front_bumper"],
            [
                ("rear_bumper", "no_damage_visible", "none", "none"),
                ("front_bumper", "damage_visible", "dent", "moderate"),
            ],
        )
        .store()
    )
    a = _a(store)
    assert a.crosscheck.get("VIS-001").outcome.value == "contradictory"
    assert a.crosscheck.get("VIS-002").outcome.value == "contradictory"
    visual = [c for c in a.fraud_breakdown.contributions if c.category.value == "visual"]
    assert len(visual) == 1  # category cap: two visual findings, one contribution
    assert any(
        "category cap" in s.reason or "root cause" in s.reason for s in a.fraud_breakdown.suppressed
    )


@pytest.mark.parametrize(
    ("observations", "quality", "outcome"),
    [
        ([("rear_bumper", "region_not_visible", "unknown", "unknown")], "good", "not_evaluable"),
        ([("rear_bumper", "inconclusive", "unknown", "unknown")], "good", "not_evaluable"),
        ([("rear_bumper", "no_damage_visible", "none", "none")], "poor", "not_evaluable"),
    ],
)
def test_unobservable_or_low_quality_never_proves_absence(
    observations,
    quality: str,
    outcome: str,
) -> None:
    store = (
        base_collision("V", zones=["rear"])
        .image("att-2", quality, ["rear_bumper"], observations)
        .store()
    )
    assert _rule(store, "VIS-002").outcome.value == outcome


def test_severity_ordinal_gaps() -> None:
    def sev(declared: str, observed: str) -> str:
        store = (
            base_collision("S", zones=["rear"], severity=declared)
            .image(
                "att-2",
                "good",
                ["rear_bumper"],
                [("rear_bumper", "damage_visible", "dent", observed)],
            )
            .store()
        )
        return _rule(store, "VIS-003").outcome.value

    assert sev("moderate", "moderate") == "consistent"
    assert sev("minor", "moderate") == "ambiguous"
    assert sev("minor", "severe") == "contradictory"


def test_simulated_observations_are_ignored_by_default() -> None:
    store = (
        base_collision("V", zones=["rear"])
        .image(
            "att-2",
            "good",
            ["rear_bumper"],
            [("rear_bumper", "no_damage_visible", "none", "none")],
            simulated=True,
        )
        .store()
    )
    default = _a(store)
    assert default.crosscheck.get("VIS-002").outcome.value == "not_evaluable"
    assert len(default.excluded_simulated) == 3
    included = _a(store, config=ReasoningConfig(include_simulated_evidence=True))
    assert included.crosscheck.get("VIS-002").outcome.value == "contradictory"


# --- DOC ----------------------------------------------------------------------------------


def test_unrelated_document_is_one_root_anomaly() -> None:
    a = _a(official("CLM-SYN-004").store)
    assert a.crosscheck.get("DOC-001").outcome.value == "contradictory"
    for rule in ("FIN-001", "TMP-001"):
        assert a.crosscheck.get(rule).outcome.value == "not_applicable"
    assert [c.rule_id for c in a.fraud_breakdown.contributions] == ["DOC-001"]


def test_duplicate_upload_is_counted_once_and_not_a_signal() -> None:
    store = add_document(
        base_collision("D"), "att-3", 1200, "EUR", "2026-05-12", ["rear_bumper"], "R-1"
    ).store()
    a = _a(store)
    dup = a.crosscheck.get("DOC-002")
    assert dup.outcome.value == "ambiguous"
    assert dup.details["within_claim_duplicates"] == ("att-3",)
    assert a.crosscheck.get("FIN-001").outcome.value == "consistent"
    assert a.fraud.score == 0.0


def test_cross_claim_reuse_requires_an_explicit_history_index() -> None:
    store = base_collision("D", reference="R-X").store()
    assert _a(store).crosscheck.get("DOC-002").outcome.value == "not_evaluable"
    evaluation_set = ReferenceIndex(
        entries=(
            ReferenceEntry(
                key="estimate_reference:R-X", claim_ids=("OTHER",), kind="evaluation_set"
            ),
        )
    )
    assert _a(store, index=evaluation_set).fraud.score == 0.0
    history = ReferenceIndex(
        entries=(
            ReferenceEntry(
                key="estimate_reference:R-X", claim_ids=("OTHER",), kind="reference_history"
            ),
        )
    )
    a = _a(store, index=history)
    assert a.fraud.score == 0.1
    assert a.fraud.risk is FraudRisk.LOW  # duplication alone can never be high


# --- FraudDNA -------------------------------------------------------------------------------


def test_missing_documents_and_policy_never_score() -> None:
    a = _a(base_collision("M", doc=False, policy=False).store())
    assert a.fraud.status is AssessmentStatus.INCOMPLETE
    assert a.fraud.score is None
    assert a.fraud.risk is FraudRisk.UNKNOWN
    assert a.fraud.signals == ()
    assert a.fraud_breakdown.missing_prerequisites


def test_multiple_independent_signals_add_up_with_caps() -> None:
    store = (
        base_collision("M", declared=4800, doc_date="2026-04-01", zones=["rear"])
        .image(
            "att-2",
            "good",
            ["rear_bumper", "front_bumper"],
            [
                ("rear_bumper", "no_damage_visible", "none", "none"),
                ("front_bumper", "damage_visible", "broken_part", "severe"),
            ],
        )
        .store()
    )
    a = _a(store)
    assert a.fraud.score == 0.85  # 0.35 + 0.30 + 0.20 (visual capped once)
    assert a.fraud.risk is FraudRisk.HIGH
    assert a.fraud_breakdown.concern_level == "high"
    assert sum(Decimal(str(c.weight)) for c in a.fraud_breakdown.contributions) == Decimal("0.85")


def test_weights_come_from_configuration() -> None:
    store = base_collision("W", declared=3000).store()
    cfg = ReasoningConfig(weights=FraudWeights(financial=0.5))
    assert _a(store, config=cfg).fraud.score == 0.5
    assert _a(store).fraud.score == 0.35
    assert cfg.config_hash() != DEFAULT_CONFIG.config_hash()


def test_mechanical_exclusion_assessment_does_not_need_an_image() -> None:
    a = _a(base_collision("E", incident_type="mechanical_failure", doc=False).store())
    assert a.fraud.status is AssessmentStatus.EVALUATED
    assert a.fraud.score == 0.0


def test_rear_view_agreement_example() -> None:
    store = (
        base_collision("R", zones=["rear"])
        .image("att-2", "good", ["rear_bumper", "trunk"], REAR_OK)
        .store()
    )
    a = _a(store)
    assert a.crosscheck.get("VIS-001").outcome.value == "consistent"
    assert a.crosscheck.get("VIS-002").outcome.value == "consistent"
