"""The validation scenarios from the brief, run as tests.

Each scenario asserts what the elevation-aware router must do, and that the
documented baseline failure is still reproduced (so the comparison stays honest
if the data or the baseline change)."""
import pytest

from app.scenarios import SCENARIOS, evaluate, snapping_audit


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["id"] for s in SCENARIOS])
def test_scenario(engine, scenario):
    result = evaluate(engine, scenario)
    failed = [c for c in result["checks"] if not c["passed"]]
    if scenario.get("expected_to_fail"):
        assert failed, "known limitation unexpectedly passed; update the docs"
        return
    assert not failed, failed
    bf = result.get("baseline_failure")
    if bf:
        assert bf["reproduced"], bf


def test_level_known_snapping_never_wrong(engine):
    audit = snapping_audit(engine)
    assert audit["aware_level_known_wrong_pct"] == 0.0
    assert audit["standard_wrong_level_pct"] > 5.0  # the baseline problem exists
