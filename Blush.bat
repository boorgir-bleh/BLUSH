@echo off
rem Double-click to start Blush. Uses the project's own Python in .venv.
rem The black window shows messages (like "Gemini is busy, retrying"); closing it closes Blush.
cd /d "%~dp0"
".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
