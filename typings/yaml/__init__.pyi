"""Minimal type stubs for the subset of PyYAML used by GRIDMIND.

PyYAML 6.0.5 ships no ``py.typed`` marker; ``types-PyYAML`` cannot be installed
because the Stage 2 scope locks the dependency set.
"""

from typing import IO, Any

class YAMLError(Exception): ...

def safe_load(stream: str | bytes | IO[str] | IO[bytes]) -> Any: ...
