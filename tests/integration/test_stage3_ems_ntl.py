"""Part B Stage 3 integration: Module 4 -> Module 1 -> Module 3 (EMS) and Module 5 (NTL).

Each test replays a canonical scenario through the live OpenDSS runner with the
ONNX forecaster, Module 1 transformer risk and the HiGHS MILP EMS in closed
loop (BESS setpoints fed back through ``ScenarioRunner.dispatch_callback``),
then reconciles the energy balance and ranks accounts through the ONNX NTL
ranker.  No external daemons are required.
"""

from pathlib import Path

import pytest

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.energy_loss import (
    EnergyLossConfig,
    NtlCoordinator,
    load_energy_loss_config,
)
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
    DispatchPlanEvent,
    LossClassification,
    NtlAuditEvent,
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
)
from gridmind.simulation import OpenDSSEngine, load_c5791_config, load_feeder_config
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "configs" / "scenarios"
EMS_CONFIG: RenewableEmsConfig = load_renewable_ems_config(
    ROOT / "configs" / "renewable_ems.yaml"
)
LOSS_CONFIG: EnergyLossConfig = load_energy_loss_config(ROOT / "configs" / "energy_loss.yaml")
EST_CONFIG = load_state_estimation_config(ROOT / "configs" / "state_estimation.yaml")
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
INTEL_CONFIG = load_transformer_intel_config(ROOT / "configs" / "transformer_intel.yaml")
IEEE13_FEEDER = "configs/feeder_ieee13.yaml"
IEEE123_FEEDER = "configs/feeder_ieee123.yaml"


class _StepRecord:
    __slots__ = (
        "applied_bess_kw",
        "diagnostics",
        "estimate",
        "head_kva",
        "plan",
        "risks",
        "soc_pct",
        "step",
        "sub_kw",
        "vmax_pu",
    )

    def __init__(
        self,
        *,
        step: int,
        sub_kw: float,
        head_kva: float,
        vmax_pu: float,
        soc_pct: dict[str, float],
        applied_bess_kw: dict[str, float],
        plan: DispatchPlanEvent,
        risks: list[TransformerRiskEvent],
        estimate: StateEstimateResult,
        diagnostics: EmsStepDiagnostics | None,
    ) -> None:
        self.step = step
        self.sub_kw = sub_kw
        self.head_kva = head_kva
        self.vmax_pu = vmax_pu
        self.soc_pct = soc_pct
        self.applied_bess_kw = applied_bess_kw
        self.plan = plan
        self.risks = risks
        self.estimate = estimate
        self.diagnostics = diagnostics


class _PipelineRun:
    """Everything collected from one closed-loop scenario replay."""

    def __init__(
        self,
        host: OnnxPluginHost,
        records: list[_StepRecord],
        frames: list[TelemetryFrame],
    ) -> None:
        self.host = host
        self.records = records
        self.frames = frames


def _run_pipeline(
    scenario_file: str,
    feeder_rel: str,
    feeder_id: str,
    *,
    closed_loop: bool,
) -> _PipelineRun:
    scenario = load_scenario_config(SCENARIOS / scenario_file)
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id=feeder_id)

    chain: dict[str, DispatchPlanEvent | None] = {"plan": None}

    def dispatch(step: int, snapshot: object) -> dict[str, float]:
        del step, snapshot
        if not closed_loop or chain["plan"] is None:
            return {}
        plan = chain["plan"]
        return {name: values[0] for name, values in plan.bess_setpoints_kw.items()}

    runner = ScenarioRunner(
        scenario, project_root=ROOT, publisher=publisher, dispatch_callback=dispatch
    )
    host = OnnxPluginHost(require_checksum=True)
    estimator = ThreePhaseWLSEstimator(ThreePhaseNetworkModel(runner.engine), EST_CONFIG)
    monitor = TransformerIntelligenceMonitor(host, THERMAL_CONFIG, INTEL_CONFIG, project_root=ROOT)
    base_snapshot = runner.engine.solve(advance_step=False)
    ems = RenewableEmsCoordinator.from_base_snapshot(
        EMS_CONFIG, ROOT / feeder_rel, host, base_snapshot, project_root=ROOT
    )

    records: list[_StepRecord] = []
    frames: list[TelemetryFrame] = []

    def on_frame(frame: TelemetryFrame) -> None:
        snapshot = runner.last_snapshot
        assert snapshot is not None
        frames.append(frame)
        estimate = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
        risks = monitor.evaluate(frame, estimate)
        plan = ems.process(frame, estimate, risks)
        chain["plan"] = plan

        head = max(sorted(frame.transformers), key=lambda name: frame.transformers[name].load_kva)
        vmax = max(max(phases.values()) for phases in snapshot.bus_voltages_pu.values())
        records.append(
            _StepRecord(
                step=frame.sim_step,
                sub_kw=snapshot.substation_p_kw,
                head_kva=frame.transformers[head].load_kva,
                vmax_pu=vmax,
                soc_pct=dict(frame.bess_soc_pct),
                applied_bess_kw=dict(frame.bess_power_kw),
                plan=plan,
                risks=list(risks),
                estimate=estimate,
                diagnostics=ems.last_diagnostics,
            )
        )

    subscriber.subscribe(on_frame)
    runner.run()
    assert subscriber.dead_letter_count == 0
    return _PipelineRun(host=host, records=records, frames=frames)


