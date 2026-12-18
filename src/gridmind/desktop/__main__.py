"""Allow ``python -m gridmind.desktop`` to launch the native Qt 6 workstation."""

from __future__ import annotations

from gridmind.desktop.app import main

if __name__ == "__main__":
    raise SystemExit(main())
