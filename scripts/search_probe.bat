@echo off
REM Check which knowledge chunks RAG returns for a question. Double-click and type questions (empty line to quit).
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 -W ignore scripts\search_probe.py %*
) else (
    python -X utf8 -W ignore scripts\search_probe.py %*
)
set RC=%ERRORLEVEL%
echo.
if not defined REINDEX_NOPAUSE pause
exit /b %RC%
