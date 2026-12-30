@echo off
title Mount iPhone DDI
setlocal
set "ROOT=%~dp0"
set "VPY=%ROOT%.venv\Scripts\python.exe"
if not exist "%VPY%" set "VPY=D:\python\python.exe"
if not exist "%VPY%" set "VPY=python.exe"
set "PYMOBILEDEVICE3_USE_PERSONALIZED_DDI=1"

echo ==================================================
echo   Run once after iPhone reboots.
echo   Without DDI, WDA reports "Failed to launch process".
echo ==================================================
echo.

"%VPY%" "%ROOT%mount_ddi.py"
set RC=%errorlevel%

echo.
if not "%RC%"=="0" echo [Finished with errors] see messages above.
if "%~1"=="-t" exit /b %RC%
pause
exit /b %RC%
