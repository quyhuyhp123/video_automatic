"""Nhà cung cấp tạo video. Tham số dựng tự động từ schema; hỗ trợ ảnh khung hình đầu (image-to-video).

Dựng cảnh theo cách của Google Flow:
- Cảnh = nhiều shot (Scenebuilder / Jump to): mỗi shot có ảnh khung hình riêng, ghép bằng cú cắt, KHÔNG nối từ
  khung hình cuối đã nhoè của shot trước.
- Frames to video: model nhận được ảnh cuối thì gửi kèm ảnh khung hình kết thúc của shot.
- Extend: shot dài hơn mức model tạo được một lần thì nối dài; model nhận được đoạn video (LTX 0.9.5) thì nối từ
  17 khung cuối (giữ hướng và tốc độ chuyển động), không thì từ 1 khung cuối như trước.
"""
from __future__ import annotations

import base64
import functools
import re
import textwrap
import time
from pathlib import Path
from typing import Callable

import requests

from . import falapi, gflow, media, muapi, worker_client
from .base import TIMEOUT, Provider, ProviderError, Setting, auth_check, http_error
from .project import active_shots

NEGATIVE = "text, letters, captions, subtitles, watermark, logo, blurry, distorted anatomy, extra limbs"
POLL_SECONDS = 6
MAX_WAIT = 30 * 60
Log = Callable[[str], None]
# tên tham số ảnh đầu vào hay gặp ở các model image-to-video
IMAGE_KEYS = ["image_url", "start_image_url", "first_frame_url", "first_frame_image", "start_image", "input_image",
              "image", "image_urls", "reference_image_urls", "images_list"]
# tên tham số ảnh khung hình CUỐI (Frames to video: Kling tail_image_url, các model first-last-frame...)
END_IMAGE_KEYS = ["end_image_url", "tail_image_url", "last_frame_url", "last_image_url", "end_frame_url",
                  "end_image", "last_image", "tail_image", "last_frame_image"]
DURATION_KEYS = ("duration", "seconds", "duration_seconds", "durationseconds", "num_seconds", "video_length")
AUDIO_KEYS = ("generate_audio", "enable_audio", "with_audio", "generateaudio", "audio")
CLIP_CHOICES = list(range(2, 11))  # độ dài mỗi clip nhỏ (giây) người dùng chọn
MAX_PARTS = 4  # tối đa số lần gọi model cho 1 clip (nối tiếp từ khung hình cuối)


def _num(v) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", str(v))
    return float(m.group()) if m else None


def build_params(props: dict, aspect: str, seconds: float) -> dict:
    """Dựng tham số mặc định hợp lệ cho model từ schema (props đã resolve)."""
    p: dict = {}
    portrait = aspect == "9:16"
    for name, spec in props.items():
        enum, typ = spec.get("enum"), spec.get("type")
        lname = name.lower()
        if lname in ("aspect_ratio", "aspectratio", "ratio"):
            if not enum or aspect in enum:
                p[name] = aspect
        elif lname in DURATION_KEYS:
            if enum:
                nums = [(v, _num(v)) for v in enum if _num(v) is not None]
                if nums:
                    ge = [x for x in nums if x[1] >= seconds - 0.01]
                    p[name] = min(ge, key=lambda x: x[1])[0] if ge else max(nums, key=lambda x: x[1])[0]
            elif typ in ("integer", "number"):
                v = seconds
                if "minimum" in spec:
                    v = max(v, spec["minimum"])
                if "maximum" in spec:
                    v = min(v, spec["maximum"])
                p[name] = int(round(v)) if typ == "integer" else v
        elif lname in AUDIO_KEYS and typ == "boolean":
            p[name] = True  # như video Gemini/Veo: có tiếng động, nhạc nền, tiếng nhân vật
        elif lname in ("negative_prompt", "negativeprompt"):
            p[name] = NEGATIVE
        elif lname == "resolution" and enum:
            for pref in ("720p", "768p", "540p", "480p"):
                if pref in enum:
                    p[name] = pref
                    break
        elif lname == "size" and enum:
            for v in enum:
                nums = [int(x) for x in re.findall(r"\d+", str(v))]
                if len(nums) == 2 and (nums[1] > nums[0]) == portrait and min(nums) >= 700:
                    p[name] = v
                    break
    return p


def clip_seconds(params: dict, fallback: float) -> float:
    for k, v in params.items():
        if k.lower() in DURATION_KEYS:
            n = _num(v)
            if n:
                return n
    return fallback


def image_key(props: dict) -> str | None:
    return next((k for k in IMAGE_KEYS if k in props), None)


def end_image_key(props: dict) -> str | None:
    return next((k for k in END_IMAGE_KEYS if k in props), None)


def image_value(props: dict, key: str, value: str):
    """Tham số ảnh dạng danh sách (image_urls, images_list...) thì gói ảnh vào list."""
    return [value] if key.endswith(("urls", "list")) or (props.get(key) or {}).get("type") == "array" else value


def find_video_url(obj) -> str | None:
    if isinstance(obj, str):
        return obj if obj.startswith("http") else None
    if isinstance(obj, list):
        for x in obj:
            u = find_video_url(x)
            if u:
                return u
    if isinstance(obj, dict):
        for k in ("video", "videos", "output", "url", "file"):
            if k in obj:
                u = find_video_url(obj[k])
                if u:
                    return u
        for v in obj.values():
            u = find_video_url(v)
            if u:
                return u
    return None


def _clean(params: dict) -> dict:
    return {k: v for k, v in params.items() if not k.startswith("_")}


def _put_end_image(body: dict, props: dict, end_image: Path | None) -> None:
    """Gửi kèm ảnh khung hình cuối nếu model có tham số cho nó (Frames to video)."""
    k = end_image_key(props) if end_image else None
    if k:
        body[k] = media.data_uri(end_image)


def duration_key(props: dict, params: dict) -> str | None:
    return next((k for k in list(params) + list(props) if k.lower() in DURATION_KEYS), None)


def fit_duration(props: dict, params: dict, seconds: float) -> dict:
    """Trả bản sao params với độ dài hợp lệ nhỏ nhất >= seconds (hoặc lớn nhất model cho phép)."""
    key = duration_key(props, params)
    if not key:
        return dict(params)
    spec = props.get(key) or {}
    if not spec:
        return {**params, key: params[key]}
    fitted = build_params({key: spec}, params.get("_aspect", "16:9"), seconds).get(key)
    return {**params, key: fitted} if fitted is not None else dict(params)


