# Cài worker GPU cho máy Windows có card NVIDIA (RTX 20xx–50xx). Chạy bằng setup_local_gpu.bat (bấm đúp).
# Tạo môi trường Python riêng worker\.venv, cài PyTorch bản CUDA hợp với driver (RTX 50xx cần CUDA ≥ 12.8) và các
# thư viện model (diffusers, gguf, bitsandbytes...). Chạy lại bất cứ lúc nào để cập nhật thư viện.
#   -Cuda cu128|cu130|cu132   chọn bản PyTorch (mặc định: tự chọn theo driver)
#   -Python "C:\...\python.exe" chọn Python (mặc định: Python 3.12/3.11/3.13 qua lệnh py)
param([string]$Cuda = "", [string]$Python = "")

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
Set-Location -Path $PSScriptRoot

function Fail($msg) { Write-Host ""; Write-Host "LỖI: $msg" -ForegroundColor Red; exit 1 }
function Run($exe, [string[]]$argv) {
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { Fail "lệnh thất bại: $exe $($argv -join ' ')" }
}

# ---- 1. card NVIDIA + driver
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if (-not $smi) { Fail "không thấy nvidia-smi. Cài driver NVIDIA mới nhất (Game Ready hoặc Studio) rồi chạy lại." }
$header = (& nvidia-smi) -join "`n"
$gpu = (& nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader) | Select-Object -First 1
Write-Host "GPU: $gpu"
$cudaDrv = 0.0
if ($header -match "CUDA Version:\s*([0-9]+\.[0-9]+)") { $cudaDrv = [double]$Matches[1] }
Write-Host "Driver hỗ trợ CUDA tối đa: $cudaDrv"
if (-not $Cuda) {
    if ($cudaDrv -ge 13.2) { $Cuda = "cu132" }
    elseif ($cudaDrv -ge 13.0) { $Cuda = "cu130" }
    elseif ($cudaDrv -ge 12.8) { $Cuda = "cu128" }
    else {
        Write-Host "Driver quá cũ cho RTX 50xx (cần driver hỗ trợ CUDA ≥ 12.8, tức bản 570 trở lên). Nên cập nhật driver." -ForegroundColor Yellow
        $Cuda = "cu128"
    }
}
Write-Host "Dùng PyTorch bản $Cuda"

# ---- 2. Python
if (-not $Python) {
    foreach ($v in @("3.12", "3.11", "3.13")) {
        try { $p = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null) } catch { $p = $null }
        if ($LASTEXITCODE -eq 0 -and $p) { $Python = $p.Trim(); break }
    }
}
if (-not $Python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python) { Fail "không thấy Python. Cài Python 3.12 từ https://www.python.org/downloads/ (tick 'Add python.exe to PATH')." }
$ver = (& $Python -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
Write-Host "Python: $Python ($ver)"
if ([version]$ver -lt [version]"3.10") { Fail "cần Python 3.10 trở lên (khuyên dùng 3.12)." }

# ---- 3. môi trường riêng worker\.venv
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Tạo môi trường Python riêng: worker\.venv"
    Run $Python @("-m", "venv", (Join-Path $PSScriptRoot ".venv"))
}
Run $venvPy @("-m", "pip", "install", "-U", "pip")

# ---- 4. PyTorch CUDA + thư viện model
Write-Host "Cài PyTorch ($Cuda, ~3 GB)..."
Run $venvPy @("-m", "pip", "install", "-U", "torch", "torchvision", "--index-url", "https://download.pytorch.org/whl/$Cuda")
Write-Host "Cài thư viện model..."
Run $venvPy @("-m", "pip", "install", "-U", "diffusers", "transformers", "accelerate", "bitsandbytes", "gguf", "peft",
              "huggingface_hub", "sentencepiece", "protobuf", "ftfy", "imageio", "imageio-ffmpeg", "pillow", "psutil",
              "nvidia-ml-py")

# ---- 5. kiểm tra
$check = @'
import torch, diffusers, transformers
ok = torch.cuda.is_available()
print("torch", torch.__version__, "CUDA", torch.version.cuda, "| diffusers", diffusers.__version__,
      "| transformers", transformers.__version__)
if not ok:
    raise SystemExit("PyTorch không thấy GPU CUDA (driver quá cũ hoặc cài nhầm bản CPU).")
p = torch.cuda.get_device_properties(0)
cap = "sm_%d%d" % torch.cuda.get_device_capability(0)
print("GPU:", p.name, round(p.total_memory / 1024 ** 3, 1), "GB,", cap)
if cap not in torch.cuda.get_arch_list():
    raise SystemExit("Bản PyTorch này không hỗ trợ %s (RTX 50xx cần bản CUDA >= 12.8). Chạy lại với -Cuda cu128." % cap)
x = torch.randn(256, 256, device="cuda", dtype=torch.bfloat16)
print("Phép tính thử trên GPU:", float((x @ x).float().abs().mean()) > 0)
import bitsandbytes, gguf, pynvml
pynvml.nvmlInit()
h = pynvml.nvmlDeviceGetHandleByIndex(0)
print("Nhiệt độ GPU:", pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU), "°C")
'@
$tmp = Join-Path $env:TEMP "stickman_gpu_check.py"
Set-Content -Path $tmp -Value $check -Encoding UTF8
Run $venvPy @($tmp)
Remove-Item $tmp -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "XONG. Bấm đúp run_local_gpu.bat để bật worker (http://localhost:8000)." -ForegroundColor Green
Write-Host "Lần đầu chọn mỗi model, worker phải tải model về (10–35 GB/model) vào thư mục HF_HOME" `
           "(mặc định %USERPROFILE%\.cache\huggingface). Ổ C đầy thì đặt biến môi trường HF_HOME sang ổ khác."
