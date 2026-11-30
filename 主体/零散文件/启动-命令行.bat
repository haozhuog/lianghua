@echo off
REM Command line entry: fetch quotes + produce signals (no push).
REM It hits the network; do not run during trading hours.
call "%~dp0启动.bat" main %*
exit /b %ERRORLEVEL%