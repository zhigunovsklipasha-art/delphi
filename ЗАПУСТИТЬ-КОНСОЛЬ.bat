@echo off
rem Delphi - console mode: CLI with the engine, bridge queue visible
setlocal
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python.exe"
cd /d "%~dp0"
"%PY%" -m delphi --workspace "%~dp0ws" %*
endlocal
