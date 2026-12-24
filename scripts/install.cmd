@echo off
rem Installs HiveMind for this Windows user: double-click this file.
rem To remove HiveMind again, run:   install.cmd --uninstall
rem Every option:                    install.cmd --help
rem This file only finds a Python 3; install.py, next to it, does the work.
setlocal EnableExtensions DisableDelayedExpansion
set "HM_PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 6))" <nul >nul 2>&1 && set "HM_PY=py -3"
if not defined HM_PY for /f "delims=" %%P in ('where python.exe 2^>nul') do if not defined HM_PY call :try_python "%%P"
if not defined HM_PY goto :no_python
%HM_PY% "%~dp0install.py" %*
set "HM_EXIT=%ERRORLEVEL%"
goto :finish

:no_python
echo.
echo HiveMind needs Python 3.10 or later, and this computer has none.
echo   1. Install Python from https://www.python.org/downloads/
echo      Choose a Python version supported by HiveMind.
echo   2. During setup, tick "Add python.exe to PATH".
echo   3. Run this installer again.
set "HM_EXIT=1"

:finish
rem Keep the window open when the file was double-clicked.
setlocal EnableDelayedExpansion
if /i not "!CMDCMDLINE:%~nx0=!"=="!CMDCMDLINE!" pause
exit /b %HM_EXIT%

:try_python
rem A python.exe in WindowsApps is Microsoft Store Python, which can't set
rem HiveMind up, or a stub that opens the Store: skip it.
set "HM_CANDIDATE=%~1"
if /i not "%HM_CANDIDATE:\WindowsApps\=%"=="%HM_CANDIDATE%" exit /b 0
"%HM_CANDIDATE%" -c "import sys; sys.exit(sys.version_info < (3, 6))" <nul >nul 2>&1 && set "HM_PY="%HM_CANDIDATE%""
exit /b 0
