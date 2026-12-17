"""Module 5 Pillar 5 - 12-feature energy-accounting root-cause extractor.

Computes the canonical ``float32 (N, 12)`` feature vector used by the 8th
ONNX plugin (``ntl_root_cause_classifier``) and by the deterministic four-way
attribution guardrails:

0. ``consumption_ratio_vs_baseline``
1. ``step_drop_magnitude``
2. ``linear_drift_slope``
3. ``day_night_ratio_shift``
4. ``peer_group_zscore``
5. ``dt_zone_residual_pct``
6. ``zero_or_flat_read_fraction``
7. ``billing_metered_gap_ratio``
8. ``load_factor_drop``
9. ``voltage_current_correlation_drop``
10. ``phase_unbalance_proxy``
11. ``weekday_weekend_anomaly``
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np

from gridmind.modules.energy_loss.accounting import ZoneAssignment, build_zone_assignment
from gridmind.modules.energy_loss.config import (
    EnergyLossConfig,
    RootCauseClassifierConfig,
)
from gridmind.modules.energy_loss.feature_extractor import (
    FEATURE_NAMES,
    extract_account_features,
)
from gridmind.schemas import (
    NTL_ROOT_CAUSE_CLASSES,
    NTL_ROOT_CAUSE_FEATURE_NAMES,
    NtlRecommendedTeam,
    NtlRootCauseClass,
    TelemetryFrame,
)
from gridmind.simulation.opendss_engine import TopologyEdge

Array = np.ndarray[Any, Any]
_EPS = 1e-9
DEFAULT_FLAT_READ_FRACTION_THRESHOLD = 0.25
DEFAULT_COMMERCIAL_GAP_RATIO_THRESHOLD = 0.05

ROOT_CAUSE_ACTIONS: dict[NtlRootCauseClass, tuple[NtlRecommendedTeam, str]] = {
    NtlRootCauseClass.NORMAL: (
        NtlRecommendedTeam.NO_ACTION,
        "No action required.",
    ),
    NtlRootCauseClass.METER_DRIFT: (
        NtlRecommendedTeam.METERING_LAB,
        (
            "METERING_LAB: recalibrate meter and reconcile against a check meter; "
            "calibration drift is not electricity theft."
        ),
    ),
    NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY: (
        NtlRecommendedTeam.BILLING_AUDIT,
        (
            "BILLING_AUDIT: verify stale/unbilled reads, billing multiplier and "
            "collection records; no revenue-protection theft raid."
        ),
    ),
    NtlRootCauseClass.SUSPECTED_NTL_THEFT: (
        NtlRecommendedTeam.REVENUE_PROTECTION,
        (
            "REVENUE_PROTECTION: dispatch field audit for meter seals, CT/VT "
            "wiring and bypass path — AUDIT ONLY, auto_disconnect=False."
        ),
    ),
}


@dataclass(frozen=True)
class RootCauseFeatureSet:
    """Per-account 12-feature matrix plus zone/billing attribution metadata."""

    meter_ids: tuple[str, ...]
    bus_ids: dict[str, str]
    features: Array
    zone_of_meter: dict[str, str]
    zone_assignment: ZoneAssignment
    billed_kwh: dict[str, float]
    explicit_billing_gap_kwh: dict[str, float]
    has_explicit_billed: dict[str, bool]
    flat_read_fraction: dict[str, float]
    measured_kwh: dict[str, float]
    expected_kwh: dict[str, float]
    missing_kwh: dict[str, float]


def _time_masks(
    timestamps: Sequence[datetime], steps: int
) -> tuple[Array, Array, bool]:
    """Return (daytime_mask, weekday_mask, both_weekday_and_weekend_present)."""
    if len(timestamps) == steps and steps > 0:
        hours = np.asarray(
            [ts.hour + ts.minute / 60.0 + ts.second / 3600.0 for ts in timestamps],
            dtype=np.float64,
        )
        weekday = np.asarray([ts.weekday() >= 5 for ts in timestamps], dtype=bool)
    else:
        hours = (np.arange(steps) * 24.0 / max(steps, 1)) % 24.0
        weekday = np.zeros(steps, dtype=bool)
    daytime = (hours >= 6.0) & (hours < 18.0)
    if daytime.sum() == 0 or (~daytime).sum() == 0:
        half = max(1, steps // 2)
        daytime = np.zeros(steps, dtype=bool)
        daytime[:half] = True
    both_week_parts = bool(weekday.sum() >= 2 and (~weekday).sum() >= 2)
    return daytime, weekday, both_week_parts


def _peer_zscore(
    ratios: Array, zone_ids: Sequence[str]
) -> Array:
    """Leave-one-out peer-group z-score within same zone (feeder fallback)."""
    count = ratios.size
    if count == 0:
        return ratios.astype(np.float64)
    zscores = np.zeros(count, dtype=np.float64)
    total_sum = float(ratios.sum())
    total_sumsq = float((ratios**2).sum())
    global_median = float(np.median(ratios))
    groups: dict[str, list[int]] = defaultdict(list)
    for index, zone in enumerate(zone_ids):
        groups[zone].append(index)
    for indices in groups.values():
        if len(indices) >= 3:
            group_values = ratios[np.asarray(indices, dtype=np.int64)]
            group_sum = float(group_values.sum())
            group_sumsq = float((group_values**2).sum())
            group_median = float(np.median(group_values))
            for local, index in enumerate(indices):
                value = float(ratios[index])
                peers = len(indices) - 1
                mean_peer = (group_sum - value) / peers
                var_peer = max(
                    0.0,
                    (group_sumsq - value * value) / peers - mean_peer * mean_peer,
                )
                std_peer = float(np.sqrt(var_peer))
                median_peer = group_median
                if len(indices) <= 4:
                    others = np.delete(group_values, local)
                    if others.size > 0:
                        median_peer = float(np.median(others))
                zscores[index] = abs(value - median_peer) / max(std_peer, 0.004)
        else:
            for index in indices:
                value = float(ratios[index])
                if count <= 1:
                    zscores[index] = 0.0
                    continue
                peers = count - 1
                mean_peer = (total_sum - value) / peers
                var_peer = max(
                    0.0,
                    (total_sumsq - value * value) / peers - mean_peer * mean_peer,
                )
                std_peer = float(np.sqrt(var_peer))
                zscores[index] = abs(value - global_median) / max(std_peer, 0.004)
    return np.clip(zscores, 0.0, 25.0)


def compute_root_cause_features(
    energy_kwh: Array,
    expected_kwh: Array,
    base_kw: Array,
    peer_profile: Array,
    active_steps: Array,
    billed_kwh: Array,
    zone_ids: Sequence[str],
    timestamps_utc: Sequence[datetime],
    *,
    phase_unbalance_pct: Array | float = 0.0,
    zero_read_threshold_kwh: float = 0.005,
) -> Array:
    """Compute the canonical ``(M, 12)`` ``float32`` root-cause feature matrix."""
    del base_kw  # expected already carries the base-kW scaling
    del peer_profile
    energy = np.asarray(energy_kwh, dtype=np.float64)
    expected = np.asarray(expected_kwh, dtype=np.float64)
    billed = np.asarray(billed_kwh, dtype=np.float64)
    active = np.asarray(active_steps, dtype=bool)
    if energy.ndim != 2 or expected.shape != energy.shape:
        raise ValueError("energy_kwh and expected_kwh must be 2-D matrices of equal shape")
    if billed.shape != energy.shape:
        raise ValueError("billed_kwh must have the same shape as energy_kwh")
    accounts, steps = energy.shape
    if steps == 0:
        return np.zeros((accounts, len(NTL_ROOT_CAUSE_FEATURE_NAMES)), dtype=np.float32)
    if len(zone_ids) != accounts:
        raise ValueError(f"zone_ids must have {accounts} entries, got {len(zone_ids)}")

    expected_eps = 1e-6
    total_expected = expected.sum(axis=1)
    total_energy = energy.sum(axis=1)
    ratio_total = total_energy / np.maximum(total_expected, expected_eps)

    # feature 1 - step drop magnitude (quarter ratio drop + largest step drop)
    quarters = np.array_split(np.arange(steps), 4)
    q_ratios = np.stack(
        [
            energy[:, idx].sum(axis=1)
            / np.maximum(expected[:, idx].sum(axis=1), expected_eps)
            for idx in quarters
        ],
        axis=1,
    )
    if q_ratios.shape[1] >= 2:
        q_drop = np.maximum(0.0, q_ratios[:, 0] - q_ratios[:, 1:].min(axis=1))
    else:
        q_drop = np.zeros(accounts, dtype=np.float64)
    valid_steps = expected > expected_eps
    safe_expected = np.where(valid_steps, expected, 1.0)
    ratio_steps = np.where(valid_steps, energy / safe_expected, 1.0)
    if steps >= 2:
        consecutive = ratio_steps[:, :-1] - ratio_steps[:, 1:]
        consecutive[~valid_steps[:, 1:]] = 0.0
        max_consecutive = np.maximum(0.0, consecutive.max(axis=1))
    else:
        max_consecutive = np.zeros(accounts, dtype=np.float64)
    step_drop = np.clip(np.maximum(q_drop, max_consecutive), 0.0, 2.0)

    # feature 2 - linear drift slope (positive if consumption ratio declines)
    time_axis = np.linspace(0.0, 1.0, steps) if steps > 1 else np.zeros(1)
    if steps > 1:
        centered_t = time_axis - time_axis.mean()
        denom = float((centered_t**2).sum())
        centered_r = ratio_steps - ratio_steps.mean(axis=1, keepdims=True)
        slope = (centered_r * centered_t[None, :]).sum(axis=1) / max(denom, _EPS)
    else:
        slope = np.zeros(accounts, dtype=np.float64)
    linear_drift_slope = np.clip(-slope, -5.0, 5.0)

    # feature 3 - day/night ratio shift
    daytime, weekday_mask, both_week = _time_masks(timestamps_utc, steps)
    night_mask = ~daytime
    day_e = energy[:, daytime].sum(axis=1)
    day_x = expected[:, daytime].sum(axis=1)
    night_e = energy[:, night_mask].sum(axis=1)
    night_x = expected[:, night_mask].sum(axis=1)
    ratio_day = day_e / np.maximum(day_x, expected_eps)
    ratio_night = night_e / np.maximum(night_x, expected_eps)
    day_night_shift = np.clip(np.abs(ratio_day - ratio_night), 0.0, 2.0)

    # feature 4 - leave-one-out peer-group z-score
    peer_group_zscore = _peer_zscore(ratio_total, zone_ids)

    # feature 5 - DT/lateral zone unaccounted energy percentage
    zone_expected: dict[str, float] = defaultdict(float)
    zone_energy: dict[str, float] = defaultdict(float)
    for index, zone in enumerate(zone_ids):
        zone_expected[zone] += float(total_expected[index])
        zone_energy[zone] += float(total_energy[index])
    dt_zone_residual = np.zeros(accounts, dtype=np.float64)
    for index, zone in enumerate(zone_ids):
        expected_zone = max(0.0, zone_expected[zone])
        deficit = max(0.0, expected_zone - zone_energy[zone])
        dt_zone_residual[index] = (
            100.0 * deficit / max(expected_zone, expected_eps)
        )
    dt_zone_residual = np.clip(dt_zone_residual, 0.0, 100.0)

    # feature 6 - zero or flat read fraction
    active_mask = active if bool(active.any()) else np.ones(steps, dtype=bool)
    active_count = max(1, int(active_mask.sum()))
    zero_mask = (energy < zero_read_threshold_kwh) & active_mask[None, :]
    flat_count = np.zeros(accounts, dtype=np.float64)
    if steps >= 2:
        prev = energy[:, :-1]
        curr = energy[:, 1:]
        tolerance = 1e-6 * np.maximum(1.0, np.abs(prev))
        flat = np.abs(curr - prev) <= tolerance
        flat &= active_mask[1:][None, :]
        flat_count = flat.sum(axis=1).astype(np.float64)
    zero_count = zero_mask.sum(axis=1).astype(np.float64)
    zero_or_flat = np.clip((zero_count + flat_count) / float(active_count), 0.0, 1.0)

    # feature 7 - billing-metered gap ratio
    total_billed = billed.sum(axis=1)
    billing_gap = np.maximum(
        0.0, (total_energy - total_billed) / np.maximum(total_energy, 1e-3)
    )
    billing_gap = np.clip(billing_gap, 0.0, 1.0)

    # feature 8 - load-factor drop (mean/peak)
    account_lf = energy.mean(axis=1) / np.maximum(energy.max(axis=1), expected_eps)
    expected_lf = expected.mean(axis=1) / np.maximum(
        expected.max(axis=1), expected_eps
    )
    load_factor_drop = np.clip(expected_lf - account_lf, -1.0, 1.0)

    # feature 9 - waveform decoupling proxy (metered vs expected local profile)
    centered_e = energy - energy.mean(axis=1, keepdims=True)
    centered_x = expected - expected.mean(axis=1, keepdims=True)
    numerator = (centered_e * centered_x).sum(axis=1)
    denominator = np.sqrt(
        (centered_e**2).sum(axis=1) * (centered_x**2).sum(axis=1)
    )
    correlation = np.where(
        denominator > _EPS, numerator / np.maximum(denominator, _EPS), 1.0
    )
    correlation = np.clip(correlation, -1.0, 1.0)
    correlation_drop = np.clip(1.0 - correlation, 0.0, 2.0)

    # feature 10 - phase unbalance proxy
    if np.isscalar(phase_unbalance_pct):
        phase_proxy = np.full(accounts, float(phase_unbalance_pct), dtype=np.float64)
    else:
        phase_array = np.asarray(phase_unbalance_pct, dtype=np.float64).reshape(-1)
        if phase_array.size == accounts:
            phase_proxy = phase_array
        elif phase_array.size > 0:
            phase_proxy = np.full(
                accounts, float(phase_array.mean()), dtype=np.float64
            )
        else:
            phase_proxy = np.zeros(accounts, dtype=np.float64)
    phase_proxy = np.clip(phase_proxy, 0.0, 100.0)

    # feature 11 - weekday/weekend shift (or first/second half fallback)
    if both_week:
        weekday_ratio = energy[:, weekday_mask].sum(axis=1) / np.maximum(
            expected[:, weekday_mask].sum(axis=1), expected_eps
        )
        weekend_ratio = energy[:, ~weekday_mask].sum(axis=1) / np.maximum(
            expected[:, ~weekday_mask].sum(axis=1), expected_eps
        )
        weekday_weekend = np.abs(weekday_ratio - weekend_ratio)
    else:
        half = max(1, steps // 2)
        first_ratio = energy[:, :half].sum(axis=1) / np.maximum(
            expected[:, :half].sum(axis=1), expected_eps
        )
        second_ratio = energy[:, half:].sum(axis=1) / np.maximum(
            expected[:, half:].sum(axis=1), expected_eps
        )
        weekday_weekend = np.abs(first_ratio - second_ratio)
    weekday_weekend = np.clip(weekday_weekend, 0.0, 2.0)

    matrix = np.column_stack(
        [
            ratio_total,
            step_drop,
            linear_drift_slope,
            day_night_shift,
            peer_group_zscore,
            dt_zone_residual,
            zero_or_flat,
            billing_gap,
            load_factor_drop,
            correlation_drop,
            phase_proxy,
            weekday_weekend,
        ]
    )
    return np.nan_to_num(np.asarray(matrix, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)


def _phase_unbalance_by_meter(
    frames: Sequence[TelemetryFrame], meter_ids: Sequence[str], bus_ids: Mapping[str, str]
) -> Array:
    """Estimate local phase-unbalance proxy from bus measurements or transformers."""
    per_bus: dict[str, list[float]] = defaultdict(list)
    transformer_values: list[float] = []
    for frame in frames:
        for bus_id, measurement in frame.bus_measurements.items():
            if not measurement.observed:
                continue
            values = list(measurement.phase_voltages_pu.values())
            if len(values) < 2:
                continue
            mean_v = float(sum(values) / len(values))
            if mean_v <= _EPS:
                continue
            spread = (max(values) - min(values)) / mean_v * 100.0
            per_bus[bus_id.strip().lower()].append(float(spread))
        for reading in frame.transformers.values():
            transformer_values.append(float(reading.phase_unbalance_pct))
    fallback = (
        float(sum(transformer_values) / len(transformer_values))
        if transformer_values
        else 0.0
    )
    output = np.zeros(len(meter_ids), dtype=np.float64)
    for index, meter_id in enumerate(meter_ids):
        bus = bus_ids.get(meter_id, "").strip().lower()
        samples = per_bus.get(bus)
        output[index] = (
            float(sum(samples) / len(samples))
            if samples
            else fallback
        )
    return output


def extract_root_cause_features(
    frames: Sequence[TelemetryFrame],
    config: EnergyLossConfig,
    *,
    account_base_kw: Mapping[str, float] | None = None,
    topology_edges: Sequence[TopologyEdge] | None = None,
    source_bus: str | None = None,
) -> RootCauseFeatureSet:
    """Extract the 12-feature root-cause matrix from telemetry frames."""
    if not frames:
        raise ValueError("cannot extract root-cause features from an empty window")
    feature_set = extract_account_features(
        frames, config.feature_extraction, account_base_kw=account_base_kw
    )
    meter_ids = feature_set.meter_ids
    accounts = len(meter_ids)
    steps = len(frames)
    row_of = {meter_id: row for row, meter_id in enumerate(meter_ids)}

    energy = np.zeros((accounts, steps), dtype=np.float64)
    billed = np.zeros((accounts, steps), dtype=np.float64)
    explicit_gap = np.zeros(accounts, dtype=np.float64)
    has_explicit = np.zeros(accounts, dtype=bool)
    active = np.zeros(steps, dtype=bool)
    for t, frame in enumerate(frames):
        step_vals: list[float] = []
        for meter_id, reading in frame.smart_meters.items():
            if not reading.observed:
                continue
            row = row_of.get(meter_id)
            if row is None:
                continue
            value = float(reading.interval_kwh)
            energy[row, t] = value
            step_vals.append(value)
            if reading.billed_interval_kwh is not None:
                billed_value = float(reading.billed_interval_kwh)
                has_explicit[row] = True
                explicit_gap[row] += max(0.0, value - billed_value)
            else:
                billed_value = value
            billed[row, t] = billed_value
        if step_vals:
            threshold = config.feature_extraction.zero_read_threshold_kwh
            active[t] = float(np.median(step_vals)) > threshold

    base_kw = np.asarray(
        [feature_set.base_kw.get(meter_id, 1.0) for meter_id in meter_ids],
        dtype=np.float64,
    )
    peer_profile = np.asarray(feature_set.peer_profile, dtype=np.float64)
    expected = base_kw[:, None] * peer_profile[None, :]
    zone_assignment = build_zone_assignment(
        topology_edges, source_bus, feature_set.bus_ids
    )
    zone_ids = [
        zone_assignment.zone_of_meter.get(meter_id, "lateral-unknown")
        for meter_id in meter_ids
    ]
    phase_proxy = _phase_unbalance_by_meter(
        frames, meter_ids, feature_set.bus_ids
    )
    features = compute_root_cause_features(
        energy,
        expected,
        base_kw,
        peer_profile,
        active,
        billed,
        zone_ids,
        [frame.timestamp_utc for frame in frames],
        phase_unbalance_pct=phase_proxy,
        zero_read_threshold_kwh=config.feature_extraction.zero_read_threshold_kwh,
    )
    flat_fraction = {
        meter_id: float(features[row, 6])
        for row, meter_id in enumerate(meter_ids)
    }
    return RootCauseFeatureSet(
        meter_ids=meter_ids,
        bus_ids=dict(feature_set.bus_ids),
        features=features,
        zone_of_meter={
            meter_id: zone_ids[row] for row, meter_id in enumerate(meter_ids)
        },
        zone_assignment=zone_assignment,
        billed_kwh={
            meter_id: float(billed[row].sum())
            for row, meter_id in enumerate(meter_ids)
        },
        explicit_billing_gap_kwh={
            meter_id: float(explicit_gap[row])
            for row, meter_id in enumerate(meter_ids)
        },
        has_explicit_billed={
            meter_id: bool(has_explicit[row])
            for row, meter_id in enumerate(meter_ids)
        },
        flat_read_fraction=flat_fraction,
        measured_kwh=dict(feature_set.measured_kwh),
        expected_kwh=dict(feature_set.expected_kwh),
        missing_kwh=dict(feature_set.missing_kwh),
    )


def decide_root_cause(
    feature_row: Sequence[float],
    *,
    ranker_probability: float,
    classifier_probabilities: Mapping[str, float] | None,
    classifier_config: RootCauseClassifierConfig | None = None,
) -> NtlRootCauseClass:
    """Apply deterministic energy-accounting guardrails over raw probabilities."""
    config = (
        classifier_config
        if classifier_config is not None
        else RootCauseClassifierConfig()
    )
    values = [float(value) for value in feature_row]
    if len(values) != len(NTL_ROOT_CAUSE_FEATURE_NAMES):
        raise ValueError(
            f"root-cause feature vector must have {len(NTL_ROOT_CAUSE_FEATURE_NAMES)} values"
        )
    ratio = values[0]
    step_drop = values[1]
    day_night = values[3]
    peer_z = values[4]
    zone_residual = values[5]
    flat_fraction = values[6]
    billing_gap = values[7]
    raw_class: NtlRootCauseClass | None = None
    if classifier_probabilities:
        best_name = max(classifier_probabilities, key=lambda name: classifier_probabilities[name])
        for candidate in NtlRootCauseClass:
            if candidate.value == best_name:
                raw_class = candidate
                break

    # 1) Commercial / billing & stale-read separation
    commercial_probability = (
        float(
            (classifier_probabilities or {}).get(
                NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY.value, 0.0
            )
        )
        if classifier_probabilities
        else 0.0
    )
    if billing_gap >= config.commercial_gap_ratio_threshold:
        return NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY
    if flat_fraction >= config.flat_read_fraction_threshold and (
        ratio <= 0.92
        or billing_gap >= config.commercial_gap_ratio_threshold
        or commercial_probability >= 0.50
        or raw_class is NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY
    ):
        return NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY
    if (
        raw_class is NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY
        and commercial_probability >= 0.50
        and (billing_gap >= 0.02 or flat_fraction >= 0.05 or ratio <= 0.95)
    ):
        return NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY

    # 2) Meter calibration drift: small smooth/constant-ratio shortfall
    deficit = 1.0 - ratio
    drift_range = (
        0.008 <= deficit <= 0.10
        and step_drop <= 0.08
        and flat_fraction < config.flat_read_fraction_threshold
        and billing_gap < config.commercial_gap_ratio_threshold
    )
    if drift_range and (
        raw_class in (NtlRootCauseClass.METER_DRIFT, None)
        or (classifier_probabilities or {}).get(
            NtlRootCauseClass.METER_DRIFT.value, 0.0
        )
        >= 0.35
    ):
        return NtlRootCauseClass.METER_DRIFT

    # 3) Suspected NTL theft: abrupt / sustained deficit corroborated by peers
    theft_probability = (
        float(classifier_probabilities.get(NtlRootCauseClass.SUSPECTED_NTL_THEFT.value, 0.0))
        if classifier_probabilities
        else 0.0
    )
    if ranker_probability >= config.theft_probability_threshold:
        return NtlRootCauseClass.SUSPECTED_NTL_THEFT
    if raw_class is NtlRootCauseClass.SUSPECTED_NTL_THEFT and (
        ratio <= 0.90
        or step_drop >= 0.12
        or day_night >= 0.08
        or peer_z >= 2.5
        or zone_residual >= 5.0
        or theft_probability >= 0.45
    ):
        return NtlRootCauseClass.SUSPECTED_NTL_THEFT
    if deficit >= 0.12 and step_drop >= 0.10:
        return NtlRootCauseClass.SUSPECTED_NTL_THEFT
    if deficit >= 0.12 and (peer_z >= 2.5 or zone_residual >= 5.0):
        return NtlRootCauseClass.SUSPECTED_NTL_THEFT

    # 4) Keep learned meter drift when clearly corroborated
    if (
        raw_class is NtlRootCauseClass.METER_DRIFT
        and 0.008 <= deficit <= 0.10
        and step_drop <= 0.10
    ):
        return NtlRootCauseClass.METER_DRIFT
    return NtlRootCauseClass.NORMAL


def fallback_probabilities(root_cause: NtlRootCauseClass) -> dict[str, float]:
    """Deterministic one-hot probability fallback (used before plugin fusion)."""
    return {
        class_name: (1.0 if class_name == root_cause.value else 0.0)
        for class_name in NTL_ROOT_CAUSE_CLASSES
    }


__all__ = [
    "DEFAULT_COMMERCIAL_GAP_RATIO_THRESHOLD",
    "DEFAULT_FLAT_READ_FRACTION_THRESHOLD",
    "FEATURE_NAMES",
    "ROOT_CAUSE_ACTIONS",
    "RootCauseFeatureSet",
    "compute_root_cause_features",
    "decide_root_cause",
    "extract_root_cause_features",
    "fallback_probabilities",
]
