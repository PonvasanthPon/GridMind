"""Module 5 coordinator - hierarchical energy accounting + 4-way attribution.

:class:`NtlCoordinator` turns telemetry frames into operator-facing NTL audit
events:

1. :class:`EnergyBalanceReconciler` closes the feeder energy balance
   (``E_sup - E_metered - E_tech``) from live OpenDSS technical-loss telemetry;
2. :func:`extract_account_features` builds the 8 scale-invariant legacy
   account features and :func:`extract_root_cause_features` builds the 12
   Pillar-5 energy-accounting root-cause features;
3. :class:`NtlRanker` scores every account through the SHA-256 verified ONNX
   ``ntl_ranker`` plug-in;
4. the four-way root-cause attribution separates ``NORMAL``,
   ``METER_DRIFT`` (Metering Lab), ``COMMERCIAL_BILLING_DISCREPANCY`` (Billing
   Audit) and ``SUSPECTED_NTL_THEFT`` (Revenue Protection, audit-only);
5. feeder and DT/lateral-zone energy-accounting waterfalls expose technical
   losses, commercial gaps, attributed drift/theft, AT&C vs. NTL KPIs and
   revenue at risk.

SAFETY INVARIANT: the emitted :class:`NtlAuditEvent` never carries
``auto_disconnect=True`` - the contract's ``Literal[False]`` field forbids it.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.energy_loss.accounting import (
    AccountAccountingResolution,
    DerAccountingRollup,
    build_energy_accounting,
)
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
from gridmind.modules.energy_loss.root_cause import (
    ROOT_CAUSE_ACTIONS,
    RootCauseFeatureSet,
    decide_root_cause,
    extract_root_cause_features,
)
from gridmind.modules.energy_loss.root_cause_classifier import (
    NtlRootCauseClassifier,
)
from gridmind.schemas import (
    NTL_ROOT_CAUSE_FEATURE_NAMES,
    DerAccountingSync,
    DtZoneEnergyBalance,
    EnergyAccountingWaterfall,
    LossClassification,
    NtlAuditEvent,
    NtlInvestigationCandidate,
    NtlRecommendedTeam,
    NtlRootCauseClass,
    SuspiciousAccountRecord,
    TelemetryFrame,
)
from gridmind.simulation.opendss_engine import TopologyEdge

_LEGACY_AUDIT_ACTIONS: dict[LossClassification, str] = {
    LossClassification.SUSPECTED_NTL: (
        "Dispatch revenue-protection field audit: inspect meter seals, CT/VT wiring "
        "and bypass path (audit only, auto_disconnect=False)"
    ),
    LossClassification.METER_DRIFT: (
        "Recalibrate meter and reconcile against a check meter; review billing adjustment"
    ),
    LossClassification.TECHNICAL_LOSS_VARIANCE: (
        "Inspect telemetry link and CT secondary for intermittent dropouts; no theft action"
    ),
    LossClassification.COMMERCIAL_BILLING_DISCREPANCY: (
        "Billing audit: verify stale/unbilled reads and billing multiplier; "
        "no revenue-protection raid"
    ),
}


@dataclass(frozen=True)
class _PendingCandidate:
    record_index: int
    meter_id: str
    bus_id: str
    zone_id: str
    root_cause: NtlRootCauseClass
    team: NtlRecommendedTeam
    action: str
    attributed_kwh: float
    commercial_gap_kwh: float
    revenue: float
    probability: float
    probabilities: dict[str, float]
    missing_kwh: float
    root_features: tuple[float, ...]
    legacy_classification: LossClassification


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
    commercial_billing_accounts: int = 0
    investigation_candidates: int = 0
    attributed_suspected_ntl_kwh: float = 0.0
    commercial_billing_gap_kwh: float = 0.0
    root_cause_classifier_latency_ms: float = 0.0
    bad_data_guarded_accounts: int = 0
    der_accounting_sync_applied: bool = False


class NtlCoordinator:
    """Energy-balance reconciliation + ONNX NTL ranking + accounting facade."""

    def __init__(
        self,
        config: EnergyLossConfig,
        plugin_host: OnnxPluginHost,
        *,
        account_base_kw: Mapping[str, float] | None = None,
        project_root: Path | None = None,
        topology_edges: Sequence[TopologyEdge] | None = None,
        source_bus: str | None = None,
    ) -> None:
        self._config = config
        self._reconciler = EnergyBalanceReconciler(config)
        self._ranker = NtlRanker(config, plugin_host, project_root=project_root)
        self._root_cause_classifier = NtlRootCauseClassifier(
            config, plugin_host, project_root=project_root
        )
        self._account_base_kw: dict[str, float] = {
            str(key): float(value) for key, value in (account_base_kw or {}).items()
        }
        self._topology_edges: tuple[TopologyEdge, ...] | None = (
            tuple(topology_edges) if topology_edges is not None else None
        )
        self._source_bus = source_bus
        self._buffer: deque[TelemetryFrame] = deque(maxlen=config.window_steps)
        self._buffer_bad_data_buses: deque[frozenset[str]] = deque(
            maxlen=config.window_steps
        )
        self._buffer_der_syncs: deque[DerAccountingSync | None] = deque(
            maxlen=config.window_steps
        )
        self._since_emit = 0
        self._last_balance: EnergyBalanceSummary | None = None
        self._last_features: AccountFeatureSet | None = None
        self._last_root_cause_features: RootCauseFeatureSet | None = None
        self._last_accounting: EnergyAccountingWaterfall | None = None
        self._last_dt_zones: tuple[DtZoneEnergyBalance, ...] = ()
        self._last_candidates: tuple[NtlInvestigationCandidate, ...] = ()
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
    def root_cause_classifier(self) -> NtlRootCauseClassifier:
        return self._root_cause_classifier

    @property
    def last_balance(self) -> EnergyBalanceSummary | None:
        return self._last_balance

    @property
    def last_features(self) -> AccountFeatureSet | None:
        return self._last_features

    @property
    def last_root_cause_features(self) -> RootCauseFeatureSet | None:
        return self._last_root_cause_features

    @property
    def last_accounting(self) -> EnergyAccountingWaterfall | None:
        return self._last_accounting

    @property
    def last_waterfall(self) -> EnergyAccountingWaterfall | None:
        return self._last_accounting

    @property
    def last_dt_zones(self) -> tuple[DtZoneEnergyBalance, ...]:
        return self._last_dt_zones

    @property
    def last_candidates(self) -> tuple[NtlInvestigationCandidate, ...]:
        return self._last_candidates

    @property
    def last_diagnostics(self) -> NtlStepDiagnostics | None:
        return self._last_diagnostics

    @property
    def last_scores(self) -> dict[str, float]:
        """Theft probability keyed by meter id from the most recent audit."""
        return dict(self._last_scores)

    def set_topology(
        self,
        topology_edges: Sequence[TopologyEdge],
        source_bus: str | None = None,
    ) -> None:
        """Attach the live feeder topology graph for DT/lateral-zone rollups."""
        self._topology_edges = tuple(topology_edges)
        if source_bus is not None:
            self._source_bus = source_bus

    # ------------------------------ classification ------------------------- #
    @staticmethod
    def _legacy_classify(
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

    @staticmethod
    def _legacy_classification_for_root_cause(
        root_cause: NtlRootCauseClass,
        legacy: LossClassification,
    ) -> LossClassification:
        if root_cause is NtlRootCauseClass.METER_DRIFT:
            return LossClassification.METER_DRIFT
        if root_cause is NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY:
            return LossClassification.COMMERCIAL_BILLING_DISCREPANCY
        if root_cause is NtlRootCauseClass.SUSPECTED_NTL_THEFT:
            return LossClassification.SUSPECTED_NTL
        if legacy is LossClassification.TECHNICAL_LOSS_VARIANCE:
            return LossClassification.TECHNICAL_LOSS_VARIANCE
        return LossClassification.NORMAL

    # --------------------------------- audit ------------------------------- #
    def audit(
        self,
        frames: Sequence[TelemetryFrame],
        *,
        bad_data_buses: Sequence[str] = (),
        der_syncs: Sequence[DerAccountingSync] = (),
    ) -> NtlAuditEvent:
        """Reconcile one window and emit the ranked ``NtlAuditEvent``.

        Optional cross-module signals let M4 flag bad-data buses (preventing
        corrupted SCADA/AMI voltage bias from escalating as suspected theft)
        and M3 share exact DER generation/BESS/flexible-load accounting totals.
        """
        balance = self._reconciler.reconcile(frames)
        bad_data_tokens = {
            str(token).strip().lower()
            for token in bad_data_buses
            if str(token).strip()
        }
        der_sync_list = [item for item in der_syncs if item is not None]
        feature_set = extract_account_features(
            frames,
            self._config.feature_extraction,
            account_base_kw=self._account_base_kw,
        )
        root_cause_set = extract_root_cause_features(
            frames,
            self._config,
            account_base_kw=self._account_base_kw,
            topology_edges=self._topology_edges,
            source_bus=self._source_bus,
        )
        scores = self._ranker.score(feature_set.features)
        classifier_probabilities, classifier_latency_ms = (
            self._root_cause_classifier.probability_dicts(root_cause_set.features)
        )

        ranker = self._config.ranker
        rules = self._config.classification
        root_rules = self._config.root_cause_classifier
        accounting_config = self._config.accounting
        tariff = accounting_config.default_tariff_usd_per_kwh
        collection = accounting_config.default_collection_efficiency_pct

        records: list[SuspiciousAccountRecord] = []
        resolutions: list[AccountAccountingResolution] = []
        pending_candidates: list[_PendingCandidate] = []
        counts = {
            LossClassification.SUSPECTED_NTL: 0,
            LossClassification.METER_DRIFT: 0,
            LossClassification.TECHNICAL_LOSS_VARIANCE: 0,
            LossClassification.COMMERCIAL_BILLING_DISCREPANCY: 0,
        }
        root_cause_counts = {item: 0 for item in NtlRootCauseClass}
        guarded_meters: list[str] = []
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
            legacy = self._legacy_classify(
                probability,
                expected_ratio,
                min_window_ratio,
                max_step_drop,
                zero_read_fraction,
                ratio_std,
                ranker,
                rules,
            )
            rc_row = [float(value) for value in root_cause_set.features[row]]
            probabilities = classifier_probabilities[row]
            root_cause = decide_root_cause(
                rc_row,
                ranker_probability=probability,
                classifier_probabilities=probabilities,
                classifier_config=root_rules,
            )
            classification = self._legacy_classification_for_root_cause(
                root_cause, legacy
            )
            meter_bus = str(feature_set.bus_ids.get(meter_id, "")).strip().lower()
            bad_data_guard = (
                meter_id.strip().lower() in bad_data_tokens
                or (bool(meter_bus) and meter_bus in bad_data_tokens)
            ) and (
                root_cause is not NtlRootCauseClass.NORMAL
                or classification is LossClassification.SUSPECTED_NTL
            )
            if bad_data_guard:
                root_cause = NtlRootCauseClass.NORMAL
                classification = LossClassification.TECHNICAL_LOSS_VARIANCE
                guarded_meters.append(meter_id)
            root_cause_counts[root_cause] += 1
            if classification is LossClassification.NORMAL:
                continue
            counts[classification] += 1
            zone_id = root_cause_set.zone_of_meter.get(meter_id, "")
            missing_kwh = max(0.0, float(feature_set.missing_kwh[meter_id]))
            attributed_kwh = (
                missing_kwh
                if root_cause is not NtlRootCauseClass.NORMAL
                else 0.0
            )
            explicit_gap = max(
                0.0, float(root_cause_set.explicit_billing_gap_kwh.get(meter_id, 0.0))
            )
            measured_meter = max(0.0, float(feature_set.measured_kwh[meter_id]))
            if root_cause is NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY:
                if explicit_gap > 0.0:
                    commercial_gap = min(measured_meter, explicit_gap)
                else:
                    commercial_gap = min(measured_meter, missing_kwh)
            else:
                commercial_gap = 0.0
            team, action = ROOT_CAUSE_ACTIONS[root_cause]
            if classification is LossClassification.TECHNICAL_LOSS_VARIANCE:
                action = _LEGACY_AUDIT_ACTIONS[classification]
                if bad_data_guard:
                    action = (
                        f"{action} (M4 bad-data guard: flagged SCADA/AMI bus "
                        f"'{meter_bus or meter_id}' excluded from theft escalation; "
                        "auto_disconnect=False)"
                    )
            revenue_at_risk = (
                attributed_kwh * tariff
                if root_cause is NtlRootCauseClass.SUSPECTED_NTL_THEFT
                else 0.0
            )
            record = SuspiciousAccountRecord(
                meter_id=meter_id,
                bus_id=feature_set.bus_ids.get(meter_id, ""),
                anomaly_score=min(1.0, max(0.0, probability)),
                classification=classification,
                estimated_missing_kwh=missing_kwh,
                recommended_audit_action=f"Meter {meter_id}: {action}",
                root_cause_class=root_cause,
                recommended_team=team,
                attributed_kwh=attributed_kwh,
                revenue_at_risk_usd=revenue_at_risk,
                priority_score=0.0,
                class_probabilities=probabilities,
                dt_zone_id=zone_id,
                bad_data_guard_applied=bad_data_guard,
                auto_disconnect=False,
            )
            records.append(record)
            resolutions.append(
                AccountAccountingResolution(
                    meter_id=meter_id,
                    root_cause_class=root_cause,
                    attributed_kwh=attributed_kwh,
                    commercial_gap_kwh=commercial_gap,
                    bad_data_guard_applied=bad_data_guard,
                )
            )
            if root_cause is NtlRootCauseClass.NORMAL:
                continue
            pending_candidates.append(
                _PendingCandidate(
                    record_index=len(records) - 1,
                    meter_id=meter_id,
                    bus_id=feature_set.bus_ids.get(meter_id, ""),
                    zone_id=zone_id,
                    root_cause=root_cause,
                    team=team,
                    action=action,
                    attributed_kwh=attributed_kwh,
                    commercial_gap_kwh=commercial_gap,
                    revenue=revenue_at_risk,
                    probability=probability,
                    probabilities=probabilities,
                    missing_kwh=missing_kwh,
                    root_features=tuple(rc_row),
                    legacy_classification=classification,
                )
            )

        der_rollup = DerAccountingRollup(
            pv_generation_kwh=balance.pv_generation_kwh,
            wind_generation_kwh=balance.wind_generation_kwh,
            bess_charge_kwh=balance.bess_charge_kwh,
            bess_discharge_kwh=balance.bess_discharge_kwh,
            bess_net_discharge_kwh=balance.bess_net_discharge_kwh,
            flexible_load_shifted_kwh=sum(
                abs(float(sync.flexible_load_shifted_kwh))
                for sync in der_sync_list
            ),
            der_export_kwh=balance.substation_export_kwh,
            sync_applied=bool(der_sync_list),
        )
        waterfall, dt_zones = build_energy_accounting(
            feeder_id=frames[0].feeder_id,
            balance=balance,
            zone_assignment=root_cause_set.zone_assignment,
            measured_kwh=feature_set.measured_kwh,
            expected_kwh=feature_set.expected_kwh,
            meter_buses=feature_set.bus_ids,
            resolutions=resolutions,
            collection_efficiency_pct=collection,
            tariff_usd_per_kwh=tariff,
            der=der_rollup,
        )

        # Compute bounded 0-100 investigation priority scores.
        max_attributed = (
            max(item.attributed_kwh for item in pending_candidates)
            if pending_candidates
            else 0.0
        )
        candidates: list[NtlInvestigationCandidate] = []
        updated_records = list(records)
        for item in pending_candidates:
            root_cause = item.root_cause
            rc_features = list(item.root_features)
            class_probability = float(item.probabilities.get(root_cause.value, 0.0))
            attributed = item.attributed_kwh
            energy_component = (
                attributed / max_attributed if max_attributed > 0.0 else 0.0
            )
            peer_component = min(1.0, max(0.0, rc_features[4]) / 12.0)
            step_component = min(1.0, max(0.0, rc_features[1]) / 0.5)
            zone_component = min(1.0, max(0.0, rc_features[5]) / 25.0)
            score = 100.0 * min(
                1.0,
                max(
                    0.0,
                    accounting_config.priority_weight_classifier * class_probability
                    + accounting_config.priority_weight_energy * energy_component
                    + accounting_config.priority_weight_peer_zscore * peer_component
                    + accounting_config.priority_weight_step_drop * step_component
                    + accounting_config.priority_weight_zone_residual * zone_component,
                ),
            )
            candidate_revenue = (
                attributed * tariff
                if root_cause is NtlRootCauseClass.SUSPECTED_NTL_THEFT
                else 0.0
            )
            evidence = {
                NTL_ROOT_CAUSE_FEATURE_NAMES[index]: float(value)
                for index, value in enumerate(rc_features)
            }
            candidate = NtlInvestigationCandidate(
                meter_id=item.meter_id,
                bus_id=item.bus_id,
                dt_zone_id=item.zone_id,
                root_cause_class=root_cause,
                recommended_team=item.team,
                recommended_action=item.action,
                priority_score=score,
                class_probabilities=dict(item.probabilities),
                attributed_kwh=attributed,
                estimated_revenue_at_risk_usd=candidate_revenue,
                anomaly_score=min(1.0, max(0.0, item.probability)),
                evidence=evidence,
                auto_disconnect=False,
            )
            candidates.append(candidate)
            if root_cause is not NtlRootCauseClass.NORMAL:
                record = updated_records[item.record_index]
                updated_records[item.record_index] = record.model_copy(
                    update={
                        "priority_score": score,
                        "revenue_at_risk_usd": candidate_revenue,
                        "class_probabilities": dict(candidate.class_probabilities),
                    }
                )
        records = updated_records

        candidates.sort(
            key=lambda item: (-item.priority_score, -item.attributed_kwh, item.meter_id)
        )
        candidates = candidates[: ranker.max_reported_accounts]
        candidate_by_meter = {item.meter_id: item for item in candidates}
        records = [
            record.model_copy(
                update={
                    "priority_score": candidate_by_meter[record.meter_id].priority_score
                    if record.meter_id in candidate_by_meter
                    else record.priority_score
                }
            )
            for record in records
        ]
        records.sort(
            key=lambda item: (-item.anomaly_score, -item.estimated_missing_kwh, item.meter_id)
        )
        reported = records[: ranker.max_reported_accounts]
        self._last_candidates = tuple(candidates)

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
            accounting=waterfall,
            dt_zones=list(dt_zones),
            investigation_candidates=list(candidates),
            commercial_billing_gap_kwh=waterfall.commercial_billing_gap_kwh,
            attributed_meter_drift_kwh=waterfall.attributed_meter_drift_kwh,
            attributed_suspected_ntl_kwh=waterfall.attributed_suspected_ntl_kwh,
            bad_data_guarded_meters=sorted(set(guarded_meters)),
            der_accounting_sync_applied=bool(der_sync_list),
        )

        self._last_balance = balance
        self._last_features = feature_set
        self._last_root_cause_features = root_cause_set
        self._last_accounting = waterfall
        self._last_dt_zones = dt_zones
        self._last_diagnostics = NtlStepDiagnostics(
            balance=balance,
            ranker_latency_ms=scores.inference_latency_ms,
            flagged_accounts=len(reported),
            suspected_ntl_accounts=counts[LossClassification.SUSPECTED_NTL],
            meter_drift_accounts=counts[LossClassification.METER_DRIFT],
            technical_variance_accounts=counts[
                LossClassification.TECHNICAL_LOSS_VARIANCE
            ],
            registry_base_count=feature_set.registry_base_count,
            commercial_billing_accounts=counts[
                LossClassification.COMMERCIAL_BILLING_DISCREPANCY
            ],
            investigation_candidates=len(candidates),
            attributed_suspected_ntl_kwh=waterfall.attributed_suspected_ntl_kwh,
            commercial_billing_gap_kwh=waterfall.commercial_billing_gap_kwh,
            root_cause_classifier_latency_ms=float(classifier_latency_ms),
            bad_data_guarded_accounts=len(guarded_meters),
            der_accounting_sync_applied=bool(der_sync_list),
        )
        return event

    def ingest(
        self,
        frame: TelemetryFrame,
        *,
        bad_data_buses: Sequence[str] = (),
        der_sync: DerAccountingSync | None = None,
    ) -> NtlAuditEvent | None:
        """Streaming API: buffer frames and emit a tumbling-window audit."""
        self._buffer.append(frame)
        self._buffer_bad_data_buses.append(
            frozenset(
                str(token).strip().lower()
                for token in bad_data_buses
                if str(token).strip()
            )
        )
        self._buffer_der_syncs.append(der_sync)
        self._since_emit += 1
        if (
            self._since_emit < self._config.window_steps
            or len(self._buffer) < self._config.min_window_steps
        ):
            return None
        self._since_emit = 0
        bad_union = sorted(
            {token for entry in self._buffer_bad_data_buses for token in entry}
        )
        sync_list = [entry for entry in self._buffer_der_syncs if entry is not None]
        return self.audit(
            list(self._buffer),
            bad_data_buses=bad_union,
            der_syncs=sync_list,
        )

