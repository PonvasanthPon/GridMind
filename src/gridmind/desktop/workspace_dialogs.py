"""Native Qt 6 workspace tools: datasets, data explorer, events, logs and help.

These dialogs expose the broader GRIDMIND feature inventory from the Classic
ETAP Light CAD shell using live :class:`DesktopStateBundle` data and local
project files only.  Every dialog is deterministic and test-friendly.
"""

from __future__ import annotations

import contextlib
import csv
import json
import sqlite3
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

from pydantic import BaseModel
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.theme import ACCENT, TEXT_SECONDARY, mono_font
from gridmind.desktop.worker import DesktopStateBundle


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


def _configure_table(
    table: QTableWidget, headers: Sequence[str]
) -> None:
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    _style_table(table)


def _set_rows(table: QTableWidget, rows: Sequence[Sequence[object]]) -> None:
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column, value in enumerate(row):
            table.setItem(row_index, column, QTableWidgetItem(str(value)))
    table.resizeColumnsToContents()
    table.horizontalHeader().setStretchLastSection(True)


def _model_dict(value: object) -> dict[str, object]:
    if isinstance(value, BaseModel):
        raw = value.model_dump()
        return {str(key): item for key, item in raw.items()}
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    return {}


def _cell_text(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "YES" if value else "NO"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, (list, tuple)):
        return ", ".join(_cell_text(item) for item in value)
    if isinstance(value, dict):
        return "; ".join(f"{key}={_cell_text(val)}" for key, val in value.items())
    return str(value)


def _generic_table(
    items: Sequence[object], *, preferred: Sequence[str] | None = None
) -> tuple[list[str], list[list[object]]]:
    dicts = [_model_dict(item) for item in items]
    if not dicts:
        return list(preferred or ["Value"]), []
    column_names: list[str]
    if preferred:
        column_names = [key for key in preferred if any(key in item for item in dicts)]
        if not column_names:
            column_names = list(dicts[0].keys())
    else:
        column_names = []
        for item in dicts:
            for key in item:
                if key not in column_names:
                    column_names.append(key)
    table_rows: list[list[object]] = [
        [_cell_text(item.get(column)) for column in column_names] for item in dicts
    ]
    return column_names, table_rows


def _require_bundle(bundle: DesktopStateBundle | None) -> DesktopStateBundle:
    if bundle is None:
        raise RuntimeError("no live engine state bundle is available yet")
    return bundle


# --------------------------------------------------------------------------- #
# Dataset Manager
# --------------------------------------------------------------------------- #
@dataclass
class ImportedDataset:
    """One imported local dataset held in desktop memory for preview/export."""

    name: str
    path: Path
    fmt: str
    columns: list[str]
    rows: list[list[object]]


def _read_xlsx(path: Path) -> tuple[list[str], list[list[object]]]:
    """Read first worksheet of a minimal XLSX file using the Python stdlib."""
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            for entry in root:
                shared.append("".join(entry.itertext()))
        sheet_name = next(
            (
                name
                for name in sorted(names)
                if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
            ),
            None,
        )
        if sheet_name is None:
            raise ValueError("XLSX workbook has no worksheet")
        sheet = ElementTree.fromstring(archive.read(sheet_name))
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    raw_rows: list[list[str]] = []
    for row_elem in sheet.iter(f"{ns}row"):
        row_values: list[str] = []
        for cell in row_elem.findall(f"{ns}c"):
            cell_type = cell.attrib.get("t", "")
            value_elem = cell.find(f"{ns}v")
            if cell_type == "inlineStr":
                text = "".join(cell.itertext())
            elif value_elem is not None and value_elem.text is not None:
                text = value_elem.text
                if cell_type == "s":
                    with contextlib.suppress(ValueError, IndexError):
                        text = shared[int(text)]
            else:
                text = ""
            row_values.append(text)
        if row_values:
            raw_rows.append(row_values)
    if not raw_rows:
        return ["Value"], []
    width = max(len(row) for row in raw_rows)
    padded = [row + [""] * (width - len(row)) for row in raw_rows]
    headers = [
        value if value else f"Column {index + 1}"
        for index, value in enumerate(padded[0])
    ]
    return headers, [list(row) for row in padded[1:]]


def read_dataset_file(path: str | Path) -> ImportedDataset:
    """Read CSV/JSON/TXT/XLSX/SQLite dataset into columns and rows."""
    candidate = Path(path)
    if not candidate.is_file():
        raise FileNotFoundError(f"dataset not found: {candidate}")
    suffix = candidate.suffix.lower().lstrip(".")
    columns: list[str]
    rows: list[list[object]]
    if suffix == "csv":
        with candidate.open("r", encoding="utf-8-sig", newline="") as handle:
            raw = list(csv.reader(handle))
        columns = raw[0] if raw else []
        rows = [list(row) for row in raw[1:]] if raw else []
    elif suffix == "json":
        decoded: object = json.loads(candidate.read_text(encoding="utf-8"))
        if isinstance(decoded, dict):
            records = decoded.get("records")
            items = records if isinstance(records, list) else [decoded]
        elif isinstance(decoded, list):
            items = decoded
        else:
            items = [{"value": decoded}]
        dict_items = [item for item in items if isinstance(item, dict)]
        if dict_items:
            columns = []
            for item in dict_items:
                for key in item:
                    if str(key) not in columns:
                        columns.append(str(key))
            rows = [
                [_cell_text(item.get(column)) for column in columns]
                for item in dict_items
            ]
        else:
            columns = ["Value"]
            rows = [[_cell_text(item)] for item in items]
    elif suffix in ("txt", "dss"):
        lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
        columns = ["Line", "Text"]
        rows = [[index + 1, line] for index, line in enumerate(lines)]
    elif suffix in ("xlsx", "xlsm"):
        columns, rows = _read_xlsx(candidate)
    elif suffix in ("sqlite", "sqlite3", "db"):
        connection = sqlite3.connect(f"file:{candidate}?mode=ro", uri=True)
        try:
            tables = [
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            ]
            if not tables:
                columns, rows = ["Value"], []
            else:
                cursor = connection.execute(f'SELECT * FROM "{tables[0]}" LIMIT 500')
                columns = [str(desc[0]) for desc in cursor.description or ()]
                rows = [list(row) for row in cursor.fetchall()]
        finally:
            connection.close()
    else:
        raise ValueError(f"unsupported dataset format: .{suffix or 'unknown'}")
    return ImportedDataset(
        name=candidate.name,
        path=candidate.resolve(),
        fmt=suffix.upper(),
        columns=columns,
        rows=rows,
    )


