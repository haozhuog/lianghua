@echo off
REM Launch the backup / snapshot panel (Tkinter).
call "%~dp0启动.bat" backup %*
exit /b %ERRORLEVEL%