@echo off
rem Cài worker GPU cho máy Windows có card NVIDIA (bấm đúp). Xem setup_local_gpu.ps1.
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_local_gpu.ps1" %*
pause
