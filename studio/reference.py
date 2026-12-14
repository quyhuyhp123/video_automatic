"""Tài liệu tham khảo & skill.

Người dùng đưa link TikTok/YouTube hoặc file (video, ảnh, PDF, Word, văn bản). App lấy về:
- chữ: tiêu đề, mô tả, phụ đề hoặc lời nói (chuyển giọng nói thành chữ), nội dung tài liệu;
- hình: khung hình ở giữa từng cảnh quay (dò điểm chuyển cảnh) hoặc chính ảnh đã tải lên;
- bản sao gọn của video/âm thanh gốc để AI xem & nghe trực tiếp và để cắt tiếng động.
AI xem tất cả rồi viết hướng dẫn kịch bản, phong cách hình, **dàn nhân vật** (kèm ảnh cắt từ khung hình gốc)
và **thư viện âm thanh** (tiếng động, giọng nhân vật, đoạn nhạc cắt đúng chỗ trong video gốc).

Mô hình xem được video (Antigravity CLI) thì xem & nghe nguyên video; mô hình khác xem ảnh ghép đánh số các
khung hình (không nghe được tiếng nên không có thư viện âm thanh).

Một bộ tài liệu đã phân tích lưu được thành **skill** trong thư mục `skills/<tên>/`
(bản nháp của dự án nằm ở `projects/<dự án>/ref/`):
    skill.json    nguồn, chữ đã trích, kết quả phân tích, dàn nhân vật, thư viện âm thanh
    frames/       khung hình và ảnh tham khảo
    media/        bản sao gọn của video/âm thanh gốc (≤ 960px, ≤ 5 phút) để xem/nghe/cắt lại
    characters/   ảnh từng nhân vật cắt từ khung hình gốc → ảnh mẫu khi vẽ khung hình
    sounds/       tiếng động, giọng nhân vật, đoạn nhạc cắt từ video gốc
Lần sau chỉ cần chọn skill: nhân vật, phong cách và âm thanh giữ nguyên như video gốc.
"""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Callable

from . import media
from .base import ProviderError
from .config import ROOT
from .llm import LLMProvider, complete_json, extract_json, task_file

Log = Callable[[str], None]

SKILLS_DIR = ROOT / "skills"
SKILLS_DIR.mkdir(exist_ok=True)
WHISPER_DIR = ROOT / "models" / "whisper"

