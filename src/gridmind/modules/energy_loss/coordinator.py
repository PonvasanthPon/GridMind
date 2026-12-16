"""Module 5 coordinator - energy balance + ONNX ranking -> ``NtlAuditEvent``.

:class:`NtlCoordinator` turns telemetry frames into operator-facing NTL audit
events:

1. :class:`EnergyBalanceReconciler` closes the feeder energy balance
   (``E_sup - E_metered - E_tech``) from live OpenDSS technical-loss telemetry;
2. :func:`extract_account_features` builds the 8 scale-invariant account
   features using registered base kW (or early-baseline fallback) and the
   peer-median multiplier curve;
3. :class:`NtlRanker` scores every account through the SHA-256 verified ONNX
   plug-in (``OnnxPluginHost``);
4. the theft probability is combined with physical drift / glitch rules to
   classify each account as ``SUSPECTED_NTL``, ``METER_DRIFT``,
   ``TECHNICAL_LOSS_VARIANCE`` or ``NORMAL``; records are ranked by descending
   theft confidence then estimated missing kWh.

SAFETY INVARIANT: the emitted :class:`NtlAuditEvent` never carries
``auto_disconnect=True`` - the contract's ``Literal[False]`` field forbids it.
"""

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.energy_loss.config import (
    ClassificationConfig,
    EnergyLossConfig,
    RankerConfig,
)
from gridmind.modules.energy_loss.energy_balance import (
    EnergyBalanceReconciler,
    EnergyBalanceSummary,
)
from gridmind.modules.energy_loss.feature_extractor import (
    AccountFeatureSet,
    extract_account_features,
)
from gridmind.modules.energy_loss.ntl_ranker import NtlRanker
from gridmind.schemas import (
    LossClassification,
    NtlAuditEvent,
    SuspiciousAccountRecord,
    TelemetryFrame,
)

_AUDIT_ACTIONS: dict[LossClassification, str] = {
    LossClassification.SUSPECTED_NTL: (
        "Dispatch revenue-protection field audit: inspect meter seals, CT/VT wiring "
        "and bypass path"
    ),
    LossClassification.METER_DRIFT: (
        "Recalibrate meter and reconcile against a check meter; review billing adjustment"
    ),
    LossClassification.TECHNICAL_LOSS_VARIANCE: (
        "Inspect telemetry link and CT secondary for intermittent dropouts; no theft action"
    ),
}


@dataclass(frozen=True)
class NtlStepDiagnostics:
    """Diagnostics of the most recent audit."""

    balance: EnergyBalanceSummary
    ranker_latency_ms: float
    flagged_accounts: int
    suspected_ntl_accounts: int
    meter_drift_accounts: int
    technical_variance_accounts: int
    registry_base_count: int


