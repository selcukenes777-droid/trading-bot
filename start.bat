@echo off
REM Windows: double-click this file to start the bot.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 start.py) || (python start.py)
echo.
pause
