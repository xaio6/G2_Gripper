@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
set "PYTHONUTF8=1"
set "pythoncmd="
python -B -c "import sys,serial; assert sys.version_info >= (3,9) and hasattr(serial, 'Serial')" >nul 2>&1 && set "pythoncmd=python"
if defined pythoncmd goto launch
py -3 -B -c "import sys,serial; assert sys.version_info >= (3,9) and hasattr(serial, 'Serial')" >nul 2>&1 && set "pythoncmd=py -3"
if not defined pythoncmd goto missing
:launch
if /I "%~1"=="--check" goto check
if not "%~1"=="" goto invalid
%pythoncmd% -B -X utf8 tools\upgrade.py
set "rc=%errorlevel%"
goto done
:check
%pythoncmd% -B -X utf8 tools\upgrade.py --check
set "rc=%errorlevel%"
popd
exit /b %rc%
:missing
echo 请先安装 Python 3.9 或更高版本和 pyserial。操作步骤见烧录说明。
goto invalid
:invalid
if /I "%~1"=="--check" exit /b 1
set "rc=1"
:done
echo.
pause
popd
exit /b %rc%
