@echo off
chcp 936 >nul
rem 让 Python 输出与当前代码页(936)一致，避免控制台中文乱码
set PYTHONIOENCODING=gbk:replace
set PYTHONUTF8=0
title OPPO A7 (PBFM00) - 回锁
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

echo.
echo ==============================================================
echo   回锁（重新锁定 Bootloader）
echo ==============================================================
echo   将调用 set_main_unlock(0, 0)，把锁状态写回 RPMB。
echo.
echo   注意：
echo    - 回锁前请先恢复官方 boot / recovery 等启动分区，
echo      否则 aboot 校验失败将无法开机。
echo    - 回锁同样会触发一次数据清除。
echo ==============================================================
echo.

set /p ANS=确认继续回锁请输入 RELOCK 后回车，其他任意键取消: 
if /i not "%ANS%"=="RELOCK" (
    echo 已取消。
    pause
    exit /b 0
)

".venv\Scripts\python.exe" -B unlock.py relock --via-adb --yes
set RC=%ERRORLEVEL%
echo.
pause
exit /b %RC%
