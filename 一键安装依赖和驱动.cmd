@echo off
chcp 936 >nul
rem 让 Python 输出与当前代码页(936)一致，避免控制台中文乱码
set PYTHONIOENCODING=gbk:replace
set PYTHONUTF8=0
title OPPO A7 (PBFM00) - 安装依赖和驱动
cd /d "%~dp0runtime"

echo.
echo ==============================================================
echo   运行环境自检
echo ==============================================================
echo.

rem 先检测独立 Python 环境是否真正可用；已就绪则跳过安装，避免重复安装依赖
if not exist ".venv\Scripts\python.exe" goto needsetup
".venv\Scripts\python.exe" -c "import sys, serial" >nul 2>&1
if errorlevel 1 goto needsetup

echo [OK] 运行环境已就绪（依赖已安装），跳过安装步骤。
echo.
goto done

:needsetup
echo [!] 运行环境缺失或已失效，需要安装依赖和驱动。
echo     即将调用 Setup-Environment.ps1，请按提示完成。
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0runtime\Setup-Environment.ps1"
set RC=%ERRORLEVEL%
if "%RC%"=="0" goto done
echo 安装未完成，退出码 %RC%，请查看上面的提示。
pause
exit /b %RC%

:done
echo ==============================================================
echo 手机开机连电脑后，双击「一键解锁.cmd」即可（脚本会自动重启进 9008）。
echo ==============================================================
echo.
pause
exit /b 0
