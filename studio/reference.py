"""Tài liệu tham khảo & skill.

Người dùng đưa link TikTok/YouTube hoặc file (video, ảnh, PDF, Word, văn bản). App lấy về:
- chữ: tiêu đề, mô tả, phụ đề hoặc lời nói (chuyển giọng nói thành chữ), nội dung tài liệu;
- hình: vài khung hình rải đều trong video, hoặc chính ảnh đã tải lên.
AI xem cả chữ lẫn hình rồi viết ra hướng dẫn kịch bản, mô tả phong cách hình ảnh và nhân vật.

Một bộ tài liệu đã phân tích lưu được thành **skill** trong thư mục `skills/<tên>/`:
    skill.json   nguồn, chữ đã trích, kết quả phân tích
    frames/      khung hình và ảnh tham khảo
Lần sau chỉ cần chọn skill, không phải dán lại link hay chọn lại file.
"""
from __future__ import annotations

import json
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Callable

from . import media
from .base import ProviderError
from .config import ROOT
from .llm import LLMProvider, complete_json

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
FRAMES_PER_VIDEO = 6
MAX_IMAGES_TO_LLM = 16
MAX_STYLE_REFS = 3            # ảnh tham khảo phong cách gửi kèm khi vẽ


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
def video_frames(video: Path, out_dir: Path, prefix: str, n: int = FRAMES_PER_VIDEO) -> list[Path]:
    """Lấy n khung hình rải đều (bỏ 5% đầu/cuối), lưu JPEG ≤ 960px."""
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        total = media.duration(video)
    except media.MediaError:
        total = 0
    if total <= 0:
        return []
    frames = []
    for i in range(n):
        t = total * (0.05 + 0.9 * (i + 0.5) / n)
        dst = out_dir / f"{prefix}_{i + 1:02d}.jpg"
        try:
            media.ffmpeg(["-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                          "-vf", "scale='min(960,iw)':-2", "-q:v", "3", str(dst)])
        except media.MediaError:
            continue
        if dst.exists():
            frames.append(dst)
    return frames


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
            "frames": kw.get("frames", []), "note": kw.get("note", "")}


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
            img.thumbnail((1280, 1280))
            img.save(dst, "JPEG", quality=90)
            return _source("image", name, frames=[dst.name])
        if ext in VIDEO_EXT or ext in AUDIO_EXT:
            frames = video_frames(tmp, frames_dir, f"s{idx:02d}") if ext in VIDEO_EXT else []
            text = transcribe(tmp, log) if want_speech else ""
            return _source("video" if ext in VIDEO_EXT else "audio", name, text=_clip(text),
                           frames=[f.name for f in frames])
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
    """Link TikTok / YouTube / trang video khác (yt-dlp): lấy tiêu đề, mô tả, phụ đề/lời nói và khung hình."""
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
        speech = ""
        if subs:
            speech = subtitles_to_text(subs[0].read_text(encoding="utf-8", errors="ignore"))
            log(f"Đã lấy phụ đề ({len(speech)} ký tự).")
        videos = [p for p in dl.iterdir() if p.suffix.lower() in VIDEO_EXT]
        frames = video_frames(videos[0], work / "frames", f"s{idx:02d}") if videos else []
        if not speech and want_speech and videos:
            speech = transcribe(videos[0], log)
        text = "\n".join(meta) + ("\n\nSpoken words / subtitles:\n" + speech if speech else "")
        note = "" if videos else "Chỉ lấy được thông tin, không tải được video nên không có khung hình."
        log(f"✔ {title or url}: {len(frames)} khung hình.")
        return _source("link", url, title=title, text=_clip(text), frames=[f.name for f in frames], note=note)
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
def analyze(llm: LLMProvider, sources: list[dict], work: Path, goal: str = "") -> dict:
    blocks, images = [], []
    budget = MAX_TEXT_TO_LLM
    for n, s in enumerate(sources, 1):
        text = s["text"][:max(0, budget)]
        budget -= len(text)
        frames = [work / "frames" / f for f in s["frames"]]
        first = len(images) + 1
        images += frames
        img_note = f" Images ref_{first:02d}…ref_{len(images):02d} are frames from it." if frames else ""
        blocks.append(f"### Source {n} ({s['kind']}): {s['label']}{img_note}\n{text or '(no text)'}")
    images = images[:MAX_IMAGES_TO_LLM]
    prompt = f"""You are a video director's assistant. The user collected the reference material below
(TikTok / YouTube videos, documents, images) because they want their next AI-generated short video
to look and feel like it. The reference images are numbered ref_01, ref_02, … in the order listed.
{('The user says what they want: ' + goal.strip()) if goal.strip() else ''}

{chr(10).join(blocks)}

Study the text AND the images, then output ONLY valid JSON (no markdown) in exactly this shape:
{{
 "summary_vi": "2-4 sentences in Vietnamese: what the references are about and what makes them work",
 "content_notes": "English. Key facts, ideas, arguments or story beats worth reusing in a new script (bullet-like lines)",
 "script_guide": "English. How to write the script like these references: hook type, structure, pacing, scene length, tone, narration voice, humor, call to action",
 "style_anchor": "English, 1-2 sentences for a text-to-image/video model, added to EVERY scene: only HOW things are rendered in the images (2D/3D, medium, line work, shading, texture, lighting quality, color grading). Do NOT mention any place, setting, room, props, screens, characters, story events or aspect ratio: every scene has a different location. Do not mention brands or real people",
 "character": "English, one sentence: the recurring main character's fixed look in that style (species/body, face, colors, clothing; generic if none)",
 "other_characters": "English. Every other recurring character, one per line: role + fixed look (species/body, face, colors, clothing), e.g. 'The boss: a tall brown horse in a dark pinstripe suit'. Empty string if none",
 "best_frames": [numbers of up to {MAX_STYLE_REFS} reference images that best show the visual style and the main character clearly, e.g. 1, 4]
}}
If there are no images, infer the visual style from the text."""
    data = complete_json(llm, prompt, images=images)
    if not isinstance(data, dict) or not data.get("style_anchor"):
        raise ProviderError(f"AI không trả về phân tích hợp lệ: {json.dumps(data, ensure_ascii=False)[:300]}")
    all_frames = [f.name for f in images]
    best = []
    for x in data.get("best_frames") or []:
        try:
            k = int(str(x).lower().replace("ref_", ""))
        except ValueError:
            continue
        if 1 <= k <= len(all_frames) and all_frames[k - 1] not in best:
            best.append(all_frames[k - 1])
    if not best:
        best = all_frames[:MAX_STYLE_REFS]
    others = data.get("other_characters", "")
    if isinstance(others, list):  # một số mô hình trả về danh sách
        others = "\n".join(str(x) for x in others)
    return {k: str(data.get(k, "")).strip() for k in ("summary_vi", "content_notes", "script_guide",
                                                       "style_anchor", "character")} | {
        "other_characters": str(others or "").strip(), "style_refs": best[:MAX_STYLE_REFS]}


# ---------------------------------------------------------------- bộ tài liệu (nháp trong dự án hoặc skill)
def save_ref(folder: Path, ref: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "skill.json").write_text(json.dumps(ref, ensure_ascii=False, indent=2), encoding="utf-8")


def load_ref(folder: Path) -> dict | None:
    try:
        ref = json.loads((folder / "skill.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    ref["_dir"] = str(folder)
    return ref


def new_ref(name: str, goal: str, sources: list[dict], analysis: dict) -> dict:
    return {"version": 1, "name": name, "created": time.strftime("%Y-%m-%d %H:%M"), "goal": goal,
            "sources": sources, "analysis": analysis}


def list_skills() -> list[str]:
    return sorted(p.name for p in SKILLS_DIR.iterdir() if (p / "skill.json").exists())


def create_skill(draft_dir: Path, name: str, overwrite: bool = False) -> str:
    """Chép bộ tài liệu nháp của dự án thành skill dùng lại được."""
    slug = slugify(name)
    dst = SKILLS_DIR / slug
    if dst.exists() and not overwrite:
        raise FileExistsError(slug)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(draft_dir, dst)
    ref = load_ref(dst) or {}
    ref.pop("_dir", None)
    ref["name"] = name
    save_ref(dst, ref)
    return slug


def delete_skill(slug: str) -> None:
    shutil.rmtree(SKILLS_DIR / slug, ignore_errors=True)


def style_ref_paths(ref: dict | None) -> list[Path]:
    if not ref:
        return []
    frames = Path(ref["_dir"]) / "frames"
    return [frames / f for f in ref.get("analysis", {}).get("style_refs", []) if (frames / f).exists()]


def all_frame_paths(ref: dict | None) -> list[Path]:
    if not ref:
        return []
    frames = Path(ref["_dir"]) / "frames"
    return [frames / f for s in ref.get("sources", []) for f in s.get("frames", []) if (frames / f).exists()]


def script_context(ref: dict | None) -> str:
    """Đoạn chữ chèn vào prompt viết kịch bản."""
    if not ref:
        return ""
    a = ref.get("analysis", {})
    material = "\n\n".join(f"[{s['label']}]\n{s['text']}" for s in ref.get("sources", []) if s.get("text"))
    cast = ""
    if a.get("other_characters"):
        cast = ("- Recurring characters from the references (when one of them appears in a scene, describe them "
                f"with exactly this look in visual_prompt):\n{a['other_characters']}\n")
    return (f"REFERENCE MATERIAL (the user wants this video to follow these references)\n"
            f"- How to write it (follow closely): {a.get('script_guide', '')}\n"
            f"- Useful content from the references: {a.get('content_notes', '')}\n" + cast +
            f"- Raw excerpts:\n\"\"\"\n{material[:15000]}\n\"\"\"\n"
            "Use the references for structure, tone, pacing and facts. Write ORIGINAL narration: do not copy sentences.")
