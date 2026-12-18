"""CAD-grade interactive Electrical Single-Line Diagram (QGraphicsScene).

Renders the live :class:`DigitalTwinTopologySnapshot` using pure vector
``QPainter`` symbols (no raster images, no web view): substations, IEEE
dual-winding transformers with live callouts, SCADA breaker/switch squares,
PV/wind/BESS DER units, ANSI-colored bus nodes, consumer load arrows,
energization-colored feeder conductors, reverse-power-flow chevrons, fault
lightning overlays and an interactive energization legend.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.theme import (
    ACCENT,
    BACKUP_RESTORED_FEED,
    BG_CANVAS,
    BG_PANEL,
    BORDER,
    DE_ENERGIZED_ISOLATED,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
    qcolor,
    status_color,
)
from gridmind.schemas import DigitalTwinEdge, DigitalTwinNode, DigitalTwinTopologySnapshot

X_SCALE = 11.0
Y_FLIP = 70.0


@dataclass
class RenderOptions:
    """Mutable overlay toggles shared by every vector item in the scene."""

    voltage_coloring: bool = True
    loading_labels: bool = True
    fault_flisr_path: bool = True
    ntl_residual_zones: bool = True
    show_labels: bool = True
    ntl_buses: set[str] = field(default_factory=set)


def _polygon(points: list[tuple[float, float]]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _as_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


class ElectricalAssetItem(QGraphicsItem):
    """Base vector graphics item carrying a clickable asset payload."""

    def __init__(
        self,
        payload: dict[str, object],
        rect: QRectF,
        options: RenderOptions,
        *,
        z_value: float = 10.0,
    ) -> None:
        super().__init__()
        self.payload = payload
        self._rect = rect
        self.options = options
        self.asset_id = str(payload.get("asset_id", ""))
        self.setData(0, payload)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(z_value)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._rect.adjusted(-6.0, -6.0, 6.0, 6.0)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        raise NotImplementedError

    def _node_color(self) -> QColor:
        status = str(self.payload.get("status", "NORMAL"))
        if not self.options.voltage_coloring:
            if status in ("FAULTED", "CRITICAL", "OFFLINE"):
                return QColor(status_color(status))
            return QColor("#7FA6C9")
        voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
        if status in ("FAULTED", "OFFLINE"):
            return QColor(status_color(status))
        if status == "CRITICAL" or voltage < 0.95 or voltage > 1.05:
            return QColor(FAULT_CRITICAL)
        if status == "WARNING" or voltage < 0.97 or voltage > 1.03:
            return QColor(WARNING_RANGE_A)
        details = self.payload.get("inspector_details")
        if isinstance(details, dict) and bool(details.get("backup_restored")):
            return QColor(BACKUP_RESTORED_FEED)
        return QColor(ENERGIZED_NORMAL)

    def _is_selected(self) -> bool:
        return bool(self.isSelected())

    def _label_text(self) -> str:
        return str(self.payload.get("label") or self.asset_id)


class SubstationItem(ElectricalAssetItem):
    """Double-framed busbar header with grid source hatch and live badge."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        *,
        substation_import_kw: float | None = None,
    ) -> None:
        super().__init__(
            payload,
            QRectF(-34.0, -22.0, 150.0, 44.0),
            options,
            z_value=14.0,
        )
        self._substation_import_kw = substation_import_kw

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._node_color()
        pen = QPen(color, 2.2)
        if self._is_selected():
            pen = QPen(QColor(ACCENT), 3.0)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor(BG_PANEL, 235)))
        painter.drawRoundedRect(QRectF(-24.0, -18.0, 48.0, 36.0), 3.0, 3.0)
        painter.setPen(QPen(color, 1.2))
        painter.drawRoundedRect(QRectF(-19.0, -13.0, 38.0, 26.0), 2.0, 2.0)
        # Grid source hatch lines.
        painter.setPen(QPen(qcolor(color.name(), 170), 1.0))
        for offset in range(-14, 15, 5):
            painter.drawLine(
                QPointF(float(offset), -8.0), QPointF(float(offset), 8.0)
            )
        # Heavy busbar header.
        painter.setPen(QPen(color, 4.0))
        painter.drawLine(QPointF(-20.0, 12.0), QPointF(20.0, 12.0))
        if self.options.show_labels:
            painter.setPen(QPen(QColor(TEXT_PRIMARY)))
            painter.setFont(mono_font(8, bold=True))
            painter.drawText(
                QRectF(28.0, -20.0, 122.0, 18.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                self._label_text(),
            )
            voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
            kv = voltage * 4.16
            kw_text = (
                f"{self._substation_import_kw:,.0f} kW"
                if self._substation_import_kw is not None
                else "— kW"
            )
            painter.setPen(QPen(QColor(TEXT_SECONDARY)))
            painter.setFont(mono_font(8))
            painter.drawText(
                QRectF(28.0, -2.0, 122.0, 18.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                f"{kv:.2f} kV | {kw_text}",
            )
            painter.setPen(QPen(QColor(TEXT_SECONDARY)))
            painter.setFont(mono_font(7))
            painter.drawText(
                QRectF(-24.0, 20.0, 48.0, 14.0),
                int(Qt.AlignmentFlag.AlignCenter),
                "SOURCE",
            )


class TransformerItem(ElectricalAssetItem):
    """IEEE dual-interlocking winding circles with live telemetry callout."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-20.0, -18.0, 132.0, 36.0),
            options,
            z_value=15.0,
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._node_color()
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = (
            details if isinstance(details, dict) else {}
        )
        health = _as_float(detail_map.get("health_index"), 100.0)
        hot_spot = detail_map.get("hot_spot_c")
        loading = _as_float(self.payload.get("loading_pct"), 0.0)

        # Health ring around the dual-winding symbol.
        ring_pen = QPen(
            QColor(ENERGIZED_NORMAL)
            if health >= 85.0
            else QColor(WARNING_RANGE_A)
            if health >= 65.0
            else QColor(FAULT_CRITICAL),
            2.0,
        )
        painter.setPen(ring_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(-17.0, -17.0, 34.0, 34.0), 90 * 16, -int(health * 3.6 * 16))

        # Two interlocking winding circles.
        pen = QPen(QColor(ACCENT), 2.4) if self._is_selected() else QPen(color, 2.2)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor(BG_CANVAS, 235)))
        painter.drawEllipse(QPointF(-5.0, 0.0), 10.0, 10.0)
        painter.drawEllipse(QPointF(5.0, 0.0), 10.0, 10.0)
        painter.setPen(QPen(qcolor(color.name(), 180), 1.0))
        painter.drawLine(QPointF(-15.0, -7.0), QPointF(-15.0, 7.0))
        painter.drawLine(QPointF(15.0, -7.0), QPointF(15.0, 7.0))

        if self.options.show_labels:
            painter.setPen(QPen(QColor(TEXT_PRIMARY)))
            painter.setFont(mono_font(7, bold=True))
            painter.drawText(
                QRectF(22.0, -17.0, 112.0, 15.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                self._label_text().split(".")[-1],
            )
            painter.setFont(mono_font(7))
            if self.options.loading_labels:
                hot_text = (
                    f"{_as_float(hot_spot):.1f}°C"
                    if isinstance(hot_spot, (int, float))
                    else "—°C"
                )
                callout = f"{loading:.1f}% | {hot_text}"
            else:
                callout = f"{loading:.1f}%"
            callout_color = (
                FAULT_CRITICAL
                if loading >= 100.0
                else WARNING_RANGE_A
                if loading >= 85.0
                else TEXT_SECONDARY
            )
            painter.setPen(QPen(QColor(callout_color)))
            painter.drawText(
                QRectF(22.0, 0.0, 112.0, 15.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                callout,
            )


class BreakerSwitchItem(ElectricalAssetItem):
    """Classic SCADA square breaker / tie-switch symbol."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        midpoint: QPointF,
    ) -> None:
        super().__init__(
            payload,
            QRectF(-11.0, -11.0, 22.0, 22.0),
            options,
            z_value=18.0,
        )
        self.setPos(midpoint)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        closed = bool(self.payload.get("is_closed", True))
        edge_type = str(self.payload.get("edge_type", "FEEDER_LINE"))
        faulted = bool(self.payload.get("is_faulted_segment", False))
        proposed_tie = (
            edge_type == "TIE_SWITCH" and self.options.fault_flisr_path
        )
        rect = QRectF(-6.5, -6.5, 13.0, 13.0)
        if proposed_tie:
            painter.setPen(QPen(QColor(ACCENT), 2.0, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-3.5, -3.5, 3.5, 3.5), 2.0, 2.0)
        if faulted:
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 2.4))
            painter.setBrush(QBrush(qcolor(FAULT_CRITICAL, 120)))
        elif closed:
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 1.6))
            painter.setBrush(QBrush(QColor(FAULT_CRITICAL)))
        else:
            painter.setPen(QPen(QColor(ENERGIZED_NORMAL), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)
        if self._is_selected():
            painter.setPen(QPen(QColor(ACCENT), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-5.0, -5.0, 5.0, 5.0))


class DerUnitItem(ElectricalAssetItem):
    """Vector PV panel, wind turbine or BESS battery symbol."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-18.0, -18.0, 108.0, 36.0),
            options,
            z_value=16.0,
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._node_color()
        asset_type = str(self.payload.get("asset_type", "PV_DER"))
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = (
            details if isinstance(details, dict) else {}
        )
        pen = QPen(QColor(ACCENT), 2.2) if self._is_selected() else QPen(color, 1.8)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor(BG_PANEL, 230)))
        if asset_type == "PV_DER":
            painter.drawRoundedRect(QRectF(-12.0, -10.0, 24.0, 20.0), 2.0, 2.0)
            painter.setPen(QPen(color, 1.0))
            painter.drawLine(QPointF(-4.0, -10.0), QPointF(-4.0, 10.0))
            painter.drawLine(QPointF(4.0, -10.0), QPointF(4.0, 10.0))
            painter.drawLine(QPointF(-12.0, 0.0), QPointF(12.0, 0.0))
            painter.drawLine(QPointF(13.0, -13.0), QPointF(17.0, -17.0))
            painter.drawLine(QPointF(16.0, -11.0), QPointF(20.0, -13.0))
        elif asset_type == "WIND_DER":
            painter.drawLine(QPointF(0.0, 2.0), QPointF(0.0, 13.0))
            painter.drawLine(QPointF(-6.0, 13.0), QPointF(6.0, 13.0))
            hub = QPointF(0.0, -1.0)
            for angle_deg in (90.0, 210.0, 330.0):
                angle = math.radians(angle_deg)
                tip = QPointF(
                    hub.x() + 12.0 * math.cos(angle),
                    hub.y() - 12.0 * math.sin(angle),
                )
                painter.drawLine(hub, tip)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(hub, 2.4, 2.4)
        else:  # BESS battery cell + SoC bar
            painter.drawRoundedRect(QRectF(-12.0, -9.0, 24.0, 18.0), 2.5, 2.5)
            painter.drawRect(QRectF(12.0, -4.0, 3.0, 8.0))
            soc = _as_float(detail_map.get("soc_pct"), 50.0)
            soc_clamped = max(0.0, min(100.0, soc))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                QBrush(
                    QColor(ENERGIZED_NORMAL)
                    if soc_clamped >= 30.0
                    else QColor(WARNING_RANGE_A)
                )
            )
            fill_width = 20.0 * soc_clamped / 100.0
            painter.drawRect(QRectF(-10.0, -7.0, fill_width, 14.0))
        if self.options.show_labels:
            painter.setPen(QPen(QColor(TEXT_PRIMARY)))
            painter.setFont(mono_font(7, bold=True))
            painter.drawText(
                QRectF(20.0, -16.0, 88.0, 15.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                self._label_text(),
            )
            if self.options.loading_labels:
                if asset_type == "BESS":
                    soc = _as_float(detail_map.get("soc_pct"), 0.0)
                    power = _as_float(detail_map.get("power_kw"), 0.0)
                    line = f"SoC {soc:.1f}% | {power:+.1f} kW"
                elif asset_type == "PV_DER":
                    output = _as_float(detail_map.get("output_kw"), 0.0)
                    line = f"{output:.1f} kW"
                else:
                    output = _as_float(detail_map.get("output_kw"), 0.0)
                    line = f"{output:.1f} kW"
                painter.setPen(QPen(QColor(TEXT_SECONDARY)))
                painter.setFont(mono_font(7))
                painter.drawText(
                    QRectF(20.0, 0.0, 88.0, 15.0),
                    int(
                        Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignVCenter
                    ),
                    line,
                )


class BusNodeItem(ElectricalAssetItem):
    """Busbar tick / node colored by ANSI voltage and energization state."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-13.0, -13.0, 94.0, 26.0),
            options,
            z_value=12.0,
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._node_color()
        painter.setPen(QPen(color, 1.8))
        painter.setBrush(QBrush(qcolor(BG_CANVAS, 245)))
        painter.drawEllipse(QPointF(0.0, 0.0), 6.0, 6.0)
        painter.setPen(QPen(color, 2.0))
        painter.drawLine(QPointF(-10.0, 0.0), QPointF(10.0, 0.0))
        if self._is_selected():
            painter.setPen(QPen(QColor(ACCENT), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 10.0, 10.0)
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = (
            details if isinstance(details, dict) else {}
        )
        bus_id = str(detail_map.get("bus_id", "")).lower()
        if (
            self.options.ntl_residual_zones
            and bus_id in self.options.ntl_buses
        ):
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 11.0, 11.0)
        if self.options.show_labels:
            painter.setPen(QPen(QColor(TEXT_PRIMARY)))
            painter.setFont(mono_font(7, bold=True))
            painter.drawText(
                QRectF(12.0, -12.0, 82.0, 13.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                self._label_text(),
            )
            if self.options.loading_labels:
                voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
                painter.setPen(QPen(QColor(TEXT_SECONDARY)))
                painter.setFont(mono_font(7))
                painter.drawText(
                    QRectF(12.0, 1.0, 82.0, 13.0),
                    int(
                        Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignVCenter
                    ),
                    f"{voltage:.3f} pu",
                )


class LoadNodeItem(ElectricalAssetItem):
    """Downward consumer-load arrow colored by host bus energization."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-16.0, -16.0, 102.0, 32.0),
            options,
            z_value=11.0,
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._node_color()
        painter.setPen(QPen(QColor(ACCENT), 2.2) if self._is_selected() else QPen(color, 1.8))
        painter.setBrush(QBrush(qcolor(BG_PANEL, 235)))
        painter.drawLine(QPointF(0.0, -9.0), QPointF(0.0, 7.0))
        painter.drawPolygon(
            _polygon([(-4.5, 5.0), (4.5, 5.0), (0.0, 12.0)])
        )
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = (
            details if isinstance(details, dict) else {}
        )
        bus_id = str(detail_map.get("bus_id", "")).lower()
        if (
            self.options.ntl_residual_zones
            and bus_id in self.options.ntl_buses
        ):
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.6, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 12.0, 12.0)
        if self.options.show_labels:
            painter.setPen(QPen(QColor(TEXT_PRIMARY)))
            painter.setFont(mono_font(7))
            painter.drawText(
                QRectF(14.0, -14.0, 86.0, 14.0),
                int(
                    Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignVCenter
                ),
                self._label_text(),
            )
            if self.options.loading_labels:
                kw = detail_map.get("actual_kw")
                if isinstance(kw, (int, float)):
                    painter.setPen(QPen(QColor(TEXT_SECONDARY)))
                    painter.setFont(mono_font(7))
                    painter.drawText(
                        QRectF(14.0, 0.0, 86.0, 14.0),
                        int(
                            Qt.AlignmentFlag.AlignLeft
                            | Qt.AlignmentFlag.AlignVCenter
                        ),
                        f"{_as_float(kw):.1f} kW",
                    )


class FeederEdgeItem(ElectricalAssetItem):
    """Feeder conductor / transformer link / switch connection line."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        start: QPointF,
        end: QPointF,
    ) -> None:
        rect = QRectF(start, end).normalized().adjusted(-6.0, -6.0, 6.0, 6.0)
        super().__init__(payload, rect, options, z_value=4.0)
        self.start = start
        self.end = end
        self._path = QPainterPath(start)
        self._path.lineTo(end)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(10.0)
        return stroker.createStroke(self._path)

    def _edge_color(self) -> QColor:
        faulted = bool(self.payload.get("is_faulted_segment", False))
        closed = bool(self.payload.get("is_closed", True))
        edge_type = str(self.payload.get("edge_type", "FEEDER_LINE"))
        loading = _as_float(self.payload.get("loading_pct"), 0.0)
        if faulted and self.options.fault_flisr_path:
            return QColor(FAULT_CRITICAL)
        if not closed:
            return QColor(DE_ENERGIZED_ISOLATED)
        if edge_type == "TIE_SWITCH" and self.options.fault_flisr_path:
            return QColor(ACCENT)
        if edge_type == "TRANSFORMER_LINK":
            return QColor(ENERGIZED_NORMAL)
        if loading >= 100.0:
            return QColor(FAULT_CRITICAL)
        if loading >= 85.0:
            return QColor(WARNING_RANGE_A)
        return QColor(ENERGIZED_NORMAL)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._edge_color()
        closed = bool(self.payload.get("is_closed", True))
        faulted = bool(self.payload.get("is_faulted_segment", False))
        edge_type = str(self.payload.get("edge_type", "FEEDER_LINE"))
        pen_style = Qt.PenStyle.DashLine if not closed else Qt.PenStyle.SolidLine
        if edge_type == "TIE_SWITCH" and self.options.fault_flisr_path:
            pen_style = Qt.PenStyle.DashLine
        if faulted and self.options.fault_flisr_path:
            glow = QPen(qcolor(FAULT_CRITICAL, 75), 9.0)
            glow.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(glow)
            painter.drawLine(self.start, self.end)
        pen = QPen(color, 2.4)
        pen.setStyle(pen_style)
        if self._is_selected():
            pen = QPen(QColor(ACCENT), 3.2)
        painter.setPen(pen)
        painter.drawLine(self.start, self.end)
        # Reverse power flow directional chevron.
        if bool(self.payload.get("reverse_power_flow", False)):
            dx = self.end.x() - self.start.x()
            dy = self.end.y() - self.start.y()
            length = math.hypot(dx, dy)
            if length > 1e-6:
                ux, uy = dx / length, dy / length
                # Reverse flow chevron points from to_node back toward from_node.
                cx = self.start.x() + dx * 0.58
                cy = self.start.y() + dy * 0.58
                tip = QPointF(cx - ux * 7.0, cy - uy * 7.0)
                base = QPointF(cx + ux * 5.0, cy + uy * 5.0)
                px, py = -uy * 5.0, ux * 5.0
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(WARNING_RANGE_A)))
                painter.drawPolygon(
                    QPolygonF(
                        [
                            tip,
                            QPointF(base.x() + px, base.y() + py),
                            QPointF(base.x() - px, base.y() - py),
                        ]
                    )
                )


