"""Interactive deterministic scenario simulation & disturbance injection engine.

:class:`InteractiveSimulationController` is a thread-safe, in-memory/software-
only playback controller wrapping :class:`~gridmind.edge_runtime.pipeline.GridMindEdgePipeline`
and OpenDSS.  It supports Start/Pause/Step/Speed/Reset controls, full replay
history, eight bounded synthetic disturbance injectors and top-of-stack digital
twin topology snapshots.  Every disturbance is reversible on ``reset()``: no
feeder ``.dss`` file and no runtime database is ever edited out-of-band.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from gridmind.edge_runtime.decision_engine import GRIDMIND_NAMESPACE_UUID
from gridmind.edge_runtime.offline_store import ConnectivityMode
from gridmind.edge_runtime.pipeline import EdgeStepOutput, GridMindEdgePipeline
from gridmind.modules.renewable_ems.coordinator import EmsStepDiagnostics
from gridmind.schemas import (
    ALLOWED_SPEED_MULTIPLIERS,
    ActiveInjectionRecord,
    DigitalTwinTopologySnapshot,
    InteractiveSimulationStateResponse,
    InteractiveSimulationStatus,
    ScenarioInjectionRequest,
    ScenarioInjectionResponse,
    SensorQualityFlag,
    SimulationControlRequest,
    SimulationTimelineEntry,
    TelemetryFrame,
    utc_now,
)
from gridmind.simulation.opendss_engine import FaultType as EngineFaultType
from gridmind.simulation.scenario_runner import (
    ScenarioConfig,
    ScenarioRunner,
    load_scenario_config,
)
from gridmind.simulation.topology_view import build_digital_twin_topology

PipelineFactory = Callable[[ScenarioRunner], GridMindEdgePipeline]
StepCallback = Callable[[EdgeStepOutput, GridMindEdgePipeline], None]
ParameterValue = str | int | float | bool

_DEFAULT_SCENARIO_PATHS: dict[str, str] = {
    "scenario_a": "configs/scenarios/scenario_a_overload.yaml",
    "scenario_b": "configs/scenarios/scenario_b_flisr.yaml",
    "scenario_c": "configs/scenarios/scenario_c_solar_ntl.yaml",
}
_DEFAULT_FEEDER_PATHS: dict[str, str] = {
    "ieee13": "configs/feeder_ieee13.yaml",
    "ieee123": "configs/feeder_ieee123.yaml",
}
_RISK_ORDER: dict[str, int] = {
    "NORMAL": 0,
    "ELEVATED": 1,
    "HIGH": 2,
    "CRITICAL": 3,
}


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _param_float(
    parameters: Mapping[str, ParameterValue], key: str, default: float
) -> float:
    raw = parameters.get(key, default)
    if isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        return float(raw)
    return default


def _feeder_from_path(path_text: str) -> str:
    lowered = path_text.lower()
    if "ieee13" in lowered:
        return "ieee13"
    if "ieee123" in lowered:
        return "ieee123"
    raise ValueError(f"cannot infer IEEE feeder id from path '{path_text}'")


class InteractiveSimulationController:
    """Thread-safe stateful interactive simulator over OpenDSS + 5 modules."""

    def __init__(
        self,
        *,
        project_root: Path | None = None,
        scenario_paths: Mapping[str, str] | None = None,
        feeder_paths: Mapping[str, str] | None = None,
        db_path: str | Path = ":memory:",
        pipeline_factory: PipelineFactory | None = None,
        on_step: StepCallback | None = None,
        default_scenario_id: str = "scenario_a",
        default_feeder_id: str = "ieee13",
    ) -> None:
        self._project_root = (
            project_root
            if project_root is not None
            else Path(__file__).resolve().parents[3]
        ).resolve()
        self._scenario_paths = dict(
            scenario_paths if scenario_paths is not None else _DEFAULT_SCENARIO_PATHS
        )
        self._feeder_paths = dict(
            feeder_paths if feeder_paths is not None else _DEFAULT_FEEDER_PATHS
        )
        self._db_path = str(db_path)
        self._pipeline_factory = pipeline_factory
        self._on_step = on_step
        self._default_scenario_id = default_scenario_id
        self._default_feeder_id = default_feeder_id
        self._lock = threading.RLock()
        self._closed = False
        self._initialized = False
        self._status: InteractiveSimulationStatus = "IDLE"
        self._current_step = 0
        self._total_steps = 0
        self._speed_multiplier = 1.0
        self._scenario_id = default_scenario_id
        self._feeder_id = default_feeder_id
        self._runner: ScenarioRunner | None = None
        self._pipeline: GridMindEdgePipeline | None = None
        self._scenario_config: ScenarioConfig | None = None
        self._active_injections: list[ActiveInjectionRecord] = []
        self._history: list[SimulationTimelineEntry] = []
        self._last_output: EdgeStepOutput | None = None
        self._last_health_score = 100.0
        self._last_platform_status = "OPTIMAL"
        self._last_latency_ms = 0.0

    # ------------------------------ properties ----------------------------- #
    @property
    def status(self) -> InteractiveSimulationStatus:
        with self._lock:
            return self._status

    @property
    def current_step(self) -> int:
        with self._lock:
            return self._current_step

    @property
    def total_steps(self) -> int:
        with self._lock:
            if self._total_steps > 0:
                return self._total_steps
            if not self._initialized:
                return self._peek_default_total_steps()
            return self._total_steps

    @property
    def speed_multiplier(self) -> float:
        with self._lock:
            return self._speed_multiplier

    @property
    def active_injections(self) -> tuple[ActiveInjectionRecord, ...]:
        with self._lock:
            return tuple(self._active_injections)

    @property
    def last_output(self) -> EdgeStepOutput | None:
        with self._lock:
            return self._last_output

    @property
    def pipeline(self) -> GridMindEdgePipeline | None:
        with self._lock:
            return self._pipeline

    @property
    def telemetry_source(self) -> str:
        return "REAL_TIME_SIMULATED_TELEMETRY"

    # ------------------------------- lifecycle ----------------------------- #
    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("InteractiveSimulationController is closed")

    def _resolve_path(self, raw: str | Path) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else self._project_root / path

    def _dispose_pipeline(self) -> None:
        if self._pipeline is not None:
            try:
                self._pipeline.close()
            finally:
                self._pipeline = None
                self._runner = None

    def _peek_default_total_steps(self) -> int:
        scenario_id = self._scenario_id or self._default_scenario_id
        raw_path = self._scenario_paths.get(scenario_id)
        if raw_path is None:
            return 0
        path = self._resolve_path(raw_path)
        if not path.is_file():
            return 0
        return int(load_scenario_config(path).num_steps)

    def reset(
        self,
        feeder_id: str | None = None,
        scenario_id: str | None = None,
    ) -> InteractiveSimulationStateResponse:
        """Reset the simulator to a fresh scenario and clear all injections."""
        with self._lock:
            self._require_open()
            resolved_scenario = (
                scenario_id
                if scenario_id is not None
                else (self._scenario_id or self._default_scenario_id)
            )
            raw_scenario_path = self._scenario_paths.get(resolved_scenario)
            if raw_scenario_path is None:
                allowed = ", ".join(sorted(self._scenario_paths))
                raise ValueError(
                    f"unknown scenario_id '{resolved_scenario}' (expected one of {allowed})"
                )
            scenario_path = self._resolve_path(raw_scenario_path)
            if not scenario_path.is_file():
                raise ValueError(f"scenario configuration not found: {scenario_path}")
            base_config = load_scenario_config(scenario_path)
            inferred_feeder = _feeder_from_path(base_config.feeder_config_path)
            if feeder_id is not None:
                resolved_feeder = feeder_id.strip().lower()
            elif scenario_id is not None:
                resolved_feeder = inferred_feeder
            else:
                resolved_feeder = self._feeder_id or self._default_feeder_id
            raw_feeder_path = self._feeder_paths.get(resolved_feeder)
            if raw_feeder_path is None:
                allowed = ", ".join(sorted(self._feeder_paths))
                raise ValueError(
                    f"unknown feeder_id '{resolved_feeder}' (expected one of {allowed})"
                )
            feeder_path = self._resolve_path(raw_feeder_path)
            if not feeder_path.is_file():
                raise ValueError(f"feeder configuration not found: {feeder_path}")
            config = base_config.model_copy(
                update={"feeder_config_path": raw_feeder_path}
            )
            self._dispose_pipeline()
            runner = ScenarioRunner(config, project_root=self._project_root)
            if self._pipeline_factory is not None:
                pipeline = self._pipeline_factory(runner)
            else:
                pipeline = GridMindEdgePipeline.from_scenario_runner(
                    runner,
                    self._db_path,
                    project_root=self._project_root,
                )
            if pipeline.resilience.mode is ConnectivityMode.OFFLINE:
                pipeline.resilience.reconnect_and_sync("interactive_reset")
            self._runner = runner
            self._pipeline = pipeline
            self._scenario_config = config
            self._scenario_id = resolved_scenario
            self._feeder_id = resolved_feeder
            self._current_step = 0
            self._total_steps = int(config.num_steps)
            self._status = "IDLE"
            self._active_injections = []
            self._history = []
            self._last_output = None
            self._last_health_score = 100.0
            self._last_platform_status = "OPTIMAL"
            self._last_latency_ms = 0.0
            self._initialized = True
            return self._build_state_locked()

    def _ensure_initialized_locked(self) -> None:
        if not self._initialized:
            self.reset()

    def start(self) -> InteractiveSimulationStateResponse:
        with self._lock:
            self._require_open()
            self._ensure_initialized_locked()
            if self._status == "COMPLETED":
                raise ValueError("simulation is COMPLETED; reset before starting again")
            self._status = "RUNNING"
            return self._build_state_locked()

    def pause(self) -> InteractiveSimulationStateResponse:
        with self._lock:
            self._require_open()
            self._ensure_initialized_locked()
            if self._status != "COMPLETED":
                self._status = "PAUSED"
            return self._build_state_locked()

    def set_speed(self, speed_multiplier: float) -> InteractiveSimulationStateResponse:
        with self._lock:
            self._require_open()
            if speed_multiplier not in ALLOWED_SPEED_MULTIPLIERS:
                allowed = ", ".join(f"{item:g}" for item in ALLOWED_SPEED_MULTIPLIERS)
                raise ValueError(
                    f"speed_multiplier must be one of [{allowed}]; got {speed_multiplier}"
                )
            self._speed_multiplier = float(speed_multiplier)
            if not self._initialized:
                return self._uninitialized_state_locked()
            return self._build_state_locked()

    def apply_control(
        self, request: SimulationControlRequest
    ) -> InteractiveSimulationStateResponse:
        with self._lock:
            if request.action == "START":
                return self.start()
            if request.action == "PAUSE":
                return self.pause()
            if request.action == "STEP":
                return self.step(request.steps)
            if request.action == "RESET":
                return self.reset(
                    feeder_id=request.feeder_id,
                    scenario_id=request.scenario_id,
                )
            if request.action == "SET_SPEED":
                if request.speed_multiplier is None:
                    raise ValueError("SET_SPEED requires speed_multiplier")
                return self.set_speed(request.speed_multiplier)
            raise ValueError(f"unknown simulation control action '{request.action}'")

    def step(self, n: int = 1) -> InteractiveSimulationStateResponse:
        """Advance the deterministic simulation by up to ``n`` steps."""
        with self._lock:
            self._require_open()
            if n < 1:
                raise ValueError("steps must be >= 1")
            self._ensure_initialized_locked()
            for _ in range(int(n)):
                if self._status == "COMPLETED":
                    break
                if self._current_step >= self._total_steps:
                    self._status = "COMPLETED"
                    break
                self._advance_one_locked()
            return self._build_state_locked()

    def _advance_one_locked(self) -> EdgeStepOutput:
        if self._runner is None or self._pipeline is None:
            raise RuntimeError("interactive simulator is not initialized")
        self._sync_runner_disturbance_locked()
        step_index = self._current_step
        raw_frame = self._runner.run_single_step(step_index)
        frame = self._apply_active_injections_to_frame_locked(raw_frame)
        run_ntl_audit = self._should_run_ntl_audit_locked(step_index)
        output = self._pipeline.process_frame(frame, run_ntl_audit=run_ntl_audit)
        self._last_output = output
        self._last_latency_ms = float(output.pipeline_latency_ms)
        if output.unified_health is not None:
            self._last_health_score = float(
                output.unified_health.platform_health_score
            )
            self._last_platform_status = str(output.unified_health.platform_status)
        self._history.append(self._build_timeline_entry_locked(output))
        self._update_active_injection_responses_locked(output)
        self._current_step += 1
        if self._current_step >= self._total_steps:
            self._status = "COMPLETED"
        elif self._status == "IDLE":
            self._status = "RUNNING"
        if self._on_step is not None:
            self._on_step(output, self._pipeline)
        return output

    # ------------------------------ state output --------------------------- #
    def _uninitialized_state_locked(self) -> InteractiveSimulationStateResponse:
        return InteractiveSimulationStateResponse(
            status="IDLE",
            current_step=0,
            total_steps=self._peek_default_total_steps(),
            speed_multiplier=self._speed_multiplier,
            feeder_id=self._feeder_id or self._default_feeder_id,
            scenario_id=self._scenario_id or self._default_scenario_id,
            active_injections=[],
            latest_health_score=100.0,
            latest_platform_status="OPTIMAL",
            cloud_connected=True,
            recent_timeline=[],
        )

    def _build_state_locked(self) -> InteractiveSimulationStateResponse:
        if not self._initialized or self._pipeline is None:
            return self._uninitialized_state_locked()
        cloud_connected = self._pipeline.resilience.mode is not ConnectivityMode.OFFLINE
        return InteractiveSimulationStateResponse(
            status=self._status,
            current_step=self._current_step,
            total_steps=self._total_steps,
            speed_multiplier=self._speed_multiplier,
            feeder_id=self._feeder_id,
            scenario_id=self._scenario_id,
            active_injections=list(self._active_injections),
            latest_health_score=round(float(self._last_health_score), 4),
            latest_platform_status=self._last_platform_status,
            cloud_connected=cloud_connected,
            last_step_latency_ms=round(float(self._last_latency_ms), 4),
            recent_timeline=list(self._history[-25:]),
        )

    def state(self) -> InteractiveSimulationStateResponse:
        with self._lock:
            self._require_open()
            if not self._initialized:
                return self._uninitialized_state_locked()
            return self._build_state_locked()

    def replay_history(self) -> list[SimulationTimelineEntry]:
        """Return the complete step-by-step simulated telemetry history."""
        with self._lock:
            self._require_open()
            return list(self._history)

    def _build_timeline_entry_locked(
        self, output: EdgeStepOutput
    ) -> SimulationTimelineEntry:
        frame = output.frame
        estimate = output.state_estimate
        phase_values = [
            float(value)
            for phases in estimate.estimated_voltages_pu.values()
            for value in phases.values()
        ]
        voltage_min = min(phase_values) if phase_values else 1.0
        voltage_max = max(phase_values) if phase_values else 1.0
        worst_risk = (
            max(
                output.transformer_risks,
                key=lambda item: (
                    _RISK_ORDER.get(str(item.risk_level.value), 0),
                    float(item.hot_spot_c),
                    item.asset_id,
                ),
            )
            if output.transformer_risks
            else None
        )
        pv_kw = float(sum(frame.pv_outputs_kw.values()))
        wind_kw = float(sum(frame.wind_outputs_kw.values()))
        bess_power_kw = float(sum(frame.bess_power_kw.values()))
        load_kw = max(
            0.0,
            float(frame.substation_p_kw)
            + pv_kw
            + wind_kw
            + bess_power_kw
            - float(frame.technical_losses_kw),
        )
        soc_values = [float(value) for value in frame.bess_soc_pct.values()]
        mean_soc = float(sum(soc_values) / len(soc_values)) if soc_values else 0.0
        ems_status = (
            self._pipeline.ems_coordinator.status_snapshot()
            if self._pipeline is not None
            else None
        )
        accounting = (
            output.ntl_audit.accounting
            if output.ntl_audit is not None and output.ntl_audit.accounting is not None
            else (
                self._pipeline.ntl_coordinator.last_accounting
                if self._pipeline is not None
                else None
            )
        )
        technical_loss_pct = 0.0
        supplied = abs(float(frame.substation_p_kw)) + float(frame.technical_losses_kw)
        if supplied > 1e-9:
            technical_loss_pct = _clamp(
                float(frame.technical_losses_kw) / supplied * 100.0, 0.0, 100.0
            )
        atc_loss_pct = (
            float(accounting.atc_loss_pct)
            if accounting is not None
            else 0.0
        )
        suspected_ntl_pct = (
            float(accounting.suspected_ntl_pct)
            if accounting is not None
            else 0.0
        )
        anomaly = output.grid_anomaly or estimate.anomaly_classification
        health = output.unified_health
        return SimulationTimelineEntry(
            sim_step=int(frame.sim_step),
            timestamp_utc=frame.timestamp_utc,
            feeder_id=frame.feeder_id,
            substation_import_kw=round(float(frame.substation_p_kw), 4),
            pv_generation_kw=round(pv_kw, 4),
            wind_generation_kw=round(wind_kw, 4),
            load_kw=round(load_kw, 4),
            bess_power_kw=round(bess_power_kw, 4),
            bess_soc_pct=round(_clamp(mean_soc, 0.0, 100.0), 4),
            voltage_min_pu=round(voltage_min, 6),
            voltage_max_pu=round(voltage_max, 6),
            transformer_hot_spot_c=round(
                float(worst_risk.hot_spot_c)
                if worst_risk is not None
                else (
                    max(
                        (float(item.hot_spot_temp_c) for item in frame.transformers.values()),
                        default=0.0,
                    )
                ),
                4,
            ),
            transformer_top_oil_c=round(
                float(worst_risk.top_oil_c)
                if worst_risk is not None
                else (
                    max(
                        (float(item.top_oil_temp_c) for item in frame.transformers.values()),
                        default=0.0,
                    )
                ),
                4,
            ),
            transformer_health_index=round(
                float(worst_risk.health_index) if worst_risk is not None else 100.0,
                4,
            ),
            transformer_risk_level=(
                str(worst_risk.risk_level.value) if worst_risk is not None else "NORMAL"
            ),
            transformer_fault_mode=(
                str(worst_risk.fault_mode) if worst_risk is not None else "NORMAL"
            ),
            flisr_fault_detected=bool(output.flisr_plan.fault_detected),
            flisr_fault_type=(
                str(output.flisr_plan.fault_type.value)
                if output.flisr_plan.fault_detected
                else None
            ),
            flisr_suspected_section=(
                output.flisr_plan.suspected_section
                if output.flisr_plan.fault_detected
                else None
            ),
            flisr_unserved_kw=round(float(output.flisr_plan.unserved_kw), 4),
            flisr_restored_kw=round(float(output.flisr_plan.restored_kw), 4),
            grid_anomaly_mode=(
                str(anomaly.mode) if anomaly is not None else "NORMAL_STATE"
            ),
            bad_data_flags=[str(flag) for flag in estimate.bad_data_flags],
            platform_health_score=round(
                float(health.platform_health_score) if health is not None else 100.0,
                4,
            ),
            alerts_count=len(output.decision.alerts),
            directives_count=len(output.cross_module_directives),
            active_injections=sorted(
                {str(item.injection_type) for item in self._active_injections}
            ),
            operating_condition=(
                str(ems_status.operating_condition)
                if ems_status is not None
                else "NORMAL_GRID_CONNECTED"
            ),
            active_conditions=(
                list(ems_status.active_conditions) if ems_status is not None else []
            ),
            estimated_loss_pct=round(
                atc_loss_pct if atc_loss_pct > 0.0 else technical_loss_pct, 4
            ),
            atc_loss_pct=round(atc_loss_pct, 4),
            suspected_ntl_pct=round(suspected_ntl_pct, 4),
        )

    # ------------------------------- topology ------------------------------ #
    def topology_snapshot(self) -> DigitalTwinTopologySnapshot:
        """Build the live visual digital twin snapshot from current state."""
        with self._lock:
            self._require_open()
            self._ensure_initialized_locked()
            if self._runner is None or self._pipeline is None:
                raise RuntimeError("interactive simulator is not initialized")
            output = self._last_output
            snapshot = self._runner.last_snapshot
            if snapshot is None:
                snapshot = self._runner.engine.solve(advance_step=False)
            suspected_edges: list[str] = []
            flisr_fault_detected = False
            flisr_suspected_section: str | None = None
            if output is not None:
                flisr_fault_detected = bool(output.flisr_plan.fault_detected)
                flisr_suspected_section = output.flisr_plan.suspected_section
                if flisr_fault_detected:
                    suspected_edges = [
                        candidate.line_name
                        for candidate in output.flisr_plan.candidate_fault_locations
                    ]
            return build_digital_twin_topology(
                engine=self._runner.engine,
                feeder_config=self._runner.engine.config,
                snapshot=snapshot,
                state_estimate=output.state_estimate if output is not None else None,
                grid_audit=output.grid_audit if output is not None else None,
                transformer_risks=(
                    output.transformer_risks if output is not None else ()
                ),
                frame=output.frame if output is not None else None,
                unified_health=self._pipeline.latest_unified_health,
                ntl_accounting=self._pipeline.ntl_coordinator.last_accounting,
                active_fault=self._runner.engine.active_fault,
                flisr_fault_detected=flisr_fault_detected,
                flisr_suspected_section=flisr_suspected_section,
                suspected_edge_names=suspected_edges,
                step=self._current_step,
                timestamp_utc=(
                    output.frame.timestamp_utc if output is not None else None
                ),
            )

    # ---------------------------- injection engine ------------------------- #
    def _choose_default_bus_locked(self, *, need_phases: int = 1) -> str:
        if self._runner is None:
            raise RuntimeError("interactive simulator is not initialized")
        engine = self._runner.engine
        buses = sorted(engine.bus_names)
        if engine.feeder_id == "ieee123":
            preferred = ["60", "67", "47", "13"]
            for item in preferred:
                if item in buses:
                    return item
        else:
            for item in ("671", "675", "634", "632"):
                if item in buses:
                    return item
        del need_phases
        return buses[0] if buses else ""

    def _apply_immediate_injection_setup_locked(
        self,
        request: ScenarioInjectionRequest,
        target_asset: str | None,
        severity: float,
    ) -> tuple[str | None, dict[str, ParameterValue]]:
        if self._runner is None or self._pipeline is None:
            raise RuntimeError("interactive simulator is not initialized")
        engine = self._runner.engine
        params: dict[str, ParameterValue] = {}
        resolved_target: str | None = target_asset.strip() if target_asset else None
        injection_type = request.injection_type

        if injection_type == "TRANSFORMER_OVERLOAD":
            load_scale = _clamp(1.25 + 0.20 * severity, 1.35, 1.60)
            params["load_multiplier_scale"] = round(load_scale, 4)
        elif injection_type == "TRANSFORMER_DEGRADATION":
            known = {name.lower(): name for name in engine.transformer_names}
            if resolved_target is not None:
                asset_key = resolved_target.lower()
                if asset_key not in known:
                    raise ValueError(
                        f"unknown transformer target_asset '{resolved_target}' "
                        f"(available: {sorted(known.values())})"
                    )
            else:
                asset_key = (
                    "sub"
                    if "sub" in known
                    else ("reg1a" if "reg1a" in known else sorted(known)[0])
                )
                resolved_target = known.get(asset_key, asset_key)
            asset_name = known[asset_key]
            cooling_factor = _clamp(0.90 - 0.35 * severity, 0.35, 0.85)
            self._runner.thermal_bank.set_cooling_efficiency(
                asset_name, cooling_factor
            )
            params["cooling_efficiency_factor"] = round(cooling_factor, 4)
            params["transformer_asset"] = asset_name
        elif injection_type == "FEEDER_FAULT":
            bus = resolved_target or self._choose_default_bus_locked()
            bus = bus.strip().lower()
            available_buses = {name.lower() for name in engine.bus_names}
            if bus not in available_buses:
                raise ValueError(
                    f"unknown feeder bus target_asset '{bus}' for {engine.feeder_id}"
                )
            if request.fault_type == "SLG":
                engine_fault: EngineFaultType = "SLG"
            elif request.fault_type == "LL":
                engine_fault = "LL"
            else:
                engine_fault = "3PH"
            engine.inject_fault(bus, engine_fault, r_ohm=0.01)
            resolved_target = bus
            params["fault_type"] = request.fault_type
            params["engine_fault_type"] = engine_fault
            params["bus"] = bus
            params["r_ohm"] = 0.01
        elif injection_type == "RENEWABLE_FLUCTUATION":
            baseline_irradiance = float(self._runner.pv_irradiance(self._current_step))
            if request.renewable_mode == "CLOUD_DROP":
                pv_scale = max(0.10, 1.0 - 0.60 * severity)
                floor_fraction: float | None = (
                    0.85 if baseline_irradiance < 0.05 else None
                )
            else:
                pv_scale = min(2.50, 1.0 + 0.40 * severity)
                floor_fraction = 0.40 if baseline_irradiance < 0.05 else None
            params["renewable_mode"] = request.renewable_mode
            params["pv_scale"] = round(float(pv_scale), 4)
            params["pv_floor_fraction"] = (
                round(float(floor_fraction), 4) if floor_fraction is not None else 0.0
            )
            params["baseline_irradiance"] = round(baseline_irradiance, 4)
            params["wind_scale"] = (
                round(float(pv_scale), 4) if self._runner.wind_enabled else 1.0
            )
        elif injection_type == "BATTERY_CONSTRAINT":
            soc_ceiling = _clamp(75.0 - 15.0 * severity, 30.0, 80.0)
            derate = _clamp(1.0 - 0.50 * severity, 0.25, 0.90)
            self._pipeline.ems_coordinator.set_bess_constraints(
                soc_max_pct=soc_ceiling,
                inverter_derate_factor=derate,
            )
            params["bess_soc_max_pct"] = round(soc_ceiling, 4)
            params["inverter_derate_factor"] = round(derate, 4)
        elif injection_type == "VOLTAGE_IMBALANCE":
            phase_a_scale = _clamp(1.0 + 0.70 * severity, 1.15, 3.2)
            phase_b_scale = _clamp(1.0 - 0.40 * severity, 0.25, 0.98)
            known_loads = {name.lower(): name for name in engine.load_names}
            target_load = ""
            if resolved_target is not None:
                key = resolved_target.lower()
                if key not in known_loads:
                    raise ValueError(
                        f"unknown load target_asset '{resolved_target}' "
                        f"for {engine.feeder_id}"
                    )
                target_load = known_loads[key]
                resolved_target = target_load
            params["phase_a_scale"] = round(phase_a_scale, 4)
            params["phase_b_scale"] = round(phase_b_scale, 4)
            params["phase_c_scale"] = 1.0
            params["target_load"] = target_load
            params["affected_phase"] = "A"
        elif injection_type == "ENERGY_THEFT_DISCREPANCY":
            load_kw = engine.get_load_kw_by_name()
            known_meters = {name.lower(): name for name in load_kw}
            if resolved_target is not None:
                key = resolved_target.lower()
                if key not in known_meters:
                    raise ValueError(
                        f"unknown meter target_asset '{resolved_target}' "
                        f"for {engine.feeder_id}"
                    )
                meter_id = known_meters[key]
            else:
                candidates = sorted(
                    name
                    for name, (_bus, kw) in load_kw.items()
                    if float(kw) >= 20.0
                )
                meter_id = candidates[0] if candidates else sorted(load_kw)[0]
            bypass_fraction = _clamp(0.25 + 0.15 * severity, 0.15, 0.65)
            resolved_target = meter_id
            params["meter_id"] = meter_id
            params["bypass_fraction"] = round(bypass_fraction, 4)
        elif injection_type == "COMMUNICATION_INTERRUPTION":
            bias_pu = _clamp(0.05 + 0.05 * severity, 0.02, 0.20)
            target_bus = ""
            if resolved_target is not None:
                available = {name.lower(): name for name in engine.bus_names}
                key = resolved_target.lower()
                if key not in available:
                    raise ValueError(
                        f"unknown bus target_asset '{resolved_target}' "
                        f"for {engine.feeder_id}"
                    )
                target_bus = available[key]
                resolved_target = target_bus
            self._pipeline.resilience.set_offline(
                "interactive_communication_interruption"
            )
            params["offline"] = True
            params["sensor_bias_pu"] = round(bias_pu, 4)
            params["target_bus"] = target_bus
        else:
            raise ValueError(f"unsupported injection_type '{injection_type}'")
        return resolved_target, params

    def _sync_runner_disturbance_locked(self) -> None:
        if self._runner is None:
            return
        load_scale = 1.0
        pv_scale = 1.0
        wind_scale = 1.0
        floors: list[float] = []
        load_scales: dict[str, float] = {}
        load_names = sorted(self._runner.engine.load_names)
        for record in self._active_injections:
            params = record.parameters
            if record.injection_type == "TRANSFORMER_OVERLOAD":
                load_scale *= _param_float(params, "load_multiplier_scale", 1.0)
            elif record.injection_type == "RENEWABLE_FLUCTUATION":
                pv_scale *= _param_float(params, "pv_scale", 1.0)
                wind_scale *= _param_float(params, "wind_scale", 1.0)
                floor = _param_float(params, "pv_floor_fraction", 0.0)
                if floor > 0.0:
                    floors.append(floor)
            elif record.injection_type == "VOLTAGE_IMBALANCE":
                phase_a = _param_float(params, "phase_a_scale", 1.0)
                phase_b = _param_float(params, "phase_b_scale", 1.0)
                target_load = str(params.get("target_load", "")).strip().lower()
                if target_load:
                    matching = next(
                        (name for name in load_names if name.lower() == target_load),
                        None,
                    )
                    if matching is not None:
                        load_scales[matching] = (
                            load_scales.get(matching, 1.0) * phase_a
                        )
                    continue
                phase_a_loads = [
                    name for name in load_names if name.lower().endswith("a")
                ]
                phase_b_loads = [
                    name for name in load_names if name.lower().endswith("b")
                ]
                phase_c_loads = [
                    name for name in load_names if name.lower().endswith("c")
                ]
                if not phase_a_loads:
                    phase_a_loads = load_names[::3]
                if not phase_b_loads:
                    phase_b_loads = load_names[1::3]
                if not phase_c_loads:
                    phase_c_loads = load_names[2::3]
                for name in phase_a_loads:
                    load_scales[name] = load_scales.get(name, 1.0) * phase_a
                for name in phase_b_loads:
                    load_scales[name] = load_scales.get(name, 1.0) * phase_b
                for name in phase_c_loads:
                    load_scales[name] = load_scales.get(name, 1.0) * 1.0
        self._runner.set_runtime_disturbance(
            load_multiplier_scale=load_scale,
            load_scales=load_scales or None,
            pv_scale=pv_scale,
            pv_floor_fraction=max(floors) if floors else None,
            wind_scale=wind_scale,
        )

    def _apply_active_injections_to_frame_locked(
        self, raw_frame: TelemetryFrame
    ) -> TelemetryFrame:
        frame = raw_frame
        if not self._active_injections:
            return frame
        metadata = dict(frame.metadata)
        metadata["active_injections"] = ",".join(
            sorted({str(item.injection_type) for item in self._active_injections})
        )
        frame = frame.model_copy(update={"metadata": metadata})
        for record in self._active_injections:
            params = record.parameters
            if record.injection_type == "ENERGY_THEFT_DISCREPANCY":
                meter_id = str(params.get("meter_id", "")).strip().lower()
                bypass = _param_float(params, "bypass_fraction", 0.0)
                matching_key = next(
                    (
                        key
                        for key in frame.smart_meters
                        if key.lower() == meter_id
                    ),
                    None,
                )
                if matching_key is not None and bypass > 0.0:
                    reading = frame.smart_meters[matching_key]
                    modified = reading.model_copy(
                        update={
                            "interval_kwh": max(
                                0.0, float(reading.interval_kwh) * (1.0 - bypass)
                            )
                        }
                    )
                    meters = dict(frame.smart_meters)
                    meters[matching_key] = modified
                    frame = frame.model_copy(update={"smart_meters": meters})
            elif record.injection_type == "COMMUNICATION_INTERRUPTION":
                bias = _param_float(params, "sensor_bias_pu", 0.10)
                meter_buses = {
                    str(reading.bus_id).lower()
                    for reading in frame.smart_meters.values()
                }
                observed = sorted(
                    bus_id
                    for bus_id, measurement in frame.bus_measurements.items()
                    if measurement.observed and measurement.phase_voltages_pu
                )
                preferred = str(params.get("target_bus", "")).strip().lower()
                chosen: str | None = None
                if preferred:
                    chosen = next(
                        (bus for bus in observed if bus.lower() == preferred),
                        None,
                    )
                if chosen is None:
                    chosen = next(
                        (bus for bus in observed if bus.lower() in meter_buses),
                        None,
                    )
                if chosen is None and observed:
                    chosen = observed[0]
                if chosen is not None and bias > 0.0:
                    old = frame.bus_measurements[chosen]
                    shifted = {
                        phase: max(0.0, float(value) + bias)
                        for phase, value in old.phase_voltages_pu.items()
                    }
                    measurement = old.model_copy(
                        update={
                            "phase_voltages_pu": shifted,
                            "quality": SensorQualityFlag.DRIFTED,
                            "measurement_delay_ms": max(
                                float(old.measurement_delay_ms), 150.0
                            ),
                        }
                    )
                    measurements = dict(frame.bus_measurements)
                    measurements[chosen] = measurement
                    frame = frame.model_copy(
                        update={"bus_measurements": measurements}
                    )
        return frame

    def _should_run_ntl_audit_locked(self, step_index: int) -> bool:
        if any(
            record.injection_type
            in ("ENERGY_THEFT_DISCREPANCY", "COMMUNICATION_INTERRUPTION")
            for record in self._active_injections
        ):
            return True
        return step_index >= max(0, self._total_steps - 1)

    def _detect_responding_modules(
        self, output: EdgeStepOutput, injection_types: Sequence[str]
    ) -> list[str]:
        modules: set[str] = set()
        for directive in output.cross_module_directives:
            modules.add(str(directive.source_module))
            modules.add(str(directive.target_module))
        if any(
            str(risk.risk_level.value) != "NORMAL"
            or str(risk.fault_mode) != "NORMAL"
            or bool(risk.sensor_trust_guarded)
            for risk in output.transformer_risks
        ):
            modules.add("M1")
        if output.flisr_plan.fault_detected:
            modules.add("M2")
        anomaly = output.grid_anomaly or output.state_estimate.anomaly_classification
        if anomaly is not None and str(anomaly.mode) != "NORMAL_STATE":
            modules.add("M4")
        if output.state_estimate.bad_data_flags:
            modules.add("M4")
        if output.grid_audit is not None:
            audit = output.grid_audit
            if (
                audit.max_vuf_pct > 2.0
                or audit.max_loading_pct >= 85.0
                or audit.total_voltage_violations > 0
                or audit.max_reverse_flow_kw > 5.0
            ):
                modules.add("M4")
        if output.ntl_audit is not None:
            modules.add("M5")
        for injection_type in injection_types:
            if injection_type == "TRANSFORMER_OVERLOAD":
                modules.update({"M1", "M3"})
            elif injection_type == "TRANSFORMER_DEGRADATION":
                modules.add("M1")
            elif injection_type == "FEEDER_FAULT":
                modules.add("M2")
                if output.flisr_plan.fault_detected:
                    modules.update({"M1", "M3"})
            elif injection_type == "RENEWABLE_FLUCTUATION":
                modules.update({"M3", "M4"})
            elif injection_type == "BATTERY_CONSTRAINT":
                modules.add("M3")
            elif injection_type == "VOLTAGE_IMBALANCE":
                modules.add("M4")
            elif injection_type == "ENERGY_THEFT_DISCREPANCY":
                modules.add("M5")
            elif injection_type == "COMMUNICATION_INTERRUPTION":
                modules.update({"M3", "M4"})
                if output.ntl_audit is not None or any(
                    directive.loop_code == "M4_TO_M5_BAD_DATA_GUARD"
                    for directive in output.cross_module_directives
                ):
                    modules.add("M5")
        return [module for module in ("M1", "M2", "M3", "M4", "M5") if module in modules]

    def _update_active_injection_responses_locked(self, output: EdgeStepOutput) -> None:
        if not self._active_injections:
            return
        updated: list[ActiveInjectionRecord] = []
        for record in self._active_injections:
            detected = self._detect_responding_modules(
                output, [str(record.injection_type)]
            )
            merged = list(dict.fromkeys([*record.responding_modules, *detected]))
            updated.append(record.model_copy(update={"responding_modules": merged}))
        self._active_injections = updated

    def inject(
        self, request: ScenarioInjectionRequest
    ) -> ScenarioInjectionResponse:
        """Apply one bounded disturbance and immediately advance one step."""
        with self._lock:
            self._require_open()
            self._ensure_initialized_locked()
            if self._status == "COMPLETED":
                raise ValueError("simulation is COMPLETED; reset before injecting")
            if self._runner is None or self._pipeline is None:
                raise RuntimeError("interactive simulator is not initialized")
            resolved_target, params = self._apply_immediate_injection_setup_locked(
                request, request.target_asset, float(request.severity)
            )
            injection_key = (
                f"interactive_injection|{self._feeder_id}|{self._scenario_id}|"
                f"{self._current_step}|{request.injection_type}|"
                f"{resolved_target or ''}|{request.severity}|"
                f"{request.fault_type}|{request.renewable_mode}|"
                f"{len(self._active_injections)}"
            )
            injection_id = str(
                uuid.uuid5(GRIDMIND_NAMESPACE_UUID, injection_key)
            )
            record = ActiveInjectionRecord(
                injection_id=injection_id,
                injection_type=request.injection_type,
                target_asset=resolved_target,
                severity=float(request.severity),
                parameters=params,
                notes=request.notes,
                applied_at_utc=utc_now(),
                started_step=self._current_step,
            )
            self._active_injections.append(record)
            self._sync_runner_disturbance_locked()
            output = self._advance_one_locked()
            current_record = next(
                item for item in self._active_injections if item.injection_id == injection_id
            )
            details = self._post_injection_details_locked(current_record, output)
            health = (
                float(output.unified_health.platform_health_score)
                if output.unified_health is not None
                else self._last_health_score
            )
            alerts = [
                f"[{alert.severity.value}] {alert.asset_id}: {alert.summary}"
                for alert in output.decision.alerts
            ]
            directives = sorted(
                {str(directive.loop_code) for directive in output.cross_module_directives}
            )
            return ScenarioInjectionResponse(
                injection_id=injection_id,
                injection_type=request.injection_type,
                applied=True,
                target_asset=resolved_target,
                severity=float(request.severity),
                step=int(output.frame.sim_step),
                responding_modules=list(current_record.responding_modules),
                new_alerts=alerts,
                new_alert_count=len(alerts),
                responding_directives=directives,
                updated_health_score=round(health, 4),
                details=details,
                active_injections=list(self._active_injections),
            )

    def _post_injection_details_locked(
        self, record: ActiveInjectionRecord, output: EdgeStepOutput
    ) -> dict[str, ParameterValue]:
        details: dict[str, ParameterValue] = dict(record.parameters)
        frame = output.frame
        pipeline = self._pipeline
        if record.injection_type == "TRANSFORMER_OVERLOAD":
            if frame.transformers:
                details["max_transformer_loading_pct"] = round(
                    max(float(item.load_factor_k) * 100.0 for item in frame.transformers.values()),
                    3,
                )
                details["max_transformer_hot_spot_c"] = round(
                    max(float(item.hot_spot_temp_c) for item in frame.transformers.values()),
                    3,
                )
        elif record.injection_type == "TRANSFORMER_DEGRADATION":
            asset = str(record.parameters.get("transformer_asset", "")).lower()
            risk = next(
                (
                    item
                    for item in output.transformer_risks
                    if item.asset_id.lower() == asset
                ),
                output.transformer_risks[0] if output.transformer_risks else None,
            )
            if risk is not None:
                details["detected_fault_mode"] = str(risk.fault_mode)
                details["hot_spot_c"] = round(float(risk.hot_spot_c), 3)
                details["risk_level"] = str(risk.risk_level.value)
        elif record.injection_type == "FEEDER_FAULT":
            plan = output.flisr_plan
            details["fault_detected"] = bool(plan.fault_detected)
            details["detected_fault_type"] = str(plan.fault_type.value)
            details["suspected_section"] = plan.suspected_section or ""
            details["unserved_kw"] = round(float(plan.unserved_kw), 3)
            details["restored_kw"] = round(float(plan.restored_kw), 3)
            details["requires_operator_approval"] = bool(plan.requires_operator_approval)
        elif record.injection_type == "RENEWABLE_FLUCTUATION":
            details["pv_generation_kw"] = round(
                float(sum(frame.pv_outputs_kw.values())), 3
            )
            details["wind_generation_kw"] = round(
                float(sum(frame.wind_outputs_kw.values())), 3
            )
            anomaly = output.grid_anomaly or output.state_estimate.anomaly_classification
            details["grid_anomaly_mode"] = (
                str(anomaly.mode) if anomaly is not None else "NORMAL_STATE"
            )
            details["voltage_guard_active"] = any(
                directive.loop_code == "M4_TO_M3_VOLTAGE_GUARD"
                for directive in output.cross_module_directives
            )
        elif record.injection_type == "BATTERY_CONSTRAINT":
            if pipeline is not None:
                coordinator = pipeline.ems_coordinator
                details["effective_soc_max_pct"] = round(
                    coordinator.effective_soc_max_pct(), 4
                )
                details["inverter_derate_factor_active"] = round(
                    coordinator.inverter_derate_factor, 4
                )
                schedule = coordinator.last_schedule
                if schedule is not None:
                    flags = (
                        bool(schedule.soc_bounds_ok),
                        bool(schedule.inverter_limits_ok),
                        bool(schedule.flex_energy_obligation_ok),
                        bool(schedule.no_simultaneous_charge_discharge),
                    )
                    details["constraint_violations"] = sum(
                        1 for flag in flags if not flag
                    )
                solution = coordinator.last_solution
                if solution is not None:
                    details["solution_effective_soc_max_pct"] = round(
                        float(solution.effective_soc_max_pct), 4
                    )
            soc_values = [float(value) for value in frame.bess_soc_pct.values()]
            if soc_values:
                details["bess_soc_pct"] = round(
                    sum(soc_values) / len(soc_values), 3
                )
            details["bess_power_kw"] = round(
                float(sum(frame.bess_power_kw.values())), 3
            )
        elif record.injection_type == "VOLTAGE_IMBALANCE":
            audit = output.grid_audit
            if audit is not None:
                details["max_vuf_pct"] = round(float(audit.max_vuf_pct), 3)
                details["max_loading_pct"] = round(float(audit.max_loading_pct), 3)
            anomaly = output.grid_anomaly or output.state_estimate.anomaly_classification
            details["grid_anomaly_mode"] = (
                str(anomaly.mode) if anomaly is not None else "NORMAL_STATE"
            )
        elif record.injection_type == "ENERGY_THEFT_DISCREPANCY":
            ntl_audit = output.ntl_audit
            if ntl_audit is not None:
                details["case_count"] = len(ntl_audit.suspicious_accounts)
                details["bad_data_guarded_meters"] = ",".join(
                    ntl_audit.bad_data_guarded_meters
                )
                if ntl_audit.accounting is not None:
                    waterfall = ntl_audit.accounting
                    details["residual_unaccounted_kwh"] = round(
                        float(waterfall.residual_unaccounted_kwh), 3
                    )
                    details["suspected_ntl_pct"] = round(
                        float(waterfall.suspected_ntl_pct), 3
                    )
                    details["attributed_suspected_ntl_kwh"] = round(
                        float(waterfall.attributed_suspected_ntl_kwh), 3
                    )
                    details["commercial_billing_gap_kwh"] = round(
                        float(waterfall.commercial_billing_gap_kwh), 3
                    )
                    details["der_accounting_sync_applied"] = bool(
                        waterfall.der_accounting_sync_applied
                    )
            details["auto_disconnect"] = False
        elif record.injection_type == "COMMUNICATION_INTERRUPTION":
            details["offline"] = bool(
                pipeline is not None
                and pipeline.resilience.mode is ConnectivityMode.OFFLINE
            )
            details["bad_data_flags"] = ",".join(
                str(flag) for flag in output.state_estimate.bad_data_flags
            )
            details["m4_to_m5_bad_data_guard"] = any(
                directive.loop_code == "M4_TO_M5_BAD_DATA_GUARD"
                for directive in output.cross_module_directives
            )
            if pipeline is not None:
                details["operating_condition"] = str(
                    pipeline.ems_coordinator.status_snapshot().operating_condition
                )
                details["offline_wal_pending"] = int(
                    pipeline.store.get_store_stats().pending_outbox
                )
                diagnostics: EmsStepDiagnostics | None = (
                    pipeline.ems_coordinator.last_diagnostics
                )
                if diagnostics is not None:
                    details["offline_autonomy_active"] = bool(
                        diagnostics.offline_autonomy_active
                    )
        return details

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._dispose_pipeline()
            self._closed = True

    def __enter__(self) -> InteractiveSimulationController:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        self.close()

