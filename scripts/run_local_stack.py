"""Native no-Docker local launcher for the GRIDMIND Edge API + Streamlit console.

Usage:
    .venv/bin/python scripts/run_local_stack.py
    .venv/bin/python scripts/run_local_stack.py --dry-run

Launches the FastAPI gateway with ``sys.executable`` and waits for
``http://127.0.0.1:8000/health`` before starting Streamlit pointed at the live
API.  ``--dry-run`` prints the resolved commands and URLs without spawning any
processes.
"""

from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _build_commands(
    *, host: str, api_port: int, dashboard_port: int
) -> tuple[list[str], list[str]]:
    api_command = [
        sys.executable,
        "-m",
        "uvicorn",
        "gridmind.edge_runtime.api:create_app",
        "--factory",
        "--host",
        host,
        "--port",
        str(api_port),
    ]
    dashboard_command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        "src/gridmind/dashboard/app.py",
        "--server.address",
        host,
        "--server.port",
        str(dashboard_port),
        "--server.headless",
        "true",
    ]
    return api_command, dashboard_command


def _wait_for_health(url: str, *, timeout_s: float, process: subprocess.Popen[bytes]) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2.0) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.5)
    return False


def _terminate_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--dashboard-port", type=int, default=8501)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print resolved commands and URLs without launching processes",
    )
    parser.add_argument("--health-timeout", type=float, default=30.0)
    args = parser.parse_args(argv)

    host = str(args.host)
    api_port = int(args.api_port)
    dashboard_port = int(args.dashboard_port)
    api_command, dashboard_command = _build_commands(
        host=host, api_port=api_port, dashboard_port=dashboard_port
    )
    api_base_url = f"http://{host}:{api_port}"
    health_url = f"{api_base_url}/health"
    dashboard_url = f"http://{host}:{dashboard_port}"

    if args.dry_run:
        print("GRIDMIND local stack (dry run)")
        print(f"API command: {shlex.join(api_command)}")
        print(f"API docs: {api_base_url}/docs")
        print(f"Dashboard command: {shlex.join(dashboard_command)}")
        print(f"Dashboard URL: {dashboard_url}")
        print(f"Dashboard GRIDMIND_API_URL: {api_base_url}")
        return 0

    env = os.environ.copy()
    src_path = str(PROJECT_ROOT / "src")
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{src_path}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else src_path
    )
    dashboard_env = dict(env)
    dashboard_env["GRIDMIND_API_URL"] = api_base_url

    api_process: subprocess.Popen[bytes] | None = None
    dashboard_process: subprocess.Popen[bytes] | None = None
    stop_requested = False

    def _handle_signal(_signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        print(f"Starting GRIDMIND Edge API: {shlex.join(api_command)}", flush=True)
        api_process = subprocess.Popen(api_command, cwd=PROJECT_ROOT, env=env)
        healthy = _wait_for_health(
            health_url, timeout_s=float(args.health_timeout), process=api_process
        )
        if not healthy:
            print(
                f"Edge API did not become healthy at {health_url}; aborting launcher.",
                file=sys.stderr,
            )
            return 1
        print(f"Edge API healthy: {api_base_url}/docs", flush=True)
        print(
            f"Starting GRIDMIND dashboard: {shlex.join(dashboard_command)}",
            flush=True,
        )
        dashboard_process = subprocess.Popen(
            dashboard_command, cwd=PROJECT_ROOT, env=dashboard_env
        )
        print(f"Dashboard ready: {dashboard_url}", flush=True)
        while not stop_requested:
            if api_process.poll() is not None:
                print("Edge API exited; shutting down dashboard.", file=sys.stderr)
                return int(api_process.returncode or 0)
            if dashboard_process.poll() is not None:
                print("Dashboard exited; shutting down Edge API.", file=sys.stderr)
                return int(dashboard_process.returncode or 0)
            time.sleep(0.5)
        return 0
    finally:
        _terminate_process(dashboard_process)
        _terminate_process(api_process)


if __name__ == "__main__":
    raise SystemExit(main())
