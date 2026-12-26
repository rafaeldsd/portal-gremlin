@echo off
set "NoDefaultCurrentDirectoryInExePath=1"
rem Starts the app. Your data is kept in personal\, if you create that folder, or in %LOCALAPPDATA%\Portal Gremlin
if not exist "%~dp0app\app.py" goto :zip
set "CHECK=import sys, tkinter; sys.exit(sys.version_info < (3, 12))"
py -3 -I -c "%CHECK%" >nul 2>nul && start "" /d "%~dp0app" pyw -3 app.py && exit /b 0
python -I -c "%CHECK%" >nul 2>nul && start "" /d "%~dp0app" pythonw app.py && exit /b 0
echo Python 3.12 or newer is missing. Install it, then open this file again.
echo If you already have it: it may be older than 3.12, or without tcl/tk
echo (run the Python installer, choose Modify, tick tcl/tk).
echo.
echo https://www.python.org/downloads/
echo.
echo Or type this in Terminal:
echo winget install Python.Python.3.13
echo.
echo (Falta o Python 3.12 ou mais recente. Instala-o e abre este ficheiro outra vez.
echo  Se ja o tens: pode ser antigo ou estar sem o tcl/tk.)
echo.
pause
exit /b 1

:zip
echo Extract the ZIP first (right-click it, Extract All), then open this file
echo from the extracted folder.
echo.
echo (Extrai primeiro o ZIP: botao direito, Extrair tudo, e abre este ficheiro
echo  a partir da pasta extraida.)
echo.
pause
exit /b 1
