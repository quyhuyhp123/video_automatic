"""Tạo stickman_colab.ipynb (nhúng sẵn stickman_worker.py). Chạy lại mỗi khi sửa worker:
    python worker/build_notebook.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
worker_src = (HERE / "stickman_worker.py").read_text(encoding="utf-8")


def md(text):
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(keepends=True)}


def code(text):
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": text.strip("\n").splitlines(keepends=True)}


cells = [
    md("""
# 🎬 Stickman Studio – Worker trên Google Colab

Notebook này dùng GPU miễn phí của Colab để **vẽ ảnh bằng FLUX.1-schnell** (hiểu prompt dài: đúng dáng nhân vật,
nhiều nhân vật, hành động, bối cảnh) hoặc SDXL, và **tạo video bằng LTX-Video / Wan 2.2 / Wan 2.1**. App Stickman Studio trên máy bạn gửi việc sang qua một đường hầm.

### Cách dùng
1. Menu **Runtime → Change runtime type → T4 GPU → Save** (miễn phí, video bằng LTX).
   Muốn video đẹp bằng **Wan 2.2 5B**: chọn **G4** (nhanh nhất) hoặc L4 / A100 / H100, cần gói Colab trả phí.
2. Menu **Runtime → Run all**. Nếu Colab hỏi *"Warning: This notebook was not authored by Google"* → bấm **Run anyway**.
3. Đợi ô **③ Khởi động** in ra **URL** và **TOKEN** (khoảng 1–3 phút).
4. Trong app: tab **⚙️ Kết nối → 🖼️ Tạo ảnh → Google Colab** → dán URL + TOKEN → bấm **🔌 Kết nối**.
   Mục 🎬 Tạo video → Google Colab tự kết nối theo (chung một worker).
5. Ở tab **2️⃣ Tạo video** của app: nguồn video **Google Colab** (model `ltx-video-0.9.5-i2v` hoặc `wan2.2-ti2v-5b`,
   video AI chuyển động thật), nguồn ảnh **Google Colab** model `flux-schnell` để vẽ ảnh khung hình của từng shot.

### Lưu ý
- **Giữ tab Colab này mở** trong lúc tạo. Ô cuối cùng hiển thị tiến độ, cứ để nó chạy.
- Ảnh đầu tiên lâu hơn (nạp model, đã được tải trước trong nền). Sau đó mỗi ảnh FLUX khoảng 40–90 giây trên T4.
- Model video LTX-Video 0.9.1 và **0.9.5** cũng được tải trước trong nền ngay sau model ảnh; text encoder T5 dùng chung
  với FLUX. Clip đầu tiên phải nạp model (vài phút); sau đó mỗi clip 5 giây mất vài phút trên T4. Video không có tiếng.
- **Dựng cảnh kiểu Google Flow**: `ltx-video-0.9.5-i2v` nhận **ảnh đầu + ảnh cuối** của shot (Frames to video) và
  **nối dài từ 17 khung cuối** của đoạn trước (Extend) nên shot dài không nhoè dần như nối từ 1 khung hình.
- **GPU ≥ 20 GB (L4/G4/A100/H100)**: app có thêm model `wan2.2-ti2v-5b` (ảnh → video 1280×704, 24 khung hình/giây,
  mỗi cảnh tối đa 5 giây). Model (~34 GB) được tải trước trong nền ngay sau FLUX; clip Wan đầu tiên còn phải nạp
  model thêm vài phút. Trên L4 chạy được nhưng chậm hơn G4 nhiều.
  Wan 2.2 5B chỉ nhận ảnh đầu (không có ảnh cuối / nối dài 17 khung): nên đặt 'Độ dài mỗi shot' ≤ 5 giây ở bước 1.
- **GPU ≥ 16 GB + RAM ≥ 28 GB (L4/G4/A100/H100)**: có `wan2.2-i2v-a14b-480p-fast` / `wan2.2-i2v-a14b-720p-fast`
  (Wan 2.2 14B chưng cất 4 bước, dạng GGUF): chuyển động và giữ dáng nhân vật tốt nhất trong các model mở ở đây, nhận
  **ảnh đầu + ảnh cuối**. Tải ~31 GB khi chọn lần đầu (KHÔNG tải trước). Có cả `hunyuanvideo1.5-i2v-480p-distilled`.
