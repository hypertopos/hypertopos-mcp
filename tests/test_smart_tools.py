# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""Tests for smart detection meta-tool."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from hypertopos_mcp.server import _state
from hypertopos_mcp.tools.smart import (
    _available_steps,
    _fallback_plan,
    _step_find_counterparties,
    detect_pattern,
)


class TestFallbackPlan:
    """Test keyword-based fallback when sampling is unavailable."""

    def test_trajectory_keywords(self):
        plan = _fallback_plan(
            "find arch trajectories",
            ["detect_trajectory_anomaly", "find_anomalies"],
            {"pat_a": {"type": "anchor", "entity_line": "suppliers"}},
        )
        assert any(s["name"] == "detect_trajectory_anomaly" for s in plan["steps"])

    def test_segment_keywords(self):
        plan = _fallback_plan(
            "which segments have shifted anomaly rates",
            ["detect_segment_shift", "find_anomalies"],
            {"pat_a": {"type": "anchor", "entity_line": "suppliers"}},
        )
        assert any(s["name"] == "detect_segment_shift" for s in plan["steps"])

    def test_default_to_anomalies(self):
        plan = _fallback_plan(
            "show me something interesting",
            ["find_anomalies"],
            {"pat_a": {"type": "anchor", "entity_line": "suppliers"}},
        )
        assert plan["steps"][0]["name"] == "find_anomalies"

    def test_no_unavailable_steps(self):
        plan = _fallback_plan(
            "find arch trajectories",
            ["find_anomalies"],  # trajectory not available
            {"pat_a": {"type": "anchor", "entity_line": "suppliers"}},
        )
        assert not any(s["name"] == "detect_trajectory_anomaly" for s in plan["steps"])

    def test_entity_context_tools_excluded(self):
        """Tools needing entity-specific params (primary_key, from_col, etc.)
        must not appear in keyword fallback.

        Note: `attract_boundary` is intentionally NOT in this set — it needs
        only `alias_id`, which the keyword path supplies automatically by
        picking the first sphere alias when one exists. See the
        `elif step_name == "attract_boundary"` branch in `_fallback_plan`.
        """
        entity_tools = {
            "find_counterparties",
            "extract_chains",
            "find_common_relations",
            "get_centroid_map",
            "assess_false_positive",
            "trace_root_cause",
            "detect_composite_subgroup_inflation",
            "hub_history",
        }
        # query triggers every keyword bucket; all entity tools marked available
        query = (
            "counterpart chain common relation centroid "
            "false positive root cause subgroup inflat hub history"
        )
        plan = _fallback_plan(
            query,
            list(entity_tools) + ["find_anomalies"],
            {"pat_a": {"type": "anchor", "entity_line": "accounts"}},
        )
        step_names = {s["name"] for s in plan["steps"]}
        assert not step_names & entity_tools, (
            f"entity-context tools should be excluded: {step_names & entity_tools}"
        )


class TestAvailableSteps:
    def test_all_available_with_full_caps(self):
        with patch(
            "hypertopos_mcp.server.sphere_capabilities",
            return_value={
                "has_temporal": True,
                "multi_pattern": True,
                "has_trajectory_index": True,
            },
        ):
            steps = _available_steps()
            assert "detect_trajectory_anomaly" in steps
            assert "detect_cross_pattern_discrepancy" in steps

    def test_temporal_hidden_without_capability(self):
        with patch(
            "hypertopos_mcp.server.sphere_capabilities",
            return_value={
                "has_temporal": False,
                "multi_pattern": False,
            },
        ):
            steps = _available_steps()
            assert "detect_trajectory_anomaly" not in steps
            assert "find_regime_changes" not in steps
            assert "find_anomalies" in steps  # always available


class TestDetectPatternFallback:
    """Test detect_pattern without sampling (ctx=None)."""

    def setup_method(self):
        self._saved = {k: _state.get(k) for k in ("navigator", "sphere")}
        self.nav = MagicMock()
        _state["navigator"] = self.nav
        _state["sphere"] = MagicMock()

        # Mock sphere structure
        fake_pattern = MagicMock()
        fake_pattern.pattern_type = "anchor"
        fake_sphere = MagicMock()
        fake_sphere.patterns = {"pat_a": fake_pattern}
        fake_sphere.entity_line.return_value = "suppliers"
        _state["sphere"]._sphere = fake_sphere

    def teardown_method(self):
        _state.update(self._saved)

    @pytest.mark.asyncio
    async def test_fallback_plan_used_when_no_ctx(self):
        with patch(
            "hypertopos_mcp.server.sphere_capabilities", return_value={"has_trajectory_index": True}
        ):
            self.nav.detect_trajectory_anomaly.return_value = [
                {"entity_key": "S001", "trajectory_shape": "arch"}
            ]
            result = json.loads(await detect_pattern("find arch trajectories", ctx=None))
            assert result["plan"]["rationale"] == "keyword-based fallback (sampling unavailable)"
            assert "detect_trajectory_anomaly" in result["results"]

    @pytest.mark.asyncio
    async def test_step_error_captured(self):
        with patch("hypertopos_mcp.server.sphere_capabilities", return_value={}):
            self.nav.π5_attract_anomaly.side_effect = RuntimeError("boom")
            result = json.loads(await detect_pattern("show anomalies", ctx=None))
            assert "error" in result["results"].get("find_anomalies", {})


