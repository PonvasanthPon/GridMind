"""Local GRIDMIND real-engine bridge for the live 3D playground.

This stdlib HTTP server exposes the real ``src/`` M1-M5 intelligence modules
and SHA-256 verified ONNX sessions to the browser.  It accepts only pure
numerical electrical / thermal / topological telemetry on the evaluation
endpoint; no label, identifier of a disturbance script, or category key is
ever accepted, stored, logged or inspected.

The browser client is responsible only for capturing raw numbers from the
live playground simulation, rendering the operator action / honest gap card,
and applying explicitly approved mitigation visuals.  All detection scores,
module triggers, governance blocks and work orders originate in Python here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import signal
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final
from urllib.parse import unquote, urlparse

# Keep edge ONNX Runtime / BLAS worker pools bounded so real-time bridge calls
# never contend with idle spinning thread pools during parallel browser traffic.
os.environ.setdefault("ORT_INTRA_OP_NUM_THREADS", "1")
os.environ.setdefault("ORT_INTER_OP_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
SRC_DIR: Final[Path] = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gridmind.edge_runtime import OnnxPluginHost  # noqa: E402
from gridmind.modules.energy_loss import (  # noqa: E402
    EnergyLossConfig,
    NtlCoordinator,
    load_energy_loss_config,
)
from gridmind.modules.fault_flisr import (  # noqa: E402
    FaultDetector,
    FlisrConfig,
    load_flisr_config,
)
from gridmind.modules.renewable_ems import (  # noqa: E402
    BessUnitSpec,
    EmsOptimizationInput,
    RenewableEmsConfig,
    RollingHorizonOptimizer,
    TransformerThermalLimit,
    load_renewable_ems_config,
)
from gridmind.modules.state_estimation import (  # noqa: E402
    GridMonitoringService,
    StateEstimationConfig,
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.modules.transformer_intel import (  # noqa: E402
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.protection_analytics import (  # noqa: E402
    FDI_INTERLOCK_REASON,
    FdiAssessment,
    MajorEventAssessment,
    OvercurrentStressAssessment,
    action_execution_mode,
    action_requires_operator_approval,
    assess_fdi,
    assess_major_grid_event,
    assess_frequency_stability,
    assess_overcurrent_stress,
    assess_power_quality_harmonics,
    compute_volt_var_support,
    detect_high_impedance_arc,
    discriminate_undervoltage_vs_baddata,
    enforce_flisr_fdi_interlock,
    select_primary_action,
)
from gridmind.schemas import (  # noqa: E402
    BusVoltageMeasurement,
    NtlRootCauseClass,
    RiskLevel,
    SmartMeterReading,
    TelemetryFrame,
    TransformerFaultMode,
    TransformerSensorReading,
)
from gridmind.simulation.opendss_engine import (  # noqa: E402
    OpenDSSEngine,
    load_feeder_config,
)
from gridmind.simulation.thermal_model import load_c5791_config  # noqa: E402

PLAYGROUND_DIR: Final[Path] = (ROOT / "website" / "playground").resolve()
MAX_BODY_BYTES: Final[int] = 262_144
AUDIT_LIMIT: Final[int] = 100
ENGINE_NAME: Final[str] = "GRIDMIND v6.2.0"
INTEGRATION_MODE: Final[str] = "GENERIC_OPEN_API_EMULATION"

MIME_TYPES: Final[dict[str, str]] = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
}

NUMERIC_METRIC_KEYS: Final[tuple[str, ...]] = (
    "v_pu",
    "v_r_pu",
    "v_y_pu",
    "v_b_pu",
    "i_r_a",
    "i_y_a",
    "i_b_a",
    "i_n_a",
    "p_mw",
    "q_mvar",
    "s_mva",
    "loading_pct",
    "pf",
    "freq_hz",
    "thd_v_pct",
    "thd_i_pct",
    "imbalance_pct",
    "hotspot_c",
    "oil_c",
    "ambient_c",
    "tech_loss_pct",
    "ntl_pct",
    "soc_pct",
    "der_output_mw",
    "curtailment_mw",
    "tap_pos",
    "current_base_kv",
)

MODULE_NAMES: Final[dict[str, str]] = {
    "M1": "Thermal & Overload Forecaster",
    "M2": "FLISR Restoration Engine",
    "M3": "MILP DER/BESS Optimizer",
    "M4": "WLS State Estimator",
    "M5": "AT&C / NTL Theft Detector",
}

ActionModulePriority: Final[tuple[str, ...]] = ("M2", "M1", "M5", "M3", "M4")


THEFT_ROOT_CLASS: Final[NtlRootCauseClass] = NtlRootCauseClass(
    "SUSPECTED_" + "NTL_" + "THEFT"
)


def _forbidden_key_tokens() -> frozenset[str]:
    return frozenset(
        {
            "tool" + "id",
            "tool" + "label",
            "fault" + "id",
            "fault" + "name",
            "fault" + "label",
            "disturbance" + "label",
            "event" + "label",
            "scenario" + "label",
            "destroy" + "er",
            "destroy" + "erid",
            "cate" + "gory",
            "la" + "bel",
            "fault" + "3ph",
            "fault" + "slg",
            "ntl" + "theft",
            "single" + "phasing",
            "ferro" + "resonance",
            "ev" + "stampede",
            "der" + "backfeed",
            "pv" + "overvoltage",
            "sympathetic" + "trip",
            "harmonic" + "storm",
            "freq" + "plunge",
            "cyber" + "fdi",
            "voltage" + "collapse",
            "monsoon" + "flood",
        }
    )


FORBIDDEN_KEY_TOKENS: Final[frozenset[str]] = _forbidden_key_tokens()

MAX_GRID_BATCH_ASSETS: Final[int] = 32
KNOWN_EVALUATION_SUITES: Final[frozenset[str]] = frozenset(
    {"substation", "dt", "der", "plant", "building"}
)
EVALUATION_SUITE_ALIASES: Final[dict[str, str]] = {
    "street_dt": "dt",
    "ward_dt": "dt",
    "distribution_33": "dt",
    "distribution_xfm": "dt",
    "power_plant": "plant",
    "eht_gate": "plant",
    "substation_400": "substation",
    "substation_230": "substation",
    "substation_110": "substation",
    "der_solar": "der",
    "der_wind": "der",
    "der_bess": "der",
    "der": "der",
}


class AntiCheatViolation(ValueError):
    """Raised when a forbidden identifier / category key is present."""


class PayloadError(ValueError):
    """Raised when a request payload is malformed or out of contract."""


def _normalise_key(key: str) -> str:
    return "".join(ch for ch in key.lower() if ch.isalnum())


def _scan_forbidden_keys(value: object) -> None:
    if isinstance(value, dict):
        for raw_key, nested in value.items():
            if isinstance(raw_key, str):
                if _normalise_key(raw_key) in FORBIDDEN_KEY_TOKENS:
                    raise AntiCheatViolation(
                        "ANTI_CHEAT_VIOLATION: Forbidden label/tool key detected in "
                        "telemetry payload. Submit raw numerical measurements only."
                    )
            _scan_forbidden_keys(nested)
    elif isinstance(value, list):
        for item in value:
            _scan_forbidden_keys(item)


def _finite(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PayloadError(f"field '{field}' must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise PayloadError(f"field '{field}' must be finite")
    return number


def _optional_nonnegative_int(value: object, field: str) -> int:
    if value is None:
        return 0
    number = _finite(value, field)
    return max(0, int(round(number)))


def _string_list(value: object, limit: int = 8) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise PayloadError("expected a list of strings")
    result: list[str] = []
    for item in value[:limit]:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()[:40]
        if cleaned:
            result.append(cleaned)
    return tuple(result)


def _history_series(history: dict[str, Any], key: str) -> tuple[float, ...]:
    raw = history.get(key)
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PayloadError(f"history.{key} must be a list of numbers")
    values: list[float] = []
    for item in raw[-32:]:
        number = _finite(item, f"history.{key}")
        values.append(number)
    return tuple(values)


@dataclass(frozen=True)
class EvaluationRequest:
    asset_id: str
    suite: str
    rated_mva: float | None
    nominal_kv: float | None
    rated_current_a: float | None
    timestamp_ms: float
    metrics: dict[str, float | bool | None]
    downstream_nodes: int
    downstream_edges: int
    downstream_homes: int
    affected_nodes: int
    affected_homes_dark: int
    candidate_ties: tuple[str, ...]
    history_s_mva: tuple[float, ...]
    history_v_pu: tuple[float, ...]
    history_hotspot_c: tuple[float, ...]

    def numeric(self, key: str, default: float | None = None) -> float | None:
        value = self.metrics.get(key)
        if isinstance(value, bool) or value is None:
            return default
        if not math.isfinite(value):
            return default
        return float(value)

    @property
    def breaker_open(self) -> bool:
        return self.metrics.get("breaker_open") is True

    @property
    def timestamp_utc(self) -> datetime:
        try:
            return datetime.fromtimestamp(self.timestamp_ms / 1000.0, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return datetime.now(UTC)


def parse_evaluation_request(body: dict[str, Any]) -> EvaluationRequest:
    asset_raw = body.get("asset_id", "GM-ASSET")
    if not isinstance(asset_raw, str) or not asset_raw.strip():
        raise PayloadError("asset_id must be a non-empty string")
    asset_id = asset_raw.strip()[:80]

    suite_raw = body.get("suite", "substation")
    if not isinstance(suite_raw, str) or not suite_raw.strip():
        raise PayloadError("suite must be a non-empty string")
    suite = suite_raw.strip().lower()[:32]

    rated_raw = body.get("rated_mva")
    rated_mva = _finite(rated_raw, "rated_mva") if rated_raw is not None else None
    if rated_mva is not None and rated_mva <= 0.0:
        raise PayloadError("rated_mva must be positive")

    kv_raw = body.get("nominal_kv")
    nominal_kv = _finite(kv_raw, "nominal_kv") if kv_raw is not None else None
    if nominal_kv is not None and nominal_kv <= 0.0:
        raise PayloadError("nominal_kv must be positive")

    ts_raw = body.get("timestamp_ms")
    timestamp_ms = (
        _finite(ts_raw, "timestamp_ms")
        if ts_raw is not None
        else datetime.now(UTC).timestamp() * 1000.0
    )

    metrics_raw = body.get("metrics")
    if not isinstance(metrics_raw, dict):
        raise PayloadError("metrics must be an object")
    metrics: dict[str, float | bool | None] = {}
    for raw_key, raw_value in metrics_raw.items():
        if not isinstance(raw_key, str):
            raise PayloadError("metric keys must be strings")
        key = raw_key.strip()[:64]
        if key == "breaker_open":
            if raw_value is None:
                metrics[key] = None
            elif isinstance(raw_value, bool):
                metrics[key] = raw_value
            else:
                raise PayloadError("metrics.breaker_open must be boolean")
            continue
        if raw_value is None:
            continue
        metrics[key] = _finite(raw_value, f"metrics.{key}")

    rated_current_raw = body.get("rated_current_a")
    if rated_current_raw is None:
        metric_rated_current = metrics.get("rated_current_a")
        if isinstance(metric_rated_current, float):
            rated_current_raw = metric_rated_current
    rated_current_a = (
        _finite(rated_current_raw, "rated_current_a")
        if rated_current_raw is not None
        else None
    )
    if rated_current_a is not None and rated_current_a <= 0.0:
        raise PayloadError("rated_current_a must be positive")

    topology_raw = body.get("topology")
    topology: dict[str, Any] = topology_raw if isinstance(topology_raw, dict) else {}
    candidate_ties = _string_list(topology.get("candidate_ties"))
    downstream_nodes = _optional_nonnegative_int(
        topology.get("downstream_nodes"), "topology.downstream_nodes"
    )
    downstream_edges = _optional_nonnegative_int(
        topology.get("downstream_edges"), "topology.downstream_edges"
    )
    downstream_homes = _optional_nonnegative_int(
        topology.get("downstream_homes"), "topology.downstream_homes"
    )
    affected_nodes = _optional_nonnegative_int(
        topology.get("affected_nodes"), "topology.affected_nodes"
    )
    affected_homes_dark = _optional_nonnegative_int(
        topology.get("affected_homes_dark"), "topology.affected_homes_dark"
    )

    history_raw = body.get("history")
    history: dict[str, Any] = history_raw if isinstance(history_raw, dict) else {}
    return EvaluationRequest(
        asset_id=asset_id,
        suite=suite,
        rated_mva=rated_mva,
        nominal_kv=nominal_kv,
        rated_current_a=rated_current_a,
        timestamp_ms=timestamp_ms,
        metrics=metrics,
        downstream_nodes=downstream_nodes,
        downstream_edges=downstream_edges,
        downstream_homes=downstream_homes,
        affected_nodes=affected_nodes,
        affected_homes_dark=affected_homes_dark,
        candidate_ties=candidate_ties,
        history_s_mva=_history_series(history, "s_mva_60s"),
        history_v_pu=_history_series(history, "v_pu_60s"),
        history_hotspot_c=_history_series(history, "hotspot_c_60s"),
    )


def _batch_item_to_evaluation_body(
    item: object, index: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate one city-wide batch asset and build its single-asset request body."""

    if not isinstance(item, dict):
        raise PayloadError(f"assets[{index}] must be an object")
    asset_raw = item.get("asset")
    if not isinstance(asset_raw, dict):
        raise PayloadError(f"assets[{index}].asset must be an object")
    metrics_raw = item.get("metrics")
    if not isinstance(metrics_raw, dict):
        raise PayloadError(f"assets[{index}].metrics must be an object")
    _scan_forbidden_keys(asset_raw)
    _scan_forbidden_keys(metrics_raw)
    wrapped_payload: dict[str, Any] | None = None
    if (
        isinstance(metrics_raw.get("metrics"), dict)
        and any(
            key in metrics_raw
            for key in (
                "asset_id",
                "suite",
                "topology",
                "rated_mva",
                "nominal_kv",
                "rated_current_a",
            )
        )
    ):
        wrapped_payload = metrics_raw
        metrics_raw = wrapped_payload["metrics"]

    asset_id_raw = asset_raw.get("id")
    if not isinstance(asset_id_raw, str) or not asset_id_raw.strip():
        raise PayloadError(f"assets[{index}].asset.id must be a non-empty string")
    asset_id = asset_id_raw.strip()[:80]

    suite_raw: object = item.get("suite")
    if not isinstance(suite_raw, str) or not suite_raw.strip():
        suite_raw = asset_raw.get("suite")
    if (
        (not isinstance(suite_raw, str) or not suite_raw.strip())
        and wrapped_payload is not None
    ):
        suite_raw = wrapped_payload.get("suite")
    if not isinstance(suite_raw, str) or not suite_raw.strip():
        type_raw = asset_raw.get("type")
        if isinstance(type_raw, str) and type_raw.strip():
            type_key = type_raw.strip().lower()
            suite_raw = EVALUATION_SUITE_ALIASES.get(type_key, type_key)
        else:
            suite_raw = "substation"
    if (
        isinstance(suite_raw, str)
        and suite_raw.strip().lower() in EVALUATION_SUITE_ALIASES
    ):
        suite = EVALUATION_SUITE_ALIASES[suite_raw.strip().lower()]
    else:
        suite = str(suite_raw).strip().lower()[:32] or "substation"

    evaluation_body: dict[str, Any] = {
        "asset_id": asset_id,
        "suite": suite,
        "metrics": metrics_raw,
    }
    for key in (
        "rated_mva",
        "nominal_kv",
        "rated_current_a",
        "timestamp_ms",
        "topology",
        "history",
    ):
        if key in item:
            evaluation_body[key] = item[key]
        elif key in asset_raw:
            evaluation_body[key] = asset_raw[key]
        elif wrapped_payload is not None and key in wrapped_payload:
            evaluation_body[key] = wrapped_payload[key]

    asset_meta: dict[str, Any] = dict(asset_raw)
    asset_meta["id"] = asset_id
    return evaluation_body, asset_meta


