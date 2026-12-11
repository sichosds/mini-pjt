@echo off
REM Refresh the RAG knowledge index from the wiki .md files. Double-click to run. No server restart needed.
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 -W ignore scripts\reindex.py %*
) else (
    python -X utf8 -W ignore scripts\reindex.py %*
)
set RC=%ERRORLEVEL%
echo.
REM Set REINDEX_NOPAUSE=1 (e.g. Task Scheduler) to skip pause; the exit code is passed through.
if not defined REINDEX_NOPAUSE pause
exit /b %RC%
