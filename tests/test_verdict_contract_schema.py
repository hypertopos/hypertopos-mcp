# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""The verdict contract, enforced over the tool registry rather than a hand list.

Every registered tool that takes a ``pattern_id`` is called on a calibrated and
on a theta pattern of the fixture sphere. For each response:

(a) a verdict field anywhere in it means the response names its calibration
    contract (``calibration``) once;
(b) on a calibrated pattern no key starting with ``theta`` appears, except the
    allow-listed ones below;
(c) every row that carries ``is_anomaly`` for a key of the pattern reports the
    stored flag.

A tool the fixture cannot serve is listed in ``SKIPS`` with the reason, so the
coverage gap stays reviewable.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from hypertopos.engine import verdict

import hypertopos_mcp.tools.aggregation  # noqa: F401
import hypertopos_mcp.tools.analysis  # noqa: F401
import hypertopos_mcp.tools.detection  # noqa: F401
import hypertopos_mcp.tools.geometry  # noqa: F401
import hypertopos_mcp.tools.navigation as navigation
import hypertopos_mcp.tools.observability  # noqa: F401
import hypertopos_mcp.tools.session  # noqa: F401
import hypertopos_mcp.tools.smart  # noqa: F401
from hypertopos_mcp.server import _state, mcp

CALIBRATED = "account_behavior_pattern"
THETA = "account_bank_pairs_pattern"

# Fields that state whether something is anomalous, or how many things are.
VERDICT_FIELDS = frozenset(
    {
        "is_anomaly",
        "is_anomalous",
        "is_anomaly_after",
        "is_anomaly_before",
        "anomaly_rate",
        "anomaly_count",
        "anomalous_count",
        "total_anomalies",
        "n_anomalies",
        "severity",
        "verdict",
        "certainty_verdict",
        "current_is_anomaly",
        "conformal_p",
        "classification",
        "anomalous_detectors",
        "p_per_detector",
        "neighbor_anomaly_count",
        "neighbor_anomaly_rate",
        "neutralizes_anomaly",
        "robustness_verdict",
    }
)

# Registered verdict-field names a tool uses for something else, with the reason.
NOT_A_VERDICT: dict[str, dict[str, str]] = {
    "detect_data_quality_issues": {
        "severity": "severity of a data-quality issue, not of an entity"
    },
    "find_calibration_influencers": {"classification": "an influencer class, not a verdict"},
}

# theta-named keys allowed on a calibrated pattern, with the reason.
THETA_ALLOWED: dict[str, str] = {}

_CALIBRATION_KEYS = set(verdict.CALIBRATION_KEYS)


def _calibration_keys(state: dict) -> bool:
    """Every calibration key, plus ``reason`` (only when untested)."""
    return _CALIBRATION_KEYS <= set(state) <= _CALIBRATION_KEYS | {"reason"}


_NO_EDGES = "needs an edge table; the fixture patterns have none"
_ONE_EPOCH = "needs two calibration epochs; the fixture has one"
SKIPS: dict[str, str] = {
    "recalibrate": "writes a new calibration to the shared fixture sphere",
    "compare_branches": "needs a branch; covered with a stub in test_verdict_contract.py",
    "find_high_potential_motifs": _NO_EDGES,
    "find_motif_by_hops": _NO_EDGES,
    "score_motif": _NO_EDGES,
    "anomalous_edges": _NO_EDGES,
    "cluster_bridges": _NO_EDGES,
    "contagion_score": _NO_EDGES,
    "contagion_score_batch": _NO_EDGES,
    "degree_velocity": _NO_EDGES,
    "entity_flow": _NO_EDGES,
    "find_geometric_path": _NO_EDGES,
    "find_high_potential_edges": _NO_EDGES,
    "find_novel_entities": _NO_EDGES,
    "find_witness_cohort": _NO_EDGES,
    "investigation_coverage": _NO_EDGES,
    "propagate_influence": _NO_EDGES,
    "score_edge": _NO_EDGES,
    "calibration_drift_report": _ONE_EPOCH,
    "compare_calibrations": _ONE_EPOCH,
    "decompose_drift": _ONE_EPOCH,
    "find_topological_anomalies": "needs 1000 entities; the fixture has fewer",
    "find_counterparties": "needs transaction from/to columns, not a pattern verdict",
    "find_chains_with_coherent_anomaly": "needs a chain; the fixture sphere has no chain pattern",
    "find_chains_for_entity": "needs a chain; the fixture sphere has no chain pattern",
}
# (tool, pattern) pairs the fixture cannot serve.
PATTERN_SKIPS: dict[tuple[str, str], str] = {
    ("find_calibration_influencers", CALIBRATED): "refuses a calibrated pattern by design",
    ("theta_sensitivity", CALIBRATED): "refuses a calibrated pattern by design",
    ("theta_sensitivity_report", CALIBRATED): "refuses a calibrated pattern by design",
    ("find_drifting_similar", THETA): "no trajectory index for the theta pattern",
    ("attract_boundary", THETA): "the fixture's aliases are defined on the calibrated pattern",
}
_CHAIN_PARAMS = {"chain_id"}
_WINDOW_PARAMS = {"window_a_from"}


