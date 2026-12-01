@echo off
chcp 65001 >nul 2>nul
rem GEO Insight 便携版启动器。
rem 包内自带 Python 运行时和全部依赖，解压后双击本文件即可运行，
rem 不需要安装 Python、不需要联网、不需要管理员权限。
cd /d "%~dp0backend"

rem ① 优先用包内自带的 Python（python\python.exe）
if exist "%~dp0python\python.exe" (
    set PY="%~dp0python\python.exe"
    goto run
)

rem ② 包内没有（文件被裁剪或没解压完整）时，退回检测本机 Python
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

echo.
echo   没有找到可用的 Python。
echo   请确认解压完整——python 文件夹要和 start.bat 在同一个目录下。
echo   如果确实解压不全，请重新解压压缩包。
echo.
pause
exit /b 1

:run
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set GEO_AUTH_REQUIRED=0
rem 用包内 Python 时屏蔽外部用户级依赖，保证只用包内这一份
if exist "%~dp0python\python.exe" set PYTHONNOUSERSITE=1
%PY% run.py %*
if errorlevel 1 pause
exit /b 0
