@echo off
rem Abre o Portal Gremlin. Os dados ficam em pessoal\, se existir, ou em %LOCALAPPDATA%\Portal Gremlin
rem Starts the app. Your data is kept in pessoal\, if it exists, or in %LOCALAPPDATA%\Portal Gremlin
set "TESTE=import sys, tkinter; sys.exit(sys.version_info < (3, 12))"
py -3 -I -c "%TESTE%" >nul 2>nul && start "" /d "%~dp0app" pyw -3 app.py && exit /b 0
python -I -c "%TESTE%" >nul 2>nul && start "" /d "%~dp0app" pythonw app.py && exit /b 0
echo Falta o Python 3.12 ou mais recente. Instala-o e abre este ficheiro outra vez.
echo Python 3.12 or newer is missing. Install it and open this file again.
echo.
echo https://www.python.org/downloads/
echo.
echo Ou escreve isto no Terminal / Or type this in Terminal:
echo winget install Python.Python.3.13
echo.
pause
exit /b 1