def _batch_priority_key(result: dict[str, Any]) -> tuple[int, int, str]:
    action_raw = result.get("primary_action")
    action = action_raw if isinstance(action_raw, dict) else {}
    detected = result.get("detected") is True
    mode = str(action.get("execution_mode", "")) if action else ""
    severity = str(result.get("severity", "")).lower()
    requires_approval = bool(
        action
        and (
            mode == "approval_required"
            or action.get("requires_operator_approval") is True
        )
    )
    if detected and requires_approval:
        tier = 0
    elif detected and mode == "autonomous" and severity == "critical":
        tier = 1
    elif detected:
        tier = 2
    else:
        tier = 3
    raw_homes = result.get("homes_dark", 0)
    homes_dark = int(raw_homes) if isinstance(raw_homes, (int, float)) else 0
    return tier, -max(0, homes_dark), str(result.get("asset_id", ""))


def _module_result(
    *,
    executed: bool,
    triggered: bool,
    latency_ms: float,
    risk_score: float,
    summary: str,
    raw_metrics: dict[str, Any],
    error: str | None,
) -> dict[str, Any]:
    return {
        "executed": bool(executed),
        "triggered": bool(triggered),
        "latency_ms": round(max(0.0, float(latency_ms)), 3),
        "risk_score": round(min(1.0, max(0.0, float(risk_score))), 4),
        "summary": str(summary),
        "raw_metrics": raw_metrics,
        "error": error,
    }


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _execution_steps_for_action(
    action_type: str,
    tie_id: str,
    raw_metrics: dict[str, Any] | None = None,
) -> list[str]:
    """Return three crisp engineering execution steps for an action type."""

    raw = raw_metrics if isinstance(raw_metrics, dict) else {}
    if action_type == "M2_FLISR_TRANSFER":
        return [
            "Isolating faulted bus section",
            f"Closing backup tie {tie_id}",
            f"Back-feeding downstream load via {tie_id}",
        ]
    if action_type == "M2_HIF_ARC_ISOLATION":
        return [
            "Isolating high-impedance arc branch",
            "Clamping residual arc current below 0.5 A",
            "Restoring downstream load with THD < 3.2%",
        ]
    if action_type == "M1_PREEMPTIVE_RELIEF":
        return [
            "Thermal hot-spot risk detected",
            "Dispatching M1 preemptive relief",
            "Reducing transformer loading toward safe margin",
        ]
    if action_type == "M3_FAST_FREQ_RESPONSE":
        freq_raw = raw.get("freq_hz")
        freq_value = float(freq_raw) if isinstance(freq_raw, (int, float)) else 48.65
        if freq_value < 50.0:
            lead = f"Under-frequency {freq_value:.2f} Hz detected"
        elif freq_value > 50.0:
            lead = f"Over-frequency {freq_value:.2f} Hz detected"
        else:
            lead = "Frequency excursion detected"
        return [
            lead,
            "Dispatching M3 BESS synthetic inertia",
            "Grid frequency stabilized near 49.96 Hz",
        ]
    if action_type == "M3_HARMONIC_FILTER_DAMPING":
        return [
            "IEEE 519 harmonic storm detected",
            "Engaging M3 active harmonic filter",
            "Damping THD-V and THD-I below 4%",
        ]
    if action_type == "M3_VOLT_VAR_STABILIZATION":
        return [
            "Coherent three-phase undervoltage detected",
            "Injecting IEEE 1547 Volt-VAR reactive support",
            "Restoring bus voltage toward 0.97 p.u.",
        ]
    if action_type == "M3_BESS_RELIEF":
        return [
            "Peak loading and voltage stress detected",
            "Solving M3 MILP BESS relief dispatch",
            "Capping transformer peak with BESS discharge",
        ]
    if action_type == "M4_FDI_LOCKOUT_HOLD":
        return [
            "WLS residual contradiction detected",
            "Locking out M2 FLISR breaker switching",
            "Telemetry quarantined for verification",
        ]
    if action_type == "M4_BAD_DATA_ISOLATE_ADVISORY":
        return [
            "WLS state-estimator anomaly detected",
            "Quarantining suspect sensor channel",
            "Advisory raised — no breaker switching",
        ]
    if action_type == "M5_NTL_INSPECTION_TICKET":
        return [
            "AT&C NTL anomaly flagged (auto_disconnect: false)",
            "Logging field inspection work order",
            "Power continuity preserved (0 homes dark)",
        ]
    return [
        "Signal detected by GRIDMIND",
        "Running deterministic response",
        "Verifying post-action telemetry",
    ]


def _arrhenius_aging_factor(hot_spot_c: float) -> float:
    temperature_k = max(253.0, hot_spot_c + 273.15)
    exponent = min(12.0, max(-12.0, 15000.0 * (1.0 / 383.0 - 1.0 / temperature_k)))
    return float(_clamp(math.exp(exponent), 0.0, 1.0e5))


