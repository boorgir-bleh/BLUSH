@echo off
rem Double-click to run Blush's website on this computer, then open http://127.0.0.1:8000
cd /d "%~dp0"
start "" http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn web.server:app --port 8000
pause
