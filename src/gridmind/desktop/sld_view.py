"""Classic ETAP Light CAD One-Line Diagram (QGraphicsScene).

Pure white dotted drafting canvas with bold navy busbars, crisp black IEEE
electrical symbols, red/green breaker squares, orthogonal black Manhattan
conductors, inline red P / blue Q load-flow annotations, dark-slate voltage
labels, ETAP-style yellow overload caution boxes, fault lightning + TRIPPED
markers and a toggleable translucent green-yellow-red voltage contour heatmap.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QFontMetricsF,
    QImage,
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
    QApplication,
    QFrame,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QMenu,
    QStyleOptionGraphicsItem,
    QWidget,
)

from gridmind.desktop.theme import (
    ACCENT,
    BG_CANVAS,
    BLACK_SYMBOL,
    BLUE_Q,
    BUS_VOLTAGE_TEXT,
    CAUTION_BG,
    CAUTION_BORDER,
    CAUTION_TEXT,
    CLOSED_BREAKER_RED,
    CRITICAL_BG,
    CRITICAL_TEXT,
    DE_ENERGIZED_ISOLATED,
    FAULT_CRITICAL,
    FEEDER_BLACK,
    FLISR_TIE_BLUE,
    GRID_DOT,
    NAVY_BUS,
    OPEN_BREAKER_GREEN,
    RED_POWER,
    TEXT_PRIMARY,
    WARNING_RANGE_A,
    mono_font,
    qcolor,
)
from gridmind.schemas import DigitalTwinEdge, DigitalTwinNode, DigitalTwinTopologySnapshot

# Scene layout compression so IEEE 13 labels stay legible at 1366x768 / 1920x1080.
LAYOUT_SCALE = 0.55
GRID_DOT_SPACING = 24.0


@dataclass
class RenderOptions:
    """Mutable overlay toggles shared by every vector item in the scene."""

    voltage_coloring: bool = True
    loading_labels: bool = True
    fault_flisr_path: bool = True
    ntl_residual_zones: bool = False
    show_labels: bool = True
    show_grid_dots: bool = True
    voltage_contour: bool = False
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


def _short_name(label: str, asset_type: str) -> str:
    text = label.strip()
    if asset_type == "PV_DER":
        return text.replace("PV gridmind_pv_", "PV ").replace("PV ", "PV ").upper()
    if asset_type == "BESS":
        return text.replace("BESS gridmind_bess_", "BESS ").upper()
    if asset_type == "WIND_DER":
        return text.replace("Wind gridmind_wind_", "WIND ").upper()
    if asset_type == "CONSUMER_LOAD":
        return text.replace("Load ", "LOAD ").upper()
    if asset_type == "TRANSFORMER":
        return text.split(".")[-1].upper()
    if asset_type == "SUBSTATION":
        return "UTILITY GRID"
    return text.replace("Bus ", "BUS ").upper()


@dataclass(frozen=True)
class LabelSpec:
    """One scene-space annotation anchored relative to an electrical item."""

    text: str
    ax: float
    ay: float
    color: str = BUS_VOLTAGE_TEXT
    bold: bool = False
    font_size: int = 8
    h_align: str = "center"
    v_align: str = "bottom"
    priority: int = 50
    kind: str = "label"  # "label" | "caution" | "critical"


class DiagramLabelItem(QGraphicsItem):
    """Crisp CAD label pill / ETAP caution callout with white halo backing."""

    def __init__(
        self,
        spec: LabelSpec,
        *,
        asset_id: str = "",
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self.text = spec.text
        self.kind = spec.kind
        self.priority = int(spec.priority)
        self.asset_id = asset_id
        self._spec = spec
        self._is_caution = spec.kind in ("caution", "critical")
        self._font = mono_font(
            spec.font_size, bold=True if self._is_caution else spec.bold
        )
        metrics = QFontMetricsF(self._font)
        if self._is_caution:
            self._pad_x = 7.0
            self._pad_y = 4.0
        else:
            self._pad_x = 2.5
            self._pad_y = 1.0
        width = float(metrics.horizontalAdvance(spec.text)) + 2.0 * self._pad_x
        height = float(metrics.height()) + 2.0 * self._pad_y
        self._rect = QRectF(0.0, 0.0, width, height)
        self.setZValue(62.0 if self._is_caution else 60.0)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setData(0, {"kind": "label", "text": spec.text, "asset_id": asset_id})

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._rect

    def label_rect(self) -> QRectF:
        """Return the label's scene-space bounding rectangle."""
        return self.mapRectToScene(self._rect)

    def move_by(self, dx: float, dy: float) -> None:
        pos = self.pos()
        self.setPos(pos.x() + dx, pos.y() + dy)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        if self.kind == "critical":
            fill = QColor(CRITICAL_BG)
            border = QColor(FAULT_CRITICAL)
            text_color = QColor(CRITICAL_TEXT)
        elif self.kind == "caution":
            fill = QColor(CAUTION_BG)
            border = QColor(CAUTION_BORDER)
            text_color = QColor(CAUTION_TEXT)
        else:
            fill = QColor(255, 255, 255, 235)
            border = QColor(255, 255, 255, 235)
            text_color = QColor(self._spec.color)
        painter.setPen(QPen(border, 1.5))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(self._rect.adjusted(0.75, 0.75, -0.75, -0.75), 1.5, 1.5)
        painter.setFont(self._font)
        painter.setPen(QPen(text_color))
        if self._is_caution:
            text_rect = self._rect.adjusted(self._pad_x, 0.0, -self._pad_x, 0.0)
            align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        else:
            text_rect = self._rect
            align = Qt.AlignmentFlag.AlignCenter
        painter.drawText(text_rect, int(align), self.text)


def _clamp_channel(value: float) -> int:
    return max(0, min(255, round(value)))


def _voltage_color(voltage: float) -> tuple[int, int, int]:
    if voltage <= 0.94 or voltage >= 1.06:
        return (220, 38, 38)
    if voltage < 0.97:
        frac = (voltage - 0.94) / 0.03
        return (
            _clamp_channel(220 + 25 * frac),
            _clamp_channel(38 + 120 * frac),
            38,
        )
    if voltage < 1.00:
        frac = (voltage - 0.97) / 0.03
        return (
            _clamp_channel(245 - 211 * frac),
            _clamp_channel(158 + 39 * frac),
            _clamp_channel(11 + 83 * frac),
        )
    if voltage <= 1.03:
        frac = (voltage - 1.00) / 0.03
        return (
            _clamp_channel(34 + 211 * frac),
            _clamp_channel(197 - 39 * frac),
            _clamp_channel(94 - 83 * frac),
        )
    frac = min(1.0, (voltage - 1.03) / 0.03)
    return (
        _clamp_channel(245 + 25 * frac),
        _clamp_channel(158 - 120 * frac),
        _clamp_channel(11 + 27 * frac),
    )


def _build_voltage_contour(
    buses: list[tuple[QPointF, float]], rect: QRectF
) -> QImage | None:
    if not buses or rect.width() <= 0.0 or rect.height() <= 0.0:
        return None
    width, height = 180, 120
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 255, 255, 0))
    for py in range(height):
        wy = rect.top() + (float(py) + 0.5) / float(height) * rect.height()
        for px in range(width):
            wx = rect.left() + (float(px) + 0.5) / float(width) * rect.width()
            numerator = 0.0
            denominator = 0.0
            for point, voltage in buses:
                dist2 = (wx - point.x()) ** 2 + (wy - point.y()) ** 2 + 36.0
                weight = 1.0 / (dist2 * dist2)
                numerator += voltage * weight
                denominator += weight
            if denominator <= 0.0:
                continue
            interpolated = numerator / denominator
            red, green, blue = _voltage_color(interpolated)
            image.setPixelColor(px, py, QColor(red, green, blue, 105))
    return image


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
        self.caution_text = str(payload.get("caution_text", "") or "")
        self.setData(0, payload)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(z_value)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._rect.adjusted(-4.0, -4.0, 4.0, 4.0)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        raise NotImplementedError

    def _is_selected(self) -> bool:
        return bool(self.isSelected())

    def _node_color(self) -> QColor:
        status = str(self.payload.get("status", "NORMAL"))
        if status in ("FAULTED", "CRITICAL"):
            return QColor(FAULT_CRITICAL)
        if status in ("WARNING", "OFFLINE"):
            return QColor(WARNING_RANGE_A if status == "WARNING" else DE_ENERGIZED_ISOLATED)
        return QColor(BLACK_SYMBOL)

    def _bus_color(self) -> QColor:
        status = str(self.payload.get("status", "NORMAL"))
        voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
        if status in ("FAULTED", "CRITICAL") or voltage < 0.95 or voltage > 1.05:
            return QColor(FAULT_CRITICAL)
        if status == "WARNING" or voltage < 0.97 or voltage > 1.03:
            return QColor(WARNING_RANGE_A)
        if status == "OFFLINE":
            return QColor(DE_ENERGIZED_ISOLATED)
        return QColor(NAVY_BUS)

    def _label_text(self) -> str:
        return str(self.payload.get("label") or self.asset_id)

    def _caution_kind(self) -> str:
        return "critical" if bool(self.payload.get("caution_critical", False)) else "caution"

    def label_specs(self, direction: str = "right") -> list[LabelSpec]:
        del direction
        return []


