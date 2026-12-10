"""Nhà cung cấp tạo video. Tham số dựng tự động từ schema; hỗ trợ ảnh khung hình đầu (image-to-video)."""
from __future__ import annotations

import base64
import re
import textwrap
import time
from pathlib import Path
from typing import Callable

import requests

from . import falapi, media, worker_client
from .base import TIMEOUT, Provider, ProviderError, Setting, auth_check, http_error

NEGATIVE = "text, letters, captions, subtitles, watermark, logo, blurry, distorted anatomy, extra limbs"
POLL_SECONDS = 6
MAX_WAIT = 30 * 60
Log = Callable[[str], None]
# tên tham số ảnh đầu vào hay gặp ở các model image-to-video
IMAGE_KEYS = ["image_url", "start_image_url", "first_frame_url", "first_frame_image", "start_image", "input_image",
              "image", "image_urls", "reference_image_urls"]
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


def plan_parts(props: dict, params: dict, seconds: float) -> list[float]:
    """Dự tính các đoạn model phải tạo cho 1 clip `seconds` giây (vd Colab 10s → [6, 4])."""
    parts: list[float] = []
    total = 0.0
    while total < seconds - 0.25 and len(parts) < MAX_PARTS:
        need = seconds - total
        d = clip_seconds(fit_duration(props, params, need), need)
        parts.append(d)
        total += d
    return parts


def last_frame(video: Path, out: Path) -> Path:
    """Khung hình cuối của clip (để nối tiếp clip sau cho liền mạch)."""
    media.ffmpeg(["-sseof", "-0.6", "-i", str(video), "-update", "1", "-q:v", "1", str(out)])
    if not out.exists():
        raise ProviderError(f"Không lấy được khung hình cuối của {video.name}")
    return out


