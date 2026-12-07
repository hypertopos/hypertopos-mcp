# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""Analysis tools — compare entities, find similar, find common relations."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from datetime import UTC
from typing import Any, Literal, cast

import numpy as np
from hypertopos import CalibrationNotFoundError
from hypertopos.engine import verdict as verdict_rule
from hypertopos.navigation.navigator import GDSNavigationError
from mcp.types import ToolAnnotations

from hypertopos_mcp._format import (
    attach_calibration,
    attach_calibrations,
    calibration_of,
    dedupe_nested_errors,
    dedupe_text,
    dim_line_names,
    drop_none_fields,
    hoist_constant_fields,
    json_default,
    labelled,
    project_descriptive,
    sanitize_for_json,
    scope_calibration_to_entity,
    slim_polygons,
    tabulate_properties,
    truncate_long_lists,
)
from hypertopos_mcp.enrichment import (
    build_batch_lookups,
    resolve_entity_line_id,
)
from hypertopos_mcp.server import (
    _refresh_state,
    _require_navigator,
    _state,
    active_response_format,
    mcp,
    resolve_verbose,
    timed,
)
from hypertopos_mcp.tools._guards import binary_geometry_note_for_pattern, dead_dim_names


def _attach_properties(output: dict[str, Any], table: dict[str, Any] | None) -> None:
    """Attach a properties table; in compact sessions keep only its text columns."""
    if not table:
        return
    output["properties"] = table
    if active_response_format() == "compact":
        dropped = project_descriptive(table)
        if dropped:
            output["omitted"] = {
                "properties": dropped,
                "full_response": "open_sphere(<path>, response_format='full') returns every column",
            }


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def compare_entities(
    key_a: str,
    key_b: str,
    pattern_id: str,
    mode: str = "intraclass",
) -> str:
    """Compare two entities geometrically (intraclass=Euclidean, temporal=DTW).

    Returns: distance (lower = more similar) and interpretation; both entities'
    properties in one table properties = {columns: [primary_key, ...], rows}; calibration.
    """
    _require_navigator()
    nav = _state["navigator"]

    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    entity_line_id = resolve_entity_line_id(sphere, pattern_id)
    if entity_line_id:
        lookups = build_batch_lookups(reader, sphere, {entity_line_id: {key_a, key_b}})
    else:
        lookups = {}
    entity_lookup = lookups.get(entity_line_id, {}) if entity_line_id else {}

    result: dict[str, Any]
    if mode == "intraclass":
        geo = nav.compare_entities_intraclass(key_a, key_b, pattern_id)
        dist = geo["distance"]
        result = {
            "mode": "intraclass",
            "key_a": key_a,
            "key_b": key_b,
            "pattern_id": pattern_id,
            "distance": round(float(dist), 4),
            "polygon_a": {
                "delta_norm": round(geo["delta_norm_a"], 4),
                "score_rank_pct": round(geo["score_rank_pct_a"], 2)
                if geo["score_rank_pct_a"] is not None
                else None,
                "is_anomaly": geo["is_anomaly_a"],
            },  # noqa: E501
            "polygon_b": {
                "delta_norm": round(geo["delta_norm_b"], 4),
                "score_rank_pct": round(geo["score_rank_pct_b"], 2)
                if geo["score_rank_pct_b"] is not None
                else None,
                "is_anomaly": geo["is_anomaly_b"],
            },  # noqa: E501
            "interpretation": geo["interpretation"],
        }
    elif mode == "temporal":
        temporal = nav.compare_entities_temporal(key_a, key_b, pattern_id)
        result = {
            "mode": "temporal",
            "key_a": key_a,
            "key_b": key_b,
            "pattern_id": pattern_id,
            "distance": temporal["distance"],
            "slices_a": temporal["slices_a"],
            "slices_b": temporal["slices_b"],
            "interpretation": temporal["interpretation"],
        }
    else:
        raise ValueError(f"Unknown mode '{mode}'. Use 'intraclass' or 'temporal'.")

    _attach_properties(result, _pair_properties(entity_lookup, key_a, key_b))
    attach_calibration(result, pattern_id)
    return json.dumps(result, indent=2, default=json_default)