def plan_parts(props: dict, params: dict, seconds: float, shots: int = 1) -> list[float]:
    """Dự tính các đoạn model phải tạo cho 1 cảnh `seconds` giây chia đều cho `shots` shot
    (vd Colab 10s, 1 shot → [6, 4]; 10s, 2 shot → [5, 5])."""
    parts: list[float] = []
    per = seconds / max(1, shots)
    for _ in range(max(1, shots)):
        total, n = 0.0, 0
        while total < per - 0.25 and n < MAX_PARTS:
            need = per - total
            d = clip_seconds(fit_duration(props, params, need), need)
            parts.append(d)
            total += d
            n += 1
    return parts


def last_frame(video: Path, out: Path) -> Path:
    """Khung hình cuối của clip (để nối tiếp clip sau cho liền mạch)."""
    media.ffmpeg(["-sseof", "-0.6", "-i", str(video), "-update", "1", "-q:v", "1", str(out)])
    if not out.exists():
        raise ProviderError(f"Không lấy được khung hình cuối của {video.name}")
    return out


def join_parts(parts: list[Path], out: Path, seconds: float | None, cont: list[bool],
               ends: list[float | None]) -> Path:
    """Ghép các đoạn, giữ tiếng nếu có, cắt đúng độ dài. cont[i] = đoạn i nối dài đoạn trước (khung đầu của nó trùng
    khung cuối đoạn trước → bỏ 1 khung); False = cú cắt sang shot mới (giữ nguyên). ends[i] = chỉ lấy đoạn i tới
    giây này (shot dài hơn phần của nó trong cảnh); None = cả đoạn."""
    w, h, fps0 = media.video_info(parts[0])
    fps = fps0 if 10 <= fps0 <= 60 else 24
    w, h = w // 2 * 2, h // 2 * 2
    audio = [media.has_audio(p) for p in parts]
    args: list[str] = []
    for p in parts:
        args += ["-i", str(p)]
    extra, filt, labels = len(parts), [], ""
    for i, p in enumerate(parts):
        # khung đầu đoạn nối = khung cuối đoạn trước → bỏ đúng 1 khung (cắt ở nửa khung: 1/fps làm tròn 4 chữ số
        # có thể lớn hơn thời điểm khung thứ 2 và bỏ mất 2 khung)
        ss = 0.5 / fps if cont[i] else 0.0
        end = ends[i] or media.duration(p)
        d = max(0.1, end - ss)
        # bộ lọc fps làm rơi khung cuối của mỗi đoạn: chỉ dùng khi đoạn có fps khác
        conv = "" if abs((media.video_info(p)[2] if i else fps0) - fps) < 0.01 else f"fps={fps:g},"
        filt.append(f"[{i}:v]trim=start={ss:.4f}:end={end:.4f},setpts=PTS-STARTPTS,scale={w}:{h}:force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,{conv}format=yuv420p[v{i}]")
        labels += f"[v{i}]"
        if any(audio):
            if audio[i]:
                filt.append(f"[{i}:a]atrim=start={ss:.4f}:end={end:.4f},asetpts=PTS-STARTPTS,aresample=48000,"
                            f"aformat=channel_layouts=stereo,apad,atrim=end={d:.4f}[a{i}]")
            else:
                args += ["-f", "lavfi", "-t", f"{d:.4f}", "-i", "anullsrc=r=48000:cl=stereo"]
                filt.append(f"[{extra}:a]anull[a{i}]")
                extra += 1
            labels += f"[a{i}]"
    n, has_a = len(parts), any(audio)
    filt.append(f"{labels}concat=n={n}:v=1:a={int(has_a)}[vc]" + ("[a]" if has_a else ""))
    # Sau khi ghép: đánh lại thời gian theo số thứ tự khung (scale/pad làm mất thời lượng khung cuối nên concat đặt
    # khung đầu đoạn sau trùng giờ khung cuối đoạn trước, fps sẽ bỏ 1 khung), rồi mới đặt fps cố định (đặt ở từng
    # đoạn thì mỗi đoạn rơi 1 khung cuối). Có cắt -t thì đệm thêm 1 khung để khung cuối không rơi khi tổng vừa khít.
    filt.append(f"[vc]setpts=N/({fps:g}*TB),{'tpad=stop=1:stop_mode=clone,' if seconds else ''}fps={fps:g}[v]")
    args += ["-filter_complex", ";".join(filt), "-map", "[v]"] + (["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if has_a else [])
    if seconds:
        args += ["-t", f"{seconds:.3f}"]
    args += ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    media.ffmpeg(args)
    return out


def _shot_parts(vp: "VideoProvider", model: str, props: dict, params: dict, shot: dict, seconds: float,
                work: Path, k: int, log: Log, many: bool = False) -> tuple[list[Path], float]:
    """Tạo 1 shot dài `seconds` giây (một hoặc nhiều đoạn nối dài). shot = {"prompt", "image"?, "end"?}."""
    try:
        img_ok = bool(shot.get("image")) or vp.supports_image(model)
    except Exception:
        img_ok = bool(shot.get("image"))
    cond_ok = vp.supports_cond_video(model)
    end = shot.get("end") if vp.supports_end_image(model) else None
    parts: list[Path] = []
    total = 0.0
    while total < seconds - 0.25 and len(parts) < MAX_PARTS:
        need = seconds - total
        p = fit_duration(props, params, need)
        d = clip_seconds(p, need)
        final = d >= need - 0.25 or len(parts) == MAX_PARTS - 1  # đoạn cuối của shot: gắn ảnh khung hình cuối
        part = work / f"shot{k}_part{len(parts)}.mp4"
        tag = (f"shot {k + 1}" if k or many else "clip") + (f" · đoạn nối {len(parts)}" if parts else "")
        how = ""
        kw: dict = {"end_image": end} if end and final else {}
        prompt = shot["prompt"]
        if not parts:
            kw["image"] = shot.get("image")
        elif cond_ok:  # Extend kiểu Flow: nối từ nhiều khung cuối của đoạn trước
            kw["cond_video"] = parts[-1]
            prompt += " The action continues smoothly."
            how = ", nối từ 17 khung cuối"
        elif img_ok:
            kw["image"] = last_frame(parts[-1], work / f"shot{k}_last{len(parts)}.png")
            prompt += " The action continues smoothly from the first frame."
            how = ", nối từ khung hình cuối"
        else:
            prompt += " Different camera angle, same moment, continuing the action."
        log(f"Đang tạo {tag} ({d:g}s{how}{', có ảnh cuối' if kw.get('end_image') else ''})...")
        vp.generate(model, prompt, p, part, (lambda m, t=tag: log(f"{t}: {m}")), **kw)
        got = media.duration(part)
        if got < 0.5:
            raise ProviderError(f"Model trả về clip quá ngắn ({got:.2f}s).")
        parts.append(part)
        total += got - (1 / 24 if len(parts) > 1 else 0)
    if total < seconds - 0.25:
        log(f"⚠️ Shot {k + 1}: chỉ tạo được {total:.1f}s / {seconds:.1f}s.")
    return parts, total


def make_clip(vp: "VideoProvider", model: str, shots: list[dict], params: dict, out: Path, log: Log,
              seconds: float) -> Path:
    """Tạo clip của 1 cảnh dài đúng `seconds` giây, theo cách Flow dựng cảnh.

    shots = [{"prompt": str, "image": ảnh đầu | None, "end": ảnh cuối | None}, ...]: thời lượng chia đều cho các
    shot; mỗi shot bắt đầu từ ảnh khung hình riêng và ghép với shot trước bằng cú cắt (như Flow · Jump to / dựng
    nhiều shot), thay vì nối từ khung hình cuối đã nhoè. Shot dài hơn mức model tạo một lần (Wan 5s, LTX 6s...) thì
    nối dài (Extend): model nhận đoạn video thì nối từ 17 khung cuối, không thì từ khung hình cuối, model không nhận
    ảnh thì đoạn sau là một góc máy mới. Model nhận ảnh cuối: gửi kèm ảnh kết thúc của shot (Frames to video).
    """
    shots = active_shots(shots)
    if vp.single_shot:  # ảnh tĩnh + zoom, demo: một ảnh cho cả cảnh
        s = shots[0]
        return vp.generate(model, s["prompt"], fit_duration(vp.schema(model), params, seconds), out, log,
                           image=s.get("image"))
    props = vp.schema(model)
    work = out.with_name(out.stem + "_parts")
    work.mkdir(parents=True, exist_ok=True)
    pieces: list[Path] = []
    cont: list[bool] = []
    ends: list[float | None] = []
    per = seconds / len(shots)
    try:
        for k, shot in enumerate(shots):
            got, total = _shot_parts(vp, model, props, params, shot, per, work, k, log, many=len(shots) > 1)
            pieces += got
            cont += [j > 0 for j in range(len(got))]
            ends += [None] * len(got)
            if len(shots) > 1 and k < len(shots) - 1 and total > per + 0.05:  # model tạo dư (vd tối thiểu 3s):
                ends[-1] = max(0.5, media.duration(got[-1]) - (total - per))  # cắt bớt để shot sau đủ phần
        if len(shots) > 1:
            log(f"Ghép {len(shots)} shot ({len(pieces)} đoạn) bằng cú cắt → {seconds:g}s")
        elif len(pieces) > 1:
            log(f"Ghép {len(pieces)} đoạn nối dài → {seconds:g}s")
        else:
            log("Cắt đúng độ dài...")
        join_parts(pieces, out, seconds, cont, ends)
    finally:
        for f in work.glob("*"):
            f.unlink(missing_ok=True)
        work.rmdir()
    return out


def audio_capable(vp: "VideoProvider", model: str, props: dict | None = None) -> bool:
    """Model video có tự tạo tiếng (tiếng động, nhạc, giọng nhân vật) không."""
    if vp.pid == "veo":
        return not model.startswith("veo-2")
    if vp.pid in ("sora", "omni", "gflow"):
        return True
    if vp.pid in ("fal", "replicate", "muapi"):
        try:
            props = vp.schema(model) if props is None else props
            return any(k.lower() in AUDIO_KEYS for k in props) or "veo3" in model.replace("-", "")
        except Exception:
            return False
    return False


class VideoProvider(Provider):
    needs_image = False  # True = bắt buộc có ảnh khung hình (vd: Ảnh tĩnh + zoom/lia máy)
    single_shot = False  # True = một ảnh cho cả cảnh (ảnh tĩnh + zoom, demo): không chia shot

    def schema(self, model: str) -> dict:
        """Thuộc tính đầu vào của model: {tên: spec}."""
        return {}

    def supports_image(self, model: str) -> bool:
        return bool(image_key(self.schema(model)))

    def supports_end_image(self, model: str) -> bool:
        """Nhận ảnh khung hình cuối (Frames to video: ảnh đầu + ảnh cuối): schema có tham số ảnh cuối."""
        try:
            return bool(end_image_key(self.schema(model)))
        except Exception:
            return False

    def supports_cond_video(self, model: str) -> bool:
        """Nối dài từ cả đoạn video trước (nhiều khung cuối) thay vì 1 khung hình."""
        return False

    def default_params(self, model: str, aspect: str, seconds: float) -> dict:
        return build_params(self.schema(model), aspect, seconds)

    def generate(self, model: str, prompt: str, params: dict, out: Path, log: Log, image: Path | None = None,
                 end_image: Path | None = None, cond_video: Path | None = None) -> Path:
        raise NotImplementedError

    def price_hint(self, model: str) -> str:
        return ""

    def price_per_second(self, model: str, params: dict) -> float | None:
        """Giá tham khảo (USD / giây video) với tham số này, nếu tra được; app điền sẵn vào ô giá."""
        return None


def _b64(path: Path) -> str:
    return base64.b64encode(Path(path).read_bytes()).decode()


def _frame(params: dict) -> tuple[int, int]:
    aspect = params.get("_aspect") or params.get("aspect_ratio")  # _aspect = khung hình của dự án (app truyền vào)
    return (720, 1280) if aspect == "9:16" else (1280, 720)


# ---------------------------------------------------------------- Demo (miễn phí)
class DemoProvider(VideoProvider):
    single_shot = True
    def test(self):
        return True, "Connect success", ["demo"]

    def schema(self, model):
        return {"duration": {"type": "integer", "minimum": 2, "maximum": 15}, "aspect_ratio": {"enum": ["16:9", "9:16"]}}

    def supports_image(self, model):
        return True

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        from PIL import Image, ImageDraw, ImageFont

        w, h = _frame(params)
        secs = float(params.get("duration", 5))
        if image:  # có ảnh khung hình → chỉ cho ảnh chuyển động nhẹ
            media.ken_burns(image, out, secs, w, h, "zoom_in")
            log("Đã tạo clip demo từ ảnh khung hình.")
            return out
        portrait = h > w
        img = Image.new("RGB", (w, h), (245, 242, 235))
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 30)
            big = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 54)
        except OSError:
            font = big = ImageFont.load_default()
        # chừa lề vì hiệu ứng zoom cắt bớt mép khung hình
        d.text((70, 70), params.get("_label", "DEMO") + " · DEMO", fill=(200, 40, 40), font=big)
        y = 150
        for line in textwrap.wrap(params.get("_caption", prompt), 34 if portrait else 66)[:4]:
            d.text((70, y), line, fill=(60, 60, 60), font=font)
            y += 40
        cx, cy = w // 2, int(h * 0.55)  # người que đơn giản
        d.ellipse([cx - 40, cy - 160, cx + 40, cy - 80], outline="black", width=6)
        d.line([cx, cy - 80, cx, cy + 40], fill="black", width=6)
        d.line([cx, cy - 50, cx - 70, cy], fill="black", width=6)
        d.line([cx, cy - 50, cx + 70, cy - 10], fill="black", width=6)
        d.line([cx, cy + 40, cx - 50, cy + 130], fill="black", width=6)
        d.line([cx, cy + 40, cx + 50, cy + 130], fill="black", width=6)
        png = out.with_suffix(".png")
        img.save(png)
        frames = int(secs * 30)
        media.ffmpeg(["-loop", "1", "-i", str(png), "-vf",
                      f"zoompan=z='1+0.0004*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps=30",
                      "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)])
        png.unlink(missing_ok=True)
        log("Đã tạo clip demo.")
        return out


# ---------------------------------------------------------------- Ảnh tĩnh + zoom/lia máy (KHÔNG phải video AI)
class MotionProvider(VideoProvider):
    needs_image = True
    single_shot = True

    def test(self):
        return True, "Connect success", ["ken-burns"]

    def schema(self, model):
        return {"duration": {"type": "integer", "minimum": 2, "maximum": 20},
                "aspect_ratio": {"enum": ["16:9", "9:16"]},
                "motion": {"enum": ["auto", *media.MOTIONS]}}

    def default_params(self, model, aspect, seconds):
        return {"duration": int(round(seconds)), "aspect_ratio": aspect, "motion": "auto"}

    def supports_image(self, model):
        return True

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        if not image:
            raise ProviderError("Nguồn này cần ảnh khung hình. Hãy tạo ảnh khung hình trước.")
        motion = params.get("motion", "auto")
        if motion == "auto":
            motion = media.MOTIONS[int(params.get("_index", 0)) % len(media.MOTIONS)]
        w, h = _frame(params)
        media.ken_burns(image, out, float(params.get("duration", 5)), w, h, motion)
        log(f"Đã tạo clip ({motion}).")
        return out


# ---------------------------------------------------------------- fal.ai
class FalProvider(VideoProvider):
    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        return falapi.list_models(self.key, ["text-to-video", "image-to-video"])

    def schema(self, model):
        return falapi.schema(self.key, model)

    def price_hint(self, model):
        return falapi.price_hint(self.key, model)

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        body = _clean(params)
        body["prompt"] = prompt
        if image:
            k = image_key(self.schema(model))
            if not k:
                raise ProviderError("Model này không nhận ảnh đầu vào. Chọn model có 'image-to-video' trong tên.")
            body[k] = image_value(self.schema(model), k, media.data_uri(image))
        _put_end_image(body, self.schema(model), end_image)
        res = falapi.run(self.key, model, body, log)
        url = find_video_url(res)
        if not url:
            raise ProviderError(f"Không tìm thấy video trong kết quả: {str(res)[:300]}")
        return media.download(url, out)


# ---------------------------------------------------------------- Replicate
@functools.lru_cache(maxsize=64)
def _replicate_schema(api: str, key: str, model: str) -> dict:
    r = requests.get(f"{api}/models/{model}", headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT)
    if r.status_code >= 400:
        return {}
    schemas = ((r.json().get("latest_version") or {}).get("openapi_schema") or {}).get("components", {}).get("schemas", {})
    return {k: falapi.resolve(v, schemas) for k, v in schemas.get("Input", {}).get("properties", {}).items()}


class ReplicateProvider(VideoProvider):
    API = "https://api.replicate.com/v1"

    def _h(self):
        return {"Authorization": f"Bearer {self.key}"}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API token.", []
        r = requests.get(f"{self.API}/account", headers=self._h(), timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return False, msg, []
        models = []
        for col in ("text-to-video", "image-to-video"):
            c = requests.get(f"{self.API}/collections/{col}", headers=self._h(), timeout=TIMEOUT)
            if c.status_code < 400:
                models += [f"{m['owner']}/{m['name']}" for m in c.json().get("models", [])]
        return True, msg, list(dict.fromkeys(models))

    def schema(self, model):
        return _replicate_schema(self.API, self.key, model)

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        body = _clean(params)
        body["prompt"] = prompt
        if image:
            k = image_key(self.schema(model))
            if not k:
                raise ProviderError("Model này không nhận ảnh đầu vào.")
            body[k] = image_value(self.schema(model), k, media.data_uri(image))
        _put_end_image(body, self.schema(model), end_image)
        r = requests.post(f"{self.API}/models/{model}/predictions", headers=self._h(), json={"input": body}, timeout=120)
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        pred = r.json()
        t0 = time.time()
        while pred.get("status") not in ("succeeded", "failed", "canceled"):
            if time.time() - t0 > MAX_WAIT:
                raise ProviderError("Quá thời gian chờ Replicate.")
            time.sleep(POLL_SECONDS)
            pred = requests.get(pred["urls"]["get"], headers=self._h(), timeout=TIMEOUT).json()
            log(f"Replicate: {pred.get('status')} ({int(time.time() - t0)}s)")
        if pred["status"] != "succeeded":
            raise ProviderError(f"Replicate {pred['status']}: {pred.get('error')}")
        url = find_video_url(pred.get("output"))
        if not url:
            raise ProviderError(f"Không tìm thấy video: {str(pred.get('output'))[:300]}")
        return media.download(url, out)


# ---------------------------------------------------------------- Google Veo (Gemini API)
class VeoProvider(VideoProvider):
    URL = "https://generativelanguage.googleapis.com/v1beta"

    def _h(self):
        return {"x-goog-api-key": self.key}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models?pageSize=1000", headers=self._h(), timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return False, msg, []
        ids = [m["name"].removeprefix("models/") for m in r.json().get("models", [])
               if "predictLongRunning" in m.get("supportedGenerationMethods", []) and "veo" in m["name"]]
        if not ids:
            return False, "Key hợp lệ nhưng tài khoản chưa có quyền dùng Veo (cần bật thanh toán).", []
        return True, msg, ids

    def schema(self, model):
        return {"aspectRatio": {"enum": ["16:9", "9:16"]},
                "durationSeconds": {"enum": [4, 6, 8]},
                "resolution": {"enum": ["720p", "1080p"]},
                "negativePrompt": {"type": "string"}}

    def supports_image(self, model):
        return True

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        instance: dict = {"prompt": prompt}
        if image:
            instance["image"] = {"bytesBase64Encoded": media.data_uri(image).split(",", 1)[1], "mimeType": "image/jpeg"}
        r = requests.post(f"{self.URL}/models/{model}:predictLongRunning", headers=self._h(), timeout=120,
                          json={"instances": [instance], "parameters": _clean(params)})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        name = r.json()["name"]
        log("Đã gửi lên Veo, đang chờ...")
        t0 = time.time()
        while True:
            if time.time() - t0 > MAX_WAIT:
                raise ProviderError("Quá thời gian chờ Veo.")
            time.sleep(POLL_SECONDS + 4)
            op = requests.get(f"{self.URL}/{name}", headers=self._h(), timeout=TIMEOUT).json()
            if op.get("done"):
                break
            log(f"Veo: đang tạo ({int(time.time() - t0)}s)")
        if "error" in op:
            raise ProviderError(f"Veo lỗi: {op['error'].get('message')}")
        resp = op.get("response", {}).get("generateVideoResponse", {})
        samples = resp.get("generatedSamples") or []
        if not samples:
            raise ProviderError(f"Veo không trả video (có thể bị bộ lọc nội dung chặn): {resp.get('raiMediaFilteredReasons', resp)}")
        return media.download(samples[0]["video"]["uri"], out, headers=self._h())


# ---------------------------------------------------------------- Google Gemini Omni Flash (Gemini API · Interactions)
def _find_media(obj, kind: str = "video") -> dict | None:
    """Tìm phần nội dung video ({"type": "video", "data" | "uri", ...}) trong kết quả Interactions API."""
    if isinstance(obj, dict):
        mime = str(obj.get("mime_type") or obj.get("mimeType") or "")
        if (obj.get("type") == kind or mime.startswith(kind + "/")) and (obj.get("data") or obj.get("uri")):
            return obj
        for k, v in obj.items():
            if k == "input":  # bỏ qua phần đầu vào được trả lại (ảnh/video mình gửi lên)
                continue
            hit = _find_media(v, kind)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _find_media(v, kind)
            if hit:
                return hit
    return None


def _brief(obj, limit: int = 400) -> str:
    """Kết quả API rút gọn để báo lỗi (bỏ chuỗi base64 dài)."""
    def cut(x):
        if isinstance(x, dict):
            return {k: cut(v) for k, v in x.items()}
        if isinstance(x, list):
            return [cut(v) for v in x[:5]]
        return x[:80] + "…" if isinstance(x, str) and len(x) > 120 else x
    return str(cut(obj))[:limit]


class OmniProvider(VideoProvider):
    """Gemini Omni Flash: model video của Google thay cho Veo 3.1 Preview trên Gemini API (tắt từ 22/10/2026).
    Clip 3–15 giây, 24 fps, 360p–4K, luôn có tiếng. Nhận ảnh khung hình đầu, hoặc ảnh đầu + ảnh cuối (tối đa 10 giây,
    như Frames to video của Flow). Gọi qua Interactions API (REST, không cần cài SDK)."""
    URL = "https://generativelanguage.googleapis.com/v1beta"
    DEFAULT = "gemini-omni-1.2-flash"
    PRICE = {"360p": 0.023, "720p": 0.07, "1080p": 0.104, "4k": 0.209}  # USD / giây (bảng giá Google 12/2026)
    WAIT = 20 * 60

    def _h(self):
        return {"x-goog-api-key": self.key}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models?pageSize=1000", headers=self._h(), timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return False, msg, []
        ids = [m["name"].removeprefix("models/") for m in r.json().get("models", []) if "omni" in m.get("name", "")]
        ids = sorted(dict.fromkeys(ids), key=lambda x: (x != self.DEFAULT, "preview" in x, x))  # bản ổn định lên đầu
        if not ids:
            return True, (f"Key hợp lệ. Danh sách model của key chưa thấy Omni; app vẫn gọi {self.DEFAULT} "
                          "(cần bật thanh toán: gói miễn phí không dùng được Omni)."), [self.DEFAULT]
        return True, msg, ids

    def schema(self, model):
        return {"duration": {"type": "integer", "minimum": 3, "maximum": 15},
                "aspect_ratio": {"enum": ["16:9", "9:16"]},
                "resolution": {"enum": ["360p", "720p", "1080p", "4k"]}}

    def default_params(self, model, aspect, seconds):
        return {"duration": int(min(max(round(seconds), 3), 15)), "aspect_ratio": aspect, "resolution": "720p"}

    def supports_image(self, model):
        return True

    def supports_end_image(self, model):
        return True

    def price_hint(self, model):
        return " · ".join(f"{k} ${v:.3f}/giây" for k, v in self.PRICE.items())

    def price_per_second(self, model, params):
        return self.PRICE.get(params.get("resolution", "720p"), self.PRICE["720p"])

    @staticmethod
    def _image_part(path: Path) -> dict:
        return {"type": "image", "mime_type": "image/jpeg", "data": media.data_uri(path, 1920).split(",", 1)[1]}

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        p = _clean(params)
        secs = int(min(max(round(float(p.get("duration", 8))), 3), 15))
        end_image = end_image if image else None  # ảnh cuối chỉ dùng kèm ảnh đầu
        if end_image:
            secs = min(secs, 10)  # Omni: ảnh đầu + ảnh cuối tối đa 10 giây
        text = prompt + " No spoken dialogue, no voice-over."  # lời đọc do app lồng tiếng riêng
        parts = []
        if image:
            parts.append(self._image_part(image))
            text += " The video starts exactly on the first image"
        if end_image:
            parts.append(self._image_part(end_image))
            text += " and ends exactly on the second image"
        if image:
            text += "; keep the same characters, setting and art style."
        body = {"model": model, "input": [*parts, {"type": "text", "text": text}] if parts else text,
                "response_format": {"type": "video", "aspect_ratio": p.get("aspect_ratio", "16:9"),
                                    "resolution": p.get("resolution", "720p"), "duration": f"{secs}s",
                                    "delivery": "uri"},
                "store": True}  # file > 4 MB phải nhận qua đường dẫn tải về (cần store)
        log(f"Đã gửi lên Gemini Omni ({secs}s, {body['response_format']['resolution']}), đang tạo...")
        t0 = time.time()
        r = requests.post(f"{self.URL}/interactions", headers=self._h(), json=body, timeout=(30, self.WAIT))
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        res = r.json()
        while str(res.get("status") or "completed").lower() in ("in_progress", "queued", "pending", "running") \
                and res.get("id"):
            if time.time() - t0 > self.WAIT:
                raise ProviderError("Quá thời gian chờ Gemini Omni.")
            time.sleep(POLL_SECONDS)
            g = requests.get(f"{self.URL}/interactions/{res['id']}", headers=self._h(), timeout=TIMEOUT)
            if g.status_code >= 400:
                raise ProviderError(http_error(g))
            res = g.json()
            log(f"Gemini Omni: {res.get('status')} ({int(time.time() - t0)}s)")
        if str(res.get("status") or "").lower() in ("failed", "cancelled", "canceled", "incomplete"):
            raise ProviderError(f"Gemini Omni {res.get('status')}: {_brief(res.get('error') or res)}")
        vid = _find_media(res, "video")
        if not vid:
            raise ProviderError(f"Gemini Omni không trả video (có thể bị bộ lọc nội dung chặn): {_brief(res)}")
        out.parent.mkdir(parents=True, exist_ok=True)
        if vid.get("data"):
            out.write_bytes(base64.b64decode(vid["data"]))
            return out
        return self._download(vid["uri"], out, log)

    def _download(self, uri: str, out: Path, log: Log) -> Path:
        """Video giao qua Files API: chờ file sẵn sàng (ACTIVE) rồi tải về."""
        m = re.search(r"/files/([^/:?]+)", uri)
        t0 = time.time()
        while m:
            g = requests.get(f"{self.URL}/files/{m.group(1)}", headers=self._h(), timeout=TIMEOUT)
            state = str(g.json().get("state", "ACTIVE")).upper() if g.status_code < 400 else "ACTIVE"
            if state == "FAILED":
                raise ProviderError("Gemini Omni: xử lý file video bị lỗi (FAILED).")
            if state != "PROCESSING":
                break
            if time.time() - t0 > self.WAIT:
                raise ProviderError("Quá thời gian chờ file video của Gemini Omni.")
            log("Gemini Omni: đang xử lý file video...")
            time.sleep(5)
        return media.download(uri, out, headers=self._h())


# ---------------------------------------------------------------- MuAPI (cổng API của Open Generative AI)
MUAPI_VIDEO = ("Text to Video", "Image to Video")
MUAPI_I2V_HINTS = ("image-to-video", "i2v", "start-end", "first-last", "keyframe", "transition")


class MuapiProvider(VideoProvider):
    """MuAPI: một key, hàng trăm model video (Kling, Seedance, Veo 3.1, Wan, Hailuo, Vidu...), trả tiền theo lượt.
    Tham số dựng từ schema công khai của từng model; giá tra đúng như lúc tính tiền (estimate-cost)."""

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        return muapi.list_models(self.key, list(MUAPI_VIDEO))

    def schema(self, model):
        return muapi.schema(model)

    def takes_image(self, model: str) -> bool:
        """Model thuộc nhóm image-to-video (nhận ảnh khung hình đầu)."""
        cat = muapi.info(model).get("category")  # không tải được danh mục: đoán theo tên
        return cat == "Image to Video" if cat else any(h in model for h in MUAPI_I2V_HINTS)

    def price_hint(self, model):
        cost = muapi.info(model).get("cost")
        return f"giá gốc ${float(cost):.2f}/lượt, đổi theo độ dài và độ phân giải" if cost is not None else ""

    def price_per_second(self, model, params):
        try:
            props = self.schema(model)
        except Exception:
            return None
        body = {k: v["default"] for k, v in props.items() if "default" in v}
        body.update({"prompt": "x", **_clean(params)})
        cost, secs = muapi.estimate(model, body), clip_seconds(params, 0)
        return round(cost / secs, 4) if cost is not None and secs else None

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        props = self.schema(model)
        body = {**_clean(params), "prompt": prompt}
        if image:
            k = image_key(props)
            if not k:
                raise ProviderError("Model này không nhận ảnh đầu vào. Chọn model nhóm image-to-video.")
            log("Tải ảnh khung hình lên MuAPI...")
            body[k] = image_value(props, k, muapi.upload(self.key, image))
            k2 = end_image_key(props) if end_image else None
            if k2:
                body[k2] = muapi.upload(self.key, end_image)
        res = muapi.run(self.key, model, body, log)
        url = muapi.output_url(res) or find_video_url(res)
        if not url:
            raise ProviderError(f"Không tìm thấy video trong kết quả MuAPI: {str(res)[:300]}")
        return media.download(url, out)


# ---------------------------------------------------------------- Google Flow qua gflow-cli (theo gói Google AI)
class GflowProvider(VideoProvider):
    """Google Flow (Veo 3.1 Lite, Omni 1.2 Flash) qua gflow-cli, tính bằng credit Flow của gói Google AI. Nhận ảnh
    đầu và ảnh đầu + ảnh cuối như Frames to video của Flow. Không phải API chính thức (điều khiển trình duyệt)."""
    def _exe(self) -> str:
        return self.setting("exe")

    def login_command(self) -> list[str]:
        return [gflow.exe(self._exe()), "auth", "login", *gflow.profile_args(self.setting("profile"))]

    def test(self):
        try:
            gflow.exe(self._exe())
        except ProviderError as e:
            return False, str(e), []
        ok, msg = gflow.check_login(self._exe(), self.setting("profile"))
        if not ok:
            return False, msg, []
        gflow.models.cache_clear()
        names = list(gflow.video_models(self._exe()))
        msg = "Connect success"
        try:
            code, res, _ = gflow.run(["credits", "user", *gflow.profile_args(self.setting("profile"))], timeout=120,
                                     exe_path=self._exe())
            if code == 0 and res and res.get("credits") is not None:
                msg += f" · còn {res['credits']} credit Flow"
        except ProviderError:
            pass
        return True, msg, names

    def schema(self, model):
        durs = gflow.video_models(self._exe()).get(model) or [4, 6, 8]
        props = {"aspect_ratio": {"enum": ["9:16", "16:9"]}, "duration": {"type": "integer", "enum": durs}}
        if model.startswith("omni"):
            props["resolution"] = {"enum": ["360p", "720p"]}
        return props

    def supports_image(self, model):
        return True

    def supports_end_image(self, model):
        return True

    def price_hint(self, model):
        cap = self.setting("max_credits")
        return ("tính bằng credit Flow của gói Google AI (không tính USD)"
                + (f"; mỗi clip tối đa {cap} credit" if cap else "; đặt giới hạn credit mỗi clip ở tab Kết nối"))

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        p = _clean(params)
        aspect = p.get("aspect_ratio") if p.get("aspect_ratio") in ("9:16", "16:9") else "16:9"
        secs = int(_num(p.get("duration")) or 0)
        end_image = end_image if image else None  # ảnh cuối chỉ dùng kèm ảnh đầu
        if end_image and model.startswith("omni") and secs > gflow.OMNI_END_FRAME_MAX:
            secs = gflow.OMNI_END_FRAME_MAX  # quá 10 giây Flow bỏ ảnh cuối mà vẫn tính credit
        text = prompt + " No spoken dialogue, no voice-over."  # lời đọc do app lồng tiếng riêng
        opts = ["--model", model, "--aspect", aspect, "--count", "1", "--out-file", str(out),
                *gflow.profile_args(self.setting("profile")), *gflow.project_args()]
        if secs:
            opts += ["--duration", str(secs)]
        if p.get("resolution") and model.startswith("omni"):
            opts += ["--resolution", str(p["resolution"])]
        cap = self.setting("max_credits").strip()
        if cap.isdigit():
            opts += ["--max-credits", cap]
        if image:
            opts += ["--initial-frame", str(image)] + (["--end-frame", str(end_image)] if end_image else [])
            args = ["video", "i2v", *opts, "--", text]
        else:
            args = ["video", "t2v", *opts, "--", text]
        out.parent.mkdir(parents=True, exist_ok=True)
        log(f"Gửi lên Google Flow qua gflow ({model}{f', {secs}s' if secs else ''}"
            f"{', ảnh đầu + ảnh cuối' if end_image else ', ảnh đầu' if image else ''})...")
        code, res, err = gflow.run(args, log, timeout=MAX_WAIT + 10 * 60, exe_path=self._exe())
        if code != 0 or not res or res.get("status") != "ok":
            raise ProviderError("Google Flow (gflow): " + gflow.error_text(res, err))
        gflow.remember_project(res)
        f = gflow.result_file(res, out)
        if not f:
            raise ProviderError(f"gflow báo xong nhưng không thấy file video: {str(res)[:300]}")
        if f != out:
            import shutil
            shutil.copyfile(f, out)
        return out


# ---------------------------------------------------------------- OpenAI Sora
class SoraProvider(VideoProvider):
    URL = "https://api.openai.com/v1"

    def _h(self):
        return {"Authorization": f"Bearer {self.key}"}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models", headers=self._h(), timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return False, msg, []
        ids = sorted(m["id"] for m in r.json().get("data", []) if "sora" in m["id"])
        if not ids:
            return False, "Key hợp lệ nhưng tài khoản chưa có quyền dùng Sora.", []
        return True, msg, ids

    def schema(self, model):
        return {"seconds": {"enum": ["4", "8", "12"]},
                "size": {"enum": ["1280x720", "720x1280", "1792x1024", "1024x1792"]}}

    def supports_image(self, model):
        return True

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        fields: dict = {"model": (None, model), "prompt": (None, prompt)}
        fields.update({k: (None, str(v)) for k, v in _clean(params).items()})
        ref = None
        if image:  # Sora yêu cầu ảnh đúng bằng kích thước video
            w, h = (int(x) for x in str(params.get("size", "1280x720")).split("x"))
            ref = media.fit_image(image, out.with_suffix(".ref.jpg"), w, h, "JPEG")
            fields["input_reference"] = (ref.name, open(ref, "rb"), "image/jpeg")
        try:
            r = requests.post(f"{self.URL}/videos", headers=self._h(), files=fields, timeout=120)
        finally:
            if ref:
                fields["input_reference"][1].close()
                ref.unlink(missing_ok=True)
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        vid = r.json()
        t0 = time.time()
        while vid.get("status") not in ("completed", "failed"):
            if time.time() - t0 > MAX_WAIT:
                raise ProviderError("Quá thời gian chờ Sora.")
            time.sleep(POLL_SECONDS)
            vid = requests.get(f"{self.URL}/videos/{vid['id']}", headers=self._h(), timeout=TIMEOUT).json()
            log(f"Sora: {vid.get('status')} {vid.get('progress', '')}% ({int(time.time() - t0)}s)")
        if vid["status"] == "failed":
            raise ProviderError(f"Sora lỗi: {vid.get('error')}")
        return media.download(f"{self.URL}/videos/{vid['id']}/content", out, headers=self._h())


# ---------------------------------------------------------------- Worker mô hình mở (Colab / máy có GPU)
class WorkerProvider(VideoProvider):
    """Gọi worker/stickman_worker.py đang chạy trên Colab (qua đường hầm) hoặc máy có card NVIDIA."""

    def _url(self) -> str:
        return worker_client.normalize_url(self.setting("url"))

    def _token(self) -> str:
        return self.setting("token").strip()

    def test(self):
        ok, msg, info = worker_client.health(self._url(), self._token(), colab=self.pid == "colab")
        return ok, msg, info.get("models", [])

    def schema(self, model):
        return {"duration": {"type": "integer", "minimum": 2, "maximum": 5 if "wan" in model else 6},  # Wan: 81 frame/16fps
                "aspect_ratio": {"enum": ["16:9", "9:16"]},
                "steps": {"type": "integer", "minimum": 2, "maximum": 60}}

    def default_params(self, model, aspect, seconds):
        # Wan image-to-video (2.2 TI2V 5B, 2.1 I2V 14B) và LTX 0.9.5: 40 bước; bản -fast (LoRA lightx2v) chỉ chạy
        # đúng 4 bước; còn lại (gồm Wan FLF2V 14B 720P rất nặng): 30 bước
        if model.endswith("-fast"):
            steps = 4
        elif ("wan" in model and "i2v" in model) or "0.9.5" in model:
            steps = 40
        else:
            steps = 30
        top = self.schema(model)["duration"]["maximum"]
        p = {"duration": int(min(max(seconds, 2), top)), "aspect_ratio": aspect, "steps": steps}
        if "ltx" in model:  # LTX đọc 256 token prompt như bản gốc (diffusers mặc định chỉ 128); worker cũ bỏ qua
            p["max_seq"] = 256
        return p

    def supports_image(self, model):
        return "i2v" in model or "flf2v" in model

    def supports_end_image(self, model):  # khớp "end_image" trong MODELS của worker
        return "0.9.5" in model or "flf2v" in model

    def supports_cond_video(self, model):  # khớp "cond_video" trong MODELS của worker
        return "0.9.5" in model

    def generate(self, model, prompt, params, out, log, image=None, end_image=None, cond_video=None):
        job = {"model": model, "prompt": prompt, "negative_prompt": NEGATIVE, **_clean(params)}
        if image:
            if not self.supports_image(model):
                raise ProviderError("Model này của worker không nhận ảnh. Chọn model có 'i2v'.")
            job["image_b64"] = _b64(image)
        if end_image and self.supports_end_image(model):
            job["end_image_b64"] = _b64(end_image)
        if cond_video and self.supports_cond_video(model):
            job["cond_video_b64"] = _b64(cond_video)
        data = worker_client.run_job(self._url(), self._token(), job, log)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return out


MODEL = Setting("model", "Model")

VIDEO_PROVIDERS: list[VideoProvider] = [
    MotionProvider("motion", "Ảnh tĩnh + zoom/lia máy (KHÔNG phải video AI)",
                   "Mỗi cảnh 1 ảnh AI đứng yên, app chỉ zoom/lia máy. Rẻ nhất nhưng nhân vật không cử động. "
                   "Muốn nhân vật chuyển động thật như video Gemini/Veo: chọn Veo, fal.ai, Sora, Replicate hoặc Colab."),
    GflowProvider("gflow", "Google Flow qua gflow-cli (Veo 3.1 / Omni, theo gói Google AI)",
                  "Tạo video trên Google Flow bằng tài khoản Google đã đăng nhập, tính vào credit Flow của gói Google AI "
                  "Pro/Ultra (không cần API key). Nhận ảnh đầu và ảnh đầu + ảnh cuối như Frames to video. Cài: `uv tool "
                  "install gflow-cli` (hoặc `pip install gflow-cli`), bấm 🔑 Mở cửa sổ đăng nhập một lần, rồi Kết nối. "
                  "⚠️ Không phải API chính thức của Google (điều khiển trình duyệt): Google có thể đổi giao diện làm hỏng, "
                  "và việc tự động hoá có thể trái điều khoản của Google. Dùng tài khoản bạn chấp nhận rủi ro.",
                  settings=[Setting("exe", "Đường dẫn gflow (để trống = tự tìm)", ""),
                            Setting("profile", "Hồ sơ đăng nhập gflow (để trống = mặc định)", ""),
                            Setting("project", "Project id trên Flow (để trống = tự tạo 'Video Auto Studio')", ""),
                            Setting("max_credits", "Giới hạn credit mỗi clip (để trống = không giới hạn)", "",
                                    "gflow từ chối trước khi gửi nếu Flow báo giá vượt mức này (không tốn credit)."),
                            MODEL]),
    MuapiProvider("muapi", "MuAPI – Open Generative AI (Kling, Seedance, Veo 3.1, Wan, Hailuo, Vidu...)",
                  "Cổng API mà Open Generative AI (github.com/anil-matcha/open-generative-ai) dùng: một key gọi hàng trăm "
                  "model video, nhiều model nhận ảnh đầu + ảnh cuối. Trả tiền theo lượt từ ví MuAPI; app tự tra giá theo "
                  "tham số trước khi chạy.",
                  key_env="MUAPI_API_KEY", key_link="https://muapi.ai/access-keys", settings=[MODEL]),
    FalProvider("fal", "fal.ai (Kling, Veo, Seedance, Hailuo, Wan, LTX...)",
                "Một key dùng được hàng chục model video, có cả image-to-video. Danh sách lấy trực tiếp từ fal.ai.",
                key_env="FAL_KEY", key_link="https://fal.ai/dashboard/keys", settings=[MODEL]),
    OmniProvider("omni", "Google Gemini Omni Flash (Gemini API)",
                 "Model video mới của Google, thay Veo 3.1 Preview trên Gemini API. Clip 3–15 giây có tiếng, nhận ảnh "
                 "đầu hoặc ảnh đầu + ảnh cuối. Dùng chung GEMINI_API_KEY; cần bật thanh toán (gói miễn phí không dùng "
                 "được). Giá tham khảo 720p ≈ $0.07/giây.",
                 key_env="GEMINI_API_KEY", key_link="https://aistudio.google.com/apikey", settings=[MODEL]),
    VeoProvider("veo", "Google Veo (Gemini API)", "Cần tài khoản Gemini API đã bật thanh toán. Lưu ý: Veo 3.1 Preview "
                "trên Gemini API đã tắt từ 22/10/2026, Google chuyển sang Gemini Omni Flash.",
                key_env="GEMINI_API_KEY", key_link="https://aistudio.google.com/apikey", settings=[MODEL]),
    SoraProvider("sora", "OpenAI Sora", "Key API OpenAI (tính phí riêng, không thuộc gói ChatGPT Plus).",
                 key_env="OPENAI_API_KEY", key_link="https://platform.openai.com/api-keys", settings=[MODEL]),
    ReplicateProvider("replicate", "Replicate", "Một token dùng nhiều model video mở và thương mại.",
                      key_env="REPLICATE_API_TOKEN", key_link="https://replicate.com/account/api-tokens",
                      settings=[MODEL]),
    WorkerProvider("colab", "Google Colab (Wan / LTX miễn phí trên GPU Colab)",
                   "Mở notebook worker/stickman_colab.ipynb trên Colab, chạy hết, rồi dán URL + token vào đây. "
                   "Cùng một worker tạo được cả ảnh (SDXL) lẫn video. Video trên Colab miễn phí còn thử nghiệm.",
                   settings=[Setting("url", "URL worker (…trycloudflare.com)", ""), Setting("token", "Token", ""), MODEL]),
    WorkerProvider("local", "Máy có card NVIDIA (Wan / LTX)",
                   "Chạy worker/stickman_worker.py trên máy có GPU NVIDIA (máy này hoặc máy khác trong mạng LAN).",
                   settings=[Setting("url", "URL worker", "http://localhost:8000"), Setting("token", "Token", ""), MODEL]),
    DemoProvider("demo", "Demo – ảnh giữ chỗ (không phải video AI)",
                 "Chỉ vẽ một người que đứng yên kèm chữ mô tả cảnh, để thử quy trình mà không tốn tiền."),
]
