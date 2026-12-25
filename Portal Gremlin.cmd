@echo off
set "NoDefaultCurrentDirectoryInExePath=1"
rem Starts the app. Your data is kept in personal\, if you create that folder, or in %LOCALAPPDATA%\Portal Gremlin
set "CHECK=import sys, tkinter; sys.exit(sys.version_info < (3, 12))"
py -3 -I -c "%CHECK%" >nul 2>nul && start "" /d "%~dp0app" pyw -3 app.py && exit /b 0
python -I -c "%CHECK%" >nul 2>nul && start "" /d "%~dp0app" pythonw app.py && exit /b 0
echo Python 3.12 or newer is missing. Install it, then open this file again.
echo.
echo https://www.python.org/downloads/
echo.
echo Or type this in Terminal:
echo winget install Python.Python.3.13
echo.
echo (Falta o Python 3.12 ou mais recente. Instala-o e abre este ficheiro outra vez.)
echo.
pause
exit /b 1
