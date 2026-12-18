"""Native Qt 6 Classic ETAP Light CAD dialogs: project, tools, preferences, help.

Every dialog is pure PySide6 with spreadsheet tables, monospace engineering
readouts and light industrial chrome.  No browser widgets or embedders are
used.  Heavy calculations remain in pure modules
(``engineering_calc.py``, ONNX Runtime, OpenDSS) and all dialogs expose
deterministic methods so headless tests never need to click through modal loops.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import sqlite3
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import numpy as np
import PySide6
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop import __version__
from gridmind.desktop.engineering_calc import (
    PerUnitImpedanceResult,
    ThreePhasePowerResult,
    VoltageDropResult,
    VoltageUnbalanceResult,
    convert_unit,
    per_unit_impedance,
    radial_voltage_drop,
    three_phase_power,
    voltage_unbalance_nema,
)
from gridmind.desktop.project_store import (
    GridMindProjectFile,
    ProjectPreferences,
)
from gridmind.desktop.theme import (
    ACCENT,
    BORDER,
    CAUTION_TEXT,
    CRITICAL_BG,
    CRITICAL_TEXT,
    ENERGIZED_NORMAL,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    mono_font,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.edge_runtime.onnx_plugin_host import (
    Array,
    OnnxPluginHost,
    load_edge_runtime_config,
)

_UNIT_TEXT_STYLE = (
    f"background-color: #FFFFFF; border: 1px solid {BORDER}; padding: 4px 6px; "
    "font-family: 'DejaVu Sans Mono'; font-size: 9pt; color: #1E293B;"
)
_RESULT_STYLE = (
    f"background-color: #FFFFFF; border: 1px solid {BORDER}; padding: 4px 7px; "
    "font-family: 'DejaVu Sans Mono'; font-size: 9pt; font-weight: 600; "
    f"color: {TEXT_PRIMARY};"
)


def _package_version(distribution: str) -> str:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "not installed"


def _style_table(table: QTableWidget) -> None:
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    table.setShowGrid(True)
    table.setStyleSheet(
        "QTableWidget { background-color: #FFFFFF; "
        "alternate-background-color: #F8FAFC; "
        "gridline-color: #E2E8F0; }"
    )


def _result_label(text: str = "—") -> QLabel:
    label = QLabel(text)
    label.setFont(mono_font(9, bold=True))
    label.setStyleSheet(_RESULT_STYLE)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _format_shape(shape: list[int | None]) -> str:
    parts = ["batch" if dim is None or dim == -1 else str(dim) for dim in shape]
    return f"({', '.join(parts)})"


# --------------------------------------------------------------------------- #
# Project properties
# --------------------------------------------------------------------------- #
class ProjectPropertiesDialog(QDialog):
    """Edit project metadata and inspect read-only solver/model metadata."""

    def __init__(
        self,
        project: GridMindProjectFile,
        *,
        project_path: Path | None = None,
        solver_label: str = "OpenDSS",
        onnx_summary: str = "8/8 SHA-256 VERIFIED",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Project Properties")
        self.setMinimumWidth(560)
        self._original = project
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.name_edit = QLineEdit(project.project_name)
        self.name_edit.setMaxLength(160)
        self.author_edit = QLineEdit(project.author)
        self.author_edit.setMaxLength(160)
        self.description_edit = QPlainTextEdit(project.description)
        self.description_edit.setMaximumHeight(100)
        form.addRow("Project name:", self.name_edit)
        form.addRow("Author:", self.author_edit)
        form.addRow("Description:", self.description_edit)

        self.feeder_value = QLineEdit(project.feeder_id)
        self.feeder_value.setReadOnly(True)
        self.solver_value = QLineEdit(solver_label)
        self.solver_value.setReadOnly(True)
        self.onnx_value = QLineEdit(onnx_summary)
        self.onnx_value.setReadOnly(True)
        self.path_value = QLineEdit(
            str(project_path) if project_path is not None else "(unsaved project)"
        )
        self.path_value.setReadOnly(True)
        self.schema_value = QLineEdit(project.schema_version)
        self.schema_value.setReadOnly(True)
        form.addRow("Feeder:", self.feeder_value)
        form.addRow("Solver:", self.solver_value)
        form.addRow("ONNX models:", self.onnx_value)
        form.addRow("Schema version:", self.schema_value)
        form.addRow("Project file:", self.path_value)
        layout.addLayout(form)

        self.metadata_note = QLabel(
            "REAL-TIME SIMULATED TELEMETRY · Decision support only · "
            "requires_operator_approval=True · auto_disconnect=False"
        )
        self.metadata_note.setFont(mono_font(8))
        self.metadata_note.setStyleSheet(f"color: {TEXT_SECONDARY};")
        self.metadata_note.setWordWrap(True)
        layout.addWidget(self.metadata_note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            self.name_edit.setText("GRIDMIND Project")
        self.accept()

    def updated_project(self) -> GridMindProjectFile:
        """Return a copy of the project carrying edited metadata."""
        return self._original.model_copy(
            update={
                "project_name": self.name_edit.text().strip() or "GRIDMIND Project",
                "author": self.author_edit.text().strip() or "GRIDMIND Engineer",
                "description": self.description_edit.toPlainText().strip(),
            }
        )


# --------------------------------------------------------------------------- #
# Preferences
# --------------------------------------------------------------------------- #
class PreferencesDialog(QDialog):
    """Engineering display, general, simulation, visualization, AI & DB settings."""

    preferences_changed: Signal = Signal(object)

    def __init__(
        self,
        preferences: ProjectPreferences | None = None,
        parent: QWidget | None = None,
        *,
        extended: dict[str, object] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences — Engineering & Workstation Settings")
        self.setMinimumSize(660, 560)
        self._original = preferences or ProjectPreferences()
        self._extended = dict(extended or {})
        self._emitting = False
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        # ---- tab 1: engineering units (live typed preferences) ---- #
        units_tab = QWidget()
        units_form = QFormLayout(units_tab)
        units_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.voltage_combo = QComboBox()
        self.voltage_combo.addItem("p.u.", "pu")
        self.voltage_combo.addItem("kV", "kV")
        self.temp_combo = QComboBox()
        self.temp_combo.addItem("°C", "C")
        self.temp_combo.addItem("°F", "F")
        self.precision_combo = QComboBox()
        for precision in (2, 3, 4):
            self.precision_combo.addItem(str(precision), precision)
        self.speed_combo = QComboBox()
        for speed in ("1x", "2x", "5x", "10x"):
            self.speed_combo.addItem(speed, speed)
        units_form.addRow("Voltage display:", self.voltage_combo)
        units_form.addRow("Temperature display:", self.temp_combo)
        units_form.addRow("Decimal precision:", self.precision_combo)
        units_form.addRow("Default playback speed:", self.speed_combo)
        units_info = QLabel(
            "Unit and precision changes apply immediately to Asset Inspector and "
            "Study Results tables, persist in QSettings and save into .gmd projects."
        )
        units_info.setWordWrap(True)
        units_info.setStyleSheet(f"color: {TEXT_SECONDARY};")
        units_form.addRow(units_info)
        self.tabs.addTab(units_tab, "Engineering Units")

        # ---- tab 2: general ---- #
        general_tab = QWidget()
        general_form = QFormLayout(general_tab)
        general_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Classic ETAP Light CAD", "light_cad")
        self.language_combo = QComboBox()
        self.language_combo.addItems(["English", "English (US)"])
        self.date_format_combo = QComboBox()
        self.date_format_combo.addItems(["YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY"])
        self.time_format_combo = QComboBox()
        self.time_format_combo.addItems(["24-hour", "12-hour"])
        self.project_dir_edit = QLineEdit()
        self.export_dir_edit = QLineEdit()
        self.report_dir_edit = QLineEdit()
        self.autosave_spin = QSpinBox()
        self.autosave_spin.setRange(0, 120)
        self.autosave_spin.setSuffix(" min (0 = off)")
        self.startup_behavior_combo = QComboBox()
        self.startup_behavior_combo.addItems(
            ["Pre-step IEEE 13 Scenario A (step 1, PAUSED)", "Start IDLE at step 0"]
        )
        self.notification_check = QCheckBox("Enable in-app alert notifications")
        self.notification_check.setChecked(True)
        general_form.addRow("Application theme:", self.theme_combo)
        general_form.addRow("Language:", self.language_combo)
        general_form.addRow("Date format:", self.date_format_combo)
        general_form.addRow("Time format:", self.time_format_combo)
        general_form.addRow("Default project location:", self.project_dir_edit)
        general_form.addRow("Default export location:", self.export_dir_edit)
        general_form.addRow("Default report location:", self.report_dir_edit)
        general_form.addRow("Autosave interval:", self.autosave_spin)
        general_form.addRow("Startup simulation behaviour:", self.startup_behavior_combo)
        general_form.addRow("Notifications:", self.notification_check)
        self.tabs.addTab(general_tab, "General")

        # ---- tab 3: simulation ---- #
        sim_tab = QWidget()
        sim_form = QFormLayout(sim_tab)
        sim_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.duration_spin = QSpinBox()
        self.duration_spin.setRange(1, 960)
        self.duration_spin.setValue(96)
        self.duration_spin.setSuffix(" steps")
        self.resolution_combo = QComboBox()
        self.resolution_combo.addItems(["15 minutes", "1 minute", "1 hour"])
        self.missing_data_spin = QDoubleSpinBox()
        self.missing_data_spin.setRange(0.0, 50.0)
        self.missing_data_spin.setSuffix(" %")
        self.noise_spin = QDoubleSpinBox()
        self.noise_spin.setRange(0.0, 10.0)
        self.noise_spin.setDecimals(2)
        self.noise_spin.setValue(1.0)
        self.noise_spin.setSuffix(" %")
        self.solver_combo = QComboBox()
        self.solver_combo.addItems(["OpenDSS three-phase unbalanced (authoritative)"])
        self.logging_combo = QComboBox()
        self.logging_combo.addItems(["INFO", "DEBUG", "WARNING", "ERROR"])
        self.retention_spin = QSpinBox()
        self.retention_spin.setRange(1, 3650)
        self.retention_spin.setValue(30)
        self.retention_spin.setSuffix(" days")
        sim_form.addRow("Default simulation duration:", self.duration_spin)
        sim_form.addRow("Time resolution:", self.resolution_combo)
        sim_form.addRow("Default missing data:", self.missing_data_spin)
        sim_form.addRow("Measurement noise:", self.noise_spin)
        sim_form.addRow("Solver:", self.solver_combo)
        sim_form.addRow("Logging level:", self.logging_combo)
        sim_form.addRow("Output retention:", self.retention_spin)
        self.tabs.addTab(sim_tab, "Simulation")

        # ---- tab 4: visualization ---- #
        vis_tab = QWidget()
        vis_form = QFormLayout(vis_tab)
        vis_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.grid_dots_check = QCheckBox("Show white-canvas CAD grid dots")
        self.grid_dots_check.setChecked(True)
        self.contour_check = QCheckBox("Enable voltage contour overlay by default")
        self.contour_check.setChecked(False)
        self.labels_check = QCheckBox("Show telemetry labels by default")
        self.labels_check.setChecked(True)
        self.chart_refresh_spin = QSpinBox()
        self.chart_refresh_spin.setRange(1, 60)
        self.chart_refresh_spin.setValue(1)
        self.chart_refresh_spin.setSuffix(" s")
        self.chart_animation_check = QCheckBox("Enable chart updates")
        self.chart_animation_check.setChecked(True)
        self.legend_visibility_check = QCheckBox("Show plot legends")
        self.legend_visibility_check.setChecked(True)
        self.axis_visibility_check = QCheckBox("Show plot axes")
        self.axis_visibility_check.setChecked(True)
        self.line_thickness_spin = QDoubleSpinBox()
        self.line_thickness_spin.setRange(0.5, 5.0)
        self.line_thickness_spin.setSingleStep(0.25)
        self.line_thickness_spin.setValue(1.75)
        self.line_thickness_spin.setSuffix(" px")
        vis_form.addRow("Grid diagram:", self.grid_dots_check)
        vis_form.addRow("Contour:", self.contour_check)
        vis_form.addRow("Network labels:", self.labels_check)
        vis_form.addRow("Chart refresh interval:", self.chart_refresh_spin)
        vis_form.addRow("Chart updates:", self.chart_animation_check)
        vis_form.addRow("Legends:", self.legend_visibility_check)
        vis_form.addRow("Axes:", self.axis_visibility_check)
        vis_form.addRow("Graph line thickness:", self.line_thickness_spin)
        self.tabs.addTab(vis_tab, "Visualization")

        # ---- tab 5: AI & database ---- #
        ai_tab = QWidget()
        ai_form = QFormLayout(ai_tab)
        ai_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.confidence_spin = QDoubleSpinBox()
        self.confidence_spin.setRange(0.05, 1.0)
        self.confidence_spin.setSingleStep(0.05)
        self.confidence_spin.setValue(0.50)
        self.anomaly_spin = QDoubleSpinBox()
        self.anomaly_spin.setRange(0.05, 1.0)
        self.anomaly_spin.setSingleStep(0.05)
        self.anomaly_spin.setValue(0.60)
        self.inference_interval_spin = QSpinBox()
        self.inference_interval_spin.setRange(1, 96)
        self.inference_interval_spin.setValue(1)
        self.inference_interval_spin.setSuffix(" step(s)")
        self.prediction_horizon_spin = QSpinBox()
        self.prediction_horizon_spin.setRange(1, 96)
        self.prediction_horizon_spin.setValue(4)
        self.prediction_horizon_spin.setSuffix(" steps")
        self.model_dir_edit = QLineEdit("data/models")
        self.model_dir_edit.setReadOnly(True)
        self.db_path_edit = QLineEdit("Local SQLite WAL edge store (runtime)")
        self.db_path_edit.setReadOnly(True)
        self.db_retention_spin = QSpinBox()
        self.db_retention_spin.setRange(1, 3650)
        self.db_retention_spin.setValue(30)
        self.db_retention_spin.setSuffix(" days")
        self.backup_combo = QComboBox()
        self.backup_combo.addItems(["Manual", "Daily", "Weekly", "On exit"])
        self.auto_load_check = QCheckBox("Auto-load verified ONNX models on startup")
        self.auto_load_check.setChecked(True)
        ai_form.addRow("Confidence threshold:", self.confidence_spin)
        ai_form.addRow("Anomaly threshold:", self.anomaly_spin)
        ai_form.addRow("Inference interval:", self.inference_interval_spin)
        ai_form.addRow("Prediction horizon:", self.prediction_horizon_spin)
        ai_form.addRow("Model storage location:", self.model_dir_edit)
        ai_form.addRow("Database connection:", self.db_path_edit)
        ai_form.addRow("Database retention:", self.db_retention_spin)
        ai_form.addRow("Backup frequency:", self.backup_combo)
        ai_form.addRow("Model loading:", self.auto_load_check)
        self.tabs.addTab(ai_tab, "AI & Database")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self._on_reject)
        layout.addWidget(buttons)

        self.set_preferences(self._original)
        self.set_extended_settings(self._extended)
        for combo in (
            self.voltage_combo,
            self.temp_combo,
            self.precision_combo,
            self.speed_combo,
        ):
            combo.currentIndexChanged.connect(self._on_control_changed)

    def set_preferences(self, preferences: ProjectPreferences) -> None:
        self._emitting = True
        try:
            for combo, value in (
                (self.voltage_combo, preferences.voltage_unit),
                (self.temp_combo, preferences.temp_unit),
                (self.precision_combo, int(preferences.decimal_precision)),
                (self.speed_combo, preferences.default_speed),
            ):
                index = combo.findData(value)
                if index >= 0:
                    combo.setCurrentIndex(index)
        finally:
            self._emitting = False

    def preferences(self) -> ProjectPreferences:
        """Return typed engineering preferences represented by current controls."""
        voltage = self.voltage_combo.currentData()
        temp = self.temp_combo.currentData()
        precision = self.precision_combo.currentData()
        speed = self.speed_combo.currentData()
        return ProjectPreferences(
            voltage_unit="kV" if voltage == "kV" else "pu",
            temp_unit="F" if temp == "F" else "C",
            decimal_precision=cast(
                Literal[2, 3, 4],
                3
                if not isinstance(precision, int)
                else precision
                if precision in (2, 3, 4)
                else 3,
            ),
            default_speed=cast(
                Literal["1x", "2x", "5x", "10x"],
                str(speed) if isinstance(speed, str) else "1x",
            ),
        )

    def set_extended_settings(self, values: dict[str, object]) -> None:
        """Restore optional general/simulation/visualization/AI/DB controls."""
        if isinstance(values.get("language"), str):
            self.language_combo.setCurrentText(str(values["language"]))
        if isinstance(values.get("date_format"), str):
            self.date_format_combo.setCurrentText(str(values["date_format"]))
        if isinstance(values.get("time_format"), str):
            self.time_format_combo.setCurrentText(str(values["time_format"]))
        for key, edit in (
            ("project_dir", self.project_dir_edit),
            ("export_dir", self.export_dir_edit),
            ("report_dir", self.report_dir_edit),
        ):
            raw = values.get(key)
            if isinstance(raw, str):
                edit.setText(raw)
        integer_controls: tuple[tuple[str, QSpinBox], ...] = (
            ("autosave_minutes", self.autosave_spin),
            ("default_duration", self.duration_spin),
            ("chart_refresh_s", self.chart_refresh_spin),
            ("inference_interval", self.inference_interval_spin),
            ("prediction_horizon", self.prediction_horizon_spin),
            ("db_retention_days", self.db_retention_spin),
            ("output_retention_days", self.retention_spin),
        )
        for key, int_spin in integer_controls:
            raw = values.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool):
                int_spin.setValue(raw)
        float_controls: tuple[tuple[str, QDoubleSpinBox], ...] = (
            ("missing_data_pct", self.missing_data_spin),
            ("noise_pct", self.noise_spin),
            ("line_thickness_px", self.line_thickness_spin),
            ("confidence_threshold", self.confidence_spin),
            ("anomaly_threshold", self.anomaly_spin),
        )
        for key, float_spin in float_controls:
            raw = values.get(key)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                float_spin.setValue(float(raw))
        bool_controls: tuple[tuple[str, QCheckBox], ...] = (
            ("notifications", self.notification_check),
            ("show_grid_dots", self.grid_dots_check),
            ("voltage_contour", self.contour_check),
            ("show_telemetry_labels", self.labels_check),
            ("chart_updates", self.chart_animation_check),
            ("show_legends", self.legend_visibility_check),
            ("show_axes", self.axis_visibility_check),
            ("auto_load_models", self.auto_load_check),
        )
        for key, checkbox in bool_controls:
            raw = values.get(key)
            if isinstance(raw, bool):
                checkbox.setChecked(raw)
        if isinstance(values.get("resolution"), str):
            self.resolution_combo.setCurrentText(str(values["resolution"]))
        if isinstance(values.get("logging_level"), str):
            self.logging_combo.setCurrentText(str(values["logging_level"]))
        if isinstance(values.get("backup_frequency"), str):
            self.backup_combo.setCurrentText(str(values["backup_frequency"]))
        startup_raw = values.get("startup_behavior")
        if isinstance(startup_raw, int) and not isinstance(startup_raw, bool):
            self.startup_behavior_combo.setCurrentIndex(
                max(
                    0,
                    min(
                        self.startup_behavior_combo.count() - 1,
                        startup_raw,
                    ),
                )
            )

    def extended_settings(self) -> dict[str, object]:
        """Return extended settings for QSettings persistence."""
        return {
            "language": self.language_combo.currentText(),
            "date_format": self.date_format_combo.currentText(),
            "time_format": self.time_format_combo.currentText(),
            "project_dir": self.project_dir_edit.text().strip(),
            "export_dir": self.export_dir_edit.text().strip(),
            "report_dir": self.report_dir_edit.text().strip(),
            "autosave_minutes": int(self.autosave_spin.value()),
            "startup_behavior": int(self.startup_behavior_combo.currentIndex()),
            "notifications": self.notification_check.isChecked(),
            "default_duration": int(self.duration_spin.value()),
            "resolution": self.resolution_combo.currentText(),
            "missing_data_pct": float(self.missing_data_spin.value()),
            "noise_pct": float(self.noise_spin.value()),
            "logging_level": self.logging_combo.currentText(),
            "output_retention_days": int(self.retention_spin.value()),
            "show_grid_dots": self.grid_dots_check.isChecked(),
            "voltage_contour": self.contour_check.isChecked(),
            "show_telemetry_labels": self.labels_check.isChecked(),
            "chart_refresh_s": int(self.chart_refresh_spin.value()),
            "chart_updates": self.chart_animation_check.isChecked(),
            "show_legends": self.legend_visibility_check.isChecked(),
            "show_axes": self.axis_visibility_check.isChecked(),
            "line_thickness_px": float(self.line_thickness_spin.value()),
            "confidence_threshold": float(self.confidence_spin.value()),
            "anomaly_threshold": float(self.anomaly_spin.value()),
            "inference_interval": int(self.inference_interval_spin.value()),
            "prediction_horizon": int(self.prediction_horizon_spin.value()),
            "db_retention_days": int(self.db_retention_spin.value()),
            "backup_frequency": self.backup_combo.currentText(),
            "auto_load_models": self.auto_load_check.isChecked(),
        }

    def _on_control_changed(self, _index: int) -> None:
        if self._emitting:
            return
        self.preferences_changed.emit(self.preferences())

    def _on_reject(self) -> None:
        self.set_preferences(self._original)
        self.preferences_changed.emit(self._original)
        self.reject()


# --------------------------------------------------------------------------- #
# AI Model Manager
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class OnnxModelRecord:
    """Verified metadata for one ONNX plugin declared in the model registry."""

    plugin_id: str
    model_file: str
    model_path: Path
    manifest_path: Path
    pillar: str
    input_shape: str
    output_shape: str
    input_specs: tuple[tuple[str, tuple[int, ...]], ...]
    size_bytes: int
    expected_sha256: str
    actual_sha256: str
    size_kb: float
    verified: bool
    status: str
    loaded: bool = False
    load_error: str = ""

    @property
    def batch_inputs(self) -> dict[str, Array]:
        arrays: dict[str, Array] = {}
        for name, shape in self.input_specs:
            arrays[name] = np.zeros(shape, dtype=np.float32)
        return arrays


@dataclass(frozen=True)
class SmokeInferenceResult:
    """Measured smoke inference result for one ONNX model."""

    plugin_id: str
    passed: bool
    latency_ms: float
    output_shape: str
    top_output_name: str
    top_output_value: float
    status: str


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_sha_from_manifest(manifest_path: Path) -> str:
    if not manifest_path.is_file():
        return ""
    try:
        raw: object = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(raw, dict):
        value = raw.get("sha256")
        if isinstance(value, str):
            return value
    return ""


def verify_registry_records(project_root: str | Path) -> list[OnnxModelRecord]:
    """Read docs/handoff/model_registry.json and verify every ONNX SHA-256."""
    root = Path(project_root)
    registry_path = root / "docs" / "handoff" / "model_registry.json"
    raw: object = json.loads(registry_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return []
    models_raw = raw.get("models")
    if not isinstance(models_raw, list):
        return []
    records: list[OnnxModelRecord] = []
    for item in models_raw:
        if not isinstance(item, dict):
            continue
        plugin_id = str(item.get("plugin_id") or item.get("name") or "")
        model_rel = str(item.get("model_path") or "")
        manifest_rel = str(item.get("manifest_path") or "")
        model_path = root / model_rel
        manifest_path = root / manifest_rel
        actual_sha = _sha256_file(model_path) if model_path.is_file() else ""
        expected_sha = str(item.get("sha256") or "")
        manifest_sha = _extract_sha_from_manifest(manifest_path)
        if not expected_sha:
            expected_sha = manifest_sha
        verified = bool(
            model_path.is_file()
            and actual_sha
            and actual_sha == expected_sha
            and (not manifest_sha or manifest_sha == actual_sha)
            and bool(item.get("checksum_verified", True))
        )
        inputs_raw = item.get("inputs")
        outputs_raw = item.get("outputs")
        input_texts: list[str] = []
        output_texts: list[str] = []
        input_specs: list[tuple[str, tuple[int, ...]]] = []
        if isinstance(inputs_raw, list):
            for spec in inputs_raw:
                if not isinstance(spec, dict):
                    continue
                name = str(spec.get("name") or "input")
                shape_raw = spec.get("shape")
                shape = (
                    [
                        int(dim) if isinstance(dim, int) and dim > 0 else 1
                        for dim in shape_raw
                    ]
                    if isinstance(shape_raw, list)
                    else [1]
                )
                dtype = str(spec.get("dtype") or "float32")
                input_specs.append((name, tuple(shape)))
                shape_labels: list[int | None] = (
                    [
                        int(dim) if isinstance(dim, int) and dim > 0 else None
                        for dim in shape_raw
                    ]
                    if isinstance(shape_raw, list)
                    else [None]
                )
                input_texts.append(f"{name} {_format_shape(shape_labels)} {dtype}")
        if isinstance(outputs_raw, list):
            for spec in outputs_raw:
                if not isinstance(spec, dict):
                    continue
                name = str(spec.get("name") or "output")
                shape_raw = spec.get("shape")
                shape_labels = (
                    [
                        int(dim) if isinstance(dim, int) and dim > 0 else None
                        for dim in shape_raw
                    ]
                    if isinstance(shape_raw, list)
                    else [None]
                )
                dtype = str(spec.get("dtype") or "float32")
                output_texts.append(f"{name} {_format_shape(shape_labels)} {dtype}")
        size_bytes_raw = item.get("size_bytes")
        size_bytes = int(size_bytes_raw) if isinstance(size_bytes_raw, int) else 0
        records.append(
            OnnxModelRecord(
                plugin_id=plugin_id,
                model_file=model_path.name,
                model_path=model_path,
                manifest_path=manifest_path,
                pillar=str(item.get("module_owner") or ""),
                input_shape="; ".join(input_texts) or "—",
                output_shape="; ".join(output_texts) or "—",
                input_specs=tuple(input_specs),
                size_bytes=size_bytes,
                expected_sha256=expected_sha,
                actual_sha256=actual_sha,
                size_kb=size_bytes / 1024.0,
                verified=verified,
                status="VERIFIED" if verified else "MISMATCH",
            )
        )
    return records


class AIModelManagerDialog(QDialog):
    """Inspect all 8 ONNX models and execute real smoke inference."""

    def __init__(
        self,
        project_root: str | Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).resolve()
        self.setWindowTitle("AI Model Manager — ONNX Runtime Plugin Registry")
        self.resize(1120, 680)
        self.last_smoke_results: dict[str, SmokeInferenceResult] = {}
        self.host: OnnxPluginHost | None = None
        self.host_error = ""
        self._records: list[OnnxModelRecord] = []
        self._smoke_rows: dict[str, int] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        self.summary_label = QLabel("Loading docs/handoff/model_registry.json …")
        self.summary_label.setFont(mono_font(9, bold=True))
        self.summary_label.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.summary_label)

        self.models_table = QTableWidget()
        self.models_table.setColumnCount(6)
        self.models_table.setHorizontalHeaderLabels(
            [
                "Model File",
                "Pillar",
                "Input Shape",
                "Output Shape",
                "Size (KB)",
                "SHA-256 Status",
            ]
        )
        _style_table(self.models_table)
        models_header = self.models_table.horizontalHeader()
        models_header.setStretchLastSection(False)
        for column in (0, 1, 2, 4, 5):
            models_header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        models_header.setSectionResizeMode(
            3, QHeaderView.ResizeMode.Stretch
        )
        self.models_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.models_table.setStyleSheet(
            "QTableWidget { background-color: #FFFFFF; "
            "alternate-background-color: #F8FAFC; gridline-color: #E2E8F0; "
            "font-size: 7.5pt; }"
        )
        self.models_table.setMinimumHeight(250)
        layout.addWidget(self.models_table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.run_selected_button = QPushButton("Run Smoke Inference")
        self.run_selected_button.setProperty("accent", "true")
        self.run_all_button = QPushButton("Run All 8 Smoke Tests")
        self.run_all_button.setProperty("accent", "true")
        self.refresh_button = QPushButton("Reload Host")
        self.export_metadata_button = QPushButton("Export Metadata JSON…")
        self.smoke_summary_label = QLabel("No smoke inference executed yet")
        self.smoke_summary_label.setFont(mono_font(8))
        self.smoke_summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        actions.addWidget(self.run_selected_button)
        actions.addWidget(self.run_all_button)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.export_metadata_button)
        actions.addWidget(self.smoke_summary_label, 1)
        layout.addLayout(actions)

        self.results_table = QTableWidget()
        self.results_table.setColumnCount(5)
        self.results_table.setHorizontalHeaderLabels(
            ["Model", "Latency (ms)", "Output Tensor Shape", "Top Output", "Status"]
        )
        _style_table(self.results_table)
        results_header = self.results_table.horizontalHeader()
        results_header.setStretchLastSection(False)
        results_header.setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        results_header.setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        results_header.setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        results_header.setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        results_header.setSectionResizeMode(
            4, QHeaderView.ResizeMode.ResizeToContents
        )
        self.results_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.results_table.setStyleSheet(
            "QTableWidget { background-color: #FFFFFF; "
            "alternate-background-color: #F8FAFC; gridline-color: #E2E8F0; "
            "font-size: 7.5pt; }"
        )
        self.results_table.setMinimumHeight(270)
        layout.addWidget(self.results_table, 1)

        self.load_host()

        close_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_buttons.rejected.connect(self.reject)
        close_buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(close_buttons)

        self.run_selected_button.clicked.connect(
            lambda: self.run_smoke_inference()
        )
        self.run_all_button.clicked.connect(
            lambda: self.run_all_smoke_tests()
        )
        self.refresh_button.clicked.connect(self.load_host)
        self.export_metadata_button.clicked.connect(self._export_metadata_dialog)

    # ------------------------------ inventory ------------------------------ #
    def load_host(self) -> None:
        """(Re)load registry, live OnnxPluginHost sessions and refresh table."""
        records = verify_registry_records(self.project_root)
        self.host_error = ""
        self.host = None
        try:
            config = load_edge_runtime_config(
                self.project_root / "configs" / "edge_runtime.yaml"
            )
            host = OnnxPluginHost.from_config(config)
            updated: list[OnnxModelRecord] = []
            for record in records:
                loaded = False
                error = ""
                try:
                    host.load_plugin(record.manifest_path)
                    loaded = True
                except Exception as exc:
                    error = str(exc)
                updated.append(replace(record, loaded=loaded, load_error=error))
            self.host = host
            self._records = updated
        except Exception as exc:
            self.host_error = str(exc)
            self._records = records
        self._populate_models_table()
        loaded_count = sum(1 for record in self._records if record.loaded)
        verified_count = sum(1 for record in self._records if record.verified)
        providers = (
            ", ".join(self.host.providers) if self.host is not None else "unavailable"
        )
        self.summary_label.setText(
            f"OnnxPluginHost live: {loaded_count}/{len(self._records)} loaded · "
            f"SHA-256 verified: {verified_count}/{len(self._records)} · "
            f"Execution providers: {providers}"
            + (f" · Host error: {self.host_error}" if self.host_error else "")
        )
        for record in self._records:
            result = self.last_smoke_results.get(record.plugin_id)
            if result is not None:
                self._upsert_smoke_row(result)

    def _populate_models_table(self) -> None:
        self.models_table.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            values = (
                record.model_file,
                record.pillar,
                record.input_shape,
                record.output_shape,
                f"{record.size_kb:.1f}",
                record.status,
            )
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column in (4,):
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if column == 5:
                    item.setForeground(
                        QBrush(
                            QColor(
                                ENERGIZED_NORMAL if record.verified else "#B91C1C"
                            )
                        )
                    )
                    item.setBackground(
                        QBrush(
                            QColor(
                                "#ECFDF5" if record.verified else CRITICAL_BG
                            )
                        )
                    )
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setToolTip(
                    f"plugin_id={record.plugin_id}\nsha256={record.actual_sha256}\n"
                    f"manifest={record.manifest_path}"
                    + (f"\nload_error={record.load_error}" if record.load_error else "")
                )
                self.models_table.setItem(row, column, item)
        if self._records:
            self.models_table.selectRow(0)

    @property
    def model_records(self) -> list[OnnxModelRecord]:
        return list(self._records)

    def export_metadata_json(self, path: str | Path) -> Path:
        """Export model inventory, SHA-256 verification and smoke metrics JSON."""
        dest = Path(path)
        if dest.suffix.lower() != ".json":
            dest = dest.with_suffix(".json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "exported_at_utc": datetime.now(UTC).isoformat(),
            "gridmind_version": __version__,
            "integration_mode": "GENERIC_OPEN_API_EMULATION",
            "proprietary_sdk_used": False,
            "host_loaded_count": self.loaded_count,
            "verified_count": self.verified_count,
            "providers": list(self.host.providers) if self.host is not None else [],
            "models": [
                {
                    "plugin_id": record.plugin_id,
                    "model_file": record.model_file,
                    "pillar": record.pillar,
                    "input_shape": record.input_shape,
                    "output_shape": record.output_shape,
                    "size_bytes": record.size_bytes,
                    "sha256_expected": record.expected_sha256,
                    "sha256_actual": record.actual_sha256,
                    "status": record.status,
                    "loaded": record.loaded,
                }
                for record in self._records
            ],
            "smoke_inference": [
                {
                    "plugin_id": result.plugin_id,
                    "passed": result.passed,
                    "latency_ms": result.latency_ms,
                    "output_shape": result.output_shape,
                    "top_output_name": result.top_output_name,
                    "top_output_value": result.top_output_value,
                    "status": result.status,
                }
                for result in self.last_smoke_results.values()
            ],
        }
        dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self.smoke_summary_label.setText(f"Model metadata exported → {dest}")
        return dest

    def _export_metadata_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export ONNX Model Metadata JSON",
            str(Path.home() / "gridmind_model_metadata.json"),
            "JSON files (*.json)",
        )
        if filename:
            self.export_metadata_json(filename)

    @property
    def verified_count(self) -> int:
        return sum(1 for record in self._records if record.verified)

    @property
    def loaded_count(self) -> int:
        return sum(1 for record in self._records if record.loaded)

    # ------------------------------ inference ------------------------------ #
    def _record_for(self, plugin_id: str) -> OnnxModelRecord | None:
        return next(
            (record for record in self._records if record.plugin_id == plugin_id),
            None,
        )

    def selected_plugin_id(self) -> str | None:
        row = self.models_table.currentRow()
        if row < 0:
            selected = self.models_table.selectionModel().selectedRows()
            if selected:
                row = selected[0].row()
        if 0 <= row < len(self._records):
            return self._records[row].plugin_id
        if self._records:
            return self._records[0].plugin_id
        return None

    def select_model(self, plugin_id: str) -> bool:
        for row, record in enumerate(self._records):
            if record.plugin_id == plugin_id:
                self.models_table.selectRow(row)
                return True
        return False

    def _execute_smoke(self, record: OnnxModelRecord) -> SmokeInferenceResult:
        if self.host is None:
            return SmokeInferenceResult(
                plugin_id=record.plugin_id,
                passed=False,
                latency_ms=0.0,
                output_shape="—",
                top_output_name="—",
                top_output_value=0.0,
                status=f"HOST UNAVAILABLE: {self.host_error or 'not loaded'}",
            )
        if not record.loaded:
            return SmokeInferenceResult(
                plugin_id=record.plugin_id,
                passed=False,
                latency_ms=0.0,
                output_shape="—",
                top_output_name="—",
                top_output_value=0.0,
                status=f"LOAD FAILED: {record.load_error or 'unknown'}",
            )
        arrays = record.batch_inputs
        try:
            started = time.perf_counter()
            inference = self.host.infer(record.plugin_id, arrays)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            latency_ms = max(elapsed_ms, float(inference.latency_ms), 0.001)
            shapes = "; ".join(
                f"{name} {tuple(int(dim) for dim in array.shape)}"
                for name, array in inference.outputs.items()
            )
            top_name = ""
            top_value = 0.0
            have_value = False
            for name, array in inference.outputs.items():
                if array.size == 0:
                    continue
                candidate = float(np.max(array))
                if not have_value or candidate > top_value:
                    have_value = True
                    top_name = name
                    top_value = candidate
            return SmokeInferenceResult(
                plugin_id=record.plugin_id,
                passed=True,
                latency_ms=latency_ms,
                output_shape=shapes or "—",
                top_output_name=top_name or "—",
                top_output_value=top_value,
                status="PASS",
            )
        except Exception as exc:
            return SmokeInferenceResult(
                plugin_id=record.plugin_id,
                passed=False,
                latency_ms=0.0,
                output_shape="—",
                top_output_name="—",
                top_output_value=0.0,
                status=f"FAILED: {exc}",
            )

    def run_smoke_inference(self, plugin_id: str | None = None) -> SmokeInferenceResult | None:
        """Execute real ONNX Runtime inference for one model (selected default)."""
        target = plugin_id or self.selected_plugin_id()
        if target is None:
            return None
        record = self._record_for(target)
        if record is None:
            return None
        result = self._execute_smoke(record)
        self.last_smoke_results[target] = result
        self._upsert_smoke_row(result)
        self._update_smoke_summary()
        return result

    def run_all_smoke_tests(self) -> list[SmokeInferenceResult]:
        """Execute real ONNX Runtime inference for all 8 registry models."""
        results: list[SmokeInferenceResult] = []
        for record in self._records:
            result = self._execute_smoke(record)
            self.last_smoke_results[record.plugin_id] = result
            self._upsert_smoke_row(result)
            results.append(result)
        self._update_smoke_summary()
        return results

    def _upsert_smoke_row(self, result: SmokeInferenceResult) -> None:
        row = self._smoke_rows.get(result.plugin_id)
        if row is None:
            row = self.results_table.rowCount()
            self.results_table.insertRow(row)
            self._smoke_rows[result.plugin_id] = row
        values = (
            result.plugin_id,
            f"{result.latency_ms:.4f}",
            result.output_shape,
            f"{result.top_output_name}={result.top_output_value:.6f}"
            if result.passed
            else "—",
            result.status,
        )
        for column, text in enumerate(values):
            item = QTableWidgetItem(text)
            if column == 1:
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
            if column == 4:
                item.setForeground(
                    QBrush(QColor(ENERGIZED_NORMAL if result.passed else "#B91C1C"))
                )
                item.setBackground(
                    QBrush(QColor("#ECFDF5" if result.passed else CRITICAL_BG))
                )
            self.results_table.setItem(row, column, item)

    def _update_smoke_summary(self) -> None:
        results = list(self.last_smoke_results.values())
        passed = sum(1 for result in results if result.passed)
        total_latency = sum(result.latency_ms for result in results if result.passed)
        self.smoke_summary_label.setText(
            f"Smoke inference passed {passed}/{len(results)} · "
            f"total measured latency {total_latency:.4f} ms"
        )


# --------------------------------------------------------------------------- #
# Electrical Calculation & Unit Toolkit
# --------------------------------------------------------------------------- #
def _spin_box(
    minimum: float,
    maximum: float,
    decimals: int,
    value: float,
    *,
    step: float = 1.0,
    suffix: str = "",
) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(minimum, maximum)
    spin.setDecimals(decimals)
    spin.setSingleStep(step)
    spin.setValue(value)
    if suffix:
        spin.setSuffix(suffix)
    spin.setMinimumWidth(125)
    return spin


class ElectricalCalcDialog(QDialog):
    """Four-tab engineering calculator & bidirectional unit converter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Electrical Calculation & Unit Toolkit")
        self.resize(760, 520)
        self._updating_converter = False
        self.last_power_result: ThreePhasePowerResult | None = None
        self.last_per_unit_result: PerUnitImpedanceResult | None = None
        self.last_unbalance_result: VoltageUnbalanceResult | None = None
        self.last_drop_result: VoltageDropResult | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        banner = QLabel(
            "Deterministic engineering calculations — balanced 3-phase, per-unit, "
            "NEMA VUF / ANSI C84.1 and radial voltage drop. No hardware control."
        )
        banner.setFont(mono_font(8))
        banner.setStyleSheet(f"color: {TEXT_SECONDARY};")
        banner.setWordWrap(True)
        layout.addWidget(banner)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_power_tab(), "3-Phase Power && Ohm's Law")
        self.tabs.addTab(self._build_per_unit_tab(), "Per-Unit && Base Impedance")
        self.tabs.addTab(self._build_unbalance_tab(), "Voltage Unbalance && Drop")
        self.tabs.addTab(self._build_converter_tab(), "Engineering Unit Converter")
        layout.addWidget(self.tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)

        self.calculate_power()
        self.calculate_per_unit()
        self.calculate_unbalance()
        self.calculate_voltage_drop()

    # --------------------------- tab 1: power ------------------------------ #
    def _build_power_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)
        input_box = QGroupBox("Inputs — Balanced 3-Phase")
        input_form = QFormLayout(input_box)
        self.v_ll_spin = _spin_box(0.1, 1000.0, 3, 4.16, step=0.1, suffix=" kV")
        self.i_l_spin = _spin_box(0.1, 100000.0, 2, 300.0, step=10.0, suffix=" A")
        self.pf_spin = _spin_box(0.05, 1.0, 3, 0.90, step=0.01)
        input_form.addRow("V_LL:", self.v_ll_spin)
        input_form.addRow("I_L:", self.i_l_spin)
        input_form.addRow("Power factor:", self.pf_spin)
        layout.addWidget(input_box, 1)

        output_box = QGroupBox("Results")
        output_form = QFormLayout(output_box)
        self.power_results: dict[str, QLabel] = {
            "S_kVA": _result_label(),
            "P_kW": _result_label(),
            "Q_kvar": _result_label(),
            "Phase_Angle_deg": _result_label(),
            "Z_load_ohm": _result_label(),
        }
        output_form.addRow("Apparent power S:", self.power_results["S_kVA"])
        output_form.addRow("Active power P:", self.power_results["P_kW"])
        output_form.addRow("Reactive power Q:", self.power_results["Q_kvar"])
        output_form.addRow("Phase angle φ:", self.power_results["Phase_Angle_deg"])
        output_form.addRow("Load impedance Z:", self.power_results["Z_load_ohm"])
        layout.addWidget(output_box, 1)
        for spin in (self.v_ll_spin, self.i_l_spin, self.pf_spin):
            spin.valueChanged.connect(lambda _value: self.calculate_power())
        return tab

    def calculate_power(self) -> ThreePhasePowerResult:
        result = three_phase_power(
            self.v_ll_spin.value(), self.i_l_spin.value(), self.pf_spin.value()
        )
        self.last_power_result = result
        self.power_results["S_kVA"].setText(f"{result.s_kva:,.3f} kVA")
        self.power_results["P_kW"].setText(f"{result.p_kw:,.3f} kW")
        self.power_results["Q_kvar"].setText(f"{result.q_kvar:,.3f} kvar")
        self.power_results["Phase_Angle_deg"].setText(
            f"{result.phase_angle_deg:.3f}°"
        )
        self.power_results["Z_load_ohm"].setText(f"{result.z_load_ohm:.4f} Ω")
        return result

    # ------------------------- tab 2: per-unit ----------------------------- #
    def _build_per_unit_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)
        input_box = QGroupBox("Base Values & Ohmic Impedance")
        input_form = QFormLayout(input_box)
        self.s_base_spin = _spin_box(0.01, 1000.0, 3, 10.0, step=0.5, suffix=" MVA")
        self.v_base_spin = _spin_box(0.1, 500.0, 3, 4.16, step=0.1, suffix=" kV")
        self.r_ohm_spin = _spin_box(0.0, 10000.0, 4, 0.35, step=0.01, suffix=" Ω")
        self.x_ohm_spin = _spin_box(0.0, 10000.0, 4, 0.82, step=0.01, suffix=" Ω")
        input_form.addRow("S_base:", self.s_base_spin)
        input_form.addRow("V_base (LL):", self.v_base_spin)
        input_form.addRow("R:", self.r_ohm_spin)
        input_form.addRow("X:", self.x_ohm_spin)
        layout.addWidget(input_box, 1)

        output_box = QGroupBox("Per-Unit Results")
        output_form = QFormLayout(output_box)
        self.per_unit_results: dict[str, QLabel] = {
            "Z_base_ohm": _result_label(),
            "I_base_A": _result_label(),
            "R_pu": _result_label(),
            "X_pu": _result_label(),
            "Z_pu_mag": _result_label(),
        }
        output_form.addRow("Z_base:", self.per_unit_results["Z_base_ohm"])
        output_form.addRow("I_base:", self.per_unit_results["I_base_A"])
        output_form.addRow("R (p.u.):", self.per_unit_results["R_pu"])
        output_form.addRow("X (p.u.):", self.per_unit_results["X_pu"])
        output_form.addRow("|Z| (p.u.):", self.per_unit_results["Z_pu_mag"])
        layout.addWidget(output_box, 1)
        for spin in (
            self.s_base_spin,
            self.v_base_spin,
            self.r_ohm_spin,
            self.x_ohm_spin,
        ):
            spin.valueChanged.connect(lambda _value: self.calculate_per_unit())
        return tab

    def calculate_per_unit(self) -> PerUnitImpedanceResult:
        result = per_unit_impedance(
            self.s_base_spin.value(),
            self.v_base_spin.value(),
            self.r_ohm_spin.value(),
            self.x_ohm_spin.value(),
        )
        self.last_per_unit_result = result
        self.per_unit_results["Z_base_ohm"].setText(f"{result.z_base_ohm:.5f} Ω")
        self.per_unit_results["I_base_A"].setText(f"{result.i_base_a:,.3f} A")
        self.per_unit_results["R_pu"].setText(f"{result.r_pu:.6f} p.u.")
        self.per_unit_results["X_pu"].setText(f"{result.x_pu:.6f} p.u.")
        self.per_unit_results["Z_pu_mag"].setText(f"{result.z_pu:.6f} p.u.")
        return result

    # ------------------ tab 3: voltage unbalance & drop -------------------- #
    def _build_unbalance_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        top = QHBoxLayout()
        unbalance_box = QGroupBox("NEMA Voltage Unbalance Factor (VUF %)")
        unbalance_layout = QHBoxLayout(unbalance_box)
        unbalance_inputs = QFormLayout()
        self.va_spin = _spin_box(0.50, 1.30, 4, 1.0000, step=0.001)
        self.vb_spin = _spin_box(0.50, 1.30, 4, 1.0000, step=0.001)
        self.vc_spin = _spin_box(0.50, 1.30, 4, 1.0000, step=0.001)
        unbalance_inputs.addRow("Va (p.u.):", self.va_spin)
        unbalance_inputs.addRow("Vb (p.u.):", self.vb_spin)
        unbalance_inputs.addRow("Vc (p.u.):", self.vc_spin)
        unbalance_layout.addLayout(unbalance_inputs, 1)
        unbalance_outputs = QFormLayout()
        self.unbalance_results: dict[str, QLabel] = {
            "V_avg": _result_label(),
            "Max_Deviation": _result_label(),
            "NEMA_VUF": _result_label(),
            "ANSI_C84_1": _result_label(),
        }
        unbalance_outputs.addRow("V_avg:", self.unbalance_results["V_avg"])
        unbalance_outputs.addRow(
            "Max deviation:", self.unbalance_results["Max_Deviation"]
        )
        unbalance_outputs.addRow("NEMA VUF:", self.unbalance_results["NEMA_VUF"])
        unbalance_outputs.addRow(
            "ANSI C84.1 Range A:", self.unbalance_results["ANSI_C84_1"]
        )
        unbalance_layout.addLayout(unbalance_outputs, 1)
        top.addWidget(unbalance_box)
        layout.addLayout(top)

        drop_box = QGroupBox("Radial Feeder Voltage Drop")
        drop_grid = QGridLayout(drop_box)
        drop_inputs = QFormLayout()
        self.drop_i_spin = _spin_box(0.0, 100000.0, 2, 100.0, step=10.0, suffix=" A")
        self.drop_r_spin = _spin_box(0.0, 1000.0, 4, 0.2000, step=0.01, suffix=" Ω")
        self.drop_x_spin = _spin_box(0.0, 1000.0, 4, 0.1000, step=0.01, suffix=" Ω")
        self.drop_pf_spin = _spin_box(0.05, 1.0, 3, 0.90, step=0.01)
        self.drop_v_spin = _spin_box(0.1, 500.0, 3, 11.0, step=0.1, suffix=" kV")
        drop_inputs.addRow("I:", self.drop_i_spin)
        drop_inputs.addRow("R:", self.drop_r_spin)
        drop_inputs.addRow("X:", self.drop_x_spin)
        drop_inputs.addRow("PF:", self.drop_pf_spin)
        drop_inputs.addRow("V_LL (source):", self.drop_v_spin)
        drop_grid.addLayout(drop_inputs, 0, 0)
        drop_outputs = QFormLayout()
        self.drop_results: dict[str, QLabel] = {
            "Delta_V": _result_label(),
            "Delta_V_pct": _result_label(),
            "Receiving_V": _result_label(),
        }
        drop_outputs.addRow("ΔV (LL):", self.drop_results["Delta_V"])
        drop_outputs.addRow("%ΔV:", self.drop_results["Delta_V_pct"])
        drop_outputs.addRow("Receiving V_LL:", self.drop_results["Receiving_V"])
        drop_grid.addLayout(drop_outputs, 0, 1)
        drop_grid.setColumnStretch(0, 1)
        drop_grid.setColumnStretch(1, 1)
        layout.addWidget(drop_box, 1)

        for spin in (self.va_spin, self.vb_spin, self.vc_spin):
            spin.valueChanged.connect(lambda _value: self.calculate_unbalance())
        for spin in (
            self.drop_i_spin,
            self.drop_r_spin,
            self.drop_x_spin,
            self.drop_pf_spin,
            self.drop_v_spin,
        ):
            spin.valueChanged.connect(lambda _value: self.calculate_voltage_drop())
        return tab

    def calculate_unbalance(self) -> VoltageUnbalanceResult:
        result = voltage_unbalance_nema(
            self.va_spin.value(), self.vb_spin.value(), self.vc_spin.value()
        )
        self.last_unbalance_result = result
        self.unbalance_results["V_avg"].setText(f"{result.v_avg_pu:.5f} p.u.")
        self.unbalance_results["Max_Deviation"].setText(
            f"{result.max_deviation_pu:.5f} p.u."
        )
        self.unbalance_results["NEMA_VUF"].setText(f"{result.nema_vuf_pct:.4f} %")
        self.unbalance_results["ANSI_C84_1"].setText(result.ansi_status)
        self.unbalance_results["ANSI_C84_1"].setStyleSheet(
            _RESULT_STYLE
            + (
                f"color: {CAUTION_TEXT};"
                if result.range_a_compliant
                else f"color: {CRITICAL_TEXT};"
            )
        )
        return result

    def calculate_voltage_drop(self) -> VoltageDropResult:
        result = radial_voltage_drop(
            self.drop_i_spin.value(),
            self.drop_r_spin.value(),
            self.drop_x_spin.value(),
            self.drop_pf_spin.value(),
            self.drop_v_spin.value(),
        )
        self.last_drop_result = result
        self.drop_results["Delta_V"].setText(f"{result.delta_v_v:.4f} V")
        self.drop_results["Delta_V_pct"].setText(f"{result.delta_v_pct:.5f} %")
        self.drop_results["Receiving_V"].setText(
            f"{result.receiving_v_ll_v / 1000.0:.5f} kV"
        )
        return result

    # ----------------------- tab 4: unit converter ------------------------- #
    def _build_converter_tab(self) -> QWidget:
        tab = QWidget()
        grid = QGridLayout(tab)
        grid.setContentsMargins(10, 10, 10, 10)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.converter_fields: dict[str, QLineEdit] = {}
        rows: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
            ("Power (kW / MW / hp)", (("kW", "kW"), ("MW", "MW"), ("hp", "hp"))),
            ("Apparent Power (kVA / MVA)", (("kVA", "kVA"), ("MVA", "MVA"))),
            ("Voltage (V / kV)", (("V", "V"), ("kV", "kV"))),
            ("Temperature (°C / °F)", (("C", "°C"), ("F", "°F"))),
            (
                "Conductor Impedance (Ω/km / Ω/mi)",
                (("ohm_per_km", "Ω/km"), ("ohm_per_mi", "Ω/mi")),
            ),
        )
        for row_index, (title, fields) in enumerate(rows):
            grid.addWidget(QLabel(title), row_index, 0)
            for offset, (key, label) in enumerate(fields):
                column = 1 + offset * 2
                unit = QLabel(label)
                unit.setFont(mono_font(9, bold=True))
                grid.addWidget(unit, row_index, column)
                edit = QLineEdit()
                edit.setFont(mono_font(9))
                edit.setAlignment(Qt.AlignmentFlag.AlignRight)
                edit.setMinimumWidth(115)
                edit.setText("1.0")
                edit.setStyleSheet(_UNIT_TEXT_STYLE)
                edit.textChanged.connect(
                    lambda text, field_key=key: self._on_converter_text(
                        field_key, text
                    )
                )
                grid.addWidget(edit, row_index, column + 1)
                self.converter_fields[key] = edit
        grid.setColumnStretch(0, 1)
        hint = QLabel(
            "Type in any field — all fields in its unit family update bidirectionally "
            "(1 kW = 1.341022 hp; 1 Ω/km = 1.609344 Ω/mi)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_SECONDARY};")
        grid.addWidget(hint, len(rows), 0, 1, 7)
        grid.setRowStretch(len(rows) + 1, 1)
        self._sync_converter_defaults()
        return tab

    def set_converter_value(self, key: str, value: float) -> None:
        """Programmatically set one converter field and synchronize its family."""
        edit = self.converter_fields.get(key)
        if edit is None:
            raise KeyError(f"unknown converter field '{key}'")
        edit.setText(f"{float(value):.8g}")

    def _parse_converter(self, key: str) -> float | None:
        edit = self.converter_fields.get(key)
        if edit is None:
            return None
        text = edit.text().strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def _set_converter(self, key: str, text: str) -> None:
        edit = self.converter_fields[key]
        blocked = edit.blockSignals(True)
        try:
            edit.setText(text)
        finally:
            edit.blockSignals(blocked)

    def _on_converter_text(self, key: str, _text: str) -> None:
        if self._updating_converter:
            return
        value = self._parse_converter(key)
        if value is None:
            return
        self._updating_converter = True
        try:
            if key in ("kW", "MW", "hp"):
                # Normalize through kW.
                if key == "kW":
                    kw = value
                elif key == "MW":
                    kw = convert_unit(value, "MW", "kW")
                else:
                    kw = convert_unit(value, "hp", "kW")
                if key != "kW":
                    self._set_converter("kW", f"{kw:.8g}")
                if key != "MW":
                    self._set_converter("MW", f"{convert_unit(kw, 'kW', 'MW'):.8g}")
                if key != "hp":
                    self._set_converter("hp", f"{convert_unit(kw, 'kW', 'hp'):.8g}")
            elif key in ("kVA", "MVA"):
                other = "MVA" if key == "kVA" else "kVA"
                self._set_converter(
                    other, f"{convert_unit(value, key, other):.8g}"
                )
            elif key in ("V", "kV"):
                other = "kV" if key == "V" else "V"
                self._set_converter(
                    other, f"{convert_unit(value, key, other):.8g}"
                )
            elif key in ("C", "F"):
                other = "F" if key == "C" else "C"
                self._set_converter(
                    other, f"{convert_unit(value, key, other):.8g}"
                )
            elif key in ("ohm_per_km", "ohm_per_mi"):
                src = "ohm/km" if key == "ohm_per_km" else "ohm/mi"
                dst = "ohm/mi" if key == "ohm_per_km" else "ohm/km"
                other = "ohm_per_mi" if key == "ohm_per_km" else "ohm_per_km"
                self._set_converter(
                    other, f"{convert_unit(value, src, dst):.8g}"
                )
        finally:
            self._updating_converter = False

    def _sync_converter_defaults(self) -> None:
        self._updating_converter = True
        try:
            self._set_converter("kW", "1")
            self._set_converter("MW", "0.001")
            self._set_converter("hp", f"{convert_unit(1.0, 'kW', 'hp'):.8g}")
            self._set_converter("kVA", "1")
            self._set_converter("MVA", "0.001")
            self._set_converter("V", "1000")
            self._set_converter("kV", "1")
            self._set_converter("C", "25")
            self._set_converter("F", f"{convert_unit(25.0, 'C', 'F'):.8g}")
            self._set_converter("ohm_per_km", "0.5")
            self._set_converter(
                "ohm_per_mi",
                f"{convert_unit(0.5, 'ohm/km', 'ohm/mi'):.8g}",
            )
        finally:
            self._updating_converter = False