- **RAM ≥ 20 GB**: thêm model ảnh `z-image-turbo` (ảnh đẹp, 9 bước) và `flux2-klein-4b` (vẽ theo **nhiều ảnh tham
  chiếu** để giữ nhân vật). Colab T4 miễn phí (RAM 12.7 GB) không hiện các model này.
- GPU ≥ 40 GB còn hiện thêm `wan2.1-i2v-14b-480p` / `-fast`: rất nặng (~90 GB), KHÔNG tải trước, chỉ tải khi bạn chọn.
- GPU ≥ 40 GB (nên dùng A100 80 GB / H100) còn có `wan2.1-flf2v-14b-720p`: Wan 14B **ảnh đầu + ảnh cuối** 1280×720,
  rất nặng (~80 GB tải về, mỗi clip lâu), KHÔNG tải trước.
- Colab miễn phí giới hạn số giờ dùng GPU mỗi ngày. Mỗi lần chạy lại notebook, **URL và TOKEN đều đổi** → dán lại vào app.
"""),
    md("### ① Kiểm tra GPU"),
    code(r'''
import subprocess
r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True)
if r.returncode != 0 or not r.stdout.strip():
    raise SystemExit("❌ CHƯA BẬT GPU. Vào Runtime → Change runtime type → T4 GPU → Save, rồi Runtime → Run all lại.")
print("✅ GPU:", r.stdout.strip())
import shutil
free_gb = shutil.disk_usage("/content").free / 1e9
vram_gb = float(r.stdout.split(",")[-1].split()[0]) / 1024
print(f"Ổ đĩa còn trống: {free_gb:.0f} GB")
if vram_gb >= 20 and free_gb < 100:
    print("⚠️ GPU đủ cho Wan 2.2 5B nhưng ổ đĩa có thể không đủ (Wan ~34 GB + FLUX/LTX/SDXL ~60 GB).")
'''),
    md("### ② Cài thư viện (khoảng 1 phút)"),
    code(r'''
# Cài vào ĐÚNG bản Python đang chạy notebook (sys.executable): Colab có thể có nhiều bản Python, "!pip" có khi cài
# sang bản khác → worker báo thiếu bitsandbytes.
import subprocess, sys
PKGS = ["diffusers", "transformers", "accelerate", "bitsandbytes>=0.46.1", "gguf", "peft", "sentencepiece", "protobuf",
        "ftfy", "imageio", "imageio-ffmpeg", "nvidia-ml-py"]
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", *PKGS], check=True)
# Kiểm tra trong một tiến trình mới (như worker): import được bitsandbytes + thấy GPU
r = subprocess.run([sys.executable, "-c", "import torch, bitsandbytes, diffusers, transformers; "
                    "print('Python', __import__('sys').version.split()[0], '· torch', torch.__version__, "
                    "'· CUDA', torch.cuda.is_available(), '· bitsandbytes', bitsandbytes.__version__, "
                    "'· diffusers', diffusers.__version__)"], capture_output=True, text=True)
print(r.stdout.strip() or r.stderr[-2000:])
if r.returncode != 0:
    raise SystemExit("❌ Thư viện chưa cài được (xem lỗi ở trên). Menu Runtime → Restart session rồi Run all lại.")
print("✅ Đã cài xong")
'''),
    md("### Mã của worker (không cần sửa)"),
    code("%%writefile stickman_worker.py\n" + worker_src),
    md("### ③ Khởi động worker + đường hầm → lấy URL và TOKEN"),
    code(r'''
import json, os, re, secrets, subprocess, sys, threading, time, urllib.request

subprocess.run("pkill -f stickman_worker.py; pkill -f 'cloudflared tunnel'", shell=True)  # chạy lại ô này: tắt bản cũ
time.sleep(1)
TOKEN = secrets.token_urlsafe(16)
# Colab: GPU thuê theo giờ → chạy hết công suất (--max-load 100), không chờ nguội (--max-temp 0)
# start_new_session: bấm ■ dừng một ô (Colab gửi Ctrl+C) không làm tắt worker / tải trước / đường hầm
worker = subprocess.Popen([sys.executable, "stickman_worker.py", "--port", "8000", "--token", TOKEN,
                           "--max-load", "100", "--max-temp", "0"],
                          stdout=open("worker.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)

# Tải trước trong nền để việc đầu tiên nhanh hơn: T5 dùng chung + FLUX (ảnh) → LTX (video) → SDXL (ảnh, dự phòng).
# Repo FLUX bỏ text_encoder_2 (6 GB): worker dùng T5 của repo LTX (cùng model).
PREFETCH = """
from huggingface_hub import snapshot_download as get
get("Lightricks/LTX-Video-0.9.1", allow_patterns=["model_index.json", "text_encoder/*", "tokenizer/*"])
get("magespace/FLUX.1-schnell-bnb-nf4", allow_patterns=["model_index.json", "scheduler/*", "text_encoder/*",
                                                        "tokenizer/*", "tokenizer_2/*", "transformer/*", "vae/*"])