def join_parts(parts: list[Path], out: Path, seconds: float | None = None) -> Path:
    """Ghép các đoạn (bỏ khung hình trùng ở đầu đoạn nối), giữ tiếng nếu có, cắt đúng độ dài."""
    w, h, fps = media.video_info(parts[0])
    fps = fps if 10 <= fps <= 60 else 24
    w, h = w // 2 * 2, h // 2 * 2
    audio = [media.has_audio(p) for p in parts]
    args: list[str] = []
    for p in parts:
        args += ["-i", str(p)]
    extra, filt, labels = len(parts), [], ""
    for i, p in enumerate(parts):
        ss = 1.0 / fps if i else 0.0  # khung đầu đoạn sau = khung cuối đoạn trước
        d = max(0.1, media.duration(p) - ss)
        filt.append(f"[{i}:v]trim=start={ss:.4f},setpts=PTS-STARTPTS,scale={w}:{h}:force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:g},format=yuv420p[v{i}]")
        labels += f"[v{i}]"
        if any(audio):
            if audio[i]:
                filt.append(f"[{i}:a]atrim=start={ss:.4f},asetpts=PTS-STARTPTS,aresample=48000,"
                            f"aformat=channel_layouts=stereo,apad,atrim=end={d:.4f}[a{i}]")
            else:
                args += ["-f", "lavfi", "-t", f"{d:.4f}", "-i", "anullsrc=r=48000:cl=stereo"]
                filt.append(f"[{extra}:a]anull[a{i}]")
                extra += 1
            labels += f"[a{i}]"
    n, has_a = len(parts), any(audio)
    filt.append(f"{labels}concat=n={n}:v=1:a={int(has_a)}[v]" + ("[a]" if has_a else ""))
    args += ["-filter_complex", ";".join(filt), "-map", "[v]"] + (["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if has_a else [])
    if seconds:
        args += ["-t", f"{seconds:.3f}"]
    args += ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    media.ffmpeg(args)
    return out


def make_clip(vp: "VideoProvider", model: str, prompt: str, params: dict, out: Path, log: Log,
              image: Path | None, seconds: float) -> Path:
    """Tạo 1 clip AI dài đúng `seconds` giây.

    Model chỉ tạo được tối đa N giây mỗi lần (Veo 8s, Colab 6s...) → tạo đoạn đầu, lấy khung hình cuối làm ảnh
    bắt đầu cho đoạn tiếp theo (image-to-video) để chuyển động liền mạch, rồi ghép lại và cắt đúng độ dài.
    Model không nhận ảnh thì đoạn sau là 1 góc máy mới của cùng cảnh (giống video nhiều shot trên Gemini).
    """
    if getattr(vp, "needs_image", False) or vp.pid == "demo":  # ảnh tĩnh + zoom: không cần nối
        return vp.generate(model, prompt, fit_duration(vp.schema(model), params, seconds), out, log, image=image)
    props = vp.schema(model)
    try:
        chain_img = bool(image) or vp.supports_image(model)
    except Exception:
        chain_img = bool(image)
    work = out.with_name(out.stem + "_parts")
    work.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    total, start = 0.0, image
    try:
        while total < seconds - 0.25 and len(parts) < MAX_PARTS:
            need = seconds - total
            p = fit_duration(props, params, need)
            part = work / f"part{len(parts)}.mp4"
            tag = f"đoạn {len(parts) + 1}" if parts else "clip"
            log(f"Đang tạo {tag} ({clip_seconds(p, need):g}s, cần thêm {need:.1f}s)...")
            msg = (lambda m, t=tag: log(f"{t}: {m}"))
            if parts and not chain_img:
                vp.generate(model, prompt + " Different camera angle, same moment, continuing the action.", p, part, msg)
            else:
                vp.generate(model, prompt if not parts else prompt + " The action continues smoothly from the first frame.",
                            p, part, msg, image=start)
            got = media.duration(part)
            if got < 0.5:
                raise ProviderError(f"Model trả về clip quá ngắn ({got:.2f}s).")
            parts.append(part)
            total += got - (1 / 24 if len(parts) > 1 else 0)
            if total < seconds - 0.25 and chain_img:
                start = last_frame(part, work / f"last{len(parts)}.png")
        if total < seconds - 0.25:
            log(f"⚠️ Chỉ tạo được {total:.1f}s / {seconds:g}s.")
        log(f"Ghép {len(parts)} đoạn → {min(total, seconds):.1f}s" if len(parts) > 1 else "Cắt đúng độ dài...")
        join_parts(parts, out, seconds)
    finally:
        for f in work.glob("*"):
            f.unlink(missing_ok=True)
        work.rmdir()
    return out


def audio_capable(vp: "VideoProvider", model: str, props: dict | None = None) -> bool:
    """Model video có tự tạo tiếng (tiếng động, nhạc, giọng nhân vật) không."""
    if vp.pid == "veo":
        return not model.startswith("veo-2")
    if vp.pid == "sora":
        return True
    if vp.pid in ("fal", "replicate"):
        try:
            props = vp.schema(model) if props is None else props
            return any(k.lower() in AUDIO_KEYS for k in props) or "veo3" in model.replace("-", "")
        except Exception:
            return False
    return False


class VideoProvider(Provider):
    needs_image = False  # True = bắt buộc có ảnh khung hình (vd: Ảnh tĩnh + zoom/lia máy)

    def schema(self, model: str) -> dict:
        """Thuộc tính đầu vào của model: {tên: spec}."""
        return {}

    def supports_image(self, model: str) -> bool:
        return bool(image_key(self.schema(model)))

    def default_params(self, model: str, aspect: str, seconds: float) -> dict:
        return build_params(self.schema(model), aspect, seconds)

    def generate(self, model: str, prompt: str, params: dict, out: Path, log: Log, image: Path | None = None) -> Path:
        raise NotImplementedError

    def price_hint(self, model: str) -> str:
        return ""


def _frame(params: dict) -> tuple[int, int]:
    aspect = params.get("_aspect") or params.get("aspect_ratio")  # _aspect = khung hình của dự án (app truyền vào)
    return (720, 1280) if aspect == "9:16" else (1280, 720)


# ---------------------------------------------------------------- Demo (miễn phí)
class DemoProvider(VideoProvider):
    def test(self):
        return True, "Connect success", ["demo"]

    def schema(self, model):
        return {"duration": {"type": "integer", "minimum": 2, "maximum": 15}, "aspect_ratio": {"enum": ["16:9", "9:16"]}}

    def supports_image(self, model):
        return True

    def generate(self, model, prompt, params, out, log, image=None):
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

    def generate(self, model, prompt, params, out, log, image=None):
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

    def generate(self, model, prompt, params, out, log, image=None):
        body = _clean(params)
        body["prompt"] = prompt
        if image:
            k = image_key(self.schema(model))
            if not k:
                raise ProviderError("Model này không nhận ảnh đầu vào. Chọn model có 'image-to-video' trong tên.")
            body[k] = [media.data_uri(image)] if k.endswith("urls") else media.data_uri(image)
        res = falapi.run(self.key, model, body, log)
        url = find_video_url(res)
        if not url:
            raise ProviderError(f"Không tìm thấy video trong kết quả: {str(res)[:300]}")
        return media.download(url, out)


# ---------------------------------------------------------------- Replicate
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
        r = requests.get(f"{self.API}/models/{model}", headers=self._h(), timeout=TIMEOUT)
        if r.status_code >= 400:
            return {}
        schemas = ((r.json().get("latest_version") or {}).get("openapi_schema") or {}).get("components", {}).get("schemas", {})
        return {k: falapi.resolve(v, schemas) for k, v in schemas.get("Input", {}).get("properties", {}).items()}

    def generate(self, model, prompt, params, out, log, image=None):
        body = _clean(params)
        body["prompt"] = prompt
        if image:
            k = image_key(self.schema(model))
            if not k:
                raise ProviderError("Model này không nhận ảnh đầu vào.")
            body[k] = [media.data_uri(image)] if k.endswith("urls") else media.data_uri(image)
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

    def generate(self, model, prompt, params, out, log, image=None):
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

    def generate(self, model, prompt, params, out, log, image=None):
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
        return {"duration": {"type": "integer", "minimum": 2, "maximum": 6},
                "aspect_ratio": {"enum": ["16:9", "9:16"]},
                "steps": {"type": "integer", "minimum": 8, "maximum": 60}}

    def default_params(self, model, aspect, seconds):
        return {"duration": int(min(max(seconds, 2), 6)), "aspect_ratio": aspect, "steps": 30}

    def supports_image(self, model):
        return "i2v" in model

    def generate(self, model, prompt, params, out, log, image=None):
        job = {"model": model, "prompt": prompt, "negative_prompt": NEGATIVE, **_clean(params)}
        if image:
            if "i2v" not in model:
                raise ProviderError("Model này của worker không nhận ảnh. Chọn model có 'i2v'.")
            job["image_b64"] = base64.b64encode(Path(image).read_bytes()).decode()
        data = worker_client.run_job(self._url(), self._token(), job, log)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return out


MODEL = Setting("model", "Model")

VIDEO_PROVIDERS: list[VideoProvider] = [
    MotionProvider("motion", "Ảnh tĩnh + zoom/lia máy (KHÔNG phải video AI)",
                   "Mỗi cảnh 1 ảnh AI đứng yên, app chỉ zoom/lia máy. Rẻ nhất nhưng nhân vật không cử động. "
                   "Muốn nhân vật chuyển động thật như video Gemini/Veo: chọn Veo, fal.ai, Sora, Replicate hoặc Colab."),
    FalProvider("fal", "fal.ai (Kling, Veo, Seedance, Hailuo, Wan, LTX...)",
                "Một key dùng được hàng chục model video, có cả image-to-video. Danh sách lấy trực tiếp từ fal.ai.",
                key_env="FAL_KEY", key_link="https://fal.ai/dashboard/keys", settings=[MODEL]),
    VeoProvider("veo", "Google Veo (Gemini API)", "Cần tài khoản Gemini API đã bật thanh toán.",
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
