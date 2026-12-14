@echo off
rem Bật worker GPU trên máy này: http://localhost:8000, token lưu ở worker\local_token.txt (giữ nguyên giữa các lần).
rem Giữ tải GPU trong khoảng 70-85 %% (nhắm ~80 %%) và dưới 83 °C. Thêm tham số để đổi, vd:
rem   run_local_gpu.bat --min-load 65 --max-load 75 --max-temp 80
rem   run_local_gpu.bat --vram-fraction 0.9      (chừa 10 %% VRAM cho Windows, trình duyệt)
rem   run_local_gpu.bat --gguf-quant Q5_K_M     (mức GGUF của Wan 2.2 A14B, mặc định theo RAM)
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Chưa cài: bấm đúp setup_local_gpu.bat trước.
    pause
    exit /b 1
)
if not exist "local_token.txt" (
    ".venv\Scripts\python.exe" -c "import secrets; open('local_token.txt', 'w').write(secrets.token_urlsafe(12))"
)
set /p TOKEN=<local_token.txt
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
echo.
echo   Trong app: tab Kết nối - Máy có card NVIDIA
echo   URL  : http://localhost:8000
echo   TOKEN: %TOKEN%
echo   (đóng cửa sổ này = tắt worker)
echo.
".venv\Scripts\python.exe" stickman_worker.py --host 127.0.0.1 --port 8000 --token %TOKEN% --min-load 70 --max-load 85 --max-temp 83 %*
pause
