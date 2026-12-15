#!/usr/bin/env python3
"""Deterministic environment verification for the GRIDMIND project.

Run with the project virtualenv:

    .venv/bin/python scripts/verify_env.py

Exit code 0 means every mandatory check passed. The MQTT broker check is
non-fatal by design: when no broker is listening on 127.0.0.1:1883 it reports
SKIPPED_NO_DOCKER instead of failing the software environment.

This script performs environment verification only - it contains no GRIDMIND
application logic.
"""

import importlib
import importlib.metadata
import importlib.util
import os
import shutil
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FEEDERS: dict[str, Path] = {
    "IEEE 13-Node": ROOT / "data" / "feeders" / "ieee13" / "IEEE13Nodeckt.dss",
    "IEEE 123-Node": ROOT / "data" / "feeders" / "ieee123" / "IEEE123Master.dss",
}

# (distribution name, importable module)
CORE_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    ("opendssdirect.py", "opendssdirect"),
    ("dss-python", "dss"),
    ("networkx", "networkx"),
    ("scipy", "scipy"),
    ("numpy", "numpy"),
    ("pandas", "pandas"),
    ("scikit-learn", "sklearn"),
    ("lightgbm", "lightgbm"),
    ("onnx", "onnx"),
    ("onnxruntime", "onnxruntime"),
    ("skl2onnx", "skl2onnx"),
    ("pydantic", "pydantic"),
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("paho-mqtt", "paho.mqtt.client"),
    ("pyyaml", "yaml"),
    ("streamlit", "streamlit"),
    ("plotly", "plotly"),
    ("httpx", "httpx"),
    ("pytest", "pytest"),
    ("pytest-asyncio", "pytest_asyncio"),
)

TOOL_DISTRIBUTIONS: tuple[str, ...] = ("ruff", "mypy")

FORBIDDEN_PACKAGES: tuple[str, ...] = ("pandapower",)

MQTT_HOST = "127.0.0.1"
MQTT_PORT = 1883


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str  # PASS | FAIL | SKIP
    detail: str


_RESULTS: list[CheckResult] = []


def _record(name: str, status: str, detail: str) -> None:
    _RESULTS.append(CheckResult(name=name, status=status, detail=detail))
    print(f"[{status:<4}] {name}: {detail}")


def _pass(name: str, detail: str) -> None:
    _record(name, "PASS", detail)


def _fail(name: str, detail: str) -> None:
    _record(name, "FAIL", detail)


def _skip(name: str, detail: str) -> None:
    _record(name, "SKIP", detail)


def _info(detail: str) -> None:
    print(f"[INFO] {detail}")


def _section(title: str) -> None:
    print(f"\n=== {title} ===")


def _dist_version(distribution: str) -> str:
    """Return the installed version of a distribution, or 'unknown'."""
    candidates = (distribution, distribution.replace(".", "-"), distribution.replace("-", "."))
    for candidate in candidates:
        try:
            return importlib.metadata.version(candidate)
        except importlib.metadata.PackageNotFoundError:
            continue
    return "unknown"


def check_python() -> None:
    _section("Python interpreter")
    version = sys.version_info
    version_str = f"{version.major}.{version.minor}.{version.micro}"
    in_range = (3, 11) <= (version.major, version.minor) < (3, 13)
    in_venv = sys.prefix != sys.base_prefix

    _info(f"python {version_str} -> {sys.executable}")
    _info(f"venv prefix: {sys.prefix} (isolated={in_venv})")

    if in_range:
        _pass("python/version", f"{version_str} satisfies >=3.11,<3.13")
    else:
        _fail("python/version", f"{version_str} outside supported range >=3.11,<3.13")

    if in_venv:
        _pass("python/venv", f"isolated virtualenv at {sys.prefix}")
    else:
        _fail("python/venv", "interpreter is not the project .venv")