def _tap_label_specs(
    *,
    name: str,
    value_lines: list[tuple[str, str]],
    caution: str,
    caution_kind: str,
    direction: str,
    name_priority: int = 85,
    value_priority: int = 55,
) -> list[LabelSpec]:
    """Place leaf-stub labels strictly outside the tap symbol."""
    specs: list[LabelSpec] = []
    if direction == "below":
        y = 18.0
        specs.append(LabelSpec(name, 0.0, y, BUS_VOLTAGE_TEXT, bold=True,
                               h_align="center", v_align="top", priority=name_priority))
        y += 14.0
        for text, color in value_lines:
            specs.append(LabelSpec(text, 0.0, y, color, bold=True,
                                   h_align="center", v_align="top", priority=value_priority))
            y += 14.0
        if caution:
            specs.append(LabelSpec(caution, 0.0, y + 2.0, h_align="center",
                                   v_align="top", priority=45, kind=caution_kind))
    elif direction == "above":
        y = -18.0
        specs.append(LabelSpec(name, 0.0, y, BUS_VOLTAGE_TEXT, bold=True,
                               h_align="center", v_align="bottom", priority=name_priority))
        y -= 14.0
        for text, color in value_lines:
            specs.append(LabelSpec(text, 0.0, y, color, bold=True,
                                   h_align="center", v_align="bottom", priority=value_priority))
            y -= 14.0
        if caution:
            specs.append(LabelSpec(caution, 0.0, y - 2.0, h_align="center",
                                   v_align="bottom", priority=45, kind=caution_kind))
    elif direction == "left":
        y = -18.0
        specs.append(LabelSpec(name, -17.0, y, BUS_VOLTAGE_TEXT, bold=True,
                               h_align="right", v_align="top", priority=name_priority))
        y += 14.0
        for text, color in value_lines:
            specs.append(LabelSpec(text, -17.0, y, color, bold=True,
                                   h_align="right", v_align="top", priority=value_priority))
            y += 14.0
        if caution:
            specs.append(LabelSpec(caution, -17.0, y + 2.0, h_align="right",
                                   v_align="top", priority=45, kind=caution_kind))
    else:
        y = -18.0
        specs.append(LabelSpec(name, 17.0, y, BUS_VOLTAGE_TEXT, bold=True,
                               h_align="left", v_align="top", priority=name_priority))
        y += 14.0
        for text, color in value_lines:
            specs.append(LabelSpec(text, 17.0, y, color, bold=True,
                                   h_align="left", v_align="top", priority=value_priority))
            y += 14.0
        if caution:
            specs.append(LabelSpec(caution, 17.0, y + 2.0, h_align="left",
                                   v_align="top", priority=45, kind=caution_kind))
    return specs


class SubstationItem(ElectricalAssetItem):
    """Classic utility grid circle with sine wave and navy busbar."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        *,
        substation_import_kw: float | None = None,
        substation_q_kvar: float | None = None,
    ) -> None:
        super().__init__(
            payload,
            QRectF(-40.0, -72.0, 250.0, 150.0),
            options,
            z_value=14.0,
        )
        self._substation_import_kw = substation_import_kw
        self._substation_q_kvar = substation_q_kvar

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        selected = self._is_selected()
        pen = QPen(QColor(ACCENT) if selected else QColor(BLACK_SYMBOL), 2.2 if selected else 1.8)
        painter.setPen(pen)
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(0.0, 0.0), 15.0, 15.0)
        wave = QPainterPath(QPointF(-9.0, 0.0))
        wave.cubicTo(-6.0, -8.0, -2.0, -8.0, 0.0, 0.0)
        wave.cubicTo(2.0, 8.0, 6.0, 8.0, 9.0, 0.0)
        painter.setPen(QPen(QColor(BLACK_SYMBOL), 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(wave)
        painter.setPen(QPen(QColor(NAVY_BUS), 4.5))
        painter.drawLine(QPointF(15.0, 0.0), QPointF(40.0, 0.0))

    def label_specs(self, direction: str = "right") -> list[LabelSpec]:
        del direction
        voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
        kv = voltage * 4.16
        specs = [
            LabelSpec(
                "UTILITY GRID", 0.0, -19.0, BUS_VOLTAGE_TEXT,
                bold=True, h_align="center", v_align="bottom", priority=95,
            ),
            LabelSpec(
                f"{kv:.2f} kV · {voltage:.3f} pu", 0.0, 19.0, BUS_VOLTAGE_TEXT,
                bold=True, h_align="center", v_align="top", priority=80,
            ),
        ]
        if self.options.loading_labels:
            kw = self._substation_import_kw
            q_kvar = self._substation_q_kvar
            p_text = f"P = {kw:,.1f} kW" if kw is not None else "P = — kW"
            q_text = f"Q = {q_kvar:,.1f} kvar" if q_kvar is not None else "Q = — kvar"
            specs.append(
                LabelSpec(p_text, 0.0, 34.0, RED_POWER, bold=True,
                          h_align="center", v_align="top", priority=55)
            )
            specs.append(
                LabelSpec(q_text, 0.0, 48.0, BLUE_Q, bold=True,
                          h_align="center", v_align="top", priority=55)
            )
        if self.caution_text:
            specs.append(
                LabelSpec(self.caution_text, 0.0, 63.0, h_align="center",
                          v_align="top", priority=60, kind=self._caution_kind())
            )
        return specs


class TransformerItem(ElectricalAssetItem):
    """IEEE dual-coil transformer with centered above/below ETAP labels."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-120.0, -58.0, 280.0, 150.0),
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
        selected = self._is_selected()
        pen = QPen(QColor(ACCENT) if selected else QColor(BLACK_SYMBOL), 2.2 if selected else 1.8)
        painter.setPen(pen)
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(-5.0, 0.0), 9.0, 9.0)
        painter.drawEllipse(QPointF(5.0, 0.0), 9.0, 9.0)

    def label_specs(self, direction: str = "right") -> list[LabelSpec]:
        del direction
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = details if isinstance(details, dict) else {}
        loading = _as_float(self.payload.get("loading_pct"), 0.0)
        hot_spot = _as_float(detail_map.get("hot_spot_c"), 0.0)
        name = _short_name(self._label_text(), "TRANSFORMER")
        specs = [
            LabelSpec(
                name, 0.0, -13.0, BUS_VOLTAGE_TEXT, bold=True,
                h_align="center", v_align="bottom", priority=95,
            )
        ]
        if self.options.loading_labels:
            specs.append(
                LabelSpec(
                    f"{loading:.1f}% | {hot_spot:.1f}°C", 0.0, 13.0,
                    BUS_VOLTAGE_TEXT, bold=True, h_align="center",
                    v_align="top", priority=80,
                )
            )
        if self.caution_text:
            specs.append(
                LabelSpec(self.caution_text, 0.0, 30.0, h_align="center",
                          v_align="top", priority=60, kind=self._caution_kind())
            )
        return specs