# --------------------------------------------------------------------------- #
# Scenario C - full pipeline (M4 -> M1 -> M3 -> M5) on IEEE 123
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def scenario_c_runs() -> tuple[_PipelineRun, _PipelineRun, dict[str, float]]:
    baseline = _run_pipeline(
        "scenario_c_solar_ntl.yaml", IEEE123_FEEDER, "ieee123", closed_loop=False
    )
    ems = _run_pipeline("scenario_c_solar_ntl.yaml", IEEE123_FEEDER, "ieee123", closed_loop=True)
    engine = OpenDSSEngine.from_yaml(ROOT / IEEE123_FEEDER)
    engine.load()
    base_kw = {name: kw for name, (_bus, kw) in engine.get_load_kw_by_name().items()}
    return baseline, ems, base_kw


@pytest.fixture(scope="module")
def scenario_c_audit(
    scenario_c_runs: tuple[_PipelineRun, _PipelineRun, dict[str, float]],
) -> tuple[NtlCoordinator, list[NtlAuditEvent]]:
    _baseline, ems, base_kw = scenario_c_runs
    coordinator = NtlCoordinator(
        LOSS_CONFIG, ems.host, account_base_kw=base_kw, project_root=ROOT
    )
    events = [event for frame in ems.frames if (event := coordinator.ingest(frame)) is not None]
    return coordinator, events


def test_scenario_c_module3_runs_all_steps_within_bess_bounds(
    scenario_c_runs: tuple[_PipelineRun, _PipelineRun, dict[str, float]],
) -> None:
    _baseline, ems, _base_kw = scenario_c_runs
    records = ems.records
    feeder = load_feeder_config(ROOT / IEEE123_FEEDER)
    bess_limits = {unit.name: float(unit.max_kw) for unit in feeder.bess_units}

    assert len(records) == 96
    assert [record.step for record in records] == list(range(96))
    assert len(ems.frames) == 96
    for record in records:
        plan = record.plan
        assert plan.horizon_steps == EMS_CONFIG.horizon_steps
        assert DispatchPlanEvent.model_validate_json(plan.model_dump_json()) == plan
        assert record.estimate.converged is True
        assert record.diagnostics is not None
        assert record.diagnostics.thermal_asset_id == "reg1a"
        # every projected end-of-horizon SoC stays inside the MILP energy band
        for soc in record.diagnostics.projected_end_soc_pct.values():
            assert EMS_CONFIG.bess.soc_min_pct - 1e-6 <= soc
            assert soc <= EMS_CONFIG.bess.soc_max_pct + 1e-6
        for name, setpoint in record.diagnostics.bess_step0_setpoints_kw.items():
            assert abs(setpoint) <= bess_limits[name] + 1e-6

    for frame in ems.frames:
        for soc in frame.bess_soc_pct.values():
            assert EMS_CONFIG.bess.soc_min_pct - 1e-6 <= soc
            assert soc <= EMS_CONFIG.bess.soc_max_pct + 1e-6
        for name, power in frame.bess_power_kw.items():
            assert abs(power) <= bess_limits[name] + 1e-6
    assert min(min(f.bess_soc_pct.values()) for f in ems.frames) >= (
        EMS_CONFIG.bess.soc_min_pct - 1e-6
    )


def test_scenario_c_closed_loop_reduces_peak_loading_and_midday_voltage(
    scenario_c_runs: tuple[_PipelineRun, _PipelineRun, dict[str, float]],
) -> None:
    baseline, ems, _base_kw = scenario_c_runs

    base_peak_sub = max(record.sub_kw for record in baseline.records)
    ems_peak_sub = max(record.sub_kw for record in ems.records)
    base_peak_kva = max(record.head_kva for record in baseline.records)
    ems_peak_kva = max(record.head_kva for record in ems.records)
    base_midday_vmax = max(record.vmax_pu for record in baseline.records[40:57])
    ems_midday_vmax = max(record.vmax_pu for record in ems.records[40:57])

    assert ems_peak_sub < base_peak_sub
    assert ems_peak_kva < base_peak_kva
    assert ems_midday_vmax < base_midday_vmax
    # the EMS charges during the midday PV hours and discharges during the
    # evening peak (positive = discharging into the feeder)
    midday_charge = [sum(record.applied_bess_kw.values()) for record in ems.records[40:64]]
    evening_discharge = [sum(record.applied_bess_kw.values()) for record in ems.records[64:88]]
    assert sum(midday_charge) < -1000.0
    assert max(evening_discharge) > 100.0


