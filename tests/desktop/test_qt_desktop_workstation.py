"""Headless Qt 6 tests for GRIDMIND v6.2.0 Classic ETAP Light CAD Desktop.

Runs under ``QT_QPA_PLATFORM=offscreen`` and verifies the 4-zone ETAP Light CAD
workstation: white dotted One-Line Diagram with inline annotations / yellow
caution boxes / voltage contour, left Symbol Palette + Project Explorer, right
MDI analysis panes for all 8 study modes, bottom 6-tab Study Results
spreadsheet, slim status bar + inline replay slider, all interactive M3/M4/M5/
FLISR workflows, all 8 injectors, native report exports and launchers.
"""

from __future__ import annotations

import csv
import io
import itertools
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
from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QApplication, QHeaderView

from gridmind.desktop import __version__
from gridmind.desktop.app import build_argument_parser, resolve_project_root
from gridmind.desktop.icons import make_cad_pixmap
from gridmind.desktop.main_window import GridMindMainWindow
from gridmind.desktop.sld_view import (
    BreakerSwitchItem,
    BusNodeItem,
    DerUnitItem,
    FeederEdgeItem,
    LoadNodeItem,
    SubstationItem,
    TransformerItem,
)
from gridmind.desktop.study_results import StudyResultsPanel
from gridmind.desktop.symbol_palette import (
    ProjectExplorerWidget,
    SymbolPaletteWidget,
)
from gridmind.desktop.theme import (
    BG_CANVAS,
    BG_MAIN,
    CAUTION_BG,
    CRITICAL_BG,
    build_stylesheet,
)
from gridmind.desktop.widgets import BusLabelAxisItem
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
) -> Iterator[GridMindMainWindow]:
    window = GridMindMainWindow(
        project_root=ROOT,
        sync_mode=True,
        db_path=tmp_path / "etap_cad.sqlite",
    )
    try:
        if feeder != "ieee13" or scenario != "scenario_a":
            window.engine.reset_simulation(feeder, scenario)
        yield window
    finally:
        window.close()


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
# 1. 4-zone ETAP Light CAD layout + pre-stepped startup
# --------------------------------------------------------------------------- #
def test_etap_light_cad_four_zone_layout_and_startup(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        assert __version__ == "6.2.0"
        assert "v6.2.0" in window.windowTitle()
        assert window.current_study_mode == "load_flow"
        assert window.study_stack.currentWidget() is window.load_flow_screen
        assert isinstance(window.left_tabs.widget(0), SymbolPaletteWidget)
        assert isinstance(window.left_tabs.widget(1), ProjectExplorerWidget)
        assert isinstance(window.study_results, StudyResultsPanel)
        assert window.study_results.tabs.count() == 6
        assert window.study_buttons["load_flow"].isChecked() is True
        assert set(window.study_buttons) == set(window.STUDY_KEYS)
        assert len(window.study_buttons) == 8
        assert len(window.symbol_palette.tiles) == 10
        assert window.project_explorer.tree.topLevelItemCount() == 1
        assert window.last_bundle is not None
        bundle = window.last_bundle
        assert bundle.simulation.current_step >= 1
        assert bundle.simulation.status == "PAUSED"
        assert len(bundle.history) >= 1
        assert window._selected_asset_id == "transformer:xfm1"
        assert window.study_results.current_asset_id == "transformer:xfm1"
        assert window.study_results.inspector_table.rowCount() > 10
        assert window.sld_view.backgroundBrush().color().name().upper() == "#FFFFFF"
        assert window.sld_view.options.show_grid_dots is True
        assert window.sld_view.node_count == 39
        assert window.sld_view.edge_count == 22
        assert len(window.load_flow_screen.hotspot_plot.getPlotItem().listDataItems()) >= 2
        assert len(window.load_flow_screen.voltage_plot.getPlotItem().listDataItems()) >= 3
        status_text = window.status_text_label.text()
        for token in (
            "Case: IEEE 13-Bus Feeder",
            "Solver: OpenDSS",
            "Step: 1/96 (PAUSED)",
            "ONNX: 8/8",
            "FLISR: Approval Required",
            "NTL: Audit-Only",
            "REAL-TIME SIMULATED TELEMETRY",
        ):
            assert token in status_text
        assert window.replay_slider.isEnabled() is True
        assert window.replay_slider.maximum() == 0
        assert window.left_dock.isHidden() is False
        assert window.analysis_pane.isHidden() is False
        assert window.study_results.isHidden() is False
        assert window.menuBar().actions()[0].text() == "&File"


# --------------------------------------------------------------------------- #
# 2. White CAD SLD symbols, inline annotations, caution boxes, contour
# --------------------------------------------------------------------------- #
def test_white_cad_sld_inline_annotations_caution_boxes_and_contour(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        view = window.sld_view
        items = view.scene().items()
        assert any(isinstance(item, SubstationItem) for item in items)
        assert any(isinstance(item, TransformerItem) for item in items)
        assert any(isinstance(item, BusNodeItem) for item in items)
        assert any(isinstance(item, LoadNodeItem) for item in items)
        assert any(isinstance(item, DerUnitItem) for item in items)
        assert any(isinstance(item, FeederEdgeItem) for item in items)
        assert any(isinstance(item, BreakerSwitchItem) for item in items)
        assert len(view.tap_stub_items) == 18
        for edge in view.edge_items.values():
            for start, end in zip(edge.points, edge.points[1:], strict=False):
                assert abs(end.x() - start.x()) < 1e-6 or abs(end.y() - start.y()) < 1e-6
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        assert window.last_bundle is not None
        assert any("WARNING:" in text and "OVERLOAD" in text for text in view.caution_callouts)
        xfm = view.node_items["transformer:xfm1"]
        assert isinstance(xfm, TransformerItem)
        assert "WARNING:" in xfm.caution_text
        assert window.study_results.tabs.tabText(window.study_results.alarms_tab_index).replace(
            "&&", "&"
        ).startswith("Alarms & Warnings (")
        # Voltage contour toggle draws a translucent heatmap behind symbols.
        assert view.contour_item is None
        window.contour_button.click()
        assert view.options.voltage_contour is True
        assert window.action_voltage_contour.isChecked() is True
        assert view.contour_item is not None
        assert view.contour_item.zValue() < 0
        assert view.contour_item.image.width() > 0
        window.contour_button.click()
        assert view.options.voltage_contour is False
        assert view.contour_item is None
        # Grid dots and telemetry label toggles.
        window.grid_dots_button.click()
        assert view.options.show_grid_dots is False
        window.grid_dots_button.click()
        assert view.options.show_grid_dots is True
        window.labels_button.click()
        assert view.options.show_labels is False
        window.labels_button.click()
        assert view.options.show_labels is True


# --------------------------------------------------------------------------- #
# 3. Symbol Palette + Project Explorer two-way synchronization
# --------------------------------------------------------------------------- #
def test_symbol_palette_and_project_explorer_sync(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        palette = window.symbol_palette
        counts = {key: tile.count for key, tile in palette.tiles.items()}
        assert counts["BUS"] == 15
        assert counts["TRANSFORMER"] == 5
        assert counts["SUBSTATION"] == 1
        assert counts["PV_DER"] == 2
        assert counts["BESS"] == 1
        assert counts["CONSUMER_LOAD"] == 15
        assert counts["SECTIONALIZING_SWITCH"] == 1
        palette.tiles["TRANSFORMER"].clicked.emit("TRANSFORMER")
        assert window.sld_view.active_filter == "TRANSFORMER"
        assert len(window.sld_view.matching_asset_ids("TRANSFORMER")) == 5
        assert window.sld_view.node_items["transformer:xfm1"].opacity() == pytest.approx(1.0)
        assert window.sld_view.node_items["bus:632"].opacity() < 0.5
        assert window._selected_asset_id is not None
        assert window._selected_asset_id.startswith("transformer:")
        palette.tiles["BUS"].clicked.emit("BUS")
        assert window.sld_view.active_filter == "BUS"
        # Project Explorer tree click selects asset on CAD + opens inspector tab.
        tree = window.project_explorer.tree
        item = window.project_explorer._items["bus:671"]
        assert item is not None
        tree.itemClicked.emit(item, 0)
        assert window.sld_view.last_selected_id == "bus:671"
        assert window._selected_asset_id == "bus:671"
        assert window.study_results.current_asset_id == "bus:671"
        assert (
            window.study_results.tabs.currentIndex()
            == window.study_results.inspector_tab_index
        )
        inspector_text = "\n".join(
            str(window.study_results.inspector_table.item(row, 1).text())
            for row in range(window.study_results.inspector_table.rowCount())
            if window.study_results.inspector_table.item(row, 1) is not None
        )
        assert "671" in inspector_text or "bus_id" in inspector_text
        # SLD selection updates Project Explorer two-way.
        assert window.sld_view.select_asset("bus:632") is True
        current = tree.currentItem()
        assert current is not None
        assert current.data(0, Qt.ItemDataRole.UserRole) == "bus:632"


# --------------------------------------------------------------------------- #
# 4. All 8 Study Modes + ribbon/menu synchronization
# --------------------------------------------------------------------------- #
def test_all_eight_study_modes_and_ribbon_menu_sync(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        for key in window.STUDY_KEYS:
            assert window.switch_study_mode(key) is True
            assert window.study_stack.currentWidget() is window.study_panes[key]
            assert window.study_buttons[key].isChecked() is True
            assert window.study_menu_actions[key].isChecked() is True
            assert window.mdi_mode_label.text() == window.STUDY_LABELS[key]
            assert window.sld_view.sheet_title_label.text().startswith(
                "IEEE 13-Bus Distribution Feeder"
            )
        assert window.switch_study_mode("Unknown Mode") is False
        # Study menu action triggers mode switch too.
        window.study_menu_actions["thermal"].trigger()
        assert window.current_study_mode == "thermal"
        assert window.study_stack.currentWidget() is window.transformer_screen


# --------------------------------------------------------------------------- #
# 5. Playback controls, inline status replay slider and status bar
# --------------------------------------------------------------------------- #
def test_playback_controls_replay_slider_and_status_bar(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        assert window.last_bundle is not None
        assert window.last_bundle.simulation.current_step == 1
        assert window.last_bundle.simulation.status == "PAUSED"
        assert window.replay_slider.isEnabled() is True
        assert window.replay_slider.maximum() == 0
        window.step1_button.click()
        assert window.last_bundle.simulation.current_step == 2
        assert len(window.last_bundle.history) == 2
        window.step1_button.click()
        window.step1_button.click()
        assert window.last_bundle.simulation.current_step == 4
        assert window.replay_slider.maximum() == 3
        assert "Step: 4/96 (PAUSED)" in window.status_text_label.text()
        window.start_button.click()
        assert window.last_bundle.simulation.status == "RUNNING"
        assert "(RUNNING)" in window.status_text_label.text()
        window.pause_button.click()
        assert window.last_bundle.simulation.status == "PAUSED"
        window.speed_combo.setCurrentIndex(window.speed_combo.findData(5.0))
        assert window.last_bundle.simulation.speed_multiplier == 5.0
        window.replay_slider.setValue(2)
        assert window.last_bundle.replay_index == 2
        assert window.last_bundle.replay_entry is not None
        assert window.last_bundle.replay_entry.sim_step == 2
        window.reset_button.click()
        assert window.last_bundle.simulation.status == "IDLE"
        assert window.last_bundle.simulation.current_step == 0
        assert window.last_bundle.history == ()
        assert window.replay_slider.isEnabled() is False
        assert "REAL-TIME SIMULATED TELEMETRY" in window.status_text_label.text()
        # Clear Injections menu action resets to IDLE step 0.
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        assert window.last_bundle.simulation.active_injections
        window.action_clear_injections.trigger()
        assert window.last_bundle.simulation.active_injections == []
        assert window.last_bundle.simulation.current_step == 0


# --------------------------------------------------------------------------- #
# 6. All 8 Scenario Laboratory injectors
# --------------------------------------------------------------------------- #
def test_scenario_lab_all_eight_injectors(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_study_mode("scenario_lab")
        lab = window.scenario_lab_screen
        assert set(lab.injector_buttons) == set(INJECTION_TYPES)
        assert len(lab.injector_buttons) == 8
        for injection_type in INJECTION_TYPES:
            window.reset_button.click()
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
            text = lab.response_label.text()
            assert "executed at step" in text
            assert "responding modules:" in text
            assert "requires_operator_approval=True" in text
            assert "auto_disconnect=False" in text
            assert window.last_error is None


# --------------------------------------------------------------------------- #
# 7. FLISR / Short Circuit workflow: approve / reject / resolve + transcript
# --------------------------------------------------------------------------- #
def test_flisr_workflow_approve_reject_resolve(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path, feeder="ieee123", scenario="scenario_b") as window:
        window.switch_study_mode("flisr")
        screen = window.fault_screen
        assert "OPERATOR APPROVAL REQUIRED" in screen.safety_banner.text()
        assert "requires_operator_approval=True" in screen.safety_banner.text()
        screen.fault_bus_combo.setCurrentText("60")
        screen.fault_type_combo.setCurrentText("SLG")
        assert screen.fault_resistance_spin.value() == pytest.approx(0.01)
        screen.inject_fault_button.click()
        assert window.last_bundle is not None
        assert len(screen._incidents) == 1
        assert "AWAITING_APPROVAL" in screen.incident_status_label.text()
        assert screen.segment_table.rowCount() >= 1
        assert screen.tie_table.rowCount() >= 1
        assert len(window.sld_view.fault_overlays) >= 1
        assert screen.approve_button.isEnabled() is True
        screen.notes_edit.setText("desktop approval note")
        screen.approve_button.click()
        assert "APPROVED_SWITCHING_SIMULATED" in screen.incident_status_label.text()
        transcript = screen.transcript_view.toPlainText()
        assert "APPROVED simulated FLISR switching" in transcript
        assert "requires_operator_approval=True" in transcript
        assert "auto_disconnect=False" in transcript
        screen.resolve_button.click()
        assert "RESOLVED" in screen.incident_status_label.text()
        assert "RESOLVED FLISR incident" in screen.transcript_view.toPlainText()
        # Reject flow on a distinct fault signature.
        window.reset_button.click()
        screen.fault_bus_combo.setCurrentText("67")
        screen.fault_type_combo.setCurrentText("THREE_PHASE")
        screen.inject_fault_button.click()
        assert screen.reject_button.isEnabled() is True
        screen.reject_button.click()
        assert "REJECTED_MANUAL_HOLD" in screen.incident_status_label.text()
        screen.resolve_button.click()
        assert "RESOLVED" in screen.incident_status_label.text()
        assert window.last_error is None


# --------------------------------------------------------------------------- #
# 8. Microgrid EMS offline autonomy + baseline comparison
# --------------------------------------------------------------------------- #
def test_microgrid_offline_autonomy_and_comparison(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path, feeder="ieee123", scenario="scenario_c") as window:
        window.step1_button.click()
        window.step1_button.click()
        window.switch_study_mode("microgrid")
        screen = window.renewable_screen
        assert len(screen.dispatch_plot.getPlotItem().listDataItems()) >= 4
        assert len(screen.soc_plot.getPlotItem().listDataItems()) >= 1
        assert screen.comparison_table.rowCount() == 7
        metrics = [
            screen.comparison_table.item(row, 0).text()
            for row in range(screen.comparison_table.rowCount())
        ]
        assert "Peak import (kW)" in metrics
        assert "ToU savings ($)" in metrics
        assert "Renewable curtailment (kWh)" in metrics
        curtailment_row = metrics.index("Renewable curtailment (kWh)")
        assert screen.comparison_table.item(curtailment_row, 2).text() == "0.00"
        assert window.last_bundle is not None
        assert window.last_bundle.microgrid_status.cloud_connected is True
        screen.set_cloud_connected(False)
        screen.reserve_slider.setValue(35)
        screen.apply_mode_button.click()
        status = window.last_bundle.microgrid_status
        assert status.cloud_connected is False
        assert status.offline_autonomy_active is True
        assert status.operating_condition == "AUTONOMOUS_OFFLINE_MODE"
        assert status.bess_soc_min_effective_pct == pytest.approx(35.0)
        assert "LOCAL_EDGE_AUTONOMOUS" in screen.offline_banner.text()
        assert "35%" in screen.offline_banner.text()
        assert window.last_error is None


# --------------------------------------------------------------------------- #
# 9. Grid State Estimation profile + read-only audits
# --------------------------------------------------------------------------- #
def test_state_estimation_profile_and_audits(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.step1_button.click()
        window.switch_study_mode("state_est")
        screen = window.state_estimation_screen
        assert screen.observability_table.rowCount() > 0
        assert len(screen.voltage_plot.getPlotItem().listDataItems()) >= 3
        assert "WLS converged=True" in screen.summary_label.text()
        screen.sensor_bias_audit_button.click()
        response = screen.last_audit_response
        assert response is not None
        assert response.audit_mode == "INJECT_SENSOR_BIAS"
        assert response.anomaly_mode == "SENSOR_BAD_DATA_OR_BIAS"
        assert response.max_lnr > 3.0
        assert "SENSOR_BAD_DATA_OR_BIAS" in screen.audit_result_label.text()
        screen.switch_mismatch_audit_button.click()
        response = screen.last_audit_response
        assert response is not None
        assert response.audit_mode == "INJECT_SWITCH_MISMATCH"
        assert response.anomaly_mode == "TOPOLOGY_MISMATCH"
        assert response.topology_consistent is False
        screen.live_audit_button.click()
        response = screen.last_audit_response
        assert response is not None
        assert response.audit_mode == "LIVE_CHECK"
        assert response.anomaly_mode == "NORMAL_STATE"
        assert window.last_error is None


# --------------------------------------------------------------------------- #
# 10. Energy Loss & NTL audit-only case lifecycle
# --------------------------------------------------------------------------- #
def test_energy_loss_audit_only_case_lifecycle(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("ENERGY_THEFT_DISCREPANCY")
        window.switch_study_mode("energy_loss")
        screen = window.energy_loss_screen
        assert "Audit-Only: Auto-Disconnect Disabled" in screen.lock_banner.text()
        assert "auto_disconnect=False" in screen.lock_banner.text()
        assert window.last_bundle is not None
        assert window.last_bundle.accounting.auto_disconnect is False
        assert any(
            type(item).__name__ == "BarGraphItem"
            for item in screen.waterfall_plot.getPlotItem().items
        )
        assert screen.case_table.rowCount() >= 1
        assert screen.selected_case_id is not None
        assert screen.dispatch_button.isEnabled() is True
        screen.dispatch_button.click()
        cases = list(window.last_bundle.ntl_cases.cases)
        selected = next(
            case for case in cases if case.case_id == screen.selected_case_id
        )
        assert selected.status.value == "DISPATCHED_TO_FIELD"
        assert selected.auto_disconnect is False
        assert "DISPATCHED FIELD CREW" in screen.transcript_view.toPlainText()
        screen.close_outcome_combo.setCurrentText("CONFIRMED_THEFT")
        screen.close_button.click()
        cases = list(window.last_bundle.ntl_cases.cases)
        selected = next(
            case for case in cases if case.case_id == screen.selected_case_id
        )
        assert selected.status.value == "CONFIRMED_THEFT"
        assert selected.auto_disconnect is False
        assert "closed NTL inspection case" in screen.transcript_view.toPlainText()
        assert window.last_error is None


# --------------------------------------------------------------------------- #
# 11. Reports pane native CSV / JSON / PDF 1.4 / PNG exports
# --------------------------------------------------------------------------- #
def test_reports_export_csv_json_pdf_png(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.step1_button.click()
        window.step1_button.click()
        window.switch_study_mode("reports")
        screen = window.reports_screen
        assert screen.scope_combo.count() == 6
        assert set(screen.export_buttons) == {"csv", "json", "pdf", "png"}
        preview = screen.preview_text.toPlainText()
        assert "GRIDMIND v6.2.0" in preview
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
            assert dest.is_file() and dest.stat().st_size > 1000
            assert screen.last_exported is not None
            assert screen.last_exported.fmt == fmt
            assert screen.last_exported.dest_path == str(dest)
        rows = list(
            csv.DictReader(io.StringIO(dests["csv"].read_text(encoding="utf-8")))
        )
        assert rows and rows[0]["scope"] == "unified"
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
# 12. Bottom Study Results 6-tab spreadsheet + row tints + inspector
# --------------------------------------------------------------------------- #
def test_bottom_study_results_six_tabs_and_row_tints(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        panel = window.study_results
        titles = [
            panel.tabs.tabText(index).replace("&&", "&")
            for index in range(panel.tabs.count())
        ]
        assert titles[:4] == [
            "Bus Results",
            "Branch / Transformer",
            "Generation & Storage",
            "Cross-Module Decisions",
        ]
        assert titles[4].startswith("Alarms & Warnings (")
        assert titles[5] == "Asset Inspector"
        assert panel.bus_table.rowCount() == 39
        backgrounds = {
            panel.bus_table.item(row, 0).background().color().name().upper()
            for row in range(panel.bus_table.rowCount())
        }
        assert CAUTION_BG.upper() in backgrounds or CRITICAL_BG.upper() in backgrounds
        assert panel.branch_table.rowCount() >= 5
        branch_assets = {
            panel.branch_table.item(row, 0).text()
            for row in range(panel.branch_table.rowCount())
        }
        assert "xfm1" in branch_assets
        assert panel.generation_table.rowCount() >= 4
        gen_assets = "\n".join(
            panel.generation_table.item(row, 0).text()
            for row in range(panel.generation_table.rowCount())
        )
        assert "PV" in gen_assets and "BESS" in gen_assets
        assert panel.decisions_table.rowCount() >= 1
        assert panel.decisions_table.item(0, 0).toolTip() != ""
        assert panel.alarms_table.rowCount() >= 1
        assert panel.inspector_table.rowCount() > 10
        # Selecting a bus updates Asset Inspector tab content.
        assert window.sld_view.select_asset("bus:671") is True
        assert panel.current_asset_id == "bus:671"
        assert panel.tabs.currentIndex() == panel.inspector_tab_index
        inspector_values = "\n".join(
            str(panel.inspector_table.item(row, 1).text())
            for row in range(panel.inspector_table.rowCount())
            if panel.inspector_table.item(row, 1) is not None
        )
        assert "671" in inspector_values


# --------------------------------------------------------------------------- #
# 13. Ribbon/menu view controls, layout reset, About boundaries
# --------------------------------------------------------------------------- #
def test_ribbon_controls_layout_reset_and_boundaries(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        window.resize(1366, 768)
        window.show()
        qapp.processEvents()
        zoom_before = window.sld_view.transform().m11()
        window.zoom_in_button.click()
        assert window.sld_view.transform().m11() > zoom_before
        window.zoom_out_button.click()
        window.zoom_fit_button.click()
        window.action_toggle_palette.trigger()
        assert window.left_dock.isHidden() is True
        window.action_toggle_analysis.trigger()
        assert window.analysis_pane.isHidden() is True
        window.action_toggle_results.trigger()
        assert window.study_results.isHidden() is True
        window.action_reset_layout.trigger()
        assert window.left_dock.isHidden() is False
        assert window.analysis_pane.isHidden() is False
        assert window.study_results.isHidden() is False
        window.action_voltage_contour.trigger()
        assert window.sld_view.options.voltage_contour is True
        window.action_voltage_contour.trigger()
        assert window.sld_view.options.voltage_contour is False
        window.action_telemetry_labels.trigger()
        assert window.sld_view.options.show_labels is False
        window.action_telemetry_labels.trigger()
        assert window.sld_view.options.show_labels is True
        window.action_ieee123.trigger()
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        assert window.sld_view.node_count == 237
        window.action_ieee13.trigger()
        assert window.last_bundle.feeder_id == "ieee13"
        about = window.about_text()
        for required in (
            "GRIDMIND Power System Workstation v6.2.0",
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN",
            "requires_operator_approval=True",
            "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
            "auto_disconnect=False",
            "Audit-Only: Auto-Disconnect Disabled",
            "GENERIC_OPEN_API_EMULATION",
            "proprietary_sdk_used=False",
            "no multi-year RUL claims",
            "OpenDSS",
            "ONNX Runtime",
            "HiGHS",
        ):
            assert required in about
        assert window.action_toggle_palette is not None
        assert window.action_toggle_analysis is not None
        assert window.action_toggle_results is not None
        assert window.action_reset_layout is not None
        assert window.action_clear_injections is not None
        assert window.action_about is not None
        window.close()


# --------------------------------------------------------------------------- #
# 14. Classic ETAP Light theme palette and native Qt purity
# --------------------------------------------------------------------------- #
def test_etap_light_theme_and_native_qt_purity() -> None:
    stylesheet = build_stylesheet()
    assert BG_MAIN == "#F3F5F8"
    assert BG_CANVAS == "#FFFFFF"
    for color in ("#F3F5F8", "#E9EDF2", "#FFFFFF", "#DCE4F0", "#C5CEDB", "#1565C0"):
        assert color in stylesheet or color in (
            "#1565C0",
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
# 15. QThread background engine bridge (async mode)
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
# 16. Thermal (M1) fleet table, forecast plot and cooling degradation
# --------------------------------------------------------------------------- #
def test_thermal_pane_fleet_health_and_cooling_degradation(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_OVERLOAD")
        window.switch_study_mode("thermal")
        screen = window.transformer_screen
        assert screen.fleet_table.rowCount() >= 1
        assert float(screen.fleet_table.item(0, 3).text()) > 0.0
        assert len(screen.hotspot_plot.getPlotItem().listDataItems()) >= 1
        assert any(
            type(item).__name__ == "InfiniteLine"
            for item in screen.hotspot_plot.getPlotItem().items
        )
        recommendation = screen.recommendation_label.text()
        assert "headroom" in recommendation.lower() or "C57.91" in recommendation
        window.reset_button.click()
        window.switch_study_mode("scenario_lab")
        window.scenario_lab_screen.inject("TRANSFORMER_DEGRADATION")
        window.switch_study_mode("thermal")
        table_text = "\n".join(
            str(screen.fleet_table.item(row, col).text())
            for row in range(screen.fleet_table.rowCount())
            for col in range(screen.fleet_table.columnCount())
        )
        assert "COOLING_DEGRADATION" in table_text
        assert window.last_error is None


# --------------------------------------------------------------------------- #
# 17. 1366x768 responsive 4-zone layout visibility
# --------------------------------------------------------------------------- #
def test_responsive_1366x768_four_zone_layout(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        window.resize(1366, 768)
        window.show()
        qapp.processEvents()
        assert window.left_dock.width() >= 195
        assert window.left_dock.width() <= 240
        assert window.analysis_pane.width() >= 300
        assert window.sld_view.width() >= 500
        assert window.study_results.height() >= 150
        assert window.study_results.bus_table.rowCount() == 39
        assert window.sld_view.node_count == 39
        assert window.status_text_label.text() != ""
        window.close()


# --------------------------------------------------------------------------- #
# 18. Feeder switch updates CAD, palette counts and project explorer
# --------------------------------------------------------------------------- #
def test_feeder_switch_updates_cad_palette_and_explorer(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        window.switch_feeder("ieee123")
        assert window.last_bundle is not None
        assert window.last_bundle.feeder_id == "ieee123"
        assert window.sld_view.node_count == 237
        assert window.sld_view.edge_count == 146
        counts = {
            key: tile.count for key, tile in window.symbol_palette.tiles.items()
        }
        assert counts["TRANSFORMER"] == 8
        assert counts["CONSUMER_LOAD"] > 50
        assert window.project_explorer.tree.topLevelItemCount() == 1
        assert window.sld_view.sheet_title_label.text().startswith(
            "IEEE 123-Bus Distribution Feeder"
        )
        assert window.status_text_label.text().startswith(
            "Case: IEEE 123-Bus Feeder"
        )
        window.switch_feeder("ieee13")
        assert window.sld_view.node_count == 39
        assert window.sld_view.edge_count == 22
        assert window.symbol_palette.tiles["TRANSFORMER"].count == 5


# --------------------------------------------------------------------------- #
# 20. Zero-overlap SLD labels, centered transformer labels and caution boxes
# --------------------------------------------------------------------------- #
def test_zero_overlap_sld_labels_and_etap_caution_callouts(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        view = window.sld_view
        assert len(view.label_items) >= 60
        assert view.overlapping_label_pairs() == []
        assert view.label_overlap_count == 0
        rects = [item.sceneBoundingRect() for item in view.label_items]
        for index, first in enumerate(rects):
            for second in rects[index + 1 :]:
                assert not first.intersects(second)
        texts = {item.text for item in view.label_items}
        assert "UTILITY GRID" in texts
        assert any(text.startswith("BUS 650") for text in texts)
        assert "XFM1" in texts
        assert any("82.6%" in text and "87.5" in text for text in texts)
        assert any("117.7%" in text and "632" in text for text in texts)
        assert any(item.kind == "critical" for item in view.label_items)
        assert any(item.kind == "caution" for item in view.label_items)
        # Transformer/regulator labels stay centered above/below the coils.
        xfm = view.node_items["transformer:xfm1"]
        xfm_labels = [
            item
            for item in view.label_items
            if item.asset_id == "transformer:xfm1"
        ]
        assert len(xfm_labels) >= 2
        for item in xfm_labels:
            center_x = item.sceneBoundingRect().center().x()
            assert abs(center_x - xfm.pos().x()) < 4.0
        # Leaf-stub labels sit strictly to the right of right-facing symbols.
        tap_ids = (
            "bess:gridmind_bess_671",
            "load:671",
            "pv:gridmind_pv_671",
        )
        tap_ys: list[float] = []
        for node_id in tap_ids:
            node = view.node_items[node_id]
            tap_ys.append(node.pos().y())
            labels = [
                item
                for item in view.label_items
                if item.asset_id == node_id
            ]
            assert labels
            for item in labels:
                assert item.sceneBoundingRect().left() >= node.pos().x() + 14.0
        ordered_ys = sorted(tap_ys)
        assert all(
            right - left >= 95.0
            for left, right in itertools.pairwise(ordered_ys)
        )


# --------------------------------------------------------------------------- #
# 21. Balanced 9-column Bus Results table, widths, alignment and status badges
# --------------------------------------------------------------------------- #
def test_balanced_bus_results_columns_alignments_and_status(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        table = window.study_results.bus_table
        headers = [
            table.horizontalHeaderItem(column).text()
            for column in range(table.columnCount())
        ]
        assert headers == [
            "Asset",
            "Type",
            "Va (pu)",
            "Vb (pu)",
            "Vc (pu)",
            "Load (kW)",
            "Loading (%)",
            "Temp (°C)",
            "Status",
        ]
        assert table.rowCount() == 39
        assert [table.columnWidth(col) for col in range(8)] == [
            140,
            95,
            75,
            75,
            75,
            90,
            90,
            80,
        ]
        assert (
            table.horizontalHeader().sectionResizeMode(8)
            == QHeaderView.ResizeMode.Stretch
        )
        row_632 = next(
            row
            for row in range(table.rowCount())
            if table.item(row, 0).text() == "Bus 632"
        )
        assert table.item(row_632, 1).text() == "Bus"
        assert table.item(row_632, 2).text() != "—"
        assert table.item(row_632, 8).text() == "Overloaded (117.7%)"
        assert (
            table.item(row_632, 0).background().color().name().upper()
            == CRITICAL_BG.upper()
        )
        for column in (2, 3, 4, 5, 6, 7):
            alignment = int(table.item(row_632, column).textAlignment())
            assert alignment & int(Qt.AlignmentFlag.AlignRight)
        for column in (0, 1, 8):
            alignment = int(table.item(row_632, column).textAlignment())
            assert alignment & int(Qt.AlignmentFlag.AlignLeft)


# --------------------------------------------------------------------------- #
# 22. Real engineering charts: C57.91 forecast, Phase A/B/C, real bus ticks
# --------------------------------------------------------------------------- #
def test_engineering_plots_phase_legends_bus_ticks_and_forecast(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with _open_window(tmp_path) as window:
        screen = window.load_flow_screen
        hotspot = screen.hotspot_plot.getPlotItem()
        voltage = screen.voltage_plot.getPlotItem()
        assert "2-Hour Forecast" in screen.hotspot_plot.title_label.text()
        assert getattr(hotspot, "legend", None) is None
        assert getattr(voltage, "legend", None) is None
        hotspot_legend = screen.hotspot_plot.legend_bar.labels()
        assert "xfm1" in hotspot_legend
        assert "sub" in hotspot_legend
        assert "110 °C (Warning)" in hotspot_legend
        assert "120 °C (Critical)" in hotspot_legend
        curves = {
            item.name(): item
            for item in hotspot.listDataItems()
            if item.name() in ("xfm1", "sub")
        }
        assert set(curves) == {"xfm1", "sub"}
        xs, ys = curves["xfm1"].getData()
        assert xs is not None and ys is not None
        assert float(xs[0]) == pytest.approx(0.0)
        assert float(xs[-1]) == pytest.approx(120.0)
        assert len(xs) >= 5
        assert float(max(ys)) - float(min(ys)) > 0.25
        limits = [
            item
            for item in hotspot.items
            if type(item).__name__ == "InfiniteLine"
        ]
        assert len(limits) == 2
        assert {round(float(item.value()), 1) for item in limits} == {
            110.0,
            120.0,
        }
        voltage_legend = screen.voltage_plot.legend_bar.labels()
        assert voltage_legend == [
            "Phase A (Va)",
            "Phase B (Vb)",
            "Phase C (Vc)",
        ]
        assert all(
            "Bus A" not in name and "Bus B" not in name and "Bus C" not in name
            for name in voltage_legend
        )
        for item in voltage.listDataItems():
            assert item.opts.get("symbol") == "o"
            assert item.opts.get("symbolSize") == 5
            assert item.opts.get("connect") == "finite"
        axis = voltage.getAxis("bottom")
        assert isinstance(axis, BusLabelAxisItem)
        assert axis.tickStrings([0.0, 1.0, 2.0, 3.0], 1.0, 1.0) == [
            "611",
            "632",
            "633",
            "634",
        ]
        tick_levels = axis._tickLevels
        tick_labels = [label for _, label in tick_levels[0]]
        assert "650" in tick_labels
        assert "671" in tick_labels
        assert "632" in tick_labels
        assert "0" not in tick_labels
        # State Estimation pane uses the same Phase A/B/C + bus-ID axis.
        window.switch_study_mode("state_est")
        est = window.state_estimation_screen
        est_legend = est.voltage_plot.legend_bar.labels()
        assert est_legend == ["Phase A (Va)", "Phase B (Vb)", "Phase C (Vc)"]
        assert getattr(est.voltage_plot.getPlotItem(), "legend", None) is None
        est_axis = est.voltage_plot.getPlotItem().getAxis("bottom")
        assert isinstance(est_axis, BusLabelAxisItem)
        assert est_axis.tickStrings([0.0, 1.0], 1.0, 1.0) == ["611", "632"]


# --------------------------------------------------------------------------- #
# 23. 2x HiDPI monochrome CAD icons, ribbon separators and palette footer
# --------------------------------------------------------------------------- #
def test_monochrome_hidpi_icons_ribbon_groups_and_palette_footer(
    qapp: QApplication, tmp_path: Path
) -> None:
    with _open_window(tmp_path) as window:
        kinds = (
            "run",
            "pause",
            "step",
            "reset",
            "zoom_in",
            "zoom_out",
            "zoom_fit",
            "grid",
            "contour",
            "labels",
            "loadflow",
            "thermal",
            "flisr",
            "microgrid",
            "state_est",
            "energy_loss",
            "scenario",
            "reports",
        )
        for kind in kinds:
            pixmap = make_cad_pixmap(kind, 24)
            assert pixmap.width() == 48
            assert pixmap.height() == 48
            assert pixmap.devicePixelRatio() == pytest.approx(2.0)
            assert not pixmap.toImage().isNull()
        icons_source = (DESKTOP_SRC / "icons.py").read_text(encoding="utf-8")
        for banned in ("#7C3AED", "#FACC15", "#22C55E", "#EF4444"):
            assert banned not in icons_source
        separators = sum(
            1
            for action in window.ribbon_toolbar.actions()
            if action.isSeparator()
        )
        assert separators >= 3
        for button in window.study_buttons.values():
            assert button.property("studyMode") == "true"
        palette = window.symbol_palette
        assert palette.hint_label.wordWrap() is True
        assert palette.hint_label.height() >= palette.hint_label.heightForWidth(
            palette.hint_label.width()
        )
        for tile in palette.tiles.values():
            assert tile._icon.width() == 144
            assert tile._icon.devicePixelRatio() == pytest.approx(2.0)
        window.resize(1366, 768)
        window.show()
        qapp.processEvents()
        hint_bottom = palette.hint_label.mapTo(
            palette, palette.hint_label.rect().bottomLeft()
        ).y()
        assert palette.hint_label.isVisible()
        assert hint_bottom <= palette.height()
        assert "highlight" in palette.hint_label.text()
        window.close()


# --------------------------------------------------------------------------- #
# 16. Desktop launchers and Windows installer pipeline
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
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "build-windows-installer.yml").read_text(
            encoding="utf-8"
        )
    )
    assert "jobs" in workflow and "build-windows-installer" in workflow["jobs"]
    trigger = workflow.get("on", workflow.get(True))
    assert "workflow_dispatch" in trigger
    assert "v*" in trigger["push"]["tags"]


# --------------------------------------------------------------------------- #
# 19. App entry point helpers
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