class TestStepFindCounterparties:
    """Test _step_find_counterparties param aliasing."""

    def setup_method(self):
        self._saved_nav = _state.get("navigator")
        self.nav = MagicMock()
        self.nav.find_counterparties.return_value = {"outgoing": [], "incoming": []}
        _state["navigator"] = self.nav

    def teardown_method(self):
        _state["navigator"] = self._saved_nav

    def test_step_find_counterparties_resolves_event_pattern_id_alias(self):
        """_step_find_counterparties must resolve pattern_id from event_pattern_id alias."""
        _step_find_counterparties(
            {
                "primary_key": "ACC-001",
                "line_id": "transactions",
                "from_col": "from_account",
                "to_col": "to_account",
                "event_pattern_id": "tx_pattern",  # alias key — no pattern_id present
            }
        )
        call_kwargs = self.nav.find_counterparties.call_args
        assert call_kwargs is not None, "find_counterparties was not called"
        passed_pattern_id = call_kwargs.kwargs.get("pattern_id")
        assert passed_pattern_id == "tx_pattern", (
            f"Expected pattern_id='tx_pattern', got {passed_pattern_id!r}"
        )

    def test_step_find_counterparties_pattern_id_takes_precedence(self):
        """When both pattern_id and event_pattern_id are present, pattern_id wins."""
        _step_find_counterparties(
            {
                "primary_key": "ACC-001",
                "line_id": "transactions",
                "from_col": "from_account",
                "to_col": "to_account",
                "pattern_id": "explicit_pattern",
                "event_pattern_id": "should_be_ignored",
            }
        )
        call_kwargs = self.nav.find_counterparties.call_args
        assert call_kwargs is not None
        passed_pattern_id = call_kwargs.kwargs.get("pattern_id")
        assert passed_pattern_id == "explicit_pattern"


def _two_pattern_info() -> dict:
    return {
        "account_stress_pattern": {
            "type": "anchor",
            "entity_line": "accounts_stress",
            "dimensions": ["penalty_interest_count"],
            "dimension_ids": [],
        },
        "account_behavior_pattern": {
            "type": "anchor",
            "entity_line": "accounts",
            "dimensions": ["tx_count"],
            "dimension_ids": [],
        },
    }


def _sphere_with_alias(monkeypatch: pytest.MonkeyPatch, base_pattern_id: str) -> None:
    from types import SimpleNamespace

    sphere = SimpleNamespace(
        aliases={"high_activity": SimpleNamespace(base_pattern_id=base_pattern_id)}
    )
    monkeypatch.setitem(_state, "sphere", SimpleNamespace(_sphere=sphere))
    monkeypatch.setitem(_state, "investigation_hints", [])


def test_fallback_boundary_step_only_for_aliases_of_the_primary_pattern(monkeypatch):
    # The query names stress; the behavior pattern only matches on "account".
    _sphere_with_alias(monkeypatch, "account_behavior_pattern")
    plan = _fallback_plan(
        "accounts with financial stress, penalty interest and low minimum balance",
        ["find_anomalies", "attract_boundary"],
        _two_pattern_info(),
    )
    assert "attract_boundary" not in [s["name"] for s in plan["steps"]]


def test_fallback_boundary_step_kept_for_alias_of_the_primary_pattern(monkeypatch):
    _sphere_with_alias(monkeypatch, "account_stress_pattern")
    plan = _fallback_plan(
        "accounts with financial stress, penalty interest and low minimum balance",
        ["find_anomalies", "attract_boundary"],
        _two_pattern_info(),
    )
    [step] = [s for s in plan["steps"] if s["name"] == "attract_boundary"]
    assert step["params"] == {"alias_id": "high_activity", "pattern_id": "account_stress_pattern"}


def test_fallback_boundary_keyword_skips_aliases_of_unmatched_patterns(monkeypatch):
    _sphere_with_alias(monkeypatch, "other_pattern")
    info = {**_two_pattern_info(), "other_pattern": {"type": "anchor", "entity_line": "loans"}}
    plan = _fallback_plan(
        "account stress near the boundary",
        ["find_anomalies", "attract_boundary"],
        info,
    )
    assert "attract_boundary" not in [s["name"] for s in plan["steps"]]


def test_find_anomalies_step_reports_conformal_p_on_calibrated(monkeypatch):
    from types import SimpleNamespace

    from hypertopos_mcp.tools.smart import _step_find_anomalies

    polys = [
        SimpleNamespace(primary_key="K1", delta_norm=3.2, conformal_p=0.004),
        SimpleNamespace(primary_key="K2", delta_norm=2.71828, conformal_p=None),
    ]
    nav = SimpleNamespace(π5_attract_anomaly=lambda *a, **k: (polys, 2, None, {}))
    monkeypatch.setitem(_state, "navigator", nav)
    out = _step_find_anomalies({"pattern_id": "p"})
    assert out["top_entities"] == [
        {"key": "K1", "conformal_p": 0.004},
        {"key": "K2", "delta_norm": 2.718},
    ]
