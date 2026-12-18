"""Headless Qt 6 desktop workstation integration tests (v4.0.0).

Runs under ``QT_QPA_PLATFORM=offscreen`` and exercises the real native Qt 6
workstation: 9 screens, QGraphicsScene SLD vector symbols, playback and replay
scrubber, all 8 scenario injectors, FLISR / NTL / M3 / M4 interactive
workflows, native report exports, QThread bridge, launchers and the Windows
installer pipeline.
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import yaml
from PIL import Image
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication, QLabel

from gridmind.desktop.app import build_argument_parser, resolve_project_root
from gridmind.desktop.main_window import GridMindMainWindow
from gridmind.desktop.screens import (
    DigitalTwinScreen,
    EnergyLossScreen,
    FaultScreen,
    OverviewScreen,
    RenewableScreen,
    ReportsScreen,
    ScenarioLabScreen,
    StateEstimationScreen,
    TransformerScreen,
)
from gridmind.desktop.sld_view import (
    BreakerSwitchItem,
    BusNodeItem,
    DerUnitItem,
    FeederEdgeItem,
    LoadNodeItem,
    SingleLineDiagramView,
    SubstationItem,
    TransformerItem,
)
from gridmind.desktop.theme import (
    BG_CANVAS,
    BG_CARD,
    BG_MAIN,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    WARNING_RANGE_A,
    build_stylesheet,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import INJECTION_TYPES, ReportFormat

ROOT = Path(__file__).resolve().parents[2]
DESKTOP_SRC = ROOT / "src" / "gridmind" / "desktop"


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication([])


@contextmanager
def _open_window(
    tmp_path: Path,
    *,
    feeder: str = "ieee13",
    scenario: str = "scenario_a",
    name: str = "desktop.sqlite",
) -> Iterator[GridMindMainWindow]:
    window = GridMindMainWindow(
        project_root=ROOT,
        sync_mode=True,
        db_path=tmp_path / name,
    )
    try:
        if feeder != "ieee13" or scenario != "scenario_a":
            window.engine.reset_simulation(feeder, scenario)
        yield window
    finally:
        window.close()


def _all_label_texts(widget: GridMindMainWindow) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def _wait_until(
    app: QApplication,
    predicate: Callable[[], bool],
    *,
    timeout: float = 20.0,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


# --------------------------------------------------------------------------- #
# 1. 9-screen workstation shell
# --------------------------------------------------------------------------- #
def test_main_window_initializes_all_nine_screens(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        assert "GRIDMIND Desktop v4.0.0" in window.windowTitle()
        expected = [
            "Overview",
            "Digital Twin",
            "Transformer Analytics",
            "Fault Management",
            "Renewable Management",
            "Grid State Estimation",
            "Energy Intelligence",
            "Scenario Laboratory",
            "Reports",
        ]
        assert window.screen_order == expected
        assert list(window.screens) == expected
        assert window.nav_list.count() == 9
        assert [window.nav_list.item(i).text() for i in range(9)] == expected
        assert isinstance(window.overview_screen, OverviewScreen)
        assert isinstance(window.digital_twin_screen, DigitalTwinScreen)
        assert isinstance(window.transformer_screen, TransformerScreen)
        assert isinstance(window.fault_screen, FaultScreen)
        assert isinstance(window.renewable_screen, RenewableScreen)
        assert isinstance(window.state_estimation_screen, StateEstimationScreen)
        assert isinstance(window.energy_loss_screen, EnergyLossScreen)
        assert isinstance(window.scenario_lab_screen, ScenarioLabScreen)
        assert isinstance(window.reports_screen, ReportsScreen)
        assert window.nav_list.currentRow() == 1
        assert window.screen_stack.currentIndex() == 1
        for index, name in enumerate(expected):
            assert window.switch_to_screen(name) is True
            assert window.screen_stack.currentIndex() == index
            assert window.nav_list.currentRow() == index
        assert window.last_bundle is not None
        assert window.last_bundle.simulation.current_step >= 1
        assert window.last_bundle.plugin_count == 8
        texts = _all_label_texts(window)
        assert "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN" in texts
        assert window.status_pill.text() == "PAUSED"
        assert window.onnx_pill.text() == "8/8 ONNX"
        assert window.edge_pill.text() == "EDGE: ONLINE"
        assert not window.error_banner.isVisible()
        assert window.inspector_dock.objectName() == "AssetInspectorDock"
        assert window.events_dock.objectName() == "EventsDecisionsDock"
        assert window.timeline_dock.objectName() == "TimelineScrubberDock"
        for menu_action in (
            window.action_ieee13,
            window.action_ieee123,
            window.action_export_report,
            window.action_quit,
            window.action_start,
            window.action_pause,
            window.action_step1,
            window.action_step4,
            window.action_reset,
            window.action_reset_docks,
            window.gateway_action,
            window.action_open_handbook,
            window.action_about,
        ):
            assert menu_action is not None


# --------------------------------------------------------------------------- #
# 2. CAD-grade SLD vector symbols, zoom, labels and inspector
# --------------------------------------------------------------------------- #
def test_single_line_diagram_vector_symbols_and_inspector(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_to_screen("Digital Twin")
        view = window.digital_twin_screen.sld_view
        assert isinstance(view, SingleLineDiagramView)
        assert view.node_count == 39
        assert view.edge_count == 22
        assert len(view.switch_items) >= 1
        assert view.legend_overlay.legend_labels
        assert view.options.voltage_coloring is True
        assert view.options.show_labels is True
        assert view.legend_overlay.isHidden() is False
        # Vector symbol classes present in the QGraphicsScene.
        scene_items = view.scene().items()
        assert any(isinstance(item, SubstationItem) for item in scene_items)
        assert any(isinstance(item, TransformerItem) for item in scene_items)
        assert any(isinstance(item, DerUnitItem) for item in scene_items)
        assert any(isinstance(item, BusNodeItem) for item in scene_items)
        assert any(isinstance(item, LoadNodeItem) for item in scene_items)
        assert any(isinstance(item, FeederEdgeItem) for item in scene_items)
        assert any(isinstance(item, BreakerSwitchItem) for item in scene_items)
        # Zoom, fit and telemetry label de-clutter toggle.
        zoom_before = view.transform().m11()
        view.zoom_in()
        assert view.transform().m11() > zoom_before
        view.zoom_out()
        view.fit_to_view()
        assert view.options.show_labels is True
        assert view.toggle_telemetry_labels() is False
        assert view.options.show_labels is False
        assert view.toggle_telemetry_labels() is True
        assert view.options.show_labels is True
        # Overlay toggles update render options.
        window.digital_twin_screen.voltage_checkbox.setChecked(False)
        assert view.options.voltage_coloring is False
        window.digital_twin_screen.fault_checkbox.setChecked(False)
        assert view.options.fault_flisr_path is False
        window.digital_twin_screen.ntl_checkbox.setChecked(False)
        assert view.options.ntl_residual_zones is False
        window.digital_twin_screen.loading_checkbox.setChecked(False)
        assert view.options.loading_labels is False
        # Clicking / selecting a node emits and updates the Asset Inspector dock.
        selected: list[dict[str, object]] = []
        view.asset_selected.connect(
            lambda payload: selected.append(dict(payload))
        )
        assert view.select_asset("bus:671") is True
        assert selected and selected[-1]["asset_id"] == "bus:671"
        assert "bus:671" in window.inspector_title.text()
        assert window.inspector_table.rowCount() >= 10
        inspector_text = "\n".join(
            str(window.inspector_table.item(row, 1).text())
            for row in range(window.inspector_table.rowCount())
            if window.inspector_table.item(row, 1) is not None
        )
        assert "bus_id" in inspector_text or "671" in inspector_text
        # Switch to IEEE 123: 237 nodes / 146 edges.
        window.switch_feeder("ieee123")
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        assert view.node_count == 237
        assert view.edge_count == 146
        assert len(view.switch_items) >= 1
        assert view.node_items["bus:60"].boundingRect().width() > 0


# --------------------------------------------------------------------------- #
# 3. Playback controls, KPIs, alarm ticker and timeline scrubber
# --------------------------------------------------------------------------- #
def test_playback_controls_kpis_alarm_ticker_and_scrubber(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        assert window.last_bundle is not None
        assert window.last_bundle.simulation.status == "PAUSED"
        assert window.last_bundle.simulation.current_step == 1
        assert len(window.last_bundle.history) == 1
        assert window.timeline_scrubber.step_slider.isEnabled() is True
        assert window.timeline_scrubber.step_slider.maximum() == 0
        window.step1_button.click()
        assert window.last_bundle.simulation.current_step == 2
        assert window.last_bundle.simulation.status == "PAUSED"
        assert len(window.last_bundle.history) == 2
        assert window.timeline_scrubber.step_slider.isEnabled() is True
        timeline_text = window.timeline_scrubber.step_label.text()
        assert "LIVE · Step" in timeline_text
        assert "Health " in timeline_text
        window.step4_button.click()
        assert window.last_bundle.simulation.current_step == 6
        assert len(window.last_bundle.history) == 6
        assert window.timeline_scrubber.step_slider.maximum() == 5
        assert window.status_pill.text() == "PAUSED"
        # Overview KPI values updated from live simulated telemetry.
        health_text = window.overview_screen.kpi_cards["health"].value_label.text()
        assert 0.0 <= float(health_text) <= 100.0
        assert window.alarm_ticker.count_label.text().endswith("active alarms")
        window.start_button.click()
        assert window.status_pill.text() == "RUNNING"
        window.pause_button.click()
        assert window.status_pill.text() == "PAUSED"
        assert window.last_bundle.simulation.status == "PAUSED"
        window.speed_combo.setCurrentIndex(window.speed_combo.findData(5.0))
        assert window.last_bundle.simulation.speed_multiplier == 5.0
        # Replay scrubber: view-only replay to step 2 updates KPI + label.
        window.timeline_scrubber.step_slider.setValue(2)
        assert window.last_bundle.replay_index == 2
        assert window.last_bundle.replay_entry is not None
        assert window.last_bundle.replay_entry.sim_step == 2
        replay_label = window.timeline_scrubber.step_label.text()
        assert "REPLAY" in replay_label
        assert "Step 3/96" in replay_label
        expected_health = f"{window.last_bundle.replay_entry.platform_health_score:.2f}"
        assert (
            window.overview_screen.kpi_cards["health"].value_label.text()
            == expected_health
        )
        # Reset clears history, injections and returns to IDLE step 0.
        window.reset_button.click()
        assert window.last_bundle.simulation.status == "IDLE"
        assert window.last_bundle.simulation.current_step == 0
        assert window.last_bundle.history == ()
        assert window.last_bundle.simulation.active_injections == []
        assert window.timeline_scrubber.step_slider.isEnabled() is False
        assert window.alarm_ticker.count_label.text() == "0 active alarms"
        assert window.telemetry_label.text() == (
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN"
        )


# --------------------------------------------------------------------------- #
# 4. Scenario Laboratory: all 8 injectors + safety locks
# --------------------------------------------------------------------------- #
def test_scenario_lab_all_eight_injectors_and_safety_locks(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_to_screen("Scenario Laboratory")
        lab = window.scenario_lab_screen
        assert set(lab.injector_buttons) == set(INJECTION_TYPES)
        assert len(lab.injector_buttons) == 8
        for injection_type in INJECTION_TYPES:
            window.reset_button.click()
            assert lab.injector_severity[injection_type].value() == 1.0
            lab.injector_buttons[injection_type].click()
            response = lab.last_injection_response
            assert response is not None
            assert response.injection_type == injection_type
            assert response.applied is True
            assert response.responding_modules
            assert set(response.responding_modules) <= {"M1", "M2", "M3", "M4", "M5"}
            assert response.requires_operator_approval is True
            assert response.auto_disconnect is False
            assert response.telemetry_source == "REAL_TIME_SIMULATED_TELEMETRY"
            assert window.last_bundle is not None
            assert window.last_bundle.simulation.current_step == 1
            assert len(window.last_bundle.simulation.active_injections) == 1
            assert lab.active_table.rowCount() >= 1
            assert lab.before_after_table.rowCount() >= 5
            response_text = lab.response_label.text()
            assert "executed at step" in response_text
            assert "responding modules:" in response_text
            assert "requires_operator_approval=True" in response_text
            assert "auto_disconnect=False" in response_text
            assert not window.error_banner.isVisible()


# --------------------------------------------------------------------------- #
# 5. Fault Management: FLISR approve / reject / resolve + transcript
# --------------------------------------------------------------------------- #
def test_fault_management_flisr_lifecycle_and_transcript(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path, feeder="ieee123", scenario="scenario_b") as window:
        window.switch_to_screen("Fault Management")
        screen = window.fault_screen
        assert "OPERATOR APPROVAL REQUIRED" in screen.safety_banner.text()
        assert "requires_operator_approval=True" in screen.safety_banner.text()
        screen.fault_bus_combo.setCurrentText("60")
        screen.fault_type_combo.setCurrentText("SLG")
        assert screen.fault_resistance_spin.value() == pytest.approx(0.01)
        screen.inject_fault_button.click()
        assert window.last_bundle is not None
        assert len(screen._incidents) == 1
        assert screen.selected_incident_id is not None
        assert "AWAITING_APPROVAL" in screen.incident_status_label.text()
        assert screen.segment_table.rowCount() >= 1
        assert screen.tie_table.rowCount() >= 1
        tie_columns = [
            screen.tie_table.horizontalHeaderItem(col).text()
            for col in range(screen.tie_table.columnCount())
        ]
        assert "Tie Switch" in tie_columns and "Selected" in tie_columns
        assert screen.mini_sld.node_count == 237
        assert screen.mini_sld.edge_count == 146
        assert len(screen.mini_sld.fault_overlays) >= 1
        assert screen.approve_button.isEnabled() is True
        assert screen.reject_button.isEnabled() is True
        assert screen.resolve_button.isEnabled() is False
        screen.notes_edit.setText("desktop approval note")
        screen.approve_button.click()
        assert "APPROVED_SWITCHING_SIMULATED" in screen.incident_status_label.text()
        assert screen.resolve_button.isEnabled() is True
        transcript = screen.transcript_view.toPlainText()
        assert "APPROVED simulated FLISR switching" in transcript
        assert "requires_operator_approval=True" in transcript
        assert "auto_disconnect=False" in transcript
        screen.resolve_button.click()
        assert "RESOLVED" in screen.incident_status_label.text()
        assert "RESOLVED FLISR incident" in screen.transcript_view.toPlainText()
        assert not window.error_banner.isVisible()

        # Reject flow on a fresh incident (distinct fault signature).
        window.reset_button.click()
        screen.fault_bus_combo.setCurrentText("67")
        screen.fault_type_combo.setCurrentText("THREE_PHASE")
        screen.inject_fault_button.click()
        assert screen.reject_button.isEnabled() is True
        screen.reject_button.click()
        assert "REJECTED_MANUAL_HOLD" in screen.incident_status_label.text()
        assert "REJECTED_MANUAL_HOLD" in screen.transcript_view.toPlainText()
        assert screen.resolve_button.isEnabled() is True
        screen.resolve_button.click()
        assert "RESOLVED" in screen.incident_status_label.text()
        assert not window.error_banner.isVisible()


# --------------------------------------------------------------------------- #
# 6. Renewable Management: offline autonomy + comparison panel
# --------------------------------------------------------------------------- #
def test_renewable_management_offline_autonomy_and_comparison(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path, feeder="ieee123", scenario="scenario_c") as window:
        window.step1_button.click()
        window.step1_button.click()
        window.switch_to_screen("Renewable Management")
        screen = window.renewable_screen
        dispatch_plot = screen.dispatch_plot.getPlotItem()
        assert len(dispatch_plot.listDataItems()) >= 4
        soc_plot = screen.soc_plot.getPlotItem()
        assert len(soc_plot.listDataItems()) >= 1
        assert screen.comparison_table.rowCount() == 7
        metrics = [
            screen.comparison_table.item(row, 0).text()
            for row in range(screen.comparison_table.rowCount())
        ]
        assert "Peak import (kW)" in metrics
        assert "Peak transformer loading (kVA)" in metrics
        assert "ToU savings ($)" in metrics
        assert "Flexible load shifted (kWh)" in metrics
        assert "Cumulative BESS EFC" in metrics
        assert "Renewable curtailment (kWh)" in metrics
        curtailment_row = metrics.index("Renewable curtailment (kWh)")
        assert screen.comparison_table.item(curtailment_row, 2).text() == "0.00"
        assert window.last_bundle is not None
        assert window.last_bundle.microgrid_status.cloud_connected is True
        screen.set_cloud_connected(False)
        screen.reserve_slider.setValue(35)
        screen.apply_mode_button.click()
        assert window.last_bundle.microgrid_status.cloud_connected is False
        assert window.last_bundle.microgrid_status.offline_autonomy_active is True
        assert (
            window.last_bundle.microgrid_status.operating_condition
            == "AUTONOMOUS_OFFLINE_MODE"
        )
        assert (
            window.last_bundle.microgrid_status.bess_soc_min_effective_pct
            == pytest.approx(35.0)
        )
        banner = screen.offline_banner.text()
        assert "LOCAL_EDGE_AUTONOMOUS" in banner
        assert "35%" in banner
        assert window.edge_pill.text() == "EDGE: OFFLINE"
        assert not window.error_banner.isVisible()


# --------------------------------------------------------------------------- #
# 7. Grid State Estimation: profile, heatmap and read-only audits
# --------------------------------------------------------------------------- #
def test_state_estimation_profile_heatmap_and_audits(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.step1_button.click()
        window.step1_button.click()
        window.switch_to_screen("Grid State Estimation")
        screen = window.state_estimation_screen
        assert screen.observability_table.rowCount() > 0
        assert screen._heatmap_shape[0] == 3
        assert screen._heatmap_shape[1] > 0
        assert screen.heatmap_image.image is not None
        assert tuple(screen.heatmap_image.image.shape) == screen._heatmap_shape
        assert len(screen.voltage_plot.getPlotItem().listDataItems()) >= 3
        assert screen.color_bar is not None
        assert "WLS converged=True" in screen.summary_label.text()
        screen.sensor_bias_audit_button.click()
        response = screen.last_audit_response
        assert response is not None
        assert response.audit_mode == "INJECT_SENSOR_BIAS"
        assert response.anomaly_mode == "SENSOR_BAD_DATA_OR_BIAS"
        assert response.max_lnr > 3.0
        assert "INJECT_SENSOR_BIAS" in screen.audit_result_label.text()
        assert "SENSOR_BAD_DATA_OR_BIAS" in screen.audit_result_label.text()
        assert response.proprietary_sdk_used is False
        screen.switch_mismatch_audit_button.click()
        response = screen.last_audit_response
        assert response is not None
        assert response.audit_mode == "INJECT_SWITCH_MISMATCH"
        assert response.anomaly_mode == "TOPOLOGY_MISMATCH"
        assert response.topology_consistent is False
        assert "TOPOLOGY_MISMATCH" in screen.audit_result_label.text()
        screen.live_audit_button.click()
        response = screen.last_audit_response
        assert response is not None
        assert response.audit_mode == "LIVE_CHECK"
        assert response.anomaly_mode == "NORMAL_STATE"
        assert response.topology_consistent is True
        assert not window.error_banner.isVisible()


# --------------------------------------------------------------------------- #
# 8. Energy Intelligence: waterfall, zone table, lock banner, case lifecycle
# --------------------------------------------------------------------------- #
def test_energy_intelligence_waterfall_lock_and_case_lifecycle(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_to_screen("Scenario Laboratory")
        window.scenario_lab_screen.inject("ENERGY_THEFT_DISCREPANCY")
        window.switch_to_screen("Energy Intelligence")
        screen = window.energy_loss_screen
        assert "AUTO-DISCONNECT: DISABLED (AUDIT ONLY)" in screen.lock_banner.text()
        assert window.last_bundle is not None
        assert window.last_bundle.accounting.auto_disconnect is False
        assert window.last_bundle.accounting.proprietary_sdk_used is False
        assert float(screen.atc_card.value_label.text()) >= 0.0
        assert float(screen.ntl_card.value_label.text()) > 0.0
        waterfall_items = screen.waterfall_plot.getPlotItem().items
        assert any(
            type(item).__name__ == "BarGraphItem" for item in waterfall_items
        )
        assert screen.zone_table.rowCount() >= 1
        assert screen.zone_table.item(0, 0).text() not in ("", "—")
        screen._on_zone_clicked(0, 0)
        assert "Zone " in screen.zone_detail_label.text()
        assert screen.case_table.rowCount() >= 1
        assert screen.selected_case_id is not None
        assert screen.dispatch_button.isEnabled() is True
        screen.dispatch_button.click()
        cases = list(window.last_bundle.ntl_cases.cases)
        selected_case = next(
            case for case in cases if case.case_id == screen.selected_case_id
        )
        assert selected_case.status.value == "DISPATCHED_TO_FIELD"
        assert selected_case.auto_disconnect is False
        assert "DISPATCHED FIELD CREW" in screen.transcript_view.toPlainText()
        assert "AUDIT ONLY — NO REMOTE DISCONNECTION" in screen.transcript_view.toPlainText()
        screen.close_outcome_combo.setCurrentText("CONFIRMED_THEFT")
        screen.close_button.click()
        cases = list(window.last_bundle.ntl_cases.cases)
        selected_case = next(
            case for case in cases if case.case_id == screen.selected_case_id
        )
        assert selected_case.status.value == "CONFIRMED_THEFT"
        assert selected_case.auto_disconnect is False
        assert "closed NTL inspection case" in screen.transcript_view.toPlainText()
        assert not window.error_banner.isVisible()


# --------------------------------------------------------------------------- #
# 9. Reports: native CSV / JSON / PDF 1.4 / PNG exports to tmp_path
# --------------------------------------------------------------------------- #
def test_reports_export_csv_json_pdf_png(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.step1_button.click()
        window.step1_button.click()
        window.switch_to_screen("Reports")
        screen = window.reports_screen
        assert screen.scope_combo.count() == 6
        assert set(screen.export_buttons) == {"csv", "json", "pdf", "png"}
        preview = screen.preview_text.toPlainText()
        assert "REAL_TIME_SIMULATED_TELEMETRY" in preview
        assert "proprietary_sdk_used: False" in preview
        assert "auto_disconnect: False" in preview
        out_dir = tmp_path / "reports"
        exports: tuple[tuple[ReportFormat, Path], ...] = (
            ("csv", out_dir / "unified.csv"),
            ("json", out_dir / "unified.json"),
            ("pdf", out_dir / "unified.pdf"),
            ("png", out_dir / "unified.png"),
        )
        dests = {fmt: dest for fmt, dest in exports}
        for fmt, dest in exports:
            screen.export_to_path("unified", fmt, dest)
            assert dest.is_file()
            assert dest.stat().st_size > 1000
            assert screen.last_exported is not None
            assert screen.last_exported.fmt == fmt
            assert screen.last_exported.dest_path == str(dest)
        rows = list(
            csv.DictReader(
                io.StringIO(dests["csv"].read_text(encoding="utf-8"))
            )
        )
        assert rows and rows[0]["scope"] == "unified"
        assert "metric" in rows[0] and "unit" in rows[0]
        payload = json.loads(dests["json"].read_text(encoding="utf-8"))
        assert payload["scope"] == "unified"
        assert payload["gridmind_version"] == "3.0.0"
        assert payload["telemetry_source"] == "REAL_TIME_SIMULATED_TELEMETRY"
        assert payload["proprietary_sdk_used"] is False
        assert payload["auto_disconnect"] is False
        pdf_bytes = dests["pdf"].read_bytes()
        assert pdf_bytes.startswith(b"%PDF-1.4")
        assert pdf_bytes.strip().endswith(b"%%EOF")
        assert b"xref" in pdf_bytes and b"startxref" in pdf_bytes
        png_bytes = dests["png"].read_bytes()
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(png_bytes)) as image:
            image.load()
            assert image.size == (1200, 700)
        log = screen.status_log.toPlainText()
        for fmt in ("CSV", "JSON", "PDF", "PNG"):
            assert f"{fmt} | scope=unified" in log
        assert "Exported gridmind_unified.png" in screen.export_status_label.text()
        # Selecting another scope refreshes the inline preview.
        screen.scope_combo.setCurrentIndex(
            screen.scope_combo.findData("m5_ntl_accounting")
        )
        assert "AT&C loss" in screen.preview_text.toPlainText()
        m5_dest = out_dir / "m5.json"
        screen.export_to_path("m5_ntl_accounting", "json", m5_dest)
        m5_payload = json.loads(m5_dest.read_text(encoding="utf-8"))
        assert m5_payload["scope"] == "m5_ntl_accounting"
        assert m5_payload["proprietary_sdk_used"] is False


# --------------------------------------------------------------------------- #
# 10. Launchers, Windows installer pipeline and workflow syntax
# --------------------------------------------------------------------------- #
def test_desktop_launchers_and_windows_installer_pipeline() -> None:
    files = (
        ROOT / "launcher" / "start_desktop.sh",
        ROOT / "launcher" / "start_desktop.bat",
        ROOT / "packaging" / "windows" / "build_windows.ps1",
        ROOT / "packaging" / "windows" / "gridmind.iss",
        ROOT / ".github" / "workflows" / "build-windows-installer.yml",
    )
    for path in files:
        assert path.is_file(), f"missing artifact: {path}"
        assert path.stat().st_size > 0
    bash_check = subprocess.run(
        ["bash", "-n", "launcher/start_desktop.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert bash_check.returncode == 0, bash_check.stderr
    dry_run = subprocess.run(
        ["bash", "launcher/start_desktop.sh", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert dry_run.returncode == 0, dry_run.stderr
    assert "native Qt 6" in dry_run.stdout
    assert "gridmind.desktop" in dry_run.stdout
    assert "No browser" in dry_run.stdout
    bat = (ROOT / "launcher" / "start_desktop.bat").read_text(encoding="utf-8")
    assert ".venv\\Scripts\\python.exe" in bat
    assert "-m gridmind.desktop" in bat
    iss = (ROOT / "packaging" / "windows" / "gridmind.iss").read_text(
        encoding="utf-8"
    )
    assert "DefaultDirName={autopf}\\GRIDMIND" in iss
    assert "GRIDMIND_Setup" in iss
    assert "LicenseFile=..\\..\\LICENSE" in iss
    assert "{autodesktop}" in iss and "{group}" in iss
    assert "Uninstall" in iss
    ps1 = (ROOT / "packaging" / "windows" / "build_windows.ps1").read_text(
        encoding="utf-8"
    )
    for token in (
        "PyInstaller",
        "ISCC.exe",
        "data\\feeders",
        "data\\models",
        "docs\\handbook",
        "LICENSE",
        "QT_QPA_PLATFORM",
        "GRIDMIND_Setup.exe",
    ):
        assert token in ps1
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "build-windows-installer.yml").read_text(
            encoding="utf-8"
        )
    )
    assert "jobs" in workflow and "build-windows-installer" in workflow["jobs"]
    trigger = workflow.get("on", workflow.get(True))
    assert "workflow_dispatch" in trigger
    assert "v*" in trigger["push"]["tags"]
    job = workflow["jobs"]["build-windows-installer"]
    assert job["runs-on"] == "windows-latest"
    steps_text = json.dumps(job["steps"])
    assert "setup-python" in steps_text
    assert "3.12" in steps_text
    assert "QT_QPA_PLATFORM" in steps_text
    assert "build_windows.ps1" in steps_text
    assert "GRIDMIND_Setup.exe" in steps_text
    assert "upload-artifact" in steps_text


# --------------------------------------------------------------------------- #
# 11. QThread background engine bridge (async mode) signal delivery
# --------------------------------------------------------------------------- #
def test_qthread_engine_bridge_async_signal_delivery(
    qapp: QApplication, tmp_path: Path
) -> None:
    bridge = SimulationEngineBridge(
        project_root=ROOT,
        db_path=tmp_path / "async_bridge.sqlite",
        sync_mode=False,
    )
    try:
        bundles: list[DesktopStateBundle] = []
        errors: list[str] = []
        threads: list[bool] = []

        def on_snapshot(bundle: object) -> None:
            if isinstance(bundle, DesktopStateBundle):
                bundles.append(bundle)
                threads.append(QThread.currentThread() is qapp.thread())

        bridge.snapshot_ready.connect(on_snapshot)
        bridge.error_occurred.connect(errors.append)
        bridge.initialize("ieee13", "scenario_a")
        assert _wait_until(qapp, lambda: len(bundles) >= 1)
        first = bundles[-1]
        assert first.simulation.status == "IDLE"
        assert len(first.topology.nodes) == 39
        assert len(first.topology.edges) == 22
        bridge.step_simulation(2)
        assert _wait_until(qapp, lambda: len(bundles) >= 2)
        second = bundles[-1]
        assert second.simulation.current_step == 2
        assert len(second.history) == 2
        assert all(threads)
        assert errors == []
    finally:
        bridge.shutdown()


# --------------------------------------------------------------------------- #
# 12. Events dock filtering, alarm ticker and edge inspection
# --------------------------------------------------------------------------- #
def test_events_dock_filter_alarm_ticker_and_edge_inspector(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.step1_button.click()
        assert window.events_table.rowCount() >= 1
        window.events_filter_combo.setCurrentText("DIRECTIVES")
        directive_rows = window.events_table.rowCount()
        assert directive_rows >= 1
        assert any(
            "DIRECTIVE" in str(window.events_table.item(row, 1).text())
            for row in range(directive_rows)
        )
        window.switch_to_screen("Scenario Laboratory")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        assert len(window.alarm_ticker.active_alarm_texts) >= 1
        assert window.alarm_ticker.count_label.text() != "0 active alarms"
        window.events_filter_combo.setCurrentText("ALERTS")
        assert window.events_table.rowCount() >= 1
        assert any(
            "ALERT" in str(window.events_table.item(row, 1).text())
            for row in range(window.events_table.rowCount())
        )
        window.events_filter_combo.setCurrentText("ALL")
        window.reset_button.click()
        assert window.last_bundle is not None
        assert window.last_bundle.history == ()
        assert window.alarm_ticker.count_label.text().endswith("active alarms")
        # Select a feeder edge and verify inspector shows edge fields.
        edge_id = window.last_bundle.topology.edges[0].edge_id
        window.switch_to_screen("Digital Twin")
        assert window.digital_twin_screen.sld_view.select_asset(edge_id) is True
        assert edge_id in window.inspector_title.text()
        edge_props = [
            window.inspector_table.item(row, 0).text()
            for row in range(window.inspector_table.rowCount())
        ]
        assert "Edge Type" in edge_props and "From Node" in edge_props


# --------------------------------------------------------------------------- #
# 13. Transformer Analytics screen (M1)
# --------------------------------------------------------------------------- #
def test_transformer_analytics_table_plot_and_recommendation(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_to_screen("Scenario Laboratory")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        window.step1_button.click()
        window.switch_to_screen("Transformer Analytics")
        screen = window.transformer_screen
        assert screen.fleet_table.rowCount() >= 1
        assert screen.fleet_table.item(0, 0).text() not in ("", "—")
        assert float(screen.worst_hotspot_card.value_label.text()) > 0.0
        plot_item = screen.hotspot_plot.getPlotItem()
        assert len(plot_item.listDataItems()) >= 1
        infinite_lines = [
            item for item in plot_item.items if type(item).__name__ == "InfiniteLine"
        ]
        assert len(infinite_lines) >= 2
        recommendation = screen.recommendation_label.text()
        assert "headroom" in recommendation.lower() or "C57.91" in recommendation
        # Cooling degradation mode surfaces in fleet table.
        window.reset_button.click()
        window.scenario_lab_screen.inject("TRANSFORMER_DEGRADATION")
        window.switch_to_screen("Transformer Analytics")
        table_text = "\n".join(
            str(screen.fleet_table.item(row, col).text())
            for row in range(screen.fleet_table.rowCount())
            for col in range(screen.fleet_table.columnCount())
        )
        assert "COOLING_DEGRADATION" in table_text


# --------------------------------------------------------------------------- #
# 14. Honest boundaries in UI/About and zero web/Streamlit imports
# --------------------------------------------------------------------------- #
def test_about_dialog_boundaries_and_native_qt_purity(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        about = window.about_text()
        for required in (
            "GRIDMIND Desktop v4.0.0",
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN",
            "requires_operator_approval=True",
            "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
            "auto_disconnect=False",
            "AUTO-DISCONNECT: DISABLED (AUDIT ONLY)",
            "GENERIC_OPEN_API_EMULATION",
            "proprietary_sdk_used=False",
            "no fabricated multi-year RUL claims",
            "OpenDSS",
            "ONNX Runtime",
            "HiGHS",
        ):
            assert required in about
        assert "requires_operator_approval=True" in window.fault_screen.safety_banner.text()
        assert "AUTO-DISCONNECT: DISABLED" in window.energy_loss_screen.lock_banner.text()
        assert "requires_operator_approval=True" in window.scenario_lab_screen.boundary_label.text()
        assert "auto_disconnect=False" in window.scenario_lab_screen.boundary_label.text()
        stylesheet = build_stylesheet()
        for color in (BG_MAIN, BG_CARD, BG_CANVAS):
            assert color in stylesheet
        assert (ENERGIZED_NORMAL, WARNING_RANGE_A, FAULT_CRITICAL) == (
            "#00E676",
            "#FFB300",
            "#FF3D57",
        )
        source_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted(DESKTOP_SRC.rglob("*.py"))
        )
        assert "QWebEngine" not in source_text
        assert "streamlit" not in source_text.lower()
        assert "pandapower" not in source_text.lower()
        assert "PyQt6" not in source_text
        assert ("type:" + " ignore") not in source_text
        assert "PySide6" in source_text and "pyqtgraph" in source_text


# --------------------------------------------------------------------------- #
# 15. Menu actions, dock reset and stylesheet application
# --------------------------------------------------------------------------- #
def test_menu_actions_and_dock_layout_reset(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        window.show()
        qapp.processEvents()
        assert not window.inspector_dock.isHidden()
        assert not window.events_dock.isHidden()
        assert not window.timeline_dock.isHidden()
        window.inspector_dock.hide()
        window.events_dock.hide()
        window.reset_dock_layout()
        assert not window.inspector_dock.isHidden()
        assert not window.events_dock.isHidden()
        assert not window.timeline_dock.isHidden()
        window.action_export_report.trigger()
        assert window.screen_stack.currentIndex() == window.screen_order.index(
            "Reports"
        )
        window.action_ieee123.trigger()
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        window.action_ieee13.trigger()
        assert window.last_bundle.feeder_id == "ieee13"
        window.action_reset_docks.trigger()
        assert window.styleSheet() == build_stylesheet()
        window.close()


# --------------------------------------------------------------------------- #
# 16. Feeder / scenario switch resets injections and clears state
# --------------------------------------------------------------------------- #
def test_feeder_switch_resets_injections_and_topology(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_to_screen("Scenario Laboratory")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        assert window.last_bundle is not None
        assert len(window.last_bundle.simulation.active_injections) == 1
        window.switch_feeder("ieee123")
        assert window.last_bundle.feeder_id == "ieee123"
        assert window.last_bundle.simulation.current_step == 0
        assert window.last_bundle.simulation.active_injections == []
        assert len(window.last_bundle.topology.nodes) == 237
        assert len(window.last_bundle.topology.edges) == 146
        window.switch_scenario("scenario_c")
        assert window.last_bundle.scenario_id == "scenario_c"
        assert window.last_bundle.feeder_id == "ieee123"
        assert window.digital_twin_screen.sld_view.node_count == 237
        assert window.digital_twin_screen.sld_view.edge_count == 146


# --------------------------------------------------------------------------- #
# 17. Startup pre-step, Digital Twin landing and live Asset Inspector
# --------------------------------------------------------------------------- #
def test_startup_launches_prestepped_digital_twin_with_live_inspector(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        assert window.screen_stack.currentWidget() is window.digital_twin_screen
        assert window.nav_list.currentRow() == 1
        assert window.last_bundle is not None
        bundle = window.last_bundle
        assert bundle.simulation.current_step >= 1
        assert len(bundle.history) >= 1
        assert bundle.fleet is not None and bundle.fleet.assets
        assert max(asset.hot_spot_c for asset in bundle.fleet.assets) > 0.0
        assert window.inspector_table.rowCount() > 0
        assert window._selected_asset_id is not None
        assert window._selected_asset_id in window.inspector_title.text()
        assert "NO ASSET SELECTED" not in window.inspector_status_pill.text()
        strip = window.digital_twin_screen.kpi_strip_values
        assert float(strip["health"].text()) > 0.0
        assert "kW" in strip["substation_kw"].text()
        assert "%" in strip["peak_loading"].text()
        assert "°C" in strip["hot_spot"].text()
        assert strip["hot_spot"].text() != "0.0 °C"
        assert window.overview_screen.kpi_cards["health"].value_label.text() not in (
            "",
            "—",
        )
        assert (
            window.alarm_ticker.summary_label.text()
            == window.alarm_ticker.NOMINAL_TEXT
        )
        assert window.alarm_ticker.height() == 30
        assert window.timeline_scrubber.step_label.text().startswith("LIVE · Step")
        assert "/96" in window.timeline_scrubber.step_label.text()


# --------------------------------------------------------------------------- #
# 18. Orthogonal SLD spacing and 90-degree conductor routing
# --------------------------------------------------------------------------- #
def test_orthogonal_sld_spacing_and_manhattan_routing(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        view = window.digital_twin_screen.sld_view
        for feeder in ("ieee13", "ieee123"):
            if feeder == "ieee123":
                window.switch_feeder("ieee123")
            assert window.last_bundle is not None
            nodes = window.last_bundle.topology.nodes
            backbone = [
                node
                for node in nodes
                if node.asset_type in ("BUS", "SUBSTATION", "TRANSFORMER")
            ]
            coordinates = [(float(node.x), float(node.y)) for node in backbone]
            assert len(set(coordinates)) == len(coordinates)
            min_backbone = min(
                ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                for index, a in enumerate(coordinates)
                for b in coordinates[index + 1 :]
            )
            assert min_backbone >= 110.0
            all_coords = [
                (float(node.x), float(node.y)) for node in nodes
            ]
            min_all = min(
                ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                for index, a in enumerate(all_coords)
                for b in all_coords[index + 1 :]
            )
            assert min_all >= 75.0
            assert view.node_count == len(nodes)
            assert view.edge_count == len(window.last_bundle.topology.edges)
            for edge_item in view.edge_items.values():
                assert len(edge_item.points) in (2, 4)
                for start, end in zip(
                    edge_item.points, edge_item.points[1:], strict=False
                ):
                    dx = abs(end.x() - start.x())
                    dy = abs(end.y() - start.y())
                    assert dx < 1e-6 or dy < 1e-6
            assert len(view.tap_stub_items) > 0
            for stub in view.tap_stub_items:
                for start, end in zip(stub.points, stub.points[1:], strict=False):
                    dx = abs(end.x() - start.x())
                    dy = abs(end.y() - start.y())
                    assert dx < 1e-6 or dy < 1e-6
            branch_degrees = [
                int(node_item.payload.get("branch_degree", 0))
                for node_item in view.node_items.values()
                if node_item.payload.get("asset_type") in ("BUS", "SUBSTATION")
            ]
            assert max(branch_degrees) >= 3


# --------------------------------------------------------------------------- #
# 19. Overview 5-module grid rows never clipped
# --------------------------------------------------------------------------- #
def test_overview_module_grid_all_five_rows_unclipped(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        window.resize(1366, 768)
        window.show()
        qapp.processEvents()
        window.switch_to_screen("Overview")
        qapp.processEvents()
        screen = window.overview_screen
        table = screen.module_table
        assert table.rowCount() == 5
        assert [table.item(row, 0).text() for row in range(5)] == [
            "M1",
            "M2",
            "M3",
            "M4",
            "M5",
        ]
        row_heights = [table.rowHeight(row) for row in range(5)]
        assert all(height > 0 for height in row_heights)
        header_height = table.horizontalHeader().height()
        assert table.minimumHeight() >= header_height + sum(row_heights)
        assert table.height() >= header_height + sum(row_heights)
        assert screen.content_scroll.widget() is screen.content_widget
        window.close()


# --------------------------------------------------------------------------- #
# 17. App entry point helpers
# --------------------------------------------------------------------------- #
def test_app_entry_point_helpers() -> None:
    parser = build_argument_parser()
    defaults = parser.parse_args([])
    assert defaults.feeder == "ieee13"
    assert defaults.scenario == "scenario_a"
    assert defaults.sync is False
    custom = parser.parse_args(
        ["--feeder", "ieee123", "--scenario", "scenario_c", "--sync"]
    )
    assert custom.feeder == "ieee123"
    assert custom.scenario == "scenario_c"
    assert custom.sync is True
    assert resolve_project_root() == ROOT
    assert (DESKTOP_SRC / "app.py").is_file()
    assert (DESKTOP_SRC / "__main__.py").is_file()
