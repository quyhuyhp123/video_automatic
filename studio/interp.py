"""Làm mượt chuyển động khi xuất video: nội suy khung hình bằng RIFE (gói rife-ncnn-vulkan-python-tntwise, chạy
trên card đồ hoạ qua Vulkan như Real-ESRGAN; không có card thì chạy bằng CPU, chậm hơn).

Clip ít khung/giây hơn video xuất (Wan 16 fps → video xuất 24 fps) thì ffmpeg phải lặp khung không đều (khung hiện
2 lần, khung hiện 1 lần) → chuyển động giật cục. RIFE vẽ khung trung gian đúng thời điểm của từng khung xuất.
Chỉ làm mượt, không làm nét: nhân vật đã méo trong clip gốc thì vẫn méo.

Không nội suy qua chỗ cắt cảnh (một clip có thể gồm nhiều shot ghép bằng cú cắt): hai khung liền nhau khác hẳn
nhau thì lặp khung gần nhất, không vẽ khung lai giữa hai cảnh.
Kết quả lưu trong thư mục hd/ của dự án, lần xuất sau (và các ngôn ngữ khác) dùng lại.
"""
from __future__ import annotations

import hashlib
import subprocess
import threading
from pathlib import Path
from typing import Callable

from . import media
from .config import ROOT, ffmpeg_exe

Log = Callable[[str], None]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

MODEL = "rife-v4.6"  # RIFE 4.6: nhanh, nhận thời điểm bất kỳ giữa 2 khung (16 → 24 fps cần t = 1/3, 2/3)
MODEL_DIR = ROOT / "models" / MODEL
MODEL_FILES = {"flownet.param": 16532, "flownet.bin": 10614320}
MODEL_URL = "https://raw.githubusercontent.com/nihui/rife-ncnn-vulkan/master/models/rife-v4.6/{}"
MIN_GAIN = 0.5      # clip kém video xuất ít nhất chừng này khung/giây mới nội suy
MAX_BYTES = 2_000_000_000  # giữ mọi khung của clip trong RAM (clip 5–10 giây ≈ 0,1–0,7 GB); dài hơn thì bỏ qua
CUT_MIN = 0.12      # độ khác trung bình (0..1) của 2 khung liền nhau từ mức này trở lên mới có thể là cú cắt
CUT_RATIO = 4.0     # ... và gấp chừng này lần độ khác thường gặp trong clip

_engine = None
_engine_dev = ""
_lock = threading.Lock()


def status() -> tuple[bool, str]:
    """(dùng được không, mô tả). Model tự tải (~10 MB) lần đầu dùng."""
    try:
        import rife_ncnn_vulkan_python  # noqa: F401
    except Exception as e:
        return False, (f"Chưa cài RIFE ({e}). Cài: .venv\\Scripts\\pip install rife-ncnn-vulkan-python-tntwise")
    if not model_ready():
        return True, f"Sẵn sàng · lần đầu tự tải model {MODEL} (~10 MB)"
    return True, f"Sẵn sàng ({MODEL}, chạy trên card đồ hoạ qua Vulkan)"


def model_ready() -> bool:
    return all((MODEL_DIR / f).is_file() and (MODEL_DIR / f).stat().st_size == n for f, n in MODEL_FILES.items())


def ensure_model(log: Log) -> None:
    if model_ready():
        return
    import requests
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    log(f"Tải model nội suy {MODEL} (~10 MB, chỉ lần đầu)…")
    for name, size in MODEL_FILES.items():
        dst = MODEL_DIR / name
        if dst.is_file() and dst.stat().st_size == size:
            continue
        tmp = dst.with_name(name + ".part")
        try:
            with requests.get(MODEL_URL.format(name), stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
        except Exception as e:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Không tải được model RIFE ({e}). Tải tay 2 file flownet.param, flownet.bin từ "
                               f"github.com/nihui/rife-ncnn-vulkan (thư mục models/{MODEL}) vào {MODEL_DIR}.") from e
        if tmp.stat().st_size != size:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Model RIFE tải về bị thiếu ({name}). Thử xuất lại.")
        tmp.replace(dst)


def _rife(log: Log):
    """Bộ nội suy dùng chung: card đồ hoạ (Vulkan) nếu được, không thì CPU."""
    global _engine, _engine_dev
    if _engine is None:
        from rife_ncnn_vulkan_python import Rife
        try:
            _engine, _engine_dev = Rife(gpuid=0, model=str(MODEL_DIR)), "card đồ hoạ"
        except Exception as e:
            log(f"Không chạy được RIFE trên card đồ hoạ ({e}); dùng CPU (chậm hơn).")
            _engine, _engine_dev = Rife(gpuid=-1, model=str(MODEL_DIR), num_threads=4), "CPU"
    return _engine