class NtlCoordinator:
    """Energy-balance reconciliation + ONNX NTL ranking facade."""

    def __init__(
        self,
        config: EnergyLossConfig,
        plugin_host: OnnxPluginHost,
        *,
        account_base_kw: Mapping[str, float] | None = None,
        project_root: Path | None = None,
    ) -> None:
        self._config = config
        self._reconciler = EnergyBalanceReconciler(config)
        self._ranker = NtlRanker(config, plugin_host, project_root=project_root)
        self._account_base_kw: dict[str, float] = {
            str(key): float(value) for key, value in (account_base_kw or {}).items()
        }
        self._buffer: deque[TelemetryFrame] = deque(maxlen=config.window_steps)
        self._since_emit = 0
        self._last_balance: EnergyBalanceSummary | None = None
        self._last_features: AccountFeatureSet | None = None
        self._last_diagnostics: NtlStepDiagnostics | None = None
        self._last_scores: dict[str, float] = {}

    # ------------------------------ properties ----------------------------- #
    @property
    def config(self) -> EnergyLossConfig:
        return self._config

    @property
    def reconciler(self) -> EnergyBalanceReconciler:
        return self._reconciler

    @property
    def ranker(self) -> NtlRanker:
        return self._ranker

    @property
    def last_balance(self) -> EnergyBalanceSummary | None:
        return self._last_balance

    @property
    def last_features(self) -> AccountFeatureSet | None:
        return self._last_features

    @property
    def last_diagnostics(self) -> NtlStepDiagnostics | None:
        return self._last_diagnostics

    @property
    def last_scores(self) -> dict[str, float]:
        """Theft probability keyed by meter id from the most recent audit."""
        return dict(self._last_scores)

    # ------------------------------ classification ------------------------- #
    @staticmethod
    def _classify(
        probability: float,
        expected_ratio: float,
        min_window_ratio: float,
        max_step_drop: float,
        zero_read_fraction: float,
        ratio_std: float,
        ranker: RankerConfig,
        rules: ClassificationConfig,
    ) -> LossClassification:
        if probability >= ranker.theft_probability_threshold:
            return LossClassification.SUSPECTED_NTL
        # physical safety net: persistent large deficit is NTL-suspect regardless
        hard_cut = 1.0 - rules.hard_deficit_ratio
        if expected_ratio <= hard_cut and min_window_ratio <= hard_cut:
            return LossClassification.SUSPECTED_NTL
        deficit = 1.0 - expected_ratio
        steady_drift = (
            rules.drift_min_deficit_ratio <= deficit <= rules.drift_max_deficit_ratio
            and max_step_drop <= ranker.drift_slope_max_drop_ratio
            and zero_read_fraction < rules.glitch_zero_read_fraction
        )
        if steady_drift:
            return LossClassification.METER_DRIFT
        if zero_read_fraction >= rules.glitch_zero_read_fraction or (
            ratio_std >= rules.glitch_ratio_std and min_window_ratio < 0.90
        ):
            return LossClassification.TECHNICAL_LOSS_VARIANCE
        return LossClassification.NORMAL

    # --------------------------------- audit ------------------------------- #
    def audit(self, frames: Sequence[TelemetryFrame]) -> NtlAuditEvent:
        """Reconcile one window and emit the ranked ``NtlAuditEvent``."""
        balance = self._reconciler.reconcile(frames)
        feature_set = extract_account_features(
            frames,
            self._config.feature_extraction,
            account_base_kw=self._account_base_kw,
        )
        scores = self._ranker.score(feature_set.features)

        ranker = self._config.ranker
        rules = self._config.classification
        records: list[SuspiciousAccountRecord] = []
        counts = {
            LossClassification.SUSPECTED_NTL: 0,
            LossClassification.METER_DRIFT: 0,
            LossClassification.TECHNICAL_LOSS_VARIANCE: 0,
        }
        self._last_scores = {}

        for row, meter_id in enumerate(feature_set.meter_ids):
            (
                expected_ratio,
                min_window_ratio,
                max_step_drop,
                _under_report_fraction,
                zero_read_fraction,
                _feeder_corr,
                ratio_std,
                _deficit_norm,
            ) = (float(value) for value in feature_set.features[row])
            probability = float(scores.theft_probability[row])
            self._last_scores[meter_id] = probability
            classification = self._classify(
                probability,
                expected_ratio,
                min_window_ratio,
                max_step_drop,
                zero_read_fraction,
                ratio_std,
                ranker,
                rules,
            )
            if classification is LossClassification.NORMAL:
                continue
            counts[classification] += 1
            records.append(
                SuspiciousAccountRecord(
                    meter_id=meter_id,
                    bus_id=feature_set.bus_ids.get(meter_id, ""),
                    anomaly_score=min(1.0, max(0.0, probability)),
                    classification=classification,
                    estimated_missing_kwh=max(0.0, feature_set.missing_kwh[meter_id]),
                    recommended_audit_action=(
                        f"Meter {meter_id}: {_AUDIT_ACTIONS[classification]}"
                    ),
                )
            )

        records.sort(
            key=lambda item: (-item.anomaly_score, -item.estimated_missing_kwh, item.meter_id)
        )
        reported = records[: ranker.max_reported_accounts]

        event = NtlAuditEvent(
            window_start_utc=balance.window_start,
            window_end_utc=balance.window_end,
            feeder_id=frames[0].feeder_id,
            energy_supplied_kwh=balance.energy_supplied_kwh,
            energy_metered_kwh=balance.energy_metered_kwh,
            technical_loss_kwh=balance.technical_loss_kwh,
            unexplained_residual_kwh=balance.unexplained_residual_kwh,
            unexplained_loss_pct=balance.ntl_ratio_pct,
            suspicious_accounts=reported,
        )

        self._last_balance = balance
        self._last_features = feature_set
        self._last_diagnostics = NtlStepDiagnostics(
            balance=balance,
            ranker_latency_ms=scores.inference_latency_ms,
            flagged_accounts=len(reported),
            suspected_ntl_accounts=counts[LossClassification.SUSPECTED_NTL],
            meter_drift_accounts=counts[LossClassification.METER_DRIFT],
            technical_variance_accounts=counts[LossClassification.TECHNICAL_LOSS_VARIANCE],
            registry_base_count=feature_set.registry_base_count,
        )
        return event

    def ingest(self, frame: TelemetryFrame) -> NtlAuditEvent | None:
        """Streaming API: buffer frames and emit a tumbling-window audit."""
        self._buffer.append(frame)
        self._since_emit += 1
        if (
            self._since_emit < self._config.window_steps
            or len(self._buffer) < self._config.min_window_steps
        ):
            return None
        self._since_emit = 0
        return self.audit(list(self._buffer))
