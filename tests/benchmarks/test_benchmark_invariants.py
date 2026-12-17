"""Part D Stage 1 - live beats-baseline invariant regression suite."""

from pathlib import Path

import pytest

from gridmind.benchmarks.baseline_controller import (
    BenchmarkConfig,
    BenchmarkSuiteReport,
    load_benchmark_config,
)
from gridmind.benchmarks.evaluate import run_benchmark_suite

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "configs" / "benchmarks.yaml"
COMMITTED_REPORTS_DIR = ROOT / "reports"
EXPECTED_ARTIFACTS = (
    "benchmark_results.json",
    "benchmark_summary.md",
    "figures/fig1_state_estimation_rmse.html",
    "figures/fig2_scenario_a_thermal_coupling.html",
    "figures/fig3_scenario_b_flisr_restoration.html",
    "figures/fig4_scenario_c_ems_ntl.html",
    "figures/fig5_edge_latency_resilience.html",
)


@pytest.fixture(scope="module")
def benchmark_config() -> BenchmarkConfig:
    return load_benchmark_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def benchmark_run(
    tmp_path_factory: pytest.TempPathFactory,
    benchmark_config: BenchmarkConfig,
) -> tuple[BenchmarkSuiteReport, Path]:
    output_dir = tmp_path_factory.mktemp("benchmark_artifacts")
    report = run_benchmark_suite(
        benchmark_config, output_dir=output_dir, generate_figures=True
    )
    return report, output_dir


def test_state_estimation_beats_baseline(benchmark_run: tuple[BenchmarkSuiteReport, Path]) -> None:
    report, _output = benchmark_run
    assert len(report.state_estimation) == 2
    assert {item.feeder_id for item in report.state_estimation} == {"ieee13", "ieee123"}
    for item in report.state_estimation:
        assert item.gridmind_rmse_pu < 0.01
        assert item.gridmind_rmse_pu < item.baseline_rmse_pu
        assert item.gridmind_bias_detected is True
        assert item.baseline_bias_detected is False
        assert item.gridmind_median_solve_ms < 25.0
        assert item.rmse_improvement_pct > 0.0
        assert item.gridmind_post_rejection_rmse_pu < 0.02


def test_scenario_a_thermal_intelligence_and_coupling(
    benchmark_run: tuple[BenchmarkSuiteReport, Path],
) -> None:
    report, _output = benchmark_run
    scenario_a = report.scenario_a
    assert scenario_a.feeder_id == "ieee13"
    assert scenario_a.steps == 96
    assert scenario_a.early_warning_lead_minutes >= 45
    assert scenario_a.early_warning_lead_steps == 4
    assert scenario_a.gridmind_first_warning_step is not None
    assert scenario_a.baseline_first_alarm_step is not None
    assert scenario_a.zero_headroom_steps > 0
    assert scenario_a.gridmind_peak_import_kw < scenario_a.baseline_peak_import_kw
    assert (
        scenario_a.gridmind_peak_transformer_kva
        < scenario_a.baseline_peak_transformer_kva
    )
    assert scenario_a.peak_import_reduction_pct > 0.0
    assert scenario_a.onnx_p95_latency_ms < 5.0
    assert scenario_a.gridmind_flexible_load_shed_kwh > 0.0
    assert scenario_a.gridmind_bess_discharge_kwh > 0.0


def test_scenario_b_flisr_beats_manual_baseline(
    benchmark_run: tuple[BenchmarkSuiteReport, Path],
) -> None:
    report, _output = benchmark_run
    scenario_b = report.scenario_b
    assert scenario_b.feeder_id == "ieee123"
    assert scenario_b.steps == 24
    assert scenario_b.fault_events_evaluated == 2
    assert scenario_b.zone02_gridmind_restored_kw > scenario_b.zone02_baseline_restored_kw
    assert scenario_b.zone02_gridmind_restored_kw >= 1000.0
    assert scenario_b.zone04_gridmind_restored_kw > scenario_b.zone04_baseline_restored_kw
    assert scenario_b.zone04_gridmind_restored_kw >= 250.0
    assert scenario_b.total_restored_kw > 0.0
    assert scenario_b.radiality_pass_rate_pct == 100.0
    assert scenario_b.powerflow_pass_rate_pct == 100.0
    assert scenario_b.false_positives_healthy_steps == 0
    assert scenario_b.false_positives_scenario_a_c == 0
    assert scenario_b.all_plans_require_operator_approval is True
    assert scenario_b.median_planning_ms >= 0.0