def _pattern_tools() -> list[str]:
    names = []
    for t in mcp._tool_manager.list_tools():
        if "pattern_id" in t.parameters.get("properties", {}):
            names.append(t.name)
    return sorted(names)


def _required(name: str) -> list[str]:
    return list(mcp._tool_manager.get_tool(name).parameters.get("required", []))


def _ctx(pid: str) -> dict[str, Any]:
    nav = _state["navigator"]
    sphere = _state["sphere"]._sphere
    t = nav._storage.read_geometry(
        pid, nav._resolve_version(pid), columns=["primary_key", "is_anomaly"]
    )
    keys = t["primary_key"].to_pylist()
    stored = {k: bool(f) for k, f in zip(keys, t["is_anomaly"].to_pylist(), strict=True)}
    flagged = [k for k in keys if stored[k]]
    normal = [k for k in keys if not stored[k]]
    line = sphere.entity_line(pid)
    pattern = sphere.patterns[pid]
    dims = list(pattern.dim_labels)
    return {
        "relation_line": pattern.relations[0].line_id,
        "stored": stored,
        "keys": flagged[:2] + normal[:2],
        "line": line,
        "dims": dims,
        "group_by": {"accounts": "region", "account_bank_pairs": "bank"}[line],
    }


def _args(name: str, pid: str, ctx: dict[str, Any]) -> dict[str, Any] | str:
    """Call arguments for ``name``, or the reason the fixture cannot supply them."""
    keys = ctx["keys"]
    fill: dict[str, Any] = {
        "pattern_id": pid,
        "primary_key": keys[0],
        "primary_keys": keys,
        "seed_keys": keys[:2],
        "key_a": keys[0],
        "key_b": keys[2],
        "from_key": keys[0],
        "to_key": keys[2],
        "line_id": ctx["line"],
        "group_by": ctx["group_by"],
        "group_a": {"anomaly": True},
        "groups": [keys[:2]],
        "query": "a",
        "set_dimension": {ctx["dims"][0]: 0.0},
        "alias_id": "high_activity_accounts",
    }
    overrides: dict[str, dict[str, Any]] = {
        "line_geometry_stats": {"line_id": ctx["relation_line"]},
        "get_centroid_map": {"group_by_property": f"{ctx['line']}:{ctx['group_by']}"},
    }
    req = _required(name)
    if _CHAIN_PARAMS & set(req):
        return "needs a chain; the fixture sphere has no chain pattern"
    if _WINDOW_PARAMS & set(req):
        return "needs two time windows; covered by the temporal tool tests"
    missing = [p for p in req if p not in fill]
    if missing:
        return f"no fixture value for {missing}"
    args = {p: fill[p] for p in req}
    args["pattern_id"] = pid
    args.update(overrides.get(name, {}))
    return args


