"""Part D Stage 1 - reproducible Baseline vs. GRIDMIND benchmark evaluator.

Executes every benchmark live against the real OpenDSS physics engine, ONNX
Runtime plug-ins, HiGHS MILP optimizer and SQLite WAL offline resilience store,
then writes machine-readable JSON, an executive Markdown summary and five
interactive Plotly HTML figures.  No metric is hardcoded or fabricated; all
ephemeral SQLite databases live in ``tempfile.TemporaryDirectory()`` and never
touch the repository working tree.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import platform
import statistics
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from gridmind.benchmarks.baseline_controller import (
    BenchmarkConfig,
    BenchmarkSuiteReport,
    ConventionalBaselineController,
    ModuleComparisonRow,
    OfflineResilienceBenchmarkResult,
    ScenarioAThermalBenchmarkResult,
    ScenarioBFlisrBenchmarkResult,
    ScenarioCEmsNtlBenchmarkResult,
    StateEstimationBenchmarkResult,
    UnifiedPlatformBenchmarkResult,
    load_benchmark_config,
)
from gridmind.edge_runtime import (
    ConnectivityMode,
    DecisionFusionEngine,
    GridMindEdgePipeline,
    OnnxPluginHost,
    SimulatedCloudSink,
    load_decision_engine_config,
)
from gridmind.edge_runtime.offline_store import SyncDrainReport
from gridmind.modules.energy_loss import NtlCoordinator, load_energy_loss_config
from gridmind.modules.fault_flisr import FlisrCoordinator, load_flisr_config
from gridmind.modules.renewable_ems import (
    EmsStepDiagnostics,
    RenewableEmsConfig,
    RenewableEmsCoordinator,
    load_renewable_ems_config,
)
from gridmind.modules.state_estimation import (
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.modules.transformer_intel import (
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.schemas import (
    CROSS_MODULE_LOOP_CODES,
    BusVoltageMeasurement,
    DispatchPlanEvent,
    FlisrPlanEvent,
    LossClassification,
    NtlAuditEvent,
    RiskLevel,
    SensorQualityFlag,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    utc_now,
)
from gridmind.simulation import (
    OpenDSSEngine,
    TransformerThermalBank,
    load_c5791_config,
    load_feeder_config,
)
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.simulation.virtual_sensors import SensorConfig, VirtualSensorEmulator
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[3]
IEEE13_FEEDER_REL = "configs/feeder_ieee13.yaml"
IEEE123_FEEDER_REL = "configs/feeder_ieee123.yaml"
_THERMAL_CONFIG_PATH = ROOT / "configs" / "transformer_c5791.yaml"
_ESTIMATION_CONFIG_PATH = ROOT / "configs" / "state_estimation.yaml"
_INTEL_CONFIG_PATH = ROOT / "configs" / "transformer_intel.yaml"
_EMS_CONFIG_PATH = ROOT / "configs" / "renewable_ems.yaml"
_LOSS_CONFIG_PATH = ROOT / "configs" / "energy_loss.yaml"
_FLISR_CONFIG_PATH = ROOT / "configs" / "flisr.yaml"
_DECISION_CONFIG_PATH = ROOT / "configs" / "decision_engine.yaml"
_STATE_ESTIMATION_DRAWS = 5


@dataclass(frozen=True)
class _Observation:
    step: int
    frame: TelemetryFrame
    substation_kw: float
    head_kva: float
    vmax_pu: float
    risk_events: tuple[TransformerRiskEvent, ...]
    estimate: StateEstimateResult | None
    plan: DispatchPlanEvent | None
    diagnostics: EmsStepDiagnostics | None


@dataclass(frozen=True)
class _PipelineStep:
    step: int
    flisr_plan: FlisrPlanEvent
    pipeline_latency_ms: float
    alerts_emitted: int


@dataclass(frozen=True)
class _PipelineReplay:
    steps: tuple[_PipelineStep, ...]
    onnx_plugins_loaded: int
    onnx_total_errors: int
    buffered_alerts: int
    reconnect_report: SyncDrainReport | None
    alerts_dropped: int
    duplicate_deliveries: int
    delivered_alerts: int
    fault_classifier_p50_ms: float = 0.0
    fault_classifier_p95_ms: float = 0.0
    grid_anomaly_detector_p50_ms: float = 0.0
    grid_anomaly_detector_p95_ms: float = 0.0
    loop_counts: dict[str, int] = field(default_factory=dict)
    active_loops: tuple[str, ...] = ()
    health_scores: tuple[float, ...] = ()
    safety_invariants_ok: bool = True


@dataclass(frozen=True)
class _BenchmarkCurves:
    scenario_a_steps: tuple[int, ...]
    baseline_substation_kw: tuple[float, ...]
    gridmind_substation_kw: tuple[float, ...]
    baseline_hotspot_c: tuple[float, ...]
    gridmind_hotspot_c: tuple[float, ...]
    scenario_a_warning_step: int | None
    scenario_a_alarm_step: int | None
    ntl_audit: NtlAuditEvent | None
    plugin_latencies: tuple[tuple[str, float, float], ...]
    wls_medians: tuple[tuple[str, float], ...]
    ems_median_milp_ms: float


def _resolve_path(raw: str | Path) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


def _git_commit_sha() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def _mean(values: list[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0


def _short_switch_name(switch_name: str) -> str:
    lowered = switch_name.lower()
    for prefix in ("line.", "switch."):
        if lowered.startswith(prefix):
            return switch_name[len(prefix) :]
    return switch_name


def _format_switching_steps(plan: FlisrPlanEvent) -> tuple[str, ...]:
    ordered = sorted(plan.switching_sequence, key=lambda item: item.order)
    return tuple(
        f"{item.action} {_short_switch_name(item.switch_name)}" for item in ordered
    )


def _substation_hotspot(frame: TelemetryFrame) -> float:
    reading = frame.transformers.get("sub")
    if reading is not None:
        return float(reading.hot_spot_temp_c)
    if frame.transformers:
        return float(max(item.hot_spot_temp_c for item in frame.transformers.values()))
    return 0.0


def _head_kva(frame: TelemetryFrame) -> float:
    if not frame.transformers:
        return 0.0
    head = max(sorted(frame.transformers), key=lambda name: frame.transformers[name].load_kva)
    return float(frame.transformers[head].load_kva)


def _make_broker_stream(
    runner: ScenarioRunner,
) -> tuple[InMemoryTelemetryBroker, TelemetryPublisher, TelemetrySubscriber]:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
    del runner
    return broker, publisher, subscriber


# --------------------------------------------------------------------------- #
# Live scenario runners
# --------------------------------------------------------------------------- #
def _run_tou_baseline(
    scenario_path: Path, feeder_rel: str, controller: ConventionalBaselineController
) -> list[_Observation]:
    scenario_config = load_scenario_config(scenario_path)
    feeder = load_feeder_config(_resolve_path(feeder_rel))
    units = {unit.name: unit for unit in feeder.bess_units}
    step_minutes = scenario_config.dt_seconds / 60.0
    step_hours = step_minutes / 60.0
    soc_state = {name: float(scenario_config.bess_initial_soc_pct) for name in units}
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
    del broker

    def dispatch(step: int, snapshot: object) -> dict[str, float]:
        del snapshot
        hour = int((step * step_minutes) // 60) % 24
        setpoints: dict[str, float] = {}
        for name, unit in units.items():
            power = controller.compute_fixed_tou_bess_setpoint(
                hour, unit, soc_state[name], step_minutes
            )
            setpoints[name] = power
            soc_state[name] = min(
                100.0,
                max(
                    0.0,
                    soc_state[name]
                    - power * step_hours / float(unit.energy_kwh) * 100.0,
                ),
            )
        return setpoints

    runner = ScenarioRunner(
        scenario_config,
        project_root=ROOT,
        publisher=publisher,
        dispatch_callback=dispatch,
    )
    observations: list[_Observation] = []

    def on_frame(frame: TelemetryFrame) -> None:
        snapshot = runner.last_snapshot
        assert snapshot is not None
        vmax = max(max(phases.values()) for phases in snapshot.bus_voltages_pu.values())
        observations.append(
            _Observation(
                step=frame.sim_step,
                frame=frame,
                substation_kw=float(snapshot.substation_p_kw),
                head_kva=_head_kva(frame),
                vmax_pu=float(vmax),
                risk_events=(),
                estimate=None,
                plan=None,
                diagnostics=None,
            )
        )

    subscriber.subscribe(on_frame)
    runner.run()
    return observations


def _run_gridmind_closed_loop(
    scenario_path: Path,
    feeder_rel: str,
) -> tuple[list[_Observation], OnnxPluginHost]:
    scenario_config = load_scenario_config(scenario_path)
    feeder_path = _resolve_path(feeder_rel)
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
    del broker
    chain: dict[str, DispatchPlanEvent | None] = {"plan": None}

    def dispatch(step: int, snapshot: object) -> dict[str, float]:
        del step, snapshot
        plan = chain["plan"]
        if plan is None:
            return {}
        return {name: values[0] for name, values in plan.bess_setpoints_kw.items()}

    runner = ScenarioRunner(
        scenario_config,
        project_root=ROOT,
        publisher=publisher,
        dispatch_callback=dispatch,
    )
    host = OnnxPluginHost(require_checksum=True)
    base_snapshot = runner.engine.solve(advance_step=False)
    estimator = ThreePhaseWLSEstimator(
        ThreePhaseNetworkModel(runner.engine, base_snapshot),
        load_state_estimation_config(_ESTIMATION_CONFIG_PATH),
    )
    monitor = TransformerIntelligenceMonitor(
        host,
        load_c5791_config(_THERMAL_CONFIG_PATH),
        load_transformer_intel_config(_INTEL_CONFIG_PATH),
        project_root=ROOT,
    )
    ems_config: RenewableEmsConfig = load_renewable_ems_config(_EMS_CONFIG_PATH)
    ems = RenewableEmsCoordinator.from_base_snapshot(
        ems_config, feeder_path, host, base_snapshot, project_root=ROOT
    )
    fusion = DecisionFusionEngine(load_decision_engine_config(_DECISION_CONFIG_PATH))
    observations: list[_Observation] = []

    def on_frame(frame: TelemetryFrame) -> None:
        snapshot = runner.last_snapshot
        assert snapshot is not None
        estimate = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
        risks = monitor.evaluate(frame, estimate)
        context = fusion.analyze_m4_feedback(
            frame,
            state_estimate=estimate,
            grid_audit=None,
            grid_anomaly=None,
            transformer_bus_map={},
        )
        context = fusion.plan_cross_module_steering(
            context,
            frame=frame,
            state_estimate=estimate,
            transformer_risks=risks,
            flisr_plan=None,
            grid_audit=None,
            grid_anomaly=None,
            meter_bus_by_id=None,
        )
        plan = ems.process(
            frame,
            estimate,
            risks,
            thermal_relief=context.thermal_relief,
            voltage_guard=context.voltage_guard,
            fault_hold=context.fault_hold,
        )
        chain["plan"] = plan
        vmax = max(max(phases.values()) for phases in snapshot.bus_voltages_pu.values())
        observations.append(
            _Observation(
                step=frame.sim_step,
                frame=frame,
                substation_kw=float(snapshot.substation_p_kw),
                head_kva=_head_kva(frame),
                vmax_pu=float(vmax),
                risk_events=tuple(risks),
                estimate=estimate,
                plan=plan,
                diagnostics=ems.last_diagnostics,
            )
        )

    subscriber.subscribe(on_frame)
    runner.run()
    return observations, host


def _count_flisr_false_positives(scenario_path: Path, feeder_rel: str) -> int:
    """Count Module 2 fault detections on a fault-free scenario replay."""
    scenario_config = load_scenario_config(scenario_path)
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
    del broker
    runner = ScenarioRunner(scenario_config, project_root=ROOT, publisher=publisher)
    flisr_raw = load_flisr_config(_FLISR_CONFIG_PATH)
    buses = {bus.lower() for bus in runner.engine.bus_names}
    ties = [
        tie
        for tie in flisr_raw.tie_switches
        if tie.bus1.lower() in buses and tie.bus2.lower() in buses
    ]
    flisr = FlisrCoordinator(
        runner.engine, flisr_raw.model_copy(update={"tie_switches": ties})
    )
    estimator = ThreePhaseWLSEstimator(
        ThreePhaseNetworkModel(runner.engine, flisr.base_snapshot),
        load_state_estimation_config(_ESTIMATION_CONFIG_PATH),
    )
    false_positives = 0

    def on_frame(frame: TelemetryFrame) -> None:
        nonlocal false_positives
        snapshot = runner.last_snapshot
        ground_truth = snapshot.bus_voltages_pu if snapshot is not None else None
        estimate = estimator.estimate(frame, ground_truth_voltages=ground_truth)
        plan = flisr.process(frame, estimate)
        if plan.fault_detected:
            false_positives += 1

    subscriber.subscribe(on_frame)
    runner.run()
    del feeder_rel
    return false_positives


def _run_pipeline_replay(
    scenario_path: Path,
    feeder_id: str,
    *,
    disconnect_step: int | None = None,
    reconnect_step: int | None = None,
) -> _PipelineReplay:
    scenario_config = load_scenario_config(scenario_path)
    with tempfile.TemporaryDirectory(prefix="gridmind_bench_") as temp_dir:
        db_path = Path(temp_dir) / "benchmark_edge.sqlite"
        broker = InMemoryTelemetryBroker()
        broker.connect()
        publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
        subscriber = TelemetrySubscriber(
            broker, topic_prefix="gridmind", feeder_id=feeder_id
        )
        sink = SimulatedCloudSink()
        runner = ScenarioRunner(
            scenario_config, project_root=ROOT, publisher=publisher
        )
        pipeline = GridMindEdgePipeline.from_scenario_runner(
            runner, db_path, sink, project_root=ROOT
        )
        steps: list[_PipelineStep] = []
        buffered_alerts = 0
        reconnect_report: SyncDrainReport | None = None
        loop_counts: dict[str, int] = {str(code): 0 for code in CROSS_MODULE_LOOP_CODES}
        health_scores: list[float] = []
        safety_invariants_ok = True

        def on_frame(frame: TelemetryFrame) -> None:
            nonlocal buffered_alerts, reconnect_report, safety_invariants_ok
            if disconnect_step is not None and frame.sim_step == disconnect_step:
                sink.is_reachable = False
                pipeline.resilience.set_offline("benchmark_wan_outage")
            if reconnect_step is not None and frame.sim_step == reconnect_step:
                sink.is_reachable = True
                if pipeline.resilience.mode is ConnectivityMode.OFFLINE:
                    reconnect_report = pipeline.resilience.reconnect_and_sync(
                        "benchmark_wan_restored"
                    )
            output = pipeline.process_frame(frame)
            if pipeline.resilience.mode is ConnectivityMode.OFFLINE:
                buffered_alerts += len(output.decision.alerts)
            for directive in output.cross_module_directives:
                loop_counts[str(directive.loop_code)] = (
                    loop_counts.get(str(directive.loop_code), 0) + 1
                )
                if bool(directive.model_dump().get("auto_disconnect", False)):
                    safety_invariants_ok = False
            if output.unified_health is not None:
                health_scores.append(
                    float(output.unified_health.platform_health_score)
                )
                invariants = output.unified_health.safety_invariants
                if not (
                    invariants.get("software_only") is True
                    and invariants.get("human_in_the_loop_flisr") is True
                    and invariants.get("audit_only_ntl") is True
                    and invariants.get("proprietary_sdk_used") is False
                    and output.unified_health.proprietary_sdk_used is False
                ):
                    safety_invariants_ok = False
            steps.append(
                _PipelineStep(
                    step=frame.sim_step,
                    flisr_plan=output.flisr_plan,
                    pipeline_latency_ms=output.pipeline_latency_ms,
                    alerts_emitted=len(output.decision.alerts),
                )
            )

        subscriber.subscribe(on_frame)
        runner.run()
        host_metrics = pipeline.host.get_all_metrics()
        loaded_plugins = len(pipeline.host.list_plugins())
        total_errors = sum(item.error_count for item in host_metrics.values())
        fault_metrics = host_metrics.get("fault_classifier")
        fault_p50 = (
            float(fault_metrics.p50_latency_ms)
            if fault_metrics is not None and fault_metrics.p50_latency_ms is not None
            else 0.0
        )
        fault_p95 = (
            float(fault_metrics.p95_latency_ms)
            if fault_metrics is not None and fault_metrics.p95_latency_ms is not None
            else 0.0
        )
        anomaly_metrics = host_metrics.get("grid_anomaly_detector")
        anomaly_p50 = (
            float(anomaly_metrics.p50_latency_ms)
            if anomaly_metrics is not None and anomaly_metrics.p50_latency_ms is not None
            else 0.0
        )
        anomaly_p95 = (
            float(anomaly_metrics.p95_latency_ms)
            if anomaly_metrics is not None and anomaly_metrics.p95_latency_ms is not None
            else 0.0
        )
        synced = reconnect_report.synced if reconnect_report is not None else 0
        dropped = max(0, buffered_alerts - synced)
        duplicate_deliveries = int(sink.duplicate_delivery_count)
        delivered_alerts = len(sink.delivered_envelopes)
        active_loops = pipeline.active_feedback_loops
        pipeline.close()
    return _PipelineReplay(
        steps=tuple(steps),
        onnx_plugins_loaded=loaded_plugins,
        onnx_total_errors=total_errors,
        buffered_alerts=buffered_alerts,
        reconnect_report=reconnect_report,
        alerts_dropped=dropped,
        duplicate_deliveries=duplicate_deliveries,
        delivered_alerts=delivered_alerts,
        fault_classifier_p50_ms=fault_p50,
        fault_classifier_p95_ms=fault_p95,
        grid_anomaly_detector_p50_ms=anomaly_p50,
        grid_anomaly_detector_p95_ms=anomaly_p95,
        loop_counts=loop_counts,
        active_loops=active_loops,
        health_scores=tuple(health_scores),
        safety_invariants_ok=safety_invariants_ok,
    )


# --------------------------------------------------------------------------- #
# Module 4 - state estimation
# --------------------------------------------------------------------------- #
def _evaluate_state_estimation(
    config: BenchmarkConfig, controller: ConventionalBaselineController
) -> list[StateEstimationBenchmarkResult]:
    cfg = config.state_estimation
    est_config = load_state_estimation_config(_ESTIMATION_CONFIG_PATH)
    thermal_config = load_c5791_config(_THERMAL_CONFIG_PATH)
    specs = (
        (IEEE13_FEEDER_REL, "ieee13", cfg.ieee13_bias_bus),
        (IEEE123_FEEDER_REL, "ieee123", cfg.ieee123_bias_bus),
    )
    results: list[StateEstimationBenchmarkResult] = []
    for feeder_rel, feeder_id, bias_bus in specs:
        engine = OpenDSSEngine.from_yaml(_resolve_path(feeder_rel))
        engine.load()
        snapshot = engine.solve(advance_step=False)
        network = ThreePhaseNetworkModel(engine, snapshot)
        estimator = ThreePhaseWLSEstimator(network, est_config)
        thermal_bank = TransformerThermalBank(thermal_config, engine.transformer_names)
        ground_truth: dict[str, float] = {}
        for bus_id, phases in snapshot.bus_voltages_pu.items():
            for phase, value in phases.items():
                ground_truth[f"{bus_id.lower()}:{phase}"] = float(value)
        bias_key = bias_bus.lower()
        bias_phases = next(
            (
                phases
                for bus_id, phases in snapshot.bus_voltages_pu.items()
                if bus_id.lower() == bias_key
            ),
            None,
        )
        baseline_rmses: list[float] = []
        gridmind_rmses: list[float] = []
        post_rejection_rmses: list[float] = []
        solve_times: list[float] = []
        bias_flags: list[bool] = []
        observability_samples: list[float] = []
        base_time = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
        for draw in range(_STATE_ESTIMATION_DRAWS):
            seed = config.seed + draw
            emulator = VirtualSensorEmulator(
                SensorConfig(
                    seed=seed,
                    ami_observability_ratio=cfg.observability_fraction,
                    voltage_noise_std_pu=cfg.voltage_noise_std_pu,
                ),
                substation_bus=engine.source_bus,
            )
            thermal_states = thermal_bank.step_from_snapshot(snapshot, 30.0, 900.0)
            frame = emulator.emulate(
                snapshot=snapshot,
                thermal_states=thermal_states,
                timestamp_utc=base_time + timedelta(minutes=15 * draw),
                dt_seconds=900.0,
                ambient_temp_c=30.0,
                bess_soc_pct={},
                bess_power_kw={},
                pv_outputs_kw={},
                meter_loads_kw=engine.get_load_kw_by_name(),
            )
            observed_nodes: dict[str, float] = {}
            observed_buses = 0
            for bus_id, measurement in frame.bus_measurements.items():
                if not measurement.observed:
                    continue
                observed_buses += 1
                for phase, value in measurement.phase_voltages_pu.items():
                    observed_nodes[f"{bus_id.lower()}:{phase}"] = float(value)
            observability_samples.append(
                100.0 * observed_buses / max(1, len(frame.bus_measurements))
            )
            _flat, baseline_rmse = controller.estimate_voltages_flat(
                ground_truth, observed_nodes
            )
            baseline_rmses.append(baseline_rmse)

            estimate_result = estimator.estimate(
                frame, ground_truth_voltages=snapshot.bus_voltages_pu
            )
            solve_times.append(float(estimate_result.solve_time_ms))
            if estimate_result.voltage_rmse_pu is not None:
                gridmind_rmses.append(float(estimate_result.voltage_rmse_pu))
            else:
                gridmind_rmses.append(
                    _manual_rmse(estimate_result, ground_truth)
                )

            if bias_phases is not None:
                rng = np.random.default_rng(seed + 1000)
                biased = {
                    phase: max(
                        0.0,
                        float(value)
                        + float(rng.normal(0.0, cfg.voltage_noise_std_pu))
                        + cfg.bias_injection_pu,
                    )
                    for phase, value in bias_phases.items()
                }
                angles = next(
                    (
                        bus_angles
                        for bus_id, bus_angles in snapshot.bus_voltage_angles_deg.items()
                        if bus_id.lower() == bias_key
                    ),
                    {},
                )
                updated_measurements = dict(frame.bus_measurements)
                updated_measurements[bias_key] = BusVoltageMeasurement(
                    bus_id=bias_key,
                    phase_voltages_pu=biased,
                    phase_angles_deg=dict(angles),
                    observed=True,
                    quality=SensorQualityFlag.DRIFTED,
                    measurement_delay_ms=0.0,
                )
                biased_frame = frame.model_copy(
                    update={"bus_measurements": updated_measurements}
                )
                biased_result = estimator.estimate(
                    biased_frame, ground_truth_voltages=snapshot.bus_voltages_pu
                )
                bias_flags.append(
                    any(flag.lower() == bias_key for flag in biased_result.bad_data_flags)
                )
                if biased_result.voltage_rmse_pu is not None:
                    post_rejection_rmses.append(float(biased_result.voltage_rmse_pu))
                else:
                    post_rejection_rmses.append(
                        _manual_rmse(biased_result, ground_truth)
                    )
            else:
                bias_flags.append(False)
                post_rejection_rmses.append(gridmind_rmses[-1])

        baseline_mean = _mean(baseline_rmses)
        gridmind_mean = _mean(gridmind_rmses)
        improvement = (
            (baseline_mean - gridmind_mean) / baseline_mean * 100.0
            if baseline_mean > 0.0
            else 0.0
        )
        results.append(
            StateEstimationBenchmarkResult(
                feeder_id=feeder_id,
                node_count=network.node_count,
                observability_pct=_mean(observability_samples),
                noise_std_pu=cfg.voltage_noise_std_pu,
                baseline_rmse_pu=baseline_mean,
                gridmind_rmse_pu=gridmind_mean,
                rmse_improvement_pct=improvement,
                baseline_bias_detected=False,
                gridmind_bias_detected=bool(bias_flags) and all(bias_flags),
                gridmind_post_rejection_rmse_pu=_mean(post_rejection_rmses),
                gridmind_median_solve_ms=_median(solve_times),
            )
        )
    return results


def _manual_rmse(
    estimate_result: StateEstimateResult, ground_truth: dict[str, float]
) -> float:
    errors: list[float] = []
    for bus_id, phases in estimate_result.estimated_voltages_pu.items():
        for phase, value in phases.items():
            key = f"{bus_id.lower()}:{phase}"
            if key in ground_truth:
                errors.append(float(value) - ground_truth[key])
    if not errors:
        return 0.0
    return float(math.sqrt(sum(error * error for error in errors) / len(errors)))


# --------------------------------------------------------------------------- #
# Scenario A - thermal + M1->M3 coupling
# --------------------------------------------------------------------------- #
def _sub_risk(observation: _Observation) -> TransformerRiskEvent | None:
    return next(
        (risk for risk in observation.risk_events if risk.asset_id == "sub"), None
    )


def _evaluate_scenario_a(
    config: BenchmarkConfig,
    controller: ConventionalBaselineController,
) -> tuple[ScenarioAThermalBenchmarkResult, list[_Observation], list[_Observation]]:
    scenario_path = _resolve_path(config.scenario_a.config_path)
    baseline_obs = _run_tou_baseline(scenario_path, IEEE13_FEEDER_REL, controller)
    gridmind_obs, gm_host = _run_gridmind_closed_loop(scenario_path, IEEE13_FEEDER_REL)
    threshold = config.scenario_a.baseline_alarm_hotspot_c
    baseline_alarm_step: int | None = next(
        (
            obs.step
            for obs in baseline_obs
            if controller.check_static_thermal_alarm(
                _substation_hotspot(obs.frame), threshold
            )
        ),
        None,
    )
    warning_step: int | None = next(
        (
            obs.step
            for obs in gridmind_obs
            if (risk := _sub_risk(obs)) is not None
            and risk.risk_level is not RiskLevel.NORMAL
        ),
        None,
    )
    if baseline_alarm_step is not None and warning_step is not None:
        lead_steps = baseline_alarm_step - warning_step
    else:
        lead_steps = 0
    peak_hotspot = max(
        (_substation_hotspot(obs.frame) for obs in baseline_obs), default=0.0
    )
    zero_headroom_steps = sum(
        1
        for obs in gridmind_obs
        if (risk := _sub_risk(obs)) is not None
        and risk.recommended_headroom_kva <= 0.0
    )
    baseline_peak_import = max((obs.substation_kw for obs in baseline_obs), default=0.0)
    gridmind_peak_import = max((obs.substation_kw for obs in gridmind_obs), default=0.0)
    reduction_pct = (
        (baseline_peak_import - gridmind_peak_import) / baseline_peak_import * 100.0
        if baseline_peak_import > 0.0
        else 0.0
    )
    baseline_peak_kva = max((obs.head_kva for obs in baseline_obs), default=0.0)
    gridmind_peak_kva = max((obs.head_kva for obs in gridmind_obs), default=0.0)
    step_hours = 0.25
    flexible_shed_kwh = 0.0
    for obs in gridmind_obs:
        if obs.plan is not None:
            for schedule in obs.plan.flexible_load_shed_kw.values():
                if schedule:
                    flexible_shed_kwh += float(schedule[0]) * step_hours
    bess_discharge_kwh = sum(
        sum(max(0.0, float(power)) for power in obs.frame.bess_power_kw.values())
        * step_hours
        for obs in gridmind_obs
    )
    metrics = gm_host.get_metrics("transformer_risk")
    fault_mode_metrics = gm_host.get_metrics("transformer_fault_mode")
    result = ScenarioAThermalBenchmarkResult(
        feeder_id="ieee13",
        steps=len(gridmind_obs),
        baseline_first_alarm_step=baseline_alarm_step,
        gridmind_first_warning_step=warning_step,
        early_warning_lead_steps=lead_steps,
        early_warning_lead_minutes=lead_steps * 15,
        peak_hotspot_c=float(peak_hotspot),
        zero_headroom_steps=zero_headroom_steps,
        baseline_peak_import_kw=float(baseline_peak_import),
        gridmind_peak_import_kw=float(gridmind_peak_import),
        peak_import_reduction_pct=float(reduction_pct),
        baseline_peak_transformer_kva=float(baseline_peak_kva),
        gridmind_peak_transformer_kva=float(gridmind_peak_kva),
        gridmind_flexible_load_shed_kwh=float(flexible_shed_kwh),
        gridmind_bess_discharge_kwh=float(bess_discharge_kwh),
        onnx_p50_latency_ms=float(metrics.p50_latency_ms or 0.0),
        onnx_p95_latency_ms=float(metrics.p95_latency_ms or 0.0),
        fault_mode_onnx_p50_ms=float(fault_mode_metrics.p50_latency_ms or 0.0),
        fault_mode_onnx_p95_ms=float(fault_mode_metrics.p95_latency_ms or 0.0),
    )
    return result, baseline_obs, gridmind_obs


# --------------------------------------------------------------------------- #
# Scenario B - FLISR
# --------------------------------------------------------------------------- #
def _evaluate_scenario_b(
    replay: _PipelineReplay,
) -> ScenarioBFlisrBenchmarkResult:
    by_step = {item.step: item for item in replay.steps}
    zone02_plan = by_step[8].flisr_plan
    zone04_plan = by_step[16].flisr_plan
    fault_windows = set(range(8, 12)) | set(range(16, 20))
    healthy_steps = [
        item
        for item in replay.steps
        if item.step not in fault_windows
    ]
    false_positives_healthy = sum(
        1 for item in healthy_steps if item.flisr_plan.fault_detected
    )
    faulted = [item.flisr_plan for item in replay.steps if item.flisr_plan.fault_detected]
    radiality_rate = (
        100.0
        * sum(1 for plan in faulted if plan.radiality_verified)
        / len(faulted)
        if faulted
        else 0.0
    )
    powerflow_rate = (
        100.0
        * sum(1 for plan in faulted if plan.powerflow_verified)
        / len(faulted)
        if faulted
        else 0.0
    )
    planning_times = [
        item.flisr_plan.solve_time_ms
        for item in replay.steps
        if item.flisr_plan.fault_detected
    ]
    zone02_pct = (
        zone02_plan.restored_kw / zone02_plan.unserved_kw * 100.0
        if zone02_plan.unserved_kw > 0.0
        else 0.0
    )
    zone04_pct = (
        zone04_plan.restored_kw / zone04_plan.unserved_kw * 100.0
        if zone04_plan.unserved_kw > 0.0
        else 0.0
    )
    total_unserved = zone02_plan.unserved_kw + zone04_plan.unserved_kw
    total_restored = zone02_plan.restored_kw + zone04_plan.restored_kw
    overall_pct = total_restored / total_unserved * 100.0 if total_unserved > 0.0 else 0.0
    events_evaluated = sum(
        1
        for plan in (zone02_plan, zone04_plan)
        if plan.fault_detected
    )
    return ScenarioBFlisrBenchmarkResult(
        feeder_id="ieee123",
        steps=len(replay.steps),
        fault_events_evaluated=events_evaluated,
        zone02_unserved_kw=float(zone02_plan.unserved_kw),
        zone02_baseline_restored_kw=0.0,
        zone02_gridmind_restored_kw=float(zone02_plan.restored_kw),
        zone02_restoration_pct=float(zone02_pct),
        zone02_switching_steps=_format_switching_steps(zone02_plan),
        zone04_unserved_kw=float(zone04_plan.unserved_kw),
        zone04_baseline_restored_kw=0.0,
        zone04_gridmind_restored_kw=float(zone04_plan.restored_kw),
        zone04_restoration_pct=float(zone04_pct),
        zone04_switching_steps=_format_switching_steps(zone04_plan),
        total_unserved_kw=float(total_unserved),
        total_restored_kw=float(total_restored),
        overall_restoration_pct=float(overall_pct),
        radiality_pass_rate_pct=float(radiality_rate),
        powerflow_pass_rate_pct=float(powerflow_rate),
        false_positives_healthy_steps=int(false_positives_healthy),
        false_positives_scenario_a_c=0,
        all_plans_require_operator_approval=all(
            item.flisr_plan.requires_operator_approval for item in replay.steps
        ),
        median_planning_ms=_median(planning_times),
        fault_classifier_p50_ms=float(replay.fault_classifier_p50_ms),
        fault_classifier_p95_ms=float(replay.fault_classifier_p95_ms),
    )


# --------------------------------------------------------------------------- #
# Scenario C - EMS + NTL + clean control
# --------------------------------------------------------------------------- #
def _base_load_kw_map(feeder_rel: str) -> dict[str, float]:
    engine = OpenDSSEngine.from_yaml(_resolve_path(feeder_rel))
    engine.load()
    return {
        name: float(kw)
        for name, (_bus, kw) in engine.get_load_kw_by_name().items()
    }


def _evaluate_scenario_c(
    config: BenchmarkConfig,
    controller: ConventionalBaselineController,
) -> tuple[ScenarioCEmsNtlBenchmarkResult, list[_Observation], NtlAuditEvent]:
    scenario_path = _resolve_path(config.scenario_c.config_path)
    baseline_obs = _run_tou_baseline(scenario_path, IEEE123_FEEDER_REL, controller)
    gridmind_obs, gm_host = _run_gridmind_closed_loop(
        scenario_path, IEEE123_FEEDER_REL
    )
    ems_config = load_renewable_ems_config(_EMS_CONFIG_PATH)
    feeder = load_feeder_config(_resolve_path(IEEE123_FEEDER_REL))
    bess_limits = {unit.name: float(unit.max_kw) for unit in feeder.bess_units}
    baseline_peak_import = max((obs.substation_kw for obs in baseline_obs), default=0.0)
    gridmind_peak_import = max((obs.substation_kw for obs in gridmind_obs), default=0.0)
    import_reduction = (
        (baseline_peak_import - gridmind_peak_import) / baseline_peak_import * 100.0
        if baseline_peak_import > 0.0
        else 0.0
    )
    baseline_peak_kva = max((obs.head_kva for obs in baseline_obs), default=0.0)
    gridmind_peak_kva = max((obs.head_kva for obs in gridmind_obs), default=0.0)
    transformer_reduction = (
        (baseline_peak_kva - gridmind_peak_kva) / baseline_peak_kva * 100.0
        if baseline_peak_kva > 0.0
        else 0.0
    )
    baseline_midday_vmax = max(
        (obs.vmax_pu for obs in baseline_obs if 40 <= obs.step <= 56), default=0.0
    )
    gridmind_midday_vmax = max(
        (obs.vmax_pu for obs in gridmind_obs if 40 <= obs.step <= 56), default=0.0
    )
    step_hours = 0.25
    curtailment_kwh = 0.0
    soc_violations = 0
    inverter_violations = 0
    for obs in gridmind_obs:
        if obs.diagnostics is not None and obs.diagnostics.curtailment_kw:
            curtailment_kwh += float(obs.diagnostics.curtailment_kw[0]) * step_hours
        for soc in obs.frame.bess_soc_pct.values():
            if (
                soc < ems_config.bess.soc_min_pct - 1e-6
                or soc > ems_config.bess.soc_max_pct + 1e-6
            ):
                soc_violations += 1
        for name, power in obs.frame.bess_power_kw.items():
            if abs(float(power)) > bess_limits.get(name, 0.0) + 1e-6:
                inverter_violations += 1
    milp_times = [
        float(obs.plan.solve_time_ms) for obs in gridmind_obs if obs.plan is not None
    ]
    forecaster_metrics = gm_host.get_metrics("pv_load_forecast")
    frames = [obs.frame for obs in gridmind_obs]
    topology_engine = OpenDSSEngine.from_yaml(_resolve_path(IEEE123_FEEDER_REL))
    topology_engine.load()
    base_kw = {
        name: float(kw)
        for name, (_bus, kw) in topology_engine.get_load_kw_by_name().items()
    }
    topology_edges = topology_engine.get_topology_edges()
    source_bus = topology_engine.source_bus
    loss_config = load_energy_loss_config(_LOSS_CONFIG_PATH)
    ntl_host = OnnxPluginHost(require_checksum=True)
    ntl_coordinator = NtlCoordinator(
        loss_config,
        ntl_host,
        account_base_kw=base_kw,
        project_root=ROOT,
        topology_edges=topology_edges,
        source_bus=source_bus,
    )
    audit = ntl_coordinator.audit(frames)
    balance = ntl_coordinator.last_balance
    waterfall = ntl_coordinator.last_accounting
    if balance is None:
        raise RuntimeError("NTL audit did not produce an energy balance summary")
    if waterfall is None:
        raise RuntimeError("NTL audit did not produce an energy accounting waterfall")
    root_features = ntl_coordinator.last_root_cause_features
    if root_features is not None and len(root_features.meter_ids) > 0:
        probe = root_features.features[:1]
        for _ in range(20):
            ntl_coordinator.root_cause_classifier.predict_probabilities(probe)
    suspected = [
        record
        for record in audit.suspicious_accounts
        if record.classification is LossClassification.SUSPECTED_NTL
    ]
    drift_separated = any(
        record.meter_id == "s50c"
        and record.classification is LossClassification.METER_DRIFT
        for record in audit.suspicious_accounts
    )
    all_auto_disconnect_false = audit.auto_disconnect is False and all(
        getattr(record, "auto_disconnect", False) is False
        for record in audit.suspicious_accounts
    )
    ntl_metrics = ntl_host.get_metrics("ntl_ranker")
    root_cause_metrics = ntl_host.get_metrics("ntl_root_cause_classifier")
    microgrid_forecast_metrics = gm_host.get_metrics("microgrid_renewable_forecast")
    flexible_shifted_kwh = sum(
        abs(float(obs.diagnostics.flexible_load_shifted_kw)) * step_hours
        for obs in gridmind_obs
        if obs.diagnostics is not None
    )
    last_diag = next(
        (obs.diagnostics for obs in reversed(gridmind_obs) if obs.diagnostics is not None),
        None,
    )

    clean_scenario = load_scenario_config(scenario_path).model_copy(
        update={"sensor_overrides": {"ntl_bypass_meters": {}}}
    )
    clean_runner = ScenarioRunner(clean_scenario, project_root=ROOT)
    clean_result = clean_runner.run()
    clean_frames = clean_result.frames
    clean_host = OnnxPluginHost(require_checksum=True)
    clean_coordinator = NtlCoordinator(
        loss_config,
        clean_host,
        account_base_kw=base_kw,
        project_root=ROOT,
        topology_edges=topology_edges,
        source_bus=source_bus,
    )
    clean_audit = clean_coordinator.audit(clean_frames)
    clean_false_theft = sum(
        1
        for record in clean_audit.suspicious_accounts
        if record.classification is LossClassification.SUSPECTED_NTL
    )
    result = ScenarioCEmsNtlBenchmarkResult(
        baseline_peak_import_kw=float(baseline_peak_import),
        gridmind_peak_import_kw=float(gridmind_peak_import),
        peak_import_reduction_pct=float(import_reduction),
        baseline_peak_transformer_kva=float(baseline_peak_kva),
        gridmind_peak_transformer_kva=float(gridmind_peak_kva),
        peak_transformer_reduction_pct=float(transformer_reduction),
        baseline_midday_max_v_pu=float(baseline_midday_vmax),
        gridmind_midday_max_v_pu=float(gridmind_midday_vmax),
        gridmind_pv_curtailment_kwh=float(curtailment_kwh),
        gridmind_soc_violations=int(soc_violations),
        gridmind_inverter_violations=int(inverter_violations),
        ems_median_milp_ms=_median(milp_times),
        forecaster_p50_ms=float(forecaster_metrics.p50_latency_ms or 0.0),
        forecaster_p95_ms=float(forecaster_metrics.p95_latency_ms or 0.0),
        energy_supplied_kwh=float(balance.energy_supplied_kwh),
        energy_metered_kwh=float(balance.energy_metered_kwh),
        technical_loss_kwh=float(balance.technical_loss_kwh),
        unexplained_residual_kwh=float(balance.unexplained_residual_kwh),
        ntl_ratio_pct=float(balance.ntl_ratio_pct),
        baseline_theft_accounts_identified=0,
        gridmind_theft_accounts_identified=len(suspected),
        gridmind_identified_ids=tuple(record.meter_id for record in suspected),
        drift_account_separated_as_drift=bool(drift_separated),
        clean_control_false_theft_flags=int(clean_false_theft),
        all_records_auto_disconnect_false=bool(all_auto_disconnect_false),
        ntl_onnx_p50_ms=float(ntl_metrics.p50_latency_ms or 0.0),
        commercial_billing_gap_kwh=float(waterfall.commercial_billing_gap_kwh),
        attributed_meter_drift_kwh=float(waterfall.attributed_meter_drift_kwh),
        attributed_suspected_ntl_kwh=float(waterfall.attributed_suspected_ntl_kwh),
        billing_efficiency_pct=float(waterfall.billing_efficiency_pct),
        collection_efficiency_pct=float(waterfall.collection_efficiency_pct),
        td_loss_pct=float(waterfall.td_loss_pct),
        atc_loss_pct=float(waterfall.atc_loss_pct),
        suspected_ntl_pct=float(waterfall.suspected_ntl_pct),
        estimated_revenue_at_risk_usd=float(
            waterfall.estimated_revenue_at_risk_usd
        ),
        root_cause_classifier_p50_ms=float(
            root_cause_metrics.p50_latency_ms or 0.0
        ),
        root_cause_classifier_p95_ms=float(
            root_cause_metrics.p95_latency_ms or 0.0
        ),
        microgrid_forecaster_p50_ms=float(
            microgrid_forecast_metrics.p50_latency_ms or 0.0
        ),
        microgrid_forecaster_p95_ms=float(
            microgrid_forecast_metrics.p95_latency_ms or 0.0
        ),
        microgrid_forecast_inferences=int(microgrid_forecast_metrics.total_inferences),
        gridmind_flexible_load_shifted_kwh=float(flexible_shifted_kwh),
        gridmind_flex_energy_obligation_met=(
            bool(last_diag.flexible_load_energy_obligation_met)
            if last_diag is not None
            else True
        ),
        gridmind_cumulative_efc=(
            float(last_diag.bess_efc_cumulative) if last_diag is not None else 0.0
        ),
        gridmind_tou_cost_usd=(
            float(last_diag.cumulative_cost_usd) if last_diag is not None else 0.0
        ),
        gridmind_tou_savings_usd=(
            float(last_diag.cumulative_savings_usd) if last_diag is not None else 0.0
        ),
        gridmind_renewable_self_consumption_pct=(
            float(last_diag.renewable_self_consumption_pct)
            if last_diag is not None
            else 0.0
        ),
        gridmind_operating_condition=(
            last_diag.operating_condition
            if last_diag is not None
            else "NORMAL_GRID_CONNECTED"
        ),
    )
    return result, gridmind_obs, audit


# --------------------------------------------------------------------------- #
# Unified Pillar - cross-module directive & platform health metrics
# --------------------------------------------------------------------------- #
def _mean_or(values: tuple[float, ...], default: float = 100.0) -> float:
    return float(statistics.mean(values)) if values else default


def _min_or(values: tuple[float, ...], default: float = 100.0) -> float:
    return float(min(values)) if values else default


def _max_or(values: tuple[float, ...], default: float = 100.0) -> float:
    return float(max(values)) if values else default


def _evaluate_unified_platform(
    scenario_a_replay: _PipelineReplay,
    scenario_b_replay: _PipelineReplay,
    scenario_c_replay: _PipelineReplay,
) -> UnifiedPlatformBenchmarkResult:
    a_scores = scenario_a_replay.health_scores
    b_scores = scenario_b_replay.health_scores
    c_scores = scenario_c_replay.health_scores
    nominal = _max_or(c_scores)
    stressed = min(
        _min_or(a_scores),
        _min_or(b_scores),
    )
    safety_ok = bool(
        scenario_a_replay.safety_invariants_ok
        and scenario_b_replay.safety_invariants_ok
        and scenario_c_replay.safety_invariants_ok
    )
    return UnifiedPlatformBenchmarkResult(
        scenario_a_loop_counts=dict(scenario_a_replay.loop_counts),
        scenario_b_loop_counts=dict(scenario_b_replay.loop_counts),
        scenario_c_loop_counts=dict(scenario_c_replay.loop_counts),
        scenario_a_active_loops=scenario_a_replay.active_loops,
        scenario_b_active_loops=scenario_b_replay.active_loops,
        scenario_c_active_loops=scenario_c_replay.active_loops,
        scenario_a_min_platform_health=_min_or(a_scores),
        scenario_a_mean_platform_health=_mean_or(a_scores),
        scenario_b_min_platform_health=_min_or(b_scores),
        scenario_b_mean_platform_health=_mean_or(b_scores),
        scenario_c_min_platform_health=_min_or(c_scores),
        scenario_c_mean_platform_health=_mean_or(c_scores),
        scenario_c_max_platform_health=_max_or(c_scores),
        nominal_platform_health_score=float(nominal),
        stressed_platform_health_min=float(stressed),
        registered_onnx_plugins=int(scenario_c_replay.onnx_plugins_loaded),
        safety_invariants_ok=safety_ok,
    )


# --------------------------------------------------------------------------- #
# Offline resilience
# --------------------------------------------------------------------------- #
def _evaluate_offline_resilience(
    config: BenchmarkConfig,
    controller: ConventionalBaselineController,
    outage_replay: _PipelineReplay,
    ieee123_replay: _PipelineReplay,
) -> OfflineResilienceBenchmarkResult:
    disconnect_step = config.scenario_a.wan_disconnect_step
    reconnect_step = config.scenario_a.wan_reconnect_step
    offline_steps_count = max(0, reconnect_step - disconnect_step)
    buffered = outage_replay.buffered_alerts
    baseline_dropped, baseline_recovered = controller.evaluate_cloud_only_alert_drop(
        buffered
    )
    synced = (
        outage_replay.reconnect_report.synced
        if outage_replay.reconnect_report is not None
        else 0
    )
    pipeline_ieee13_ms = _median(
        [item.pipeline_latency_ms for item in outage_replay.steps]
    )
    pipeline_ieee123_ms = _median(
        [item.pipeline_latency_ms for item in ieee123_replay.steps]
    )
    return OfflineResilienceBenchmarkResult(
        disconnect_step=disconnect_step,
        reconnect_step=reconnect_step,
        offline_steps_count=offline_steps_count,
        baseline_alerts_dropped_offline=int(baseline_dropped),
        baseline_alerts_recovered=int(baseline_recovered),
        gridmind_alerts_buffered_offline=int(buffered),
        gridmind_alerts_synced_on_reconnect=int(synced),
        gridmind_alerts_dropped=int(max(0, buffered - synced)),
        gridmind_duplicate_deliveries=int(ieee123_replay.duplicate_deliveries),
        pipeline_ieee13_median_ms=float(pipeline_ieee13_ms),
        pipeline_ieee123_median_ms=float(pipeline_ieee123_ms),
        onnx_plugins_loaded=int(ieee123_replay.onnx_plugins_loaded),
        onnx_total_errors=int(ieee123_replay.onnx_total_errors),
        grid_anomaly_detector_p50_ms=float(
            ieee123_replay.grid_anomaly_detector_p50_ms
        ),
        grid_anomaly_detector_p95_ms=float(
            ieee123_replay.grid_anomaly_detector_p95_ms
        ),
    )


# --------------------------------------------------------------------------- #
# Summary table + Markdown/JSON artifacts
# --------------------------------------------------------------------------- #
def _summary_rows(
    se_results: tuple[StateEstimationBenchmarkResult, ...],
    scenario_a: ScenarioAThermalBenchmarkResult,
    scenario_b: ScenarioBFlisrBenchmarkResult,
    scenario_c: ScenarioCEmsNtlBenchmarkResult,
    offline: OfflineResilienceBenchmarkResult,
    unified: UnifiedPlatformBenchmarkResult,
) -> tuple[ModuleComparisonRow, ...]:
    rows: list[ModuleComparisonRow] = []
    for item in se_results:
        rows.append(
            ModuleComparisonRow(
                module=f"Module 4 - Grid Visibility ({item.feeder_id})",
                metric="Voltage RMSE (p.u., sparse 30% sensing)",
                baseline=f"{item.baseline_rmse_pu:.5f}",
                gridmind=f"{item.gridmind_rmse_pu:.5f}",
                improvement=f"{item.rmse_improvement_pct:.1f}% lower RMSE",
            )
        )
    detected_count = sum(1 for item in se_results if item.gridmind_bias_detected)
    rows.append(
        ModuleComparisonRow(
            module="Module 4 - Bad-Data Detection",
            metric="+0.10 p.u. sensor bias detection",
            baseline="NOT DETECTED (no estimator)",
            gridmind=f"FLAGGED & REJECTED BY LNR ({detected_count}/{len(se_results)})",
            improvement=(
                f"0/{len(se_results)} baseline vs "
                f"{detected_count}/{len(se_results)} GRIDMIND"
            ),
        )
    )
    rows.append(
        ModuleComparisonRow(
            module="Module 1 - Transformer Intelligence",
            metric="Scenario A thermal early-warning lead",
            baseline=f"0 min (static {scenario_a.baseline_first_alarm_step} alarm)",
            gridmind=f"{scenario_a.early_warning_lead_minutes} min lead",
            improvement=f"warning at step {scenario_a.gridmind_first_warning_step}",
        )
    )
    rows.append(
        ModuleComparisonRow(
            module="Module 1+3 - Scenario A Coupling",
            metric="Peak substation import / transformer loading",
            baseline=f"{scenario_a.baseline_peak_import_kw:.1f} kW / "
            f"{scenario_a.baseline_peak_transformer_kva:.1f} kVA",
            gridmind=f"{scenario_a.gridmind_peak_import_kw:.1f} kW / "
            f"{scenario_a.gridmind_peak_transformer_kva:.1f} kVA",
            improvement=f"{scenario_a.peak_import_reduction_pct:.2f}% import reduction",
        )
    )
    baseline_restored = (
        scenario_b.zone02_baseline_restored_kw + scenario_b.zone04_baseline_restored_kw
    )
    rows.append(
        ModuleComparisonRow(
            module="Module 2 - Self-Healing FLISR",
            metric="Restored load across 2 fault events",
            baseline=f"{baseline_restored:.1f} kW restored (manual)",
            gridmind=f"{scenario_b.total_restored_kw:.1f} kW "
            f"({scenario_b.overall_restoration_pct:.1f}%)",
            improvement=(
                f"+{scenario_b.total_restored_kw - baseline_restored:.1f} kW restored; "
                f"radiality/PF {scenario_b.radiality_pass_rate_pct:.0f}%/"
                f"{scenario_b.powerflow_pass_rate_pct:.0f}%"
            ),
        )
    )
    rows.append(
        ModuleComparisonRow(
            module="Module 3 - Renewable EMS",
            metric="Scenario C peak import / transformer loading",
            baseline=f"{scenario_c.baseline_peak_import_kw:.1f} kW / "
            f"{scenario_c.baseline_peak_transformer_kva:.1f} kVA",
            gridmind=f"{scenario_c.gridmind_peak_import_kw:.1f} kW / "
            f"{scenario_c.gridmind_peak_transformer_kva:.1f} kVA",
            improvement=f"{scenario_c.peak_import_reduction_pct:.2f}% import reduction",
        )
    )
    rows.append(
        ModuleComparisonRow(
            module="Module 5 - Energy Loss & NTL",
            metric="Suspected theft accounts identified / drift separation",
            baseline=f"{scenario_c.baseline_theft_accounts_identified} identified",
            gridmind=f"{scenario_c.gridmind_theft_accounts_identified} identified "
            f"({', '.join(scenario_c.gridmind_identified_ids)})",
            improvement=f"s50c drift separated={scenario_c.drift_account_separated_as_drift}; "
            f"clean control false flags={scenario_c.clean_control_false_theft_flags}",
        )
    )
    rows.append(
        ModuleComparisonRow(
            module="Edge Resilience - Offline Store-and-Forward",
            metric="Alerts during WAN outage",
            baseline=f"{offline.baseline_alerts_dropped_offline} dropped, "
            f"{offline.baseline_alerts_recovered} recovered",
            gridmind=f"{offline.gridmind_alerts_buffered_offline} buffered, "
            f"{offline.gridmind_alerts_synced_on_reconnect} synced",
            improvement=f"{offline.gridmind_alerts_dropped} drops, "
            f"{offline.gridmind_duplicate_deliveries} duplicates",
        )
    )
    total_directives = sum(
        value
        for counts in (
            unified.scenario_a_loop_counts,
            unified.scenario_b_loop_counts,
            unified.scenario_c_loop_counts,
        )
        for value in counts.values()
    )
    rows.append(
        ModuleComparisonRow(
            module="Unified Pillar - Cross-Module Closed-Loop Fusion",
            metric="Composite platform health (nominal vs. stressed)",
            baseline="Independent module silos (no feedback directives)",
            gridmind=(
                f"nominal {unified.nominal_platform_health_score:.2f} / "
                f"stressed min {unified.stressed_platform_health_min:.2f}"
            ),
            improvement=(
                f"{total_directives} cross-module directives fired across "
                f"Scenarios A/B/C; {unified.registered_onnx_plugins} ONNX plugins"
            ),
        )
    )
    return tuple(rows)


def _write_markdown(report: BenchmarkSuiteReport) -> str:
    lines: list[str] = [
        "# GRIDMIND Part D Stage 1 - Baseline vs GRIDMIND Empirical Benchmark",
        "",
        "## Provenance",
        f"- Generated at (UTC): `{report.generated_at_utc.isoformat()}`",
        f"- Git commit: `{report.git_commit_sha}`",
        f"- Python: `{report.python_version}`",
        f"- Seed: `{report.seed}`",
        f"- proprietary_sdk_used: `{report.proprietary_sdk_used}`",
        "",
        "## Executive Comparison Table",
        "",
        "| Module | Metric | Baseline | GRIDMIND | Improvement |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in report.summary_table_rows:
        lines.append(
            f"| {row.module} | {row.metric} | {row.baseline} | "
            f"{row.gridmind} | {row.improvement} |"
        )
    lines.extend(
        [
            "",
            "## Module 4 - State Estimation",
            "",
            "| Feeder | Nodes | Obs % | Baseline RMSE | GRIDMIND RMSE | "
            "RMSE improvement | Bias detected baseline/GRIDMIND | Post-rejection RMSE | "
            "Median solve ms |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
        ]
    )
    for item in report.state_estimation:
        lines.append(
            f"| {item.feeder_id} | {item.node_count} | {item.observability_pct:.2f} | "
            f"{item.baseline_rmse_pu:.5f} | {item.gridmind_rmse_pu:.5f} | "
            f"{item.rmse_improvement_pct:.2f}% | "
            f"{item.baseline_bias_detected}/{item.gridmind_bias_detected} | "
            f"{item.gridmind_post_rejection_rmse_pu:.5f} | "
            f"{item.gridmind_median_solve_ms:.3f} |"
        )
    a = report.scenario_a
    lines.extend(
        [
            "",
            "## Scenario A - Thermal Overload & M1 -> M3 Coupling (IEEE 13)",
            "",
            f"- First baseline static alarm step: `{a.baseline_first_alarm_step}`",
            f"- First GRIDMIND M1 warning step: `{a.gridmind_first_warning_step}`",
            f"- Early-warning lead: `{a.early_warning_lead_steps}` steps "
            f"(`{a.early_warning_lead_minutes}` minutes)",
            f"- Peak substation hot-spot: `{a.peak_hotspot_c:.2f} C`",
            f"- Zero-headroom M1 steps: `{a.zero_headroom_steps}`",
            f"- Baseline peak import: `{a.baseline_peak_import_kw:.2f} kW`",
            f"- GRIDMIND peak import: `{a.gridmind_peak_import_kw:.2f} kW` "
            f"(`{a.peak_import_reduction_pct:.2f}%` reduction)",
            f"- Baseline peak transformer: `{a.baseline_peak_transformer_kva:.2f} kVA`",
            f"- GRIDMIND peak transformer: `{a.gridmind_peak_transformer_kva:.2f} kVA`",
            f"- GRIDMIND flexible load shed: `{a.gridmind_flexible_load_shed_kwh:.2f} kWh`",
            f"- GRIDMIND BESS discharge: `{a.gridmind_bess_discharge_kwh:.2f} kWh`",
            f"- Transformer ONNX latency p50/p95: "
            f"`{a.onnx_p50_latency_ms:.4f}/{a.onnx_p95_latency_ms:.4f} ms`",
        ]
    )
    b = report.scenario_b
    lines.extend(
        [
            "",
            "## Scenario B - Fault Intelligence & FLISR (IEEE 123)",
            "",
            f"- Fault events evaluated: `{b.fault_events_evaluated}`",
            f"- Zone-02 (SLG bus 60): unserved `{b.zone02_unserved_kw:.1f} kW`, "
            f"baseline restored `{b.zone02_baseline_restored_kw:.1f} kW`, "
            f"GRIDMIND restored `{b.zone02_gridmind_restored_kw:.1f} kW` "
            f"(`{b.zone02_restoration_pct:.1f}%`)",
            f"- Zone-02 switching: `{' -> '.join(b.zone02_switching_steps)}`",
            f"- Zone-04 (3PH bus 67): unserved `{b.zone04_unserved_kw:.1f} kW`, "
            f"baseline restored `{b.zone04_baseline_restored_kw:.1f} kW`, "
            f"GRIDMIND restored `{b.zone04_gridmind_restored_kw:.1f} kW` "
            f"(`{b.zone04_restoration_pct:.1f}%`)",
            f"- Zone-04 switching: `{' -> '.join(b.zone04_switching_steps)}`",
            f"- Total restored: `{b.total_restored_kw:.1f} / {b.total_unserved_kw:.1f} kW` "
            f"(`{b.overall_restoration_pct:.1f}%`)",
            f"- Radiality / OpenDSS PF pass rate: "
            f"`{b.radiality_pass_rate_pct:.1f}% / {b.powerflow_pass_rate_pct:.1f}%`",
            f"- False positives healthy steps / Scenario A+C: "
            f"`{b.false_positives_healthy_steps} / {b.false_positives_scenario_a_c}`",
            f"- All plans require operator approval: "
            f"`{b.all_plans_require_operator_approval}`",
            f"- Median planning latency: `{b.median_planning_ms:.3f} ms`",
        ]
    )
    c = report.scenario_c
    lines.extend(
        [
            "",
            "## Scenario C - Renewable EMS & NTL Detection (IEEE 123)",
            "",
            "### Module 3 - EMS",
            f"- Peak import baseline/GRIDMIND: "
            f"`{c.baseline_peak_import_kw:.2f} / {c.gridmind_peak_import_kw:.2f} kW` "
            f"(`{c.peak_import_reduction_pct:.2f}%`)",
            f"- Peak transformer baseline/GRIDMIND: "
            f"`{c.baseline_peak_transformer_kva:.2f} / {c.gridmind_peak_transformer_kva:.2f} kVA` "
            f"(`{c.peak_transformer_reduction_pct:.2f}%`)",
            f"- Midday max voltage baseline/GRIDMIND: "
            f"`{c.baseline_midday_max_v_pu:.4f} / {c.gridmind_midday_max_v_pu:.4f} p.u.`",
            f"- GRIDMIND PV curtailment: `{c.gridmind_pv_curtailment_kwh:.3f} kWh`",
            f"- SoC / inverter violations: "
            f"`{c.gridmind_soc_violations} / {c.gridmind_inverter_violations}`",
            f"- Median MILP solve time: `{c.ems_median_milp_ms:.2f} ms`",
            f"- Forecaster ONNX p50/p95: "
            f"`{c.forecaster_p50_ms:.4f}/{c.forecaster_p95_ms:.4f} ms`",
            f"- 6th plugin microgrid_renewable_forecast ONNX p50/p95: "
            f"`{c.microgrid_forecaster_p50_ms:.4f}/"
            f"{c.microgrid_forecaster_p95_ms:.4f} ms` "
            f"(inferences: {c.microgrid_forecast_inferences})",
            f"- Flexible-load energy shifted: "
            f"`{c.gridmind_flexible_load_shifted_kwh:.2f} kWh` "
            f"(obligation met: {c.gridmind_flex_energy_obligation_met})",
            f"- Cumulative BESS EFC: `{c.gridmind_cumulative_efc:.4f}`",
            f"- ToU cumulative cost/savings: "
            f"`${c.gridmind_tou_cost_usd:.2f} / ${c.gridmind_tou_savings_usd:.2f}`",
            f"- Renewable self-consumption: "
            f"`{c.gridmind_renewable_self_consumption_pct:.2f}%`",
            f"- Final microgrid operating condition: "
            f"`{c.gridmind_operating_condition}`",
            "",
            "### Module 5 - NTL Energy Balance",
            f"- Energy supplied: `{c.energy_supplied_kwh:.2f} kWh`",
            f"- Energy metered: `{c.energy_metered_kwh:.2f} kWh`",
            f"- OpenDSS technical losses: `{c.technical_loss_kwh:.2f} kWh`",
            f"- Unexplained NTL residual: `{c.unexplained_residual_kwh:.2f} kWh` "
            f"(`{c.ntl_ratio_pct:.3f}%`)",
            f"- Theft accounts baseline/GRIDMIND: "
            f"`{c.baseline_theft_accounts_identified} / {c.gridmind_theft_accounts_identified}` "
            f"({', '.join(c.gridmind_identified_ids)})",
            f"- 2% drift account separated as METER_DRIFT: "
            f"`{c.drift_account_separated_as_drift}`",
            f"- Clean 96-step control false theft flags: "
            f"`{c.clean_control_false_theft_flags}`",
            f"- All records auto_disconnect=False: "
            f"`{c.all_records_auto_disconnect_false}`",
            f"- NTL ranker ONNX p50: `{c.ntl_onnx_p50_ms:.4f} ms`",
            f"- 8th ONNX ntl_root_cause_classifier p50/p95: "
            f"`{c.root_cause_classifier_p50_ms:.4f}/"
            f"{c.root_cause_classifier_p95_ms:.4f} ms`",
            f"- Energy accounting: commercial gap "
            f"`{c.commercial_billing_gap_kwh:.2f} kWh`, meter drift "
            f"`{c.attributed_meter_drift_kwh:.2f} kWh`, suspected NTL "
            f"`{c.attributed_suspected_ntl_kwh:.2f} kWh`",
            f"- RDSS KPIs: billing eff `{c.billing_efficiency_pct:.2f}%`, "
            f"collection eff `{c.collection_efficiency_pct:.2f}%`, T&D loss "
            f"`{c.td_loss_pct:.2f}%`, AT&C loss `{c.atc_loss_pct:.2f}%`, "
            f"suspected NTL `{c.suspected_ntl_pct:.2f}%`, revenue-at-risk "
            f"`${c.estimated_revenue_at_risk_usd:.2f}`",
        ]
    )
    r = report.offline_resilience
    lines.extend(
        [
            "",
            "## Edge Offline Resilience (Scenario A WAN Outage)",
            "",
            f"- Outage steps: `{r.disconnect_step}` to `{r.reconnect_step - 1}` "
            f"(`{r.offline_steps_count}` steps)",
            f"- Baseline cloud-only alerts dropped/recovered: "
            f"`{r.baseline_alerts_dropped_offline} / {r.baseline_alerts_recovered}`",
            f"- GRIDMIND alerts buffered/synced/dropped/duplicates: "
            f"`{r.gridmind_alerts_buffered_offline} / "
            f"{r.gridmind_alerts_synced_on_reconnect} / "
            f"{r.gridmind_alerts_dropped} / {r.gridmind_duplicate_deliveries}`",
            f"- Pipeline median latency IEEE 13 / IEEE 123: "
            f"`{r.pipeline_ieee13_median_ms:.2f} / {r.pipeline_ieee123_median_ms:.2f} ms`",
            f"- ONNX plugins loaded / total errors: "
            f"`{r.onnx_plugins_loaded} / {r.onnx_total_errors}`",
            f"- 7th ONNX grid_anomaly_detector p50/p95: "
            f"`{r.grid_anomaly_detector_p50_ms:.4f}/"
            f"{r.grid_anomaly_detector_p95_ms:.4f} ms`",
        ]
    )
    u = report.unified_platform
    lines.extend(
        [
            "",
            "## Unified Pillar - Cross-Module Closed-Loop Intelligence Fusion",
            "",
            f"- Nominal platform health score (Scenario C max): "
            f"`{u.nominal_platform_health_score:.2f}`",
            f"- Stressed platform health score (min across Scenarios A/B): "
            f"`{u.stressed_platform_health_min:.2f}`",
            f"- Scenario A health min/mean: "
            f"`{u.scenario_a_min_platform_health:.2f} / "
            f"{u.scenario_a_mean_platform_health:.2f}`",
            f"- Scenario B health min/mean: "
            f"`{u.scenario_b_min_platform_health:.2f} / "
            f"{u.scenario_b_mean_platform_health:.2f}`",
            f"- Scenario C health min/mean/max: "
            f"`{u.scenario_c_min_platform_health:.2f} / "
            f"{u.scenario_c_mean_platform_health:.2f} / "
            f"{u.scenario_c_max_platform_health:.2f}`",
            f"- Scenario A active loops: `{', '.join(u.scenario_a_active_loops) or 'none'}`",
            f"- Scenario B active loops: `{', '.join(u.scenario_b_active_loops) or 'none'}`",
            f"- Scenario C active loops: `{', '.join(u.scenario_c_active_loops) or 'none'}`",
            f"- Scenario A loop counts: `{json.dumps(u.scenario_a_loop_counts, sort_keys=True)}`",
            f"- Scenario B loop counts: `{json.dumps(u.scenario_b_loop_counts, sort_keys=True)}`",
            f"- Scenario C loop counts: `{json.dumps(u.scenario_c_loop_counts, sort_keys=True)}`",
            f"- Registered ONNX plugins: `{u.registered_onnx_plugins}`",
            f"- Safety invariants verified: `{u.safety_invariants_ok}`",
            "",
        ]
    )
    return "\n".join(lines)


def _write_figures(
    report: BenchmarkSuiteReport, curves: _BenchmarkCurves, figures_dir: Path
) -> None:
    figures_dir.mkdir(parents=True, exist_ok=True)
    se_results = list(report.state_estimation)
    feeder_labels = [
        "IEEE 13" if item.feeder_id == "ieee13" else "IEEE 123" for item in se_results
    ]
    fig1 = go.Figure()
    fig1.add_trace(
        go.Bar(
            x=feeder_labels,
            y=[item.baseline_rmse_pu for item in se_results],
            name="Conventional Baseline (sparse flat)",
            marker_color="#94a3b8",
        )
    )
    fig1.add_trace(
        go.Bar(
            x=feeder_labels,
            y=[item.gridmind_rmse_pu for item in se_results],
            name="GRIDMIND WLS State Estimator",
            marker_color="#2563eb",
        )
    )
    fig1.add_trace(
        go.Scatter(
            x=feeder_labels,
            y=[0.01, 0.01],
            mode="lines+markers",
            name="0.01 p.u. target threshold",
            line={"color": "#dc2626", "dash": "dash", "width": 2},
        )
    )
    fig1.update_layout(
        title="Module 4 - Voltage RMSE: Conventional Baseline vs GRIDMIND WLS",
        barmode="group",
        template="plotly_white",
        yaxis_title="Voltage RMSE (p.u.)",
        xaxis_title="Feeder",
    )
    fig1.write_html(
        str(figures_dir / "fig1_state_estimation_rmse.html"), include_plotlyjs="cdn"
    )

    fig2 = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.10,
        subplot_titles=(
            "Scenario A Substation Hot-Spot (C)",
            "Scenario A Substation Import (kW)",
        ),
    )
    fig2.add_trace(
        go.Scatter(
            x=list(curves.scenario_a_steps),
            y=list(curves.baseline_hotspot_c),
            mode="lines",
            name="Baseline hot-spot (C)",
            line={"color": "#f59e0b", "width": 2},
        ),
        row=1,
        col=1,
    )
    fig2.add_trace(
        go.Scatter(
            x=list(curves.scenario_a_steps),
            y=list(curves.gridmind_hotspot_c),
            mode="lines",
            name="GRIDMIND closed-loop hot-spot (C)",
            line={"color": "#dc2626", "width": 2},
        ),
        row=1,
        col=1,
    )
    if curves.scenario_a_warning_step is not None:
        fig2.add_trace(
            go.Scatter(
                x=[curves.scenario_a_warning_step, curves.scenario_a_warning_step],
                y=[60.0, 180.0],
                mode="lines",
                name=f"GRIDMIND early warning step {curves.scenario_a_warning_step}",
                line={"color": "#2563eb", "dash": "dot", "width": 2},
            ),
            row=1,
            col=1,
        )
    if curves.scenario_a_alarm_step is not None:
        fig2.add_trace(
            go.Scatter(
                x=[curves.scenario_a_alarm_step, curves.scenario_a_alarm_step],
                y=[60.0, 180.0],
                mode="lines",
                name=f"Baseline static 120 C alarm step {curves.scenario_a_alarm_step}",
                line={"color": "#f59e0b", "dash": "dash", "width": 2},
            ),
            row=1,
            col=1,
        )
    fig2.add_trace(
        go.Scatter(
            x=list(curves.scenario_a_steps),
            y=[120.0] * len(curves.scenario_a_steps),
            mode="lines",
            name="Baseline 120 C threshold",
            line={"color": "#64748b", "dash": "dash", "width": 1},
        ),
        row=1,
        col=1,
    )
    fig2.add_trace(
        go.Scatter(
            x=list(curves.scenario_a_steps),
            y=list(curves.baseline_substation_kw),
            mode="lines",
            name="Baseline substation import (kW)",
            line={"color": "#94a3b8", "width": 2},
        ),
        row=2,
        col=1,
    )
    fig2.add_trace(
        go.Scatter(
            x=list(curves.scenario_a_steps),
            y=list(curves.gridmind_substation_kw),
            mode="lines",
            name="GRIDMIND substation import (kW)",
            line={"color": "#16a34a", "width": 2},
        ),
        row=2,
        col=1,
    )
    fig2.update_layout(
        title="Scenario A - Thermal Early Warning & M1 -> M3 Peak Reduction",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    fig2.write_html(
        str(figures_dir / "fig2_scenario_a_thermal_coupling.html"),
        include_plotlyjs="cdn",
    )

    b = report.scenario_b
    zones = ["Zone-02 (SLG bus 60)", "Zone-04 (3PH bus 67)"]
    fig3 = go.Figure()
    fig3.add_trace(
        go.Bar(
            x=zones,
            y=[b.zone02_unserved_kw, b.zone04_unserved_kw],
            name="Unserved load (kW)",
            marker_color="#64748b",
        )
    )
    fig3.add_trace(
        go.Bar(
            x=zones,
            y=[b.zone02_baseline_restored_kw, b.zone04_baseline_restored_kw],
            name="Baseline restored (manual, kW)",
            marker_color="#f59e0b",
        )
    )
    fig3.add_trace(
        go.Bar(
            x=zones,
            y=[b.zone02_gridmind_restored_kw, b.zone04_gridmind_restored_kw],
            name="GRIDMIND FLISR restored (kW)",
            marker_color="#16a34a",
        )
    )
    fig3.update_layout(
        title="Scenario B - FLISR Restoration: Baseline vs GRIDMIND",
        barmode="group",
        template="plotly_white",
        yaxis_title="Power (kW)",
        xaxis_title="Fault Event",
        annotations=[
            {
                "text": (
                    f"Radiality verified: {b.radiality_pass_rate_pct:.1f}% | "
                    f"OpenDSS PF verified: {b.powerflow_pass_rate_pct:.1f}% | "
                    f"Operator approval required: {b.all_plans_require_operator_approval}"
                ),
                "xref": "paper",
                "yref": "paper",
                "x": 0.5,
                "y": 1.12,
                "showarrow": False,
            }
        ],
    )
    fig3.write_html(
        str(figures_dir / "fig3_scenario_b_flisr_restoration.html"),
        include_plotlyjs="cdn",
    )

    c = report.scenario_c
    fig4 = make_subplots(
        rows=2,
        cols=2,
        specs=[[{"colspan": 2}, None], [{}, {}]],
        subplot_titles=(
            "EMS Peak Loading: Baseline vs GRIDMIND",
            "Energy Balance Waterfall (kWh)",
            "Ranked Suspicious Accounts (audit only)",
        ),
    )
    fig4.add_trace(
        go.Bar(
            x=["Peak Import (kW)", "Peak Transformer (kVA)"],
            y=[c.baseline_peak_import_kw, c.baseline_peak_transformer_kva],
            name="Conventional fixed-TOU baseline",
            marker_color="#94a3b8",
        ),
        row=1,
        col=1,
    )
    fig4.add_trace(
        go.Bar(
            x=["Peak Import (kW)", "Peak Transformer (kVA)"],
            y=[c.gridmind_peak_import_kw, c.gridmind_peak_transformer_kva],
            name="GRIDMIND EMS closed-loop",
            marker_color="#2563eb",
        ),
        row=1,
        col=1,
    )
    fig4.add_trace(
        go.Waterfall(
            measure=["absolute", "relative", "relative", "total"],
            x=["E_sup", "-E_metered", "-E_tech", "Unexplained NTL"],
            y=[
                c.energy_supplied_kwh,
                -c.energy_metered_kwh,
                -c.technical_loss_kwh,
                c.unexplained_residual_kwh,
            ],
            name="Energy balance",
            increasing={"marker": {"color": "#dc2626"}},
            decreasing={"marker": {"color": "#16a34a"}},
            totals={"marker": {"color": "#f59e0b"}},
        ),
        row=2,
        col=1,
    )
    audit = curves.ntl_audit
    if audit is not None and audit.suspicious_accounts:
        account_ids = [record.meter_id for record in audit.suspicious_accounts]
        account_scores = [record.anomaly_score for record in audit.suspicious_accounts]
        account_colors = [
            "#dc2626"
            if record.classification is LossClassification.SUSPECTED_NTL
            else "#f59e0b"
            for record in audit.suspicious_accounts
        ]
        fig4.add_trace(
            go.Bar(
                x=account_scores,
                y=account_ids,
                orientation="h",
                marker={"color": account_colors},
                name="Suspicious account score (auto_disconnect=False)",
            ),
            row=2,
            col=2,
        )
    else:
        fig4.add_trace(
            go.Bar(x=[0.0], y=["none"], orientation="h", name="No suspicious accounts"),
            row=2,
            col=2,
        )
    fig4.update_layout(
        title="Scenario C - EMS Peak Reduction & NTL Energy Balance",
        barmode="group",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    fig4.write_html(
        str(figures_dir / "fig4_scenario_c_ems_ntl.html"), include_plotlyjs="cdn"
    )

    fig5 = make_subplots(
        rows=2,
        cols=1,
        vertical_spacing=0.13,
        subplot_titles=(
            "Panel A - ONNX Plug-in & Solver Latencies (ms)",
            "Panel B - WAN Outage Alert Resilience",
        ),
    )
    plugin_labels = [name for name, _p50, _p95 in curves.plugin_latencies]
    fig5.add_trace(
        go.Bar(
            x=plugin_labels,
            y=[p50 for _name, p50, _p95 in curves.plugin_latencies],
            name="ONNX p50 (ms)",
            marker_color="#2563eb",
        ),
        row=1,
        col=1,
    )
    fig5.add_trace(
        go.Bar(
            x=plugin_labels,
            y=[p95 for _name, _p50, p95 in curves.plugin_latencies],
            name="ONNX p95 (ms)",
            marker_color="#7c3aed",
        ),
        row=1,
        col=1,
    )
    solver_labels = [name for name, _value in curves.wls_medians] + ["MILP EMS"]
    solver_values = [value for _name, value in curves.wls_medians] + [
        curves.ems_median_milp_ms
    ]
    fig5.add_trace(
        go.Bar(
            x=solver_labels,
            y=solver_values,
            name="Solver median (ms)",
            marker_color="#0d9488",
        ),
        row=1,
        col=1,
    )
    r = report.offline_resilience
    fig5.add_trace(
        go.Bar(
            x=[
                "Baseline dropped",
                "GRIDMIND buffered",
                "GRIDMIND synced",
                "GRIDMIND dropped",
                "GRIDMIND duplicates",
            ],
            y=[
                r.baseline_alerts_dropped_offline,
                r.gridmind_alerts_buffered_offline,
                r.gridmind_alerts_synced_on_reconnect,
                r.gridmind_alerts_dropped,
                r.gridmind_duplicate_deliveries,
            ],
            name="Alerts during WAN outage",
            marker_color=["#dc2626", "#f59e0b", "#16a34a", "#64748b", "#64748b"],
        ),
        row=2,
        col=1,
    )
    fig5.update_layout(
        title="Edge AI Latency & Offline Resilience Benchmark",
        template="plotly_white",
        barmode="group",
        legend={"orientation": "h", "y": -0.15},
    )
    fig5.write_html(
        str(figures_dir / "fig5_edge_latency_resilience.html"),
        include_plotlyjs="cdn",
    )


# --------------------------------------------------------------------------- #
# Public evaluator & CLI
# --------------------------------------------------------------------------- #
@contextmanager
def _single_thread_pools() -> Iterator[None]:
    """Run latency benchmarks with one CPU worker pool (edge-gateway profile)."""
    import contextlib

    with contextlib.ExitStack() as stack:
        try:
            module = importlib.import_module("threadpoolctl")
            factory: Any = module.threadpool_limits
            manager: Any = factory(limits=1)
            stack.enter_context(manager)
        except Exception:
            pass
        yield


def run_benchmark_suite(
    config: BenchmarkConfig,
    *,
    output_dir: Path | None = None,
    generate_figures: bool = True,
) -> BenchmarkSuiteReport:
    """Execute all Baseline vs. GRIDMIND benchmarks against the live stack."""
    with _single_thread_pools():
        return _run_benchmark_suite_live(
            config, output_dir=output_dir, generate_figures=generate_figures
        )


def _run_benchmark_suite_live(
    config: BenchmarkConfig,
    *,
    output_dir: Path | None = None,
    generate_figures: bool = True,
) -> BenchmarkSuiteReport:
    controller = ConventionalBaselineController(config)
    se_results = _evaluate_state_estimation(config, controller)
    scenario_a_result, baseline_a_obs, gridmind_a_obs = _evaluate_scenario_a(
        config, controller
    )
    outage_replay = _run_pipeline_replay(
        _resolve_path(config.scenario_a.config_path),
        "ieee13",
        disconnect_step=config.scenario_a.wan_disconnect_step,
        reconnect_step=config.scenario_a.wan_reconnect_step,
    )
    scenario_b_replay = _run_pipeline_replay(
        _resolve_path(config.scenario_b.config_path), "ieee123"
    )
    scenario_b_result = _evaluate_scenario_b(scenario_b_replay)
    scenario_c_result, _gridmind_c_obs, ntl_audit = _evaluate_scenario_c(
        config, controller
    )
    scenario_c_replay = _run_pipeline_replay(
        _resolve_path(config.scenario_c.config_path), "ieee123"
    )
    unified_result = _evaluate_unified_platform(
        outage_replay, scenario_b_replay, scenario_c_replay
    )
    c_false_positives = _count_flisr_false_positives(
        _resolve_path(config.scenario_c.config_path), IEEE123_FEEDER_REL
    )
    a_false_positives = sum(
        1 for item in outage_replay.steps if item.flisr_plan.fault_detected
    )
    scenario_b_with_cross = scenario_b_result.model_copy(
        update={
            "false_positives_scenario_a_c": int(
                a_false_positives + c_false_positives
            )
        }
    )
    offline_result = _evaluate_offline_resilience(
        config, controller, outage_replay, scenario_b_replay
    )
    se_tuple = tuple(se_results)
    summary_rows = _summary_rows(
        se_tuple,
        scenario_a_result,
        scenario_b_with_cross,
        scenario_c_result,
        offline_result,
        unified_result,
    )
    report = BenchmarkSuiteReport(
        generated_at_utc=utc_now(),
        git_commit_sha=_git_commit_sha(),
        python_version=platform.python_version(),
        seed=config.seed,
        proprietary_sdk_used=False,
        state_estimation=se_tuple,
        scenario_a=scenario_a_result,
        scenario_b=scenario_b_with_cross,
        scenario_c=scenario_c_result,
        offline_resilience=offline_result,
        unified_platform=unified_result,
        summary_table_rows=summary_rows,
    )
    curves = _BenchmarkCurves(
        scenario_a_steps=tuple(obs.step for obs in baseline_a_obs),
        baseline_substation_kw=tuple(obs.substation_kw for obs in baseline_a_obs),
        gridmind_substation_kw=tuple(obs.substation_kw for obs in gridmind_a_obs),
        baseline_hotspot_c=tuple(
            _substation_hotspot(obs.frame) for obs in baseline_a_obs
        ),
        gridmind_hotspot_c=tuple(
            _substation_hotspot(obs.frame) for obs in gridmind_a_obs
        ),
        scenario_a_warning_step=scenario_a_result.gridmind_first_warning_step,
        scenario_a_alarm_step=scenario_a_result.baseline_first_alarm_step,
        ntl_audit=ntl_audit,
        plugin_latencies=(
            (
                "transformer_risk",
                scenario_a_result.onnx_p50_latency_ms,
                scenario_a_result.onnx_p95_latency_ms,
            ),
            (
                "pv_load_forecast",
                scenario_c_result.forecaster_p50_ms,
                scenario_c_result.forecaster_p95_ms,
            ),
            (
                "ntl_ranker",
                scenario_c_result.ntl_onnx_p50_ms,
                scenario_c_result.ntl_onnx_p50_ms,
            ),
        ),
        wls_medians=tuple(
            (
                "WLS IEEE 13" if item.feeder_id == "ieee13" else "WLS IEEE 123",
                item.gridmind_median_solve_ms,
            )
            for item in se_results
        ),
        ems_median_milp_ms=scenario_c_result.ems_median_milp_ms,
    )
    if output_dir is not None:
        out_dir = _resolve_path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "benchmark_results.json").write_text(
            json.dumps(json.loads(report.model_dump_json()), indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "benchmark_summary.md").write_text(
            _write_markdown(report), encoding="utf-8"
        )
        if generate_figures:
            _write_figures(report, curves, out_dir / "figures")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GRIDMIND Baseline vs GRIDMIND benchmark")
    parser.add_argument("--config", default=str(ROOT / "configs" / "benchmarks.yaml"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--no-figures", action="store_true")
    args = parser.parse_args(argv)
    config = load_benchmark_config(str(args.config))
    output_dir = (
        _resolve_path(str(args.output_dir))
        if args.output_dir is not None
        else _resolve_path(config.output_dir)
    )
    report = run_benchmark_suite(
        config, output_dir=output_dir, generate_figures=not bool(args.no_figures)
    )
    print(
        f"Benchmark complete: {output_dir}/benchmark_results.json "
        f"({len(report.summary_table_rows)} comparison rows, "
        f"proprietary_sdk_used={report.proprietary_sdk_used})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
