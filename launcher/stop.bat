@echo off
setlocal enabledelayedexpansion
REM GRIDMIND cross-platform stop script (Windows CMD / PowerShell).

cd /d "%~dp0\.."

where docker >nul 2>&1
if !errorlevel! equ 0 (
  docker compose version >nul 2>&1
  if !errorlevel! equ 0 (
    for /f %%i in ('docker compose ps -q 2^>nul') do (
      echo Stopping GRIDMIND Docker Compose stack...
      docker compose down
      goto local_cleanup
    )
  )
)

:local_cleanup
if exist "%CD%\data\runtime\gridmind_stack.pid" del /q "%CD%\data\runtime\gridmind_stack.pid" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'gridmind.edge_runtime.api:create_app|src/gridmind/dashboard/app.py|scripts/run_local_stack.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
echo GRIDMIND stack stopped.
exit /b 0
