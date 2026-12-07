# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""Test that find_drifting_entities exposes slice_window_days and stale forecast warning."""

from __future__ import annotations

import json
from datetime import datetime


class TestDriftSliceWindowDays:
    """Drift results should include slice_window_days."""

    def test_drift_results_have_slice_window_days(self, open_berka_sphere):
        from hypertopos_mcp.tools.analysis import find_drifting_entities

        result = json.loads(
            find_drifting_entities(
                pattern_id="account_behavior_pattern",
                top_n=3,
                sample_size=5000,
            )
        )
        assert result.get("count", 0) > 0, "No drift results"
        for entry in result["results"]:
            assert "slice_window_days" in entry, (
                f"Missing slice_window_days for {entry['primary_key']}"
            )
            assert isinstance(entry["slice_window_days"], int)
            assert entry["slice_window_days"] >= 0

    def test_slice_window_days_consistent_with_timestamps(self, open_berka_sphere):
        from hypertopos_mcp.tools.analysis import find_drifting_entities

        result = json.loads(
            find_drifting_entities(
                pattern_id="account_behavior_pattern",
                top_n=3,
                sample_size=5000,
            )
        )
        for entry in result["results"]:
            first = datetime.fromisoformat(entry["first_timestamp"])
            last = datetime.fromisoformat(entry["last_timestamp"])
            expected_days = (last - first).days
            assert entry["slice_window_days"] == expected_days, (
                f"{entry['primary_key']}: expected {expected_days}, got {entry['slice_window_days']}"  # noqa: E501
            )


class TestDriftStaleForecastWarning:
    """Stale forecasts should be flagged."""

    def test_stale_forecast_forced_low_reliability(self, open_berka_sphere):
        from hypertopos_mcp.tools.analysis import find_drifting_entities

        result = json.loads(
            find_drifting_entities(
                pattern_id="account_behavior_pattern",
                top_n=3,
                sample_size=5000,
                forecast_horizon=3,
            )
        )
        # Staleness is measured against the population's latest data, never the
        # wall clock: the sphere's data ends years ago, yet an entity whose
        # history reaches that end is not stale.
        entries = [e for e in result["results"] if "drift_forecast" in e]
        data_end_floor = max(datetime.fromisoformat(e["last_timestamp"]) for e in entries)
        for entry in entries:
            forecast = entry["drift_forecast"]
            last = datetime.fromisoformat(entry["last_timestamp"])
            if (data_end_floor - last).days > 180:
                assert forecast["reliability"] == "low"
                assert "stale_warning" in forecast
            if "stale_warning" in forecast:
                assert "days before the latest data" in forecast["stale_warning"]
                assert "days ago" not in forecast["stale_warning"]
