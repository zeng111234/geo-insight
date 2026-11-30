@echo off
rem Scheduled backup entry point for Windows Task Scheduler.
rem
rem Difference from backup-team.bat: NO pause at the end.
rem A pause in a scheduled task leaves a stuck cmd window every run.
rem
rem Register (run as Administrator):
rem   schtasks /create /tn "GEO Insight Daily Backup" /tr "F:\geo\backup-task.bat" /sc daily /st 09:00 /f
rem Query:  schtasks /query /tn "GEO Insight Daily Backup"
rem Delete: schtasks /delete /tn "GEO Insight Daily Backup" /f
rem
rem Log goes to backend\backups\backup.log

cd /d "%~dp0"

set "LOG=backend\backups\backup.log"
if not exist "backend\backups" mkdir "backend\backups"

set "PY="
py -3.13 --version >nul 2>nul && set "PY=py -3.13"
if defined PY goto run
py -3.12 --version >nul 2>nul && set "PY=py -3.12"
if defined PY goto run
py -3.11 --version >nul 2>nul && set "PY=py -3.11"
if defined PY goto run
where python >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto run
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if defined PY goto run

echo [%date% %time%] [x] Python 3.11+ not found >> "%LOG%"
exit /b 1

:run
echo [%date% %time%] backup start >> "%LOG%"
%PY% backend\scripts\backup.py --keep 14 >> "%LOG%" 2>&1
if errorlevel 1 (
    echo [%date% %time%] [x] backup failed, exit %errorlevel% >> "%LOG%"
    exit /b 1
)
echo [%date% %time%] backup done >> "%LOG%"
exit /b 0