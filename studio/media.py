"""Tiện ích ffmpeg: chạy lệnh, đo thời lượng, tải file."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import requests

from .config import ffmpeg_exe

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(RuntimeError):
    pass


def ffmpeg(args: list[str], cwd: Path | None = None) -> None:
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise MediaError(f"ffmpeg lỗi: {r.stderr.strip()[-1500:]}")


def duration(path: Path) -> float:
    """Thời lượng (giây) đọc từ thông tin ffmpeg -i (không cần ffprobe)."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    if not m:
        raise MediaError(f"Không đọc được thời lượng của {path.name}")
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def video_info(path: Path) -> tuple[int, int, float]:
    """(rộng, cao, fps) của luồng hình đầu tiên."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", r.stderr)
    if not m:
        raise MediaError(f"Không đọc được kích thước video {path.name}")
    f = re.search(r"(\d+(?:\.\d+)?) fps", r.stderr)
    return int(m.group(1)), int(m.group(2)), float(f.group(1)) if f else 30.0


def has_audio(path: Path) -> bool:
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    return "Audio:" in r.stderr


def to_wav(src: Path, dst: Path) -> None:
    ffmpeg(["-i", str(src), "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst)])


def download(url: str, dst: Path, headers: dict | None = None) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=headers or {}, stream=True, timeout=300, allow_redirects=True) as r:
        r.raise_for_status()
        tmp = dst.with_suffix(dst.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        tmp.replace(dst)
    return dst


# ---------------------------------------------------------------- ảnh
def fit_image(src: Path, dst: Path, w: int, h: int, fmt: str = "PNG") -> Path:
    """Cắt/phóng ảnh cho vừa khít khung w×h (giữ tỉ lệ, cắt phần thừa ở giữa)."""
    from PIL import Image, ImageOps

    img = Image.open(src).convert("RGB")
    img = ImageOps.fit(img, (w, h), method=Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, fmt, **({"quality": 90} if fmt == "JPEG" else {}))
    return dst


def to_png(data: bytes, dst: Path) -> Path:
    import io
    from PIL import Image

    dst.parent.mkdir(parents=True, exist_ok=True)
    Image.open(io.BytesIO(data)).convert("RGB").save(dst, "PNG")
    return dst


def data_uri(path: Path, max_side: int = 1280) -> str:
    """Ảnh → data URI JPEG (thu nhỏ cho nhẹ) để gửi kèm request."""
    import base64
    import io
    from PIL import Image

    img = Image.open(path).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- ảnh → clip có chuyển động
MOTIONS = ["zoom_in", "pan_lr", "zoom_out", "pan_rl", "zoom_up"]


def ken_burns(image: Path, out: Path, seconds: float, w: int, h: int, motion: str = "zoom_in", fps: int = 30,
              crf: int = 20) -> Path:
    """Biến một ảnh tĩnh thành clip có chuyển động máy quay (zoom / lia)."""
    n = max(int(round(seconds * fps)), 2)
    z, cx, cy = "1.12", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "zoom_in":
        z = f"1+0.14*on/{n}"
    elif motion == "zoom_out":
        z = f"1.14-0.14*on/{n}"
    elif motion == "pan_lr":
        cx = f"(iw-iw/zoom)*on/{n}"
    elif motion == "pan_rl":
        cx = f"(iw-iw/zoom)*(1-on/{n})"
    elif motion == "zoom_up":
        z, cy = f"1+0.12*on/{n}", f"(ih/2-(ih/zoom/2))*(1-0.6*on/{n})"
    # phóng to trước khi zoompan để chuyển động mượt, không giật (khung lớn như 4K thì không cần nhiều)
    up = min(3, max(1, round(3840 / max(w, h))))
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},"
          f"scale={w * up}:{h * up}:flags=lanczos,"
          f"zoompan=z='{z}':x='{cx}':y='{cy}':d=1:s={w}x{h}:fps={fps},setsar=1")
    ffmpeg(["-loop", "1", "-i", str(image), "-vf", vf, "-frames:v", str(n), "-c:v", "libx264", "-preset", "veryfast",
            "-crf", str(crf), "-pix_fmt", "yuv420p", str(out)])
    return out


# ---------------------------------------------------------------- âm thanh
def mix_audio(out: Path, total: float, voice: Path | None = None, clip_audio: Path | None = None,
              clip_volume: float = 0.5, music: Path | None = None, music_volume: float = 0.12,
              ducking: bool = True) -> Path | None:
    """Trộn lời đọc + âm thanh gốc của clip + nhạc nền (nhạc tự nhỏ lại khi có lời đọc)."""
    if not (voice or clip_audio or music):
        return None
    if voice and not clip_audio and not music:
        return voice
    # đệm mọi nguồn cho đủ tổng thời lượng (sidechaincompress dừng khi nguồn ngắn nhất hết)
    fmt = f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,apad=whole_dur={total:.3f}"
    args, chains, mix = [], [], []
    idx = 0
    v_label = None
    if voice:
        args += ["-i", str(voice)]
        if music and ducking:
            chains.append(f"[{idx}:a]{fmt},asplit=2[v][vsc]")
            v_label = "[vsc]"
        else:
            chains.append(f"[{idx}:a]{fmt}[v]")
        mix.append("[v]")
        idx += 1
    if clip_audio:
        args += ["-i", str(clip_audio)]
        chains.append(f"[{idx}:a]{fmt},volume={clip_volume:.3f}[c]")
        mix.append("[c]")
        idx += 1
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
        fade = max(total - 2.0, 0)
        chains.append(f"[{idx}:a]{fmt},atrim=0:{total:.3f},asetpts=N/SR/TB,volume={music_volume:.3f},"
                      f"afade=t=in:d=1,afade=t=out:st={fade:.3f}:d=2[m0]")
        if v_label:
            chains.append(f"[m0]{v_label}sidechaincompress=threshold=0.02:ratio=10:attack=40:release=600[m]")
        else:
            chains.append("[m0]anull[m]")
        mix.append("[m]")
    chains.append("".join(mix) + f"amix=inputs={len(mix)}:duration=longest:normalize=0,"
                  f"atrim=0:{total:.3f},alimiter=limit=0.95[out]")
    ffmpeg([*args, "-filter_complex", ";".join(chains), "-map", "[out]", "-ar", "44100", "-ac", "2",
            "-c:a", "pcm_s16le", str(out)])
    return out


def clip_audio_segment(clip: Path, dst: Path, seconds: float) -> Path:
    """Lấy âm thanh gốc của clip, cắt/đệm cho đúng độ dài cảnh (clip không có tiếng → im lặng)."""
    if has_audio(clip):
        ffmpeg(["-i", str(clip), "-vn", "-af", f"apad=whole_dur={seconds:.3f},atrim=0:{seconds:.3f}",
                "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst)])
    else:
        ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{seconds:.3f}", "-c:a", "pcm_s16le", str(dst)])
    return dst


def check_ffmpeg() -> dict:
    """Kiểm tra ffmpeg có libx264 và libass (in cứng phụ đề) không."""
    exe = ffmpeg_exe()
    out = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", creationflags=_NO_WINDOW).stdout
    enc = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", creationflags=_NO_WINDOW).stdout
    return {"exe": exe, "subtitles_filter": " subtitles " in out, "libx264": "libx264" in enc,
            "mov_text": "mov_text" in enc}