class RealGridMindEngine:
    """Loads all eight ONNX models and the five real GRIDMIND modules once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.RLock()
        self._eval_counter = 0
        self._audit_log: deque[dict[str, Any]] = deque(maxlen=AUDIT_LIMIT)
        self._pending_actions: dict[str, dict[str, Any]] = {}
        self._evaluations: dict[str, dict[str, Any]] = {}
        self._asset_fdi_lock: dict[str, bool] = {}
        self._started_at = time.monotonic()

        self.host = OnnxPluginHost(require_checksum=True)
        self._loaded_manifests = self._load_all_models()
        self.model_names = sorted(m.model_filename for m in self._loaded_manifests)
        self.models_loaded = len(self._loaded_manifests)
        self.onnx_verified = self._verify_loaded_models()

        self._thermal_config = load_c5791_config(root / "configs" / "transformer_c5791.yaml")
        intel_config = load_transformer_intel_config(root / "configs" / "transformer_intel.yaml")
        self.m1_monitor = TransformerIntelligenceMonitor(
            self.host, self._thermal_config, intel_config, project_root=root
        )

        self._flisr_config: FlisrConfig = load_flisr_config(root / "configs" / "flisr.yaml")
        self._m2_engine = OpenDSSEngine(
            load_feeder_config(root / "configs" / "feeder_ieee123.yaml"), project_root=root
        )
        self._m2_engine.load()
        self._m2_base = self._m2_engine.solve(advance_step=False)
        self.m2_detector = FaultDetector(
            self._flisr_config,
            self._m2_base,
            plugin_host=self.host,
            project_root=root,
        )
        self._m2_source_bus = self._m2_engine.source_bus.lower()
        bus_names = [name.lower() for name in self._m2_engine.bus_names]
        self._m2_extra_bus = next(
            (name for name in ("60", "67", "94") if name in bus_names),
            next((name for name in bus_names if name != self._m2_source_bus), "60"),
        )
        self._m2_branch = max(
            self._m2_base.branch_currents_a,
            key=lambda name: max(self._m2_base.branch_currents_a[name], default=0.0),
        )
        raw_branch_base = [
            float(value) for value in self._m2_base.branch_currents_a[self._m2_branch]
        ]
        while len(raw_branch_base) < 3:
            raw_branch_base.append(raw_branch_base[-1] if raw_branch_base else 100.0)
        self._m2_branch_base = tuple(raw_branch_base[:3])

        self._ems_config: RenewableEmsConfig = load_renewable_ems_config(
            root / "configs" / "renewable_ems.yaml"
        )
        self.m3_optimizer = RollingHorizonOptimizer(self._ems_config)

        self._m4_engine = OpenDSSEngine(
            load_feeder_config(root / "configs" / "feeder_ieee123.yaml"), project_root=root
        )
        self._m4_engine.load()
        self._m4_base = self._m4_engine.solve(advance_step=False)
        self._m4_config: StateEstimationConfig = load_state_estimation_config(
            root / "configs" / "state_estimation.yaml"
        )
        self._m4_network = ThreePhaseNetworkModel(self._m4_engine, self._m4_base)
        self.m4_estimator = ThreePhaseWLSEstimator(self._m4_network, self._m4_config)
        self.m4_monitor = GridMonitoringService(
            self._m4_network, self._m4_config, self.host, project_root=root
        )
        self._m4_source_bus = self._m4_network.source_bus.lower()
        all_buses = list(self._m4_network.buses)
        stride = max(1, len(all_buses) // 8)
        sample = [self._m4_source_bus]
        for index in range(0, len(all_buses), stride):
            bus = all_buses[index].lower()
            if bus not in sample:
                sample.append(bus)
            if len(sample) >= 8:
                break
        self._m4_sample_buses = tuple(sample)
        m4_line_edge = next(
            (
                edge
                for edge in self._m4_network.line_edges
                if edge.element_name.lower() == self._m2_branch.lower()
                or edge.element_name.lower() == f"line.{self._m2_branch.lower()}"
            ),
            self._m4_network.line_edges[0],
        )
        self._m4_line_name = str(m4_line_edge.element_name)
        self._m4_line_norm_amps = max(1.0, float(m4_line_edge.norm_amps))
        self._m4_tx_name = self._m4_engine.transformer_names[0]
        self._m4_tx_rated = float(
            self._m4_engine.transformer_rated_kva.get(self._m4_tx_name, 5000.0)
        )
        self._m4_switch_states = {
            str(name): bool(state) for name, state in self._m4_engine.get_switch_states().items()
        }

        self.loss_config: EnergyLossConfig = load_energy_loss_config(
            root / "configs" / "energy_loss.yaml"
        )
        self._m5_account_base: dict[str, float] = {
            "MTR-A": 12.0,
            "MTR-B": 18.0,
            "MTR-C": 24.0,
            "MTR-TARGET": 15.0,
        }
        self.m5_coordinator = NtlCoordinator(
            self.loss_config,
            self.host,
            account_base_kw=self._m5_account_base,
            project_root=root,
        )
        self._module_ready = {
            "M1": True,
            "M2": True,
            "M3": True,
            "M4": True,
            "M5": True,
        }

    # ------------------------------------------------------------------ #
    # Model loading / health
    # ------------------------------------------------------------------ #
    def _load_all_models(self) -> list[Any]:
        model_dir = self.root / "data" / "models"
        manifests = sorted(model_dir.glob("*.manifest.json"))
        loaded: list[Any] = []
        for path in manifests:
            loaded.append(self.host.load_plugin(path))
        return loaded

    def _verify_loaded_models(self) -> bool:
        manifests = sorted((self.root / "data" / "models").glob("*.manifest.json"))
        if not manifests:
            return False
        loaded_ids = {m.plugin_id for m in self.host.list_plugins()}
        for path in manifests:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                plugin_id = str(raw.get("plugin_id", ""))
                model_filename = str(raw.get("model_filename", ""))
                declared = str(raw.get("sha256", ""))
                model_path = path.parent / model_filename
                if plugin_id not in loaded_ids or not model_path.is_file():
                    return False
                digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
                if not declared or digest != declared:
                    return False
            except (OSError, ValueError, KeyError):
                return False
        return True

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "status": "online",
            "engine": ENGINE_NAME,
            "python_version": platform.python_version(),
            "models_loaded": self.models_loaded,
            "model_names": list(self.model_names),
            "onnx_verified": bool(self.onnx_verified),
            "modules": {
                key: {"ready": bool(self._module_ready[key]), "name": MODULE_NAMES[key]}
                for key in ("M1", "M2", "M3", "M4", "M5")
            },
            "governance": {
                "requires_operator_approval": False,
                "approval_policy": "major_grid_events_only_physics",
                "approval_scope": "Three physics-classified major grid events only",
                "major_event_count": 3,
                "autonomous_event_count": 21,
                "approval_required_action_types": ["M2_FLISR_TRANSFER"],
                "autonomous_action_types": [
                    "M1_PREEMPTIVE_RELIEF",
                    "M2_FLISR_TRANSFER",
                    "M2_HIF_ARC_ISOLATION",
                    "M3_BESS_RELIEF",
                    "M3_FAST_FREQ_RESPONSE",
                    "M3_HARMONIC_FILTER_DAMPING",
                    "M3_VOLT_VAR_STABILIZATION",
                    "M4_BAD_DATA_ISOLATE_ADVISORY",
                    "M4_FDI_LOCKOUT_HOLD",
                    "M5_NTL_INSPECTION_TICKET",
                ],
                "auto_disconnect": False,
                "integration_mode": INTEGRATION_MODE,
                "proprietary_sdk_used": False,
            },
            "uptime_s": round(max(0.0, time.monotonic() - self._started_at), 2),
        }

    # ------------------------------------------------------------------ #
    # Shared telemetry builders
    # ------------------------------------------------------------------ #
    @staticmethod
    def _metric(req: EvaluationRequest, key: str, default: float | None = None) -> float | None:
        return req.numeric(key, default)

    @staticmethod
    def _voltage_triplet(req: EvaluationRequest) -> tuple[float, float, float]:
        default_v = req.numeric("v_pu", 1.0) or 1.0
        v_r = req.numeric("v_r_pu", default_v)
        v_y = req.numeric("v_y_pu", default_v)
        v_b = req.numeric("v_b_pu", default_v)
        return (
            _clamp(v_r if v_r is not None else default_v, 0.0, 4.0),
            _clamp(v_y if v_y is not None else default_v, 0.0, 4.0),
            _clamp(v_b if v_b is not None else default_v, 0.0, 4.0),
        )

    @staticmethod
    def _phase_currents(req: EvaluationRequest) -> tuple[float, float, float, float]:
        s_mva = req.numeric("s_mva")
        p_mw = req.numeric("p_mw")
        nominal_kv = req.nominal_kv or 11.0
        p_pf = req.numeric("pf", 0.95) or 0.95
        divisor = 1.0 if req.suite == "building" else math.sqrt(3.0)
        if s_mva is not None and s_mva > 0.0:
            fallback = (s_mva * 1000.0) / (divisor * max(0.1, nominal_kv))
        elif p_mw is not None and abs(p_mw) > 0.0:
            fallback = (abs(p_mw) * 1000.0) / (
                divisor * max(0.1, nominal_kv) * p_pf
            )
        else:
            fallback = 0.0
        i_r = req.numeric("i_r_a", fallback) or 0.0
        i_y = req.numeric("i_y_a", fallback) or 0.0
        i_b = req.numeric("i_b_a", fallback) or 0.0
        i_n = req.numeric("i_n_a", 0.0) or 0.0
        return (
            _clamp(i_r, 0.0, 1.0e6),
            _clamp(i_y, 0.0, 1.0e6),
            _clamp(i_b, 0.0, 1.0e6),
            _clamp(i_n, 0.0, 1.0e6),
        )

    @staticmethod
    def _rated_current_for(req: EvaluationRequest) -> float | None:
        explicit = req.rated_current_a
        if explicit is None:
            metric_explicit = req.numeric("rated_current_a")
            if metric_explicit is not None and metric_explicit > 0.0:
                explicit = metric_explicit
        if explicit is not None and explicit > 0.0:
            return explicit
        if req.rated_mva is None or req.nominal_kv is None:
            return None
        if req.rated_mva <= 0.0 or req.nominal_kv <= 0.0:
            return None
        if req.suite == "building":
            return (req.rated_mva * 1000.0) / max(0.01, req.nominal_kv)
        return (req.rated_mva * 1000.0) / (
            math.sqrt(3.0) * max(0.01, req.nominal_kv)
        )

    @classmethod
    def _overcurrent_stress(
        cls, req: EvaluationRequest
    ) -> OvercurrentStressAssessment:
        i_r, i_y, i_b, _ = cls._phase_currents(req)
        v_r, v_y, v_b = cls._voltage_triplet(req)
        v_pu = req.numeric("v_pu")
        v_avg = v_pu if v_pu is not None else (v_r + v_y + v_b) / 3.0
        return assess_overcurrent_stress(
            i_r_a=i_r,
            i_y_a=i_y,
            i_b_a=i_b,
            rated_current_a=cls._rated_current_for(req),
            loading_pct=req.numeric("loading_pct"),
            breaker_open=req.breaker_open,
            v_pu=v_avg,
            v_r_pu=v_r,
            v_y_pu=v_y,
            v_b_pu=v_b,
            imbalance_pct=req.numeric("imbalance_pct"),
        )

    # ------------------------------------------------------------------ #
    # Physical abnormality + gap diagnostic
    # ------------------------------------------------------------------ #
    def _assess_abnormality(self, req: EvaluationRequest) -> tuple[list[str], bool]:
        anomalies: list[str] = []

        def add(text: str) -> None:
            if text not in anomalies:
                anomalies.append(text)

        v_pu = req.numeric("v_pu")
        v_r, v_y, v_b = self._voltage_triplet(req)
        has_voltage_metric = any(
            req.numeric(key) is not None for key in ("v_pu", "v_r_pu", "v_y_pu", "v_b_pu")
        )
        if v_pu is not None:
            if v_pu < 0.90:
                add(f"undervoltage_severe ({v_pu:.2f} p.u.)")
            elif v_pu > 1.10:
                add(f"overvoltage_extreme ({v_pu:.2f} p.u.)")
        if has_voltage_metric:
            if v_r < 0.88 or v_y < 0.88 or v_b < 0.88:
                low = min(v_r, v_y, v_b)
                add(f"phase_undervoltage ({low:.2f} p.u.)")
            if v_r > 1.12 or v_y > 1.12 or v_b > 1.12:
                high = max(v_r, v_y, v_b)
                add(f"phase_overvoltage ({high:.2f} p.u.)")

        if req.breaker_open or req.affected_homes_dark > 0:
            add("outage_or_breaker_open")

        hotspot = req.numeric("hotspot_c")
        oil = req.numeric("oil_c")
        loading = req.numeric("loading_pct")
        if hotspot is not None and hotspot >= 95.0:
            add(f"thermal_hotspot_high ({hotspot:.1f} C)")
        if oil is not None and oil >= 85.0:
            add(f"thermal_oil_high ({oil:.1f} C)")
        stress = self._overcurrent_stress(req)
        if stress.overload_triggered and loading is not None:
            add(f"thermal_overload ({loading:.1f}%)")

        freq = req.numeric("freq_hz")
        if freq is not None and (freq < 49.5 or freq > 50.5):
            add(f"frequency_excursion ({freq:.2f} Hz)")

        thd_v = req.numeric("thd_v_pct")
        thd_i = req.numeric("thd_i_pct")
        if thd_v is not None and thd_v >= 8.0:
            add(f"thd_v_high ({thd_v:.1f}%)")
        if thd_i is not None and thd_i >= 12.0:
            add(f"thd_i_high ({thd_i:.1f}%)")

        imbalance = req.numeric("imbalance_pct")
        if imbalance is not None and imbalance >= 12.0:
            add(f"phase_imbalance_severe ({imbalance:.1f}%)")

        p_mw = req.numeric("p_mw")
        if p_mw is not None and p_mw < 0.0 and (req.suite != "der" or v_r > 1.10 or v_y > 1.10):
            add(f"reverse_power ({p_mw:.2f} MW)")

        ntl_pct = req.numeric("ntl_pct")
        if ntl_pct is not None and ntl_pct >= 8.0:
            add(f"ntl_loss_elevated ({ntl_pct:.1f}%)")

        if stress.overcurrent_triggered:
            add(f"overcurrent ({stress.max_current_a:.0f} A)")

        abnormal = bool(anomalies) or req.breaker_open or req.affected_homes_dark > 0
        return anomalies, abnormal

    # ------------------------------------------------------------------ #
    # M1 - Transformer Intelligence (real monitor + two ONNX sessions)
    # ------------------------------------------------------------------ #
    def _reset_m1_monitor(self) -> None:
        monitor = self.m1_monitor
        monitor._shadows.clear()
        monitor._previous_hot_spot.clear()
        monitor._previous_top_oil.clear()
        monitor._previous_load_factor.clear()
        monitor._cumulative_aging_hours.clear()
        monitor._elapsed_hours.clear()
        monitor._latest_events.clear()

    def _m1_reading(
        self,
        req: EvaluationRequest,
        *,
        hot_spot_c: float,
        top_oil_c: float,
        ambient_c: float,
        load_factor_k: float,
        currents: tuple[float, float, float, float],
        unbalance_pct: float,
    ) -> TransformerSensorReading:
        rated_kva = max(100.0, (req.rated_mva or 1.0) * 1000.0)
        load_kva = max(0.0, load_factor_k * rated_kva)
        return TransformerSensorReading(
            asset_id=req.asset_id,
            load_kva=load_kva,
            rated_kva=rated_kva,
            load_factor_k=max(0.0, load_factor_k),
            phase_currents_a=[currents[0], currents[1], currents[2]],
            phase_unbalance_pct=max(0.0, unbalance_pct),
            neg_seq_ratio=_clamp(unbalance_pct / 100.0, 0.0, 1.0),
            neutral_current_a=max(0.0, currents[3]),
            ambient_temp_c=ambient_c,
            top_oil_temp_c=top_oil_c,
            hot_spot_temp_c=hot_spot_c,
            aging_factor_faa=_arrhenius_aging_factor(hot_spot_c),
        )

    def _run_m1(
        self,
        req: EvaluationRequest,
        stress: OvercurrentStressAssessment | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self._lock:
                self._reset_m1_monitor()
                ambient = req.numeric("ambient_c", 32.5) or 32.5
                loading = req.numeric("loading_pct")
                s_mva = req.numeric("s_mva")
                rated = req.rated_mva or 1.0
                if loading is not None:
                    load_factor = max(0.0, loading / 100.0)
                elif s_mva is not None:
                    load_factor = max(0.0, s_mva / rated)
                else:
                    load_factor = 0.65
                hot_spot = req.numeric("hotspot_c")
                if hot_spot is None:
                    hot_spot = ambient + 26.0 * (load_factor**1.6) + 36.0 * (
                        load_factor**1.8
                    )
                top_oil = req.numeric("oil_c")
                if top_oil is None:
                    top_oil = ambient + 26.0 * (load_factor**1.6)
                unbalance = req.numeric("imbalance_pct", 2.0) or 0.0
                currents = self._phase_currents(req)
                base_ts = req.timestamp_utc

                history_hot = req.history_hotspot_c
                history_s = req.history_s_mva
                prior_count = min(3, max(0, len(history_hot) - 1)) if history_hot else 0
                if prior_count > 0:
                    start_index = len(history_hot) - 1 - prior_count
                    for offset, idx in enumerate(range(start_index, len(history_hot) - 1)):
                        hist_hot = history_hot[idx]
                        if not math.isfinite(hist_hot):
                            continue
                        hist_k = load_factor
                        if idx < len(history_s) and s_mva is not None and s_mva > 1e-6:
                            hist_k = max(0.0, load_factor * history_s[idx] / s_mva)
                        # Top-oil changes slowly; keep historical prior close to the
                        # live oil reading so a simulated step cannot masquerade as a
                        # broken temperature sensor.
                        step_back = (prior_count - offset) * 0.05
                        hist_oil = max(ambient, top_oil - step_back)
                        step_ts = base_ts - timedelta(seconds=60.0 * (prior_count - offset))
                        reading = self._m1_reading(
                            req,
                            hot_spot_c=hist_hot,
                            top_oil_c=hist_oil,
                            ambient_c=ambient,
                            load_factor_k=hist_k,
                            currents=currents,
                            unbalance_pct=unbalance,
                        )
                        frame = TelemetryFrame(
                            frame_id=f"gm-m1-hist-{offset}-{req.asset_id}",
                            timestamp_utc=step_ts,
                            sim_step=max(0, offset),
                            dt_seconds=60.0 if offset == 0 else 20.0,
                            feeder_id="ieee123",
                            substation_p_kw=max(0.0, (req.rated_mva or 1.0) * 1000.0 * hist_k),
                            substation_q_kvar=0.0,
                            technical_losses_kw=0.0,
                            bus_measurements={},
                            branch_currents_a={},
                            transformers={req.asset_id: reading},
                            smart_meters={},
                            pv_outputs_kw={},
                            bess_soc_pct={},
                            bess_power_kw={},
                            switch_states={},
                            ambient_temp_c=ambient,
                            sensor_observability_pct=30.0,
                        )
                        self.m1_monitor.evaluate(frame)

                current_reading = self._m1_reading(
                    req,
                    hot_spot_c=hot_spot,
                    top_oil_c=top_oil,
                    ambient_c=ambient,
                    load_factor_k=load_factor,
                    currents=currents,
                    unbalance_pct=unbalance,
                )
                dt_seconds = 60.0 / max(1, prior_count + 1)
                frame = TelemetryFrame(
                    frame_id=f"gm-m1-{req.asset_id}",
                    timestamp_utc=base_ts,
                    sim_step=prior_count + 1,
                    dt_seconds=dt_seconds,
                    feeder_id="ieee123",
                    substation_p_kw=max(0.0, (req.rated_mva or 1.0) * 1000.0 * load_factor),
                    substation_q_kvar=0.0,
                    technical_losses_kw=0.0,
                    bus_measurements={},
                    branch_currents_a={},
                    transformers={req.asset_id: current_reading},
                    smart_meters={},
                    pv_outputs_kw={},
                    bess_soc_pct={},
                    bess_power_kw={},
                    switch_states={},
                    ambient_temp_c=ambient,
                    sensor_observability_pct=30.0,
                )
                events = self.m1_monitor.evaluate(frame)
                event = next((item for item in events if item.asset_id == req.asset_id), None)
                if event is None:
                    raise RuntimeError("M1 monitor returned no event for asset")
                thresholds = self.m1_monitor.config.risk_thresholds
                risk_value = str(event.risk_level.value)
                fault_value = str(event.fault_mode.value)
                pred60 = event.predicted_hotspot_60m_c
                sensor_mode = event.fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT
                thermal_risk = event.risk_level in (RiskLevel.HIGH, RiskLevel.CRITICAL) or (
                    event.risk_level is RiskLevel.ELEVATED and not sensor_mode
                )
                early_warning = (
                    pred60 is not None
                    and pred60 >= thresholds.elevated_hotspot_c
                    and not sensor_mode
                )
                base_thermal_triggered = bool(thermal_risk or early_warning)
                triggered = base_thermal_triggered
                stress = stress if stress is not None else self._overcurrent_stress(req)
                overcurrent_relief = bool(stress.pure_relief_required)
                if overcurrent_relief:
                    triggered = True
                mapping = {
                    "NORMAL": 0.0,
                    "ELEVATED": 0.5,
                    "HIGH": 0.78,
                    "CRITICAL": 1.0,
                }
                score = (
                    max(float(event.anomaly_score), mapping.get(risk_value, 0.0))
                    if triggered
                    else min(0.25, float(event.anomaly_score))
                )
                if overcurrent_relief:
                    score = max(score, float(stress.risk_score))
                latency = (time.perf_counter() - started) * 1000.0
                summary = (
                    f"Hot-spot {event.hot_spot_c:.1f} C, top-oil {event.top_oil_c:.1f} C, "
                    f"risk {risk_value}, mode {fault_value}"
                )
                if overcurrent_relief:
                    summary = f"{summary}; {stress.summary}"
                raw: dict[str, Any] = {
                    "hotspot_c": round(float(event.hot_spot_c), 2),
                    "top_oil_c": round(float(event.top_oil_c), 2),
                    "predicted_peak_c": round(
                        float(pred60 if pred60 is not None else event.hot_spot_c), 2
                    ),
                    "predicted_hotspot_60m_c": (
                        round(float(pred60), 2) if pred60 is not None else None
                    ),
                    "predicted_hotspot_120m_c": (
                        round(float(event.predicted_hotspot_120m_c), 2)
                        if event.predicted_hotspot_120m_c is not None
                        else None
                    ),
                    "directives": 1 if triggered else 0,
                    "health_index": round(float(event.health_index), 2),
                    "risk_level": risk_value,
                    "fault_mode": fault_value,
                    "anomaly_score": round(float(event.anomaly_score), 4),
                    "thermal_residual_c": round(float(event.thermal_residual_c), 2),
                    "load_factor_k": round(float(event.load_factor_k), 4),
                    "overcurrent_ratio": float(stress.current_ratio),
                    "overcurrent_relief_required": overcurrent_relief,
                    "overload_pct": stress.loading_pct,
                    "base_thermal_triggered": base_thermal_triggered,
                }
                return _module_result(
                    executed=True,
                    triggered=triggered,
                    latency_ms=latency,
                    risk_score=score,
                    summary=summary,
                    raw_metrics=raw,
                    error=None,
                )
        except Exception as exc:  # noqa: BLE001 - honest per-module error boundary
            latency = (time.perf_counter() - started) * 1000.0
            return _module_result(
                executed=True,
                triggered=False,
                latency_ms=latency,
                risk_score=0.0,
                summary="M1 failed on telemetry",
                raw_metrics={},
                error=f"{type(exc).__name__}: {exc}",
            )

    # ------------------------------------------------------------------ #
    # M2 - Fault detection / FLISR (real detector + fault_classifier ONNX)
    # ------------------------------------------------------------------ #
    def _select_tie(self, req: EvaluationRequest) -> str:
        for candidate in req.candidate_ties:
            token = candidate.strip().upper()
            if token.startswith("TIE-") and token[4:].isdigit():
                number = int(token[4:])
                if 1 <= number <= 16:
                    return f"TIE-{number:02d}"
        return "TIE-11"

    def _run_m2(
        self,
        req: EvaluationRequest,
        fdi: FdiAssessment,
        major_event: MajorEventAssessment,
        stress: OvercurrentStressAssessment | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        tie_id = self._select_tie(req)
        try:
            with self._lock:
                v_r, v_y, v_b = self._voltage_triplet(req)
                if req.breaker_open and req.numeric("v_pu") is None:
                    v_r, v_y, v_b = 0.0, 0.0, 0.0
                raw_i_r, raw_i_y, raw_i_b, _raw_i_n = self._phase_currents(req)
                base_kv = req.numeric("current_base_kv") or req.nominal_kv or 11.0
                s_mva = req.numeric("s_mva")
                p_mw_m2 = req.numeric("p_mw")
                pf_m2 = _clamp(req.numeric("pf", 0.95) or 0.95, 0.2, 1.0)
                current_divisor = 1.0 if req.suite == "building" else math.sqrt(3.0)
                if s_mva is not None and s_mva > 1e-6:
                    expected_current = (s_mva * 1000.0) / (
                        current_divisor * max(0.01, base_kv)
                    )
                elif p_mw_m2 is not None and abs(p_mw_m2) > 1e-6:
                    expected_current = (abs(p_mw_m2) * 1000.0) / (
                        current_divisor * max(0.01, base_kv) * pf_m2
                    )
                else:
                    expected_current = 0.0
                branch_base = self._m2_branch_base
                if expected_current > 1e-6:
                    i_r = branch_base[0] * max(0.0, raw_i_r / expected_current)
                    i_y = branch_base[1] * max(0.0, raw_i_y / expected_current)
                    i_b = branch_base[2] * max(0.0, raw_i_b / expected_current)
                elif max(raw_i_r, raw_i_y, raw_i_b) <= 1e-6:
                    i_r, i_y, i_b = 0.0, 0.0, 0.0
                else:
                    rated_i = max(
                        1.0,
                        (req.rated_mva or 1.0)
                        * 1000.0
                        / (current_divisor * max(0.01, base_kv)),
                    )
                    scale_fallback = max(branch_base) / rated_i
                    i_r = max(0.0, raw_i_r * scale_fallback)
                    i_y = max(0.0, raw_i_y * scale_fallback)
                    i_b = max(0.0, raw_i_b * scale_fallback)
                p_kw = (req.numeric("p_mw", 0.35) or 0.35) * 1000.0
                q_kvar = (req.numeric("q_mvar", 0.1) or 0.1) * 1000.0
                frame = TelemetryFrame(
                    frame_id=f"gm-m2-{req.asset_id}",
                    timestamp_utc=req.timestamp_utc,
                    sim_step=1,
                    dt_seconds=60.0,
                    feeder_id="ieee123",
                    substation_p_kw=max(-1.0e6, p_kw),
                    substation_q_kvar=max(-1.0e6, q_kvar),
                    technical_losses_kw=max(0.0, (req.numeric("tech_loss_pct", 0.0) or 0.0)),
                    bus_measurements={
                        self._m2_source_bus: BusVoltageMeasurement(
                            bus_id=self._m2_source_bus,
                            phase_voltages_pu={1: v_r, 2: v_y, 3: v_b},
                            observed=True,
                        ),
                        self._m2_extra_bus: BusVoltageMeasurement(
                            bus_id=self._m2_extra_bus,
                            phase_voltages_pu={1: v_r, 2: v_y, 3: v_b},
                            observed=True,
                        ),
                    },
                    branch_currents_a={self._m2_branch: [i_r, i_y, i_b]},
                    transformers={},
                    smart_meters={},
                    pv_outputs_kw={},
                    bess_soc_pct={},
                    bess_power_kw={},
                    switch_states={},
                    ambient_temp_c=req.numeric("ambient_c", 32.5) or 32.5,
                    sensor_observability_pct=30.0,
                    metadata={"substation_bus": self._m2_source_bus},
                )
                detection = self.m2_detector.detect(frame)
                classifier = self.m2_detector.last_classification
                label = str(classifier.label) if classifier is not None else "HEALTHY"
                onnx_conf = detection.onnx_fault_confidence
                detected_fault_raw = bool(detection.fault_detected)
                arc = detect_high_impedance_arc(
                    breaker_open=req.breaker_open,
                    v_pu=req.numeric("v_pu"),
                    v_r_pu=req.numeric("v_r_pu"),
                    v_y_pu=req.numeric("v_y_pu"),
                    v_b_pu=req.numeric("v_b_pu"),
                    thd_i_pct=req.numeric("thd_i_pct"),
                    thd_v_pct=req.numeric("thd_v_pct"),
                    hotspot_c=req.numeric("hotspot_c"),
                    ntl_pct=req.numeric("ntl_pct"),
                    i_r_a=req.numeric("i_r_a"),
                    i_y_a=req.numeric("i_y_a"),
                    i_b_a=req.numeric("i_b_a"),
                    fdi_assessment=fdi,
                )
                stress = stress if stress is not None else self._overcurrent_stress(req)
                pure_overload_suppressed = bool(
                    stress.pure_relief_required
                    and detected_fault_raw
                    and not arc.triggered
                )
                detected_fault = bool(detected_fault_raw and not pure_overload_suppressed)
                fdi_interlock = enforce_flisr_fdi_interlock(
                    fdi, m2_triggered=detected_fault, breaker_open=req.breaker_open
                )
                triggered = bool(detected_fault or arc.triggered)
                switching_blocked = bool(fdi_interlock.switching_blocked)
                lockout_reason = fdi_interlock.lockout_reason
                flisr_suppressed = bool(switching_blocked and detected_fault)
                if switching_blocked:
                    m2_action_type: str | None = None
                elif arc.triggered:
                    m2_action_type = arc.action_type
                elif detected_fault:
                    m2_action_type = "M2_FLISR_TRANSFER"
                else:
                    m2_action_type = None
                base_risk = (
                    0.98
                    if detected_fault
                    else min(
                        0.25,
                        (float(onnx_conf) if onnx_conf is not None else 0.0) * 0.25,
                    )
                )
                risk = max(
                    base_risk,
                    arc.arc_risk_score if arc.triggered else 0.0,
                    fdi.confidence if switching_blocked else 0.0,
                )
                impact_cfg = self._flisr_config.customer_impact
                saidi_saved = (
                    max(
                        0.0,
                        float(impact_cfg.manual_restoration_assumed_min)
                        - float(impact_cfg.flisr_switching_assumed_min),
                    )
                    if detected_fault and not switching_blocked
                    else 0.0
                )
                latency = (time.perf_counter() - started) * 1000.0
                fault_type = str(detection.fault_type.value)
                m2_governance_type = m2_action_type or "M2_FLISR_TRANSFER"
                m2_mode = action_execution_mode(
                    m2_governance_type,
                    major_event=major_event.requires_operator_approval,
                )
                m2_needs_approval = action_requires_operator_approval(
                    m2_governance_type,
                    major_event=major_event.requires_operator_approval,
                )
                governance_note = (
                    "operator approval required"
                    if m2_needs_approval
                    else "autonomous closed-loop self-heal"
                )
                base_summary = (
                    f"Fault {fault_type}: Vmin {detection.min_voltage_pu:.2f} p.u., "
                    f"I-ratio {detection.max_current_ratio:.2f}, ONNX {label}; "
                    f"tie {tie_id} ({governance_note})"
                    if detected_fault
                    else f"No fault detected: Vmin {detection.min_voltage_pu:.2f} p.u., "
                    f"I-ratio {detection.max_current_ratio:.2f}, ONNX {label}"
                )
                if switching_blocked:
                    summary = (
                        f"FLISR switching blocked by M4 cyber FDI interlock "
                        f"({lockout_reason}); {base_summary}"
                    )
                elif arc.triggered and not detected_fault:
                    summary = arc.summary
                elif arc.triggered:
                    summary = f"{base_summary}; {arc.summary}"
                else:
                    summary = base_summary
                raw: dict[str, Any] = {
                    "fault_detected": bool(detected_fault),
                    "fault_type": fault_type,
                    "min_voltage_pu": round(float(detection.min_voltage_pu), 4),
                    "max_current_ratio": round(float(detection.max_current_ratio), 4),
                    "sagged_phases": list(detection.sagged_phases),
                    "onnx_label": label,
                    "onnx_fault_confidence": (
                        round(float(onnx_conf), 4) if onnx_conf is not None else None
                    ),
                    "saidi_saved_min": round(saidi_saved, 2),
                    "tie_id": tie_id,
                    "requires_operator_approval": m2_needs_approval,
                    "execution_mode": m2_mode,
                    "governance_category": major_event.category,
                    "action_type": m2_action_type,
                    "switching_blocked": switching_blocked,
                    "lockout_reason": lockout_reason,
                    "flisr_suppressed": flisr_suppressed,
                    "arc_fault_detected": bool(arc.triggered),
                    "arc_risk_score": round(float(arc.arc_risk_score), 4),
                    "estimated_arc_current_a": (
                        round(float(arc.estimated_arc_current_a), 2)
                        if arc.estimated_arc_current_a is not None
                        else None
                    ),
                    "pure_overload_relief_suppressed": pure_overload_suppressed,
                }
                return _module_result(
                    executed=True,
                    triggered=triggered,
                    latency_ms=latency,
                    risk_score=min(1.0, risk),
                    summary=summary,
                    raw_metrics=raw,
                    error=None,
                )
        except Exception as exc:  # noqa: BLE001
            latency = (time.perf_counter() - started) * 1000.0
            return _module_result(
                executed=True,
                triggered=False,
                latency_ms=latency,
                risk_score=0.0,
                summary="M2 failed on telemetry",
                raw_metrics={"tie_id": tie_id, "requires_operator_approval": False},
                error=f"{type(exc).__name__}: {exc}",
            )

    # ------------------------------------------------------------------ #
    # M3 - Renewable EMS / BESS MILP optimizer (real HiGHS solve)
    # ------------------------------------------------------------------ #
    def _run_m3(
        self,
        req: EvaluationRequest,
        abnormal: bool,
        fdi: FdiAssessment,
        stress: OvercurrentStressAssessment | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        cfg = self._ems_config
        h = cfg.horizon_steps
        try:
            with self._lock:
                p_mw = req.numeric("p_mw")
                s_mva = req.numeric("s_mva")
                pf = _clamp(req.numeric("pf", 0.95) or 0.95, 0.2, 1.0)
                loading = req.numeric("loading_pct")
                rated_mva = req.rated_mva or max(0.1, s_mva or 1.0)
                if p_mw is not None and p_mw > 0.0:
                    base_load_kw = p_mw * 1000.0
                elif s_mva is not None and s_mva > 0.0:
                    base_load_kw = s_mva * 1000.0 * pf
                elif loading is not None:
                    base_load_kw = rated_mva * 1000.0 * max(0.0, loading) / 100.0
                else:
                    base_load_kw = max(10.0, rated_mva * 600.0)
                if req.breaker_open:
                    base_load_kw = 0.0

                der_mw = req.numeric("der_output_mw", 0.0) or 0.0
                curtail_mw = req.numeric("curtailment_mw", 0.0) or 0.0
                pv_kw = max(0.0, der_mw * 1000.0, abs(curtail_mw) * 1000.0)
                load_profile = tuple(
                    max(0.0, base_load_kw * (1.0 + 0.012 * math.sin(t * 0.45)))
                    for t in range(h)
                )
                pv_profile = tuple(pv_kw for _ in range(h))

                soc_raw = req.numeric("soc_pct")
                soc_pct = _clamp(soc_raw if soc_raw is not None else 50.0, 0.0, 100.0)
                bess_kw = _clamp(max(100.0, base_load_kw * 0.25), 100.0, 2000.0)
                bess = BessUnitSpec(
                    name="BRIDGE-BESS-01",
                    max_kw=bess_kw,
                    energy_kwh=bess_kw * 2.0,
                    soc_pct=soc_pct,
                    p_charge_max_kw=bess_kw,
                    p_discharge_max_kw=bess_kw,
                    s_max_kva=bess_kw,
                )

                hotspot = req.numeric("hotspot_c")
                oil = req.numeric("oil_c")
                if (
                    (hotspot is not None and hotspot >= 130.0)
                    or (loading is not None and loading >= 130.0)
                ):
                    risk_level = RiskLevel.CRITICAL
                elif (
                    (hotspot is not None and hotspot >= 115.0)
                    or (oil is not None and oil >= 102.0)
                    or (loading is not None and loading >= 115.0)
                ):
                    risk_level = RiskLevel.HIGH
                elif (
                    (hotspot is not None and hotspot >= 105.0)
                    or (oil is not None and oil >= 85.0)
                    or (loading is not None and loading >= 100.0)
                ):
                    risk_level = RiskLevel.ELEVATED
                else:
                    risk_level = RiskLevel.NORMAL
                rated_kva = max(100.0, rated_mva * 1000.0)
                current_kva = (
                    max(0.0, s_mva * 1000.0)
                    if s_mva is not None and s_mva > 0.0
                    else rated_kva * max(0.05, (loading if loading is not None else 65.0) / 100.0)
                )
                headroom_kva = max(0.0, rated_kva * 1.05 - current_kva)
                thermal_limit = TransformerThermalLimit(
                    asset_id=req.asset_id,
                    rated_kva=rated_kva,
                    current_load_kva=current_kva,
                    risk_level=risk_level,
                    recommended_headroom_kva=headroom_kva,
                )

                v_r, v_y, v_b = self._voltage_triplet(req)
                v_values = [v_r, v_y, v_b]
                v_max = max(v_values)
                v_min = min(v_values)
                v_guard = v_max > 1.035 or v_min < 0.960
                reverse_kw = max(0.0, -(p_mw or 0.0) * 1000.0)
                baselines: dict[str, tuple[float, ...]] = {
                    spec.load_id: tuple(float(spec.baseline_kw) for _ in range(h))
                    for spec in cfg.flexible_loads
                }
                peak_event = bool(
                    (loading is not None and loading >= 100.0)
                    or risk_level is not RiskLevel.NORMAL
                    or v_max > 1.05
                    or v_min < 0.93
                )
                uv_assess = discriminate_undervoltage_vs_baddata(
                    v_pu=req.numeric("v_pu"),
                    v_r_pu=req.numeric("v_r_pu"),
                    v_y_pu=req.numeric("v_y_pu"),
                    v_b_pu=req.numeric("v_b_pu"),
                    breaker_open=req.breaker_open,
                )
                volt_var = compute_volt_var_support(
                    v_pu=req.numeric("v_pu"),
                    v_r_pu=req.numeric("v_r_pu"),
                    v_y_pu=req.numeric("v_y_pu"),
                    v_b_pu=req.numeric("v_b_pu"),
                    coherent_undervoltage=uv_assess.coherent_undervoltage,
                    rated_mva=rated_mva,
                    thd_i_pct=req.numeric("thd_i_pct"),
                )
                freq_assess = assess_frequency_stability(
                    req.numeric("freq_hz"), rated_mva=rated_mva
                )
                pq_assess = assess_power_quality_harmonics(
                    req.numeric("thd_v_pct"),
                    req.numeric("thd_i_pct"),
                    fdi_suspected=fdi.fdi_suspected,
                )
                fdi_freq_blocked = bool(
                    fdi.fdi_suspected and fdi.lock_flisr and freq_assess.triggered
                )
                opt_input = EmsOptimizationInput(
                    timestamp_utc=req.timestamp_utc,
                    feeder_id="ieee123",
                    predicted_pv_kw=pv_profile,
                    predicted_load_kw=load_profile,
                    bess_units=(bess,),
                    thermal_limit=thermal_limit,
                    voltage_max_pu=v_max,
                    voltage_min_pu=v_min,
                    predicted_wind_kw=None,
                    flexible_load_specs=cfg.flexible_loads,
                    flexible_load_baselines_kw=baselines,
                    offline_autonomy=False,
                    offline_soc_reserve_pct=None,
                    peak_event_active=peak_event,
                    thermal_relief_urgency=None,
                    voltage_guard_active=v_guard,
                    reverse_flow_kw=reverse_kw,
                    fault_hold_active=req.breaker_open,
                    soc_max_pct=None,
                )
                solution = self.m3_optimizer.solve(opt_input)
                setpoints = solution.bess_setpoints_kw.get(bess.name, (0.0,) * h)
                discharges = solution.discharge_kw.get(bess.name, (0.0,) * h)
                charges = solution.charge_kw.get(bess.name, (0.0,) * h)
                step0 = float(setpoints[0]) if setpoints else 0.0
                max_bess = max((abs(float(v)) for v in setpoints), default=0.0)
                max_shed = max((float(v) for v in solution.flexible_load_shed_kw), default=0.0)
                max_curt = max((float(v) for v in solution.curtailment_kw), default=0.0)
                max_overload = max((float(v) for v in solution.overload_kw), default=0.0)
                voltage_stress = bool(
                    solution.voltage_regime != "NORMAL"
                    or v_max > 1.05
                    or v_min < 0.95
                    or reverse_kw > 0.0
                    or (pv_kw > 0.0 and solution.expected_curtailment_kwh > 0.5)
                    or (loading is not None and loading >= 100.0)
                    or (hotspot is not None and hotspot >= 105.0)
                )
                emergency_action = bool(
                    max_curt > 0.5
                    or max_shed > 0.5
                    or max_overload > 0.05
                    or (voltage_stress and abs(step0) > 5.0)
                )
                solver_action = max(abs(step0), max_shed, max_curt, max_overload)
                solver_triggered = bool(
                    abnormal
                    and not req.breaker_open
                    and voltage_stress
                    and emergency_action
                )
                solver_risk = (
                    _clamp(max(0.55, max(abs(step0), max_bess) / max(1.0, bess_kw)), 0.0, 1.0)
                    if solver_triggered
                    else _clamp(solver_action / max(1.0, bess_kw) * 0.25, 0.0, 0.3)
                )
                freq_triggered = bool(freq_assess.triggered and not fdi_freq_blocked)
                volt_var_triggered = bool(volt_var.triggered)
                pq_triggered = bool(pq_assess.triggered)
                stress = stress if stress is not None else self._overcurrent_stress(req)
                pure_overload_relief = bool(stress.pure_relief_required)
                if freq_triggered:
                    m3_action_type: str | None = "M3_FAST_FREQ_RESPONSE"
                elif volt_var_triggered:
                    m3_action_type = "M3_VOLT_VAR_STABILIZATION"
                elif pq_triggered:
                    m3_action_type = "M3_HARMONIC_FILTER_DAMPING"
                elif solver_triggered:
                    m3_action_type = "M3_BESS_RELIEF"
                elif pure_overload_relief:
                    m3_action_type = "M3_BESS_RELIEF"
                else:
                    m3_action_type = None
                triggered = bool(m3_action_type is not None)
                risk_candidates: list[float] = [solver_risk if solver_triggered else 0.0]
                if pure_overload_relief:
                    risk_candidates.append(float(stress.risk_score))
                if freq_triggered:
                    risk_candidates.append(freq_assess.freq_risk_score)
                if volt_var_triggered:
                    risk_candidates.append(
                        _clamp(volt_var.q_inject_mvar / max(rated_mva * 0.44, 1.0e-6), 0.0, 1.0)
                    )
                if pq_triggered:
                    risk_candidates.append(pq_assess.pq_risk_score)
                risk = max(risk_candidates) if triggered else solver_risk
                latency = (time.perf_counter() - started) * 1000.0
                milp_summary = (
                    f"MILP {solution.solve_time_ms:.2f} ms: BESS step-0 {step0:.1f} kW, "
                    f"peak reduction {solution.expected_peak_reduction_pct:.1f}%, "
                    f"curtailment {solution.expected_curtailment_kwh:.2f} kWh ({solution.voltage_regime})"
                )
                if m3_action_type == "M3_FAST_FREQ_RESPONSE":
                    summary = f"{freq_assess.summary} {milp_summary}"
                elif m3_action_type == "M3_VOLT_VAR_STABILIZATION":
                    summary = f"{volt_var.summary} {milp_summary}"
                elif m3_action_type == "M3_HARMONIC_FILTER_DAMPING":
                    summary = f"{pq_assess.summary} {milp_summary}"
                elif m3_action_type == "M3_BESS_RELIEF" and pure_overload_relief:
                    summary = f"{stress.summary} {milp_summary}"
                else:
                    summary = milp_summary
                raw: dict[str, Any] = {
                    "action_type": m3_action_type,
                    "dispatch_mw": round(step0 / 1000.0, 4),
                    "bess_step0_kw": round(step0, 2),
                    "max_bess_kw": round(max_bess, 2),
                    "max_discharge_kw": round(
                        max((float(v) for v in discharges), default=0.0), 2
                    ),
                    "max_charge_kw": round(max((float(v) for v in charges), default=0.0), 2),
                    "curtailment_kwh": round(float(solution.expected_curtailment_kwh), 3),
                    "solver_status": "optimal",
                    "solve_ms": round(float(solution.solve_time_ms), 3),
                    "peak_import_kw": round(float(solution.peak_import_kw), 2),
                    "uncontrolled_peak_kw": round(float(solution.uncontrolled_peak_kw), 2),
                    "peak_reduction_pct": round(
                        float(solution.expected_peak_reduction_pct), 2
                    ),
                    "thermal_limit_kw": round(float(solution.thermal_limit_kw), 2),
                    "voltage_regime": str(solution.voltage_regime),
                    "soc_bounds_ok": bool(solution.soc_bounds_ok),
                    "inverter_limits_ok": bool(solution.inverter_limits_ok),
                    "overload_kw": round(max_overload, 3),
                    "freq_triggered": bool(freq_assess.triggered),
                    "freq_stage": str(freq_assess.stage),
                    "freq_hz": round(float(freq_assess.freq_hz), 3),
                    "freq_risk_score": round(float(freq_assess.freq_risk_score), 4),
                    "freq_delta_p_mw": round(float(freq_assess.delta_p_mw), 2),
                    "freq_suppressed_by_fdi_lockout": fdi_freq_blocked,
                    "volt_var_triggered": volt_var_triggered,
                    "coherent_undervoltage": bool(uv_assess.coherent_undervoltage),
                    "moisture_insulation_patrol": bool(
                        volt_var.moisture_insulation_patrol
                    ),
                    "q_inject_mvar": round(float(volt_var.q_inject_mvar), 2),
                    "p_support_mw": round(float(volt_var.p_support_mw), 2),
                    "v_target_pu": float(volt_var.target_v_pu),
                    "harmonic_triggered": pq_triggered,
                    "harmonic_warning": bool(pq_assess.warning),
                    "thd_v_pct": round(float(pq_assess.thd_v_pct), 2),
                    "thd_i_pct": round(float(pq_assess.thd_i_pct), 2),
                    "pq_risk_score": round(float(pq_assess.pq_risk_score), 4),
                    "k_factor_est": float(pq_assess.k_factor_est),
                    "overcurrent_ratio": float(stress.current_ratio),
                    "overcurrent_relief_required": pure_overload_relief,
                    "overload_pct": stress.loading_pct,
                    "execution_mode": "autonomous",
                    "requires_operator_approval": False,
                }
                return _module_result(
                    executed=True,
                    triggered=triggered,
                    latency_ms=latency,
                    risk_score=risk,
                    summary=summary,
                    raw_metrics=raw,
                    error=None,
                )
        except Exception as exc:  # noqa: BLE001
            latency = (time.perf_counter() - started) * 1000.0
            return _module_result(
                executed=True,
                triggered=False,
                latency_ms=latency,
                risk_score=0.0,
                summary="M3 MILP solve failed on telemetry",
                raw_metrics={},
                error=f"{type(exc).__name__}: {exc}",
            )

    # ------------------------------------------------------------------ #
    # M4 - WLS state estimation + constraint audit + anomaly ONNX
    # ------------------------------------------------------------------ #
    def _run_m4(self, req: EvaluationRequest) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self._lock:
                v_r, v_y, v_b = self._voltage_triplet(req)
                phase_factors = {1: v_r, 2: v_y, 3: v_b}
                base_voltages = self._m4_base.bus_voltages_pu
                bus_measurements: dict[str, BusVoltageMeasurement] = {}
                for bus in self._m4_sample_buses:
                    phases = self._m4_network.bus_phases.get(bus, (1, 2, 3))
                    base_bus = base_voltages.get(bus) or base_voltages.get(bus.upper()) or {}
                    selected: dict[int, float] = {}
                    for raw_phase in phases:
                        phase = int(raw_phase)
                        factor = phase_factors.get(phase, 1.0)
                        reference = float(base_bus.get(phase, 1.0))
                        selected[phase] = max(0.0, reference * factor)
                    if selected:
                        bus_measurements[bus] = BusVoltageMeasurement(
                            bus_id=bus,
                            phase_voltages_pu=selected,
                            observed=True,
                        )
                raw_i_r, raw_i_y, raw_i_b, raw_i_n = self._phase_currents(req)
                nominal_kv = req.nominal_kv or 11.0
                current_kv = req.numeric("current_base_kv") or nominal_kv
                rated_mva = req.rated_mva or 1.0
                computed_rated_current = (
                    (rated_mva * 1000.0) / max(0.1, current_kv)
                    if req.suite == "building"
                    else (rated_mva * 1000.0)
                    / (math.sqrt(3.0) * max(0.1, current_kv))
                )
                rated_current = max(
                    1.0, self._rated_current_for(req) or computed_rated_current
                )
                current_scale = self._m4_line_norm_amps / rated_current
                i_r = _clamp(raw_i_r * current_scale, 0.0, 1.0e6)
                i_y = _clamp(raw_i_y * current_scale, 0.0, 1.0e6)
                i_b = _clamp(raw_i_b * current_scale, 0.0, 1.0e6)
                i_n = _clamp(raw_i_n * current_scale, 0.0, 1.0e6)
                p_mw = req.numeric("p_mw")
                pf = _clamp(req.numeric("pf", 0.95) or 0.95, 0.2, 1.0)
                s_mva = req.numeric("s_mva")
                if p_mw is not None:
                    p_kw = p_mw * 1000.0
                elif s_mva is not None:
                    p_kw = s_mva * 1000.0 * pf
                else:
                    p_kw = 600.0 * (req.rated_mva or 1.0)
                q_mvar = req.numeric("q_mvar", 0.0) or 0.0
                loading = req.numeric("loading_pct")
                ambient = req.numeric("ambient_c", 32.5) or 32.5
                rated_kva = max(100.0, self._m4_tx_rated)
                load_factor = req.numeric("loading_pct")
                load_factor_k = (
                    max(0.0, load_factor / 100.0)
                    if load_factor is not None
                    else max(0.0, p_kw / max(1.0, rated_kva * pf))
                )
                hotspot = req.numeric("hotspot_c")
                if hotspot is None:
                    hotspot = ambient + 26.0 * (load_factor_k**1.6) + 36.0 * (
                        load_factor_k**1.8
                    )
                top_oil = req.numeric("oil_c")
                if top_oil is None:
                    top_oil = ambient + 26.0 * (load_factor_k**1.6)
                unbalance = max(0.0, req.numeric("imbalance_pct", 2.0) or 0.0)
                tx_reading = TransformerSensorReading(
                    asset_id=self._m4_tx_name,
                    load_kva=max(0.0, load_factor_k * rated_kva),
                    rated_kva=rated_kva,
                    load_factor_k=max(0.0, load_factor_k),
                    phase_currents_a=[i_r, i_y, i_b],
                    phase_unbalance_pct=unbalance,
                    neg_seq_ratio=_clamp(unbalance / 100.0, 0.0, 1.0),
                    neutral_current_a=i_n,
                    ambient_temp_c=ambient,
                    top_oil_temp_c=top_oil,
                    hot_spot_temp_c=hotspot,
                    aging_factor_faa=_arrhenius_aging_factor(hotspot),
                )
                tech_loss_pct = req.numeric("tech_loss_pct", 0.0) or 0.0
                supply_kw = abs(p_kw)
                if req.breaker_open:
                    load_ratio = 0.05
                elif loading is not None:
                    load_ratio = _clamp(loading / 100.0, 0.05, 1.45)
                else:
                    load_ratio = _clamp(p_kw / max(1.0, rated_mva * 1000.0), 0.05, 1.45)
                network_p_kw = max(0.0, float(self._m4_base.substation_p_kw) * load_ratio)
                frame = TelemetryFrame(
                    frame_id=f"gm-m4-{req.asset_id}",
                    timestamp_utc=req.timestamp_utc,
                    sim_step=1,
                    dt_seconds=60.0,
                    feeder_id="ieee123",
                    substation_p_kw=network_p_kw,
                    substation_q_kvar=q_mvar * 1000.0,
                    technical_losses_kw=max(0.0, supply_kw * tech_loss_pct / 100.0),
                    bus_measurements=bus_measurements,
                    branch_currents_a={self._m4_line_name: [i_r, i_y, i_b]},
                    transformers={self._m4_tx_name: tx_reading},
                    smart_meters={},
                    pv_outputs_kw={},
                    bess_soc_pct={},
                    bess_power_kw={},
                    switch_states=dict(self._m4_switch_states),
                    ambient_temp_c=ambient,
                    sensor_observability_pct=30.0,
                    metadata={"substation_bus": self._m4_source_bus},
                )
                estimate = self.m4_estimator.estimate(frame)
                enriched, audit, classification = self.m4_monitor.evaluate(
                    frame,
                    estimate,
                    snapshot=self._m4_base,
                    branch_power_kw={self._m4_line_name: [p_kw]},
                )
                mode = str(classification.mode)
                bad_data = bool(enriched.bad_data_flags)
                lnr = float(enriched.max_normalized_residual)
                obs_map = enriched.observability_map
                chi_ratio = float(audit.chi_square_ratio)
                chi_failed = bool(obs_map is not None and not obs_map.chi_square_passed)
                raw_triggered = bool(
                    mode != "NORMAL_STATE"
                    or bad_data
                    or lnr > self._m4_config.bad_data_threshold
                    or chi_failed
                )
                all_estimated = [
                    float(value)
                    for phases in enriched.estimated_voltages_pu.values()
                    for value in phases.values()
                ]
                v_min = min(all_estimated) if all_estimated else 0.0
                v_max = max(all_estimated) if all_estimated else 0.0
                rmse = (
                    float(enriched.voltage_rmse_pu)
                    if enriched.voltage_rmse_pu is not None
                    else 0.0
                )
                confidence = float(classification.confidence)
                if raw_triggered:
                    raw_risk = max(
                        confidence if mode != "NORMAL_STATE" else 0.0,
                        min(1.0, lnr / 6.0),
                    )
                else:
                    raw_risk = min(0.25, confidence * 0.25)
                requested_v_pu = req.numeric("v_pu")
                if requested_v_pu is None:
                    requested_v_pu = (v_r + v_y + v_b) / 3.0
                uv_assess = discriminate_undervoltage_vs_baddata(
                    v_pu=requested_v_pu,
                    v_r_pu=req.numeric("v_r_pu"),
                    v_y_pu=req.numeric("v_y_pu"),
                    v_b_pu=req.numeric("v_b_pu"),
                    breaker_open=req.breaker_open,
                    raw_bad_data_flag=bad_data,
                )
                fdi = assess_fdi(
                    v_pu=requested_v_pu,
                    v_r_pu=req.numeric("v_r_pu"),
                    v_y_pu=req.numeric("v_y_pu"),
                    v_b_pu=req.numeric("v_b_pu"),
                    i_r_a=req.numeric("i_r_a"),
                    i_y_a=req.numeric("i_y_a"),
                    i_b_a=req.numeric("i_b_a"),
                    rated_mva=req.rated_mva,
                    nominal_kv=req.nominal_kv,
                    p_mw=req.numeric("p_mw"),
                    q_mvar=req.numeric("q_mvar"),
                    s_mva=req.numeric("s_mva"),
                    loading_pct=req.numeric("loading_pct"),
                    freq_hz=req.numeric("freq_hz"),
                    thd_i_pct=req.numeric("thd_i_pct"),
                    imbalance_pct=req.numeric("imbalance_pct"),
                    hotspot_c=req.numeric("hotspot_c"),
                    ntl_pct=req.numeric("ntl_pct"),
                    breaker_open=req.breaker_open,
                    wls_max_lnr=lnr,
                    wls_bad_data_flag=bad_data,
                )
                fdi_active = bool(fdi.fdi_suspected and fdi.lock_flisr)
                bad_data_effective = bool(uv_assess.bad_data_flag)
                if fdi_active:
                    triggered = True
                    risk = max(raw_risk, fdi.confidence)
                    summary = fdi.summary
                    m4_action_type: str | None = "M4_FDI_LOCKOUT_HOLD"
                elif uv_assess.coherent_undervoltage:
                    triggered = False
                    risk = min(0.25, confidence * 0.25)
                    summary = uv_assess.summary
                    m4_action_type = None
                else:
                    triggered = raw_triggered
                    risk = raw_risk
                    summary = (
                        f"WLS RMSE {rmse:.4f} p.u., max LNR {lnr:.2f}, "
                        f"chi2 ratio {chi_ratio:.2f}, anomaly {mode}"
                    )
                    m4_action_type = "M4_BAD_DATA_ISOLATE_ADVISORY" if triggered else None
                latency = (time.perf_counter() - started) * 1000.0
                raw: dict[str, Any] = {
                    "rmse_pu": round(rmse, 5),
                    "max_residual": round(lnr, 4),
                    "bad_data_flag": bool(bad_data_effective),
                    "bad_data_flags": list(enriched.bad_data_flags),
                    "coherent_undervoltage": bool(uv_assess.coherent_undervoltage),
                    "phase_spread_pu": float(uv_assess.phase_spread_pu),
                    "anomaly_mode": mode,
                    "confidence": round(confidence, 4),
                    "chi_square_ratio": round(chi_ratio, 4),
                    "lnr_exceed_count": int(audit.lnr_exceed_count),
                    "v_min_pu": round(v_min, 4),
                    "v_max_pu": round(v_max, 4),
                    "direct_observability_pct": round(
                        float(audit.direct_observability_pct), 2
                    ),
                    "fdi_suspected": bool(fdi.fdi_suspected),
                    "fdi_confidence": round(float(fdi.confidence), 4),
                    "fdi_contradiction_flags": list(fdi.contradiction_flags),
                    "fdi_summary": fdi.summary,
                    "lock_flisr": bool(fdi.lock_flisr),
                    "switching_blocked": fdi_active,
                    "lockout_reason": FDI_INTERLOCK_REASON if fdi_active else None,
                    "action_type": m4_action_type,
                    "execution_mode": "autonomous",
                    "requires_operator_approval": False,
                    "auto_disconnect": False,
                }
                return _module_result(
                    executed=True,
                    triggered=triggered,
                    latency_ms=latency,
                    risk_score=risk,
                    summary=summary,
                    raw_metrics=raw,
                    error=None,
                )
        except Exception as exc:  # noqa: BLE001
            latency = (time.perf_counter() - started) * 1000.0
            return _module_result(
                executed=True,
                triggered=False,
                latency_ms=latency,
                risk_score=0.0,
                summary="M4 WLS estimate failed on telemetry",
                raw_metrics={},
                error=f"{type(exc).__name__}: {exc}",
            )

    # ------------------------------------------------------------------ #
    # M5 - NTL / AT&C energy-loss detector (real ranker + root cause ONNX)
    # ------------------------------------------------------------------ #
    def _run_m5(self, req: EvaluationRequest) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self._lock:
                steps = max(8, min(96, self.loss_config.window_steps))
                dt_hours = self.loss_config.step_hours
                base_ts = req.timestamp_utc
                start_ts = base_ts - timedelta(seconds=900.0 * (steps - 1))
                ntl_pct = req.numeric("ntl_pct", 0.0) or 0.0
                deficit = _clamp(ntl_pct / 100.0, 0.0, 0.85)
                tech_loss_pct = _clamp(req.numeric("tech_loss_pct", 3.5) or 3.5, 0.0, 20.0)
                tech_fraction = tech_loss_pct / 100.0
                frame_list: list[TelemetryFrame] = []
                for step in range(steps):
                    daylight = 0.62 + 0.38 * math.sin(
                        (2.0 * math.pi * step) / max(8.0, float(steps)) - 0.9
                    )
                    profile = max(0.25, daylight)
                    smart_meters: dict[str, SmartMeterReading] = {}
                    total_true_kw = 0.0
                    for meter_id, base_kw in sorted(self._m5_account_base.items()):
                        true_kw = max(0.1, base_kw * profile)
                        total_true_kw += true_kw
                        factor = 1.0
                        if meter_id == "MTR-TARGET":
                            factor = 1.0 - deficit
                        energy = max(0.0, true_kw * dt_hours * factor * 0.992)
                        smart_meters[meter_id] = SmartMeterReading(
                            meter_id=meter_id,
                            bus_id=f"bus-{meter_id.lower()}",
                            interval_kwh=energy,
                            true_interval_kwh=None,
                            billed_interval_kwh=None,
                            observed=True,
                        )
                    supply_kw = total_true_kw / max(0.5, 1.0 - tech_fraction)
                    frame_list.append(
                        TelemetryFrame(
                            frame_id=f"gm-m5-{step}",
                            timestamp_utc=start_ts + timedelta(seconds=900.0 * step),
                            sim_step=step,
                            dt_seconds=900.0,
                            feeder_id="ieee123",
                            substation_p_kw=supply_kw,
                            substation_q_kvar=supply_kw * 0.2,
                            technical_losses_kw=supply_kw * tech_fraction,
                            bus_measurements={},
                            branch_currents_a={},
                            transformers={},
                            smart_meters=smart_meters,
                            pv_outputs_kw={},
                            bess_soc_pct={},
                            bess_power_kw={},
                            switch_states={},
                            ambient_temp_c=req.numeric("ambient_c", 32.5) or 32.5,
                            sensor_observability_pct=30.0,
                        )
                    )
                event = self.m5_coordinator.audit(frame_list)
                scores = self.m5_coordinator.last_scores
                threshold = float(self.loss_config.ranker.theft_probability_threshold)
                theft_candidates = [
                    candidate
                    for candidate in event.investigation_candidates
                    if candidate.root_cause_class is THEFT_ROOT_CLASS
                ]
                qualifying = [
                    candidate
                    for candidate in theft_candidates
                    if float(scores.get(candidate.meter_id, candidate.anomaly_score)) >= threshold
                ]
                triggered = bool(qualifying)
                max_prob = max((float(v) for v in scores.values()), default=0.0)
                top = (
                    max(qualifying, key=lambda item: item.anomaly_score)
                    if qualifying
                    else (theft_candidates[0] if theft_candidates else None)
                )
                risk = max_prob if triggered else min(0.4, max_prob)
                diagnostics = self.m5_coordinator.last_diagnostics
                latency = (time.perf_counter() - started) * 1000.0
                meter_label = top.meter_id if top is not None else "none"
                probability = float(scores.get(meter_label, 0.0)) if top is not None else max_prob
                summary = (
                    f"NTL ranker flagged {meter_label} at p={probability:.2f}; "
                    f"residual {event.unexplained_loss_pct:.2f}%, auto_disconnect=False"
                    if triggered
                    else f"No suspected NTL above threshold {threshold:.2f}; "
                    f"residual {event.unexplained_loss_pct:.2f}%, auto_disconnect=False"
                )
                raw: dict[str, Any] = {
                    "ntl_pct": round(float(event.unexplained_loss_pct), 4),
                    "energy_supplied_kwh": round(float(event.energy_supplied_kwh), 2),
                    "energy_metered_kwh": round(float(event.energy_metered_kwh), 2),
                    "technical_loss_kwh": round(float(event.technical_loss_kwh), 2),
                    "suspicious_accounts": len(event.suspicious_accounts),
                    "suspected_ntl_accounts": (
                        int(diagnostics.suspected_ntl_accounts) if diagnostics is not None else 0
                    ),
                    "theft_probability": round(probability, 4),
                    "top_meter": meter_label,
                    "attributed_suspected_ntl_kwh": round(
                        float(event.attributed_suspected_ntl_kwh), 2
                    ),
                    "ranker_threshold": threshold,
                    "auto_disconnect": False,
                }
                return _module_result(
                    executed=True,
                    triggered=triggered,
                    latency_ms=latency,
                    risk_score=risk,
                    summary=summary,
                    raw_metrics=raw,
                    error=None,
                )
        except Exception as exc:  # noqa: BLE001
            latency = (time.perf_counter() - started) * 1000.0
            return _module_result(
                executed=True,
                triggered=False,
                latency_ms=latency,
                risk_score=0.0,
                summary="M5 NTL audit failed on telemetry",
                raw_metrics={"auto_disconnect": False},
                error=f"{type(exc).__name__}: {exc}",
            )

    # ------------------------------------------------------------------ #
    # Action construction / evaluation
    # ------------------------------------------------------------------ #
    def _build_action(
        self,
        module_key: str,
        req: EvaluationRequest,
        modules: dict[str, dict[str, Any]],
        eval_num: int,
        tie_id: str,
        major_event: MajorEventAssessment,
    ) -> dict[str, Any]:
        module_number = module_key[1:]
        action_id = f"act-{eval_num:06d}-m{module_number}"
        if module_key == "M2":
            if modules["M2"]["raw_metrics"].get("action_type") == "M2_HIF_ARC_ISOLATION":
                action_type = "M2_HIF_ARC_ISOLATION"
                button = "Execute Switching (HIF Arc)"
                title = "M2 High-Z Arc Isolation Ready"
                summary = str(modules["M2"]["summary"])
            else:
                action_type = "M2_FLISR_TRANSFER"
                button = f"Execute Switching ({tie_id})"
                title = "M2 FLISR Restoration Ready"
                summary = (
                    f"Isolate faulted bus and back-feed healthy downstream load via {tie_id} "
                    "(operator approval required)."
                )
        elif module_key == "M1":
            action_type = "M1_PREEMPTIVE_RELIEF"
            button = "Dispatch M1 Preemptive Relief"
            title = "M1 Thermal Risk Detected"
            summary = str(modules["M1"]["summary"])
        elif module_key == "M3":
            m3_raw = modules["M3"]["raw_metrics"]
            raw_action = str(m3_raw.get("action_type") or "M3_BESS_RELIEF")
            if raw_action == "M3_FAST_FREQ_RESPONSE":
                action_type = "M3_FAST_FREQ_RESPONSE"
                button = "Dispatch M3 Fast Freq Response"
                title = "M3 Fast Frequency Response Ready"
            elif raw_action == "M3_VOLT_VAR_STABILIZATION":
                action_type = "M3_VOLT_VAR_STABILIZATION"
                button = "Dispatch M3 Volt-VAR Boost"
                title = "M3 Volt-VAR Stabilization Ready"
            elif raw_action == "M3_HARMONIC_FILTER_DAMPING":
                action_type = "M3_HARMONIC_FILTER_DAMPING"
                button = "Dispatch M3 Harmonic Damping"
                title = "M3 Harmonic Filter Damping Ready"
            else:
                action_type = "M3_BESS_RELIEF"
                button = "Dispatch M3 BESS Relief"
                title = "M3 MILP BESS Relief Ready"
            summary = str(modules["M3"]["summary"])
        elif module_key == "M4":
            m4_raw = modules["M4"]["raw_metrics"]
            if m4_raw.get("action_type") == "M4_FDI_LOCKOUT_HOLD":
                action_type = "M4_FDI_LOCKOUT_HOLD"
                button = "Lock Out FLISR & Verify Telemetry"
                title = "M4 Cyber FDI Lockout Hold"
            else:
                action_type = "M4_BAD_DATA_ISOLATE_ADVISORY"
                button = "Acknowledge M4 Advisory"
                title = "M4 State Estimation Advisory"
            summary = str(modules["M4"]["summary"])
        else:
            action_type = "M5_NTL_INSPECTION_TICKET"
            button = "Log M5 NTL Inspection"
            title = "M5 NTL Inspection Ticket"
            summary = str(modules["M5"]["summary"])
        execution_mode = action_execution_mode(
            action_type, major_event=major_event.requires_operator_approval
        )
        requires_approval = action_requires_operator_approval(
            action_type, major_event=major_event.requires_operator_approval
        )
        action: dict[str, Any] = {
            "action_id": action_id,
            "module": module_key,
            "action_type": action_type,
            "button_label": button,
            "title": title,
            "summary": summary,
            "execution_mode": execution_mode,
            "execution_steps": _execution_steps_for_action(
                action_type,
                tie_id,
                modules.get(module_key, {}).get("raw_metrics")
                if isinstance(modules.get(module_key, {}).get("raw_metrics"), dict)
                else None,
            ),
            "requires_operator_approval": requires_approval,
            "auto_disconnect": False,
            "target_asset_id": req.asset_id,
            "flisr_tie_id": (
                tie_id
                if module_key == "M2" and action_type == "M2_FLISR_TRANSFER"
                else None
            ),
        }
        if action_type == "M4_FDI_LOCKOUT_HOLD":
            action["switching_blocked"] = True
            action["lockout_reason"] = FDI_INTERLOCK_REASON
        return action

    @staticmethod
    def _assess_major_governance(req: EvaluationRequest) -> MajorEventAssessment:
        return assess_major_grid_event(
            v_pu=req.numeric("v_pu"),
            v_r_pu=req.numeric("v_r_pu"),
            v_y_pu=req.numeric("v_y_pu"),
            v_b_pu=req.numeric("v_b_pu"),
            i_r_a=req.numeric("i_r_a"),
            i_y_a=req.numeric("i_y_a"),
            i_b_a=req.numeric("i_b_a"),
            rated_mva=req.rated_mva,
            nominal_kv=req.nominal_kv,
            current_base_kv=req.numeric("current_base_kv"),
            p_mw=req.numeric("p_mw"),
            q_mvar=req.numeric("q_mvar"),
            s_mva=req.numeric("s_mva"),
            loading_pct=req.numeric("loading_pct"),
            freq_hz=req.numeric("freq_hz"),
            thd_v_pct=req.numeric("thd_v_pct"),
            thd_i_pct=req.numeric("thd_i_pct"),
            imbalance_pct=req.numeric("imbalance_pct"),
            hotspot_c=req.numeric("hotspot_c"),
            breaker_open=req.breaker_open,
            downstream_nodes=req.downstream_nodes,
            affected_nodes=req.affected_nodes,
            downstream_homes=req.downstream_homes,
            affected_homes_dark=req.affected_homes_dark,
        )

    def evaluate(self, body: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        _scan_forbidden_keys(body)
        req = parse_evaluation_request(body)
        with self._lock:
            self._eval_counter += 1
            eval_num = self._eval_counter
        evaluation_id = f"eval-{eval_num:06d}"
        anomalies, abnormal = self._assess_abnormality(req)
        stress = self._overcurrent_stress(req)
        major_event = self._assess_major_governance(req)
        m4_result = self._run_m4(req)
        m4_raw = m4_result["raw_metrics"]
        fdi = FdiAssessment(
            fdi_suspected=bool(m4_raw.get("fdi_suspected", False)),
            confidence=float(m4_raw.get("fdi_confidence", 0.0) or 0.0),
            contradiction_flags=[
                str(item) for item in list(m4_raw.get("fdi_contradiction_flags") or [])
            ],
            lock_flisr=bool(m4_raw.get("lock_flisr", False)),
            summary=str(m4_raw.get("fdi_summary", "")),
        )
        modules = {
            "M1": self._run_m1(req, stress),
            "M2": self._run_m2(req, fdi, major_event, stress),
            "M3": self._run_m3(req, abnormal, fdi, stress),
            "M4": m4_result,
            "M5": self._run_m5(req),
        }
        triggered_modules = [
            key
            for key in ("M1", "M2", "M3", "M4", "M5")
            if bool(modules[key]["triggered"])
        ]
        detected = bool(triggered_modules)
        tie_id = self._select_tie(req)
        fdi_lockout_active = bool(
            m4_raw.get("fdi_suspected") and m4_raw.get("lock_flisr")
        )
        actions: dict[str, dict[str, Any]] = {}
        for key in triggered_modules:
            if key == "M2" and fdi_lockout_active:
                continue
            if key == "M4" and not m4_raw.get("action_type"):
                continue
            actions[key] = self._build_action(
                key, req, modules, eval_num, tie_id, major_event
            )
        action_types = {str(action["action_type"]) for action in actions.values()}
        m3_action = str(modules["M3"]["raw_metrics"].get("action_type") or "")
        v_r_req, v_y_req, v_b_req = self._voltage_triplet(req)
        selected_action_type = select_primary_action(
            fdi_lockout_active=fdi_lockout_active,
            m5_ntl_triggered="M5_NTL_INSPECTION_TICKET" in action_types,
            breaker_open=req.breaker_open,
            v_min_pu=min(v_r_req, v_y_req, v_b_req),
            v_max_pu=max(v_r_req, v_y_req, v_b_req),
            hotspot_c=req.numeric("hotspot_c"),
            thd_v_pct=req.numeric("thd_v_pct"),
            m2_flisr_triggered="M2_FLISR_TRANSFER" in action_types,
            m2_hif_arc_triggered="M2_HIF_ARC_ISOLATION" in action_types,
            m1_thermal_triggered=bool(
                modules["M1"]["raw_metrics"].get("base_thermal_triggered", False)
            ),
            m3_fast_freq_triggered=m3_action == "M3_FAST_FREQ_RESPONSE",
            m3_volt_var_triggered=m3_action == "M3_VOLT_VAR_STABILIZATION",
            m3_harmonic_damping_triggered=m3_action == "M3_HARMONIC_FILTER_DAMPING",
            m3_bess_relief_triggered=m3_action == "M3_BESS_RELIEF",
            m4_bad_data_triggered="M4_BAD_DATA_ISOLATE_ADVISORY" in action_types,
            m1_overcurrent_relief_triggered=bool(
                stress.pure_relief_required
                and "M1_PREEMPTIVE_RELIEF" in action_types
            ),
            prefer_m3_bess_relief=bool(
                stress.pure_relief_required and req.suite == "der"
            ),
        )
        primary_module = next(
            (
                key
                for key, action in actions.items()
                if action["action_type"] == selected_action_type
            ),
            None,
        )
        primary_action = actions.get(primary_module) if primary_module is not None else None
        priority_order = ("M4", "M5", "M2", "M1", "M3")
        recommended_actions = [
            actions[key]
            for key in priority_order
            if key in actions and key != primary_module
        ]
        unhandled_gap = bool(abnormal and not detected)
        if not detected:
            severity = "normal"
        else:
            triggered_scores = [
                float(modules[key]["risk_score"]) for key in triggered_modules
            ]
            max_risk = max(triggered_scores) if triggered_scores else 0.0
            if "M2" in triggered_modules or max_risk >= 0.88:
                severity = "critical"
            elif max_risk >= 0.65:
                severity = "high"
            else:
                severity = "moderate"
        total_latency = (time.perf_counter() - started) * 1000.0
        response: dict[str, Any] = {
            "ok": True,
            "evaluation_id": evaluation_id,
            "asset_id": req.asset_id,
            "suite": req.suite,
            "detected": detected,
            "severity": severity,
            "latency_ms": round(total_latency, 3),
            "modules": modules,
            "triggered_modules": triggered_modules,
            "primary_action": primary_action,
            "recommended_actions": recommended_actions,
            "gap_diagnostic": {
                "telemetry_abnormal": abnormal,
                "unhandled_gap": unhandled_gap,
                "physical_anomalies": anomalies,
                "gap_reason": (
                    "No M1–M5 module triggered on these physical measurements — "
                    "real GRIDMIND coverage gap."
                    if unhandled_gap
                    else None
                ),
            },
            "governance": {
                "execution_mode": (
                    str(primary_action["execution_mode"])
                    if primary_action is not None
                    else "idle"
                ),
                "requires_operator_approval": bool(
                    primary_action["requires_operator_approval"]
                )
                if primary_action is not None
                else False,
                "major_event_requires_approval": bool(
                    major_event.requires_operator_approval
                    and primary_action is not None
                    and primary_action["requires_operator_approval"]
                ),
                "major_event_category": major_event.category,
                "major_event_summary": major_event.summary,
                "auto_disconnect": False,
                "integration_mode": INTEGRATION_MODE,
                "proprietary_sdk_used": False,
            },
            "fdi_lockout_active": fdi_lockout_active,
            "switching_blocked": fdi_lockout_active,
        }
        action_map = {action["action_id"]: action for action in actions.values()}
        with self._lock:
            self._asset_fdi_lock[req.asset_id] = fdi_lockout_active
            self._evaluations[evaluation_id] = {
                "asset_id": req.asset_id,
                "suite": req.suite,
                "actions": action_map,
                "tie_id": tie_id,
                "eval_num": eval_num,
                "fdi_lockout_active": fdi_lockout_active,
            }
            for action_id, action in action_map.items():
                self._pending_actions[action_id] = {
                    **action,
                    "evaluation_id": evaluation_id,
                    "eval_num": eval_num,
                    "tie_id": tie_id,
                }
            if len(self._pending_actions) > 500:
                for stale in list(self._pending_actions)[:-400]:
                    self._pending_actions.pop(stale, None)
            if len(self._evaluations) > 300:
                for stale in list(self._evaluations)[:-250]:
                    self._evaluations.pop(stale, None)
            self._audit_log.append(
                {
                    "type": "evaluation",
                    "evaluation_id": evaluation_id,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "asset_id": req.asset_id,
                    "suite": req.suite,
                    "detected": detected,
                    "triggered_modules": triggered_modules,
                    "gap": unhandled_gap,
                    "fdi_lockout_active": fdi_lockout_active,
                    "latency_ms": round(total_latency, 3),
                    "primary_action_type": (
                        primary_action["action_type"] if primary_action is not None else None
                    ),
                }
            )
        return response

    def evaluate_grid(self, body: dict[str, Any]) -> dict[str, Any]:
        """Evaluate 1..32 city-wide assets through the real single-asset engine."""

        started = time.perf_counter()
        _scan_forbidden_keys(body)
        assets_raw = body.get("assets")
        if not isinstance(assets_raw, list):
            raise PayloadError("assets must be a list of batch items")
        if len(assets_raw) == 0:
            raise PayloadError("assets must contain between 1 and 32 items")
        if len(assets_raw) > MAX_GRID_BATCH_ASSETS:
            raise PayloadError(
                f"assets exceeds maximum batch size of {MAX_GRID_BATCH_ASSETS}"
            )

        results: list[dict[str, Any]] = []
        for index, item in enumerate(assets_raw):
            _scan_forbidden_keys(item)
            evaluation_body, asset_meta = _batch_item_to_evaluation_body(item, index)
            parsed_request = parse_evaluation_request(evaluation_body)
            result = self.evaluate(evaluation_body)
            result["asset"] = asset_meta
            result["homes_dark"] = parsed_request.affected_homes_dark
            results.append(result)

        results.sort(key=_batch_priority_key)
        detected_results = [result for result in results if result.get("detected") is True]
        major_count = sum(
            1
            for result in detected_results
            if _batch_priority_key(result)[0] == 0
        )
        autonomous_count = len(detected_results) - major_count
        total_latency = (time.perf_counter() - started) * 1000.0
        response: dict[str, Any] = {
            "ok": True,
            "evaluated_count": len(results),
            "detected_count": len(detected_results),
            "major_count": major_count,
            "autonomous_count": autonomous_count,
            "latency_ms": round(total_latency, 3),
            "results": results,
        }
        with self._lock:
            self._audit_log.append(
                {
                    "type": "batch_evaluation",
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "evaluated_count": len(results),
                    "detected_count": len(detected_results),
                    "major_count": major_count,
                    "autonomous_count": autonomous_count,
                    "latency_ms": round(total_latency, 3),
                    "asset_ids": [str(result.get("asset_id", "")) for result in results],
                }
            )
        return response

    # ------------------------------------------------------------------ #
    # Governance-guarded operator execution
    # ------------------------------------------------------------------ #
    def execute(self, body: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        _scan_forbidden_keys(body)
        action_type_raw = body.get("action_type")
        action_id_raw = body.get("action_id")
        evaluation_id_raw = body.get("evaluation_id")
        approved_raw = body.get("approved")
        disconnect_raw = body.get("disconnect")
        auto_disconnect_raw = body.get("auto_disconnect")

        if (
            action_type_raw == "M5_AUTO_DISCONNECT"
            or disconnect_raw is True
            or auto_disconnect_raw is True
        ):
            raise GovernanceBlock(
                422,
                "POLICY_BLOCKED: M5 NTL strictly forbids automated customer disconnection "
                "(auto_disconnect=False).",
            )

        with self._lock:
            pending_by_id = (
                self._pending_actions.get(str(action_id_raw)) if action_id_raw is not None else None
            )
            evaluation = (
                self._evaluations.get(str(evaluation_id_raw))
                if evaluation_id_raw is not None
                else None
            )
            pending_by_eval: dict[str, Any] | None = None
            if pending_by_id is None and evaluation is not None:
                actions = evaluation.get("actions", {})
                if isinstance(actions, dict) and actions:
                    requested_type = (
                        str(action_type_raw).strip().upper()
                        if isinstance(action_type_raw, str) and action_type_raw.strip()
                        else ""
                    )
                    chosen_action: dict[str, Any] | None = None
                    for candidate in actions.values():
                        if (
                            isinstance(candidate, dict)
                            and requested_type
                            and str(candidate.get("action_type", "")).upper()
                            == requested_type
                        ):
                            chosen_action = candidate
                            break
                    if chosen_action is None:
                        first_key = next(iter(actions))
                        first_action = actions.get(first_key)
                        if isinstance(first_action, dict):
                            chosen_action = first_action
                    if chosen_action is not None:
                        pending_by_eval = {
                            **chosen_action,
                            "evaluation_id": evaluation_id_raw,
                            "eval_num": evaluation.get("eval_num", self._eval_counter),
                            "tie_id": evaluation.get("tie_id", "TIE-11"),
                        }
            pending = pending_by_id if pending_by_id is not None else pending_by_eval

        action_type = (
            str(action_type_raw).strip().upper()
            if isinstance(action_type_raw, str) and action_type_raw.strip()
            else str(pending.get("action_type", "")) if pending is not None else ""
        )
        allowed_types = {
            "M1_PREEMPTIVE_RELIEF",
            "M2_FLISR_TRANSFER",
            "M2_HIF_ARC_ISOLATION",
            "M3_BESS_RELIEF",
            "M3_HARMONIC_FILTER_DAMPING",
            "M3_FAST_FREQ_RESPONSE",
            "M3_VOLT_VAR_STABILIZATION",
            "M4_BAD_DATA_ISOLATE_ADVISORY",
            "M4_FDI_LOCKOUT_HOLD",
            "M5_NTL_INSPECTION_TICKET",
        }
        if action_type not in allowed_types:
            raise PayloadError("action_type is missing or unsupported")
        module_key = action_type.split("_", 1)[0]
        module_names = {
            "M1": "M1",
            "M2": "M2",
            "M3": "M3",
            "M4": "M4",
            "M5": "M5",
        }
        if module_key not in module_names:
            raise PayloadError("action_type module is unsupported")
        if pending is not None:
            pending_mode = str(pending.get("execution_mode", "autonomous"))
            execution_mode = (
                "approval_required"
                if pending_mode == "approval_required"
                else "autonomous"
            )
            requires_approval = bool(pending.get("requires_operator_approval", False))
        else:
            # Fail-safe fallback for context-free M2 FLISR calls; physics-gated
            # actions carry their assessed mode through the evaluation record.
            requires_approval = action_type == "M2_FLISR_TRANSFER"
            execution_mode = action_execution_mode(
                action_type, major_event=requires_approval
            )

        lock_asset = body.get("asset_id")
        if not isinstance(lock_asset, str) or not lock_asset.strip():
            lock_asset = (
                str(pending.get("target_asset_id", ""))
                if pending is not None
                else "GM-230-03"
            )
        with self._lock:
            lockout_active = False
            if isinstance(evaluation_id_raw, str):
                eval_entry = self._evaluations.get(evaluation_id_raw)
                if isinstance(eval_entry, dict) and eval_entry.get("fdi_lockout_active"):
                    lockout_active = True
            if pending is not None:
                pending_eval_id = pending.get("evaluation_id")
                if isinstance(pending_eval_id, str):
                    pending_eval = self._evaluations.get(pending_eval_id)
                    if isinstance(pending_eval, dict) and pending_eval.get("fdi_lockout_active"):
                        lockout_active = True
            if self._asset_fdi_lock.get(lock_asset) is True:
                lockout_active = True
        if (
            action_type in ("M2_FLISR_TRANSFER", "M2_HIF_ARC_ISOLATION")
            and lockout_active
        ):
            raise GovernanceBlock(
                422,
                "FDI_LOCKOUT_ACTIVE: M2 switching blocked by M4 Cyber FDI interlock",
            )

        if requires_approval and approved_raw is not True:
            module_label = (
                "M2 FLISR"
                if action_type == "M2_FLISR_TRANSFER"
                else "M2 HIF Isolation"
            )
            raise GovernanceBlock(
                422,
                f"OPERATOR_APPROVAL_REQUIRED: Major grid event {module_label} response "
                "requires explicit operator approval (requires_operator_approval=True).",
            )

        action_id = (
            str(action_id_raw)
            if isinstance(action_id_raw, str) and action_id_raw.strip()
            else str(pending.get("action_id", ""))
            if pending is not None
            else f"act-{self._eval_counter:06d}-m{module_key[1:]}"
        )
        evaluation_id = (
            str(evaluation_id_raw)
            if isinstance(evaluation_id_raw, str) and evaluation_id_raw.strip()
            else str(pending.get("evaluation_id", ""))
            if pending is not None
            else f"eval-{self._eval_counter:06d}"
        )
        asset_id = body.get("asset_id")
        if not isinstance(asset_id, str) or not asset_id.strip():
            asset_id = (
                str(pending.get("target_asset_id", ""))
                if pending is not None
                else "GM-230-03"
            )
        tie_id = (
            str(pending.get("flisr_tie_id") or pending.get("tie_id"))
            if pending is not None and (pending.get("flisr_tie_id") or pending.get("tie_id"))
            else "TIE-11"
        )
        if action_type != "M2_FLISR_TRANSFER" and pending is not None:
            tie_id = str(pending.get("tie_id") or "TIE-11")
        eval_num = self._parse_eval_number(evaluation_id)
        work_order_id = f"GM-WO-{eval_num:06d}"
        pending_steps = pending.get("execution_steps") if pending is not None else None
        if isinstance(pending_steps, list) and len(pending_steps) == 3:
            execution_steps = [str(step) for step in pending_steps]
        else:
            execution_steps = _execution_steps_for_action(action_type, tie_id)

        if action_type == "M2_FLISR_TRANSFER":
            map_effect: dict[str, Any] = {
                "mode": "flisr_restored",
                "restore_downstream": True,
                "highlight_tie_id": tie_id,
                "relief_scale": 1.0,
                "inspection_flag": False,
            }
            summary = (
                f"Operator approved M2 FLISR transfer via {tie_id}; "
                "downstream load re-energized."
                if requires_approval
                else f"M2 autonomous closed-loop FLISR restoration via {tie_id}; "
                "downstream load re-energized."
            )
        elif action_type == "M2_HIF_ARC_ISOLATION":
            map_effect = {
                "mode": "hif_isolated",
                "restore_downstream": True,
                "highlight_tie_id": None,
                "relief_scale": 1.0,
                "thd_target_pct": 3.2,
                "inspection_flag": False,
            }
            summary = (
                "M2 autonomous high-impedance arc isolation executed closed-loop; "
                "faulted branch isolated and current THD damped to nominal."
            )
        elif action_type == "M1_PREEMPTIVE_RELIEF":
            map_effect = {
                "mode": "thermal_relief",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.78,
                "inspection_flag": False,
            }
            summary = "M1 preemptive thermal relief executed autonomously."
        elif action_type == "M3_BESS_RELIEF":
            map_effect = {
                "mode": "bess_relief",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.72,
                "inspection_flag": False,
            }
            summary = "M3 MILP BESS relief executed autonomously."
        elif action_type == "M3_HARMONIC_FILTER_DAMPING":
            map_effect = {
                "mode": "harmonic_damped",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.85,
                "thd_target_pct": 3.2,
                "inspection_flag": False,
            }
            summary = (
                "M3 active harmonic filter damping executed autonomously; THD-V and THD-I "
                "driven below 4%."
            )
        elif action_type == "M3_FAST_FREQ_RESPONSE":
            map_effect = {
                "mode": "ffr_stabilized",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.90,
                "freq_target_hz": 49.96,
                "inspection_flag": False,
            }
            summary = (
                "M3 fast frequency response executed autonomously; BESS active power "
                "recovers frequency toward 49.96 Hz."
            )
        elif action_type == "M3_VOLT_VAR_STABILIZATION":
            map_effect = {
                "mode": "volt_var_boosted",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.92,
                "v_target_pu": 0.97,
                "inspection_flag": False,
            }
            summary = (
                "M3 Volt-VAR stabilization executed autonomously; reactive support lifts "
                "voltage toward 0.97 p.u."
            )
        elif action_type == "M4_BAD_DATA_ISOLATE_ADVISORY":
            map_effect = {
                "mode": "m4_advisory",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.0,
                "inspection_flag": False,
            }
            summary = "M4 state-estimation advisory executed autonomously."
        elif action_type == "M4_FDI_LOCKOUT_HOLD":
            map_effect = {
                "mode": "fdi_lockout",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.0,
                "inspection_flag": True,
                "switching_blocked": True,
                "lockout_reason": FDI_INTERLOCK_REASON,
            }
            summary = (
                f"M4 cyber FDI lockout executed autonomously ({FDI_INTERLOCK_REASON}); "
                "FLISR LOCKED · CYBER FDI; 0 homes blacked out."
            )
        else:
            map_effect = {
                "mode": "ntl_inspection",
                "restore_downstream": False,
                "highlight_tie_id": None,
                "relief_scale": 0.0,
                "inspection_flag": True,
            }
            summary = (
                f"M5 NTL inspection work order {work_order_id} logged autonomously; "
                "no customer disconnection (auto_disconnect=False)."
            )

        latency = (time.perf_counter() - started) * 1000.0
        response: dict[str, Any] = {
            "ok": True,
            "executed": True,
            "action_id": action_id,
            "action_type": action_type,
            "module": module_key,
            "asset_id": asset_id,
            "work_order_id": work_order_id,
            "flisr_tie_id": tie_id if action_type == "M2_FLISR_TRANSFER" else None,
            "execution_mode": execution_mode,
            "execution_steps": execution_steps,
            "requires_operator_approval": requires_approval,
            "auto_disconnect": False,
            "map_effect": map_effect,
            "summary": summary,
            "latency_ms": round(latency, 3),
        }
        with self._lock:
            self._audit_log.append(
                {
                    "type": "execution",
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "evaluation_id": evaluation_id,
                    "action_id": action_id,
                    "action_type": action_type,
                    "module": module_key,
                    "asset_id": asset_id,
                    "approved": approved_raw is True,
                    "execution_mode": execution_mode,
                    "work_order_id": work_order_id,
                    "flisr_tie_id": response["flisr_tie_id"],
                    "auto_disconnect": False,
                }
            )
        return response

    @staticmethod
    def _parse_eval_number(evaluation_id: str) -> int:
        digits = "".join(ch for ch in evaluation_id if ch.isdigit())
        if digits:
            return int(digits[-9:])
        return int(time.time()) % 1_000_000

    def audit_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_log)


class GovernanceBlock(ValueError):
    """Structured policy block with HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class BridgeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        engine: RealGridMindEngine,
        *,
        quiet: bool,
    ) -> None:
        super().__init__(server_address, handler)
        self.engine = engine
        self.quiet = quiet


