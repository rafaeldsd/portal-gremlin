@echo off
set "NoDefaultCurrentDirectoryInExePath=1"
rem Puts a Portal Gremlin shortcut, with its icon, on your desktop
set "ROOT=%~dp0"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $a=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Portal Gremlin.lnk'); $a.TargetPath=$env:ROOT+'Portal Gremlin.cmd'; $a.WorkingDirectory=$env:ROOT; $a.IconLocation=$env:ROOT+'app\art\icon.ico'; $a.WindowStyle=7; $a.Save()"
if errorlevel 1 pause
