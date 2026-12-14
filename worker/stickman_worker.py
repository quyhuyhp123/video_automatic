#!/usr/bin/env python3
"""Stickman Studio worker: chạy mô hình mở trên GPU NVIDIA, nhận việc qua HTTP.
  ảnh : Z-Image-Turbo, FLUX.2 klein 4B (nhiều ảnh tham chiếu), FLUX.1-schnell, SDXL
  video: Wan 2.2 I2V A14B 4 bước (GGUF), HunyuanVideo 1.5 I2V, Wan 2.2 TI2V 5B, LTX-Video, Wan 2.1
Model chỉ hiện khi GPU/RAM đủ (min_vram/min_ram). Card 12 GB (RTX 3060/4070/5070) + RAM 32 GB chạy được Wan 2.2 A14B
480p 4 bước, HunyuanVideo 1.5 480p, Wan 2.2 TI2V 5B, Z-Image-Turbo, FLUX.2 klein: phần nặng được lượng tử hoá (GGUF/nf4)
và chỉ đưa lên GPU phần đang chạy. Wan 2.1 14B cần ≥ 38 GB.

Như Google Flow: "Frames to video" (ảnh đầu + ảnh cuối: wan2.2-i2v-a14b-*-fast, ltx-video-0.9.5-i2v,
wan2.1-flf2v-14b-720p) và "Extend" (nối dài từ 17 khung hình cuối của đoạn trước: ltx-video-0.9.5-i2v).

Giữ GPU mát và không chạy hết công suất: --min-load 70 --max-load 85 (sau mỗi khối transformer / lượt VAE nghỉ một quãng
ngắn, tự chỉnh theo % tải đo thật để tải trung bình ≈ 80 %, xem class Throttle), --max-temp 83 (GPU nóng hơn 83 °C thì
tạm dừng cho nguội), --vram-fraction.

Chạy trên Colab (xem stickman_colab.ipynb) hoặc máy có card NVIDIA (Windows: setup_local_gpu.bat rồi run_local_gpu.bat):
    pip install -U torch --index-url https://download.pytorch.org/whl/cu130   # RTX 50xx cần bản CUDA ≥ 12.8
    pip install -U diffusers transformers accelerate bitsandbytes gguf peft sentencepiece protobuf ftfy
    pip install -U imageio imageio-ffmpeg pillow psutil nvidia-ml-py
    python stickman_worker.py --port 8000 --token <mật-khẩu-tự-đặt> --min-load 70 --max-load 85 --max-temp 83
Thử giao thức không cần GPU:
    python stickman_worker.py --dry-run

API (header X-Token: <token>):
    GET  /health           → GPU, RAM, danh sách model video ("models") và model ảnh ("image_models"),
                             "caps" (model video nhận ảnh cuối / nối dài, fps, số bước), "image_caps" (số ảnh tham
                             chiếu tối đa của từng model ảnh), "throttle" (giới hạn tải/nhiệt độ, nhiệt độ và tải GPU
                             hiện tại), số việc đang chờ
    POST /jobs             → {"model", "prompt", "negative_prompt"?, "aspect_ratio"?, "duration"?, "steps"?, "seed"?,
                              "image_b64"?, "images_b64"?, "end_image_b64"?, "cond_video_b64"?}
                             (ảnh: image_b64 = ảnh nhân vật tham chiếu; images_b64 = danh sách nhiều ảnh tham chiếu
                              (model có image_caps[model]["refs"] > 1, vd flux2-klein-4b; có images_b64 thì bỏ qua
                              image_b64);
                              video i2v: image_b64 = ảnh khung hình đầu; end_image_b64 = ảnh khung hình cuối;
                              cond_video_b64 = mp4 đoạn trước để nối dài)
    GET  /jobs/<id>        → {"status": queued|running|done|error, "progress", "error", "type"}
    GET  /jobs/<id>/file   → kết quả (ảnh png hoặc video mp4); /jobs/<id>/video là tên cũ, vẫn dùng được
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import gc
import io
import json
import math
import queue
import secrets
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

IP_ADAPTER = {"repo": "h94/IP-Adapter", "subfolder": "sdxl_models", "weight": "ip-adapter_sdxl_vit-h.safetensors",
              "encoder": "models/image_encoder"}
WAN_I2V_REPO = "Wan-AI/Wan2.1-I2V-14B-480P-Diffusers"
WAN_FAST_LORA = {"repo": "lightx2v/Wan2.1-Distill-Loras", "file": "wan2.1_i2v_lora_rank64_lightx2v_4step.safetensors"}
WAN22_I2V_REPO = "Wan-AI/Wan2.2-I2V-A14B-Diffusers"  # chỉ lấy text encoder UMT5, VAE, tokenizer, config
WAN22_DISTILL_GGUF = "jayn7/WAN2.2-I2V_A14B-DISTILL-LIGHTX2V-4STEP-GGUF"  # lightx2v 4 bước đã gộp sẵn, dạng GGUF
# Mức lượng tử hoá GGUF của Wan 2.2 A14B theo RAM máy (2 transformer nằm trong RAM): (RAM tối thiểu GB, mức, GB/file)
WAN22_GGUF_BY_RAM = [(64, "Q8_0", 15.4), (44, "Q6_K", 12.0), (0, "Q4_K_M", 9.7)]
HY15_I2V_REPO = "hunyuanvideo-community/HunyuanVideo-1.5-Diffusers-480p_i2v_step_distilled"
MODELS = {
    # ---- ảnh cho card 12 GB. Z-Image-Turbo (6B, Apache-2.0, Tongyi-MAI): ảnh đẹp, chữ/bố cục tốt, 9 bước (8 lượt
    # transformer), không CFG. Transformer GGUF Q8_0 (~7.2 GB, gần như không mất chất lượng; repo gốc lưu fp32 24 GB)
    # + text encoder Qwen3-4B (~8 GB) → model CPU offload: mỗi lúc chỉ một phần trên GPU. Không nhận ảnh tham chiếu.
    "z-image-turbo": {"type": "image", "kind": "zimage", "repo": "Tongyi-MAI/Z-Image-Turbo", "size": (1344, 768),
                      "steps": 9, "guidance": 0.0, "refs": 0, "min_vram": 10, "min_ram": 20, "vram_full": 24,
                      "gguf": {"repo": "unsloth/Z-Image-Turbo-GGUF", "transformer": "z-image-turbo-{q}.gguf",
                               "quant": "Q8_0", "cls": "ZImageTransformer2DModel"}},
    # FLUX.2 klein 4B (Apache-2.0, Black Forest Labs): vẽ theo prompt VÀ sửa/ghép theo tối đa 4 ảnh tham chiếu (nhân
    # vật, bối cảnh) trong một model → giữ nhân vật giống nhau giữa các cảnh. Bản chưng cất 4 bước, guidance 1.
    # Transformer bf16 ~7.8 GB + Qwen3-4B ~8 GB, model CPU offload trên card < 24 GB.
    "flux2-klein-4b": {"type": "image", "kind": "flux2", "repo": "black-forest-labs/FLUX.2-klein-4B",
                       "size": (1344, 768), "steps": 4, "guidance": 1.0, "refs": 4, "min_vram": 10, "min_ram": 20,
                       "vram_full": 24},
    # ---- ảnh. FLUX.1-schnell (12B, Apache-2.0) bản 4-bit nf4 không cần đăng nhập HF: hiểu prompt dài (T5, 256 token)
    # nên vẽ đúng hình dáng nhân vật, nhiều nhân vật khác nhau, hành động và bối cảnh tốt hơn SDXL nhiều. 4 bước.
    # Text encoder T5 lấy từ repo LTX (cùng model T5-v1.1-XXL) và dùng chung với LTX → không tải/nạp 2 lần.
    "flux-schnell": {"type": "image", "kind": "flux", "repo": "magespace/FLUX.1-schnell-bnb-nf4", "size": (1344, 768),
                     "steps": 4, "guidance": 0.0, "max_seq": 256, "refs": 0},
    # SDXL ~7 GB, chạy tốt trên T4. IP-Adapter: gửi kèm ảnh nhân vật để vẽ cùng một nhân vật.
    "sdxl": {"type": "image", "kind": "sdxl", "repo": "stabilityai/stable-diffusion-xl-base-1.0",
             "vae": "madebyollin/sdxl-vae-fp16-fix", "ip_adapter": IP_ADAPTER, "size": (1344, 768), "steps": 30,
             "refs": 1},
    # ---- video. LTX-Video 0.9.1 (2B): nhanh, nhẹ, có image-to-video; chuyển động & độ nét tốt hơn bản 0.9.0.
    # Khung hình bội 32, số frame = 8k+1. decode_*: khử nhiễu lúc giải mã (VAE có timestep), theo khuyến nghị của LTX.
    "ltx-video-i2v": {"type": "video", "kind": "ltx-i2v", "repo": "Lightricks/LTX-Video-0.9.1", "fps": 24,
                      "size": (768, 448), "max_frames": 161, "mult": 8, "steps": 30, "guidance": 3.0,
                      "decode_timestep": 0.03, "decode_noise_scale": 0.025},
    "ltx-video": {"type": "video", "kind": "ltx", "repo": "Lightricks/LTX-Video-0.9.1", "fps": 24, "size": (768, 448),
                  "max_frames": 161, "mult": 8, "steps": 30, "guidance": 3.0,
                  "decode_timestep": 0.03, "decode_noise_scale": 0.025},
    # LTX-Video 0.9.5 (2B, cùng cỡ 0.9.1 nên vẫn vừa T4), pipeline "condition" nhận nhiều điều kiện cùng lúc như Flow:
    # ảnh đầu (khung 0) + ảnh cuối (khung cuối) = Frames to video; đoạn video trước (17 khung cuối) = Extend, giữ
    # được hướng và tốc độ chuyển động thay vì chỉ 1 khung đã nhoè. Text encoder + tokenizer lấy từ repo 0.9.1
    # (cùng T5-v1.1-XXL) nên không tải thêm. Thông số theo ví dụ của LTX: 40 bước, decode_timestep 0.05.
    "ltx-video-0.9.5-i2v": {"type": "video", "kind": "ltx-cond", "repo": "Lightricks/LTX-Video-0.9.5", "fps": 24,
                            "size": (768, 448), "max_frames": 161, "mult": 8, "steps": 40, "guidance": 3.0,
                            "decode_timestep": 0.05, "decode_noise_scale": 0.025, "end_image": True,
                            "cond_video": True},
    # Wan 2.1 1.3B: đẹp hơn nhưng chậm hơn. Số frame = 4k+1, tối đa 81 (≈5 giây).
    "wan2.1-t2v-1.3b": {"type": "video", "kind": "wan", "repo": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "fps": 16,
                        "size": (832, 480), "max_frames": 81, "mult": 4, "steps": 30},
    # ---- Wan 2.2 I2V A14B (Apache-2.0), bản chưng cất 4 bước của lightx2v: chuyển động và giữ dáng nhân vật tốt
    # hơn hẳn 5B/1.3B, nhanh vì chỉ 4 lượt transformer, không CFG. Hai "chuyên gia" 14B (nhiễu cao: bố cục/chuyển
    # động, 2 bước đầu; nhiễu thấp: chi tiết, 2 bước cuối) dạng GGUF (Q4_K_M ~9.7 GB/file với RAM 32 GB; RAM nhiều hơn
    # thì Q6_K/Q8_0 nét hơn) + UMT5-XXL nf4 (~3 GB). Card 12 GB: từng khối transformer được đưa lên GPU khi chạy
    # (group offload) nên chỉ tốn ~6–8 GB VRAM. Lịch bước giống lightx2v: shift 5, t = 1000/750/500/250, Euler.
    # Nhận ảnh đầu + ảnh cuối (Frames to video). 16 fps, tối đa 81 frame ≈ 5 giây. Tải về ~31 GB.
    "wan2.2-i2v-a14b-480p-fast": {"type": "video", "kind": "wan-i2v", "repo": WAN22_I2V_REPO, "fps": 16,
                                  "size": (832, 480), "max_frames": 81, "mult": 4, "steps": 4, "guidance": 1.0,
                                  "sigmas": [1.0, 0.75, 0.5, 0.25], "shift": 5.0, "act_gb": 3.5, "end_image": True,
                                  "min_vram": 10, "min_ram": 28,
                                  "gguf": {"repo": WAN22_DISTILL_GGUF, "by_ram": WAN22_GGUF_BY_RAM,
                                           "cls": "WanTransformer3DModel",
                                           "transformer": "high_noise_1030/wan2.2_i2v_A14b_high_noise_"
                                                          "lightx2v_4step_1030-{q}.gguf",
                                           "transformer_2": "low_noise/wan2.2_i2v_A14b_low_noise_"
                                                            "lightx2v_4step-{q}.gguf"}},
    # 720P: bản chưng cất mới (04/2026, học trên dữ liệu 720p, chi tiết hơn). Nặng gấp ~3 lần 480P → chỉ hiện khi
    # GPU ≥ 16 GB (card 12 GB không đủ chỗ cho dữ liệu trung gian của 1280×720×81).
    "wan2.2-i2v-a14b-720p-fast": {"type": "video", "kind": "wan-i2v", "repo": WAN22_I2V_REPO, "fps": 16,
                                  "size": (1280, 720), "max_frames": 81, "mult": 4, "steps": 4, "guidance": 1.0,
                                  "sigmas": [1.0, 0.75, 0.5, 0.25], "shift": 5.0, "act_gb": 8.0, "end_image": True,
                                  "min_vram": 16, "min_ram": 28,
                                  "gguf": {"repo": WAN22_DISTILL_GGUF, "by_ram": WAN22_GGUF_BY_RAM,
                                           "cls": "WanTransformer3DModel",
                                           "transformer": "high_noise_260412/wan2.2_i2v_A14b_high_noise_"
                                                          "lightx2v_4step_720p_260412-{q}.gguf",
                                           "transformer_2": "low_noise_260412/wan2.2_i2v_A14b_low_noise_"
                                                            "lightx2v_4step_720p_260412-{q}.gguf"}},
    # HunyuanVideo 1.5 I2V 480P bản chưng cất bước (8.3B, Tencent; giấy phép Tencent Hunyuan Community: không dùng ở
    # EU/UK/Hàn Quốc): mặt/nhân vật rõ, 8 bước (tối đa 12), không CFG. Card < 24 GB: transformer và text encoder
    # Qwen2.5-VL-7B nạp dạng nf4 (bitsandbytes), model CPU offload → ~6 GB VRAM, ~14 GB RAM. 24 fps, tối đa 121 frame
    # ≈ 5 giây. Độ phân giải do pipeline chọn theo tỉ lệ ảnh đầu (16:9 → 848×480). Tải về ~35 GB.
    "hunyuanvideo1.5-i2v-480p-distilled": {"type": "video", "kind": "hy15-i2v", "fps": 24, "size": (848, 480),
                                           "repo": HY15_I2V_REPO,
                                           "max_frames": 121, "mult": 4, "steps": 8, "max_steps": 12,
                                           "min_vram": 11, "min_ram": 24, "vram_full": 40,
                                           "quant_4bit": {"transformer": 24, "text_encoder": 40}},
    # Wan 2.2 TI2V 5B (image-to-video, 720P): repo ~34 GB; transformer bf16 ≈ 10 GB + UMT5-XXL ≈ 11 GB + VAE ≈ 3 GB.
    # GPU ≥ 40 GB (G4/A100/H100): để hết trên GPU; 20–40 GB (L4): chỉ đưa lên GPU phần đang chạy (chậm hơn);
    # 11–20 GB (card 12/16 GB): text encoder nf4 + đưa từng khối transformer lên GPU khi chạy (group offload).
    # Không có bộ mã hoá ảnh CLIP: ảnh đầu đi thẳng vào latent (expand_timesteps). VAE mới nén 16×16×4 nên ra thẳng
    # 1280×704. 24 fps, 121 frame ≈ 5 giây. Thông số theo Wan: guidance 5, flow_shift 5 (có sẵn trong repo), 50 bước.
    "wan2.2-ti2v-5b": {"type": "video", "kind": "wan-i2v", "repo": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "fps": 24,
                       "size": (1280, 704), "max_frames": 121, "mult": 4, "steps": 40, "guidance": 5.0,
                       "min_vram": 11, "min_ram": 20, "vram_full": 40, "vram_group": 20},
    # Wan 2.1 image-to-video 14B, 480P: nặng (repo ~90 GB; transformer bf16 ≈ 33 GB + UMT5 ≈ 11 GB), chỉ tải khi chọn.
    # 16 fps, 81 frame ≈ 5 giây. Thông số theo Wan: 40 bước, guidance 5, flow_shift 3 cho 480P.
    "wan2.1-i2v-14b-480p": {"type": "video", "kind": "wan-i2v", "repo": WAN_I2V_REPO, "fps": 16, "size": (832, 480),
                            "max_frames": 81, "mult": 4, "steps": 40, "guidance": 5.0, "flow_shift": 3.0,
                            "clip_encoder": True, "min_vram": 38, "vram_full": 70},
    # Bản nhanh: LoRA chưng cất lightx2v (4 bước, không CFG) → ít hơn ~20 lần lượt chạy transformer so với bản trên.
    "wan2.1-i2v-14b-480p-fast": {"type": "video", "kind": "wan-i2v", "repo": WAN_I2V_REPO, "fps": 16,
                                 "size": (832, 480), "max_frames": 81, "mult": 4, "steps": 4, "guidance": 1.0,
                                 "flow_shift": 5.0, "clip_encoder": True, "min_vram": 38, "vram_full": 70,
                                 "lora": WAN_FAST_LORA},
    # Wan 2.1 FLF2V 14B 720P: bản Wan học riêng cho ảnh đầu + ảnh cuối (Frames to video). Nặng như bản I2V 14B
    # (chỉ tải khi chọn), 1280×720, 16 fps, 81 frame ≈ 5 giây; chậm: 30 bước mặc định, guidance 5.5 theo diffusers.
    "wan2.1-flf2v-14b-720p": {"type": "video", "kind": "wan-i2v", "repo": "Wan-AI/Wan2.1-FLF2V-14B-720P-diffusers",
                              "fps": 16, "size": (1280, 720), "max_frames": 81, "mult": 4, "steps": 30,
                              "guidance": 5.5, "clip_encoder": True, "min_vram": 38, "vram_full": 70,
                              "end_image": True},
}
COND_FRAMES = 17  # số khung cuối của đoạn trước dùng để nối dài (LTX cần 8k+1 khung)
IMAGE_NEGATIVE = ("text, letters, words, watermark, signature, caption, speech bubble, blurry, lowres, jpeg artifacts, "
                  "deformed, extra limbs, extra heads, photo, photorealistic, 3d render")
EXT = {"image": ".png", "video": ".mp4"}
DTYPES = {"fp16": "float16", "bf16": "bfloat16", "fp32": "float32"}
LTX_NEGATIVE = "worst quality, inconsistent motion, blurry, jittery, distorted, deformed, morphing, static, frozen"
# prompt loại trừ của Wan (bản dịch từ repo Wan), bỏ "style, paintings" để không chống lại nét hoạt hình của ảnh đầu
WAN_NEGATIVE = ("bright tones, overexposed, static, blurred details, subtitles, overall gray, worst quality, low quality, "
                "JPEG compression residue, ugly, incomplete, extra fingers, poorly drawn hands, poorly drawn faces, "
                "deformed, disfigured, misshapen limbs, fused fingers, still picture, messy background, three legs, "
                "many people in the background, walking backwards")
SHARED_T5 = {"repo": "Lightricks/LTX-Video-0.9.1", "subfolder": "text_encoder"}  # T5-v1.1-XXL cho cả FLUX lẫn LTX

JOBS: dict[str, dict] = {}
Q: "queue.Queue[str]" = queue.Queue()
STATE = {"current": None}


def ram_gb() -> float:
    try:
        import psutil  # có sẵn khi đã cài accelerate
        return round(psutil.virtual_memory().total / 1024 ** 3, 1)
    except Exception:
        return 0.0


# ---------------------------------------------------------------- giới hạn tải / nhiệt độ GPU
class Throttle:
    """Giữ tải GPU trong khoảng min_load–max_load % (mặc định 70–85 %) và dưới max_temp °C, thay vì 100 % liên tục.

    Nghỉ NGẮN và DÀY: đo thời gian bận của từng khối transformer (Wan 14B có 40 khối, mỗi khối vài trăm ms trên card
    12 GB) rồi nghỉ ngay một quãng tỉ lệ thuận. Nếu chỉ nghỉ sau cả lượt transformer (20–60 giây với Wan 14B) thì đồng hồ
    tải GPU (Task Manager, Afterburner) thấy 100 % suốt nhiều giây rồi tụt về 0 %, card vẫn nóng như chạy hết sức.
      thời gian nghỉ = thời gian bận × hệ số. Nhắm tải ≈ giữa khoảng, hơi lệch lên (70–85 → 80 %): hệ số ban đầu
      = 100/80 − 1 = 0,25 (nghỉ 0,25 s sau mỗi 1 s bận).
    Vòng điều chỉnh: một luồng riêng đọc % tải GPU thật (NVML) 4 lần/giây, lấy trung bình trượt ~3 giây; mỗi 2 giây
    chỉnh hệ số theo độ lệch so với mức nhắm (tải cao → nghỉ nhiều hơn, thấp → nghỉ ít hơn). Nhờ vậy vẫn giữ đúng khoảng khi phần
    "bận" có cả thời gian chép dữ liệu RAM ↔ VRAM (card 12 GB phải đưa từng khối lên GPU) mà GPU không thật sự tính.
    Không đọc được cảm biến: giữ hệ số ban đầu (tải trung bình ≈ max_load).
    Nhiệt độ: trước mỗi khối, GPU > max_temp °C thì dừng tới khi ≤ max_temp − 3 (tối đa 10 phút mỗi lần). Đọc bằng
    pynvml (gói nvidia-ml-py), không có thì nvidia-smi, không có nữa thì bỏ qua.
    Dùng hook forward của PyTorch nên chạy với mọi pipeline (HunyuanVideo 1.5 không có callback), tính cả CFG (2 lượt
    mỗi bước) và lúc giải mã VAE (VAE gọi decoder theo từng khung / từng mảnh)."""

    DENOISERS = ("transformer", "transformer_2", "unet")
    MIN_BLOCKS = 4          # ModuleList từ chừng này phần tử trở lên = chuỗi khối transformer → nghỉ xen sau mỗi khối
    MIN_SLEEP = 0.005       # gom các quãng nghỉ quá ngắn lại (đồng hồ ngủ của Windows không chính xác dưới vài ms)
    MAX_FACTOR = 3.0        # nghỉ tối đa gấp 3 thời gian bận (tải ≈ 25 %)

    def __init__(self, max_load: float = 85, max_temp: float = 83, sensors: bool = True, min_load: float = 70):
        self.max_load = max(10.0, min(100.0, float(max_load or 100)))
        self.min_load = max(0.0, min(self.max_load - 5.0, float(min_load or 0))) if self.max_load < 100 else 0.0
        self.max_temp = float(max_temp or 0)
        self.sensors = sensors
        self.vram_fraction: float | None = None
        # mức tải nhắm tới: cách mép trên 5 % (đồng hồ tải dao động ± vài % quanh mức trung bình)
        self.setpoint = max(self.min_load, self.max_load - 5.0) if self.max_load < 100 else 100.0
        self.base = 100.0 / self.setpoint - 1.0  # hệ số nghỉ ban đầu (vòng điều chỉnh sửa dần)
        self.factor = self.base
        self.paused = 0.0  # tổng số giây đã nghỉ (giới hạn tải + chờ nguội)
        self.cooling = False
        self.util_avg: float | None = None  # % tải GPU trung bình trượt ~3 giây (đo thật)
        self.report = None  # hàm(n): báo tiến độ theo số lượt transformer (pipeline không có callback)
        self._calls = 0
        self._owed = 0.0  # quãng nghỉ còn nợ (gom các quãng < MIN_SLEEP)
        self._t0: dict[int, float] = {}
        self._nvml = None
        self._src = None  # "nvml" | "nvidia-smi" | "" (không đọc được)
        self._cache: tuple[float, int | None, int | None] = (0.0, None, None)
        self._stop: threading.Event | None = None

    # ---- cảm biến
    def _read(self) -> tuple[int | None, int | None]:
        """(nhiệt độ °C, % tải GPU) hoặc None nếu không đọc được."""
        if not self.sensors or self._src == "":
            return None, None
        if self._src in (None, "nvml"):
            try:
                import pynvml
                if self._nvml is None:
                    pynvml.nvmlInit()
                    self._nvml = pynvml.nvmlDeviceGetHandleByIndex(0)
                temp = int(pynvml.nvmlDeviceGetTemperature(self._nvml, pynvml.NVML_TEMPERATURE_GPU))
                util = int(pynvml.nvmlDeviceGetUtilizationRates(self._nvml).gpu)
                self._src = "nvml"
                return temp, util
            except Exception:
                if self._src == "nvml":
                    return None, None
        try:
            import subprocess
            r = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu",
                                "--format=csv,noheader,nounits", "-i", "0"], capture_output=True, text=True, timeout=5,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            temp, util = (int(float(x)) for x in r.stdout.strip().splitlines()[0].split(","))
            self._src = "nvidia-smi"
            return temp, util
        except Exception:
            self._src = ""
            return None, None

    def sample(self, max_age: float = 2.0) -> tuple[int | None, int | None]:
        t, temp, util = self._cache
        if time.time() - t > max_age:
            temp, util = self._read()
            self._cache = (time.time(), temp, util)
        return temp, util

    def info(self) -> dict:
        temp, util = self.sample()
        return {"max_load": self.max_load, "min_load": self.min_load or None, "target_load": self.setpoint,
                "max_temp": self.max_temp or None,
                "vram_fraction": self.vram_fraction, "temp_c": temp, "gpu_util": util,
                "gpu_util_avg": None if self.util_avg is None else round(self.util_avg),
                "pause_factor": round(self.factor, 3), "sensor": self._src or None, "cooling": self.cooling,
                "paused_s": round(self.paused)}

    # ---- vòng điều chỉnh theo tải đo thật
    def _adjust(self, util: float):
        """Một lần chỉnh hệ số nghỉ theo độ lệch của tải trung bình so với mức nhắm (gọi mỗi ~2 giây). Lệch 5 % →
        hệ số đổi ~0,05 × (1 + hệ số): đủ nhanh để bám theo khi đổi model / giải mã VAE, không giật."""
        err = util - self.setpoint
        step = max(-0.08, min(0.08, 0.01 * err * (1.0 + self.factor)))  # chỉnh từng chút: không vọt lên / tụt xuống
        self.factor = max(0.0, min(self.MAX_FACTOR, self.factor + step))

    def _sampler(self, stop: threading.Event):
        period = 0.25 if self._src != "nvidia-smi" else 1.0  # nvidia-smi là tiến trình riêng: đọc thưa hơn
        alpha = period / 3.0
        start = last_adjust = time.time()
        self.util_avg = None
        while not stop.wait(period):
            _, util = self.sample(max_age=0)
            if util is None:
                return  # không có cảm biến: giữ hệ số ban đầu
            if self.cooling:
                continue  # đang chờ nguội (GPU ~0 %): không tính, kẻo hệ số tụt rồi vọt lên 100 % khi chạy lại
            if time.time() - start < 3.0:
                continue  # 3 giây đầu: model còn nạp / mã hoá prompt, tải chưa phản ánh lúc chạy đều
            self.util_avg = util if self.util_avg is None else self.util_avg + alpha * (util - self.util_avg)
            if time.time() - last_adjust >= 2.0 and time.time() - start >= 5.0:
                last_adjust = time.time()
                self._adjust(self.util_avg)

    # ---- giới hạn
    def wait_cool(self):
        if not self.max_temp:
            return
        temp, _ = self.sample()
        if temp is None or temp <= self.max_temp:
            return
        self.cooling, start = True, time.time()
        print(f"[throttle] GPU {temp}°C > {self.max_temp:g}°C: tạm dừng cho nguội", flush=True)
        try:
            while temp is not None and temp > self.max_temp - 3 and time.time() - start < 600:
                time.sleep(2)
                temp, _ = self.sample(max_age=0)
        finally:
            self.cooling = False
            self.paused += time.time() - start

    def after(self, busy: float):
        """Vừa chạy GPU liên tục `busy` giây → nghỉ busy × hệ số (gom quãng quá ngắn, tối đa 60 giây mỗi lần)."""
        if self.max_load >= 100 or busy <= 0:
            return
        self._owed = min(self._owed + busy * self.factor, 60.0)
        if self._owed < self.MIN_SLEEP:
            return
        t = time.perf_counter()
        time.sleep(self._owed)
        slept = time.perf_counter() - t
        self._owed = max(0.0, self._owed - slept)
        self.paused += slept

    # ---- gắn vào pipeline
    def attach(self, pipe):
        import torch
        sync = torch.cuda.synchronize if torch.cuda.is_available() else (lambda: None)

        def timed(m):
            def pre(mod, args):
                self.wait_cool()
                sync()
                self._t0[id(mod)] = time.perf_counter()

            def post(mod, args, out):
                sync()
                self.after(time.perf_counter() - self._t0.pop(id(mod), time.perf_counter()))
            m.register_forward_pre_hook(pre)
            m.register_forward_hook(post)

        def counted(m):
            def post(mod, args, out):
                self._calls += 1
                if self.report:
                    self.report(self._calls)
            m.register_forward_hook(post)

        for name in self.DENOISERS:
            m = getattr(pipe, name, None)
            if not isinstance(m, torch.nn.Module):
                continue
            blocks = [b for c in m.children() if isinstance(c, torch.nn.ModuleList) and len(c) >= self.MIN_BLOCKS
                      for b in c]
            for b in blocks:  # nghỉ xen sau từng khối → tải đều
                timed(b)
            if not blocks:  # model không chia khối (UNet SDXL: vài khối lớn, mỗi lượt < 0,5 s) → nghỉ sau cả lượt
                timed(m)
            counted(m)
        decoder = getattr(getattr(pipe, "vae", None), "decoder", None)
        if isinstance(decoder, torch.nn.Module):
            timed(decoder)

    @contextlib.contextmanager
    def job(self, report=None):
        """Trong lúc chạy một việc: đếm lượt transformer để báo tiến độ, bật luồng đo tải để tự chỉnh hệ số nghỉ."""
        self._calls, self.report, self._owed = 0, report, 0.0
        stop = threading.Event()
        if self.sensors and self.max_load < 100 and self.sample(max_age=0)[1] is not None:
            threading.Thread(target=self._sampler, args=(stop,), daemon=True).start()
        try:
            yield
        finally:
            stop.set()
            self.report = None


# ---------------------------------------------------------------- mô hình
class Engine:
    def __init__(self, dry_run: bool, offload: str, lowmem: str = "auto", throttle: Throttle | None = None,
                 vram_fraction: float = 0.0, gguf_quant: str = "auto"):
        self.dry_run, self.offload, self.lowmem_opt = dry_run, offload, lowmem
        self.name, self.pipe, self.prefer = None, None, None
        self.t5 = None  # T5-XXL 4-bit dùng chung, giữ lại khi đổi model (FLUX ↔ LTX) để khỏi nạp lại
        self.auto_dtype: dict[str, str] = {}  # model bị tràn số ở fp16 (ra ảnh/video đen) → tự chuyển bf16
        self.throttle = throttle or Throttle(100, 0, sensors=False)
        self.gguf_quant = gguf_quant
        self.vram_fraction = 0.0
        if not dry_run and 0 < vram_fraction < 1:
            import torch
            if torch.cuda.is_available():  # PyTorch không cấp quá phần này của VRAM (chừa cho Windows, trình duyệt…)
                torch.cuda.set_per_process_memory_fraction(vram_fraction, 0)
                self.vram_fraction = self.throttle.vram_fraction = vram_fraction

    # ---------- thông tin máy
    def gpu_info(self) -> tuple[str, float]:
        """Tên GPU và số GB VRAM được dùng (đã nhân --vram-fraction)."""
        if self.dry_run:
            return "dry-run (không dùng GPU)", 0.0
        import torch
        if not torch.cuda.is_available():
            return "KHÔNG có GPU CUDA", 0.0
        p = torch.cuda.get_device_properties(0)
        return p.name, round(p.total_memory / 1024 ** 3 * (self.vram_fraction or 1.0), 1)

    def fits(self, cfg: dict, vram: float, ram: float) -> bool:
        """Model có chạy được trên máy này không (để /health chỉ liệt kê model dùng được)."""
        if self.dry_run:
            return True
        return vram >= cfg.get("min_vram", 0) and (ram <= 0 or ram >= cfg.get("min_ram", 0))

    def device_dtype(self, prefer: str | None = None):
        """prefer = "fp16" | "bf16" | "fp32" (job gửi kèm "dtype") để thử kiểu số khác mà không phải chạy lại notebook."""
        import torch
        if not torch.cuda.is_available():
            return "cpu", torch.float32
        if prefer in DTYPES:
            return "cuda", getattr(torch, DTYPES[prefer])
        major, _ = torch.cuda.get_device_capability(0)
        # T4 (Colab miễn phí) là đời 7.5: không có bf16 thật, dùng fp16. Ampere trở lên (≥ 8.0) dùng bf16.
        return "cuda", (torch.bfloat16 if major >= 8 else torch.float16)

    def lowmem(self) -> bool:
        """RAM ít (Colab miễn phí ~12.7 GB): nạp text encoder của model video dạng 4-bit thẳng lên GPU."""
        if self.lowmem_opt != "auto":
            return self.lowmem_opt == "on"
        return 0 < ram_gb() < 24

    # ---------- nạp / gỡ model
    def unload(self):
        if self.pipe is not None:
            del self.pipe
            self.pipe, self.name = None, None
            _free_gpu()

    def shared_t5(self, progress):
        """T5-v1.1-XXL 4-bit, tính toán fp32 (~3 GB VRAM). fp32 vì T5 chạy fp16 bị tràn số (hay gặp trên T4) làm
        model hiểu sai prompt. Nạp một lần, FLUX và LTX dùng chung."""
        if self.t5 is None:
            progress("nạp text encoder T5-XXL 4-bit (dùng chung cho FLUX và LTX)")
            self.t5 = _load_t5_4bit(SHARED_T5["repo"], SHARED_T5["subfolder"])
        return self.t5

    def drop_t5(self):
        if self.t5 is not None:
            self.t5 = None
            _free_gpu()

    def load(self, name: str, progress, prefer: str | None = None):
        key = f"{name}|{prefer}" if prefer in DTYPES else name
        if self.name == key:
            return
        self.unload()
        cfg = MODELS[name]
        self.prefer = prefer if prefer in DTYPES else None
        progress(f"đang nạp {name} (lần đầu phải tải model về, có thể mất 5–20 phút)")
        if cfg["kind"] == "flux":
            self.pipe = self._load_flux(cfg, progress)
        elif cfg["kind"] in ("zimage", "flux2"):
            self.pipe = self._load_dit_image(cfg, progress)
        elif cfg["kind"] == "hy15-i2v":
            self.pipe = self._load_hunyuan15(cfg, progress)
        else:
            self.pipe = self._load_image(cfg, progress) if cfg["type"] == "image" else self._load_video(cfg, progress)
        self.throttle.attach(self.pipe)
        self.name = key
        progress(f"đã nạp {name}")

    # ---------- đặt model lên GPU vừa với VRAM
    def _place(self, pipe, vram: float, full_at: float, group_below: float, progress) -> str:
        """vram ≥ full_at: để hết trên GPU (nhanh nhất). vram < group_below: transformer chỉ đưa từng khối lên GPU khi
        chạy (group offload, VRAM ~ dữ liệu trung gian + 1 khối), phần còn lại (text encoder đã 4-bit, VAE) nằm hẳn
        trên GPU. Còn lại: model CPU offload (mỗi lúc chỉ một model con trên GPU)."""
        import torch
        if vram >= full_at:
            pipe.to("cuda")
            mode = "gpu"
        elif vram < group_below:
            for n in ("transformer", "transformer_2"):
                m = getattr(pipe, n, None)
                if m is not None:
                    m.enable_group_offload(onload_device=torch.device("cuda"), offload_device=torch.device("cpu"),
                                           offload_type="block_level", num_blocks_per_group=1)
            pipe.to("cuda")  # bỏ qua transformer đã group offload
            mode = "group"
        else:
            pipe.enable_model_cpu_offload()
            mode = "model"
        if mode != "gpu":
            try:
                pipe.vae.enable_tiling()  # giải mã video/ảnh lớn từng mảnh cho vừa VRAM
            except Exception:
                pass
        progress({"gpu": "để hết trên GPU", "group": "đưa từng khối transformer lên GPU khi chạy (group offload)",
                  "model": "model CPU offload"}[mode])
        pipe.set_progress_bar_config(disable=True)
        return mode

    def _gguf(self, cfg) -> tuple[str, float]:
        """Mức lượng tử hoá GGUF: cố định theo model, theo --gguf-quant, hoặc theo RAM (2 transformer nằm trong RAM)."""
        g = cfg["gguf"]
        if g.get("quant"):
            return g["quant"], 0.0
        table = g.get("by_ram") or [(0, "Q4_K_M", 10.0)]
        if self.gguf_quant and self.gguf_quant != "auto":
            return self.gguf_quant, next((gb for _, q, gb in table if q == self.gguf_quant), 12.0)
        ram = ram_gb() or 32
        return next(((q, gb) for need, q, gb in table if ram >= need), table[-1][1:])

    def _gguf_transformer(self, cfg, part: str, dtype, progress):
        """Transformer GGUF (city96/llama.cpp) → diffusers, tính toán ở dtype; config lấy từ repo diffusers gốc."""
        import diffusers
        from diffusers import GGUFQuantizationConfig
        from huggingface_hub import hf_hub_download
        g, (q, _) = cfg["gguf"], self._gguf(cfg)
        fname = g[part].format(q=q)
        progress(f"tải/nạp {part} GGUF {q} ({g['repo']}/{fname})")
        path = hf_hub_download(g["repo"], fname)
        model_cls = getattr(diffusers, g["cls"])
        return model_cls.from_single_file(path, quantization_config=GGUFQuantizationConfig(compute_dtype=dtype),
                                          config=cfg["repo"], subfolder=part, torch_dtype=dtype)

    def _load_dit_image(self, cfg, progress):
        """Z-Image-Turbo (transformer GGUF) và FLUX.2 klein 4B: text encoder Qwen3-4B bf16 (~8 GB)."""
        device, dtype = self.device_dtype(self.prefer)
        _, vram = self.gpu_info()
        if device != "cuda" or vram < cfg.get("min_vram", 0):
            raise RuntimeError(f"Model này cần GPU NVIDIA ≥ {cfg.get('min_vram', 0)} GB VRAM; máy này có {vram} GB.")
        self.drop_t5()
        kw = {}
        if cfg.get("gguf"):
            kw["transformer"] = self._gguf_transformer(cfg, "transformer", dtype, progress)
        if cfg["kind"] == "zimage":
            from diffusers import ZImagePipeline as Pipe
        else:
            from diffusers import Flux2KleinPipeline as Pipe
        pipe = Pipe.from_pretrained(cfg["repo"], torch_dtype=dtype, **kw)
        self._place(pipe, vram, cfg.get("vram_full", 24), 0, progress)
        return pipe

    def _load_hunyuan15(self, cfg, progress):
        """HunyuanVideo 1.5 I2V: card nhỏ thì transformer (8.3B) và text encoder Qwen2.5-VL-7B nạp dạng nf4."""
        from diffusers import HunyuanVideo15ImageToVideoPipeline
        from diffusers.quantizers import PipelineQuantizationConfig
        device, dtype = self.device_dtype(self.prefer)
        _, vram = self.gpu_info()
        if device != "cuda" or vram < cfg["min_vram"]:
            raise RuntimeError(f"HunyuanVideo 1.5 cần GPU ≥ {cfg['min_vram']} GB VRAM; máy này có {vram} GB.")
        self.drop_t5()
        quant = [k for k, below in cfg.get("quant_4bit", {}).items() if vram < below]
        kw = {}
        if quant:
            progress(f"nạp {', '.join(quant)} dạng 4-bit nf4 cho vừa {vram} GB VRAM")
            kw["quantization_config"] = PipelineQuantizationConfig(
                quant_backend="bitsandbytes_4bit", components_to_quantize=quant,
                quant_kwargs={"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": dtype})
        pipe = HunyuanVideo15ImageToVideoPipeline.from_pretrained(cfg["repo"], torch_dtype=dtype, **kw)
        self._place(pipe, vram, cfg.get("vram_full", 40), 0, progress)
        return pipe

    def _load_flux(self, cfg, progress):
        """FLUX.1-schnell nf4: transformer 4-bit (~6.7 GB) + T5 dùng chung (~3 GB) + CLIP + VAE ≈ 10 GB, vừa T4."""
        import bitsandbytes as bnb
        from diffusers import FluxPipeline, FluxTransformer2DModel
        device, dtype = self.device_dtype(self.prefer)
        if device != "cuda":
            raise RuntimeError("FLUX 4-bit cần GPU NVIDIA (CUDA).")
        t5 = self.shared_t5(progress)
        progress("nạp FLUX.1-schnell 4-bit")
        transformer = FluxTransformer2DModel.from_pretrained(cfg["repo"], subfolder="transformer", torch_dtype=dtype)
        for m in transformer.modules():  # repo lưu kiểu tính bf16; T4 không có bf16 thật → tính theo dtype của máy
            if isinstance(m, bnb.nn.Linear4bit):
                m.compute_dtype = dtype
        pipe = FluxPipeline.from_pretrained(cfg["repo"], transformer=transformer, text_encoder_2=t5, torch_dtype=dtype)
        pipe.text_encoder.to(device)
        pipe.vae.to(device)
        pipe.set_progress_bar_config(disable=True)
        return pipe

    def _load_image(self, cfg, progress):
        from diffusers import AutoencoderKL, StableDiffusionXLPipeline
        device, dtype = self.device_dtype(self.prefer)
        kw = {}
        if cfg.get("vae"):  # VAE gốc của SDXL ra ảnh đen khi chạy fp16 → dùng bản sửa
            kw["vae"] = AutoencoderKL.from_pretrained(cfg["vae"], torch_dtype=dtype)
        ip = cfg.get("ip_adapter")
        if ip:
            from transformers import CLIPVisionModelWithProjection
            kw["image_encoder"] = CLIPVisionModelWithProjection.from_pretrained(ip["repo"], subfolder=ip["encoder"],
                                                                                torch_dtype=dtype)
        if device == "cuda":
            kw["variant"] = "fp16"  # tải bản fp16 (~7 GB thay vì ~14 GB)
        pipe = StableDiffusionXLPipeline.from_pretrained(cfg["repo"], torch_dtype=dtype, use_safetensors=True, **kw)
        if ip:
            progress("nạp IP-Adapter (giữ nhân vật theo ảnh tham chiếu)")
            pipe.load_ip_adapter(ip["repo"], subfolder=ip["subfolder"], weight_name=ip["weight"])
        pipe.to(device)
        pipe.set_progress_bar_config(disable=True)
        return pipe

    def _load_wan_i2v(self, cfg, progress):
        """Wan image-to-video (2.2 I2V A14B GGUF, 2.2 TI2V 5B, 2.1 I2V 14B). VAE (và bộ mã hoá ảnh CLIP của 2.1 14B)
        chạy fp32 theo hướng dẫn của Wan/diffusers, còn lại bf16. GPU ≥ vram_full: để hết trên GPU; nhỏ hơn: chỉ đưa
        lên GPU phần đang chạy (cần RAM nhiều, chậm hơn); card nhỏ: group offload (xem _place)."""
        import torch
        from diffusers import AutoencoderKLWan, UniPCMultistepScheduler, WanImageToVideoPipeline
        device, dtype = self.device_dtype(self.prefer)
        _, vram = self.gpu_info()
        repo = cfg["repo"]
        name = repo.split("/")[-1].removesuffix("-Diffusers")
        if device != "cuda" or vram < cfg["min_vram"]:
            raise RuntimeError(f"{name} cần GPU ≥ {cfg['min_vram']} GB VRAM; máy này có {vram} GB. "
                               "Trên T4 hãy dùng ltx-video-i2v.")
        self.drop_t5()  # Wan dùng UMT5 riêng
        progress(f"nạp {name} (lần đầu phải tải model về; mỗi lần nạp đổi trọng số sang bf16, vài phút)")
        kw = {"vae": AutoencoderKLWan.from_pretrained(repo, subfolder="vae", torch_dtype=torch.float32)}
        if cfg.get("clip_encoder"):  # chỉ Wan 2.1 I2V dùng CLIP; Wan 2.2 TI2V đưa ảnh đầu thẳng vào latent
            from transformers import CLIPVisionModel
            kw["image_encoder"] = CLIPVisionModel.from_pretrained(repo, subfolder="image_encoder",
                                                                  torch_dtype=torch.float32)
        full_at, group_below = cfg.get("vram_full", 10 ** 6), cfg.get("vram_group", 0)
        if cfg.get("gguf"):  # Wan 2.2 A14B: 2 transformer GGUF (nhiễu cao + nhiễu thấp), không tải bản bf16 ~57 GB
            for part in ("transformer", "transformer_2"):
                kw[part] = self._gguf_transformer(cfg, part, dtype, progress)
            gb = self._gguf(cfg)[1]
            full_at = 2 * gb + 12 + cfg.get("act_gb", 4) + 2  # 2 transformer + UMT5 bf16 + dữ liệu trung gian
            group_below = gb + cfg.get("act_gb", 4) + 2  # 1 transformer + dữ liệu trung gian không vừa → group offload
        ram = ram_gb()
        if vram < 20 or 0 < ram < 48 or (cfg.get("gguf") and vram < full_at):
            # UMT5-XXL bf16 ~11 GB không vừa card nhỏ / chiếm RAM cần cho transformer → nf4 (~3 GB) nằm trên GPU
            progress("nạp text encoder UMT5-XXL 4-bit nf4")
            kw["text_encoder"] = _load_t5_4bit(repo, "text_encoder", compute=dtype, umt5=True)
        pipe = WanImageToVideoPipeline.from_pretrained(repo, torch_dtype=dtype, **kw)
        if cfg.get("sigmas"):  # bản chưng cất: lịch bước cố định như lightx2v
            pipe.scheduler = _fixed_sigma_scheduler(cfg["sigmas"], cfg.get("shift", 5.0))
        elif cfg.get("flow_shift"):  # không ghi thì dùng flow_shift có sẵn trong repo
            pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=cfg["flow_shift"])
        full = vram >= full_at
        if full:
            pipe.to(device)  # trước khi nạp LoRA: gộp LoRA trên GPU nhanh hơn trên CPU
        lora = cfg.get("lora")
        if lora:
            progress("nạp LoRA tăng tốc lightx2v (4 bước)")
            pipe.load_lora_weights(lora["repo"], weight_name=lora["file"], adapter_name="fast")
            pipe.set_adapters(["fast"], adapter_weights=[float(lora.get("scale", 1.0))])
            pipe.fuse_lora()  # gộp hẳn vào trọng số: mỗi bước không phải tính thêm LoRA
            pipe.unload_lora_weights()
        if not full:
            self._place(pipe, vram, full_at, group_below, progress)
        pipe.set_progress_bar_config(disable=True)
        return pipe

    def _load_video(self, cfg, progress):
        import torch
        device, dtype = self.device_dtype(self.prefer)
        kind = cfg["kind"]
        if kind == "wan-i2v":
            return self._load_wan_i2v(cfg, progress)
        if kind == "wan":
            from diffusers import AutoencoderKLWan, WanPipeline as Pipe
            from transformers import UMT5EncoderModel as TextEncoder
        else:
            from diffusers import LTXConditionPipeline, LTXImageToVideoPipeline, LTXPipeline
            from transformers import T5EncoderModel as TextEncoder
            Pipe = {"ltx-i2v": LTXImageToVideoPipeline, "ltx-cond": LTXConditionPipeline}.get(kind, LTXPipeline)
        kw = {}
        if kind == "wan":
            kw["vae"] = AutoencoderKLWan.from_pretrained(cfg["repo"], subfolder="vae", torch_dtype=torch.float32)
        else:  # mọi bản LTX dùng cùng T5-v1.1-XXL: lấy tokenizer/text encoder từ một repo, khỏi tải lại
            kw["tokenizer"] = _t5_tokenizer(SHARED_T5["repo"], progress)
        lowmem = device == "cuda" and self.lowmem()
        if lowmem and kind != "wan":
            # Text encoder (T5-XXL ~9.5 GB) là phần nặng nhất: dùng bản 4-bit dùng chung đã nằm trên GPU.
            kw["text_encoder"] = self.shared_t5(progress)
        elif kind == "ltx-cond":  # repo 0.9.5 kèm T5 riêng (giống hệt bản của 0.9.1) → dùng bản đã tải
            kw["text_encoder"] = TextEncoder.from_pretrained(SHARED_T5["repo"], subfolder=SHARED_T5["subfolder"],
                                                             torch_dtype=dtype)
        elif lowmem:
            from transformers import BitsAndBytesConfig
            progress("nạp text encoder 4-bit lên GPU (chế độ tiết kiệm RAM)")
            kw["text_encoder"] = TextEncoder.from_pretrained(
                cfg["repo"], subfolder="text_encoder", torch_dtype=dtype, device_map={"": 0},
                quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_compute_dtype=dtype))
        if kw.get("text_encoder") is not self.t5:
            self.drop_t5()  # model này tự nạp text encoder riêng → trả VRAM của T5 dùng chung
        pipe = Pipe.from_pretrained(cfg["repo"], torch_dtype=dtype, **kw)
        if lowmem:
            pipe.transformer.to(device)
            pipe.vae.to(device)
        elif device == "cuda" and self.offload == "model":
            pipe.enable_model_cpu_offload()
        elif device == "cuda" and self.offload == "sequential":
            pipe.enable_sequential_cpu_offload()
        else:
            pipe.to(device)
        try:
            pipe.vae.enable_tiling()
        except Exception:
            pass
        pipe.set_progress_bar_config(disable=True)
        return pipe

    # ---------- chạy việc
    def run(self, job: dict, out: Path, progress):
        cfg = MODELS[job["model"]]
        w, h = cfg["size"]
        if job.get("aspect_ratio") == "9:16":
            w, h = h, w
        elif job.get("aspect_ratio") == "1:1":
            w = h = 1024 if cfg["type"] == "image" else 512
        steps = int(job.get("steps") or cfg["steps"])
        if cfg.get("sigmas"):  # model chưng cất: số bước cố định (app cũ có thể gửi 30–40 bước)
            steps = len(cfg["sigmas"])
        elif cfg.get("max_steps") and steps > cfg["max_steps"]:
            steps = cfg["steps"]
        if cfg["type"] == "image":
            if self.dry_run:
                return self._dry_image(job, out, w, h, progress)

            def work(prefer):
                self.load(job["model"], progress, prefer)
                return self._run_image(job, cfg, out, w, h, steps, progress)
        else:
            seconds = float(job.get("duration", 5))
            mult, fps = cfg["mult"], cfg["fps"]
            frames = min(cfg["max_frames"], mult * max(1, round(fps * seconds / mult)) + 1)
            extend = bool(cfg.get("cond_video") and job.get("cond_video_b64"))
            if extend:
                # nối dài: video ra gồm cả 17 khung điều kiện ở đầu (sẽ bỏ bớt) → tạo thêm cho đủ thời lượng mới
                frames = min(cfg["max_frames"], frames + COND_FRAMES - 1)
            if self.dry_run:
                drop = COND_FRAMES - 1 if extend else 0
                return self._dry_video(job, out, w, h, frames - drop, fps, progress)

            def work(prefer):
                return self._run_video(job, cfg, out, w, h, frames, fps, steps, progress, prefer)
        prefer = job.get("dtype") or self.auto_dtype.get(job["model"])
        try:
            return work(prefer)
        except BlankOutput:
            if prefer or self.device_dtype()[1] != _torch_dtype("fp16"):
                raise
            # fp16 tràn số (hay gặp trên T4): nạp lại bf16 (T4 chạy giả lập, chậm hơn nhưng không tràn) rồi tạo lại;
            # các việc sau của model này dùng luôn bf16.
            progress("fp16 bị tràn số → nạp lại model ở bf16 và tạo lại")
            self.auto_dtype[job["model"]] = "bf16"
            return work("bf16")

    def _run_video(self, job, cfg, out, w, h, frames, fps, steps, progress, prefer):
        self.load(job["model"], progress, prefer)
        from diffusers.utils import export_to_video
        negative = job.get("negative_prompt", "")
        model_negative = LTX_NEGATIVE if cfg["kind"].startswith("ltx") else WAN_NEGATIVE if cfg["kind"] == "wan-i2v" else ""
        if model_negative:  # prompt loại trừ model khuyên dùng: chống rung, chống biến dạng
            negative = ", ".join(x for x in (model_negative, negative) if x)
        kwargs = dict(prompt=job["prompt"], negative_prompt=negative, width=w, height=h,
                      num_frames=frames, num_inference_steps=steps)
        guidance = job.get("guidance") or cfg.get("guidance") or (5.0 if cfg["kind"] == "wan" else None)
        if cfg.get("sigmas"):  # bản chưng cất học không CFG: guidance khác 1 làm hỏng ảnh và chậm gấp đôi
            guidance = cfg.get("guidance", 1.0)
        if guidance:
            kwargs["guidance_scale"] = float(guidance)
        # số token prompt LTX đọc: diffusers mặc định 128, bản gốc của LTX dùng 256 → app gửi max_seq (64..512)
        max_seq = max(64, min(512, int(job.get("max_seq") or (256 if cfg["kind"] == "ltx-cond" else 128))))
        if cfg["kind"].startswith("ltx"):
            kwargs["max_sequence_length"] = max_seq
        if self.t5 is not None and getattr(self.pipe, "text_encoder", None) is self.t5:
            # T5 dùng chung chạy fp32; pipeline LTX sẽ đưa thẳng kết quả fp32 vào transformer fp16 → tự mã hoá
            # prompt trước rồi ép về kiểu số của transformer.
            import torch
            cfg_on = float(kwargs.get("guidance_scale", 3.0)) > 1.0
            with torch.no_grad():
                pe, pm, ne, nm = self.pipe.encode_prompt(
                    prompt=kwargs.pop("prompt"), negative_prompt=kwargs.pop("negative_prompt"),
                    do_classifier_free_guidance=cfg_on, max_sequence_length=kwargs.pop("max_sequence_length", 128),
                    device=self.pipe._execution_device, dtype=self.device_dtype(self.prefer)[1])
            _check_finite(pe)
            kwargs.update(prompt_embeds=pe, prompt_attention_mask=pm)
            if cfg_on:
                kwargs.update(negative_prompt_embeds=ne, negative_prompt_attention_mask=nm)
        if cfg.get("decode_timestep") is not None and getattr(self.pipe.vae.config, "timestep_conditioning", False):
            kwargs.update(decode_timestep=cfg["decode_timestep"], decode_noise_scale=cfg["decode_noise_scale"])
        if cfg["kind"].startswith("ltx"):
            kwargs["frame_rate"] = fps  # LTX dùng fps để tính nhịp chuyển động (mặc định 25, ta xuất 24)
        drop = 0
        if cfg["kind"] == "ltx-cond":
            kwargs["conditions"], drop = self._ltx_conditions(job, w, h, frames)
        elif cfg["kind"] in ("ltx-i2v", "wan-i2v", "hy15-i2v"):
            from PIL import ImageOps
            kwargs["image"] = ImageOps.fit(_image(job["image_b64"]), (w, h))
            if cfg.get("end_image") and job.get("end_image_b64"):  # Wan FLF2V / 2.2 A14B: ảnh khung hình cuối
                kwargs["last_image"] = ImageOps.fit(_image(job["end_image_b64"]), (w, h))
        if job.get("seed") is not None:
            kwargs["generator"] = self._generator(job["seed"])
        result = self._call(kwargs, progress, steps)
        video = result.frames[0]
        _check_frames(video, self.device_dtype(self.prefer)[1])
        if drop:  # bỏ các khung điều kiện lặp lại đoạn trước, chỉ giữ khung cuối của nó làm khung nối
            video = video[drop:]
        # Mặc định quality=5 (≈ crf 25): chỗ chuyển động bị nhoè khối, mà clip còn bị nén lại 2–3 lần nữa ở app
        # (nối đoạn, xuất 1080p/4K) → ghi gần như không mất (quality 8 ≈ crf 10).
        try:
            export_to_video(video, str(out), fps=fps, quality=8)
        except TypeError:  # diffusers cũ không có tham số quality
            export_to_video(video, str(out), fps=fps)

    def _call(self, kwargs: dict, progress, steps: int):
        """Gọi pipeline với các tham số nó nhận. Pipeline không có callback_on_step_end (HunyuanVideo 1.5): báo tiến độ
        theo số lượt chạy transformer (hook của Throttle)."""
        kwargs = dict(kwargs, callback_on_step_end=_step_cb(progress, steps))
        call = _call_kwargs(self.pipe, kwargs)
        no_cb = "callback_on_step_end" not in call
        with self.throttle.job((lambda n: progress(f"lượt transformer {n} (≈ {steps} bước)")) if no_cb else None):
            return self.pipe(**call)

    @staticmethod
    def _ltx_conditions(job, w, h, frames):
        """Điều kiện cho LTX 0.9.5 (như Flow): đoạn trước (Extend) hoặc ảnh đầu ở khung 0, ảnh cuối ở khung cuối.
        Trả về (danh sách điều kiện, số khung đầu phải bỏ khỏi video ra)."""
        from diffusers.pipelines.ltx.pipeline_ltx_condition import LTXVideoCondition
        from PIL import ImageOps
        conds, drop = [], 0
        if job.get("cond_video_b64"):
            clip = _tail_frames(job["cond_video_b64"], COND_FRAMES, (w, h))
            n = (min(len(clip), frames) - 1) // 8 * 8 + 1  # LTX cần 8k+1 khung
            clip = clip[-n:]
            conds.append(LTXVideoCondition(video=clip, frame_index=0))
            drop = len(clip) - 1
        elif job.get("image_b64"):
            conds.append(LTXVideoCondition(image=ImageOps.fit(_image(job["image_b64"]), (w, h)), frame_index=0))
        if job.get("end_image_b64"):
            conds.append(LTXVideoCondition(image=ImageOps.fit(_image(job["end_image_b64"]), (w, h)),
                                           frame_index=frames - 1))
        return conds, drop

    def _generator(self, seed):
        import torch
        return torch.Generator(self.device_dtype()[0]).manual_seed(int(seed))

    def _ip_scale(self, job: dict):
        """Độ ảnh hưởng của ảnh tham chiếu (IP-Adapter).
        ref_mode "style" (InstantStyle): chỉ đưa ảnh vào khối "phong cách" của UNet → giữ màu lông, chất liệu, nét
        vẽ của nhân vật nhưng KHÔNG chép bố cục/tư thế của ảnh tham chiếu, nên cảnh có nhân vật khác và hành động
        đúng prompt. "full": ảnh vào mọi khối (giống ảnh tham chiếu hơn nhưng hay chép nguyên bố cục)."""
        strength = float(job.get("ref_strength", 0.6))
        if job.get("ref_mode") == "style":
            return {"up": {"block_0": [0.0, strength, 0.0]}}
        return strength

    def _run_image(self, job, cfg, out, w, h, steps, progress):
        run = {"flux": self._run_flux, "zimage": self._run_dit_image, "flux2": self._run_dit_image}.get(cfg["kind"],
                                                                                                       self._run_sdxl)
        img = run(job, cfg, w, h, steps, progress)
        _check_image(img, self.device_dtype(self.prefer)[1])
        img.save(out, format="PNG")

    def _run_flux(self, job, cfg, w, h, steps, progress):
        """FLUX không cần prompt loại trừ và không dùng ảnh tham chiếu: nhân vật giữ nhờ mô tả chi tiết trong prompt."""
        import torch
        pipe, dtype = self.pipe, self.device_dtype(self.prefer)[1]
        max_seq = int(cfg.get("max_seq", 256))
        w, h = w // 16 * 16, h // 16 * 16
        with torch.no_grad():
            pe, pooled, _ = pipe.encode_prompt(prompt=job["prompt"], prompt_2=None, device=pipe._execution_device,
                                               max_sequence_length=max_seq)
        _check_finite(pe)
        kwargs = dict(prompt_embeds=pe.to(dtype), pooled_prompt_embeds=pooled.to(dtype), width=w, height=h,
                      num_inference_steps=steps, max_sequence_length=max_seq,
                      guidance_scale=float(job.get("guidance", cfg.get("guidance", 0.0))))
        if job.get("seed") is not None:
            kwargs["generator"] = self._generator(job["seed"])
        with torch.no_grad():
            return pipe(**kwargs, callback_on_step_end=_step_cb(progress, steps)).images[0]

    def _run_dit_image(self, job, cfg, w, h, steps, progress):
        """Z-Image-Turbo (chỉ chữ → ảnh) và FLUX.2 klein (chữ → ảnh, hoặc vẽ theo 1–4 ảnh tham chiếu: nhân vật,
        bối cảnh). Hai model chưng cất: guidance cố định theo model, không dùng prompt loại trừ."""
        import torch
        w, h = w // 16 * 16, h // 16 * 16
        kwargs = dict(prompt=job["prompt"], width=w, height=h, num_inference_steps=steps,
                      guidance_scale=float(cfg.get("guidance", 0.0)), max_sequence_length=512)
        refs = _refs(job)[:cfg.get("refs", 0)]
        if refs:
            kwargs["image"] = [_image(b) for b in refs]
            progress(f"vẽ theo {len(refs)} ảnh tham chiếu")
        if job.get("seed") is not None:
            kwargs["generator"] = self._generator(job["seed"])
        with torch.no_grad():
            return self._call(kwargs, progress, steps).images[0]

    def _run_sdxl(self, job, cfg, w, h, steps, progress):
        import torch
        pos, neg, pooled, neg_pooled = self._sdxl_embeds(job["prompt"], job.get("negative_prompt") or IMAGE_NEGATIVE)
        kwargs = dict(prompt_embeds=pos, negative_prompt_embeds=neg, pooled_prompt_embeds=pooled,
                      negative_pooled_prompt_embeds=neg_pooled, width=w, height=h, num_inference_steps=steps,
                      guidance_scale=float(job.get("guidance", 6.0)))
        if cfg.get("ip_adapter"):
            from PIL import Image
            has_ref = bool(job.get("image_b64"))
            # IP-Adapter đã nạp thì luôn cần ảnh; không có ảnh nhân vật thì dùng ảnh trắng với độ ảnh hưởng 0
            scale = self._ip_scale(job) if has_ref else 0.0
            try:
                self.pipe.set_ip_adapter_scale(scale)
            except Exception as e:  # diffusers cũ không nhận scale theo khối
                progress(f"ref_mode style không dùng được ({e}); dùng độ ảnh hưởng chung 0.4")
                self.pipe.set_ip_adapter_scale(0.4)
            kwargs["ip_adapter_image"] = _square_ref(_image(job["image_b64"])) if has_ref else \
                Image.new("RGB", (224, 224), "white")
        if job.get("seed") is not None:
            kwargs["generator"] = self._generator(job["seed"])
        with torch.no_grad(), self.throttle.job():
            return self.pipe(**kwargs, callback_on_step_end=_step_cb(progress, steps)).images[0]

    def _sdxl_embeds(self, prompt: str, negative: str):
        """Mã hoá prompt dài hơn 77 token (giới hạn của CLIP) theo từng đoạn 75 token, tối đa 3 đoạn.
        Không có bước này thì SDXL bỏ mất phần mô tả cảnh nằm cuối prompt."""
        import torch
        pipe = self.pipe
        device = pipe._execution_device
        encoders = [(pipe.tokenizer, pipe.text_encoder), (pipe.tokenizer_2, pipe.text_encoder_2)]

        def ids(tok, text):
            return tok(text, truncation=False, add_special_tokens=False).input_ids

        n = max(1, min(3, max(math.ceil(len(ids(tok, prompt)) / 75) for tok, _ in encoders)))

        def encode(text):
            hidden, pooled = [], None
            for tok, enc in encoders:
                toks = ids(tok, text)[:75 * n]
                parts = []
                for c in range(n):
                    seq = [tok.bos_token_id] + toks[c * 75:(c + 1) * 75] + [tok.eos_token_id]
                    seq += [tok.pad_token_id] * (tok.model_max_length - len(seq))
                    o = enc(torch.tensor([seq], device=device), output_hidden_states=True)
                    parts.append(o.hidden_states[-2])
                    if pooled is None and o[0].ndim == 2:  # text_encoder_2 trả về text_embeds (pooled)
                        pooled = o[0]
                hidden.append(torch.cat(parts, dim=1))
            return torch.cat(hidden, dim=-1), pooled

        with torch.no_grad():
            pos, pooled = encode(prompt)
            neg, neg_pooled = encode(negative)
        return pos, neg, pooled, neg_pooled

    # ---------- chế độ thử (không GPU)
    def _dry_image(self, job, out, w, h, progress):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (w, h), (235, 238, 245))
        d = ImageDraw.Draw(img)
        d.text((20, 20), f"DRY-RUN {job['model']} {w}x{h}", fill=(200, 40, 40))
        for i in range(0, min(len(job["prompt"]), 600), 90):
            d.text((20, 45 + i // 90 * 18), job["prompt"][i:i + 90], fill=(60, 60, 60))
        x = w - 10
        for b in _refs(job)[:max(1, MODELS[job["model"]].get("refs", 1))]:  # ảnh tham chiếu: xếp ở góc trên phải
            ref = _image(b)
            ref.thumbnail((w // 5, h // 4))
            x -= ref.width
            img.paste(ref, (x, 10))
            x -= 6
        cx, cy = w // 2, int(h * 0.6)
        d.ellipse([cx - 30, cy - 120, cx + 30, cy - 60], outline="black", width=5)
        d.line([cx, cy - 60, cx, cy + 40], fill="black", width=5)
        d.line([cx - 50, cy - 20, cx + 50, cy - 20], fill="black", width=5)
        d.line([cx, cy + 40, cx - 40, cy + 120], fill="black", width=5)
        d.line([cx, cy + 40, cx + 40, cy + 120], fill="black", width=5)
        progress("vẽ ảnh giả")
        img.save(out, format="PNG")

    def _dry_video(self, job, out, w, h, frames, fps, progress):
        """Không có GPU: tạo video giả để thử giao thức (chữ + chấm chạy ngang)."""
        import imageio_ffmpeg
        from PIL import Image, ImageDraw
        writer = imageio_ffmpeg.write_frames(str(out), (w, h), fps=fps, codec="libx264", pix_fmt_out="yuv420p")
        writer.send(None)
        for i in range(frames):
            img = Image.new("RGB", (w, h), (30, 30, 40))
            d = ImageDraw.Draw(img)
            d.text((20, 20), f"DRY-RUN {job['model']}", fill="white")
            d.text((20, 40), job["prompt"][:90], fill=(180, 180, 180))
            x = int((w - 40) * i / max(frames - 1, 1))
            d.ellipse([x, h // 2 - 20, x + 40, h // 2 + 20], fill=(255, 200, 0))
            t = time.perf_counter()
            writer.send(img.tobytes())
            self.throttle.after(time.perf_counter() - t)  # thử đường đi của giới hạn tải (không có GPU)
            if i % 10 == 0:
                progress(f"frame {i + 1}/{frames}")
        writer.close()


def _image(b64: str):
    from PIL import Image
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


def _refs(job: dict) -> list[str]:
    """Ảnh tham chiếu của việc vẽ ảnh: images_b64 (nhiều ảnh, worker bản 8) hoặc image_b64 (một ảnh, bản cũ)."""
    many = [b for b in (job.get("images_b64") or []) if b]
    return many or ([job["image_b64"]] if job.get("image_b64") else [])


def _tail_frames(b64: str, n: int, size: tuple[int, int]) -> list:
    """n khung hình cuối của một clip mp4 (base64), cắt vừa khung size."""
    import collections
    import os
    import tempfile

    import imageio_ffmpeg
    from PIL import Image, ImageOps
    fd, path = tempfile.mkstemp(suffix=".mp4")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64decode(b64))
        gen = imageio_ffmpeg.read_frames(path)
        try:
            vw, vh = next(gen)["size"]
            keep = collections.deque(gen, maxlen=n)
        finally:
            gen.close()
    finally:
        os.unlink(path)
    if not keep:
        raise RuntimeError("Không đọc được khung hình nào từ đoạn video trước (cond_video_b64).")
    return [ImageOps.fit(Image.frombytes("RGB", (vw, vh), raw), size) for raw in keep]


T5_TOKENIZER_FALLBACK = "google-t5/t5-base"  # cùng bộ từ vựng SentencePiece với T5-v1.1-XXL, có sẵn tokenizer.json


def _t5_tokenizer(repo: str, progress):
    """Tokenizer T5 của model video.

    Repo LTX chỉ có spiece.model. transformers 5.x phải chuyển nó sang dạng "fast" và việc này cần CẢ sentencepiece
    lẫn protobuf; thiếu một thứ là nó đọc nhầm file thành định dạng tiktoken rồi báo "Error parsing line …".
    Khi đó dùng tokenizer của google-t5/t5-base (có tokenizer.json, không cần chuyển đổi; mã hoá ra y hệt)."""
    from transformers import AutoTokenizer
    try:
        return AutoTokenizer.from_pretrained(repo, subfolder="tokenizer")
    except Exception as e:
        progress(f"tokenizer của {repo} không đọc được ({type(e).__name__}); dùng {T5_TOKENIZER_FALLBACK}")
        tok = AutoTokenizer.from_pretrained(T5_TOKENIZER_FALLBACK)
        tok.model_max_length = 128
        return tok


def _square_ref(img):
    """IP-Adapter cắt giữa ảnh tham chiếu thành hình vuông: ảnh dọc (nhân vật đứng) sẽ mất đầu/chân → đệm thành
    hình vuông bằng màu nền ở góc ảnh. Ảnh ngang giữ nguyên (cắt hai bên, nhân vật ở giữa vẫn đủ)."""
    from PIL import ImageOps
    if img.height <= img.width * 1.1:
        return img
    return ImageOps.pad(img, (img.height, img.height), color=img.getpixel((2, 2)))


def _free_gpu():
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def _fixed_sigma_scheduler(sigmas: list[float], shift: float):
    """Flow-match Euler với lịch bước cố định của model chưng cất (lightx2v: t = 1000/750/500/250 trước khi shift).
    Pipeline Wan không nhận sigmas → bọc set_timesteps để luôn dùng lịch này (số bước = len(sigmas))."""
    from diffusers import FlowMatchEulerDiscreteScheduler

    class FixedSigmaEuler(FlowMatchEulerDiscreteScheduler):
        fixed_sigmas: list[float] = []

        def set_timesteps(self, num_inference_steps=None, device=None, sigmas=None, **kw):
            if sigmas is None and kw.get("timesteps") is None and self.fixed_sigmas:
                return super().set_timesteps(None, device=device, sigmas=list(self.fixed_sigmas), **kw)
            return super().set_timesteps(num_inference_steps, device=device, sigmas=sigmas, **kw)

    sched = FixedSigmaEuler(shift=shift)
    sched.fixed_sigmas = list(sigmas)
    return sched


def _call_kwargs(pipe, kwargs: dict) -> dict:
    """Chỉ giữ tham số pipeline nhận (vd HunyuanVideo 1.5 không có width/height/guidance_scale/callback)."""
    import inspect
    params = inspect.signature(pipe.__call__).parameters
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


def _load_t5_4bit(repo: str, subfolder: str, compute=None, umt5: bool = False):
    """T5EncoderModel (hoặc UMT5EncoderModel của Wan) 4-bit nf4, tính toán fp32 (mặc định) hoặc `compute`.

    transformers mặc định để nguyên lớp "wo" ở fp32 (4 GB) vì T5 tràn số khi chạy fp16. Ở đây tính toán là fp32 (T5
    dùng chung) hoặc bf16 (UMT5 của Wan, không tràn số) nên lượng tử hoá luôn "wo" (cả model ~3 GB). Forward gốc của
    T5 lại ép đầu vào "wo" về kiểu của trọng số (uint8 khi đã 4-bit) → thay bằng forward không ép kiểu (Linear4bit tự
    đổi sang kiểu tính toán)."""
    import torch
    import types
    from transformers import BitsAndBytesConfig
    if umt5:
        from transformers import UMT5EncoderModel as Encoder
        from transformers.models.umt5.modeling_umt5 import UMT5PreTrainedModel as Base
    else:
        from transformers import T5EncoderModel as Encoder
        from transformers.models.t5.modeling_t5 import T5PreTrainedModel as Base
    compute = compute or torch.float32
    saved = Base._keep_in_fp32_modules
    Base._keep_in_fp32_modules = None
    try:
        model = Encoder.from_pretrained(
            repo, subfolder=subfolder, torch_dtype=compute, device_map={"": 0},
            quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                   bnb_4bit_compute_dtype=compute))
    finally:
        Base._keep_in_fp32_modules = saved

    def gated(self, x):
        return self.wo(self.dropout(self.act(self.wi_0(x)) * self.wi_1(x)))

    def plain(self, x):
        return self.wo(self.dropout(self.act(self.wi(x))))

    for m in model.modules():
        if type(m).__name__ in ("T5DenseGatedActDense", "UMT5DenseGatedActDense"):
            m.forward = types.MethodType(gated, m)
        elif type(m).__name__ in ("T5DenseActDense", "UMT5DenseActDense"):
            m.forward = types.MethodType(plain, m)
    model.eval()
    model.requires_grad_(False)
    return model


class BlankOutput(RuntimeError):
    pass


def _torch_dtype(name: str):
    import torch
    return getattr(torch, DTYPES[name])


def _check_finite(embeds) -> None:
    import torch
    if not torch.isfinite(embeds).all():  # T5 tính fp32 nên đổi dtype của model ảnh/video không giúp được
        raise RuntimeError("Text encoder T5 ra NaN/inf (tràn số). Hãy chạy lại notebook.")


def _flat(arr) -> bool:
    """Ảnh/khung hình toàn một màu hoặc có NaN. LTX/FLUX trả ảnh PIL (0–255); Wan trả mảng số thực 0–1 → đổi về 0–255."""
    import numpy as np
    if not np.isfinite(arr).all():
        return True
    if arr.size and float(arr.max()) <= 1.0:
        arr = arr * 255.0
    return float(arr.std()) < 2.0


def _check_image(img, dtype) -> None:
    import numpy as np
    if _flat(np.asarray(img, dtype=np.float32)):
        raise BlankOutput(f"Ảnh ra toàn một màu (model tràn số khi chạy {str(dtype).replace('torch.', '')}). "
                          "Thử lại với tham số \"dtype\": \"bf16\".")


def _check_frames(frames, dtype) -> None:
    """Video ra toàn màu đen/xám phẳng = model tràn số (NaN), hay gặp khi chạy fp16. Báo lỗi rõ thay vì trả video hỏng."""
    import numpy as np
    picks = [frames[i] for i in sorted({0, len(frames) // 2, len(frames) - 1})]
    if all(_flat(np.asarray(f, dtype=np.float32)) for f in picks):
        raise BlankOutput(f"Video ra toàn một màu (model tràn số khi chạy {str(dtype).replace('torch.', '')}). "
                          "Thử lại với tham số \"dtype\": \"bf16\".")


def _step_cb(progress, steps):
    def cb(pipe, step, timestep, kw):
        progress(f"bước {step + 1}/{steps}")
        return kw
    return cb


def process_loop(engine: Engine, workdir: Path):
    while True:
        jid = Q.get()
        job = JOBS[jid]
        STATE["current"] = jid
        job.update(status="running", started=time.time())
        print(f"[start] {jid} {job['request']['model']}", flush=True)

        def progress(msg, job=job):
            job["progress"] = msg

        try:
            ext = EXT[MODELS[job["request"]["model"]]["type"]]
            out = workdir / f"{jid}{ext}"
            tmp = workdir / f"{jid}.part{ext}"
            engine.run(job["request"], tmp, progress)
            tmp.replace(out)
            job.update(status="done", progress="xong", file=str(out), finished=time.time())
            print(f"[done] {jid} {job['request']['model']} {time.time() - job['started']:.0f}s", flush=True)
        except Exception as e:
            traceback.print_exc()
            msg = f"{type(e).__name__}: {e}"
            if "out of memory" in msg.lower():
                msg = "GPU hết bộ nhớ (out of memory). Giảm thời lượng/độ phân giải hoặc dùng GPU lớn hơn. " + msg
            job.update(status="error", error=msg[:1000])
        finally:
            for k in ("image_b64", "images_b64", "end_image_b64", "cond_video_b64"):  # ảnh/clip gửi kèm: giải phóng RAM
                job["request"].pop(k, None)
            STATE["current"] = None


# ---------------------------------------------------------------- HTTP
def make_handler(engine: Engine, token: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # gọn log
            pass

        def _send(self, code: int, obj=None, body: bytes | None = None, ctype="application/json"):
            data = body if body is not None else json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _auth(self) -> bool:
            if token and self.headers.get("X-Token", "") != token:
                self._send(401, {"error": "invalid token"})
                return False
            return True

        def do_GET(self):
            if not self._auth():
                return
            parts = [p for p in self.path.split("?")[0].split("/") if p]
            if parts == ["health"]:
                gpu, vram = engine.gpu_info()
                ram = ram_gb()
                # model quá nặng cho GPU/RAM này (vd Wan 14B trên T4) thì không liệt kê
                usable = [k for k, v in MODELS.items() if engine.fits(v, vram, ram)]
                return self._send(200, {
                    "ok": True, "gpu": gpu, "vram_gb": vram, "ram_gb": ram,
                    "models": [k for k in usable if MODELS[k]["type"] == "video"],
                    "image_models": [k for k in usable if MODELS[k]["type"] == "image"],
                    # model nào nhận ảnh cuối (Frames to video) / nối dài từ đoạn video trước (Extend); fps, số bước
                    # mặc định (steps_fixed: model chưng cất, worker bỏ qua "steps" của việc), thời lượng tối đa
                    "caps": {k: {"end_image": bool(v.get("end_image")), "cond_video": bool(v.get("cond_video")),
                                 "fps": v["fps"], "steps": v["steps"], "steps_fixed": bool(v.get("sigmas")),
                                 "max_steps": v.get("max_steps"), "max_seconds": (v["max_frames"] - 1) // v["fps"]}
                             for k, v in MODELS.items() if v["type"] == "video"},
                    # số ảnh tham chiếu tối đa mỗi model ảnh nhận (0: chỉ chữ → ảnh; > 1: gửi "images_b64")
                    "image_caps": {k: {"refs": v.get("refs", 0), "steps": v["steps"]}
                                   for k, v in MODELS.items() if v["type"] == "image"},
                    "throttle": engine.throttle.info(),
                    "queue": Q.qsize(), "busy": STATE["current"], "loaded": engine.name,
                    "progress": JOBS.get(STATE["current"] or "", {}).get("progress"),
                    "dry_run": engine.dry_run, "version": 8,
                    "features": ["ref_mode", "dtype", "guidance", "flux", "shared_t5", "wan_i2v", "ltx_cond",
                                 "end_image", "cond_video", "max_seq", "images_b64", "image_caps", "throttle",
                                 "gguf"]})
            if len(parts) >= 2 and parts[0] == "jobs" and parts[1] in JOBS:
                job = JOBS[parts[1]]
                if len(parts) == 3 and parts[2] in ("file", "video"):
                    if job["status"] != "done":
                        return self._send(409, {"error": "not ready"})
                    path = Path(job["file"])
                    return self._send(200, body=path.read_bytes(),
                                      ctype="image/png" if path.suffix == ".png" else "video/mp4")
                return self._send(200, {"type": MODELS[job["request"]["model"]]["type"],
                                        **{k: job.get(k) for k in ("status", "progress", "error")}})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._auth():
                return
            if self.path.split("?")[0].rstrip("/") != "/jobs":
                return self._send(404, {"error": "not found"})
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            except Exception:
                return self._send(400, {"error": "invalid json"})
            if req.get("model") not in MODELS:
                return self._send(400, {"error": f"model phải là một trong {list(MODELS)}"})
            if MODELS[req["model"]]["kind"] in ("ltx-i2v", "wan-i2v", "hy15-i2v") and not req.get("image_b64"):
                return self._send(400, {"error": "model i2v cần image_b64"})
            refs = req.get("images_b64")
            if refs is not None and not (isinstance(refs, list) and all(isinstance(b, str) for b in refs)):
                return self._send(400, {"error": "images_b64 phải là danh sách chuỗi base64"})
            if not str(req.get("prompt", "")).strip():
                return self._send(400, {"error": "thiếu prompt"})
            jid = uuid.uuid4().hex[:12]
            JOBS[jid] = {"status": "queued", "progress": f"xếp hàng ({Q.qsize()} việc trước)", "request": req,
                         "created": time.time()}
            Q.put(jid)
            self._send(200, {"id": jid})

    return Handler


def main():
    import sys
    for s in (sys.stdout, sys.stderr):  # console Windows (cp932/cp1252) không in được tiếng Việt
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--token", default="", help="mật khẩu bảo vệ worker (khuyên dùng khi mở ra internet)")
    ap.add_argument("--workdir", default="stickman_jobs")
    ap.add_argument("--offload", choices=["model", "sequential", "none"], default="model",
                    help="khi RAM nhiều: model = vừa GPU 16GB; sequential = GPU nhỏ hơn, chậm hơn; none = GPU ≥24GB")
    ap.add_argument("--lowmem", choices=["auto", "on", "off"], default="auto",
                    help="auto: bật khi RAM < 24 GB (Colab miễn phí). on: text encoder video 4-bit trên GPU")
    ap.add_argument("--max-load", type=float, default=85,
                    help="tải GPU tối đa, %% (nghỉ ngắn sau từng khối transformer); 100 = tắt. Mặc định 85")
    ap.add_argument("--min-load", type=float, default=70,
                    help="tải GPU tối thiểu muốn giữ, %%: tải đo thật thấp hơn thì nghỉ ít lại. Mặc định 70")
    ap.add_argument("--max-temp", type=float, default=83,
                    help="GPU nóng hơn mức này (°C) thì tạm dừng giữa các bước cho nguội. 0 = tắt. Mặc định 83")
    ap.add_argument("--vram-fraction", type=float, default=0.0,
                    help="phần VRAM tối đa PyTorch được dùng (0.5–1.0), vd 0.9 để chừa cho Windows. 0 = không giới hạn")
    ap.add_argument("--gguf-quant", default="auto",
                    help="mức GGUF của Wan 2.2 A14B: auto (theo RAM: <44 GB Q4_K_M, <64 GB Q6_K, còn lại Q8_0), "
                         "hoặc Q4_K_S, Q4_K_M, Q5_K_M, Q6_K, Q8_0…")
    ap.add_argument("--dry-run", action="store_true", help="không dùng GPU, tạo ảnh/video giả để thử")
    a = ap.parse_args()
    token = a.token or ("" if a.dry_run else secrets.token_urlsafe(12))
    workdir = Path(a.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    throttle = Throttle(a.max_load, a.max_temp, sensors=not a.dry_run, min_load=a.min_load)
    engine = Engine(a.dry_run, a.offload, a.lowmem, throttle=throttle, vram_fraction=a.vram_fraction,
                    gguf_quant=a.gguf_quant)
    threading.Thread(target=process_loop, args=(engine, workdir), daemon=True).start()
    gpu, vram = engine.gpu_info()
    ram = ram_gb()
    mode = "" if a.dry_run else f" · RAM {ram} GB · tiết kiệm RAM: {'bật' if engine.lowmem() else 'tắt'}"
    usable = [k for k, v in MODELS.items() if engine.fits(v, vram, ram)]
    print(f"Stickman worker · GPU: {gpu} ({vram} GB){mode} · models: {', '.join(usable)}", flush=True)
    t = throttle.info()
    print(f"Giới hạn GPU: tải {t['min_load'] or 0:g}–{t['max_load']:g} % · nhiệt độ ≤ {a.max_temp:g} °C "
          f"(cảm biến: {t['sensor'] or 'không có'}, hiện {t['temp_c'] if t['temp_c'] is not None else '?'} °C)"
          + (f" · VRAM ≤ {a.vram_fraction:.0%}" if engine.vram_fraction else ""), flush=True)
    print(f"Đang nghe ở cổng {a.port}. Máy có GPU của bạn: dùng http://localhost:{a.port} · "
          f"Colab: dùng URL https://….trycloudflare.com ở ô ③ (KHÔNG dùng 0.0.0.0)", flush=True)
    print(f"TOKEN: {token or '(không đặt)'}", flush=True)
    ThreadingHTTPServer((a.host, a.port), make_handler(engine, token)).serve_forever()


if __name__ == "__main__":
    main()
