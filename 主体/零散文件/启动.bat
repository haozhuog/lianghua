@echo off
setlocal EnableDelayedExpansion
REM ===================================================================
REM  Uniform launcher (Windows).  PURE ASCII on purpose.
REM
REM  Batch files cannot reliably hold Chinese path literals: the parser
REM  uses an unpredictable code page, so a literal like VSCode启动 can
REM  silently fail to match a real directory.  Therefore this file only
REM  DISCOVERS python.exe with dir /s (which handles Unicode correctly)
REM  and then hands over to _run.py, whose UTF-8 source resolves every
REM  Chinese path reliably.
REM
REM  Usage: 启动.bat <target> [args...]
REM    target = analysis | backup | main | <path relative to 主体>
REM ===================================================================

for %%I in ("%~dp0..\..") do set "BOARD=%%~fI"

set "PYTHON="
for /f "delims=" %%F in ('dir /b /s "%BOARD%\python.exe" 2^>nul') do (
  echo %%F | findstr /i /c:"\runtime\python\python.exe" >nul && set "PYTHON=%%F"
)

if not defined PYTHON (
  echo [ERROR] python.exe not found under "%BOARD%"
  exit /b 1
)

if "%~1"=="" (
  echo [ERROR] Missing target. Use: analysis^|backup^|main^|^<script.py^>
  exit /b 1
)

"%PYTHON%" "%~dp0_run.py" %*
exit /b %ERRORLEVEL%