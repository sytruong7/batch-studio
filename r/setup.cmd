@echo off
rem Copyright (c) 2026 Meta-Xceed, Inc.
rem SPDX-License-Identifier: Apache-2.0
rem Double-click to create the Batch Studio desktop shortcut (runs setup.ps1).
rem Options pass through, for example: setup.cmd -StartMenu -Check
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
set "BS_RC=%ERRORLEVEL%"
echo.
pause
exit /b %BS_RC%
