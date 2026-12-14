"""Ghép video cho từng ngôn ngữ: clip + lồng tiếng + phụ đề (in cứng hoặc track bật/tắt)."""
from __future__ import annotations

import re
import shutil
import textwrap
import wave
from pathlib import Path
from typing import Callable

from . import interp, media, upscale
from .base import ProviderError
from .project import Project, active_shots
from .tts import NO_SPACE_LANGS, TTSProvider, split_sentences, synth_scene

FPS = 30  # nhịp khung hình khi có clip làm từ ảnh tĩnh (zoom/lia máy) hoặc demo
AI_FPS = 24  # video AI (LTX, Wan 2.2, Veo, Omni...) ra 24 khung/giây: xuất đúng 24, không nhân đôi khung hình lệch nhịp
ISO639_2 = {"vi": "vie", "en": "eng", "zh": "zho", "ja": "jpn", "ko": "kor", "th": "tha", "id": "ind", "fr": "fra",
            "de": "deu", "es": "spa", "pt": "por", "it": "ita", "ru": "rus", "tr": "tur", "hi": "hin", "ar": "ara"}
FONTS = {"zh": "Microsoft YaHei", "ja": "Yu Gothic", "ko": "Malgun Gothic", "th": "Leelawadee UI", "hi": "Nirmala UI"}
SUBS_NONE, SUBS_BURN, SUBS_SOFT = "none", "burn", "soft"
Log = Callable[[str], None]


def frame_size(aspect: str, res: int = 720) -> tuple[int, int]:
    return upscale.frame_size(aspect, res)


def output_fps(proj: Project, extra: list[float] | None = None, skip: int | None = None) -> int:
    """24 nếu mọi clip đều là video ≤ 25 khung/giây (giống Veo/Flow: giữ nguyên nhịp của model), không thì 30.
    extra/skip: tính trước cho clip vừa tạo của cảnh `skip` (chưa ghi vào dự án) có fps trong `extra`."""
    rates = list(extra or [])
    for k, s in enumerate(proj.scenes):
        clip = proj.path / s["clip"] if s.get("clip") and k != skip else None
        if clip and clip.exists():
            try:
                rates.append(media.video_info(clip)[2])
            except media.MediaError:
                pass
    return AI_FPS if rates and max(rates) <= 25.5 else FPS


def _spread(text: str, lang: str, start: float, end: float) -> list[dict]:
    """Chia đều các câu trong khoảng [start, end] theo độ dài chữ (phụ đề không có giọng đọc riêng)."""
    sents = split_sentences(text, lang)
    total = sum(len(x) for x in sents) or 1
    out, t = [], start
    for x in sents:
        d = (end - start) * len(x) / total
        out.append({"start": t, "end": t + d, "text": x})
        t += d
    return out


# ---------------------------------------------------------------- giọng đọc
def tts_for_language(proj: Project, lang: str, provider: TTSProvider, log: Log) -> list[dict]:
    cfg = proj.data["langs"][lang]
    results = []
    for i, sc in enumerate(proj.scenes):
        text = sc.get("narration", {}).get(lang, "")
        log(f"[{lang}] Đọc cảnh {i + 1}/{len(proj.scenes)}")
        results.append(synth_scene(provider, cfg["voice"], int(cfg.get("rate", 0)), lang, text,
                                   proj.dir("audio", lang, "cache"), proj.dir("audio", lang) / f"scene_{i + 1:02d}.wav"))
    return results


# ---------------------------------------------------------------- phụ đề
def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _wrap(text: str, lang: str, width: int) -> list[str]:
    if lang in NO_SPACE_LANGS:
        return [text[i:i + width] for i in range(0, len(text), width)]
    return textwrap.wrap(text, width) or [text]


def build_srt(cues: list[dict], lang: str, portrait: bool) -> str:
    width = (14 if portrait else 22) if lang in NO_SPACE_LANGS else (26 if portrait else 42)
    blocks, n = [], 1
    for c in cues:
        lines = _wrap(c["text"], lang, width)
        groups = [lines[i:i + 2] for i in range(0, len(lines), 2)]  # tối đa 2 dòng mỗi lần hiện
        total = sum(len("".join(g)) for g in groups) or 1
        t = c["start"]
        for g in groups:
            d = (c["end"] - c["start"]) * len("".join(g)) / total
            blocks.append(f"{n}\n{_ts(t)} --> {_ts(t + d)}\n" + "\n".join(g) + "\n")
            n += 1
            t += d
    return "\n".join(blocks)


