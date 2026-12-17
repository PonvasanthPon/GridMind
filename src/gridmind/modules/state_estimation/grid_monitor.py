"""Module 4 grid monitoring service: audit + 7th ONNX anomaly classification.

Wraps :class:`GridConstraintAuditor` and :class:`GridAnomalyDetector` so the
edge pipeline can enrich every WLS state estimate with the six-category
constraint audit, topology consistency verdict and the physics-guardrailed
``grid_anomaly_detector`` classification.
"""

from __future__ import annotations

from pathlib import Path

from gridmind.edge_runtime.onnx_plugin_host import OnnxPluginHost
from gridmind.modules.state_estimation.estimator import (
    StateEstimationConfig,
    load_state_estimation_config,
)
from gridmind.modules.state_estimation.grid_anomaly_detector import (
    GridAnomalyDetector,
)
from gridmind.modules.state_estimation.grid_audit import (
    GridConstraintAuditor,
    extract_grid_anomaly_feature_vector,
)
from gridmind.modules.state_estimation.network_model import ThreePhaseNetworkModel
from gridmind.schemas import (
    GridAnomalyClassification,
    GridAnomalyMode,
    GridConstraintAudit,
    StateEstimateResult,
    TelemetryFrame,
)
from gridmind.simulation.opendss_engine import PowerFlowSnapshot

_DEFAULT_ROOT = Path(__file__).resolve().parents[4]


class GridMonitoringService:
    """Evaluate Module 4 constraint audit and 7th ONNX anomaly classification."""

    def __init__(
        self,
        network: ThreePhaseNetworkModel,
        config: StateEstimationConfig | None = None,
        plugin_host: OnnxPluginHost | None = None,
        *,
        project_root: Path | None = None,
    ) -> None:
        root = (project_root if project_root is not None else _DEFAULT_ROOT).resolve()
        if config is None:
            config_path = root / "configs" / "state_estimation.yaml"
            config = (
                load_state_estimation_config(config_path)
                if config_path.is_file()
                else StateEstimationConfig()
            )
        self._network = network
        self._config = config
        self._auditor = GridConstraintAuditor(network, config)
        host = plugin_host if plugin_host is not None else OnnxPluginHost(require_checksum=True)
        manifest_path = root / "data" / "models" / "grid_anomaly_detector.manifest.json"
        self._detector: GridAnomalyDetector | None
        if any(
            manifest.plugin_id == "grid_anomaly_detector"
            for manifest in host.list_plugins()
        ) or manifest_path.is_file():
            self._detector = GridAnomalyDetector(
                host, manifest_path, project_root=root
            )
        else:
            self._detector = None

    @property
    def network(self) -> ThreePhaseNetworkModel:
        return self._network

    @property
    def config(self) -> StateEstimationConfig:
        return self._config

    @property
    def auditor(self) -> GridConstraintAuditor:
        return self._auditor

    @property
    def topology_checker(self) -> object:
        return self._auditor.topology_checker

    @property
    def detector(self) -> GridAnomalyDetector | None:
        return self._detector

    def classify_audit(
        self,
        audit: GridConstraintAudit,
        estimate: StateEstimateResult,
    ) -> GridAnomalyClassification:
        """Classify one already-audited estimate through plugin + guardrails."""
        if self._detector is None:
            return self._fallback_classification(audit, estimate)
        features = extract_grid_anomaly_feature_vector(audit)
        return self._detector.classify(
            features, audit=audit, estimate=estimate, config=self._config
        )

    @staticmethod
    def _fallback_classification(
        audit: GridConstraintAudit, estimate: StateEstimateResult
    ) -> GridAnomalyClassification:
        if not audit.topology_consistent:
            mode: GridAnomalyMode = "TOPOLOGY_MISMATCH"
        elif estimate.bad_data_flags or audit.max_lnr > 3.0:
            mode = "SENSOR_BAD_DATA_OR_BIAS"
        elif (
            audit.max_reverse_flow_kw > 5.0
            or audit.max_vuf_pct > 3.0
            or audit.max_loading_pct >= 100.0
            or audit.unmetered_voltage_violations_caught > 0
        ):
            mode = "PHASE_UNBALANCE_OR_OVERLOAD"
        else:
            mode = "NORMAL_STATE"
        probabilities = {
            label: (1.0 if label == mode else 0.0)
            for label in (
                "NORMAL_STATE",
                "SENSOR_BAD_DATA_OR_BIAS",
                "TOPOLOGY_MISMATCH",
                "VOLTAGE_OR_REVERSE_FLOW_STRESS",
                "PHASE_UNBALANCE_OR_OVERLOAD",
            )
        }
        return GridAnomalyClassification(
            mode=mode,
            class_index=(
                "NORMAL_STATE",
                "SENSOR_BAD_DATA_OR_BIAS",
                "TOPOLOGY_MISMATCH",
                "VOLTAGE_OR_REVERSE_FLOW_STRESS",
                "PHASE_UNBALANCE_OR_OVERLOAD",
            ).index(mode),
            confidence=1.0,
            class_probabilities=probabilities,
            guardrail_applied=True,
        )

    def evaluate(
        self,
        frame: TelemetryFrame,
        estimate: StateEstimateResult,
        *,
        snapshot: PowerFlowSnapshot | None = None,
        branch_power_kw: dict[str, list[float]] | None = None,
    ) -> tuple[StateEstimateResult, GridConstraintAudit, GridAnomalyClassification]:
        audit = self._auditor.audit(
            estimate,
            frame,
            snapshot=snapshot,
            branch_power_kw=branch_power_kw,
        )
        classification = self.classify_audit(audit, estimate)
        enriched = estimate.model_copy(
            update={
                "constraint_audit": audit,
                "topology_consistent": audit.topology_consistent,
                "topology_candidates": audit.topology_candidates,
                "anomaly_classification": classification,
            }
        )
        return enriched, audit, classification
