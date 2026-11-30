@echo off
REM Launch the analysis panel (Tkinter).
call "%~dp0启动.bat" analysis %*
exit /b %ERRORLEVEL%