@echo off
REM Count which knowledge rule IDs the review agent cited (rule usage report, admin only). Double-click for all archived reviews.
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 -W ignore scripts\rule_usage.py %*
) else (
    python -X utf8 -W ignore scripts\rule_usage.py %*
)
set RC=%ERRORLEVEL%
echo.
if not defined REINDEX_NOPAUSE pause
exit /b %RC%
