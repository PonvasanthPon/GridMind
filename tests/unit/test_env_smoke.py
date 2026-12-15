"""Environment smoke tests.

These verify the toolchain and the official IEEE feeder assets only - they
contain no GRIDMIND application logic.
"""

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VERIFY_ENV = ROOT / "scripts" / "verify_env.py"

CORE_MODULES: tuple[str, ...] = (
    "opendssdirect",
    "dss",
    "networkx",
    "scipy",
    "numpy",
    "pandas",
    "sklearn",
    "lightgbm",
    "onnx",
    "onnxruntime",
    "skl2onnx",
    "pydantic",
    "fastapi",
    "uvicorn",
    "paho.mqtt.client",
    "yaml",
    "streamlit",
    "plotly",
    "httpx",
)

OFFICIAL_FEEDER_FILES: tuple[str, ...] = (
    "data/feeders/ieee13/IEEE13Nodeckt.dss",
    "data/feeders/ieee13/IEEELineCodes.DSS",
    "data/feeders/ieee13/IEEE13Node_BusXY.csv",
    "data/feeders/ieee123/IEEE123Master.dss",
    "data/feeders/ieee123/IEEE123Loads.DSS",
    "data/feeders/ieee123/IEEE123Regulators.DSS",
    "data/feeders/ieee123/IEEELineCodes.DSS",
    "data/feeders/ieee123/BusCoords.dat",
    "data/feeders/IEEELineCodes.DSS",
)


def _load_verify_env():
    spec = importlib.util.spec_from_file_location("gridmind_verify_env", VERIFY_ENV)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_python_version_in_supported_range() -> None:
    assert (3, 11) <= sys.version_info[:2] < (3, 13)


def test_running_inside_project_virtualenv() -> None:
    assert sys.prefix != sys.base_prefix


@pytest.mark.parametrize("module_name", CORE_MODULES)
def test_core_dependency_importable(module_name: str) -> None:
    assert importlib.import_module(module_name) is not None


@pytest.mark.parametrize("relative_path", OFFICIAL_FEEDER_FILES)
def test_official_feeder_asset_present(relative_path: str) -> None:
    assert (ROOT / relative_path).is_file(), f"missing {relative_path}"


def test_pandapower_not_installed() -> None:
    assert importlib.util.find_spec("pandapower") is None


def test_verify_env_reports_ready() -> None:
    module = _load_verify_env()
    assert module.main() == 0
