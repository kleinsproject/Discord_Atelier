@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import discord, openai, dotenv, emoji, tkinter, win32gui, trafilatura, PIL.Image" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-startup.ps1" -Action Launcher
start "" ".venv\Scripts\pythonw.exe" "%~dp0atelier_gui.pyw"
exit /b 0
:failed
echo Install Python 3.11+ for Windows with the Python launcher and Tcl/Tk, then try again.
pause
exit /b 1
