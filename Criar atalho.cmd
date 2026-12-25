@echo off
rem Cria um atalho com o icone do Portal Gremlin no Ambiente de Trabalho
rem Puts a Portal Gremlin shortcut, with its icon, on your desktop
set "RAIZ=%~dp0"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $a=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Portal Gremlin.lnk'); $a.TargetPath=$env:RAIZ+'Portal Gremlin.cmd'; $a.WorkingDirectory=$env:RAIZ; $a.IconLocation=$env:RAIZ+'app\arte\icone.ico'; $a.WindowStyle=7; $a.Save()"
if errorlevel 1 pause
