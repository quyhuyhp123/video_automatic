"""Tăng độ nét khi xuất video: 720p / 1080p / 2K / 4K.

Hai cách:
- Nhanh: phóng to bằng Lanczos rồi làm nét (unsharp). Chạy bằng CPU, vài giây mỗi cảnh.
- AI Real-ESRGAN (gói realesrgan-ncnn-py): chạy trên card đồ hoạ qua Vulkan (Intel Arc, AMD, NVIDIA).

Cảnh làm từ ẢNH TĨNH (nguồn "Ảnh tĩnh + zoom/lia máy") được xử lý thông minh hơn: phóng to chính ảnh gốc
rồi dựng lại chuyển động ở độ phân giải đích, nên nét như quay thật ở 4K mà chỉ tốn 1 ảnh mỗi cảnh.
Cảnh là VIDEO thật (Colab, fal.ai…): cách Nhanh phóng to cả clip; cách AI phóng to từng khung hình.

Kết quả lưu trong thư mục hd/ của dự án và dùng lại cho mọi ngôn ngữ, lần xuất sau không phải làm lại.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable

from . import media
from .config import ffmpeg_exe

Log = Callable[[str], None]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

RESOLUTIONS = {720: "720p (HD)", 1080: "1080p (Full HD)", 1440: "2K (1440p)", 2160: "4K (2160p)"}
RES_SUFFIX = {720: "", 1080: "_1080p", 1440: "_2k", 2160: "_4k"}
M_FAST, M_AI_FAST, M_AI_BEST = "fast", "ai_fast", "ai_best"
METHODS = {
    M_FAST: "⚡ Nhanh: phóng to Lanczos + làm nét",
    M_AI_FAST: "🧠 AI Real-ESRGAN, nhanh (hợp hoạt hình, 2D, 3D)",
    M_AI_BEST: "🧠 AI Real-ESRGAN, nét nhất (hợp ảnh thật, CGI; chậm)",
}
# chỉ số model trong realesrgan-ncnn-py
ANIME_X2, ANIME_X4, PHOTO_X4 = 0, 2, 4
STILL_MODEL = {M_AI_FAST: ANIME_X4, M_AI_BEST: PHOTO_X4}
# giây cho 1 khung hình 1280×720 trên card Intel Arc (đo thực tế), dùng để ước tính thời gian
SPEED_720P = {ANIME_X2: 1.1, ANIME_X4: 2.5, PHOTO_X4: 33.0}


def frame_size(aspect: str, res: int = 720) -> tuple[int, int]:
    long = res * 16 // 9
    return (res, long) if aspect == "9:16" else (long, res)


def crf_for(res: int) -> int:
    return 20 if res <= 720 else 19 if res <= 1080 else 18


def encode_args(res: int) -> list[str]:
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf_for(res)), "-pix_fmt", "yuv420p"]


def sharpen_filter(pct: int) -> str:
    """pct 0–100 → bộ lọc unsharp (chuỗi rỗng nếu tắt)."""
    amount = max(0, min(100, int(pct))) / 100 * 1.2
    return f",unsharp=5:5:{amount:.2f}:5:5:0" if amount > 0 else ""


# ---------------------------------------------------------------- AI Real-ESRGAN
_engines: dict[int, object] = {}
_lock = threading.Lock()


def ai_status() -> tuple[bool, str]:
    try:
        import realesrgan_ncnn_py  # noqa: F401
    except Exception as e:
        return False, f"Chưa cài realesrgan-ncnn-py ({e}). Cài: .venv\\Scripts\\pip install realesrgan-ncnn-py"
    return True, "Sẵn sàng (chạy trên card đồ hoạ qua Vulkan)"


def _engine(model: int):
    with _lock:
        if model not in _engines:
            from realesrgan_ncnn_py import Realesrgan
            try:
                _engines[model] = Realesrgan(gpuid=0, model=model)
            except Exception as e:
                raise RuntimeError(f"Không khởi động được Real-ESRGAN trên card đồ hoạ: {e}. "
                                   "Hãy cập nhật driver card đồ hoạ, hoặc chọn cách Nhanh.") from e
        return _engines[model]


def ai_image(src: Path, dst: Path, model: int) -> Path:
    from PIL import Image
    img = Image.open(src).convert("RGB")
    eng = _engine(model)
    with _lock:  # một card đồ hoạ: xử lý lần lượt
        out = eng.process_pil(img)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part.png")
    out.save(tmp, "PNG")
    tmp.replace(dst)
    return dst


def ai_video(src: Path, dst: Path, model: int, log: Log) -> Path:
    """Phóng to từng khung hình bằng AI: ffmpeg giải mã → Real-ESRGAN → ffmpeg mã hoá (không ghi ảnh ra đĩa)."""
    from PIL import Image
    w, h, fps = media.video_info(src)
    eng = _engine(model)
    scale = int(getattr(eng, "_scale", 2))
    total = max(1, int(media.duration(src) * fps))
    ff = ffmpeg_exe()
    dec = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-i", str(src), "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, creationflags=_NO_WINDOW)
    tmp = dst.with_name(dst.stem + ".part.mp4")
    enc = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{w * scale}x{h * scale}", "-r", f"{fps:g}", "-i", "-", "-an",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(tmp)],
                           stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    size, n = w * h * 3, 0
    try:
        while True:
            buf = dec.stdout.read(size)
            if len(buf) < size:
                break
            with _lock:
                out = eng.process_pil(Image.frombytes("RGB", (w, h), buf))
            enc.stdin.write(out.tobytes())
            n += 1
            if n % 15 == 0:
                log(f"AI phóng to khung hình {n}/{total}")
    finally:
        enc.stdin.close()
        dec.stdout.close()
        dec.wait()
        err = enc.stderr.read().decode("utf-8", "replace")
        enc.wait()
    if enc.returncode != 0 or n == 0:
        raise media.MediaError(f"Phóng to video bằng AI lỗi: {err[-600:]}")
    tmp.replace(dst)
    return dst


# ---------------------------------------------------------------- nguồn của từng cảnh
def _fhash(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:10]


def still_source(proj, i: int, sc: dict) -> tuple[Path, str] | None:
    """(ảnh khung hình, kiểu chuyển động) nếu clip của cảnh được làm từ ảnh tĩnh và ảnh chưa đổi."""
    from .media import MOTIONS
    src = sc.get("clip_src") or {}
    if src.get("type") == "motion" and src.get("frame"):
        frame = proj.path / src["frame"]
        if frame.exists() and _fhash(frame) == src.get("frame_hash"):
            return frame, src.get("motion") or MOTIONS[i % len(MOTIONS)]
        return None
    sig = sc.get("clip_prompt") or ""
    if re.search(r"\|motion:[^|]*$", sig) and sc.get("frame"):  # clip cũ, chưa ghi clip_src
        frame = proj.path / sc["frame"]
        if frame.exists() and f"|img:{_fhash(frame)}" in sig:
            motion = proj.data.get("video", {}).get("params", {}).get("motion", "auto")
            return frame, MOTIONS[i % len(MOTIONS)] if motion in ("auto", "", None) else motion
    return None


def plan(proj, res: int, method: str) -> dict:
    """Thống kê để hiện ước tính: số cảnh ảnh tĩnh / video và thời gian AI dự kiến (giây)."""
    stills, videos, secs = 0, 0, 0.0
    for i, sc in enumerate(proj.scenes):
        clip = proj.path / sc["clip"] if sc.get("clip") else None
        if not clip or not clip.exists():
            continue
        st = still_source(proj, i, sc)
        if st:
            stills += 1
            if method in STILL_MODEL:
                try:
                    from PIL import Image
                    iw, ih = Image.open(st[0]).size
                except Exception:
                    iw, ih = 1280, 720
                secs += SPEED_720P[STILL_MODEL[method]] * iw * ih / (1280 * 720)
        else:
            videos += 1
            if method in STILL_MODEL:
                try:
                    w, h, fps = media.video_info(clip)
                    if min(w, h) < res:
                        secs += SPEED_720P[ANIME_X2] * w * h / (1280 * 720) * media.duration(clip) * fps
                except media.MediaError:
                    pass
    return {"stills": stills, "videos": videos, "ai_seconds": secs}


def hd_clip(proj, i: int, sc: dict, aspect: str, res: int, method: str, log: Log, fps: int = 30,
            clip: Path | None = None) -> Path:
    """Trả về clip của cảnh đã ở (hoặc gần) độ phân giải đích. Có cache trong thư mục hd/ của dự án.
    clip: dùng bản này thay cho clip gốc của cảnh (vd bản đã làm mượt bằng interp.smooth_clip)."""
    clip = clip or proj.path / sc["clip"]
    w, h = frame_size(aspect, res)
    still = still_source(proj, i, sc)
    if res <= 720 and method == M_FAST:
        return clip  # như trước: chỉ co giãn khi ghép
    if still is None and method == M_FAST:
        return clip  # video thật + cách nhanh: phóng to Lanczos ngay lúc ghép
    hd = proj.dir("hd")
    if still:
        frame, motion = still
        img = frame
        model = STILL_MODEL.get(method)
        if model is not None:
            from PIL import Image
            fw, fh = Image.open(frame).size
            if max(fw, fh) < max(w, h) * 1.1:  # ảnh nhỏ hơn khung đích mới cần AI
                img = hd / f"img_{_fhash(frame)}_m{model}.png"
                if not img.exists():
                    log(f"Cảnh {i + 1}: AI phóng to ảnh khung hình ({fw}×{fh})…")
                    ai_image(frame, img, model)
        key = hashlib.sha1((f"{_fhash(img)}|{motion}|{w}x{h}|{media.duration(clip):.2f}"
                            + (f"|{fps}" if fps != 30 else "")).encode()).hexdigest()[:12]
        out = hd / f"scene_{sc['id']}_{key}.mp4"
        if not out.exists():
            log(f"Cảnh {i + 1}: dựng lại chuyển động ở {w}×{h}…")
            tmp = out.with_name(out.stem + ".part.mp4")
            media.ken_burns(img, tmp, media.duration(clip), w, h, motion, fps=fps, crf=crf_for(res))
            tmp.replace(out)
        return out
    # video thật + AI: phóng to từng khung hình gấp 2 (model hoạt hình nhanh), phần còn lại Lanczos lúc ghép
    vw, vh, _ = media.video_info(clip)
    if min(vw, vh) >= res:
        return clip
    out = hd / f"vid_{_fhash(clip)}_x2.mp4"
    if not out.exists():
        log(f"Cảnh {i + 1}: AI phóng to từng khung hình ({vw}×{vh} → {vw * 2}×{vh * 2})…")
        ai_video(clip, out, ANIME_X2, lambda m: log(f"Cảnh {i + 1}: {m}"))
    return out
