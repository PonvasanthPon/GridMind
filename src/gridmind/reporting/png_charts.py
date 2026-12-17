"""Deterministic high-resolution PNG engineering chart renderer (Pillow).

Renders scope-specific charts at 1200x700 from :class:`EngineeringReportPayload`
data with no browser/kaleido dependency.  When a DejaVu TrueType font is
available it is used; otherwise Pillow's bundled default font is used.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from gridmind.schemas.product import EngineeringReportPayload, ReportCell, ReportScope

_WIDTH = 1200
_HEIGHT = 700
_BG = (248, 250, 252)
_INK = (15, 23, 42)
_MUTED = (100, 116, 139)
_GRID = (203, 213, 225)
_NAVY = (15, 37, 71)
_BLUE = (37, 99, 235)
_GREEN = (22, 163, 74)
_AMBER = (245, 158, 11)
_RED = (220, 38, 38)
_PURPLE = (124, 58, 237)
_CYAN = (8, 145, 178)
_PALETTE = (_BLUE, _GREEN, _AMBER, _RED, _PURPLE, _CYAN, _NAVY)

FontType = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _load_font(size: int, *, bold: bool = False) -> FontType:
    candidates = (
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if bold
        else Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    )
    try:
        if candidates.is_file():
            return ImageFont.truetype(str(candidates), size)
    except OSError:
        pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fmt(value: float) -> str:
    magnitude = abs(value)
    if magnitude >= 1000.0:
        return f"{value:,.0f}"
    if magnitude >= 100.0:
        return f"{value:.1f}"
    if magnitude >= 1.0:
        return f"{value:.2f}"
    return f"{value:.3f}"


def _base_canvas(title: str, subtitle: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (_WIDTH, _HEIGHT), _BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, _WIDTH, 88), fill=_NAVY)
    draw.text((32, 20), title, fill=(255, 255, 255), font=_load_font(26, bold=True))
    draw.text((32, 56), subtitle, fill=(203, 213, 225), font=_load_font(14))
    draw.text(
        (32, _HEIGHT - 28),
        "Real-Time Simulated Telemetry | 100% Software-Only Digital Twin | "
        "Decision Support Only | proprietary_sdk_used=False | auto_disconnect=False",
        fill=_MUTED,
        font=_load_font(12),
    )
    return image, draw


def _axes(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    y_min: float,
    y_max: float,
    *,
    y_label: str,
    x_labels: Sequence[str] = (),
    ticks: int = 5,
) -> None:
    left, top, right, bottom = box
    draw.rectangle(box, outline=_GRID, width=2)
    if y_max <= y_min:
        y_max = y_min + 1.0
    font = _load_font(12)
    for index in range(ticks + 1):
        fraction = index / ticks
        value = y_min + (y_max - y_min) * fraction
        y = bottom - int((bottom - top) * fraction)
        draw.line((left, y, right, y), fill=_GRID, width=1)
        draw.text((left - 78, y - 8), _fmt(value), fill=_MUTED, font=font)
    draw.text((12, top - 28), y_label, fill=_INK, font=_load_font(13, bold=True))
    if x_labels:
        step = max(1, len(x_labels) // 12)
        for index, label in enumerate(x_labels):
            if index % step != 0 and index != len(x_labels) - 1:
                continue
            x = left + int((right - left) * (index + 0.5) / max(len(x_labels), 1))
            draw.text((x - 18, bottom + 10), str(label)[:8], fill=_MUTED, font=font)


def _nice_range(values: Sequence[float], *, include_zero: bool = True) -> tuple[float, float]:
    if not values:
        return (0.0, 1.0)
    low = min(values)
    high = max(values)
    if include_zero:
        low = min(0.0, low)
        high = max(0.0, high)
    if abs(high - low) < 1e-9:
        high = low + 1.0
    padding = (high - low) * 0.12
    return (low - (padding if low < 0.0 else 0.0), high + padding)


def _bar_chart(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    labels: Sequence[str],
    values: Sequence[float],
    *,
    y_label: str,
    value_suffix: str = "",
) -> None:
    low, high = _nice_range(values)
    _axes(draw, box, low, high, y_label=y_label)
    left, top, right, bottom = box
    span = max(high - low, 1e-9)
    count = max(len(values), 1)
    slot = (right - left) / count
    bar_width = max(8, int(slot * 0.58))
    font = _load_font(12, bold=True)
    small = _load_font(11)
    for index, (label, value) in enumerate(zip(labels, values, strict=True)):
        x_center = left + slot * (index + 0.5)
        y_value = bottom - int((value - low) / span * (bottom - top))
        y_zero = bottom - int((0.0 - low) / span * (bottom - top))
        y_top = min(y_value, y_zero)
        y_bottom = max(y_value, y_zero)
        if y_bottom - y_top < 2:
            y_bottom = y_top + 2
        draw.rectangle(
            (
                int(x_center - bar_width / 2),
                int(y_top),
                int(x_center + bar_width / 2),
                int(y_bottom),
            ),
            fill=_PALETTE[index % len(_PALETTE)],
            outline=_INK,
        )
        value_text = f"{_fmt(value)}{value_suffix}"
        draw.text(
            (int(x_center - 24), int(min(y_top, y_bottom) - 18)),
            value_text,
            fill=_INK,
            font=font,
        )
        max_chars = max(4, int(slot / 8))
        draw.text(
            (int(x_center - len(str(label)[:max_chars]) * 3),
             bottom + 30),
            str(label)[:max_chars],
            fill=_MUTED,
            font=small,
        )


def _line_chart(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    series: Sequence[tuple[str, Sequence[float], tuple[int, int, int]]],
    *,
    y_label: str,
    x_labels: Sequence[str] = (),
) -> None:
    all_values = [float(value) for _name, values, _color in series for value in values]
    low, high = _nice_range(all_values)
    _axes(draw, box, low, high, y_label=y_label, x_labels=x_labels)
    left, top, right, bottom = box
    span = max(high - low, 1e-9)
    points = max((len(values) for _name, values, _color in series), default=0)
    x_denominator = max(points - 1, 1)
    for _name, values, color in series:
        if not values:
            continue
        coords: list[tuple[int, int]] = []
        for index, raw_value in enumerate(values):
            x = left + int((right - left) * index / x_denominator)
            y = bottom - int((float(raw_value) - low) / span * (bottom - top))
            coords.append((x, y))
        if len(coords) > 1:
            draw.line(coords, fill=color, width=3)
        for x, y in coords[:: max(1, len(coords) // 40)]:
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
    legend_x = left + 12
    for index, (name, _values, color) in enumerate(series):
        x = legend_x + index * 190
        draw.rectangle((x, top + 10, x + 14, top + 24), fill=color)
        draw.text((x + 20, top + 8), name, fill=_INK, font=_load_font(12))


def _row_float(row: Mapping[str, ReportCell], key: str, default: float = 0.0) -> float:
    raw = row.get(key, default)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return default


def _metric(payload: EngineeringReportPayload, *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in payload.summary_metrics:
            return float(payload.summary_metrics[key])
    return default


def _timeseries_values(
    payload: EngineeringReportPayload, key: str
) -> list[float]:
    values: list[float] = []
    for row in payload.timeseries:
        raw = row.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            values.append(float(raw))
    return values


def _render_unified(payload: EngineeringReportPayload) -> bytes:
    image, draw = _base_canvas(
        "GRIDMIND Unified Platform Health Scorecard",
        f"Feeder {payload.feeder_id or 'n/a'} | Scenario {payload.scenario_id or 'n/a'} | "
        f"Step {payload.sim_step} | Health {payload.platform_health_score:.2f} "
        f"({payload.platform_status})",
    )
    labels = ["M1", "M2", "M3", "M4", "M5", "Overall"]
    values = [float(payload.module_scores.get(f"M{i}", 0.0)) for i in range(1, 6)]
    values.append(float(payload.platform_health_score))
    _bar_chart(
        draw,
        (110, 130, 1150, 560),
        labels,
        values,
        y_label="Module / Platform Score (0-100)",
    )
    return _save(image)


def _render_m1(payload: EngineeringReportPayload) -> bytes:
    image, draw = _base_canvas(
        "Module 1 - Transformer Thermal Intelligence",
        f"Feeder {payload.feeder_id or 'n/a'} | Step {payload.sim_step} | "
        f"Monitored transformers {int(_metric(payload, 'monitored_transformers'))} | "
        f"At risk {int(_metric(payload, 'assets_at_risk_count'))}",
    )
    hot = _timeseries_values(payload, "transformer_hot_spot_c")
    oil = _timeseries_values(payload, "transformer_top_oil_c")
    if len(hot) >= 2:
        _line_chart(
            draw,
            (110, 130, 1150, 560),
            [
                ("Hot-spot (C)", hot, _RED),
                ("Top-oil (C)", oil, _BLUE),
            ],
            y_label="Transformer Temperature (deg C)",
            x_labels=[str(index) for index in range(len(hot))],
        )
    else:
        labels = [
            str(row.get("asset_id", f"T{index + 1}"))
            for index, row in enumerate(payload.assets[:8])
        ]
        values = []
        for row in payload.assets[:8]:
            raw = row.get("hot_spot_c")
            values.append(float(raw) if isinstance(raw, (int, float)) else 0.0)
        if not values:
            hot_val = _metric(payload, "worst_hot_spot_c")
            labels, values = ["Worst hot-spot"], [hot_val]
        _bar_chart(
            draw,
            (110, 130, 1150, 560),
            labels,
            values,
            y_label="Transformer Hot-Spot Temperature (deg C)",
            value_suffix=" C",
        )
    return _save(image)


def _render_m2(payload: EngineeringReportPayload) -> bytes:
    image, draw = _base_canvas(
        "Module 2 - Fault Detection & FLISR Restoration",
        f"Feeder {payload.feeder_id or 'n/a'} | Step {payload.sim_step} | "
        "Switching requires explicit operator approval",
    )
    labels = ["Unserved kW", "Restored kW", "Radiality %", "PF verified %"]
    values = [
        _metric(payload, "unserved_kw"),
        _metric(payload, "restored_kw"),
        _metric(payload, "radiality_verified_pct"),
        _metric(payload, "powerflow_verified_pct"),
    ]
    if not any(values) and payload.flisr_incidents:
        labels = []
        values = []
        for incident in payload.flisr_incidents[:8]:
            labels.append(str(incident.get("fault_type", "F"))[:8])
            raw = incident.get("restored_kw")
            values.append(float(raw) if isinstance(raw, (int, float)) else 0.0)
    _bar_chart(
        draw,
        (110, 130, 1150, 560),
        labels,
        values,
        y_label="Restoration / Verification Metric",
    )
    return _save(image)


def _render_m3(payload: EngineeringReportPayload) -> bytes:
    image, draw = _base_canvas(
        "Module 3 - Renewable Microgrid EMS Dispatch",
        f"Feeder {payload.feeder_id or 'n/a'} | Step {payload.sim_step} | "
        f"Condition {payload.summary_text.get('operating_condition', 'NORMAL_GRID_CONNECTED')}",
    )
    schedule = payload.assets
    if schedule and "step_offset" in schedule[0]:
        pv = [
            _row_float(row, "pv_forecast_kw")
            + _row_float(row, "wind_forecast_kw")
            for row in schedule
        ]
        load = [_row_float(row, "load_forecast_kw") for row in schedule]
        bess = [_row_float(row, "bess_power_kw") for row in schedule]
        soc = [_row_float(row, "projected_soc_pct") for row in schedule]
        _line_chart(
            draw,
            (110, 130, 1150, 560),
            [
                ("PV + wind (kW)", pv, _GREEN),
                ("Load (kW)", load, _AMBER),
                ("BESS power (kW)", bess, _BLUE),
                ("Projected SoC (%)", soc, _PURPLE),
            ],
            y_label="Dispatch Power (kW) / SoC (%)",
            x_labels=[str(index) for index in range(len(schedule))],
        )
    else:
        pv_hist = _timeseries_values(payload, "pv_generation_kw")
        load_hist = _timeseries_values(payload, "load_kw")
        bess_hist = _timeseries_values(payload, "bess_power_kw")
        soc_hist = _timeseries_values(payload, "bess_soc_pct")
        if len(pv_hist) >= 2:
            _line_chart(
                draw,
                (110, 130, 1150, 560),
                [
                    ("PV (kW)", pv_hist, _GREEN),
                    ("Load (kW)", load_hist, _AMBER),
                    ("BESS power (kW)", bess_hist, _BLUE),
                    ("SoC (%)", soc_hist, _PURPLE),
                ],
                y_label="Power (kW) / SoC (%)",
                x_labels=[str(index) for index in range(len(pv_hist))],
            )
        else:
            labels = ["PV avail", "PV dispatch", "Load", "BESS SoC %", "Grid import"]
            values = [
                _metric(payload, "pv_available_kw"),
                _metric(payload, "pv_dispatched_kw"),
                _metric(payload, "total_load_kw"),
                _metric(payload, "bess_soc_pct"),
                _metric(payload, "grid_import_kw"),
            ]
            _bar_chart(draw, (110, 130, 1150, 560), labels, values, y_label="EMS Metric")
    return _save(image)


def _render_m4(payload: EngineeringReportPayload) -> bytes:
    image, draw = _base_canvas(
        "Module 4 - Three-Phase Voltage Profile & Grid Monitoring",
        f"Feeder {payload.feeder_id or 'n/a'} | Step {payload.sim_step} | "
        f"Direct observability {_metric(payload, 'direct_observability_pct'):.1f}% | "
        f"Anomaly {payload.summary_text.get('anomaly_mode', 'NORMAL_STATE')}",
    )
    bus_rows = [row for row in payload.assets if "voltage_pu" in row and "bus_id" in row]
    if len(bus_rows) >= 2:
        bus_rows = sorted(bus_rows, key=lambda row: str(row.get("bus_id", "")))
        labels = [str(row.get("bus_id", "")) for row in bus_rows]
        voltages = [_row_float(row, "voltage_pu", 1.0) for row in bus_rows]
        low, high = 0.90, 1.08
        _axes(
            draw,
            (110, 130, 1150, 560),
            low,
            high,
            y_label="Estimated Bus Voltage (p.u.)",
            x_labels=labels,
        )
        left, top, right, bottom = (110, 130, 1150, 560)
        span = high - low
        for threshold, color in ((0.95, _RED), (1.05, _RED)):
            y = bottom - int((threshold - low) / span * (bottom - top))
            draw.line((left, y, right, y), fill=color, width=2)
        count = max(len(voltages), 1)
        coords: list[tuple[int, int]] = []
        for index, value in enumerate(voltages):
            x = left + int((right - left) * (index + 0.5) / count)
            y = bottom - int((value - low) / span * (bottom - top))
            coords.append((x, y))
        if len(coords) > 1:
            draw.line(coords, fill=_BLUE, width=3)
        for x, y in coords:
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=_BLUE)
    else:
        vmin = _timeseries_values(payload, "voltage_min_pu")
        vmax = _timeseries_values(payload, "voltage_max_pu")
        if len(vmin) >= 2:
            low, high = _nice_range(vmin + vmax, include_zero=False)
            low = min(low, 0.90)
            high = max(high, 1.08)
            _axes(
                draw,
                (110, 130, 1150, 560),
                low,
                high,
                y_label="Voltage (p.u.)",
                x_labels=[str(index) for index in range(len(vmin))],
            )
            left, top, right, bottom = (110, 130, 1150, 560)
            span = high - low
            x_den = max(len(vmin) - 1, 1)
            for values, color in ((vmax, _RED), (vmin, _BLUE)):
                coords = [
                    (
                        left + int((right - left) * index / x_den),
                        bottom - int((value - low) / span * (bottom - top)),
                    )
                    for index, value in enumerate(values)
                ]
                if len(coords) > 1:
                    draw.line(coords, fill=color, width=3)
        else:
            labels = ["Vmin p.u.", "Vmax p.u.", "VUF %", "Max LNR"]
            values = [
                _metric(payload, "v_min_pu", default=1.0),
                _metric(payload, "v_max_pu", default=1.0),
                _metric(payload, "max_vuf_pct"),
                _metric(payload, "max_lnr"),
            ]
            _bar_chart(
                draw,
                (110, 130, 1150, 560),
                labels,
                values,
                y_label="Grid Monitoring Metric",
            )
    return _save(image)


def _render_m5(payload: EngineeringReportPayload) -> bytes:
    image, draw = _base_canvas(
        "Module 5 - RDSS Energy-Accounting Waterfall (AT&C vs NTL)",
        f"Feeder {payload.feeder_id or 'n/a'} | Step {payload.sim_step} | "
        f"AT&C {_metric(payload, 'atc_loss_pct'):.2f}% vs suspected NTL "
        f"{_metric(payload, 'suspected_ntl_pct'):.2f}% | audit-only",
    )
    labels = ["Supplied", "Metered", "Tech loss", "Residual", "Suspected NTL", "Drift"]
    values = [
        _metric(payload, "energy_supplied_kwh"),
        _metric(payload, "energy_metered_kwh"),
        _metric(payload, "technical_loss_kwh"),
        _metric(payload, "residual_unaccounted_kwh"),
        _metric(payload, "attributed_suspected_ntl_kwh"),
        _metric(payload, "attributed_meter_drift_kwh"),
    ]
    _bar_chart(
        draw,
        (110, 130, 1150, 560),
        labels,
        values,
        y_label="Energy (kWh)",
        value_suffix=" kWh",
    )
    return _save(image)


def _save(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def render_scope_chart(scope: ReportScope, payload: EngineeringReportPayload) -> bytes:
    """Render a valid 1200x700 PNG chart for the requested report scope."""
    renderers: dict[ReportScope, Callable[[EngineeringReportPayload], bytes]] = {
        "unified": _render_unified,
        "m1_transformer": _render_m1,
        "m2_fault_flisr": _render_m2,
        "m3_microgrid": _render_m3,
        "m4_state_estimation": _render_m4,
        "m5_ntl_accounting": _render_m5,
    }
    renderer = renderers.get(scope, _render_unified)
    return renderer(payload)
