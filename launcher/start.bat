@echo off
setlocal enabledelayedexpansion
REM GRIDMIND cross-platform launcher (Windows CMD / PowerShell).
REM Prefers Docker Compose when available; falls back to the native .venv stack.

cd /d "%~dp0\.."
set "ROOT_DIR=%CD%"
set "FORCE_LOCAL=0"
set "EXTRA_ARGS="

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="--local" (
  set "FORCE_LOCAL=1"
) else (
  if "%EXTRA_ARGS%"=="" (
    set "EXTRA_ARGS=%~1"
  ) else (
    set "EXTRA_ARGS=%EXTRA_ARGS% %~1"
  )
)
shift
goto parse_args

:args_done
if "%FORCE_LOCAL%"=="0" (
  where docker >nul 2>&1
  if !errorlevel! equ 0 (
    docker compose version >nul 2>&1
    if !errorlevel! equ 0 (
      echo Starting GRIDMIND container stack with Docker Compose ^(mosquitto + edge-api + dashboard^)...
      docker compose up -d --build
      echo GRIDMIND Dashboard: http://localhost:8501
      echo GRIDMIND API docs:  http://localhost:8000/docs
      start "" http://localhost:8501
      exit /b 0
    )
  )
)

if not exist "%ROOT_DIR%\.venv\Scripts\python.exe" (
  echo GRIDMIND native launcher requires .venv\Scripts\python.exe.
  echo Create it with: py -3.12 -m venv .venv ^&^& .venv\Scripts\pip install -e ".[dev]"
  exit /b 1
)

if not exist "%ROOT_DIR%\data\runtime" mkdir "%ROOT_DIR%\data\runtime"
set "PYTHONPATH=%ROOT_DIR%\src;%PYTHONPATH%"
echo Starting GRIDMIND native local stack ^(FastAPI gateway + Streamlit console^)...
echo GRIDMIND Dashboard: http://localhost:8501
echo GRIDMIND API docs:  http://localhost:8000/docs
start "" "%ROOT_DIR%\.venv\Scripts\python.exe" "%ROOT_DIR%\scripts\run_local_stack.py" %EXTRA_ARGS%
timeout /t 2 /nobreak >nul
start "" http://localhost:8501
echo Stop with: launcher\stop.bat
exit /b 0