def needs(clip: Path, fps_out: float) -> bool:
    try:
        return media.video_info(clip)[2] < fps_out - MIN_GAIN
    except media.MediaError:
        return False


def _cuts(frames: list[bytes], w: int, h: int) -> list[bool]:
    """cuts[i] = giữa khung i và i+1 là cú cắt (2 khung khác hẳn nhau so với mức thường gặp trong clip)."""
    import numpy as np
    step = max(1, min(w, h) // 64)
    small = [np.frombuffer(f, np.uint8).reshape(h, w, 3)[::step, ::step].mean(axis=2) / 255.0 for f in frames]
    diffs = [float(np.abs(a - b).mean()) for a, b in zip(small, small[1:])]
    if not diffs:
        return []
    typical = float(np.median(diffs))
    return [d >= CUT_MIN and d >= CUT_RATIO * max(typical, 0.005) for d in diffs]


def smooth_clip(clip: Path, fps_out: float, cache_dir: Path, log: Log = lambda _: None) -> Path:
    """Clip đã nội suy lên fps_out (cache ở cache_dir). Clip đã đủ khung/giây thì trả lại chính nó."""
    if not needs(clip, fps_out):
        return clip
    w, h, fps_in = media.video_info(clip)
    key = hashlib.sha1(clip.read_bytes()).hexdigest()[:10]
    out = cache_dir / f"smooth_{key}_{fps_out:g}fps_{MODEL}.mp4"
    if out.exists():
        return out
    ensure_model(log)
    ff = ffmpeg_exe()
    size = w * h * 3
    if media.duration(clip) * fps_in * size > MAX_BYTES:
        log("clip quá dài để làm mượt, giữ nguyên.")
        return clip
    dec = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-i", str(clip), "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], capture_output=True, creationflags=_NO_WINDOW)
    if dec.returncode != 0:
        raise media.MediaError(f"Không đọc được clip: {dec.stderr.decode('utf-8', 'replace')[-400:]}")
    frames = [dec.stdout[k:k + size] for k in range(0, len(dec.stdout) - size + 1, size)]
    n = len(frames)
    if n < 2:
        return clip
    cuts = _cuts(frames, w, h)
    n_out = max(1, round(n * fps_out / fps_in))  # giữ nguyên thời lượng: n khung ở fps_in = n_out khung ở fps_out
    from PIL import Image
    with _lock:  # một card đồ hoạ: làm lần lượt
        eng = _rife(log)
        log(f"làm mượt {fps_in:g} → {fps_out:g} khung/giây ({n} → {n_out} khung, {_engine_dev}"
            + (f", {sum(cuts)} chỗ cắt cảnh giữ nguyên" if any(cuts) else "") + ")…")
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".part.mp4")
        enc = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                "-s", f"{w}x{h}", "-r", f"{fps_out:g}", "-i", "-", "-an", "-c:v", "libx264",
                                "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", str(tmp)],
                               stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
        pil: dict[int, Image.Image] = {}

        def img(k: int) -> Image.Image:
            if k not in pil:
                if len(pil) > 4:  # chỉ cần 2 khung đang nội suy
                    pil.clear()
                pil[k] = Image.frombytes("RGB", (w, h), frames[k])
            return pil[k]

        try:
            for k in range(n_out):
                p = k * fps_in / fps_out
                i = min(int(p), n - 1)
                t = p - i
                if i >= n - 1 or t < 0.02:
                    buf = frames[i]
                elif t > 0.98:
                    buf = frames[i + 1]
                elif cuts[i]:  # cú cắt: không vẽ khung lai 2 cảnh
                    buf = frames[i] if t < 0.5 else frames[i + 1]
                else:
                    buf = eng.process(img(i), img(i + 1), timestep=t).tobytes()
                enc.stdin.write(buf)
                if k and k % 30 == 0:
                    log(f"làm mượt khung {k}/{n_out}")
        finally:
            enc.stdin.close()
            err = enc.stderr.read().decode("utf-8", "replace")
            enc.wait()
        if enc.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise media.MediaError(f"Ghi clip đã làm mượt lỗi: {err[-400:]}")
        tmp.replace(out)
    return out


def plan(proj, fps_out: float) -> list[tuple[int, float]]:
    """[(số cảnh, fps của clip)] các cảnh là video thật có ít khung/giây hơn video xuất."""
    from .upscale import still_source
    out = []
    for i, sc in enumerate(proj.scenes):
        clip = proj.path / sc["clip"] if sc.get("clip") else None
        if not clip or not clip.exists() or still_source(proj, i, sc):
            continue
        try:
            f = media.video_info(clip)[2]
        except media.MediaError:
            continue
        if f < fps_out - MIN_GAIN:
            out.append((i + 1, f))
    return out