class BreakerSwitchItem(ElectricalAssetItem):
    """Classic SCADA breaker: red filled = closed, green hollow = open/tie."""

    def __init__(
        self,
        payload: dict[str, object],
        options: RenderOptions,
        midpoint: QPointF,
    ) -> None:
        super().__init__(
            payload,
            QRectF(-12.0, -12.0, 24.0, 24.0),
            options,
            z_value=18.0,
        )
        self.setPos(midpoint)
        self.path_highlighted = False

    def set_path_highlighted(self, highlighted: bool) -> None:
        if self.path_highlighted != highlighted:
            self.path_highlighted = highlighted
            self.update()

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
        proposed_tie = edge_type == "TIE_SWITCH" and self.options.fault_flisr_path
        rect = QRectF(-6.0, -6.0, 12.0, 12.0)
        if proposed_tie:
            painter.setPen(QPen(QColor(FLISR_TIE_BLUE), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-3.0, -3.0, 3.0, 3.0))
        if faulted:
            painter.setPen(QPen(QColor(FAULT_CRITICAL), 2.2))
            painter.setBrush(QBrush(QColor(FAULT_CRITICAL)))
        elif closed:
            painter.setPen(QPen(QColor(CLOSED_BREAKER_RED), 1.5))
            painter.setBrush(QBrush(QColor(CLOSED_BREAKER_RED)))
        else:
            painter.setPen(QPen(QColor(OPEN_BREAKER_GREEN), 2.0))
            painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRect(rect)
        if self.path_highlighted:
            painter.setPen(QPen(QColor(ACCENT), 2.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-4.5, -4.5, 4.5, 4.5))
        if self._is_selected():
            painter.setPen(QPen(QColor(ACCENT), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-4.0, -4.0, 4.0, 4.0))


class DerUnitItem(ElectricalAssetItem):
    """Black-outline PV panel, wind turbine or BESS battery symbol."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-20.0, -34.0, 180.0, 72.0),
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
        selected = self._is_selected()
        pen = QPen(QColor(ACCENT) if selected else QColor(BLACK_SYMBOL), 2.0 if selected else 1.8)
        painter.setPen(pen)
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        asset_type = str(self.payload.get("asset_type", "PV_DER"))
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = details if isinstance(details, dict) else {}
        if asset_type == "PV_DER":
            painter.drawRect(QRectF(-11.0, -9.0, 22.0, 18.0))
            painter.setPen(QPen(QColor(BLACK_SYMBOL), 1.2))
            painter.drawLine(QPointF(-4.0, -9.0), QPointF(-4.0, 9.0))
            painter.drawLine(QPointF(4.0, -9.0), QPointF(4.0, 9.0))
            painter.drawLine(QPointF(-11.0, 0.0), QPointF(11.0, 0.0))
        elif asset_type == "WIND_DER":
            painter.drawLine(QPointF(0.0, 2.0), QPointF(0.0, 12.0))
            painter.drawLine(QPointF(-5.0, 12.0), QPointF(5.0, 12.0))
            hub = QPointF(0.0, -1.0)
            for angle_deg in (90.0, 210.0, 330.0):
                angle = math.radians(angle_deg)
                tip = QPointF(
                    hub.x() + 11.0 * math.cos(angle),
                    hub.y() - 11.0 * math.sin(angle),
                )
                painter.drawLine(hub, tip)
        else:
            painter.drawRect(QRectF(-11.0, -8.0, 22.0, 16.0))
            painter.drawRect(QRectF(11.0, -3.5, 3.0, 7.0))
            soc = max(0.0, min(100.0, _as_float(detail_map.get("soc_pct"), 50.0)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(OPEN_BREAKER_GREEN)))
            painter.drawRect(QRectF(-9.0, -6.0, 18.0 * soc / 100.0, 12.0))

    def label_specs(self, direction: str = "right") -> list[LabelSpec]:
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = details if isinstance(details, dict) else {}
        asset_type = str(self.payload.get("asset_type", "PV_DER"))
        label = _short_name(self._label_text(), asset_type)
        if asset_type == "BESS":
            value = f"SoC {_as_float(detail_map.get('soc_pct'), 0.0):.1f}%"
        else:
            value = f"{_as_float(detail_map.get('output_kw'), 0.0):.1f} kW"
        value_lines = [(value, OPEN_BREAKER_GREEN)] if self.options.loading_labels else []
        return _tap_label_specs(
            name=label,
            value_lines=value_lines,
            caution=self.caution_text,
            caution_kind=self._caution_kind(),
            direction=direction,
            name_priority=85,
            value_priority=60,
        )


class BusNodeItem(ElectricalAssetItem):
    """Bold navy busbar bar with label above and ETAP caution callout."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-100.0, -52.0, 200.0, 110.0),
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
        color = self._bus_color()
        degree = int(_as_float(self.payload.get("branch_degree"), 0.0))
        bar_half = 23.0 if degree >= 3 else 15.0
        bar_width = 4.5 if degree >= 3 else 3.5
        if self._is_selected():
            painter.setPen(QPen(QColor(ACCENT), bar_width + 1.5))
        else:
            painter.setPen(QPen(color, bar_width))
        painter.drawLine(QPointF(-bar_half, 0.0), QPointF(bar_half, 0.0))
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QPointF(0.0, 0.0), 3.2, 3.2)
        if self._is_selected():
            painter.setPen(QPen(QColor(ACCENT), 1.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 11.0, 11.0)
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = details if isinstance(details, dict) else {}
        bus_id = str(detail_map.get("bus_id", "")).lower()
        if self.options.ntl_residual_zones and bus_id in self.options.ntl_buses:
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 11.0, 11.0)

    def label_specs(self, direction: str = "right") -> list[LabelSpec]:
        del direction
        name = _short_name(self._label_text(), "BUS")
        voltage = _as_float(self.payload.get("voltage_pu"), 1.0)
        text = f"{name} · {voltage:.3f} pu" if self.options.loading_labels else name
        specs = [
            LabelSpec(
                text, 0.0, -14.0, BUS_VOLTAGE_TEXT, bold=True,
                h_align="center", v_align="bottom", priority=95,
            )
        ]
        if self.caution_text:
            specs.append(
                LabelSpec(self.caution_text, 0.0, 12.0, h_align="center",
                          v_align="top", priority=62, kind=self._caution_kind())
            )
        return specs