def _pair_properties(
    lookup: dict[str, dict[str, Any]], key_a: str, key_b: str
) -> dict[str, Any] | None:
    """One ``primary_key``-first properties table for the two compared entities."""
    items = [
        {"primary_key": key, "properties": {k: v for k, v in lookup[key].items() if v is not None}}
        for key in (key_a, key_b)
        if lookup.get(key)
    ]
    return tabulate_properties(items, "primary_key")


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def compare_calibrations(
    pattern_id: str,
    v_from: int | None = None,
    v_to: int | None = None,
    top_n: int = 10,
    verbose: bool | None = None,
) -> str:
    """What moved in pattern_id's calibration between two epochs? Per-dimension μ/σ/θ drift.

    Diagnostic for: 'how did this pattern's calibration shift between epoch
    N and M?'. Use after a builder rebuild to inspect what re-fitted
    population statistics moved.

    Args:
      pattern_id: which pattern to inspect.
      v_from: starting epoch (None → second-to-last on disk).
      v_to: ending epoch (None → latest on disk).
      top_n: number of top-drifted dimensions to return (default 10).
      verbose: None follows the session response_format (full -> True).
      When True, also include the full per-dimension breakdown.

    Returns: JSON-encoded CalibrationDriftReport.

    Raises ValueError on v_from == v_to, schema_hash mismatch, or single-epoch
    auto-resolve. CalibrationNotFoundError bubbles up from missing versions.
    """
    from dataclasses import asdict

    _require_navigator()
    nav = _state["navigator"]
    report = nav.compare_calibrations(
        pattern_id,
        v_from=v_from,
        v_to=v_to,
        top_n=top_n,
        verbose=resolve_verbose(verbose),
    )
    return json.dumps(asdict(report), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def compare_branches(
    pattern_id: str,
    branch: str,
    other: str | None = None,
    top_n: int = 20,
) -> str:
    """How one pattern differs between a sphere branch and main (or branch ``other``).

    Use after recalibrate(pattern_id, branch=..., exclude_keys=...) to see what
    a counterfactual calibration changes before keeping or deleting the branch.

    Anomaly membership is the stored is_anomaly flag on each side, as in
    anomaly_summary and find_anomalies. On a calibrated pattern
    theta_from / theta_to hold the lowest flagged anomaly_score on each side,
    flipped-entity ordering uses anomaly_score, and cause is derived from
    anomaly_score vs the threshold. On a per-group calibrated pattern
    (score_per_group: true) the threshold is per group, so theta_from and theta_to
    are null. For entities scored without the motion axis the score boundary is
    approximate and cause may mislabel the flip; counts are exact.

    Returns: anomaly counts per side, flipped_in / flipped_out (entities that
    became / stopped being anomalous on the branch), jaccard of the anomaly
    sets, top_movers (by the change of evidence bits, -log2 conformal_p, on a
    calibrated pattern, with anomaly_score_from/to and evidence_change; by
    relative delta_norm change otherwise), keys on one side only,
    calibration_drift between the two fits, and the branch's recipe log
    (compact format: recipe lists longer than 10, such as exclude_keys, are cut
    to their first 10; `omitted.recipe` gives each full length), and calibration
    (of the session's open sphere).
    """
    from dataclasses import asdict

    _require_navigator()
    report = _state["navigator"].compare_branches(pattern_id, branch, other=other, top_n=top_n)
    out = asdict(report)
    if active_response_format() == "compact":
        cut = truncate_long_lists(out["recipe"])
        if cut:
            out["omitted"] = {
                "recipe": cut,
                "full_response": "open_sphere(<path>, response_format='full') returns full lists",
            }
    attach_calibration(out, pattern_id)
    return json.dumps(sanitize_for_json(out), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
@timed
def manage_branch(
    action: Literal["list", "create", "delete", "promote"],
    name: str | None = None,
    purpose: str | None = None,
) -> str:
    """List, create, delete or promote sphere branches (copy-free what-if workspaces).

    A branch pins the current sphere state without copying data; writes on it
    (recalibrate(..., branch=name)) never touch main. Open a branch with
    open_sphere(path, branch=name); compare it with compare_branches.

    action: "list" (no name), "create" (name, optional purpose; always from main's
    current state), "delete" (name;
    not the branch this session is open on), "promote" (name, same rule; replays the
    branch's recipes on main, verifies the result is identical, then deletes
    the branch; refused when main moved since the branch was created).
    Returns: the branch list, the created branch, the deleted name, or the
    promotion report.
    """
    from dataclasses import asdict

    _require_navigator()
    hs = _state["sphere"]
    if action == "list":
        return json.dumps({"branches": [asdict(b) for b in hs.branches()]}, indent=2)
    if not name:
        raise ValueError(f"manage_branch(action={action!r}) needs name")
    if action == "create":
        info = hs.create_branch(name, created_by="mcp-agent", purpose=purpose or "")
        return json.dumps({"created": asdict(info)}, indent=2)
    if name == _state.get("branch"):
        raise ValueError(
            f"this session is open on branch {name!r}; open main with open_sphere(path) first"
        )
    if action == "promote":
        report = hs.promote_branch(name)
        if _state.get("branch") is None:
            _state["session"].refresh()
            _refresh_state()
        return json.dumps({"promoted": asdict(report)}, indent=2)
    hs.delete_branch(name)
    return json.dumps({"deleted": name}, indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def theta_sensitivity(
    pattern_id: str,
    version: int | None = None,
) -> str:
    """Calibration-quality diagnostic for one pattern: per-percentile theta sweep
    plus stable band + cliffs.

    Use to ask 'is the chosen `anomaly_percentile` (typically p95) sitting
    near a cliff, or in a stable band?'. The diagnostic surfaces
    contiguous percentile ranges where adjacent-pair anomaly_count
    ratios stay below 1.30 (safe recalibration zone) and percentile
    boundaries where ratios are 1.50 or higher (cliffs — moving the
    threshold here changes the anomaly population by 50 % or more).

    Args:
      pattern_id: which pattern to inspect.
      version: calibration epoch (None → latest on disk).

    Returns: JSON-encoded ThetaSensitivityReport with per-percentile
    sweep (`theta_sensitivity` keyed `p90 .. p99`), `stable_band`
    (`from`, `to`, `length`), `cliffs[]` (`from`, `to`, `ratio`), and
    convenience counters `n_cliffs` + `stable_band_length`.

    Theta patterns only: a calibrated pattern (score_dims set) flags by
    conformal_p against the alarm budget, so the call returns an error that
    points to `anomaly_percentile` and `assess_anomaly_certainty`. Also
    calibration.

    Raises ValueError when the calibration epoch lacks the
    `theta_sensitivity` field — pre-T2 spheres need a rebuild before
    the diagnostic is available. CalibrationNotFoundError bubbles up
    from missing versions.
    """
    from dataclasses import asdict

    _require_navigator()
    refusal = _refuse_theta_sweep("theta_sensitivity", pattern_id)
    if refusal is not None:
        return refusal
    nav = _state["navigator"]
    report = nav.theta_sensitivity(pattern_id, version=version)
    out = asdict(report)
    attach_calibration(out, pattern_id)
    return json.dumps(sanitize_for_json(out), indent=2, default=json_default)


def _is_calibrated(pattern_id: str) -> bool:
    """Whether ``pattern_id`` flags by its calibrated score (score_dims set), not by theta."""
    pattern = _state["sphere"]._sphere.patterns.get(pattern_id)
    return bool(pattern is not None and pattern.score_dims)


def _refuse_theta_sweep(tool: str, pattern_id: str) -> str | None:
    """Error envelope for a theta sweep on a calibrated pattern, else None."""
    if not _is_calibrated(pattern_id):
        return None
    return json.dumps(
        {
            "error": (
                f"{tool}: pattern {pattern_id!r} is calibrated - it flags by conformal_p "
                "against the alarm budget, not by delta_norm against theta, so a theta "
                "sweep says nothing about what it flags. To change how many entities it "
                "flags, set anomaly_percentile (the alarm budget) and recalibrate; to "
                "judge one entity's verdict, call assess_anomaly_certainty."
            ),
            "pattern_id": pattern_id,
        }
    )


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def decompose_drift(
    primary_key: str,
    pattern_id: str,
    v_from: int | None = None,
    v_to: int | None = None,
    timestamp_from: float | None = None,
    timestamp_to: float | None = None,
    top_n: int = 10,
    verbose: bool | None = None,
) -> str:
    """Decompose an entity's drift between two temporal slices into intrinsic
    (entity-driven) and extrinsic (population-recalibration-driven) components.

    Uses raw shape from temporal slices and per-epoch (μ, σ) from multi-epoch
    calibration retention. No on-disk format change.

    Args:
      primary_key: which entity to decompose.
      pattern_id: anchor pattern with temporal data.
      v_from: starting calibration epoch (None → oldest retained on disk).
      v_to: ending calibration epoch (None → latest on disk).
      timestamp_from: Unix-seconds lower bound for slice window (None → first slice).
      timestamp_to: Unix-seconds upper bound for slice window (None → last slice).
      top_n: number of top dimensions (by |total|) to return (default 10).
      verbose: None follows the session response_format (full -> True).
      When True, also include the full per-dimension breakdown.

    Returns: JSON-encoded IntrinsicExtrinsicReport.

    Returned as a ``{"error": ..., "pattern_id": ...}`` JSON envelope (never a
    raised exception) on:
      - <2 retained calibration epochs (auto-resolve)
      - v_from == v_to
      - schema_hash mismatch
      - <2 slices in the window
      - event pattern (M3 requires anchor)
      - a requested calibration version was garbage-collected
        (``CalibrationNotFoundError``).
    """
    from dataclasses import asdict
    from datetime import datetime

    _require_navigator()
    nav = _state["navigator"]

    ts_from = datetime.fromtimestamp(timestamp_from, tz=UTC) if timestamp_from is not None else None
    ts_to = datetime.fromtimestamp(timestamp_to, tz=UTC) if timestamp_to is not None else None

    try:
        report = nav.decompose_drift(
            entity_key=primary_key,
            pattern_id=pattern_id,
            v_from=v_from,
            v_to=v_to,
            timestamp_from=ts_from,
            timestamp_to=ts_to,
            top_n=top_n,
            verbose=resolve_verbose(verbose),
        )
    except (GDSNavigationError, CalibrationNotFoundError, ValueError) as exc:
        return json.dumps(
            {"error": str(exc), "pattern_id": pattern_id},
            indent=2,
        )
    return json.dumps(asdict(report), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_calibration_influencers(
    pattern_id: str,
    top_n: int = 10,
    classify: str = "hidden",
    high_threshold_pct: float = 90.0,
    sample_size: int | None = None,
    verbose: bool | None = None,
    auto_discover: bool = False,
    auto_k: int = 10,
) -> str:
    """Find entities with high influence on coordinate system calibration.

    Detects entities whose presence disproportionately shapes the population-
    relative coordinate (μ, σ). Classification by 4-cell influence × anomaly
    matrix:
      - "hidden" — high impact + low anomaly (defines normal without being detected)
      - "distorter" — high impact + high anomaly (likely should be excluded)
      - "standard_anomaly" — low impact + high anomaly (regular outlier)
      - "normal" — low impact + low anomaly

    Two ranking strategies are supported. The default scans every entity in
    the pattern. When ``auto_discover=True`` the population is first
    partitioned by k-means++ into ``auto_k`` clusters, the entity nearest to
    each cluster centroid is selected as the cluster representative, and
    only those representatives are ranked — useful for large populations
    where a global scan is too expensive and the caller wants one influencer
    per population segment. Each entry then carries ``cluster_size`` and
    ``cluster_centroid_distance``.

    Side effect: every call writes a per-entity row into
    ``_gds_meta/calibration_history/<pattern_id>/influencer_<pk>.json`` so
    that ``calibration_influencer_history`` returns chronological history
    without recomputing the leave-one-out scan.

    Args:
      pattern_id: anchor pattern (event patterns have no population stats).
      top_n: max results (hard cap 50).
      classify: filter — one of "hidden" (default), "distorter", "standard_anomaly",
                "normal", "all" (returns top_n by total_impact across all cells).
      high_threshold_pct: percentile cutoff for "high impact" classification (default 90).
      sample_size: subsample N entities before leave-one-out scan.
      verbose: None follows the session response_format (full -> True).
      When True, each entry gains cascading_flip_count
               (extra O(top_n × N × D) recompute cost).
      auto_discover: when True, run k-means on the geometry and rank
                     cluster representatives only.
      auto_k: number of clusters when auto_discover=True (hard cap 50).

    Returns: JSON-encoded InfluenceReport with cell_counts + entries (fields that do
    not apply to the call, e.g. cluster_size without auto_discover, are omitted).

    Raises ValueError on event pattern, calibrated pattern (score_dims set — the
    leave-one-out μ/σ refit is not the anomaly boundary on these patterns; use
    explain_anomaly to understand why a specific entity is flagged), N<2,
    invalid threshold/classify/top_n/auto_k.
    """
    from dataclasses import asdict

    _require_navigator()
    nav = _state["navigator"]
    report = nav.find_calibration_influencers(
        pattern_id=pattern_id,
        top_n=top_n,
        classify=classify,
        high_threshold_pct=high_threshold_pct,
        sample_size=sample_size,
        verbose=resolve_verbose(verbose),
        auto_discover=auto_discover,
        auto_k=auto_k,
    )
    payload = sanitize_for_json(asdict(report))
    drop_none_fields(payload.get("entries") or [])
    return json.dumps(payload, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def calibration_influencer_history(
    primary_key: str,
    pattern_id: str,
) -> str:
    """Per-epoch μ-impact history for a known influencer.

    Returns the chronological list of ``(epoch, calibrated_at, mu_impact,
    delta_norm_impact)`` records previously written for ``primary_key`` in
    ``pattern_id`` by ``find_calibration_influencers``. When the entity has
    no recorded impact yet, returns an empty history together with a
    ``hint`` explaining how to populate the cache.

    Args:
      primary_key: entity identifier.
      pattern_id: anchor pattern whose calibration history to query.

    Returns: JSON-encoded InfluencerHistoryReport with history list, n_epochs,
    elapsed_ms, and an optional populate hint when the cache is empty.

    Raises ValueError on unknown pattern_id.
    """
    from dataclasses import asdict

    _require_navigator()
    nav = _state["navigator"]
    report = nav.calibration_influencer_history(
        primary_key=primary_key,
        pattern_id=pattern_id,
    )
    payload = sanitize_for_json(asdict(report))
    return json.dumps(payload, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_group_influence(
    pattern_id: str,
    groups: list[list[str]],
) -> str:
    """Per-group leave-set-out impact (caller-supplied form).

    For each input group of entity_keys, computes the group's collective
    impact on coordinate system calibration plus reinforcing_factor =
    total_impact_set / Σ total_impact(individuals).

      reinforcing_factor > 1.0 → reinforcing (group together moves μ/σ
        more than sum of individuals — coordinated pull, e.g. duplicates
        or coordinated injection)
      reinforcing_factor < 1.0 → canceling (group members pull in opposite
        directions; aggregate effect is smaller than sum)

    Args:
      pattern_id: anchor pattern (event patterns have no population stats).
      groups: list of lists of entity_keys; each group must have ≥2 distinct
              members and len(group) < N.

    Returns: ``{"results": [GroupInfluenceReport, ...]}`` (input order preserved).

    Raises ValueError on event pattern, N<3, empty groups, group<2 members,
    group≥N, missing entity_key, duplicate entity in group, undefined
    reinforcing factor (Σ_individual=0).
    """
    from dataclasses import asdict

    _require_navigator()
    nav = _state["navigator"]
    reports = nav.find_group_influence(pattern_id=pattern_id, groups=groups)
    return json.dumps({"results": [asdict(r) for r in reports]}, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_lead_lag(
    pattern_a: str,
    pattern_b: str,
    timestamp_from: str | None = None,
    timestamp_to: str | None = None,
    cohort: str = "fixed",
    min_epochs: int = 8,
    max_lag: int | None = None,
    fdr_alpha: float = 0.05,
    fdr_method: str = "storey",
    verbose: bool | None = None,
    primary_key: str | None = None,
) -> str:
    """Cross-pattern temporal lead-lag in population-relative coordinates.

    Headline: cross-correlates the differenced population centroid drift
    series of pattern_a vs pattern_b at lags [-max_lag, +max_lag], reports
    the peak lag and correlation. Positive lag means pattern_a leads
    pattern_b. Per-dim drill-down: top-10 (dim_a, dim_b) pairs by ascending
    BH/Storey-adjusted q-value (full D_A × D_B matrix when verbose=True).
    Per-entity drill-down: pass primary_key to replace population centroid
    by that entity's own delta trajectory.

    Args:
      pattern_a, pattern_b: two distinct anchor patterns. Event patterns
        have no temporal data and raise ValueError.
      timestamp_from, timestamp_to: ISO-8601 window bounds (predicate
        pushdown via Lance).
      cohort: "fixed" (default — entities present at every common epoch
        in both patterns; clean panel signal) or "all" (per-epoch present
        entities; larger but contaminated by compositional turnover).
      min_epochs: hard floor on the timestamp intersection (default 8).
        Raises with explanatory message when patterns have misaligned grids.
      max_lag: lag range; default = (N-1)//4 where N is intersection size.
      fdr_alpha: FDR level for the per-dim D_A × D_B matrix (default 0.05).
      fdr_method: "bh" or "storey" (default — recovers power on rich-signal
        regimes via π₀-adaptive scaling).
      verbose: None follows the session response_format (full -> True).
      When True, full D_A × D_B matrix in per_dim_pairs.
      primary_key: per-entity drill-down mode.

    Returns: JSON LeadLagReport with `lag`, `correlation`, `agreement`,
    `is_significant`, `bartlett_ci_95`, `max_corr_threshold`, `reliability`
    ("high"/"medium"/"low" — N-based), top_dim_pairs, raw centroid + volatility
    series for downstream agent analysis. Sanitised for strict JSON
    (±inf/NaN → null).

    Raises ValueError on: event pattern, pattern_a==pattern_b, disjoint
    entity_lines (patterns track different entity populations — no shared
    cohort is possible), intersection below min_epochs, empty fixed cohort,
    primary_key not present in both patterns over the window.
    """
    from dataclasses import asdict

    _require_navigator()
    nav = _state["navigator"]
    report = nav.find_lead_lag(
        pattern_a=pattern_a,
        pattern_b=pattern_b,
        timestamp_from=timestamp_from,
        timestamp_to=timestamp_to,
        cohort=cohort,
        min_epochs=min_epochs,
        max_lag=max_lag,
        fdr_alpha=fdr_alpha,
        fdr_method=fdr_method,
        verbose=resolve_verbose(verbose),
        entity_key=primary_key,
    )
    payload = sanitize_for_json(asdict(report))
    return json.dumps(payload, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_density_gaps(
    pattern_id: str,
    top_n: int = 10,
    dim_pairs: list[list[str]] | None = None,
    bins: int = 10,
    alpha: float = 0.05,
    r_min: float = 0.1,
    r_max: float = 0.7,
    sample_size: int = 100_000,
) -> str:
    """Detect under-populated joint regions under independence null.

    For each selected dim pair build a uniform-marginal 2D histogram
    (probability integral transform normalises every dim kind) and flag
    bins whose observed count is significantly below the uniform-
    independence expectation. Each flagged bin maps back to a named
    raw-feature range (e.g. ``tx_count in [50, 200] AND amount_std in
    [5012, 11930]``) plus a BH-corrected q-value.

    Parameters:
      pattern_id: anchor pattern to analyse.
      top_n: max number of gap cells to return, sorted by ratio desc.
      dim_pairs: optional explicit pairs by name; otherwise auto-select
                  top-20 most-correlated pairs in [r_min, r_max].
      bins: histogram resolution per axis (4..50).
      alpha: BH significance level.
      r_min, r_max: correlation window for auto pair selection.
      sample_size: max entities to read (random sample). Default 100,000.
        Pass 0 to read all entities.

    Returns: gap cells sorted by ratio desc, each mapping a dim pair to a
    named raw-feature range, the observed vs uniform-independence expected
    count, the ratio, and a BH-corrected q-value; plus the pairs analysed.

    Smart-mode keywords: missing segment, density gap, dark matter,
    under-represented, missing combination.
    """
    _require_navigator()
    nav = _state["navigator"]

    pairs: list[tuple[str, str]] | None = None
    if dim_pairs is not None:
        pairs = [tuple(p) for p in dim_pairs]  # type: ignore[misc]

    result = nav.find_density_gaps(
        pattern_id=pattern_id,
        top_n=top_n,
        dim_pairs=pairs,
        bins=bins,
        alpha=alpha,
        r_min=r_min,
        r_max=r_max,
        sample_size=None if sample_size == 0 else sample_size,
    )
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_motif_by_hops(
    pattern_id: str,
    hops: list[dict[Any, Any]],
    seed_keys: list[str] | None = None,
    top_n: int = 100,
    score: bool = False,
    time_window_hours: float | None = None,
) -> str:
    """Match motifs declaratively via per-hop ``HopPredicate``s.

    Power-user escape hatch from the closed-vocab motif registry
    (``score_motif(motif_type=...)`` / ``find_high_potential_motifs``).
    Each hop is a dict with optional ``amount_min``, ``amount_max``,
    ``time_delta_max_hours``, ``direction`` (``"forward"`` /
    ``"reverse"`` / ``"any"``), ``amount_ratio_to_prev`` (decreasing-
    chain ratio in (0, 1.0]; rejects edge unless
    ``current_amount / prev_hop_amount <= ratio``; must be ``None`` on
    ``hops[0]``), ``edge_dim_predicates``
    (``{"dim_name": [op, value]}``). Walks the edge table looking for
    chains of length ``len(hops)`` (1..8) seeded at ``seed_keys`` (or
    all unique ``from_key``s when ``None``).

    ``time_window_hours`` (optional, default ``None``): global total-
    chain-span cap measured from the first hop's edge timestamp. When
    set, every hop after the first must satisfy
    ``abs(current_edge_ts - first_edge_ts) <= time_window_hours``.
    Independent of per-hop ``time_delta_max_hours``; both apply when
    both are set. Must be strictly positive when not ``None``.

    Supports ``amount_min``/``amount_max``, ``time_delta_max_hours``,
    ``direction``, ``amount_ratio_to_prev``, ``edge_dim_predicates``,
    ``require_anomalous_entity``.

    ``require_anomalous_entity`` (optional bool, default ``False``):
    when ``True`` on hop ``i``, the destination entity (``nodes[i+1]`` of
    the resulting motif) must satisfy ``is_anomaly=True`` in the resolved
    anchor companion pattern. Multiple hops can set this independently
    (constraints AND across hops). Raises when no anchor companion is
    configured. ``top_n`` applies AFTER this filter.

    ``score`` (optional bool, default ``False``): when ``True``, each
    motif is scored as the product of event-aware ``edge_potential``
    (``delta_distance × (1/effective_pair_count) × (1 + event_norm)``)
    across its edges, using the resolved anchor companion's per-entity
    geometry plus the event pattern's per-transaction polygons. Distinct
    transactions between the same accounts produce distinct motif scores
    (no rank collapse on shared node sequences). Each scored motif gains
    ``score``, ``score_breakdown`` (per-edge entries carry ``event_factor``
    among other fields), and ``anchor_pattern_id`` provenance fields
    together; output is sorted descending on score with unscored motifs
    at the tail. Raises when no anchor companion is configured for the
    queried event pattern.

    Returns: matched motifs (up to ``top_n``), each with its node
    sequence and per-edge details; when ``score=True`` each motif also
    carries ``score``, ``score_breakdown``, and ``anchor_pattern_id``
    provenance, sorted descending on score with unscored motifs at the tail.

    Smart-mode keywords: custom motif, hop predicate, edge dim filter
    motif, motif by hops, decreasing chain, structuring chain.
    """
    from dataclasses import asdict  # noqa: F401 — local-import safety

    from hypertopos.model.sphere import HopPredicate

    _require_navigator()
    nav = _state["navigator"]

    parsed_hops: list[HopPredicate] = []
    for hop_dict in hops:
        edge_dim_raw = hop_dict.get("edge_dim_predicates", {})
        edge_dim: dict[str, tuple[str, float]] = {
            dim: (op, float(val))
            for dim, (op, val) in (edge_dim_raw.items() if isinstance(edge_dim_raw, dict) else [])
        }
        parsed_hops.append(
            HopPredicate(
                amount_min=hop_dict.get("amount_min"),
                amount_max=hop_dict.get("amount_max"),
                time_delta_max_hours=hop_dict.get("time_delta_max_hours"),
                amount_ratio_to_prev=hop_dict.get("amount_ratio_to_prev"),
                direction=hop_dict.get("direction", "forward"),
                edge_dim_predicates=edge_dim,
                require_anomalous_entity=bool(
                    hop_dict.get("require_anomalous_entity", False),
                ),
            )
        )

    result = nav.find_motif_by_hops(
        pattern_id=pattern_id,
        hops=parsed_hops,
        seed_keys=seed_keys,
        max_results=top_n,
        score=score,
        time_window_hours=time_window_hours,
    )
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_similar_entities(
    primary_key: str,
    pattern_id: str,
    top_n: int = 5,
    filter_expr: str | None = None,
    missing_edge_to: str | None = None,
    dim_mask: list[str] | None = None,
    metric: str = "L2",
) -> str:
    """Which accounts behave most like primary_key? The top_n entities geometrically most similar to it.

    filter_expr: Lance SQL predicate (e.g. "is_anomaly = true", "score_rank_pct > 95").
    missing_edge_to: keep only similar entities with NO edge to this line.
    dim_mask: compute distance only on named dimensions (e.g. ["amount_out_std", "sum_in"]).
    metric: "L2" (Euclidean, default) or "cosine" (shape similarity ignoring magnitude).
    Returns: reference entity metadata + similar entities with distance, calibration. Hard cap 50.
    """  # noqa: E501
    _require_navigator()
    if missing_edge_to:
        sphere = _state["sphere"]._sphere
        pattern = sphere.patterns[pattern_id]
        if pattern.pattern_type == "event":
            raise RuntimeError(
                "missing_edge_to is not supported for event patterns — "
                "use missing_edge_to at the aggregate level instead"
            )
        if missing_edge_to not in sphere.lines:
            raise RuntimeError(
                f"Unknown line '{missing_edge_to}' in missing_edge_to. "
                f"Available: {sorted(sphere.lines)}"
            )
    if top_n > _MAX_DRIFT_SIMILAR_TOP_N:
        top_n = _MAX_DRIFT_SIMILAR_TOP_N
    navigator = _state["navigator"]

    # Vectorized similarity search via navigator
    similar_pairs = navigator.find_similar_entities(
        primary_key,
        pattern_id,
        top_n=top_n,
        filter_expr=filter_expr,
        missing_edge_to=missing_edge_to,
        dim_mask=dim_mask,
        metric=metric,
        with_neighbor_anomaly=True,
    )

    # Reference metadata from stored geometry (not recomputed — correct for continuous mode)
    ref_meta = navigator.get_entity_geometry_meta(primary_key, pattern_id)

    # Enrich with entity properties
    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    entity_line_id = resolve_entity_line_id(sphere, pattern_id)
    if entity_line_id:
        needed_keys = {primary_key} | {bk for bk, _ in similar_pairs}
        lookups = build_batch_lookups(reader, sphere, {entity_line_id: needed_keys})
    else:
        lookups = {}
    entity_lookup = lookups.get(entity_line_id, {}) if entity_line_id else {}

    def _props(key: str) -> dict[str, Any]:
        p = entity_lookup.get(key, {})
        return {k: v for k, v in p.items() if v is not None} if p else {}

    anomaly_map = getattr(similar_pairs, "is_anomaly_map", None) or {}
    similar_list = [
        {
            "primary_key": bk,
            **({} if not _props(bk) else {"properties": _props(bk)}),
            "distance": round(float(dist), 4),
            **({"is_anomaly": bool(anomaly_map[bk])} if bk in anomaly_map else {}),
        }
        for bk, dist in similar_pairs
    ]
    similar_properties = tabulate_properties(similar_list, "primary_key")
    pct = ref_meta["score_rank_pct"]
    result: dict[str, Any] = {
        "reference": {
            "primary_key": primary_key,
            **({} if not _props(primary_key) else {"properties": _props(primary_key)}),
            "delta_norm": round(float(ref_meta["delta_norm"]), 4),
            "score_rank_pct": round(float(pct), 2) if pct is not None else None,
            "is_anomaly": ref_meta["is_anomaly"],
        },
        "similar": similar_list,
    }
    _attach_properties(result, similar_properties)
    if similar_list:
        neighbor_anomaly_count = sum(1 for entry in similar_list if entry.get("is_anomaly") is True)
        result["neighbor_anomaly_count"] = neighbor_anomaly_count
        result["neighbor_anomaly_rate"] = round(
            neighbor_anomaly_count / len(similar_list),
            4,
        )
    if missing_edge_to and len(similar_list) < top_n:
        result["partial_results_warning"] = (
            f"Only {len(similar_list)} of {top_n} requested — "
            f"missing_edge_to='{missing_edge_to}' filtered most candidates."
        )
    if missing_edge_to:
        result["missing_edge_to"] = missing_edge_to
        result["missing_edge_to_note"] = "Filters by geometric edges, not property values."
    if not similar_list and filter_expr:
        note = f"No entities matching filter_expr='{filter_expr}' found near this entity. "
        if not ref_meta["is_anomaly"] and "is_anomaly" in filter_expr.lower():
            note += (
                f"Reference entity is not anomalous (score_rank_pct={pct:.1f}) "
                "— anomalous entities form a separate geometric cluster. "
            )
        note += "Try a broader filter or call find_anomalies() for global anomaly discovery."
        result["filter_note"] = note
    if getattr(similar_pairs, "degenerate_warning", None):
        result["degenerate_warning"] = similar_pairs.degenerate_warning
        result["population_diversity_note"] = (
            "Many entities share an identical delta vector — this pattern may lack sufficient "
            "structural diversity for ANN search to be meaningful."
        )
    attach_calibration(result, pattern_id)
    return json.dumps(result, indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def search_entities_hybrid(
    primary_key: str,
    pattern_id: str,
    query: str,
    alpha: float = 0.7,
    top_n: int = 10,
    filter_expr: str | None = None,
) -> str:
    """Hybrid search fusing ANN vector similarity with BM25 text relevance.

    primary_key: the entity key to use as vector reference (e.g. "100428738").
      Must be an actual entity key from walk_line or search_entities — NOT a
      line name or pattern ID.
    alpha: weight of vector score (0.0=pure text, 1.0=pure vector, default 0.7).
    query: BM25 text query across all string attributes. Requires INVERTED index.
    filter_expr: optional Lance SQL predicate (e.g. "is_anomaly = true").
    Returns: ranked results with vector_score, text_score, final_score per entity;
    their properties in one table properties = {columns: [primary_key, ...], rows}.
    """
    _require_navigator()
    navigator = _state["navigator"]

    alpha = max(0.0, min(1.0, alpha))

    sphere = _state["sphere"]._sphere
    # Anchor line for FTS (and properties enrichment); event line as fallback for FTS only.
    anchor_line_id = resolve_entity_line_id(sphere, pattern_id)
    fts_line_id = anchor_line_id or sphere.event_line(pattern_id)
    if fts_line_id is None:
        raise RuntimeError(f"Cannot resolve line for pattern {pattern_id!r}")

    try:
        _hybrid = navigator.search_hybrid(
            primary_key,
            pattern_id,
            fts_line_id,
            query,
            alpha=alpha,
            top_n=top_n,
            filter_expr=filter_expr,
        )
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    raw_results = _hybrid["results"]
    _ann_active = _hybrid["ann_active"]
    _fts_candidates = _hybrid["fts_candidates"]

    reader = _state["session"]._reader
    # Only enrich with properties for anchor lines — event lines can be 1M+ rows.
    prop_line_id = anchor_line_id
    if raw_results and prop_line_id:
        needed_keys = {r["primary_key"] for r in raw_results}
        lookups = build_batch_lookups(reader, sphere, {prop_line_id: needed_keys})
        entity_props = lookups.get(prop_line_id, {})
    else:
        entity_props = {}

    def _props(key: str) -> dict[str, Any]:
        p = entity_props.get(key, {})
        return {k: v for k, v in p.items() if v is not None} if p else {}

    results: list[dict[str, Any]] = [
        {
            "primary_key": r["primary_key"],
            **({} if not _props(r["primary_key"]) else {"properties": _props(r["primary_key"])}),
            "vector_score": r["vector_score"],
            "text_score": r["text_score"],
            "final_score": r["final_score"],
        }
        for r in raw_results
    ]

    output: dict[str, Any] = {
        "primary_key": primary_key,
        "pattern_id": pattern_id,
        "query": query,
        "alpha": alpha,
        "returned": len(results),
        "fts_candidates": _fts_candidates,
        "results": results,
    }
    _attach_properties(output, tabulate_properties(results, "primary_key"))

    if results and not _ann_active:
        output["degradation_warning"] = (
            "ANN vector index returned no candidates — vector component is "
            "non-functional. Scores reflect BM25 text ranking only "
            f"(formula: {1 - alpha:.1f} * text_score). Check that the "
            "Lance IVF_FLAT index was built for this pattern "
            "(GDSWriter.build_index_if_needed)."
        )

    return json.dumps(output, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_common_relations(key_a: str, key_b: str, pattern_id: str) -> str:
    """Find shared alive edges between two entities in a pattern.

    Returns: common_relations (shared entity edges: line_id + point_key + that
    entity's properties), common_dim_lines (dimensions shared in continuous mode,
    by dimension name; they carry no entity key), common_count (both together),
    edge counts, interpretation, and both entities' properties in one table
    properties = {columns, rows}.
    """
    _require_navigator()
    nav = _state["navigator"]
    rel = nav.find_common_relations(key_a, key_b, pattern_id)
    common = rel["common"]

    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    entity_line_id = resolve_entity_line_id(sphere, pattern_id)
    keys_by_line: dict[str, set[str]] = {}
    if entity_line_id:
        keys_by_line[entity_line_id] = {key_a, key_b}
    for line_id, point_key in common:
        if point_key:  # skip continuous-mode edges (point_key == "")
            keys_by_line.setdefault(line_id, set()).add(point_key)
    lookups = build_batch_lookups(reader, sphere, keys_by_line)
    entity_lookup = lookups.get(entity_line_id, {}) if entity_line_id else {}

    enriched_common = []
    for line_id, point_key in sorted(common):
        if not point_key:
            continue
        entry: dict[str, Any] = {"line_id": line_id, "point_key": point_key}
        edge_props = lookups.get(line_id, {}).get(point_key, {})
        for k, v in edge_props.items():
            if v is not None:
                entry[k] = v
        enriched_common.append(entry)

    # Dim lines carry no entity key; name each by its dimension, as dim_labels do.
    names = dim_line_names(sphere.patterns[pattern_id])
    continuous_lines = {
        names.get(line_id, line_id) for line_id, point_key in common if point_key == ""
    }
    if len(common) == 0:
        interpretation = "no shared relations"
    elif len(continuous_lines) == len(common):
        interpretation = (
            f"share {len(common)} relation type(s) in continuous mode — "
            "no specific entity keys stored; cannot jump_polygon through these edges"
        )
    elif len(continuous_lines) > 0:
        unjumpable = ", ".join(sorted(continuous_lines))
        interpretation = (
            f"share {len(common)} relation(s); {len(continuous_lines)} in continuous mode "
            f"(unjumpable via jump_polygon): {unjumpable}"
        )
    else:
        interpretation = f"share {len(common)} relation(s)"

    result: dict[str, Any] = {
        "key_a": key_a,
        "key_b": key_b,
        "pattern_id": pattern_id,
        "common_count": len(common),
        "common_relations": enriched_common,
        **({"common_dim_lines": sorted(continuous_lines)} if continuous_lines else {}),
        "edges_a": rel["edges_a"],
        "edges_b": rel["edges_b"],
        "interpretation": interpretation,
    }
    _attach_properties(result, _pair_properties(entity_lookup, key_a, key_b))
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_counterparties(
    primary_key: str,
    line_id: str,
    from_col: str,
    to_col: str,
    pattern_id: str | None = None,
    top_n: int = 20,
    use_edge_table: bool = True,
    timestamp_cutoff: float | None = None,
) -> str:
    """Other accounts in the same scheme as primary_key: who it sends to and receives from, with optional anomaly status.

    One hop over an event line's from/to columns. For the entities a polygon links
    to through its relation edges (binary FK patterns), use get_polygon or jump_polygon.
    from_col/to_col: columns with source/destination entity keys in the event line.
    When pattern_id is given and edge table exists, uses fast BTREE lookup with
    amount_sum/amount_max per counterparty. Set use_edge_table=False to force points scan.
    timestamp_cutoff (Unix seconds): edge-table fast path only (as-of reconstruction);
    the points-scan fallback raises when it is set.
    Returns: outgoing, incoming (top_n each) with tx_count and optional anomaly status.
    Sorted by tx_count desc; ties by amount_sum desc (edge table), then key asc.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]

    result = nav.find_counterparties(
        primary_key,
        line_id,
        from_col,
        to_col,
        pattern_id=pattern_id,
        top_n=top_n,
        use_edge_table=use_edge_table,
        timestamp_cutoff=timestamp_cutoff,
    )

    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def entity_flow(
    primary_key: str,
    pattern_id: str,
    top_n: int = 20,
    timestamp_cutoff: float | None = None,
) -> str:
    """Where does primary_key's money go and come from? Net flow per counterparty via the edge table.

    Computes outgoing/incoming totals and per-counterparty net flow.
    Requires event pattern with edge table.
    timestamp_cutoff (Unix seconds): only edges with timestamp <= cutoff
    are considered. Use for as-of flow reconstruction.
    Returns: outgoing_total, incoming_total, net_flow, flow_direction, counterparties sorted by |net_flow|.
    This is flow, not shape: for the scheme's typology call score_motif; for its other members find_counterparties or extract_chains.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.entity_flow(
        primary_key,
        pattern_id,
        top_n=top_n,
        timestamp_cutoff=timestamp_cutoff,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def contagion_score(
    primary_key: str,
    pattern_id: str,
    timestamp_cutoff: float | None = None,
) -> str:
    """How many of primary_key's counterparties are anomalous? Contagion score.

    Requires event pattern with edge table. Score = anomalous/total counterparties (0.0–1.0).
    timestamp_cutoff (Unix seconds): only edges with timestamp <= cutoff are considered.
    Used for as-of graph reconstruction — reproduces contagion state at a prior point in time.
    Returns: score, total_counterparties, anomalous_counterparties, interpretation.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.contagion_score(
        primary_key,
        pattern_id,
        timestamp_cutoff=timestamp_cutoff,
    )
    # Counterparties are judged by the anchor pattern's stored flag.
    attach_calibration(result, nav._resolve_anchor_pattern_for_scoring(pattern_id) or pattern_id)
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def contagion_score_batch(
    primary_keys: list[str],
    pattern_id: str,
    max_keys: int = 200,
    timestamp_cutoff: float | None = None,
) -> str:
    """How many anomalous counterparties do each of primary_keys have? Contagion score for many entities in one call.

    timestamp_cutoff (Unix seconds): forwarded to each per-entity contagion_score.
    Returns per-entity scores plus summary (mean, max, high_contagion_count).
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.contagion_score_batch(
        primary_keys,
        pattern_id,
        max_keys=max_keys,
        timestamp_cutoff=timestamp_cutoff,
    )
    slim_polygons(result.get("results") or [], pattern_id)
    attach_calibration(result, nav._resolve_anchor_pattern_for_scoring(pattern_id) or pattern_id)
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def degree_velocity(
    primary_key: str,
    pattern_id: str,
    n_buckets: int = 4,
    timestamp_cutoff: float | None = None,
) -> str:
    """Is primary_key gaining or losing counterparties over time? Degree velocity per time bucket.

    Buckets edges by timestamp, counts unique counterparties per bucket.
    Velocity = last_bucket_degree / first_bucket_degree.
    Requires event pattern with edge table.
    timestamp_cutoff (Unix seconds): only edges with timestamp <= cutoff are considered;
    the last bucket endpoint is naturally <= cutoff.
    Returns: buckets with out/in degree, velocity_out, velocity_in, interpretation.
    This is flow, not shape: for the scheme's typology call score_motif; for its other members find_counterparties or extract_chains.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.degree_velocity(
        primary_key,
        pattern_id,
        n_buckets=n_buckets,
        timestamp_cutoff=timestamp_cutoff,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def investigation_coverage(
    primary_key: str,
    pattern_id: str,
    explored_keys: list[str] | None = None,
) -> str:
    """How much of primary_key's neighbourhood is still unexplored? Coverage and the anomalous counterparties left.

    Pass explored_keys (list of entity PKs already investigated) to see coverage
    and which unexplored counterparties are anomalous. Helps agents decide where to look next.
    Requires event pattern with edge table.

    Returns: coverage fraction of the entity's edge neighborhood explored,
    counts of explored vs unexplored counterparties, and the unexplored
    counterparties that are anomalous (next-step candidates).
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    explored_set = set(explored_keys) if explored_keys else set()
    result = nav.investigation_coverage(primary_key, pattern_id, explored_set)
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def propagate_influence(
    seed_keys: list[str],
    pattern_id: str,
    max_depth: int = 3,
    decay: float = 0.7,
    min_threshold: float = 0.001,
    timestamp_cutoff: float | None = None,
) -> str:
    """Which accounts near known bad actors are at risk? BFS influence propagation from seed_keys with geometric decay.

    At each hop: influence = parent_score * decay * geometric_coherence.
    Use to trace anomaly spread or identify at-risk entities near known bad actors.
    Requires event pattern with edge table.
    timestamp_cutoff (Unix seconds): BFS only follows edges with timestamp <= cutoff.
    Used to reconstruct what influence propagation would have surfaced on a prior date.
    Returns: affected_entities sorted by influence_score, summary with counts.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.propagate_influence(
        seed_keys,
        pattern_id,
        max_depth=max_depth,
        decay=decay,
        min_threshold=min_threshold,
        timestamp_cutoff=timestamp_cutoff,
    )
    # Cap output to top 100
    if len(result["affected_entities"]) > 100:
        result["affected_entities"] = result["affected_entities"][:100]
        result["summary"]["truncated_to"] = 100
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def cluster_bridges(
    pattern_id: str,
    n_clusters: int = 5,
    top_n_bridges: int = 10,
    sample_size: int | None = None,
) -> str:
    """Find entities bridging geometric clusters via edge table.

    Runs π8 clustering then cross-references with edge table to identify entities
    connecting different clusters. Useful for finding structural intermediaries.
    Requires event pattern with edge table.
    sample_size: cap k-means input. Set to 50000 for faster results on large populations.
    Default None = full population (accurate but slower on 500K+ entities).
    Returns: clusters with anomaly rates, bridges with entity details, summary.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.cluster_bridges(
        pattern_id,
        n_clusters=n_clusters,
        top_n_bridges=top_n_bridges,
        sample_size=sample_size,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def anomalous_edges(
    from_key: str,
    to_key: str,
    pattern_id: str,
    top_n: int = 10,
) -> str:
    """Which transactions between from_key and to_key are anomalous? Edges enriched with event-level anomaly scores.

    Unlike path/chain tools which score entities (anchor geometry), this scores
    individual transactions (event geometry). Use to inspect which specific
    transactions between two entities are anomalous.
    Requires event pattern with edge table.
    Returns: edges sorted by delta_norm desc, summary with anomalous count.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.anomalous_edges(from_key, to_key, pattern_id, top_n=top_n)
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_witness_cohort(
    primary_key: str,
    pattern_id: str,
    top_n: int = 10,
    candidate_pool: int = 100,
    min_witness_overlap: float = 0.0,
    min_score: float = 0.0,
    weight_delta: float = 0.40,
    weight_witness: float = 0.30,
    weight_trajectory: float = 0.20,
    weight_anomaly: float = 0.10,
    use_trajectory: bool | None = None,
    bidirectional_check: bool = True,
    edge_pattern_id: str | None = None,
) -> str:
    """Which other accounts look like primary_key's anomaly (cohort expansion)? Ranks entities sharing its witness signature.

    Investigative peer ranking of existing peers — NOT a forecast of future edges.

    Combines four signals into a composite score in [0, 1]:
    - delta similarity: exp(-distance / theta_norm), absolute and pool-independent
    - witness overlap: Jaccard on witness dimension labels
    - trajectory alignment: cosine on trajectory vectors (optional, [0, 1])
    - anomaly bonus: graded by score_rank_pct / 100

    Excludes entities already connected via the resolved event pattern's edge
    table — this is the function's main contribution over plain ANN, removing
    legitimate counterparties so the cohort is denser in unknown peers.
    Auto-resolves the edge pattern from the anchor's entity line; pass
    edge_pattern_id explicitly to override when multiple event patterns match.

    Requires anchor pattern + at least one event pattern with edge table
    covering its entity line. Returns members sorted by score desc, with
    explanation per member and weights_used summary for reproducibility.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    from hypertopos.navigation.navigator import (
        WitnessCohortConfig,
        WitnessCohortWeights,
    )

    config = WitnessCohortConfig(
        candidate_pool=candidate_pool,
        min_witness_overlap=min_witness_overlap,
        min_score=min_score,
        weights=WitnessCohortWeights(
            delta=weight_delta,
            witness=weight_witness,
            trajectory=weight_trajectory,
            anomaly=weight_anomaly,
        ),
        use_trajectory=use_trajectory,
        bidirectional_check=bidirectional_check,
    )
    result = nav.find_witness_cohort(
        primary_key,
        pattern_id,
        top_n=top_n,
        config=config,
        edge_pattern_id=edge_pattern_id,
    )
    import dataclasses

    return json.dumps(dataclasses.asdict(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_chains_for_entity(
    primary_key: str,
    pattern_id: str,
    top_n: int = 20,
) -> str:
    """Which built chains run through primary_key? Reverse lookup on a chain pattern (its line needs a chain_keys column).

    Returns: up to top_n chains (chain_id of the chain line) with is_anomaly, delta_norm, score_rank_pct.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.find_chains_for_entity(
        primary_key,
        pattern_id,
        top_n=top_n,
    )
    attach_calibration(result, pattern_id)
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_chains_with_coherent_anomaly(
    pattern_id: str,
    anchor_pattern_id: str,
    min_hops: int = 3,
    top_n: int = 100,
) -> str:
    """Find chains with coherent anomaly cascades.

    A chain matches when >=min_hops consecutive entity-anchor positions
    are individually anomalous AND share the same dominant delta dim.

    Surfaces the coherent anomaly cascade signal (e.g. AML structuring chains
    routed through accounts that all show high pass-through ratio or
    fan-asymmetry). Distinct from find_anomalies(<chain_pattern>), which
    scores chains on chain-level features — this primitive scores chain
    composition, not chain shape.

    Args:
        pattern_id: chain anchor pattern id (built from chain_lines: block).
        anchor_pattern_id: entity anchor pattern whose primary_keys match
            the chain hops (e.g. account_pattern when chains hop through
            accounts).
        min_hops: strict consecutive run length in entities (not edges):
      min_hops=3 means three consecutive anomalous entities, i.e. two hops; must be >= 2.
        top_n: cap on returned runs; sorted by (run_length DESC,
            max_delta_norm DESC).

    Returns: chains list with chain_id, run_start_idx, run_length, top_dim,
    run_keys, max_delta_norm; plus diagnostics (n_chains_total,
    n_anomaly_entities, elapsed_ms).
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.find_chains_with_coherent_anomaly(
        pattern_id,
        anchor_pattern_id=anchor_pattern_id,
        min_hops=min_hops,
        max_results=top_n,
    )
    # Strip the internal-consumer set field; not JSON-serialisable cleanly
    # and downstream MCP callers consume the per-chain entries in chains[].
    result["diagnostics"].pop("all_coherent_chain_ids", None)
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def anomaly_propagation_in_chain(
    chain_id: str,
    pattern_id: str,
    anchor_pattern_id: str,
) -> str:
    """Per-hop anomaly progression for a single chain.

    Inspector primitive complementary to find_chains_with_coherent_anomaly:
    the latter sweeps the population of chains; this primitive takes one
    chain_id and returns its hop-by-hop anomaly trace — for each entity in
    the chain's keys sequence, returns is_anomaly + delta_norm + top
    dominant dim + score_rank_pct. Use after a population sweep to
    drill into a specific flagged chain.

    Args:
        chain_id: primary_key of the chain in the chain anchor pattern.
        pattern_id: chain anchor pattern id (built from chain_lines: block).
        anchor_pattern_id: entity anchor pattern whose primary_keys match
            the chain hops (e.g. account_pattern when chains hop through
            accounts).

    Returns: hops[] (per-hop progression with hop_idx, primary_key,
    is_anomaly, delta_norm, top_dim, score_rank_pct), plus summary
    (n_hops, n_anomalous, max_run_length_same_top_dim, dominant_top_dim).
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.anomaly_propagation_in_chain(
        chain_id,
        pattern_id,
        anchor_pattern_id=anchor_pattern_id,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def classify_chain_typology(
    chain_id: str,
    pattern_id: str,
    anchor_pattern_id: str,
) -> str:
    """Five-dimensional typology classification for a single chain.

    Wraps anomaly_propagation_in_chain and labels the chain along five
    operational axes: shape (rising/falling/peak), peak_position,
    position_in_chain (leading/transit/terminal/full-chain),
    extension_signals (forward/backward — whether neighbouring hops are
    in elevated rank bands), and dominant_top_dim across all anomalous
    hops. Use to get a per-chain operational tag instead of computing
    from raw hops.

    Returns: chain_id plus the five typology axes (shape, peak_position,
    position_in_chain, extension_signals, dominant_top_dim) and the
    underlying per-hop progression summary.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.classify_chain_typology(
        chain_id,
        pattern_id,
        anchor_pattern_id=anchor_pattern_id,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def chain_witness_intersection(
    chain_id: str,
    chain_pattern: str,
    member_pattern: str,
    min_jaccard: float = 0.5,
    top_k_witness: int = 5,
) -> str:
    """Intersect top witness dimensions across a chain's members.

    Pure composition over explain_anomaly: resolves a chain anchor's
    member keys via chain_keys, calls explain_anomaly per unique member
    on member_pattern, then computes intersection / union / mean
    pairwise Jaccard of their top-k witness dimension labels. Members
    sharing >= min_jaccard witness sets imply a coordinated anomaly
    mechanism — a single geometric diagnosis for the structural object.

    Args:
        chain_id: chain anchor primary key.
        chain_pattern: anchor pattern id whose points carry chain_keys.
        member_pattern: pattern id whose explain_anomaly is called per
            member (typically the entity anchor whose primary_keys match
            the chain hops).
        min_jaccard: threshold for coordinated=True. Default 0.5.
        top_k_witness: per-member top-k witness dims to intersect.
            Default 5.

    Returns: chain_id, chain_pattern, member_pattern, n_members,
    n_members_explained, n_members_skipped, intersected_witness_dims
    (alphabetical), union_witness_dims (alphabetical),
    mean_pairwise_witness_jaccard (None when every pair has empty union),
    coordinated (bool), interpretation (str), per_member_top_dims
    (sorted by primary_key).
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.chain_witness_intersection(
            chain_id,
            chain_pattern=chain_pattern,
            member_pattern=member_pattern,
            min_jaccard=min_jaccard,
            top_k_witness=top_k_witness,
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps({"error": str(exc), "chain_id": chain_id})
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def chain_drift_trajectory(
    chain_id: str,
    chain_pattern: str,
    member_pattern: str,
    n_windows: int = 4,
) -> str:
    """Per-position member delta_norm trajectory over n_windows time slices.

    For each unique member of chain_id (resolved via chain_keys on the
    chain_pattern's points table), reads the member's temporal history
    via build_solid on member_pattern, stride-samples the slices into
    n_windows contiguous buckets (tail remainder dropped), computes
    each window's mean delta_norm, fits a least-squares slope, and
    labels per-member regime as normalizing / deteriorating / neutral
    using 0.05 * member_pattern.theta_norm as the cutoff. Regime
    vocabulary matches attract_drift's drift_direction. Sign
    convention: positive slope means delta_norm grows over time
    (drifting AWAY from null = deteriorating).

    Members with insufficient slices (< n_windows) are soft-skipped
    into n_members_short_history, members whose build_solid raises
    are counted as n_members_skipped. Both surface as gaps in the
    per_position_trajectory ordering (positions preserve original
    deduped chain index).

    Args:
        chain_id: chain anchor primary key.
        chain_pattern: anchor pattern id whose points carry chain_keys.
        member_pattern: pattern id whose temporal history is consumed
            per member.
        n_windows: number of time slices per member. Default 4. Must
            be >= 2.

    Returns: chain_id, chain_pattern, member_pattern, n_members,
    n_members_with_history, n_members_skipped, n_members_short_history,
    n_windows, per_position_trajectory (list of {position, member_key,
    delta_norms_over_time, slope, regime}), chain_level_regime
    (neutral / normalizing / deteriorating / mixed), chain_drift_score
    (None when no finite signal).
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.chain_drift_trajectory(
            chain_id,
            chain_pattern=chain_pattern,
            member_pattern=member_pattern,
            n_windows=n_windows,
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps({"error": str(exc), "chain_id": chain_id})
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def chain_investigation_summary(
    chain_pattern_id: str,
    anchor_pattern_id: str,
    min_hops: int = 2,
    max_runs: int = 10000,
) -> str:
    """Pre-investigation triage summary for a chain pattern.

    Returns a population-level diagnostic that lets the agent decide whether
    to commit budget to the chain-coherent investigative loop on this sphere
    before drilling into individual chains. Aggregates one
    find_chains_with_coherent_anomaly sweep + a chain-pattern geometry scan
    — the cost is what triage would pay anyway as the first step.

    Use as the FIRST call when entering a sphere with chain anchor patterns:
    - low coherent_run_rate (<0.5%) and low jaccard with shape anomalies →
      not worth deep R9 loop, fall back to find_anomalies(chain_pattern)
    - high coherent_run_rate (>5%) → expect productive R9 loop
    - low jaccard between coherent and shape anomalies → the two surfaces
      catch different signal; triangulate
    - recommended_min_hops > min_hops → the chain population has long
      anomalous runs; raising the threshold focuses on the strongest cases

    Args:
        chain_pattern_id: chain anchor pattern id (built from chain_lines:).
        anchor_pattern_id: entity anchor pattern whose primary_keys match
            the chain hops (e.g. account_pattern when chains hop accounts).
        min_hops: minimum coherent-run length (>= 2). Default 2 = widest
            net for triage; raise to focus narrative.
        max_runs: cap on coherent runs read for top-dim aggregation.

    Returns: chain_pattern_id, anchor_pattern_id, n_chains_total,
    n_chains_with_coherent_anomaly_run (distinct chains), n_coherent_runs (runs can
    outnumber chains), coherent_run_rate,
    n_chains_with_shape_anomaly, shape_anomaly_rate,
    cross_pattern_overlap (n_both, n_coherent_only, n_shape_only, jaccard),
    top_dims_in_coherent_runs (top 10 by run count),
    run_length_distribution (min, p50, p75, p90, max, mean),
    recommended_min_hops, elapsed_ms.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.chain_investigation_summary(
        chain_pattern_id,
        anchor_pattern_id=anchor_pattern_id,
        min_hops=min_hops,
        max_runs=max_runs,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def investigate_chain(
    chain_id: str,
    pattern_id: str,
    anchor_pattern_id: str,
    extension_top_n: int = 20,
) -> str:
    """One-shot orchestrator for the full R9 investigative loop on a single chain.

    Runs trace -> typology -> shape-anomaly -> forward extension -> backward extension
    server-side and returns the aggregated investigation report with a SAR-ready
    summary. Each per-step output is wrapped in `{ok, data}` or `{ok=False, error}`
    so a partial failure does not abort the whole report.

    Summary derives an `investigation_strength` (`strong` / `moderate` / `weak`) from
    four 0/1 chain-composition signals: coherent run length >= 3, typology position
    not "no-run", forward extension surfaces an anomalous candidate, backward
    extension surfaces an anomalous candidate. `recommended_action`: `escalate to SAR`
    (strong, score >= 3), `continue investigation` (moderate, score 2),
    `false-positive candidate` (weak, score 0-1); `inconclusive` (with
    `failed_steps`) when scored steps failed and their missing points could
    change the bucket. `chain_shape_anomaly` is
    intentionally NOT in the score — R9's value proposition is catching what
    `find_anomalies(<chain_pattern>)` misses, so composition-anomalous-but-
    shape-normal is the textbook R9 sweet spot. The shape block stays in the
    report as evidence and surfaces in the rationale when it agrees, but does
    not drive the verdict. `rationale` concatenates the firing signals as a
    single paragraph for paste into investigator notes.

    Use as the SECOND call after `chain_investigation_summary` triage points you at
    a specific chain — saves the round-trip cost of running the four R9 primitives
    sequentially. The granular tools remain available when per-step control is needed.

    Args:
        chain_id: primary_key of the chain in the chain anchor pattern.
        pattern_id: chain anchor pattern id (built from chain_lines:).
        anchor_pattern_id: entity anchor pattern (e.g. account_pattern).
        extension_top_n: cap on each extension's candidate list (default 20).

    Returns: chain_id, pattern_id, anchor_pattern_id, trace, typology,
    shape_anomaly, extension_forward, extension_backward, summary
    (investigation_strength, recommended_action, score, rationale, failed_steps
    when scored steps failed), elapsed_ms.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.investigate_chain(
        chain_id,
        pattern_id,
        anchor_pattern_id=anchor_pattern_id,
        extension_max_results=extension_top_n,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def generate_sar_rationale(
    chain_id: str,
    pattern_id: str,
    anchor_pattern_id: str,
    evidence: dict[Any, Any] | None = None,
    regulatory_template: str = "FinCEN SAR",
) -> str:
    """Compose a SAR-ready narrative from R9 evidence on a single chain.

    Template-based composition (no LLM call) over the structured per-step
    output of `investigate_chain`. Saves the manual narrative-drafting step
    investigators today perform after the R9 loop completes — produces a
    3-5 paragraph draft that the investigator edits and signs off, instead
    of starting from a blank page.

    Use as the LAST call in the R9 loop, after `investigate_chain` has
    aggregated the evidence. When `evidence` is null, runs the R9 loop
    server-side first; when supplied, the dict must match the
    `investigate_chain` return shape (cheaper for repeated narratives on
    the same chain — pass the prior call's return verbatim).

    Honesty discipline: language is "evidence indicates" / "the per-hop
    trace shows" — never "confirms". The narrative is a starting point
    for the investigator's draft, not a final verdict.

    Args:
        chain_id: primary_key of the chain in the chain anchor pattern.
        pattern_id: chain anchor pattern id.
        anchor_pattern_id: entity anchor pattern.
        evidence: optional `investigate_chain` return dict. When null,
            the tool runs the R9 loop server-side first.
        regulatory_template: free-form string echoed in the response as
            `regulatory_template_hint`. Default `"FinCEN SAR"`. Use to
            tag the narrative for downstream filing systems
            (`"EU AMLR Annex II"`, internal template names, etc.). Does
            not change the narrative content today — passthrough hint.

    Returns: chain_id, pattern_id, anchor_pattern_id, sar_narrative
    (3-5 paragraph string, paragraph-separated), evidence_anchors
    (structured pointers per narrative claim — null fields when the
    corresponding R9 surface failed), regulatory_template_hint,
    confidence (`high` / `moderate` / `low`), elapsed_ms.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.generate_sar_rationale(
        chain_id,
        pattern_id,
        anchor_pattern_id=anchor_pattern_id,
        evidence=evidence,
        regulatory_template=regulatory_template,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def extend_chain(
    chain_id: str,
    pattern_id: str,
    anchor_pattern_id: str,
    direction: str = "forward",
    top_n: int = 20,
) -> str:
    """Suggest extension entities at the boundary of a chain's anomalous run.

    direction='forward': at the run's end, find entities that follow the
    boundary entity in OTHER chains in the same chain pattern, ranked by
    their own anchor anomaly status. Candidates for extending the
    investigation forward into the laundering ring.

    direction='backward': same logic at the run's start, returning entities
    that PRECEDE the boundary entity in other chains. The chain's own
    next / previous hop is never a candidate (it is already in the trace).

    Returns: boundary_key, boundary_position, candidates[] (entity_key,
    is_anomaly, delta_norm, score_rank_pct, n_source_chains,
    source_chain_ids), summary (n_candidates, n_anomalous_candidates,
    n_unique_keys).
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.extend_chain(
        chain_id,
        pattern_id,
        anchor_pattern_id=anchor_pattern_id,
        direction=direction,
        max_results=top_n,
    )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_geometric_path(
    from_key: str,
    to_key: str,
    pattern_id: str,
    max_depth: int = 5,
    beam_width: int = 50,
    scoring: str = "geometric",
) -> str:
    """How is from_key connected to to_key? Paths between them, scored by geometric coherence.

    Bidirectional BFS (up to max_depth hops) on the edge table, then paths scored by delta-vector coherence; beam_width controls how many top-scored paths are kept.
    scoring: geometric (witness overlap + delta alignment + anomaly preservation); amount (geometric x log(transaction amount)); anomaly (prefer paths through anomalous entities); shortest (plain BFS).
    Requires an event pattern with an edge table.
    Returns: `paths` (top 20 by score: entity-key sequence and coherence score), `summary` (counts, `paths_truncated_to` when capped), `warning` when more than 20 paths were found.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.find_geometric_path(
        from_key,
        to_key,
        pattern_id,
        max_depth=max_depth,
        beam_width=beam_width,
        scoring=scoring,
    )
    # Cap output: return top 20 paths to avoid token explosion
    total = len(result.get("paths", []))
    if total > 20:
        result["paths"] = result["paths"][:20]
        result["summary"]["paths_truncated_to"] = 20
        result["warning"] = (
            f"Found {total} paths, showing top 20 by score. "
            "Use smaller beam_width or max_depth to reduce results."
        )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def edge_stats(
    pattern_id: str,
) -> str:
    """How dense is pattern_id's transaction graph? Edge table statistics.

    Returns: row_count, unique_from, unique_to, timestamp_range,
    amount_range, avg_degree. Useful for understanding graph density
    before running path finding or chain discovery.

    Returns null if pattern has no edge table.
    """
    _require_navigator()
    nav = _state["navigator"]
    stats = nav._storage.edge_table_stats(pattern_id)
    if stats is None:
        return json.dumps(
            {
                "pattern_id": pattern_id,
                "has_edge_table": False,
                "hint": (
                    "This pattern has no edge table. Rebuild the sphere with edge table support."
                ),
            }
        )
    return json.dumps(
        {
            "pattern_id": pattern_id,
            "has_edge_table": True,
            **stats,
        },
        indent=2,
        default=json_default,
    )


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_novel_entities(
    pattern_id: str,
    top_n: int = 10,
    sample_size: int = 5000,
) -> str:
    """Which accounts behave unlike their own counterparties? Geometry farthest from the neighbours' expected position.

    High novelty = entity doesn't behave like its neighborhood.
    Requires a pattern with an edge table.
    Returns: {results: [{primary_key, novelty_score, n_neighbors}]} by novelty_score descending.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.find_novel_entities(pattern_id, top_n=top_n, sample_size=sample_size)
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "pattern_id": pattern_id})
    return json.dumps({"results": result}, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_topological_anomalies(
    pattern_id: str,
    top_n: int = 20,
    force: bool = False,
    sample_size: int = 50000,
    k_neighbors: int = 50,
    pca_dim: int = 10,
) -> str:
    """Rank entities by local persistent-homology H_1 cycle persistence.

    Surfaces entities whose k-NN neighborhood carries a cycle signature that
    population-level delta_norm ranking misses (orthogonal to standard anomaly).
    Per-pattern-version sidecar Lance cache keeps warm calls cheap; pass
    force=true to recompute.

    Requires n_entities >= 1000 in the loaded sample; warns below 10_000.

    Returns: {results: [...]} sorted by h1_max_persistence descending, each with primary_key,
    topo_score, h1_max_persistence, h0_mean_death, n_h1_features, computed_at.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.find_topological_anomalies(
            pattern_id,
            top_n=top_n,
            force=force,
            sample_size=sample_size,
            k_neighbors=k_neighbors,
            pca_dim=pca_dim,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "pattern_id": pattern_id})
    except ValueError as exc:
        return json.dumps(
            {
                "error": str(exc),
                "pattern_id": pattern_id,
                "hint": "PH requires n_entities >= 1000 in the scored sample",
            }
        )
    return json.dumps({"results": sanitize_for_json(result)}, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def investigate_entity(
    primary_key: str,
    pattern_id: str,
    line_id: str,
    chain_pattern_id: str | None = None,
    include_polygon: bool = True,
    include_explain: bool = True,
    include_witness_cohort: bool = True,
    include_chains: bool = True,
    include_root_cause: bool = True,
    include_graph_geometry_tension: bool = True,
    include_per_edge_counterfactual: bool = False,
    top_n_witnesses: int = 5,
    top_n_chains: int = 3,
    top_n_edges: int = 5,
) -> str:
    """One-call entity investigation orchestrator.

    Chains entity-side primitives (polygon shape, explain_anomaly, witness
    cohort, chain membership, root-cause trace, graph-geometry tension cross-tab)
    into one aggregated report. Each step is safe-wrapped — partial failure on
    one primitive does not abort the call; the response surfaces the failure
    via `steps_status[step].ok = False`.

    Entity-side analog of `investigate_chain` (0.6.7). Returns a structured
    dict per step plus `steps_status`, `elapsed_ms` and `calibration`. With
    explain_anomaly included, root_cause.root carries no severity:
    explain_anomaly.severity is the entity's verdict.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.investigate_entity(
            primary_key,
            pattern_id=pattern_id,
            line_id=line_id,
            chain_pattern_id=chain_pattern_id,
            include_polygon=include_polygon,
            include_explain=include_explain,
            include_witness_cohort=include_witness_cohort,
            include_chains=include_chains,
            include_root_cause=include_root_cause,
            include_graph_geometry_tension=include_graph_geometry_tension,
            include_per_edge_counterfactual=include_per_edge_counterfactual,
            top_n_witnesses=top_n_witnesses,
            top_n_chains=top_n_chains,
            top_n_edges=top_n_edges,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    explain = result.get("explain_anomaly")
    if isinstance(explain, dict):
        # The report already names the entity and carries its reliability flags.
        for key in ("primary_key", "pattern_id"):
            if explain.get(key) == result.get(key):
                explain.pop(key, None)
        if explain.get("reliability_flags") == result.get("reliability_flags"):
            explain.pop("reliability_flags", None)
        _drop_zero_share_dims(explain)
        # explain_anomaly.severity already states the entity's verdict; the
        # root-cause root node would only repeat it.
        root = (result.get("root_cause") or {}).get("root")
        if isinstance(root, dict):
            root.pop("severity", None)
    attach_calibration(result, pattern_id)
    if isinstance(explain, dict):
        scope_calibration_to_entity(result, pattern_id, explain.get("score_group"))
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


def _drop_zero_share_dims(explanation: dict[str, Any]) -> None:
    """Keep only dims that contribute to the anomaly in ``top_dimensions``."""
    dims = explanation.get("top_dimensions")
    if isinstance(dims, list):
        explanation["top_dimensions"] = [d for d in dims if d.get("pct_of_total")]


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def simulate_edge_removal(
    primary_key: str,
    pattern_id: str,
    line_id: str,
    top_n: int = 5,
    edge_ids: list[str] | None = None,
) -> str:
    """Per-edge counterfactual: rank an entity's edges by their contribution
    to its delta_norm.

    For each candidate edge in the entity's adjacency, simulate removal and
    report the new delta_norm, the percent drop, and the dominant dim that
    changed. Sorted by |drop_pct| descending.

    Covers two dim classes: `relations` (closed-form count-based math) and
    `edge_dim_aggregations` (aggregation rescan across mean / max / std /
    p95). The `count_above_threshold` aggregation requires a population-level
    threshold lookup and is held constant — reported in `dimensions_skipped`.
    `event_dimensions` and `prop_columns` are unchanged-by-design (no
    per-edge contribution by construction).

    Returns: `edges` (candidate edges sorted by |drop_pct| descending — each
    with the new delta_norm, the percent drop, and the dominant dim that
    changed), `edges_total` (the entity's full candidate-edge count),
    `edges_evaluated` (how many were actually scored), and `truncated`. The
    candidate set is capped at 2000 edges in adjacency order BEFORE ranking;
    on a high-degree hub `truncated` is True and the ranking reflects only the
    evaluated subset, not the full edge set — so a partial counterfactual is
    never mistaken for a complete one. `edge_line_id` / `dimensions_simulated`
    move to the top level when every edge shares them. Invalid input returned as
    `{"error": ..., "primary_key": ...}`.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.simulate_edge_removal(
            primary_key,
            pattern_id=pattern_id,
            line_id=line_id,
            top_n=top_n,
            edge_ids=edge_ids,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    result.update(
        hoist_constant_fields(result.get("edges") or [], ("edge_line_id", "dimensions_simulated"))
    )
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def simulate_dimension_change(
    primary_key: str,
    pattern_id: str,
    line_id: str,
    set_dimension: dict[str, float],
    top_n: int = 5,
) -> str:
    """What-if dimension override: re-compute delta_norm under a hypothetical
    raw shape-vector value for one or more dimensions on a given entity.

    `set_dimension` keys are dim_labels (as listed in pattern.dim_labels); values
    are raw shape-vector units (post-edge-normalisation for relations dims, raw
    aggregation output for edge_dim_aggregations dims). Call explain_anomaly
    first to identify candidate dim_labels.

    Use to answer questions like "would this account still be anomalous if its
    sum_out were at the population mean?" — the counterpart to simulate_edge_removal
    for non-edge dimensions. Pure recomputation over the stored polygon — no
    storage scan, sub-millisecond per call.

    On a calibrated pattern (score_dims set) values are natural (raw property)
    values of score dimensions (a "_d_" label names the same dim; other dims
    return an error); they are rescored on the mahal axis against the stored
    reference, other axes keep their stored ranks (held_axes). The response is
    then anomaly_score/conformal_p before/after, is_anomaly before/after/change,
    held_axes, top_dimensions_after (as explain_anomaly) and
    dimensions_overridden ({dim, old_value, new_value, old_z, new_z}); no
    shape-space delta_norm fields.

    Args:
        primary_key: entity id whose polygon to perturb.
        pattern_id: pattern owning the entity.
        line_id: kept for signature parity with simulate_edge_removal; not consumed.
        set_dimension: {dim_label: new_value} — raw shape-vector units
            (natural values on a calibrated pattern).
        top_n: per-call cap on top_witness_dims_after entries. Default 5.

    Returns: primary_key, pattern_id, set_dimension (echo), delta_norm_before,
    delta_norm_after, delta_norm_pct_change (may be null when before is 0),
    is_anomaly_before, is_anomaly_after, is_anomaly_change, top_witness_dims_after
    (list of {dim, delta, pct_of_total}), dimensions_overridden
    (list of {dim_label, dim_index, old_value, new_value, old_delta, new_delta}).
    On a calibrated pattern: also anomaly_score_before, anomaly_score_after,
    conformal_p_before, conformal_p_after, held_axes. Also calibration.
    Invalid input returned as {"error": ..., "primary_key": ...} JSON.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.simulate_dimension_change(
            primary_key,
            pattern_id=pattern_id,
            line_id=line_id,
            set_dimension=set_dimension,
            top_n=top_n,
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    attach_calibration(result, pattern_id)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def select_minimal_joint_edge_removal(
    primary_key: str,
    pattern_id: str,
    line_id: str,
    target_drop_pct: float = 50.0,
    k_max: int = 10,
    max_candidates: int = 500,
) -> str:
    """Greedy joint counterfactual: find the smallest set of edges whose
    joint removal drops the entity's delta_norm by at least
    target_drop_pct percent.

    Reveals coordinated edge groups (AML laundering rings, structuring
    motifs) that single-edge counterfactuals cannot detect — when a
    pattern's contribution is non-decomposable across individual edges,
    per-edge drop_pct stays near zero while joint removal of the
    coordinated set produces large drops.

    ``max_candidates`` caps the number of candidate edges examined by
    the greedy search (default 500). Hub entities with thousands of
    edges otherwise push per-call latency past several minutes. When
    truncated, the result carries ``candidates_truncated=true`` plus
    ``n_candidates_seen`` and ``n_candidates_used``.

    Returns: ``{primary_key, selected_edge_ids, selected_partner_keys,
    achieved_drop_pct, selection_sequence, target_reached, k_max_reached,
    delta_norm_before, candidates_truncated, n_candidates_seen,
    n_candidates_used}``. ``selection_sequence`` is a per-step record
    with picked edge id + cumulative joint_drop_pct, so the investigator
    sees the order in which edges were added.

    Cost: greedy is ``O(k_max × n_candidates_used)`` engine evaluations.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.select_minimal_joint_edge_removal(
            primary_key,
            pattern_id=pattern_id,
            line_id=line_id,
            target_drop_pct=target_drop_pct,
            k_max=k_max,
            max_candidates=max_candidates,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def simulate_counterparty_removal(
    primary_key: str,
    pattern_id: str,
    line_id: str,
    top_n: int = 5,
    edge_top_n: int | None = 500,
) -> str:
    """Which counterparties make primary_key look anomalous? Per-counterparty rollup of per-edge counterfactual contributions.

    Runs the per-edge counterfactual over the entity's adjacency (capped at edge_top_n edges), groups by counterparty and ranks partners by collective anomaly contribution.
    Returns {results: [...]}, one entry per counterparty: partner_key, n_edges, sum_drop_pct, sum_abs_drop_pct, max_abs_drop_pct, dominant_dim_label, edge_ids; sorted by sum_abs_drop_pct descending.
    edge_top_n defaults to 500; much higher values on hubs (>1 k counterparties) push one call past several minutes.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.simulate_counterparty_removal(
            primary_key,
            pattern_id=pattern_id,
            line_id=line_id,
            top_n=top_n,
            edge_top_n=edge_top_n,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    return json.dumps({"results": sanitize_for_json(result)}, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_graph_geometry_tension(
    primary_key: str,
    pattern_id: str,
    line_id: str,
    k_geometric: int = 20,
    top_n_hidden: int = 5,
    top_n_suspicious: int = 5,
) -> str:
    """Who behaves like primary_key but never transacts with it, and who transacts with it but behaves differently? Behavioural k-NN cross-tabulated with graph adjacency.

    Surfaces two cells of the 2×2 contingency table that scalar anomaly
    detectors cannot separate:
    - hidden_cluster: entities behaviourally similar but with NO edge — the
      "lookalike fraud cohort never seen together" signature.
    - suspicious_links: entities with an edge but behaviourally distant —
      "transacts outside its peer group".

    Returns: {primary_key, hidden_cluster, suspicious_links, tension_score}
    where tension_score = (|hidden_cluster| + |suspicious_links|) / k_geometric.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.find_graph_geometry_tension(
            primary_key,
            pattern_id=pattern_id,
            line_id=line_id,
            k_geometric=k_geometric,
            top_n_hidden=top_n_hidden,
            top_n_suspicious=top_n_suspicious,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    except (KeyError, ValueError) as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def contrast_populations(
    pattern_id: str,
    group_a: dict[Any, Any],
    group_b: dict[Any, Any] | None = None,
) -> str:
    """Find which dimensions discriminate most between two entity groups (Cohen's d).

    group_a/group_b specs: {"anomaly": bool}, {"keys": [...]}, {"alias": "id", "side": "in"}, or {"edge": {"line_id": ..., "key": ...}}.
    When group_b omitted, complement of group_a is used.
    Returns: dimensions sorted by |effect_size| descending.
    """  # noqa: E501
    _require_navigator()
    navigator = _state["navigator"]
    try:
        result = navigator.contrast_populations(pattern_id, group_a, group_b)
    except GDSNavigationError as exc:
        return json.dumps(
            {
                "error": str(exc),
                "pattern_id": pattern_id,
                "hint": (
                    "Use group_a={'anomaly': true} or "
                    "group_a={'keys': [...]} for continuous-mode patterns."
                ),
            }
        )
    resp = {
        "pattern_id": pattern_id,
        "group_a_spec": group_a,
        **({"group_b_spec": group_b} if group_b is not None else {}),
        "dimensions": result,
        "dead_dimensions": dead_dim_names(pattern_id),
    }
    return json.dumps(resp, indent=2)


_MAX_HUB_TOP_N = 25  # hard cap — hub polygons ≈1.9K chars each; 25 ≈ 47K total


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_hubs(
    pattern_id: str,
    top_n: int = 10,
    line_id_filter: str | None = None,
    select: str = "top_norm",
) -> str:
    """Find entities with highest geometric connectivity (hub score).

    line_id_filter: rank by a single relation line instead of all.
    select: "top_norm" (default, rank by score) or "diverse" (submodular facility location — K most diverse representatives with representativeness counts).
    Returns: top_n entities by hub_score desc, mode (continuous/binary), score_stats. Hard cap 25.
    Binary mode: alive_edges is the alive-edge count. Continuous mode: hub_score is the capacity-weighted
    sum of the clipped edge shapes and no alive_edges field is returned (there is no edge count).
    """  # noqa: E501
    _require_navigator()
    capped_warning: str | None = None
    if top_n > _MAX_HUB_TOP_N:
        capped_warning = (
            f"top_n={top_n} exceeds hard cap {_MAX_HUB_TOP_N} — truncated to avoid "
            "token overflow (~1.9K chars/hub). For hub counts use top_n=1."
        )
        top_n = _MAX_HUB_TOP_N
    navigator = _state["navigator"]

    results, score_stats = navigator.π7_attract_hub_and_stats(
        pattern_id,
        top_n=top_n,
        line_id_filter=line_id_filter,
        select=select,
    )

    # Enrich with entity properties
    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    pattern = sphere.patterns[pattern_id]
    max_hub_score = pattern.max_hub_score
    entity_line_id = resolve_entity_line_id(sphere, pattern_id)
    if entity_line_id:
        top_keys = {bk for bk, _, _, _ in results}
        entity_lookup = build_batch_lookups(reader, sphere, {entity_line_id: top_keys}).get(
            entity_line_id, {}
        )
    else:
        entity_lookup = {}

    enriched = []
    for bk, count, score, hub_pct in results:
        entry: dict[str, Any] = {"key": bk}
        props = entity_lookup.get(bk, {})
        if props:
            entry["properties"] = {k: v for k, v in props.items() if v is not None}
        if pattern.edge_max is None:
            # Continuous mode has no edge count: the navigator's value is the
            # rounded hub score.
            entry["alive_edges"] = count
        entry["hub_score"] = round(score, 2)
        if hub_pct is not None:
            entry["hub_score_pct"] = hub_pct
        enriched.append(entry)

    if score_stats and score_stats.get("max_hub_score") == max_hub_score:
        score_stats.pop("max_hub_score")
    output = {
        "pattern_id": pattern_id,
        "mode": "continuous" if pattern.edge_max is not None else "binary",
        **({"line_id_filter": line_id_filter} if line_id_filter is not None else {}),
        "top_n": top_n,
        **({"max_hub_score": max_hub_score} if max_hub_score is not None else {}),
        "score_stats": score_stats,
        "results": enriched,
    }
    _attach_properties(output, tabulate_properties(enriched, "key"))
    if capped_warning:
        output["capped_warning"] = capped_warning
    return json.dumps(output, indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def hub_history(primary_key: str, pattern_id: str) -> str:
    """Show hub score evolution over time for a single entity (continuous patterns only).

    Returns: history[] (oldest-first slices with hub_score) and base_state (final accumulated state).
    The continuous hub score is the capacity-weighted sum of the clipped edge shapes, not an edge count.
    """  # noqa: E501
    _require_navigator()
    navigator = _state["navigator"]
    sphere = _state["sphere"]._sphere
    pattern = sphere.patterns[pattern_id]

    history = navigator.hub_score_history(primary_key, pattern_id)

    is_binary = pattern.edge_max is None
    if is_binary:
        base_state = None
    elif history:
        base_state = history.pop()
    else:
        base_state = {}
    if not is_binary:
        # The edge-count estimate is the rounded hub score; it carries nothing new.
        for entry in [*history, *([base_state] if base_state else [])]:
            entry.pop("alive_edges_est", None)

    payload = {
        "primary_key": primary_key,
        "pattern_id": pattern_id,
        "mode": "continuous" if not is_binary else "binary",
        "history": history,
        "base_state": base_state,
    }
    if is_binary:
        payload["note"] = (
            "hub_history is only meaningful for continuous patterns (edge_max configured). "
            "Binary mode stores no weighted hub scores or base_state."
        )
    return json.dumps(payload, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def get_centroid_map(
    pattern_id: str,
    group_by_line: str | None = None,
    group_by_property: str | None = None,
    include_distances: bool = True,
    top_n_distances: int | None = 20,
    sample_size: int | None = None,
    sample_pct: float | None = None,
    max_groups: int = 100,
) -> str:
    """Compute centroids (mean delta vectors) for entity groups within a pattern.

    group_by_line: line whose edges define groups. group_by_property: "line_id:property_name" for property-level grouping.
    At least one of group_by_line or group_by_property must be provided. When only group_by_property is supplied,
    the line is derived from its "line_id:" prefix.
    include_distances: include inter-centroid pairwise distances (default true). top_n_distances: limit pairs (default 20).
    sample_size/sample_pct: subsample for large patterns (>100K entities).
    max_groups: hard cap on returned ``group_centroids`` (default 100). Truncated by member count
        descending; the ``structural_outlier`` from the full grouping is always retained even when
        outside the top-N. When truncated, ``groups_truncated_warning`` reports the dropped count and
        the agent should retry with a lower-cardinality grouping property.
    Returns: global centroid, per-group centroids with radius/spread/count/centroid_drift, structural outlier.
    Centroid vectors are {dim: value} maps (positional when two dims share a label); group properties
    (grouping by a line's edges) come in one table properties = {columns: [key, ...], rows}; group_by
    names the grouping (the property when given, else the line).
    """  # noqa: E501
    _require_navigator()
    if group_by_line is None and group_by_property is None:
        return json.dumps(
            {
                "error": "either group_by_line or group_by_property must be provided",
                "pattern_id": pattern_id,
            }
        )
    if group_by_line is None and group_by_property is not None:
        if ":" not in group_by_property:
            return json.dumps(
                {
                    "error": (
                        "group_by_property must be formatted as 'line_id:property_name' "
                        "when group_by_line is omitted"
                    ),
                    "pattern_id": pattern_id,
                    "group_by_property": group_by_property,
                }
            )
        group_by_line = group_by_property.split(":", 1)[0]
    assert group_by_line is not None  # both None-branches above return or assign it
    _effective_sample = sample_size
    if sample_pct is not None and _effective_sample is None:
        sphere = _state["sphere"]._sphere
        pattern = sphere.patterns.get(pattern_id)
        if pattern:
            _effective_sample = pattern.effective_sample_size(sample_pct)
    navigator = _state["navigator"]
    try:
        result = navigator.centroid_map(
            pattern_id,
            group_by_line,
            group_by_property,
            sample_size=_effective_sample,
            max_groups=max_groups,
        )
    except ValueError as exc:
        error_msg = str(exc)
        resp: dict[str, Any] = {
            "error": error_msg,
            "pattern_id": pattern_id,
            "group_by": group_by_line,
            "hint": (
                "Continuous-mode pattern — cannot group by a related line. "
                "Group the entity's own line by a property instead: "
                "set group_by_line='{entity_line}' and "
                "group_by_property='{entity_line}:<property>'. "
                "See suggested_call and available_properties below."
            ),
        }
        if "continuous mode" in error_msg:
            nav = _state["navigator"]
            _sphere = _state["sphere"]._sphere
            # For event patterns, use the event line itself (e.g. gl_entries);
            # for anchor patterns, use the anchor entity line.
            entity_line_id = _sphere.event_line(pattern_id) or _sphere.entity_line(pattern_id)
            if entity_line_id:
                # suggest_grouping_properties works for anchor patterns;
                # for event patterns fall back to sphere metadata columns.
                props = nav.suggest_grouping_properties(pattern_id)
                if not props:
                    _line = _sphere.lines.get(entity_line_id)
                    _skip = {"primary_key", "version", "status", "created_at", "changed_at"}
                    if _line and _line.columns:
                        props = [
                            c.name
                            for c in _line.columns
                            if c.type == "string" and c.name not in _skip
                        ]
                if props:
                    resp["suggested_call"] = (
                        f'get_centroid_map(pattern_id="{pattern_id}", '
                        f'group_by_line="{entity_line_id}", '
                        f'group_by_property="{entity_line_id}:{props[0]}")'
                    )
                    resp["available_properties"] = [f"{entity_line_id}:{p}" for p in props]
        return json.dumps(resp)

    if not result:
        return json.dumps(
            {
                "pattern_id": pattern_id,
                "group_by": group_by_property if group_by_property else group_by_line,
                "error": "No geometry or no entities with edges to group_by_line.",
            }
        )

    # The core keeps the top max_groups by member count plus the structural outlier.
    if "n_groups_total" in result:
        n_total_groups = result["n_groups_total"]
        n_kept = len(result["group_centroids"])
        result["groups_truncated_warning"] = (
            f"group cardinality {n_total_groups} exceeded max_groups={max_groups} — "
            f"returned top {n_kept} by member count (plus structural outlier). "
            "Re-run with a lower-cardinality grouping property or raise max_groups."
        )
        result["n_groups_returned"] = n_kept

    # Group keys are entity keys of group_by_line only when grouping by its edges;
    # with group_by_property they are property values and carry no properties.
    if not group_by_property:
        reader = _state["session"]._reader
        sphere = _state["sphere"]._sphere
        group_keys = {g["key"] for g in result["group_centroids"]}
        dim_props = build_batch_lookups(reader, sphere, {group_by_line: group_keys}).get(
            group_by_line, {}
        )
        for g in result["group_centroids"]:
            props = dim_props.get(g["key"], {})
            if props:
                g["properties"] = {k: v for k, v in props.items() if v is not None}

    # Round vectors for readability; label them by dim when the labels are unique
    labels = _state["sphere"]._sphere.patterns[pattern_id].dim_labels
    for centroid in [*result["group_centroids"], result["global_centroid"]]:
        vector = [round(v, 6) for v in centroid["vector"]]
        centroid["vector"] = labelled(vector, labels) or vector

    # centroid_drift is now computed by navigator.centroid_map (core)
    # Remove member_samples from response if still present
    for g in result.get("group_centroids", []):
        g.pop("member_samples", None)

    result["pattern_id"] = pattern_id
    result["group_by"] = group_by_property if group_by_property else group_by_line
    _attach_properties(result, tabulate_properties(result["group_centroids"], "key"))

    _MAX_CENTROID_DISTANCES = 500
    if not include_distances:
        result.pop("inter_centroid_distances", None)
    else:
        dists = result.get("inter_centroid_distances", [])
        dists_sorted = sorted(dists, key=lambda x: x["distance"])
        if top_n_distances is not None:
            result["inter_centroid_distances"] = dists_sorted[:top_n_distances]
        elif len(dists_sorted) > _MAX_CENTROID_DISTANCES:
            result["inter_centroid_distances"] = dists_sorted[:_MAX_CENTROID_DISTANCES]
            result["distances_truncated_warning"] = (
                f"top_n_distances=None with {len(dists_sorted)} pairs exceeds hard cap "
                f"{_MAX_CENTROID_DISTANCES} — truncated to closest {_MAX_CENTROID_DISTANCES}. "
                "Set top_n_distances=N explicitly or include_distances=False for summary only."
            )
        else:
            result["inter_centroid_distances"] = dists_sorted

    result["dead_dimensions"] = dead_dim_names(pattern_id)

    return json.dumps(result, indent=2)


_MAX_DRIFT_SIMILAR_TOP_N = 50


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_drifting_similar(
    primary_key: str,
    pattern_id: str,
    top_n: int = 5,
) -> str:
    """Find entities with geometrically similar temporal trajectories (ANN over trajectory vectors).

    Anchor patterns with temporal history only. Hard cap 50.
    Returns: ``{"results": [...]}`` — similar entities with distance, displacement,
    num_slices, timestamps; ``warning`` instead when the entity has too little history.
    """
    import json as _json

    _require_navigator()
    if top_n > _MAX_DRIFT_SIMILAR_TOP_N:
        top_n = _MAX_DRIFT_SIMILAR_TOP_N
    navigator = _state["navigator"]
    try:
        results = navigator.π10_attract_trajectory(primary_key, pattern_id, top_n=top_n)
    except ValueError as exc:
        if "insufficient_temporal_history" in str(exc):
            msg = str(exc).split(": ", 1)[1] if ": " in str(exc) else str(exc)
            return _json.dumps({"warning": msg, "results": []})
        raise

    serialized = []
    for r in results:
        row = dict(r)
        for ts_field in ("first_timestamp", "last_timestamp"):
            v = row.get(ts_field)
            if v is not None and hasattr(v, "isoformat"):
                row[ts_field] = v.isoformat()
        serialized.append(row)
    return _json.dumps({"results": serialized}, indent=2)


_MAX_DRIFT_TOP_N = 50  # ~0.5K chars/entry; 50 ≈ 25K total
_STALE_SOLID_DAYS = 180  # same threshold as dive_solid in navigation.py


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_drifting_entities(
    pattern_id: str,
    top_n: int = 10,
    sample_size: int | None = None,
    filters: dict[Any, Any] | None = None,
    forecast_horizon: int | None = None,
    rank_by_dimension: str | None = None,
    select: str = "top_norm",
) -> str:
    """Find entities with highest geometric drift over time (anchor patterns only).

    filters: {"timestamp_from": "...", "timestamp_to": "..."} to restrict time window.
    forecast_horizon: add drift_forecast per entity (requires >=3 slices).
    rank_by_dimension: rank by drift on a specific dimension instead of total displacement.
    sample_size: recommended for >100K entities to bound latency. Hard cap 50.
    select: "top_norm" (default, rank by score) or "diverse" (submodular facility location — K most diverse representatives with representativeness counts).
    Windows without events are left out of the trajectory (num_inactive_slices counts them); entities with <2 active windows are not drift candidates — absent is not stable.
    Drift runs between the mean of the first and the last third of an entity's active windows, over the dims the temporal slices follow; top-level untracked_dims lists dims the slices hold constant (left out of every metric).
    Partial windows are left out while >=2 active windows remain: the opening window when silent windows precede it (the entity appeared inside it), and the last window when it ends after the recorded data end (only part of it has data). num_slices, first_timestamp and last_timestamp count only the windows used; drift_forecast also skips that last window.
    Returns: per-entity displacement, path_length, ratio, dimension_diffs, tac, gradient_alignment (radially-inward component of the drift vector in [-1, 1]), drift_direction ("normalizing": alignment > +0.3 and ending closer to the centre; "deteriorating": < -0.3, or aimed inward but passing the centre and ending further out; else "neutral"), saturated_dims (dims whose endpoint sits at the slice scale ceiling — the change there is a lower bound), reputation and anomaly_tenure (uncalibrated patterns only), and three additive scalars — intrinsic_displacement, extrinsic_displacement, intrinsic_fraction (null when storage lacks multi-epoch retention, <2 retained epochs, schema mismatch, or <2 slices for the entity).
    """  # noqa: E501
    _require_navigator()
    capped_warning: str | None = None
    if top_n > _MAX_DRIFT_TOP_N:
        capped_warning = (
            f"top_n={top_n} exceeds hard cap {_MAX_DRIFT_TOP_N} — truncated to avoid "
            f"token overflow. Use sample_size to bound the temporal scan cost."
        )
        top_n = _MAX_DRIFT_TOP_N
    navigator = _state["navigator"]

    attract = navigator.π9_attract_drift
    results = attract(
        pattern_id,
        top_n=top_n,
        sample_size=sample_size,
        filters=filters,
        forecast_horizon=forecast_horizon,
        rank_by_dimension=rank_by_dimension,
        select=select,
    )

    # Enrich with entity properties
    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    entity_line_id = resolve_entity_line_id(sphere, pattern_id)
    if entity_line_id:
        needed_keys = {entry["primary_key"] for entry in results}
        lookups = build_batch_lookups(reader, sphere, {entity_line_id: needed_keys})
    else:
        lookups = {}
    entity_lookup = lookups.get(entity_line_id, {}) if entity_line_id else {}

    for entry in results:
        props = entity_lookup.get(entry["primary_key"], {})
        if props:
            entry["properties"] = {k: v for k, v in props.items() if v is not None}

    # slice_window_days and drift_forecast are now computed by navigator (core)

    output: dict[str, Any] = {
        "pattern_id": pattern_id,
        "top_n": top_n,
        "sample_size": sample_size,
        **({"filters": filters} if filters is not None else {}),
        **({"forecast_horizon": forecast_horizon} if forecast_horizon is not None else {}),
        "ranked_by": rank_by_dimension or "displacement",
        "untracked_dims": navigator.temporal_untracked_dims(pattern_id),
        "count": len(results),
        "results": results,
    }
    _attach_properties(output, tabulate_properties(results, "primary_key"))
    if capped_warning:
        output["capped_warning"] = capped_warning
    if len(results) == 0:
        output["note"] = (
            "No drifting entities found — either this pattern has no temporal deformation slices, "
            "or all entities have fewer than 2 recorded slices (minimum required for displacement "
            "computation)."
        )
    return json.dumps(output, indent=2, default=json_default)


_MAX_CLUSTER_TOTAL_MEMBERS = 100  # n_clusters × top_n bound; member entry ≈ 0.5K chars


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_clusters(
    pattern_id: str,
    n_clusters: int = 5,
    top_n: int = 10,
    sample_size: int | None = None,
    summary: bool | None = None,
) -> str:
    """Discover intrinsic geometric archetypes via k-means++ clustering in delta-space.

    n_clusters: number of clusters (default 5). Set 0 for automatic k detection (slower).
    sample_size: recommended for >100K entities. Hard bound: n_clusters x top_n <= 100 members.
    summary: None (default) follows the session response_format — compact keeps only text columns in the member properties table (dropped names in `omitted`), full keeps all; False forces full. True drops the per-cluster centroid_delta and the member properties table to keep the response compact for wide patterns (>20 dims). Retains cluster_id, size, anomaly_rate, delta_norm_mean/std, representative_key, and member keys. Call get_polygon on a representative_key for full geometric detail.
    Returns: clusters sorted by size desc, each with centroid_delta ({dim: value}), anomaly_rate, members (keys; the representative is the first); member properties in one top-level table properties = {columns: [key, ...], rows}; calibration.
    """  # noqa: E501
    _require_navigator()
    navigator = _state["navigator"]
    capped_warning: str | None = None
    # n_clusters=0 means auto-k; use safe upper bound of 10 for cap estimation
    _estimated_clusters = n_clusters if n_clusters > 0 else 10
    if _estimated_clusters * top_n > _MAX_CLUSTER_TOTAL_MEMBERS:
        capped_top_n = max(1, _MAX_CLUSTER_TOTAL_MEMBERS // _estimated_clusters)
        capped_warning = (
            f"top_n={top_n} with n_clusters={n_clusters} would produce "
            f"{_estimated_clusters * top_n} total members — capped top_n to {capped_top_n} "
            f"(total members ≤ {_MAX_CLUSTER_TOTAL_MEMBERS}) to avoid token overflow."
        )
        top_n = capped_top_n
    clusters = navigator.π8_attract_cluster(
        pattern_id,
        n_clusters=n_clusters,
        top_n=top_n,
        sample_size=sample_size,
    )

    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    pat = sphere.patterns[pattern_id]
    # Use pattern type to pick the correct entity container line.
    # entity_line() returns anchor-role lines, which for event patterns are
    # dimension lines (e.g. gl_accounts), not the event entry container.
    if pat.pattern_type == "event":
        lookup_line_id: str | None = sphere.event_line(pattern_id)
    else:
        lookup_line_id = resolve_entity_line_id(sphere, pattern_id)

    lookup: dict[str, dict[str, Any]] = {}
    if lookup_line_id:
        needed_keys: set[str] = set()
        for c in clusters:
            needed_keys.add(c["representative_key"])
            needed_keys.update(c["member_keys"])
        lookups = build_batch_lookups(reader, sphere, {lookup_line_id: needed_keys})
        lookup = lookups.get(lookup_line_id, {})

    def _present(key: str) -> dict[str, Any]:
        return {k: v for k, v in lookup.get(key, {}).items() if v is not None}

    def _labelled(c: dict[str, Any]) -> dict[str, float] | list[float]:
        names = [d["dimension"] for d in c["dim_profile"]]
        if len(set(names)) != len(names) or len(names) != len(c["centroid_delta"]):
            return list(c["centroid_delta"])
        return dict(zip(names, c["centroid_delta"], strict=True))

    enriched_clusters = [
        {
            "cluster_id": c["cluster_id"],
            "size": c["size"],
            "anomaly_rate": c["anomaly_rate"],
            "centroid_delta": _labelled(c),
            "delta_norm_mean": c["delta_norm_mean"],
            "delta_norm_std": c["delta_norm_std"],
            "representative_key": c["representative_key"],
            "members": list(c["member_keys"]),
        }
        for c in clusters
    ]

    # Post-processing: enforce total member cap (auto-k can exceed pre-call estimate)
    total_members = sum(len(c["members"]) for c in enriched_clusters)
    if total_members > _MAX_CLUSTER_TOTAL_MEMBERS:
        actual_k = len(enriched_clusters)
        post_cap = max(1, _MAX_CLUSTER_TOTAL_MEMBERS // actual_k)
        for c in enriched_clusters:
            c["members"] = c["members"][:post_cap]
        if not capped_warning:
            capped_warning = (
                f"Auto-k found {actual_k} clusters — total members ({total_members}) "
                f"exceeded {_MAX_CLUSTER_TOTAL_MEMBERS}. Truncated to {post_cap} "
                "members per cluster to avoid token overflow."
            )

    # F2b — summary mode: drop the centroid vector and member properties to keep
    # the response compact for wide patterns.
    properties_table: dict[str, Any] | None = None
    if summary:
        for c in enriched_clusters:
            c.pop("centroid_delta", None)
    else:
        rows: list[dict[str, Any]] = []
        for c in enriched_clusters:
            if c["representative_key"] not in c["members"]:
                rep = _present(c["representative_key"])
                if rep:
                    c["representative_properties"] = rep
            rows.extend({"key": k, "properties": _present(k)} for k in c["members"])
        properties_table = tabulate_properties([r for r in rows if r["properties"]], "key")

    _response: dict[str, Any] = {
        "pattern_id": pattern_id,
        "n_clusters_requested": n_clusters,
        "n_clusters_found": len(clusters),
        "auto_k": n_clusters == 0,
        "sample_size": sample_size,
        "clusters": enriched_clusters,
    }
    if properties_table:
        _response["properties"] = properties_table
        if summary is None and active_response_format() == "compact":
            dropped = project_descriptive(properties_table)
            if dropped:
                _response["omitted"] = {
                    "properties": dropped,
                    "full_response": "repeat with summary=false",
                }
    if n_clusters > 0 and len(clusters) < n_clusters and not capped_warning:
        _response["capped_warning"] = (
            f"Requested {n_clusters} clusters but only {len(clusters)} were found. "
            "This typically occurs with binary-mode patterns where all entities "
            "share identical delta vectors — the number of distinct geometric states "
            "limits the achievable k."
        )
    if capped_warning:
        _response["capped_warning"] = capped_warning

    _bgn = binary_geometry_note_for_pattern(pattern_id)
    if _bgn:
        _response["binary_geometry_note"] = _bgn

    _response["dead_dimensions"] = dead_dim_names(pattern_id)
    attach_calibration(_response, pattern_id)

    return json.dumps(_response, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def extract_chains(
    event_pattern_id: str,
    from_col: str | None = None,
    to_col: str | None = None,
    time_col: str | None = None,
    category_col: str | None = None,
    amount_col: str | None = None,
    time_window_hours: int = 168,
    max_hops: int = 15,
    min_hops: int = 2,
    top_n: int = 20,
    sort_by: str = "hop_count",
    sample_size: int | None = 50000,
    max_chains: int = 100_000,
    seed_nodes: list[str] | None = None,
    bidirectional: bool = False,
    anchor_pattern_id: str | None = None,
) -> str:
    """Which money chains run through an account (seed_nodes=[key]), or through the population? Follows from_col->to_col links within time_window_hours.

    With seed_nodes every event is used, so the chains from those accounts are exact; without, start nodes are sampled (sample_size). Needs no edge table: event_pattern_id is a pattern or line; from_col/to_col/time_col/amount_col default to its edge table (time_col also to its timestamp column).
    min_hops / max_hops bound chain length; max_chains caps the search; category_col tracks a value per hop; bidirectional treats edges as undirected. anchor_pattern_id adds per-hop edge_potentials (delta distance of consecutive accounts; nulls without it).
    Returns: top_n chains (hop_count, is_cyclic, keys, amount_decay, edge_potentials) sorted by sort_by; chain_id numbers this call only.
    """  # noqa: E501
    _require_navigator()
    try:
        resp = _state["navigator"].extract_chains(
            event_pattern_id,
            from_col,
            to_col,
            time_col=time_col,
            category_col=category_col,
            amount_col=amount_col,
            time_window_hours=time_window_hours,
            max_hops=max_hops,
            min_hops=min_hops,
            top_n=top_n,
            sort_by=sort_by,
            sample_size=sample_size,
            max_chains=max_chains,
            seed_nodes=seed_nodes,
            bidirectional=bidirectional,
            anchor_pattern_id=anchor_pattern_id,
        )
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc)})
    return json.dumps(resp, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def cross_pattern_profile(
    primary_key: str,
    line_id: str | None = None,
) -> str:
    """Is primary_key anomalous in every pattern it appears in? Multi-source risk profile across patterns.

    Returns: source_count, risk_score, connected_risk, per-pattern signals, calibration{pattern}.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    profile = nav.cross_pattern_profile(primary_key, line_id=line_id)
    _attach_per_pattern_calibration(profile, profile.get("signals"))
    return json.dumps(profile, indent=2, default=json_default)


def _attach_per_pattern_calibration(result: dict[str, Any], per_pattern: Any) -> None:
    """Name the calibration of every pattern in ``per_pattern`` that reports a verdict."""
    if isinstance(per_pattern, dict):
        verdicts = [pid for pid, sig in per_pattern.items() if "is_anomaly" in (sig or {})]
        attach_calibrations(result, verdicts)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def passive_scan(
    home_line_id: str,
    sources: str | None = None,
    scoring: str = "count",
    threshold: int = 2,
    top_n: int = 100,
    include_borderline: bool = False,
    borderline_rank_threshold: int = 80,
) -> str:
    """Which accounts are flagged by several sources at once? Batch multi-source anomaly screening, geometry once per pattern.

    home_line_id: anchor line to screen.
    sources: JSON array of source configs or null for auto-discover.
      Each source has a "type" field (default "geometry"):
        geometry — pattern_id, key_type, weight, filter_expr
        borderline — pattern_id, rank_threshold (80), weight
        points — line_id, rules {"col":[">=",0.5]}, combine, wt
        compound — geometry_pattern_id, line_id, rules, combine,
          geometry_key_type, geometry_filter_expr, chain_filter_expr
    scoring: "count" or "weighted". threshold: min score (default 2).
    include_borderline: auto-discover registers borderline sources.
    borderline_rank_threshold: rank pct for borderline (default 80).
    Returns: per-source breakdown with anomaly_intensity (null without conformal_p),
    calibration ({pattern_id: ...}).
    """  # noqa: E501
    if scoring not in ("count", "weighted"):
        return json.dumps(
            {"error": f"scoring must be 'count' or 'weighted'; got {scoring!r}"},
        )
    _require_navigator()
    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    manifest = _state["session"]._manifest

    from hypertopos.navigation.scanner import PassiveScanner, ScanHit

    scanner = PassiveScanner(reader, sphere, manifest)

    if sources:
        import json as _json

        for src in _json.loads(sources):
            src_type = src.get("type", "geometry")
            if src_type == "geometry":
                scanner.add_source(
                    name=src.get("name", src["pattern_id"]),
                    pattern_id=src["pattern_id"],
                    key_type=src.get("key_type"),
                    weight=src.get("weight", 1.0),
                    filter_expr=src.get("filter_expr"),
                )
            elif src_type == "borderline":
                scanner.add_borderline_source(
                    name=src.get("name", f"borderline_{src['pattern_id']}"),
                    pattern_id=src["pattern_id"],
                    rank_threshold=src.get("rank_threshold", 80),
                    weight=src.get("weight", 1.0),
                )
            elif src_type == "points":
                rules_raw = src["rules"]
                rules = {k: tuple(v) for k, v in rules_raw.items()}
                scanner.add_points_source(
                    name=src.get("name", f"points_{src['line_id']}"),
                    line_id=src["line_id"],
                    rules=rules,
                    combine=src.get("combine", "AND"),
                    weight=src.get("weight", 1.0),
                )
            elif src_type == "compound":
                rules_raw = src.get("rules", {})
                rules = {k: tuple(v) for k, v in rules_raw.items()}
                scanner.add_compound_source(
                    name=src.get("name", f"compound_{src['geometry_pattern_id']}"),
                    geometry_pattern_id=src["geometry_pattern_id"],
                    line_id=src["line_id"],
                    rules=rules,
                    combine=src.get("combine", "AND"),
                    geometry_key_type=src.get("geometry_key_type"),
                    geometry_filter_expr=src.get("geometry_filter_expr"),
                    chain_filter_expr=src.get("chain_filter_expr"),
                    weight=src.get("weight", 1.0),
                )
            else:
                raise ValueError(f"Unknown source type: {src_type}")
    else:
        scanner.auto_discover(
            home_line_id,
            include_borderline=include_borderline,
            borderline_rank_threshold=borderline_rank_threshold,
        )

    result = scanner.scan(
        home_line_id,
        scoring=cast(Literal["count", "weighted"], scoring),  # validated above
        threshold=threshold,
        top_n=top_n,
    )

    def _interpret_hit(h: ScanHit) -> str | None:
        n_sources = len(h.sources)
        if n_sources < 2:
            return None
        flagged: list[str] = [name for name, v in h.sources.items() if v.anomalous_count > 0]
        flagged_count = len(flagged)
        if flagged_count == 1:
            others = [name for name in h.sources if name not in flagged]
            others_csv = ", ".join(others)
            return (
                f"anomalous in {flagged[0]} only, normal in {others_csv} — "
                "potential cross-pattern discrepancy"
            )
        if flagged_count == n_sources:
            return f"anomalous across all {n_sources} sources — coordinated multi-pattern anomaly"
        return None

    hits_payload = []
    for h in result.hits:
        hit_dict: dict[str, object] = {
            "primary_key": h.primary_key,
            "score": h.score,
            "weighted_score": h.weighted_score,
            "sources": {
                k: {
                    # A calibrated source's verdict evidence is its stored p-value.
                    **({} if v.conformal_p is None else {"conformal_p": v.conformal_p}),
                    "anomalous_count": v.anomalous_count,
                    "related_count": v.related_count,
                    # Graph and rule sources measure no geometry: no delta_norm to report.
                    **(
                        {}
                        if v.max_delta_norm is None
                        else {"max_delta_norm": round(v.max_delta_norm, 4)}
                    ),
                    "anomaly_intensity": None
                    if v.anomaly_intensity is None
                    else round(v.anomaly_intensity, 4),
                }
                for k, v in h.sources.items()
            },
        }
        interpretation = _interpret_hit(h)
        if interpretation is not None:
            hit_dict["interpretation"] = interpretation
        hits_payload.append(hit_dict)

    resp = {
        "home_line_id": result.home_line_id,
        "scoring": scoring,
        "threshold": threshold,
        "total_entities": result.total_entities,
        "total_flagged": result.total_flagged,
        "sources_summary": result.sources_summary,
        "hits": hits_payload,
    }
    interpretations = dedupe_text(hits_payload, "interpretation")
    if interpretations:
        resp["interpretations"] = interpretations
    source_patterns = dict.fromkeys(
        s.geometry_pattern_id or s.pattern_id for s in scanner._sources if s.key_type != "points"
    )
    calibration = {
        pid: state
        for pid in source_patterns
        if pid in sphere.patterns and (state := calibration_of(pid)) is not None
    }
    if calibration:
        resp["calibration"] = calibration
    return json.dumps(resp, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def composite_risk(
    primary_key: str,
    line_id: str | None = None,
) -> str:
    """Composite anomaly risk via Wilson harmonic-mean p-value on conformal p-values across all patterns.

    HMP is robust to positive dependence between patterns (multiple patterns
    firing on the same entity), which Fisher's method incorrectly assumed independent.

    Returns: combined_p (low = multi-pattern anomaly), n_patterns, per_pattern{},
    calibration keyed by pattern. Theta patterns: excluded="flagged_by_theta".
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.composite_risk(primary_key, line_id)
    _attach_per_pattern_calibration(result, result.get("per_pattern"))
    return json.dumps(sanitize_for_json(result), indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def composite_risk_batch(
    primary_keys: list[str],
    line_id: str | None = None,
) -> str:
    """Batch composite risk (harmonic-mean p-value) for multiple entities. Hard cap 200 keys.

    Returns: per-key combined_p and summary counts; calibration (once, keyed by pattern).
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.composite_risk_batch(primary_keys, line_id)
    merged: dict[str, Any] = {}
    for row in result.get("results", []):
        merged.update(row.get("per_pattern") or {})
    _attach_per_pattern_calibration(result, merged)
    return json.dumps(sanitize_for_json(result), indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def combine_anomaly_pvalues(
    pattern_id: str,
    detectors: list[str] | None = None,
    weights: dict[str, float] | None = None,
    sample_size: int | None = 10_000,
    top_n: int = 50,
) -> str:
    """Multi-detector anomaly consensus via Wilson harmonic-mean p-value.

    Calibrates each enabled detector to a per-entity p-value and combines
    them via harmonic-mean p (Wilson 2019), robust under positive dependence
    between detectors. Returns the ranked list ascending by HMP.

    Available detectors:

    * ``pattern_score`` — ``conformal_p`` (calibrated) or the in-sample tail rank of
      ``delta_norm`` (theta); always available
    * ``neighbor_contamination`` — graph-neighbour anomaly density
    * ``segment_shift`` — categorical-segment anomaly rate shift (Fisher exact)
    * ``trajectory_continuous`` — DTW distance vs population-median trajectory;
      opt-in (pass it in ``detectors``): reads the temporal history of the
      sampled entities
    * ``density_gap`` — local density-gap detector (currently aggregate-only;
      contributes no per-entity p-value because findings describe missing
      population, not per-entity attribution)

    Detectors that fail to produce a p-value for a given entity (no temporal
    solid for ``trajectory_continuous``, no string columns for
    ``segment_shift``, structurally aggregate ``density_gap``) count as no
    evidence (p = 1) for that entity: every entity is combined over the same
    family of detectors that produced a value in the call.

    Args:
        pattern_id: Pattern to score.
        detectors: Subset of detector names to include. ``None`` enables the
            default set (every detector except the opt-in ``trajectory_continuous``).
        weights: Per-detector weight; defaults to uniform over the call's
            detector family.
        sample_size: Cap on geometry rows used per detector. Default 10_000.
        top_n: Maximum entries returned in the ranked list. Default 50.

    Returns:
        ``{results: [{primary_key, hmp, p_per_detector, rank}]}`` ascending by
        ``hmp``. ``p_per_detector`` only contains detectors that produced a
        valid p-value for the entity. Also ``calibration`` of the pattern.
    """
    _require_navigator()
    nav = _state["navigator"]
    kwargs: dict[str, Any] = {
        "sample_size": sample_size,
        "top_n": top_n,
    }
    if detectors is not None:
        kwargs["detectors"] = tuple(detectors)
    if weights is not None:
        kwargs["weights"] = weights
    try:
        result = nav.combine_anomaly_pvalues(pattern_id, **kwargs)
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc)}, indent=2)
    out = attach_calibration({"results": sanitize_for_json(result)}, pattern_id)
    return json.dumps(out, indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def classify_detector_consensus(
    pattern_id: str,
    detectors: list[str] | None = None,
    sample_size: int | None = 10_000,
    top_n: int = 50,
    anomaly_threshold: float = 0.01,
    normal_threshold: float = 0.5,
) -> str:
    """Categorical multi-detector consensus typology — investigator-actionable
    alternative to the scalar HMP ranking from ``combine_anomaly_pvalues``.

    Where ``combine_anomaly_pvalues`` collapses per-detector evidence to a single
    HMP score, this surfaces the *pattern of agreement* between detectors as a
    categorical label. Two detectors firing in opposite directions ("anomalous
    globally but normal in segment") reveals something the combined HMP score
    hides.

    Each detector's per-entity p-value votes "anomalous" below ``anomaly_threshold``
    (default 0.01), "normal" above ``normal_threshold`` (default 0.5), and abstains
    in between. The pattern's own detector (``pattern_score``) votes "anomalous"
    exactly when the entity is flagged. ``segment_shift`` scores the entity's
    segment, so it can support an anomaly but never votes "normal" (it abstains).
    Per-entity classification:

    * ``mixed_signal`` — at least one detector flags anomaly AND at least one
      flags normal. **Most actionable**: this is the hidden-mule /
      legitimate-but-extreme surface where detectors disagree on the same entity.
    * ``anomalous_consensus`` — at least two detectors agree on anomaly, no
      detector disagrees. Clear investigation target.
    * ``single_detector_signal`` — exactly one detector fires (in either
      direction). Needs corroboration before acting.
    * ``normal_consensus`` — at least two detectors agree on normal. Deprioritise.
    * ``insufficient_data`` — zero detectors fire on this entity.

    Sort priority: ``mixed_signal`` > ``anomalous_consensus`` >
    ``single_detector_signal`` > ``normal_consensus`` > ``insufficient_data``.
    Within each class, entries are sorted by HMP ascending so the most-anomalous
    mixed signals surface first.

    Args:
        pattern_id: Pattern to score.
        detectors: Subset of detector names to include. ``None`` enables the
            default set of ``combine_anomaly_pvalues`` (every detector except the
            opt-in ``trajectory_continuous``).
        sample_size: Cap on geometry rows scored. Default 10_000.
        top_n: Maximum entries returned. Default 50.
        anomaly_threshold: lower band edge. ``p < anomaly_threshold`` flags
            clear anomaly. Default 0.01.
        normal_threshold: upper band edge. ``p > normal_threshold`` flags clear
            normal. Default 0.5. Must be > anomaly_threshold.

    Returns:
        ``{results: [...]}``, ranked, of ``{primary_key, classification, anomalous_detectors,
        normal_detectors, n_detectors_fired, hmp, p_per_detector, rank}``.
        ``rank`` is position in the returned list (priority + HMP combined),
        not raw HMP rank. Also ``calibration`` of the pattern.
    """
    _require_navigator()
    nav = _state["navigator"]
    kwargs: dict[str, Any] = {
        "sample_size": sample_size,
        "top_n": top_n,
        "anomaly_threshold": anomaly_threshold,
        "normal_threshold": normal_threshold,
    }
    if detectors is not None:
        kwargs["detectors"] = tuple(detectors)
    try:
        result = nav.classify_detector_consensus(pattern_id, **kwargs)
    except GDSNavigationError as exc:
        return json.dumps({"error": str(exc)}, indent=2)
    out = attach_calibration({"results": sanitize_for_json(result)}, pattern_id)
    return json.dumps(out, indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def check_anomaly_batch(
    primary_keys: list[str],
    pattern_id: str,
    line_id: str | None = None,
) -> str:
    """Check anomaly status for multiple entities in one call (stateless read). Hard cap 500 keys.

    Returns: is_anomaly (the stored flag) and score_rank_pct per key, anomalous_count,
    recall_if_all_bad, calibration.
    """
    _require_navigator()
    if len(primary_keys) > 500:
        return json.dumps({"error": "Maximum 500 keys per call. Paginate for larger sets."})

    _state["navigator"]
    reader = _state["session"]._reader
    sphere = _state["sphere"]._sphere
    pattern = sphere.patterns[pattern_id]
    version = pattern.version

    # Read geometry for requested keys — uses Lance BTREE index
    geo = reader.read_geometry(
        pattern_id,
        version,
        point_keys=primary_keys,
        columns=["primary_key", "is_anomaly", "score_rank_pct"],
    )

    # Build result map
    results = []
    found_keys = set()
    for i in range(geo.num_rows):
        pk = geo["primary_key"][i].as_py()
        found_keys.add(pk)
        results.append(
            {
                "primary_key": pk,
                "is_anomaly": bool(geo["is_anomaly"][i].as_py()),
                "score_rank_pct": (
                    None if (pct := geo["score_rank_pct"][i].as_py()) is None else round(pct, 2)
                ),
            }
        )

    # Report keys not found in geometry
    missing = [k for k in primary_keys if k not in found_keys]
    anomalous_count = sum(1 for r in results if r["is_anomaly"])

    out = {
        "pattern_id": pattern_id,
        "total_requested": len(primary_keys),
        "total_found": len(results),
        "anomalous_count": anomalous_count,
        "recall_if_all_bad": round(anomalous_count / max(len(primary_keys), 1), 4),
        "missing_keys": missing[:20] if missing else [],
        "results": results,
    }
    return json.dumps(attach_calibration(out, pattern_id), indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def explain_anomaly(
    primary_key: str,
    pattern_id: str,
) -> str:
    """Why is primary_key flagged in pattern_id? Structured explanation.

    Every pattern: severity is normal iff the stored is_anomaly is false; also calibration (the entity's own scope, n_ref).
    Calibrated patterns (non-empty score_dims): severity (low|medium|high|extreme by conformal_p against the alarm budget alpha = 1 - anomaly_percentile/100), conformal_p, anomaly_score, delta_norm (shape-space, reference only); when not normal also bits (= -log2 conformal_p), axes ({axis: {rank, bits}}, bits sum to bits) and top_dimensions (`{dim, z, bits, pct_of_total}`, z = rank-Gaussian coordinate, bits sum to axes.mahal.bits; zero-share dims omitted); reliability_flags, temporal_slices, reputation.
    Other patterns: severity, witness set, repair set, top dimensions (`{dim, kind, delta, pct_of_total}`: percent of `delta_norm²`, the metric behind `is_anomaly`; zero-share dims omitted), temporal context, reputation, composite risk; no conformal_p.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.explain_anomaly(primary_key, pattern_id)
    _drop_zero_share_dims(result)
    attach_calibration(result, pattern_id)
    scope_calibration_to_entity(result, pattern_id, result.get("score_group"))
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_diverse_explanations(
    primary_key: str,
    pattern_id: str,
    n_hypotheses: int = 3,
    min_contribution_share: float = 0.10,
    validate: bool = False,
) -> str:
    """K diverse hypotheses for why an entity is anomalous.

    Hypotheses are strict disjoint — each dim appears in at most one
    hypothesis. A dim's contribution is its share of `delta_norm²` (the
    metric behind `is_anomaly`, same as `explain_anomaly.top_dimensions`).
    The greedy adds dims to a hypothesis until joint contribution meets
    `min_contribution_share`, then moves to the next.
    When remaining mass can't meet the floor, fewer hypotheses are
    emitted with `degraded_reason="insufficient_diverse_mass"` — the
    correct semantic for single-dim-driven entities (no alternative
    diverse explanation exists).

    Use after `explain_anomaly` to broaden investigation paths when the
    single ranking is not enough — e.g. when
    `reliability_flags.single_dim_driven` is True and you want to know
    "what else is going on" beyond the dominant dim. `validate=True`
    opt-in: each hypothesis is confirmed by overriding its dims to their
    population mean via `simulate_dimension_change` and checking whether
    the stored verdict clears (`simulate_dimension_change`'s `is_anomaly_after`).

    Args:
        primary_key: entity id to explain.
        pattern_id: pattern the entity belongs to.
        n_hypotheses: requested K diverse hypotheses. Default 3.
        min_contribution_share: per-hypothesis joint share floor as a
            fraction (0.0-1.0; 0.10 = 10%, while `joint_contribution_pct`
            reports percent 0-100). Hypotheses below this floor are dropped,
            which drives the graceful degradation. Default 0.10.
        validate: when True, each hypothesis is validated by
            `simulate_dimension_change` (override dims to mu; on a calibrated
            pattern each score dimension is set to its reference median instead,
            and the validation block adds conformal_p_after_override). Default False.

    Returns: `{primary_key, pattern_id, delta_norm, theta_norm (theta patterns
    only), n_hypotheses_requested, n_hypotheses_returned, hypotheses (list of
    {hypothesis_id, dim_labels, joint_contribution_pct, narrative,
    validation?}), diversity_score (float or null), degraded_reason
    (str or null)}`. `diversity_score` is the mean pairwise
    `(1 - Jaccard)` over hypothesis dim sets; null when fewer than two
    hypotheses are returned (no pair to compare). Invalid input returned
    as `{"error": ..., "primary_key": ...}` JSON. With `validate=True` also
    calibration.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.find_diverse_explanations(
            primary_key,
            pattern_id=pattern_id,
            n_hypotheses=n_hypotheses,
            min_contribution_share=min_contribution_share,
            validate=validate,
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})
    if _is_calibrated(pattern_id):
        result.pop("theta_norm", None)
    if validate:
        attach_calibration(result, pattern_id)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def assess_anomaly_certainty(
    primary_key: str,
    pattern_id: str,
    perturbation_alphas: list[float] | None = None,
) -> str:
    """How sure can I be that primary_key is (or is not) anomalous in pattern_id? One certainty verdict before opening a case.

    Composes explain_anomaly, get_entity_geometry_meta (boundary band), a stability sweep over perturbation_alphas (default [0.005, 0.01, 0.05]; a direct lookup, no sampling), the pattern's calibration contract (calibration_stale = status not "ok") and cross_pattern_profile. certainty_verdict is certainty about the classification, not about anomaly status: a confidently normal entity also gets "high".
    Sweep (calibrated patterns): the stored is_anomaly at the budget alpha, conformal_p <= alpha elsewhere; an alpha below 2/(n_ref+1) it misses is null and dropped; the whole sweep is null on a theta pattern, whose verdict leaves stability out.
    Anomalous: stable at every alpha, not single_dim_driven, not near_data_boundary, not calibration_stale -> "high"; stable at no alpha, or single-dim-driven and near the boundary -> "contested"; stable at every alpha but held back by a flag -> "medium"; stable at one of several -> "low"; otherwise "medium". Normal: not near the boundary and not stale -> "high"; near the boundary -> "low"; else "medium". The boundary band and the full rule: tools.md.
    Returns: is_anomalous, certainty_verdict, certainty_score (0-1), conformal_p, signed_confidence, stability_across_alphas, reliability_flags, cross_pattern_consistency, rationale, recommended_next_steps, steps_status ({ok, error} per step), calibration.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]

    if perturbation_alphas is None:
        perturbation_alphas = [0.005, 0.01, 0.05]
    if not perturbation_alphas:
        raise ValueError("perturbation_alphas must name at least one alpha")

    steps_status: dict[str, dict[str, Any]] = {}
    result: dict[str, Any] = {
        "primary_key": primary_key,
        "pattern_id": pattern_id,
    }

    # Step 1: stored geometry meta (delta_norm + is_anomaly + score_rank_pct)
    try:
        geo_meta = nav.get_entity_geometry_meta(primary_key, pattern_id)
        is_anomalous = bool(geo_meta["is_anomaly"])
        delta_norm = float(geo_meta["delta_norm"])
        steps_status["entity_geometry"] = {"ok": True}
    except (KeyError, GDSNavigationError, ValueError) as exc:
        return json.dumps(
            {
                "error": str(exc),
                "primary_key": primary_key,
                "pattern_id": pattern_id,
            },
            indent=2,
        )

    result["is_anomalous"] = is_anomalous

    # Step 2: explain_anomaly → conformal_p, signed_confidence, reliability flags,
    # top dimension driver
    conformal_p: float | None = None
    signed_confidence: float | None = None
    single_dim_driven = False
    explanation_payload: dict[str, Any] = {}
    try:
        explanation_payload = nav.explain_anomaly(primary_key, pattern_id)
        cp = explanation_payload.get("conformal_p")
        if cp is not None:
            try:
                cp_f = float(cp)
                conformal_p = cp_f if math.isfinite(cp_f) else None
            except (TypeError, ValueError):
                conformal_p = None
        sc = explanation_payload.get("signed_confidence")
        if sc is not None:
            try:
                sc_f = float(sc)
                signed_confidence = sc_f if math.isfinite(sc_f) else None
            except (TypeError, ValueError):
                signed_confidence = None
        rel_flags = explanation_payload.get("reliability_flags") or {}
        single_dim_driven = bool(rel_flags.get("single_dim_driven", False))
        steps_status["explain_anomaly"] = {"ok": True}
    except (GDSNavigationError, ValueError, KeyError) as exc:
        steps_status["explain_anomaly"] = {"ok": False, "error": str(exc)}

    # Step 3: near_data_boundary — conformal_p near the alarm budget on a
    # calibrated pattern (theta is not its boundary), theta_norm band otherwise
    near_data_boundary = False
    calibrated = False
    budget = 0.0
    try:
        sphere = _state["sphere"]._sphere
        pattern = sphere.patterns[pattern_id]
        calibrated = bool(getattr(pattern, "score_dims", None))
        if calibrated:
            budget = verdict_rule.budget_alpha(pattern.anomaly_percentile)
            if conformal_p is not None:
                near_data_boundary = bool(0.5 * budget <= conformal_p <= 2.0 * budget)
        else:
            # The θ the stored verdict was taken against (the row's group θ).
            theta_norm = nav._row_theta_norm(pattern, primary_key)
            if theta_norm > 0.0:
                near_data_boundary = bool(0.8 * theta_norm <= delta_norm <= 1.2 * theta_norm)
        steps_status["boundary_band"] = {"ok": True}
    except (KeyError, AttributeError, ValueError) as exc:
        steps_status["boundary_band"] = {"ok": False, "error": str(exc)}

    # Step 4: stability across alphas — only on a calibrated pattern, where the
    # verdict is conformal_p against the budget. At the budget itself the answer
    # is the stored flag; at other alphas the stored (float32) conformal_p is
    # compared in float32. A direct primary_key lookup, never a sampled scan.
    # On a theta pattern there is no conformal decision to sweep: the sweep is
    # null and the verdict below leaves stability out (the theta band above is
    # its fragility signal).
    # An alpha below the resolution floor 2 / (n_ref + 1) (the smallest p a
    # fitted member reaches) flags nobody: unless the row's own p reaches it,
    # it is unresolved (None) and leaves the count. The budget never is.
    calibration = calibration_of(pattern_id)
    n_ref = (calibration or {}).get("n_ref")
    floor = 2.0 / (n_ref + 1) if isinstance(n_ref, int) and n_ref > 0 else 0.0
    stability_across_alphas: dict[str, bool | None] | None = None
    n_alphas = len(perturbation_alphas)
    stability_count = n_alphas
    unresolved: list[float] = []
    if calibrated:
        stability_across_alphas = {}
        stability_count = 0
        for alpha in perturbation_alphas:
            stable = verdict_rule.stable_at_alpha(
                is_anomaly=is_anomalous,
                conformal_p=conformal_p,
                alpha=float(alpha),
                budget=budget,
            )
            at_budget = abs(float(alpha) - budget) <= 1e-12
            if not stable and not at_budget and float(alpha) < floor:
                unresolved.append(float(alpha))
                stability_across_alphas[str(alpha)] = None
                continue
            stability_across_alphas[str(alpha)] = bool(stable)
            if stable:
                stability_count += 1
        n_alphas -= len(unresolved)
        if n_alphas == 0:
            # Nothing resolvable to sweep: stability is left out, as on a theta pattern.
            stability_count = n_alphas = 1
        if conformal_p is None:
            steps_status["stability_sweep"] = {
                "ok": False,
                "error": "conformal_p unavailable — only the budget alpha is known",
            }
        else:
            steps_status["stability_sweep"] = {"ok": True}

    # Step 5: calibration staleness from the pattern's calibration contract
    calibration_stale = calibration is not None and calibration["status"] != "ok"

    # Step 6: cross-pattern consistency via cross_pattern_profile
    n_other_patterns_anomalous = 0
    consistent_classification = False
    try:
        profile = nav.cross_pattern_profile(primary_key)
        signals = profile.get("signals", {}) or {}
        other_anomalous = 0
        other_total = 0
        for pat_id, sig in signals.items():
            if pat_id == pattern_id:
                continue
            other_total += 1
            if bool(sig.get("is_anomaly", False)):
                other_anomalous += 1
        n_other_patterns_anomalous = other_anomalous
        # Consistent if at least one other pattern agrees on classification.
        if is_anomalous:
            consistent_classification = bool(other_anomalous >= 1)
        else:
            consistent_classification = bool(
                other_total >= 1 and (other_total - other_anomalous) >= 1
            )
        steps_status["cross_pattern_consistency"] = {"ok": True}
    except (GDSNavigationError, ValueError, KeyError) as exc:
        steps_status["cross_pattern_consistency"] = {"ok": False, "error": str(exc)}

    # Verdict derivation — deterministic table per docstring.
    if is_anomalous:
        if stability_count == 0 or (single_dim_driven and near_data_boundary):
            verdict = "contested"
        elif (
            stability_count == n_alphas
            and not single_dim_driven
            and not near_data_boundary
            and not calibration_stale
        ):
            verdict = "high"
        elif stability_count == n_alphas:
            # Stable at every alpha; only a flag held it back from "high".
            verdict = "medium"
        elif stability_count == 1:
            verdict = "low"
        else:
            verdict = "medium"
    else:
        if not near_data_boundary and not calibration_stale:
            verdict = "high"
        elif near_data_boundary:
            verdict = "low"
        else:
            verdict = "medium"

    # certainty_score in [0.0, 1.0] — composed from the same five signals.
    # Anomalous path: stability is the dominant signal (every alpha → +0.6),
    # reliability flags subtract, calibration staleness subtracts, cross-
    # pattern agreement adds a small bonus.
    if is_anomalous:
        score = 0.6 * (stability_count / n_alphas)
        if not single_dim_driven:
            score += 0.15
        if not near_data_boundary:
            score += 0.15
        if not calibration_stale:
            score += 0.05
        if consistent_classification:
            score += 0.05
    else:
        # Normal entity certainty: starts high if not near boundary, deducts
        # if boundary / calibration stale, small bonus for cross-pattern agreement.
        score = 0.7
        if near_data_boundary:
            score -= 0.4
        if calibration_stale:
            score -= 0.1
        if consistent_classification:
            score += 0.1
    certainty_score = max(0.0, min(1.0, float(score)))

    # Rationale + next steps
    fired: list[str] = []
    if single_dim_driven:
        fired.append("single dim drives the anomaly mass")
    if near_data_boundary:
        fired.append(
            "conformal_p sits inside [alpha/2, 2·alpha] of the alarm budget"
            if calibrated
            else "delta_norm sits inside [0.8·theta, 1.2·theta] boundary band"
        )
    if calibration_stale and calibration is not None:
        fired.append(f"calibration status is {calibration['status']}")
    if is_anomalous and stability_count < n_alphas:
        fired.append(
            f"FDR-sweep stability {stability_count}/{n_alphas} — conformal_p exceeds "
            "the tighter swept alphas"
        )
    # Cross-pattern agreement only adds a bonus to the score; it never moves the
    # verdict, so it is a note, not a reason.
    notes: list[str] = []
    if not consistent_classification:
        notes.append(
            "cross-pattern signals disagree on classification "
            f"({n_other_patterns_anomalous} of the other patterns flag it)"
        )

    if unresolved:
        fired.append(
            f"alphas {sorted(unresolved)} sit below the resolution floor 2/(n_ref+1) = "
            f"{floor:.4g} and are left out of the sweep"
        )
    if not fired and notes:
        rationale = f"Verdict '{verdict}': no check holds it back."
    elif not fired:
        rationale = (
            f"All {len(steps_status)} certainty checks agree on the "
            f"'{'anomalous' if is_anomalous else 'normal'}' classification."
        )
    else:
        rationale = f"Verdict '{verdict}' driven by: " + "; ".join(fired) + "."
    if notes:
        rationale += " Note: " + "; ".join(notes) + "."

    recommended_next_steps: list[str] = []
    if verdict == "high":
        recommended_next_steps.append(
            "Treat the classification as reliable; proceed to "
            + ("typology / investigation" if is_anomalous else "next entity")
        )
    elif verdict == "contested":
        recommended_next_steps.append(
            "Call find_diverse_explanations (full profile) to surface alternative "
            "hypotheses before acting"
        )
        if single_dim_driven:
            recommended_next_steps.append(
                "Inspect the dominant dim for data-quality artefacts "
                "(saturated counter, capped value)"
            )
    else:  # low / medium
        if is_anomalous:
            recommended_next_steps.append(
                "Corroborate with passive_scan or a second pattern before opening a case"
            )
        else:
            recommended_next_steps.append(
                "Re-check after recalibration; current verdict is fragile"
            )
        if near_data_boundary:
            recommended_next_steps.append(
                "Run check_anomaly_batch (full profile) on neighbouring boundary entities "
                "to gauge local calibration sensitivity"
            )

    result.update(
        {
            "certainty_verdict": verdict,
            "certainty_score": round(certainty_score, 4),
            # A theta pattern's verdict is not a p-value: no conformal_p there.
            **({"conformal_p": conformal_p} if calibrated and conformal_p is not None else {}),
            "signed_confidence": signed_confidence,
            "stability_across_alphas": stability_across_alphas,
            "reliability_flags": {
                "single_dim_driven": single_dim_driven,
                "near_data_boundary": near_data_boundary,
                "calibration_stale": calibration_stale,
            },
            "cross_pattern_consistency": {
                "n_other_patterns_anomalous": int(n_other_patterns_anomalous),
                "consistent_classification": consistent_classification,
            },
            "rationale": rationale,
            "recommended_next_steps": recommended_next_steps,
            "steps_status": steps_status,
        }
    )
    if calibration is not None:
        result["calibration"] = calibration
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def consensus_classification(
    primary_key: str,
    pattern_id: str,
    sample_size: int | None = 10_000,
) -> str:
    """Do my detectors agree on primary_key, or is it a single-detector hit / mixed-signal mule? Single-entity view of classify_detector_consensus.

    Scores the population (sample_size rows, default 10000, None = all; the focal entity is always scored) and routes primary_key's row. pattern_id needs >= 2 patterns on its entity line.
    Returns: found (false, with a note, only when the entity has no geometry row), classification (mixed_signal | anomalous_consensus | single_detector_signal | normal_consensus | insufficient_data), anomalous_detectors / normal_detectors / borderline_detectors, n_detectors_fired, hmp, p_per_detector, population_rank, interpretation, recommended_next_steps, calibration.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]

    try:
        # top_n forced high so a scored entity is never lost to list truncation;
        # the population sweep still returns at most the scored-sample size.
        ranked = nav.classify_detector_consensus(
            pattern_id,
            sample_size=sample_size,
            top_n=1_000_000,
            include_keys=[primary_key],
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps(
            {"error": str(exc), "primary_key": primary_key, "pattern_id": pattern_id},
            indent=2,
        )

    focal: dict[str, Any] | None = None
    for entry in ranked:
        if entry.get("primary_key") == primary_key:
            focal = entry
            break

    if focal is None:
        note = (
            f"Entity {primary_key!r} was not scored — it does not exist in this "
            "pattern, or has no geometry row."
        )
        return json.dumps(
            sanitize_for_json(
                {
                    "primary_key": primary_key,
                    "pattern_id": pattern_id,
                    "found": False,
                    "classification": None,
                    "note": note,
                }
            ),
            indent=2,
            default=json_default,
        )

    classification = focal.get("classification")
    anomalous = focal.get("anomalous_detectors", []) or []
    normal = focal.get("normal_detectors", []) or []
    borderline = focal.get("borderline_detectors", []) or []

    # Routing — the agent-correctness payoff. Each classification maps to a
    # distinct next action, so a single-detector hit is never mistaken for a
    # consensus target.
    interpretation_by_class: dict[str | None, str] = {
        "mixed_signal": (
            "Detectors genuinely disagree — at least one flags this entity "
            "anomalous while at least one flags it normal. This is the "
            "hidden-mule / legitimate-but-extreme surface; the entity looks "
            "different under different lenses."
        ),
        "anomalous_consensus": (
            "Two or more detectors agree this entity is anomalous and none "
            "call it normal — a clear, corroborated investigation target."
        ),
        "single_detector_signal": (
            "Exactly one detector lands clearly on either side; the rest are "
            "borderline or did not fire. Needs corroboration before acting — "
            "a lone detector is the weakest evidence class."
        ),
        "normal_consensus": (
            "Two or more detectors agree this entity is normal and none flag "
            "it — safe to deprioritise."
        ),
        "insufficient_data": (
            "No detector landed clearly on either side of its band; the "
            "entity sits in the borderline zone for every available detector."
        ),
    }
    interpretation = interpretation_by_class.get(
        classification,
        f"Unrecognised classification {classification!r}.",
    )

    recommended_next_steps: list[str] = []
    if classification == "mixed_signal":
        recommended_next_steps.append(
            "Call cross_pattern_profile and inspect which detector dissents — "
            "the disagreeing lens often names the concealment mechanism"
        )
        recommended_next_steps.append(
            "Run explain_anomaly on the anomalous detector's pattern to surface "
            "the driving dimensions"
        )
    elif classification == "anomalous_consensus":
        recommended_next_steps.append(
            "Proceed to typology / investigation — the consensus is strong"
        )
    elif classification == "single_detector_signal":
        recommended_next_steps.append(
            "Corroborate with passive_scan or a second pattern before opening a case"
        )
    elif classification == "normal_consensus":
        recommended_next_steps.append("Deprioritise; move to the next entity")
    else:  # insufficient_data
        recommended_next_steps.append(
            "Widen the detector set or recalibrate — no detector currently resolves this entity"
        )

    result = {
        "primary_key": primary_key,
        "pattern_id": pattern_id,
        "found": True,
        "classification": classification,
        "anomalous_detectors": anomalous,
        "normal_detectors": normal,
        "borderline_detectors": borderline,
        "n_detectors_fired": focal.get("n_detectors_fired"),
        "hmp": focal.get("hmp"),
        "p_per_detector": focal.get("p_per_detector", {}),
        "population_rank": focal.get("rank"),
        "interpretation": interpretation,
        "recommended_next_steps": recommended_next_steps,
    }
    attach_calibration(result, pattern_id)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def calibration_drift_report(
    pattern_id: str,
    calibration_a: int | None = None,
    calibration_b: int | None = None,
    top_n: int = 10,
) -> str:
    """Agent-correctness composer — did this pattern's calibration drift enough to distrust cross-epoch reasoning.

    Wraps ``compare_calibrations`` and adds a threshold judgment the raw tool
    does not: a ``drift_verdict`` over ``overall_drift_rms`` (RMS centroid shift
    in σ units per dimension) plus a routing recommendation. Use before
    comparing anomaly verdicts across two calibration epochs — significant μ/σ/θ
    drift means a "still anomalous" / "no longer anomalous" comparison is
    measuring recalibration, not the entity.

    For the raw per-dimension μ/σ/θ table without an interpreted verdict, use
    ``compare_calibrations`` instead.

    Required:
      - pattern_id (str): pattern to inspect.

    Optional:
      - calibration_a (int | None, default None): starting epoch
        (None → second-to-last on disk).
      - calibration_b (int | None, default None): ending epoch
        (None → latest on disk).
      - top_n (int, default 10): number of top-drifted dimensions to surface.

    Returns: JSON dict with pattern_id, calibration_a, calibration_b,
    overall_drift_rms, drift_verdict (``"stable"`` rms < 0.10, ``"moderate"``
    0.10 ≤ rms < 0.30, ``"significant"`` rms ≥ 0.30), top_drifted (per-dim
    drift, sorted by |μ shift| desc), schema_hash, population_size_from,
    population_size_to, interpretation, recommended_next_steps. Invalid input
    (equal epochs, schema mismatch, single epoch) returned as
    ``{"error": ..., "pattern_id": ...}``. Strict-JSON sanitised
    (±inf/NaN → null).
    """  # noqa: E501
    from dataclasses import asdict

    _require_navigator()
    nav = _state["navigator"]
    try:
        report = nav.compare_calibrations(
            pattern_id,
            v_from=calibration_a,
            v_to=calibration_b,
            top_n=top_n,
            verbose=False,
        )
    except (GDSNavigationError, CalibrationNotFoundError, ValueError) as exc:
        return json.dumps(
            {"error": str(exc), "pattern_id": pattern_id},
            indent=2,
        )

    rms = float(report.overall_drift_rms)
    if rms < 0.10:
        verdict = "stable"
        interpretation = (
            f"Overall drift {rms:.3f} σ/dim is below the recalibration trigger "
            "— cross-epoch anomaly verdicts are comparable; differences reflect "
            "the entity, not the coordinate system."
        )
        recommended_next_steps = [
            "Cross-epoch comparison is safe; proceed to compare entity verdicts"
        ]
    elif rms < 0.30:
        verdict = "moderate"
        interpretation = (
            f"Overall drift {rms:.3f} σ/dim is moderate — some dimensions moved "
            "materially; treat cross-epoch verdicts on the top-drifted "
            "dimensions with caution."
        )
        recommended_next_steps = [
            "Inspect top_drifted dimensions before trusting cross-epoch "
            "verdicts on those dimensions"
        ]
    else:
        verdict = "significant"
        interpretation = (
            f"Overall drift {rms:.3f} σ/dim exceeds the recalibration trigger — "
            "the coordinate system shifted substantially between epochs. A "
            "'still anomalous' / 'no longer anomalous' comparison is dominated "
            "by recalibration, not by the entity."
        )
        recommended_next_steps = [
            "Do not compare anomaly verdicts across these epochs as if the "
            "coordinate system were fixed",
            "Use decompose_drift to split per-entity change into intrinsic vs "
            "extrinsic (recalibration-driven) components",
        ]

    result = {
        "pattern_id": report.pattern_id,
        "calibration_a": report.v_from,
        "calibration_b": report.v_to,
        "overall_drift_rms": round(rms, 4),
        "drift_verdict": verdict,
        "schema_hash": report.schema_hash,
        "population_size_from": report.population_size_from,
        "population_size_to": report.population_size_to,
        "top_drifted": [asdict(d) for d in report.top_drifted],
        "interpretation": interpretation,
        "recommended_next_steps": recommended_next_steps,
    }
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def diverse_explanations(
    primary_key: str,
    pattern_id: str,
    k: int = 3,
    min_contribution_share: float = 0.10,
) -> str:
    """Agent-correctness composer — is this anomaly one robust multi-cause story or one fragile single-dim artifact.

    Wraps ``find_diverse_explanations`` with counterfactual validation forced ON
    and adds a synthesis the raw tool does not: a ``robustness_verdict`` that
    reads the per-hypothesis counterfactual results into a single judgment.
    Each hypothesis is replayed by overriding its dims to the population mean (to
    the reference median on a calibrated pattern) and checking whether the stored
    verdict clears.
    Use to escape single-explanation tunnel vision: a multi-dim anomaly
    confirmed by several independent counterfactuals is robust; one that no
    counterfactual clears is fragile and likely a data-quality artifact.

    For the raw hypotheses + validation blocks without a synthesised verdict, or
    to opt out of counterfactual validation, use ``find_diverse_explanations``.

    Required:
      - primary_key (str): anomalous entity to explain.
      - pattern_id (str): pattern whose geometry holds the entity row.

    Optional:
      - k (int, default 3): number of diverse hypotheses requested.
      - min_contribution_share (float, default 0.10): per-hypothesis joint-share
        floor as a fraction in [0, 1] (0.10 = 10%; joint_contribution_pct
        reports percent 0-100); hypotheses below it are dropped (drives
        graceful degradation for single-dim-driven entities).

    Returns: JSON dict with primary_key, pattern_id, delta_norm, theta_norm
    (theta patterns only), k_requested, n_hypotheses_returned, n_validated (hypotheses whose
    counterfactual cleared the anomaly flag), robustness_verdict
    (``"multi_cause_robust"`` ≥2 independent validated mechanisms,
    ``"single_cause"`` exactly 1 validated, ``"fragile"`` 0 validated or
    degraded single-dim, ``"insufficient_signal"`` no hypotheses), hypotheses
    (each with dim_labels, joint_contribution_pct, narrative, validation),
    diversity_score, degraded_reason, interpretation, recommended_next_steps,
    calibration. Invalid input returned as ``{"error": ..., "primary_key": ...}``.
    Strict-JSON sanitised (±inf/NaN → null).
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    try:
        raw = nav.find_diverse_explanations(
            primary_key,
            pattern_id=pattern_id,
            n_hypotheses=k,
            min_contribution_share=min_contribution_share,
            validate=True,
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps({"error": str(exc), "primary_key": primary_key})

    hypotheses = raw.get("hypotheses", []) or []
    # A hypothesis is "validated" when its counterfactual override neutralised
    # the anomaly flag. find_diverse_explanations attaches a validation block
    # carrying ``neutralizes_anomaly`` (True when overriding the hypothesis's
    # dims clears the stored verdict), or a
    # ``{"error": ...}`` block when the simulate call could not run.
    n_validated = 0
    for hyp in hypotheses:
        val = hyp.get("validation") or {}
        if bool(val.get("neutralizes_anomaly")):
            n_validated += 1

    n_returned = len(hypotheses)
    if n_returned == 0:
        verdict = "insufficient_signal"
        interpretation = (
            "No diverse hypothesis cleared the contribution floor — the "
            "anomaly mass is too concentrated or too diffuse to partition into "
            "independent explanations."
        )
        recommended_next_steps = ["Call explain_anomaly for the single ranked-dimension breakdown"]
    elif n_validated >= 2:
        verdict = "multi_cause_robust"
        interpretation = (
            f"{n_validated} independent hypotheses each counterfactually clear "
            "the anomaly flag — this is a robust multi-cause anomaly, not a "
            "single-dimension artifact. Multiple distinct mechanisms each "
            "suffice to explain the flag."
        )
        recommended_next_steps = [
            "Treat as a genuine multi-mechanism anomaly; document each "
            "validated hypothesis as a separate finding"
        ]
    elif n_validated == 1:
        verdict = "single_cause"
        interpretation = (
            "Exactly one hypothesis counterfactually clears the anomaly flag — "
            "the anomaly has a single dominant cause among the diverse cover."
        )
        recommended_next_steps = [
            "Focus the investigation on the one validated hypothesis's dimensions"
        ]
    else:  # n_validated == 0 with ≥1 hypothesis returned
        verdict = "fragile"
        interpretation = (
            "No hypothesis's counterfactual clears the anomaly flag — no single "
            "diverse subset explains the anomaly on its own. This is a fragile "
            "or diffuse signal; inspect for data-quality artifacts before "
            "acting."
        )
        recommended_next_steps = [
            "Inspect the dominant dimensions for data-quality artifacts "
            "(saturated counter, capped value)",
            "Corroborate with a second pattern via cross_pattern_profile before opening a case",
        ]

    result = {
        "primary_key": primary_key,
        "pattern_id": pattern_id,
        "delta_norm": raw.get("delta_norm"),
        **({} if _is_calibrated(pattern_id) else {"theta_norm": raw.get("theta_norm")}),
        "k_requested": k,
        "n_hypotheses_returned": n_returned,
        "n_validated": n_validated,
        "robustness_verdict": verdict,
        "hypotheses": hypotheses,
        "diversity_score": raw.get("diversity_score"),
        "degraded_reason": raw.get("degraded_reason"),
        "interpretation": interpretation,
        "recommended_next_steps": recommended_next_steps,
    }
    attach_calibration(result, pattern_id)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def theta_sensitivity_report(
    pattern_id: str,
    version: int | None = None,
) -> str:
    """Agent-correctness composer — is it safe to move this pattern's anomaly threshold.

    Wraps ``theta_sensitivity`` and adds a threshold judgment the raw tool does
    not: a ``recalibration_safety`` verdict derived from the stable-band /
    cliff structure of the per-percentile theta sweep. Answers "if I nudge
    ``anomaly_percentile``, does the threshold scale smoothly or fall off a
    cliff?" directly, instead of leaving the agent to interpret raw band/cliff
    lists. Use before any recalibration move to know whether the population the
    pattern flags is stable to small percentile changes.

    For the raw per-percentile sweep + band + cliff lists without an interpreted
    verdict, use ``theta_sensitivity``.

    Required:
      - pattern_id (str): pattern to inspect.

    Optional:
      - version (int | None, default None): calibration epoch
        (None → latest on disk).

    Returns: JSON dict with pattern_id, calibration_epoch, population_size,
    recalibration_safety (``"safe"`` a stable band exists and no cliffs,
    ``"caution"`` a stable band exists but cliffs exist elsewhere, ``"unsafe"``
    no stable band — every percentile step shifts theta ≥30%), n_cliffs,
    stable_band, cliffs, theta_sensitivity (per-percentile sweep),
    interpretation, recommended_next_steps, calibration. Theta patterns only:
    on a calibrated pattern returns an error that points to
    ``anomaly_percentile`` and ``assess_anomaly_certainty``. ``ValueError`` (calibration epoch
    lacks the theta_sensitivity field — pre-diagnostic sphere needs a rebuild —
    or no epochs on disk) returned as ``{"error": ..., "pattern_id": ...}``.
    Strict-JSON sanitised (±inf/NaN → null).
    """
    _require_navigator()
    refusal = _refuse_theta_sweep("theta_sensitivity_report", pattern_id)
    if refusal is not None:
        return refusal
    nav = _state["navigator"]
    try:
        report = nav.theta_sensitivity(pattern_id, version=version)
    except (GDSNavigationError, CalibrationNotFoundError, ValueError) as exc:
        return json.dumps(
            {"error": str(exc), "pattern_id": pattern_id},
            indent=2,
        )

    n_cliffs = int(report.n_cliffs)
    has_band = bool(report.stable_band_length > 0)
    if has_band and n_cliffs == 0:
        safety = "safe"
        interpretation = (
            "A contiguous stable band exists and no cliffs were found — moving "
            "the anomaly_percentile shifts the threshold smoothly. "
            "Recalibration is safe across the swept percentile range."
        )
        recommended_next_steps = ["Recalibration moves within the swept range are safe; proceed"]
    elif has_band:
        safety = "caution"
        interpretation = (
            f"A stable band exists but {n_cliffs} cliff(s) sit outside it — "
            "recalibration is safe inside the band but jumps the threshold by "
            "≥50% if it crosses a cliff boundary. Keep anomaly_percentile "
            "inside the stable band."
        )
        recommended_next_steps = [
            "Keep anomaly_percentile inside stable_band; avoid the cliff "
            "boundaries listed in cliffs[]"
        ]
    else:
        safety = "unsafe"
        interpretation = (
            "No stable band exists — every one-step percentile move shifts the "
            "threshold by ≥30%. The delta_norm distribution is heavy-tailed in "
            "this region; the population the pattern flags is sensitive to the "
            "exact percentile choice."
        )
        recommended_next_steps = [
            "Do not recalibrate by percentile without re-measuring the flagged "
            "population; the threshold is unstable",
            "Inspect the underlying delta_norm distribution for a heavy tail",
        ]

    result = {
        "pattern_id": report.pattern_id,
        "calibration_epoch": report.calibration_epoch,
        "population_size": report.population_size,
        "recalibration_safety": safety,
        "n_cliffs": n_cliffs,
        "stable_band": report.stable_band,
        "cliffs": report.cliffs,
        "theta_sensitivity": report.theta_sensitivity,
        "interpretation": interpretation,
        "recommended_next_steps": recommended_next_steps,
    }
    attach_calibration(result, pattern_id)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_conformance_violations(
    pattern_id: str,
    rule_id: str | None = None,
    severity_min: str = "low",
    top_n: int = 100,
) -> str:
    """Find entities violating declarative compliance rules.

    Reads the sidecar Lance dataset persisted by the builder when
    `conformance_rules:` is declared on the pattern in sphere.yaml.
    The rules are evaluated at build time vectorized through PyArrow
    expressions; this tool is a read-only Lance scan with filter
    pushdown — sub-second on real spheres.

    Use to surface entities that broke human-authored expectations.
    Conformance violations may or may not also be delta_norm anomalies
    — the two surfaces are independent. Combine via investigate_entity
    on top violators to drill into the geometric anomaly that may
    accompany the rule break.

    Returns {"error": ..., "pattern_id": ...} JSON when the
    pattern_id is unknown.

    Args:
        pattern_id: pattern declaring the conformance_rules.
        rule_id: filter to a single rule_id; null returns all rules.
        severity_min: filter to rules at this severity or higher;
            ranks are "low" < "medium" < "high" < "critical".
        top_n: cap on returned violations. Default 100.

    Returns: {pattern_id, n_violations, violations (list of
    {primary_key, rule_id, severity}), rules_evaluated, manifest
    (with rule_set_hash + evaluated_at + n_rules), warnings (e.g.
    rule_set_hash_mismatch if the sidecar was built against a
    different ruleset), follow_up}.
    """
    _require_navigator()
    nav = _state["navigator"]
    try:
        result = nav.find_conformance_violations(
            pattern_id,
            rule_id=rule_id,
            severity_min=severity_min,
            top_n=top_n,
        )
    except (GDSNavigationError, ValueError) as exc:
        return json.dumps({"error": str(exc), "pattern_id": pattern_id})
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def trace_root_cause(
    primary_key: str,
    pattern_id: str,
    max_depth: int = 2,
    max_branches: int = 3,
    hub_pop_limit: int = 50_000,
    contagion_min_threshold: float = 0.10,
    contagion_min_counterparties: int = 3,
    max_total_nodes: int = 50,
    edge_counterparty_top_n: int = 1,
    branches_enabled: list[str] | None = None,
) -> str:
    """Multi-hop root-cause DAG for an anomalous entity.

    Composes explain_anomaly + find_counterparties + contagion_score + π7 hub check
    into one bounded tree of evidence. Counterparty selection is sorted by anomaly
    (not transaction volume). Candidate branches are scored by unified severity
    ("normal" < "low" < "medium" < "high" < "extreme") and the top
    max_branches are kept — tree is priority-ordered, not FIFO.

    hub_pop_limit: skip hub branch when the pattern has more than this many entities
      (π7 is O(n)). Default 50_000.
    contagion_min_threshold: below this score, the contagion branch is not attached.
      Default 0.10. Set 0.0 to always attach when the entity has counterparties.
    max_total_nodes: hard cap on nodes expanded across the whole DAG. Default 50.

    Returns: {root, summary, hop_count, branches_explored, truncated, calibration}.
      - root.evidence.anomalous_cp_keys: list of anomalous counterparty primary keys
        when the contagion branch fires (up to 10 keys). Saves a follow-up call.
      - truncated=True iff at least one candidate was dropped because of max_branches
        OR max_total_nodes.
    Node roles: "root" | "edge_counterparty" | "hub" | "neighbor_contamination".
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.trace_root_cause(
        primary_key,
        pattern_id,
        max_depth=max_depth,
        max_branches=max_branches,
        hub_pop_limit=hub_pop_limit,
        contagion_min_threshold=contagion_min_threshold,
        contagion_min_counterparties=contagion_min_counterparties,
        max_total_nodes=max_total_nodes,
        edge_counterparty_top_n=edge_counterparty_top_n,
        branches_enabled=branches_enabled,
    )
    # Defensive sanitisation — trace_root_cause enriches nodes with
    # motif_potential sub-blocks and other navigator outputs. None currently
    # emits non-finite log-scale fields, but future enrichment (e.g.
    # inheriting log_score from score_motif) could, and the nested shape of
    # the DAG makes ad-hoc post-processing error-prone.
    attach_calibration(result, pattern_id)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def score_edge(
    from_key: str,
    to_key: str,
    pattern_id: str,
    include_ranking: bool = False,
) -> str:
    """Geometric anomaly score for a single edge (from_key → to_key).

    Formula: ||δ_from − δ_to||₂ × (1 / min(pair_tx_count, 1000)). High score
    means endpoints are structurally distant AND the pair is rare — classic
    AML layering signature. Complementary to entity-level delta_norm.

    By default this is the fast single-edge path: score_rank_pct and
    is_high_potential are null. Pass include_ranking=True to also compute this
    edge's population percentile — a full-population edge ranking that is much
    slower on large graphs.

    Returns: {score, delta_distance, pair_tx_count, effective_weight, interpretation}.
    """
    _require_navigator()
    nav = _state["navigator"]
    result = nav.edge_potential(from_key, to_key, pattern_id, include_ranking=include_ranking)
    if not include_ranking and isinstance(result, dict) and "error" not in result:
        result["ranking_note"] = (
            "score_rank_pct/is_high_potential omitted — pass include_ranking=True "
            "for the population percentile (slower on large graphs)."
        )
    return json.dumps(result, indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_high_potential_edges(
    pattern_id: str,
    top_n: int = 10,
    from_key: str | None = None,
    to_key: str | None = None,
    min_pair_count: int = 1,
) -> str:
    """Rank edges by geometric edge potential, highest first.

    top_n capped internally at 100 to avoid token overflow.
    from_key / to_key scope the ranking to edges touching one specific entity.
    min_pair_count filters out very rare one-off pairs — raise to 3+ on large
    edge tables where one-off pairs dominate by count.

    Returns: results[] of {from_key, to_key, score, delta_distance, pair_tx_count,
    score_rank_pct_global, is_high_potential} (+ score_rank_pct_in_filter when
    from_key / to_key / min_pair_count filter the ranking).
    """
    _require_navigator()
    navigator = _state["navigator"]
    capped_warning: str | None = None
    if top_n > 100:
        capped_warning = f"top_n={top_n} exceeds hard cap 100 — truncated."
        top_n = 100
    results = navigator.attract_edge_potential(
        pattern_id,
        top_n=top_n,
        from_key=from_key,
        to_key=to_key,
        min_pair_count=min_pair_count,
    )
    # score_rank_pct is the navigator's alias of score_rank_pct_global; copy the rows
    # (they are the navigator's cached ranking) without it.
    results = [
        {
            k: v
            for k, v in r.items()
            if not (k == "score_rank_pct" and v == r.get("score_rank_pct_global"))
        }
        for r in results
    ]
    output: dict[str, Any] = {
        "pattern_id": pattern_id,
        "count": len(results),
        "results": results,
    }
    if capped_warning:
        output["capped_warning"] = capped_warning
    return json.dumps(output, indent=2, default=json_default)


def _truncate_motif_instance(inst: dict[str, Any], threshold: int = 50) -> dict[str, Any]:
    """Cap ``edges`` and ``breakdown`` at the top ``threshold`` contributors.

    Pre-fix, a fan_in hub with ~500 sources produced ~200k-char responses
    that overflowed the MCP token limit and forced responses to be written
    to a file instead of returned inline. Truncation keeps the top
    ``threshold`` entries sorted by ``edge_potential`` DESC, plus a
    ``breakdown_summary`` with population statistics over the FULL
    ``breakdown`` so the agent still sees the distribution.

    When the instance is already small (``len(edges) <= threshold``) the
    dict is returned with untouched ``edges`` / ``breakdown`` plus
    ``edges_truncated=False`` / ``breakdown_truncated=False`` /
    ``edges_total_count`` for API symmetry — no ``breakdown_summary`` is
    emitted in that case.
    """
    edges = inst.get("edges", [])
    total = len(edges)
    if total <= threshold:
        return {
            **inst,
            "edges_total_count": total,
            "edges_truncated": False,
            "breakdown_truncated": False,
        }
    breakdown = inst.get("breakdown", [])
    # Full-population stats first (before sorting/truncation). Single
    # np.percentile batch call avoids 4× redundant sort over the same array.
    ep_full = np.asarray(
        [float(b.get("edge_potential", 0.0)) for b in breakdown],
        dtype=np.float64,
    )
    p25, p50, p75, p95 = (
        np.percentile(ep_full, [25, 50, 75, 95]).tolist() if ep_full.size else (0.0, 0.0, 0.0, 0.0)
    )
    summary: dict[str, float] = {
        "count": int(ep_full.size),
        "mean": float(ep_full.mean()) if ep_full.size else 0.0,
        "std": float(ep_full.std()) if ep_full.size else 0.0,
        "min": float(ep_full.min()) if ep_full.size else 0.0,
        "max": float(ep_full.max()) if ep_full.size else 0.0,
        "p25": float(p25),
        "p50": float(p50),
        "p75": float(p75),
        "p95": float(p95),
    }
    sorted_breakdown = sorted(
        breakdown,
        key=lambda b: float(b.get("edge_potential", 0.0)),
        reverse=True,
    )
    top = sorted_breakdown[:threshold]
    top_edges = [b["edge"] for b in top]
    out = {**inst}
    out["edges"] = top_edges
    out["edges_total_count"] = total
    out["edges_truncated"] = True
    out["breakdown"] = top
    out["breakdown_truncated"] = True
    out["breakdown_summary"] = summary
    return out


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def score_motif(
    primary_key: str,
    motif_type: str,
    pattern_id: str,
    time_window_hours: int | None = None,
    amt1_min: float = 10000.0,
    amt2_max: float = 10000.0,
    min_k: int | None = None,
    k: int = 4,
    direction: str = "forward",
    min_m: int = 2,
) -> str:
    """Which scheme typology is primary_key part of? Scores the best motif of motif_type seeded at it.

    Typology word -> motif_type: fan_out (one source, many targets); fan_in (many sources, one sink); cycle / round-trip -> cycle_2 (A<->B) or cycle_3 (A->B->C->A); scatter_gather -> split_recombine, direction="forward" (seed is the source); gather_scatter -> split_recombine, direction="backward" (seed is the sink); bipartite -> bipartite_burst (k sources x m sinks); stack / layering -> chain_k (open chain of k accounts); structuring (one large hop, then small hops).
    pattern_id is the anchor pattern (an event pattern raises and names its anchor). The score is the product of edge_potential over the motif's edges: a motif of rare edges is rare.
    time_window_hours: None = motif default (168h fan_out, fan_in, chain_k, split_recombine; 72h cycle_3; 24h cycle_2, bipartite_burst; 1h structuring); fan_out / fan_in take the densest such window in the seed's history; split_recombine / bipartite_burst look in the seed's last window, then its densest.
    min_k: distinct-neighbour (bipartite_burst: source) threshold for fan_out / fan_in / split_recombine / bipartite_burst (default 3, >= 2). min_m: bipartite_burst sinks (default 2). k: chain_k length, 3-8 (default 4). amt1_min / amt2_max: structuring hop-1 minimum / hops-2-3 maximum. direction: split_recombine only. Each is ignored by other motif types.
    Over 50 edges, edges and breakdown keep the top 50 by edge_potential (edges_truncated, edges_total_count, breakdown_summary).
    Returns: found, score, log_score, score_clamped, motif_type, breakdown, edges, motif-specific fields (ring, counterparty, path, sources / sinks, k, frontier_truncated on chain_k); reason when not found. Typology atoms per motif type: the score_motif entry in tools.md.
    """  # noqa: E501
    _require_navigator()
    nav = _state["navigator"]
    result = nav.score_motif(
        primary_key,
        motif_type=motif_type,
        pattern_id=pattern_id,
        time_window_hours=time_window_hours,
        amt1_min=amt1_min,
        amt2_max=amt2_max,
        min_k=min_k,
        k=k,
        direction=direction,
        min_m=min_m,
    )
    if result.get("found"):
        result = _truncate_motif_instance(result)
    return json.dumps(sanitize_for_json(result), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def find_high_potential_motifs(
    pattern_id: str,
    motif_type: str,
    top_n: int = 10,
    time_window_hours: int | None = None,
    seeds: list[str] | None = None,
    min_k: int | None = None,
    amt1_min: float = 10000.0,
    amt2_max: float = 10000.0,
    k: int = 4,
    direction: str = "forward",
    min_m: int = 2,
) -> str:
    """Which accounts form the strongest schemes of motif_type in pattern_id? Ranks motif instances over every seed, highest score first.

    motif_type, time_window_hours, min_k, min_m, k, amt1_min, amt2_max and direction mean the same as in score_motif (which maps typology words to motif types); pattern_id is the anchor pattern. For one known account call score_motif instead.
    The first call per (pattern, motif_type, window, min_k, min_m, k, amt1_min, amt2_max, direction) enumerates every seed and can take a few minutes above 500k entities; later calls hit an LRU cache (8 entries). seeds filters the cached ranking to given accounts; top_n is capped at 100. Motifs over 50 edges are truncated as in score_motif.
    Returns: motif_type once and results[] with score, log_score, score_rank_pct, is_high_potential (p95 within motif_type) and the motif-specific fields.
    """  # noqa: E501
    _require_navigator()
    navigator = _state["navigator"]
    capped_warning: str | None = None
    if top_n > 100:
        capped_warning = f"top_n={top_n} exceeds hard cap 100 — truncated."
        top_n = 100
    results = navigator.find_high_potential_motifs(
        pattern_id,
        motif_type=motif_type,
        top_n=top_n,
        time_window_hours=time_window_hours,
        seeds=seeds,
        min_k=min_k,
        amt1_min=amt1_min,
        amt2_max=amt2_max,
        k=k,
        direction=direction,
        min_m=min_m,
    )
    results = [_truncate_motif_instance(r) for r in results]
    for r in results:
        if r.get("motif_type") == motif_type:
            del r["motif_type"]
    output: dict[str, Any] = {
        "pattern_id": pattern_id,
        "motif_type": motif_type,
        "count": len(results),
        "results": results,
    }
    if capped_warning:
        output["capped_warning"] = capped_warning
    return json.dumps(sanitize_for_json(output), indent=2, default=json_default)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@timed
def chain_full_loop_summary(
    chain_id: str,
    chain_pattern_id: str,
    anchor_pattern_id: str,
    *,
    include_extension: bool = True,
    include_drift: bool = True,
    include_witness: bool = True,
    include_sar_rationale: bool = False,
    top_n_extensions: int = 3,
) -> str:
    """Chain-side investigation orchestrator — chain-side mirror of investigate_entity.

    Aggregates the seven chain-side primitives into a single MCP call with
    per-step ``{ok, data | error}`` envelopes so partial failure on one step
    does not abort the others. The orchestration sequence is:

      1. ``find_chains_with_coherent_anomaly`` — coherence-set membership
         check (informational; chain not in set is NOT a precondition)
      2. ``chain_witness_intersection`` — coordinated-anomaly mechanism
         (gated on ``include_witness``)
      3. ``chain_drift_trajectory`` — per-position temporal regime
         (gated on ``include_drift``)
      4. ``classify_chain_typology`` — five-axis operational tag (always)
      5. ``extend_chain`` forward + backward — boundary candidates
         (gated on ``include_extension``; combined into one ``{forward,
         backward}`` block)
      6. ``investigate_chain`` — the existing R9 loop, kept for backwards
         compatibility (always); intentionally redundant with steps 4-5
         when both gates are on
      7. ``generate_sar_rationale`` — narrative draft
         (gated on ``include_sar_rationale``; default False, expensive)

    ``summary`` derives investigation strength from how many steps fired
    successfully + per-step substance signals (coherent-set membership,
    coordinated witness, non-trivial drift slope, non-default typology,
    anomalous hops or chain-shape anomaly in the R9 loop, extension candidate
    count, SAR step success). Score in ``[0, 100]``; ``strong`` at
    ``>= 70``, ``moderate`` at ``>= 40``, ``weak`` below 40 — mapped to
    ``escalate to SAR`` / ``continue investigation`` /
    ``false-positive candidate`` recommended actions. Steps that errored
    are listed in ``summary.failed_steps``; when the points they could have
    added would change the bucket, strength is ``inconclusive`` (action
    ``resolve the failed steps before deciding``). An error text repeated
    across steps appears once in a top-level ``errors`` map, referenced by
    ``error_ref`` in each step block.

    ``summary`` also exposes a chain-level reliability rollup derived
    from per-member ``signed_confidence`` ranking on the anchor pattern:
    ``chain_mean_signed_confidence`` (mean signed-confidence score),
    ``chain_n_low_confidence_members`` (count with
    ``reliability_penalty >= 0.5``),
    ``chain_n_single_dim_driven_members`` (count with single-dim driven
    flag), and ``chain_confidence_verdict`` ∈ {``"high"``, ``"medium"``,
    ``"low"``, ``"label-aware-unavailable"``}. When the anchor pattern
    lacks ``label_aware_calibration`` the four fields are ``null`` and
    the verdict is ``"label-aware-unavailable"``. A verdict of ``"low"``
    subtracts 10 from the overall investigation score.

    Args:
        chain_id: chain anchor primary key.
        chain_pattern_id: chain anchor pattern id (built from chain_lines:).
        anchor_pattern_id: entity anchor pattern whose primary_keys match
            the chain hops (e.g. account_pattern).
        include_extension: run forward+backward extend_chain. Default True.
        include_drift: run chain_drift_trajectory. Default True.
        include_witness: run chain_witness_intersection. Default True.
        include_sar_rationale: run generate_sar_rationale. Default False
            (expensive — runs the R9 loop server-side a second time).
        top_n_extensions: ``top_n`` per direction for extend_chain.
            Default 3.

    Returns: chain_id, chain_pattern_id, anchor_pattern_id, one ``{ok,
    data | error}`` block per step (``{ok: True, skipped: True}`` shape
    when the step is gated off), summary (investigation_strength,
    recommended_action, score, rationale), elapsed_ms.
    """
    import dataclasses as _dc
    import time as _time

    _require_navigator()
    nav = _state["navigator"]
    t0 = _time.perf_counter()

    def _safe(fn: Callable[[], Any]) -> dict[str, Any]:
        try:
            data = fn()
            if _dc.is_dataclass(data) and not isinstance(data, type):
                data = _dc.asdict(data)
            return {"ok": True, "data": data}
        except (
            GDSNavigationError,
            ValueError,
            KeyError,
            AttributeError,
            NotImplementedError,
            RuntimeError,
        ) as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    _skipped = {"ok": True, "skipped": True}

    # Step 1 — coherence-set membership (informational, never aborts)
    def _coherent_lookup() -> dict[str, Any]:
        full = nav.find_chains_with_coherent_anomaly(
            chain_pattern_id,
            anchor_pattern_id=anchor_pattern_id,
        )
        match = next(
            (c for c in full.get("chains", []) if c.get("chain_id") == chain_id),
            None,
        )
        if match is None:
            return {
                "in_coherent_set": False,
                "note": "chain not in coherent-anomaly set",
            }
        return {"in_coherent_set": True, "entry": match}

    coherent_block = _safe(_coherent_lookup)

    # Step 2 — witness intersection
    if include_witness:
        witness_block = _safe(
            lambda: nav.chain_witness_intersection(
                chain_id,
                chain_pattern=chain_pattern_id,
                member_pattern=anchor_pattern_id,
            )
        )
    else:
        witness_block = _skipped

    # Step 3 — drift trajectory
    if include_drift:
        drift_block = _safe(
            lambda: nav.chain_drift_trajectory(
                chain_id,
                chain_pattern=chain_pattern_id,
                member_pattern=anchor_pattern_id,
            )
        )
    else:
        drift_block = _skipped

    # Step 4 — typology (always)
    typology_block = _safe(
        lambda: nav.classify_chain_typology(
            chain_id,
            chain_pattern_id,
            anchor_pattern_id=anchor_pattern_id,
        )
    )

    # Step 5 — extend_chain (forward + backward, combined)
    if include_extension:
        forward_block = _safe(
            lambda: nav.extend_chain(
                chain_id,
                chain_pattern_id,
                anchor_pattern_id=anchor_pattern_id,
                direction="forward",
                max_results=top_n_extensions,
            )
        )
        backward_block = _safe(
            lambda: nav.extend_chain(
                chain_id,
                chain_pattern_id,
                anchor_pattern_id=anchor_pattern_id,
                direction="backward",
                max_results=top_n_extensions,
            )
        )
        # Combine: each direction keeps its own ok/data — caller still
        # sees per-direction failure granularity.
        extension_block: dict[str, Any] = {
            "ok": True,
            "data": {
                "forward": forward_block,
                "backward": backward_block,
            },
        }
    else:
        extension_block = _skipped

    # Step 6 — investigate_chain (always; full R9 loop)
    investigate_block = _safe(
        lambda: nav.investigate_chain(
            chain_id,
            chain_pattern_id,
            anchor_pattern_id=anchor_pattern_id,
        )
    )

    # Step 7 — SAR rationale (gated, expensive)
    if include_sar_rationale:
        sar_block = _safe(
            lambda: nav.generate_sar_rationale(
                chain_id,
                chain_pattern_id,
                anchor_pattern_id=anchor_pattern_id,
            )
        )
    else:
        sar_block = _skipped

    # Chain-level reliability rollup — derived from per-member
    # signed_confidence ranking on the anchor pattern. Soft-failure:
    # any exception leaves rollup_block ok=False so the summary still
    # produces, with the four rollup fields = None.
    rollup_block = _safe(
        lambda: nav.chain_signed_confidence_rollup(
            chain_id,
            chain_pattern=chain_pattern_id,
            anchor_pattern=anchor_pattern_id,
        )
    )

    # Score + classify
    score = _score_chain_full_loop(
        coherent=coherent_block,
        witness=witness_block,
        drift=drift_block,
        typology=typology_block,
        extension=extension_block,
        investigate=investigate_block,
        sar=sar_block,
        include_sar_rationale=include_sar_rationale,
        top_n_extensions=top_n_extensions,
    )
    # Apply -10 score adjustment when the chain-level reliability
    # verdict is "low" — pre-classification, so the strong/moderate/weak
    # boundary picks up the penalty.
    rollup_fields = _extract_rollup_fields(rollup_block)
    if rollup_fields["chain_confidence_verdict"] == "low":
        score["score"] = max(0, int(score.get("score", 0)) - 10)
        fired = score.get("fired") or []
        fired.append("low-confidence-chain penalty -10")
        score["fired"] = fired
    summary = _classify_chain_full_loop_summary(score)
    # A step that errored is missing evidence, not negative evidence: when the
    # points the failed steps could have scored would move the bucket, do not
    # render a verdict.
    extension_parts = list((extension_block.get("data") or {}).values()) or [extension_block]
    blocks = {
        "find_chains_with_coherent_anomaly": [coherent_block],
        "chain_witness_intersection": [witness_block],
        "chain_drift_trajectory": [drift_block],
        "classify_chain_typology": [typology_block],
        "extend_chain": extension_parts,
        "investigate_chain": [investigate_block],
        "generate_sar_rationale": [sar_block],
    }
    failed_steps = [name for name, parts in blocks.items() if any(not p.get("ok") for p in parts)]
    if failed_steps:
        missing = sum(_FULL_LOOP_STEP_POINTS[name] for name in failed_steps)
        best_case = _classify_chain_full_loop_summary({"score": score["score"] + missing})
        if best_case["investigation_strength"] != summary["investigation_strength"]:
            summary["investigation_strength"] = "inconclusive"
            summary["recommended_action"] = "resolve the failed steps before deciding"
        summary["failed_steps"] = failed_steps
    # Attach the four chain-level reliability fields to the summary
    # block. Always emitted (None when label-aware unavailable / empty
    # chain / step soft-failed) so downstream consumers don't have to
    # branch on field presence.
    summary.update(rollup_fields)

    elapsed_ms = round((_time.perf_counter() - t0) * 1000.0, 2)
    out: dict[str, Any] = {
        "chain_id": chain_id,
        "chain_pattern_id": chain_pattern_id,
        "anchor_pattern_id": anchor_pattern_id,
        "find_chains_with_coherent_anomaly": coherent_block,
        "chain_witness_intersection": witness_block,
        "chain_drift_trajectory": drift_block,
        "classify_chain_typology": typology_block,
        "extend_chain": extension_block,
        "investigate_chain": investigate_block,
        "generate_sar_rationale": sar_block,
        "summary": summary,
        "elapsed_ms": elapsed_ms,
    }
    errors = dedupe_nested_errors(out)
    if errors:
        out["errors"] = errors
    return json.dumps(sanitize_for_json(out), indent=2, default=json_default)


# Most points each step can add to the full-loop score (see _score_chain_full_loop).
_FULL_LOOP_STEP_POINTS = {
    "find_chains_with_coherent_anomaly": 20,
    "chain_witness_intersection": 15,
    "chain_drift_trajectory": 15,
    "classify_chain_typology": 10,
    "extend_chain": 10,
    "investigate_chain": 20,
    "generate_sar_rationale": 10,
}


def _extract_rollup_fields(rollup_block: dict[str, Any]) -> dict[str, Any]:
    """Pull the four chain-level reliability fields out of the rollup block.

    Soft-failure: when the rollup step raised, all four fields default
    to None / verdict=None so the summary contract is uniform.
    """
    if not rollup_block.get("ok"):
        return {
            "chain_mean_signed_confidence": None,
            "chain_n_low_confidence_members": None,
            "chain_n_single_dim_driven_members": None,
            "chain_confidence_verdict": None,
        }
    data = rollup_block.get("data") or {}
    return {
        "chain_mean_signed_confidence": data.get(
            "chain_mean_signed_confidence",
        ),
        "chain_n_low_confidence_members": data.get(
            "chain_n_low_confidence_members",
        ),
        "chain_n_single_dim_driven_members": data.get(
            "chain_n_single_dim_driven_members",
        ),
        "chain_confidence_verdict": data.get("chain_confidence_verdict"),
    }


def _score_chain_full_loop(
    *,
    coherent: dict[str, Any],
    witness: dict[str, Any],
    drift: dict[str, Any],
    typology: dict[str, Any],
    extension: dict[str, Any],
    investigate: dict[str, Any],
    sar: dict[str, Any],
    include_sar_rationale: bool,
    top_n_extensions: int,
) -> dict[str, Any]:
    """Compute the per-step score breakdown for the summary block.

    Transparent additive rule (max 100):
      +20 coherent-set membership hit
      +15 witness coordinated=True
      +15 drift trajectory has chain_drift_score > 0.3
      +10 typology returns a non-default tag (not "no-anomalous-run" / "no-run")
      +20 investigate_chain returns substantive findings
          (an anomalous hop OR the chain itself is a shape anomaly)
      +10 extension forward+backward returns >= top_n_extensions candidates total
      +10 SAR step requested and ok
    """
    score = 0
    fired: list[str] = []

    # +20 coherent set hit
    if (
        coherent.get("ok")
        and isinstance(coherent.get("data"), dict)
        and coherent["data"].get("in_coherent_set")
    ):
        score += 20
        fired.append("coherent-anomaly run")

    # +15 witness coordinated
    if witness.get("ok") and not witness.get("skipped"):
        data = witness.get("data") or {}
        if data.get("coordinated") is True:
            score += 15
            fired.append("coordinated witness mechanism")

    # +15 non-trivial drift
    if drift.get("ok") and not drift.get("skipped"):
        data = drift.get("data") or {}
        cds = data.get("chain_drift_score")
        try:
            if cds is not None and float(cds) > 0.3:
                score += 15
                fired.append("temporal drift")
        except (TypeError, ValueError):
            pass

    # +10 non-default typology
    if typology.get("ok"):
        data = (typology.get("data") or {}).get("typology") or {}
        shape = data.get("shape") or ""
        pos = data.get("position_in_chain") or ""
        # Non-default = at least one of shape / position is not the
        # "no run" sentinel.
        if shape not in ("", "no-anomalous-run") and pos not in ("", "no-run"):
            score += 10
            fired.append(f"typology={shape}")

    # +20 investigate_chain substantive
    if investigate.get("ok"):
        data = investigate.get("data") or {}
        trace = (data.get("trace") or {}).get("data") or {}
        n_anom = (trace.get("summary") or {}).get("n_anomalous") or 0
        shape_anomaly = (data.get("shape_anomaly") or {}).get("data") or {}
        if int(n_anom) > 0 or shape_anomaly.get("is_anomaly") is True:
            score += 20
            fired.append("R9 loop findings")

    # +10 extension candidate count threshold
    if extension.get("ok") and not extension.get("skipped"):
        data = extension.get("data") or {}
        fwd = data.get("forward") or {}
        bwd = data.get("backward") or {}
        fwd_cands = (fwd.get("data") or {}).get("candidates") or []
        bwd_cands = (bwd.get("data") or {}).get("candidates") or []
        if len(fwd_cands) + len(bwd_cands) >= top_n_extensions:
            score += 10
            fired.append("extension candidates")

    # +10 SAR ok
    if include_sar_rationale and sar.get("ok") and not sar.get("skipped"):
        score += 10
        fired.append("SAR narrative drafted")

    return {"score": int(score), "fired": fired}


def _classify_chain_full_loop_summary(
    score_breakdown: dict[str, Any],
) -> dict[str, Any]:
    """Map (score, fired) into the summary block.

    Boundaries: ``>= 70`` strong, ``>= 40`` moderate, otherwise weak.
    """
    score = int(score_breakdown.get("score", 0))
    fired = score_breakdown.get("fired") or []

    if score >= 70:
        strength = "strong"
        action = "escalate to SAR"
    elif score >= 40:
        strength = "moderate"
        action = "continue investigation"
    else:
        strength = "weak"
        action = "false-positive candidate"

    if fired:
        rationale = f"Investigation score {score}/100 with signals from: " + ", ".join(fired) + "."
    else:
        rationale = (
            f"Investigation score {score}/100; no load-bearing signals "
            f"fired across the seven steps."
        )

    return {
        "investigation_strength": strength,
        "recommended_action": action,
        "rationale": rationale,
        "score": score,
    }
