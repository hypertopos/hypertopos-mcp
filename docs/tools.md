# hypertopos-mcp — Tool Reference

> Server specification and architecture: [mcp-spec.md](mcp-spec.md)

**hypertopos-mcp** exposes a Geometric Data Sphere (GDS) over the Model Context Protocol. Each tool maps to a navigation primitive or utility function from the `hypertopos` library.

**Install:** `pip install hypertopos-mcp`

**Start:** `python -m hypertopos_mcp.main` (set `HYPERTOPOS_SPHERE_PATH` to your sphere directory so the agent can call `open_sphere()` without a path)

**Tool profiles:** the server lists one fixed set of tools, chosen at startup with `--profile NAME[,NAME…]` or `HYPERTOPOS_MCP_PROFILE`: `investigator` (the default: screening, explanation, flow, scheme typology, ring members), `inspector` (developer and data inspection: navigation, search, schema, aggregation), `minimal` (`detect_pattern` and the session tools) or `full` (every tool on this page). Names combine, e.g. `--profile investigator,inspector`. The whole profile is listed from the first `tools/list`; after `open_sphere`, tools the sphere cannot serve (temporal, multi-pattern, trajectory) are hidden. A call to a tool outside the profile is refused with a message naming `--profile full`. Each profile's tool list: [mcp-spec.md](mcp-spec.md#tool-profiles).

**Transport:** Defaults to `stdio` for local desktop MCP clients. Pass `--transport http --port 8080` to serve the MCP streamable-HTTP transport on TCP port 8080 of the loopback interface (`127.0.0.1`). The HTTP transport is for local use on one machine: it has no authentication, and any session can open any sphere path the server process can read — do not expose it to a network. Over HTTP each client session keeps its own sphere, session and call statistics, keyed by the `Mcp-Session-Id` the server assigns at `initialize`; a request without a session id is rejected. A session's tool calls run one at a time; calls of different sessions run concurrently. All sessions share the server's tool profile; `tools/list` shows each session the profile's tools its open sphere can serve, and a call to any other tool is refused. When an HTTP session ends — the client disconnects, or it stays idle longer than `--session-idle-timeout` seconds (default 1800) — the server closes its sphere and forgets it. `--max-sessions` (default 10000) caps concurrent HTTP sessions.

