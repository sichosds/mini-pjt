@echo off
REM Build the access log report (HTML) for admins and open it. Double-click for the last 7 days.
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 -W ignore scripts\access_report.py --open %*
) else (
    python -X utf8 -W ignore scripts\access_report.py --open %*
)
set RC=%ERRORLEVEL%
echo.
if not defined REINDEX_NOPAUSE pause
exit /b %RC%
