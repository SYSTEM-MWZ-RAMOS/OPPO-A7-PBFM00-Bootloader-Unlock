@echo off
chcp 936 >nul
rem 让 Python 输出与当前代码页(936)一致，避免控制台中文乱码
set PYTHONIOENCODING=gbk:replace
set PYTHONUTF8=0
title OPPO A7 (PBFM00) - 安装依赖和驱动
cd /d "%~dp0runtime"

echo.
echo ==============================================================
echo   将做两件事：
echo     1) 在 runtime 下建立独立 Python 环境，装好 pyserial
echo     2) 打开高通 QDLoader 9008 驱动安装向导（需要管理员）
echo ==============================================================
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0runtime\Setup-Environment.ps1"
set RC=%ERRORLEVEL%
echo.
if not "%RC%"=="0" echo 安装未完成（退出码 %RC%），请查看上面的提示。
pause
exit /b %RC%