# ---------------------------------------------------------------- ghép
def _write_padded_wav(src: Path | None, dst: Path, seconds: float) -> None:
    n_frames = int(round(seconds * 44100))
    data = b""
    if src and src.exists():
        with wave.open(str(src), "rb") as w:
            data = w.readframes(w.getnframes())
    frame_bytes = 4  # stereo, 16-bit
    data = data[: n_frames * frame_bytes].ljust(n_frames * frame_bytes, b"\x00")
    with wave.open(str(dst), "wb") as w:
        w.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        w.writeframes(data)


def _concat_wavs(parts: list[Path], dst: Path) -> None:
    with wave.open(str(dst), "wb") as out:
        out.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        for p in parts:
            with wave.open(str(p), "rb") as w:
                out.writeframes(w.readframes(w.getnframes()))


def _safe_name(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", text).strip("_")[:50] or "video"


def sfx_track(scenes: list[dict], clip_durs: list[float], lengths: list[float], files: dict, volume: float,
              out: Path, log: Log) -> Path | None:
    """Rãnh tiếng động từ thư viện âm thanh của tài liệu: mỗi shot ghi {"id", "at"} (giây tính từ đầu shot).
    Shot thứ j của cảnh bắt đầu ở j × (độ dài clip / số shot) – đúng cách make_clip chia thời lượng cho các shot."""
    if not files or volume <= 0:
        return None
    events, offset = [], 0.0
    for i, sc in enumerate(scenes):
        shots = active_shots(sc.get("shots") or [])
        per = clip_durs[i] / max(1, len(shots))
        for j, sh in enumerate(shots):
            for f in sh.get("sfx") or []:
                p = files.get(f.get("id")) if isinstance(f, dict) else None
                if not p:
                    continue
                try:
                    at = min(max(0.0, float(f.get("at", 0))), max(0.0, per - 0.1))
                except (TypeError, ValueError):
                    at = 0.0
                t = offset + j * per + at
                if t < offset + lengths[i] - 0.05:
                    events.append((Path(p), t, volume))
        offset += lengths[i]
    if not events:
        return None
    log(f"Đặt {len(events)} tiếng động từ thư viện âm thanh vào đúng shot")
    return media.place_sounds(out, sum(lengths), events)


def render_language(proj: Project, lang: str, voice_on: bool, subs_mode: str,
                    tts_provider: TTSProvider | None, log: Log, audio: dict | None = None,
                    quality: dict | None = None, sub_langs: list[str] | None = None) -> dict:
    """audio: {"music": đường dẫn nhạc nền | "", "music_volume": 0..1, "ducking": bool,
               "keep_clip_audio": bool, "clip_volume": 0..1,
               "sfx_files": {id âm thanh: đường dẫn} (thư viện của tài liệu), "sfx_volume": 0..1}
    quality: {"res": 720 | 1080 | 1440 | 2160, "method": upscale.M_*, "sharpen": 0..100,
              "smooth": bool (nội suy khung hình RIFE cho clip ít khung/giây hơn video xuất)}
    sub_langs: ngôn ngữ phụ đề (mặc định = ngôn ngữ giọng đọc). In cứng: tối đa 2 (thứ hai nằm trên đầu khung hình)."""
    audio, quality = audio or {}, quality or {}
    res = int(quality.get("res", 720))
    method = quality.get("method", upscale.M_FAST)
    sharpen = int(quality.get("sharpen", 0))
    smooth = bool(quality.get("smooth"))
    sub_langs = list(dict.fromkeys(sub_langs if sub_langs is not None else [lang]))
    if subs_mode == SUBS_NONE or not sub_langs:
        subs_mode, sub_langs = SUBS_NONE, []
    # file .srt riêng luôn được xuất khi có lời đọc; không lồng tiếng + không phụ đề thì không cần lời thoại
    srt_langs = sub_langs or ([lang] if voice_on else [])
    scenes = proj.scenes
    missing = [i + 1 for i, s in enumerate(scenes) if not s.get("clip") or not (proj.path / s["clip"]).exists()]
    if missing:
        raise ProviderError(f"Các cảnh chưa có clip: {missing}. Hãy tạo video ở bước 2 trước.")
    for l in dict.fromkeys(([lang] if voice_on else []) + srt_langs):
        if any(not s.get("narration", {}).get(l, "").strip() for s in scenes):
            raise ProviderError(f"Chưa có lời thoại tiếng '{l}' cho mọi cảnh. Hãy dịch ở bước 3.")

    aspect = proj.data["aspect"]
    w, h = frame_size(aspect, res)
    work = proj.dir("work", lang)
    clip_durs = [media.duration(proj.path / s["clip"]) for s in scenes]
    fps = output_fps(proj)

    # 1) giọng đọc + độ dài từng cảnh
    tts = tts_for_language(proj, lang, tts_provider, log) if voice_on else None
    lengths = []
    for i, sc in enumerate(scenes):
        L = max(tts[i]["duration"] + 0.5, 2.0) if tts else clip_durs[i]
        lengths.append(round(L * fps) / fps)
    cues_by: dict[str, list[dict]] = {l: [] for l in srt_langs}
    offset = 0.0
    for i, sc in enumerate(scenes):
        if tts and tts[i]["cues"]:
            own = [{"start": offset + c["start"], "end": offset + c["end"], "text": c["text"]} for c in tts[i]["cues"]]
            win = (own[0]["start"], own[-1]["end"])
        else:
            own = None
            win = (offset + 0.2, offset + lengths[i] - 0.2)
        for l in srt_langs:
            cues_by[l] += own if (l == lang and own) else _spread(sc["narration"][l], l, *win)
        offset += lengths[i]

    # 2) hình: tăng độ nét / độ phân giải, rồi cắt/kéo dài từng clip cho khớp độ dài cảnh
    log(f"[{lang}] Chất lượng hình: {upscale.RESOLUTIONS.get(res, res)} · {upscale.METHODS.get(method, method)} · {fps} fps")
    segs = []
    for i, sc in enumerate(scenes):
        base = None  # làm mượt (nội suy) trước khi phóng to: khung nhỏ → nhanh hơn
        if smooth and upscale.still_source(proj, i, sc) is None:
            try:
                base = interp.smooth_clip(proj.path / sc["clip"], fps, proj.dir("hd"),
                                          lambda m: log(f"[{lang}] Cảnh {i + 1}: {m}"))
            except Exception as e:  # thiếu gói/model, card đồ hoạ lỗi… → vẫn xuất bằng clip gốc
                log(f"[{lang}] ⚠️ Cảnh {i + 1}: không làm mượt được ({str(e)[:200]}); dùng clip gốc.")
        src = upscale.hd_clip(proj, i, sc, aspect, res, method, lambda m: log(f"[{lang}] {m}"), fps=fps, clip=base)
        log(f"[{lang}] Xử lý hình cảnh {i + 1}/{len(scenes)} ({lengths[i]:.1f}s)")
        seg = work / f"seg_{i + 1:02d}.mp4"
        pad = max(0.0, lengths[i] - media.duration(src)) + 0.1
        sw, sh, _ = media.video_info(src)
        if abs((sw / sh) / (w / h) - 1) <= 0.2:  # lệch ít (vd Colab LTX 768×448 trong khung 16:9): cắt cho đầy khung
            fit = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}"
        else:  # lệch nhiều: giữ nguyên hình, thêm viền
            fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black"
        media.ffmpeg(["-i", str(src), "-vf",
                      f"{fit},setsar=1{upscale.sharpen_filter(sharpen)},"
                      f"fps={fps},tpad=stop_mode=clone:stop_duration={pad:.2f}",
                      "-frames:v", str(int(round(lengths[i] * fps))), "-an", *upscale.encode_args(res), str(seg)])
        segs.append(seg)
    (work / "list.txt").write_text("".join(f"file '{s.name}'\n" for s in segs), encoding="utf-8")
    log(f"[{lang}] Nối {len(segs)} cảnh")
    media.ffmpeg(["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "video.mp4"], cwd=work)

    # 3) âm thanh
    narration = None
    if tts:
        parts = []
        for i in range(len(scenes)):
            p = work / f"aud_{i + 1:02d}.wav"
            _write_padded_wav(Path(tts[i]["wav"]), p, lengths[i])
            parts.append(p)
        narration = work / "narration.wav"
        _concat_wavs(parts, narration)
    clip_audio = None
    if audio.get("keep_clip_audio"):
        log(f"[{lang}] Lấy âm thanh gốc của clip")
        parts = [media.clip_audio_segment(proj.path / sc["clip"], work / f"clipaud_{i + 1:02d}.wav", lengths[i])
                 for i, sc in enumerate(scenes)]
        clip_audio = work / "clip_audio.wav"
        _concat_wavs(parts, clip_audio)
    sfx = sfx_track(scenes, clip_durs, lengths, audio.get("sfx_files") or {}, float(audio.get("sfx_volume", 0.8)),
                    work / "sfx.wav", lambda m: log(f"[{lang}] {m}"))
    music = Path(audio["music"]) if audio.get("music") and Path(audio["music"]).exists() else None
    if music or clip_audio or sfx:
        log(f"[{lang}] Trộn âm thanh" + (" + tiếng động" if sfx else "") + (" + nhạc nền" if music else ""))
    final_audio = media.mix_audio(work / "final_audio.wav", sum(lengths), voice=narration, clip_audio=clip_audio,
                                  clip_volume=float(audio.get("clip_volume", 0.5)), music=music,
                                  music_volume=float(audio.get("music_volume", 0.12)),
                                  ducking=bool(audio.get("ducking", True)), sfx=sfx)

    # 4) phụ đề: mỗi ngôn ngữ một file .srt (mốc thời gian theo lời đọc của ngôn ngữ giọng)
    portrait = aspect == "9:16"
    voice_tag = "" if voice_on else "_khong-tieng"
    subs_dir = proj.dir("subs")
    srt_files = {}
    for l in srt_langs:
        f = subs_dir / f"{lang}{voice_tag}.{l}.srt"
        f.write_text(build_srt(cues_by[l], l, portrait), encoding="utf-8")
        srt_files[l] = f

    # 5) xuất file cuối
    out_dir = proj.dir("output")
    base = _safe_name(proj.data.get("title") or proj.data["name"])
    suffix = voice_tag + {SUBS_BURN: "_phude-cung", SUBS_SOFT: "", SUBS_NONE: "_khong-phude"}[subs_mode]
    if sub_langs and sub_langs != [lang]:
        suffix += "_sub-" + "-".join(sub_langs)
    suffix += upscale.RES_SUFFIX.get(res, f"_{res}p")
    tag = f"_{lang}" if voice_on or sub_langs else ""  # không lời đọc, không phụ đề: tên file không có ngôn ngữ
    out = out_dir / f"{base}{tag}{suffix}.mp4"
    args = ["-i", str(work / "video.mp4")]
    if final_audio:
        args += ["-i", str(final_audio)]
    soft = sub_langs if subs_mode == SUBS_SOFT else []
    for l in soft:
        args += ["-i", str(srt_files[l])]
    args += ["-map", "0:v"]
    if final_audio:
        args += ["-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-metadata:s:a:0", f"language={ISO639_2.get(lang, lang)}"]
    first_sub = 2 if final_audio else 1
    for k, l in enumerate(soft):
        args += ["-map", f"{first_sub + k}:s", f"-metadata:s:s:{k}", f"language={ISO639_2.get(l, l)}",
                 f"-metadata:s:s:{k}", f"title={l}", f"-disposition:s:{k}", "default" if k == 0 else "0"]
    if soft:
        args += ["-c:s", "mov_text"]
    if subs_mode == SUBS_BURN:
        size = 11 if portrait else 17
        filters = []
        for k, l in enumerate(sub_langs[:2]):  # ngôn ngữ thứ hai nằm trên đầu khung hình
            style = (f"FontName={FONTS.get(l, 'Arial')},FontSize={size if k == 0 else size - 1},BorderStyle=3,"
                     f"Outline=1,Shadow=0,MarginV={(40 if portrait else 22) if k == 0 else (30 if portrait else 16)},"
                     f"PrimaryColour={'&H00FFFFFF' if k == 0 else '&H0000E6FF'},OutlineColour=&H80000000"
                     + (",Alignment=6" if k == 1 else ""))  # 6 = trên giữa (cách đánh số SSA cũ của force_style)
            filters.append(f"subtitles={srt_files[l].name}:force_style='{style}'")
        args += ["-vf", ",".join(filters), *upscale.encode_args(res)]
    else:
        args += ["-c:v", "copy"]
    args += ["-movflags", "+faststart", str(out)]
    log(f"[{lang}] Xuất file cuối ({w}×{h})")
    media.ffmpeg(args, cwd=subs_dir)
    srts = {}
    for l, f in srt_files.items():
        dst = out_dir / f"{out.stem}.{l}.srt"
        shutil.copyfile(f, dst)
        srts[l] = str(dst)
    result = {"video": str(out), "srt": next(iter(srts.values()), ""), "srts": srts, "burned": subs_mode == SUBS_BURN,
              "seconds": round(sum(lengths), 1), "size": f"{w}×{h}"}
    proj.data["outputs"][f"{lang if tag else 'video'}{suffix}"] = result
    proj.save()
    return result