**Concepts:** See [hypertopos core concepts](https://github.com/hypertopos/hypertopos-py/blob/main/docs/concepts.md) for Point, Edge, Polygon, Solid, Pattern, Alias, Manifest.

All tool responses include `elapsed_ms` (float, milliseconds).

**Strict JSON:** every tool response parses under a strict JSON parser; a number that is not finite (±infinity, NaN) is returned as `null`.

**Failed parts:** when an optional part of a response cannot be loaded (entity `properties` of a line, `temporal_hint`, `dead_dimensions`), the tool still answers without it and adds one top-level `failed_parts` list of `{part, error}` entries, so a missing part that failed is told apart from one that does not exist. `omitted` names parts left out on purpose; `failed_parts` names parts that failed.

**Response format (compact / full):** the default `compact` format leaves out two kinds of subtree an agent rarely needs: positional `delta` vectors where a labelled form is present (`anomaly_dimensions`, cluster `label`, `dim_labels`), and numeric columns of entity `properties` tables (text columns, the ranked property and filtered properties stay). Every response that leaves something out carries one `omitted` map naming what was dropped and how to get it. `full` returns everything. Precedence: an explicit per-call `summary=` / `verbose=` > the session's `open_sphere(response_format=)` > the `HYPERTOPOS_MCP_FORMAT` environment variable (`compact` or `full`, read per call) > `compact`. `summary=True` stays the smallest payload (no delta, edges or properties at all); `summary=False` and `verbose=True` ask for everything.

**Response encoding:** responses are compact JSON. Floats carry `max(7, integer_digits + 2)` significant digits, so amounts keep their integer part and cents. Non-ASCII text is sent as-is.

**Properties table:** tools that return a list of entities (`find_anomalies`, `find_clusters`, `find_hubs`, `find_similar_entities`, `find_drifting_entities`) put entity properties in one top-level `properties` table instead of a dict on every item: `{"columns": [<key field>, <property>, …], "rows": [[<key>, <value>, …], …]}`. The first column is the item's key field (`primary_key` or `key`), cells are `null` where an entity lacks a property, and entities with no known properties have no row. The table is absent when no entity has properties.

**Calibration contract:** every tool that reports a verdict on a pattern (an anomaly flag, count, rate, severity or classification) adds one top-level `calibration` object naming the contract behind it: `{status, guarantee, scope, n_ref, calibrated_at}`, plus `reason` when `status` is `"untested"`. `sphere_overview` puts it on each pattern entry; tools that span several patterns (`passive_scan`, `cross_pattern_profile`, `composite_risk`, `composite_risk_batch`) return `calibration: {pattern_id: {…}}` once per pattern. `status`: `"drift"` when rows written since the calibration no longer follow its population (the `check_alerts` drift checks: `alarm_rate_drift`, `population_drift`, `calibration_drift`), else `"stale"` when the calibration is older than 60 days (`calibration_age`), else `"untested"` with `reason: "too_few_rows"` when rows were written since the calibration but fewer than 100 (too few for the drift checks), else `"ok"` (tested and not rejected, or every row is in the calibration population). `guarantee`: `"marginal"` on a calibrated pattern (non-empty `score_dims`): each later row is flagged with probability at most α while the population does not move — a marginal guarantee per row, not a cap on a batch (`check_alerts` tests the batch); `"none"` on a pattern flagged by θ, when `status` is `"drift"`, and once rows were written after a reference calibrated in sample (built before out-of-fold calibration; it over-flags them). Read `guarantee` together with `status`. `scope`: `"group"` when each group has its own reference (`score_per_group`) or its own θ (`group_by_property` on a θ pattern), or each mixture component its own θ (`gmm_n_components`), else `"global"`. `n_ref`: rows in the reference (the smallest group's or component's when per group; the population size on a θ pattern with one θ). On a `score_per_group` pattern, `explain_anomaly` and `investigate_entity` narrow `scope` and `n_ref` to the entity's own reference: `"group"`, `"pooled"` (the small groups calibrated together) or `"global"` (a group without a reference of its own). `calibrated_at`: when the reference (or θ) was last fitted, ISO 8601. The object describes the session's open sphere (main or the branch it was opened on). When it cannot be read the tool answers without it and names `calibration` in `failed_parts`.

**One verdict, two rules:** every count, rate and per-row `is_anomaly` a tool reports is the stored `is_anomaly` flag, decided at build / recalibration time by one of two rules. A calibrated pattern (non-empty `score_dims`) flags a row when its p-value is inside the alarm budget, `conformal_p ≤ α` (α = 1 − `anomaly_percentile`/100); a pattern flagged by θ flags it when `delta_norm ≥ θ` (the row's group θ on a pattern with `group_by_property`). The `calibration` object says which rule stands behind a response: `guarantee` is `"marginal"` only under the p-value rule. A θ pattern has no p-value, so its rows carry no `conformal_p` (`find_anomalies`, `get_polygon`, `explain_anomaly`, `assess_anomaly_certainty`, `cross_pattern_profile`), and `composite_risk` lists it with `excluded: "flagged_by_theta"` instead of combining it. Tools never re-threshold the stored `conformal_p`. The same words mean the same thing in the Python API and in Spark (`calibration_status`).

**Per-dimension evidence:** a dimension is named by its bare name (`tx_count`, not `_d_tx_count`; inputs such as `dim_mask` accept both), and every per-dimension entry reads `{dim, z | delta, pct_of_total}`: `z` is the rank-Gaussian coordinate on a calibrated pattern, `delta` the stored standardised deviation on a θ pattern, and `pct_of_total` the dimension's share of the evidence in percent (0–100). `anomaly_dimensions` and `anomaly_summary` `top_driving_dimensions` keep dimensions with at least 5 % of the evidence (`anomaly_dimensions`: the top 3); `explain_anomaly` `top_dimensions` lists every dimension with a share.

**Severity:** verdict grades use one scale, `normal < low < medium < high < extreme` (`explain_anomaly` `severity`, `trace_root_cause` nodes, `sphere_overview` profiling alerts); `assess_anomaly_certainty` grades its certainty `high`, `medium`, `low` or `contested`. `drift_verdict`, investigation strength and conformance rule severities are their own scales.

**Related properties:** tools that return polygons with edges (`find_anomalies`, `get_event_polygons`) keep only the structural edge fields (`line_id`, `point_key`, `status`, `direction`, `is_jumpable`) and put the properties of the entities at the other end of each edge in `related_properties`: one table per line, `{"<line_id>": {"columns": ["point_key", …], "rows": [[key, …], …]}}`, one row per entity however many edges reference it.

---

## MCP Resources

Sphere metadata is also exposed as **MCP Resources** — cacheable, read-only endpoints that clients can subscribe to. After the first read, clients may cache the content and avoid repeated tool calls.

| URI | Name | Description |
|-----|------|-------------|
| `sphere://info` | `sphere_info` | Sphere schema: lines (with columns and roles), patterns (with type, entity line, temporal flag), and alias list. Returns an error message if no sphere is open. |
| `sphere://capabilities` | `sphere_capabilities` | Detected sphere capabilities: `has_temporal`, `multi_pattern`, `has_trajectory_index`. Returns an error message if no sphere is open or capabilities have not been detected. |

**Notes:** Resource content reflects the currently open sphere. If no sphere is open, both resources return a JSON object with an `error` field. Resources complement `get_sphere_info` — they provide the same core schema data in a client-cacheable form.

---

## Session Management

### `open_sphere`

Opens a sphere and creates a session.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `path` | string | `HYPERTOPOS_SPHERE_PATH` | Relative path to the sphere directory. Omitted, the server's `HYPERTOPOS_SPHERE_PATH` is used; with neither, the call is an error. |
| `force_reload` | bool | `false` | Reload all hypertopos.* Python modules before opening. Use during development after editing library code — eliminates the need for a full MCP server restart. Not safe in production (module reload is not thread-safe). Refused while another client session has a sphere open. |
| `branch` | string | `null` | Open the sphere on a named branch instead of main. When null, opens main. All tools in the session then read that branch. |
| `response_format` | `"compact"` \| `"full"` | `null` | Session response format (see [Response format](#hypertopos-mcp--tool-reference)). `null` uses `HYPERTOPOS_MCP_FORMAT`, else `compact`. Resets on `close_sphere` and on the next `open_sphere`. Any other value is an error. |

**Returns:** `status`, `path`, `ref` (`"main"` or the branch name, echoes which ref is active), `response_format` (the active format), `sphere_id`, `name`, `summary: {lines, patterns, aliases}`, `hint`, `capabilities` (`{has_temporal, multi_pattern, has_trajectory_index}`), `available_tools` (the tools the session can call at that point), `patterns` (`{pattern_id: {type, entities, dimensions}}`), `suggested_queries` (starter `detect_pattern` queries)

**Notes:** Always use relative paths — absolute Windows paths fail. Returns a short summary only; call `sphere_overview()` for population health and `get_sphere_info()` for full schema.

---

### `close_sphere`

Closes the active session and releases resources.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| _(none)_ | — | — | — |

**Returns:** `status`, `session_stats` (`{total_tool_calls, total_elapsed_ms, wall_clock_ms, per_tool}`, plus `points_handle_cache` `{points_handle_cache_hits, points_handle_cache_misses}` when a session is open)

---

### `get_sphere_info`

Returns full schema: lines, patterns, aliases, column schemas, and FTS index availability.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| _(none)_ | — | — | — |

**Returns:** `lines[]` (with `columns` — a `{name: type}` map — and `total_rows`), `derived_dimension_lines` (names of the builder-derived `_d_*` dimension lines, which hold only a key column, instead of one `lines` entry each), `patterns[]` (with `relations[]`, `event_dimensions[]`, `anomaly_percentile`, and on calibrated patterns `score_dims` — the dimensions the calibrated score is computed on — and `score_axes`), `aliases[]`, `label_aware_available`

**Notes:** `columns` per line lists all searchable entity properties. `total_rows` is the entity count. `has_fts_index` on each line indicates FTS availability. `relations[].edge_max > 0` means that relation uses continuous edges (see [Continuous Edges](#continuous-edges)). `label_aware_available` is `true` when the sphere carries a top-level `label_audit` block (format 3.1+) and `false` otherwise.

---

### `get_session_stats`

Returns performance and cache statistics for the current session.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| _(none)_ | — | — | — |

**Returns:** `total_tool_calls`, `total_elapsed_ms`, `wall_clock_ms`, `per_tool`, `response_format` (the active format), `session_key` (this client session: `local` on stdio, `http:<id>` / `header:<value>` over HTTP), `sessions_live` (client sessions with a sphere open), plus a `points_handle_cache` block (`points_handle_cache_hits` / `points_handle_cache_misses`) that reports whether repeated entity lookups reuse the open dataset handle. With a sphere open it also returns `snapshot`: `{pinned_at, stale, metadata_changed, pinned_versions, latest_versions, hint}`. The session reads the sphere as it was when `open_sphere` ran; `stale: true` means another process changed it since (an ingest or recalibration), and `hint` says to call `open_sphere(path)` to read the newer state.

---

## Sphere Overview & Health

### `sphere_overview`

Population summary for all patterns (or one pattern). Returns anomaly rates, the calibration contract of each pattern, geometry mode, and optional temporal/forecast data.

**Performance:** `detail="summary"` is fast: it reads sphere metadata, and for `calibration` only the rows written since the last calibration (cached per day).  `detail="full"` runs event-rate-divergence scans that cross-reference event anomalies per anchor entity — on large spheres (>100K entities or >1M events) this can take **minutes**.  Use `"summary"` for interactive exploration; reserve `"full"` for deep-dive diagnostics.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | `null` | Scope to one pattern; omit for all |
| `detail` | string | `"summary"` | `"summary"` = fast; `"full"` = adds temporal_quality, forecast trends and event-rate divergence (**slow on large spheres**) |

**Response shape:** `{"patterns": [...per-pattern entries...], "cross_pattern_discrepancy": dict | null, "advice_by_warning_type": {type: advice}, "advice_texts": {ref: advice}}`. `advice_by_warning_type` holds the remediation text for each `dim_quality_warnings[].type` once; it is absent when no pattern has warnings. A type whose advice differs between warnings (`dead_dim` on a score dim, a non-score dim of a calibrated pattern, or a θ pattern) keeps it per warning: a text that repeats is sent once in `advice_texts` (`{ref: text}`) and the warning carries `advice_ref`; a text that occurs once stays inline as `advice`. The `cross_pattern_discrepancy` field is populated only when `pattern_id` is omitted and the sphere has at least two patterns sharing the same `entity_line`; otherwise it is `null`. Each `pairs[]` entry carries `pattern_a`, `pattern_b`, `shared_line`, the four bucket counts (`n_anomalous_only_in_a`, `n_anomalous_only_in_b`, `n_anomalous_in_both`, `n_anomalous_in_neither`), and `jaccard_anomaly_overlap` (intersection-over-union of anomalous primary_keys, `null` when both anomaly sets are empty).

**Returns per pattern:**

| Field | Description |
|-------|-------------|
| `pattern_id` | Pattern identifier |
| `entity_count` | Total entities in the pattern |
| `anomaly_rate` | Fraction of entities with the stored `is_anomaly` flag (see [One verdict](#hypertopos-mcp--tool-reference)) — the same count `find_anomalies` and `anomaly_summary` use. `null` when the pattern has no entities. |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` — see [Calibration contract](#hypertopos-mcp--tool-reference) |
| `theta_norm` | (patterns flagged by θ only) Shape-space radius at the anomaly percentile — the anomaly boundary. Absent on calibrated patterns, where the boundary is `conformal_p ≤ 1 − anomaly_percentile/100` |
| `mean_delta_norm` | Population mean distance from centroid |
| `geometry_mode` | `"binary"`, `"continuous"`, or `"mixed"` — see below |
| `calibration_health` | (patterns flagged by θ only) `"good"` (1–20% anomaly rate), `"suspect"` (<1% or >20%), `"poor"` (<0.1% or >30%). Absent on calibrated patterns, whose rate is the alarm budget by construction |
| `theta_sensitivity_summary` | (patterns flagged by θ only, when the build recorded it) `{stable_band_from, stable_band_to, stable_band_length, n_cliffs, theta_at_p95}`: how θ moves across nearby percentiles. Absent on calibrated patterns |
| `inactive_ratio` | Fraction of anchor entities at the dominant low-activity mode (only reported when >25% of population is below median). See below. |
| `has_temporal` | `true` when the pattern has temporal slices |
| `profiling_alerts[]` | Dimension-level outlier clusters detected at build time. Each entry: `{entity_line, dimension, p25, p50, p75, p99, max, ratio, alert}` where `alert` starts with `"extreme cluster"` (ratio > 3.0) or `"medium cluster"` (ratio 1.5–3.0). Absent = no outlier concentration. |
| `dim_quality_warnings[]` | Silent build-time failures of z-score / `delta_norm` semantics. Only the pattern's own dims are audited. On a calibrated pattern (`score_dims`), which ranks each score dim, kind tags and the z-score shape never reach the verdict: only `dead_dim`, `below_scale_floor` and `signed_tail_concentration` are reported there (`sparse_dim`, `negative_space`, `kind_mismatch` and `dominant_dim_mass` describe the declared kind and z-score scale, which the verdict does not use). Each entry: `{type, dim_label, reason}` (pattern-level auditors also carry `evidence_value` + `threshold`); the remediation text is in the top-level `advice_by_warning_type[type]` (kept inline as `advice` only when one type carries different texts). Per-dim and pattern-level `type` values: `"dead_dim"` (sigma_diag at or below the build's scale floor of 0.01, where every sigma is floored, and the values do not vary — on a calibrated pattern a score dim is judged on its score reference, which ranks the values, any other dim on the cached min / max; the dim is constant, its z-score means nothing and the dim silently dilutes other dims' signal; on a calibrated pattern it fires for every dim: a score dim adds nothing to the verdict, any other dim adds nothing to the `delta_norm`-based tools; a property column — a 0/1 presence flag whose scale floor is 0.2, not 0.01 — is dead when every row has it or none does, while a rare flag at that floor is not reported; the `dead_dimensions` of `find_clusters`, `get_centroid_map` and `contrast_populations` name the same dims), `"below_scale_floor"` (sigma_diag at the floor while the values vary — their spread is smaller than the floor, as for a column of tiny values: not dead, and a calibrated score dim still counts in the verdict, but `delta_norm`-based tools such as drift, similarity and clusters see almost no change on it; rescale the column, e.g. log or a unit change), `"sparse_dim"` (median == 0 with p99 > 0 — mostly-zero with rare nonzero, gaussian z-score assumption is wrong; Bregman divergence with poisson / bernoulli kind tag is the correct distance), `"dominant_dim_mass"` (pattern-level: one dim accounts for ≥70% of population p99-tail variance — the pattern is effectively a one-dim detector; cross-check per-polygon `reliability_flags.single_dim_driven` incidence on top-N anomalies), and `"negative_space"` (gaussian-declared dim with median == 0 — the gaussian z-score is wrong because the empirical distribution is point-mass-at-zero rather than centered on the mode; re-declare with `kind='bernoulli'` or `kind='poisson'`). `reason` carries the offending value; the advice text is concrete remediation. Use the pattern-level types (`dominant_dim_mass` and `negative_space`) to spot sphere-level calibration problems before drilling into per-entity anomalies. Computed from cached pattern state (plus the stored score reference's quantile sketch on a calibrated pattern), no data scan. Absent = no failure mode detected. |
| `trends[]` | Per-metric population forecasts when pre-computed data exists: `{metric, current_value, forecast_value, direction, horizon, reliability}`. Metrics: `anomaly_rate`, `mean_delta_norm`, `entity_count`. Direction: `"rising"`, `"falling"`, `"stable"`. Uses Holt's double exponential smoothing (alpha=0.3). |
| `temporal_quality` | (`detail="full"` only) `{signal_quality: "persistent"/"volatile"/"mixed"/"insufficient_data"}` (`"insufficient_data"` = no anomalous slice is followed by another slice, so persistence cannot be measured) — persistence of anomaly signals across time slices |
| `event_rate_divergence_alerts[]` | (`detail="full"`, anchor patterns only) Entities with high event anomaly rate (>15%) but below-theta static delta_norm — invisible to `find_anomalies`. Each entry: `{pattern_id, event_pattern_id, entity_key, event_anomaly_rate, delta_norm, theta_norm, alert}`. Top 20 by rate. Absent = no divergence detected. |
| `suggested_next_step` | (`detail="full"`, only when `event_rate_divergence_alerts` present) Actionable hint to run windowed `aggregate(time_from, time_to)` to confirm when the event burst happened. |
| `dimension_kinds` | Compact summary of per-dimension distribution families, e.g. `"bernoulli x4, poisson x2, gaussian x8"`. |

**Geometry mode meanings:**

| Mode | Description |
|------|-------------|
| `"binary"` | Edges encoded as 0/1 indicators. Anomaly detection has minimal gradation. |
| `"continuous"` | Edges have rich value distribution. Full analytical expressiveness. |
| `"mixed"` | Some dimensions binary, some continuous. Binary dimensions contribute less signal. |

**Inactive ratio interpretation:**

| Value | Meaning |
|-------|---------|
| < 0.10 | Most entities active; anomalies reflect genuine structural deviations |
| 0.10–0.50 | Significant inactive segment; mu is shifted toward inactivity |
| > 0.50 | Zombie-dominant population; `is_anomaly=true` often means "active entity", not "problematic entity" |

---

### `check_alerts`

Evaluates the built-in geometric health checks across all patterns and returns any triggered alerts.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | `null` | Pattern to check. When `null`, all patterns are scanned. |

**Returns:** `alerts[]` sorted by severity (HIGH first). Alert types: `anomaly_rate_spike`, `population_size_shock`, `high_anomaly_rate` (>30%), `theta_miscalibration` (includes >20% detection), `regime_changepoint`, `calibration_drift`, `calibration_age` (MEDIUM: the pattern's calibration is older than 60 days, so its p-values drift as the population moves — `recalibrate(pattern_id)` refreshes it — `details` carries `age_days`, `max_age_days`), `alarm_rate_drift` (MEDIUM: among rows written since the last calibration, the flagged count exceeds the alarm budget at a one-sided p < 0.01 (beta-binomial: the rows share one calibration) — the population has moved; `recalibrate(pattern_id)`, ideally on a branch first — `details` carries `n_new`, `flagged`, `expected`, `p_value`; not emitted for per-group calibrated patterns, which do not support incremental ingest, nor on spheres built before new rows were calibrated out of fold, whose new rows over-flag), `population_drift` (MEDIUM: the rows written since the last calibration no longer follow the calibrated population, by the same test Spark's `calibration_status` reports as `drift`: their `conformal_p` against uniform and each dimension against the population's distribution, read back from the stored score deltas, with a combined false-alarm rate of up to about 2.5 % when nothing has changed (about half that on spheres built before new rows were calibrated out of fold, where only the dimension test runs); it also catches shifts that leave the flagged count normal — `details` carries `rows`, `flagged`, `alarm_rate`, `expected_alarm_rate`, `p_distribution`, `p_dimensions`, `drifted_dimensions`, `p_flag_count`, `status`; at least 100 rows; on spheres built before new rows were calibrated out of fold only the dimension test runs and `p_distribution` is null; a value below the smallest or above the largest calibrated value counts as that end value, so a shift only past a mostly-tied end, such as below a dimension that is mostly zero, can be understated).

---

### `detect_data_quality_issues`

Scans a pattern for **geometric integrity** issues: coverage gaps, degenerate polygons, high/zero anomaly rates, theta ceiling effects. Checks structural quality only — domain-level outliers (unusual values, truncated dates) are not detected here; use `find_anomalies` for those. On calibrated patterns (non-empty `score_dims`), the `theta_ceiling` check is skipped because θ is not their anomaly boundary.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to inspect |
| `sample_size` | int | `null` | Subsample N entities before scanning. Ignored when `sample_pct` is set and resolves to a smaller sample. |
| `sample_pct` | float | `null` | Fraction of geometry to scan (e.g. `0.05` for 5%) |

**Returns:** `issues[]` with type, severity, and description.

---

### `find_conformance_violations`

Returns entities violating declarative compliance rules defined on a pattern. Reads the sidecar Lance dataset persisted by the builder when `conformance_rules:` is declared on the pattern in `sphere.yaml`. Sub-second response — pure Lance scan with filter pushdown.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern declaring the `conformance_rules` |
| `rule_id` | string | `null` | Filter to a single `rule_id`; null returns all rules |
| `severity_min` | string | `"low"` | Filter to rules at this severity or higher; ranks are `"low"` < `"medium"` < `"high"` < `"critical"` |
| `top_n` | int | `100` | Cap on returned violations |

**Returns:** `{pattern_id, n_violations, violations[] ({primary_key, rule_id, severity}), rules_evaluated, manifest ({rule_set_hash, evaluated_at, n_rules}), warnings, follow_up}`.

**Notes:** Conformance violations are independent from `delta_norm` anomalies — an entity can be one, the other, or both. High-value workflow: pick top violators → `investigate_entity(primary_key)` on each to drill into whether the rule break is also accompanied by geometric anomaly. Rule-set hash mismatch (sidecar built against a different ruleset) surfaces as a `warnings` entry without raising — the builder is the authoritative re-evaluator, this primitive is read-only. Invalid input returned as `{"error": ..., "pattern_id": ...}` JSON.

---

### `audit_pattern_dims`

Per-dim calibration audit of a pattern. Reports raw population moments alongside positive/negative class moments, Cohen's d separation, and the per-dim component of the Fisher LDA direction vector when label-aware calibration is available. Each row carries a categorical `recommended_action` flagging whether the dim should be kept, split, dropped, or investigated further.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to audit |
| `top_k` | int | `10` | Cap on returned rows, sorted by \|`cohens_d_pos_neg`\| descending |

**Returns:** `{pattern_id, label_aware_available, n_dims_total, n_dims_returned, dims[] ({dim_label, mu, sigma, mu_pos, sigma_pos, mu_neg, sigma_neg, cohens_d_pos_neg, auroc_per_dim, direction_component, recommended_action}), vector_index_health, intrinsic_displacement_mean, extrinsic_displacement_mean}` (the two means are always present, `null` when the pattern has none). When label-aware calibration is unavailable, also emits a top-level `reason` and dim rows carry only `mu`, `sigma`, `recommended_action`.

Every response also carries a `vector_index_health` block reporting ANN (IVF) index staleness for the pattern's geometry: `{pattern_id, line_id, index_present, index_type, num_indexed_rows, num_unindexed_rows, total_rows, indexed_fraction, num_partitions, is_stale, stale_threshold, recommendation}`. `is_stale` is `true` when incrementally-appended rows sit outside the index (unindexed fraction > `0.1`), meaning ANN-backed tools such as `pi10_attract_trajectory` currently miss those rows until the next reindex. Metadata-only read — no geometry column scan.

**Decision tree** for `recommended_action` (applied in order, first match wins):

| Predicate | Action |
|-----------|--------|
| `dimension_kinds[dim] == "gaussian"` AND `|direction_component| < 0.05` AND `cohens_d_pos_neg >= 0.3` | `"kind_mismatch_review"` |
| `cohens_d_pos_neg < 0.1` | `"drop_low_separation"` |
| `cohens_d_pos_neg >= 0.1` AND `|direction_component| < 0.05` | `"investigate_drift"` |
| `cohens_d_pos_neg >= 0.5` AND `sigma > 2 * max(sigma_pos, sigma_neg)` | `"split"` |
| otherwise | `"keep"` |

**Notes:** Label-aware calibration is populated by the builder when the sphere is built with the YAML `label_audit:` block. Spheres without that block return the fallback shape (raw `mu` / `sigma` only). Cohen's d uses the pooled-std formula `|mu_pos − mu_neg| / sqrt((sigma_pos² + sigma_neg²) / 2)`; zero pooled denominator clamps to `0.0`. Dims present in `dim_labels` but missing from the calibration map fall back to `"keep"` with `null` label-aware fields.

```python
audit_pattern_dims(pattern_id="account_pattern", top_k=5)
```

Example response (full-field path, abbreviated):

```json
{
  "pattern_id": "account_pattern",
  "label_aware_available": true,
  "n_dims_total": 12,
  "n_dims_returned": 5,
  "dims": [
    {
      "dim_label": "risk_score",
      "mu": 0.42,
      "sigma": 0.31,
      "mu_pos": 0.78,
      "sigma_pos": 0.18,
      "mu_neg": 0.21,
      "sigma_neg": 0.15,
      "cohens_d_pos_neg": 3.42,
      "direction_component": 0.62,
      "recommended_action": "keep"
    }
  ],
  "vector_index_health": {
    "index_present": true,
    "index_type": "IVF_FLAT",
    "num_indexed_rows": 50000,
    "num_unindexed_rows": 0,
    "total_rows": 50000,
    "indexed_fraction": 1.0,
    "is_stale": false,
    "recommendation": "index covers all rows — ANN tools see the full population"
  }
}
```

---

### `audit_label_alignment`

Fisher LDA direction alignment audit. Where `audit_pattern_dims` describes the per-dim moments and Fisher axis components, this tool answers the orthogonal question — "does the projection of polygons onto that axis actually separate the two labelled classes?" — by computing AUROC of `delta_norm_signed` against the binary label declared in `sphere.yaml`'s `label_audit:` block.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to audit |
| `top_n` | int | `10` | Cap on returned `top_dims` rows, sorted by \|`direction_component`\| descending |

**Returns:** `{pattern_id, auroc, n_pos, n_neg, top_dims[] ({dim_label, direction_component, abs_direction, cohens_d_pos_neg}), label_aware_available, elapsed_ms}`. Returns a fallback shape (`auroc: null`, `n_pos: null`, `n_neg: null`, `top_dims: []`, `label_aware_available: false`, top-level `reason`) when the pattern was built without a `label_audit:` block, the sphere lacks the top-level `label_audit` block, the geometry's `delta_norm_signed` column is fully null, or the joined sample has zero positives or zero negatives.

**Notes:** AUROC is computed via the Mann-Whitney rank-sum identity with average-rank tie handling — equivalent to `sklearn.metrics.roc_auc_score(labels, scores)`. Sibling to `audit_pattern_dims`; call both for a complete label-aware audit (per-dim recommended actions + holistic AUROC).

```python
audit_label_alignment(pattern_id="account_pattern", top_n=5)
```

Example response (full-field path, abbreviated):

```json
{
  "pattern_id": "account_pattern",
  "auroc": 0.94,
  "n_pos": 1820,
  "n_neg": 18430,
  "top_dims": [
    {
      "dim_label": "risk_score",
      "direction_component": 0.62,
      "abs_direction": 0.62,
      "cohens_d_pos_neg": 3.42
    }
  ],
  "label_aware_available": true,
  "elapsed_ms": 18.4
}
```

---

### `line_geometry_stats`

Edge distribution and coverage for one relation line within a pattern.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern containing the relation |
| `line_id` | string | required | Relation line to analyze |
| `sample_size` | int | `null` | Entities to sample |
| `sample_pct` | float | `null` | Fraction of geometry to scan |

**Returns:** Edge count distribution, coverage fraction, mean/std/percentiles.

**Warning:** O(n) full scan — 5–30 s on >500K entities. Do not call in a loop; use `aggregate` for bulk stats. Use only to diagnose a specific relation.

---

## Entity Discovery & Search

### `search_entities`

Exact-match entity lookup by a single property value.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `line_id` | string | required | Entity line to search |
| `property_name` | string | required | Column name |
| `value` | string | required | Exact value (case-sensitive). Bool columns accept `"true"`/`"false"`. |
| `top_n` | int | `20` | Max results to return |

**Returns:** `entities[]` (`primary_key`, `status`), their properties in one table `properties` = `{columns: [primary_key, …], rows}`, `total` (all matches), `returned` (slice size). On zero matches the response adds a `hint` (the match is case-sensitive — suggests `search_entities_fts` for a token match and `get_line_schema` to confirm the column).

Use `top_n=1` to count matches cheaply without fetching full payloads.

---

### `search_entities_fts`

Full-text BM25 search across all indexed string columns of a line.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `line_id` | string | required | Entity line to search |
| `query` | string | required | Token query — space-separated tokens are OR'd |
| `top_n` | int | `20` | Max results; ordered by relevance (highest BM25 score first) |

**Returns:** `entities[]` (`primary_key`, `status`) and their properties in one table `properties` = `{columns: [primary_key, …], rows}` (storage bookkeeping columns `version` / `created_at` / `changed_at` are not returned); no `total` field — FTS returns only the top-`top_n` matches.

**Notes:** Requires INVERTED index built by GDSBuilder. Manually constructed spheres without this index raise an error; use `search_entities` instead. Check `has_fts_index` in `get_sphere_info`.

---

### `search_entities_hybrid`

Fuses ANN vector similarity and BM25 full-text search into one ranked result.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Reference entity key (e.g. `"100428738"`). Must be an actual entity key — NOT a line name or pattern ID. Obtain from `walk_line` or `search_entities`. |
| `pattern_id` | string | required | Pattern (determines geometry and line) |
| `query` | string | required | BM25 text query |
| `alpha` | float | `0.7` | Vector weight in fusion: 0.0 = pure text, 1.0 = pure vector |
| `top_n` | int | `10` | Number of results |
| `filter_expr` | string | `null` | Lance SQL predicate for pre-filtering candidates |

**Returns:** `results[]` sorted by `final_score` desc, each with `vector_score`, `text_score`, `final_score`; anchor-line properties in one table `properties` = `{columns: [primary_key, …], rows}` (compact format keeps text columns, dropped names in `omitted`).

**Notes:** Requires INVERTED index. Check `has_fts_index` in `get_sphere_info`.

---

### `get_line_schema`

Returns column schema for a line.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `line_id` | string | required | Entity line |

**Returns:** `columns[]` (`{name, type}`), `total_rows`.

**Notes:** For spheres built with GDSBuilder, `get_sphere_info` already contains this data in memory (zero I/O). `get_line_schema` falls back to a Lance scan on legacy spheres without embedded columns.

---

### `get_line_profile`

Profiles a single property column directly from the points table — no event scan required.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `line_id` | string | required | Entity line |
| `property_name` | string | required | Column to profile |
| `group_by` | string | `null` | Column to group numeric stats by |
| `top_n` | int | `50` | Max distinct values to return (string/bool columns) |

**Returns by column type:**

| Column type | Returns |
|-------------|---------|
| String / bool | Value distribution: distinct values + counts |
| Numeric | Statistics: min, max, mean, std, median |
| Timestamp | Range: min, max |

With `group_by`: returns per-group numeric stats (mean/std/min/max per group value).

```python
get_line_profile("accounts", "region")                            # string distribution
get_line_profile("accounts", "balance_volatility")                # numeric stats
get_line_profile("accounts", "balance_volatility", group_by="region")  # stats per region
```

---

## Navigation

### `goto`

Where is this entity? Sets navigator position to a named entity on a line (π1 entry point); `get_polygon` then reads that position.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `line_id` | string | required | Line containing the entity |

**Returns:** Entity properties at that position.

---

### `walk_line`

Walks one step along a line to the next or previous entity (π1).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `line_id` | string | required | Line to walk |
| `direction` | string | `"+"` | `"+"` = next entity, `"-"` = previous entity |

**Returns:** Current entity position after the step.

**Notes:** Requires current position to be a Point on the given line; from a Polygon or Solid position (after `get_polygon` jumps or `dive_solid`) the error says to call `goto(primary_key, line_id)` first. On large lines (100k+ points) this reads the full points table on every call — prefer `search_entities` or `aggregate` for bulk traversal.

---

### `jump_polygon`

Jumps from current entity through a polygon edge to a related entity on another line (π2).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `target_line_id` | string | required | Destination line |
| `edge_index` | int | `0` | Which alive edge to follow when multiple exist |

**Returns:** Target entity properties, `total_edges_to_target` (use to discover multi-edge count).

**Multi-edge navigation:** When `total_edges_to_target > 1`, iterate with higher `edge_index` values to visit all related entities.

**Continuous edges:** Patterns with `edge_max > 0` store edge counts, not foreign keys (`point_key=""`). `jump_polygon` raises `ValueError` on these patterns — use `aggregate` or `group_by_property` instead.

```python
jump_polygon("operations")              # edge_index=0, response: total_edges_to_target=3
jump_polygon("operations", edge_index=1)
jump_polygon("operations", edge_index=2)
```

---

### `emerge`

Emerges from current polygon or solid to a synthetic Point (π4). Position becomes `line_id="emerged"`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| _(none)_ | — | — | — |

**Returns:** Synthetic Point with `entity_properties` populated only when called after `dive_solid` (null after `get_solid`).

Call `goto(primary_key, original_line_id)` to resume navigation.

---

### `get_position`

Returns the current navigator position without moving.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| _(none)_ | — | — | — |

**Returns:** Current position type (Point / Polygon / Solid), `primary_key`, `line_id`.

---

## Geometry

### `get_polygon`

Reads the polygon (current geometric shape) for the entity at the current navigator position.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to read geometry from |

**Returns:**

| Field | Description |
|-------|-------------|
| `delta` | Z-scored delta vector — each component is `(shape − mu) / sigma`. Full format only (and compact when two dims share a label) |
| `delta_by_dim` | Compact format: the same delta as a `{dim: value}` map |
| `delta_norm` | L2 norm of delta vector |
| `score_rank_pct` | Rank of the entity's anomaly score in the population (0–100): `anomaly_score` on calibrated patterns, `delta_norm` otherwise |
| `is_anomaly` | The stored verdict (see [One verdict](#hypertopos-mcp--tool-reference)): calibrated patterns `conformal_p ≤ 1 − anomaly_percentile/100` (the alarm budget); other patterns `delta_norm ≥ theta_norm` |
| `edges[]` | Alive edges: `{line_id, point_key, direction}` |
| `related_properties` | Properties of the entities the edges point to, one `{columns: [point_key, …], rows}` table per line (event polygons) |
| `properties` | The entity's own row; for anchor entities compact format keeps text values (dropped names in `omitted.properties`), an event keeps its whole row |
| `dim_edges[]` | Compact format: the alive dimension-line edges (no point key, not jumpable) as a list of dimension names (the pattern's dimension labels, a derived dimension by its bare name) instead of one `edges[]` entry each; `edges[]` then holds the entity edges only. The full format keeps them in `edges[]`. |
| `anomaly_dimensions[]` | When `is_anomaly=true`: the top 3 dimensions driving the anomaly, each with at least 5 % of the evidence (see [Per-dimension evidence](#hypertopos-mcp--tool-reference)). On a calibrated pattern `{dim, z, pct_of_total}`: the score dimension, its rank-Gaussian coordinate and its share (percent) of the calibrated evidence, the split `explain_anomaly.top_dimensions` reports. On a θ pattern `{dim, delta, pct_of_total}`: the stored delta and its share (percent) of `delta_norm²`. |
| `witness` | Minimal subset of dimensions that certifies the anomaly alone: `{witness_size, witness_dims[], delta_norm}`, each dimension `{dim, delta}`. Patterns without the calibrated score only |
| `repair` | Minimal subset of dimensions to fix to become non-anomalous: `{repair_size, repair_dims[], residual_norm}`, each dimension `{dim, delta}`. Patterns without the calibrated score only |
| `anomaly_score` | Calibrated patterns: the fused evidence score (mean of the population ranks of the pattern's `score_axes`) — higher = more anomalous. Omitted when it equals `delta_norm` |
| `conformal_p` | Calibrated patterns only: conformal p-value against the fitted population — the fraction of the calibration reference scoring at least as high; lower = more anomalous. Absent on a θ pattern, whose verdict is `delta_norm` against θ |
| `score_delta` | Calibrated patterns: `{dim: z}` over `score_dims`, the rank-Gaussian coordinates the score is computed on |
| `theta_norm` | Patterns without the calibrated score: the anomaly threshold `delta_norm` is compared with (the row's group θ on a pattern with `group_by_property`); `witness` and `repair` are taken against it |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` — see [Calibration contract](#hypertopos-mcp--tool-reference) |
| `n_anomalous_dims` | (precision stack) Count of dimensions above p99 threshold |
| `bregman_divergence` | Distribution-aware anomaly distance (sum of per-dimension Bregman terms). |
| `anomaly_confidence` | Bootstrap stability score (0–1). Omitted when bootstrap was skipped (N > 50K, `group_by_property`) and on calibrated patterns. |

---

### `get_solid`

Reads the temporal solid (deformation history) for an entity without changing navigator position.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern to read from |
| `timestamp_from` | string | `null` | ISO-8601 lower bound (inclusive) to reduce payload |
| `timestamp_to` | string | `null` | ISO-8601 upper bound (exclusive) to reduce payload |

**Returns:** `slices[]` (temporal snapshots, oldest first), `num_slices`, `base_polygon` (the entity's current polygon, as `get_polygon`), `theta_norm` (patterns flagged by θ only; absent on calibrated patterns), `inactive_slice_indices` (positions in `slices` of windows without events; present only when there are some — such a window holds the same "absence" vector every time and is not a position of the entity); which dimensions vary over time is read from the entity's whole stored history, so a time-filtered call marks each window as the unfiltered call does). Compact format: `base_polygon` compacted as in `get_polygon`, slices without null `changed_property` / `changed_line_id`, and one `slice_dim_labels` header naming the components of every slice's positional `delta_snapshot` (slices may carry fewer dims than the pattern — the leading ones).

When the solid has at least 3 active slices, also returns `forecast`, extrapolated from the active slices only. The last window of the data usually runs past the last event the sphere was built from (`temporal_data_end`, recorded at build), so it covers only part of its span and holds a partial count: when the entity's last active slice is that window, the forecast extrapolates from the slices before it (and needs 3 of them), while staleness is still judged on it. Spheres built before the data end was recorded keep that slice:

| Forecast field | Description |
|----------------|-------------|
| `predicted_delta_norm` | Predicted slice `‖delta‖` at the next window |
| `current_is_anomaly` | Is it anomalous now? The stored verdict (`is_anomaly` of `base_polygon`) on every pattern, so on a θ pattern with per-group statistics or mixture components it is the row's own group θ that decided it, not the population `theta_norm` |
| `last_slice_delta_norm` | Calibrated patterns: `‖delta‖` of the last active slice the forecast uses (a partial last window left out), on the same per-window scale as `predicted_delta_norm` — compare the two for the trend |
| `current_delta_norm` | Other patterns: `base_polygon.delta_norm` |
| `forecast_is_anomaly` | Other patterns only: will the predicted slice cross the anomaly threshold? A calibrated pattern's verdict is not a threshold, so no forecast verdict is given there |
| `reliability` | `"high"` (≥10 slices, r²≥0.7), `"medium"` (≥5 slices or r²≥0.4), `"low"` |
| `stale_forecast_warning` | Present when the entity's last active slice starts more than 180 days before the population's latest data (the recorded time of the last event; on older spheres the end of the latest window); `reliability` overridden to `"low"` |
| `forecast_dims` / `forecast_theta_norm` | Other patterns, when the slices carry fewer dims than the pattern: the dims the prediction covers and the anomaly threshold over those same dims, which `forecast_is_anomaly` is judged against |

Slices hold per-window values, so their `delta_norm` lives on a different scale than the whole-history `base_polygon`; read the forecast as a trend of the slices, not as a prediction of the next base polygon.

**Notes:** Does not change navigator position. Event patterns are immutable (`num_slices` always 0). `base_polygon` is the current state; the history is in `slices`.

---

### `get_event_polygons`

Lists polygons for a specific entity in an event pattern.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `pattern_id` | string | required | Event pattern |
| `top_n` | int | `10` | Max polygons to return |
| `offset` | int | `0` | Skip first N polygons (pagination) |
| `filters` | list[dict] | `null` | Record-level field filters on the event line: `[{"line": "company_codes", "key": "CC-PL"}]`. Do not use for `is_anomaly` — use `geometry_filters` instead. |
| `geometry_filters` | dict | `null` | Filter by geometry columns before returning. See [Geometry Filters](#geometry-filters). |
| `sample` | int | `null` | Draw exactly N random polygons |
| `sample_pct` | float | `null` | Draw a fraction (0.0–1.0) of polygons. Mutually exclusive with `sample`. |
| `seed` | int | `null` | Random seed for reproducible sampling |

**Returns:** `polygons[]` (no per-polygon `type`; `pattern_id` only when it differs from the requested one), `properties` (each event's own row from the event line — amount, date, … — keyed by `primary_key`), `related_properties` (the referenced entities' properties, one table per line; see [Related properties](#hypertopos-mcp--tool-reference)), `total` (unfiltered count for entity), `total_unfiltered` (all entries regardless of filters), `capped_warning` when `top_n` was reduced by the adaptive cap, `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)). Anomalous polygons carry `anomaly_dimensions`; compact format drops their positional `delta`, and `dim_labels` is attached while any polygon keeps one.

**Hard cap:** Adaptive — computed from edge count to stay under ~50K chars (e.g. 15 for 10-edge patterns, 18 for 8-edge patterns). Use `offset` for pagination or `aggregate` for bulk counts.

```python
get_event_polygons("2", "tx_pattern", top_n=10, offset=0)   # page 1
get_event_polygons("2", "tx_pattern", top_n=10, offset=10)  # page 2
```

---

## Anomaly Detection

### `find_anomalies`

Lists the `top_n` entities most likely to be anomalous in a pattern, ranked by the pattern's own score — the screening question "which 100 accounts should an analyst see first".

**Calibrated patterns** (non-empty `score_dims` in `get_sphere_info`; every continuous anchor pattern whose dimensions are point properties): the selection is the stored `is_anomaly` — `conformal_p ≤ 1 − anomaly_percentile/100`, the calibrated alarm budget (at the 95th percentile, at most 5 % of the fitted population is flagged; each entity scored later is flagged with probability at most 5 % while the population does not move — a marginal guarantee per row, not a cap on a batch; `check_alerts` tests the batch) — and the order is `conformal_p` ascending, then `anomaly_score` descending. θ is not the boundary on these patterns, so the shape-space options `radius`, `metric="Linf"`, `dimension_weights`, `rank_by="delta_norm"` / `"signed_confidence"`, `boundary_aware` and `min_confidence > 0` raise an error. **Other patterns** (event, GMM, discrete) rank by `delta_norm` against θ and accept every option; their rows carry no `conformal_p`, because their verdict is not a p-value.

There is no entity-level FDR: the conformal p-values of the fitted population are its own ranks, so a BH / Storey cut over them cannot reject anything beyond the alarm budget. `fdr_alpha` is the level of the **cell gate** (`fdr_resolution` / `fdr_temporal_resolution`), which tests whether a region holds more anomalies than its size predicts.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to scan |
| `top_n` | int | `10` | Max results (subject to adaptive hard cap) |
| `offset` | int | `0` | Skip first N anomalies (pagination) |
| `radius` | float | `null` | Multiplies the `theta_norm` threshold (`null` = 1). >1 = looser boundary. Patterns without the calibrated score only. |
| `property_filters` | dict | `null` | Filter anomalous entities by property before ranking. Anchor/composite only. Syntax: `{"col": {"gt": X, "lt": Y}}`, `{"col": {"in": ["A", "B"]}}` or `{"col": "value"}`. AND semantics. |
| `rank_by_property` | string | `null` | Re-rank by raw property value instead of the score (direction set by `rank_order`; missing values last) |
| `rank_order` | string | `"desc"` | Direction of the `rank_by_property` ranking: `"desc"` (highest first) or `"asc"` (lowest first). `detect_pattern` picks `"asc"` for queries about low / lowest / few values |
| `rank_by` | string | `null` | `null` (default) = the pattern's own score: `conformal_p` ascending then `anomaly_score` descending on calibrated patterns, `delta_norm` otherwise. `"delta_norm"` (sort by `||delta||` desc) or `"signed_confidence"` (fuse `delta_norm_signed × \|lda_alignment\| × (1 − reliability_penalty)` descending; sign-preserving — anti-aligned polygons get negative scores and land at the bottom; requires a pattern rebuilt with `label_audit:` enabled, fails with a structured `GDSNavigationError` otherwise; incompatible with `select="diverse"`) — both for patterns without the calibrated score only. |
| `missing_edge_to` | string | `null` | Keep only anomalies with NO edge to this line (orphan detection) |
| `include_emerging` | bool | `false` | Append `emerging[]`: non-anomalous entities whose forecast crosses the threshold. Scans up to 100 entities. Only evaluated when `offset=0`. On a calibrated pattern `emerging` is empty with an `emerging_note` (the forecast tracks `delta_norm` against θ, which does not decide `is_anomaly` there). |
| `fdr_alpha` | float | `null` | Level of the cell gate (0–1 exclusive). Requires `fdr_resolution` or `fdr_temporal_resolution`; passing it alone raises an error. |
| `fdr_method` | string | `null` | Cell-gate FDR method: `"storey"` (default; Storey LSL estimator of the share of null cells) or `"bh"` (Benjamini-Hochberg, assumes every cell null). |
| `fdr_resolution` | string | `null` | Spatial hierarchy level name declared on the pattern's `fdr_hierarchy`. Survivors are gated to entities whose cell at this level is enriched in `is_anomaly` (hypergeometric upper tail per cell, BH / Storey over the cells of the level). Requires `fdr_alpha`. Survivors gain `cell_q_spatial` and `cell_path`. |
| `fdr_temporal_resolution` | string | `null` | Temporal hierarchy level name declared on the pattern's `fdr_temporal_hierarchy`. Same semantics as `fdr_resolution` on the temporal axis. Requires `fdr_alpha`. Survivors gain `cell_q_temporal` and `cell_path`. When both resolutions are set, an entity survives only if its cell clears every named spatial and temporal level; `cell_q_spatial` and `cell_q_temporal` then carry the conservative joint q. |
| `select` | string | `"top_norm"` | `"top_norm"` ranks by score descending. `"diverse"` applies submodular facility location to pick the K most geometrically diverse representatives — each result includes a `representativeness` count. |
| `metric` | string | `"L2"` | `"L2"` (pre-computed delta_norm, fast) or `"Linf"` (max single-dimension \|delta\|, runtime scan; patterns without the calibrated score only). Linf catches single-dimension spikes that L2 dilutes. Every result also carries `bregman_divergence` (per-dimension kind-aware scoring: poisson KL for counts, bernoulli KL for binary, gaussian for continuous), worth comparing with `delta_norm` on mixed-type patterns. |
| `min_confidence` | float | `0.0` | Keep only entities with `anomaly_confidence >= min_confidence` (0–1). `0.0` = no filter. Has no effect when `anomaly_confidence` is `None` (bootstrap was skipped). Requires `bregman_calibration=True` on the sphere. Patterns without the calibrated score only. |
| `dimension_weights` | dict | `null` | Optional `{dim_name: float}` mapping. Each weight multiplies the corresponding dim's contribution to the rank score before computing `delta_norm`. Missing dims default to `1.0`; explicit `0.0` silences a dim. Requires `metric` in `"L2"` or `"Linf"` (Bregman is precomputed and cannot be reweighted). Use to discount dims that fail a stratified correlation gate (NOISE → `0.0`, HEAVY-TAIL → `0.5`). Validates dim names against the pattern's labels and rejects negative / non-finite / non-numeric weights; `{}` is the same as `null`. Only `delta_norm` on the returned polygons is the weighted score; `delta`, `is_anomaly`, `bregman_divergence` and `score_rank_pct` come from storage. Patterns without the calibrated score only. |
| `sample_size` | int | `null` | Cap on geometry rows scanned. When set below the population size, a random sample is drawn before threshold filtering and ranking. Forces the in-process scan path. `null` = scan full population. |
| `boundary_aware` | bool | `false` | Stratified sampling — when `true`, half of `sample_size` is drawn from entities within `[0.8 × theta_norm, 1.2 × theta_norm]` (boundary band), the rest from the complement. Requires `sample_size`. Surfaces boundary cases under-represented under uniform sampling — useful for calibration audits. Patterns without the calibrated score only. |
| `summary` | bool | `null` | `null` follows the session response format: compact drops positional polygon `delta` (`anomaly_dimensions` stay) and numeric `properties` columns except the ranked / filtered ones, listed in `omitted`; full keeps everything and adds `dim_labels`. `true`: no polygon delta, edges or properties (smallest); each polygon keeps `primary_key`, `delta_norm`, `anomaly_score`, `conformal_p`, `is_anomaly`, `score_rank_pct`, `bregman_divergence`, the cell-gate fields, `reliability_flags` and `anomaly_dimensions` — call `get_polygon` for full per-polygon detail. `false`: everything. |

The `edges` list on each polygon (when present) keeps only jumpable entity edges: degenerate dim-line edges with an empty `point_key` are dropped for response size (an empty list is omitted; `total_edges` / `alive_edges` still report the counts). `get_polygon` returns the full edge list including dim lines.

**Returns:** `polygons[]`, `properties` (entity properties keyed by `primary_key`, see [Properties table](#hypertopos-mcp--tool-reference); absent with `summary=true`), `related_properties` (properties of entities referenced by polygon edges, one table per line), `clusters[]` (the returned anomalies grouped by driving dimension, shaped as in `anomaly_summary`), `total_found` (total stored `is_anomaly` flags), `found` (polygons in this page), `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)), `ranked_by` (`anomaly_score`, `delta_norm`, the `rank_by` value or the `rank_by_property` name), `capped_warning` when top_n was reduced. A calibrated pattern orders by `conformal_p` ascending, then `anomaly_score` descending: the two agree within one calibration, and rows added by incremental ingest (scored without the event axis) compare with built rows only by their p-value. On large patterns without the calibrated score, entities with an equal `delta_norm` are ordered by `primary_key`, so pages taken with `offset` do not overlap.

Each polygon in `polygons[]` includes (no per-polygon `type` or `pattern_id`; both are constant for the call):

| Field | Description |
|-------|-------------|
| `anomaly_score`, `conformal_p`, `score_rank_pct` | Calibrated patterns: the fused evidence score, its conformal p-value against the fitted population, and its population rank (0–100). Patterns flagged by θ carry `score_rank_pct` on `delta_norm` and no `conformal_p` (their verdict is `delta_norm` against θ, not a p-value); `anomaly_score` is omitted when it equals `delta_norm`. |
| `score_group` | Present on per-group calibrated patterns (`score_per_group: true`): the key of the reference that scored this entity — the group name, `"(small groups)"` for the pool, or `null` when the entity was scored against the whole population (unseen group or undersized pool). On patterns with mixture components (`gmm_n_components`): the index (`"0"`, `"1"`, …) of the component the entity was measured and flagged in. Omitted on other patterns. |
| `bregman_divergence` | Distribution-aware anomaly distance (sum of per-dimension Bregman terms). |
| `anomaly_confidence` | Bootstrap stability score (0–1): fraction of bootstrap resamples in which the entity is classified as anomalous. Omitted when bootstrap was skipped (N > 50K, `group_by_property`) and on calibrated patterns. |
| `total_impact` | Aggregate L2 norm of leave-one-out impact on coordinate calibration. Absent when the pattern is event-type or calibrated (the classes are flips of the θ verdict); `null` when `N<2` or the storage backend lacks shape reconstruction prerequisites. Use `find_calibration_influencers` for the full per-dim breakdown + classification context. |
| `classification` | One of `"hidden"` / `"distorter"` / `"standard_anomaly"` / `"normal"`. Same absent / null rules as `total_impact`. Use `find_calibration_influencers` for ranked entries within a specific cell. |
| `reliability_flags` | Per-polygon triage dict: `single_dim_driven` (bool — dominant dim carries >70 % of `delta_norm²`, likely a data-quality artefact rather than a multi-dim fraud signal), `dominant_dim` (string label, agrees with `explain_anomaly.top_dimensions[0].dim` on the same polygon), `dominant_dim_share` (float — the dominant dim's share of `delta_norm²`), `low_confidence_bucket` (bool — bootstrap-derived `anomaly_confidence` is below 0.5, the anomaly flag is fragile to population resampling), `confidence` (float or `null` — sanitises `NaN`/`±inf` to `null`), `flags` (list of triggered flag names). On a calibrated pattern the dominant dim and its share come from the `mahal` evidence split (the score dimension `explain_anomaly` ranks first), and the dict carries `single_dim_driven`, `dominant_dim`, `dominant_dim_share` and `flags` only. |
| `signed_confidence_score`, `lda_alignment`, `reliability_penalty` | Present only when `rank_by="signed_confidence"`. `signed_confidence_score` is `delta_norm_signed × \|lda_alignment\| × (1 − reliability_penalty)` (sign-preserved); `lda_alignment` ∈ `[-1, 1]` is the cosine on the LDA direction; `reliability_penalty` ∈ `[0, 1]` is `0.5 × single_dim_driven + 0.5 × low_confidence_bucket`. Non-finite values sanitised to `null`. |

**Hard cap:** Adaptive — edge-count-based, typically 15–51. Use `offset` to paginate, `anomaly_summary` for counts, or `aggregate_anomalies` for distribution analysis.

**Pagination example:**
```python
page0 = find_anomalies("tx_pattern", top_n=25, offset=0)
page1 = find_anomalies("tx_pattern", top_n=25, offset=25)
# Stop when offset >= page0["total_found"]
```

**Emerging anomalies** (`include_emerging=True`): each entry has `primary_key`, `current_delta_norm`, `predicted_delta_norm` (one step ahead), `reliability`, and the forecast's caveats when they apply: `forecast_dims` / `forecast_theta_norm` (the forecast was judged on the sliced dims only) and `stale_warning`. The forecast is the one `get_solid` reports: it needs ≥3 active slices, leaves out a partial last window, and judges the present by the stored verdict. Empty on a calibrated pattern, with `emerging_note`.

---

### `anomaly_summary`

Statistical overview of the anomaly population for a pattern.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to summarize |
| `max_clusters` | int | `20` | Maximum anomaly clusters to return (there are at most two per dimension). Set `0` for unlimited. |

**Returns:** `total_entities`, `total_anomalies` (stored `is_anomaly` flags), `anomaly_rate` (`null` when the pattern has no entities), `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)), `clusters[]` (anomalies grouped by their signed largest coordinate, largest group first; each `{label, count, driver_mean, examples}` — `label` is `"elevated: <dim>"` or `"missing: <dim>"`, `driver_mean` the mean value of that dim over the group, `examples` up to three keys), `total_clusters` (before the `max_clusters` cut), `delta_norm_percentiles` (`p50/p75/p90/p95/p99/max`), `top_driving_dimensions[]` (`{dim, pct_of_total}`: each dimension's share, in percent, of the squared coordinates summed over every anomaly, not only the shown clusters; shares under 5 % omitted); on patterns flagged by θ also `theta_norm` and `delta_norm_distribution` (absent on calibrated patterns, where θ decides nothing). On a calibrated pattern (non-empty `score_dims`) both group and share the calibrated score coordinates (`score_delta` over `score_dims`) that decided the verdict; elsewhere the shape-space `delta`. For why one entity is flagged use `explain_anomaly`.

---

### `aggregate_anomalies`

Aggregates the anomaly population by a property column — useful for understanding distribution without pagination.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to aggregate |
| `group_by` | string | required | Property column name to group by |
| `top_n` | int | `50` | Max groups to return, sorted by anomaly_count descending |
| `sample_size` | int | `null` | Subsample N entities from the anomaly population (for patterns with >500K entities) |
| `sample_pct` | float | `null` | Fraction to sample (mutually exclusive with `sample_size`) |
| `include_keys` | bool | `false` | When true, each group includes up to `keys_per_group` entity keys as a sample |
| `keys_per_group` | int | `5` | Number of sample keys to include per group when `include_keys=true` |
| `property_filters` | dict | `null` | Same syntax as `find_anomalies.property_filters` — narrows population before grouping |

**Returns:** `groups[]` (`{value, count}`), `total_anomalies`, `ungrouped_anomalies` (count of anomalies where the group column is null or missing), `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

### `explain_anomaly`

Why is this entity flagged? Full structured explanation combining severity, witness, repair, top dimensions, conformal p-value, reputation, and composite risk.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `pattern_id` | string | required | Pattern |

**Returns on a calibrated pattern** (non-empty `score_dims`): `severity` (`"normal"` when the stored `is_anomaly` is false, otherwise `"low"` / `"medium"` / `"high"` / `"extreme"` by how far `conformal_p` sits below the alarm budget `alpha = 1 − anomaly_percentile/100`), `conformal_p`, `anomaly_score`, `delta_norm` (shape-space, for reference only), `temporal_slices`, `reputation`; when not normal also `bits` (`−log2 conformal_p`, the evidence), `axes` (`{axis: {rank, bits}}` — each scoring axis's population rank and its share of `bits`; the shares sum to `bits`) and `top_dimensions[]` (`{dim, z, bits, pct_of_total}`: `z` is the dim's rank-Gaussian coordinate, `bits` its share of `axes.mahal.bits`, `pct_of_total` that share in percent of `bits`; every dimension with a share, largest first). On a per-group calibrated pattern (`score_per_group: true`) the response also carries `score_group`: the key of the reference that scored this entity (same as in `find_anomalies`). `reliability_flags` (the same dict as on `find_anomalies` polygons: `single_dim_driven`, `dominant_dim` — equal to `top_dimensions[0].dim` — `dominant_dim_share`, `flags`). No `theta_norm`, `ratio`, `witness`, `repair` or `composite_risk` on this branch.

Both branches also carry `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)); on a `score_per_group` pattern its `scope` and `n_ref` name the reference this entity was scored against. A θ pattern's response carries no `conformal_p`: its verdict is `delta_norm` against θ, not a p-value.

**Returns on other patterns:** `severity` (`"normal"` when the stored `is_anomaly` is false; otherwise `"low"` <1.1× / `"medium"` 1.1–1.5× / `"high"` 1.5–2.5× / `"extreme"` ≥2.5× theta), `ratio`, `witness`, `repair`, `reputation` (`{value, anomaly_tenure}`), `composite_risk`, `top_dimensions[]`, `reliability_flags` (per-polygon triage dict matching the `find_anomalies` field: `single_dim_driven`, `dominant_dim`, `dominant_dim_share`, `low_confidence_bucket`, `confidence`, `flags` — the `dominant_dim` value agrees with `top_dimensions[0]["dim"]` for the same polygon by construction).

On other patterns, each entry in `top_dimensions[]` is `{dim, kind, delta, pct_of_total}`: `dim` (dimension name), `kind` (`"gaussian"`, `"poisson"`, or `"bernoulli"` — the dim's distribution family, present when the sphere has dimension kinds), `delta` (signed stored delta for the dim), and `pct_of_total` (the dim's share of `delta_norm²` in percent, i.e. 100 × `delta²` over the sum of all dims' `delta²`). Entries are sorted by share, so `top_dimensions[0]` is the dim whose return to its population mean drops `delta_norm` most. This is the same metric behind `is_anomaly`, `witness`, `repair`, `find_anomalies.anomaly_dimensions` and `simulate_dimension_change`; on a pattern without Cholesky whitening, setting a dim to its mean lowers `delta_norm²` by exactly its `pct_of_total` percent. On a Cholesky-whitened pattern the stored delta is in whitened coordinates, so the share attributes to whitened coordinate *i*. Dimensions with a zero share are omitted.

---

### `find_diverse_explanations`

K diverse hypotheses for why an entity is anomalous. Greedy selection over per-dim shares of `delta_norm²` (each dim's `delta²`, the metric behind `is_anomaly`): hypotheses are strict disjoint (each dim appears in at most one hypothesis) — the greedy adds dims to a hypothesis until joint contribution meets `min_contribution_share`, then moves to the next. Use after `explain_anomaly` to broaden investigation paths when the single ranking is not enough — e.g. when `reliability_flags.single_dim_driven` is `true` and you want to know "what else is going on" beyond the dominant dim.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity id to explain |
| `pattern_id` | string | required | Pattern the entity belongs to |
| `n_hypotheses` | int | `3` | Requested K diverse hypotheses |
| `min_contribution_share` | float | `0.10` | Per-hypothesis joint share floor as a fraction (0.0-1.0; `0.10` = 10%, while `joint_contribution_pct` reports percent 0-100). Hypotheses below this floor are dropped, which drives the graceful degradation |
| `validate` | bool | `false` | When `true`, each hypothesis is validated by `simulate_dimension_change` (override its dims to population mu; on a calibrated pattern each score dimension is instead set to its reference median, and the `validation` block adds `conformal_p_after_override`) |

**Returns:**

| Field | Description |
|-------|-------------|
| `primary_key` | Echoed entity id |
| `pattern_id` | Echoed pattern id |
| `delta_norm` | Entity's current `delta_norm` |
| `theta_norm` | Pattern's anomaly threshold — θ patterns only (absent on a calibrated pattern, where θ decides nothing) |
| `calibration` | With `validate=true`: `{status, guarantee, scope, n_ref, calibrated_at}` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |
| `n_hypotheses_requested` | Echoed `n_hypotheses` |
| `n_hypotheses_returned` | Actual hypothesis count after greedy selection and floor-filtering |
| `hypotheses[]` | Ranked list of `{hypothesis_id, dim_labels, joint_contribution_pct, narrative, validation?}` (each a minimal disjoint dim set) |
| `diversity_score` | Mean pairwise `(1 - Jaccard)` over hypothesis dim sets, or `null` when fewer than two hypotheses are returned (no pair to compare) |
| `degraded_reason` | `null` when K hypotheses returned, `"insufficient_diverse_mass"` when graceful degradation kicked in |

**Notes:** Pure recomputation over the stored polygon; no storage scan. Hypotheses are strict disjoint — each dim appears in at most one hypothesis. When remaining mass can't meet the `min_contribution_share` floor, fewer hypotheses are emitted with `degraded_reason="insufficient_diverse_mass"` — the correct semantic for single-dim-driven entities (no alternative diverse explanation exists). Routes through the same per-dim contribution primitive that `explain_anomaly.top_dimensions` and `reliability_flags.dominant_dim` use, so the multi-hypothesis ranking stays semantically aligned with the single-explanation surface. `validate=true` adds a `validation` sub-block per hypothesis (`{delta_norm_after_override, neutralizes_anomaly}`); on a calibrated pattern each score dimension is set to its reference median (not μ) and the block also carries `conformal_p_after_override`. On a pattern without Cholesky whitening a hypothesis with joint share `s` leaves `delta_norm_after_override² = (1 − s) · delta_norm²`, so whether it neutralizes the anomaly follows from its share. Non-finite floats sanitised to `null` on the wire. Invalid input returned as `{"error": ..., "primary_key": ...}` JSON.

---

### `assess_anomaly_certainty`

How sure can I be that this entity is (or is not) anomalous? Agent-correctness composer — how confident should an investigator be in an entity's anomaly classification. Composes `explain_anomaly` (conformal_p, signed_confidence, single-dim driver), `get_entity_geometry_meta` (boundary band: `conformal_p` within `[alpha/2, 2·alpha]` of the alarm budget on calibrated patterns, `delta_norm` within `[0.8, 1.2] × theta_norm` otherwise), a stability sweep over `perturbation_alphas` (calibrated patterns only, sample-free), the pattern's calibration contract (staleness), and `cross_pattern_profile` (cross-pattern consistency) into one verdict.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to assess |
| `pattern_id` | string | required | Pattern holding the entity's geometry row |
| `perturbation_alphas` | list[float] | `[0.005, 0.01, 0.05]` | Alarm levels swept for stability on a calibrated pattern. At the pattern's own budget (`1 − anomaly_percentile/100`) the entity is stable when its stored `is_anomaly` is true; at any other alpha when its stored `conformal_p` (float32, a direct primary_key lookup) is `<= alpha` |

**Returns:**

| Field | Description |
|-------|-------------|
| `primary_key` | Echoed entity id |
| `pattern_id` | Echoed pattern id |
| `is_anomalous` | Stored classification from geometry row |
| `certainty_verdict` | `"high"` / `"medium"` / `"low"` / `"contested"` — confidence in the classification, NOT in anomaly status (a confidently-normal entity also gets `"high"`) |
| `certainty_score` | Float in `[0.0, 1.0]` — same signals as the verdict on a continuous scale |
| `conformal_p` | Conformal p-value from `explain_anomaly` (or `null`); calibrated patterns only, absent on a θ pattern |
| `signed_confidence` | Signed LDA-aligned confidence from `explain_anomaly` (or `null` when `label_audit` is not enabled on the pattern) |
| `stability_across_alphas` | `{alpha_str: bool \| null}` on a calibrated pattern (the sweep above); `null` for an alpha below the resolution floor `2/(n_ref+1)` (the smallest p a fitted member reaches) that the entity's own `conformal_p` does not reach — no entity can be flagged there, so the alpha is unresolved, not unstable (never the budget alpha); `null` on a pattern flagged by θ, which has no conformal decision to sweep — there the verdict leaves stability out and `near_data_boundary` (the θ band) is the fragility signal |
| `reliability_flags` | `{single_dim_driven, near_data_boundary, calibration_stale}` — derived from `explain_anomaly.reliability_flags`, the boundary band (see Notes), and `calibration.status != "ok"` |
| `cross_pattern_consistency` | `{n_other_patterns_anomalous, consistent_classification}` from `cross_pattern_profile`: the count of patterns other than `pattern_id` that also flag the entity, and `true` when at least one other pattern agrees with the focal classification (anomalous or normal) |
| `rationale` | Human-readable summary of the signals that held the verdict back (`Verdict 'medium' driven by: …`), followed by `Note: …` for a signal that does not move the verdict (cross-pattern disagreement only withholds the score bonus). Example: `"Verdict 'high': no check holds it back. Note: cross-pattern signals disagree on classification (0 of the other patterns flag it)."` |
| `recommended_next_steps` | List of suggested follow-up tool calls |
| `steps_status` | `{step_name: {ok: bool, error?: str}}` — per sub-composition success / failure, never null / missing (no `stability_sweep` step on a θ pattern) |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |

**Verdict rule (deterministic):**

If `is_anomalous == True`:
- stable at every alpha of `perturbation_alphas` (`stability_count == len(perturbation_alphas)`) AND not `single_dim_driven` AND not `near_data_boundary` AND not `calibration_stale` → `"high"`
- `stability_count == 0` (not stable at any swept alpha: every swept alpha is tighter than the budget and `conformal_p` exceeds them all) OR (`single_dim_driven` AND `near_data_boundary`) → `"contested"`
- stable at every alpha but held back from `"high"` by a flag → `"medium"`
- `stability_count == 1` (of several alphas) → `"low"`
- else → `"medium"`

Unresolved alphas (`null` in the sweep) are left out: `stability_count` and `len(perturbation_alphas)` count only resolved alphas, and `rationale` names the left-out alphas and the floor; when no alpha is resolved the rule reads as on a θ pattern. `perturbation_alphas` must name at least one alpha (an empty list raises). On a θ pattern there is no sweep and the rule reads as if stable at every alpha: the verdict comes from the flags alone.

If `is_anomalous == False`:
- not `near_data_boundary` AND not `calibration_stale` → `"high"`
- `near_data_boundary` → `"low"`
- else → `"medium"`

**Notes:** `near_data_boundary` is `conformal_p` within `[alpha/2, 2·alpha]` of the alarm budget `alpha = 1 − anomaly_percentile/100` on a calibrated pattern; on other patterns it reuses the `[0.8·theta_norm, 1.2·theta_norm]` band that `find_anomalies(boundary_aware=True)` uses for stratified sampling. Sub-composition failures (e.g. cross-pattern profile unavailable on event patterns) surface in `steps_status` rather than aborting — the verdict degrades gracefully on partial information. Strict-JSON sanitised (`±inf` / `NaN` → `null`). Returns `{"error": ..., "primary_key": ..., "pattern_id": ...}` JSON when the entity is not found in the pattern's geometry.

---

### `consensus_classification`

Do my detectors agree on this entity, or is it a single-detector hit / mixed-signal mule? Agent-correctness composer — single-entity view over the population sweep `classify_detector_consensus`. Scores the population, then extracts and routes the row for `primary_key`: surfaces the detector-agreement pattern (which detectors call the entity anomalous vs normal vs borderline) and a routing recommendation, so a single-detector hit is never mistaken for a corroborated consensus. Answers "do my detectors agree on this entity?" without re-scanning a ranked list. For the population ranking, use `classify_detector_consensus`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to classify |
| `pattern_id` | string | required | Pattern covering the entity (needs ≥2 patterns on the entity line for cross-detector consensus) |
| `sample_size` | int \| null | `10000` | Cap on geometry rows scored (`null` = full population). The focal entity is always scored, added to the sample when the draw missed it; `top_n` is forced high internally so a scored entity is never lost to list truncation |

**Returns:**

| Field | Description |
|-------|-------------|
| `primary_key` / `pattern_id` | Echoed identifiers |
| `found` | `true` when the entity was scored; `false` (with a `note`) only when it has no geometry row in the pattern — never an empty/None payload |
| `classification` | `"mixed_signal"` / `"anomalous_consensus"` / `"single_detector_signal"` / `"normal_consensus"` / `"insufficient_data"` (`null` when not found) |
| `anomalous_detectors` / `normal_detectors` / `borderline_detectors` | Detector-name lists |
| `n_detectors_fired` | Detectors that returned a p-value (incl. borderline) |
| `hmp` | Harmonic-mean p-value across detectors |
| `p_per_detector` | Per-detector p-value map |
| `population_rank` | The entity's rank in the full consensus sweep |
| `interpretation` | What the classification means operationally |
| `recommended_next_steps` | Routing per classification |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |

**Notes:** Strict-JSON sanitised (`±inf` / `NaN` → `null`). Returns `{"error": ..., "primary_key": ..., "pattern_id": ...}` when the underlying sweep raises (e.g. fewer than 2 patterns on the entity line).

---

### `calibration_drift_report`

Agent-correctness composer over `compare_calibrations`. Adds a threshold judgment the raw tool does not: a `drift_verdict` over `overall_drift_rms` plus a routing recommendation, so an agent comparing anomaly verdicts across two calibration epochs knows whether a difference reflects the entity or the recalibrated coordinate system. For the raw per-dimension μ/σ/θ table, use `compare_calibrations`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to inspect |
| `calibration_a` | int \| null | `null` | Starting epoch (`null` → second-to-last on disk) |
| `calibration_b` | int \| null | `null` | Ending epoch (`null` → latest on disk) |
| `top_n` | int | `10` | Number of top-drifted dimensions to surface |

**Returns:**

| Field | Description |
|-------|-------------|
| `pattern_id` | Echoed pattern id |
| `calibration_a` / `calibration_b` | Resolved epochs compared |
| `overall_drift_rms` | RMS centroid shift in σ units per dimension |
| `drift_verdict` | `"stable"` (rms < 0.10), `"moderate"` (0.10 ≤ rms < 0.30), `"significant"` (rms ≥ 0.30) |
| `schema_hash` | Calibration schema hash |
| `population_size_from` / `population_size_to` | Population sizes per epoch |
| `top_drifted` | Per-dim `DimensionDrift` list, sorted by \|μ shift\| desc |
| `interpretation` | What the drift verdict means for cross-epoch reasoning |
| `recommended_next_steps` | Routing per verdict (e.g. `decompose_drift` on significant drift) |

**Notes:** Strict-JSON sanitised (`±inf` / `NaN` → `null`). Returns `{"error": ..., "pattern_id": ...}` on equal epochs, single-epoch auto-resolve, or schema_hash mismatch.

---

### `diverse_explanations`

Agent-correctness composer over `find_diverse_explanations` with counterfactual validation forced ON. Adds a synthesis the raw tool does not: a `robustness_verdict` that reads each hypothesis's counterfactual result (override the hypothesis's dims to the population mean — the reference median on a calibrated pattern — and check whether the stored verdict clears) into one judgment. Escapes single-explanation tunnel vision — a multi-dim anomaly confirmed by several independent counterfactuals is robust; one that no counterfactual clears is fragile. For raw hypotheses without a synthesised verdict, or to opt out of validation, use `find_diverse_explanations`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Anomalous entity to explain |
| `pattern_id` | string | required | Pattern whose geometry holds the entity row |
| `k` | int | `3` | Number of diverse hypotheses requested |
| `min_contribution_share` | float | `0.10` | Per-hypothesis joint-share floor as a fraction in `[0, 1]` (`joint_contribution_pct` reports percent 0-100); hypotheses below it are dropped |

**Returns:**

| Field | Description |
|-------|-------------|
| `primary_key` / `pattern_id` | Echoed identifiers |
| `delta_norm` / `theta_norm` | Entity magnitude vs anomaly threshold; `theta_norm` on θ patterns only |
| `k_requested` | Requested hypothesis count |
| `n_hypotheses_returned` | Hypotheses that cleared the contribution floor |
| `n_validated` | Hypotheses whose counterfactual cleared the anomaly flag |
| `robustness_verdict` | `"multi_cause_robust"` (≥2 validated), `"single_cause"` (1 validated), `"fragile"` (0 validated or degraded single-dim), `"insufficient_signal"` (no hypotheses) |
| `hypotheses` | Each with `dim_labels`, `joint_contribution_pct`, `narrative`, `validation` |
| `diversity_score` | Mean pairwise `1 - Jaccard` over hypothesis dim sets (`null` when < 2 hypotheses) |
| `degraded_reason` | `null` / `"insufficient_diverse_mass"` / `"capped_to_dim_count"` / `"diversity_unavailable_top1_only"` |
| `interpretation` | What the robustness verdict means |
| `recommended_next_steps` | Routing per verdict |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |

**Notes:** Strict-JSON sanitised (`±inf` / `NaN` → `null`). Returns `{"error": ..., "primary_key": ...}` on invalid input.

---

### `theta_sensitivity_report`

Agent-correctness composer over `theta_sensitivity`. Adds a threshold judgment the raw tool does not: a `recalibration_safety` verdict derived from the stable-band / cliff structure of the per-percentile theta sweep. Answers "if I nudge `anomaly_percentile`, does the threshold scale smoothly or fall off a cliff?" directly. For the raw per-percentile sweep + band + cliff lists, use `theta_sensitivity`. Theta patterns only: on a calibrated pattern (non-empty `score_dims`), which flags by `conformal_p` against the alarm budget, the call returns `{"error": ..., "pattern_id": ...}` pointing to `anomaly_percentile` (the alarm budget) and `assess_anomaly_certainty` - a θ sweep there would only compete with the stored verdict.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to inspect |
| `version` | int \| null | `null` | Calibration epoch (`null` → latest on disk) |

**Returns:**

| Field | Description |
|-------|-------------|
| `pattern_id` | Echoed pattern id |
| `calibration_epoch` | Epoch inspected |
| `population_size` | Population behind the calibration |
| `recalibration_safety` | `"safe"` (stable band exists, no cliffs), `"caution"` (stable band exists but cliffs elsewhere), `"unsafe"` (no stable band — every step shifts θ ≥30%) |
| `n_cliffs` | Number of percentile-pair cliffs (θ ratio ≥ 1.50) |
| `stable_band` | `{from, to, length}` longest contiguous smooth percentile run |
| `cliffs` | `[{from, to, ratio}]` cliff boundaries |
| `theta_sensitivity` | Per-percentile sweep (`p90 .. p99`) |
| `interpretation` | What the safety verdict means |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |
| `recommended_next_steps` | Routing per verdict |

**Notes:** Strict-JSON sanitised (`±inf` / `NaN` → `null`). Returns `{"error": ..., "pattern_id": ...}` when the epoch predates the `theta_sensitivity` field (needs a rebuild) or no epochs exist on disk.

---

### `trace_root_cause`

Multi-hop root-cause DAG for an anomalous entity. Composes `explain_anomaly` (top witness dimensions) with `find_counterparties` (edge-derived witness follow, **sorted by anomaly — not transaction volume**), `contagion_score` (neighbour anomaly share with explicit anomalous counterparty keys), and `π7_attract_hub` (hub concentration) into one bounded tree. Candidate branches are scored on a unified severity scale and the top `max_branches` are kept — tree is priority-ordered, not FIFO. Replaces the prior `explain_anomaly_chain` (linear same-similar walk).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Anomalous entity to trace |
| `pattern_id` | string | required | Pattern the entity lives in |
| `max_depth` | int | `2` | Max hops away from root (0 = root only) |
| `max_branches` | int | `3` | Max children kept per node after priority sort |
| `hub_pop_limit` | int | `50_000` | Skip hub branch when the pattern has more than this many entities (π7 is O(n) — not worth it on 500k+ populations) |
| `contagion_min_threshold` | float | `0.10` | Below this score, the contagion branch is not attached. Set to `0.0` to always attach when the entity has counterparties, or above `0.5` to keep only high-signal contagion |
| `max_total_nodes` | int | `50` | Hard cap on total nodes expanded across the whole DAG; guards against recursion blowups on `max_depth` × `max_branches` combos |
| `edge_counterparty_top_n` | int | `1` | How many of the most-anomalous counterparties to expand as edge_counterparty branches. Raise to 2–3 when you want multiple distinct counterparty chains traced; each adds one candidate competing for `max_branches` slots |
| `contagion_min_counterparties` | int | `3` | Minimum number of counterparties required to attach a contagion branch. Below this count, contagion is skipped regardless of the score. |
| `branches_enabled` | list[string] | `null` | Whitelist of branch types to enable. `null` enables all branch types: `["edge_counterparty", "hub", "neighbor_contamination"]`. Pass a subset to limit which branches are explored. |

**Returns:**

| Field | Description |
|-------|-------------|
| `root` | Nested tree dict: `{entity_key, role, severity, evidence, children}` |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` of `pattern_id` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |
| `summary` | One-line natural-language summary of the trace |
| `hop_count` | Number of nodes expanded |
| `branches_explored` | Total branches that yielded evidence |
| `truncated` | `true` iff at least one candidate was dropped because of `max_branches` OR the `max_total_nodes` cap was hit |

**Severity scale:** every node uses the one verdict scale, `"normal"` < `"low"` < `"medium"` < `"high"` < `"extreme"`; the root node's severity is `explain_anomaly`'s.

**Contagion grading:** score < `contagion_min_threshold` → no branch, else `"low"` (≥ threshold), `"medium"` (≥ 0.25), `"high"` (≥ 0.50), `"extreme"` (≥ 0.75).

**Role values:** `"root"`, `"edge_counterparty"`, `"hub"`, `"neighbor_contamination"`.

**Contagion branch evidence includes:** `contagion_score`, `total_counterparties`, `anomalous_counterparties` (count), and `anomalous_cp_keys` (list of up to 10 anomalous counterparty primary keys — saves a follow-up `find_counterparties` call).

**Notes:** Returns a single-node tree with `severity="normal"` when the entity is not anomalous. Cycles are broken by a visited-set with a `cycle: true` evidence marker on the repeat node. The hub cache is version-keyed — a pattern rebuild automatically invalidates cached hubs.

---

### `check_anomaly_batch`

Checks anomaly status for a batch of entity keys.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_keys` | list[string] | required | Entity keys to check |
| `pattern_id` | string | required | Pattern |
| `line_id` | string | `null` | Entity line — optional, used for geometry resolution |

**Returns:** `results[]` — one entry per key with `is_anomaly` (the stored flag), `score_rank_pct`; `anomalous_count`, `recall_if_all_bad`, `missing_keys`, `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

## Similarity & Comparison

### `find_similar_entities`

Which accounts behave most like this one? Finds the top-N entities nearest to a given entity by geometric distance.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Reference entity |
| `pattern_id` | string | required | Pattern |
| `top_n` | int | `5` | Number of results (silent hard cap: 50) |
| `filter_expr` | string | `null` | Lance SQL predicate to pre-filter candidates |
| `missing_edge_to` | string | `null` | Keep only similar entities with NO edge to this line |
| `dim_mask` | list[string] | `null` | Compute distance only on named dimensions (from `pattern.dim_labels`; a derived dimension's `_d_` form is accepted too). Focuses similarity on specific aspects of geometry. |
| `metric` | string | `"L2"` | `"L2"` (Euclidean, default) or `"cosine"` (1 - cos_sim — shape similarity ignoring magnitude) |

**Returns:** `reference` (the queried entity's metadata), `similar[]` with `primary_key`, `distance` and `is_anomaly` (stored anomaly flag for each neighbour), the neighbours' `properties` table, plus top-level `neighbor_anomaly_count` and `neighbor_anomaly_rate` (share of returned neighbours with `is_anomaly=true`; both fields are omitted when no neighbours were returned), `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)). When >50% of results have `distance=0` (inactive entities), response includes `degenerate_warning` and `population_diversity_note` — ANN search is unreliable on patterns with high `inactive_ratio`.

---

### `compare_entities`

Measures geometric distance between two entities.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `key_a` | string | required | First entity key |
| `key_b` | string | required | Second entity key |
| `pattern_id` | string | required | Pattern |
| `mode` | string | `"intraclass"` | `"intraclass"` = Euclidean delta distance; `"temporal"` = DTW over slice sequences |

**Returns:** `key_a`, `key_b`, `distance`, `interpretation`, plus polygon details (intraclass) or slice counts (temporal); both entities' properties in one table `properties` = `{columns: [primary_key, …], rows}` (compact format keeps text columns, dropped names in `omitted`), `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

### `compare_calibrations`

Per-dimension μ/σ/θ drift between two calibration epochs of one pattern. Diagnostic for inspecting how a pattern's calibration shifted between two re-fits (builder rebuilds or `recalibrate` calls — each writes a new epoch).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Which pattern to inspect |
| `v_from` | int | `null` | Starting epoch. `null` resolves to second-to-last epoch on disk |
| `v_to` | int | `null` | Ending epoch. `null` resolves to latest epoch on disk |
| `top_n` | int | `10` | Number of top-drifted dimensions to return |
| `verbose` | bool | `null` | `null` follows the session response format (`full` → true). When true, also include the full per-dimension breakdown in `per_dimension` |

**Returns:** JSON-encoded `CalibrationDriftReport` with `pattern_id`, `v_from`, `v_to`, `schema_hash`, `population_size_from`, `population_size_to`, `overall_drift_rms` (RMS in σ units, comparable across patterns), `top_drifted` (ranked list of `DimensionDrift`), `per_dimension` (full list when `verbose=true`, else `null`), and `edge_dim_threshold_drift` — per-source-dim `{from, to, delta}` map of `_count_above_threshold` cutoffs. Populated only when both compared epochs declared `edge_dim_aggregations:` on the anchor pattern; `null` otherwise. Each `DimensionDrift` carries `dim_index`, `dim_kind`, the from/to/delta triples for `mu`, `sigma`, `theta`, and `mu_delta_normalized` (z-score with sigma-safe guard for degenerate dims).

**Errors:**
- `ValueError` on `v_from == v_to`, single-epoch auto-resolve (only one epoch on disk), or schema_hash mismatch (cross-schema mu vectors are not dimensionally comparable).
- `CalibrationNotFoundError` from missing versions (trimmed by GC, schema bump wiped history).

**Use after** a builder rebuild to inspect calibration shifts; complementary to `compare_time_windows` (which compares geometry across temporal slices of a single fit) and `compare_entities` (which compares two entities under the same fit).

---

### `theta_sensitivity`

Calibration-quality diagnostic for one pattern: per-percentile sweep of the anomaly threshold (`theta`) plus the derived stable-band and cliff structure. Surfaces how stable the chosen `anomaly_percentile` is to perturbation — whether it sits in a region where adjacent recalibration moves shift `theta` by less than 30 % (stable band, smooth threshold scaling) or whether moving the percentile by one step would jump `theta` by 50 % or more (cliff, heavy-tail region of the underlying `delta_norm` distribution).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Which pattern to inspect |
| `version` | int | `null` | Calibration epoch. `null` resolves to latest epoch on disk |

Theta patterns only: on a calibrated pattern (non-empty `score_dims`), which flags by `conformal_p` against the alarm budget, the call returns `{"error": ..., "pattern_id": ...}` pointing to `anomaly_percentile` (the alarm budget) and `assess_anomaly_certainty` - a θ sweep there would only compete with the stored verdict. The response also carries `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

**Returns:** JSON-encoded `ThetaSensitivityReport` with `pattern_id`, `calibration_epoch`, `population_size`, `theta_sensitivity` (dict keyed `p90 .. p99`, each carrying `theta_mean`, `theta_std`, `anomaly_count_mean`, `anomaly_count_std`, `anomaly_rate`), `stable_band` (`{from, to, length}` — longest contiguous run of percentiles whose adjacent-pair `theta_mean` ratio stays below 1.30; `length` is the number of percentiles inclusive, `from`/`to` are `null` when no smooth transition exists), `cliffs[]` (`{from, to, ratio}` for every adjacent-pair whose `theta_mean` ratio is at or above 1.50, ordered by percentile boundary), `n_cliffs`, and `stable_band_length` convenience copy. Note: ratios are computed on `theta_mean` (distribution shape signal), not on `anomaly_count_mean` (which is mechanically determined by percentile arithmetic and identical across all distributions).

The `theta_std` and `anomaly_count_std` fields are `null` when the calibration epoch was populated via the cheap build-time path (default: no bootstrap ran, so the spread was never computed) — bootstrap CI estimation is opt-in and not currently exposed via this tool.

**Errors:**
- `ValueError` when the calibration epoch lacks the `theta_sensitivity` field (pre-T2 spheres need a rebuild) or when no calibration epochs exist on disk for the pattern.
- `CalibrationNotFoundError` from missing versions (trimmed by GC, schema bump wiped history).

**Use to ask:** "is the chosen `anomaly_percentile` (typically p95) sitting near a cliff, or in a stable band?" When considering a recalibration to a different percentile, the stable_band tells you the safe range and the cliff list tells you the boundaries to avoid.

---

### `decompose_drift`

Per-entity intrinsic vs extrinsic decomposition of geometric drift between two temporal slices, viewed across two calibration epochs.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Which entity to decompose |
| `pattern_id` | string | required | Anchor pattern with temporal data |
| `v_from` | int | `null` | Starting calibration epoch. `null` resolves to oldest retained on disk |
| `v_to` | int | `null` | Ending calibration epoch. `null` resolves to latest on disk |
| `timestamp_from` | float | `null` | Unix-seconds lower bound for slice window. `null` → first slice |
| `timestamp_to` | float | `null` | Unix-seconds upper bound for slice window. `null` → last slice |
| `top_n` | int | `10` | Number of top dimensions (by `|total|`) to return |
| `verbose` | bool | `null` | `null` follows the session response format (`full` → true). When true, also include full per-dimension breakdown |

**Returns:** JSON-encoded `IntrinsicExtrinsicReport` with `pattern_id`, `entity_key`, `v_from`, `v_to`, `schema_hash`, `timestamp_from`, `timestamp_to`, aggregate `intrinsic_displacement` / `extrinsic_displacement` / `total_displacement` / `intrinsic_fraction` (sum-of-squares ratio in `[0, 1]`), ranked `top_dimensions`, and optional `per_dimension` (when `verbose=true`). Each `DimensionDecomposition` carries `dim_index`, `dim_kind`, `dim_label`, `total` (delta_b - delta_a), `intrinsic` ((s_b - s_a) / σ_v1), `extrinsic` (residual), and per-dim `intrinsic_fraction`.

**Errors:**
- `ValueError` on `<2` retained calibration epochs, `v_from == v_to`, schema_hash mismatch, `<2` slices in window, or event pattern.
- `CalibrationNotFoundError` from missing versions.

**Use after** a builder rebuild + sufficient temporal history accumulation to ask: "did THIS entity move, or did the population calibrate around it?". Complementary to `compare_calibrations` (population-level shift between epochs) and `find_drifting_entities` (which now carries the same 3 scalar fields per entity for batch monitoring).

---

### `find_calibration_influencers`

Detect entities with high influence on the population-relative coordinate system. Classifies into a 4-cell influence × anomaly matrix (hidden / distorter / standard_anomaly / normal). Includes cascading reclassification (`cascading_flip_count` per entry). Errors on calibrated patterns and on patterns that flag each row against its own group's or mixture component's θ (`group_by_property` on a θ pattern, `gmm_n_components`): the population leave-one-out cannot reproduce their verdicts.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern. |
| `top_n` | int | `10` | Max results (hard cap 50). |
| `classify` | string | `"hidden"` | Filter: `"hidden"` / `"distorter"` / `"standard_anomaly"` / `"normal"` / `"all"`. |
| `high_threshold_pct` | float | `90.0` | Percentile cutoff for "high impact" classification. |
| `sample_size` | int | `null` | Subsample N entities before leave-one-out scan. |
| `verbose` | bool | `null` | `null` follows the session response format (`full` → true). When true, each entry gains `cascading_flip_count` — count of OTHER entities that flip is_anomaly classification after this entity's removal. Adds O(top_n × N × D) recompute. |
| `auto_discover` | bool | `false` | When `true`, partition the population via k-means++ and rank only cluster representatives (one per cluster). Useful on large populations where a full leave-one-out scan is too slow. Each entry gains `cluster_size` and `cluster_centroid_distance`. |
| `auto_k` | int | `10` | Number of clusters when `auto_discover=true` (hard cap 50). |

**Returns:** JSON-encoded `InfluenceReport` with `pattern_id`, `pattern_version`, `population_size`, `high_threshold_pct`, `total_impact_threshold` (absolute value at percentile), `theta_norm` (echoed), `classify_filter` (echoed), `cell_counts` (population-level distribution: `{hidden: K1, distorter: K2, standard_anomaly: K3, normal: K4}` summing to N), and `entries` (filtered + sorted by `total_impact` desc, ≤ top_n). Each `InfluenceEntry` carries `entity_key`, `mu_impact`, `sigma_impact`, `total_impact`, `delta_norm` (current anomaly score), `classification`, `top_dim_contributions` (top 5 by `|contribution|`), and `cascading_flip_count` (only with verbose=True); `cluster_size` / `cluster_centroid_distance` only with `auto_discover=True` — fields that do not apply are omitted. Each `DimensionContribution` carries `dim_index`, `dim_kind`, `dim_label`, `mu_shift`, `sigma_shift`, `contribution`.

**Math:** exact leave-one-out via rolling Σs/Σs². For each entity E:
- `μ_without[i] = (Σs[i] - s_E[i]) / (N-1)`
- `σ²_without[i] = (Σs²[i] - s_E[i]²) / (N-1) - μ_without[i]²`
- `mu_impact = ‖(μ_full - μ_without) / σ_full_safe‖`
- `sigma_impact = ‖(σ_full - σ_without) / σ_full_safe‖`
- `total_impact = sqrt(mu_impact² + sigma_impact²)`

Classification: `high_impact = total_impact ≥ percentile(total_impact, high_threshold_pct)`; `high_anomaly = ‖δ(E)‖ ≥ θ_norm`.

**Errors:** `ValueError` on event pattern, calibrated pattern (non-empty `score_dims` — the leave-one-out μ/σ refit is not the anomaly boundary; use `explain_anomaly` instead), `N<2`, `high_threshold_pct ∉ (0, 100)`, invalid `classify`, or `top_n ∉ [1, 50]`.

**Use after** running `find_anomalies` to ask "which of these are calibration distorters that should be excluded vs hidden influencers that quietly define what 'normal' means?". Common operational triggers: data-quality audit, adversarial AML population manipulation detection.

---

### `calibration_influencer_history`

Per-epoch μ-impact history for a known calibration influencer. Returns chronological records written by `find_calibration_influencers` without recomputing the leave-one-out scan.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity identifier to retrieve history for |
| `pattern_id` | string | required | Anchor pattern whose calibration history to query |

**Returns:** JSON-encoded `InfluencerHistoryReport` with `history[]` (chronological list of `{epoch, calibrated_at, mu_impact, delta_norm_impact}` records), `n_epochs`, `elapsed_ms`, and an optional `hint` when the cache is empty (populate via `find_calibration_influencers` first).

**Raises:** `ValueError` on unknown `pattern_id`.

---

### `find_group_influence`

Per-group leave-set-out impact + reinforcing/canceling factor (caller-supplied form). Detects coordinated population-shift attacks where individual entities have small impact but a group of coordinated entities together moves μ/σ.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern. |
| `groups` | `list[list[string]]` | required | List of groups; each group is a list of entity_keys. |

**Returns:** `results[]` — one `GroupInfluenceReport` per input group, input order preserved. Each report carries `pattern_id`, `pattern_version`, `group_index`, `member_count`, `members` (echoed entity_keys), `mu_impact_set`, `sigma_impact_set`, `total_impact_set`, `sum_individual_impacts` (Σ of per-entity total_impact), `reinforcing_factor = total_impact_set / sum_individual_impacts` (>1.0 reinforcing, <1.0 canceling), and `top_dim_contributions` (top 5 dims of group's collective shift).

**Errors:** `ValueError` on event pattern, `N<3`, empty groups list, group with `<2` members, group `≥ N`, missing entity_key, duplicate entity in group, or undefined reinforcing factor (sum of individual impacts = 0).

**Use** after a candidate-set forms (e.g. via `find_witness_cohort`, `cluster_bridges`, or co-anomalous account selection) to ask "is this set coordinating — together they shape calibration more than sum of individuals?". `reinforcing_factor > 1.5` on AML data is a signature of collusion rings or duplicate-record contamination.

---

### `find_motif_by_hops`

Declarative motif API — escape hatch from the closed-vocab motif registry (`score_motif(motif_type=...)` / `find_high_potential_motifs`). Caller passes a list of dicts describing per-hop constraints (`amount_min`, `amount_max`, `time_delta_max_hours`, `amount_ratio_to_prev`, `direction` (`"forward"` / `"reverse"` / `"any"`), `edge_dim_predicates: {dim: [op, value]}`) and the navigator walks the edge table via level-synchronous BFS for matching chains of length 1..8.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Event pattern with edge_table |
| `hops` | list of dict | required | 1..8 per-hop predicate dicts |
| `seed_keys` | list of string | `null` | Restrict to these seeds; `null` = all `from_key`s |
| `top_n` | int | `100` | Cap on returned motif instances |
| `score` | bool | `false` | When set, score each motif as the product of event-aware edge_potential (`delta_distance × (1/effective_pair_count) × (1 + event_norm)`) across its edges using the resolved anchor-companion's per-entity geometry plus the event pattern's per-transaction polygons. Distinct transactions between the same accounts now produce distinct motif scores (no rank collapse on shared node sequences). Each scored motif gains `score`, `score_breakdown` (per-edge `event_factor` included), and `anchor_pattern_id` fields together. Output sorted descending on score, unscored motifs at tail. Raises when no anchor companion is configured for the queried event pattern. |
| `time_window_hours` | float | `null` | Optional total-chain-span cap. When set, every hop after the first must satisfy `abs(current_edge_ts - first_edge_ts) <= time_window_hours`. Independent of per-hop `time_delta_max_hours`; both apply when both are set. Must be strictly positive when not `null` |

**Per-hop dict fields:** `amount_min: float`, `amount_max: float`, `time_delta_max_hours: float`, `amount_ratio_to_prev: float` (decreasing-chain ratio in `(0, 1.0]`; rejects edge unless `current_amount / prev_hop_amount ≤ ratio`; must be omitted on `hops[0]`), `direction: "forward"|"reverse"|"any"`, `edge_dim_predicates: {dim_name: [op, value]}` (op ∈ `<`, `<=`, `>`, `>=`, `==`), `require_anomalous_entity: bool` (when `true`, the hop's destination entity — `nodes[i+1]` of the motif — must satisfy `is_anomaly=true` in the resolved anchor companion's geometry; multiple hops AND together; raises if no anchor companion configured; `top_n` applies AFTER the filter).

**Returns:** JSON object with `pattern_id`, `n_results`, `motifs` (each carrying `nodes`, `edges`, `timestamps`, `amounts`, optional `dim_values_per_hop`; when `score=true` succeeds for the motif, also `score`, `score_breakdown`, and `anchor_pattern_id` together).

**Smart-mode keywords:** *custom motif*, *hop predicate*, *edge dim filter motif*, *motif by hops*, *decreasing chain*, *structuring chain*.

**Use** when the closed-vocab motif library doesn't fit — express ad-hoc temporal-amount-edge_dim chains without a Python PR.

---

### `find_density_gaps`

Joint density gap detection via probability integral transform plus independence null. For an anchor pattern, build a uniform-marginal `bins × bins` 2D histogram on selected dim pairs and flag bins whose observed count is significantly below the uniform-independence expectation. Each flagged bin maps back to a named delta-space (z-score) range with a BH-corrected q-value. Note: `delta_range_*` is in delta units (geometry z-scores), not raw property values; raw-unit mapping is a follow-up.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern id (event patterns get few usable pairs) |
| `top_n` | int | `10` | Max gap cells to return, sorted by `expected/observed` ratio desc |
| `dim_pairs` | list of `[a, b]` | `null` | Optional explicit pairs by dim name; otherwise auto-select top-20 in `[r_min, r_max]` |
| `bins` | int | `10` | Histogram resolution per axis; range `[4, 50]` |
| `alpha` | float | `0.05` | BH significance level |
| `r_min` | float | `0.1` | Lower bound on Pearson `|r|` for auto pair selection |
| `r_max` | float | `0.7` | Upper bound on Pearson `|r|` for auto pair selection |
| `sample_size` | int | `100000` | Max entities to read (random sample when sphere is larger). Pass `0` to read all entities. |

**Returns:** JSON object with `pattern_id`, `n_entities`, `n_pairs_tested`, `excluded_dims` (list of `{dim, reason}`), and `gaps` (each cell carrying `dim_i`, `dim_j`, `delta_range_i`, `delta_range_j`, `u_range_i`, `u_range_j`, `observed`, `expected`, `ratio`, `p_value`, `q_value`, `is_gap`, `correlation`).

**Smart-mode keywords:** *missing segment*, *density gap*, *dark matter*, *under-represented*, *missing combination*, *anomaly by absence*.

**Use** to surface "anomaly by absence" — combinations of feature values that the independence null says should be populated but are not. Complementary to `find_anomalies` (which surfaces present-but-unusual entities); together they cover both directions of structural surprise.

---

### `find_lead_lag`

Cross-pattern temporal lead-lag in population-relative coordinates. Population-aggregated centroid drift series cross-correlation between two anchor patterns plus per-dim D_A × D_B matrix with BH or Storey FDR.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_a` | string | required | First anchor pattern id |
| `pattern_b` | string | required | Second anchor pattern id (must differ from pattern_a) |
| `timestamp_from` | string | `null` | ISO-8601 lower bound (inclusive) |
| `timestamp_to` | string | `null` | ISO-8601 upper bound (exclusive) |
| `cohort` | string | `"fixed"` | `"fixed"` (entities present at every common epoch in both patterns) or `"all"` (per-epoch present entities) |
| `min_epochs` | int | `8` | Hard floor on the timestamp intersection; raises if violated |
| `max_lag` | int | `null` | Default = `(N - 1) // 4` |
| `fdr_alpha` | float | `0.05` | FDR level for the per-dim matrix |
| `fdr_method` | string | `"storey"` | `"bh"` or `"storey"` |
| `verbose` | bool | `null` | `null` follows the session response format (`full` → true). Include full `D_A × D_B` matrix in `per_dim_pairs` |
| `primary_key` | string | `null` | Per-entity drill-down: replace population centroid by this entity's delta trajectory |

**Returns:** JSON-encoded `LeadLagReport` with:

| Field | Description |
|-------|-------------|
| `lag` | Peak lag (epochs); positive = pattern_a leads pattern_b |
| `correlation` | Pearson correlation at peak lag (population centroid drift) |
| `lag_volatility`, `correlation_volatility` | Same on the volatility (mean step magnitude) confirmation series |
| `agreement` | `"strong"` / `"weak"` / `"divergent"` — match between centroid and volatility peaks |
| `is_significant` | `abs(correlation) > max_corr_threshold` (Bonferroni-adjusted peak threshold) |
| `bartlett_ci_95` | Single-test 95 % CI; informational |
| `max_corr_threshold` | The actual peak-adjusted cut-off |
| `reliability` | `"high"` (N-1 ≥ 24), `"medium"` (≥ 12), else `"low"` |
| `degenerate_signal` | `true` when either centroid drift series has zero variance (constant population) — agreement forced to `"divergent"` |
| `top_dim_pairs[]` | Top-10 `(dim_a, dim_b)` pairs sorted by ascending q-value, ties broken by descending |corr| |
| `per_dim_pairs[]` | Full sorted matrix when `verbose=true` |
| `centroid_drift_series_a/b`, `volatility_series_a/b`, `correlation_by_lag` | Raw arrays for downstream agent analysis |
| `n_epochs_used`, `n_dropped_a/b`, `cohort_size`, `cohort_dropped`, `coverage_warning` | Window + cohort diagnostic |

**Use cases:** "behavior leads stress" workflows on shared-entity-space patterns (e.g. an `account_behavior_pattern` × `account_stress_pattern` pair); cross-pattern monitoring when both patterns flag drift simultaneously; per-entity timelines via `primary_key`.

**Limits:** Cross-pattern lead-lag is well-defined only when both patterns share entity population (same account PKs etc.). On completely disjoint entity spaces (e.g. AML accounts vs chain entities) `cohort="fixed"` raises "empty cohort — no entities present at every epoch in both patterns" and `cohort="all"` raises "tensor budget exceeded". Use `primary_key=<id>` for per-entity drill-down if a specific entity appears in both patterns' temporal histories.

**Errors:** Raises `ValueError` on event pattern, `pattern_a == pattern_b`, intersection below `min_epochs`, empty fixed cohort (disjoint entity populations — use `primary_key=<id>` for per-entity drill-down), `primary_key` not present in both patterns over the window, `max_lag` too large for trimmed window, or tensor budget exceeded (>1 GB for cross-population queries).

---

### `find_common_relations`

Finds shared alive edges between two entities in a pattern.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `key_a` | string | required | First entity key |
| `key_b` | string | required | Second entity key |
| `pattern_id` | string | required | Pattern |

**Returns:** `common_count`, `common_relations[]` (shared entity edges: `{line_id, point_key, …that entity's properties}`), `common_dim_lines[]` (dimensions shared in continuous mode, by dimension name as in `dim_labels`; they carry no entity key — `common_count` counts both), `edges_a` / `edges_b`, `interpretation`, and both entities' properties in one table `properties` = `{columns: [primary_key, …], rows}`.

---

## Aggregation

### `aggregate`

Aggregates event polygon data. Equivalent to SQL `SELECT metric FROM pattern GROUP BY line`. `sum` and `avg` over a floating-point column are the correctly rounded exact sum per group, so repeated calls return the same digits.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `event_pattern_id` | string | required | Event pattern to aggregate |
| `group_by_line` | string | required | Line to group by (one row per entity on this line) |
| `group_by_relation` | string | `null` | Display name of the relation to group by when the event pattern relates to `group_by_line` more than once (e.g. `"sender"` / `"receiver"`); required in that case |
| `group_by_line_2` | string | `null` | Second grouping line — two-dimensional aggregation |
| `group_by_property` | string | `null` | `"line_id:column"` — group by entity property value instead of entity key |
| `metric` | string | `"count"` | Metric to compute — see metric types below |
| `filters` | list[dict] | `null` | Edge filters: `[{"line": "districts", "key": "Prague"}]` or `{"line": "transactions", "key": "type:PRIJEM"}`. AND semantics. |
| `property_filters` | dict | `null` | Filter `group_by_line` entities by their own properties: `{"col": {"op": ">", "value": X}}`, `{"col": {"op": "in", "value": [...]}}` or `{"col": "value"}`. AND semantics. See [property_filters](#property_filters). |
| `geometry_filters` | dict | `null` | Filter by geometry columns before aggregation. See [Geometry Filters](#geometry-filters). |
| `event_filters` | dict | `null` | Filter event-line rows by column predicates. Operators: `gt`, `gte`, `lt`, `lte`, `eq`, `in`, `null`, `not_null`. See [Event Filters](#event-filters). |
| `time_from` | string | `null` | ISO-8601 lower bound (inclusive) on the event's timestamp column. Requires `timestamp_col` on the event pattern (set via `temporal` config in sphere.yaml). |
| `time_to` | string | `null` | ISO-8601 upper bound (exclusive). Half-open interval `[time_from, time_to)`. Use for windowed frequency analysis. |
| `entity_filters` | dict | `null` | Filter polygon scope by the pattern's own root entity properties. Same dict syntax as `property_filters`. Returns `entity_filtered_count` in response. |
| `having` | dict | `null` | Post-aggregation group filter: `{"gt": X}` or `{"gte": X, "lte": Y}`. Returns `total_groups` (pre-having) and `having_matched`. Not supported with `pivot_event_field`. |
| `filter_by_keys` | list[string] | `null` | Scope to specific polygon `primary_key` values. Applied after `geometry_filters`. Empty list returns 0 results. |
| `missing_edge_to` | string | `null` | Filter to polygons with NO edge to this line (orphan/data-gap analysis). Composes with all other filters (AND). |
| `include_properties` | list[string] | `null` | Attach entity properties to each result row. Avoid on high-cardinality group_by_line (>100 groups). Response includes `include_properties_warning` when payload exceeds threshold. |
| `distinct` | bool | `false` | Count unique `group_by_line` entities per `group_by_property` tier. See [distinct usage](#distinct-and-collapse). |
| `collapse_by_property` | bool | `false` | Collapse `group_by_property` results to per-tier rows. Requires `group_by_property`. Incompatible with `distinct=True`. |
| `pivot_event_field` | string | `null` | Pivot by event line column — wide output. Cannot combine with `group_by_property`. |
| `sort` | string | `"desc"` | `"desc"` = highest first; `"asc"` = lowest first (bottom-N queries) |
| `top_n` | int | `20` | Max groups to return |
| `offset` | int | `0` | Skip first N results (pagination) |
| `sample_size` | int | `null` | Random subsample of N polygons before aggregation |
| `sample_pct` | float | `null` | Fraction to sample (mutually exclusive with `sample_size`) |
| `seed` | int | `null` | Random seed for reproducible sampling |

**Metric types:**

| Metric | Description |
|--------|-------------|
| `"count"` | Count polygons per group |
| `"sum:<col>"` | Sum of numeric column |
| `"avg:<col>"` | Average of numeric column |
| `"min:<col>"` | Minimum of numeric column |
| `"max:<col>"` | Maximum of numeric column |
| `"median:<col>"` | Median of numeric column |
| `"pct90:<col>"` | 90th percentile of numeric column |
| `"count_distinct:<line_id>"` | Count unique entities on a related line per group. Cannot combine with `group_by_property`, `distinct`, `pivot_event_field`, or `event_filters`. |

**Returns:** `results[]` (`{key, name, value, count}`), `total_groups`, `having_matched` (when `having` set), `sampled` / `sample_size` / `total_eligible` (when sampling).

**Per-row `anomaly_rate`:** each result row carries `anomaly_rate: float | null` when `metric="count"` without `group_by_property` / `group_by_line_2` / `pivot_event_field` / `distinct` — the share of anomalous events for the group (`is_anomaly == True` polygons divided by the group's total count). `null` when the group has zero events. When `geometry_filters={"is_anomaly": true}` is already set, `anomaly_rate` retains its prior meaning (fraction of group's total events that matched the anomaly filter, computed against the unfiltered group total).

**Two-dimensional grouping** (`group_by_line_2`): each row has `key` + `key_2`, `value`, `count`, `label` + `label_2`. Cannot combine with `group_by_property` or `pivot_event_field`. Both lines must be declared relations in the pattern.

**Dead entities:** `aggregate` only returns entities appearing as edges in at least one polygon. Entities with no polygon connections are excluded from `total_groups`. Compare with `search_entities(total)` to detect zero-event entities.

**Large patterns:** all aggregate paths (count, sum, avg, min, max, pivot, percentile) read only the columns they need from the Lance datasets. Percentiles (`median`, `pct<N>`) are exact at every size, with linear interpolation between the two nearest values. Results do not depend on row order.

**Examples:**
```python
# Count per district
aggregate("tx_pattern", group_by_line="districts", metric="count")

# Sum with edge filter
aggregate("tx_pattern", "districts", metric="sum:amount",
          filters=[{"line": "districts", "key": "region:Prague"}])

# Anomaly count per district
aggregate("tx_pattern", "districts", metric="count",
          geometry_filters={"is_anomaly": True})

# Distinct accounts per region
aggregate("tx_pattern", "accounts",
          group_by_property="districts:region", distinct=True)

# Pivot by transaction type
aggregate("tx_pattern", "districts", metric="sum:amount",
          pivot_event_field="type")

# Orphaned events (no edge to a specific line)
aggregate("tx_pattern", "accounts", metric="count",
          missing_edge_to="cpty_banks")

# HAVING equivalent
aggregate("tx_pattern", "accounts", metric="count",
          having={"gt": 2000})

# count_distinct: distinct accounts per operation type
aggregate("tx_pattern", "operations", metric="count_distinct:accounts")
```

---

## Population Analysis

### `contrast_populations`

Compares two entity groups by computing per-dimension Cohen's d effect sizes. Answers "WHY are these groups different?"

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern |
| `group_a` | dict | required | Group spec — see formats below |
| `group_b` | dict | `null` | Group spec; omit to auto-use complement of `group_a` |

**Group spec formats:**

| Format | Example | Selects |
|--------|---------|---------|
| `{"anomaly": true}` | `{"anomaly": True}` | Geometric outliers |
| `{"keys": ["K-1", "K-2"]}` | Named entities | Explicit list |
| `{"alias": "id", "side": "in"}` | Alias inside/outside | Cutting-plane segment |
| `{"edge": {"line_id": "l", "key": "K"}}` | Edge-linked | All events referencing entity K on line l — preferred for entity-based splits |

**Returns:** `group_a_spec` (and `group_b_spec` when given), `dimensions[]` sorted by `|effect_size|` desc — each with `dim_label`, `effect_size`, `diff`. Also `dead_dimensions[]` — labels of dims whose values do not vary across the population (the `dead_dim` rule of `sphere_overview`; exclude from interpretation).

**Reading results:** `diff > 0` = group_a has higher mean. `|effect_size| > 2` = large separation. `effect_size ≈ 0` on a `required=true` relation is expected (all entities share that value).

---

### `get_centroid_map`

Reveals how entity groups are distributed in delta-space.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern |
| `group_by_line` | string | `null` | Line to group entities by — one of `group_by_line` / `group_by_property` is required |
| `group_by_property` | string | `null` | `"line_id:column"` — group by property value instead of entity key |
| `include_distances` | bool | `true` | Include `inter_centroid_distances` (set `false` for quick overview, avoids O(k²) output) |
| `top_n_distances` | int | `20` | Limit to N closest pairs (sorted ascending by distance). Set `null` to return all pairs (O(k²) — avoid for high-cardinality lines). |
| `sample_size` | int | `null` | Subsample N entities before computing centroids |
| `sample_pct` | float | `null` | Fraction of entities to sample (e.g. `0.1` for 10%). Converted to `sample_size` using the pattern population. Ignored when `sample_size` is also set. |
| `max_groups` | int | `100` | Hard cap on returned `group_centroids`. High-cardinality groupings (e.g. an identifier column with tens of thousands of unique values) otherwise blow the per-tool token budget. Truncation keeps the top groups by member count; the `structural_outlier` is always retained even when it falls outside the top-N. When truncated, the response carries `groups_truncated_warning`, `n_groups_total`, and `n_groups_returned`. Distances and centroid drift are computed for the returned groups only, so the cost stays bounded however many groups the property has. |

**Returns:**

| Field | Description |
|-------|-------------|
| `group_by` | The grouping: the property (`line:property`) when `group_by_property` is given, else the line |
| `global_centroid.vector` | Population center of gravity (near zero for well-calibrated mu) — a `{dim: value}` map (positional when two dims share a label) |
| `group_centroids[].vector` | Mean delta of group as a `{dim: value}` map — positive = more edges than average on that dimension |
| `properties` | When grouping by a line's edges: the group entities' properties in one `{columns: [key, …], rows}` table (compact format keeps text columns) |
| `group_centroids[].radius` | Mean `‖delta‖` within group — high = dispersed group |
| `group_centroids[].distance_to_global` | How far the group sits from the population center |
| `inter_centroid_distances` | Pairwise L2 between the returned group centroids — low = structurally similar groups |
| `structural_outlier` | Group with highest `distance_to_global` |
| `centroid_drift` | Per group, anchor patterns, when sampled members have ≥3 temporal slices: `{direction: {dim: value}, magnitude, reliability}` — the mean next-step change of the members' deltas. `direction` names only the dims temporal slices carry (the leading structural dims; edge-derived dims are absent); `reliability` is `medium` with ≥3 contributing members, else `low` |
| `dead_dimensions[]` | Labels of dims whose values do not vary across the population (the `dead_dim` rule of `sphere_overview`) — exclude from interpretation |
| `groups_truncated_warning` | Present only when group cardinality exceeded `max_groups` — string explaining the truncation, paired with `n_groups_total` / `n_groups_returned`. Re-run with a lower-cardinality grouping property or raise `max_groups`. |

**Continuous-mode patterns:** Standard edge-based grouping is unavailable when `edge_max` is set. Use `group_by_property` to group by entity property values instead.

---

### `find_clusters`

Discovers intrinsic geometric archetypes via k-means++ (π8). No external grouping needed.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern |
| `n_clusters` | int | `5` | Number of clusters. Set to `0` for auto-detection via silhouette analysis (searches k=2–15, picks highest mean silhouette, subsamples to 5000 entities). Response includes `auto_k: true` when used. |
| `top_n` | int | `10` | Members per cluster (hard bound: `n_clusters × top_n ≤ 100`). `capped_warning` when reduced. |
| `sample_size` | int | `null` | Subsample N entities before clustering. Recommended for N > 100K. |
| `summary` | bool | `null` | `null` follows the session response format (compact: numeric member-property columns omitted, listed in `omitted`). `true`: drop `centroid_delta` and the `properties` table, keep cluster scalars and member keys. `false`: everything. |

**Returns:** `clusters[]` each with `cluster_id`, `size`, `anomaly_rate`, `centroid_delta` (`{dim: value}`), `delta_norm_mean`, `delta_norm_std`, `representative_key`, `members[]` (entity keys, representative first); top-level `properties` (`{columns: ["key", …], rows: [[key, …], …]}`, one row per member with known properties) `dead_dimensions[]` (labels of dims whose values do not vary across the population — the `dead_dim` rule of `sphere_overview`) and `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

### `attract_boundary`

Finds entities nearest to a geometric cutting plane defined on an alias (π6).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `alias_id` | string | required | Alias with `cutting_plane` defined in sphere.json (errors otherwise) |
| `pattern_id` | string | required | Pattern |
| `direction` | string | `"both"` | `"in"` = inside segment, `"out"` = outside, `"both"` = both sides |
| `top_n` | int | `10` | Number of results |
| `select` | string | `"top_norm"` | `"top_norm"` ranks by boundary distance ascending. `"diverse"` applies submodular facility location to pick the K most geometrically diverse representatives — each result includes a `representativeness` count. |

**Returns per entity:** `primary_key`, `signed_distance` (>0 = inside, <0 = outside, ≈0 = at boundary), `is_in_segment`, `delta_norm`, `score_rank_pct`, `is_anomaly` (and `representativeness` with `select="diverse"`). Top level: `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

**Note:** Cutting planes operate on z-scored delta vectors, not raw shape values.

---

## Hub & Network

### `find_hubs`

Ranks entities by geometric connectivity — shape-vector footprint (π7).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern |
| `top_n` | int | `10` | Max results (hard cap: 25). `capped_warning` when reduced. |
| `line_id_filter` | string | `null` | Restrict hub score to edges of one line. When set, `score_stats` reflects the filtered distribution. |
| `select` | string | `"top_norm"` | `"top_norm"` ranks by hub score descending. `"diverse"` applies submodular facility location to pick the K most geometrically diverse representatives — each result includes a `representativeness` count. |

**Returns per entity:** `key`, `alive_edges` (binary mode), `hub_score`, `hub_score_pct`; entity properties in the top-level `properties` table keyed by `key`. On binary patterns `alive_edges` is the count of alive edges. On continuous patterns `hub_score` is the capacity-weighted sum of the clipped edge shapes and `alive_edges` is not returned (there is no edge count).

**Top-level fields:** `mode` (`"continuous"` or `"binary"`), `line_id_filter` (only when set), `max_hub_score` (absent in binary mode), `score_stats` (`mean, std, p25–p95, max, total_entities`).

`hub_score_pct` = `hub_score / max_hub_score × 100` — relative to global theoretical max regardless of `line_id_filter`. Use `score_stats.max` to benchmark within a filtered scope.

For **inbound** connectivity (how many events reference an entity), use `aggregate` with `metric="count"` instead.

---

### `hub_history`

Shows hub score evolution reconstructed from temporal slices.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `pattern_id` | string | required | Anchor pattern with `edge_max` (binary mode returns empty history with explanation `note`) |

**Returns:** `history[]` (`{timestamp, hub_score, changed_line_id, deformation_type, delta_norm}`), `base_state` (`{hub_score}`). The continuous hub score is the capacity-weighted sum of the clipped edge shapes, not an edge count, so no edge-count estimate is returned.

`base_state.hub_score` is consistent with `find_hubs.hub_score` for the same entity.

---

### `find_counterparties`

Other accounts in the same scheme as `primary_key`: finds counterparty entities via an event line (outgoing targets and incoming sources). When `pattern_id` is given and the pattern has an edge table, uses fast BTREE lookup with amount aggregates.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `line_id` | string | required | Event line containing from/to columns |
| `from_col` | string | required | Column naming the sender |
| `to_col` | string | required | Column naming the receiver |
| `pattern_id` | string | `null` | When set, enriches results with `is_anomaly` + `score_rank_pct`. Enables edge table fast path |
| `top_n` | int | `20` | Max counterparties to return per direction (outgoing/incoming) |
| `use_edge_table` | bool | `true` | Set `false` to force full points scan instead of edge table |
| `timestamp_cutoff` | float | `null` | Unix seconds. Edge-table fast path only — consider only edges with `timestamp <= cutoff`. As-of reconstruction. **Raises** `GDSNavigationError` when supplied with the points-scan fallback (no `pattern_id` or `use_edge_table=False`). |

**Returns:** `outgoing[]` (entity sends TO), `incoming[]` (entity receives FROM), each with `key`, `tx_count`, and optionally `is_anomaly`, `score_rank_pct`. Edge table fast path adds `amount_sum`, `amount_max` per entry. Plus `summary` (`{total_outgoing, anomalous_outgoing, ...}`). Each direction is sorted by `tx_count` descending; ties are broken by `amount_sum` descending (edge table fast path) and then by `key` ascending, so a `top_n` cut inside a tie is deterministic.

---

### `extract_chains`

Which money chains run through an account, or through the population? Extracts chain patterns from an event line. With `seed_nodes=[key]` the traversal starts from specific entities and uses every event (exact, no sampling). Without `seed_nodes`, start nodes are sampled for population-wide extraction. No edge table required. `from_col`/`to_col`/`time_col`/`amount_col` default to the event pattern's edge-table column configuration, so passing just `event_pattern_id` is sufficient for most event patterns.

The `chain_id` values it returns (`CHAIN-000000`, …) number the chains of this one call only; they change with `seed_nodes`, `sample_size`, `max_chains` and the time window, and do not name the chains of the sphere's chain line. Tools that take a `chain_id` (`classify_chain_typology`, `extend_chain`, `anomaly_propagation_in_chain`, `investigate_chain`) expect ids from the chain line — use `find_chains_for_entity` or `find_chains_with_coherent_anomaly` to get them.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `event_pattern_id` | string | required | Pattern ID or line ID containing the event data |
| `from_col` | string | `null` | Column naming the sender entity key. Defaults to the edge-table `from_col` configured for the pattern. |
| `to_col` | string | `null` | Column naming the receiver entity key. Defaults to the edge-table `to_col` configured for the pattern. |
| `time_col` | string | `null` | Timestamp column. Defaults to the edge-table `timestamp_col` (or the pattern's timestamp column). When resolved, chains are filtered by `time_window_hours`. |
| `category_col` | string | `null` | Categorical column tracked per hop (e.g. `"currency"`) |
| `amount_col` | string | `null` | Numeric column tracked per hop (e.g. `"amount"`). Defaults to the edge-table `amount_col` configured for the pattern. |
| `time_window_hours` | int | `168` | Max hours between hops to be considered part of the same chain |
| `max_hops` | int | `15` | Maximum chain length (hops) |
| `min_hops` | int | `2` | Minimum chain length — chains shorter than this are discarded |
| `top_n` | int | `20` | Number of top chains to return |
| `sort_by` | string | `"hop_count"` | Sort criterion: `"hop_count"` or `"amount_decay"` |
| `sample_size` | int | `50000` | Max event rows to use for chain extraction. Pass `null` for no limit (risk of OOM on >5M events). |
| `max_chains` | int | `100000` | Global cap on chains produced by DFS — prevents hang/OOM on dense graphs |
| `seed_nodes` | list[string] | `null` | Restrict starting nodes to this list. When set, every event is used (no subsampling) — chains from those entities are exact. When `null`, start nodes are sampled from the full population. |
| `bidirectional` | bool | `false` | When true, each edge A→B also creates reverse edge B→A (for undirected relationship analysis). The sphere's built chain line uses the YAML `chain_lines[].bidirectional`, which defaults to `true`, so its chains can differ from this tool's default; with `true` a hop may run against the transaction, so `is_cyclic` and amount-decay features no longer describe fund flow |
| `anchor_pattern_id` | string | `null` | Anchor pattern over the entity line referenced by `from_col`/`to_col`. When set, each chain carries a per-hop `edge_potentials` list — Euclidean distance between consecutive entities' polygon delta vectors against that pattern. When null, `edge_potentials` is a list of nulls per hop. |

**Returns:** `chains[]` with `{hop_count, is_cyclic, keys, n_distinct_categories, amount_decay, edge_potentials}`, `total_chains`, `returned`, `summary` (`{total_chains, cyclic_chains, hop_count_mean, hop_count_max}`). `edge_potentials` length equals `len(keys) - 1`; each element is `null` on missing polygon, mismatched delta shapes, or non-finite distance (NaN / inf strict-JSON sanitised). Bad input is reported as an `{"error": ...}` body (both an unrecognised `event_pattern_id` and a missing `from_col`/`to_col`), not a thrown protocol error. An unknown `anchor_pattern_id` is reported the same way when any chain is found.

---

### `find_chains_for_entity`

Which built chains run through `primary_key`? Finds which chains involve a specific entity — reverse lookup via chain keys.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `pattern_id` | string | required | Chain pattern (entity line must have `chain_keys` column) |
| `top_n` | int | `20` | Maximum number of chains to return |

**Returns:** `chains[]` (`{chain_id, is_anomaly, delta_norm, score_rank_pct}`), `summary` (`{total, anomalous}`).

---

### `find_chains_with_coherent_anomaly`

Find chains where ≥`min_hops` strictly consecutive entity-anchor positions are individually anomalous AND share the same dominant delta dimension. Surfaces *coherent anomaly cascades* — chains where consecutive hops go through entities that are all flagged for the same structural reason. Distinct from `find_anomalies` on a chain pattern, which scores chain-level features (hop count, time span, amount decay) — this primitive scores chain *composition*, not chain shape. The two are orthogonal detectors and should be used together for full coverage.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Chain anchor pattern id (built from `chain_lines:` block) |
| `anchor_pattern_id` | string | required | Entity anchor pattern whose primary_keys match the chain hops (e.g. an account pattern when chains hop through accounts) |
| `min_hops` | int | `3` | Strict consecutive run length counted in entities, not edges (`3` = three consecutive anomalous entities = two hops); must be ≥ 2 |
| `top_n` | int | `100` | Cap on returned runs |

**Returns:** `chains[]` (`{chain_id, run_start_idx, run_length, top_dim, run_keys, max_delta_norm}`), `diagnostics` (`{n_chains_total, n_anomaly_entities, elapsed_ms}`). Sorting: `(run_length DESC, max_delta_norm DESC)`.

**Notes:** Pure query-side. The `top_dim` returned for each run is the dimension on which all entities in the run show the largest absolute z-score (sigma-normalised |delta|). When a chain contains multiple qualifying runs, only the longest is returned (max_delta_norm as tiebreaker).

---

### `anomaly_propagation_in_chain`

Per-hop anomaly progression for a single chain. Inspector primitive complementary to `find_chains_with_coherent_anomaly`: the latter sweeps the population of chains; this primitive takes one `chain_id` and returns its hop-by-hop anomaly trace. Use after a population sweep flags a chain to drill into how the anomaly accumulates and where it breaks.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `pattern_id` | string | required | Chain anchor pattern id |
| `anchor_pattern_id` | string | required | Entity anchor pattern whose primary_keys match the chain hops |

**Returns:** `hops[]` (per-hop progression with `hop_idx, primary_key, is_anomaly, delta_norm, top_dim, score_rank_pct`), `summary` (`n_hops, n_anomalous, max_run_length_same_top_dim, dominant_top_dim`).

**Notes:** Raises `GDSNavigationError` when the chain_id resolves to multiple rows in the points table (defensive raise against the chain extraction's pre-fix id collision regression). Affected spheres need a chain pattern rebuild to restore primary_key uniqueness.

---

### `classify_chain_typology`

Five-dimensional typology classification for a single chain. Wraps `anomaly_propagation_in_chain` and labels the chain along five operational axes — gives investigators a per-chain operational tag in one call instead of post-processing raw hops.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `pattern_id` | string | required | Chain anchor pattern id |
| `anchor_pattern_id` | string | required | Entity anchor pattern |

**Returns:** `typology` block with `shape` (monotone-rising / monotone-falling / peak-in-middle / peak-at-start / peak-at-end / flat / single-hop / no-anomalous-run), `peak_position` (at-start / early / middle / late / at-end / single-hop / no-run), `position_in_chain` (leading / transit / terminal / full-chain / no-run), `extension_signals` (`forward` and `backward` booleans — whether the next-hop or pre-run hop is in an elevated rank band), `pre_run_rank_bucket`, `breakpoint_rank_bucket`, `dominant_top_dim`, plus the chain's longest-run summary.

**Notes:** Inherits the defensive raise from `anomaly_propagation_in_chain`.

---

### `extend_chain`

Suggest candidate extension entities at the boundary of a chain's anomalous run. Forward looks at entities that follow the run-end key in OTHER chains in the same chain pattern (via the chain reverse index); backward looks at predecessors. The chain's own next / previous hop is never a candidate (it is already in the trace); another member of the chain can be, when a ring closes. Use after the inspector to find "where to look next" in the surrounding entity network.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain to extend from |
| `pattern_id` | string | required | Chain anchor pattern id |
| `anchor_pattern_id` | string | required | Entity anchor pattern |
| `direction` | string | `"forward"` | `"forward"` (extend past run-end) or `"backward"` (extend before run-start) |
| `top_n` | int | `20` | Cap on returned candidates |

**Returns:** `boundary_key`, `boundary_position` (`run-start` / `run-end`), `candidates[]` (`{entity_key, is_anomaly, delta_norm, score_rank_pct, n_source_chains, source_chain_ids}`), `summary` (`{n_candidates, n_anomalous_candidates, n_unique_keys}`). Sorting: `(is_anomaly DESC, delta_norm DESC, n_source_chains DESC)`.

**Notes:** Inherits the defensive raise. Reads the full chain points table for the reverse index on each call — for repeated extension queries in one session, expect ~700 ms warm; one-shot use is sub-1.5 s on a 290 k chain pattern.

---

### `chain_witness_intersection`

Coordinated-witness diagnosis for the members of one chain. Resolves the chain's member keys via the `chain_keys` convention column on the chain anchor pattern, calls `explain_anomaly` per unique member on the supplied member pattern, then intersects their top-`top_k_witness` witness dimension labels. Use after the trace flags a chain as composition-anomalous to test whether the members share an anomaly *mechanism* (same witness dims) rather than independent reasons.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `chain_pattern` | string | required | Chain anchor pattern id (points table carries `chain_keys`) |
| `member_pattern` | string | required | Pattern id whose `explain_anomaly` is called per member (typically the entity anchor whose `primary_keys` match the chain hops) |
| `min_jaccard` | float | `0.5` | Threshold for `coordinated=True` — applied to `mean_pairwise_witness_jaccard` |
| `top_k_witness` | int | `5` | Per-member top-k witness dims to intersect |

**Returns:** `chain_id`, `chain_pattern`, `member_pattern`, `n_members`, `n_members_explained`, `n_members_without_witness` (explained members with no witness dims, left out of the agreement score), `n_members_skipped`, `intersected_witness_dims` (alphabetical), `union_witness_dims` (alphabetical), `mean_pairwise_witness_jaccard` (null when every pair has empty union), `coordinated` (bool), `interpretation` (one-line string), `per_member_top_dims` (sorted by `primary_key`).

**Notes:** Pure composition over `explain_anomaly` — no new engine math. Members not present in `member_pattern`'s geometry are counted in `n_members_skipped` without aborting; jaccard is computed over explained members that carry witness dims. Returns `{"error": ..., "chain_id": ...}` JSON when fewer than two members are explainable, when `chain_pattern` is not anchor type, or when the `chain_keys` column is missing. Non-finite floats sanitised to `null` on the wire.

---

### `chain_drift_trajectory`

Per-position regime + chain-level drift score across one chain's members over time. For each unique member resolved via the `chain_keys` convention column, slices the member's temporal history into `n_windows` time buckets (stride-sampled when there are more snapshots than windows), computes per-window mean `delta_norm`, fits a least-squares slope, and labels the per-member regime. Rolls up to a chain-level regime and a numeric drift score. Use to spot chains whose members are *jointly* drifting toward anomaly even when no single hop yet crosses the threshold.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `chain_pattern` | string | required | Chain anchor pattern id (points table carries `chain_keys`) |
| `member_pattern` | string | required | Pattern id whose temporal history is consumed per member |
| `n_windows` | int | `4` | Number of time buckets per member. Must be >= 2 |

**Returns:** `chain_id`, `chain_pattern`, `member_pattern`, `n_members`, `n_members_with_history`, `n_members_skipped`, `n_members_short_history`, `n_windows`, `per_position_trajectory` (list of `{position, member_key, delta_norms_over_time, slope, regime}` where `regime` ∈ `normalizing` / `deteriorating` / `neutral`), `chain_level_regime` (`neutral` / `normalizing` / `deteriorating` / `mixed`), `chain_drift_score` (null when no member has finite signal).

**Notes:** Pure composition over `get_solid()` — no new engine math. Per-member regime cutoff is `0.05 × member_pattern.theta_norm` so the labels are comparable across patterns with different anomaly thresholds. Regime vocabulary matches `attract_drift`'s `drift_direction`. Positive slope means `delta_norm` grows over time (drifting AWAY from null = deteriorating). Members with fewer than `n_windows` snapshots are soft-skipped into `n_members_short_history`; returns `{"error": ..., "chain_id": ...}` JSON only when no member has sufficient history. Chain-level regime rolls up to `mixed` when members disagree. Non-finite floats sanitised to `null` on the wire.

---

### `chain_investigation_summary`

Pre-investigation triage diagnostic for a chain pattern. Use as the FIRST call when entering a sphere with a chain anchor pattern: returns population-level metrics that let the agent decide whether to commit budget to the chain-coherent investigative loop before drilling into individual chains.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_pattern_id` | string | required | Chain anchor pattern id (built from `chain_lines:`) |
| `anchor_pattern_id` | string | required | Entity anchor pattern whose `primary_keys` match the chain hops |
| `min_hops` | int | `2` | Minimum coherent-run length (must be >= 2). Default 2 = widest net for triage; raise to focus narrative |
| `max_runs` | int | `10000` | Cap on coherent runs read for the top-dim aggregation |

**Returns:**
- `n_chains_total` — total chains in the chain pattern
- `n_chains_with_coherent_anomaly_run` — distinct chains with a coherent run >= `min_hops`
- `n_coherent_runs` — coherent runs found (a chain can hold more than one, so this can exceed the chain count)
- `coherent_run_rate` — ratio of coherent chains to total
- `n_chains_with_shape_anomaly` — chains flagged anomalous on chain-level shape features (i.e. `find_anomalies(chain_pattern)` set)
- `shape_anomaly_rate` — ratio of shape-anomalous chains to total
- `cross_pattern_overlap` — `{n_both, n_coherent_only, n_shape_only, jaccard}` between the coherent-run set and the shape-anomalous set (low jaccard = the two surfaces catch different signal, triangulate)
- `top_dims_in_coherent_runs` — top 10 dim labels by run count, sorted descending
- `run_length_distribution` — `{min, p50, p90, max, mean}` of run lengths
- `recommended_min_hops` — heuristic threshold (75th-pct of run lengths) to focus the loop on the strongest cases when the population has long runs
- `elapsed_ms`

**Triage rules:**
- `coherent_run_rate < 0.005` AND `cross_pattern_overlap.jaccard < 0.05` → not worth the deep R9 loop on this sphere; fall back to `find_anomalies(chain_pattern)`.
- `coherent_run_rate > 0.05` → expect a productive R9 loop; proceed.
- `recommended_min_hops > min_hops` → re-run `find_chains_with_coherent_anomaly` at the recommended threshold to focus on the strongest cases.

**Notes:** Cost is one `find_chains_with_coherent_anomaly` sweep + a chain geometry scan — roughly the same as a single coherent-anomaly call at `top_n=10000`. Surfaces aggregates that the agent would otherwise compute manually after running the four R9 primitives separately.

---

### `investigate_chain`

One-shot orchestrator for the full R9 investigative loop on a single chain. Runs trace → typology → shape-anomaly lookup → forward extension → backward extension server-side and returns the aggregated investigation report with a SAR-ready summary block. Use as the SECOND call after `chain_investigation_summary` triage points at a specific chain.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `pattern_id` | string | required | Chain anchor pattern id (built from `chain_lines:`) |
| `anchor_pattern_id` | string | required | Entity anchor pattern (e.g. `account_pattern`) |
| `extension_top_n` | int | `20` | Cap on each extension's candidate list |

**Returns:**
- `trace` — `{ok, data}` wrapper around `anomaly_propagation_in_chain` output (per-hop progression + run summary)
- `typology` — `{ok, data}` wrapper around `classify_chain_typology` output (five-axis tag)
- `shape_anomaly` — `{ok, data}` with `{chain_id, is_anomaly, delta_norm, score_rank_pct}` for the chain in the chain pattern's geometry
- `extension_forward` — `{ok, data}` wrapper around `extend_chain(direction='forward')`
- `extension_backward` — `{ok, data}` wrapper around `extend_chain(direction='backward')`
- `summary` — `{investigation_strength, recommended_action, score, rationale}`. Strength buckets: `score >= 3` → `strong` → `recommended_action="escalate to SAR"`; `score == 2` → `moderate` → `continue investigation`; `score 0-1` → `weak` → `false-positive candidate`. When scored steps failed and their missing points could change the bucket, strength is `inconclusive` (`recommended_action="resolve the failed steps before deciding"`) and `failed_steps` names them. The four 0/1 chain-composition signals: coherent run length >= 3, typology position not "no-run", forward extension surfaces an anomalous candidate, backward extension surfaces an anomalous candidate. `chain_shape_anomaly` is intentionally NOT in the score — R9's value proposition is catching what `find_anomalies(<chain_pattern>)` misses, so composition-anomalous-but-shape-normal is the textbook R9 sweet spot; the shape block stays in the report as evidence and surfaces in the rationale when it agrees, but does not drive the verdict. Rationale concatenates the firing signals as a single paragraph for paste into investigator notes.
- `elapsed_ms`

**Per-step failure handling:** each per-step block is wrapped in `{ok: True, data: ...}` or `{ok: False, error: "<ExceptionType>: <message>"}` so a partial failure (e.g. extension lookup raises because the chain has no anomalous run, or the chain_id is unknown to the geometry) does not abort the whole report. Summary derivation skips `ok=False` blocks.

**Notes:** Pure orchestration — no new core logic. Saves the round-trip cost of running the four R9 primitives sequentially when the investigator already knows which chain to drill into. The granular tools (`anomaly_propagation_in_chain`, `classify_chain_typology`, `extend_chain`, `find_chains_with_coherent_anomaly`) remain available when per-step control is needed.

---

### `chain_full_loop_summary`

Chain-side investigation orchestrator — chain-side mirror of `investigate_entity`. Aggregates seven chain-side primitives into a single MCP call with per-step `{ok, data | error}` envelopes so a partial failure on one step does not abort the others. Use when the agent needs every chain-side surface for one chain in one round-trip.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `chain_pattern_id` | string | required | Chain anchor pattern id (built from `chain_lines:`) |
| `anchor_pattern_id` | string | required | Entity anchor pattern whose `primary_keys` match the chain hops |
| `include_extension` | bool | `true` | Run forward+backward `extend_chain` |
| `include_drift` | bool | `true` | Run `chain_drift_trajectory` |
| `include_witness` | bool | `true` | Run `chain_witness_intersection` |
| `include_sar_rationale` | bool | `false` | Run `generate_sar_rationale` (expensive — re-runs the R9 loop server-side a second time) |
| `top_n_extensions` | int | `3` | `top_n` per direction for `extend_chain` |

**Returns:** one `{ok, data | error}` block per step (`{ok: True, skipped: True}` when gated off; an error text repeated across steps appears once in a top-level `errors` map `{ref: text}` and the step blocks carry `error_ref`):
- `find_chains_with_coherent_anomaly` — coherence-set membership check (informational)
- `chain_witness_intersection` — coordinated-anomaly mechanism (gated on `include_witness`)
- `chain_drift_trajectory` — per-position temporal regime (gated on `include_drift`)
- `classify_chain_typology` — five-axis operational tag (always)
- `extend_chain` — `{forward, backward}` blocks (gated on `include_extension`)
- `investigate_chain` — full R9 loop (always)
- `generate_sar_rationale` — narrative draft (gated on `include_sar_rationale`)

Plus a `summary` block:
- `investigation_strength` — `strong` / `moderate` / `weak`, or `inconclusive` when steps that errored could change the bucket
- `recommended_action` — `escalate to SAR` / `continue investigation` / `false-positive candidate` / `resolve the failed steps before deciding`
- `failed_steps` — names of the steps that errored (present only when any did)
- `score` — investigation score `[0, 100]`; `strong` at `>= 70`, `moderate` at `>= 40`, `weak` below 40
- `rationale` — concatenated string listing the firing signals
- `chain_mean_signed_confidence` — mean of per-member `signed_confidence_score` across the chain's deduped members (null when anchor lacks `label_aware_calibration` OR when no members resolved)
- `chain_n_low_confidence_members` — count of members where `reliability_penalty >= 0.5` (null when unavailable)
- `chain_n_single_dim_driven_members` — count of members with `reliability_flags.single_dim_driven` (null when unavailable)
- `chain_confidence_verdict` — `"high"` / `"medium"` / `"low"` / `"label-aware-unavailable"`. Threshold ladder: `"label-aware-unavailable"` when anchor lacks `label_aware_calibration`; `"low"` when `chain_n_low_confidence_members >= 0.5 * n_members`; `"medium"` when `chain_mean_signed_confidence < 1.0` and not `"low"`; `"high"` otherwise. Verdict `"low"` subtracts 10 from the overall `score` (no penalty for the other verdicts).
- `elapsed_ms`

**Notes:** Pure orchestration — no new core logic. Per-step `{ok, error}` envelope means an exception in one step (e.g. drift raising because members have no temporal history) does not abort the others; the summary block always renders. The chain-level reliability rollup is derived from per-member `signed_confidence` ranking on the anchor pattern (composes with the M2.1 ranking shipped on `find_anomalies`). On patterns without label-aware calibration, the four rollup fields are `null` and no score penalty is applied.

---

### `generate_sar_rationale`

Template-based composition (no LLM call) of a SAR-ready narrative from R9 evidence on a single chain. Use as the LAST call in the R9 loop, after `investigate_chain` has aggregated the evidence — produces a 3-5 paragraph draft narrative that the investigator edits and signs off, instead of starting from a blank page.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `chain_id` | string | required | Primary key of the chain in the chain anchor pattern |
| `pattern_id` | string | required | Chain anchor pattern id |
| `anchor_pattern_id` | string | required | Entity anchor pattern (e.g. `account_pattern`) |
| `evidence` | dict | `null` | Optional `investigate_chain` return dict. When `null`, the tool runs the R9 loop server-side first; when supplied, the dict must match the `investigate_chain` return shape (cheaper for repeated narratives on the same chain — pass the prior call's return verbatim) |
| `regulatory_template` | string | `"FinCEN SAR"` | Free-form passthrough hint echoed in the response as `regulatory_template_hint`. Tag the narrative for downstream filing systems (`"EU AMLR Annex II"`, internal template names, etc.). Does NOT change the narrative content today |

**Returns:**
- `sar_narrative` — 3-5 paragraph string, paragraph-separated. Covers chain identification + typology, per-hop trace evidence, boundary extension candidates, chain-shape corroboration, aggregated strength + recommended action.
- `evidence_anchors` — structured pointers per narrative claim: `typology_axes`, `per_hop_trace`, `boundary_extensions` (`forward` + `backward`), `chain_shape_anomaly`, `summary`. Each pointer is `null` when the corresponding R9 surface failed; investigator can audit the narrative against the source data.
- `regulatory_template_hint` — echoes the input parameter.
- `confidence` — `high` / `moderate` / `low`. `high` requires `investigation_strength="strong"` AND all 5 R9 surfaces ok; `moderate` requires `strength="moderate"` AND ≥4 surfaces ok; `low` otherwise.
- `chain_id`, `pattern_id`, `anchor_pattern_id`, `elapsed_ms`.

**Honesty discipline:** Narrative language is "evidence indicates" / "the per-hop trace shows" / "corroborating evidence" — never "confirms". The narrative is positioned as a starting draft for the investigator, NOT a final verdict. Use the `evidence_anchors` block to audit every claim against the underlying R9 data.

**Notes:** No LLM call — pure template composition. Composes from the `investigate_chain` output dict, so the narrative shape is deterministic given the evidence. Investigators get a starting draft (with placeholders filled from delta percentiles, top dim labels, hop counts, candidate counts) instead of writing from a blank page.

---

### `find_geometric_path`

Find paths between two entities scored by geometric coherence. Uses bidirectional BFS on polygon edges, then ranks discovered paths by a configurable scoring function. The search ignores edge direction, so a path may follow a transaction against its flow; the same inputs return the same paths on every call.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `from_key` | string | required | Source entity key |
| `to_key` | string | required | Target entity key |
| `pattern_id` | string | required | Pattern with edge table |
| `max_depth` | int | `5` | Maximum path length (hops) |
| `beam_width` | int | `50` | Maximum paths returned (top-K by score). |
| `scoring` | string | `"geometric"` | Scoring function: `"geometric"` (delta coherence), `"amount"` (geometric score modulated by log(transaction amount)), `"anomaly"` (anomaly density), `"shortest"` (fewest hops) |

**Returns:** `paths[]` — each with `keys[]`, `hop_count`, `geometric_score`. Higher `geometric_score` = more coherent path.

**Notes:** Requires a pattern with an edge table. Raises an error if the pattern has no edges.

---

### `edge_stats`

Show edge table statistics for a pattern — quick diagnostic to verify edge data availability and distribution.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to inspect |

**Returns:** `row_count`, `unique_from`, `unique_to`, `timestamp_range`, `amount_range`, `avg_degree`. Returns `null` if the pattern has no edge table.

---

### `entity_flow`

Where does an account's money go and come from? Net flow analysis per counterparty via edge table. Computes outgoing/incoming totals and per-counterparty net flow.

This is flow, not shape: for the scheme's typology call `score_motif`; for its other members `find_counterparties` or `extract_chains`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to analyze |
| `pattern_id` | string | required | Event pattern with edge table |
| `top_n` | int | `20` | Max counterparties to return |
| `timestamp_cutoff` | float | `null` | Unix seconds. Only edges with `timestamp <= cutoff` are considered. As-of flow reconstruction. |

**Returns:** `outgoing_total`, `incoming_total`, `net_flow`, `flow_direction`, `counterparties[]` sorted by `|net_flow|` (each with `key`, `net_flow`, `direction`).

---

### `contagion_score`

Score how many of an entity's counterparties are anomalous. Requires event pattern with edge table.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to score |
| `pattern_id` | string | required | Event pattern with edge table |
| `timestamp_cutoff` | float | `null` | Unix seconds. Only edges with `timestamp <= cutoff` are considered. Enables as-of contagion reconstruction — e.g. pass the incident timestamp to see how much of the neighborhood was contaminated on that day. |

**Returns:** `score` (0.0–1.0), `total_counterparties`, `anomalous_counterparties`, `interpretation`.

---

### `contagion_score_batch`

Contagion score for multiple entities in one call.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_keys` | list[string] | required | Entity keys to score |
| `pattern_id` | string | required | Event pattern with edge table |
| `max_keys` | int | `200` | Max entities to process |
| `timestamp_cutoff` | float | `null` | Unix seconds. Forwarded to each per-entity `contagion_score`. |

**Returns:** `pattern_id`, per-entity `results[]` (without a repeated `pattern_id`) plus `summary` with `mean_score`, `max_score`, `high_contagion_count`.

---

### `degree_velocity`

Is an account gaining or losing counterparties over time? Temporal connection velocity — how an entity's degree changes over time. Buckets edges by timestamp and counts unique counterparties per bucket.

This is flow, not shape: for the scheme's typology call `score_motif`; for its other members `find_counterparties` or `extract_chains`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to analyze |
| `pattern_id` | string | required | Event pattern with edge table |
| `n_buckets` | int | `4` | Number of time buckets |
| `timestamp_cutoff` | float | `null` | Unix seconds. Only edges with `timestamp <= cutoff` are considered; the last bucket endpoint is naturally `<= cutoff`. |

**Returns:** `buckets[]` (each with `period`, `out_degree`, `in_degree`), `velocity_out`, `velocity_in`, `interpretation`. Returns `warning` with null velocities when all timestamps are 0.

---

### `investigation_coverage`

Agent guidance: how much of an entity's edge neighborhood has been explored. Pass explored_keys to see what's left to investigate.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to analyze |
| `pattern_id` | string | required | Event pattern with edge table |
| `explored_keys` | list[string] | `null` | Entity PKs already investigated |

**Returns:** `total_edges`, `explored`, `unexplored`, `unexplored_anomalous[]` (with `is_anomaly`, `score_rank_pct`), `coverage_pct`, `summary`.

---

### `propagate_influence`

BFS influence propagation from seed entities with geometric decay. At each hop: influence = parent_score * decay * geometric_coherence.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `seed_keys` | list[string] | required | Starting entities (known bad actors) |
| `pattern_id` | string | required | Event pattern with edge table |
| `max_depth` | int | `3` | Maximum hops from seeds |
| `decay` | float | `0.7` | Score decay per hop |
| `min_threshold` | float | `0.001` | Stop expanding below this score |
| `timestamp_cutoff` | float | `null` | Unix seconds. BFS only follows edges with `timestamp <= cutoff`. Use to reconstruct what propagation would have surfaced on a prior date. |

**Returns:** `affected_entities[]` sorted by `influence_score` (each with `key`, `depth`, `influence_score`, `tx_count`, `is_anomaly`), `summary`. Influence weighted by `log1p(tx_count)` — multi-transaction relationships propagate stronger. Output capped to top 100.

---

### `cluster_bridges`

Find entities bridging geometric clusters via edge table. Runs π8 clustering then identifies cross-cluster edges.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Event pattern with edge table |
| `n_clusters` | int | `5` | Number of geometric clusters |
| `top_n_bridges` | int | `10` | Max bridge pairs to return |
| `sample_size` | int | `null` | Cap k-means input. Set to 50000 for faster results on large populations. `null` = full population (accurate but slower on 500K+ entities). |

**Returns:** `clusters[]` (with `cluster_id`, `size`, `anomaly_rate`), `bridges[]` (with `cluster_a`, `cluster_b`, `edge_count`, `bridge_entities[]`), `summary`.

---

### `anomalous_edges`

Find edges between two entities enriched with event-level anomaly scores. Unlike path/chain tools which score entities (anchor geometry), this scores individual transactions (event geometry).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `from_key` | string | required | First entity key |
| `to_key` | string | required | Second entity key |
| `pattern_id` | string | required | Event pattern with edge table |
| `top_n` | int | `10` | Max edges to return |

**Returns:** `edges[]` sorted by `delta_norm` desc (each with `event_key`, `from_key`, `to_key`, `amount`, `timestamp`, `delta_norm`, `is_anomaly`, `score_rank_pct`), `summary` with `total_edges`, `anomalous`, `max_delta_norm`.

---

### `score_edge`

Geometric anomaly score for a single edge. Formula: `||δ_from − δ_to|| × (1 / min(pair_tx_count, 1000))`. Complementary to entity-level `delta_norm`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `from_key` | string | required | Source entity primary key |
| `to_key` | string | required | Destination entity primary key |
| `pattern_id` | string | required | Anchor pattern whose geometry provides delta vectors |
| `include_ranking` | bool | `false` | When `true`, also compute this edge's population percentile (`score_rank_pct`, `is_high_potential`) via full-population edge ranking. Much slower on large graphs. |

**Returns:** `{score, delta_distance, pair_tx_count, effective_weight, interpretation}`. High score = distant endpoints + rare pair (classic AML layering signature).

**Errors:** when `from_key` or `to_key` is not present in the anchor pattern's geometry, the returned error message names the pattern type (anchor vs event) and the expected key shape — event patterns expect event/transaction keys, anchor patterns expect entity primary keys. If the error names "event pattern", retry with the corresponding anchor pattern (e.g. `account_pattern`) or pull valid event keys from `search_entities(line_id=<event line>)`.

---

### `find_high_potential_edges`

Rank all edges in the pattern's companion event table by geometric edge potential, highest first.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern |
| `top_n` | int | `10` | Max results (hard cap 100) |
| `from_key` | string | `null` | Scope to edges starting at this entity |
| `to_key` | string | `null` | Scope to edges ending at this entity |
| `min_pair_count` | int | `1` | Filter out pairs appearing fewer times than this |

**Returns:** `results[]` of `{from_key, to_key, score, delta_distance, pair_tx_count, score_rank_pct_global, is_high_potential}` (plus `score_rank_pct_in_filter` when `from_key` / `to_key` / `min_pair_count` filter the ranking).

---

### `score_motif`

Which scheme typology is `primary_key` part of? Scores the best motif of `motif_type` seeded at it. Composes `edge_potential` across the edges of the motif via product — a motif of rare edges is rare. Closed vocabulary of eight motif types covering the structural atoms of 25 documented AML typologies.

**Typology words → `motif_type`:**

| Typology word | Call |
|---|---|
| fan-out (one source, many targets) | `motif_type="fan_out"` |
| fan-in (many sources, one sink) | `motif_type="fan_in"` |
| cycle / round-trip | `motif_type="cycle_2"` (A↔B) or `"cycle_3"` (A→B→C→A) |
| scatter-gather | `motif_type="split_recombine", direction="forward"` (seed is the source) |
| gather-scatter | `motif_type="split_recombine", direction="backward"` (seed is the sink) |
| bipartite | `motif_type="bipartite_burst"` (k sources × m sinks) |
| stack / layering | `motif_type="chain_k"` (open chain of `k` accounts) |
| structuring / smurfing | `motif_type="structuring"` |

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Seed entity primary key (source for fan_out/chain_k/structuring, sink for fan_in, pivot for cycle_2/cycle_3, source/sink for split_recombine depending on `direction`, source-or-sink for bipartite_burst) |
| `motif_type` | string | required | One of `fan_out`, `fan_in`, `cycle_2`, `cycle_3`, `structuring`, `chain_k`, `split_recombine`, `bipartite_burst` |
| `pattern_id` | string | required | **Anchor pattern** whose geometry provides delta vectors. Passing the event pattern (e.g. `tx_pattern`) raises `GDSNavigationError` pointing at the anchor companion — the geometry's `primary_key` column on event patterns carries event keys, but the adjacency index is keyed on entities, so a direct event-pattern call would silently match zero seeds. |
| `time_window_hours` | int | `null` | Override default: fan_out=168h, fan_in=168h, cycle_2=24h, cycle_3=72h, structuring=1h, chain_k=168h, split_recombine=168h, bipartite_burst=24h |
| `amt1_min` | float | `10000.0` | **structuring only** — minimum amount on hop 1 (A→B) |
| `amt2_max` | float | `10000.0` | **structuring only** — maximum amount on hops 2 and 3 (B→C, C→D) |
| `k` | int | `4` | **chain_k only** — chain length (3 ≤ k ≤ 8, k-1 edges). Default 4 matches typology T5 / T18 depth. |
| `min_k` | int | `null` | **fan_out / fan_in / split_recombine / bipartite_burst** — override distinct-neighbour (or source-side, for bipartite_burst) cardinality threshold (default 3 when `null`, must be ≥ 2). Lets you single-seed-check whether an entity has e.g. ≥ 10 sources without triggering the cold ranking cache on `find_high_potential_motifs`. |
| `direction` | string | `"forward"` | **split_recombine only** — `"forward"` treats the seed as the source S of a S → {M₁,…,Mₖ} → D diamond; `"backward"` treats it as the sink D. Ignored for other motif types. |
| `min_m` | int | `2` | **bipartite_burst only** — sink-side cardinality of the K_{k,m} subgraph (must be ≥ 2). Ignored for other motif types. |

**Motif types:**
- **`fan_out`** — hub → k distinct targets within one window of `time_window_hours`, the densest anywhere in the hub's history (min k=3). Typology atoms: T6 Offshore Hub, T13 Concentrator (source side).
- **`fan_in`** — k distinct sources → sink within one window of `time_window_hours`, the densest anywhere in the sink's history (min k=3). Mirror of `fan_out`. Typology atoms: T12 Parallel Layering (destination side), T13 Concentrator/Sink.
- **`cycle_2`** — A↔B bidirectional pair within the window. Typology atoms: T2 Flash-Burst Round-Trip, T4 Bidirectional Burst.
- **`cycle_3`** — A→B→C→A triad with strict temporal ordering `ts1 < ts2 < ts3`, total span ≤ window. Typology atoms: T3 Round-Tripping 3-Party, T5 Long-Cycle, T11 Multi-Round-Tripping.
- **`chain_k`** — open A→B→…→Z chain of length `k` (3 ≤ k ≤ 8), no cycle closure, no node revisit, strict monotone timestamps, total span ≤ window. Typology atoms: T5 Multi-Stage Layering, T18 Multi-Jurisdiction Latency Chain, T15 Attenuation Pattern (when `k ≥ 4` with wider window). Default `k=4` matches typology depth; raise for deeper layering investigations, lower (`k=3`) for faster scans of shallow chains.
- **`structuring`** — open A→B→C→D linear chain with hop1 amount ≥ `amt1_min`, hops 2 and 3 amount ≤ `amt2_max`, strict temporal ordering within `time_window_hours` (default 1h — flash). Typology atoms: structuring / smurfing (cash-deposit-split-and-wire for reporting-threshold evasion). Defaults 10000 assume the pattern's amount column is in USD; override per jurisdiction (GBP, EUR, crypto unit) via `amt1_min`/`amt2_max`. **Assumes the edge table's `amount` column is non-negative (positive money flow); NULL or ≤ 0 amounts on any hop are silently skipped rather than surfaced as structuring matches.** Producers emitting signed amounts (credit-positive / debit-negative convention) will see zero structuring results — pre-process to magnitude before building the sphere if that's the semantics.
- **`split_recombine`** — diamond S → {M₁,…,Mₖ} → D with per-intermediary temporal order: each intermediary's recombine-hop Mᵢ→D follows its split-hop S→Mᵢ by at most one window, and the split-hops fall within one window, so the whole diamond can span two windows; no node revisits. The motif is looked for in the window of `time_window_hours` that ends at the seed's last edge, then in the window of the seed's history with the most distinct counterparties, so later ordinary edges do not hide it. `direction="forward"` picks the seed as source S (split-then-recombine); `direction="backward"` picks the seed as sink D (gather-then-fan). `min_k` overrides the intermediary-cardinality threshold (default 3, must be ≥ 2). Typology atoms: T1 Structured Layering (forward — scatter-gather diamond), T12 Parallel Layering (backward — multiple chains converging on the seed), T13 Concentrator/Sink (backward — diamond subtype of fan_in).
- **`bipartite_burst`** — complete K_{k,m} bipartite subgraph in a tight time window: `k` distinct sources each transact with every one of `m` distinct sinks. The seed's edges fall within one window of `time_window_hours`, the other parties' edges within one more window after it. The motif is looked for in the window of `time_window_hours` that ends at the seed's last edge, then in the window of the seed's history with the most distinct counterparties, so later ordinary edges do not hide it. Other counterparties of the seed in the same window are left out of the subgraph and do not hide it. The seed is tried as a source first, then as a sink (fallback). `min_k` sets the source-side cardinality (default 3, must be ≥ 2); `min_m` sets the sink-side cardinality (default 2, must be ≥ 2). Typology atoms: T16 Mirror-Flow Burst (cohort / parallel-collusion variant — k coordinated senders fan to m shared receivers in a tight window).

**Performance:** k=3 and k=4 use a generous per-step frontier cap and are
practical for >500k populations. For k>=5, the cap tightens progressively
to bound worst-case latency on hub seeds. Results may surface
`frontier_truncated: true` more often at higher k — when that flag is true,
the ranking is incomplete; narrow the time window or lower k to recover
full recall.

**Returns:** `{found, score, log_score, score_clamped, motif_type, breakdown}` on success, or `{found: false, reason}` when no motif matches. `log_score` is `sum(log(edge_potential))` over non-zero edges (`-inf` when any edge is zero); `score_clamped` is `true` when the raw edge-potential product overflowed and was clamped at `1e300` — log_score is authoritative for ordering above the clamp. `breakdown` lists per-edge `edge_potential`, `delta_distance`, `pair_tx_count` so the agent can see which edge contributed most. `cycle_2` adds `counterparty`; `cycle_3` adds `ring` (list of 3 keys); `fan_out` / `fan_in` add `k` (distinct neighbours); `chain_k` adds `path` (list of k keys), `k`, and `frontier_truncated: bool` (true when the per-level frontier cap was hit during enumeration — rankings may be incomplete; retry with tighter window or lower k); `structuring` adds `path` (list of 4 keys), `timestamps` (per-hop unix seconds), `amounts` (per-hop amount); `split_recombine` adds `direction`, `source`, `sink`, `intermediaries` (list of k middle keys), `k` (intermediary count); `bipartite_burst` adds `sources` (list of k keys), `sinks` (list of m keys), `k` (source count), `m` (sink count).

**Large-motif response shape.** When a motif carries more than 50 edges, `edges` and `breakdown` are capped at the top 50 contributors by `edge_potential` DESC; `edges_total_count` reports the original count, `edges_truncated` / `breakdown_truncated` flag the truncation, and `breakdown_summary` provides `count`, `mean`, `std`, `min`, `max`, `p25`, `p50`, `p75`, `p95` of `edge_potential` over the full edge set so the agent sees the distribution even when only the top 50 are materialised. For motifs with ≤ 50 edges both truncation flags are `false` and no `breakdown_summary` is emitted. Rationale: pre-fix, a fan_in hub with ~500 sources produced ~200k-char responses that overflowed the MCP token limit.

Example (truncated, k = 500):

```json
{
  "found": true,
  "motif_type": "fan_in",
  "seed": "SINK",
  "score": 1e300,
  "log_score": 1151.29,
  "score_clamped": true,
  "k": 500,
  "edges": [["src_a", "SINK"], "... top 50 ..."],
  "edges_total_count": 500,
  "edges_truncated": true,
  "breakdown": ["... top 50 breakdown entries ..."],
  "breakdown_truncated": true,
  "breakdown_summary": {
    "count": 500, "mean": 2.3, "std": 1.1, "min": 0.2, "max": 9.8,
    "p25": 1.4, "p50": 2.1, "p75": 3.0, "p95": 4.9
  }
}
```

Example (small, k = 3):

```json
{
  "found": true,
  "motif_type": "cycle_3",
  "score": 0.42,
  "log_score": -0.87,
  "score_clamped": false,
  "ring": ["A", "B", "C"],
  "edges": [["A", "B"], ["B", "C"], ["C", "A"]],
  "edges_total_count": 3,
  "edges_truncated": false,
  "breakdown_truncated": false
}
```

---

### `find_high_potential_motifs`

Which accounts form the strongest schemes of `motif_type` in the pattern? Ranks all motifs of that type across the pattern's companion event table, highest score first. The parameters mean the same as in `score_motif`, whose entry maps typology words to motif types; to check one known account, call `score_motif` instead.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | **Anchor pattern** whose companion event table carries the edges (e.g. `account_pattern`, not `tx_pattern`). Passing the event pattern raises `GDSNavigationError` pointing at the anchor companion — see `score_motif` for the same gate. |
| `motif_type` | string | required | One of `fan_out`, `fan_in`, `cycle_2`, `cycle_3`, `structuring`, `chain_k`, `split_recombine`, `bipartite_burst` |
| `top_n` | int | `10` | Max results (hard cap 100) |
| `time_window_hours` | int | `null` | Override motif default |
| `seeds` | list[string] | `null` | Restrict ranking to these entities (post-cache filter) |
| `min_k` | int | `null` | For `fan_out` / `fan_in` / `split_recombine` / `bipartite_burst` only: minimum distinct-neighbour (or source-side, for bipartite_burst) cardinality threshold (default 3 when `null`, must be ≥ 2). Part of the cache key. |
| `amt1_min` | float | `10000.0` | **structuring only** — minimum amount on hop 1 (A→B). Part of the cache key, so changing it triggers recompute. |
| `amt2_max` | float | `10000.0` | **structuring only** — maximum amount on hops 2 and 3 (B→C, C→D). Part of the cache key. |
| `k` | int | `4` | **chain_k only** — chain length (3 ≤ k ≤ 8). Part of the cache key; different `k` values are cached separately. |
| `direction` | string | `"forward"` | **split_recombine only** — `"forward"` ranks seeds as the source S of a S → {M₁,…,Mₖ} → D diamond; `"backward"` ranks them as the sink D. Part of the cache key. Ignored for other motif types. |
| `min_m` | int | `2` | **bipartite_burst only** — sink-side cardinality of the K_{k,m} subgraph (must be ≥ 2). Part of the cache key. Ignored for other motif types. |

**Latency note:** first call per `(pattern, motif_type, window, min_k, amt1_min, amt2_max, k, direction, min_m)` is cold — enumerates motifs across all seeds in the pattern. Cold call can take a few minutes on patterns with >500k entities. Subsequent calls hit an LRU cache (cap 8). `cycle_3` is deduplicated by canonical ring; `structuring` and `chain_k` are deduplicated by canonical path tuple; `split_recombine` is deduplicated by `(direction, source, sink, sorted intermediaries)`; `bipartite_burst` is deduplicated by `(frozenset sources, frozenset sinks)`. `chain_k` cost scales with out-degree and `k`; prefer `k=3` for fast scans and `k≥6` only for targeted deep-layering investigations.

**Returns:** `motif_type` (once, not per instance) and `results[]` of motif instances with `score`, `log_score`, `score_clamped`, `score_rank_pct`, `is_high_potential` (p95 threshold within motif_type), motif-specific fields (see `score_motif` above for the per-type field list, including `frontier_truncated` on `chain_k`). The same large-motif truncation rules from `score_motif` apply — motifs with > 50 edges carry top-50 `edges` / `breakdown` plus `breakdown_summary` population stats; the envelope `count` (number of motif instances) is unaffected.

---

### `find_witness_cohort`

Rank entities that share an anchor entity's witness signature. **Investigative peer ranking — NOT a forecast of future edges.** Surfaces existing peers sharing the target's anomaly signature, not future connections.

Combines four signals into a composite score in [0, 1]:
- delta similarity: `exp(-distance / theta_norm)`, absolute and pool-independent
- witness overlap: Jaccard on witness dimension labels
- trajectory alignment: cosine on trajectory vectors (optional, [0, 1])
- anomaly bonus: graded by `score_rank_pct / 100`

Excludes entities already connected via the resolved event pattern's edge table — this is the function's main contribution over plain ANN, removing legitimate counterparties so the cohort is denser in unknown peers worth investigating.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Anchor entity key |
| `pattern_id` | string | required | Anchor pattern (raises if event pattern given) |
| `top_n` | int | `10` | Max cohort members returned |
| `candidate_pool` | int | `100` | ANN over-fetch pool before filtering |
| `min_witness_overlap` | float | `0.0` | Drop candidates whose witness Jaccard is below this |
| `min_score` | float | `0.0` | Drop candidates whose composite score is below this |
| `weight_delta` | float | `0.40` | Weight on delta similarity component |
| `weight_witness` | float | `0.30` | Weight on witness overlap component |
| `weight_trajectory` | float | `0.20` | Weight on trajectory alignment component |
| `weight_anomaly` | float | `0.10` | Weight on anomaly bonus component |
| `use_trajectory` | bool | `null` | `null` = auto-detect trajectory index; explicit `false` skips and renormalizes weights |
| `bidirectional_check` | bool | `true` | When false, only outgoing edges count as existing connections |
| `edge_pattern_id` | string | `null` | Override the auto-resolved event pattern with edge table |

**Returns:** `members[]` sorted by `score` desc (each with `primary_key`, `score`, `delta_similarity`, `witness_overlap`, `trajectory_alignment`, `is_anomaly`, `score_rank_pct`, `explanation`, `component_scores`), `excluded_existing_edges`, `excluded_low_score`, `candidate_pool_size`, `weights_used`, `summary` (`max_score`, `mean_score`, `anomaly_count`, `trajectory_used`, `target_witness_size`, `target_is_anomaly`).

**When weights are not 1.0:** they should sum to 1.0 for the final score to stay in `[0, 1]`. Defaults satisfy this.

---

### `find_novel_entities`

Find entities whose geometry deviates most from their neighbors' expected position. High novelty = entity doesn't behave like its neighborhood. Requires a pattern with an edge table.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Event pattern with edge table |
| `top_n` | int | `10` | Number of results |
| `sample_size` | int | `5000` | Population sampling for large spheres |

**Returns:** `results[]` sorted by `novelty_score` descending, each with `primary_key`, `novelty_score`, `n_neighbors`.

---

### `find_topological_anomalies`

Rank entities by local persistent-homology H_1 cycle persistence. For each scored entity the engine builds a Vietoris–Rips filtration on its `k_neighbors`-nearest neighborhood in the (optionally PCA-projected) geometry space and ranks by `h1_max_persistence` (raw H_1 cycle lifetime) — multi-sphere AUROC validation showed the H_0-normalised ratio dilutes the discriminative signal, so the auxiliary `topo_score = h1_max / max(eps, h0_mean_death)` is returned but is **not** the ranking key.

Per-pattern-version sidecar Lance cache at `_gds_meta/topology_cache/anomalies/{pattern_id}/v={N}.lance` makes warm calls ≈ cache-read latency; `force=true` recomputes and overwrites.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern with geometry |
| `top_n` | int | `20` | Number of top-score entities returned |
| `force` | bool | `false` | Bypass sidecar cache and recompute |
| `sample_size` | int | `50000` | Cap on entities loaded + scored |
| `k_neighbors` | int | `50` | Size of each entity's local cloud passed to ripser |
| `pca_dim` | int | `10` | PCA target dim when geometry dim is larger |

**Returns:** `results[]` sorted by `h1_max_persistence` descending, each with `primary_key`, `topo_score`, `h1_max_persistence`, `h0_mean_death`, `n_h1_features`, `computed_at`.

**Requires** `n_entities >= 1000` in the scored sample; warns below 10_000. Best use as a population risk-screening composition input — empirical signal is mid-rank rather than tail-concentrated. Optional dependency: `pip install hypertopos[topology]` pulls `ripser>=0.6.14` and `persim>=0.3.5`.

---

### `investigate_entity`

One-call entity investigation orchestrator — entity-side analog of `investigate_chain`. Chains the existing entity-side primitives (polygon shape, `explain_anomaly`, `find_witness_cohort`, `find_chains_for_entity`, `trace_root_cause`, `find_graph_geometry_tension`) into one aggregated report. Each step is wrapped in a safe-call envelope so a partial failure on one primitive does not abort the whole investigation — the caller sees `steps_status[step].ok = False` with the error string instead.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Anchor entity |
| `pattern_id` | string | required | Anchor pattern for polygon / witness / root cause |
| `line_id` | string | required | Edge-bearing pattern for graph-geometry tension |
| `chain_pattern_id` | string | `null` | Chain pattern for membership lookup; when omitted the chains block reports skipped |
| `include_polygon` | bool | `true` | Polygon shape lookup (`delta_norm`, `is_anomaly`, `score_rank_pct`) |
| `include_explain` | bool | `true` | `explain_anomaly` top witness dims |
| `include_witness_cohort` | bool | `true` | `find_witness_cohort` peers |
| `include_chains` | bool | `true` | `find_chains_for_entity` (requires `chain_pattern_id`) |
| `include_root_cause` | bool | `true` | `trace_root_cause` DAG |
| `include_graph_geometry_tension` | bool | `true` | `find_graph_geometry_tension` 2×2 cross-tab |
| `include_per_edge_counterfactual` | bool | `false` | Opt-in for the per-edge counterfactual block. Wires through to `simulate_edge_removal` (see below). |
| `top_n_witnesses` | int | `5` | Witness cohort cap |
| `top_n_chains` | int | `3` | Chain membership cap |
| `top_n_edges` | int | `5` | Per-edge counterfactual cap (when included) |

**Returns:** structured dict with one block per included step plus `primary_key`, `pattern_id`, `line_id`, `steps_status` (mapping step name to `{ok, error}` — partial failures surface here without aborting the call), and `elapsed_ms`. When `include_reliability_flags=true`, the response carries a top-level `reliability_flags` block matching the dict surfaced by `find_anomalies` polygons; the `explain_anomaly` block (when included) does not repeat those flags, the entity's `primary_key` / `pattern_id`, or dimensions with a zero share. With `explain_anomaly` included, `root_cause.root` carries no `severity`: `explain_anomaly.severity` already states the entity's verdict, and the root node would only repeat it. Also `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)); with `explain_anomaly` included on a `score_per_group` pattern, its `scope` and `n_ref` name the reference this entity was scored against.

---

### `simulate_edge_removal`

Per-edge counterfactual for one entity. For each candidate edge in the entity's `line_id` adjacency, simulates removal and reports the new `delta_norm`, the percent drop, and the dominant dim that changed. Sorted by `|drop_pct|` descending so the highest-impact edges surface first. Investigator-drilldown tool; wires through `investigate_entity`'s `include_per_edge_counterfactual=true` opt-in.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `primary_key` | string | required | Entity to simulate edge removals on |
| `pattern_id` | string | required | Anchor pattern carrying the polygon (mu, sigma_diag, relations) |
| `line_id` | string | required | Line whose adjacency carries the entity's candidate edges |
| `top_n` | int | `5` | Cap on returned edges (sorted by `|drop_pct|` desc) |
| `edge_ids` | list[string] / null | `null` | If not null, restrict simulation to candidates whose `event_key` is in this list |

**Returns:** an envelope `{edges, edges_total, edges_evaluated, truncated}`. `edges` is the ranked list sorted by `|drop_pct|` descending, tie-broken ascending by `min_pvalue` — each entry: `edge_id`, `edge_partner_key`, `edge_direction`, `edge_line_id`, `delta_norm_before`, `delta_norm_after`, `drop_pct`, `dominant_dim_idx`, `dominant_dim_label`, `dimensions_simulated`, `dimensions_skipped`, `source_value_pvalues` (per-source-dim upper-tail p-value vs population ECDF), `min_pvalue` (most extreme dim for the edge), `dominant_significance_dim`. `edge_line_id` and `dimensions_simulated` move to the envelope when every edge shares them. `edges_total` is the entity's full candidate-edge count; `edges_evaluated` is how many were scored after the `max_edges_loaded` cap; `truncated` is `true` when `edges_evaluated < edges_total` — the candidate set was capped in adjacency order BEFORE ranking, so the ranking reflects only the evaluated subset, not the full edge set. (Mirrors the `candidates_truncated` signal on `select_minimal_joint_edge_removal`.)

**Significance discipline:** the per-edge p-values resolve the within-tied-`drop_pct` flat-ranking degeneracy that affects high-volume entities. When `drop_pct` is uniform across an entity's edges (the robust-tail regime — `p95` with duplicates), `min_pvalue` still discriminates because edges differ in their source values; the tie-break carries the most extreme source-value edge to the top of the returned slice.

**Dim-class coverage:** `relations` (closed-form count-based math) and `edge_dim_aggregations` (aggregation rescan across all five builder-supported aggregations — `mean` / `max` / `std` / `p95` / `count_above_threshold`). Per-source-dim population thresholds for `count_above_threshold` are computed on-demand from the edge-features sidecar and cached per event-pattern. `event_dimensions` and `prop_columns` are unchanged-by-design (no per-edge contribution by construction).

**Sign convention:** negative `drop_pct` means removing the edge **raises** `delta_norm` (entity becomes more anomalous without it); positive means removing the edge lowers `delta_norm`.

---

### `simulate_dimension_change`

What-if dimension override for one entity. Reconstructs the entity's stored shape vector, applies the requested raw-shape-vector value(s) to the named dim_label(s), recomputes delta and `delta_norm` under the pattern's calibration (diagonal z-scores), and reports the before/after norms, the anomaly-flag flip, the new top witness dims, and an audit trail of every overridden dim. Companion to `simulate_edge_removal` for non-edge dimensions. Pure recomputation over the stored polygon — no storage scan, sub-millisecond per call.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `primary_key` | string | required | Entity whose polygon to perturb |
| `pattern_id` | string | required | Pattern owning the entity |
| `line_id` | string | required | Kept for signature parity with `simulate_edge_removal`; not consumed |
| `set_dimension` | object `{dim_label: float}` | required | One or more dim_labels (as listed in `pattern.dim_labels`) mapped to the hypothetical raw-shape-vector value to substitute |
| `top_n` | int | `5` | Cap on `top_witness_dims_after` (`top_dimensions_after` on a calibrated pattern) entries |

**Returns:** `primary_key`, `pattern_id`, `set_dimension` (echo of the input), `delta_norm_before`, `delta_norm_after`, `delta_norm_pct_change` (may be `null` when `delta_norm_before` is 0), `is_anomaly_before`, `is_anomaly_after`, `is_anomaly_change`, `top_witness_dims_after` (`{dim, delta, pct_of_total}` after the override, largest share of `delta_norm²` first, dimensions with at least 5 % of it), `dimensions_overridden` (list of `{dim_label, dim_index, old_value, new_value, old_delta, new_delta}` for every dim the override touched), `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)). Non-finite floats sanitised to `null` on the wire. Invalid input (unknown entity, unknown pattern, dim_label not in `pattern.dim_labels`) returned as `{"error": ..., "primary_key": ...}` JSON.

On a calibrated pattern the override values are natural (raw property) values of score dimensions — a dimension is named by its bare name (its `_d_`-prefixed form is accepted too), and a dimension outside `score_dims` returns an error listing them. They are rescored on the `mahal` axis against the stored reference; the other axes keep their stored ranks. The response is then one unit system: `is_anomaly_before/after/change`, `anomaly_score_before/after`, `conformal_p_before/after`, `held_axes` (axes whose stored rank was kept), `top_dimensions_after` (`{dim, z, bits, pct_of_total}`, the evidence split `explain_anomaly` reports) and `dimensions_overridden` (`{dim, old_value, new_value, old_z, new_z}`, natural values); no shape-space `delta_norm_*` or `top_witness_dims_after` fields.

**Units:** `set_dimension` values are raw shape-vector units — post-edge-normalisation for `relations` dims, raw aggregation output for `edge_dim_aggregations` dims. Call `explain_anomaly` first to identify candidate dim_labels and see the entity's current per-dim shape values.

**Use case:** answer "would this entity still be anomalous if its `sum_out` were at the population mean?" — pair `simulate_dimension_change` with `explain_anomaly.top_dimensions` to ask the counterfactual question for each top witness dim. The companion `simulate_edge_removal` answers the same question on the edge axis; together they cover the full polygon-perturbation surface.

---

### `select_minimal_joint_edge_removal`

Greedy joint counterfactual. Finds the smallest edge set whose **joint** removal drops the entity's `delta_norm` by at least `target_drop_pct` percent.

Reveals coordinated edge groups that single-edge counterfactuals cannot detect: when a laundering ring or structuring motif's contribution is **non-decomposable** across individual edges, per-edge `drop_pct` stays near zero while joint removal of the coordinated set produces large drops.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `primary_key` | string | required | Entity to investigate |
| `pattern_id` | string | required | Anchor pattern carrying the polygon |
| `line_id` | string | required | Line whose adjacency carries the entity's edges |
| `target_drop_pct` | float | `50.0` | Stop when joint drop reaches this percent |
| `k_max` | int | `10` | Hard cap on selected set size; greedy cost is `O(k_max × n_candidates_used)` evaluations |
| `max_candidates` | int | `500` | Hard cap on candidate edges before greedy search. When the entity's adjacency exceeds the cap, the surplus edges are truncated in adjacency order and `candidates_truncated=true` is set on the result. Keeps hub-entity calls latency-bounded; raise it when exhaustive coverage matters and you can budget the wall clock. |

**Returns:** `{primary_key, selected_edge_ids, selected_partner_keys, achieved_drop_pct, selection_sequence, target_reached, k_max_reached, delta_norm_before, n_candidates_seen, n_candidates_used, candidates_truncated}`. `selection_sequence` is a per-step record `[{step, picked_edge_id, picked_partner_key, picked_direction, joint_drop_pct}, ...]` so the investigator sees the order in which edges were added to the coordination set. `n_candidates_seen` is the adjacency size before truncation; `n_candidates_used` is what greedy actually scored; `candidates_truncated=true` flags partial coverage.

`target_reached=False AND k_max_reached=False` means candidates exhausted before either cap fired — the entity's edges cannot be combined to reach the target with the available candidate pool.

---

### `simulate_counterparty_removal`

Per-counterparty rollup of the per-edge counterfactual. Investigator-facing primitive — AML / fraud analysts think per-counterparty, not per-transaction. Runs `simulate_edge_removal` over the entity's adjacency (capped at `edge_top_n` edges, default 500), groups results by `edge_partner_key`, and ranks counterparties by collective anomaly contribution.

Resolves the high-degree-entity flat-ranking surface: when an entity has many edges that contribute uniformly to a robust-tail aggregation (`p95` with duplicates), per-edge `drop_pct` is flat and gives investigators no signal — but the counterparty rollup still discriminates because partners differ in `n_edges` and `sum_abs_drop_pct`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `primary_key` | string | required | Entity to investigate |
| `pattern_id` | string | required | Anchor pattern carrying the polygon |
| `line_id` | string | required | Line whose adjacency carries the entity's edges |
| `top_n` | int | `5` | Cap on returned counterparties (sorted by `sum_abs_drop_pct` desc) |
| `edge_top_n` | int / null | `500` | Internal cap on per-edge work pre-rollup. Bounds per-call latency on hub entities whose full adjacency would otherwise push the call past several minutes; raise it (or set to `null` for the legacy exhaustive behaviour) when exhaustive coverage on a specific hub is required and you can budget the wall clock. |

**Returns:** `results[]` sorted by `sum_abs_drop_pct` descending, each entry with `partner_key`, `n_edges`, `sum_drop_pct`, `sum_abs_drop_pct`, `max_abs_drop_pct`, `dominant_dim_label`, `edge_ids`.

---

### `find_graph_geometry_tension`

Cross-tabulate behavioural k-NN (delta-space similarity) with graph adjacency (incoming + outgoing edges) for one entity. Surfaces two cells that scalar anomaly detectors cannot separate:

- `hidden_cluster` — behaviourally similar entities with NO graph edge ("lookalike cohort never seen together").
- `suspicious_links` — entities with a graph edge but NOT in the behavioural k-NN ("transacts outside its peer group").

Analytical alternative to graph-autoencoder anomaly detectors that require trained model weights.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Anchor entity |
| `pattern_id` | string | required | Anchor pattern for behavioural similarity |
| `line_id` | string | required | Edge-bearing pattern whose adjacency is consumed |
| `k_geometric` | int | `20` | Behavioural k-NN size |
| `top_n_hidden` | int | `5` | Cap on returned hidden_cluster entries |
| `top_n_suspicious` | int | `5` | Cap on returned suspicious_links entries |

**Returns:** `{primary_key, hidden_cluster: [{neighbor_key, geometric_distance, edge_present: False}], suspicious_links: [{neighbor_key, geometric_distance, edge_present: True, edge_count}], tension_score}`. The `tension_score = (n_hidden_total + n_suspicious_total) / k_geometric` uses **pre-cap totals** so `top_n_*` truncation of the returned lists does not mask the underlying signal.

**On AML-class data the discriminative signal sits in `n_suspicious_total`** — the hidden_cluster cell saturates at `k_geometric` because behavioural k-NN and direct counterparties are nearly disjoint sets. Investigator UX should treat suspicious-links count as the primary fraud-rank lever; the hidden_cluster output is architectural completeness.

---

## Temporal Analysis

### `dive_solid`

Dives into an entity's temporal history and sets navigator position to Solid (π3). Required before `emerge` populates `entity_properties`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `pattern_id` | string | required | Anchor pattern |
| `timestamp` | string | `null` | ISO-8601 upper bound — only slices at or before this time are returned |
| `counterfactual_frozen_population` | bool | `false` | When `true`, each returned slice gains an additional `delta_norm_frozen_pop` field — the per-slice L2 norm recomputed against the FIRST slice's raw shape as the entity-relative reference (sigma stays at the current pattern's diagonal). Answers "is this entity moving, or is the population drifting around a stationary entity?" — a stationary entity yields `delta_norm_frozen_pop = 0` across all slices. Default `false` keeps the existing response shape. |

**Returns:** `slices[]`, `num_slices`, `base_polygon`, `theta_norm`, `inactive_slice_indices` (as `get_solid`), `forecast` (same fields as `get_solid`, from ≥3 active slices), `stale_forecast_warning`, `base_polygon_note` (when temporal slices exist: `base_polygon` is the current state, `slices` the history), `reputation` (`{value: Bayesian posterior 0–1, anomaly_tenure: longest consecutive anomalous streak}`), `trajectory_shape` (one of `arch` / `V` / `linear` / `flat`, emitted when the solid has ≥3 active slices). The shape is computed locally from the entity's own `delta_norm_snapshot` series over its active slices: `arch` when the series rises then falls (interior maximum), `V` when it falls then rises (interior minimum), `linear` when monotone within `1e-9` tolerance, and `flat` when the range is under 10% of the mean.

**get_solid vs dive_solid:**
- `get_solid` reads temporal data without changing navigator position
- `dive_solid` changes position to Solid — required for `emerge` to return `entity_properties`

---

### `find_drifting_entities`

Finds entities with the highest temporal drift — geometric velocity over recorded slices (π9). Anchor patterns only.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern |
| `top_n` | int | `10` | Max results (hard cap: 50). `capped_warning` when reduced. |
| `filters` | dict | `null` | Time window: `{"timestamp_from": "2024-01-01", "timestamp_to": "2025-01-01"}`. Partition pruning is automatic. Without filters: scans all history. |
| `sample_size` | int | `null` | Subsample N entities before scanning. Recommended for large populations. |
| `forecast_horizon` | int | `null` | When set, each result includes `drift_forecast` with the predicted slice `delta_norm` at `t + horizon`. Requires ≥3 active slices. |
| `rank_by_dimension` | string | `null` | When set, re-rank by the absolute change on this specific dimension name instead of overall displacement. Use a key of `dimension_diffs` (the relation's dimension label), its line ID or its display name. A dimension listed in `untracked_dims` is refused. |
| `select` | string | `"top_norm"` | `"top_norm"` ranks by displacement descending. `"diverse"` applies submodular facility location to pick the K most geometrically diverse representatives — each result includes a `representativeness` count. |

**Returns per entity:**

| Field | Description |
|-------|-------------|
| `displacement` | Net shift: `‖late − early‖` (ranking metric), where `early` / `late` are the mean slice deltas of the first / last third of the active windows (at least one window each) |
| `path_length` | Total distance traveled: `Σ ‖delta[i+1] − delta[i]‖` over the active windows |
| `ratio` | `displacement / path_length` — 1.0 = straight drift, ~0 = oscillation |
| `gradient_alignment` | float in `[-1, 1]` — radially-inward component of the drift vector relative to the `early` endpoint. `+1` = entity moving toward the null centre (normalising), `-1` = moving away (deteriorating), `0` = tangential (constant radius). |
| `drift_direction` | `"normalizing"` (gradient_alignment > +0.3 and the entity ends closer to the centre) / `"deteriorating"` (< -0.3, or aimed inward but passing the centre and ending further out) / `"neutral"` (otherwise). |
| `dimension_diffs` | Per-dimension breakdown of `displacement` (`late − early`), tracked dimensions only |
| `saturated_dims` | Dimensions whose `early` or `late` endpoint sits at the slice scale ceiling: the reported change there is a lower bound |
| `num_slices` | Number of active temporal slices used (min 2; an opening window is not counted, see below) |
| `num_inactive_slices` | Windows without events, left out of the trajectory |
| `first_timestamp` / `last_timestamp` | First and last active window used |
| `delta_norm_first` / `delta_norm_last` | Norm of the `early` / `late` endpoint |
| `tac` | Temporal anomaly consistency in `[0, 1]` (≥3 active windows): 1 = steady slice norm, lower = volatile |
| `reputation` / `anomaly_tenure` | Patterns without the calibrated score only: Bayesian posterior of being anomalous and the longest consecutive anomalous streak, by theta over the slices |
| `intrinsic_displacement` | L2 norm of the entity-driven (σ_v1-normalised) component of drift between the oldest retained and current calibration epoch. `null` when storage backend lacks multi-epoch retention, sphere has `<2` retained epochs, schema_hash mismatch, or `<2` slices for this entity. |
| `extrinsic_displacement` | L2 norm of the population-recalibration-driven (residual) component. Same null rules. |
| `intrinsic_fraction` | Sum-of-squares ratio `‖I‖² / (‖I‖² + ‖E‖²)` bounded `[0, 1]`. Same null rules. Use `decompose_drift` for the full per-dimension breakdown. |
| `drift_forecast` | (when `forecast_horizon` set) `{predicted_delta_norm, time_to_boundary, reliability}`, plus `stale_warning` when the entity's last active window starts more than 180 days before the population's latest data (the recorded time of the last event; on older spheres the end of the latest window); extrapolated from the entity's active windows, a partial last window left out as in `get_solid`; `time_to_boundary` is the steps until the trajectory crosses an alias boundary of the pattern (`null` when none) |

Top-level `untracked_dims` lists the dimensions the temporal slices hold constant over time (static columns broadcast into every window, inter-event-time and graph-algorithm dimensions). They are left out of every norm and every per-dimension field above. Entity properties are in the top-level `properties` table keyed by `primary_key`. `filters` and `forecast_horizon` are echoed only when set.

**Slice scale.** A slice holds the entity's per-window values, clipped to the build-time scale — not its whole-history polygon — so drift compares windows with windows; it is not comparable with `delta_norm` of the current polygon.

**Inactive windows.** A window in which the entity had no events (every time-varying dimension at zero) is not a position in behaviour space, so it is left out of the trajectory, the endpoints and the forecast. An entity with fewer than two active windows is not a drift candidate and does not appear: absent is not the same as stable — a busy-then-silent entity is `find_anomalies` material.

**Partial windows at either end.** Two windows can cover only part of their span, and a partial window holds a partial count that would bend the endpoint it falls in:

- **Opening window** (left-censored): when silent windows of the scanned period come before an entity's first active window, the entity first appeared inside that window. A first window at the start of the scanned period is kept.
- **Closing window** (right-censored): the last window of the data usually runs past the last event the sphere was built from, recorded at build as `temporal_data_end`. When an entity's last active window ends after that time, only part of it has data.

Each is left out of the drift metrics — endpoints, `path_length`, `tac`, `num_slices` and `first_timestamp` / `last_timestamp` — when at least two active windows remain; the opening rule runs first, so an entity with three active windows that is partial at both ends loses only the opening one, and an entity with two keeps both. Read `num_slices` as the windows the drift was measured over, and `first_timestamp` / `last_timestamp` as the starts of the first and last of them: on an entity active to the end of the data, `last_timestamp` is then the window before the last one. The activity rule itself is the one `get_solid` / `dive_solid` use, so the opening window is still an active slice there, in `drift_forecast` and in the `find_drifting_similar` trajectory vectors. The partial closing window also stays a slice in `get_solid` / `dive_solid` and in the `find_drifting_similar` trajectory vectors (built from every stored window); only the drift metrics and the forecasts (`drift_forecast`, the `get_solid` / `dive_solid` `forecast`) leave it out, and `slice_window_days` shrinks with `last_timestamp`. Spheres built before the data end was recorded keep the closing window.

---

### `find_drifting_similar`

Finds entities with similar temporal change trajectory as a reference entity (π10). Uses ANN over trajectory summary vectors.

**Trajectory vector** = `concat([mean(active_deltas), std(active_deltas)])` over the entity's active windows (the same activity rule as `find_drifting_entities`: a window with no events is left out; unlike its drift metrics, the trajectory keeps an entity's opening window) — captures both direction and volatility. An entity with fewer than two active windows has no trajectory vector and is not a candidate; querying one returns an insufficient-history warning.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Reference entity with at least one temporal deformation |
| `pattern_id` | string | required | Anchor pattern only (raises ValueError on event patterns) |
| `top_n` | int | `5` | Number of results (silent hard cap: 50) |

**Returns:** `results[]` (`{primary_key, distance, displacement, num_slices, first_timestamp, last_timestamp}`).

**Notes:** Requires trajectory index built by `GDSWriter.build_trajectory_index(pattern_id)`. Raises ValueError with instructions when index is missing. Finds similar trajectory shape — for similar current state, use `find_similar_entities`.

---

### `compare_time_windows`

Compares population centroid between two time windows (π11).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern |
| `window_a_from` | string | required | ISO-8601 start of first window |
| `window_a_to` | string | required | ISO-8601 end of first window |
| `window_b_from` | string | required | ISO-8601 start of second window |
| `window_b_to` | string | required | ISO-8601 end of second window |

**Returns:** `centroid_shift`, `top_changed_dimensions[]` (top 5), `window_a` / `window_b` (`{from, to, entry_count}`; `entry_count` counts temporal snapshots, one per active entity per slice window overlapping the range, so an entity active in three windows counts three times and the count can exceed the population; it weights each slice's centroid, and a small count means a centroid estimated from few snapshots), `interpretation`, `untracked_dims` (dimensions the temporal slices hold constant, as in `find_drifting_entities`; left out of `centroid_shift` and `top_changed_dimensions`).

---

### `find_regime_changes`

Detects when population geometry shifted significantly — changepoint detection (π12). Anchor patterns only.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern |
| `timestamp_from` | string | `null` | ISO-8601 scan start |
| `timestamp_to` | string | `null` | ISO-8601 scan end |
| `n_regimes` | int | `3` | Number of regimes to detect |

**Returns:** `results[]` of changepoints (`{timestamp, magnitude, top_changed_dimensions[], description, near_data_boundary}`); a single `{warning}` entry when the data cannot support detection. Top-level `untracked_dims` lists the dimensions the temporal slices hold constant; they are left out of `magnitude` and `top_changed_dimensions`.

---

## Risk Profiling

### `cross_pattern_profile`

Gathers anomaly signals from all patterns an entity participates in — one call instead of multiple lookups.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `line_id` | string | `null` | Entity line — when omitted, auto-resolved from all patterns |

**Returns:**

| Field | Description |
|-------|-------------|
| `source_count` | Number of patterns flagging anomaly. ≥2 = multi-source risk signal (reduces FP rate). |
| `risk_score` | Weighted anomaly density across patterns (continuous 0.0–N). Each pattern contributes `anomalous_count / related_count`. |
| `connected_risk` | Mean `score_rank_pct` of anomalous counterparties (0–100). `null` when no composite pattern signal. |
| `signals{}` | Per-pattern signals: `{pattern_id: {type, is_anomaly, delta_norm, ...}}`; a `direct` signal of a calibrated pattern also carries `conformal_p` (none on a pattern flagged by θ). Types: `direct`, `composite`, `chain`. |
| `calibration` | `{pattern_id: {status, guarantee, scope, n_ref, calibrated_at}}` — once for each pattern whose signal carries `is_anomaly` (see [Calibration contract](#hypertopos-mcp--tool-reference)) |

**Signal types:**
- `direct` — entity is directly in the pattern: has `is_anomaly`, `delta_norm`
- `composite` — entity is referenced via pair/composite pattern: has `related`, `anomalous`
- `chain` — entity participates in chain patterns: has `related`, `anomalous`

---

### `composite_risk`

Combines conformal p-values across all patterns via the Wilson harmonic-mean p-value (HMP). Robust under positive dependence between patterns sharing derived dimensions — the regime where multiple patterns fire on the same entity. Replaces the prior Fisher's-method combination.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity key |
| `line_id` | string | `null` | Entity line — when omitted, auto-resolved from all patterns |

**Returns:** `combined_p` (low = anomalous across multiple patterns; `null` when no calibrated pattern has a p-value), `n_patterns` (calibrated patterns combined), `per_pattern{}` (`{conformal_p, is_anomaly, delta_norm}` per calibrated pattern; a pattern flagged by θ has no p-value and is listed as `{is_anomaly, delta_norm, excluded: "flagged_by_theta"}`, left out of `combined_p`), and `reliability_flags` for the home polygon when the kwarg is true and a direct pattern exists. Fisher-era `chi2` and `df` fields are not surfaced — HMP has no chi-squared statistic. `calibration`: `{pattern_id: {status, guarantee, scope, n_ref, calibrated_at}}` for each pattern in `per_pattern` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

### `composite_risk_batch`

Runs `composite_risk` for a batch of entity keys.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_keys` | list[string] | required | Entity keys |
| `line_id` | string | `null` | Entity line — when omitted, auto-resolved from all patterns |

**Returns:** `results[]` — one entry per key with same fields as `composite_risk`. Each entry carries `reliability_flags` only when the per-batch kwarg is true. One top-level `calibration` keyed by pattern covers every entry.

---

### `combine_anomaly_pvalues`

Multi-detector anomaly consensus. Calibrates each enabled detector to a per-entity p-value and combines them via the Wilson harmonic-mean p-value (HMP) — same combiner as `composite_risk`, applied across detectors instead of across patterns.

Available detectors:

- `pattern_score` — the pattern's own evidence as a p-value, whichever rule flags the pattern: the stored `conformal_p` on a calibrated pattern; on a pattern flagged by θ, which has no calibrated p-value, the in-sample tail rank of `delta_norm` (always available). Example: `detectors=["pattern_score", "neighbor_contamination"]`; the old name `delta_norm` raises an error naming `pattern_score`
- `neighbor_contamination` — graph-neighbour anomaly density
- `segment_shift` — categorical-segment anomaly rate (Fisher exact, back-projected per entity)
- `trajectory_continuous` — DTW distance vs population-median trajectory. Opt-in: not in the default set; pass it in `detectors`. It reads the temporal history of the sampled entities.
- `density_gap` — local density-gap detector (currently aggregate-only — findings describe missing population, not per-entity attribution; contributes no per-entity p-value and is silently skipped)

Every entity is combined over the same family — the detectors that produced a value for any entity in the call. A family detector that cannot score an entity (an account without graph neighbours) counts as no evidence (p = 1), so missing coverage neither rewards nor penalises it; `p_per_detector` lists only the detectors that produced a value. Each p is floored at the population's resolution `1/(N+1)`, so a segment-level test cannot tie a whole segment. `delta_norm` is the always-available primary path.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to score |
| `detectors` | list[string] | `null` (all five) | Subset of detector names to include |
| `weights` | dict[string, float] | `null` (uniform) | Per-detector weight; uniform over the call's detector family |
| `sample_size` | int | `10000` | Cap on geometry rows used per detector |
| `top_n` | int | `50` | Maximum entries returned |

**Returns:** `results[]`, ranked `{primary_key, hmp, p_per_detector, rank, reliability_flags}` ascending by `hmp`. `p_per_detector` only contains detectors that produced a valid p-value for the entity. `reliability_flags` is attached to the top-N post-truncation only — one extra `read_geometry` scoped to surviving keys, skipped silently on storage backends that don't carry a `delta` column. Top level: `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

### `classify_detector_consensus`

Categorical multi-detector consensus typology. Surfaces the pattern of agreement between detectors as a categorical label — an investigator-actionable alternative to the scalar HMP ranking from `combine_anomaly_pvalues`. Where `combine_anomaly_pvalues` collapses per-detector evidence to a single score, this reveals which detectors agree vs disagree on the same entity.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to score |
| `detectors` | list[string] | `null` | Subset of detector names to include. `null` enables the default set (every detector except the opt-in `trajectory_continuous`). |
| `sample_size` | int | `10000` | Cap on geometry rows scored |
| `top_n` | int | `50` | Maximum entries returned |
| `anomaly_threshold` | float | `0.01` | p-value below which a detector flags "anomalous" for this entity. The pattern's own detector (`pattern_score`) votes "anomalous" exactly when the entity is flagged (stored `is_anomaly`), never by this cut. `segment_shift` scores the entity's segment, not the entity: a p below this cut supports an anomaly, any other p abstains (listed in `borderline_detectors`), so an entity in an ordinary segment is not a `mixed_signal` |
| `normal_threshold` | float | `0.5` | p-value above which a detector flags "normal". Must be > `anomaly_threshold`. |

**Returns:** `results[]`, ranked `{primary_key, classification, anomalous_detectors, normal_detectors, n_detectors_fired, hmp, p_per_detector, rank}`. Classifications (sort priority): `mixed_signal` (≥1 detector flags anomaly AND ≥1 flags normal — most actionable, surfaces hidden-mule signature; `segment_shift` never counts as the normal side, since an ordinary segment says nothing about the entity) > `anomalous_consensus` (≥2 agree on anomaly, none disagree) > `single_detector_signal` (exactly one detector fires) > `normal_consensus` (≥2 agree on normal) > `insufficient_data` (no detectors fired). Within each class, entries sorted by HMP ascending. Top level: `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

---

### `passive_scan`

Screens an entire entity population across all geometric patterns in one call. Faster than per-entity `cross_pattern_profile` for population-wide screening.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `home_line_id` | string | required | Entity line to screen |
| `threshold` | int | `2` | Minimum source count to include in results |
| `scoring` | string | `"count"` | `"count"` = binary source count; `"weighted"` = density-based (direct patterns use `delta_norm / theta_norm`, or `log(conformal_p) / log(alpha)` on a calibrated pattern); any other value returns an error |
| `sources` | string | `null` | JSON array of source specs; null = auto-discover all patterns |
| `include_borderline` | bool | `false` | When `sources` is null (auto-discover), also register borderline sources for each pattern |
| `borderline_rank_threshold` | int | `80` | Rank percentile threshold for borderline sources (used with `include_borderline`) |
| `top_n` | int | `100` | Max results, sorted by score descending |

**Returns:** `total_flagged` (every entity at or above the threshold, not only the `top_n` returned), `sources_summary{}`, `calibration` (`{pattern_id: {status, guarantee, scope, n_ref, calibrated_at}}`, once per source pattern (see [Calibration contract](#hypertopos-mcp--tool-reference))), `hits[]` — each hit: `{primary_key, score, weighted_score, sources{}, interpretation?}`. The `interpretation` field is emitted (scoring-mode-invariant) when the hit's flagged-source pattern is interpretable: `"anomalous in {source} only, normal in {others} — potential cross-pattern discrepancy"` when exactly one source flagged the entity and at least two sources participated, or `"anomalous across all {N} sources — coordinated multi-pattern anomaly"` when every participating source flagged the entity. Omitted for partial overlap in the middle (2 ≤ flagged < n_sources) or for single-source scans. A text shared by several hits is sent once: those hits carry `interpretation_ref` (e.g. `"t1"`) into the top-level `interpretations` map instead of the inline text.

**Source spec formats** (dispatched by `type` field — 4 source types):
```json
[
  {"pattern_id": "account_pattern"},
  {"type": "borderline", "pattern_id": "account_pattern", "rank_threshold": 80},
  {"type": "points", "line_id": "accounts", "rules": {"return_ratio": [">=", 0.4]}},
  {"type": "compound", "geometry_pattern_id": "chain_pattern",
   "line_id": "accounts", "rules": {"return_ratio": [">=", 0.4]}},
  {"type": "graph", "pattern_id": "tx_pattern", "contagion_threshold": 0.3}
]
```

- `geometry` (default) — geometry-based anomaly detection (`is_anomaly=true`)
- `borderline` — near-threshold non-anomalous entities (rank ≥ threshold AND NOT anomaly)
- `points` — entity column rules (no geometry required)
- `compound` — geometry ∩ points intersection
- `graph` — graph contagion: flags entities whose anomalous counterparty ratio exceeds `contagion_threshold`. Requires event pattern with edge table. Auto-discovered by `auto_discover()`

A direct source on a calibrated pattern leads each hit with `conformal_p`, the stored p-value behind its verdict. Each source hit carries `anomaly_intensity`, its contribution to `weighted_score`: `delta_norm / theta_norm` for geometry sources (`log(conformal_p) / log(alpha)` on a calibrated pattern, where `alpha = 1 − anomaly_percentile/100` is the alarm budget; either way 1 marks the anomaly boundary), `anomalous_count / related_count` for chain, composite and graph sources, `1.0` for points sources. For chain and composite sources, `related_count` in each hit reflects the entity-specific related count (not the total pattern population). `max_delta_norm` appears only on sources that measure geometry (direct, chain, composite); graph and points sources omit it.

---

## Calibration

### `recalibrate`

Full recalibration: reads all shape vectors, recomputes population statistics (mu/sigma/theta), rebuilds delta vectors, and replaces the calibration-dependent geometry columns (`delta`, `delta_norm`, `is_anomaly`, `score_rank_pct`, `delta_dim_*`, `conformal_p`, `bregman_divergence`, `n_anomalous_dims`) in one Lance commit. On a calibrated pattern it also refits the score reference — stored as a new calibration epoch — and rewrites `anomaly_score`, `axis_ranks` and `score_delta`; this also clears the `calibration_age` alert. `anomaly_confidence` (bootstrap stability of the previous fit) and `delta_norm_signed` (label-aware projection) cannot be recomputed from the new fit and become null — tools then fall back to `delta_norm`; rebuild the sphere to restore them. Key and relation columns and their indexes are not rewritten; only the indexes on the replaced columns are rebuilt. The current session and every tool see the new calibration immediately; other sessions keep their snapshot until they reopen the sphere.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to recalibrate |
| `soft_threshold` | float | `null` | Update soft drift threshold (0.0–1.0, default 5%) |
| `hard_threshold` | float | `null` | Update hard drift threshold (0.0–1.0, default 20%) |
| `branch` | string | `null` | Run the recalibration on this branch (created when absent) without touching main. When null, recalibrates main directly. The branch's recipe log records every recalibration call (parameters and result fingerprint). |
| `exclude_keys` | list[string] | `null` | Entity keys to exclude from the population fit. Excluded entities are still scored against the new calibration (e.g. hide known influencers so they do not anchor the coordinate system). |

**Returns:** `pattern_id`, `previous_drift_pct`, `new_theta_norm`, `old_theta_norm`, `records_recalibrated`, `n_excluded` (count of entities omitted from the fit, 0 when `exclude_keys` is null), `branch` (branch name written to, null when main), `mu_sha256` (hex fingerprint of the resulting mu vector, for promotion verification).

**Patterns with `group_by_property`** are recalibrated per group, as a build calibrates them: each group's μ/σ/θ is refitted on its own members (in `group_stats`), deviations stay relative to the entity's group, and each entity is flagged against its group's θ. With `score_per_group` every group's score reference is refitted with the same pooling of small groups and `score_group` is rewritten. With `exclude_keys` the excluded entities are left out of their group's fit and scored as new rows of their group; excluding every member of a group raises an error.

**Patterns with `gmm_n_components`** are refused with an error: their statistics are fitted per mixture component, which `recalibrate` does not refit. Rebuild the sphere to recalibrate them.

**When to use:** When `sphere_overview` reports `calibration.status` `"drift"` or `"stale"` (on `"untested"`, wait for more rows before judging). Check `check_alerts` first for `calibration_drift` alert type. Use `branch=` to test a recalibration in isolation before applying it to main.

---

### `compare_branches`

Compares one pattern between a branch and main (or between two branches). Returns anomaly counts, entities that flipped in or out of the anomaly set, Jaccard overlap of the two anomaly sets, top movers by relative `delta_norm` change, keys present on one side only, calibration drift between the two fits, and the branch's recipe log. Read-only; does not modify any ref.

Anomaly membership uses the same rule as `anomaly_summary` and `find_anomalies`: on a calibrated pattern (non-empty `score_dims`), the stored `is_anomaly` flag; on other patterns, `delta_norm` at or above that side's global threshold. On a calibrated pattern `theta_from` / `theta_to` hold the lowest flagged `anomaly_score` on each side (just above the highest score when nothing is flagged), flipped-entity ordering uses `anomaly_score`, and `cause` is derived from `anomaly_score` vs the threshold. On a per-group calibrated pattern (`score_per_group: true`) each entity is flagged within its own group's reference, so there is no single population-wide threshold: `theta_from` and `theta_to` are `null`. For entities scored without the motion axis (calibrated against the reference with no temporal component), the score boundary is approximate and `cause` may mislabel the flip; counts are exact.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Pattern to compare |
| `branch` | string | required | Branch to compare (the "to" side) |
| `other` | string | `null` | Branch for the "from" side; when null, the "from" side is main |
| `top_n` | int | `20` | Maximum entries in `top_movers`, `flipped_in_top` and `flipped_out_top` |

**Returns:**

| Field | Description |
|-------|-------------|
| `n_from` | Entity count on the "from" side (main, or `other`) |
| `n_to` | Entity count on the "to" side (`branch`) |
| `anomalies_from` | Count of entities with the stored `is_anomaly` flag on the from side |
| `anomalies_to` | Count of entities with the stored `is_anomaly` flag on the to side |
| `flipped_in` | Among entities on both sides, those anomalous on the branch but not on the from side |
| `flipped_out` | Among entities on both sides, those anomalous on the from side but not on the branch |
| `theta_from` / `theta_to` | The two thresholds: `delta_norm` at the anomaly percentile on uncalibrated patterns; on a calibrated pattern the lowest flagged `anomaly_score` on that side (or just above the highest score when nothing is flagged); `null` on per-group calibrated patterns, where each group has its own threshold |
| `flipped_in_top` | Flipped-in entities furthest past the branch's threshold, up to `top_n`; each has `cause`: `threshold` (the threshold moved past its unchanged score), `score` (its score crossed the unchanged threshold) or `both` |
| `flipped_out_top` | Flipped-out entities furthest past the from side's threshold, up to `top_n`, with `cause` |
| `jaccard` | Intersection-over-union of the two anomaly sets |
| `top_movers` | Entities that moved most, up to `top_n`: by the change of evidence bits (`−log2 conformal_p`) on a calibrated pattern, by relative `delta_norm` change otherwise. Rows of `top_movers`, `flipped_in_top` and `flipped_out_top` carry `delta_norm_from/to`, `relative_change`, `is_anomaly_from/to`, `rank_pct_from/to` (the `score_rank_pct` of each side) and, on a calibrated pattern, `anomaly_score_from/to` and `evidence_change` (bits on the branch minus bits on the from side) |
| `only_in_from` | Keys present on the from side only (not on the to side) |
| `only_in_to` | Keys present on the to side only |
| `calibration_drift` | `CalibrationDriftReport` for the two fits; `null` when the schemas differ |
| `recipe` | The branch's recipe log: every write made on it (recalibrations, incremental ingests, finalizations) with parameters and result fingerprints. In the compact format, list parameters longer than 10 items (such as `exclude_keys`) are cut to their first 10 |
| `calibration` | `{status, guarantee, scope, n_ref, calibrated_at}` (see [Calibration contract](#hypertopos-mcp--tool-reference)) of the pattern in the session's open sphere (main, or the branch the session was opened on) — not necessarily either compared side |
| `omitted` | Compact format only, when a recipe list was cut: `{"recipe": {"<seq>.<field>": full_length}, "full_response": …}` |

---

### `manage_branch`

Creates, lists, deletes, or promotes sphere branches. Not read-only — `create`, `delete`, and `promote` modify sphere state.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `action` | string | required | `"list"` — list all branches; `"create"` — create a branch pinning current main state; `"delete"` — delete a branch; `"promote"` — replay a branch's recipes on main and delete the branch on success |
| `name` | string | `null` | Branch name; required for `create`, `delete`, and `promote` |
| `purpose` | string | `null` | Free-text label stored in branch metadata (used by `create` only) |

**Returns:**

- `list`: `{branches: [...]}`, one entry per branch: `name`, `created_at`, `created_by`, `purpose`, `replayable`, `n_recipes`, `parent_versions`, `stale` (main geometry moved past the branch's parent version), `complete` (`false` when creation was interrupted).
- `create`: `{created: {...}}` with the same fields. A branch is always created from main's current state, also from a session open on another branch.
- `delete`: `{deleted: name}`.
- `promote`: `{promoted: {name, recipes_replayed, versions_before, versions_after}}`.

**Notes:**

- `delete` and `promote` refuse the branch the current session is open on; reopen main with `open_sphere(path)` first.
- `promote` replays the branch's recipe log on main and verifies that the replayed fit produces an identical mu vector (sha256 comparison). On mismatch it restores main and keeps the branch unchanged. It also refuses to promote when main has moved since the branch was created. On success it deletes the branch.
- Branches never copy data — they pin the sphere state at creation time; recalibrations on a branch write only to that branch.

---

## Detection Recipes

Single-call tools that encapsulate multi-step gds-scanner recipes. Each tool replaces
a 4-6 tool workflow with one call and returns ready-to-use findings.

### `detect_cross_pattern_discrepancy`

Detect entities anomalous in one pattern but normal in another (cross-pattern split signal).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `entity_line` | string | required | Anchor line to screen (e.g. "customers") |
| `top_n` | integer | 50 | Max results, sorted by delta_norm descending |

**Returns:** `entity_line`, `total_found`, `results[]` where each result has: `entity_key`, `anomalous_pattern`, `normal_patterns`, `delta_norm_anomalous`, `score_rank_pct_anomalous`, `interpretation`.

Returns `{"diagnostic": "..."}` (instead of silent empty) if entity_line is covered by fewer than 2 patterns.

---

### `detect_neighbor_contamination`

Detect normal entities surrounded by anomalous geometric neighbors (contamination risk).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor or event pattern to scan |
| `k` | integer | 10 | Nearest neighbors per entity |
| `sample_size` | integer | 20 | Anomalous entities to start from; normal candidates discovered from neighborhoods |
| `contamination_threshold` | float | 0.5 | Min fraction of anomalous neighbors to flag |

**Returns:** `pattern_id`, `k`, `sample_size`, `contamination_threshold`, `total_found`, `results[]` where each result has: `target_key`, `is_anomaly_target` (always False), `contamination_rate`, `anomalous_neighbor_count`, `total_neighbors`, `neighbor_keys`.

Returns `[]` if no anomalous entities in pattern.

---

### `detect_trajectory_anomaly`

Detect entities with non-linear temporal trajectories (arch, V-shape, spike-recovery).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern with temporal data |
| `displacement_ranks` | list[int] | `null` | Rank breakpoints for trajectory displacement buckets. `null` applies the built-in breakpoints `[0, 20, 100]`. Changing these is rarely needed; prefer `null`. |
| `top_n_per_range` | integer | 5 | Max results returned |
| `sample_size` | int | `10000` | Max distinct entities streamed before stopping. Pass `0` to scan the full population (may be slow on large patterns). |

**Returns:** `pattern_id`, `top_n_per_range`, `sample_size`, `total_found`, `results[]` where each result has: `entity_key`, `trajectory_shape`, `displacement`, `path_length`, `num_slices`, `first_timestamp`, `last_timestamp`, `cohort_size`, `cohort_keys`, `interpretation`.

Returns `{"error": "..."}` if pattern is event type or has no temporal data.

---

### `classify_trajectory`

Categorise one entity's temporal trajectory vs the population (`outlier` / `lagging` / `leading` / `typical`).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `primary_key` | string | required | Entity to classify |
| `pattern_id` | string | required | Anchor pattern with temporal data |
| `sample_size` | integer | 10000 | Cap on entities sampled for the median trajectory and DTW threshold |

**How it works:** combines DTW distance against the population-median trajectory with a first-derivative slope comparison via `scipy.stats.linregress`. `outlier` fires when DTW exceeds the 99th percentile of the population; `lagging` / `leading` fires when the entity's slope deviates from the population-median slope by more than the slope MAD; otherwise `typical`. Returns `unknown` if the entity has no temporal data.

**Returns:** `primary_key`, `pattern_id`, `dtw_distance`, `category`, `category_evidence` (signed deviation — DTW for `outlier`, slope delta for `lagging` / `leading`, `0.0` for `typical`).

Returns `{"error": "..."}` if pattern is event type or has no temporal data.

---

### `detect_segment_shift`

Detect population segments with disproportionate anomaly rates (segment shift).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern_id` | string | required | Anchor pattern with categorical properties |
| `max_cardinality` | integer | 50 | Skip columns with more distinct values |
| `min_shift_ratio` | float | 2.0 | Min segment/population anomaly rate ratio |
| `top_n` | integer | 20 | Max segments returned |

**Returns:** `pattern_id`, `max_cardinality`, `min_shift_ratio`, `total_found`, `results[]` where each result has: `segment_property`, `segment_value`, `anomaly_rate`, `population_rate`, `shift_ratio`, `entity_count`, `anomalous_count`, `interpretation`; `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference)).

Returns `{"diagnostic": "..."}` (instead of silent empty) if no string columns exist in the pattern or no segments exceed the shift threshold.

---

## Smart Detection

Meta-tool that automatically plans and executes detection workflows.

### `detect_pattern`

Detect patterns in sphere data using natural language queries. Automatically selects
detection methods based on sphere capabilities and query intent.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `query` | str | required | Natural language description of what to find |

**How it works:**
1. LLM plans execution steps from sphere capabilities (via MCP sampling)
2. Server executes steps internally (no agent round-trips)
3. LLM optionally filters/interprets results

Falls back to keyword-based planning if MCP sampling is unavailable.

**Available step handlers (45)** — selected automatically based on capabilities.
See [mcp-spec.md](mcp-spec.md) for the full handler table. Categories:

| Category | Count | Steps |
|----------|-------|-------|
| Detection | 6 | find_anomalies, detect_trajectory_anomaly, detect_segment_shift, detect_neighbor_contamination, detect_cross_pattern_discrepancy, find_regime_changes |
| Analysis | 9 | find_hubs, find_clusters, find_drifting_entities, find_similar_entities, contrast_populations, check_anomaly_batch, explain_anomaly, cross_pattern_profile, passive_scan |
| Composite Risk | 2 | composite_risk, composite_risk_batch |
| Aggregation | 1 | aggregate |
| Observability | 5 | sphere_overview, check_alerts, detect_data_quality, anomaly_summary, aggregate_anomalies |
| Temporal | 3 | compare_time_windows, find_drifting_similar, hub_history |
| Network/Fraud | 4 | find_counterparties, extract_chains, find_chains_for_entity, find_common_relations |
| Chains | 5 | find_chains_with_coherent_anomaly, classify_chain_typology, extend_chain, anomaly_propagation_in_chain, trace_root_cause |
| Edges & motifs | 2 | find_high_potential_edges, find_high_potential_motifs |
| Population | 2 | get_centroid_map, attract_boundary |
| Smart-mode exclusive | 6 | assess_false_positive, detect_event_rate_anomaly, detect_hub_anomaly_concentration, detect_composite_subgroup_inflation, detect_collective_drift, detect_temporal_burst |

**Returns:** `query`, `capabilities`, `plan` (steps + rationale), `results` (per step,
keyed by step name; steps sharing a name are keyed `name[pattern_id]`; a `find_anomalies`
step carries `calibration` (see [Calibration contract](#hypertopos-mcp--tool-reference))),
`interpretation` (optional LLM summary), `elapsed_ms`.

**Operation modes — Smart vs Manual:**

| Mode | Entry point | Tokens/turn | When to use |
|------|-------------|-------------|-------------|
| **Smart** | `detect_pattern` | ~400 tk | 90% — describe intent, server handles orchestration |
| **Manual** | granular tools | ~6-8k tk | Debugging, exploration, custom sequences |

Modes are not exclusive — mix `detect_pattern` for overview, then granular tools to drill in.

---

## Response Conventions

### Delta values

Delta vectors are z-scored: each dimension is normalized by population standard deviation (`sigma_diag`).

- A component of `2.0` means 2 standard deviations from the class mean on that dimension
- `delta_norm` is the L2 norm of the z-scored vector — scale-invariant across dimensions
- `delta` and `delta_norm` describe the entity's shape (how far it sits from the centroid, per named dimension). On patterns without the calibrated score `is_anomaly = (delta_norm > theta_norm)`, theta stored in z-score space

### Calibrated anomaly score

Continuous anchor patterns whose dimensions are point properties carry a second layer, the calibrated evidence score (`score_dims` and `score_axes` in `get_sphere_info`):

- `anomaly_score` — the mean of the population ranks of the scoring axes: `mahal` (Ledoit–Wolf Mahalanobis distance on rank-Gaussian coordinates of `score_dims`), `current` (the entity's motion against the population's velocity field, from the event pattern with an edge table on its line — requested by default, fitted only when such an event line exists) and, when the pattern opts in, `knn` (distance to its nearest peers)
- `conformal_p` — conformal p-value against the fitted population — the fraction of the calibration reference scoring at least as high as the entity
- `is_anomaly = conformal_p ≤ 1 − anomaly_percentile/100` — the alarm budget: at the 95th percentile at most 5 % of the fitted population is flagged; each entity scored later is flagged with probability at most 5 % while the population does not move (a marginal guarantee per row, not a cap on a batch; `check_alerts` tests the batch). θ is not the boundary on these patterns
- `score_delta` — the rank-Gaussian coordinates the score is computed on (`{dim: z}` in `get_polygon`)

`explain_anomaly` splits the evidence `−log2 conformal_p` into bits per axis and per dimension. New entities (incremental ingest, hypothetical-entity tools) are scored against the stored reference, keeping the alarm budget while the population does not move (on smaller calibrations via out-of-fold scores; on larger ones the difference is within noise); `check_alerts` raises `calibration_age` when the reference is older than 60 days, `alarm_rate_drift` (MEDIUM) when rows written since the calibration exceed that budget, and `population_drift` (MEDIUM) when those rows no longer follow the calibrated population.

### Continuous anomaly signal

Every polygon exposes `score_rank_pct` (0–100): the rank of its anomaly score in the population — `anomaly_score` on calibrated patterns, `delta_norm` otherwise.

- `95+` = top 5% most anomalous; `50` = median entity
- On calibrated patterns `is_anomaly` follows `conformal_p`, so `is_anomaly=true` corresponds to `score_rank_pct` above the anomaly percentile; on other patterns it typically sits at `score_rank_pct > ~90–99` depending on calibration

**Ties in binary patterns:** Many entities may share identical `delta_norm`, resulting in identical `score_rank_pct`. Use `delta_norm` directly and cross-reference `is_anomaly` within tied groups.

### Hard caps

| Tool | Cap | Warning field |
|------|-----|---------------|
| `find_anomalies` | `top_n` ≤ adaptive cap (edge-count-based, typically 15–51) | `capped_warning` |
| `get_event_polygons` | `top_n` ≤ adaptive cap (edge-count-based, typically 15–51) | `capped_warning` |
| `find_hubs` | `top_n` ≤ 25 | `capped_warning` |
| `find_drifting_entities` | `top_n` ≤ 50 | `capped_warning` |
| `find_drifting_similar` | `top_n` ≤ 50 | silent cap |
| `find_similar_entities` | `top_n` ≤ 50 | silent cap |
| `find_clusters` | `n_clusters × top_n` ≤ 100 total members | `capped_warning` |
| `aggregate + include_properties` | warn at `total_groups × n_cols > 2000` | `include_properties_warning` |

### Precision geometry columns

Available when sphere is built with the precision stack (`GDSBuilder.add_pattern()`):

| Column | Type | Description |
|--------|------|-------------|
| `conformal_p` | float32 | Calibrated conformal p-value (0–1). Lower = more anomalous. |
| `n_anomalous_dims` | int32 | Count of dimensions where entity exceeds p99 threshold. |
| `max_rolling_z` | float32 | Maximum rolling z-score across all temporal slices (anchor patterns with history only). |

Missing on legacy spheres; `geometry_filters` on missing columns raises an error.

### Event pattern storage

Event pattern geometry is storage-optimized: no `edges` struct column, no `pattern_id`/`pattern_type`/`pattern_ver` columns on disk. `entity_keys[i]` = FK value for `pattern.relations[i]`. Edges are reconstructed transparently — response format is identical to anchor patterns.

---

## Filter Syntax Reference

### `filters` (aggregate)

Edge filters with AND semantics. Each dict has `line` and `key`:

```python
filters=[{"line": "districts", "key": "Prague"}]                  # by entity key
filters=[{"line": "districts", "key": "region:south Bohemia"}]    # by column value
filters=[{"line": "transactions", "key": "type:PRIJEM"}]          # event line field (auto-cast)
filters=[                                                           # multiple = AND
    {"line": "accounts", "key": "has_loan:true"},
    {"line": "districts", "key": "region:Prague"},
]
```

`get_event_polygons.filters` is a dict of record-level key-value pairs on the event line (e.g. `{"type": "PRIJEM"}`). Do not use for `is_anomaly` — use `geometry_filters` instead.

### `geometry_filters`

Filters by geometry columns before aggregation or result return.

```python
{"is_anomaly": True}
{"score_rank_pct": {"gt": 95}}
{"delta_dim": {"accounts": {"gt": 0.5}}}
{"alias_inside": "alias_id"}        # requires cutting_plane on alias
```

Supported keys and operators:
- `is_anomaly` (bool): equality only
- `score_rank_pct` (comparison): `gt`, `gte`, `lt`, `lte`, `eq`
- `delta_dim` (per-dimension): dimension name + comparison ops; AND across multiple dimensions
- `alias_inside` (string alias ID): full geometry scan required (~500ms on 1M-event patterns); combine with `is_anomaly` or `score_rank_pct` to narrow scan first

Unknown keys raise an error. Combines with edge filters (AND): geometry pre-filter runs first.

### `property_filters`

Filters entities by their own properties. AND across keys. Two syntaxes, depending on the tool.

`find_anomalies` and `aggregate_anomalies` (same operators as `event_filters`):

```python
{"credit_limit": {"gt": 100000}}             # comparison: gt, gte, lt, lte, eq
{"credit_limit": {"gte": 0, "lte": 100000}}  # range (ops on one key are ANDed)
{"loan_status": {"in": ["B", "D"]}}          # membership (non-empty list)
{"customer_group": "SME"}                    # equality shorthand
```

`aggregate` (`property_filters` on `group_by_line`, `entity_filters` on the pattern's entity line):

```python
{"credit_limit": {"op": ">", "value": 100000}}   # ops: =, <, <=, >, >=, !=
{"loan_status": {"op": "in", "value": ["B", "D"]}}  # membership (non-empty list)
{"customer_group": "SME"}                        # equality shorthand
```

### `event_filters`

Filters event-line rows by column predicates before aggregation.

```python
{"posting_date": {"gte": "2023-01-01", "lt": "2023-04-01"}}  # date range
{"journal_type": "SA"}                   # equality shorthand
{"shipmode": None}                       # IS NULL
{"shipmode": {"not_null": True}}         # IS NOT NULL
{"journal_type": {"in": ["SA", "KR"]}}   # membership (non-empty list)
```

Operators: `gt`, `gte`, `lt`, `lte`, `eq`, `in`. Multiple keys = AND. Bypasses the large-pattern scan path.

**Performance note:** For null/not-null checks on event patterns, `event_filters={"col": None}` is ~100× faster than `missing_edge_to` for columns stored on the event line (works with sampling; `missing_edge_to` scans all edges).

### `entity_filters`

Filters the pattern's own root entity (anchor: the primary entity; event: the event entry) by properties. Same dict syntax as `aggregate`'s `property_filters` (`{"op": …, "value": …}`). Returns `entity_filtered_count` in response.

### `having`

Post-aggregation group filter (SQL HAVING equivalent). Applied after aggregation, before top_n/offset.

```python
having={"gt": 1000}           # groups with metric > 1000
having={"gte": 500, "lte": 2000}  # range
```

Not supported with `pivot_event_field`. Response includes `total_groups` (pre-having) and `having_matched` (post-having count).

### `distinct` and `collapse`

**`distinct=True`** — counts unique `group_by_line` entities per `group_by_property` tier. Inverts the role of `group_by_line`: it becomes "what to count" rather than the grouping axis. Output rows: `{prop_value, count, value}`. Incompatible with `include_properties`.

**`collapse_by_property=True`** — collapses `group_by_property` results to per-tier rows for metric aggregation (avg/sum per tier). Requires `group_by_property`. Incompatible with `distinct=True`.

| Question | Correct call |
|----------|-------------|
| Transactions per district | `group_by_line="districts"` |
| Unique accounts per region | `group_by_line="accounts", group_by_property="districts:region", distinct=True` |
| Total amount per region | `group_by_line="districts", group_by_property="districts:region", collapse_by_property=True` |

---

## Continuous Edges

Patterns with `edge_max > 0` (check via `get_sphere_info` → `relations[].edge_max`) store edge **counts** rather than foreign keys. `point_key` is always `""` for these edges.

Affected tools:
- `jump_polygon` → raises `ValueError`
- `get_centroid_map(group_by_line=X)` → raises `ValueError` if all edges to X are continuous
- `contrast_populations({"edge": ...})` → raises `ValueError`

Use `group_by_property` or `aggregate` for grouping on continuous-edge patterns.

Delta values for continuous patterns are read from the geometry file (stored at write time with real edge counts). Hub scores and similarity tools always use the stored delta.

### Event dimensions

Event patterns can carry continuous dimensions via `event_dimensions` in `sphere.json`. Each dimension reads a numeric value from an entity column (e.g. `amount`) normalized by `edge_max` (auto-computed from p99 at build). Produces real-valued delta dimensions instead of binary 0/1. Check `get_sphere_info` → `patterns[].event_dimensions`.

**Impact:** `find_anomalies` can surface individual anomalous events by value; `explain_anomaly` shows which event dimension drove the anomaly score; `find_clusters` discovers value-based archetypes.

---

## Sampling

`sample_size` and `sample_pct` are available on: `aggregate`, `get_centroid_map`, `detect_data_quality_issues`, `line_geometry_stats`. Mutually exclusive. Sampling is applied **after** filters.

```python
aggregate("tx_pattern", "districts", sample_size=500)
aggregate("tx_pattern", "districts", sample_pct=0.01)
aggregate("tx_pattern", "districts", sample_size=500, seed=42)  # reproducible
```

Output includes `sampled: true`, `sample_size`, `total_eligible` when sampling is active.