print("PREFETCH_DONE")
import torch
if torch.cuda.get_device_properties(0).total_memory / 1024 ** 3 >= 20:  # L4/G4/A100/H100: Wan 2.2 TI2V 5B (~34 GB)
    get("Wan-AI/Wan2.2-TI2V-5B-Diffusers", allow_patterns=["model_index.json", "scheduler/*", "text_encoder/*",
        "tokenizer/*", "transformer/*", "vae/*"])
    print("PREFETCH_WAN_DONE")
else:
    print("PREFETCH_WAN_SKIP")
get("Lightricks/LTX-Video-0.9.1", allow_patterns=["model_index.json", "scheduler/*", "text_encoder/*", "tokenizer/*",
                                                  "transformer/*", "vae/*"])
print("PREFETCH_VIDEO_DONE")
# LTX 0.9.5 (ảnh đầu + ảnh cuối, nối dài kiểu Flow): T5 dùng chung với 0.9.1, bỏ file gộp ở gốc repo
get("Lightricks/LTX-Video-0.9.5", allow_patterns=["model_index.json", "scheduler/*", "transformer/*", "vae/*"])
print("PREFETCH_LTX95_DONE")
get("madebyollin/sdxl-vae-fp16-fix", allow_patterns=["*.json", "*.safetensors"])
get("h94/IP-Adapter", allow_patterns=["sdxl_models/ip-adapter_sdxl_vit-h.safetensors", "models/image_encoder/*"])
get("stabilityai/stable-diffusion-xl-base-1.0", allow_patterns=["*.json", "*.txt", "*.fp16.safetensors"])
print("PREFETCH_SDXL_DONE")
"""
prefetching = subprocess.run(["pgrep", "-f", "PREFETCH_SDXL_DONE"], capture_output=True).returncode == 0  # đang tải dở
done = os.path.exists("prefetch.log") and "PREFETCH_SDXL_DONE" in open("prefetch.log", encoding="utf-8",
                                                                        errors="replace").read()
if not done and not prefetching:
    subprocess.Popen([sys.executable, "-c", PREFETCH], stdout=open("prefetch.log", "w"), stderr=subprocess.STDOUT,
                     start_new_session=True)

if not os.path.exists("cloudflared"):
    urllib.request.urlretrieve(
        "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64", "cloudflared")
    os.chmod("cloudflared", 0o755)
tunnel = subprocess.Popen(["./cloudflared", "tunnel", "--url", "http://localhost:8000", "--no-autoupdate"],
                          start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
URL = None
deadline = time.time() + 120
for line in tunnel.stdout:
    m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
    if m:
        URL = m.group(0)
        break
    if time.time() > deadline:
        break
threading.Thread(target=lambda: [None for _ in tunnel.stdout], daemon=True).start()  # đọc tiếp log cho khỏi nghẽn


def health():
    req = urllib.request.Request("http://localhost:8000/health", headers={"X-Token": TOKEN})
    return json.load(urllib.request.urlopen(req, timeout=10))


info = None
for _ in range(120):
    if worker.poll() is not None:
        break
    try:
        info = health()
        break
    except Exception:
        time.sleep(2)
if info is None:
    print(open("worker.log", encoding="utf-8", errors="replace").read()[-3000:])
    raise SystemExit("❌ Worker không khởi động được – xem log ở trên.")

print("=" * 72)
print(f"GPU  : {info['gpu']} ({info['vram_gb']} GB VRAM, {info['ram_gb']} GB RAM)")
print("URL  :", URL or "(không lấy được URL – chạy lại ô này)")
print("TOKEN:", TOKEN)
print("=" * 72)
print("Dán URL + TOKEN vào app: ⚙️ Kết nối → 🖼️ Tạo ảnh → Google Colab → 🔌 Kết nối")
print("⚠️ URL phải có dạng https://….trycloudflare.com – không dùng http://0.0.0.0:8000 trong log của worker.")
print("Thử nhanh: mở URL/health trên trình duyệt, thấy {\"error\": \"invalid token\"} là đường hầm đã thông.")
'''),
    md("### ④ Theo dõi worker\nCứ để ô này chạy trong lúc dùng app. Bấm ■ để dừng theo dõi (worker vẫn chạy)."),
    code(r'''
from IPython.display import clear_output
# log đọc kiểu errors="replace": thanh tiến độ khi tải model đôi khi bị cắt giữa ký tự (byte lẻ như 0x96)

try:
    while True:
        clear_output(wait=True)
        print(f"URL  : {URL}\nTOKEN: {TOKEN}\n")
        try:
            h = health()
            print(f"Model đang nạp: {h['loaded'] or '(chưa)'}  ·  Việc đang chạy: {h['progress'] or 'không'}  ·  "
                  f"Đang chờ: {h['queue']}")
        except Exception as e:
            if worker.poll() is not None:
                print(f"❌ Worker đã tắt (mã {worker.returncode}). Xem lỗi trong log bên dưới, rồi chạy lại ô ③ "
                      "(URL và TOKEN sẽ đổi → dán lại vào app).")
            else:
                print("⚠️ Worker chưa phản hồi (đang khởi động hoặc bận nạp model):", e)
        log = open("prefetch.log", encoding="utf-8", errors="replace").read() if os.path.exists("prefetch.log") else ""
        err = ("lỗi ❌ " + log[-300:]) if "Error" in log else "đang tải…"
        wan_done = "PREFETCH_WAN_DONE" in log or "PREFETCH_WAN_SKIP" in log
        print("Tải trước model ảnh FLUX:", "xong ✅" if "PREFETCH_DONE" in log else err,
              " · Wan 2.2 5B:", "bỏ qua (GPU < 20 GB)" if "PREFETCH_WAN_SKIP" in log else "xong ✅"
              if "PREFETCH_WAN_DONE" in log else err if "PREFETCH_DONE" in log else "chờ",
              " · LTX:", "xong ✅" if "PREFETCH_VIDEO_DONE" in log else err if wan_done else "chờ",
              " · LTX 0.9.5:", "xong ✅" if "PREFETCH_LTX95_DONE" in log else
              err if "PREFETCH_VIDEO_DONE" in log else "chờ",
              " · SDXL (dự phòng):", "xong ✅" if "PREFETCH_SDXL_DONE" in log else "chờ")
        print("\n--- log worker ---")
        print("".join(open("worker.log", encoding="utf-8", errors="replace").readlines()[-15:]))
        time.sleep(15)
except KeyboardInterrupt:
    print("Đã dừng theo dõi (worker vẫn chạy).")
'''),
]

nb = {"cells": cells, "metadata": {"accelerator": "GPU", "colab": {"provenance": [], "gpuType": "T4"},
                                   "kernelspec": {"display_name": "Python 3", "name": "python3"},
                                   "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 0}
out = HERE / "stickman_colab.ipynb"
out.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # cửa sổ lệnh tiếng Nhật/Trung (cp932...)
print("Đã tạo", out)