class LoadNodeItem(ElectricalAssetItem):
    """Downward load arrow with outside-aligned red P / blue Q annotations."""

    def __init__(
        self, payload: dict[str, object], options: RenderOptions
    ) -> None:
        super().__init__(
            payload,
            QRectF(-24.0, -34.0, 190.0, 92.0),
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
        selected = self._is_selected()
        painter.setPen(
            QPen(
                QColor(ACCENT) if selected else QColor(BLACK_SYMBOL),
                2.0 if selected else 1.8,
            )
        )
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawLine(QPointF(0.0, -8.0), QPointF(0.0, 5.0))
        painter.drawPolygon(_polygon([(-4.5, 3.0), (4.5, 3.0), (0.0, 11.0)]))
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = details if isinstance(details, dict) else {}
        bus_id = str(detail_map.get("bus_id", "")).lower()
        if self.options.ntl_residual_zones and bus_id in self.options.ntl_buses:
            painter.setPen(QPen(QColor(WARNING_RANGE_A), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), 11.0, 11.0)

    def label_specs(self, direction: str = "right") -> list[LabelSpec]:
        details = self.payload.get("inspector_details")
        detail_map: dict[str, object] = details if isinstance(details, dict) else {}
        name = _short_name(self._label_text(), "CONSUMER_LOAD")
        value_lines: list[tuple[str, str]] = []
        if self.options.loading_labels:
            kw = _as_float(detail_map.get("actual_kw"), 0.0)
            q_kvar = _as_float(self.payload.get("allocated_q_kvar"), 0.0)
            value_lines.append((f"P = {kw:.1f} kW", RED_POWER))
            value_lines.append((f"Q = {q_kvar:.1f} kvar", BLUE_Q))
        return _tap_label_specs(
            name=name,
            value_lines=value_lines,
            caution=self.caution_text,
            caution_kind=self._caution_kind(),
            direction=direction,
            name_priority=85,
            value_priority=55,
        )


class FeederEdgeItem(ElectricalAssetItem):
    """Orthogonal Manhattan feeder conductor with directional arrows."""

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
        self.path_highlighted = False

    def set_path_highlighted(self, highlighted: bool) -> None:
        if self.path_highlighted != highlighted:
            self.path_highlighted = highlighted
            self.update()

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
        if self.path_highlighted:
            return QColor(ACCENT)
        faulted = bool(self.payload.get("is_faulted_segment", False))
        closed = bool(self.payload.get("is_closed", True))
        edge_type = str(self.payload.get("edge_type", "FEEDER_LINE"))
        if faulted and self.options.fault_flisr_path:
            return QColor(FAULT_CRITICAL)
        if edge_type == "TIE_SWITCH" and self.options.fault_flisr_path:
            return QColor(FLISR_TIE_BLUE)
        if not closed:
            return QColor(OPEN_BREAKER_GREEN)
        if edge_type == "TRANSFORMER_LINK":
            return QColor(FEEDER_BLACK)
        return QColor(FEEDER_BLACK)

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
        tip = QPointF(point.x() + ux * 6.5, point.y() + uy * 6.5)
        base = QPointF(point.x() - ux * 4.0, point.y() - uy * 4.0)
        left = QPointF(base.x() + px * 4.0, base.y() + py * 4.0)
        right = QPointF(base.x() - px * 4.0, base.y() - py * 4.0)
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
        pen_style = Qt.PenStyle.SolidLine
        if not closed:
            pen_style = Qt.PenStyle.DashLine
        if edge_type == "TIE_SWITCH" and self.options.fault_flisr_path:
            pen_style = Qt.PenStyle.DashLine
        if (faulted and self.options.fault_flisr_path) or self.path_highlighted:
            glow_color = (
                qcolor(ACCENT, 70)
                if self.path_highlighted
                else qcolor(FAULT_CRITICAL, 70)
            )
            glow = QPen(glow_color, 8.0)
            glow.setCapStyle(Qt.PenCapStyle.RoundCap)
            glow.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(glow)
            painter.drawPath(self._path)
        pen = QPen(color, 3.2 if self.path_highlighted else 2.0)
        pen.setStyle(pen_style)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if self._is_selected() and not self.path_highlighted:
            pen = QPen(QColor(ACCENT), 3.0)
        painter.setPen(pen)
        painter.drawPath(self._path)
        if closed and edge_type != "TIE_SWITCH":
            self._draw_arrow(painter, 0.64, reverse=False, color=color)
        if bool(self.payload.get("reverse_power_flow", False)):
            self._draw_arrow(
                painter,
                0.36,
                reverse=True,
                color=QColor(FLISR_TIE_BLUE),
            )


class TapStubItem(QGraphicsItem):
    """Short orthogonal tap stub connecting a host bus to a leaf asset."""

    def __init__(self, start: QPointF, end: QPointF, color: QColor) -> None:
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
        return self._path.boundingRect().adjusted(-3.0, -3.0, 3.0, 3.0)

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
        pen = QPen(qcolor(self.color.name(), 200), 1.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(self._path)


class FaultOverlayItem(QGraphicsItem):
    """Bold red lightning marker + TRIPPED tag on a faulted asset/segment."""

    def __init__(self, position: QPointF) -> None:
        super().__init__()
        self.setPos(position)
        self.setZValue(50.0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-18.0, -20.0, 36.0, 36.0)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#7F1D1D"), 1.5))
        painter.setBrush(QBrush(QColor(FAULT_CRITICAL)))
        painter.drawPolygon(_polygon([(-13.0, 11.0), (0.0, -15.0), (13.0, 11.0)]))
        bolt = QPainterPath(QPointF(2.5, -10.0))
        bolt.lineTo(-4.5, 1.0)
        bolt.lineTo(0.5, 1.0)
        bolt.lineTo(-2.5, 9.5)
        bolt.lineTo(5.0, -2.0)
        bolt.lineTo(1.0, -2.0)
        bolt.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#FEF08A")))
        painter.drawPath(bolt)


class VoltageContourItem(QGraphicsItem):
    """Translucent green-yellow-red voltage contour drawn behind CAD symbols."""

    def __init__(self, image: QImage, rect: QRectF) -> None:
        super().__init__()
        self.image = image
        self.rect = rect
        self.setZValue(-20.0)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self.rect

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        painter.setOpacity(0.78)
        painter.drawImage(self.rect, self.image)


class SingleLineDiagramView(QGraphicsView):
    """Interactive white CAD single-line diagram over QGraphicsScene."""

    asset_selected: Signal = Signal(object)
    asset_inspect_requested: Signal = Signal(str)
    asset_zoom_requested: Signal = Signal(str)
    inject_overload_requested: Signal = Signal(str)
    inject_fault_requested: Signal = Signal(str)
    find_equipment_requested: Signal = Signal()
    view_option_changed: Signal = Signal(str, bool)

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
        self._substation_q_kvar: float | None = None
        self._last_selected_id: str | None = None
        self._active_filter: str | None = None
        self.node_items: dict[str, ElectricalAssetItem] = {}
        self.edge_items: dict[str, FeederEdgeItem] = {}
        self.switch_items: dict[str, BreakerSwitchItem] = {}
        self.tap_stub_items: list[TapStubItem] = []
        self.fault_overlays: list[FaultOverlayItem] = []
        self.caution_callouts: list[str] = []
        self.label_items: list[DiagramLabelItem] = []
        self.contour_item: VoltageContourItem | None = None
        self.selection_halo: QGraphicsRectItem | None = None
        self.isolated_asset_id: str | None = None
        self.layer_visibility: dict[str, bool] = {
            "buses": True,
            "transformers": True,
            "der": True,
            "loads": True,
            "switches": True,
            "lines": True,
        }
        self.highlighted_edge_ids: set[str] = set()
        self._path_highlight_asset: str | None = None
        self.last_focused_asset_id: str | None = None
        self._last_context_menu: QMenu | None = None
        self.sheet_title_label = QLabel(self.viewport())
        self.sheet_title_label.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-family: 'DejaVu Sans'; "
            "font-size: 11pt; font-weight: 700; background: transparent;"
        )
        self.sheet_title_label.setText(
            "IEEE 13-Bus Distribution Feeder — Load Flow & Thermal Analysis"
        )
        self.sheet_title_label.adjustSize()
        self.sheet_title_label.move(14, 10)
        self.sheet_title_label.show()
        self.sheet_title_label.raise_()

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

    @property
    def active_filter(self) -> str | None:
        return self._active_filter

    @property
    def labels(self) -> list[DiagramLabelItem]:
        """Alias exposing all scene-level CAD label / caution items."""
        return self.label_items

    def label_rects(self) -> list[QRectF]:
        """Return scene-space bounding rectangles for every diagram label."""
        return [item.label_rect() for item in self.label_items]

    def overlapping_label_pairs(self) -> list[tuple[str, str]]:
        """Return deterministic pairs of overlapping label texts (empty = clean)."""
        pairs: list[tuple[str, str]] = []
        for index, first in enumerate(self.label_items):
            first_rect = first.label_rect()
            for second in self.label_items[index + 1 :]:
                if first_rect.intersects(second.label_rect()):
                    pairs.append((first.text, second.text))
        return pairs

    @property
    def label_overlap_count(self) -> int:
        return len(self.overlapping_label_pairs())

    def _place_label(
        self, spec: LabelSpec, base_position: QPointF, asset_id: str
    ) -> DiagramLabelItem:
        item = DiagramLabelItem(spec, asset_id=asset_id)
        rect = item.boundingRect()
        scene_x = base_position.x() + spec.ax
        scene_y = base_position.y() + spec.ay
        if spec.h_align == "center":
            x = scene_x - rect.width() / 2.0
        elif spec.h_align == "right":
            x = scene_x - rect.width()
        else:
            x = scene_x
        if spec.v_align == "bottom":
            y = scene_y - rect.height()
        elif spec.v_align == "middle":
            y = scene_y - rect.height() / 2.0
        else:
            y = scene_y
        item.setPos(x, y)
        self._scene.addItem(item)
        self.label_items.append(item)
        return item

    def _resolve_label_collisions(self) -> None:
        """Deterministic vertical nudge pass eliminating label overlaps."""
        labels = list(self.label_items)
        if len(labels) < 2:
            return
        for _ in range(4):
            moved = False
            order = sorted(
                range(len(labels)),
                key=lambda index: (-labels[index].priority, index),
            )
            for position, first_index in enumerate(order):
                first = labels[first_index]
                first_rect = first.label_rect()
                for second_index in order[position + 1 :]:
                    second = labels[second_index]
                    if first_rect.intersects(second.label_rect()):
                        second.move_by(0.0, 16.0)
                        moved = True
            if not moved:
                return
        # Safety fallback for very dense feeders: guarantee zero intersections.
        for _ in range(16):
            moved = False
            for first_index, first in enumerate(labels):
                for second_index in range(first_index + 1, len(labels)):
                    second = labels[second_index]
                    if not first.label_rect().intersects(second.label_rect()):
                        continue
                    if (first.priority, first_index) >= (
                        second.priority,
                        second_index,
                    ):
                        target = second
                    else:
                        target = first
                    target.move_by(0.0, 16.0)
                    moved = True
            if not moved:
                return

    def _update_label_visibility(self) -> None:
        visible = bool(self._options.show_labels)
        for item in self.label_items:
            item.setVisible(visible)

    # ------------------------------ topology ------------------------------- #
    def set_topology(
        self,
        snapshot: DigitalTwinTopologySnapshot,
        *,
        substation_import_kw: float | None = None,
        substation_q_kvar: float | None = None,
        ntl_buses: set[str] | None = None,
        sheet_title: str | None = None,
    ) -> None:
        """Rebuild the white CAD scene from one topology snapshot."""
        self._topology = snapshot
        self._substation_import_kw = substation_import_kw
        self._substation_q_kvar = substation_q_kvar
        self._options.ntl_buses = {
            str(bus).lower() for bus in (ntl_buses or set())
        }
        self._scene.clear()
        self.node_items.clear()
        self.edge_items.clear()
        self.switch_items.clear()
        self.tap_stub_items.clear()
        self.fault_overlays.clear()
        self.caution_callouts.clear()
        self.label_items.clear()
        self.contour_item = None
        self.selection_halo = None
        self.highlighted_edge_ids = set()
        self._last_selected_id = None
        if sheet_title:
            self.set_sheet_title(sheet_title)
        elif not self.sheet_title_label.text().strip():
            feeder = "IEEE 123-Bus" if snapshot.feeder_id == "ieee123" else "IEEE 13-Bus"
            self.set_sheet_title(
                f"{feeder} Distribution Feeder — Load Flow & Thermal Analysis"
            )
        if not snapshot.nodes:
            return

        positions: dict[str, QPointF] = {
            node.node_id: QPointF(
                float(node.x) * LAYOUT_SCALE, float(node.y) * LAYOUT_SCALE
            )
            for node in snapshot.nodes
        }
        branch_degree: dict[str, int] = {}
        for edge in snapshot.edges:
            for node_id in (edge.from_node, edge.to_node):
                if node_id.startswith("bus:"):
                    branch_degree[node_id] = branch_degree.get(node_id, 0) + 1
        total_load_kw = sum(
            _as_float(node.inspector_details.get("actual_kw"), 0.0)
            for node in snapshot.nodes
            if node.asset_type == "CONSUMER_LOAD"
        )
        total_q = float(substation_q_kvar) if substation_q_kvar is not None else 0.0
        caution_by_node: dict[str, tuple[str, bool]] = {}
        for node in snapshot.nodes:
            caution_text, caution_critical = self._caution_for_node(
                node, total_q, total_load_kw
            )
            if caution_text:
                caution_by_node[node.node_id] = (caution_text, caution_critical)
                self.caution_callouts.append(caution_text)

        if self._options.voltage_contour:
            self._add_contour(snapshot, positions)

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
                switch_item = BreakerSwitchItem(payload, self._options, midpoint)
                self._scene.addItem(switch_item)
                self.switch_items[edge.edge_id] = switch_item
            if edge.is_faulted_segment and self._options.fault_flisr_path:
                overlay = FaultOverlayItem(midpoint)
                self._scene.addItem(overlay)
                self.fault_overlays.append(overlay)
                self._place_label(
                    LabelSpec(
                        "TRIPPED", 16.0, -10.0, h_align="left",
                        v_align="middle", priority=75, kind="critical",
                    ),
                    midpoint,
                    edge.edge_id,
                )

        for node in snapshot.nodes:
            position = positions[node.node_id]
            caution_text, caution_critical = caution_by_node.get(
                node.node_id, ("", False)
            )
            payload = self._node_payload(
                node,
                branch_degree=branch_degree.get(node.node_id, 0),
                total_q=total_q,
                total_load_kw=total_load_kw,
                caution_text=caution_text,
                caution_critical=caution_critical,
            )
            item = self._build_node_item(node, payload)
            item.setPos(position)
            self._scene.addItem(item)
            self.node_items[node.node_id] = item
            if node.status == "FAULTED":
                overlay_pos = QPointF(position.x() + 14.0, position.y() - 14.0)
                overlay = FaultOverlayItem(overlay_pos)
                self._scene.addItem(overlay)
                self.fault_overlays.append(overlay)
                self._place_label(
                    LabelSpec(
                        "TRIPPED", 16.0, 0.0, h_align="left",
                        v_align="middle", priority=75, kind="critical",
                    ),
                    overlay_pos,
                    node.node_id,
                )

        for node in snapshot.nodes:
            if node.asset_type not in ("PV_DER", "WIND_DER", "BESS", "CONSUMER_LOAD"):
                continue
            details = node.inspector_details
            host_bus = str(details.get("bus_id", "")).lower()
            host_position = positions.get(f"bus:{host_bus}")
            node_position = positions.get(node.node_id)
            if host_position is None or node_position is None:
                continue
            stub = TapStubItem(host_position, node_position, QColor(FEEDER_BLACK))
            self._scene.addItem(stub)
            self.tap_stub_items.append(stub)

        for node in snapshot.nodes:
            position = positions[node.node_id]
            node_item = self.node_items.get(node.node_id)
            if node_item is None:
                continue
            direction = "right"
            if node.asset_type in ("PV_DER", "WIND_DER", "BESS", "CONSUMER_LOAD"):
                host_bus = str(node.inspector_details.get("bus_id", "")).lower()
                host_position = positions.get(f"bus:{host_bus}")
                if host_position is not None:
                    dx = position.x() - host_position.x()
                    dy = position.y() - host_position.y()
                    if abs(dx) > 1e-6:
                        direction = "right" if dx > 0.0 else "left"
                    else:
                        direction = "below" if dy >= 0.0 else "above"
            for spec in node_item.label_specs(direction):
                self._place_label(spec, position, node.node_id)

        self._resolve_label_collisions()
        self._update_label_visibility()
        self._apply_layer_visibility()
        if self._path_highlight_asset is not None:
            self.highlight_connected_path(self._path_highlight_asset)
        bounds = self._scene.itemsBoundingRect().adjusted(-18.0, -18.0, 18.0, 18.0)
        self._scene.setSceneRect(bounds)
        if self._active_filter is not None:
            self.set_asset_filter(self._active_filter)
        if self.auto_fit:
            self.fit_to_view()
        self._position_sheet_title()
        self._scene.update()
        self.viewport().update()

    def _caution_for_node(
        self, node: DigitalTwinNode, total_q: float, total_load_kw: float
    ) -> tuple[str, bool]:
        details = node.inspector_details
        if node.asset_type in ("BUS", "SUBSTATION"):
            voltage = float(node.voltage_pu)
            loading = float(node.loading_pct)
            bus_id = str(details.get("bus_id", node.node_id.split(":")[-1]))
            bus_name = (
                "UTILITY GRID"
                if node.asset_type == "SUBSTATION"
                else f"BUS {bus_id.upper()}"
            )
            if loading >= 100.0:
                return (f"OVERLOAD: {bus_name} {loading:.1f}%", True)
            if voltage < 0.95 or voltage > 1.05:
                return (f"CRITICAL: {bus_name} {voltage:.3f} pu", True)
            if node.status in ("FAULTED", "CRITICAL"):
                return (f"CRITICAL: {bus_name} {node.status}", True)
            if voltage < 0.97 or voltage > 1.03 or node.status == "WARNING":
                return (f"CAUTION: {bus_name} {voltage:.3f} pu", False)
        if node.asset_type == "TRANSFORMER":
            name = _short_name(node.label or node.node_id, "TRANSFORMER")
            loading = float(node.loading_pct)
            hot_spot = _as_float(details.get("hot_spot_c"), 0.0)
            risk_level = str(details.get("risk_level", "NORMAL"))
            fault_mode = str(details.get("fault_mode", "NORMAL"))
            if loading >= 100.0:
                return (
                    f"WARNING: {name} OVERLOAD {loading:.1f}% | "
                    f"Temp: {hot_spot:.1f}°C",
                    True,
                )
            if hot_spot >= 120.0:
                return (f"WARNING: {name} HIGH TEMP {hot_spot:.1f}°C", True)
            if hot_spot >= 110.0:
                return (f"CAUTION: {name} HIGH TEMP {hot_spot:.1f}°C", False)
            if risk_level in ("HIGH", "CRITICAL") or fault_mode != "NORMAL":
                return (
                    f"WARNING: {name} {fault_mode} | Temp: {hot_spot:.1f}°C",
                    risk_level == "CRITICAL",
                )
            if node.status == "WARNING":
                return (
                    f"CAUTION: {name} {float(node.voltage_pu):.3f} pu",
                    False,
                )
            if node.status in ("FAULTED", "CRITICAL"):
                return (f"CRITICAL: {name} {node.status}", True)
        if node.asset_type == "CONSUMER_LOAD" and node.status in ("CRITICAL", "FAULTED"):
            return (
                f"CAUTION: {node.label or node.node_id} stressed",
                node.status == "FAULTED",
            )
        del total_q, total_load_kw
        return ("", False)

    def _add_contour(
        self,
        snapshot: DigitalTwinTopologySnapshot,
        positions: dict[str, QPointF],
    ) -> None:
        buses: list[tuple[QPointF, float]] = []
        for node in snapshot.nodes:
            if node.asset_type in ("BUS", "SUBSTATION"):
                point = positions.get(node.node_id)
                if point is not None:
                    buses.append((point, float(node.voltage_pu)))
        if not buses:
            return
        xs = [point.x() for point, _ in buses]
        ys = [point.y() for point, _ in buses]
        rect = QRectF(
            min(xs) - 70.0,
            min(ys) - 70.0,
            max(xs) - min(xs) + 140.0,
            max(ys) - min(ys) + 140.0,
        )
        image = _build_voltage_contour(buses, rect)
        if image is None:
            return
        contour = VoltageContourItem(image, rect)
        self._scene.addItem(contour)
        self.contour_item = contour

    def _node_payload(
        self,
        node: DigitalTwinNode,
        *,
        branch_degree: int = 0,
        total_q: float = 0.0,
        total_load_kw: float = 0.0,
        caution_text: str = "",
        caution_critical: bool = False,
    ) -> dict[str, object]:
        allocated_q = 0.0
        if node.asset_type == "CONSUMER_LOAD" and total_load_kw > 0.0:
            kw = _as_float(node.inspector_details.get("actual_kw"), 0.0)
            allocated_q = total_q * kw / total_load_kw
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
            "allocated_q_kvar": round(allocated_q, 4),
            "caution_text": caution_text,
            "caution_critical": bool(caution_critical),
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
                substation_q_kvar=self._substation_q_kvar,
            )
        if node.asset_type == "TRANSFORMER":
            return TransformerItem(payload, self._options)
        if node.asset_type in ("PV_DER", "WIND_DER", "BESS"):
            return DerUnitItem(payload, self._options)
        if node.asset_type == "CONSUMER_LOAD":
            return LoadNodeItem(payload, self._options)
        return BusNodeItem(payload, self._options)

    # ------------------------------ selection ------------------------------ #
    def _clear_selection_halo(self) -> None:
        if self.selection_halo is not None:
            if self.selection_halo.scene() is self._scene:
                self._scene.removeItem(self.selection_halo)
            self.selection_halo = None

    def _show_selection_halo(self, asset_id: str, item: ElectricalAssetItem) -> None:
        self._clear_selection_halo()
        if isinstance(item, FeederEdgeItem):
            rect = item._path.boundingRect().adjusted(-5.0, -5.0, 5.0, 5.0)
        else:
            center = item.pos()
            width = 58.0 if isinstance(item, TransformerItem) else 42.0
            height = 44.0 if isinstance(item, TransformerItem) else 42.0
            rect = QRectF(
                center.x() - width / 2.0,
                center.y() - height / 2.0,
                width,
                height,
            )
        halo = QGraphicsRectItem(rect)
        halo.setPen(QPen(QColor(ACCENT), 2.2))
        halo.setBrush(Qt.BrushStyle.NoBrush)
        halo.setZValue(58.0)
        halo.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        halo.setData(0, {"kind": "selection_halo", "asset_id": asset_id})
        self._scene.addItem(halo)
        self.selection_halo = halo

    def select_asset(self, asset_id: str) -> bool:
        """Select an asset by id, draw #1565C0 halo and emit asset_selected."""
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
        self._show_selection_halo(asset_id, item)
        self._scene.update()
        self.asset_selected.emit(dict(item.payload))
        return True

    def focus_asset(self, asset_id: str, *, zoom: float = 1.45) -> bool:
        """Select an asset, center on it, zoom and attach the #1565C0 halo."""
        if not self.select_asset(asset_id):
            return False
        target: QPointF | None = None
        node = self.node_items.get(asset_id)
        if node is not None:
            target = node.pos()
        else:
            edge = self.edge_items.get(asset_id)
            if edge is not None:
                target = edge.midpoint()
            else:
                switch = self.switch_items.get(asset_id)
                if switch is not None:
                    target = switch.pos()
        if target is None:
            return False
        self.resetTransform()
        self.scale(float(zoom), float(zoom))
        self._zoom = float(zoom)
        self.centerOn(target)
        self.last_focused_asset_id = asset_id
        self.viewport().update()
        return True

    # -------------------------- path highlighting -------------------------- #
    def _compute_connected_path_edges(self, asset_id: str) -> set[str]:
        if self._topology is None:
            return set()
        node_ids = {node.node_id for node in self._topology.nodes}
        roots = {
            node.node_id
            for node in self._topology.nodes
            if node.asset_type == "SUBSTATION"
        }
        adjacency: dict[str, list[tuple[str, str]]] = {
            node_id: [] for node_id in node_ids
        }
        for edge in self._topology.edges:
            adjacency.setdefault(edge.from_node, []).append(
                (edge.edge_id, edge.to_node)
            )
            adjacency.setdefault(edge.to_node, []).append(
                (edge.edge_id, edge.from_node)
            )
        incident: set[str] = set()
        start_nodes: set[str] = set()
        if asset_id in node_ids:
            start_nodes.add(asset_id)
            for edge in self._topology.edges:
                if edge.from_node == asset_id or edge.to_node == asset_id:
                    incident.add(edge.edge_id)
        else:
            edge_match = next(
                (edge for edge in self._topology.edges if edge.edge_id == asset_id),
                None,
            )
            if edge_match is not None:
                incident.add(edge_match.edge_id)
                start_nodes.add(edge_match.from_node)
                start_nodes.add(edge_match.to_node)
        path_edges: set[str] = set(incident)
        for start in start_nodes:
            if not roots or start in roots:
                continue
            queue: list[str] = [start]
            parent: dict[str, tuple[str, str] | None] = {start: None}
            found: str | None = None
            while queue:
                current = queue.pop(0)
                if current in roots:
                    found = current
                    break
                for edge_id, neighbor in adjacency.get(current, []):
                    if neighbor not in parent:
                        parent[neighbor] = (current, edge_id)
                        queue.append(neighbor)
            if found is None:
                continue
            cursor = found
            while True:
                parent_entry = parent.get(cursor)
                if parent_entry is None:
                    break
                previous, edge_id = parent_entry
                path_edges.add(edge_id)
                cursor = previous
        return path_edges

    def highlight_connected_path(self, asset_id: str) -> set[str]:
        """Highlight incident edges and upstream path toward substation."""
        self._path_highlight_asset = asset_id
        edge_ids = self._compute_connected_path_edges(asset_id)
        self.highlighted_edge_ids = set(edge_ids)
        for edge_id, edge_item in self.edge_items.items():
            edge_item.set_path_highlighted(edge_id in edge_ids)
        for switch_id, switch_item in self.switch_items.items():
            switch_item.set_path_highlighted(switch_id in edge_ids)
        self._scene.update()
        return set(edge_ids)

    def clear_path_highlight(self) -> None:
        """Remove all connected-path highlights until next request."""
        self._path_highlight_asset = None
        self.highlighted_edge_ids = set()
        for edge_item in self.edge_items.values():
            edge_item.set_path_highlighted(False)
        for switch_item in self.switch_items.values():
            switch_item.set_path_highlighted(False)
        self._scene.update()

    # --------------------------- layer / isolation ------------------------- #
    def _node_layer(self, asset_type: str) -> str:
        if asset_type == "SUBSTATION":
            return "buses"
        if asset_type == "TRANSFORMER":
            return "transformers"
        if asset_type in ("PV_DER", "WIND_DER", "BESS"):
            return "der"
        if asset_type == "CONSUMER_LOAD":
            return "loads"
        return "buses"

    def _apply_layer_visibility(self) -> None:
        for item in self.node_items.values():
            layer = self._node_layer(str(item.payload.get("asset_type", "BUS")))
            item.setVisible(bool(self.layer_visibility.get(layer, True)))
        for edge_item in self.edge_items.values():
            edge_type = str(edge_item.payload.get("edge_type", "FEEDER_LINE"))
            layer = (
                "switches"
                if edge_type in ("SECTIONALIZING_SWITCH", "TIE_SWITCH")
                else "lines"
            )
            edge_item.setVisible(bool(self.layer_visibility.get(layer, True)))
        for switch_item in self.switch_items.values():
            switch_item.setVisible(bool(self.layer_visibility.get("switches", True)))

    def set_layer_visible(self, layer: str, visible: bool) -> bool:
        key = layer.strip().lower()
        if key not in self.layer_visibility:
            return False
        self.layer_visibility[key] = bool(visible)
        self._apply_layer_visibility()
        self._scene.update()
        return True

    def isolate_asset(self, asset_id: str) -> set[str]:
        """Dim everything except the selected asset and connected neighbourhood."""
        item: ElectricalAssetItem | None = self.node_items.get(asset_id)
        if item is None:
            item = self.edge_items.get(asset_id)
        if item is None:
            item = self.switch_items.get(asset_id)
        if item is None or self._topology is None:
            return set()
        keep_nodes: set[str] = set()
        keep_edges: set[str] = set()
        if asset_id in self.node_items:
            keep_nodes.add(asset_id)
            for edge in self._topology.edges:
                if edge.from_node == asset_id or edge.to_node == asset_id:
                    keep_edges.add(edge.edge_id)
                    keep_nodes.add(edge.from_node)
                    keep_nodes.add(edge.to_node)
        else:
            keep_edges.add(asset_id)
            edge_match = next(
                (edge for edge in self._topology.edges if edge.edge_id == asset_id),
                None,
            )
            if edge_match is not None:
                keep_nodes.add(edge_match.from_node)
                keep_nodes.add(edge_match.to_node)
        self.isolated_asset_id = asset_id
        for node_id, node_item in self.node_items.items():
            node_item.setOpacity(1.0 if node_id in keep_nodes else 0.10)
        for edge_id, edge_item in self.edge_items.items():
            edge_item.setOpacity(1.0 if edge_id in keep_edges else 0.12)
        for switch_id, switch_item in self.switch_items.items():
            switch_item.setOpacity(1.0 if switch_id in keep_edges else 0.12)
        self._scene.update()
        return keep_nodes | keep_edges

    def clear_isolation(self) -> None:
        self.isolated_asset_id = None
        for node_item in self.node_items.values():
            node_item.setOpacity(1.0)
        for edge_item in self.edge_items.values():
            edge_item.setOpacity(1.0)
        for switch_item in self.switch_items.values():
            switch_item.setOpacity(1.0)
        if self._active_filter is not None:
            self.set_asset_filter(self._active_filter)
        self._scene.update()

    # --------------------------- context menu ------------------------------ #
    def asset_id_at_view_pos(self, pos: QPoint) -> str | None:
        """Resolve the topmost electrical asset at a viewport position."""
        point = self.mapToScene(pos)
        for item in self._scene.items(point):
            if isinstance(item, ElectricalAssetItem):
                return item.asset_id
        return None

    def telemetry_summary_text(self, asset_id: str) -> str:
        """Structured text summary suitable for clipboard export."""
        payload = self.asset_payload(asset_id)
        if payload is None:
            return ""
        lines = [
            "GRIDMIND Asset ID & Simulated Telemetry",
            f"asset_id: {payload.get('asset_id', asset_id)}",
            f"kind: {payload.get('kind', 'node')}",
            f"asset_type: {payload.get('asset_type', '')}",
            f"label: {payload.get('label', '')}",
            f"status: {payload.get('status', '')}",
        ]
        if str(payload.get("kind", "node")) == "node":
            lines.append(f"voltage_pu: {_as_float(payload.get('voltage_pu'), 0.0):.5f}")
            lines.append(f"loading_pct: {_as_float(payload.get('loading_pct'), 0.0):.3f}")
        else:
            lines.append(f"edge_type: {payload.get('edge_type', '')}")
            lines.append(f"from_node: {payload.get('from_node', '')}")
            lines.append(f"to_node: {payload.get('to_node', '')}")
            lines.append(f"is_closed: {payload.get('is_closed', True)}")
            lines.append(f"loading_pct: {_as_float(payload.get('loading_pct'), 0.0):.3f}")
        details = payload.get("inspector_details")
        if isinstance(details, dict):
            for key in sorted(str(key) for key in details):
                lines.append(f"{key}: {details.get(key)}")
        lines.append("telemetry_source: REAL-TIME SIMULATED TELEMETRY")
        return "\n".join(lines)

    def copy_asset_telemetry(self, asset_id: str) -> bool:
        """Copy structured asset ID & telemetry summary to QClipboard."""
        text = self.telemetry_summary_text(asset_id)
        if not text:
            return False
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        return True

    def _fault_bus_id(self, asset_id: str) -> str | None:
        item = self.node_items.get(asset_id)
        if item is None:
            return None
        asset_type = str(item.payload.get("asset_type", ""))
        if asset_type not in ("BUS", "SUBSTATION"):
            return None
        details = item.payload.get("inspector_details")
        if isinstance(details, dict):
            bus_id = details.get("bus_id")
            if isinstance(bus_id, str) and bus_id.strip():
                return bus_id.strip()
        return asset_id.split(":")[-1]

    def create_asset_context_menu(self, asset_id: str) -> QMenu:
        """Build the Classic ETAP Light CAD right-click context menu."""
        menu = QMenu(self)
        menu.setTitle(f"Asset {asset_id}")
        inspect_action = menu.addAction("Inspect in Asset Inspector")
        zoom_action = menu.addAction("Zoom to Asset")
        highlight_action = menu.addAction("Highlight Connected Path")
        clear_action = menu.addAction("Clear Path Highlight")
        isolate_action = menu.addAction("Isolate Asset / Feeder")
        clear_isolation_action = menu.addAction("Clear Isolation")
        menu.addSeparator()
        overload_action = menu.addAction("Inject Overload (+25%)")
        fault_action = menu.addAction("Inject Fault at Bus")
        bus_id = self._fault_bus_id(asset_id)
        fault_action.setEnabled(bus_id is not None)
        menu.addSeparator()
        copy_action = menu.addAction("Copy Asset ID & Telemetry")

        inspect_action.triggered.connect(
            lambda _checked=False, aid=asset_id: self.asset_inspect_requested.emit(aid)
        )
        zoom_action.triggered.connect(
            lambda _checked=False, aid=asset_id: self.asset_zoom_requested.emit(aid)
        )
        highlight_action.triggered.connect(
            lambda _checked=False, aid=asset_id: self.highlight_connected_path(aid)
        )
        clear_action.triggered.connect(
            lambda _checked=False: self.clear_path_highlight()
        )
        isolate_action.triggered.connect(
            lambda _checked=False, aid=asset_id: self.isolate_asset(aid)
        )
        clear_isolation_action.triggered.connect(
            lambda _checked=False: self.clear_isolation()
        )
        overload_action.triggered.connect(
            lambda _checked=False, aid=asset_id: self.inject_overload_requested.emit(aid)
        )
        fault_action.triggered.connect(
            lambda _checked=False, bid=bus_id: self.inject_fault_requested.emit(bid or "")
        )
        copy_action.triggered.connect(
            lambda _checked=False, aid=asset_id: self.copy_asset_telemetry(aid)
        )
        return menu

    def create_canvas_context_menu(self) -> QMenu:
        """Build the empty-canvas right-click menu."""
        menu = QMenu(self)
        fit_action = menu.addAction("Fit to Screen")
        clear_action = menu.addAction("Clear Path Highlight")
        menu.addSeparator()
        grid_action = menu.addAction("Toggle Grid Dots")
        grid_action.setCheckable(True)
        grid_action.setChecked(self._options.show_grid_dots)
        labels_action = menu.addAction("Toggle Telemetry Labels")
        labels_action.setCheckable(True)
        labels_action.setChecked(self._options.show_labels)
        menu.addSeparator()
        layers_menu = menu.addMenu("Asset Layers")
        self._layer_menu_actions = {}
        for layer_key, layer_title in (
            ("buses", "Buses & Substations"),
            ("transformers", "Transformers & Regulators"),
            ("der", "DER & Battery Storage"),
            ("loads", "Consumer Loads"),
            ("switches", "Breakers & Switches"),
            ("lines", "Lines & Cables"),
        ):
            layer_action = layers_menu.addAction(layer_title)
            layer_action.setCheckable(True)
            layer_action.setChecked(bool(self.layer_visibility.get(layer_key, True)))
            layer_action.toggled.connect(
                lambda checked, key=layer_key: self._toggle_layer_from_menu(
                    key, checked
                )
            )
            self._layer_menu_actions[layer_key] = layer_action
        find_action = menu.addAction("Find Equipment... (Ctrl+F)")

        fit_action.triggered.connect(
            lambda _checked=False: self.fit_to_view()
        )
        clear_action.triggered.connect(
            lambda _checked=False: self.clear_path_highlight()
        )

        def _toggle_grid(checked: bool) -> None:
            self.set_overlay_option("show_grid_dots", checked)
            self.view_option_changed.emit("show_grid_dots", checked)

        def _toggle_labels(checked: bool) -> None:
            self.set_overlay_option("show_labels", checked)
            self.view_option_changed.emit("show_labels", checked)

        grid_action.toggled.connect(_toggle_grid)
        labels_action.toggled.connect(_toggle_labels)
        find_action.triggered.connect(
            lambda _checked=False: self.find_equipment_requested.emit()
        )
        return menu

    def _toggle_layer_from_menu(self, layer: str, checked: bool) -> None:
        self.set_layer_visible(layer, checked)
        self.view_option_changed.emit(f"layer:{layer}", checked)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            asset_id = self.asset_id_at_view_pos(event.position().toPoint())
            if asset_id is not None:
                self.asset_inspect_requested.emit(asset_id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        asset_id = self.asset_id_at_view_pos(event.pos())
        menu = (
            self.create_asset_context_menu(asset_id)
            if asset_id is not None
            else self.create_canvas_context_menu()
        )
        self._last_context_menu = menu
        menu.exec(event.globalPos())

    def asset_payload(self, asset_id: str) -> dict[str, object] | None:
        item: ElectricalAssetItem | None = self.node_items.get(asset_id)
        if item is None:
            item = self.edge_items.get(asset_id)
        if item is None:
            item = self.switch_items.get(asset_id)
        return dict(item.payload) if item is not None else None

    def matching_asset_ids(self, filter_key: str) -> list[str]:
        """Return node/edge asset ids matching a symbol-palette filter key."""
        key = filter_key.upper()
        matches: list[str] = []
        for asset_id, item in sorted(self.node_items.items()):
            asset_type = str(item.payload.get("asset_type", "")).upper()
            if key == "METER":
                if asset_type == "CONSUMER_LOAD":
                    matches.append(asset_id)
            elif asset_type == key:
                matches.append(asset_id)
        for asset_id, item in sorted(self.edge_items.items()):
            edge_type = str(item.payload.get("edge_type", "")).upper()
            if edge_type == key:
                matches.append(asset_id)
        return matches

    def set_asset_filter(self, filter_key: str | None) -> int:
        """Highlight matching assets and dim non-matching CAD items."""
        self._active_filter = filter_key.upper() if filter_key else None
        matches = (
            set(self.matching_asset_ids(self._active_filter))
            if self._active_filter
            else set()
        )
        for asset_id, item in self.node_items.items():
            item.setOpacity(
                1.0 if self._active_filter is None or asset_id in matches else 0.22
            )
        for asset_id, item in self.edge_items.items():
            item.setOpacity(
                1.0 if self._active_filter is None or asset_id in matches else 0.30
            )
        for asset_id, item in self.switch_items.items():
            item.setOpacity(
                1.0 if self._active_filter is None or asset_id in matches else 0.30
            )
        self._scene.update()
        return len(matches)

    def set_sheet_title(self, title: str) -> None:
        self.sheet_title_label.setText(title)
        self.sheet_title_label.adjustSize()
        self._position_sheet_title()

    def _position_sheet_title(self) -> None:
        self.sheet_title_label.move(14, 10)
        self.sheet_title_label.raise_()

    # ------------------------------ canvas grid ---------------------------- #
    def drawBackground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        painter.fillRect(rect, QColor(BG_CANVAS))
        if not self._options.show_grid_dots:
            return
        painter.setPen(QPen(QColor(GRID_DOT), 1.0))
        start_x = math.floor(rect.left() / GRID_DOT_SPACING) * GRID_DOT_SPACING
        start_y = math.floor(rect.top() / GRID_DOT_SPACING) * GRID_DOT_SPACING
        x = start_x
        while x <= rect.right():
            y = start_y
            while y <= rect.bottom():
                painter.drawPoint(QPointF(x, y))
                y += GRID_DOT_SPACING
            x += GRID_DOT_SPACING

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
        """Fit the electrical schematic into the white CAD canvas."""
        rect = self._scene.itemsBoundingRect()
        if rect.isEmpty():
            return
        self.fitInView(
            rect.adjusted(-18.0, -18.0, 18.0, 18.0),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        self._zoom = 1.0

    def reset_view(self) -> None:
        self.fit_to_view()

    # ------------------------------ overlay toggles ------------------------ #
    def set_overlay_option(self, name: str, enabled: bool) -> None:
        """Update one CAD overlay option and repaint the scene."""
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
            self._update_label_visibility()
        elif name == "show_grid_dots":
            self._options.show_grid_dots = bool(enabled)
            self.viewport().update()
        elif name == "voltage_contour":
            self._options.voltage_contour = bool(enabled)
            self._refresh_contour()
        self._scene.update()

    def _refresh_contour(self) -> None:
        if self.contour_item is not None:
            self._scene.removeItem(self.contour_item)
            self.contour_item = None
        if not self._options.voltage_contour or self._topology is None:
            self._scene.update()
            return
        positions = {
            node.node_id: QPointF(
                float(node.x) * LAYOUT_SCALE, float(node.y) * LAYOUT_SCALE
            )
            for node in self._topology.nodes
        }
        self._add_contour(self._topology, positions)
        self._scene.update()

    def toggle_telemetry_labels(self) -> bool:
        new_state = not self._options.show_labels
        self._options.show_labels = new_state
        self._update_label_visibility()
        self._scene.update()
        return new_state

    # ------------------------------ viewport events ------------------------ #
    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.auto_fit and abs(self._zoom - 1.0) < 1e-9:
            self.fit_to_view()
        self._position_sheet_title()