def _walk(obj: Any, path: str = ""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield path, obj, k, v
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def _is_calibration(cal: Any) -> bool:
    if not isinstance(cal, dict) or not cal:
        return False
    if _calibration_keys(cal):
        return True
    return all(isinstance(v, dict) and _calibration_keys(v) for v in cal.values())


def _uncovered_verdicts(obj: Any, skip: dict[str, str], covered: bool = False) -> set[str]:
    """Verdict fields with no ``calibration`` beside them or in an enclosing object."""
    found: set[str] = set()
    if isinstance(obj, dict):
        covered = covered or _is_calibration(obj.get("calibration"))
        for k, v in obj.items():
            if k in VERDICT_FIELDS and k not in skip and not covered:
                found.add(k)
            found |= _uncovered_verdicts(v, skip, covered)
    elif isinstance(obj, list):
        for v in obj:
            found |= _uncovered_verdicts(v, skip, covered)
    return found


def check(name: str, pid: str, out: Any, ctx: dict[str, Any]) -> list[str]:
    """Contract violations of one response; ``ctx["matched_rows"]`` counts rows (c) compared."""
    problems: list[str] = []
    if not isinstance(out, dict) or "error" in out:
        return [f"error response: {out}"]
    verdicts = sorted(_uncovered_verdicts(out, NOT_A_VERDICT.get(name, {})))
    if verdicts:
        problems.append(f"(a) verdict fields {verdicts} without calibration")
    if pid == CALIBRATED:
        theta = sorted(
            {
                f"{p}.{k}"
                for p, _, k, _ in _walk(out)
                if k.startswith("theta") and k not in THETA_ALLOWED
            }
        )
        if theta:
            problems.append(f"(b) theta keys on a calibrated pattern: {theta[:6]}")
    stored = ctx["stored"]
    for p, row, k, v in _walk(out):
        if k != "is_anomaly" or not isinstance(v, bool):
            continue
        key = row.get("primary_key", row.get("key"))
        if not (isinstance(key, str) and key in stored):
            continue
        ctx["matched_rows"] = ctx.get("matched_rows", 0) + 1
        if stored[key] is not v:
            problems.append(f"(c) {p}.is_anomaly={v} for {key}, stored {stored[key]}")
    return problems


@pytest.fixture(scope="module")
def contract_sphere(open_berka_sphere):
    import hypertopos.navigation.navigator as nav_module

    from hypertopos_mcp.tools.session import open_sphere

    open_sphere(open_berka_sphere, response_format="full")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nav_module, "CALIBRATION_MAX_AGE_DAYS", 10**6)
        _state["navigator"]._calibration_state_cache.clear()
        yield {pid: _ctx(pid) for pid in (CALIBRATED, THETA)}
    _state["navigator"]._calibration_state_cache.clear()
    _state["response_format"] = None


def test_registry_walk_covers_the_pattern_tools():
    assert len(_pattern_tools()) > 50
    assert set(SKIPS) | {t for t, _ in PATTERN_SKIPS} <= set(_pattern_tools())
    assert set(NOT_A_VERDICT) <= set(_pattern_tools())


@pytest.mark.parametrize("pid", [CALIBRATED, THETA])
@pytest.mark.parametrize("name", _pattern_tools())
def test_every_pattern_tool_keeps_the_verdict_contract(contract_sphere, name, pid):
    if name in SKIPS:
        pytest.skip(SKIPS[name])
    if (name, pid) in PATTERN_SKIPS:
        pytest.skip(PATTERN_SKIPS[(name, pid)])
    ctx = contract_sphere[pid]
    args = _args(name, pid, ctx)
    if isinstance(args, str):
        pytest.skip(args)
    fn = mcp._tool_manager.get_tool(name).fn
    navigation.goto(ctx["keys"][0], ctx["line"])
    raw = fn(**args)
    out = json.loads(raw)
    problems = check(name, pid, out, ctx)
    assert not problems, problems


def test_row_check_compares_rows(contract_sphere):
    """(c) is not vacuous: on a tool that lists rows it compares real ones. Self-contained,
    so it holds whichever worker the parametrised walk lands on."""
    for pid in (CALIBRATED, THETA):
        ctx = contract_sphere[pid]
        before = ctx.get("matched_rows", 0)
        fn = mcp._tool_manager.get_tool("find_anomalies").fn
        out = json.loads(fn(**_args("find_anomalies", pid, ctx)))
        assert not check("find_anomalies", pid, out, ctx)
        assert ctx.get("matched_rows", 0) > before


def test_graph_tools_the_fixture_cannot_serve_name_their_calibration(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Chain and contagion tools report stored flags but are skipped above (no edge
    table, no chain pattern): check their calibration on a stubbed navigator. Contagion
    counts counterparties flagged by the anchor pattern, so it names that pattern's."""
    import json
    from unittest.mock import MagicMock

    import hypertopos_mcp._format as fmt
    import hypertopos_mcp.tools.analysis as analysis
    from hypertopos_mcp.server import _state

    nav = MagicMock()
    nav.find_chains_for_entity.return_value = {"chains": [{"is_anomaly": True}]}
    nav.contagion_score.return_value = {"anomalous_counterparties": 2}
    nav.contagion_score_batch.return_value = {"results": []}
    nav._resolve_anchor_pattern_for_scoring.return_value = "anchor_p"
    monkeypatch.setitem(_state, "navigator", nav)
    monkeypatch.setattr(analysis, "_require_navigator", lambda: None)
    monkeypatch.setattr(fmt, "calibration_of", lambda pid: {"of": pid})

    chains = json.loads(analysis.find_chains_for_entity(primary_key="a", pattern_id="chain_p"))
    assert chains["calibration"] == {"of": "chain_p"}
    single = json.loads(analysis.contagion_score(primary_key="a", pattern_id="event_p"))
    assert single["calibration"] == {"of": "anchor_p"}
    batch = json.loads(analysis.contagion_score_batch(primary_keys=["a"], pattern_id="event_p"))
    assert batch["calibration"] == {"of": "anchor_p"}