class FaultOverlayItem(QGraphicsItem):
    """High-visibility crimson/yellow lightning triangle on a faulted asset."""

    def __init__(self, position: QPointF) -> None:
        super().__init__()
        self.setPos(position)
        self.setZValue(50.0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-14.0, -16.0, 28.0, 30.0)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(WARNING_RANGE_A), 2.0))
        painter.setBrush(QBrush(QColor(FAULT_CRITICAL)))
        painter.drawPolygon(
            _polygon([(-11.0, 10.0), (0.0, -13.0), (11.0, 10.0)])
        )
        bolt = QPainterPath(QPointF(2.5, -9.0))
        bolt.lineTo(-4.0, 1.0)
        bolt.lineTo(0.5, 1.0)
        bolt.lineTo(-2.0, 8.5)
        bolt.lineTo(5.0, -2.0)
        bolt.lineTo(1.0, -2.0)
        bolt.closeSubpath()
        painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.2))
        painter.setBrush(QBrush(QColor(WARNING_RANGE_A)))
        painter.drawPath(bolt)


class EnergizationLegend(QFrame):
    """Floating translucent energization & status legend overlay."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.setStyleSheet(
            f"QFrame {{ background-color: rgba(11, 15, 20, 215); "
            f"border: 1px solid {BORDER}; border-radius: 6px; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(3)
        title = QLabel("ENERGIZATION & STATUS")
        title.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-weight: 700; font-size: 8pt;"
        )
        layout.addWidget(title)
        self.legend_labels: list[QLabel] = []
        entries = (
            (ENERGIZED_NORMAL, "Energized / normal"),
            (BACKUP_RESTORED_FEED, "Backup restored feed"),
            (WARNING_RANGE_A, "ANSI Range A warning"),
            (FAULT_CRITICAL, "Fault / critical"),
            (DE_ENERGIZED_ISOLATED, "De-energized / isolated"),
            ("#FF3D57", "■ CLOSED switch · □ OPEN switch"),
            (ACCENT, "◌ Proposed FLISR restoration tie"),
        )
        for color, text in entries:
            label = QLabel(f"● {text}")
            label.setStyleSheet(
                f"color: {color}; font-family: 'DejaVu Sans Mono'; "
                "font-size: 7.5pt; background: transparent;"
            )
            layout.addWidget(label)
            self.legend_labels.append(label)
        self.adjustSize()


class SingleLineDiagramView(QGraphicsView):
    """Interactive zoom/pan CAD single-line diagram over QGraphicsScene."""

    asset_selected: Signal = Signal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
        auto_fit: bool = True,
    ) -> None:
        super().__init__(parent)
        self.compact = compact
        self.auto_fit = auto_fit
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QBrush(QColor(BG_CANVAS)))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumSize(320, 240)
        self._options = RenderOptions()
        self._zoom = 1.0
        self._topology: DigitalTwinTopologySnapshot | None = None
        self._substation_import_kw: float | None = None
        self._last_selected_id: str | None = None
        self.node_items: dict[str, ElectricalAssetItem] = {}
        self.edge_items: dict[str, FeederEdgeItem] = {}
        self.switch_items: dict[str, BreakerSwitchItem] = {}
        self.fault_overlays: list[FaultOverlayItem] = []
        self.legend_overlay = EnergizationLegend(self.viewport())
        self.legend_overlay.show()
        self.legend_overlay.setVisible(not compact)
        self._position_legend()

    # ------------------------------ properties ----------------------------- #
    @property
    def options(self) -> RenderOptions:
        return self._options

    @property
    def last_selected_id(self) -> str | None:
        return self._last_selected_id

    @property
    def node_count(self) -> int:
        return len(self.node_items)

    @property
    def edge_count(self) -> int:
        return len(self.edge_items)

    # ------------------------------ topology ------------------------------- #
    def set_topology(
        self,
        snapshot: DigitalTwinTopologySnapshot,
        *,
        substation_import_kw: float | None = None,
        ntl_buses: set[str] | None = None,
    ) -> None:
        """Rebuild the entire vector scene from one topology snapshot."""
        self._topology = snapshot
        self._substation_import_kw = substation_import_kw
        self._options.ntl_buses = {
            str(bus).lower() for bus in (ntl_buses or set())
        }
        self._scene.clear()
        self.node_items.clear()
        self.edge_items.clear()
        self.switch_items.clear()
        self.fault_overlays.clear()
        self._last_selected_id = None
        if not snapshot.nodes:
            return

        positions: dict[str, QPointF] = {}
        for node in snapshot.nodes:
            positions[node.node_id] = QPointF(
                float(node.x) * X_SCALE,
                (Y_FLIP - float(node.y)) * X_SCALE,
            )

        for edge in snapshot.edges:
            start = positions.get(edge.from_node)
            end = positions.get(edge.to_node)
            if start is None or end is None:
                continue
            payload = self._edge_payload(edge)
            edge_item = FeederEdgeItem(payload, self._options, start, end)
            self._scene.addItem(edge_item)
            self.edge_items[edge.edge_id] = edge_item
            midpoint = QPointF(
                (start.x() + end.x()) / 2.0, (start.y() + end.y()) / 2.0
            )
            if edge.edge_type in ("SECTIONALIZING_SWITCH", "TIE_SWITCH"):
                switch_item = BreakerSwitchItem(
                    payload, self._options, midpoint
                )
                self._scene.addItem(switch_item)
                self.switch_items[edge.edge_id] = switch_item
            if edge.is_faulted_segment and self._options.fault_flisr_path:
                overlay = FaultOverlayItem(midpoint)
                self._scene.addItem(overlay)
                self.fault_overlays.append(overlay)

        for node in snapshot.nodes:
            position = positions[node.node_id]
            payload = self._node_payload(node)
            item = self._build_node_item(node, payload)
            item.setPos(position)
            self._scene.addItem(item)
            self.node_items[node.node_id] = item
            if node.status == "FAULTED":
                overlay = FaultOverlayItem(
                    QPointF(position.x() + 10.0, position.y() - 12.0)
                )
                self._scene.addItem(overlay)
                self.fault_overlays.append(overlay)

        bounds = self._scene.itemsBoundingRect().adjusted(-50.0, -50.0, 50.0, 50.0)
        self._scene.setSceneRect(bounds)
        if self.auto_fit:
            self.fit_to_view()
        self._scene.update()

    def _node_payload(self, node: DigitalTwinNode) -> dict[str, object]:
        return {
            "kind": "node",
            "asset_id": node.node_id,
            "node_id": node.node_id,
            "asset_type": node.asset_type,
            "label": node.label or node.node_id,
            "status": node.status,
            "voltage_pu": float(node.voltage_pu),
            "loading_pct": float(node.loading_pct),
            "observability_tier": node.observability_tier,
            "x": float(node.x),
            "y": float(node.y),
            "inspector_details": dict(node.inspector_details),
        }

    def _edge_payload(self, edge: DigitalTwinEdge) -> dict[str, object]:
        return {
            "kind": "edge",
            "asset_id": edge.edge_id,
            "edge_id": edge.edge_id,
            "asset_type": edge.edge_type,
            "label": edge.label or edge.edge_id,
            "edge_type": edge.edge_type,
            "from_node": edge.from_node,
            "to_node": edge.to_node,
            "is_closed": bool(edge.is_closed),
            "loading_pct": float(edge.loading_pct),
            "reverse_power_flow": bool(edge.reverse_power_flow),
            "is_faulted_segment": bool(edge.is_faulted_segment),
            "status": "FAULTED" if edge.is_faulted_segment else "NORMAL",
        }

    def _build_node_item(
        self, node: DigitalTwinNode, payload: dict[str, object]
    ) -> ElectricalAssetItem:
        if node.asset_type == "SUBSTATION":
            return SubstationItem(
                payload,
                self._options,
                substation_import_kw=self._substation_import_kw,
            )
        if node.asset_type == "TRANSFORMER":
            return TransformerItem(payload, self._options)
        if node.asset_type in ("PV_DER", "WIND_DER", "BESS"):
            return DerUnitItem(payload, self._options)
        if node.asset_type == "CONSUMER_LOAD":
            return LoadNodeItem(payload, self._options)
        return BusNodeItem(payload, self._options)

    # ------------------------------ selection ------------------------------ #
    def select_asset(self, asset_id: str) -> bool:
        """Select an asset by id, update highlight and emit asset_selected."""
        item: ElectricalAssetItem | None = self.node_items.get(asset_id)
        if item is None:
            item = self.edge_items.get(asset_id)
        if item is None:
            item = self.switch_items.get(asset_id)
        if item is None:
            return False
        self._scene.clearSelection()
        item.setSelected(True)
        self._last_selected_id = asset_id
        self._scene.update()
        self.asset_selected.emit(dict(item.payload))
        return True

    def asset_payload(self, asset_id: str) -> dict[str, object] | None:
        """Return the payload for a node / edge / switch item if present."""
        item: ElectricalAssetItem | None = self.node_items.get(asset_id)
        if item is None:
            item = self.edge_items.get(asset_id)
        if item is None:
            item = self.switch_items.get(asset_id)
        return dict(item.payload) if item is not None else None

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            for scene_item in self._scene.items(scene_pos):
                if isinstance(scene_item, ElectricalAssetItem):
                    self.select_asset(scene_item.asset_id)
                    break
        super().mousePressEvent(event)

    # ------------------------------- zoom / pan ---------------------------- #
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta > 0:
            self.scale_view(1.15)
        elif delta < 0:
            self.scale_view(1.0 / 1.15)
        event.accept()

    def scale_view(self, factor: float) -> None:
        """Scale the view under the cursor with bounded zoom."""
        target = max(0.15, min(8.0, self._zoom * factor))
        effective = target / self._zoom if self._zoom > 1e-9 else 1.0
        if abs(effective - 1.0) > 1e-9:
            self.scale(effective, effective)
            self._zoom = target

    def zoom_in(self) -> None:
        self.scale_view(1.25)

    def zoom_out(self) -> None:
        self.scale_view(0.8)

    def fit_to_view(self) -> None:
        """Fit the entire electrical topology into the viewport."""
        rect = self._scene.itemsBoundingRect()
        if rect.isEmpty():
            return
        self.fitInView(
            rect.adjusted(-40.0, -40.0, 40.0, 40.0),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        self._zoom = 1.0

    def reset_view(self) -> None:
        self.fit_to_view()

    # ------------------------------ overlay toggles ------------------------ #
    def set_overlay_option(self, name: str, enabled: bool) -> None:
        """Update one overlay option and repaint the vector scene."""
        if name == "voltage_coloring":
            self._options.voltage_coloring = bool(enabled)
        elif name == "loading_labels":
            self._options.loading_labels = bool(enabled)
        elif name == "fault_flisr_path":
            self._options.fault_flisr_path = bool(enabled)
        elif name == "ntl_residual_zones":
            self._options.ntl_residual_zones = bool(enabled)
        elif name == "show_labels":
            self._options.show_labels = bool(enabled)
        self._scene.update()

    def toggle_telemetry_labels(self) -> bool:
        """Toggle telemetry label de-cluttering and return the new state."""
        new_state = not self._options.show_labels
        self._options.show_labels = new_state
        self._scene.update()
        return new_state

    # ------------------------------ viewport events ------------------------ #
    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_legend()

    def _position_legend(self) -> None:
        self.legend_overlay.adjustSize()
        self.legend_overlay.move(12, 12)
        self.legend_overlay.raise_()