TEXT_EXT = {".txt", ".md", ".srt", ".vtt", ".csv", ".json", ".html", ".htm"}
DOC_EXT = {".pdf", ".docx"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
UPLOAD_TYPES = sorted(e.lstrip(".") for e in TEXT_EXT | DOC_EXT | IMG_EXT | VIDEO_EXT | AUDIO_EXT)

MAX_TEXT_PER_SOURCE = 12000   # ký tự chữ giữ lại cho mỗi nguồn
MAX_TEXT_TO_LLM = 40000       # tổng ký tự gửi AI khi phân tích
FRAMES_PER_VIDEO = 12         # khung hình mỗi video (giữa các cảnh quay)
FRAME_SIDE = 1280             # cạnh dài tối đa của khung hình lưu lại
MAX_FRAMES = 64               # tổng khung hình đưa AI xem (qua ảnh ghép đánh số)
MAX_IMAGES_TO_LLM = 16        # ảnh rời tối đa trong một lần hỏi AI
MAX_STYLE_REFS = 3            # ảnh tham khảo phong cách gửi kèm khi vẽ
MAX_CAST = 8                  # số nhân vật tối đa
MAX_SOUNDS = 30               # số đoạn âm thanh tối đa trong thư viện
MEDIA_SECONDS = 300           # giữ tối đa 5 phút đầu của mỗi video/âm thanh
MEDIA_SIDE = 960              # cạnh dài của bản sao video giữ lại
SOUND_KINDS = {"sfx": "tiếng động", "voice": "giọng nhân vật", "music": "nhạc"}


def slugify(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    t = re.sub(r"[^\w\s-]", "", t.encode("ascii", "ignore").decode()).strip().lower()
    return re.sub(r"[\s_-]+", "-", t)[:40] or "skill"


def _clip(text: str, n: int = MAX_TEXT_PER_SOURCE) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    return text if len(text) <= n else text[:n] + "\n…(cắt bớt)"


# ---------------------------------------------------------------- đọc chữ
def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1258", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if path.suffix.lower() in (".srt", ".vtt"):
        return subtitles_to_text(text)
    if path.suffix.lower() in (".html", ".htm"):
        text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
    return text


def read_pdf(path: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages[:60])


def read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def subtitles_to_text(text: str) -> str:
    """Phụ đề SRT/VTT → chữ liền mạch (bỏ mốc thời gian, bỏ dòng lặp của phụ đề tự động)."""
    out: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"<[^>]+>", "", line).strip()
        if (not line or line.isdigit() or "-->" in line or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE"))):
            continue
        if out and (line == out[-1] or out[-1].endswith(line)):
            continue
        out.append(line)
    return " ".join(out)


# ---------------------------------------------------------------- video / âm thanh
def keep_media(src: Path, media_dir: Path, stem: str, video: bool) -> str:
    """Bản sao gọn của video (≤ 960px, ≤ 5 phút, giữ tiếng) hoặc âm thanh: để AI xem/nghe lại và cắt tiếng động.
    Trả tên file trong media_dir ('' nếu không làm được)."""
    media_dir.mkdir(parents=True, exist_ok=True)
    try:
        has_a = media.has_audio(src)
        if video:
            dst = media_dir / f"{stem}.mp4"
            vf = (f"scale='min({MEDIA_SIDE},iw)':'min({MEDIA_SIDE},ih)':force_original_aspect_ratio=decrease,"
                  "scale=trunc(iw/2)*2:trunc(ih/2)*2")
            media.ffmpeg(["-i", str(src), "-t", str(MEDIA_SECONDS), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                          "-crf", "28", "-pix_fmt", "yuv420p",
                          *(["-c:a", "aac", "-b:a", "128k"] if has_a else ["-an"]), "-movflags", "+faststart", str(dst)])
        else:
            if not has_a:
                return ""
            dst = media_dir / f"{stem}.m4a"
            media.ffmpeg(["-i", str(src), "-t", str(MEDIA_SECONDS), "-vn", "-c:a", "aac", "-b:a", "128k", str(dst)])
        return dst.name if dst.exists() else ""
    except media.MediaError:
        return ""


def pick_times(total: float, cuts: list[float], n: int) -> list[float]:
    """Một khung ở giữa mỗi cảnh quay (theo điểm chuyển cảnh). Nhiều cảnh hơn n thì chọn rải đều; ít hơn thì bù
    thêm khung rải đều theo thời gian (tránh trùng chỗ đã có)."""
    bounds = [0.0, *sorted(c for c in cuts if 0.2 < c < total - 0.2), total]
    mids = [(a + b) / 2 for a, b in zip(bounds, bounds[1:]) if b - a >= 0.4]
    mids = [t for t in mids if total * 0.02 <= t <= total * 0.98]
    if len(mids) > n:
        step = len(mids) / n
        mids = [mids[int(i * step + step / 2)] for i in range(n)]
    gap = total / (2 * n)
    for i in range(n):
        if len(mids) >= n:
            break
        t = total * (0.05 + 0.9 * (i + 0.5) / n)
        if all(abs(t - m) > gap for m in mids):
            mids.append(t)
    return sorted(mids)[:n]


def video_frames(video: Path, out_dir: Path, prefix: str, n: int = FRAMES_PER_VIDEO,
                 scan: Path | None = None) -> tuple[list[Path], list[float]]:
    """Khung hình ở giữa các cảnh quay (dò chuyển cảnh trên `scan` – bản sao nhỏ – cho nhanh), JPEG ≤ 1280px.
    Trả (danh sách ảnh, thời điểm từng ảnh)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        total = media.duration(video)
    except media.MediaError:
        total = 0
    if total <= 0:
        return [], []
    try:
        cuts = media.scene_changes(scan or video)
    except media.MediaError:
        cuts = []
    frames, times = [], []
    for i, t in enumerate(pick_times(total, cuts, n)):
        dst = out_dir / f"{prefix}_{i + 1:02d}.jpg"
        try:
            media.ffmpeg(["-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf",
                          f"scale='min({FRAME_SIDE},iw)':'min({FRAME_SIDE},ih)':force_original_aspect_ratio=decrease",
                          "-q:v", "2", str(dst)])
        except media.MediaError:
            continue
        if dst.exists():
            frames.append(dst)
            times.append(round(t, 2))
    return frames, times


def contact_sheets(frames: list[Path], out_dir: Path) -> list[tuple[Path, int, int]]:
    """Ghép khung hình thành vài ảnh lưới, mỗi ô ghi số khung (#1, #2…) ở góc: AI xem được nhiều khung hình
    trong ít ảnh và gọi đúng số khung. Trả [(ảnh ghép, số khung đầu, số khung cuối)]."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    if not frames:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes = []
    for f in frames:
        with Image.open(f) as im:
            sizes.append(im.size[0] / max(1, im.size[1]))
    a = sorted(sizes)[len(sizes) // 2]
    if a < 0.8:          # dọc (TikTok/Shorts)
        cols, rows, ch = 4, 2, 640
    elif a <= 1.25:      # vuông
        cols, rows, ch = 3, 3, 420
    else:                # ngang
        cols, rows, ch = 3, 3, 360
    cw = int(round(ch * a))
    per = cols * rows
    try:
        font = ImageFont.load_default(size=max(18, ch // 11))
    except TypeError:  # Pillow cũ
        font = ImageFont.load_default()
    sheets = []
    for k in range(0, len(frames), per):
        chunk = frames[k:k + per]
        r = -(-len(chunk) // cols)
        sheet = Image.new("RGB", (cols * cw + (cols - 1) * 6, r * ch + (r - 1) * 6), (24, 24, 24))
        for j, f in enumerate(chunk):
            with Image.open(f) as im:
                cell = ImageOps.pad(im.convert("RGB"), (cw, ch), color=(24, 24, 24))
            x, y = (j % cols) * (cw + 6), (j // cols) * (ch + 6)
            sheet.paste(cell, (x, y))
            d = ImageDraw.Draw(sheet)
            label = f"#{k + j + 1}"
            box = d.textbbox((0, 0), label, font=font)
            d.rectangle((x, y, x + box[2] + 14, y + box[3] + 10), fill=(0, 0, 0))
            d.text((x + 7, y + 4), label, fill=(255, 230, 0), font=font)
        dst = out_dir / f"sheet_{k // per + 1:02d}.jpg"
        sheet.save(dst, "JPEG", quality=88)
        sheets.append((dst, k + 1, k + len(chunk)))
    return sheets


_whisper = None


def transcribe(path: Path, log: Log) -> str:
    """Giọng nói → chữ bằng faster-whisper (chạy CPU, offline sau lần tải model đầu tiên ~480 MB)."""
    global _whisper
    if not media.has_audio(path):
        return ""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log("⚠️ Chưa cài faster-whisper nên bỏ qua phần lời nói.")
        return ""
    if _whisper is None:
        log("Đang nạp model nhận giọng nói (lần đầu tải ~480 MB vào models/whisper)…")
        WHISPER_DIR.mkdir(parents=True, exist_ok=True)
        _whisper = WhisperModel("small", device="cpu", compute_type="int8", download_root=str(WHISPER_DIR))
    wav = path.with_name(path.stem + ".16k.wav")
    media.ffmpeg(["-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-t", "900", str(wav)])
    try:
        log("Đang nghe và chép lại lời nói…")
        import wave
        import numpy as np
        with wave.open(str(wav), "rb") as w:  # tự đọc WAV 16 kHz mono, không cần thư viện av
            audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
        segments, info = _whisper.transcribe(audio, vad_filter=True, beam_size=1)
        text = " ".join(s.text.strip() for s in segments)
        log(f"Đã chép lời nói ({info.language}, {len(text)} ký tự).")
        return text
    finally:
        wav.unlink(missing_ok=True)


# ---------------------------------------------------------------- nguồn
def _source(kind: str, label: str, **kw) -> dict:
    return {"kind": kind, "label": label, "title": kw.get("title", ""), "text": kw.get("text", ""),
            "frames": kw.get("frames", []), "times": kw.get("times", []), "media": kw.get("media", ""),
            "note": kw.get("note", "")}


def _ingest_av(src: Path, work: Path, idx: int, is_video: bool, want_speech: bool, log: Log,
               speech: str | None = None) -> dict:
    """Video/âm thanh: giữ bản sao gọn, lấy khung hình ở các cảnh quay, chép lời nói (nếu chưa có phụ đề)."""
    stem = f"s{idx:02d}"
    kept = keep_media(src, work / "media", stem, is_video)
    frames, times = [], []
    if is_video:
        frames, times = video_frames(src, work / "frames", stem, scan=(work / "media" / kept) if kept else None)
    if speech is None:
        speech = transcribe(src, log) if want_speech else ""
    return {"frames": [f.name for f in frames], "times": times, "media": kept, "speech": speech}


def ingest_file(name: str, data: bytes, work: Path, idx: int, want_speech: bool, log: Log) -> dict:
    ext = Path(name).suffix.lower()
    tmp = work / "tmp" / f"src{idx}{ext}"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(data)
    frames_dir = work / "frames"
    try:
        if ext in IMG_EXT:
            dst = frames_dir / f"s{idx:02d}_img.jpg"
            frames_dir.mkdir(parents=True, exist_ok=True)
            from PIL import Image
            img = Image.open(tmp).convert("RGB")
            img.thumbnail((FRAME_SIDE, FRAME_SIDE))
            img.save(dst, "JPEG", quality=92)
            return _source("image", name, frames=[dst.name])
        if ext in VIDEO_EXT or ext in AUDIO_EXT:
            av = _ingest_av(tmp, work, idx, ext in VIDEO_EXT, want_speech, log)
            log(f"✔ {name}: {len(av['frames'])} khung hình" + (" · đã giữ bản sao để AI xem/nghe" if av["media"] else ""))
            return _source("video" if ext in VIDEO_EXT else "audio", name, text=_clip(av["speech"]),
                           frames=av["frames"], times=av["times"], media=av["media"])
        if ext == ".pdf":
            return _source("doc", name, text=_clip(read_pdf(tmp)))
        if ext == ".docx":
            return _source("doc", name, text=_clip(read_docx(tmp)))
        if ext in TEXT_EXT:
            return _source("doc", name, text=_clip(read_text_file(tmp)))
        return _source("doc", name, note=f"Không đọc được loại file {ext}.")
    finally:
        tmp.unlink(missing_ok=True)


# TikTok: format_id kết thúc "-0" nằm trên máy chủ v16 (thường nhanh), "-1" trên v19.
FORMAT_TRIES = [
    "best[format_id$=-0][vcodec^=h264]/best[format_id$=-0]/best[height<=1080][ext=mp4]/best[height<=1080]/best",
    "best[format_id$=-1]/worst[ext=mp4]/worst",
]


def _js_runtimes() -> dict:
    """Trình chạy JavaScript cho yt-dlp (YouTube bắt buộc): Deno nếu có, nếu không dùng Node."""
    from .llm import find_exe
    for name in ("deno", "node", "bun"):
        exe = find_exe(name)
        if exe:
            return {name: {"path": exe}}
    return {}


def fetch_link(url: str, work: Path, idx: int, want_speech: bool, log: Log) -> dict:
    """Link TikTok / YouTube / trang video khác (yt-dlp): lấy tiêu đề, mô tả, phụ đề/lời nói, khung hình và bản sao gọn."""
    import yt_dlp
    from .config import ffmpeg_exe

    dl = work / "tmp" / f"link{idx}"
    shutil.rmtree(dl, ignore_errors=True)
    dl.mkdir(parents=True, exist_ok=True)
    opts = {
        "outtmpl": str(dl / "video.%(ext)s"), "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
        "writesubtitles": True, "writeautomaticsub": True, "subtitlesformat": "vtt/srt/best",
        "subtitleslangs": ["vi", "vi-*", "en", "en-*", "-live_chat"], "ignoreerrors": False,
        "ffmpeg_location": ffmpeg_exe(), "socket_timeout": 25, "retries": 1,
        "js_runtimes": _js_runtimes(),  # YouTube cần chạy JavaScript để lấy link video
    }
    log(f"Đang tải {url} …")
    info, err = None, None
    for fmt in FORMAT_TRIES:  # máy chủ video có thể không phản hồi (vd. TikTok v19): thử định dạng khác
        try:
            with yt_dlp.YoutubeDL({**opts, "format": fmt}) as ydl:
                info = ydl.extract_info(url, download=True) or {}
            break
        except Exception as e:
            err = e
            for p in dl.iterdir():
                if p.suffix.lower() in VIDEO_EXT or p.name.endswith(".part"):
                    p.unlink(missing_ok=True)
            if "Unsupported URL" in str(e) or "Private" in str(e):
                break
    if info is None:  # thử lấy thông tin, không tải video (vd. video bị chặn tải)
        log(f"⚠️ Không tải được video ({str(err)[:160]}). Thử chỉ lấy thông tin…")
        try:
            with yt_dlp.YoutubeDL({**opts, "skip_download": True}) as ydl:
                info = ydl.extract_info(url, download=True) or {}
        except Exception as e2:
            shutil.rmtree(dl, ignore_errors=True)
            return _source("link", url, note=f"Không mở được link: {str(e2)[:300]}")
    try:
        title = info.get("title") or ""
        meta = [f"Title: {title}"]
        for key, lab in (("uploader", "Channel"), ("description", "Description"), ("duration", "Duration (s)")):
            if info.get(key):
                meta.append(f"{lab}: {info[key]}")
        if info.get("tags"):
            meta.append("Tags: " + ", ".join(info["tags"][:20]))
        subs = sorted(dl.glob("*.vtt")) + sorted(dl.glob("*.srt"))
        speech = None
        if subs:
            speech = subtitles_to_text(subs[0].read_text(encoding="utf-8", errors="ignore"))
            log(f"Đã lấy phụ đề ({len(speech)} ký tự).")
        videos = [p for p in dl.iterdir() if p.suffix.lower() in VIDEO_EXT]
        av = (_ingest_av(videos[0], work, idx, True, want_speech, log, speech) if videos
              else {"frames": [], "times": [], "media": "", "speech": speech or ""})
        text = "\n".join(meta) + ("\n\nSpoken words / subtitles:\n" + av["speech"] if av["speech"] else "")
        note = "" if videos else "Chỉ lấy được thông tin, không tải được video nên không có khung hình."
        log(f"✔ {title or url}: {len(av['frames'])} khung hình"
            + (" · đã giữ bản sao để AI xem/nghe" if av["media"] else ""))
        return _source("link", url, title=title, text=_clip(text), frames=av["frames"], times=av["times"],
                       media=av["media"], note=note)
    finally:
        shutil.rmtree(dl, ignore_errors=True)


MAX_LOCAL_FILES = 12


def local_files(lines: list[str]) -> tuple[list[Path], list[str]]:
    """Đường dẫn file/thư mục trên máy (dán vào ô link) → các file đọc được. Thư mục: lấy các file bên trong."""
    ok_ext = {"." + e for e in UPLOAD_TYPES}
    found: list[Path] = []
    bad: list[str] = []
    for raw in lines:
        s = raw.strip().strip("'\"").strip()
        if not s:
            continue
        p = Path(s).expanduser()
        try:
            if p.is_dir():
                inner = sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() in ok_ext)
                found += inner
                if not inner:
                    bad.append(f"{s} (thư mục không có file video/ảnh/tài liệu)")
            elif p.is_file() and p.suffix.lower() in ok_ext:
                found.append(p)
            else:
                bad.append(s)
        except OSError:
            bad.append(s)
    return list(dict.fromkeys(found))[:MAX_LOCAL_FILES], bad


def collect(links: list[str], files: list[tuple[str, bytes]], work: Path, want_speech: bool, log: Log) -> list[dict]:
    """Xử lý toàn bộ link và file vào thư mục work (xoá nội dung cũ)."""
    shutil.rmtree(work, ignore_errors=True)
    (work / "frames").mkdir(parents=True, exist_ok=True)
    sources = []
    for i, url in enumerate(links, 1):
        sources.append(fetch_link(url, work, i, want_speech, log))
    for j, (name, data) in enumerate(files, len(links) + 1):
        log(f"Đang đọc {name} …")
        sources.append(ingest_file(name, data, work, j, want_speech, log))
    shutil.rmtree(work / "tmp", ignore_errors=True)
    return sources


# ---------------------------------------------------------------- phân tích bằng AI
def _frame_list(sources: list[dict], folder: Path) -> list[Path]:
    """Mọi khung hình theo thứ tự nguồn: khung thứ N (đếm từ 1) là '#N' trong prompt và ảnh ghép."""
    return [folder / "frames" / f for s in sources for f in s.get("frames", [])
            if (folder / "frames" / f).exists()][:MAX_FRAMES]


def _media_list(sources: list[dict], folder: Path) -> list[tuple[int, Path]]:
    """[(số thứ tự nguồn, file video/âm thanh đã giữ)]."""
    return [(n, folder / "media" / s["media"]) for n, s in enumerate(sources, 1)
            if s.get("media") and (folder / "media" / s["media"]).exists()]


def _frame_no(x) -> int | None:
    m = re.search(r"\d+", str(x))
    return int(m.group()) if m else None


def _study_prompt(sources: list[dict], goal: str, frame_count: int, see: str,
                  text: bool, cast: bool, sounds: bool) -> str:
    """Prompt xem tài liệu. see = phần mô tả AI đang nhìn/nghe những file nào."""
    blocks, budget, first = [], MAX_TEXT_TO_LLM, 1
    for n, s in enumerate(sources, 1):
        body = s.get("text", "")[:max(0, budget)] if text else ""
        budget -= len(body)
        k = len(s.get("frames", []))
        last = min(first + k - 1, frame_count)
        note = ""
        if k and first <= frame_count:
            when = ""
            if s.get("times"):
                when = " (at " + ", ".join(f"{t:g}s" for t in s["times"][:last - first + 1]) + ")"
            note = f" Frames #{first}–#{last} are stills from it{when}."
        first += k
        blocks.append(f"### Source {n} ({s['kind']}): {s.get('title') or s['label']}.{note}\n{body or ''}".rstrip())
    fields = []
    if text:
        fields += [
            ' "summary_vi": "2-4 sentences in Vietnamese: what the references are about and what makes them work"',
            ' "content_notes": "English. Key facts, ideas, arguments or story beats worth reusing in a new script (bullet-like lines)"',
            ' "script_guide": "English. How to write the script like these references: hook type, structure, pacing, '
            'shot length, tone, narration/dialogue style, humor, call to action"',
            ' "style_anchor": "English, 1-2 sentences for a text-to-image/video model, added to EVERY scene: only HOW things '
            'are rendered (2D/3D, medium, line work, shading, texture, lighting quality, color grading). Do NOT mention '
            'any place, props, characters, story events or aspect ratio. No brands or real people"',
            f' "best_frames": [up to {MAX_STYLE_REFS} frame numbers that best show the overall visual style]',
        ]
    if cast:
        fields.append(
            ' "cast": [{"name": "short English name to refer to them, e.g. \'Fat Cat\', \'Horse Boss\'", '
            '"name_vi": "Vietnamese name", "main": true only for the protagonist, '
            '"look": "English, one dense sentence for an image model: species / body shape and size, face, eyes, '
            'fur/skin/hair colors and patterns, clothing and accessories that stay the same", '
            '"voice": "English: how they sound (timbre, pitch, typical noises), \'\' if never heard", '
            '"frames": [up to 3 frame numbers where this character is LARGE, SHARP, mostly front-facing and NOT '
            'covered by captions or other characters, best first]}]')
    if sounds:
        fields += [
            ' "music": "English: the background music (genre, tempo feel, instruments, mood, where it changes); \'\' if none"',
            ' "sound_notes": "English: how sound is used: sound-effect density, timing on cuts and actions, character '
            'voices, silences for comedy"',
            ' "sounds": [{"media": number of the media file in the FILES list, "start": seconds, "end": seconds, '
            '"kind": "sfx" or "voice" or "music", "label": "short English label, e.g. \'coins pouring\', '
            '\'cat angry growl\', \'cartoon boom\'", "label_vi": "Vietnamese label", '
            '"character": "cast name making the sound or \'\'", "emotion": "for voices: angry, crying, laughing, '
            'shocked... or \'\'", "words": "spoken words if any, else \'\'"}]',
        ]
    rules = []
    if cast:
        rules.append(f'- "cast": every recurring character (people, animals, mascots, objects with a face) seen in at '
                     f'least 2 frames or clearly important, protagonist first, at most {MAX_CAST}. Describe only what you '
                     'SEE; use frame numbers exactly as written on the images (#N).')
    if sounds:
        rules.append(f'- "sounds": up to {MAX_SOUNDS} distinct REUSABLE sound moments you HEAR: sound effects (impacts, '
                     'whooshes, pops, coins/money, explosions, glass, footsteps, cartoon accents...), each character\'s '
                     'characteristic vocal reactions (angry, crying, laughing, shocked...) and 1-3 clean background-'
                     'music passages (8-30 s, kind "music"). Times in seconds from the start of THAT media file, '
                     'accurate to 0.1 s; sfx and voice 0.2-6 s long. Prefer clean moments not covered by narration.')
    goal_line = f"The user says what they want: {goal.strip()}\n" if goal.strip() else ""
    return f"""You are a video director's assistant. The user collected the reference material below (TikTok / YouTube
videos, documents, images) because their next AI-generated short videos must look, sound and feel like it, with
THE SAME CHARACTERS as in the references.
{goal_line}
{chr(10).join(blocks)}

{see}

Study everything, then output ONLY valid JSON (no markdown) with exactly these keys:
{{
{(',' + chr(10)).join(fields)}
}}
{chr(10).join(rules)}"""


def _study(llm: LLMProvider, sources: list[dict], folder: Path, goal: str, log: Log,
           text: bool = True, cast: bool = True, sounds: bool = True) -> tuple[dict, list[Path], bool]:
    """Cho AI xem tài liệu. Trả (JSON, danh sách khung hình theo số #, có xem/nghe nguyên video không)."""
    frames = _frame_list(sources, folder)
    sheets_dir = folder / "tmp_sheets"
    shutil.rmtree(sheets_dir, ignore_errors=True)
    sheets = contact_sheets(frames, sheets_dir)
    av = _media_list(sources, folder)
    watch = bool(llm.sees_video and av)
    sounds = sounds and watch
    try:
        if watch:
            files = [p for _, p in av] + [s for s, _, _ in sheets]
            names = [task_file(n, p) for n, p in enumerate(files, 1)]
            lines = [f"- {names[i]} = media {i + 1}: the {'video' if p.suffix == '.mp4' else 'audio'} of Source {n} "
                     f"(first {MEDIA_SECONDS // 60} minutes at most)" for i, (n, p) in enumerate(av)]
            lines += [f"- {names[len(av) + j]} = contact sheet with frames #{a}–#{b}" for j, (_, a, b) in enumerate(sheets)]
            see = ("FILES in the current working directory:\n" + "\n".join(lines) +
                   "\nWATCH every video completely: look at the pictures AND LISTEN to the audio track. Each cell of a "
                   "contact sheet is one still frame with its number written in the top-left corner (#N).")
            log(f"{llm.label} đang xem và nghe {len(av)} video/âm thanh + {len(frames)} khung hình…")
            answer, task = llm.run_task(_study_prompt(sources, goal, len(frames), see, text, cast, sounds), files,
                                        timeout=1800)
            shutil.rmtree(task, ignore_errors=True)
            data = extract_json(answer)
        else:
            see = ("The attached images are contact sheets: each cell is one still frame from the references with its "
                   "number written in the top-left corner (#N)." if sheets else "There are no images.")
            log(f"{llm.label} đang xem {len(frames)} khung hình (trên {len(sheets)} ảnh ghép) và đọc tài liệu…")
            data = complete_json(llm, _study_prompt(sources, goal, len(frames), see, text, cast, False),
                                 images=[s for s, _, _ in sheets])
    finally:
        shutil.rmtree(sheets_dir, ignore_errors=True)
    if not isinstance(data, dict):
        raise ProviderError(f"AI không trả về phân tích hợp lệ: {json.dumps(data, ensure_ascii=False)[:300]}")
    return data, frames, watch


def new_member(cid: str, name: str, look: str, name_vi: str = "", main: bool = False, voice: str = "",
               frames: list[str] | None = None) -> dict:
    """Một nhân vật trong dàn nhân vật (chưa có ảnh)."""
    return {"id": cid, "name": name, "name_vi": name_vi, "main": main, "look": look, "voice": voice,
            "frames": frames or [], "frame": "", "box": None, "image": ""}


def char_rel(cid: str, suffix: str = "") -> str:
    """Ảnh nhân vật, tính từ thư mục tài liệu: characters/c1.png (đang dùng), suffix "_crop" = ảnh cắt từ video giữ
    lại khi đã vẽ lại sạch, ".clean" = file tạm lúc đang vẽ lại."""
    return f"characters/{cid}{suffix}.png"


def _parse_cast(raw, frames: list[Path]) -> list[dict]:
    cast = []
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict) or not str(c.get("look") or "").strip():
            continue
        nums = [n for n in (_frame_no(x) for x in (c.get("frames") or [])) if n and 1 <= n <= len(frames)]
        cast.append(new_member(f"c{len(cast) + 1}", str(c.get("name") or f"Character {len(cast) + 1}").strip()[:40],
                               str(c["look"]).strip(), name_vi=str(c.get("name_vi") or "").strip()[:60],
                               main=bool(c.get("main")), voice=str(c.get("voice") or "").strip(),
                               frames=list(dict.fromkeys(frames[n - 1].name for n in nums))[:3]))
        if len(cast) >= MAX_CAST:
            break
    main = next((i for i, c in enumerate(cast) if c["main"]), 0)
    for i, c in enumerate(cast):  # chỉ một nhân vật chính (người đầu tiên được đánh dấu), đứng đầu danh sách
        c["main"] = i == main
    cast.sort(key=lambda c: not c["main"])
    return cast


MIN_BOX = 40  # cạnh nhỏ nhất (thang 0..1000) của vùng cắt nhân vật


def _fix_box(box) -> list[float] | None:
    """box_2d [ymin, xmin, ymax, xmax] chuẩn hoá 0..1000 (chấp nhận cả 0..1)."""
    try:
        y0, x0, y1, x1 = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if max(y0, x0, y1, x1) <= 1.0:
        y0, x0, y1, x1 = y0 * 1000, x0 * 1000, y1 * 1000, x1 * 1000
    y0, y1 = sorted((max(0.0, min(1000.0, y0)), max(0.0, min(1000.0, y1))))
    x0, x1 = sorted((max(0.0, min(1000.0, x0)), max(0.0, min(1000.0, x1))))
    if (y1 - y0) < MIN_BOX or (x1 - x0) < MIN_BOX:  # quá nhỏ: coi như không tìm thấy
        return None
    return [round(y0), round(x0), round(y1), round(x1)]


def crop_image(frame: Path, box: list[float] | None, margin: float = 0.08):
    """Ảnh PIL cắt từ khung hình theo box [ymin, xmin, ymax, xmax] (0..1000), nới thêm lề; không có box thì cả
    khung. Thu nhỏ còn tối đa 1024px."""
    from PIL import Image
    with Image.open(frame) as im:
        img = im.convert("RGB")
    W, H = img.size
    if box:
        y0, x0, y1, x1 = box
        bw, bh = (x1 - x0) * W / 1000, (y1 - y0) * H / 1000
        left, top = x0 * W / 1000 - bw * margin, y0 * H / 1000 - bh * margin
        right, bottom = x1 * W / 1000 + bw * margin, y1 * H / 1000 + bh * margin
        img = img.crop((int(max(0, left)), int(max(0, top)), int(min(W, right)), int(min(H, bottom))))
    img.thumbnail((1024, 1024))
    return img


def crop_character(frame: Path, box: list[float] | None, dst: Path, margin: float = 0.08) -> Path:
    """Cắt nhân vật khỏi khung hình gốc theo box (0..1000), nới thêm lề; không có box thì lấy cả khung."""
    img = crop_image(frame, box, margin)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, "PNG")
    return dst


def locate_cast(llm: LLMProvider, cast: list[dict], folder: Path, log: Log) -> None:
    """Hỏi AI khung bao (box_2d) của từng nhân vật trên khung hình rõ nhất rồi cắt ra characters/<id>.png."""
    frames_dir = folder / "frames"
    todo = [c for c in cast if c.get("frames")]
    pics: list[str] = list(dict.fromkeys(f for c in todo for f in c["frames"][:2]))[:MAX_IMAGES_TO_LLM]
    boxes: dict[str, tuple[str, list[float]]] = {}
    if todo and pics and getattr(llm, "sees_images", False):
        lines = [f'- {c["id"]} "{c["name"]}": {c["look"]} (best seen in image(s) '
                 + ", ".join(str(pics.index(f) + 1) for f in c["frames"][:2] if f in pics) + ")"
                 for c in todo if any(f in pics for f in c["frames"][:2])]
        prompt = f"""Locate characters in still frames from a video. The {len(pics)} attached images are numbered 1..{len(pics)}
in the order given (file ref_01 is image 1, ref_02 is image 2, ...).
Characters:
{chr(10).join(lines)}

For each character choose ONE of its listed images where it is seen best and give the bounding box of the WHOLE
character in that image (head to feet if visible, including clothes and accessories; exclude other characters as
much as possible). Output ONLY JSON:
{{"boxes": [{{"id": "c1", "image": 1, "box_2d": [ymin, xmin, ymax, xmax]}}]}}
box_2d is normalized to 0-1000 of that image (0,0 = top-left). Leave a character out if you cannot see it."""
        log(f"{llm.label} đang khoanh vùng {len(todo)} nhân vật trên {len(pics)} khung hình…")
        try:
            data = complete_json(llm, prompt, images=[frames_dir / f for f in pics])
            for b in (data.get("boxes") if isinstance(data, dict) else data) or []:
                if not isinstance(b, dict):
                    continue
                k = _frame_no(b.get("image"))
                box = _fix_box(b.get("box_2d") or b.get("box"))
                if b.get("id") and k and 1 <= k <= len(pics) and box:
                    boxes[str(b["id"])] = (pics[k - 1], box)
        except ProviderError as e:
            log(f"⚠️ Không khoanh vùng được nhân vật ({str(e)[:160]}); dùng nguyên khung hình.")
    for c in cast:
        frame, box = boxes.get(c["id"], (c["frames"][0] if c.get("frames") else "", None))
        if not frame or not (frames_dir / frame).exists():
            continue
        crop_character(frames_dir / frame, box, folder / char_rel(c["id"]))
        c.update(frame=frame, box=box, image=char_rel(c["id"]))


def _tighten(src: Path, start: float, end: float, pad: float = 0.4) -> tuple[float, float]:
    """Gọt đầu/cuối đoạn âm thanh theo độ to: lấy vùng liền quanh chỗ to nhất trong [start, end]."""
    import numpy as np
    a = max(0.0, start - pad)
    try:
        x = media.read_pcm(src, a, end + pad - a, sr=16000)
    except media.MediaError:
        return start, end
    win = 320  # 20 ms
    n = x.size // win
    if n < 3:
        return start, end
    db = 20 * np.log10(np.sqrt(np.mean(x[:n * win].reshape(n, win) ** 2, axis=1)) + 1e-9)
    i0 = min(n - 1, int((start - a) * 50))
    i1 = max(i0 + 1, min(n, int((end - a) * 50)))
    peak = i0 + int(np.argmax(db[i0:i1]))
    if db[peak] < -50:  # im lặng
        return start, end
    thr = max(db[peak] - 30.0, -50.0)
    lo = hi = peak
    while lo > 0 and db[lo - 1] > thr:
        lo -= 1
    while hi < n - 1 and db[hi + 1] > thr:
        hi += 1
    t0, t1 = a + lo / 50 - 0.02, a + (hi + 1) / 50 + 0.06
    return max(0.0, t0), max(t1, t0 + 0.15)


def cut_sound(src: Path, start: float, end: float, dst: Path, music: bool = False) -> Path:
    d = max(0.1, end - start)
    fade = min(0.8 if music else 0.04, d / 3)
    dst.parent.mkdir(parents=True, exist_ok=True)
    media.ffmpeg(["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{d:.3f}", "-vn", "-af",
                  f"afade=t=in:d={min(0.3 if music else 0.01, d / 4):.3f},afade=t=out:st={d - fade:.3f}:d={fade:.3f}",
                  "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst)])
    return dst


def _same_sound(old: list[dict], taken: set[str], src_no: int, kind: str, start: float, end: float) -> str | None:
    """Id của đoạn cũ trùng đoạn mới (cùng nguồn, cùng loại, chồng lên ≥ 50 % đoạn ngắn hơn) chưa ai nhận."""
    best, best_ov = None, 0.0
    for s in old:
        if s.get("id") in taken or s.get("source") != src_no or s.get("kind") != kind:
            continue
        try:
            s0, s1 = float(s["start"]), float(s["end"])
        except (KeyError, TypeError, ValueError):
            continue
        ov = min(end, s1) - max(start, s0)
        if ov > 0 and ov >= 0.5 * min(end - start, s1 - s0) and ov > best_ov:
            best, best_ov = s["id"], ov
    return best


def cut_sounds(items, sources: list[dict], folder: Path, cast: list[dict], log: Log,
               old: list[dict] | None = None, new_id: Callable[[], str] | None = None) -> list[dict]:
    """Cắt các đoạn âm thanh AI đã nghe ra (mốc giờ theo file media thứ k) thành sounds/sndNN.wav.
    Nghe lại (old = thư viện cũ): đoạn trùng đoạn cũ giữ id cũ, để kịch bản đã gắn "snd03" vẫn phát đúng tiếng;
    đoạn mới nhận id mới từ new_id()."""
    av = _media_list(sources, folder)
    names = {c["name"].lower(): c["id"] for c in cast}
    out: list[dict] = []
    used: list[tuple[int, float, float]] = []
    for it in items if isinstance(items, list) else []:
        if len(out) >= MAX_SOUNDS or not isinstance(it, dict):
            break
        try:
            k = int(_frame_no(it.get("media", it.get("video", 1))) or 1)
            start, end = float(it["start"]), float(it["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 1 <= k <= len(av):
            continue
        src_no, src = av[k - 1]
        kind = str(it.get("kind") or "sfx").lower()
        kind = kind if kind in SOUND_KINDS else "sfx"
        try:
            total = media.duration(src)
        except media.MediaError:
            continue
        start = max(0.0, min(start, total - 0.2))
        end = min(total, max(end, start + (3.0 if kind == "music" else 0.4)), start + (30.0 if kind == "music" else 8.0))
        if kind != "music":
            start, end = _tighten(src, start, end)
            end = min(end, total)
        if any(kk == k and min(end, e) - max(start, s) > 0.5 * (end - start) for kk, s, e in used):
            continue  # trùng đoạn đã cắt
        sid = (_same_sound(old or [], {s["id"] for s in out}, src_no, kind, start, end)
               or (new_id() if new_id else f"snd{len(out) + 1:02d}"))
        try:
            cut_sound(src, start, end, folder / "sounds" / f"{sid}.wav", music=kind == "music")
        except media.MediaError as e:
            log(f"⚠️ Không cắt được tiếng '{it.get('label', '')}': {str(e)[:120]}")
            continue
        used.append((k, start, end))
        who = str(it.get("character") or "").strip()
        out.append({"id": sid, "file": f"sounds/{sid}.wav", "kind": kind,
                    "label": str(it.get("label") or kind).strip()[:60], "label_vi": str(it.get("label_vi") or "").strip()[:60],
                    "character": names.get(who.lower(), who), "emotion": str(it.get("emotion") or "").strip()[:30],
                    "words": str(it.get("words") or "").strip()[:200], "source": src_no,
                    "start": round(start, 2), "end": round(end, 2), "duration": round(end - start, 2)})
    if out:
        log(f"Đã cắt {len(out)} đoạn âm thanh vào thư viện của tài liệu.")
    return out


def cast_text(cast: list[dict]) -> tuple[str, str]:
    """(nhân vật chính, các nhân vật khác mỗi dòng một người) dạng chữ, cho prompt cũ chỉ nhận chữ."""
    main = next((c for c in cast if c.get("main")), cast[0] if cast else None)
    character = f"{main['name']}: {main['look']}" if main else ""
    others = "\n".join(f"{c['name']}: {c['look']}" for c in cast if c is not main)
    return character, others


def analyze(llm: LLMProvider, sources: list[dict], work: Path, goal: str = "", log: Log = lambda _: None) -> dict:
    data, frames, watched = _study(llm, sources, work, goal, log)
    if not data.get("style_anchor"):
        raise ProviderError(f"AI không trả về phân tích hợp lệ: {json.dumps(data, ensure_ascii=False)[:300]}")
    best = []
    for x in data.get("best_frames") or []:
        k = _frame_no(x)
        if k and 1 <= k <= len(frames) and frames[k - 1].name not in best:
            best.append(frames[k - 1].name)
    cast = _parse_cast(data.get("cast"), frames)
    if not cast and (data.get("character") or data.get("other_characters")):  # mô hình trả kiểu cũ
        cast = [new_member("c1", "Main character", str(data.get("character")), name_vi="Nhân vật chính", main=True)]
    if cast:
        locate_cast(llm, cast, work, log)
    sounds = cut_sounds(data.get("sounds"), sources, work, cast, log) if watched else []
    character, others = cast_text(cast)
    a = {k: str(data.get(k, "")).strip() for k in ("summary_vi", "content_notes", "script_guide", "style_anchor")}
    a.update(character=character or str(data.get("character") or "").strip(), other_characters=others,
             style_refs=(best or [f.name for f in frames])[:MAX_STYLE_REFS], cast=cast,
             music=str(data.get("music") or "").strip(), sound_notes=str(data.get("sound_notes") or "").strip(),
             sounds=sounds, watched="video" if watched else "frames")
    return a


def refresh(llm: LLMProvider, ref: dict, parts: set[str], log: Log = lambda _: None) -> dict:
    """Làm lại một phần cho bộ tài liệu đã có: 'cast' (tìm & cắt lại ảnh nhân vật), 'sounds' (nghe lại & cắt tiếng)."""
    folder = ref_dir(ref)
    a = ref.setdefault("analysis", {})
    want_sounds = "sounds" in parts and can_listen(llm, ref)
    data, frames, watched = _study(llm, ref.get("sources", []), folder, ref.get("goal", ""), log, text=False,
                                   cast="cast" in parts, sounds=want_sounds)
    if "cast" in parts:
        cast = _parse_cast(data.get("cast"), frames)
        if not cast:
            raise ProviderError("AI không tìm ra nhân vật nào: " + json.dumps(data, ensure_ascii=False)[:200])
        _keep_ids(cast, a)
        shutil.rmtree(folder / "characters", ignore_errors=True)
        locate_cast(llm, cast, folder, log)
        a["cast"] = cast
    if want_sounds and watched:
        for s in a.get("sounds") or []:  # đoạn cũ không được nghe lại thì id của nó cũng không cấp lại
            _retire(a, "sound", s["id"])
        shutil.rmtree(folder / "sounds", ignore_errors=True)
        a["sounds"] = cut_sounds(data.get("sounds"), ref.get("sources", []), folder, a.get("cast", []), log,
                                 old=a.get("sounds") or [], new_id=lambda: _new_id(a, "sound"))
        a["music"] = str(data.get("music") or a.get("music") or "").strip()
        a["sound_notes"] = str(data.get("sound_notes") or a.get("sound_notes") or "").strip()
    save(ref)
    return ref


def _keep_ids(cast: list[dict], a: dict) -> None:
    """Tìm lại nhân vật: nhân vật trùng tên (hoặc tên cũ trước khi đổi) với dàn cũ a["cast"] giữ id cũ (kịch bản đã
    viết ghi "cast": ["c2"] và thư viện âm thanh ghi "character": "c2" vẫn trỏ đúng người); nhân vật mới nhận id chưa
    từng dùng."""
    by_name: dict[str, dict] = {}
    for o in a.get("cast") or []:
        _retire(a, "cast", o["id"])  # người cũ không tìm lại được: id của họ không cấp lại
        for n in [o.get("name", ""), *(o.get("aka") or [])]:
            by_name.setdefault(str(n).strip().lower(), o)
    used: set[str] = set()
    for c in cast:
        o = by_name.get(c["name"].strip().lower())
        c["id"] = o["id"] if o and o["id"] not in used else ""
        if c["id"]:
            used.add(c["id"])
            if o.get("aka"):
                c["aka"] = list(o["aka"])
    for c in cast:
        if not c["id"]:
            c["id"] = _new_id(a, "cast")


def _new_id(a: dict, kind: str) -> str:
    """Id mới chưa từng dùng trong bộ tài liệu ("cast" → c7, "sound" → snd12), kể cả id đã xoá: kịch bản cũ ghi id
    của nhân vật/tiếng đã xoá không bị trỏ nhầm sang người/tiếng thêm sau. Bộ đếm lưu ở a["id_seq"]."""
    prefix, items = ("c", a.get("cast")) if kind == "cast" else ("snd", a.get("sounds"))
    seq = a.setdefault("id_seq", {})
    nums = [int(x["id"][len(prefix):]) for x in items or []
            if str(x.get("id", "")).startswith(prefix) and x["id"][len(prefix):].isdigit()]
    n = max([int(seq.get(kind, 0)), *nums]) + 1
    seq[kind] = n
    return f"c{n}" if kind == "cast" else f"snd{n:02d}"


def _retire(a: dict, kind: str, xid: str) -> None:
    """Xoá nhân vật/tiếng: ghi số của id vào bộ đếm để id đó không được cấp lại (xem _new_id)."""
    num = xid[1:] if kind == "cast" else xid[3:]
    if num.isdigit():
        seq = a.setdefault("id_seq", {})
        seq[kind] = max(int(seq.get(kind, 0)), int(num))


def current_names(text: str, cast: list[dict]) -> str:
    """Prompt viết lúc nhân vật còn tên cũ → tên hiện tại (tên cũ lưu ở "aka" khi đổi tên). Không đổi tên cũ đang là
    tên của một nhân vật khác."""
    now = {c["name"].strip().lower() for c in cast}
    for c in cast:
        for old in c.get("aka") or []:
            if old.strip() and old.strip().lower() not in now:
                text = re.sub(rf"(?<!\w){re.escape(old.strip())}(?!\w)", lambda _m, n=c["name"]: n, text,
                              flags=re.IGNORECASE)
    return text


def can_listen(llm: LLMProvider, ref: dict | None) -> bool:
    """AI này nghe được tiếng trong video gốc không (cần CLI xem được video + bản sao media)."""
    return bool(ref and llm.sees_video and _media_list(ref.get("sources", []), ref_dir(ref)))


# ---------------------------------------------------------------- bộ tài liệu (nháp trong dự án hoặc skill)
def ref_dir(ref: dict) -> Path:
    return Path(ref["_dir"])


def save_ref(folder: Path, ref: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in ref.items() if k != "_dir"}
    (folder / "skill.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def save(ref: dict) -> None:
    """Lưu bộ tài liệu đang mở (giữ chữ mô tả nhân vật khớp với dàn nhân vật)."""
    a = ref.setdefault("analysis", {})
    if a.get("cast"):
        a["character"], a["other_characters"] = cast_text(a["cast"])
    save_ref(ref_dir(ref), ref)


def load_ref(folder: Path) -> dict | None:
    try:
        ref = json.loads((folder / "skill.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    ref["_dir"] = str(folder)
    return ref


def new_ref(name: str, goal: str, sources: list[dict], analysis: dict) -> dict:
    return {"version": 2, "uid": uuid.uuid4().hex[:12], "name": name, "created": time.strftime("%Y-%m-%d %H:%M"), "goal": goal,
            "sources": sources, "analysis": analysis}


def ref_uid(ref: dict | None) -> str:
    """Mã riêng của bộ tài liệu (giữ nguyên khi lưu nháp thành skill, chép sang máy khác). Kịch bản ghi lại mã này:
    đổi sang bộ tài liệu khác thì id nhân vật/tiếng trong kịch bản (c1, snd02) không còn đúng người/tiếng.
    Bộ tài liệu cũ chưa có mã: tạo và lưu lần đầu được hỏi."""
    if not ref:
        return ""
    if not ref.get("uid"):
        ref["uid"] = uuid.uuid4().hex[:12]
        if ref.get("_dir"):
            save_ref(ref_dir(ref), ref)
    return ref["uid"]


def list_skills() -> list[str]:
    return sorted(p.name for p in SKILLS_DIR.iterdir() if (p / "skill.json").exists())


def _install_skill(src: Path, dst: Path, name: str, ignore=None) -> None:
    """Chép thư mục tài liệu/skill vào skills/<slug> (thay bản cũ) và ghi tên skill."""
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=ignore)
    ref = load_ref(dst) or {}
    ref["name"] = name
    save_ref(dst, ref)


def _user_path(src: Path | str) -> Path:
    """Đường dẫn người dùng dán vào (có thể kèm dấu nháy, khoảng trắng, ~)."""
    return Path(str(src).strip().strip('"')).expanduser()


def create_skill(draft_dir: Path, name: str, overwrite: bool = False) -> str:
    """Chép bộ tài liệu nháp của dự án (kèm ảnh nhân vật, âm thanh, bản sao video) thành skill dùng lại được."""
    slug = slugify(name)
    dst = SKILLS_DIR / slug
    if dst.exists() and not overwrite:
        raise FileExistsError(slug)
    _install_skill(draft_dir, dst, name)
    return slug


def delete_skill(slug: str) -> None:
    shutil.rmtree(SKILLS_DIR / slug, ignore_errors=True)


def find_skill_dirs(src: Path) -> list[Path]:
    """Thư mục skill trong `src`: chính nó (có skill.json) hoặc các thư mục con có skill.json."""
    src = _user_path(src)
    if (src / "skill.json").is_file():
        return [src]
    if not src.is_dir():
        return []
    return sorted(p for p in src.iterdir() if p.is_dir() and (p / "skill.json").is_file())


def import_skills(src: Path | str, overwrite: bool = False) -> list[str]:
    """Thêm skill có sẵn (vd chép từ máy khác) vào skills/: một thư mục skill, thư mục chứa nhiều skill, hoặc file
    .zip của chúng. Trùng tên mà không ghi đè thì thêm hậu tố -2, -3… Trả danh sách slug đã thêm."""
    src = _user_path(src)
    tmp = None
    try:
        if src.is_file() and src.suffix.lower() == ".zip":
            import tempfile
            tmp = Path(tempfile.mkdtemp(prefix="skill_zip_"))
            with zipfile.ZipFile(src) as z:
                for m in z.namelist():  # chặn đường dẫn thoát ra ngoài thư mục giải nén
                    if m.startswith(("/", "\\")) or ".." in Path(m).parts:
                        raise ProviderError(f"File zip có đường dẫn lạ: {m}")
                z.extractall(tmp)
            dirs = find_skill_dirs(tmp) or [p for d in tmp.iterdir() if d.is_dir() for p in find_skill_dirs(d)]
        else:
            dirs = find_skill_dirs(src)
        if not dirs:
            raise ProviderError("Không thấy skill nào (cần thư mục có file skill.json, hoặc thư mục chứa các thư mục "
                                "skill, hoặc file .zip của chúng).")
        out = []
        for d in dirs:
            try:
                data = json.loads((d / "skill.json").read_text(encoding="utf-8"))
            except Exception as e:
                raise ProviderError(f"{d.name}/skill.json hỏng: {e}")
            if not isinstance(data, dict) or "analysis" not in data:
                raise ProviderError(f"{d.name}/skill.json không phải skill của app này.")
            name = str(data.get("name") or d.name)
            slug = slugify(name)
            dst = SKILLS_DIR / slug
            if dst.resolve() == d.resolve():  # đã nằm sẵn trong skills/
                out.append(slug)
                continue
            if dst.exists() and not overwrite:
                k = 2
                while (SKILLS_DIR / f"{slug}-{k}").exists():
                    k += 1
                slug, dst = f"{slug}-{k}", SKILLS_DIR / f"{slug}-{k}"
            _install_skill(d, dst, name, ignore=shutil.ignore_patterns("tmp_sheets", "tmp", "*.part"))
            out.append(slug)
        return out
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def style_ref_paths(ref: dict | None) -> list[Path]:
    if not ref:
        return []
    frames = ref_dir(ref) / "frames"
    return [frames / f for f in ref.get("analysis", {}).get("style_refs", []) if (frames / f).exists()]


def all_frame_paths(ref: dict | None) -> list[Path]:
    if not ref:
        return []
    frames = ref_dir(ref) / "frames"
    return [frames / f for s in ref.get("sources", []) for f in s.get("frames", []) if (frames / f).exists()]


def media_paths(ref: dict | None) -> list[tuple[int, Path]]:
    return _media_list(ref.get("sources", []), ref_dir(ref)) if ref else []


# ---------------------------------------------------------------- dàn nhân vật
def cast_of(ref: dict | None) -> list[dict]:
    """Dàn nhân vật; mỗi người thêm 'path' = ảnh nhân vật (None nếu chưa có)."""
    if not ref:
        return []
    folder = ref_dir(ref)
    out = []
    for c in ref.get("analysis", {}).get("cast") or []:
        p = folder / c["image"] if c.get("image") else None
        out.append({**c, "path": p if p and p.exists() else None})
    return out


def _member(ref: dict, cid: str) -> dict:
    for c in ref.get("analysis", {}).get("cast") or []:
        if c["id"] == cid:
            return c
    raise KeyError(cid)


def recrop(ref: dict, cid: str, frame: str, box: list[float] | None) -> None:
    """Cắt lại ảnh nhân vật từ khung hình khác / vùng khác (box 0..1000, None = cả khung)."""
    c = _member(ref, cid)
    folder = ref_dir(ref)
    crop_character(folder / "frames" / frame, box, folder / char_rel(cid), margin=0.0)
    (folder / char_rel(cid, "_crop")).unlink(missing_ok=True)  # ảnh cắt mới là ảnh gốc mới
    c.update(frame=frame, box=box, image=char_rel(cid), clean=False)
    save(ref)


def set_cast_image(ref: dict, cid: str, data: bytes) -> None:
    """Thay ảnh nhân vật bằng ảnh người dùng tải lên."""
    c = _member(ref, cid)
    media.to_png(data, ref_dir(ref) / char_rel(cid))
    (ref_dir(ref) / char_rel(cid, "_crop")).unlink(missing_ok=True)
    c.update(frame="", box=None, image=char_rel(cid), clean=False)
    save(ref)


def redraw_clean(ref: dict, cid: str, provider, model: str, style_anchor: str, log: Log = lambda _: None) -> Path:
    """Vẽ lại ảnh nhân vật thành ảnh sạch (một mình, toàn thân, nền trơn) bằng nguồn ảnh nhận ảnh mẫu, dùng ảnh
    hiện tại làm mẫu. Ảnh cắt gốc được giữ lại (characters/<id>_crop.png) để quay lại được."""
    from .image import clean_character_prompt
    c = _member(ref, cid)
    folder = ref_dir(ref)
    cur = folder / c["image"] if c.get("image") else None
    if not cur or not cur.exists():
        raise ProviderError(f"{c['name']} chưa có ảnh để vẽ lại.")
    crop = folder / char_rel(cid, "_crop")
    if not c.get("clean") or not crop.exists():  # giữ ảnh cắt từ video (chỉ lần đầu)
        shutil.copyfile(cur, crop)
    src = crop  # luôn vẽ theo ảnh cắt từ video gốc (ảnh thật), không vẽ chồng lên ảnh đã vẽ lại
    tmp = folder / char_rel(cid, ".clean")
    provider.generate(model, clean_character_prompt(style_anchor, c["name"], c["look"]), "9:16", [src], tmp, log)
    tmp.replace(folder / char_rel(cid))
    c.update(image=char_rel(cid), clean=True, crop=char_rel(cid, "_crop"))
    save(ref)
    return folder / c["image"]


def restore_crop(ref: dict, cid: str) -> None:
    """Quay lại ảnh cắt từ video gốc (bỏ ảnh vẽ lại sạch)."""
    c = _member(ref, cid)
    folder = ref_dir(ref)
    crop = folder / (c.get("crop") or char_rel(cid, "_crop"))
    if crop.exists():
        shutil.copyfile(crop, folder / char_rel(cid))
    c.update(image=char_rel(cid), clean=False)
    save(ref)


def add_cast_member(ref: dict, name: str, look: str) -> dict:
    a = ref.setdefault("analysis", {})
    cast = a.setdefault("cast", [])
    cid = _new_id(a, "cast")
    c = new_member(cid, name.strip()[:40] or f"Character {cid[1:]}", look.strip(), main=not cast)
    cast.append(c)
    save(ref)
    return c


def update_cast_member(ref: dict, cid: str, **fields) -> None:
    c = _member(ref, cid)
    new = str(fields.get("name") or "").strip()
    if new and new.lower() != c["name"].strip().lower():  # đổi tên: nhớ tên cũ để sửa prompt đã viết (current_names)
        c["aka"] = [n for n in dict.fromkeys([c["name"], *(c.get("aka") or [])]) if n.lower() != new.lower()][:5]
    if fields.get("main"):
        for o in ref["analysis"]["cast"]:
            o["main"] = False
    c.update({k: v for k, v in fields.items() if k in ("name", "name_vi", "look", "voice", "main")})
    ref["analysis"]["cast"].sort(key=lambda x: not x.get("main"))
    save(ref)


def remove_cast_member(ref: dict, cid: str) -> None:
    cast = ref.get("analysis", {}).get("cast") or []
    c = _member(ref, cid)
    if c.get("image"):
        (ref_dir(ref) / c["image"]).unlink(missing_ok=True)
    cast.remove(c)
    _retire(ref["analysis"], "cast", cid)
    if cast and not any(x.get("main") for x in cast):
        cast[0]["main"] = True
    save(ref)


# ---------------------------------------------------------------- thư viện âm thanh
def sounds_of(ref: dict | None) -> list[dict]:
    """Thư viện âm thanh; mỗi đoạn thêm 'path' (bỏ những đoạn mất file)."""
    if not ref:
        return []
    folder = ref_dir(ref)
    return [{**s, "path": folder / s["file"]} for s in ref.get("analysis", {}).get("sounds") or []
            if (folder / s["file"]).exists()]


def sound_path(ref: dict | None, sid: str) -> Path | None:
    return next((s["path"] for s in sounds_of(ref) if s["id"] == sid), None)


def add_sound(ref: dict, source_no: int, start: float, end: float, label: str, kind: str = "sfx") -> dict:
    """Tự cắt thêm một đoạn từ video gốc (theo số nguồn và giây)."""
    src = dict(media_paths(ref)).get(source_no)
    if not src:
        raise ProviderError("Nguồn này không còn bản sao video/âm thanh để cắt.")
    a = ref.setdefault("analysis", {})
    sounds = a.setdefault("sounds", [])
    sid = _new_id(a, "sound")
    end = min(end, media.duration(src))
    if end - start < 0.1:
        raise ProviderError("Đoạn cắt quá ngắn.")
    cut_sound(src, start, end, ref_dir(ref) / "sounds" / f"{sid}.wav", music=kind == "music")
    s = {"id": sid, "file": f"sounds/{sid}.wav", "kind": kind if kind in SOUND_KINDS else "sfx",
         "label": label.strip()[:60] or kind, "label_vi": label.strip()[:60], "character": "", "emotion": "",
         "words": "", "source": source_no, "start": round(start, 2), "end": round(end, 2),
         "duration": round(end - start, 2)}
    sounds.append(s)
    save(ref)
    return s


def remove_sound(ref: dict, sid: str) -> None:
    sounds = ref.get("analysis", {}).get("sounds") or []
    for s in list(sounds):
        if s["id"] == sid:
            (ref_dir(ref) / s["file"]).unlink(missing_ok=True)
            sounds.remove(s)
            _retire(ref["analysis"], "sound", sid)
    save(ref)


def sound_label(s: dict) -> str:
    who = f" · {s['character']}" if s.get("character") else ""
    emo = f" ({s['emotion']})" if s.get("emotion") else ""
    return f"{s.get('label_vi') or s['label']}{who}{emo} · {s.get('duration', 0):.1f}s"


# ---------------------------------------------------------------- chèn vào prompt viết kịch bản
def script_context(ref: dict | None) -> str:
    """Đoạn chữ chèn vào prompt viết kịch bản: cách viết, nội dung, dàn nhân vật (id) và thư viện âm thanh (id)."""
    if not ref:
        return ""
    a = ref.get("analysis", {})
    material = "\n\n".join(f"[{s['label']}]\n{s['text']}" for s in ref.get("sources", []) if s.get("text"))
    cast = a.get("cast") or []
    if cast:
        cast_block = ("- CAST from the references (reference pictures of each are given to the image model). Use these "
                      "exact names in shot prompts and list, for every shot, the ids of the characters on screen in "
                      "\"cast\":\n" + "\n".join(f"  {c['id']} = {c['name']}{' (protagonist)' if c.get('main') else ''}: "
                                                 f"{c['look']}" + (f" Voice: {c['voice']}" if c.get("voice") else "")
                                                 for c in cast) + "\n")
    elif a.get("other_characters"):
        cast_block = ("- Recurring characters from the references (when one of them appears in a shot, describe them "
                      f"with exactly this look):\n{a['other_characters']}\n")
    else:
        cast_block = ""
    snd = sounds_of(ref)
    sound_block = ""
    if snd:
        sound_block = ("- SOUND LIBRARY: real sounds cut from the reference videos. When a shot's action fits one, add it "
                       "to that shot's \"sfx\" as {\"id\": ..., \"at\": seconds from the shot start} (at most 2 per shot, "
                       "only where it really fits the action):\n"
                       + "\n".join(f"  {s['id']} [{s['kind']}] {s['label']}"
                                   + (f" – {s['character']}" if s.get("character") else "")
                                   + (f", {s['emotion']}" if s.get("emotion") else "")
                                   + f" ({s.get('duration', 0):.1f}s)" for s in snd) + "\n")
        if a.get("sound_notes"):
            sound_block += f"- How the references use sound: {a['sound_notes']}\n"
    return (f"REFERENCE MATERIAL (the user wants this video to follow these references)\n"
            f"- How to write it (follow closely): {a.get('script_guide', '')}\n"
            f"- Useful content from the references: {a.get('content_notes', '')}\n" + cast_block + sound_block +
            f"- Raw excerpts:\n\"\"\"\n{material[:15000]}\n\"\"\"\n"
            "Use the references for structure, tone, pacing and facts. Write ORIGINAL narration: do not copy sentences.")