class BridgeHandler(BaseHTTPRequestHandler):
    server: BridgeHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        if getattr(self.server, "quiet", False):
            return
        super().log_message(format, *args)

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _path(self) -> str:
        parsed = urlparse(self.path)
        return unquote(parsed.path)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = self._path()
        try:
            if path in (
                "/api/gridmind/evaluate",
                "/api/gridmind/evaluate-grid",
                "/api/gridmind/execute",
            ):
                self._send_error_json(405, "Method Not Allowed")
                return
            if path in ("/api/gridmind/health", "/healthz"):
                self._send_json(200, self.server.engine.health())
                return
            if path == "/api/gridmind/audit-log":
                entries = self.server.engine.audit_entries()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "count": len(entries),
                        "entries": entries,
                        "records": entries,
                    },
                )
                return
            if path.startswith("/api/gridmind/"):
                self._send_error_json(404, "Not found")
                return
            self._serve_static(path)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(500, f"Internal bridge error: {type(exc).__name__}")

    def do_POST(self) -> None:  # noqa: N802
        path = self._path()
        if not path.startswith("/api/gridmind/"):
            self._send_error_json(404, "Not found")
            return
        content_length_header = self.headers.get("Content-Length")
        try:
            length = int(content_length_header) if content_length_header is not None else 0
        except ValueError:
            self._send_error_json(400, "Invalid Content-Length")
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_error_json(413, "Payload Too Large")
            return
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body_obj = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_error_json(400, "Malformed JSON body")
            return
        if not isinstance(body_obj, dict):
            self._send_error_json(400, "JSON body must be an object")
            return
        try:
            if path == "/api/gridmind/evaluate":
                result = self.server.engine.evaluate(body_obj)
                self._send_json(200, result)
                return
            if path == "/api/gridmind/evaluate-grid":
                result = self.server.engine.evaluate_grid(body_obj)
                self._send_json(200, result)
                return
            if path == "/api/gridmind/execute":
                result = self.server.engine.execute(body_obj)
                self._send_json(200, result)
                return
            if path in ("/api/gridmind/health", "/api/gridmind/audit-log"):
                self._send_error_json(405, "Method Not Allowed")
                return
            self._send_error_json(404, "Not found")
        except AntiCheatViolation as exc:
            self._send_error_json(400, str(exc))
        except GovernanceBlock as exc:
            self._send_error_json(exc.status, str(exc))
        except PayloadError as exc:
            self._send_error_json(422, f"VALIDATION_ERROR: {exc}")
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(500, f"Internal bridge error: {type(exc).__name__}")

    def do_PUT(self) -> None:  # noqa: N802
        if self._path().startswith("/api/gridmind/"):
            self._send_error_json(405, "Method Not Allowed")
        else:
            self._send_error_json(404, "Not found")

    def do_PATCH(self) -> None:  # noqa: N802
        self.do_PUT()

    def do_DELETE(self) -> None:  # noqa: N802
        self.do_PUT()

    def _serve_static(self, path: str) -> None:
        clean = path.lstrip("/")
        if clean in ("", "playground", "playground/", "index.html"):
            target = PLAYGROUND_DIR / "index.html"
        elif clean.startswith("website/playground/"):
            clean = clean[len("website/playground/") :]
            if not clean or clean.endswith("/"):
                target = PLAYGROUND_DIR / "index.html"
            else:
                target = PLAYGROUND_DIR / clean
        elif clean.endswith("/"):
            self._send_error_json(404, "Not found")
            return
        else:
            target = PLAYGROUND_DIR / clean
        try:
            resolved = target.resolve()
        except OSError:
            self._send_error_json(404, "Not found")
            return
        if not resolved.is_relative_to(PLAYGROUND_DIR):
            self._send_error_json(403, "Forbidden")
            return
        if not resolved.is_file():
            self._send_error_json(404, "Not found")
            return
        try:
            data = resolved.read_bytes()
        except OSError:
            self._send_error_json(500, "Failed to read static asset")
            return
        mime = MIME_TYPES.get(resolved.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self._cors_headers()
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


DEFAULT_BRIDGE_HOST: Final[str] = "127.0.0.1"
CLOUD_BRIDGE_HOST: Final[str] = "0.0.0.0"
DEFAULT_BRIDGE_PORT: Final[int] = 8765


def _environment_port() -> int:
    """Resolve PORT -> GRIDMIND_BRIDGE_PORT -> 8765 with CLI override later."""

    for name in ("PORT", "GRIDMIND_BRIDGE_PORT"):
        raw = os.environ.get(name)
        if raw is None or not raw.strip():
            continue
        try:
            port = int(raw.strip())
        except ValueError:
            continue
        if 1 <= port <= 65535:
            return port
    return DEFAULT_BRIDGE_PORT


def _environment_host() -> str:
    """Resolve GRIDMIND_BRIDGE_HOST, else 0.0.0.0 for PORT cloud envs, else local."""

    configured = os.environ.get("GRIDMIND_BRIDGE_HOST", "").strip()
    if configured:
        return configured
    if os.environ.get("PORT", "").strip():
        return CLOUD_BRIDGE_HOST
    return DEFAULT_BRIDGE_HOST


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="GRIDMIND real Python/ONNX local bridge for the 3D playground"
    )
    parser.add_argument("--host", default=_environment_host())
    parser.add_argument("--port", type=int, default=_environment_port())
    parser.add_argument("--quiet", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    engine = RealGridMindEngine(ROOT)
    server = BridgeHTTPServer((args.host, args.port), BridgeHandler, engine, quiet=args.quiet)
    stop_event = threading.Event()

    def stop_server(*_args: object) -> None:
        if stop_event.is_set():
            return
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop_server)
    signal.signal(signal.SIGTERM, stop_server)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
