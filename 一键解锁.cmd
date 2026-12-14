@echo off
chcp 936 >nul
rem 让 Python 输出与当前代码页(936)一致，避免控制台中文乱码
set PYTHONIOENCODING=gbk:replace
set PYTHONUTF8=0
title OPPO A7 (PBFM00) - 解锁
cd /d "%~dp0runtime"

if not exist ".venv\Scripts\python.exe" goto needsetup
".venv\Scripts\python.exe" -c "import sys" >nul 2>&1
if errorlevel 1 goto needsetup
goto runit

:needsetup
echo.
echo 运行环境缺失或已失效，请先双击「一键安装依赖和驱动.cmd」。
echo.
pause
exit /b 1

:runit

".venv\Scripts\python.exe" -B unlock.py unlock --via-adb
set RC=%ERRORLEVEL%
echo.
pause
exit /b %RC%
