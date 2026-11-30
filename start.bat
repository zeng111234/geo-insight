@echo off
chcp 65001 >nul 2>nul
rem GEO Insight local launcher. Double-click this file.
cd /d "%~dp0backend"

set "PY="
rem 优先用 py 启动器挑 3.11+：`where python` 抓到 3.10 也能自动跳过。
rem 下限是 3.11 而不是 3.10——domain/enums.py 用了 3.11 才有的 enum.StrEnum。
py -3.13 --version >nul 2>nul && set "PY=py -3.13"
if defined PY goto run
py -3.12 --version >nul 2>nul && set "PY=py -3.12"
if defined PY goto run
py -3.11 --version >nul 2>nul && set "PY=py -3.11"
if defined PY goto run

where python >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto run

where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto run

if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if exist "C:\Program Files\Python313\python.exe" set "PY=C:\Program Files\Python313\python.exe"
if exist "C:\Program Files\Python312\python.exe" set "PY=C:\Program Files\Python312\python.exe"
if defined PY goto run

echo.
echo   Python 3.11+ was not found on this computer.
echo   This project needs 3.11 or newer (3.12 recommended).
echo   Install it from https://www.python.org/downloads/
echo   and tick "Add python.exe to PATH" during setup.
echo.
pause
exit /b 1

:run
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem 免登录模式：本地演示用，打开 / 直接是看板。要恢复登录就删掉下面这行。
set GEO_AUTH_REQUIRED=0
%PY% run.py %*
if errorlevel 1 pause
exit /b 0