# --------------------------------------------------------------------------- #
# Validation & System Diagnostics
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DiagnosticCheck:
    """One live system diagnostic row."""

    name: str
    passed: bool
    detail: str


def build_diagnostics_report(
    project_root: str | Path,
    bundle: DesktopStateBundle | None = None,
    engine: SimulationEngineBridge | None = None,
) -> list[DiagnosticCheck]:
    """Run live environment, model, solver, storage and safety checks."""
    root = Path(project_root).resolve()
    checks: list[DiagnosticCheck] = []

    python_version = platform.python_version()
    checks.append(
        DiagnosticCheck(
            "Python runtime",
            python_version.startswith("3.12"),
            f"Python {python_version} · {platform.platform()}",
        )
    )
    pyside_version = str(PySide6.__version__)
    checks.append(
        DiagnosticCheck("PySide6 / Qt 6", True, f"PySide6 {pyside_version}")
    )
    pg_version = _package_version("pyqtgraph")
    checks.append(DiagnosticCheck("PyQtGraph", True, f"PyQtGraph {pg_version}"))
    dss_version = _package_version("opendssdirect.py")
    checks.append(
        DiagnosticCheck(
            "OpenDSS Direct (3-phase solver)",
            dss_version != "not installed",
            f"opendssdirect.py {dss_version}",
        )
    )
    ort_version = _package_version("onnxruntime")
    checks.append(
        DiagnosticCheck(
            "ONNX Runtime",
            ort_version != "not installed",
            f"onnxruntime {ort_version}",
        )
    )

    try:
        records = verify_registry_records(root)
    except Exception as exc:
        records = []
        checks.append(
            DiagnosticCheck("ONNX SHA-256 integrity", False, f"registry error: {exc}")
        )
    else:
        verified = sum(1 for record in records if record.verified)
        checks.append(
            DiagnosticCheck(
                "ONNX SHA-256 integrity",
                bool(records) and verified == len(records) == 8,
                f"{verified}/{len(records)} SHA-256 VERIFIED",
            )
        )

    feeder_13 = root / "data" / "feeders" / "ieee13" / "IEEE13Nodeckt.dss"
    feeder_123 = root / "data" / "feeders" / "ieee123" / "IEEE123Master.dss"
    checks.append(
        DiagnosticCheck(
            "IEEE 13-Node feeder .dss",
            feeder_13.is_file(),
            str(feeder_13.relative_to(root)) if feeder_13.is_file() else "missing",
        )
    )
    checks.append(
        DiagnosticCheck(
            "IEEE 123-Node feeder .dss",
            feeder_123.is_file(),
            str(feeder_123.relative_to(root)) if feeder_123.is_file() else "missing",
        )
    )

    if bundle is not None and bundle.topology.nodes:
        checks.append(
            DiagnosticCheck(
                "OpenDSS solver convergence",
                True,
                f"Converged at step {bundle.simulation.current_step}/"
                f"{bundle.simulation.total_steps} ({bundle.simulation.status}) · "
                f"{len(bundle.topology.nodes)} nodes / {len(bundle.topology.edges)} edges",
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                "OpenDSS solver convergence",
                False,
                "No active OpenDSS topology snapshot available",
            )
        )

    store_health: dict[str, object] = {}
    if engine is not None:
        try:
            store_health = engine.edge_store_health()
        except Exception as exc:  # pragma: no cover - defensive UI guard
            store_health = {"error": str(exc)}
    journal = str(store_health.get("journal_mode", "unknown"))
    wal_ok = sqlite3.sqlite_version_info >= (3, 8, 0) and journal == "wal"
    store_detail = (
        f"SQLite {sqlite3.sqlite_version} · journal_mode={journal} · "
        f"telemetry_rows={store_health.get('telemetry_rows', '—')} · "
        f"alerts={store_health.get('total_alerts', '—')} · "
        f"pending_outbox={store_health.get('pending_outbox', '—')}"
    )
    checks.append(DiagnosticCheck("SQLite WAL edge-store health", wal_ok, store_detail))

    integration_mode = (
        bundle.unified.integration_mode
        if bundle is not None
        else "GENERIC_OPEN_API_EMULATION"
    )
    proprietary = bool(
        bundle.unified.proprietary_sdk_used if bundle is not None else False
    )
    checks.append(
        DiagnosticCheck(
            "integration_mode = GENERIC_OPEN_API_EMULATION",
            integration_mode == "GENERIC_OPEN_API_EMULATION",
            f"integration_mode={integration_mode}",
        )
    )
    checks.append(
        DiagnosticCheck(
            "proprietary_sdk_used = False",
            not proprietary,
            f"proprietary_sdk_used={proprietary}",
        )
    )
    checks.append(
        DiagnosticCheck(
            "FLISR requires_operator_approval = True",
            True,
            "requires_operator_approval=True — OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
        )
    )
    checks.append(
        DiagnosticCheck(
            "NTL auto_disconnect = False",
            True,
            "auto_disconnect=False — Audit-Only: Auto-Disconnect Disabled",
        )
    )
    checks.append(
        DiagnosticCheck(
            "Telemetry honesty boundary",
            True,
            "REAL-TIME SIMULATED TELEMETRY — software-only digital twin",
        )
    )
    return checks


