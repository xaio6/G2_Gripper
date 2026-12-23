@echo off
setlocal EnableExtensions DisableDelayedExpansion
title MarkPro Gripper Studio
pushd "%~dp0" || goto :missing
if not exist "gripper_gui.py" goto :missing
if not exist "runtime\pythonw.exe" goto :missing
if not exist "runtime\python312.dll" goto :missing
if not exist "runtime\python312.zip" goto :missing
if not exist "runtime\python312._pth" goto :missing
start "" "%CD%\runtime\pythonw.exe" -B -X utf8 "%CD%\gripper_gui.py"
if errorlevel 1 goto :missing
popd
exit /b 0

:missing
echo MarkPro - Cannot start the control panel.
echo Please extract the ENTIRE ZIP to a local folder and keep the runtime folder.
echo Requires 64-bit Windows 10 or 11.
pause
exit /b 1