def check_imports() -> None:
    _section("Core dependency imports")
    for distribution, module_name in CORE_DEPENDENCIES:
        try:
            importlib.import_module(module_name)
        except Exception as exc:
            _fail(f"import/{distribution}", f"{module_name} raised {exc!r}")
            continue
        _pass(f"import/{distribution}", f"{module_name} {_dist_version(distribution)}")


def check_tools() -> None:
    _section("Dev tooling")
    for distribution in TOOL_DISTRIBUTIONS:
        version = _dist_version(distribution)
        if version == "unknown":
            _fail(f"tool/{distribution}", "not installed in the project venv")
        else:
            _pass(f"tool/{distribution}", version)


def check_architecture_constraints() -> None:
    _section("Architectural constraints")
    for package in FORBIDDEN_PACKAGES:
        if importlib.util.find_spec(package) is None:
            _pass(f"forbidden/{package}", "not installed (OpenDSS stays the sole solver)")
        else:
            _fail(f"forbidden/{package}", "installed - violates the locked software-only stack")


def check_opendss() -> None:
    _section("OpenDSS live solve (opendssdirect.py)")
    try:
        import opendssdirect as dss
    except Exception as exc:
        _fail("opendss/import", f"opendssdirect raised {exc!r}")
        return

    # OpenDSS switches the process working directory to the compiled file's folder,
    # so the original directory is restored afterwards to keep later checks stable.
    original_cwd = Path.cwd()
    try:
        for label, feeder_path in FEEDERS.items():
            if not feeder_path.is_file():
                _fail(f"opendss/{label}", f"missing feeder file: {feeder_path}")
                continue

            try:
                dss.Text.Command("Clear")
                dss.Text.Command(f'Compile "{feeder_path.as_posix()}"')
                dss.Solution.Solve()
                converged = bool(dss.Solution.Converged())
                circuit = dss.Circuit
                num_buses = int(circuit.NumBuses())
                num_nodes = int(circuit.NumNodes())
                total_power = circuit.TotalPower()
                p_kw = float(total_power[0])
                q_kvar = float(total_power[1])
            except Exception as exc:
                _fail(f"opendss/{label}", f"solve raised {exc!r}")
                continue

            if not converged:
                _fail(f"opendss/{label}", "Solve() completed but Converged() is False")
                continue
            if num_buses <= 0:
                _fail(f"opendss/{label}", f"circuit reported {num_buses} buses")
                continue

            # Circuit.TotalPower() follows the DSS sign convention: a negative value
            # means net power injected into the circuit by its sources.
            _pass(
                f"opendss/{label}",
                f"converged=True buses={num_buses} nodes={num_nodes} "
                f"total_P={p_kw:.2f} kW total_Q={q_kvar:.2f} kvar",
            )
    finally:
        os.chdir(original_cwd)


def check_onnx() -> None:
    _section("ONNX Runtime live inference (skl2onnx -> onnxruntime)")
    try:
        import numpy as np
        import onnxruntime as ort
        from skl2onnx import to_onnx
        from sklearn.linear_model import LinearRegression
    except Exception as exc:
        _fail("onnx/import", f"raised {exc!r}")
        return

    try:
        features = np.arange(0, 8, dtype=np.float32).reshape(-1, 1)
        targets = (3.0 * features[:, 0] + 1.0).astype(np.float32)
        model = LinearRegression().fit(features, targets)

        onnx_model = to_onnx(model, features[:1])
        session = ort.InferenceSession(
            onnx_model.SerializeToString(),
            providers=["CPUExecutionProvider"],
        )
        input_name = session.get_inputs()[0].name

        started = time.perf_counter()
        outputs = session.run(None, {input_name: features})
        latency_ms = (time.perf_counter() - started) * 1000.0

        predictions = np.asarray(outputs[0], dtype=np.float32).ravel()
        max_error = float(np.max(np.abs(predictions - targets)))
    except Exception as exc:
        _fail("onnx/inference", f"raised {exc!r}")
        return

    providers = ort.get_available_providers()
    _info(f"onnxruntime execution providers: {', '.join(providers)}")

    if max_error > 1e-3:
        _fail("onnx/inference", f"max |pred - truth| = {max_error:.6f} exceeds tolerance")
        return

    _pass(
        "onnx/inference",
        f"1 inference pass OK, max_error={max_error:.2e}, latency={latency_ms:.3f} ms",
    )


