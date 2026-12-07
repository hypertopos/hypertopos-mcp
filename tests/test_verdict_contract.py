# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""Every verdict an MCP tool reports equals the stored ``is_anomaly`` flag.

The oracle is the geometry's stored ``is_anomaly`` column, never a threshold
re-applied to the stored (float32) ``conformal_p``. Keys are picked at run time
so that the theta rule and the stored flag disagree on them where the pattern
allows it. Every verdict-bearing response also names its calibration contract
once (``calibration``).
"""

from __future__ import annotations

import json
import math
from unittest.mock import MagicMock

import pytest
from hypertopos.engine import verdict

import hypertopos_mcp.tools.analysis as analysis
import hypertopos_mcp.tools.geometry as geometry
import hypertopos_mcp.tools.navigation as navigation
import hypertopos_mcp.tools.observability as observability
from hypertopos_mcp.server import _state

PATTERNS = [
    "account_behavior_pattern",  # calibrated
    "account_stress_pattern",  # calibrated, grouped by a property
    "account_bank_pairs_pattern",  # flagged by theta
]
_CALIBRATION_KEYS = set(verdict.CALIBRATION_KEYS)


def _calibration_keys(state: dict) -> bool:
    """Every calibration key, plus ``reason`` only when the status is untested."""
    return _CALIBRATION_KEYS <= set(state) <= _CALIBRATION_KEYS | {"reason"} and (
        ("reason" in state) is (state["status"] == "untested")
    )


@pytest.fixture(scope="module")
def fresh(open_berka_sphere):
    """The fixture sphere with its calibration age check disabled.

    A locally cached fixture ages; the contract is about the verdict, not about
    how long ago the fixture was built.
    """
    import hypertopos.navigation.navigator as nav_module

    from hypertopos_mcp.tools.session import open_sphere

    open_sphere(open_berka_sphere, response_format="full")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nav_module, "CALIBRATION_MAX_AGE_DAYS", 10**6)
        _state["navigator"]._calibration_state_cache.clear()
        yield _state["sphere"]._sphere
    _state["navigator"]._calibration_state_cache.clear()
    _state["response_format"] = None


def _stored(pid: str) -> tuple[dict[str, bool], dict[str, float]]:
    nav = _state["navigator"]
    t = nav._storage.read_geometry(
        pid, nav._resolve_version(pid), columns=["primary_key", "is_anomaly", "delta_norm"]
    )
    keys = t["primary_key"].to_pylist()
    flags = {k: bool(f) for k, f in zip(keys, t["is_anomaly"].to_pylist(), strict=True)}
    norms = dict(zip(keys, t["delta_norm"].to_pylist(), strict=True))
    return flags, norms


def _keys(sphere, pid: str) -> tuple[dict[str, bool], list[str]]:
    """Stored flags and up to six keys: theta-vs-flag disagreements first."""
    stored, norms = _stored(pid)
    theta = sphere.patterns[pid].theta_norm
    picks = [k for k in stored if stored[k] != (norms[k] >= theta)][:3]
    picks += [k for k in stored if stored[k]][:2] + [k for k in stored if not stored[k]][:1]
    return stored, list(dict.fromkeys(picks))


def _budget(sphere, pid: str) -> float:
    return round(1.0 - sphere.patterns[pid].anomaly_percentile / 100.0, 10)


def _call(fn, *args, **kwargs):
    out = json.loads(fn(*args, **kwargs))
    assert not (isinstance(out, dict) and "error" in out), out
    return out


def _assert_calibration(out: dict) -> None:
    assert _calibration_keys(out["calibration"])
    assert out["calibration"]["status"] == "ok"


@pytest.mark.parametrize("pid", PATTERNS)
def test_get_polygon_is_the_stored_flag(fresh, pid):
    stored, keys = _keys(fresh, pid)
    line = fresh.entity_line(pid)
    for k in keys:
        navigation.goto(k, line)
        out = _call(geometry.get_polygon, pid)
        assert out["is_anomaly"] is stored[k], k
        _assert_calibration(out)


@pytest.mark.parametrize("pid", PATTERNS)
def test_explain_anomaly_severity_follows_the_stored_flag(fresh, pid):
    stored, keys = _keys(fresh, pid)
    for k in keys:
        out = _call(analysis.explain_anomaly, k, pid)
        assert (out["severity"] != "normal") is stored[k], (k, out["severity"])
        _assert_calibration(out)


@pytest.mark.parametrize("pid", PATTERNS)
def test_check_anomaly_batch_counts_the_stored_flag(fresh, pid):
    stored, keys = _keys(fresh, pid)
    out = _call(analysis.check_anomaly_batch, keys, pid)
    assert out["anomalous_count"] == sum(stored[k] for k in keys)
    _assert_calibration(out)


@pytest.mark.parametrize("pid", PATTERNS)
def test_certainty_at_the_budget_is_the_stored_flag(fresh, pid):
    stored, keys = _keys(fresh, pid)
    budget = _budget(fresh, pid)
    calibrated = bool(fresh.patterns[pid].score_dims)
    for k in keys:
        out = _call(analysis.assess_anomaly_certainty, k, pid, perturbation_alphas=[budget])
        assert out["is_anomalous"] is stored[k]
        if calibrated:
            assert out["stability_across_alphas"][str(budget)] is stored[k], k
        else:
            # A theta pattern has no conformal decision to sweep.
            assert out["stability_across_alphas"] is None
        _assert_calibration(out)


@pytest.mark.parametrize("pid", PATTERNS)
def test_population_counts_are_the_stored_flag(fresh, pid):
    stored, _ = _keys(fresh, pid)
    flagged = sum(stored.values())

    ov = _call(observability.sphere_overview, pattern_id=pid)
    [entry] = ov["patterns"]
    assert math.isclose(entry["anomaly_rate"], flagged / len(stored), abs_tol=1e-4)
    _assert_calibration(entry)

    summ = _call(navigation.anomaly_summary, pid)
    assert summ["total_anomalies"] == flagged
    _assert_calibration(summ)

    fa = _call(navigation.find_anomalies, pattern_id=pid, top_n=5, summary=True)
    assert fa["total_found"] == flagged
    _assert_calibration(fa)


@pytest.mark.parametrize("pid", PATTERNS)
def test_false_positive_check_never_clears_a_flagged_entity(fresh, pid):
    stored, keys = _keys(fresh, pid)
    nav = _state["navigator"]
    for k in (k for k in keys if stored[k]):
        fp = nav.assess_false_positive(k, pid)
        assert fp["verdict"] != "not_anomaly", k
        assert fp["verdict"] != "likely_false_positive" or fp["stability_score"] > 0, (k, fp)


def test_passive_scan_names_each_source_pattern_calibration(fresh):
    out = _call(analysis.passive_scan, "accounts", threshold=1, top_n=3)
    assert out["calibration"]
    for state in out["calibration"].values():
        assert _calibration_keys(state)


def test_detect_pattern_find_anomalies_step_carries_calibration(fresh):
    from hypertopos_mcp.tools.smart import _step_find_anomalies

    out = _step_find_anomalies({"pattern_id": PATTERNS[0], "top_n": 3})
    _assert_calibration(out)


def test_calibration_is_not_attached_to_an_error(fresh):
    out = json.loads(analysis.simulate_dimension_change("no-such-key", PATTERNS[0], "accounts", {}))
    assert "error" in out
    assert "calibration" not in out


_STATE = {"status": "ok", "guarantee": "marginal", "scope": "global", "n_ref": 100}


@pytest.fixture
def fake_nav():
    nav = MagicMock()
    nav.calibration_state.return_value = dict(_STATE)
    saved = {k: _state.get(k) for k in ("navigator", "sphere", "session")}
    _state["navigator"] = nav
    _state["sphere"] = MagicMock()
    _state["session"] = MagicMock()
    yield nav
    _state.update(saved)


def test_simulate_dimension_change_carries_calibration(fake_nav):
    fake_nav.simulate_dimension_change.return_value = {"primary_key": "k", "is_anomaly_after": 1}
    out = json.loads(analysis.simulate_dimension_change("k", "p", "accounts", {"d": 1.0}))
    assert out["calibration"] == _STATE
    fake_nav.calibration_state.assert_called_once_with("p")


def test_compare_branches_carries_calibration(fake_nav):
    from dataclasses import dataclass, field

    @dataclass
    class _Report:
        pattern_id: str = "p"
        recipe: list = field(default_factory=list)

    fake_nav.compare_branches.return_value = _Report()
    out = json.loads(analysis.compare_branches("p", "b"))
    assert out["calibration"] == _STATE


def test_unreadable_calibration_lands_in_failed_parts(fake_nav):
    fake_nav.calibration_state.side_effect = FileNotFoundError("no reference")
    fake_nav.simulate_dimension_change.return_value = {"primary_key": "k"}
    out = json.loads(analysis.simulate_dimension_change("k", "p", "accounts", {"d": 1.0}))
    assert "calibration" not in out
    assert out["failed_parts"][0]["part"] == "calibration"


def test_passive_scan_reports_a_missing_intensity_as_null(fresh, monkeypatch):
    from hypertopos.navigation.scanner import PassiveScanner, ScanHit, ScanResult, ScanSourceHit

    hit = ScanHit("k", 1, 1.0, {PATTERNS[0]: ScanSourceHit(1, 1, 2.0, None)})
    result = ScanResult("accounts", 1, 1, [hit], {PATTERNS[0]: 1}, 0.0)
    monkeypatch.setattr(PassiveScanner, "scan", lambda self, *a, **kw: result)
    out = _call(analysis.passive_scan, "accounts", threshold=1, top_n=3)
    assert out["hits"][0]["sources"][PATTERNS[0]]["anomaly_intensity"] is None


def test_full_overview_keeps_a_null_rate_null(fresh, monkeypatch):
    # An empty pattern has no rate; the forecast trend must not turn it into a number.
    import pyarrow as pa

    nav = _state["navigator"]
    real = nav.sphere_overview

    def _empty_rate(pattern_id=None):
        entries = real(pattern_id)
        for e in entries:
            e["anomaly_rate"] = None
        return entries

    forecast = pa.table(
        {
            "metric": ["anomaly_rate"],
            "current_value": [0.05],
            "forecast_value": [0.06],
            "direction": ["rising"],
            "reliability": ["low"],
        }
    )
    monkeypatch.setattr(nav, "sphere_overview", _empty_rate)
    monkeypatch.setattr(_state["session"]._reader, "read_population_forecast", lambda pid: forecast)
    monkeypatch.setattr(nav, "_compute_event_rate_divergence", lambda: [])
    out = _call(observability.sphere_overview, pattern_id=PATTERNS[0], detail="full")
    [entry] = out["patterns"]
    assert entry["anomaly_rate"] is None
    assert entry["trends"][0]["current_value"] is None


def test_diverse_explanations_show_theta_only_where_theta_decides(fresh):
    for pid in (PATTERNS[0], PATTERNS[2]):
        stored, keys = _keys(fresh, pid)
        k = next(k for k in keys if stored[k])
        for tool in (analysis.find_diverse_explanations, analysis.diverse_explanations):
            out = _call(tool, k, pid)
            assert ("theta_norm" in out) is (pid == PATTERNS[2]), (tool, pid)
        _assert_calibration(_call(analysis.diverse_explanations, k, pid))


@pytest.mark.parametrize("tool", [analysis.theta_sensitivity, analysis.theta_sensitivity_report])
def test_theta_sweep_refuses_a_calibrated_pattern(fresh, tool):
    out = json.loads(tool(PATTERNS[0]))
    assert "anomaly_percentile" in out["error"]
    assert "assess_anomaly_certainty" in out["error"]
    assert "calibration" not in out


@pytest.mark.parametrize("tool", [analysis.theta_sensitivity, analysis.theta_sensitivity_report])
def test_theta_sweep_names_the_theta_pattern_calibration(fresh, tool):
    _assert_calibration(_call(tool, PATTERNS[2]))


def test_certainty_leaves_unresolvable_alphas_out(fresh):
    # The smallest p a fitted member reaches is 2 / (n_ref + 1); a swept alpha
    # below it cannot flag anyone, so it is unknown, not "unstable".
    pid = PATTERNS[0]
    stored, keys = _keys(fresh, pid)
    n_ref = _call(analysis.check_anomaly_batch, keys[:1], pid)["calibration"]["n_ref"]
    floor = 2.0 / (n_ref + 1)
    budget = _budget(fresh, pid)
    low = [a for a in (0.005, 0.01) if a < floor]
    assert low, "fixture reference too large for this test"
    for k in (k for k in keys if stored[k]):
        out = _call(analysis.assess_anomaly_certainty, k, pid)
        sweep = out["stability_across_alphas"]
        if out["conformal_p"] > max(low):
            for a in low:
                assert sweep[str(a)] is None, (k, sweep)
            assert out["certainty_verdict"] in ("high", "medium"), out
            assert "resolution" in out["rationale"]
        assert sweep[str(budget)] is True


def test_investigate_entity_speaks_one_severity_scale(fresh):
    pid = PATTERNS[0]
    stored, keys = _keys(fresh, pid)
    k = next(k for k in keys if stored[k])
    out = _call(analysis.investigate_entity, k, pid, fresh.entity_line(pid))
    assert out["explain_anomaly"]["severity"] != "normal"
    assert "severity" not in out["root_cause"]["root"]
    _assert_calibration(out)


@pytest.mark.parametrize(
    "tool", ["cross_pattern_profile", "composite_risk", "composite_risk_batch"]
)
def test_multi_pattern_verdicts_name_each_pattern_calibration(fresh, tool):
    stored, keys = _keys(fresh, PATTERNS[0])
    line = fresh.entity_line(PATTERNS[0])
    fn = getattr(analysis, tool)
    if tool == "composite_risk_batch":
        out = _call(fn, keys, line)
        per = out["results"][0]["per_pattern"]
    else:
        out = _call(fn, keys[0], line)
        per = out["signals" if tool == "cross_pattern_profile" else "per_pattern"]
    flagged = {pid for pid, sig in per.items() if "is_anomaly" in sig}
    assert flagged
    assert set(out["calibration"]) == flagged
    for state in out["calibration"].values():
        assert _calibration_keys(state)
