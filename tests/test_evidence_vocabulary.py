# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""One evidence vocabulary on every tool, whichever rule flags the pattern.

The allowed values come from ``hypertopos.engine.verdict``: a tool that emits a
status, scope, severity, dimension entry or dimension name outside them fails
here, on calibrated and θ patterns alike.
"""

from __future__ import annotations

import json

import pytest
from hypertopos.engine import verdict

import hypertopos_mcp.tools.analysis as analysis
import hypertopos_mcp.tools.geometry as geometry
import hypertopos_mcp.tools.navigation as navigation
from hypertopos_mcp.server import _state

PATTERNS = [
    "account_behavior_pattern",  # calibrated
    "account_stress_pattern",  # calibrated, grouped by a property
    "account_bank_pairs_pattern",  # flagged by theta
]
_ENTRY_KEYS = {
    "account_behavior_pattern": {"dim", "z", "pct_of_total"},
    "account_stress_pattern": {"dim", "z", "pct_of_total"},
    "account_bank_pairs_pattern": {"dim", "delta", "pct_of_total"},
}


@pytest.fixture(scope="module")
def fresh(open_berka_sphere):
    import hypertopos.navigation.navigator as nav_module

    from hypertopos_mcp.tools.session import open_sphere

    open_sphere(open_berka_sphere, response_format="full")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nav_module, "CALIBRATION_MAX_AGE_DAYS", 10**6)
        _state["navigator"]._calibration_state_cache.clear()
        yield _state["sphere"]._sphere
    _state["navigator"]._calibration_state_cache.clear()
    _state["response_format"] = None


def _call(fn, *args, **kwargs):
    out = json.loads(fn(*args, **kwargs))
    assert not (isinstance(out, dict) and "error" in out), out
    return out


def _assert_calibration(state: dict) -> None:
    assert set(verdict.CALIBRATION_KEYS) <= set(state) <= {*verdict.CALIBRATION_KEYS, "reason"}
    assert state["status"] in verdict.CALIBRATION_STATUSES
    assert state["guarantee"] in verdict.GUARANTEES
    assert state["scope"] in verdict.SCOPES
    assert state["calibrated_at"] is not None
    assert ("reason" in state) is (state["status"] == "untested")


def _names(sphere, pid: str) -> set[str]:
    return set(sphere.patterns[pid].dim_labels)


def _assert_entries(entries: list[dict], pid: str, names: set[str], *, cut: bool) -> None:
    assert entries, pid
    for e in entries:
        assert set(e) <= _ENTRY_KEYS[pid] | {"bits", "kind"}, e
        assert _ENTRY_KEYS[pid] <= set(e), e
        assert e["dim"] in names, e
        assert 0.0 < e["pct_of_total"] <= 100.0, e
        if cut:
            assert e["pct_of_total"] >= verdict.DIMENSION_SHARE_CUT_PCT, e


def _flagged(pid: str) -> list[str]:
    nav = _state["navigator"]
    t = nav._storage.read_geometry(
        pid, nav._resolve_version(pid), columns=["primary_key", "is_anomaly"]
    )
    return [
        k
        for k, f in zip(t["primary_key"].to_pylist(), t["is_anomaly"].to_pylist(), strict=True)
        if f
    ][:3]


def test_dimension_names_are_unique_and_bare(fresh):
    for pid, pattern in fresh.patterns.items():
        labels = pattern.dim_labels
        assert len(set(labels)) == len(labels), pid
        for score_dim in pattern.score_dims or []:
            assert score_dim in labels, (pid, score_dim)


@pytest.mark.parametrize("pid", PATTERNS)
def test_find_anomalies_speaks_one_vocabulary(fresh, pid):
    out = _call(navigation.find_anomalies, pattern_id=pid, top_n=5)
    _assert_calibration(out["calibration"])
    calibrated = bool(fresh.patterns[pid].score_dims)
    for poly in out["polygons"]:
        _assert_entries(poly["anomaly_dimensions"], pid, _names(fresh, pid), cut=True)
        if not calibrated:
            assert "conformal_p" not in poly, poly


@pytest.mark.parametrize("pid", PATTERNS)
def test_get_polygon_speaks_one_vocabulary(fresh, pid):
    line = fresh.entity_line(pid)
    for k in _flagged(pid):
        navigation.goto(k, line)
        out = _call(geometry.get_polygon, pid)
        _assert_calibration(out["calibration"])
        _assert_entries(out["anomaly_dimensions"], pid, _names(fresh, pid), cut=True)
        if not fresh.patterns[pid].score_dims:
            assert "conformal_p" not in out, out


@pytest.mark.parametrize("pid", PATTERNS)
def test_explain_anomaly_speaks_one_vocabulary(fresh, pid):
    for k in _flagged(pid):
        out = _call(analysis.explain_anomaly, k, pid)
        assert out["severity"] in verdict.SEVERITIES
        _assert_calibration(out["calibration"])
        _assert_entries(out["top_dimensions"], pid, _names(fresh, pid), cut=False)
        if not fresh.patterns[pid].score_dims:
            assert "conformal_p" not in out, out


@pytest.mark.parametrize("pid", PATTERNS)
def test_a_named_dimension_is_accepted_back(fresh, pid):
    k = _flagged(pid)[0]
    out = _call(analysis.explain_anomaly, k, pid)
    dim = out["top_dimensions"][0]["dim"]
    line = fresh.entity_line(pid)
    back = _call(analysis.simulate_dimension_change, k, pid, line, {dim: 0.0})
    _assert_calibration(back["calibration"])


def test_severity_grades_share_one_scale(fresh):
    pid = PATTERNS[0]
    k = _flagged(pid)[0]
    line = fresh.entity_line(pid)
    allowed = set(verdict.SEVERITIES)
    inv = _call(analysis.investigate_entity, k, pid, line)
    assert inv["explain_anomaly"]["severity"] in allowed
    certainty = _call(analysis.assess_anomaly_certainty, k, pid)
    assert certainty["certainty_verdict"] in allowed | {"contested"}
    trace = _call(analysis.trace_root_cause, k, pid)
    nodes, grades = [trace["root"]], []
    while nodes:
        node = nodes.pop()
        if "severity" in node:
            grades.append(node["severity"])
        nodes.extend(node.get("children") or [])
    assert grades, trace
    assert all(g in allowed for g in grades), grades


@pytest.mark.parametrize("pid", PATTERNS)
def test_anomaly_summary_names_dims_in_percent(fresh, pid):
    out = _call(navigation.anomaly_summary, pid)
    entries = out["top_driving_dimensions"]
    assert entries, out
    for e in entries:
        assert set(e) == {"dim", "pct_of_total"}, e
        assert e["dim"] in _names(fresh, pid), e
        assert verdict.DIMENSION_SHARE_CUT_PCT <= e["pct_of_total"] <= 100.0, e


def test_no_p_value_on_a_theta_pattern(fresh):
    pid = PATTERNS[2]
    k = _flagged(pid)[0]
    for out in (
        _call(analysis.assess_anomaly_certainty, k, pid),
        _call(analysis.explain_anomaly, k, pid),
    ):
        assert "conformal_p" not in json.dumps(out), out
    risk = _call(analysis.composite_risk, k)
    entry = risk["per_pattern"][pid]
    assert entry["excluded"] == "flagged_by_theta" and "conformal_p" not in entry, risk
    certainty = _call(analysis.assess_anomaly_certainty, _flagged(PATTERNS[0])[0], PATTERNS[0])
    assert certainty["conformal_p"] is not None


@pytest.mark.parametrize(
    ("score_group", "scope"),
    [("north", "group"), ("(small groups)", "pooled"), (None, "global")],
)
def test_calibration_scope_names_the_entity_reference(monkeypatch, score_group, scope):
    from types import SimpleNamespace

    import hypertopos_mcp._format as fmt

    pattern = SimpleNamespace(score_per_group=True)
    reads: list[str | None] = []

    def read_reference(pid, *, group=None):
        reads.append(group)
        return SimpleNamespace(n_fitted=42)

    monkeypatch.setitem(
        _state, "sphere", SimpleNamespace(_sphere=SimpleNamespace(patterns={"p": pattern}))
    )
    monkeypatch.setitem(
        _state,
        "navigator",
        SimpleNamespace(_storage=SimpleNamespace(read_reference=read_reference)),
    )
    result = {"calibration": {"scope": "group", "n_ref": 7}}
    fmt.scope_calibration_to_entity(result, "p", score_group)
    assert result["calibration"] == {"scope": scope, "n_ref": 42}
    assert reads == [score_group]
    pattern.score_per_group = False
    result = {"calibration": {"scope": "group", "n_ref": 7}}
    fmt.scope_calibration_to_entity(result, "p", score_group)
    assert result["calibration"] == {"scope": "group", "n_ref": 7}


def test_dominant_dimension_agrees_with_explain_on_a_calibrated_pattern(fresh):
    pid = PATTERNS[0]
    line = fresh.entity_line(pid)
    for k in _flagged(pid):
        top = _call(analysis.explain_anomaly, k, pid)["top_dimensions"][0]["dim"]
        risk = _call(analysis.composite_risk, k)
        assert risk["reliability_flags"]["dominant_dim"] == top, (k, risk)
        inv = _call(analysis.investigate_entity, k, pid, line, include_chains=False)
        assert inv["reliability_flags"]["dominant_dim"] == top, (k, inv)
    combined = _call(analysis.combine_anomaly_pvalues, pid, top_n=3)
    for entry in combined.get("results", []):
        flags = entry.get("reliability_flags")
        if flags:
            top = _call(analysis.explain_anomaly, entry["primary_key"], pid)["top_dimensions"][0]
            assert flags["dominant_dim"] == top["dim"], entry


def test_certainty_sees_single_dim_driven_on_a_calibrated_pattern(fresh):
    pid = PATTERNS[1]
    out = _call(navigation.find_anomalies, pattern_id=pid, top_n=50)
    keys = [
        p["primary_key"]
        for p in out["polygons"]
        if (p.get("reliability_flags") or {}).get("single_dim_driven")
    ]
    assert keys, "fixture lost its single-dim-driven anomalies"
    certainty = _call(analysis.assess_anomaly_certainty, keys[0], pid)
    assert certainty["reliability_flags"]["single_dim_driven"] is True, certainty


def test_consensus_names_the_pattern_detector_on_both_rules(fresh):
    for pid in (PATTERNS[0], PATTERNS[2]):
        out = _call(analysis.combine_anomaly_pvalues, pid, top_n=3)
        for entry in out["results"]:
            assert "delta_norm" not in entry["p_per_detector"], entry
            assert "pattern_score" in entry["p_per_detector"], entry


def test_reliability_flags_read_the_reference_once_per_call(fresh, monkeypatch):
    nav = _state["navigator"]
    calls: list[object] = []
    original = nav._storage.read_reference

    def counting(*args, **kwargs):
        calls.append(kwargs.get("group"))
        return original(*args, **kwargs)

    monkeypatch.setattr(nav._storage, "read_reference", counting)
    rows = nav.combine_anomaly_pvalues(PATTERNS[0], top_n=None, sample_size=None)
    assert len(rows) > 50
    assert sum(1 for r in rows if "reliability_flags" in r) == len(rows)
    assert len(calls) <= 2, len(calls)


def test_drift_ranks_by_a_dimension_name_it_returns(fresh):
    pid = PATTERNS[0]
    out = _call(analysis.find_drifting_entities, pattern_id=pid, top_n=3)
    dim = next(iter(out["results"][0]["dimension_diffs"]))
    ranked = _call(analysis.find_drifting_entities, pattern_id=pid, top_n=3, rank_by_dimension=dim)
    assert ranked["results"], ranked