def test_scenario_c_module5_flags_injected_ntl_and_separates_drift(
    scenario_c_audit: tuple[NtlCoordinator, list[NtlAuditEvent]],
) -> None:
    coordinator, events = scenario_c_audit
    assert len(events) == 1
    event: NtlAuditEvent = events[0]
    assert event.feeder_id == "ieee123"
    assert event.auto_disconnect is False
    assert NtlAuditEvent.model_validate_json(event.model_dump_json()) == event

    balance = coordinator.last_balance
    assert balance is not None
    assert balance.feeder_alert_triggered is True
    assert balance.ntl_ratio_pct > LOSS_CONFIG.energy_balance.ntl_alert_threshold_pct
    assert balance.unexplained_residual_kwh > 2000.0
    assert balance.technical_loss_source == "opendss_telemetry"

    theft_accounts = {
        record.meter_id
        for record in event.suspicious_accounts
        if record.classification is LossClassification.SUSPECTED_NTL
    }
    assert theft_accounts == {"s47", "s48", "s49b"}
    assert {record.meter_id for record in event.suspicious_accounts[:3]} == {
        "s47",
        "s48",
        "s49b",
    }
    by_id = {record.meter_id: record for record in event.suspicious_accounts}
    assert "s50c" in by_id
    assert by_id["s50c"].classification is LossClassification.METER_DRIFT
    assert by_id["s50c"].classification is not LossClassification.SUSPECTED_NTL
    assert len(event.suspicious_accounts) == 4
    scores = [record.anomaly_score for record in event.suspicious_accounts]
    assert scores == sorted(scores, reverse=True)
    for record in event.suspicious_accounts:
        assert 0.0 <= record.anomaly_score <= 1.0
        assert record.estimated_missing_kwh >= 0.0
        assert record.recommended_audit_action


def test_scenario_c_onnx_host_latency_metrics_for_new_plugins(
    scenario_c_runs: tuple[_PipelineRun, _PipelineRun, dict[str, float]],
    scenario_c_audit: tuple[NtlCoordinator, list[NtlAuditEvent]],
) -> None:
    _baseline, ems, _base_kw = scenario_c_runs
    del scenario_c_audit  # ensures the NTL ranker was loaded on this host
    metrics = ems.host.get_all_metrics()

    forecast = metrics["pv_load_forecast"]
    assert forecast.total_inferences == 96
    assert forecast.error_count == 0
    assert forecast.p50_latency_ms is not None
    assert forecast.p95_latency_ms is not None
    assert forecast.max_latency_ms is not None
    assert forecast.p95_latency_ms >= forecast.p50_latency_ms

    ranker = metrics["ntl_ranker"]
    assert ranker.total_inferences >= 1
    assert ranker.error_count == 0
    assert ranker.p50_latency_ms is not None
    assert ranker.p95_latency_ms is not None
    assert ranker.max_latency_ms is not None
    assert ranker.p50_latency_ms < 5.0


# --------------------------------------------------------------------------- #
# Scenario A - Module 1 thermal risk -> Module 3 EMS coupling (IEEE 13)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def scenario_a_runs() -> tuple[_PipelineRun, _PipelineRun]:
    baseline = _run_pipeline(
        "scenario_a_overload.yaml", IEEE13_FEEDER, "ieee13", closed_loop=False
    )
    ems = _run_pipeline("scenario_a_overload.yaml", IEEE13_FEEDER, "ieee13", closed_loop=True)
    return baseline, ems


