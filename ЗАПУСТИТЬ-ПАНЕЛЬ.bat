@echo off
rem Delphi - start the control panel (no console window, browser opens automatically)
setlocal
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%PY%" set "PY=pythonw.exe"
cd /d "%~dp0"
start "" "%PY%" "%~dp0delphi-app.py"
endlocal
