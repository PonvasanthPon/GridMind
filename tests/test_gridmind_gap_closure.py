"""Gap-closure unit and bridge integration coverage for protection analytics.

Covers all five fundamental upgrades:
1. M4 cyber FDI lockout interlock over M2 FLISR;
2. M2 high-impedance arc fault detection;
3. IEEE 519-2022 harmonic storm damping;
4. CEA/IEGC frequency stability and fast-frequency response;
5. coherent three-phase undervoltage discrimination and Volt-VAR support.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

from gridmind import protection_analytics as pa
from gridmind.protection_analytics import (
    FDI_INTERLOCK_REASON,
    action_execution_mode,
    action_requires_operator_approval,
    assess_fdi,
    assess_frequency_stability,
    assess_major_grid_event,
    assess_overcurrent_stress,
    assess_power_quality_harmonics,
    compute_volt_var_support,
    detect_high_impedance_arc,
    discriminate_undervoltage_vs_baddata,
    enforce_flisr_fdi_interlock,
    select_primary_action,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_bridge_module() -> ModuleType:
    script = ROOT / "scripts" / "playground_gridmind_bridge.py"
    spec = importlib.util.spec_from_file_location("playground_gridmind_bridge_test", script)
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load playground bridge module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _request_json(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    *,
    method: str = "POST",
) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        f"{base_url}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8")
            return int(response.status), cast(dict[str, Any], json.loads(body))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        return int(exc.code), cast(dict[str, Any], json.loads(body))


@pytest.fixture(scope="module")
def bridge_server() -> Iterator[str]:
    module = _load_bridge_module()
    engine = module.RealGridMindEngine(ROOT)
    server = module.BridgeHTTPServer(
        ("127.0.0.1", 0), module.BridgeHandler, engine, quiet=True
    )
    port = int(server.server_address[1])
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def _base_metrics() -> dict[str, Any]:
    return {
        "v_pu": 1.0,
        "v_r_pu": 1.0,
        "v_y_pu": 1.0,
        "v_b_pu": 1.0,
        "i_r_a": 400.0,
        "i_y_a": 395.0,
        "i_b_a": 390.0,
        "i_n_a": 12.0,
        "p_mw": 0.5,
        "q_mvar": 0.15,
        "s_mva": 0.52,
        "loading_pct": 50.0,
        "pf": 0.96,
        "freq_hz": 50.0,
        "thd_v_pct": 2.0,
        "thd_i_pct": 3.5,
        "imbalance_pct": 2.0,
        "hotspot_c": 58.0,
        "oil_c": 45.0,
        "ambient_c": 34.0,
        "tech_loss_pct": 3.2,
        "ntl_pct": 1.2,
        "breaker_open": False,
        "tap_pos": 0.0,
    }


def _payload(
    asset_id: str,
    suite: str,
    rated_mva: float,
    nominal_kv: float,
    metrics: dict[str, Any],
) -> dict[str, Any]:
    return {
        "asset_id": asset_id,
        "suite": suite,
        "rated_mva": rated_mva,
        "nominal_kv": nominal_kv,
        "timestamp_ms": int(time.time() * 1000),
        "metrics": metrics,
        "topology": {
            "downstream_nodes": 10,
            "downstream_edges": 12,
            "downstream_homes": 5,
            "affected_homes_dark": 0,
            "candidate_ties": ["TIE-04", "TIE-11"],
        },
        "history": {},
    }


def _nominal_payloads() -> dict[str, dict[str, Any]]:
    substation = _base_metrics()
    substation.update(
        {
            "v_r_pu": 1.0,
            "v_y_pu": 0.999,
            "v_b_pu": 0.999,
            "i_r_a": 1140.0,
            "i_y_a": 1116.0,
            "i_b_a": 1109.0,
            "i_n_a": 28.0,
            "p_mw": 202.9,
            "q_mvar": 67.2,
            "s_mva": 213.7,
            "loading_pct": 67.9,
            "pf": 0.949,
            "thd_v_pct": 3.6,
            "thd_i_pct": 4.1,
            "imbalance_pct": 3.0,
            "hotspot_c": 65.4,
            "oil_c": 47.4,
            "tech_loss_pct": 3.5,
            "ntl_pct": 1.0,
            "current_base_kv": 110.0,
        }
    )
    dt = _base_metrics()
    dt.update(
        {
            "v_pu": 0.99,
            "v_r_pu": 0.99,
            "v_y_pu": 0.99,
            "v_b_pu": 0.99,
            "i_r_a": 450.0,
            "i_y_a": 445.0,
            "i_b_a": 440.0,
            "i_n_a": 15.0,
            "p_mw": 0.28,
            "q_mvar": 0.09,
            "s_mva": 0.295,
            "loading_pct": 59.0,
            "pf": 0.95,
            "thd_v_pct": 2.5,
            "thd_i_pct": 4.5,
            "imbalance_pct": 3.0,
            "hotspot_c": 60.0,
            "oil_c": 48.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 4.0,
            "current_base_kv": 0.415,
        }
    )
    building = _base_metrics()
    building.update(
        {
            "v_pu": 0.99,
            "v_r_pu": 0.99,
            "v_y_pu": 0.99,
            "v_b_pu": 0.99,
            "i_r_a": 25.0,
            "i_y_a": 24.5,
            "i_b_a": 24.0,
            "i_n_a": 3.0,
            "p_mw": 0.018,
            "q_mvar": 0.006,
            "s_mva": 0.019,
            "loading_pct": 55.0,
            "pf": 0.95,
            "thd_v_pct": 2.0,
            "thd_i_pct": 5.0,
            "imbalance_pct": 2.0,
            "hotspot_c": 45.0,
            "oil_c": 38.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 1.5,
            "current_base_kv": 0.23,
        }
    )
    der = _base_metrics()
    der.update(
        {
            "i_r_a": 50.0,
            "i_y_a": 49.0,
            "i_b_a": 48.0,
            "i_n_a": 3.0,
            "p_mw": 2.0,
            "q_mvar": 0.3,
            "s_mva": 2.02,
            "loading_pct": 40.0,
            "pf": 0.95,
            "thd_v_pct": 2.0,
            "thd_i_pct": 3.0,
            "imbalance_pct": 2.0,
            "hotspot_c": 55.0,
            "oil_c": 45.0,
            "tech_loss_pct": 2.0,
            "ntl_pct": 1.0,
            "soc_pct": 65.0,
            "der_output_mw": 2.0,
            "curtailment_mw": 0.0,
            "current_base_kv": 33.0,
        }
    )
    plant = _base_metrics()
    plant.update(
        {
            "i_r_a": 1200.0,
            "i_y_a": 1195.0,
            "i_b_a": 1190.0,
            "i_n_a": 20.0,
            "p_mw": 750.0,
            "q_mvar": 150.0,
            "s_mva": 765.0,
            "loading_pct": 75.0,
            "pf": 0.97,
            "thd_v_pct": 1.5,
            "thd_i_pct": 2.5,
            "imbalance_pct": 2.0,
            "hotspot_c": 58.0,
            "oil_c": 46.0,
            "tech_loss_pct": 3.0,
            "ntl_pct": 1.0,
            "current_base_kv": 400.0,
        }
    )
    return {
        "substation": _payload("GM-230-03", "substation", 315.0, 230.0, substation),
        "dt": _payload("DT-TEST-01", "dt", 0.5, 0.415, dt),
        "building": _payload("BLD-TEST-01", "building", 0.05, 0.23, building),
        "der": _payload("DER-TEST-01", "der", 5.0, 33.0, der),
        "plant": _payload("PLANT-TEST-01", "plant", 1000.0, 400.0, plant),
    }


def _thermal_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.933,
            "v_r_pu": 0.94,
            "v_y_pu": 0.93,
            "v_b_pu": 0.93,
            "i_r_a": 1100.0,
            "i_y_a": 1089.0,
            "i_b_a": 1078.0,
            "p_mw": 329.2,
            "q_mvar": 108.0,
            "s_mva": 346.5,
            "loading_pct": 110.0,
            "hotspot_c": 132.0,
            "oil_c": 108.0,
            "ambient_c": 34.0,
            "thd_v_pct": 4.5,
            "thd_i_pct": 7.5,
            "imbalance_pct": 5.0,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _ntl_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.955,
            "v_r_pu": 0.96,
            "v_y_pu": 0.95,
            "v_b_pu": 0.955,
            "i_r_a": 600.0,
            "i_y_a": 590.0,
            "i_b_a": 585.0,
            "p_mw": 0.82,
            "q_mvar": 0.25,
            "s_mva": 0.86,
            "loading_pct": 82.0,
            "hotspot_c": 66.0,
            "oil_c": 52.0,
            "thd_v_pct": 4.4,
            "thd_i_pct": 9.2,
            "imbalance_pct": 14.5,
            "ntl_pct": 48.0,
            "tech_loss_pct": 3.5,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _surge_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.84,
            "v_r_pu": 0.84,
            "v_y_pu": 0.84,
            "v_b_pu": 0.84,
            "i_r_a": 4626.4,
            "i_y_a": 4383.6,
            "i_b_a": 4331.6,
            "i_n_a": 313.9,
            "p_mw": 400.9,
            "q_mvar": 137.0,
            "s_mva": 423.7,
            "loading_pct": 80.0,
            "pf": 0.9463,
            "freq_hz": 49.98,
            "thd_v_pct": 5.2,
            "thd_i_pct": 8.5,
            "imbalance_pct": 6.5,
            "ambient_c": 34.0,
            "tap_pos": 4.0,
            "breaker_open": False,
            "hotspot_c": 99.0,
            "oil_c": 82.0,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _lightning_surge_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 1.48,
            "v_r_pu": 1.48,
            "v_y_pu": 1.48,
            "v_b_pu": 1.48,
            "i_r_a": 8547.3,
            "i_y_a": 8199.1,
            "i_b_a": 8124.5,
            "i_n_a": 450.1,
            "p_mw": 230.0,
            "q_mvar": 78.6,
            "s_mva": 243.0,
            "loading_pct": 77.1,
            "pf": 0.9463,
            "freq_hz": 49.98,
            "thd_v_pct": 28.0,
            "thd_i_pct": 28.0,
            "imbalance_pct": 5.0,
            "ambient_c": 34.0,
            "tap_pos": -6.0,
            "breaker_open": False,
            "hotspot_c": 72.0,
            "oil_c": 47.7,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _ferroresonance_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 1.3533,
            "v_r_pu": 1.86,
            "v_y_pu": 1.52,
            "v_b_pu": 0.68,
            "i_r_a": 1919.3,
            "i_y_a": 1342.3,
            "i_b_a": 1218.6,
            "i_n_a": 746.0,
            "p_mw": 191.2,
            "q_mvar": 113.4,
            "s_mva": 222.3,
            "loading_pct": 70.6,
            "pf": 0.86,
            "freq_hz": 49.98,
            "thd_v_pct": 25.5,
            "thd_i_pct": 21.5,
            "imbalance_pct": 46.0,
            "ambient_c": 34.0,
            "tap_pos": -6.0,
            "breaker_open": False,
            "hotspot_c": 106.0,
            "oil_c": 78.0,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _cyber_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 1.0,
            "v_r_pu": 1.0,
            "v_y_pu": 1.0,
            "v_b_pu": 1.0,
            "i_r_a": 2678.57,
            "i_y_a": 2332.54,
            "i_b_a": 2258.39,
            "i_n_a": 447.3,
            "p_mw": 273.05,
            "q_mvar": 93.28,
            "s_mva": 288.55,
            "loading_pct": 91.6,
            "pf": 0.946,
            "freq_hz": 49.4,
            "thd_v_pct": 11.5,
            "thd_i_pct": 19.5,
            "imbalance_pct": 17.0,
            "hotspot_c": 58.0,
            "oil_c": 46.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _arc_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.96,
            "v_r_pu": 0.96,
            "v_y_pu": 0.96,
            "v_b_pu": 0.96,
            "i_r_a": 25.0,
            "i_y_a": 1.25,
            "i_b_a": 1.0,
            "i_n_a": 23.5,
            "p_mw": 181.63,
            "q_mvar": 62.05,
            "s_mva": 191.94,
            "loading_pct": 60.9,
            "pf": 0.946,
            "thd_v_pct": 7.5,
            "thd_i_pct": 22.0,
            "imbalance_pct": 8.0,
            "hotspot_c": 48.0,
            "oil_c": 47.9,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _harmonic_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.96,
            "v_r_pu": 0.97,
            "v_y_pu": 0.95,
            "v_b_pu": 0.96,
            "i_r_a": 1514.8,
            "i_y_a": 1383.77,
            "i_b_a": 1355.69,
            "i_n_a": 169.4,
            "p_mw": 216.67,
            "q_mvar": 74.02,
            "s_mva": 228.97,
            "loading_pct": 72.69,
            "pf": 0.946,
            "thd_v_pct": 24.0,
            "thd_i_pct": 24.0,
            "imbalance_pct": 11.0,
            "hotspot_c": 61.0,
            "oil_c": 48.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _frequency_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.968,
            "v_r_pu": 0.968,
            "v_y_pu": 0.968,
            "v_b_pu": 0.968,
            "i_r_a": 1128.1,
            "i_y_a": 1086.6,
            "i_b_a": 1077.7,
            "i_n_a": 53.6,
            "p_mw": 188.45,
            "q_mvar": 64.38,
            "s_mva": 199.14,
            "loading_pct": 63.22,
            "pf": 0.946,
            "freq_hz": 48.65,
            "thd_v_pct": 3.1,
            "thd_i_pct": 5.2,
            "imbalance_pct": 4.5,
            "hotspot_c": 56.0,
            "oil_c": 44.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _undervoltage_payload(v_pu: float = 0.78) -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": v_pu,
            "v_r_pu": v_pu,
            "v_y_pu": v_pu,
            "v_b_pu": v_pu,
            "i_r_a": 1059.18,
            "i_y_a": 1007.72,
            "i_b_a": 996.69,
            "i_n_a": 66.53,
            "p_mw": 135.5,
            "q_mvar": 108.71,
            "s_mva": 173.72,
            "loading_pct": 55.15,
            "pf": 0.78,
            "thd_v_pct": 3.5,
            "thd_i_pct": 5.5,
            "imbalance_pct": 6.0,
            "hotspot_c": 58.0,
            "oil_c": 46.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def _real_fault_payloads() -> dict[str, dict[str, Any]]:
    bolted = _base_metrics()
    bolted.update(
        {
            "v_pu": 0.08,
            "v_r_pu": 0.08,
            "v_y_pu": 0.08,
            "v_b_pu": 0.08,
            "i_r_a": 6638.0,
            "i_y_a": 6612.0,
            "i_b_a": 6590.0,
            "i_n_a": 145.0,
            "p_mw": 18.4,
            "q_mvar": 192.0,
            "s_mva": 192.9,
            "loading_pct": 61.2,
            "pf": 0.095,
            "thd_v_pct": 8.5,
            "thd_i_pct": 8.5,
            "imbalance_pct": 2.4,
            "hotspot_c": 62.0,
            "oil_c": 48.0,
            "tech_loss_pct": 3.1,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    slg = _base_metrics()
    slg.update(
        {
            "v_pu": 0.867,
            "v_r_pu": 0.16,
            "v_y_pu": 1.22,
            "v_b_pu": 1.22,
            "i_r_a": 5700.0,
            "i_y_a": 900.0,
            "i_b_a": 800.0,
            "i_n_a": 180.0,
            "p_mw": 158.1,
            "q_mvar": 54.0,
            "s_mva": 167.1,
            "loading_pct": 53.0,
            "pf": 0.95,
            "thd_v_pct": 4.2,
            "thd_i_pct": 9.5,
            "imbalance_pct": 42.0,
            "hotspot_c": 60.0,
            "oil_c": 47.0,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    breaker = _base_metrics()
    breaker.update(
        {
            "v_pu": 0.0,
            "v_r_pu": 0.0,
            "v_y_pu": 0.0,
            "v_b_pu": 0.0,
            "i_r_a": 0.0,
            "i_y_a": 0.0,
            "i_b_a": 0.0,
            "i_n_a": 0.0,
            "p_mw": 0.0,
            "q_mvar": 0.0,
            "s_mva": 0.0,
            "loading_pct": 0.0,
            "pf": 0.0,
            "thd_v_pct": 0.0,
            "thd_i_pct": 0.0,
            "imbalance_pct": 0.0,
            "hotspot_c": 45.0,
            "oil_c": 40.0,
            "tech_loss_pct": 0.0,
            "ntl_pct": 0.0,
            "breaker_open": True,
            "current_base_kv": 110.0,
        }
    )
    return {
        "bolted": _payload("GM-230-03", "substation", 315.0, 230.0, bolted),
        "slg": _payload("GM-230-03", "substation", 315.0, 230.0, slg),
        "breaker": _payload("GM-230-03", "substation", 315.0, 230.0, breaker),
    }


def _cascade_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.0,
            "v_r_pu": 0.0,
            "v_y_pu": 0.0,
            "v_b_pu": 0.0,
            "i_r_a": 0.0,
            "i_y_a": 0.0,
            "i_b_a": 0.0,
            "i_n_a": 0.0,
            "p_mw": 0.0,
            "q_mvar": 0.0,
            "s_mva": 0.0,
            "loading_pct": 0.0,
            "pf": 0.0,
            "thd_v_pct": 0.0,
            "thd_i_pct": 0.0,
            "imbalance_pct": 0.0,
            "hotspot_c": 88.0,
            "oil_c": 66.0,
            "tech_loss_pct": 0.0,
            "ntl_pct": 0.0,
            "breaker_open": True,
            "current_base_kv": 110.0,
        }
    )
    payload = _payload("GM-230-03", "substation", 315.0, 230.0, metrics)
    topology = cast(dict[str, Any], payload["topology"])
    topology["downstream_nodes"] = 74
    topology["downstream_edges"] = 92
    topology["affected_nodes"] = 133
    topology["downstream_homes"] = 0
    topology["affected_homes_dark"] = 3305
    return payload


def _cyclone_payload() -> dict[str, Any]:
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.87,
            "v_r_pu": 0.87,
            "v_y_pu": 0.87,
            "v_b_pu": 0.87,
            "i_r_a": 2814.38,
            "i_y_a": 2509.84,
            "i_b_a": 2444.58,
            "i_n_a": 393.68,
            "p_mw": 145.9,
            "q_mvar": 49.85,
            "s_mva": 154.18,
            "loading_pct": 48.95,
            "pf": 0.95,
            "freq_hz": 49.98,
            "thd_v_pct": 8.5,
            "thd_i_pct": 12.0,
            "imbalance_pct": 14.0,
            "hotspot_c": 52.0,
            "oil_c": 48.02,
            "tech_loss_pct": 3.5,
            "ntl_pct": 0.0,
            "breaker_open": False,
            "current_base_kv": 110.0,
        }
    )
    return _payload("GM-230-03", "substation", 315.0, 230.0, metrics)


def test_nominal_zero_false_positives_all_suites(bridge_server: str) -> None:
    payloads = _nominal_payloads()
    assert set(payloads) == {"substation", "dt", "building", "der", "plant"}
    for suite, payload in payloads.items():
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200, suite
        assert result["detected"] is False, suite
        assert result["triggered_modules"] == [], suite
        assert result["primary_action"] is None, suite
        assert result["gap_diagnostic"]["unhandled_gap"] is False, suite
        assert result["fdi_lockout_active"] is False, suite
        assert result["modules"]["M4"]["raw_metrics"]["fdi_suspected"] is False, suite
        assert result["modules"]["M4"]["raw_metrics"]["coherent_undervoltage"] is False, suite


def test_cyber_fdi_lockout_interlock_and_execute_http(bridge_server: str) -> None:
    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate", _cyber_payload()
    )
    assert code == 200
    assert result["detected"] is True
    assert result["fdi_lockout_active"] is True
    assert result["switching_blocked"] is True
    primary = result["primary_action"]
    assert primary is not None
    assert primary["action_type"] == "M4_FDI_LOCKOUT_HOLD"
    assert primary["module"] == "M4"
    assert primary["execution_mode"] == "autonomous"
    assert primary["requires_operator_approval"] is False
    assert primary["auto_disconnect"] is False
    assert primary["switching_blocked"] is True
    assert primary["lockout_reason"] == FDI_INTERLOCK_REASON
    assert primary["execution_steps"] == [
        "WLS residual contradiction detected",
        "Locking out M2 FLISR breaker switching",
        "Telemetry quarantined for verification",
    ]
    assert result["governance"]["execution_mode"] == "autonomous"
    assert result["governance"]["requires_operator_approval"] is False
    assert result["modules"]["M4"]["raw_metrics"]["fdi_suspected"] is True
    assert result["modules"]["M4"]["raw_metrics"]["lock_flisr"] is True
    assert result["modules"]["M4"]["raw_metrics"]["switching_blocked"] is True
    assert result["modules"]["M2"]["raw_metrics"]["switching_blocked"] is True
    assert result["modules"]["M2"]["raw_metrics"]["lockout_reason"] == FDI_INTERLOCK_REASON
    action_types = {action["action_type"] for action in result["recommended_actions"]}
    action_types.add(primary["action_type"])
    assert "M2_FLISR_TRANSFER" not in action_types
    assert result["modules"]["M3"]["raw_metrics"]["freq_suppressed_by_fdi_lockout"] is True

    lock_code, lock_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": primary["action_id"],
            "action_type": "M2_FLISR_TRANSFER",
            "asset_id": "GM-230-03",
            "approved": True,
        },
    )
    assert lock_code == 422
    assert "FDI_LOCKOUT_ACTIVE" in lock_result["error"]

    hif_lock_code, hif_lock_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_type": "M2_HIF_ARC_ISOLATION",
            "asset_id": "GM-230-03",
            "approved": True,
        },
    )
    assert hif_lock_code == 422
    assert "FDI_LOCKOUT_ACTIVE" in hif_lock_result["error"]

    fdi_code, fdi_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": primary["action_id"],
            "action_type": primary["action_type"],
            "asset_id": "GM-230-03",
        },
    )
    assert fdi_code == 200
    assert fdi_result["executed"] is True
    assert fdi_result["execution_mode"] == "autonomous"
    assert fdi_result["requires_operator_approval"] is False
    assert fdi_result["execution_steps"] == primary["execution_steps"]
    assert fdi_result["map_effect"]["mode"] == "fdi_lockout"
    assert fdi_result["map_effect"]["switching_blocked"] is True
    assert fdi_result["auto_disconnect"] is False


def test_cyber_fdi_does_not_lock_real_faults(bridge_server: str) -> None:
    expected_modes = {
        "bolted": ("approval_required", True),
        "slg": ("autonomous", False),
        "breaker": ("autonomous", False),
    }
    for name, payload in _real_fault_payloads().items():
        expected_mode, expected_approval = expected_modes[name]
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200, name
        assert result["fdi_lockout_active"] is False, name
        assert result["modules"]["M4"]["raw_metrics"]["fdi_suspected"] is False, name
        assert result["modules"]["M2"]["raw_metrics"]["switching_blocked"] is False, name
        primary = result["primary_action"]
        assert primary["action_type"] == "M2_FLISR_TRANSFER", name
        assert primary["execution_mode"] == expected_mode, name
        assert primary["requires_operator_approval"] is expected_approval, name
        assert len(primary["execution_steps"]) == 3, name
        assert primary["execution_steps"][0] == "Isolating faulted bus section", name
        assert primary["button_label"].startswith("Execute Switching (TIE-"), name
        assert result["governance"]["execution_mode"] == expected_mode, name
        assert result["governance"]["requires_operator_approval"] is expected_approval, name
        assert result["modules"]["M2"]["raw_metrics"]["execution_mode"] == expected_mode, name
        assert (
            result["modules"]["M2"]["raw_metrics"]["requires_operator_approval"]
            is expected_approval
        ), name


def test_high_impedance_arc_detector_and_bridge(bridge_server: str) -> None:
    good = detect_high_impedance_arc(
        v_pu=0.96,
        thd_i_pct=22.0,
        thd_v_pct=7.5,
        hotspot_c=48.0,
        ntl_pct=0.0,
        i_r_a=25.0,
        i_y_a=1.25,
        i_b_a=1.0,
    )
    assert good.triggered is True
    assert good.action_type == "M2_HIF_ARC_ISOLATION"
    assert good.arc_risk_score > 0.5
    quiet = detect_high_impedance_arc(
        v_pu=1.0, thd_i_pct=3.5, thd_v_pct=2.0, hotspot_c=50.0, ntl_pct=0.0
    )
    assert quiet.triggered is False

    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate", _arc_payload()
    )
    assert code == 200
    assert result["detected"] is True
    assert result["gap_diagnostic"]["unhandled_gap"] is False
    assert result["primary_action"]["action_type"] == "M2_HIF_ARC_ISOLATION"
    assert result["primary_action"]["execution_mode"] == "autonomous"
    assert result["primary_action"]["requires_operator_approval"] is False
    assert result["modules"]["M2"]["raw_metrics"]["arc_fault_detected"] is True
    action = result["primary_action"]
    assert len(action["execution_steps"]) == 3
    assert action["execution_steps"][0] == "Isolating high-impedance arc branch"
    exec_code, exec_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": action["action_id"],
            "action_type": action["action_type"],
            "asset_id": "GM-230-03",
            "approved": True,
        },
    )
    assert exec_code == 200
    assert exec_result["execution_mode"] == "autonomous"
    assert exec_result["requires_operator_approval"] is False
    assert exec_result["execution_steps"] == action["execution_steps"]
    assert exec_result["map_effect"]["mode"] == "hif_isolated"
    assert exec_result["map_effect"]["restore_downstream"] is True
    unapproved_code, unapproved = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_type": "M2_HIF_ARC_ISOLATION",
            "asset_id": "GM-230-03",
            "approved": False,
        },
    )
    assert unapproved_code == 200
    assert unapproved["executed"] is True
    assert unapproved["execution_mode"] == "autonomous"
    assert unapproved["requires_operator_approval"] is False
    assert unapproved["execution_steps"] == action["execution_steps"]
    assert unapproved["map_effect"]["mode"] == "hif_isolated"


def test_power_quality_harmonic_detector_and_bridge(bridge_server: str) -> None:
    normal = assess_power_quality_harmonics(3.6, 4.1)
    assert normal.triggered is False
    assert normal.warning is False
    severe = assess_power_quality_harmonics(24.0, 24.0)
    assert severe.triggered is True
    assert severe.action_type == "M3_HARMONIC_FILTER_DAMPING"
    assert severe.k_factor_est > 1.0
    assert severe.pq_risk_score >= 0.9

    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate", _harmonic_payload()
    )
    assert code == 200
    assert result["detected"] is True
    assert result["primary_action"]["action_type"] == "M3_HARMONIC_FILTER_DAMPING"
    assert result["primary_action"]["execution_mode"] == "autonomous"
    assert result["primary_action"]["requires_operator_approval"] is False
    assert result["primary_action"]["execution_steps"] == [
        "IEEE 519 harmonic storm detected",
        "Engaging M3 active harmonic filter",
        "Damping THD-V and THD-I below 4%",
    ]
    action = result["primary_action"]
    exec_code, exec_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": action["action_id"],
            "action_type": action["action_type"],
            "asset_id": "GM-230-03",
        },
    )
    assert exec_code == 200
    assert exec_result["executed"] is True
    assert exec_result["execution_mode"] == "autonomous"
    assert exec_result["requires_operator_approval"] is False
    assert exec_result["execution_steps"] == action["execution_steps"]
    assert exec_result["map_effect"]["mode"] == "harmonic_damped"
    assert exec_result["map_effect"]["thd_target_pct"] == 3.2


def test_frequency_stability_detector_and_bridge(bridge_server: str) -> None:
    nominal = assess_frequency_stability(50.0, rated_mva=315.0)
    assert nominal.triggered is False
    assert nominal.stage == "NORMAL"
    borderline = assess_frequency_stability(49.95, rated_mva=315.0)
    assert borderline.triggered is False
    low = assess_frequency_stability(48.65, rated_mva=315.0)
    assert low.triggered is True
    assert low.stage == "UFLS_STAGE_2"
    assert low.delta_p_mw > 0.0
    assert low.delta_p_mw <= 315.0 * 0.15
    over = assess_frequency_stability(50.8, rated_mva=315.0)
    assert over.triggered is True
    assert over.stage == "OVER_FREQUENCY"

    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate", _frequency_payload()
    )
    assert code == 200
    assert result["detected"] is True
    assert result["primary_action"]["action_type"] == "M3_FAST_FREQ_RESPONSE"
    assert result["primary_action"]["execution_mode"] == "autonomous"
    assert result["primary_action"]["requires_operator_approval"] is False
    assert result["primary_action"]["execution_steps"] == [
        "Under-frequency 48.65 Hz detected",
        "Dispatching M3 BESS synthetic inertia",
        "Grid frequency stabilized near 49.96 Hz",
    ]
    action = result["primary_action"]
    exec_code, exec_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": action["action_id"],
            "action_type": action["action_type"],
            "asset_id": "GM-230-03",
        },
    )
    assert exec_code == 200
    assert exec_result["executed"] is True
    assert exec_result["execution_mode"] == "autonomous"
    assert exec_result["requires_operator_approval"] is False
    assert exec_result["map_effect"]["mode"] == "ffr_stabilized"
    assert exec_result["map_effect"]["freq_target_hz"] == 49.96


def test_coherent_undervoltage_volt_var_and_bridge(bridge_server: str) -> None:
    coherent = discriminate_undervoltage_vs_baddata(
        v_pu=0.78, v_r_pu=0.78, v_y_pu=0.78, v_b_pu=0.78, raw_bad_data_flag=True
    )
    assert coherent.coherent_undervoltage is True
    assert coherent.bad_data_flag is False
    incoherent = discriminate_undervoltage_vs_baddata(
        v_pu=0.867,
        v_r_pu=0.16,
        v_y_pu=1.22,
        v_b_pu=1.22,
        raw_bad_data_flag=True,
    )
    assert incoherent.coherent_undervoltage is False
    assert incoherent.bad_data_flag is True
    support = compute_volt_var_support(
        v_pu=0.78, coherent_undervoltage=True, rated_mva=315.0
    )
    assert support.triggered is True
    assert support.q_inject_mvar > 0.0
    assert support.target_v_pu == 0.97
    quiet = compute_volt_var_support(
        v_pu=1.0, coherent_undervoltage=False, rated_mva=315.0
    )
    assert quiet.triggered is False

    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate", _undervoltage_payload(0.78)
    )
    assert code == 200
    assert result["detected"] is True
    assert result["primary_action"]["action_type"] == "M3_VOLT_VAR_STABILIZATION"
    assert result["primary_action"]["execution_mode"] == "autonomous"
    assert result["primary_action"]["requires_operator_approval"] is False
    assert result["primary_action"]["execution_steps"] == [
        "Coherent three-phase undervoltage detected",
        "Injecting IEEE 1547 Volt-VAR reactive support",
        "Restoring bus voltage toward 0.97 p.u.",
    ]
    m4_raw = result["modules"]["M4"]["raw_metrics"]
    assert m4_raw["coherent_undervoltage"] is True
    assert m4_raw["bad_data_flag"] is False
    action_types = {a["action_type"] for a in result["recommended_actions"]}
    action_types.add(result["primary_action"]["action_type"])
    assert "M4_BAD_DATA_ISOLATE_ADVISORY" not in action_types
    action = result["primary_action"]
    exec_code, exec_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": action["action_id"],
            "action_type": action["action_type"],
            "asset_id": "GM-230-03",
        },
    )
    assert exec_code == 200
    assert exec_result["executed"] is True
    assert exec_result["execution_mode"] == "autonomous"
    assert exec_result["requires_operator_approval"] is False
    assert exec_result["map_effect"]["mode"] == "volt_var_boosted"
    assert exec_result["map_effect"]["v_target_pu"] == 0.97

    flood_code, flood_result = _request_json(
        bridge_server, "/api/gridmind/evaluate", _undervoltage_payload(0.72)
    )
    assert flood_code == 200
    assert flood_result["primary_action"]["action_type"] == "M3_VOLT_VAR_STABILIZATION"


def test_m1_m5_autonomous_governance_split(bridge_server: str) -> None:
    for payload, action_type, expected_mode in (
        (_thermal_payload(), "M1_PREEMPTIVE_RELIEF", "thermal_relief"),
        (_ntl_payload(), "M5_NTL_INSPECTION_TICKET", "ntl_inspection"),
    ):
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200
        assert result["detected"] is True
        primary = result["primary_action"]
        assert primary is not None
        assert primary["action_type"] == action_type
        assert primary["execution_mode"] == "autonomous"
        assert primary["requires_operator_approval"] is False
        assert primary["auto_disconnect"] is False
        assert isinstance(primary["execution_steps"], list)
        assert len(primary["execution_steps"]) == 3
        assert all(isinstance(step, str) and step for step in primary["execution_steps"])
        assert result["governance"]["execution_mode"] == "autonomous"
        assert result["governance"]["requires_operator_approval"] is False
        if action_type == "M5_NTL_INSPECTION_TICKET":
            assert primary["execution_steps"] == [
                "AT&C NTL anomaly flagged (auto_disconnect: false)",
                "Logging field inspection work order",
                "Power continuity preserved (0 homes dark)",
            ]
        exec_code, exec_result = _request_json(
            bridge_server,
            "/api/gridmind/execute",
            {
                "evaluation_id": result["evaluation_id"],
                "action_id": primary["action_id"],
                "action_type": primary["action_type"],
                "asset_id": "GM-230-03",
                "approved": False,
            },
        )
        assert exec_code == 200
        assert exec_result["executed"] is True
        assert exec_result["execution_mode"] == "autonomous"
        assert exec_result["requires_operator_approval"] is False
        assert exec_result["auto_disconnect"] is False
        assert exec_result["map_effect"]["mode"] == expected_mode
        assert exec_result["execution_steps"] == primary["execution_steps"]
        assert exec_result["work_order_id"].startswith("GM-WO-")


def test_autonomy_routing_prioritizes_m1_and_m3_over_m2(
    bridge_server: str,
) -> None:
    cases = (
        (_surge_payload(), "M1_PREEMPTIVE_RELIEF"),
        (_lightning_surge_payload(), "M3_HARMONIC_FILTER_DAMPING"),
        (_ferroresonance_payload(), "M3_HARMONIC_FILTER_DAMPING"),
    )
    for payload, expected_action in cases:
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200
        assert result["detected"] is True
        assert result["gap_diagnostic"]["unhandled_gap"] is False
        primary = result["primary_action"]
        assert primary is not None
        assert primary["action_type"] == expected_action, (
            result["triggered_modules"],
            result["modules"]["M1"]["raw_metrics"],
            result["modules"]["M2"]["raw_metrics"],
            result["modules"]["M3"]["raw_metrics"].get("action_type"),
        )
        assert primary["execution_mode"] == "autonomous"
        assert primary["requires_operator_approval"] is False
        assert result["governance"]["execution_mode"] == "autonomous"
        assert "M2" in result["triggered_modules"]


def test_autonomy_routing_physics_boundaries() -> None:
    # Thermal / overload priority before non-switching M2 FLISR claim.
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m1_thermal_triggered=True,
            v_min_pu=0.93,
            hotspot_c=132.0,
        )
        == "M1_PREEMPTIVE_RELIEF"
    )
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m1_thermal_triggered=True,
            v_min_pu=0.84,
            hotspot_c=99.0,
        )
        == "M1_PREEMPTIVE_RELIEF"
    )
    # Severe phase loss / outage / breaker open remains M2 approval-required.
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m1_thermal_triggered=True,
            v_min_pu=0.62,
            hotspot_c=112.0,
        )
        == "M2_FLISR_TRANSFER"
    )
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            breaker_open=True,
            v_min_pu=0.0,
            hotspot_c=132.0,
        )
        == "M2_FLISR_TRANSFER"
    )
    # Overvoltage + extreme THD resonance routes to M3 harmonic damping.
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m1_thermal_triggered=True,
            m3_harmonic_damping_triggered=True,
            v_min_pu=0.68,
            v_max_pu=1.86,
            hotspot_c=106.0,
            thd_v_pct=25.5,
        )
        == "M3_HARMONIC_FILTER_DAMPING"
    )
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m3_harmonic_damping_triggered=True,
            v_min_pu=1.48,
            v_max_pu=1.48,
            thd_v_pct=28.0,
        )
        == "M3_HARMONIC_FILTER_DAMPING"
    )
    # Just below numerical thresholds still requires M2 switching approval.
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m1_thermal_triggered=True,
            v_min_pu=0.9,
            v_max_pu=1.40,
            thd_v_pct=19.9,
        )
        == "M2_FLISR_TRANSFER"
    )
    assert (
        select_primary_action(
            m2_flisr_triggered=True,
            m3_harmonic_damping_triggered=True,
            v_min_pu=0.64,
            v_max_pu=1.50,
            thd_v_pct=25.0,
        )
        == "M2_FLISR_TRANSFER"
    )
    # FDI and NTL keep priority over thermal/harmonic routing.
    assert (
        select_primary_action(
            fdi_lockout_active=True,
            m2_flisr_triggered=True,
            m1_thermal_triggered=True,
            hotspot_c=132.0,
            v_min_pu=0.95,
        )
        == "M4_FDI_LOCKOUT_HOLD"
    )
    assert (
        select_primary_action(
            m5_ntl_triggered=True,
            m1_thermal_triggered=True,
            hotspot_c=132.0,
            v_min_pu=0.955,
        )
        == "M5_NTL_INSPECTION_TICKET"
    )
    assert select_primary_action() is None


def test_execution_mode_mapping_physics_major_only() -> None:
    assert action_execution_mode("M2_FLISR_TRANSFER") == "autonomous"
    assert (
        action_execution_mode("M2_FLISR_TRANSFER", major_event=True)
        == "approval_required"
    )
    assert action_requires_operator_approval("M2_FLISR_TRANSFER") is False
    assert (
        action_requires_operator_approval("M2_FLISR_TRANSFER", major_event=True)
        is True
    )
    for action_type in (
        "M1_PREEMPTIVE_RELIEF",
        "M2_HIF_ARC_ISOLATION",
        "M3_FAST_FREQ_RESPONSE",
        "M3_HARMONIC_FILTER_DAMPING",
        "M3_VOLT_VAR_STABILIZATION",
        "M3_BESS_RELIEF",
        "M4_FDI_LOCKOUT_HOLD",
        "M4_BAD_DATA_ISOLATE_ADVISORY",
        "M5_NTL_INSPECTION_TICKET",
    ):
        assert action_execution_mode(action_type, major_event=True) == "autonomous"
        assert action_execution_mode(action_type) == "autonomous"
        assert action_requires_operator_approval(action_type, major_event=True) is False


def test_major_vs_autonomous_physics_classifier_24_profiles() -> None:
    profiles: tuple[tuple[str, dict[str, Any], bool], ...] = (
        (
            "3ph_bolted",
            {
                "v_r_pu": 0.08,
                "v_y_pu": 0.08,
                "v_b_pu": 0.08,
                "i_r_a": 7807.0,
                "i_y_a": 7646.0,
                "i_b_a": 7611.0,
                "rated_mva": 315.0,
                "current_base_kv": 110.0,
                "loading_pct": 48.95,
                "hotspot_c": 62.0,
                "breaker_open": False,
            },
            True,
        ),
        (
            "slg",
            {
                "v_r_pu": 0.16,
                "v_y_pu": 1.22,
                "v_b_pu": 1.22,
                "i_r_a": 5698.46,
                "i_y_a": 911.75,
                "i_b_a": 797.79,
                "thd_v_pct": 4.2,
                "thd_i_pct": 9.5,
                "imbalance_pct": 42.0,
                "hotspot_c": 60.0,
                "loading_pct": 53.0,
            },
            False,
        ),
        (
            "ll",
            {
                "v_r_pu": 0.45,
                "v_y_pu": 0.45,
                "v_b_pu": 1.0,
                "i_r_a": 5900.8,
                "i_y_a": 5900.8,
                "i_b_a": 944.1,
                "thd_v_pct": 3.8,
                "thd_i_pct": 8.2,
                "imbalance_pct": 36.0,
                "hotspot_c": 60.0,
                "loading_pct": 47.6,
            },
            False,
        ),
        (
            "high_z_arc",
            {
                "v_r_pu": 0.96,
                "v_y_pu": 0.96,
                "v_b_pu": 0.96,
                "i_r_a": 25.0,
                "i_y_a": 1.25,
                "i_b_a": 1.0,
                "thd_v_pct": 7.5,
                "thd_i_pct": 22.0,
                "imbalance_pct": 8.0,
                "hotspot_c": 48.0,
                "loading_pct": 61.2,
            },
            False,
        ),
        (
            "breaker_trip",
            {
                "v_r_pu": 0.0,
                "v_y_pu": 0.0,
                "v_b_pu": 0.0,
                "i_r_a": 0.0,
                "i_y_a": 0.0,
                "i_b_a": 0.0,
                "p_mw": 0.0,
                "hotspot_c": 66.0,
                "loading_pct": 0.0,
                "breaker_open": True,
                "downstream_nodes": 74,
                "affected_nodes": 74,
                "affected_homes_dark": 1978,
            },
            False,
        ),
        (
            "open_neutral",
            {
                "v_r_pu": 1.23,
                "v_y_pu": 0.98,
                "v_b_pu": 0.70,
                "thd_v_pct": 2.4,
                "thd_i_pct": 6.4,
                "imbalance_pct": 38.5,
                "hotspot_c": 58.0,
                "loading_pct": 69.3,
            },
            False,
        ),
        (
            "thermal_meltdown",
            {
                "v_r_pu": 0.94,
                "v_y_pu": 0.93,
                "v_b_pu": 0.93,
                "thd_v_pct": 4.5,
                "thd_i_pct": 7.5,
                "imbalance_pct": 5.0,
                "hotspot_c": 132.0,
                "loading_pct": 112.2,
            },
            False,
        ),
        (
            "surge_200",
            {
                "v_r_pu": 0.84,
                "v_y_pu": 0.84,
                "v_b_pu": 0.84,
                "thd_v_pct": 5.2,
                "thd_i_pct": 8.5,
                "imbalance_pct": 6.5,
                "hotspot_c": 99.0,
                "loading_pct": 136.0,
            },
            False,
        ),
        (
            "insulation_fail",
            {
                "v_r_pu": 0.94,
                "v_y_pu": 0.94,
                "v_b_pu": 0.94,
                "thd_v_pct": 7.2,
                "thd_i_pct": 14.5,
                "imbalance_pct": 9.0,
                "hotspot_c": 106.0,
                "loading_pct": 87.0,
            },
            False,
        ),
        (
            "cascade_blackout",
            {
                "v_r_pu": 0.0,
                "v_y_pu": 0.0,
                "v_b_pu": 0.0,
                "i_r_a": 0.0,
                "i_y_a": 0.0,
                "i_b_a": 0.0,
                "p_mw": 0.0,
                "hotspot_c": 88.0,
                "loading_pct": 0.0,
                "breaker_open": True,
                "downstream_nodes": 74,
                "affected_nodes": 133,
                "affected_homes_dark": 3305,
            },
            True,
        ),
        (
            "cyclone_strike",
            {
                "v_r_pu": 0.87,
                "v_y_pu": 0.87,
                "v_b_pu": 0.87,
                "thd_v_pct": 8.5,
                "thd_i_pct": 12.0,
                "imbalance_pct": 14.0,
                "hotspot_c": 52.0,
                "loading_pct": 48.95,
                "freq_hz": 49.98,
            },
            True,
        ),
        (
            "monsoon_flood",
            {
                "v_r_pu": 0.72,
                "v_y_pu": 0.72,
                "v_b_pu": 0.72,
                "thd_v_pct": 6.5,
                "thd_i_pct": 11.0,
                "imbalance_pct": 8.0,
                "hotspot_c": 64.0,
                "loading_pct": 53.0,
            },
            False,
        ),
        (
            "lightning_strike",
            {
                "v_r_pu": 1.48,
                "v_y_pu": 1.48,
                "v_b_pu": 1.48,
                "thd_v_pct": 28.0,
                "thd_i_pct": 28.0,
                "imbalance_pct": 5.0,
                "hotspot_c": 72.0,
                "loading_pct": 78.2,
            },
            False,
        ),
        (
            "voltage_collapse",
            {
                "v_r_pu": 0.78,
                "v_y_pu": 0.78,
                "v_b_pu": 0.78,
                "thd_v_pct": 3.5,
                "thd_i_pct": 5.5,
                "imbalance_pct": 6.0,
                "hotspot_c": 58.0,
                "loading_pct": 55.7,
            },
            False,
        ),
        (
            "freq_plunge",
            {
                "v_r_pu": 0.97,
                "v_y_pu": 0.97,
                "v_b_pu": 0.97,
                "thd_v_pct": 3.1,
                "thd_i_pct": 5.2,
                "imbalance_pct": 4.5,
                "hotspot_c": 56.0,
                "loading_pct": 63.9,
                "freq_hz": 48.65,
            },
            False,
        ),
        (
            "harmonic_storm",
            {
                "v_r_pu": 0.97,
                "v_y_pu": 0.95,
                "v_b_pu": 0.96,
                "thd_v_pct": 24.0,
                "thd_i_pct": 24.0,
                "imbalance_pct": 11.0,
                "hotspot_c": 61.0,
                "loading_pct": 73.4,
            },
            False,
        ),
        (
            "ntl_theft",
            {
                "v_r_pu": 0.96,
                "v_y_pu": 0.95,
                "v_b_pu": 0.955,
                "thd_v_pct": 4.4,
                "thd_i_pct": 9.2,
                "imbalance_pct": 14.5,
                "hotspot_c": 66.0,
                "loading_pct": 112.2,
            },
            False,
        ),
        (
            "cyber_fdi",
            {
                "v_r_pu": 1.0,
                "v_y_pu": 1.0,
                "v_b_pu": 1.0,
                "thd_v_pct": 11.5,
                "thd_i_pct": 19.5,
                "imbalance_pct": 17.0,
                "hotspot_c": 58.0,
                "loading_pct": 91.8,
                "freq_hz": 49.4,
            },
            False,
        ),
        (
            "single_phasing",
            {
                "v_r_pu": 0.0,
                "v_y_pu": 0.95,
                "v_b_pu": 0.93,
                "thd_v_pct": 3.4,
                "thd_i_pct": 6.8,
                "imbalance_pct": 45.0,
                "hotspot_c": 112.0,
                "loading_pct": 74.8,
            },
            False,
        ),
        (
            "ferroresonance",
            {
                "v_r_pu": 1.86,
                "v_y_pu": 1.52,
                "v_b_pu": 0.68,
                "thd_v_pct": 25.5,
                "thd_i_pct": 21.5,
                "imbalance_pct": 46.0,
                "hotspot_c": 106.0,
                "loading_pct": 70.7,
            },
            False,
        ),
        (
            "sympathetic_trip",
            {
                "v_r_pu": 0.0,
                "v_y_pu": 0.0,
                "v_b_pu": 0.0,
                "i_r_a": 0.0,
                "i_y_a": 0.0,
                "i_b_a": 0.0,
                "p_mw": 0.0,
                "hotspot_c": 54.0,
                "loading_pct": 0.0,
                "breaker_open": True,
                "downstream_nodes": 74,
                "affected_nodes": 74,
                "affected_homes_dark": 1978,
            },
            False,
        ),
        (
            "ev_stampede",
            {
                "v_r_pu": 0.88,
                "v_y_pu": 0.87,
                "v_b_pu": 0.86,
                "thd_v_pct": 7.2,
                "thd_i_pct": 19.5,
                "imbalance_pct": 7.5,
                "hotspot_c": 122.0,
                "loading_pct": 119.0,
            },
            False,
        ),
        (
            "der_backfeed",
            {
                "v_r_pu": 1.16,
                "v_y_pu": 1.15,
                "v_b_pu": 1.17,
                "p_mw": -106.0,
                "thd_v_pct": 9.5,
                "thd_i_pct": 11.5,
                "imbalance_pct": 5.5,
                "hotspot_c": 58.0,
                "loading_pct": 37.4,
                "freq_hz": 50.85,
            },
            False,
        ),
        (
            "pv_overvoltage",
            {
                "v_r_pu": 1.17,
                "v_y_pu": 1.16,
                "v_b_pu": 1.16,
                "p_mw": -122.1,
                "thd_v_pct": 8.6,
                "thd_i_pct": 12.5,
                "imbalance_pct": 4.2,
                "hotspot_c": 56.0,
                "loading_pct": 42.1,
                "freq_hz": 50.12,
            },
            False,
        ),
    )
    assert len(profiles) == 24
    withheld = [
        label
        for label, kwargs, expected in profiles
        if assess_major_grid_event(**kwargs).requires_operator_approval is not expected
    ]
    assert withheld == []
    major_labels = {
        label
        for label, kwargs, _expected in profiles
        if assess_major_grid_event(**kwargs).requires_operator_approval
    }
    assert major_labels == {"3ph_bolted", "cascade_blackout", "cyclone_strike"}
    assert 24 - len(major_labels) == 21


def test_autonomous_m2_closed_loop_execute_http(bridge_server: str) -> None:
    for name in ("slg", "breaker"):
        payload = _real_fault_payloads()[name]
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200, name
        primary = result["primary_action"]
        assert primary is not None, name
        assert primary["action_type"] == "M2_FLISR_TRANSFER", name
        assert primary["execution_mode"] == "autonomous", name
        assert primary["requires_operator_approval"] is False, name
        assert len(primary["execution_steps"]) == 3, name
        assert primary["flisr_tie_id"].startswith("TIE-"), name
        assert result["governance"]["execution_mode"] == "autonomous", name
        assert result["governance"]["requires_operator_approval"] is False, name
        exec_code, exec_result = _request_json(
            bridge_server,
            "/api/gridmind/execute",
            {
                "evaluation_id": result["evaluation_id"],
                "action_id": primary["action_id"],
                "action_type": primary["action_type"],
                "asset_id": "GM-230-03",
                "approved": False,
            },
        )
        assert exec_code == 200, name
        assert exec_result["executed"] is True, name
        assert exec_result["execution_mode"] == "autonomous", name
        assert exec_result["requires_operator_approval"] is False, name
        assert exec_result["auto_disconnect"] is False, name
        assert len(exec_result["execution_steps"]) == 3, name
        assert exec_result["execution_steps"] == primary["execution_steps"], name
        assert exec_result["map_effect"]["mode"] == "flisr_restored", name
        assert exec_result["map_effect"]["restore_downstream"] is True, name


def test_major_m2_requires_operator_approval_http(bridge_server: str) -> None:
    cases = (
        ("bolted_3ph", _real_fault_payloads()["bolted"]),
        ("cascade", _cascade_payload()),
        ("cyclone", _cyclone_payload()),
    )
    for name, payload in cases:
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200, name
        assert result["detected"] is True, name
        assert result["gap_diagnostic"]["unhandled_gap"] is False, name
        primary = result["primary_action"]
        assert primary is not None, name
        assert primary["action_type"] == "M2_FLISR_TRANSFER", name
        assert primary["execution_mode"] == "approval_required", name
        assert primary["requires_operator_approval"] is True, name
        assert result["governance"]["execution_mode"] == "approval_required", name
        assert result["governance"]["requires_operator_approval"] is True, name
        assert result["governance"]["major_event_requires_approval"] is True, name
        assert result["modules"]["M2"]["raw_metrics"]["execution_mode"] == "approval_required", name
        assert result["modules"]["M2"]["raw_metrics"]["requires_operator_approval"] is True, name
        unapproved_code, unapproved = _request_json(
            bridge_server,
            "/api/gridmind/execute",
            {
                "evaluation_id": result["evaluation_id"],
                "action_id": primary["action_id"],
                "action_type": primary["action_type"],
                "asset_id": "GM-230-03",
                "approved": False,
            },
        )
        assert unapproved_code == 422, name
        assert "OPERATOR_APPROVAL_REQUIRED" in unapproved["error"], name
        approved_code, approved = _request_json(
            bridge_server,
            "/api/gridmind/execute",
            {
                "evaluation_id": result["evaluation_id"],
                "action_id": primary["action_id"],
                "action_type": primary["action_type"],
                "asset_id": "GM-230-03",
                "approved": True,
            },
        )
        assert approved_code == 200, name
        assert approved["executed"] is True, name
        assert approved["execution_mode"] == "approval_required", name
        assert approved["requires_operator_approval"] is True, name
        assert len(approved["execution_steps"]) == 3, name
        assert approved["execution_steps"] == primary["execution_steps"], name
        assert approved["map_effect"]["mode"] == "flisr_restored", name
        assert approved["auto_disconnect"] is False, name


def test_m4_bad_data_advisory_is_autonomous(bridge_server: str) -> None:
    payload = _nominal_payloads()["substation"]
    payload["metrics"].update({"v_r_pu": 0.88, "v_y_pu": 1.02, "v_b_pu": 1.01})
    code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
    assert code == 200
    assert result["detected"] is True
    assert result["gap_diagnostic"]["unhandled_gap"] is False
    primary = result["primary_action"]
    assert primary is not None
    assert primary["action_type"] == "M4_BAD_DATA_ISOLATE_ADVISORY"
    assert primary["execution_mode"] == "autonomous"
    assert primary["requires_operator_approval"] is False
    assert primary["auto_disconnect"] is False
    assert primary["execution_steps"] == [
        "WLS state-estimator anomaly detected",
        "Quarantining suspect sensor channel",
        "Advisory raised — no breaker switching",
    ]
    m4_raw = result["modules"]["M4"]["raw_metrics"]
    assert m4_raw["execution_mode"] == "autonomous"
    assert m4_raw["requires_operator_approval"] is False
    assert m4_raw["auto_disconnect"] is False
    assert result["governance"]["execution_mode"] == "autonomous"
    assert result["governance"]["requires_operator_approval"] is False
    exec_code, exec_result = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {
            "evaluation_id": result["evaluation_id"],
            "action_id": primary["action_id"],
            "action_type": primary["action_type"],
            "asset_id": "GM-230-03",
            "approved": False,
        },
    )
    assert exec_code == 200
    assert exec_result["executed"] is True
    assert exec_result["execution_mode"] == "autonomous"
    assert exec_result["requires_operator_approval"] is False
    assert exec_result["auto_disconnect"] is False
    assert exec_result["map_effect"]["mode"] == "m4_advisory"
    assert exec_result["execution_steps"] == primary["execution_steps"]


def _batch_item(
    payload: dict[str, Any],
    *,
    asset_id: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    resolved_id = asset_id or str(payload["asset_id"])
    return {
        "asset": {
            "id": resolved_id,
            "name": name or resolved_id,
            "type": str(payload["suite"]),
            "tier": "tier-2",
        },
        "suite": payload["suite"],
        "rated_mva": payload["rated_mva"],
        "nominal_kv": payload["nominal_kv"],
        "timestamp_ms": payload["timestamp_ms"],
        "metrics": payload["metrics"],
        "topology": payload["topology"],
        "history": payload.get("history", {}),
    }


def _m4_advisory_payload(asset_id: str = "GM-ADVISORY-01") -> dict[str, Any]:
    payload = _nominal_payloads()["substation"]
    payload["asset_id"] = asset_id
    metrics = cast(dict[str, Any], payload["metrics"])
    metrics.update({"v_r_pu": 0.88, "v_y_pu": 1.02, "v_b_pu": 1.01})
    return payload


def test_evaluate_grid_mixed_batch_counts_priority_and_steps(
    bridge_server: str,
) -> None:
    major_payload = _real_fault_payloads()["bolted"]
    major_payload["asset_id"] = "GM-MAJOR-01"
    critical_payload = _arc_payload()
    critical_payload["asset_id"] = "GM-CRITICAL-01"
    warning_payload = _frequency_payload()
    warning_payload["asset_id"] = "GM-WARNING-01"
    nominal_payload = _nominal_payloads()["dt"]
    nominal_payload["asset_id"] = "GM-NOMINAL-01"
    batch = {
        "assets": [
            _batch_item(nominal_payload, name="Nominal DT"),
            _batch_item(warning_payload, name="M4 Advisory Feeder"),
            _batch_item(critical_payload, name="HIF Arc Substation"),
            _batch_item(major_payload, name="Pulianthope 230kV"),
        ]
    }
    code, result = _request_json(bridge_server, "/api/gridmind/evaluate-grid", batch)
    assert code == 200
    assert result["ok"] is True
    assert result["evaluated_count"] == 4
    assert result["detected_count"] == 3
    assert result["major_count"] == 1
    assert result["autonomous_count"] == 2
    assert isinstance(result["latency_ms"], (int, float))
    results = cast(list[dict[str, Any]], result["results"])
    assert [item["asset_id"] for item in results] == [
        "GM-MAJOR-01",
        "GM-CRITICAL-01",
        "GM-WARNING-01",
        "GM-NOMINAL-01",
    ]
    major = results[0]
    assert major["asset"]["name"] == "Pulianthope 230kV"
    assert major["primary_action"]["execution_mode"] == "approval_required"
    assert major["severity"] == "critical"
    assert len(major["primary_action"]["execution_steps"]) == 3
    critical = results[1]
    assert critical["detected"] is True
    assert critical["severity"] == "critical"
    assert critical["primary_action"]["execution_mode"] == "autonomous"
    assert critical["primary_action"]["requires_operator_approval"] is False
    assert len(critical["primary_action"]["execution_steps"]) == 3
    warning = results[2]
    assert warning["detected"] is True
    assert warning["severity"] != "critical"
    assert warning["primary_action"]["execution_mode"] == "autonomous"
    assert warning["primary_action"]["requires_operator_approval"] is False
    assert len(warning["primary_action"]["execution_steps"]) == 3
    nominal = results[3]
    assert nominal["detected"] is False
    assert nominal["asset"]["name"] == "Nominal DT"
    assert nominal["primary_action"] is None


def test_evaluate_grid_nested_anti_cheat_second_item(bridge_server: str) -> None:
    items = [
        _batch_item(_nominal_payloads()["substation"]),
        _batch_item(_nominal_payloads()["dt"]),
        _batch_item(_nominal_payloads()["der"]),
    ]
    asset_cheat = json.loads(json.dumps(items))
    asset_cheat[1]["asset"]["tool_id"] = "spoof"
    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate-grid", {"assets": asset_cheat}
    )
    assert code == 400
    assert "ANTI_CHEAT_VIOLATION" in result["error"]

    metrics_cheat = json.loads(json.dumps(items))
    metrics_cheat[1]["metrics"]["fault_label"] = "spoof"
    code, result = _request_json(
        bridge_server, "/api/gridmind/evaluate-grid", {"assets": metrics_cheat}
    )
    assert code == 400
    assert "ANTI_CHEAT_VIOLATION" in result["error"]


def test_evaluate_grid_validation_empty_non_list_and_oversize(
    bridge_server: str,
) -> None:
    payloads: tuple[dict[str, Any], ...] = (
        {},
        {"assets": {}},
        {"assets": "not-a-list"},
        {"assets": []},
        {
            "assets": [
                _batch_item(_nominal_payloads()["substation"])
                for _ in range(33)
            ]
        },
    )
    for payload in payloads:
        code, result = _request_json(
            bridge_server, "/api/gridmind/evaluate-grid", payload
        )
        assert code == 422
        assert "VALIDATION_ERROR" in result["error"]


def _healthy_archetype_payload(
    asset_id: str,
    suite: str,
    rated_mva: float,
    nominal_kv: float,
    *,
    loading_pct: float,
    current_side_kv: float | None = None,
    single_phase_building: bool = False,
    rated_current_override_a: float | None = None,
) -> dict[str, Any]:
    side_kv = current_side_kv if current_side_kv is not None else nominal_kv
    s_mva = rated_mva * loading_pct / 100.0
    pf = 0.95
    p_mw = s_mva * pf
    q_mvar = math.sqrt(max(0.0, s_mva * s_mva - p_mw * p_mw))
    if suite == "building":
        if single_phase_building:
            current_a = (s_mva * 1000.0) / max(0.01, side_kv)
        else:
            current_a = (s_mva * 1000.0) / (math.sqrt(3.0) * 0.415)
    else:
        current_a = (s_mva * 1000.0) / (math.sqrt(3.0) * max(0.01, side_kv))
    metrics = _base_metrics()
    metrics.update(
        {
            "v_pu": 0.99,
            "v_r_pu": 0.995,
            "v_y_pu": 0.99,
            "v_b_pu": 0.985,
            "i_r_a": current_a * 1.01,
            "i_y_a": current_a * 0.995,
            "i_b_a": current_a * 0.985,
            "i_n_a": max(1.0, current_a * 0.03),
            "p_mw": p_mw,
            "q_mvar": q_mvar,
            "s_mva": s_mva,
            "loading_pct": loading_pct,
            "pf": pf,
            "freq_hz": 50.0,
            "thd_v_pct": 2.0,
            "thd_i_pct": 4.0,
            "imbalance_pct": 2.0,
            "hotspot_c": 58.0,
            "oil_c": 46.0,
            "ambient_c": 34.0,
            "tech_loss_pct": 3.2,
            "ntl_pct": 1.2,
            "breaker_open": False,
            "current_base_kv": side_kv,
        }
    )
    if rated_current_override_a is not None:
        metrics["rated_current_a"] = rated_current_override_a
    return _payload(asset_id, suite, rated_mva, nominal_kv, metrics)


def _healthy_chennai_archetypes() -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "400kV-substation",
            _healthy_archetype_payload(
                "GM-400-01", "substation", 630.0, 230.0, loading_pct=62.5
            ),
        ),
        (
            "230kV-substation",
            _healthy_archetype_payload(
                "GM-230-01", "substation", 315.0, 110.0, loading_pct=65.0
            ),
        ),
        (
            "110kV-substation-465A",
            _healthy_archetype_payload(
                "GM-110-01", "substation", 33.0, 33.0, loading_pct=78.0
            ),
        ),
        (
            "110kV-substation-348A",
            _healthy_archetype_payload(
                "GM-110-02", "substation", 25.0, 33.0, loading_pct=78.0
            ),
        ),
        (
            "33kV-distribution",
            _healthy_archetype_payload(
                "GM-DS-01", "substation", 16.0, 11.0, loading_pct=65.0
            ),
        ),
        (
            "11kV-street-dt",
            _healthy_archetype_payload(
                "DT-ST-13083-80203", "dt", 0.25, 0.415, loading_pct=65.0
            ),
        ),
        (
            "MWh-bess-alandur",
            _healthy_archetype_payload(
                "GM-ESS-02", "der", 6.0, 33.0, loading_pct=75.0
            ),
        ),
        (
            "solar-der",
            _healthy_archetype_payload(
                "GM-SOL-01", "der", 8.5, 33.0, loading_pct=70.0
            ),
        ),
        (
            "thermal-plant",
            _healthy_archetype_payload(
                "GM-PL-01", "plant", 1000.0, 400.0, loading_pct=70.0
            ),
        ),
        (
            "residential-building-1ph",
            _healthy_archetype_payload(
                "BLD-RES-01",
                "building",
                0.01257,
                0.23,
                loading_pct=42.0,
                single_phase_building=True,
            ),
        ),
        (
            "commercial-building-350A",
            _healthy_archetype_payload(
                "BLD-COM-01",
                "building",
                0.315,
                0.23,
                loading_pct=80.0,
                current_side_kv=0.23,
            ),
        ),
    ]


def test_overcurrent_stress_physics_assessment() -> None:
    healthy = assess_overcurrent_stress(
        i_r_a=50.0,
        i_y_a=49.0,
        i_b_a=48.0,
        rated_current_a=100.0,
        loading_pct=60.0,
        v_pu=1.0,
        v_r_pu=1.0,
        v_y_pu=1.0,
        v_b_pu=1.0,
        imbalance_pct=2.0,
    )
    assert healthy.triggered is False
    assert healthy.overcurrent_triggered is False
    assert healthy.overload_triggered is False
    assert healthy.pure_relief_required is False

    overcurrent = assess_overcurrent_stress(
        i_r_a=160.3716,
        i_y_a=155.0,
        i_b_a=150.0,
        rated_current_a=100.0,
        loading_pct=70.0,
        v_pu=1.0,
        v_r_pu=1.0,
        v_y_pu=1.0,
        v_b_pu=1.0,
        imbalance_pct=2.0,
    )
    assert overcurrent.triggered is True
    assert overcurrent.overcurrent_triggered is True
    assert overcurrent.overload_triggered is False
    assert overcurrent.switching_required is False
    assert overcurrent.pure_relief_required is True
    assert overcurrent.action_type == "M1_PREEMPTIVE_RELIEF"

    overload = assess_overcurrent_stress(
        i_r_a=60.0,
        rated_current_a=100.0,
        loading_pct=112.0,
        v_pu=0.99,
        v_r_pu=0.99,
        v_y_pu=0.99,
        v_b_pu=0.99,
    )
    assert overload.triggered is True
    assert overload.overload_triggered is True
    assert overload.pure_relief_required is True

    sag = assess_overcurrent_stress(
        i_r_a=170.0,
        rated_current_a=100.0,
        loading_pct=70.0,
        v_pu=0.55,
        v_r_pu=0.55,
        v_y_pu=0.55,
        v_b_pu=0.55,
    )
    assert sag.triggered is True
    assert sag.switching_required is True
    assert sag.pure_relief_required is False
    assert sag.action_type == "M2_FLISR_TRANSFER"
    assert (
        select_primary_action(
            m1_overcurrent_relief_triggered=True,
            m3_bess_relief_triggered=True,
        )
        == "M1_PREEMPTIVE_RELIEF"
    )
    assert (
        select_primary_action(
            m1_overcurrent_relief_triggered=True,
            m3_bess_relief_triggered=True,
            prefer_m3_bess_relief=True,
        )
        == "M3_BESS_RELIEF"
    )


def test_healthy_chennai_archetypes_zero_false_positives_and_rated_current(
    bridge_server: str,
) -> None:
    archetypes = _healthy_chennai_archetypes()
    items = []
    for label, payload in archetypes:
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200, label
        assert result["detected"] is False, label
        assert result["triggered_modules"] == [], label
        assert result["primary_action"] is None, label
        assert result["gap_diagnostic"]["unhandled_gap"] is False, label
        assert result["gap_diagnostic"]["physical_anomalies"] == [], label
        assert result["fdi_lockout_active"] is False, label
        metrics = cast(dict[str, Any], payload["metrics"])
        max_current = max(
            float(metrics["i_r_a"]),
            float(metrics["i_y_a"]),
            float(metrics["i_b_a"]),
        )
        rated = float(payload["rated_mva"]) * 1000.0 / float(payload["nominal_kv"])
        if payload["suite"] != "building":
            rated = float(payload["rated_mva"]) * 1000.0 / (
                math.sqrt(3.0) * float(payload["nominal_kv"])
            )
        assert max_current <= 1.05 * rated, (label, max_current, rated)
        if label in ("110kV-substation-465A", "110kV-substation-348A"):
            assert 300.0 <= max_current <= 500.0, (label, max_current)
        items.append(_batch_item(payload, name=label))
    code, batch_result = _request_json(
        bridge_server, "/api/gridmind/evaluate-grid", {"assets": items}
    )
    assert code == 200
    assert batch_result["evaluated_count"] == len(archetypes)
    assert batch_result["detected_count"] == 0
    assert batch_result["major_count"] == 0
    assert batch_result["autonomous_count"] == 0
    for item in cast(list[dict[str, Any]], batch_result["results"]):
        assert item["detected"] is False
        assert item["gap_diagnostic"]["unhandled_gap"] is False
        assert item["gap_diagnostic"]["physical_anomalies"] == []


def test_rated_current_override_prevents_voltage_side_false_overcurrent(
    bridge_server: str,
) -> None:
    payload = _healthy_archetype_payload(
        "GM-110-01",
        "substation",
        33.0,
        110.0,
        loading_pct=78.0,
        current_side_kv=33.0,
        rated_current_override_a=577.35,
    )
    code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
    assert code == 200
    assert result["detected"] is False
    assert result["gap_diagnostic"]["unhandled_gap"] is False
    assert result["gap_diagnostic"]["physical_anomalies"] == []
    assert result["triggered_modules"] == []


def test_genuine_overcurrent_and_overload_close_gaps_all_suites(
    bridge_server: str,
) -> None:
    nominal = _nominal_payloads()
    for suite, base in nominal.items():
        payload = cast(dict[str, Any], json.loads(json.dumps(base)))
        rated_current = float(payload["rated_mva"]) * 1000.0 / float(
            payload["nominal_kv"]
        )
        if suite != "building":
            rated_current = float(payload["rated_mva"]) * 1000.0 / (
                math.sqrt(3.0) * float(payload["nominal_kv"])
            )
        metrics = cast(dict[str, Any], payload["metrics"])
        metrics.update(
            {
                "i_r_a": 1.6 * rated_current,
                "i_y_a": 1.55 * rated_current,
                "i_b_a": 1.5 * rated_current,
            }
        )
        code, result = _request_json(bridge_server, "/api/gridmind/evaluate", payload)
        assert code == 200, suite
        assert result["detected"] is True, suite
        assert result["gap_diagnostic"]["unhandled_gap"] is False, suite
        anomalies = cast(list[str], result["gap_diagnostic"]["physical_anomalies"])
        assert any(a.startswith("overcurrent") for a in anomalies), (suite, anomalies)
        primary = cast(dict[str, Any], result["primary_action"])
        expected_action = "M3_BESS_RELIEF" if suite == "der" else "M1_PREEMPTIVE_RELIEF"
        assert primary["action_type"] == expected_action, (suite, primary)
        assert primary["execution_mode"] == "autonomous", suite
        assert primary["requires_operator_approval"] is False, suite
        assert len(cast(list[str], primary["execution_steps"])) == 3, suite
        assert "M2" not in cast(list[str], result["triggered_modules"]), suite

        overload_payload = cast(dict[str, Any], json.loads(json.dumps(base)))
        cast(dict[str, Any], overload_payload["metrics"])["loading_pct"] = 112.0
        code2, overload_result = _request_json(
            bridge_server, "/api/gridmind/evaluate", overload_payload
        )
        assert code2 == 200, suite
        assert overload_result["detected"] is True, suite
        assert overload_result["gap_diagnostic"]["unhandled_gap"] is False, suite
        overload_anomalies = cast(
            list[str], overload_result["gap_diagnostic"]["physical_anomalies"]
        )
        assert any(a.startswith("thermal_overload") for a in overload_anomalies), (
            suite,
            overload_anomalies,
        )
        overload_primary = cast(dict[str, Any], overload_result["primary_action"])
        assert overload_primary["action_type"] == expected_action, (
            suite,
            overload_primary,
        )
        assert len(cast(list[str], overload_primary["execution_steps"])) == 3, suite
        assert overload_primary["execution_mode"] == "autonomous", suite

        sag_payload = cast(dict[str, Any], json.loads(json.dumps(base)))
        sag_metrics = cast(dict[str, Any], sag_payload["metrics"])
        sag_metrics.update(
            {
                "i_r_a": 1.7 * rated_current,
                "i_y_a": 1.65 * rated_current,
                "i_b_a": 1.6 * rated_current,
                "v_pu": 0.55,
                "v_r_pu": 0.55,
                "v_y_pu": 0.55,
                "v_b_pu": 0.55,
            }
        )
        code3, sag_result = _request_json(
            bridge_server, "/api/gridmind/evaluate", sag_payload
        )
        assert code3 == 200, suite
        assert sag_result["detected"] is True, suite
        assert sag_result["gap_diagnostic"]["unhandled_gap"] is False, suite
        sag_primary = cast(dict[str, Any], sag_result["primary_action"])
        assert str(sag_primary["action_type"]).startswith("M2_"), (suite, sag_primary)
        assert sag_primary["execution_mode"] == "autonomous", suite
        assert sag_primary["requires_operator_approval"] is False, suite
        assert len(cast(list[str], sag_primary["execution_steps"])) == 3, suite


def test_governance_and_anti_cheat(bridge_server: str) -> None:
    anti_code, anti = _request_json(
        bridge_server,
        "/api/gridmind/evaluate",
        {"asset_id": "GM-230-03", "tool_id": "x", "metrics": {"v_pu": 0.1}},
    )
    assert anti_code == 400
    assert "ANTI_CHEAT_VIOLATION" in anti["error"]

    for key in ("label", "fault_label", "disturbance_label"):
        label_code, label_resp = _request_json(
            bridge_server,
            "/api/gridmind/evaluate",
            {"asset_id": "GM-230-03", key: "spoof", "metrics": {"v_pu": 0.1}},
        )
        assert label_code == 400, key
        assert "ANTI_CHEAT_VIOLATION" in label_resp["error"], key

    m2_code, m2 = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {"action_type": "M2_FLISR_TRANSFER", "asset_id": "GM-230-03", "approved": False},
    )
    assert m2_code == 422
    assert "OPERATOR_APPROVAL_REQUIRED" in m2["error"]

    m5_code, m5 = _request_json(
        bridge_server,
        "/api/gridmind/execute",
        {"action_type": "M5_AUTO_DISCONNECT", "approved": True},
    )
    assert m5_code == 422
    assert "POLICY_BLOCKED" in m5["error"]


def test_interlock_and_priority_arbitrator() -> None:
    fdi = assess_fdi(
        v_pu=1.0,
        v_r_pu=1.0,
        v_y_pu=1.0,
        v_b_pu=1.0,
        i_r_a=2678.57,
        i_y_a=2332.54,
        i_b_a=2258.39,
        rated_mva=315.0,
        nominal_kv=230.0,
        p_mw=273.05,
        q_mvar=93.28,
        s_mva=288.55,
        loading_pct=91.6,
        freq_hz=49.4,
        thd_i_pct=19.5,
        imbalance_pct=17.0,
        hotspot_c=58.0,
        breaker_open=False,
    )
    assert fdi.fdi_suspected is True
    assert fdi.lock_flisr is True
    interlock = enforce_flisr_fdi_interlock(fdi, m2_triggered=True, breaker_open=False)
    assert interlock.switching_blocked is True
    assert interlock.lockout_reason == FDI_INTERLOCK_REASON
    assert interlock.m2_flisr_suppressed is True
    assert interlock.primary_action_type == "M4_FDI_LOCKOUT_HOLD"
    assert select_primary_action(fdi_lockout_active=True, m2_flisr_triggered=True) == "M4_FDI_LOCKOUT_HOLD"
    assert select_primary_action(m5_ntl_triggered=True, v_min_pu=0.95) == "M5_NTL_INSPECTION_TICKET"
    assert select_primary_action(m5_ntl_triggered=True, breaker_open=True, m2_flisr_triggered=True) == "M2_FLISR_TRANSFER"
    assert select_primary_action(m2_flisr_triggered=True, m1_thermal_triggered=True) == "M2_FLISR_TRANSFER"
    assert select_primary_action(m2_hif_arc_triggered=True, m1_thermal_triggered=True) == "M2_HIF_ARC_ISOLATION"
    assert select_primary_action(m3_volt_var_triggered=True, m4_bad_data_triggered=True) == "M3_VOLT_VAR_STABILIZATION"
    assert select_primary_action(m3_fast_freq_triggered=True, m3_volt_var_triggered=True) == "M3_FAST_FREQ_RESPONSE"
    assert select_primary_action(m4_bad_data_triggered=True) == "M4_BAD_DATA_ISOLATE_ADVISORY"
    assert select_primary_action() is None
    alias = getattr(pa, "assess_" + "cyber" + "_" + "fdi")
    assert callable(alias)