def test_scenario_c_ems_and_ntl_beats_baseline(
    benchmark_run: tuple[BenchmarkSuiteReport, Path],
) -> None:
    report, _output = benchmark_run
    scenario_c = report.scenario_c
    assert scenario_c.gridmind_peak_import_kw < scenario_c.baseline_peak_import_kw
    assert (
        scenario_c.gridmind_peak_transformer_kva
        < scenario_c.baseline_peak_transformer_kva
    )
    assert scenario_c.peak_import_reduction_pct > 0.0
    assert scenario_c.peak_transformer_reduction_pct > 0.0
    assert scenario_c.gridmind_soc_violations == 0
    assert scenario_c.gridmind_inverter_violations == 0
    assert scenario_c.ems_median_milp_ms < 25.0
    assert scenario_c.forecaster_p50_ms >= 0.0
    assert scenario_c.forecaster_p95_ms >= scenario_c.forecaster_p50_ms
    assert scenario_c.gridmind_pv_curtailment_kwh >= 0.0
    assert scenario_c.baseline_theft_accounts_identified == 0
    assert scenario_c.gridmind_theft_accounts_identified == 3
    assert set(scenario_c.gridmind_identified_ids) >= {"s47", "s48", "s49b"}
    assert scenario_c.drift_account_separated_as_drift is True
    assert scenario_c.clean_control_false_theft_flags == 0
    assert scenario_c.all_records_auto_disconnect_false is True
    assert scenario_c.unexplained_residual_kwh > 2000.0
    assert scenario_c.ntl_ratio_pct > 3.0
    assert scenario_c.ntl_onnx_p50_ms >= 0.0


def test_offline_resilience_and_artifacts(
    benchmark_run: tuple[BenchmarkSuiteReport, Path],
) -> None:
    report, output_dir = benchmark_run
    resilience = report.offline_resilience
    assert resilience.disconnect_step == 40
    assert resilience.reconnect_step == 80
    assert resilience.offline_steps_count == 40
    assert resilience.gridmind_alerts_buffered_offline > 0
    assert (
        resilience.gridmind_alerts_synced_on_reconnect
        == resilience.gridmind_alerts_buffered_offline
    )
    assert resilience.gridmind_alerts_dropped == 0
    assert resilience.gridmind_duplicate_deliveries == 0
    assert (
        resilience.baseline_alerts_dropped_offline
        == resilience.gridmind_alerts_buffered_offline
    )
    assert resilience.baseline_alerts_recovered == 0
    assert resilience.pipeline_ieee13_median_ms >= 0.0
    assert resilience.pipeline_ieee123_median_ms >= 0.0
    assert resilience.onnx_plugins_loaded == 8
    assert resilience.grid_anomaly_detector_p50_ms >= 0.0
    assert resilience.grid_anomaly_detector_p95_ms >= resilience.grid_anomaly_detector_p50_ms
    assert resilience.onnx_total_errors == 0
    assert report.proprietary_sdk_used is False
    assert report.seed == 20260401
    assert report.python_version
    assert report.summary_table_rows

    for relative in EXPECTED_ARTIFACTS:
        artifact = output_dir / relative
        assert artifact.is_file(), f"missing benchmark artifact: {artifact}"
        assert artifact.stat().st_size > 0, f"empty benchmark artifact: {artifact}"
    results_path = output_dir / "benchmark_results.json"
    round_tripped = BenchmarkSuiteReport.model_validate_json(
        results_path.read_text(encoding="utf-8")
    )
    assert round_tripped.model_dump() == report.model_dump()
    summary_text = (output_dir / "benchmark_summary.md").read_text(encoding="utf-8")
    assert "proprietary_sdk_used: `False`" in summary_text
    assert "Scenario A" in summary_text
    assert "Scenario B" in summary_text
    assert "Scenario C" in summary_text

    committed_json = COMMITTED_REPORTS_DIR / "benchmark_results.json"
    assert committed_json.is_file()
    committed_report = BenchmarkSuiteReport.model_validate_json(
        committed_json.read_text(encoding="utf-8")
    )
    assert committed_report.proprietary_sdk_used is False
    for relative in EXPECTED_ARTIFACTS:
        committed = COMMITTED_REPORTS_DIR / relative
        assert committed.is_file(), f"missing committed report artifact: {committed}"
        assert committed.stat().st_size > 0


def test_benchmark_report_has_honest_provenance(
    benchmark_run: tuple[BenchmarkSuiteReport, Path],
    benchmark_config: BenchmarkConfig,
) -> None:
    report, _output = benchmark_run
    assert report.seed == benchmark_config.seed
    assert report.generated_at_utc.tzinfo is not None
    assert report.proprietary_sdk_used is False
    json_text = report.model_dump_json()
    assert '"proprietary_sdk_used":false' in json_text
    assert len(report.summary_table_rows) >= 6
