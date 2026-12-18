"""Crisp 2x HiDPI monochrome-steel CAD icons for GRIDMIND Desktop.

Every ribbon and toolbar glyph is rendered at 2x device resolution with
antialiasing and smooth pixmap transforms using an authentic ETAP / AutoCAD
technical palette: dark slate ``#1E293B`` vector strokes, engineering navy
``#1565C0`` for subtle flow/active accents and ``#C62828`` only for closed
breakers or fault symbols.  No colourful clipart or emoji-style glyphs.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

CAD_STROKE = "#1E293B"
CAD_ACCENT = "#1565C0"
CAD_ALARM = "#C62828"
CAD_OK = "#2E7D32"


def _pen(
    color: str = CAD_STROKE,
    width: float = 1.6,
    style: Qt.PenStyle = Qt.PenStyle.SolidLine,
) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setStyle(style)
    return pen


def _new_pixmap(width: int, height: int) -> tuple[QPixmap, QPainter]:
    pixmap = QPixmap(width * 2, height * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2.0)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    return pixmap, painter


def _polygon(points: list[tuple[float, float]]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _draw_icon(painter: QPainter, kind: str) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_pen(CAD_STROKE, 1.6))

    if kind == "run":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_ACCENT)))
        painter.drawPolygon(_polygon([(8.0, 5.0), (20.0, 12.0), (8.0, 19.0)]))
    elif kind == "pause":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_STROKE)))
        painter.drawRoundedRect(QRectF(7.0, 5.0, 3.2, 14.0), 0.8, 0.8)
        painter.drawRoundedRect(QRectF(13.8, 5.0, 3.2, 14.0), 0.8, 0.8)
    elif kind == "step":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_ACCENT)))
        painter.drawPolygon(_polygon([(5.0, 5.5), (13.5, 12.0), (5.0, 18.5)]))
        painter.setBrush(QBrush(QColor(CAD_STROKE)))
        painter.drawRoundedRect(QRectF(16.0, 5.0, 2.8, 14.0), 0.7, 0.7)
    elif kind == "reset":
        painter.setPen(_pen(CAD_STROKE, 1.7))
        painter.drawArc(QRectF(5.0, 5.0, 14.0, 14.0), 35 * 16, 285 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_ACCENT)))
        painter.drawPolygon(_polygon([(17.2, 2.8), (21.0, 9.2), (14.0, 8.6)]))
    elif kind == "zoom_in":
        painter.setPen(_pen(CAD_STROKE, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(10.0, 10.0), 5.6, 5.6)
        painter.drawLine(QPointF(14.2, 14.2), QPointF(20.0, 20.0))
        painter.drawLine(QPointF(7.6, 10.0), QPointF(12.4, 10.0))
        painter.drawLine(QPointF(10.0, 7.6), QPointF(10.0, 12.4))
    elif kind == "zoom_out":
        painter.setPen(_pen(CAD_STROKE, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(10.0, 10.0), 5.6, 5.6)
        painter.drawLine(QPointF(14.2, 14.2), QPointF(20.0, 20.0))
        painter.drawLine(QPointF(7.6, 10.0), QPointF(12.4, 10.0))
    elif kind == "zoom_fit":
        painter.setPen(_pen(CAD_STROKE, 1.7))
        for corner_points in (
            [(4.0, 9.0), (4.0, 4.0), (9.0, 4.0)],
            [(15.0, 4.0), (20.0, 4.0), (20.0, 9.0)],
            [(20.0, 15.0), (20.0, 20.0), (15.0, 20.0)],
            [(9.0, 20.0), (4.0, 20.0), (4.0, 15.0)],
        ):
            painter.drawPolyline(_polygon(corner_points))
        painter.setPen(_pen(CAD_ACCENT, 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(8.5, 8.5, 7.0, 7.0))
    elif kind == "grid":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_STROKE)))
        for x in (6.0, 12.0, 18.0):
            for y in (6.0, 12.0, 18.0):
                painter.drawEllipse(QPointF(x, y), 1.25, 1.25)
    elif kind == "contour":
        painter.setPen(_pen(CAD_STROKE, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(3.0, 5.0, 18.0, 14.0))
        painter.setPen(_pen(CAD_STROKE, 1.3))
        painter.drawEllipse(QRectF(6.5, 7.6, 11.0, 8.8))
        painter.setPen(_pen(CAD_ACCENT, 1.4))
        painter.drawEllipse(QRectF(9.8, 10.2, 4.4, 3.6))
    elif kind == "labels":
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(4.0, 5.0, 15.0, 11.0))
        painter.drawPolyline(_polygon([(9.0, 16.0), (9.0, 20.0), (13.5, 16.0)]))
        painter.setPen(_pen(CAD_ACCENT, 1.2))
        painter.drawLine(QPointF(6.8, 8.6), QPointF(16.2, 8.6))
        painter.setPen(_pen(CAD_STROKE, 1.2))
        painter.drawLine(QPointF(6.8, 12.0), QPointF(13.6, 12.0))
    elif kind == "loadflow":
        painter.setPen(_pen(CAD_ACCENT, 2.2))
        painter.drawLine(QPointF(4.0, 18.5), QPointF(20.0, 18.5))
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.drawLine(QPointF(7.5, 18.5), QPointF(7.5, 6.0))
        painter.setPen(_pen(CAD_ACCENT, 1.7))
        painter.drawLine(QPointF(7.5, 9.0), QPointF(18.0, 9.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_ACCENT)))
        painter.drawPolygon(_polygon([(20.5, 9.0), (16.2, 6.3), (16.2, 11.7)]))
    elif kind == "thermal":
        painter.setPen(_pen(CAD_STROKE, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(3.5, 6.0, 17.0, 17.0), 20 * 16, 140 * 16)
        for angle in (35, 90, 145):
            rad = math.radians(float(angle))
            inner = 7.4
            outer = 9.2
            painter.drawLine(
                QPointF(12.0 + inner * math.cos(rad), 14.0 - inner * math.sin(rad)),
                QPointF(12.0 + outer * math.cos(rad), 14.0 - outer * math.sin(rad)),
            )
        painter.setPen(_pen(CAD_ACCENT, 1.8))
        painter.drawLine(QPointF(12.0, 14.0), QPointF(16.2, 9.4))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_STROKE)))
        painter.drawEllipse(QPointF(12.0, 14.0), 1.4, 1.4)
    elif kind == "flisr":
        painter.setPen(_pen(CAD_STROKE, 1.8))
        painter.drawLine(QPointF(5.0, 4.0), QPointF(5.0, 20.0))
        painter.drawLine(QPointF(19.0, 4.0), QPointF(19.0, 20.0))
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.drawLine(QPointF(5.0, 13.0), QPointF(8.5, 13.0))
        painter.drawLine(QPointF(14.0, 13.0), QPointF(19.0, 13.0))
        painter.setPen(_pen(CAD_ALARM, 1.8))
        painter.drawLine(QPointF(8.5, 13.0), QPointF(13.0, 8.0))
        painter.setPen(_pen(CAD_ACCENT, 1.4, Qt.PenStyle.DashLine))
        transfer_curve = QPainterPath(QPointF(8.0, 6.5))
        transfer_curve.cubicTo(10.5, 3.0, 14.5, 3.0, 17.0, 6.5)
        painter.drawPath(transfer_curve)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_ACCENT)))
        painter.drawPolygon(_polygon([(18.4, 8.2), (14.4, 7.4), (17.2, 4.8)]))
    elif kind == "microgrid":
        painter.setPen(_pen(CAD_STROKE, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(3.0, 5.5, 8.5, 7.5))
        painter.drawLine(QPointF(5.8, 5.5), QPointF(5.8, 13.0))
        painter.drawLine(QPointF(8.6, 5.5), QPointF(8.6, 13.0))
        painter.drawLine(QPointF(3.0, 9.25), QPointF(11.5, 9.25))
        painter.drawLine(QPointF(7.25, 13.0), QPointF(7.25, 19.0))
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.drawRoundedRect(QRectF(13.0, 8.5, 7.5, 11.0), 1.0, 1.0)
        painter.drawLine(QPointF(20.5, 11.5), QPointF(22.0, 11.5))
        painter.drawLine(QPointF(20.5, 16.5), QPointF(22.0, 16.5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_ACCENT)))
        painter.drawRect(QRectF(14.5, 13.0, 4.5, 5.0))
    elif kind == "state_est":
        painter.setPen(_pen(CAD_STROKE, 1.3))
        for offset, color in ((-5.5, CAD_STROKE), (0.0, CAD_ACCENT), (5.5, CAD_STROKE)):
            phase_curve = QPainterPath(QPointF(3.5, 12.0 + offset))
            phase_curve.cubicTo(
                QPointF(6.5, 12.0 + offset - 4.0),
                QPointF(9.0, 12.0 + offset - 4.0),
                QPointF(12.0, 12.0 + offset),
            )
            phase_curve.cubicTo(
                QPointF(15.0, 12.0 + offset + 4.0),
                QPointF(17.5, 12.0 + offset + 4.0),
                QPointF(20.5, 12.0 + offset),
            )
            painter.setPen(_pen(color, 1.4))
            painter.drawPath(phase_curve)
    elif kind == "energy_loss":
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(9.0, 9.5), 5.6, 5.6)
        painter.setPen(_pen(CAD_ACCENT, 1.5))
        painter.drawLine(QPointF(9.0, 9.5), QPointF(12.2, 6.6))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(CAD_STROKE)))
        painter.drawEllipse(QPointF(9.0, 9.5), 1.0, 1.0)
        painter.setPen(_pen(CAD_STROKE, 1.4))
        painter.drawLine(QPointF(17.0, 11.5), QPointF(17.0, 20.0))
        painter.drawLine(QPointF(13.2, 13.4), QPointF(20.8, 13.4))
        painter.drawLine(QPointF(13.2, 13.4), QPointF(12.0, 17.2))
        painter.drawLine(QPointF(13.2, 13.4), QPointF(14.4, 17.2))
        painter.drawLine(QPointF(20.8, 13.4), QPointF(19.6, 17.2))
        painter.drawLine(QPointF(20.8, 13.4), QPointF(22.0, 17.2))
    elif kind == "scenario":
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(3.0, 4.5, 18.0, 14.0))
        painter.setPen(_pen(CAD_STROKE, 0.9, Qt.PenStyle.DotLine))
        painter.drawLine(QPointF(3.0, 11.5), QPointF(21.0, 11.5))
        painter.setPen(_pen(CAD_ACCENT, 1.6))
        painter.drawPolyline(
            _polygon(
                [
                    (4.2, 15.0),
                    (8.0, 15.0),
                    (8.0, 7.5),
                    (12.0, 7.5),
                    (12.0, 15.0),
                    (15.0, 15.0),
                    (15.0, 10.5),
                    (19.8, 10.5),
                ]
            )
        )
        painter.drawLine(QPointF(7.0, 20.0), QPointF(17.0, 20.0))
    elif kind == "reports":
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(
            _polygon([(5.0, 3.0), (15.0, 3.0), (19.0, 7.0), (19.0, 21.0), (5.0, 21.0), (5.0, 3.0)])
        )
        painter.drawPolyline(_polygon([(15.0, 3.0), (15.0, 7.0), (19.0, 7.0)]))
        painter.setPen(_pen(CAD_ACCENT, 1.3))
        painter.drawLine(QPointF(8.0, 9.5), QPointF(16.0, 9.5))
        painter.setPen(_pen(CAD_STROKE, 1.2))
        painter.drawLine(QPointF(8.0, 13.0), QPointF(16.0, 13.0))
        painter.drawLine(QPointF(8.0, 16.5), QPointF(13.5, 16.5))
    elif kind == "grid_symbol":
        painter.setPen(_pen(CAD_ACCENT, 2.0))
        painter.drawLine(QPointF(4.0, 12.0), QPointF(20.0, 12.0))
        painter.setPen(_pen(CAD_STROKE, 1.5))
        painter.drawLine(QPointF(8.0, 8.0), QPointF(8.0, 16.0))
        painter.drawLine(QPointF(16.0, 8.0), QPointF(16.0, 16.0))
    else:
        painter.drawRect(QRectF(5.0, 5.0, 14.0, 14.0))


def make_cad_pixmap(kind: str, size: int = 24) -> QPixmap:
    """Render one 2x HiDPI monochrome CAD icon pixmap."""
    pixmap, painter = _new_pixmap(size, size)
    painter.scale(float(size) / 24.0, float(size) / 24.0)
    _draw_icon(painter, kind)
    painter.end()
    return pixmap


def make_cad_icon(kind: str, size: int = 24) -> QIcon:
    """Return a 2x HiDPI QIcon for the given ribbon action kind."""
    return QIcon(make_cad_pixmap(kind, size))


def make_symbol_pixmap(key: str, width: int = 72, height: int = 40) -> QPixmap:
    """Render one 2x HiDPI Symbol Palette IEEE tile glyph."""
    pixmap, painter = _new_pixmap(width, height)
    cx = width / 2.0
    cy = height / 2.0
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_pen(CAD_STROKE, 1.6))
    if key == "BUS":
        painter.setPen(_pen(CAD_ACCENT, 3.2))
        painter.drawLine(QPointF(cx - 24.0, cy), QPointF(cx + 24.0, cy))
        painter.setPen(_pen(CAD_STROKE, 1.3))
        painter.drawLine(QPointF(cx - 12.0, cy - 7.0), QPointF(cx - 12.0, cy + 7.0))
        painter.drawLine(QPointF(cx + 12.0, cy - 7.0), QPointF(cx + 12.0, cy + 7.0))
    elif key == "TRANSFORMER":
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(cx - 7.0, cy), 10.0, 10.0)
        painter.drawEllipse(QPointF(cx + 7.0, cy), 10.0, 10.0)
        painter.setPen(_pen(CAD_STROKE, 1.2))
        painter.drawLine(QPointF(cx - 25.0, cy), QPointF(cx - 17.0, cy))
        painter.drawLine(QPointF(cx + 17.0, cy), QPointF(cx + 25.0, cy))
    elif key == "SECTIONALIZING_SWITCH":
        painter.setPen(_pen(CAD_STROKE, 1.4))
        painter.drawLine(QPointF(cx - 24.0, cy), QPointF(cx - 6.0, cy))
        painter.drawLine(QPointF(cx + 6.0, cy), QPointF(cx + 24.0, cy))
        painter.setPen(_pen(CAD_ALARM, 1.5))
        painter.setBrush(QBrush(QColor(CAD_ALARM)))
        painter.drawRect(QRectF(cx - 6.0, cy - 6.0, 12.0, 12.0))
    elif key == "TIE_SWITCH":
        painter.setPen(_pen(CAD_STROKE, 1.4))
        painter.drawLine(QPointF(cx - 24.0, cy), QPointF(cx - 6.0, cy))
        painter.drawLine(QPointF(cx + 6.0, cy), QPointF(cx + 24.0, cy))
        painter.setPen(_pen(CAD_OK, 1.8))
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRect(QRectF(cx - 6.0, cy - 6.0, 12.0, 12.0))
        painter.drawLine(QPointF(cx - 4.0, cy + 4.0), QPointF(cx + 4.0, cy - 4.0))
    elif key == "SUBSTATION":
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(cx, cy), 11.0, 11.0)
        path = QPainterPath(QPointF(cx - 7.0, cy))
        path.cubicTo(cx - 4.0, cy - 6.0, cx - 1.0, cy - 6.0, cx, cy)
        path.cubicTo(cx + 1.0, cy + 6.0, cx + 4.0, cy + 6.0, cx + 7.0, cy)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
    elif key == "PV_DER":
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRect(QRectF(cx - 15.0, cy - 10.0, 30.0, 20.0))
        painter.setPen(_pen(CAD_STROKE, 1.2))
        painter.drawLine(QPointF(cx - 5.0, cy - 10.0), QPointF(cx - 5.0, cy + 10.0))
        painter.drawLine(QPointF(cx + 5.0, cy - 10.0), QPointF(cx + 5.0, cy + 10.0))
        painter.drawLine(QPointF(cx - 15.0, cy), QPointF(cx + 15.0, cy))
    elif key == "WIND_DER":
        painter.drawLine(QPointF(cx, cy + 2.0), QPointF(cx, cy + 14.0))
        painter.drawLine(QPointF(cx - 7.0, cy + 14.0), QPointF(cx + 7.0, cy + 14.0))
        for dx, dy in ((0.0, -14.0), (-12.0, 7.0), (12.0, 7.0)):
            painter.drawLine(QPointF(cx, cy), QPointF(cx + dx, cy + dy))
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(cx, cy), 2.4, 2.4)
    elif key == "BESS":
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRect(QRectF(cx - 15.0, cy - 9.0, 30.0, 18.0))
        painter.drawRect(QRectF(cx + 15.0, cy - 4.0, 3.5, 8.0))
        painter.setPen(_pen(CAD_ACCENT, 1.8))
        painter.drawLine(QPointF(cx - 9.0, cy - 4.0), QPointF(cx - 9.0, cy + 4.0))
        painter.drawLine(QPointF(cx - 1.0, cy - 4.0), QPointF(cx - 1.0, cy + 4.0))
        painter.drawLine(QPointF(cx + 7.0, cy - 4.0), QPointF(cx + 7.0, cy + 4.0))
    elif key == "CONSUMER_LOAD":
        painter.drawLine(QPointF(cx, cy - 11.0), QPointF(cx, cy + 4.0))
        painter.drawPolygon(
            _polygon(
                [
                    (cx - 5.0, cy + 2.0),
                    (cx + 5.0, cy + 2.0),
                    (cx, cy + 12.0),
                ]
            )
        )
        painter.setBrush(QBrush(QColor("#FFFFFF")))
    else:
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(cx, cy), 12.0, 12.0)
        painter.setPen(_pen(CAD_ACCENT, 1.6))
        painter.drawLine(QPointF(cx - 7.0, cy), QPointF(cx - 1.0, cy))
        painter.drawLine(QPointF(cx + 1.0, cy), QPointF(cx + 7.0, cy))
        painter.setPen(_pen(CAD_STROKE, 1.4))
        painter.drawLine(QPointF(cx, cy - 7.0), QPointF(cx, cy + 7.0))
    painter.end()
    return pixmap


def make_brand_logo_pixmap(size: int = 48) -> QPixmap:
    """Return the 2x HiDPI GRIDMIND caduceus-busbar brand mark."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2.0)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(1.5, 1.5, float(size) - 3.0, float(size) - 3.0)
    painter.setPen(QPen(QColor(CAD_STROKE), 1.8))
    painter.setBrush(QBrush(QColor("#FFFFFF")))
    painter.drawRoundedRect(rect, 4.0, 4.0)
    painter.setPen(QPen(QColor(CAD_ACCENT), 2.6))
    painter.drawLine(QPointF(7.0, size * 0.34), QPointF(size - 7.0, size * 0.34))
    painter.drawLine(QPointF(7.0, size * 0.68), QPointF(size - 7.0, size * 0.68))
    painter.setPen(QPen(QColor(CAD_STROKE), 1.5))
    for x in (size * 0.28, size * 0.50, size * 0.72):
        painter.drawLine(QPointF(x, size * 0.23), QPointF(x, size * 0.79))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(QColor(CAD_ACCENT)))
    painter.drawEllipse(QPointF(size * 0.50, size * 0.51), 3.0, 3.0)
    painter.end()
    return pixmap
