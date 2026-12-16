"""Module 5B - scale-invariant consumer load-profile feature extractor.

Every smart-meter account is described by 8 dimensionless features derived from
its metered energy relative to a peer-calibrated expected energy::

    expected[j, t] = base_kw[j] * peer_profile[t]
    peer_profile[t] = median_j( energy[j, t] / base_kw[j] )

``base_kw[j]`` is the customer's registered nominal load when available
(``account_base_kw``); otherwise it falls back to the account's early-window
baseline median.  Using the peer median multiplier curve makes every healthy
account sit tightly around ``expected_ratio ~ 1.0`` regardless of load size,
while constant bypass shows up as a steady shortfall, sudden bypass as a
``max_step_drop``, intermittent tampering as a high ``ratio_std`` / low
``min_window_ratio`` and isolated zero-read glitches as ``zero_read_fraction``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from gridmind.modules.energy_loss.config import FeatureExtractionConfig
from gridmind.schemas import TelemetryFrame

Array = np.ndarray

FEATURE_NAMES: tuple[str, ...] = (
    "expected_ratio",
    "min_window_ratio",
    "max_step_drop",
    "under_report_fraction",
    "zero_read_fraction",
    "feeder_corr",
    "ratio_std",
    "deficit_kwh_norm",
)
FEATURE_COUNT = len(FEATURE_NAMES)
_EPS = 1e-9


@dataclass(frozen=True)
class AccountFeatureSet:
    """Per-account features and energy accounting for one window."""

    meter_ids: tuple[str, ...]
    bus_ids: dict[str, str]
    features: Array
    measured_kwh: dict[str, float]
    expected_kwh: dict[str, float]
    missing_kwh: dict[str, float]
    base_kw: dict[str, float]
    peer_profile: Array
    active_steps: int
    registry_base_count: int


def compute_account_features(
    energy_kwh: Array,
    expected_kwh: Array,
    account_base_kw: Array,
    peer_profile: Array,
    active_steps: Array,
    config: FeatureExtractionConfig,
) -> Array:
    """Compute the ``(M, 8)`` ``float32`` feature matrix from energy matrices."""
    energy = np.asarray(energy_kwh, dtype=np.float64)
    expected = np.asarray(expected_kwh, dtype=np.float64)
    base = np.maximum(np.asarray(account_base_kw, dtype=np.float64), _EPS)
    profile = np.asarray(peer_profile, dtype=np.float64)
    active = np.asarray(active_steps, dtype=bool)
    if energy.ndim != 2 or expected.shape != energy.shape:
        raise ValueError("energy_kwh and expected_kwh must be 2-D matrices of equal shape")
    accounts, steps = energy.shape
    eps = config.min_expected_kwh

    total_e = energy.sum(axis=1)
    total_expected = expected.sum(axis=1)
    expected_ratio = total_e / np.maximum(total_expected, eps)

    # feature 2 - minimum rolling-window energy ratio
    window = min(config.rolling_window, steps)
    if window >= 1 and steps >= window:
        prefix_e = np.concatenate([np.zeros((accounts, 1)), np.cumsum(energy, axis=1)], axis=1)
        prefix_x = np.concatenate(
            [np.zeros((accounts, 1)), np.cumsum(expected, axis=1)], axis=1
        )
        win_e = prefix_e[:, window:] - prefix_e[:, :-window]
        win_x = prefix_x[:, window:] - prefix_x[:, :-window]
        min_window_ratio = np.min(win_e / np.maximum(win_x, eps), axis=1)
    else:
        min_window_ratio = expected_ratio.copy()

    # feature 3 - largest drop between first quarter and the worst later quarter
    quarters = np.array_split(np.arange(steps), 4)
    if len(quarters) >= 2:
        q_ratios = np.stack(
            [
                energy[:, idx].sum(axis=1) / np.maximum(expected[:, idx].sum(axis=1), eps)
                for idx in quarters
            ],
            axis=1,
        )
        max_step_drop = np.maximum(0.0, q_ratios[:, 0] - q_ratios[:, 1:].min(axis=1))
    else:
        max_step_drop = np.zeros(accounts)

    # feature 4 / 7 - step-level ratios
    valid = expected > eps
    safe_expected = np.where(valid, expected, 1.0)
    step_ratio = np.where(valid, energy / safe_expected, 1.0)
    valid_count = np.maximum(valid.sum(axis=1), 1)
    under_report_fraction = (
        (step_ratio < config.under_report_ratio) & valid
    ).sum(axis=1) / valid_count

    ratio_mean = (np.where(valid, step_ratio, 0.0)).sum(axis=1) / valid_count
    ratio_var = (
        np.where(valid, (step_ratio - ratio_mean[:, None]) ** 2, 0.0)
    ).sum(axis=1) / valid_count
    ratio_std = np.sqrt(np.maximum(ratio_var, 0.0))

    # feature 5 - near-zero reads while the feeder peer load is active
    active_count = int(active.sum())
    if active_count > 0:
        zero_reads = (energy[:, active] < config.zero_read_threshold_kwh).sum(axis=1)
        zero_read_fraction = zero_reads / float(active_count)
    else:
        zero_read_fraction = np.zeros(accounts)

    # feature 6 - correlation of the account's normalized profile with the peer curve
    normalized = energy / base[:, None]
    centered_x = normalized - normalized.mean(axis=1, keepdims=True)
    centered_y = profile - profile.mean()
    numerator = (centered_x * centered_y[None, :]).sum(axis=1)
    denominator = np.sqrt(
        (centered_x**2).sum(axis=1) * float((centered_y**2).sum())
    )
    feeder_corr = np.where(denominator > _EPS, numerator / np.maximum(denominator, _EPS), 0.0)
    feeder_corr = np.clip(feeder_corr, -1.0, 1.0)

    # feature 8 - normalized energy deficit
    deficit_kwh_norm = np.maximum(0.0, total_expected - total_e) / np.maximum(
        total_expected, eps
    )

    matrix = np.column_stack(
        [
            expected_ratio,
            min_window_ratio,
            max_step_drop,
            under_report_fraction,
            zero_read_fraction,
            feeder_corr,
            ratio_std,
            deficit_kwh_norm,
        ]
    )
    return np.asarray(matrix, dtype=np.float32)


def extract_account_features(
    frames: Sequence[TelemetryFrame],
    config: FeatureExtractionConfig,
    *,
    account_base_kw: Mapping[str, float] | None = None,
) -> AccountFeatureSet:
    """Extract per-account features from a window of telemetry frames."""
    if not frames:
        raise ValueError("cannot extract features from an empty telemetry window")
    steps = len(frames)

    meter_set: set[str] = set()
    bus_ids: dict[str, str] = {}
    for frame in frames:
        for meter_id, reading in frame.smart_meters.items():
            meter_set.add(meter_id)
            if reading.observed:
                bus_ids[meter_id] = reading.bus_id
    meter_ids = tuple(sorted(meter_set))
    accounts = len(meter_ids)
    index = {meter_id: row for row, meter_id in enumerate(meter_ids)}

    energy = np.zeros((accounts, steps), dtype=np.float64)
    present = np.zeros((accounts, steps), dtype=bool)
    for t, frame in enumerate(frames):
        for meter_id, reading in frame.smart_meters.items():
            if not reading.observed:
                continue
            row = index[meter_id]
            energy[row, t] = float(reading.interval_kwh)
            present[row, t] = True

    registry = {key: float(value) for key, value in (account_base_kw or {}).items()}
    base_kw = np.zeros(accounts, dtype=np.float64)
    registry_count = 0
    prefix = min(config.baseline_prefix_steps, steps)
    for row, meter_id in enumerate(meter_ids):
        registered = registry.get(meter_id)
        if registered is not None and registered > 0.0:
            base_kw[row] = registered
            registry_count += 1
            continue
        early = energy[row, :prefix][present[row, :prefix]]
        pool = early if early.size > 0 else energy[row][present[row]]
        base_kw[row] = float(np.median(pool)) if pool.size > 0 else 1.0
    base_kw = np.maximum(base_kw, 1e-6)

    safe_base = np.maximum(base_kw, _EPS)
    scaled = np.where(present, energy / safe_base[:, None], 0.0)
    peer_profile = np.zeros(steps, dtype=np.float64)
    for t in range(steps):
        column_mask = present[:, t]
        count = int(column_mask.sum())
        # Steps with fewer than peer_min_group_size accounts carry no reliable
        # peer curve: they stay 0 so expected energy is 0 and step ratios skip them.
        if count >= config.peer_min_group_size:
            peer_profile[t] = float(np.median(scaled[column_mask, t]))

    expected = base_kw[:, None] * peer_profile[None, :]
    active_steps = np.zeros(steps, dtype=bool)
    for t in range(steps):
        column_mask = present[:, t]
        if column_mask.any():
            active_steps[t] = (
                float(np.median(energy[column_mask, t])) > config.zero_read_threshold_kwh
            )

    features = compute_account_features(
        energy, expected, base_kw, peer_profile, active_steps, config
    )
    measured = energy.sum(axis=1)
    expected_total = expected.sum(axis=1)
    missing = np.maximum(0.0, expected_total - measured)

    return AccountFeatureSet(
        meter_ids=meter_ids,
        bus_ids={meter_id: bus_ids.get(meter_id, "") for meter_id in meter_ids},
        features=features,
        measured_kwh={meter_id: float(measured[row]) for row, meter_id in enumerate(meter_ids)},
        expected_kwh={
            meter_id: float(expected_total[row]) for row, meter_id in enumerate(meter_ids)
        },
        missing_kwh={meter_id: float(missing[row]) for row, meter_id in enumerate(meter_ids)},
        base_kw={meter_id: float(base_kw[row]) for row, meter_id in enumerate(meter_ids)},
        peer_profile=peer_profile,
        active_steps=int(active_steps.sum()),
        registry_base_count=registry_count,
    )
