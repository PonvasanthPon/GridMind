@echo off
rem GRIDMIND Desktop launcher (Windows) - native Qt 6 workstation.
setlocal
set "ROOT_DIR=%~dp0.."
cd /d "%ROOT_DIR%"

if not exist ".venv\Scripts\python.exe" (
  echo GRIDMIND Desktop requires the project virtual environment at .venv\Scripts\python.exe.
  echo Create it with: py -3.12 -m venv .venv ^&^& .venv\Scripts\pip install -e .[dev]
  exit /b 1
)

set "PYTHONPATH=%ROOT_DIR%\src;%PYTHONPATH%"
echo Launching GRIDMIND Desktop v4.0.0 - native Qt 6 (PySide6 + PyQtGraph) workstation...
".venv\Scripts\python.exe" -m gridmind.desktop %*
endlocal