def test_scenario_a_m1_zero_headroom_couples_into_bess_discharge_and_shed(
    scenario_a_runs: tuple[_PipelineRun, _PipelineRun],
) -> None:
    _baseline, ems = scenario_a_runs
    records = ems.records
    assert len(records) == 96
    assert all(
        DispatchPlanEvent.model_validate_json(record.plan.model_dump_json()) == record.plan
        for record in records
    )

    # Module 1 drops the substation headroom to zero from step 53 through 75
    zero_headroom_steps: list[int] = []
    for record in records:
        sub_risk = next((risk for risk in record.risks if risk.asset_id == "sub"), None)
        assert sub_risk is not None
        if sub_risk.recommended_headroom_kva == 0.0:
            zero_headroom_steps.append(record.step)
    assert zero_headroom_steps == list(range(53, 76))

    sub_risk_52 = next(risk for risk in records[52].risks if risk.asset_id == "sub")
    assert sub_risk_52.risk_level is RiskLevel.ELEVATED
    assert sub_risk_52.recommended_headroom_kva > 0.0
    sub_risk_53 = next(risk for risk in records[53].risks if risk.asset_id == "sub")
    assert sub_risk_53.risk_level is RiskLevel.HIGH
    assert sub_risk_53.recommended_headroom_kva == 0.0

    # the battery still holds charge when the overload arrives
    assert min(records[53].soc_pct.values()) >= 50.0
    feeder = load_feeder_config(ROOT / IEEE13_FEEDER)
    bess_limits = {unit.name: float(unit.max_kw) for unit in feeder.bess_units}

    shed_values: list[float] = []
    plan_setpoints: list[float] = []
    for step in zero_headroom_steps:
        record = records[step]
        plan = record.plan
        predicted_load0 = plan.predicted_load_kw[0]
        shed0 = plan.flexible_load_shed_kw[EMS_CONFIG.constraints.flexible_load_id][0]
        assert 0.0 < shed0 <= 0.15 * predicted_load0 + 1e-6
        shed_values.append(shed0)
        for name, values in plan.bess_setpoints_kw.items():
            assert abs(values[0]) <= bess_limits[name] + 1e-6
        plan_setpoints.append(sum(values[0] for values in plan.bess_setpoints_kw.values()))

    # bounded flexible load shedding is commanded on every zero-headroom step
    assert len(shed_values) == len(zero_headroom_steps)
    assert max(shed_values) > 300.0
    # BESS discharge is actively dispatched within the zero-headroom window
    assert sum(1 for value in plan_setpoints if value > 0.0) >= 10
    assert max(plan_setpoints) > 100.0
    applied_discharge = [
        sum(value for value in record.applied_bess_kw.values() if value > 0.0)
        for record in records[53:76]
    ]
    assert max(applied_discharge) > 100.0
    assert sum(applied_discharge) * 0.25 > 100.0


def test_scenario_a_closed_loop_reduces_peak_substation_loading(
    scenario_a_runs: tuple[_PipelineRun, _PipelineRun],
) -> None:
    baseline, ems = scenario_a_runs
    base_peak = max(record.sub_kw for record in baseline.records)
    ems_peak = max(record.sub_kw for record in ems.records)
    base_peak_kva = max(record.head_kva for record in baseline.records)
    ems_peak_kva = max(record.head_kva for record in ems.records)

    assert ems_peak < base_peak
    assert ems_peak_kva < base_peak_kva
    # load during the critical plateau is measurably lower than the baseline
    base_plateau = sum(record.sub_kw for record in baseline.records[56:76]) / 20.0
    ems_plateau = sum(record.sub_kw for record in ems.records[56:76]) / 20.0
    assert ems_plateau < base_plateau

    # the clean Scenario A run has no NTL signature
    host = OnnxPluginHost(require_checksum=True)
    coordinator = NtlCoordinator(LOSS_CONFIG, host, project_root=ROOT)
    event = coordinator.audit(ems.frames)
    balance = coordinator.last_balance
    assert balance is not None
    assert balance.ntl_ratio_pct < 2.0
    assert event.suspicious_accounts == []
    assert event.auto_disconnect is False


# --------------------------------------------------------------------------- #
# Clean IEEE 123 negative control (no NTL injection)
# --------------------------------------------------------------------------- #
def test_clean_ieee123_run_flags_no_suspected_theft() -> None:
    scenario = load_scenario_config(SCENARIOS / "scenario_c_solar_ntl.yaml")
    clean_scenario = scenario.model_copy(update={"sensor_overrides": {"ntl_bypass_meters": {}}})
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id="ieee123")
    runner = ScenarioRunner(clean_scenario, project_root=ROOT, publisher=publisher)
    frames: list[TelemetryFrame] = []
    subscriber.subscribe(frames.append)
    result = runner.run()
    assert result.total_steps == 96
    assert len(frames) == 96
    assert subscriber.dead_letter_count == 0

    engine = OpenDSSEngine.from_yaml(ROOT / IEEE123_FEEDER)
    engine.load()
    base_kw = {name: kw for name, (_bus, kw) in engine.get_load_kw_by_name().items()}
    host = OnnxPluginHost(require_checksum=True)
    coordinator = NtlCoordinator(LOSS_CONFIG, host, account_base_kw=base_kw, project_root=ROOT)
    events = [event for frame in frames if (event := coordinator.ingest(frame)) is not None]
    assert len(events) == 1
    event = events[0]
    balance = coordinator.last_balance
    assert balance is not None
    assert balance.feeder_alert_triggered is False
    assert balance.ntl_ratio_pct < 2.0
    assert event.auto_disconnect is False
    flagged_theft = [
        record
        for record in event.suspicious_accounts
        if record.classification is LossClassification.SUSPECTED_NTL
    ]
    assert flagged_theft == []
    assert event.suspicious_accounts == []
