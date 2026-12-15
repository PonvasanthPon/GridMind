"""Minimal type stubs for the subset of ``skl2onnx`` used by GRIDMIND.

``skl2onnx`` 1.21.0 ships no ``py.typed`` marker; the conversion entry point and
the tensor type constructors used by the GRIDMIND plugin exporter are declared
here.
"""

from typing import Any

from onnx import ModelProto

def convert_sklearn(
    model: Any,
    name: str | None = ...,
    initial_types: list[tuple[str, Any]] | None = ...,
    options: dict[int, dict[str, Any]] | None = ...,
    target_opset: dict[str, int] | int | None = ...,
) -> ModelProto: ...
