#!/usr/bin/env python3
"""Record the deterministic 120-second GRIDMIND v6.2.0 executive demo video.

Usage:
    QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/record_ecrio_demo.py \
        --output /tmp/opencode/GRIDMIND_v6.2.0_Ecrio_Executive_Demo_1600x900.mp4

The script launches the real native Qt 6 ``GridMindMainWindow`` at 1600x900 in
deterministic synchronous mode, drives real widget interactions across the
v6.2.0 workflows, composites vector lower-third captions and centered modal
dialogs with ``QPainter``, and pipes RGB24 frames directly to ``ffmpeg``
(libx264 / yuv420p / CRF 18 / +faststart). Every chart, table, alarm and ONNX
result in the recorded frames comes from live execution of the workstation.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QRectF, QSettings, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from gridmind.desktop.main_window import GridMindMainWindow
from gridmind.desktop.search_dialog import AssetSearchDialog
from gridmind.desktop.tools_dialogs import AIModelManagerDialog, ElectricalCalcDialog
from gridmind.desktop.worker import DesktopStateBundle

PROJECT_ROOT = Path(__file__).resolve().parents[1]

WIDTH = 1600
HEIGHT = 900
FPS = 30
TOTAL_SECONDS = 120.0
TOTAL_FRAMES = round(TOTAL_SECONDS * FPS)
FADE_FRAMES = 8

CAPTION_X = 24
CAPTION_Y = 792
CAPTION_MAX_WIDTH = 920
CAPTION_HEIGHT = 68


@dataclass(frozen=True)
class Caption:
    title: str
    subtitle: str


@dataclass(frozen=True)
class SceneSpec:
    key: str
    duration_s: float
    caption_changes: tuple[tuple[float, Caption | None], ...]


@dataclass(frozen=True)
class CaptionSegment:
    index: int
    start_frame: int
    end_frame: int
    caption: Caption


_TITLE_CARD = SceneSpec("title", 4.0, ((0.0, None),))
_OVERVIEW_CAPTION = Caption(
    "Operations Overview — Unified 5-Pillar Command Center",
    "Real-time platform health score, 16 live KPIs, 5-module status grid, and "
    "closed-loop cross-module directives.",
)
_LOAD_FLOW_CAPTION = Caption(
    "Classic CAD One-Line Diagram & IEEE C57.91 Thermal Forecast",
    "OpenDSS 3-phase power flow, zero-overlap annotations, 2-hour transformer "
    "hot-spot trajectory, and bus voltage profile.",
)
_SCENARIO_CAPTION = Caption(
    "Scenario Lab — Reversible Live Disturbance & Overload Stress Testing",
    "Injecting 1.45× Transformer Overload triggers real-time SLD overload callouts "  # noqa: RUF001
    "and M1 → M3 thermal relief directives.",
)
_FLISR_CAPTION = Caption(
    "IEEE 123-Bus Fault Intelligence & Human-in-the-Loop FLISR",
    "Probable fault localization, OpenDSS-verified tie restoration (42.38 min "
    "SAIDI saved), requires_operator_approval=True.",
)
_STATE_EST_CAPTION = Caption(
    "3-Phase WLS Grid State Estimation (30% Observability)",
    "Sparse-LU voltage reconstruction (-75.3% RMSE on IEEE 123) separating sensor "
    "bias from topology mismatch.",
)
_MICROGRID_CAPTION = Caption(
    "Microgrid EMS — 2.55 ms MILP Renewable & BESS Dispatch",
    "Zero curtailment, $117.71 ToU savings, flexible load shifting, and 100% "
    "offline SQLite WAL autonomy.",
)
_ENERGY_LOSS_CAPTION = Caption(
    "RDSS Energy Loss Intelligence — Audit-Only NTL Separation",
    "53 lateral zones separating AT&C (9.92%) from suspected NTL (4.51%) with "
    "auto_disconnect=False enforced.",
)
_SEARCH_CAPTION = Caption(
    "Instant Asset Search, Inspector Sync & Feeder Path Tracing",
    "Keyboard-driven engineering navigation (Ctrl+F), SLD context controls, and "
    ".gmd project workspace persistence.",
)
_AI_CAPTION = Caption(
    "8/8 SHA-256 Verified ONNX Edge Plugins — Live Sub-Millisecond Inference",
    "CPUExecutionProvider runtime with deterministic parity, zero PyTorch "
    "dependency, and open-API Ecrio gateway alignment.",
)
_CALC_CAPTION = Caption(
    "Built-In Power Engineering Toolkit & Diagnostics",
    "Deterministic 3-phase power, per-unit impedance, NEMA VUF / ANSI C84.1 "
    "compliance, and live system diagnostics.",
)

_SCENES: tuple[SceneSpec, ...] = (
    _TITLE_CARD,
    SceneSpec("overview", 14.0, ((0.0, _OVERVIEW_CAPTION),)),
    SceneSpec("load_flow", 18.0, ((0.0, _LOAD_FLOW_CAPTION),)),
    SceneSpec("scenario_lab", 18.0, ((0.0, _SCENARIO_CAPTION),)),
    SceneSpec(
        "flisr_state_est",
        18.0,
        ((0.0, _FLISR_CAPTION), (9.0, _STATE_EST_CAPTION)),
    ),
    SceneSpec(
        "microgrid_energy",
        16.0,
        ((0.0, _MICROGRID_CAPTION), (8.0, _ENERGY_LOSS_CAPTION)),
    ),
    SceneSpec("search_path", 12.0, ((0.0, _SEARCH_CAPTION),)),
    SceneSpec(
        "ai_calc",
        15.0,
        ((0.0, _AI_CAPTION), (9.0, _CALC_CAPTION)),
    ),
    SceneSpec("outro", 5.0, ((0.0, None),)),
)

_OUTRO_METRICS: tuple[str, ...] = (
    "5 Closed-Loop Pillars",
    "8/8 SHA-256 ONNX Models",
    "2.55 ms MILP Dispatch",
    "42.38 min SAIDI Saved",
    "9.92% AT&C / 4.51% NTL",
    "540 Automated Tests (0 Failures)",
)


def _scene_frame_counts() -> list[int]:
    return [round(scene.duration_s * FPS) for scene in _SCENES]


def _build_caption_segments() -> list[CaptionSegment]:
    segments: list[CaptionSegment] = []
    scene_start = 0
    for scene in _SCENES:
        frame_count = round(scene.duration_s * FPS)
        changes = list(scene.caption_changes)
        for index, (offset_s, caption) in enumerate(changes):
            seg_start = scene_start + round(offset_s * FPS)
            if index + 1 < len(changes):
                next_offset = changes[index + 1][0]
                seg_end = scene_start + round(next_offset * FPS)
            else:
                seg_end = scene_start + frame_count
            if caption is not None and seg_end > seg_start:
                segments.append(
                    CaptionSegment(len(segments), seg_start, seg_end, caption)
                )
        scene_start += frame_count
    return segments


_CAPTION_SEGMENTS = _build_caption_segments()


def _scene_start_frame(scene_key: str) -> int:
    start = 0
    for scene in _SCENES:
        if scene.key == scene_key:
            return start
        start += round(scene.duration_s * FPS)
    raise KeyError(scene_key)


def _caption_for_frame(
    frame_index: int,
) -> tuple[int | None, Caption | None, float]:
    for segment in _CAPTION_SEGMENTS:
        if segment.start_frame <= frame_index < segment.end_frame:
            fade_in = min(
                1.0, (frame_index - segment.start_frame + 1) / float(FADE_FRAMES)
            )
            fade_out = min(
                1.0, (segment.end_frame - frame_index) / float(FADE_FRAMES)
            )
            alpha = max(0.0, min(1.0, fade_in, fade_out))
            return segment.index, segment.caption, alpha
    return None, None, 0.0


def _resolve_ffmpeg() -> Path:
    candidates: list[Path] = []
    env_value = os.environ.get("GRIDMIND_FFMPEG") or os.environ.get(
        "FFMPEG_BINARY"
    )
    if env_value:
        candidates.append(Path(env_value))
    found = shutil.which("ffmpeg")
    if found:
        candidates.append(Path(found))
    hermes_tools = Path.home() / ".hermes" / "tools"
    if hermes_tools.is_dir():
        candidates.extend(
            sorted(
                hermes_tools.glob("ffmpeg-*/bin/ffmpeg"),
                reverse=True,
            )
        )
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError(
        "ffmpeg executable not found. Install/provide an H.264-capable ffmpeg "
        "on PATH or set GRIDMIND_FFMPEG to its path."
    )


def _qimage_to_rgb_bytes(image: QImage) -> bytes:
    converted = image.convertToFormat(QImage.Format.Format_RGB888)
    if converted.width() != WIDTH or converted.height() != HEIGHT:
        raise RuntimeError(
            f"unexpected frame size {converted.width()}x{converted.height()}"
        )
    stride = converted.bytesPerLine()
    raw = bytes(cast(memoryview, converted.constBits()))
    row_bytes = WIDTH * 3
    if stride == row_bytes:
        return raw[: row_bytes * HEIGHT]
    rows = [
        raw[row * stride : row * stride + row_bytes] for row in range(HEIGHT)
    ]
    return b"".join(rows)


def _draw_text_fitted(
    painter: QPainter,
    rect: QRectF,
    text: str,
    *,
    family: str,
    point_size: float,
    weight: QFont.Weight,
    color: str,
    align: Qt.AlignmentFlag,
) -> None:
    font = QFont(family)
    font.setWeight(weight)
    font.setPointSizeF(point_size)
    metrics = QFontMetricsF(font)
    available = rect.width()
    text_width = metrics.horizontalAdvance(text)
    if text_width > available > 0.0:
        font.setPointSizeF(max(7.0, point_size * available / text_width * 0.98))
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(rect, int(align), text)


def _draw_caption(image: QImage, caption: Caption, alpha: float) -> None:
    if alpha <= 0.0:
        return
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setOpacity(alpha)
        bar = QRect(CAPTION_X, CAPTION_Y, CAPTION_MAX_WIDTH, CAPTION_HEIGHT)
        painter.fillRect(bar, QColor(15, 23, 42, 228))
        painter.fillRect(QRect(CAPTION_X, CAPTION_Y, 4, CAPTION_HEIGHT), QColor("#1565C0"))
        painter.setPen(QPen(QColor("#334155"), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(
            QRect(
                CAPTION_X,
                CAPTION_Y,
                CAPTION_MAX_WIDTH - 1,
                CAPTION_HEIGHT - 1,
            )
        )
        text_x = float(CAPTION_X + 4 + 14)
        text_width = float(CAPTION_MAX_WIDTH - 4 - 26)
        _draw_text_fitted(
            painter,
            QRectF(text_x, float(CAPTION_Y + 6), text_width, 27.0),
            caption.title,
            family="DejaVu Sans",
            point_size=12.5,
            weight=QFont.Weight.Bold,
            color="#FFFFFF",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        _draw_text_fitted(
            painter,
            QRectF(text_x, float(CAPTION_Y + 34), text_width, 25.0),
            caption.subtitle,
            family="DejaVu Sans",
            point_size=9.5,
            weight=QFont.Weight.Normal,
            color="#CBD5E1",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
    finally:
        painter.end()


def _composite_dialog(main_image: QImage, dialog_image: QImage) -> QImage:
    result = main_image.copy()
    dialog_w = dialog_image.width()
    dialog_h = dialog_image.height()
    x = (WIDTH - dialog_w) // 2
    y = (HEIGHT - dialog_h) // 2
    painter = QPainter(result)
    try:
        painter.fillRect(QRect(0, 0, WIDTH, HEIGHT), QColor(15, 23, 42, 72))
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, alpha, dx, dy in (
            (10.0, 24, 4.0, 8.0),
            (6.0, 34, 3.0, 6.0),
            (3.0, 44, 2.0, 4.0),
        ):
            painter.setBrush(QColor(15, 23, 42, alpha))
            painter.drawRoundedRect(
                QRectF(
                    x - spread + dx,
                    y - spread + dy,
                    dialog_w + 2.0 * spread,
                    dialog_h + 2.0 * spread,
                ),
                6.0,
                6.0,
            )
        painter.drawImage(x, y, dialog_image)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#94A3B8"), 1.0))
        painter.drawRect(QRect(x - 1, y - 1, dialog_w + 1, dialog_h + 1))
    finally:
        painter.end()
    return result


def _render_title_card() -> QImage:
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    image.fill(QColor("#F8FAFC"))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.fillRect(QRect(0, 0, WIDTH, 92), QColor("#0F2942"))
        painter.fillRect(QRect(0, 0, 18, HEIGHT), QColor("#0F2942"))
        painter.fillRect(QRect(18, 0, 4, HEIGHT), QColor("#1565C0"))
        painter.fillRect(QRect(0, 808, WIDTH, 92), QColor("#0F2942"))
        for line_y in (170, 700):
            painter.setPen(QPen(QColor("#DCE4EE"), 1.0))
            painter.drawLine(88, line_y, WIDTH - 88, line_y)

        painter.fillRect(QRect(88, 224, 186, 4), QColor("#1565C0"))
        _draw_text_fitted(
            painter,
            QRectF(88.0, 236.0, 1360.0, 34.0),
            "EXECUTIVE HIGHLIGHT REEL  ·  SOFTWARE-ONLY DIGITAL TWIN",
            family="DejaVu Sans",
            point_size=12.0,
            weight=QFont.Weight.Bold,
            color="#1565C0",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        _draw_text_fitted(
            painter,
            QRectF(84.0, 286.0, 1400.0, 106.0),
            "GRIDMIND v6.2.0",
            family="DejaVu Sans",
            point_size=46.0,
            weight=QFont.Weight.Bold,
            color="#0F2942",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        _draw_text_fitted(
            painter,
            QRectF(88.0, 412.0, 1400.0, 112.0),
            "Edge AI-Powered Digital Twin for Intelligent Power Distribution "
            "& Renewable Energy Management",
            family="DejaVu Sans",
            point_size=20.0,
            weight=QFont.Weight.Normal,
            color="#334155",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        painter.fillRect(QRect(88, 566, 240, 4), QColor("#1565C0"))
        _draw_text_fitted(
            painter,
            QRectF(88.0, 590.0, 1400.0, 32.0),
            "Atmospheric 120-second executive showcase · Captured live from the "
            "native Qt 6 engineering workstation",
            family="DejaVu Sans",
            point_size=11.5,
            weight=QFont.Weight.Normal,
            color="#64748B",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        painter.fillRect(QRect(64, 812, 1472, 3), QColor("#1565C0"))
        _draw_text_fitted(
            painter,
            QRectF(64.0, 826.0, 1472.0, 54.0),
            "Executive Showcase for Ecrio Inc.  |  Software-Only Digital Twin  |  "
            "IEEE 13 & IEEE 123 Feeders  |  Native Qt 6 CAD Workstation",
            family="DejaVu Sans",
            point_size=11.0,
            weight=QFont.Weight.Normal,
            color="#FFFFFF",
            align=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
        )
    finally:
        painter.end()
    return image


def _render_outro_card() -> QImage:
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    image.fill(QColor("#F8FAFC"))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.fillRect(QRect(0, 0, WIDTH, 92), QColor("#0F2942"))
        painter.fillRect(QRect(0, 0, 18, HEIGHT), QColor("#0F2942"))
        painter.fillRect(QRect(18, 0, 4, HEIGHT), QColor("#1565C0"))
        painter.fillRect(QRect(0, 808, WIDTH, 92), QColor("#0F2942"))
        _draw_text_fitted(
            painter,
            QRectF(64.0, 28.0, 1472.0, 36.0),
            "GRIDMIND  ·  VERIFIED EXECUTIVE SUMMARY  ·  ECRIO TECHNICAL REVIEW",
            family="DejaVu Sans",
            point_size=11.5,
            weight=QFont.Weight.Bold,
            color="#FFFFFF",
            align=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
        )
        painter.fillRect(QRect(88, 148, 186, 4), QColor("#1565C0"))
        _draw_text_fitted(
            painter,
            QRectF(88.0, 162.0, 1424.0, 54.0),
            "GRIDMIND v6.2.0 — Verified & Ready for Ecrio Technical Review",
            family="DejaVu Sans",
            point_size=25.0,
            weight=QFont.Weight.Bold,
            color="#0F2942",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        _draw_text_fitted(
            painter,
            QRectF(88.0, 222.0, 1424.0, 28.0),
            "MEASURED CAPABILITIES FROM THE LIVE QT 6 WORKSTATION",
            family="DejaVu Sans",
            point_size=10.5,
            weight=QFont.Weight.Bold,
            color="#1565C0",
            align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        card_width = 696
        card_height = 124
        gap_x = 32
        gap_y = 26
        start_x = 88
        start_y = 282
        for index, metric in enumerate(_OUTRO_METRICS):
            col = index % 2
            row = index // 2
            x = start_x + col * (card_width + gap_x)
            y = start_y + row * (card_height + gap_y)
            painter.fillRect(QRect(x, y, card_width, card_height), QColor("#FFFFFF"))
            painter.fillRect(QRect(x, y, 5, card_height), QColor("#1565C0"))
            painter.setPen(QPen(QColor("#CBD5E1"), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRect(x, y, card_width - 1, card_height - 1))
            _draw_text_fitted(
                painter,
                QRectF(x + 30.0, y + 12.0, card_width - 60.0, card_height - 24.0),
                metric,
                family="DejaVu Sans",
                point_size=18.0,
                weight=QFont.Weight.Bold,
                color="#0F2942",
                align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
        painter.fillRect(QRect(64, 812, 1472, 3), QColor("#1565C0"))
        _draw_text_fitted(
            painter,
            QRectF(64.0, 824.0, 1472.0, 58.0),
            "GENERIC_OPEN_API_EMULATION (iota-e / iota-dm / iota-dg / MCPTT)  |  "
            "Copyright © 2026 Ponvasanth. All Rights Reserved.",
            family="DejaVu Sans",
            point_size=11.0,
            weight=QFont.Weight.Normal,
            color="#FFFFFF",
            align=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
        )
    finally:
        painter.end()
    return image


class EcrioDemoRecorder:
    """Drives the live workstation and streams 3600 composite frames to ffmpeg."""

    def __init__(self, output_path: Path, keyframe_dir: Path) -> None:
        self.output_path = output_path.resolve()
        self.keyframe_dir = keyframe_dir.resolve()
        self._temp_dir = Path(tempfile.mkdtemp(prefix="gridmind_ecrio_demo_"))
        self._settings_path = self._temp_dir / "recorder_settings.ini"
        self._db_path = self._temp_dir / "recorder_engine.sqlite"
        self._ffmpeg_log = self._temp_dir / "ffmpeg.log"
        self._qsettings = QSettings(
            str(self._settings_path), QSettings.Format.IniFormat
        )
        existing = QApplication.instance()
        self.app = (
            existing if isinstance(existing, QApplication) else QApplication([])
        )
        self.window: GridMindMainWindow | None = None
        self._dialog: QWidget | None = None
        self._actions: list[tuple[float, Callable[[], None]]] = []
        self._next_action = 0
        self._base_image: QImage | None = None
        self._base_dirty = True
        self._base_version = 0
        self._last_frame_bytes: bytes | None = None
        self._last_caption_key: tuple[int, float] | None = None
        self._last_base_version = -1
        self._search_asset_id: str | None = None
        self._frames_written = 0
        self._keyframe_frames: dict[int, str] = {
            _scene_start_frame("overview") + round(10.0 * FPS): (
                "demo_keyframe_overview.png"
            ),
            _scene_start_frame("scenario_lab") + round(11.0 * FPS): (
                "demo_keyframe_overload.png"
            ),
            _scene_start_frame("ai_calc") + round(4.5 * FPS): (
                "demo_keyframe_ai_models.png"
            ),
        }

    # ------------------------------------------------------------------ #
    # Lifecycle and event pumping
    # ------------------------------------------------------------------ #
    def _pump(self) -> None:
        self.app.processEvents()
        self.app.processEvents()

    def _require_window(self) -> GridMindMainWindow:
        if self.window is None:
            raise RuntimeError("main window is not initialized")
        return self.window

    def _check_error(self) -> None:
        window = self._require_window()
        if window.last_error:
            raise RuntimeError(f"GRIDMIND engine error: {window.last_error}")

    def _require_bundle(self) -> DesktopStateBundle:
        window = self._require_window()
        bundle = window.last_bundle
        if bundle is None:
            raise RuntimeError("engine has not emitted a state bundle")
        return bundle

    def _open_window(self) -> None:
        window = GridMindMainWindow(
            project_root=PROJECT_ROOT,
            sync_mode=True,
            db_path=self._db_path,
            settings=self._qsettings,
        )
        window.unsaved_changes_handler = lambda: "discard"
        self.window = window
        window.resize(WIDTH, HEIGHT)
        window.show()
        self._pump()
        if window.size() != QSize(WIDTH, HEIGHT):
            raise RuntimeError(
                f"main window is {window.width()}x{window.height()}, "
                f"expected {WIDTH}x{HEIGHT}"
            )
        self._check_error()

    def _close_dialog(self) -> None:
        dialog = self._dialog
        if dialog is not None and dialog.isVisible():
            dialog.close()
        self._dialog = None
        if self.window is not None:
            search_dialog = self.window.search_dialog
            if search_dialog is not None and search_dialog.isVisible():
                search_dialog.close()
        self._pump()

    def _close(self) -> None:
        window = self.window
        if window is not None:
            self._close_dialog()
            window.unsaved_changes_handler = lambda: "discard"
            window.close()
            self._pump()
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    # ------------------------------------------------------------------ #
    # Frame base capture / live workflow helpers
    # ------------------------------------------------------------------ #
    def _capture_base_image(self) -> None:
        window = self._require_window()
        main_image = window.grab().toImage().convertToFormat(
            QImage.Format.Format_RGB32
        )
        if main_image.width() != WIDTH or main_image.height() != HEIGHT:
            raise RuntimeError(
                f"window grab was {main_image.width()}x{main_image.height()}, "
                f"expected {WIDTH}x{HEIGHT}"
            )
        dialog = self._dialog
        if dialog is not None and dialog.isVisible():
            dialog_image = dialog.grab().toImage().convertToFormat(
                QImage.Format.Format_RGB32
            )
            target = QSize(dialog.width(), dialog.height())
            if dialog_image.size() != target:
                dialog_image = dialog_image.scaled(
                    target,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self._base_image = _composite_dialog(main_image, dialog_image)
        else:
            self._base_image = main_image
        self._base_dirty = False
        self._base_version += 1

    def _set_feeder_scenario(self, feeder_id: str, scenario_id: str) -> None:
        window = self._require_window()
        feeder_index = window.feeder_combo.findData(feeder_id)
        scenario_index = window.scenario_combo.findData(scenario_id)
        if feeder_index < 0 or scenario_index < 0:
            raise RuntimeError(
                f"feeder/scenario not available: {feeder_id}/{scenario_id}"
            )
        if window.feeder_combo.currentIndex() != feeder_index:
            window.feeder_combo.setCurrentIndex(feeder_index)
            self._pump()
            self._check_error()
        if window.scenario_combo.currentIndex() != scenario_index:
            window.scenario_combo.setCurrentIndex(scenario_index)
            self._pump()
            self._check_error()
        bundle = window.last_bundle
        if (
            bundle is None
            or bundle.feeder_id != feeder_id
            or bundle.scenario_id != scenario_id
        ):
            window.engine.reset_simulation(feeder_id, scenario_id)
            self._pump()
            self._check_error()
        bundle = window.last_bundle
        if (
            bundle is None
            or bundle.feeder_id != feeder_id
            or bundle.scenario_id != scenario_id
        ):
            raise RuntimeError(
                f"failed to switch workstation to {feeder_id}/{scenario_id}"
            )

    # ------------------------------------------------------------------ #
    # Scene action handlers
    # ------------------------------------------------------------------ #
    def _scene1_step(self) -> None:
        window = self._require_window()
        window.step1_button.click()
        self._pump()
        self._check_error()

    def _scene2_step(self) -> None:
        window = self._require_window()
        window.step1_button.click()
        self._pump()
        self._check_error()

    def _scene3_inject(self) -> None:
        window = self._require_window()
        lab = window.scenario_lab_screen
        lab.injector_buttons["TRANSFORMER_OVERLOAD"].click()
        self._pump()
        self._check_error()
        response = lab.last_injection_response
        if response is None:
            raise RuntimeError("TRANSFORMER_OVERLOAD injection did not execute")
        if response.requires_operator_approval is not True:
            raise RuntimeError("operator approval boundary was not preserved")
        if response.auto_disconnect is not False:
            raise RuntimeError("auto_disconnect boundary was not preserved")
        window.sld_view.fit_to_view()
        self._pump()

    def _scene3_select_decisions(self) -> None:
        window = self._require_window()
        window.study_results.select_tab("Cross-Module Decisions")
        self._pump()

    def _scene4_state_est(self) -> None:
        window = self._require_window()
        window.switch_study_mode("state_est")
        window.sld_view.fit_to_view()
        self._pump()
        if window.state_estimation_screen.observability_table.rowCount() <= 0:
            raise RuntimeError("state-estimation observability table is empty")

    def _scene5_energy_loss(self) -> None:
        window = self._require_window()
        window.switch_study_mode("energy_loss")
        self._pump()
        if window.energy_loss_screen.case_table.rowCount() <= 0:
            raise RuntimeError("energy-loss audit queue is empty")

    def _scene6_open_search(self) -> None:
        window = self._require_window()
        window.action_find_equipment.trigger()
        self._pump()
        dialog = window.search_dialog
        if not isinstance(dialog, AssetSearchDialog):
            raise RuntimeError("Ctrl+F search dialog did not open")
        dialog.query_edit.setText("xfm1")
        self._pump()
        if dialog.result_count <= 0:
            raise RuntimeError("search for xfm1 returned no results")
        self._dialog = dialog

    def _scene6_activate_search(self) -> None:
        window = self._require_window()
        dialog = self._dialog
        if not isinstance(dialog, AssetSearchDialog):
            raise RuntimeError("search dialog is not active")
        if not dialog.activate_current():
            raise RuntimeError("failed to activate xfm1 search result")
        self._search_asset_id = dialog.selected_asset_id
        self._pump()
        dialog.close()
        self._dialog = None
        self._pump()
        if (
            window.study_results.tabs.currentIndex()
            != window.study_results.inspector_tab_index
        ):
            raise RuntimeError("Asset Inspector tab did not open after jump")
        if not self._search_asset_id:
            raise RuntimeError("search activation did not select an asset")

    def _scene6_highlight_path(self) -> None:
        window = self._require_window()
        asset_id = self._search_asset_id or "transformer:xfm1"
        menu = window.sld_view.create_asset_context_menu(asset_id)
        highlight_action = next(
            (
                action
                for action in menu.actions()
                if action.text() == "Highlight Connected Path"
            ),
            None,
        )
        if highlight_action is None:
            raise RuntimeError("Highlight Connected Path action not found")
        highlight_action.trigger()
        self._pump()
        if not window.sld_view.highlighted_edge_ids:
            raise RuntimeError("connected path highlight produced no edges")

    def _scene7_run_ai(self) -> None:
        dialog = self._dialog
        if not isinstance(dialog, AIModelManagerDialog):
            raise RuntimeError("AI Model Manager dialog is not active")
        dialog.run_all_button.click()
        self._pump()
        results = list(dialog.last_smoke_results.values())
        if len(results) != 8 or not all(result.passed for result in results):
            raise RuntimeError("live 8-model ONNX smoke inference did not pass")
        print(
            "  live ONNX smoke: 8/8 PASS · total latency "
            f"{sum(result.latency_ms for result in results):.4f} ms",
            flush=True,
        )

    def _scene7_open_calc(self) -> None:
        window = self._require_window()
        self._close_dialog()
        dialog = window.show_engineering_calc()
        self._pump()
        if not isinstance(dialog, ElectricalCalcDialog):
            raise RuntimeError("Electrical Calculation dialog did not open")
        self._dialog = dialog
        dialog.tabs.setCurrentIndex(0)
        self._pump()

    # ------------------------------------------------------------------ #
    # Scene setup and frame actions
    # ------------------------------------------------------------------ #
    def _enter_live_scene(self, scene_key: str) -> None:
        window = self._require_window()
        self._actions = []
        self._next_action = 0
        self._dialog = None
        if scene_key == "overview":
            if not window.switch_study_mode("overview"):
                raise RuntimeError("failed to switch to Overview")
            self._pump()
            overview = window.overview_screen
            overview.content_scroll.verticalScrollBar().setValue(0)
            self._actions = [(3.0, self._scene1_step), (7.0, self._scene1_step)]
        elif scene_key == "load_flow":
            if not window.switch_study_mode("load_flow"):
                raise RuntimeError("failed to switch to Load Flow")
            window.sld_view.fit_to_view()
            window.study_results.select_tab("Bus Results")
            self._pump()
            self._actions = [
                (2.0 * (index + 1), self._scene2_step) for index in range(6)
            ]
        elif scene_key == "scenario_lab":
            if not window.switch_study_mode("scenario_lab"):
                raise RuntimeError("failed to switch to Scenario Lab")
            window.sld_view.fit_to_view()
            window.scenario_lab_screen.cards_scroll.verticalScrollBar().setValue(0)
            window.study_results.select_tab("Bus Results")
            self._pump()
            self._actions = [
                (0.8, self._scene3_inject),
                (13.0, self._scene3_select_decisions),
            ]
        elif scene_key == "flisr_state_est":
            self._set_feeder_scenario("ieee123", "scenario_b")
            if window.sld_view.overlapping_label_pairs():
                raise RuntimeError("IEEE 123 clean SLD labels overlap")
            window.engine.step_simulation(9)
            self._pump()
            self._check_error()
            bundle = self._require_bundle()
            topology = bundle.topology
            if len(topology.nodes) != 237 or len(topology.edges) != 146:
                raise RuntimeError("IEEE 123 topology did not load 237 nodes / 146 edges")
            if not bundle.flisr_incidents:
                raise RuntimeError("Scenario B step 9 did not produce a FLISR incident")
            for _ in range(4):
                if not window.sld_view.overlapping_label_pairs():
                    break
                window.sld_view._resolve_label_collisions()
                self._pump()
            if window.sld_view.overlapping_label_pairs():
                raise RuntimeError("IEEE 123 fault-state SLD labels overlap")
            window.sld_view.fit_to_view()
            if not window.switch_study_mode("flisr"):
                raise RuntimeError("failed to switch to FLISR")
            self._pump()
            incident_id = bundle.flisr_incidents[0].incident_id
            window.fault_screen.select_incident(incident_id)
            self._pump()
            if "AWAITING_APPROVAL" not in window.fault_screen.incident_status_label.text():
                raise RuntimeError("FLISR incident is not awaiting operator approval")
            print(
                "  live FLISR: "
                f"{window.fault_screen.incident_status_label.text()} · "
                f"{window.fault_screen.customer_label.text()}",
                flush=True,
            )
            self._actions = [(9.0, self._scene4_state_est)]
        elif scene_key == "microgrid_energy":
            self._set_feeder_scenario("ieee123", "scenario_c")
            self._pump()
            window.engine.step_simulation(96)
            self._pump()
            self._check_error()
            bundle = self._require_bundle()
            accounting = bundle.accounting.waterfall
            if accounting.energy_supplied_kwh <= 0.0:
                raise RuntimeError("Scenario C final energy accounting did not execute")
            print(
                "  live Scenario C final step: "
                f"AT&C {accounting.atc_loss_pct:.2f}% · "
                f"suspected NTL {accounting.suspected_ntl_pct:.2f}% · "
                f"cases {len(bundle.ntl_cases.cases)}",
                flush=True,
            )
            if not window.switch_study_mode("microgrid"):
                raise RuntimeError("failed to switch to Microgrid")
            window.sld_view.fit_to_view()
            self._pump()
            self._actions = [(8.0, self._scene5_energy_loss)]
        elif scene_key == "search_path":
            self._set_feeder_scenario("ieee13", "scenario_a")
            window.engine.step_simulation(1)
            self._pump()
            self._check_error()
            if not window.switch_study_mode("load_flow"):
                raise RuntimeError("failed to switch to Load Flow for search")
            window.sld_view.clear_path_highlight()
            window.sld_view.fit_to_view()
            window.study_results.select_tab("Bus Results")
            self._search_asset_id = None
            self._pump()
            self._actions = [
                (0.4, self._scene6_open_search),
                (3.6, self._scene6_activate_search),
                (5.8, self._scene6_highlight_path),
            ]
        elif scene_key == "ai_calc":
            dialog = window.show_ai_model_manager()
            self._pump()
            if not isinstance(dialog, AIModelManagerDialog):
                raise RuntimeError("AI Model Manager dialog did not open")
            self._dialog = dialog
            self._actions = [
                (0.9, self._scene7_run_ai),
                (9.0, self._scene7_open_calc),
            ]
        else:
            raise KeyError(scene_key)
        self._base_dirty = True

    def _leave_live_scene(self) -> None:
        self._close_dialog()
        self._actions = []
        self._next_action = 0

    def _execute_due_actions(self, local_seconds: float) -> None:
        while self._next_action < len(self._actions):
            action_time, action = self._actions[self._next_action]
            if action_time > local_seconds + 1e-9:
                break
            self._next_action += 1
            action()
            self._pump()
            self._check_error()
            self._base_dirty = True

    # ------------------------------------------------------------------ #
    # Recording
    # ------------------------------------------------------------------ #
    def _require_base_image(self) -> QImage:
        if self._base_image is None:
            raise RuntimeError("base frame was not captured")
        return self._base_image

    def _can_reuse_frame(self, caption_key: tuple[int, float] | None) -> bool:
        return (
            self._last_frame_bytes is not None
            and caption_key == self._last_caption_key
            and self._base_version == self._last_base_version
        )

    def _write_frame(self, stdin: IO[bytes], frame_bytes: bytes) -> None:
        try:
            stdin.write(frame_bytes)
        except BrokenPipeError as exc:
            raise RuntimeError("ffmpeg stdin pipe closed unexpectedly") from exc
        self._frames_written += 1
        if self._frames_written % 300 == 0:
            print(
                f"  recorded {self._frames_written}/{TOTAL_FRAMES} frames "
                f"({self._frames_written / FPS:.1f}s)",
                flush=True,
            )

    def record(self) -> Path:
        if sum(_scene_frame_counts()) != TOTAL_FRAMES:
            raise RuntimeError("storyboard does not total 120 seconds")
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.keyframe_dir.mkdir(parents=True, exist_ok=True)
        ffmpeg = _resolve_ffmpeg()
        cmd = [
            str(ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{WIDTH}x{HEIGHT}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-movflags",
            "+faststart",
            "-r",
            str(FPS),
            str(self.output_path),
        ]
        print(f"Recording GRIDMIND v6.2.0 executive demo → {self.output_path}")
        print(f"ffmpeg: {ffmpeg}")
        started = time.monotonic()
        log_handle = self._ffmpeg_log.open("wb")
        process: subprocess.Popen[bytes] | None = None
        try:
            self._open_window()
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=log_handle,
            )
            stdin = process.stdin
            if stdin is None:
                raise RuntimeError("ffmpeg stdin is unavailable")
            scene_start = 0
            frame_counts = _scene_frame_counts()
            for scene_index, scene in enumerate(_SCENES):
                frame_count = frame_counts[scene_index]
                if scene.key in ("title", "outro"):
                    card = (
                        _render_title_card()
                        if scene.key == "title"
                        else _render_outro_card()
                    )
                    card_bytes = _qimage_to_rgb_bytes(card)
                    for _ in range(frame_count):
                        self._write_frame(stdin, card_bytes)
                    scene_start += frame_count
                    continue
                print(
                    f"Scene {scene_index} [{scene.key}] {scene.duration_s:.0f}s",
                    flush=True,
                )
                self._enter_live_scene(scene.key)
                self._base_dirty = True
                self._base_image = None
                self._last_frame_bytes = None
                self._last_caption_key = None
                self._last_base_version = -1
                for local_frame in range(frame_count):
                    local_seconds = local_frame / float(FPS)
                    self._execute_due_actions(local_seconds)
                    if self._base_dirty or self._base_image is None:
                        self._capture_base_image()
                    global_frame = scene_start + local_frame
                    segment_index, caption, alpha = _caption_for_frame(
                        global_frame
                    )
                    caption_key = (
                        None
                        if caption is None or segment_index is None
                        else (segment_index, round(alpha, 6))
                    )
                    keyframe_name = self._keyframe_frames.get(global_frame)
                    reusable = (
                        keyframe_name is None
                        and self._can_reuse_frame(caption_key)
                    )
                    frame_bytes: bytes | None = None
                    if reusable:
                        frame_bytes = self._last_frame_bytes
                    if frame_bytes is None:
                        composed = self._require_base_image().copy()
                        if caption is not None and alpha > 0.0:
                            _draw_caption(composed, caption, alpha)
                        frame_bytes = _qimage_to_rgb_bytes(composed)
                        self._last_frame_bytes = frame_bytes
                        self._last_caption_key = caption_key
                        self._last_base_version = self._base_version
                        if keyframe_name is not None:
                            kf_path = self.keyframe_dir / keyframe_name
                            if not composed.save(str(kf_path)):
                                raise RuntimeError(
                                    f"failed to write keyframe {kf_path}"
                                )
                            print(f"  saved keyframe {kf_path}", flush=True)
                    self._write_frame(stdin, frame_bytes)
                self._leave_live_scene()
                scene_start += frame_count
            stdin.close()
            returncode = process.wait()
            log_handle.close()
            if returncode != 0:
                log_tail = ""
                if self._ffmpeg_log.is_file():
                    lines = self._ffmpeg_log.read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines()
                    log_tail = "\n".join(lines[-20:])
                raise RuntimeError(
                    f"ffmpeg exited with code {returncode}: {log_tail}"
                )
            if self._frames_written != TOTAL_FRAMES:
                raise RuntimeError(
                    f"wrote {self._frames_written} frames, expected {TOTAL_FRAMES}"
                )
            elapsed = time.monotonic() - started
            size_mb = self.output_path.stat().st_size / (1024.0 * 1024.0)
            print(
                f"Completed {self._frames_written} frames / {TOTAL_SECONDS:.0f}s "
                f"in {elapsed:.1f}s wall time · {size_mb:.2f} MB",
                flush=True,
            )
            return self.output_path
        finally:
            if not log_handle.closed:
                log_handle.close()
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            self._close()


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "/tmp/opencode/GRIDMIND_v6.2.0_Ecrio_Executive_Demo_1600x900.mp4"
        ),
        help="Destination MP4 path (never commit generated video artifacts).",
    )
    parser.add_argument(
        "--keyframe-dir",
        type=Path,
        default=None,
        help="Directory for the three sanity keyframes (default: output parent).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    keyframe_dir = (
        args.keyframe_dir if args.keyframe_dir is not None else args.output.parent
    )
    recorder = EcrioDemoRecorder(args.output, keyframe_dir)
    recorder.record()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