def check_highs() -> None:
    _section("HiGHS MILP live solve (scipy.optimize.milp)")
    try:
        import numpy as np
        from scipy.optimize import Bounds, LinearConstraint, milp
    except Exception as exc:
        _fail("highs/import", f"raised {exc!r}")
        return

    # Maximise 3x + 2y subject to 2x + y <= 10, x + 2y <= 8, x, y >= 0 integer.
    # Unique optimum: x = 4, y = 2, objective = 16.
    costs = np.array([-3.0, -2.0])
    integrality = np.ones(2, dtype=int)
    matrix = np.array([[2.0, 1.0], [1.0, 2.0]])
    constraints = LinearConstraint(matrix, -np.inf, np.array([10.0, 8.0]))
    bounds = Bounds(lb=np.zeros(2), ub=np.full(2, 10.0))

    try:
        result = milp(c=costs, integrality=integrality, bounds=bounds, constraints=constraints)
    except Exception as exc:
        _fail("highs/milp", f"raised {exc!r}")
        return

    if not result.success or result.x is None:
        _fail("highs/milp", f"res.success={result.success} ({result.message})")
        return

    objective = float(-result.fun)
    solution = [float(value) for value in result.x]
    if abs(objective - 16.0) > 1e-6:
        _fail("highs/milp", f"unexpected optimum {objective:.6f} (expected 16.0)")
        return

    _pass(
        "highs/milp",
        f"res.success=True x={solution} objective={objective:.4f} (HiGHS via scipy)",
    )


def check_mqtt() -> None:
    _section(f"MQTT broker reachability ({MQTT_HOST}:{MQTT_PORT})")
    try:
        with socket.create_connection((MQTT_HOST, MQTT_PORT), timeout=2.0):
            _pass("mqtt/tcp", f"READY - broker accepting connections on {MQTT_HOST}:{MQTT_PORT}")
        return
    except OSError as exc:
        _info(f"socket error: {exc}")

    if shutil.which("docker") is None:
        hint = "docker CLI not installed; start a local broker to enable this check"
    else:
        hint = "docker available; run `docker compose up -d mosquitto`"
    _skip("mqtt/tcp", f"SKIPPED_NO_DOCKER - no listener on {MQTT_HOST}:{MQTT_PORT} ({hint})")


def main() -> int:
    print(f"GRIDMIND environment verification - project root: {ROOT}")
    print(f"gridmind package source: {ROOT / 'src' / 'gridmind'}")

    check_python()
    check_imports()
    check_tools()
    check_architecture_constraints()
    check_opendss()
    check_onnx()
    check_highs()
    check_mqtt()

    passed = [item for item in _RESULTS if item.status == "PASS"]
    failed = [item for item in _RESULTS if item.status == "FAIL"]
    skipped = [item for item in _RESULTS if item.status == "SKIP"]

    _section("Summary")
    print(
        f"checks={len(_RESULTS)} passed={len(passed)} "
        f"failed={len(failed)} skipped={len(skipped)}"
    )
    mqtt_status = next((item.detail for item in _RESULTS if item.name == "mqtt/tcp"), "UNKNOWN")
    print(f"MQTT broker: {mqtt_status.split(' - ')[0]}")

    if failed:
        for item in failed:
            print(f"  FAILED {item.name}: {item.detail}")
        print("RESULT: ENVIRONMENT NOT READY")
        return 1

    print("RESULT: ENVIRONMENT READY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