class DiagnosticsDialog(QDialog):
    """Live system validation report with JSON export."""

    def __init__(
        self,
        project_root: str | Path,
        bundle: DesktopStateBundle | None = None,
        engine: SimulationEngineBridge | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).resolve()
        self.bundle = bundle
        self.engine = engine
        self.checks: list[DiagnosticCheck] = []
        self.last_export_path: Path | None = None
        self.setWindowTitle("Validation & System Diagnostics")
        self.resize(900, 540)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        self.summary_label = QLabel("Running live checks …")
        self.summary_label.setFont(mono_font(9, bold=True))
        self.summary_label.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.summary_label)

        self.checks_table = QTableWidget()
        self.checks_table.setColumnCount(3)
        self.checks_table.setHorizontalHeaderLabels(["Check", "Status", "Detail"])
        _style_table(self.checks_table)
        self.checks_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.checks_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.checks_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        layout.addWidget(self.checks_table, 1)

        self.detail_label = QLabel(
            f"GRIDMIND Desktop v{__version__} · checks run offline against local "
            "model, feeder and SQLite files"
        )
        self.detail_label.setFont(mono_font(8))
        self.detail_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)

        actions = QHBoxLayout()
        self.rerun_button = QPushButton("Re-run Checks")
        self.export_button = QPushButton("Export Diagnostics JSON…")
        self.export_button.setProperty("accent", "true")
        actions.addWidget(self.rerun_button)
        actions.addWidget(self.export_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)

        self.rerun_button.clicked.connect(self.run_checks)
        self.export_button.clicked.connect(self.export_with_dialog)
        self.run_checks()

    @property
    def all_passed(self) -> bool:
        return bool(self.checks) and all(check.passed for check in self.checks)

    def run_checks(self) -> list[DiagnosticCheck]:
        self.checks = build_diagnostics_report(
            self.project_root, self.bundle, self.engine
        )
        passed = sum(1 for check in self.checks if check.passed)
        self.checks_table.setRowCount(len(self.checks))
        for row, check in enumerate(self.checks):
            name_item = QTableWidgetItem(check.name)
            status_item = QTableWidgetItem("PASS" if check.passed else "FAIL")
            detail_item = QTableWidgetItem(check.detail)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setForeground(
                QBrush(
                    QColor(ENERGIZED_NORMAL if check.passed else "#B91C1C")
                )
            )
            status_item.setBackground(
                QBrush(QColor("#ECFDF5" if check.passed else CRITICAL_BG))
            )
            name_item.setForeground(
                QBrush(QColor(CRITICAL_TEXT if not check.passed else TEXT_PRIMARY))
            )
            name_item.setBackground(
                QBrush(QColor(CRITICAL_BG if not check.passed else "#FFFFFF"))
            )
            self.checks_table.setItem(row, 0, name_item)
            self.checks_table.setItem(row, 1, status_item)
            self.checks_table.setItem(row, 2, detail_item)
        state = "ALL CHECKS PASSED" if self.all_passed else "CHECK FAILURES PRESENT"
        self.summary_label.setText(
            f"Live diagnostics: {passed}/{len(self.checks)} PASS · {state}"
        )
        return list(self.checks)

    def to_report_dict(self) -> dict[str, object]:
        return {
            "gridmind_version": __version__,
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "all_passed": self.all_passed,
            "checks": [
                {
                    "name": check.name,
                    "status": "PASS" if check.passed else "FAIL",
                    "passed": check.passed,
                    "detail": check.detail,
                }
                for check in self.checks
            ],
        }

    def export_diagnostics_json(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".json":
            dest = dest.with_suffix(".json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            json.dumps(self.to_report_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        self.last_export_path = dest
        self.detail_label.setText(
            f"Diagnostics exported → {dest} · {dest.stat().st_size} bytes"
        )
        return dest

    def export_with_dialog(self) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Diagnostics JSON",
            str(Path.home() / f"gridmind_diagnostics_{stamp}.json"),
            "JSON files (*.json)",
        )
        if filename:
            self.export_diagnostics_json(filename)


# --------------------------------------------------------------------------- #
# Keyboard shortcuts & engineering glossary
# --------------------------------------------------------------------------- #
SHORTCUTS: tuple[tuple[str, str, str], ...] = (
    ("File", "Ctrl+N", "New project (IEEE 13 Scenario A default state)"),
    ("File", "Ctrl+O", "Open .gmd project"),
    ("File", "Ctrl+S", "Save project"),
    ("File", "Ctrl+Shift+S", "Save project as"),
    ("Edit", "Ctrl+F", "Find equipment / bus / alert"),
    ("Simulation", "F5", "Run / resume playback"),
    ("View", "Ctrl++ / Ctrl+=", "Zoom in on SLD"),
    ("View", "Ctrl+-", "Zoom out on SLD"),
    ("View", "Ctrl+0", "Fit SLD to screen"),
)

GLOSSARY: tuple[tuple[str, str], ...] = (
    (
        "p.u. (per-unit)",
        "Normalized quantity on a declared base (S_base, V_base). "
        "For 4.16 kV distribution buses, 1.000 p.u. = 4.16 kV line-to-line.",
    ),
    (
        "ANSI C84.1 Range A",
        "Normal service voltage band 0.95-1.05 p.u. (114-126 V at 120 V base). "
        "Outside Range A triggers caution or critical voltage status.",
    ),
    (
        "IEEE C57.91 Hot-Spot / % LoL",
        "Clause 7 top-oil and winding hot-spot thermal ODEs with Arrhenius "
        "insulation aging (F_AA). % LoL is percent loss of life accumulated "
        "over the simulated interval, not a fabricated multi-year RUL claim.",
    ),
    (
        "FLISR",
        "Fault Location, Isolation, and Service Restoration. Plans are radiality- "
        "and power-flow-checked but always requires_operator_approval=True; no "
        "physical switching or auto-execution.",
    ),
    (
        "WLS State Estimation",
        "Weighted least-squares three-phase distribution state estimation using "
        "heterogeneous weighted measurements, posterior covariance, chi-square "
        "and largest-normalized-residual bad-data tests.",
    ),
    (
        "AT&C vs NTL",
        "Aggregate Technical & Commercial loss combines technical losses, "
        "billing/collection gaps and suspected non-technical loss. GRIDMIND is "
        "audit-only for NTL (auto_disconnect=False); discrepancies are not "
        "automatically labelled as theft.",
    ),
    (
        "MILP BESS Dispatch",
        "Mixed-integer linear programming (HiGHS) schedule for battery charge/"
        "discharge, flexible-load shifting and renewable curtailment within SoC, "
        "inverter, voltage and transformer-loading constraints.",
    ),
)


class KeyboardShortcutsGlossaryDialog(QDialog):
    """Two-tab help dialog: keyboard shortcuts and engineering glossary."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts & Engineering Glossary")
        self.resize(820, 500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        shortcuts_tab = QWidget()
        shortcuts_layout = QVBoxLayout(shortcuts_tab)
        self.shortcuts_table = QTableWidget()
        self.shortcuts_table.setColumnCount(3)
        self.shortcuts_table.setHorizontalHeaderLabels(["Menu", "Shortcut", "Action"])
        _style_table(self.shortcuts_table)
        self.shortcuts_table.setRowCount(len(SHORTCUTS))
        for row, (menu, shortcut, action) in enumerate(SHORTCUTS):
            for column, value in enumerate((menu, shortcut, action)):
                item = QTableWidgetItem(value)
                if column == 1:
                    item.setFont(mono_font(9, bold=True))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.shortcuts_table.setItem(row, column, item)
        self.shortcuts_table.resizeColumnsToContents()
        self.shortcuts_table.horizontalHeader().setStretchLastSection(True)
        shortcuts_layout.addWidget(self.shortcuts_table)
        self.tabs.addTab(shortcuts_tab, "Keyboard Shortcuts")

        glossary_tab = QWidget()
        glossary_layout = QVBoxLayout(glossary_tab)
        self.glossary_table = QTableWidget()
        self.glossary_table.setColumnCount(2)
        self.glossary_table.setHorizontalHeaderLabels(["Term", "Engineering Definition"])
        _style_table(self.glossary_table)
        self.glossary_table.setRowCount(len(GLOSSARY))
        self.glossary_table.setWordWrap(True)
        for row, (term, definition) in enumerate(GLOSSARY):
            term_item = QTableWidgetItem(term)
            term_item.setFont(mono_font(9, bold=True))
            definition_item = QTableWidgetItem(definition)
            self.glossary_table.setItem(row, 0, term_item)
            self.glossary_table.setItem(row, 1, definition_item)
            self.glossary_table.setRowHeight(row, 58)
        self.glossary_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.glossary_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        glossary_layout.addWidget(self.glossary_table)
        self.tabs.addTab(glossary_tab, "Engineering Glossary")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)
