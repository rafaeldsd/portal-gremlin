@echo off
set "NoDefaultCurrentDirectoryInExePath=1"
rem Puts a Portal Gremlin shortcut, with its icon, on your desktop
set "ROOT=%~dp0"
if not exist "%~dp0app\app.py" goto :zip
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $a=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Portal Gremlin.lnk'); $a.TargetPath=$env:ROOT+'Portal Gremlin.cmd'; $a.WorkingDirectory=$env:ROOT; $a.IconLocation=$env:ROOT+'app\art\icon.ico'; $a.WindowStyle=1; $a.Save()"
if errorlevel 1 goto :falhou
echo Shortcut created on your desktop. / Atalho criado no Ambiente de Trabalho.
timeout /t 4 >nul
exit /b 0

:falhou
echo.
echo Could not create the shortcut. Move the folder to a simpler path, such as C:\Games, and try again.
echo (Nao consegui criar o atalho. Muda a pasta para um sitio mais simples, como C:\Games.)
pause
exit /b 1

:zip
echo Extract the ZIP first (right-click it, Extract All), then open this file from the extracted folder.
echo (Extrai primeiro o ZIP: botao direito, Extrair tudo.)
pause
exit /b 1
