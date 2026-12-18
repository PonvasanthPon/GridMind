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
    QFontMetricsF,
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

PILL_BG = QColor(8, 12, 18, 215)
PILL_BORDER = "#253244"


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


def _orthogonal_points(start: QPointF, end: QPointF) -> list[QPointF]:
    """Return a 90-degree Manhattan Z-bend route from start to end."""
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    if abs(dx) < 1e-6 or abs(dy) < 1e-6:
        return [start, end]
    mid_x = start.x() + dx / 2.0
    return [
        start,
        QPointF(mid_x, start.y()),
        QPointF(mid_x, end.y()),
        end,
    ]


def _pill_width(text: str, *, bold: bool = False, font_size: int = 12) -> float:
    font = mono_font(font_size, bold=bold)
    metrics = QFontMetricsF(font)
    return max(68.0, float(metrics.horizontalAdvance(text)) + 20.0)


def _draw_pill(
    painter: QPainter,
    x: float,
    y: float,
    text: str,
    *,
    text_color: str = TEXT_PRIMARY,
    bold: bool = False,
    font_size: int = 12,
    center_x: float | None = None,
) -> QRectF:
    """Draw a crisp dark translucent telemetry pill and return its rect."""
    font = mono_font(font_size, bold=bold)
    width = _pill_width(text, bold=bold, font_size=font_size)
    height = 28.0 if font_size >= 12 else 25.0
    left = x if center_x is None else center_x - width / 2.0
    rect = QRectF(left, y, width, height)
    painter.setPen(QPen(QColor(PILL_BORDER), 1.2))
    painter.setBrush(QBrush(PILL_BG))
    painter.drawRoundedRect(rect, 5.0, 5.0)
    painter.setFont(font)
    painter.setPen(QPen(QColor(text_color)))
    painter.drawText(
        rect.adjusted(9.0, 0.0, -6.0, 0.0),
        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
        text,
    )
    return rect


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
    """Double-framed busbar header with grid source hatch and live pill."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        *,
        substation_import_kw: float | None = None,
    ) -> None:
        super().__init__(
            payload,
            QRectF(-200.0, -56.0, 420.0, 96.0),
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
        painter.setPen(QPen(qcolor(color.name(), 170), 1.0))
        for offset in range(-14, 15, 5):
            painter.drawLine(
                QPointF(float(offset), -8.0), QPointF(float(offset), 8.0)
            )
        painter.setPen(QPen(color, 4.5))
        painter.drawLine(QPointF(-20.0, 12.0), QPointF(20.0, 12.0))
        if self.options.show_labels:
            voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
            kv = voltage * 4.16
            kw_text = (
                f"{self._substation_import_kw:,.0f} kW"
                if self._substation_import_kw is not None
                else "— kW"
            )
            _draw_pill(
                painter,
                0.0,
                -48.0,
                f"Substation · {kv:.2f} kV | {kw_text}",
                text_color=TEXT_PRIMARY,
                bold=True,
                font_size=13,
                center_x=0.0,
            )
            painter.setPen(QPen(QColor(TEXT_SECONDARY)))
            painter.setFont(mono_font(7))
            painter.drawText(
                QRectF(-24.0, 20.0, 48.0, 14.0),
                int(Qt.AlignmentFlag.AlignCenter),
                "SOURCE",
            )


class TransformerItem(ElectricalAssetItem):
    """IEEE dual-interlocking winding circles with live telemetry pill."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-130.0, -24.0, 260.0, 72.0),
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
        painter.drawArc(
            QRectF(-17.0, -17.0, 34.0, 34.0),
            90 * 16,
            -int(health * 3.6 * 16),
        )
        pen = QPen(QColor(ACCENT), 2.4) if self._is_selected() else QPen(color, 2.2)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor(BG_CANVAS, 235)))
        painter.drawEllipse(QPointF(-5.0, 0.0), 10.0, 10.0)
        painter.drawEllipse(QPointF(5.0, 0.0), 10.0, 10.0)
        painter.setPen(QPen(qcolor(color.name(), 180), 1.0))
        painter.drawLine(QPointF(-15.0, -7.0), QPointF(-15.0, 7.0))
        painter.drawLine(QPointF(15.0, -7.0), QPointF(15.0, 7.0))

        if self.options.show_labels:
            short_name = self._label_text().split(".")[-1]
            if self.options.loading_labels:
                hot_text = (
                    f"{_as_float(hot_spot):.1f}°C"
                    if isinstance(hot_spot, (int, float))
                    else "—°C"
                )
                text = f"{short_name} · {loading:.1f}% | {hot_text}"
                text_color = (
                    FAULT_CRITICAL
                    if loading >= 100.0
                    else WARNING_RANGE_A
                    if loading >= 85.0
                    else TEXT_PRIMARY
                )
            else:
                text = short_name
                text_color = TEXT_PRIMARY
            _draw_pill(
                painter,
                0.0,
                20.0,
                text,
                text_color=text_color,
                bold=True,
                font_size=12,
                center_x=0.0,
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
    """Vector PV panel, wind turbine or BESS battery symbol with pill."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-20.0, -24.0, 230.0, 48.0),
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
        else:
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
            label = self._label_text()
            compact = label.replace("gridmind_pv_", "PV ").replace(
                "gridmind_bess_", "BESS "
            ).replace("gridmind_wind_", "Wind ")
            if self.options.loading_labels:
                if asset_type == "BESS":
                    soc = _as_float(detail_map.get("soc_pct"), 0.0)
                    text = f"{compact} · SoC {soc:.1f}%"
                elif asset_type == "PV_DER":
                    output = _as_float(detail_map.get("output_kw"), 0.0)
                    text = f"{compact} · {output:.1f} kW"
                else:
                    output = _as_float(detail_map.get("output_kw"), 0.0)
                    text = f"{compact} · {output:.1f} kW"
            else:
                text = compact
            _draw_pill(
                painter,
                18.0,
                -12.0,
                text,
                text_color=TEXT_PRIMARY,
                bold=True,
                font_size=11,
            )


class BusNodeItem(ElectricalAssetItem):
    """ANSI-colored busbar bar/node with translucent telemetry pill."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-140.0, -48.0, 280.0, 88.0),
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
        degree = int(_as_float(self.payload.get("branch_degree"), 0.0))
        bar_half = 18.0 if degree >= 3 else 12.0
        bar_width = 4.5 if degree >= 3 else 3.2
        painter.setPen(QPen(color, bar_width))
        painter.drawLine(QPointF(-bar_half, 0.0), QPointF(bar_half, 0.0))
        painter.setPen(QPen(color, 1.4))
        painter.setBrush(QBrush(QColor(color)))
        painter.drawEllipse(QPointF(0.0, 0.0), 3.8, 3.8)
        if self._is_selected():
            painter.setPen(QPen(QColor(ACCENT), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 11.0, 11.0)
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = (
            details if isinstance(details, dict) else {}
        )
        bus_id = str(detail_map.get("bus_id", "")).lower()
        if self.options.ntl_residual_zones and bus_id in self.options.ntl_buses:
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 12.0, 12.0)
        if self.options.show_labels:
            label = self._label_text()
            if self.options.loading_labels:
                voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
                text = f"{label} · {voltage:.3f} pu"
            else:
                text = label
            _draw_pill(
                painter,
                0.0,
                -44.0,
                text,
                text_color=TEXT_PRIMARY,
                bold=True,
                font_size=13,
                center_x=0.0,
            )


class LoadNodeItem(ElectricalAssetItem):
    """Downward consumer-load arrow with compact telemetry pill."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-18.0, -24.0, 200.0, 48.0),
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
        painter.setPen(
            QPen(QColor(ACCENT), 2.2)
            if self._is_selected()
            else QPen(color, 1.8)
        )
        painter.setBrush(QBrush(qcolor(BG_PANEL, 235)))
        painter.drawLine(QPointF(0.0, -9.0), QPointF(0.0, 7.0))
        painter.drawPolygon(_polygon([(-4.5, 5.0), (4.5, 5.0), (0.0, 12.0)]))
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = (
            details if isinstance(details, dict) else {}
        )
        bus_id = str(detail_map.get("bus_id", "")).lower()
        if self.options.ntl_residual_zones and bus_id in self.options.ntl_buses:
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.6, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 12.0, 12.0)
        if self.options.show_labels:
            label = self._label_text()
            kw = detail_map.get("actual_kw")
            if self.options.loading_labels and isinstance(kw, (int, float)):
                text = f"{label} · {_as_float(kw):.1f} kW"
            else:
                text = label
            _draw_pill(
                painter,
                16.0,
                -12.0,
                text,
                text_color=TEXT_PRIMARY,
                bold=False,
                font_size=11,
            )


class FeederEdgeItem(ElectricalAssetItem):
    """Orthogonal 90-degree feeder conductor with directional power arrows."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        start: QPointF,
        end: QPointF,
    ) -> None:
        self.start = start
        self.end = end
        self.points = _orthogonal_points(start, end)
        self._path = QPainterPath(self.points[0])
        for point in self.points[1:]:
            self._path.lineTo(point)
        rect = self._path.boundingRect().adjusted(-4.0, -4.0, 4.0, 4.0)
        super().__init__(payload, rect, options, z_value=4.0)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(10.0)
        return stroker.createStroke(self._path)

    def midpoint(self) -> QPointF:
        if self._path.length() <= 1e-6:
            return QPointF(self.start)
        return self._path.pointAtPercent(0.5)

    def _point_and_angle(self, fraction: float) -> tuple[QPointF, float]:
        segments: list[tuple[QPointF, QPointF, float]] = []
        total = 0.0
        for left, right in zip(self.points, self.points[1:], strict=False):
            length = math.hypot(right.x() - left.x(), right.y() - left.y())
            if length > 1e-6:
                segments.append((left, right, length))
                total += length
        if total <= 1e-6 or not segments:
            return QPointF(self.start), 0.0
        target = max(0.0, min(1.0, fraction)) * total
        traversed = 0.0
        for left, right, length in segments:
            if traversed + length >= target or (left, right, length) == segments[-1]:
                local = (target - traversed) / length if length > 1e-9 else 0.0
                local = max(0.0, min(1.0, local))
                point = QPointF(
                    left.x() + (right.x() - left.x()) * local,
                    left.y() + (right.y() - left.y()) * local,
                )
                angle = math.degrees(
                    math.atan2(right.y() - left.y(), right.x() - left.x())
                )
                return point, angle
            traversed += length
        return QPointF(self.end), 0.0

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

    def _draw_arrow(
        self,
        painter: QPainter,
        fraction: float,
        *,
        reverse: bool,
        color: QColor,
    ) -> None:
        point, angle = self._point_and_angle(fraction)
        if reverse:
            angle += 180.0
        angle_rad = math.radians(angle)
        ux = math.cos(angle_rad)
        uy = math.sin(angle_rad)
        px = -uy
        py = ux
        tip = QPointF(point.x() + ux * 7.0, point.y() + uy * 7.0)
        base = QPointF(point.x() - ux * 4.0, point.y() - uy * 4.0)
        left = QPointF(base.x() + px * 4.5, base.y() + py * 4.5)
        right = QPointF(base.x() - px * 4.5, base.y() - py * 4.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawPolygon(QPolygonF([tip, left, right]))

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
            glow.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(glow)
            painter.drawPath(self._path)
        pen = QPen(color, 2.4)
        pen.setStyle(pen_style)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if self._is_selected():
            pen = QPen(QColor(ACCENT), 3.2)
        painter.setPen(pen)
        painter.drawPath(self._path)
        if closed and edge_type != "TIE_SWITCH":
            self._draw_arrow(painter, 0.64, reverse=False, color=color)
        if bool(self.payload.get("reverse_power_flow", False)):
            self._draw_arrow(
                painter,
                0.36,
                reverse=True,
                color=QColor(BACKUP_RESTORED_FEED),
            )


class TapStubItem(QGraphicsItem):
    """Short orthogonal tap stub connecting a host bus to a leaf asset."""

    def __init__(
        self, start: QPointF, end: QPointF, color: QColor
    ) -> None:
        super().__init__()
        self.start = start
        self.end = end
        self.color = color
        self.points = _orthogonal_points(start, end)
        self._path = QPainterPath(self.points[0])
        for point in self.points[1:]:
            self._path.lineTo(point)
        self.setZValue(3.0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._path.boundingRect().adjusted(-4.0, -4.0, 4.0, 4.0)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(6.0)
        return stroker.createStroke(self._path)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(qcolor(self.color.name(), 185), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(self._path)
        painter.setPen(QPen(self.color, 1.0))
        painter.setBrush(QBrush(self.color))
        painter.drawEllipse(self.end, 2.2, 2.2)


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
        self.tap_stub_items: list[TapStubItem] = []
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
        self.tap_stub_items.clear()
        self.fault_overlays.clear()
        self._last_selected_id = None
        if not snapshot.nodes:
            return

        positions: dict[str, QPointF] = {
            node.node_id: QPointF(float(node.x), float(node.y))
            for node in snapshot.nodes
        }
        branch_degree: dict[str, int] = {}
        for edge in snapshot.edges:
            for node_id in (edge.from_node, edge.to_node):
                if node_id.startswith("bus:"):
                    branch_degree[node_id] = branch_degree.get(node_id, 0) + 1

        for edge in snapshot.edges:
            start = positions.get(edge.from_node)
            end = positions.get(edge.to_node)
            if start is None or end is None:
                continue
            payload = self._edge_payload(edge)
            edge_item = FeederEdgeItem(payload, self._options, start, end)
            self._scene.addItem(edge_item)
            self.edge_items[edge.edge_id] = edge_item
            midpoint = edge_item.midpoint()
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
            payload = self._node_payload(
                node, branch_degree=branch_degree.get(node.node_id, 0)
            )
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

        # Orthogonal tap stubs from each host bus to attached loads/PV/BESS/Wind.
        for node in snapshot.nodes:
            if node.asset_type not in (
                "PV_DER",
                "WIND_DER",
                "BESS",
                "CONSUMER_LOAD",
            ):
                continue
            details = node.inspector_details
            host_bus = str(details.get("bus_id", "")).lower()
            host_position = positions.get(f"bus:{host_bus}")
            node_position = positions.get(node.node_id)
            if host_position is None or node_position is None:
                continue
            stub = TapStubItem(
                host_position,
                node_position,
                QColor(status_color(node.status)),
            )
            self._scene.addItem(stub)
            self.tap_stub_items.append(stub)

        bounds = self._scene.itemsBoundingRect().adjusted(-40.0, -40.0, 40.0, 40.0)
        self._scene.setSceneRect(bounds)
        if self.auto_fit:
            self.fit_to_view()
        self._position_legend()
        self._scene.update()

    def _node_payload(
        self, node: DigitalTwinNode, *, branch_degree: int = 0
    ) -> dict[str, object]:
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
            "branch_degree": int(branch_degree),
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
        if self.auto_fit and abs(self._zoom - 1.0) < 1e-9:
            self.fit_to_view()
        self._position_legend()

    def _position_legend(self) -> None:
        self.legend_overlay.adjustSize()
        bottom_left_y = max(
            12,
            self.viewport().height() - self.legend_overlay.height() - 12,
        )
        self.legend_overlay.move(12, bottom_left_y)
        self.legend_overlay.raise_()