class DatasetManagerDialog(QDialog):
    """Local dataset browser, importer, preview and exporter."""

    def __init__(
        self,
        project_root: str | Path,
        bundle: DesktopStateBundle | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).resolve()
        self.bundle = bundle
        self.imported: list[ImportedDataset] = []
        self.last_export_path: Path | None = None
        self.setWindowTitle("Dataset Manager — Local Simulation & Telemetry Data")
        self.resize(1060, 650)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        self.summary_label = QLabel("")
        self.summary_label.setFont(mono_font(9, bold=True))
        self.summary_label.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.summary_label)

        self.datasets_table = QTableWidget()
        _configure_table(
            self.datasets_table,
            ["Dataset", "Source", "Format", "Records", "Location / Details"],
        )
        self.datasets_table.setMinimumHeight(170)
        layout.addWidget(self.datasets_table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.import_button = QPushButton("Import Dataset…")
        self.import_button.setProperty("accent", "true")
        self.export_topology_button = QPushButton("Export Topology JSON…")
        self.export_telemetry_button = QPushButton("Export Telemetry CSV…")
        self.export_preview_button = QPushButton("Export Preview CSV…")
        self.refresh_button = QPushButton("Refresh")
        for button in (
            self.import_button,
            self.export_topology_button,
            self.export_telemetry_button,
            self.export_preview_button,
            self.refresh_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.preview_label = QLabel("Select or import a dataset to preview")
        self.preview_label.setFont(mono_font(8))
        self.preview_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.preview_label)
        self.preview_table = QTableWidget()
        _style_table(self.preview_table)
        layout.addWidget(self.preview_table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)

        self.import_button.clicked.connect(self._import_dialog)
        self.export_topology_button.clicked.connect(self._export_topology_dialog)
        self.export_telemetry_button.clicked.connect(self._export_telemetry_dialog)
        self.export_preview_button.clicked.connect(self._export_preview_dialog)
        self.refresh_button.clicked.connect(self.refresh_inventory)
        self.datasets_table.itemSelectionChanged.connect(self._preview_selected)
        self.refresh_inventory()

    def _builtin_rows(self) -> list[list[object]]:
        rows: list[list[object]] = []
        for rel in (
            "data/feeders/ieee13/IEEE13Nodeckt.dss",
            "data/feeders/ieee123/IEEE123Master.dss",
            "docs/handoff/model_registry.json",
            "configs/feeder_ieee13.yaml",
            "configs/feeder_ieee123.yaml",
            "configs/scenarios/scenario_a_overload.yaml",
            "configs/scenarios/scenario_b_flisr.yaml",
            "configs/scenarios/scenario_c_solar_ntl.yaml",
            "configs/sensors.yaml",
            "configs/edge_runtime.yaml",
        ):
            path = self.project_root / rel
            rows.append(
                [
                    path.name,
                    "PROJECT FILE",
                    path.suffix.lstrip(".").upper() or "FILE",
                    "1",
                    str(path.relative_to(self.project_root))
                    if path.exists()
                    else f"MISSING: {rel}",
                ]
            )
        if self.bundle is not None:
            rows.extend(
                [
                    [
                        "Live topology snapshot",
                        "OPENDSS",
                        "JSON",
                        f"{len(self.bundle.topology.nodes)} nodes / "
                        f"{len(self.bundle.topology.edges)} edges",
                        f"step {self.bundle.simulation.current_step} · "
                        f"{self.bundle.feeder_id}",
                    ],
                    [
                        "Interactive telemetry timeline",
                        "SIMULATION",
                        "CSV",
                        str(len(self.bundle.history)),
                        "Recorded replay history for current session",
                    ],
                    [
                        "Active alerts & events",
                        "SIMULATION",
                        "JSON",
                        str(len(self.bundle.alerts)),
                        "Envelope history from M1-M5 decision engine",
                    ],
                    [
                        "Energy accounting waterfall",
                        "MODULE M5",
                        "JSON",
                        "1",
                        f"step {self.bundle.accounting.step} · "
                        f"auto_disconnect={self.bundle.accounting.auto_disconnect}",
                    ],
                ]
            )
        for dataset in self.imported:
            rows.append(
                [
                    dataset.name,
                    "IMPORTED",
                    dataset.fmt,
                    str(len(dataset.rows)),
                    str(dataset.path),
                ]
            )
        return rows

    def refresh_inventory(self) -> None:
        rows = self._builtin_rows()
        _set_rows(self.datasets_table, rows)
        self.summary_label.setText(
            f"Local datasets: {len(rows)} catalogue entries · "
            f"{len(self.imported)} imported in this session · supported formats: "
            "CSV, JSON, TXT, XLSX, SQLite, OpenDSS .dss · offline only"
        )
        if self.imported:
            self.preview_dataset(self.imported[-1])

    def import_dataset(self, path: str | Path) -> ImportedDataset:
        dataset = read_dataset_file(path)
        self.imported.append(dataset)
        self.refresh_inventory()
        self.preview_dataset(dataset)
        self.summary_label.setText(
            f"Imported {dataset.name} · {len(dataset.rows)} rows x "
            f"{len(dataset.columns)} columns · validated {dataset.fmt}"
        )
        return dataset

    def preview_dataset(self, dataset: ImportedDataset) -> None:
        _configure_table(self.preview_table, dataset.columns or ["Value"])
        _set_rows(self.preview_table, dataset.rows[:200])
        self.preview_label.setText(
            f"{dataset.name} · {dataset.fmt} · {len(dataset.rows)} rows · "
            f"{len(dataset.columns)} columns · showing first "
            f"{min(200, len(dataset.rows))} rows"
        )

    def _preview_selected(self) -> None:
        row = self.datasets_table.currentRow()
        if row < 0:
            return
        imported_offset = len(self._builtin_rows()) - len(self.imported)
        if imported_offset <= row < imported_offset + len(self.imported):
            self.preview_dataset(self.imported[row - imported_offset])
        elif row == 0 or row == 1:
            # Preview OpenDSS text file as a tabular line listing.
            path_item = self.datasets_table.item(row, 4)
            if path_item is None:
                return
            name = path_item.text()
            path = self.project_root / name
            if path.is_file():
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                _configure_table(self.preview_table, ["Line", "DSS command / comment"])
                _set_rows(
                    self.preview_table,
                    [[index + 1, line] for index, line in enumerate(lines[:200])],
                )
                self.preview_label.setText(
                    f"{path.name} · OpenDSS text · {len(lines)} lines (read-only)"
                )

    def _import_dialog(self) -> None:
        filename, _selected = QFileDialog.getOpenFileName(
            self,
            "Import Dataset",
            str(Path.home()),
            "Datasets (*.csv *.json *.txt *.dss *.xlsx *.sqlite *.sqlite3 *.db);;"
            "All Files (*)",
        )
        if filename:
            try:
                self.import_dataset(filename)
            except Exception as exc:  # pragma: no cover - GUI error path
                self.summary_label.setText(f"IMPORT FAILED: {exc}")

    def export_topology_json(
        self, path: str | Path, bundle: DesktopStateBundle | None = None
    ) -> Path:
        source = bundle or self.bundle
        if source is None:
            raise RuntimeError("no live topology available to export")
        dest = Path(path)
        if dest.suffix.lower() != ".json":
            dest = dest.with_suffix(".json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "exported_at_utc": datetime.now(UTC).isoformat(),
            "feeder_id": source.feeder_id,
            "step": source.simulation.current_step,
            "telemetry_source": "REAL_TIME_SIMULATED_TELEMETRY",
            "topology": source.topology.model_dump(mode="json"),
        }
        dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self.last_export_path = dest
        self.summary_label.setText(f"Topology exported → {dest}")
        return dest

    def export_telemetry_csv(
        self, path: str | Path, bundle: DesktopStateBundle | None = None
    ) -> Path:
        source = bundle or self.bundle
        if source is None:
            raise RuntimeError("no live telemetry history available to export")
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        history = list(source.history)
        columns, rows = _generic_table(history)
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            writer.writerows(rows)
        self.last_export_path = dest
        self.summary_label.setText(
            f"Telemetry history exported → {dest} ({len(rows)} rows)"
        )
        return dest

    def export_dataset_csv(
        self, dataset: ImportedDataset, path: str | Path
    ) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(dataset.columns)
            writer.writerows(dataset.rows)
        self.last_export_path = dest
        self.summary_label.setText(f"Dataset exported → {dest}")
        return dest

    def _export_topology_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Topology JSON",
            str(Path.home() / "gridmind_topology.json"),
            "JSON files (*.json)",
        )
        if filename:
            self.export_topology_json(filename)

    def _export_telemetry_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Telemetry History CSV",
            str(Path.home() / "gridmind_telemetry.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_telemetry_csv(filename)

    def _export_preview_dialog(self) -> None:
        if not self.imported:
            return
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Preview CSV",
            str(Path.home() / f"{self.imported[-1].name}.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_dataset_csv(self.imported[-1], filename)


# --------------------------------------------------------------------------- #
# Data Explorer / Data Inspector
# --------------------------------------------------------------------------- #
DATA_TABLES: tuple[str, ...] = (
    "Substations",
    "Transformers",
    "Feeders",
    "Distribution Lines",
    "Buses",
    "Switches",
    "Circuit Breakers",
    "Consumers & Loads",
    "Solar Generation",
    "Wind Generation",
    "Battery Storage",
    "Virtual Sensors",
    "Voltage Measurements",
    "Transformer Measurements",
    "Transformer Anomalies",
    "Fault Events",
    "FLISR Incidents",
    "State Estimation",
    "Estimation Errors",
    "Renewable Forecast",
    "Battery Dispatch",
    "Energy Accounting",
    "Suspicious Consumption",
    "NTL Cases",
    "Active Alerts",
    "Alert History",
    "Event History",
    "Cross-Module Decisions",
    "Simulation History",
    "Data Quality",
)


def _node_rows(
    bundle: DesktopStateBundle, asset_types: Sequence[str]
) -> tuple[list[str], list[list[object]]]:
    columns = [
        "Asset ID",
        "Label",
        "Type",
        "Voltage p.u.",
        "Loading %",
        "Status",
        "Observability",
        "Details",
    ]
    rows: list[list[object]] = [
        [
            node.node_id,
            node.label,
            node.asset_type,
            f"{node.voltage_pu:.4f}",
            f"{node.loading_pct:.2f}",
            node.status,
            node.observability_tier,
            _cell_text(node.inspector_details),
        ]
        for node in bundle.topology.nodes
        if node.asset_type in asset_types
    ]
    return columns, rows


def build_data_table(
    name: str, bundle: DesktopStateBundle | None
) -> tuple[list[str], list[list[object]]]:
    """Build one data-explorer table from the live simulation bundle."""
    if name == "Substations":
        return _node_rows(
            _require_bundle(bundle), ("SUBSTATION",)
        )
    if name == "Buses":
        source = _require_bundle(bundle)
        columns = [
            "Bus ID",
            "Name",
            "Va p.u.",
            "Vb p.u.",
            "Vc p.u.",
            "Voltage p.u.",
            "Loading %",
            "Status",
            "Observability",
            "ANSI",
            "VUF %",
        ]
        rows: list[list[object]] = []
        for node in sorted(source.topology.nodes, key=lambda item: item.node_id):
            if node.asset_type != "BUS":
                continue
            details = node.inspector_details
            phase = details.get("phase_voltages_pu")
            phase_map = phase if isinstance(phase, dict) else {}
            rows.append(
                [
                    str(details.get("bus_id", node.node_id.split(":")[-1])),
                    node.label,
                    _cell_text(phase_map.get("A")),
                    _cell_text(phase_map.get("B")),
                    _cell_text(phase_map.get("C")),
                    f"{node.voltage_pu:.4f}",
                    f"{node.loading_pct:.2f}",
                    node.status,
                    node.observability_tier,
                    _cell_text(details.get("ansi_status")),
                    _cell_text(details.get("vuf_pct")),
                ]
            )
        return columns, rows
    if name == "Transformers":
        source = _require_bundle(bundle)
        columns = [
            "Transformer",
            "Health",
            "Loading %",
            "Hot-Spot °C",
            "Top-Oil °C",
            "Risk",
            "Fault Mode",
            "Headroom kVA",
            "LoL %",
        ]
        rows = []
        if source.fleet is not None:
            for risk in sorted(source.fleet.assets, key=lambda item: item.asset_id):
                rows.append(
                    [
                        risk.asset_id,
                        f"{risk.health_index:.1f}",
                        f"{risk.load_factor_k * 100.0:.1f}",
                        f"{risk.hot_spot_c:.1f}",
                        f"{risk.top_oil_c:.1f}",
                        risk.risk_level.value,
                        risk.fault_mode.value,
                        f"{risk.recommended_headroom_kva:.1f}",
                        f"{risk.cumulative_lol_pct:.4f}",
                    ]
                )
        return columns, rows
    if name in ("Transformer Measurements", "Transformer Anomalies"):
        source = _require_bundle(bundle)
        assets = list(source.fleet.assets) if source.fleet is not None else []
        if name == "Transformer Anomalies":
            assets = [
                risk
                for risk in assets
                if risk.fault_mode.value != "NORMAL"
                or risk.risk_level.value != "NORMAL"
            ]
        columns = [
            "Asset",
            "Step",
            "Load Factor k",
            "Hot-Spot °C",
            "Oil °C",
            "Residual °C",
            "Rise °C/min",
            "FAA",
            "Unbalance %",
            "Anomaly Score",
            "Risk",
            "Fault Mode",
            "Action",
        ]
        rows = [
            [
                risk.asset_id,
                risk.sim_step,
                f"{risk.load_factor_k:.3f}",
                f"{risk.hot_spot_c:.2f}",
                f"{risk.top_oil_c:.2f}",
                f"{risk.thermal_residual_c:.2f}",
                f"{risk.rate_of_rise_c_per_min:.3f}",
                f"{risk.aging_factor_faa:.4f}",
                f"{risk.phase_unbalance_pct:.2f}",
                f"{risk.anomaly_score:.4f}",
                risk.risk_level.value,
                risk.fault_mode.value,
                risk.inspection_action,
            ]
            for risk in sorted(assets, key=lambda item: item.asset_id)
        ]
        return columns, rows
    if name in (
        "Feeders",
        "Distribution Lines",
        "Switches",
        "Circuit Breakers",
    ):
        source = _require_bundle(bundle)
        columns = [
            "Element ID",
            "Label",
            "Edge Type",
            "From",
            "To",
            "Closed",
            "Loading %",
            "Reverse Flow",
            "Faulted",
        ]
        rows = []
        for edge in sorted(source.topology.edges, key=lambda item: item.edge_id):
            if name == "Distribution Lines" and edge.edge_type not in (
                "FEEDER_LINE",
                "TRANSFORMER_LINK",
            ):
                continue
            if name in ("Switches", "Circuit Breakers") and edge.edge_type not in (
                "SECTIONALIZING_SWITCH",
                "TIE_SWITCH",
            ):
                continue
            rows.append(
                [
                    edge.edge_id,
                    edge.label,
                    edge.edge_type,
                    edge.from_node,
                    edge.to_node,
                    edge.is_closed,
                    f"{edge.loading_pct:.2f}",
                    edge.reverse_power_flow,
                    edge.is_faulted_segment,
                ]
            )
        return columns, rows
    if name == "Consumers & Loads":
        source = _require_bundle(bundle)
        columns = [
            "Consumer ID",
            "Name",
            "Bus",
            "Actual kW",
            "Reactive kvar",
            "Loading %",
            "Status",
            "Details",
        ]
        rows = []
        for node in sorted(source.topology.nodes, key=lambda item: item.node_id):
            if node.asset_type != "CONSUMER_LOAD":
                continue
            details = node.inspector_details
            rows.append(
                [
                    node.node_id,
                    node.label,
                    _cell_text(details.get("bus_id")),
                    _cell_text(details.get("actual_kw")),
                    _cell_text(details.get("actual_kvar")),
                    f"{node.loading_pct:.2f}",
                    node.status,
                    _cell_text(details),
                ]
            )
        return columns, rows
    if name in ("Solar Generation", "Wind Generation", "Battery Storage"):
        source = _require_bundle(bundle)
        type_key = {
            "Solar Generation": "PV_DER",
            "Wind Generation": "WIND_DER",
            "Battery Storage": "BESS",
        }[name]
        columns = [
            "Asset ID",
            "Name",
            "Bus",
            "Output kW",
            "SoC %",
            "Power kW",
            "Mode",
            "Status",
            "Details",
        ]
        rows = []
        for node in sorted(source.topology.nodes, key=lambda item: item.node_id):
            if node.asset_type != type_key:
                continue
            details = node.inspector_details
            rows.append(
                [
                    node.node_id,
                    node.label,
                    _cell_text(details.get("bus_id")),
                    _cell_text(details.get("output_kw")),
                    _cell_text(details.get("soc_pct")),
                    _cell_text(details.get("power_kw")),
                    _cell_text(details.get("mode")),
                    node.status,
                    _cell_text(details),
                ]
            )
        return columns, rows
    if name in ("Virtual Sensors", "Data Quality"):
        source = _require_bundle(bundle)
        columns = [
            "Bus",
            "Observability Tier",
            "Estimated V p.u.",
            "Posterior Sigma p.u.",
            "VUF %",
            "ANSI Status",
            "Measurement Source",
        ]
        rows = []
        for bus in sorted(
            source.observability.buses, key=lambda item: item.bus_id
        ):
            values = list(bus.estimated_v_pu.values())
            mean_v = sum(values) / len(values) if values else 0.0
            rows.append(
                [
                    bus.bus_id,
                    bus.observability_tier,
                    f"{mean_v:.5f}",
                    f"{bus.posterior_sigma_pu:.5f}",
                    f"{bus.vuf_pct:.3f}",
                    bus.ansi_status,
                    _cell_text(bus.sensor_source),
                ]
            )
        return columns, rows
    if name in ("Voltage Measurements", "State Estimation"):
        source = _require_bundle(bundle)
        columns = [
            "Bus ID",
            "Estimated V p.u.",
            "Posterior Sigma p.u.",
            "VUF %",
            "ANSI Status",
            "Observability",
            "Reverse Flow",
        ]
        reverse_buses: set[str] = set()
        for branch in source.grid_state.reverse_power_flow_branches:
            reverse_buses.add(str(branch.from_bus).lower())
            reverse_buses.add(str(branch.to_bus).lower())
        rows = []
        for bus in sorted(source.observability.buses, key=lambda item: item.bus_id):
            values = list(bus.estimated_v_pu.values())
            mean_v = sum(values) / len(values) if values else 0.0
            rows.append(
                [
                    bus.bus_id,
                    f"{mean_v:.5f}",
                    f"{bus.posterior_sigma_pu:.5f}",
                    f"{bus.vuf_pct:.3f}",
                    bus.ansi_status,
                    bus.observability_tier,
                    bus.bus_id.lower() in reverse_buses,
                ]
            )
        return columns, rows
    if name == "Estimation Errors":
        source = _require_bundle(bundle)
        actual_buses: dict[str, float] = {}
        for node in source.topology.nodes:
            if node.asset_type in ("BUS", "SUBSTATION"):
                bus_id = str(
                    node.inspector_details.get("bus_id", node.node_id.split(":")[-1])
                )
                actual_buses[bus_id.lower()] = float(node.voltage_pu)
        columns = [
            "Bus ID",
            "Estimated V p.u.",
            "Reference V p.u.",
            "Estimation Error p.u.",
            "Sigma p.u.",
            "Quality",
        ]
        rows = []
        for bus in sorted(source.observability.buses, key=lambda item: item.bus_id):
            values = list(bus.estimated_v_pu.values())
            estimated = sum(values) / len(values) if values else 0.0
            reference = actual_buses.get(bus.bus_id.lower(), 1.0)
            rows.append(
                [
                    bus.bus_id,
                    f"{estimated:.5f}",
                    f"{reference:.5f}",
                    f"{estimated - reference:+.5f}",
                    f"{bus.posterior_sigma_pu:.5f}",
                    "PASS" if abs(estimated - reference) <= 0.03 else "REVIEW",
                ]
            )
        return columns, rows
    if name == "Renewable Forecast":
        source = _require_bundle(bundle)
        columns = [
            "Horizon Step",
            "Offset min",
            "PV Forecast kW",
            "Wind Forecast kW",
            "Load Forecast kW",
            "Grid Import kW",
            "BESS Power kW",
            "Projected SoC %",
        ]
        rows = []
        for index, step in enumerate(source.microgrid_schedule.steps, start=1):
            rows.append(
                [
                    index,
                    step.step_offset,
                    f"{step.pv_forecast_kw:.2f}",
                    f"{step.wind_forecast_kw:.2f}",
                    f"{step.load_forecast_kw:.2f}",
                    f"{step.projected_grid_import_kw:.2f}",
                    f"{step.bess_power_kw:.2f}",
                    f"{step.projected_soc_pct:.2f}",
                ]
            )
        return columns, rows
    if name == "Battery Dispatch":
        source = _require_bundle(bundle)
        columns = [
            "Step",
            "Offset",
            "Charge kW",
            "Discharge kW",
            "BESS Power kW",
            "Projected SoC %",
            "Voltage Feasible",
            "Transformer Feasible",
        ]
        rows = []
        for step in source.microgrid_schedule.steps:
            raw = _model_dict(step)
            rows.append(
                [
                    _cell_text(raw.get("step_index")),
                    _cell_text(raw.get("step_offset")),
                    _cell_text(raw.get("bess_charge_kw")),
                    _cell_text(raw.get("bess_discharge_kw")),
                    f"{step.bess_power_kw:.2f}",
                    f"{step.projected_soc_pct:.2f}",
                    _cell_text(raw.get("voltage_feasible")),
                    _cell_text(raw.get("transformer_feasible")),
                ]
            )
        return columns, rows
    if name == "Energy Accounting":
        source = _require_bundle(bundle)
        waterfall = source.accounting.waterfall
        columns = [
            "Network Section",
            "Supplied kWh",
            "Technical Loss kWh",
            "Metered kWh",
            "Billed kWh",
            "Unaccounted kWh",
            "AT&C Loss %",
            "Suspected NTL %",
            "Auto Disconnect",
            "Assessment Time",
        ]
        rows = [
            [
                "FEEDER TOTAL",
                f"{waterfall.energy_supplied_kwh:.2f}",
                f"{waterfall.technical_loss_kwh:.2f}",
                f"{waterfall.energy_metered_kwh:.2f}",
                f"{waterfall.energy_billed_kwh:.2f}",
                f"{waterfall.residual_unaccounted_kwh:.2f}",
                f"{waterfall.atc_loss_pct:.3f}",
                f"{waterfall.suspected_ntl_pct:.3f}",
                waterfall.auto_disconnect,
                _cell_text(waterfall.window_end_utc),
            ]
        ]
        for zone in source.accounting.dt_zones:
            raw = _model_dict(zone)
            rows.append(
                [
                    _cell_text(raw.get("zone_id") or raw.get("dt_id")),
                    _cell_text(raw.get("energy_supplied_kwh")),
                    _cell_text(raw.get("technical_loss_kwh")),
                    _cell_text(raw.get("energy_metered_kwh")),
                    _cell_text(raw.get("energy_billed_kwh")),
                    _cell_text(raw.get("residual_unaccounted_kwh")),
                    _cell_text(raw.get("atc_loss_pct")),
                    _cell_text(raw.get("suspected_ntl_pct")),
                    _cell_text(raw.get("auto_disconnect")),
                    _cell_text(raw.get("window_end_utc")),
                ]
            )
        return columns, rows
    if name in ("Suspicious Consumption", "NTL Cases"):
        source = _require_bundle(bundle)
        cases = list(source.ntl_cases.cases)
        if name == "Suspicious Consumption":
            cases = [
                case
                for case in cases
                if not case.status.value.startswith("CLEARED")
            ]
        columns, rows = _generic_table(
            cases,
            preferred=(
                "case_id",
                "meter_id",
                "consumer_id",
                "bus_id",
                "feeder_id",
                "root_cause",
                "status",
                "priority",
                "attributed_kwh",
                "confidence",
                "auto_disconnect",
            ),
        )
        return columns, rows
    if name in ("Active Alerts", "Alert History", "Event History"):
        source = _require_bundle(bundle)
        columns = [
            "Alert ID",
            "Timestamp",
            "Severity",
            "Module",
            "Asset ID",
            "Status",
            "Headline",
            "Summary",
            "Mobile Card",
            "HUD Steps",
        ]
        rows = []
        for alert in sorted(
            source.alerts, key=lambda item: item.timestamp_utc, reverse=True
        ):
            rows.append(
                [
                    alert.alert_id,
                    alert.timestamp_utc.isoformat(),
                    alert.severity.value,
                    alert.source_module.value,
                    alert.asset_id,
                    alert.sync_status.value,
                    alert.mobile_card.headline,
                    alert.summary,
                    alert.mobile_card.root_cause_summary,
                    len(alert.glass_steps.steps),
                ]
            )
        return columns, rows
    if name == "Cross-Module Decisions":
        source = _require_bundle(bundle)
        columns = [
            "Directive ID",
            "Time",
            "Step",
            "Loop Code",
            "Source",
            "Target",
            "Trigger",
            "Action Taken",
            "Quantified Impact",
            "Approval Required",
            "Auto Disconnect",
            "Channel",
        ]
        rows = [
            [
                directive.directive_id,
                directive.timestamp.isoformat(),
                directive.step,
                directive.loop_code,
                directive.source_module,
                directive.target_module,
                directive.trigger_signal,
                directive.action_taken,
                directive.quantified_impact,
                directive.requires_human_approval,
                directive.auto_disconnect,
                directive.ecrio_channel,
            ]
            for directive in sorted(
                source.directives, key=lambda item: item.timestamp, reverse=True
            )
        ]
        return columns, rows
    if name == "Simulation History":
        source = _require_bundle(bundle)
        columns, rows = _generic_table(
            list(source.history),
            preferred=(
                "sim_step",
                "timestamp_utc",
                "feeder_id",
                "substation_import_kw",
                "pv_generation_kw",
                "wind_generation_kw",
                "load_kw",
                "bess_power_kw",
                "bess_soc_pct",
                "voltage_min_pu",
                "voltage_max_pu",
                "transformer_hot_spot_c",
                "platform_health_score",
                "flisr_fault_detected",
            ),
        )
        return columns, rows
    if name == "Fault Events":
        source = _require_bundle(bundle)
        columns = [
            "Incident ID",
            "Detected Step",
            "Status",
            "Fault Type",
            "Suspected Section",
            "Restored kW",
            "Approval Required",
            "Auto Disconnect",
            "Switching Operations",
        ]
        rows = [
            [
                incident.incident_id,
                incident.detected_step,
                incident.status.value,
                incident.plan.fault_type.value,
                incident.plan.suspected_section or "—",
                f"{incident.plan.restored_kw:.2f}",
                incident.plan.requires_operator_approval,
                False,
                len(incident.plan.switching_sequence),
            ]
            for incident in source.flisr_incidents
        ]
        return columns, rows
    if name == "FLISR Incidents":
        source = _require_bundle(bundle)
        columns = [
            "Incident ID",
            "Status",
            "Fault Type",
            "Section",
            "Affected Customers",
            "Restored Customers",
            "Restored kW",
            "Feasible Ties",
            "Selected Tie",
            "Switching Sequence",
            "Transcripts",
        ]
        rows = []
        for incident in source.flisr_incidents:
            plan = incident.plan
            selected_ties = [
                evaluation.tie_switch_name
                for evaluation in plan.candidate_plans_evaluated
                if evaluation.selected
            ]
            rows.append(
                [
                    incident.incident_id,
                    incident.status.value,
                    plan.fault_type.value,
                    plan.suspected_section or "—",
                    plan.customer_impact.affected_customers
                    if plan.customer_impact is not None
                    else "—",
                    plan.customer_impact.restored_customers
                    if plan.customer_impact is not None
                    else "—",
                    f"{plan.restored_kw:.2f}",
                    len(plan.candidate_plans_evaluated),
                    ", ".join(selected_ties) or "—",
                    len(plan.switching_sequence),
                    len(source.escalations),
                ]
            )
        return columns, rows
    source = _require_bundle(bundle)
    return _node_rows(source, ("BUS", "TRANSFORMER", "SUBSTATION"))


class DataExplorerDialog(QDialog):
    """Inspect ~30 live GRIDMIND asset, telemetry, AI and event tables."""

    def __init__(
        self,
        project_root: str | Path,
        bundle_provider: Callable[[], DesktopStateBundle | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).resolve()
        self._bundle_provider = bundle_provider
        self.current_columns: list[str] = []
        self.current_rows: list[list[object]] = []
        self.last_export_path: Path | None = None
        self.setWindowTitle("Data Inspector — Asset, Telemetry, AI & Event Tables")
        self.resize(1120, 650)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Table:"))
        self.table_combo = QComboBox()
        self.table_combo.addItems(list(DATA_TABLES))
        controls.addWidget(self.table_combo, 2)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter rows by any field…")
        self.filter_edit.setClearButtonEnabled(True)
        controls.addWidget(self.filter_edit, 2)
        self.refresh_button = QPushButton("Refresh")
        self.export_csv_button = QPushButton("Export CSV…")
        self.export_json_button = QPushButton("Export JSON…")
        controls.addWidget(self.refresh_button)
        controls.addWidget(self.export_csv_button)
        controls.addWidget(self.export_json_button)
        layout.addLayout(controls)

        self.summary_label = QLabel("")
        self.summary_label.setFont(mono_font(8))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.summary_label)

        self.data_table = QTableWidget()
        _style_table(self.data_table)
        self.data_table.setSortingEnabled(True)
        layout.addWidget(self.data_table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)

        self.table_combo.currentTextChanged.connect(self.load_table)
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.refresh_button.clicked.connect(self.refresh)
        self.export_csv_button.clicked.connect(self._export_csv_dialog)
        self.export_json_button.clicked.connect(self._export_json_dialog)
        self.load_table(self.table_combo.currentText())

    @property
    def table_names(self) -> list[str]:
        return list(DATA_TABLES)

    def refresh(self) -> None:
        self.load_table(self.table_combo.currentText())

    def select_table(self, name: str) -> bool:
        index = self.table_combo.findText(name)
        if index < 0:
            return False
        self.table_combo.setCurrentIndex(index)
        self.load_table(name)
        return True

    def load_table(self, name: str) -> None:
        if not name:
            return
        bundle = self._bundle_provider()
        columns, rows = build_data_table(name, bundle)
        self.current_columns = columns
        self.current_rows = rows
        self.data_table.setSortingEnabled(False)
        _configure_table(self.data_table, columns)
        _set_rows(self.data_table, rows)
        self.data_table.setSortingEnabled(True)
        self._apply_filter(self.filter_edit.text())
        self.summary_label.setText(
            f"{name}: {len(rows)} rows x {len(columns)} columns · live simulated "
            "bundle · search/filter enabled · export CSV/JSON"
        )

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for row in range(self.data_table.rowCount()):
            visible = not needle
            if not visible:
                for column in range(self.data_table.columnCount()):
                    item = self.data_table.item(row, column)
                    if item is not None and needle in item.text().lower():
                        visible = True
                        break
            self.data_table.setRowHidden(row, not visible)

    def visible_row_count(self) -> int:
        return sum(
            1
            for row in range(self.data_table.rowCount())
            if not self.data_table.isRowHidden(row)
        )

    def export_current_csv(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(self.current_columns)
            writer.writerows(self.current_rows)
        self.last_export_path = dest
        self.summary_label.setText(f"Exported {len(self.current_rows)} rows → {dest}")
        return dest

    def export_current_json(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".json":
            dest = dest.with_suffix(".json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "table": self.table_combo.currentText(),
            "exported_at_utc": datetime.now(UTC).isoformat(),
            "telemetry_source": "REAL_TIME_SIMULATED_TELEMETRY",
            "columns": self.current_columns,
            "rows": self.current_rows,
        }
        dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self.last_export_path = dest
        self.summary_label.setText(f"Exported JSON table → {dest}")
        return dest

    def _export_csv_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Data Table CSV",
            str(Path.home() / f"gridmind_{self.table_combo.currentText()}.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_current_csv(filename)

    def _export_json_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Data Table JSON",
            str(Path.home() / f"gridmind_{self.table_combo.currentText()}.json"),
            "JSON files (*.json)",
        )
        if filename:
            self.export_current_json(filename)


# --------------------------------------------------------------------------- #
# Event Log and Alert Centre history
# --------------------------------------------------------------------------- #
def build_event_rows(bundle: DesktopStateBundle | None) -> list[list[object]]:
    if bundle is None:
        return []
    events: list[tuple[str, list[object]]] = []
    for alert in bundle.alerts:
        events.append(
            (
                alert.timestamp_utc.isoformat(),
                [
                    alert.timestamp_utc.strftime("%H:%M:%S"),
                    alert.alert_id,
                    "ALERT",
                    alert.source_module.value,
                    alert.severity.value,
                    alert.asset_id,
                    alert.summary,
                    alert.sync_status.value,
                ],
            )
        )
    for directive in bundle.directives:
        events.append(
            (
                directive.timestamp.isoformat(),
                [
                    directive.timestamp.strftime("%H:%M:%S"),
                    directive.directive_id,
                    "DECISION",
                    directive.source_module,
                    "INFO",
                    directive.target_module,
                    f"{directive.loop_code}: {directive.action_taken}",
                    "requires_human_approval="
                    f"{directive.requires_human_approval}",
                ],
            )
        )
    for incident in bundle.flisr_incidents:
        timestamp = getattr(incident, "detected_at_utc", None)
        time_text = timestamp.strftime("%H:%M:%S") if timestamp is not None else "—"
        events.append(
            (
                timestamp.isoformat() if timestamp is not None else "",
                [
                    time_text,
                    incident.incident_id,
                    "FLISR",
                    "M2",
                    "WARNING",
                    incident.plan.suspected_section or "—",
                    f"{incident.plan.fault_type.value} fault · status "
                    f"{incident.status.value}",
                    f"requires_operator_approval="
                    f"{incident.plan.requires_operator_approval}",
                ],
            )
        )
    for injection in bundle.simulation.active_injections:
        timestamp = injection.applied_at_utc
        events.append(
            (
                timestamp.isoformat(),
                [
                    timestamp.strftime("%H:%M:%S"),
                    str(injection.injection_id),
                    "INJECTION",
                    "SCENARIO",
                    "WARNING",
                    injection.target_asset or "auto",
                    f"{injection.injection_type} severity {injection.severity:.2f}",
                    f"step {injection.started_step}",
                ],
            )
        )
    for entry in bundle.history:
        events.append(
            (
                entry.timestamp_utc.isoformat(),
                [
                    entry.timestamp_utc.strftime("%H:%M:%S"),
                    f"STEP-{entry.sim_step}",
                    "SIMULATION",
                    "ENGINE",
                    "INFO",
                    entry.feeder_id or "feeder",
                    f"Substation {entry.substation_import_kw:.1f} kW · "
                    f"load {entry.load_kw:.1f} kW · min V "
                    f"{entry.voltage_min_pu:.3f} pu",
                    f"health {entry.platform_health_score:.2f}",
                ],
            )
        )
    events.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in events]


class EventLogDialog(QDialog):
    """Central event/alert history with category, severity and text filters."""

    def __init__(
        self,
        bundle_provider: Callable[[], DesktopStateBundle | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._bundle_provider = bundle_provider
        self.rows: list[list[object]] = []
        self.visible_rows: list[list[object]] = []
        self.last_export_path: Path | None = None
        self.setWindowTitle("Event Log and Alert Centre History")
        self.resize(1100, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        filters = QHBoxLayout()
        filters.addWidget(QLabel("Category:"))
        self.category_combo = QComboBox()
        self.category_combo.addItems(
            ["All", "ALERT", "DECISION", "FLISR", "INJECTION", "SIMULATION"]
        )
        filters.addWidget(self.category_combo)
        filters.addWidget(QLabel("Severity:"))
        self.severity_combo = QComboBox()
        self.severity_combo.addItems(
            ["All", "CRITICAL", "WARNING", "HIGH", "INFO"]
        )
        filters.addWidget(self.severity_combo)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search event ID, asset, source or description…")
        self.search_edit.setClearButtonEnabled(True)
        filters.addWidget(self.search_edit, 1)
        self.refresh_button = QPushButton("Refresh")
        self.export_button = QPushButton("Export Events CSV…")
        filters.addWidget(self.refresh_button)
        filters.addWidget(self.export_button)
        layout.addLayout(filters)

        self.summary_label = QLabel("")
        self.summary_label.setFont(mono_font(8))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.summary_label)

        self.events_table = QTableWidget()
        _configure_table(
            self.events_table,
            [
                "Time",
                "Event ID",
                "Category",
                "Source",
                "Severity",
                "Asset / Target",
                "Description",
                "State / Safety",
            ],
        )
        layout.addWidget(self.events_table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)
        self.category_combo.currentIndexChanged.connect(self.apply_filters)
        self.severity_combo.currentIndexChanged.connect(self.apply_filters)
        self.search_edit.textChanged.connect(self.apply_filters)
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button.clicked.connect(self._export_dialog)
        self.refresh()

    def refresh(self) -> None:
        self.rows = build_event_rows(self._bundle_provider())
        self.apply_filters()

    def apply_filters(self, *_args: object) -> None:
        category = self.category_combo.currentText()
        severity = self.severity_combo.currentText()
        needle = self.search_edit.text().strip().lower()
        visible: list[list[object]] = []
        for row in self.rows:
            if category != "All" and str(row[2]) != category:
                continue
            if severity != "All" and str(row[4]) != severity:
                continue
            if needle and needle not in " ".join(str(item) for item in row).lower():
                continue
            visible.append(row)
        self.visible_rows = visible
        _set_rows(self.events_table, visible)
        self.summary_label.setText(
            f"{len(visible)} of {len(self.rows)} events · alerts, decisions, FLISR, "
            "injections and simulation steps · read-only history"
        )

    def export_csv(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        headers = [
            "Time",
            "Event ID",
            "Category",
            "Source",
            "Severity",
            "Asset / Target",
            "Description",
            "State / Safety",
        ]
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            writer.writerows(self.visible_rows)
        self.last_export_path = dest
        self.summary_label.setText(f"Events exported → {dest}")
        return dest

    def _export_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Event History CSV",
            str(Path.home() / "gridmind_events.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_csv(filename)


# --------------------------------------------------------------------------- #
# API Inspector
# --------------------------------------------------------------------------- #
class APIInspectorDialog(QDialog):
    """Inspect the local generic Ecrio-compatible OpenAPI surface."""

    def __init__(
        self,
        project_root: str | Path,
        connectivity_mode: str = "ONLINE",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = Path(project_root).resolve()
        self.endpoint_rows: list[list[object]] = []
        self.setWindowTitle("API Inspector — Local Open-API Compatibility Surface")
        self.resize(1060, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        self.summary_label = QLabel("")
        self.summary_label.setFont(mono_font(9, bold=True))
        self.summary_label.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.summary_label)
        info = QLabel(
            "Local base URL: http://127.0.0.1:8000 · Swagger UI: /docs · "
            f"integration_mode: GENERIC_OPEN_API_EMULATION · proprietary_sdk_used: False · "
            f"connectivity: {connectivity_mode}"
        )
        info.setWordWrap(True)
        info.setFont(mono_font(8))
        info.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(info)
        self.endpoints_table = QTableWidget()
        _configure_table(
            self.endpoints_table,
            ["Method", "Path", "Tag", "Summary / Operation ID"],
        )
        layout.addWidget(self.endpoints_table, 1)
        actions = QHBoxLayout()
        self.refresh_button = QPushButton("Reload OpenAPI")
        actions.addWidget(self.refresh_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)
        self.refresh_button.clicked.connect(self.load_openapi)
        self.load_openapi()

    def load_openapi(self) -> None:
        spec_path = self.project_root / "docs" / "handoff" / "openapi.json"
        if not spec_path.is_file():
            spec_path = self.project_root / "docs" / "handoff" / "openapi_ecrio_compatible.json"
        if not spec_path.is_file():
            self.summary_label.setText("OpenAPI document not found")
            return
        raw: object = json.loads(spec_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            self.summary_label.setText("OpenAPI document is not a mapping")
            return
        info_raw = raw.get("info")
        info = info_raw if isinstance(info_raw, dict) else {}
        paths_raw = raw.get("paths")
        paths = paths_raw if isinstance(paths_raw, dict) else {}
        rows: list[list[object]] = []
        methods = ("get", "post", "put", "patch", "delete")
        for path in sorted(str(item) for item in paths):
            path_item = paths.get(path)
            if not isinstance(path_item, dict):
                continue
            for method in methods:
                operation = path_item.get(method)
                if not isinstance(operation, dict):
                    continue
                tags_raw = operation.get("tags")
                tag = (
                    str(tags_raw[0])
                    if isinstance(tags_raw, list) and tags_raw
                    else "General"
                )
                summary = str(
                    operation.get("summary")
                    or operation.get("operationId")
                    or ""
                )
                rows.append([method.upper(), path, tag, summary])
        self.endpoint_rows = rows
        _set_rows(self.endpoints_table, rows)
        title = str(info.get("title") or spec_path.name)
        version = str(info.get("version") or "—")
        self.summary_label.setText(
            f"{title} · OpenAPI {version} · {len(paths)} paths · "
            f"{len(rows)} operations loaded from {spec_path.name}"
        )


# --------------------------------------------------------------------------- #
# Log Viewer
# --------------------------------------------------------------------------- #
class LogViewerDialog(QDialog):
    """Application activity / diagnostics log viewer with text filter and export."""

    def __init__(
        self,
        provider: Callable[[], Sequence[str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._provider = provider
        self.last_export_path: Path | None = None
        self.setWindowTitle("Log Viewer — Application, Simulation & Diagnostics")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        controls = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter log lines…")
        self.filter_edit.setClearButtonEnabled(True)
        controls.addWidget(self.filter_edit, 1)
        self.refresh_button = QPushButton("Refresh")
        self.export_button = QPushButton("Export Log…")
        controls.addWidget(self.refresh_button)
        controls.addWidget(self.export_button)
        layout.addLayout(controls)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(mono_font(8))
        layout.addWidget(self.log_view, 1)
        self.status_label = QLabel("")
        self.status_label.setFont(mono_font(8))
        self.status_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.status_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)
        self.filter_edit.textChanged.connect(self._render)
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button.clicked.connect(self._export_dialog)
        self.refresh()

    def refresh(self) -> None:
        self._lines = list(self._provider())
        self._render()

    def _render(self) -> None:
        needle = self.filter_edit.text().strip().lower()
        filtered = [
            line
            for line in getattr(self, "_lines", [])
            if not needle or needle in line.lower()
        ]
        self.log_view.setPlainText("\n".join(filtered))
        self.status_label.setText(
            f"{len(filtered)} of {len(getattr(self, '_lines', []))} log lines · "
            "local session buffer"
        )

    def export_log(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".log":
            dest = dest.with_suffix(".log")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(self.log_view.toPlainText() + "\n", encoding="utf-8")
        self.last_export_path = dest
        self.status_label.setText(f"Log exported → {dest}")
        return dest

    def _export_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export GRIDMIND Log",
            str(Path.home() / "gridmind_session.log"),
            "Log files (*.log);;Text files (*.txt)",
        )
        if filename:
            self.export_log(filename)


# --------------------------------------------------------------------------- #
# Simulation history / configuration
# --------------------------------------------------------------------------- #
class SimulationHistoryDialog(QDialog):
    """Timeline history with safe replay seek and CSV export."""

    seek_requested: Signal = Signal(int)

    def __init__(
        self,
        bundle_provider: Callable[[], DesktopStateBundle | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._bundle_provider = bundle_provider
        self.last_export_path: Path | None = None
        self.setWindowTitle("Simulation History — Deterministic Replay Timeline")
        self.resize(1020, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        self.summary_label = QLabel("")
        self.summary_label.setFont(mono_font(8))
        self.summary_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(self.summary_label)
        self.history_table = QTableWidget()
        _configure_table(
            self.history_table,
            [
                "Step",
                "Timestamp",
                "Substation kW",
                "PV kW",
                "Wind kW",
                "Load kW",
                "BESS kW",
                "BESS SoC %",
                "V min p.u.",
                "V max p.u.",
                "Hot-Spot °C",
                "Health",
                "Fault",
            ],
        )
        layout.addWidget(self.history_table, 1)
        actions = QHBoxLayout()
        self.seek_button = QPushButton("Seek to Selected Step")
        self.refresh_button = QPushButton("Refresh")
        self.export_button = QPushButton("Export History CSV…")
        actions.addWidget(self.seek_button)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.export_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)
        self.seek_button.clicked.connect(self._seek_selected)
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button.clicked.connect(self._export_dialog)
        self.refresh()

    def refresh(self) -> None:
        bundle = self._bundle_provider()
        rows: list[list[object]] = []
        if bundle is not None:
            bundle_rows = build_data_table("Simulation History", bundle)
            rows = bundle_rows[1]
        self.rows = rows
        _set_rows(self.history_table, rows)
        if bundle is not None:
            self.summary_label.setText(
                f"{bundle.feeder_id} · scenario {bundle.scenario_id} · "
                f"step {bundle.simulation.current_step}/"
                f"{bundle.simulation.total_steps} ({bundle.simulation.status}) · "
                f"{len(rows)} recorded steps · timeline seek is view-only"
            )

    def _seek_selected(self) -> None:
        row = self.history_table.currentRow()
        if 0 <= row < len(self.rows):
            self.seek_requested.emit(row)

    def export_csv(self, path: str | Path) -> Path:
        dest = Path(path)
        if dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        dest.parent.mkdir(parents=True, exist_ok=True)
        headers: list[str] = []
        for column in range(self.history_table.columnCount()):
            header_item = self.history_table.horizontalHeaderItem(column)
            headers.append(
                header_item.text()
                if header_item is not None
                else f"Column {column + 1}"
            )
        with dest.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            writer.writerows(self.rows)
        self.last_export_path = dest
        self.summary_label.setText(f"Simulation history exported → {dest}")
        return dest

    def _export_dialog(self) -> None:
        filename, _selected = QFileDialog.getSaveFileName(
            self,
            "Export Simulation History CSV",
            str(Path.home() / "gridmind_simulation_history.csv"),
            "CSV files (*.csv)",
        )
        if filename:
            self.export_csv(filename)


class SimulationConfigDialog(QDialog):
    """Scenario and simulation-time configuration / quick controls."""

    def __init__(
        self,
        bundle: DesktopStateBundle | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.bundle = bundle
        self.setWindowTitle("Simulation Configuration & Scenario Parameters")
        self.resize(620, 440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        form = QFormLayout()
        simulation = bundle.simulation if bundle is not None else None
        feeder = bundle.feeder_id if bundle is not None else "—"
        scenario = bundle.scenario_id if bundle is not None else "—"
        form.addRow("Distribution network model:", QLabel(str(feeder)))
        form.addRow("Operating scenario:", QLabel(str(scenario)))
        form.addRow(
            "Simulation progress:",
            QLabel(
                f"{simulation.current_step if simulation else 0}/"
                f"{simulation.total_steps if simulation else 0} "
                f"({simulation.status if simulation else 'IDLE'})"
            ),
        )
        form.addRow(
            "Playback speed:",
            QLabel(
                f"{simulation.speed_multiplier if simulation else 1.0:g}x"
            ),
        )
        form.addRow(
            "Solver / time resolution:",
            QLabel("OpenDSS three-phase unbalanced · deterministic 15-min steps"),
        )
        form.addRow(
            "Safety:",
            QLabel(
                "FLISR requires_operator_approval=True · NTL auto_disconnect=False"
            ),
        )
        layout.addLayout(form)
        params = QGroupBox("Scenario disturbance defaults (Scenario Laboratory)")
        param_layout = QFormLayout(params)
        self.severity_spin = QDoubleSpinBox()
        self.severity_spin.setRange(0.1, 3.0)
        self.severity_spin.setSingleStep(0.1)
        self.severity_spin.setValue(1.0)
        param_layout.addRow("Default disturbance severity:", self.severity_spin)
        self.fault_type_combo = QComboBox()
        self.fault_type_combo.addItems(["SLG", "LL", "THREE_PHASE"])
        param_layout.addRow("Default fault type:", self.fault_type_combo)
        self.duration_spin = QDoubleSpinBox()
        self.duration_spin.setRange(1.0, 96.0)
        self.duration_spin.setValue(
            float(simulation.total_steps) if simulation else 96.0
        )
        self.duration_spin.setSuffix(" steps")
        param_layout.addRow("Scenario duration / horizon:", self.duration_spin)
        layout.addWidget(params)
        info = QLabel(
            "All parameters are read-only with respect to the immutable feeder "
            ".dss files. Disturbances remain reversible on Reset."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(info)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)


# --------------------------------------------------------------------------- #
# Report catalogue
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ReportTemplate:
    name: str
    category: str
    scope: Literal[
        "unified",
        "m1_transformer",
        "m2_fault_flisr",
        "m3_microgrid",
        "m4_state_estimation",
        "m5_ntl_accounting",
    ]


REPORT_TEMPLATES: tuple[ReportTemplate, ...] = (
    ReportTemplate("Overall Network Status Report", "Operations", "unified"),
    ReportTemplate("Grid Health Summary", "Operations", "unified"),
    ReportTemplate("Active Alerts Report", "Operations", "unified"),
    ReportTemplate("Event History Report", "Operations", "unified"),
    ReportTemplate("Network Operating Condition Report", "Operations", "unified"),
    ReportTemplate("Network Loading Report", "Operations", "unified"),
    ReportTemplate("Energy Performance Report", "Operations", "unified"),
    ReportTemplate("Transformer Health Assessment", "Transformer", "m1_transformer"),
    ReportTemplate("Transformer Loading Analysis", "Transformer", "m1_transformer"),
    ReportTemplate("Transformer Thermal Assessment", "Transformer", "m1_transformer"),
    ReportTemplate("Transformer Anomaly Report", "Transformer", "m1_transformer"),
    ReportTemplate("Transformer Fleet Analysis", "Transformer", "m1_transformer"),
    ReportTemplate("Maintenance Recommendation Report", "Transformer", "m1_transformer"),
    ReportTemplate("Fault Detection Report", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Fault Localization Report", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Fault Isolation Report", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Service Restoration Report", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Switching Operation Report", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Fault Waveform Analysis", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Fault Scenario Comparison", "Fault / FLISR", "m2_fault_flisr"),
    ReportTemplate("Renewable Generation Report", "Renewable", "m3_microgrid"),
    ReportTemplate("Renewable Forecasting Report", "Renewable", "m3_microgrid"),
    ReportTemplate("Battery Operation Report", "Renewable", "m3_microgrid"),
    ReportTemplate("Battery Dispatch Report", "Renewable", "m3_microgrid"),
    ReportTemplate("Energy Optimization Report", "Renewable", "m3_microgrid"),
    ReportTemplate("Renewable Curtailment Report", "Renewable", "m3_microgrid"),
    ReportTemplate("Peak Demand Analysis", "Renewable", "m3_microgrid"),
    ReportTemplate(
        "Distribution State-Estimation Report",
        "Grid Visibility",
        "m4_state_estimation",
    ),
    ReportTemplate("Voltage Profile Report", "Grid Visibility", "m4_state_estimation"),
    ReportTemplate("Phase Imbalance Report", "Grid Visibility", "m4_state_estimation"),
    ReportTemplate("Measurement Quality Report", "Grid Visibility", "m4_state_estimation"),
    ReportTemplate("Network Topology Report", "Grid Visibility", "m4_state_estimation"),
    ReportTemplate("Estimation Error Report", "Grid Visibility", "m4_state_estimation"),
    ReportTemplate("Energy Accounting Report", "Energy Loss", "m5_ntl_accounting"),
    ReportTemplate("Feeder Energy Balance Report", "Energy Loss", "m5_ntl_accounting"),
    ReportTemplate("Transformer Energy Balance Report", "Energy Loss", "m5_ntl_accounting"),
    ReportTemplate("Suspicious Consumption Report", "Energy Loss", "m5_ntl_accounting"),
    ReportTemplate("Meter Anomaly Report", "Energy Loss", "m5_ntl_accounting"),
    ReportTemplate("Estimated Distribution Losses Report", "Energy Loss", "m5_ntl_accounting"),
    ReportTemplate("AI Model Performance Report", "AI", "unified"),
    ReportTemplate("Prediction Accuracy Report", "AI", "unified"),
    ReportTemplate("Anomaly Detection Report", "AI", "unified"),
    ReportTemplate("Model Comparison Report", "AI", "unified"),
    ReportTemplate("Feature Importance Report", "AI", "unified"),
    ReportTemplate("Inference Performance Report", "AI", "unified"),
    ReportTemplate("Simulation Configuration Report", "Simulation", "unified"),
    ReportTemplate("Simulation Execution Report", "Simulation", "unified"),
    ReportTemplate("Simulation Output Report", "Simulation", "unified"),
    ReportTemplate("Scenario Performance Report", "Simulation", "unified"),
    ReportTemplate("Baseline vs Optimized Comparison", "Simulation", "unified"),
    ReportTemplate("Simulation Validation Report", "Simulation", "unified"),
)


class ReportCatalogDialog(QDialog):
    """Browse the 51-report engineering catalogue and select a report scope."""

    scope_selected: Signal = Signal(str)
    template_selected: Signal = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Report Centre — Engineering Report Catalogue")
        self.resize(900, 600)
        self._visible: list[ReportTemplate] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        self.summary_label = QLabel(
            f"{len(REPORT_TEMPLATES)} engineering report templates · "
            "CSV / JSON / PDF / PNG export · native Qt 6 light CAD"
        )
        self.summary_label.setFont(mono_font(9, bold=True))
        self.summary_label.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.summary_label)
        self.filter_combo = QComboBox()
        categories = ["All", *sorted({item.category for item in REPORT_TEMPLATES})]
        self.filter_combo.addItems(categories)
        layout.addWidget(self.filter_combo)
        self.template_table = QTableWidget()
        _configure_table(
            self.template_table,
            ["Report Title", "Category", "Report Scope", "Formats"],
        )
        layout.addWidget(self.template_table, 1)
        actions = QHBoxLayout()
        self.open_button = QPushButton("Open selected template in Reports pane")
        self.open_button.setProperty("accent", "true")
        actions.addWidget(self.open_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)
        self.filter_combo.currentTextChanged.connect(self._populate)
        self.template_table.doubleClicked.connect(
            lambda _index: self._open_selected()
        )
        self.open_button.clicked.connect(self._open_selected)
        self._populate("All")

    @property
    def templates(self) -> tuple[ReportTemplate, ...]:
        return REPORT_TEMPLATES

    def _filtered(self) -> list[ReportTemplate]:
        category = self.filter_combo.currentText()
        return [
            item
            for item in REPORT_TEMPLATES
            if category == "All" or item.category == category
        ]

    def _populate(self, _category: str = "All") -> None:
        items = self._filtered()
        _set_rows(
            self.template_table,
            [
                [item.name, item.category, item.scope, "CSV · JSON · PDF · PNG"]
                for item in items
            ],
        )
        self._visible = list(items)
        if items:
            self.template_table.selectRow(0)

    def _open_selected(self) -> None:
        row = self.template_table.currentRow()
        items = self._visible
        if not 0 <= row < len(items):
            return
        template = items[row]
        self.template_selected.emit(template.name, template.scope)
        self.scope_selected.emit(template.scope)
        self.accept()

    def selected_template(self) -> ReportTemplate | None:
        row = self.template_table.currentRow()
        items = self._visible
        if 0 <= row < len(items):
            return items[row]
        return None


# --------------------------------------------------------------------------- #
# Built-in documentation / help centre
# --------------------------------------------------------------------------- #
_DOC_TABS: tuple[tuple[str, str], ...] = (
    (
        "User Manual",
        "GRIDMIND Desktop v6.2.0 gets started automatically on the IEEE 13-bus "
        "feeder (Scenario A) with a pre-stepped live simulation.\n\n"
        "1. Use File > New/Open/Save to manage .gmd projects and recent files.\n"
        "2. Explore the white CAD One-Line Diagram: click assets, double-click "
        "for Asset Inspector details, right-click for Inspect, Zoom, Highlight "
        "Connected Path, Inject Overload/Fault and Copy Telemetry.\n"
        "3. Press Ctrl+F to search equipment, buses, branches and active alerts.\n"
        "4. Use the ribbon Study buttons or the left Workspace Navigator to switch "
        "between Overview, Digital Twin, Transformer, Fault, Renewable, Grid "
        "Visibility, Energy Loss, Scenario Lab and Reports studies.\n"
        "5. Use Tools > AI Model Manager for 8/8 SHA-256 verified ONNX models and "
        "real smoke inference; use Electrical Calculation & Unit Toolkit for "
        "3-phase, per-unit, NEMA VUF, voltage-drop and unit conversions.\n"
        "6. Alarms & Warnings supports severity/state/search filters, acknowledge, "
        "resolve, acknowledge-all, locate on SLD and CSV export.\n"
        "7. All telemetry is simulated. FLISR requires operator approval; NTL is "
        "audit-only with auto-disconnect disabled.",
    ),
    (
        "Technical Documentation",
        "Architecture: native PySide6 + PyQtGraph desktop shell, background QThread "
        "SimulationEngineBridge, OpenDSS three-phase unbalanced power flow, IEEE "
        "C57.91-2011 thermal ODEs, 8 SHA-256 verified ONNX Runtime models, "
        "three-phase WLS state estimation, HiGHS MILP BESS/renewable dispatch, "
        "FLISR radiality/power-flow verified restoration, M5 energy accounting "
        "and SQLite WAL offline store.\n\n"
        "Five coupled modules: M1 Transformer Intelligence, M2 Fault Intelligence "
        "& FLISR, M3 Renewable & Microgrid EMS, M4 Grid Visibility & State "
        "Estimation, M5 Energy Loss & NTL. The Unified Pillar fuses cross-module "
        "directives and computes platform health.\n\n"
        "Integration: optional local FastAPI generic Open-API compatibility "
        "gateway (GENERIC_OPEN_API_EMULATION, proprietary_sdk_used=False). "
        "No proprietary Ecrio SDK binaries are executed.",
    ),
    (
        "Formula Reference",
        "3-phase apparent power: S(kVA) = sqrt(3) x V_LL(kV) x I_L(A).\n"
        "Active/reactive power: P = S·PF, Q = S·sqrt(1-PF²).\n"
        "Per-unit impedance: Z_base = V_base(kV)² / S_base(MVA); "
        "I_base = S_base x 1000 / (sqrt(3)·V_base).\n"
        "NEMA voltage unbalance factor: VUF% = max|V_phase - V_avg| / V_avg x 100.\n"
        "ANSI C84.1 Range A normal voltage band: 0.95-1.05 p.u.\n"
        "Radial line-to-line voltage drop: ΔV = sqrt(3)·I·(R·cosφ + X·sinφ).\n"
        "IEEE C57.91 top-oil/hot-spot thermal ODEs with Arrhenius F_AA aging; "
        "% LoL is simulated interval loss of life, not a multi-year RUL claim.\n"
        "Unit conversions: 1 kW = 1.341022 hp; 1 Ω/km = 1.609344 Ω/mi; "
        "°F = °C x 9/5 + 32.",
    ),
    (
        "Supported Formats",
        "Native project: .gmd indented UTF-8 JSON (schema_version 1.0).\n"
        "Reports: CSV, JSON, PDF 1.4, PNG.\n"
        "Datasets: CSV, JSON, TXT, Excel-compatible XLSX, SQLite, OpenDSS .dss "
        "text previews, plus legacy Parquet/HDF5 roadmap.\n"
        "AI models: .onnx graphs with JSON manifests and SHA-256 digests.\n"
        "Network configuration: YAML feeder/scenario/sensor configs and official "
        "IEEE OpenDSS master files.\n"
        "Runtime storage: local SQLite WAL store and QSettings preferences.",
    ),
    (
        "Troubleshooting & FAQ",
        "Why is an alarm not shown? Check the severity/state filters and search box "
        "in Alarms & Warnings; reset filters to All.\n\n"
        "Why does a project open at IDLE step 0? New projects reset to the default "
        "IEEE 13 Scenario A state; press Run or Step +1 to advance.\n\n"
        "Why are FLISR switching actions disabled? Plans await operator approval; "
        "select an incident and use Approve Switching or Reject. Nothing is ever "
        "auto-executed.\n\n"
        "Why is NTL auto-disconnect unavailable? The platform is audit-only: "
        "auto_disconnect=False by contract, and remote consumer disconnection is "
        "not implemented.\n\n"
        "Why does Diagnostics show a skipped MQTT test? The optional live MQTT "
        "broker at 127.0.0.1:1883 is not required for offline operation.",
    ),
    (
        "Version History",
        "v6.2.0 — Industrial UI Polish: zero-clipping engineering ribbon, external "
        "plot legend bars, Scenario Lab card/table layout and compact Overview.\n"
        "v6.0.0 — Engineering Suite & MFS Traceability: .gmd project lifecycle, "
        "Ctrl+F search, SLD context injectors/path highlight, AI Model Manager with "
        "real 8-model smoke tests, 4-tab calculation/unit toolkit, live diagnostics "
        "JSON export, preferences, alarm lifecycle, table CSV exports, zero-overlap "
        "SLD labels and 2x HiDPI CAD icons.\n\n"
        "v5.0.0 / v5.1.0 — Classic ETAP Light CAD workstation, 4-zone layout, "
        "zero-overlap labels, real C57.91 forecast and three-phase plots.\n\n"
        "v4.0.0 — Native Qt 6 desktop workstation and background engine bridge.\n"
        "v3.0.0 — Interactive product layer, digital twin, scenario injectors and "
        "multi-format reports.\n"
        "v1.0-v2.0 — Ecrio review milestones and core five-module engine.",
    ),
)


class DocumentationDialog(QDialog):
    """Built-in user manual, technical docs, formulas, formats and FAQ."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("GRIDMIND Help — Manual & Technical Documentation")
        self.resize(920, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        self.tabs = QTabWidget()
        self.text_widgets: dict[str, QPlainTextEdit] = {}
        for title, content in _DOC_TABS:
            widget = QPlainTextEdit()
            widget.setReadOnly(True)
            widget.setPlainText(content)
            widget.setFont(mono_font(9))
            self.tabs.addTab(widget, title)
            self.text_widgets[title] = widget
        layout.addWidget(self.tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _button: self.accept())
        layout.addWidget(buttons)

    def select_tab(self, title: str) -> bool:
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == title:
                self.tabs.setCurrentIndex(index)
                return True
        return False

    def combined_text(self) -> str:
        return "\n\n".join(
            widget.toPlainText() for widget in self.text_widgets.values()
        )


__all__ = [
    "DATA_TABLES",
    "REPORT_TEMPLATES",
    "APIInspectorDialog",
    "DataExplorerDialog",
    "DatasetManagerDialog",
    "DocumentationDialog",
    "EventLogDialog",
    "ImportedDataset",
    "LogViewerDialog",
    "ReportCatalogDialog",
    "ReportTemplate",
    "SimulationConfigDialog",
    "SimulationHistoryDialog",
    "build_data_table",
    "build_event_rows",
    "read_dataset_file",
]
