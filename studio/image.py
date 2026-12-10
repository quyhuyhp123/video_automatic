"""Tạo ảnh: ảnh nhân vật tham chiếu và ảnh khung hình cho từng cảnh (có gửi kèm ảnh tham chiếu)."""
from __future__ import annotations

import base64
import re
import textwrap
import time
from pathlib import Path
from typing import Callable

import requests

from dataclasses import dataclass

from . import config, falapi, media, worker_client
from .base import TIMEOUT, Provider, ProviderError, Setting, auth_check, http_error

Log = Callable[[str], None]


def size_for(aspect: str) -> tuple[int, int]:
    return (720, 1280) if aspect == "9:16" else (1280, 720)


class ImageProvider(Provider):
    def generate(self, model: str, prompt: str, aspect: str, refs: list[Path], out: Path, log: Log) -> Path:
        raise NotImplementedError


# ---------------------------------------------------------------- Demo (miễn phí)
class DemoImage(ImageProvider):
    def test(self):
        return True, "Connect success", ["demo"]

    def generate(self, model, prompt, aspect, refs, out, log):
        from PIL import Image, ImageDraw, ImageFont

        w, h = size_for(aspect)
        img = Image.new("RGB", (w, h), (238, 242, 247))
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 28)
        except OSError:
            font = ImageFont.load_default()
        if refs:  # dán ảnh tham chiếu thu nhỏ ở góc để thấy nó đã được dùng
            ref = Image.open(refs[0]).convert("RGB")
            ref.thumbnail((w // 4, h // 4))
            img.paste(ref, (w - ref.width - 30, 30))
        y = 40
        for line in textwrap.wrap("ẢNH DEMO: " + prompt[-260:], 34 if aspect == "9:16" else 60)[:6]:
            d.text((40, y), line, fill=(50, 60, 80), font=font)
            y += 38
        cx, cy = w // 2, int(h * 0.6)
        d.ellipse([cx - 45, cy - 170, cx + 45, cy - 80], outline="black", width=7)
        for a, b in [((cx, cy - 80), (cx, cy + 40)), ((cx, cy - 50), (cx - 80, cy + 10)), ((cx, cy - 50), (cx + 80, cy - 20)),
                     ((cx, cy + 40), (cx - 55, cy + 140)), ((cx, cy + 40), (cx + 55, cy + 140))]:
            d.line([a, b], fill="black", width=7)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, "PNG")
        return out


# ---------------------------------------------------------------- Gemini (Nano Banana)
class GeminiImage(ImageProvider):
    URL = "https://generativelanguage.googleapis.com/v1beta"

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models?pageSize=1000", headers={"x-goog-api-key": self.key}, timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return ok, msg, []
        ids = [m["name"].removeprefix("models/") for m in r.json().get("models", [])
               if "image" in m["name"] and "generateContent" in m.get("supportedGenerationMethods", [])]
        if not ids:
            return False, "Key hợp lệ nhưng không có model tạo ảnh.", []
        return True, msg, ids

    def generate(self, model, prompt, aspect, refs, out, log):
        parts = [{"text": prompt}]
        for ref in refs:
            parts.append({"inlineData": {"mimeType": "image/jpeg",
                                         "data": media.data_uri(ref).split(",", 1)[1]}})
        log("Đang vẽ ảnh bằng Gemini...")
        r = requests.post(f"{self.URL}/models/{model}:generateContent", headers={"x-goog-api-key": self.key},
                          timeout=300, json={"contents": [{"parts": parts}], "generationConfig": {
                              "responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}}})
        if r.status_code >= 400:
            msg = http_error(r)
            if r.status_code == 429 and "limit: 0" in r.text:  # key gói miễn phí: hạn mức ảnh = 0, thử lại vô ích
                msg = ("Key Gemini này là gói miễn phí: hạn mức tạo ảnh = 0. Bật thanh toán cho key, hoặc dùng "
                       "nguồn ảnh Google Colab (SDXL, miễn phí).")
                old = config.load_connections().get(self.pid, {})
                config.save_connection(self.pid, False, msg, old.get("models"))
            raise ProviderError(msg)
        data = r.json()
        for cand in data.get("candidates", []):
            for p in cand.get("content", {}).get("parts", []):
                blob = p.get("inlineData") or p.get("inline_data")
                if blob and blob.get("data"):
                    return media.to_png(base64.b64decode(blob["data"]), out)
        reason = data.get("promptFeedback", {}).get("blockReason") or \
            (data.get("candidates") or [{}])[0].get("finishReason")
        raise ProviderError(f"Gemini không trả ảnh (lý do: {reason}).")


# ---------------------------------------------------------------- fal.ai
IMAGE_SIZE = {"16:9": "landscape_16_9", "9:16": "portrait_16_9"}


class FalImage(ImageProvider):
    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        return falapi.list_models(self.key, ["text-to-image", "image-to-image"])

    def generate(self, model, prompt, aspect, refs, out, log):
        props = falapi.schema(self.key, model)
        body: dict = {"prompt": prompt}
        if "aspect_ratio" in props and (not props["aspect_ratio"].get("enum") or aspect in props["aspect_ratio"]["enum"]):
            body["aspect_ratio"] = aspect
        if "image_size" in props:
            enum = props["image_size"].get("enum") or []
            body["image_size"] = IMAGE_SIZE[aspect] if not enum or IMAGE_SIZE[aspect] in enum else \
                dict(zip(("width", "height"), size_for(aspect)))
        if "num_images" in props:
            body["num_images"] = 1
        if refs:
            if "image_urls" in props:
                body["image_urls"] = [media.data_uri(p) for p in refs]
            elif "image_url" in props:
                body["image_url"] = media.data_uri(refs[0])
            else:
                log("⚠️ Model này không nhận ảnh tham chiếu; nên chọn model có '/edit' trong tên.")
        res = falapi.run(self.key, model, body, log)
        imgs = res.get("images") or ([res["image"]] if isinstance(res.get("image"), dict) else [])
        url = imgs[0].get("url") if imgs else None
        if not url:
            raise ProviderError(f"Không tìm thấy ảnh trong kết quả: {str(res)[:300]}")
        if url.startswith("data:"):
            return media.to_png(base64.b64decode(url.split(",", 1)[1]), out)
        return media.to_png(requests.get(url, timeout=120).content, out)


# ---------------------------------------------------------------- OpenAI (GPT Image)
class OpenAIImage(ImageProvider):
    URL = "https://api.openai.com/v1"

    def _h(self):
        return {"Authorization": f"Bearer {self.key}"}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models", headers=self._h(), timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return ok, msg, []
        ids = sorted(m["id"] for m in r.json().get("data", []) if re.search(r"image|dall-e", m["id"]))
        return (True, msg, ids) if ids else (False, "Key hợp lệ nhưng không có model tạo ảnh.", [])

    def generate(self, model, prompt, aspect, refs, out, log):
        size = "1024x1536" if aspect == "9:16" else "1536x1024"
        log("Đang vẽ ảnh bằng OpenAI...")
        if refs:
            files = [("image[]", (p.name, open(p, "rb"), "image/png")) for p in refs]
            try:
                r = requests.post(f"{self.URL}/images/edits", headers=self._h(), timeout=300, files=files,
                                  data={"model": model, "prompt": prompt, "size": size})
            finally:
                for _, (_, fh, _) in files:
                    fh.close()
        else:
            r = requests.post(f"{self.URL}/images/generations", headers=self._h(), timeout=300,
                              json={"model": model, "prompt": prompt, "size": size, "n": 1})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        item = r.json()["data"][0]
        if item.get("b64_json"):
            return media.to_png(base64.b64decode(item["b64_json"]), out)
        return media.to_png(requests.get(item["url"], timeout=120).content, out)


# ---------------------------------------------------------------- Worker GPU (Colab / máy NVIDIA)
WORKER_NEGATIVE = ("text, letters, words, watermark, signature, caption, speech bubble, blurry, lowres, "
                   "jpeg artifacts, deformed, extra limbs, extra heads, bad anatomy")
_LOOKS_3D = re.compile(r"\b3d\b|cgi|render|photo|realistic|claymation|plasticine|voxel|low-poly|vinyl|diorama", re.I)


def worker_negative(prompt: str) -> str:
    """Prompt loại trừ cho SDXL: phong cách 2D thì loại trừ thêm ảnh chụp/3D, phong cách 3D/ảnh thật thì không."""
    return WORKER_NEGATIVE if _LOOKS_3D.search(prompt) else WORKER_NEGATIVE + ", photo, photorealistic, 3d render"


@dataclass
class WorkerImage(ImageProvider):
    """Tạo ảnh bằng SDXL trên worker. Dùng chung URL + token với nguồn video `shared_with` (cùng một worker)."""
    shared_with: str = ""
    # Ảnh tham chiếu chỉ đưa vào khối "phong cách" của SDXL (InstantStyle, worker v3): giữ màu lông, chất liệu, nét
    # vẽ của nhân vật mà KHÔNG chép bố cục ảnh tham chiếu → cảnh vẽ đúng hành động và có đủ nhân vật khác.
    # Worker cũ (v2) không có chế độ này: dùng độ bám chung thấp (cao quá thì SDXL chép nguyên ảnh nhân vật).
    ref_strength: float = 0.6
    ref_strength_old: float = 0.45

    def setting_key(self, key):
        return f"{self.shared_with}.{key}" if key in ("url", "token") else super().setting_key(key)

    def _url(self) -> str:
        return worker_client.normalize_url(self.setting("url"))

    def test(self):
        ok, msg, info = worker_client.health(self._url(), self.setting("token").strip(), colab=self.shared_with == "colab")
        if ok and not info.get("image_models"):
            return False, ("Worker này chưa có model ảnh: mở notebook bản mới (worker/stickman_colab.ipynb) "
                           "rồi chạy lại."), []
        return ok, msg, info.get("image_models", [])

    def _features(self) -> list[str]:
        """Tính năng của worker (hỏi /health), nhớ 5 phút theo URL: khỏi hỏi lại cho từng ảnh."""
        url = self._url()
        hit = _FEATURES.get(url)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        ok, _, info = worker_client.health(url, self.setting("token").strip())
        feats = list(info.get("features") or []) if ok else []
        if ok:
            _FEATURES[url] = (time.time(), feats)
        return feats

    def generate(self, model, prompt, aspect, refs, out, log, seed: int | None = None):
        job = {"model": model, "prompt": prompt, "aspect_ratio": aspect}
        if seed is not None:
            job["seed"] = int(seed)
        if not uses_ref_image(model):  # FLUX: giữ nhân vật bằng mô tả chi tiết, không có IP-Adapter
            refs = []
        else:
            job["negative_prompt"] = worker_negative(prompt)
        if refs:
            job["image_b64"] = media.data_uri(refs[0], 1024).split(",", 1)[1]
            if "ref_mode" in self._features():
                job.update(ref_mode="style", ref_strength=self.ref_strength)
            else:
                job["ref_strength"] = self.ref_strength_old
        log("Đang vẽ ảnh trên worker GPU...")
        return media.to_png(worker_client.run_job(self._url(), self.setting("token").strip(), job, log), out)


_FEATURES: dict[str, tuple[float, list[str]]] = {}


def uses_ref_image(model: str) -> bool:
    """Model ảnh trên worker có nhận ảnh nhân vật tham chiếu (IP-Adapter) không. FLUX thì không."""
    return "flux" not in (model or "").lower()


MODEL = Setting("model", "Model")

IMAGE_PROVIDERS: list[ImageProvider] = [
    DemoImage("demo_img", "Demo – ảnh giữ chỗ (miễn phí)", "Vẽ người que đơn giản + chữ mô tả, để thử quy trình."),
    GeminiImage("gemini_img", "Gemini (Nano Banana)", "Dùng chung key Gemini API. Nhận ảnh tham chiếu để giữ nhân vật. ⚠️ Cần bật thanh toán: key miễn phí có hạn mức tạo ảnh = 0 (Connect success chỉ nghĩa là key hợp lệ).",
                key_env="GEMINI_API_KEY", key_link="https://aistudio.google.com/apikey", settings=[MODEL]),
    FalImage("fal_img", "fal.ai (Flux, Nano Banana, Seedream, Qwen...)",
             "Dùng chung key fal.ai. Muốn giữ nhân vật, chọn model có '/edit' trong tên.",
             key_env="FAL_KEY", key_link="https://fal.ai/dashboard/keys", settings=[MODEL]),
    OpenAIImage("openai_img", "OpenAI (GPT Image)", "Dùng chung key OpenAI API.", key_env="OPENAI_API_KEY",
                key_link="https://platform.openai.com/api-keys", settings=[MODEL]),
    WorkerImage("colab_img", "Google Colab (FLUX / SDXL, miễn phí trên GPU Colab)",
                "Chạy notebook worker/stickman_colab.ipynb trên Colab. Dùng chung URL + token với Colab ở mục Tạo video. "
                "flux-schnell: hiểu prompt dài, vẽ đúng dáng nhân vật/hành động/nhiều nhân vật (nên dùng). sdxl: nhận "
                "ảnh nhân vật tham chiếu (IP-Adapter). Ảnh đầu tiên lâu vì phải nạp model.",
                settings=[Setting("url", "URL worker (…trycloudflare.com)", ""), Setting("token", "Token", ""), MODEL],
                shared_with="colab"),
    WorkerImage("local_img", "Máy có card NVIDIA (FLUX / SDXL)",
                "Dùng chung worker với mục Máy có card NVIDIA ở phần Tạo video.",
                settings=[Setting("url", "URL worker", "http://localhost:8000"), Setting("token", "Token", ""), MODEL],
                shared_with="local"),
]


# ---------------------------------------------------------------- prompt ảnh
def _style_ref_note(n: int) -> str:
    return (f" Match the art style, rendering, line work, palette and lighting of the {n} attached style reference "
            "image(s) exactly; copy only their style, not their content or layout.") if n else ""


def character_sheet_prompt(style_anchor: str, character: str, n_style_refs: int = 0) -> str:
    return (f"{style_anchor} Character design reference sheet of {character}: the same character shown full body "
            "three times side by side — front view, side view, back view — neutral standing pose, plain white "
            "background, consistent proportions and art style." + _style_ref_note(n_style_refs) + " No text, no labels.")


def character_portrait_prompt(style_anchor: str, character: str, n_style_refs: int = 0) -> str:
    """Ảnh nhân vật cho SDXL + IP-Adapter (Colab / card NVIDIA): MỘT nhân vật duy nhất. Bảng nhiều góc làm
    IP-Adapter chép luôn bố cục nhiều nhân vật sang mọi cảnh. Nhân vật đặt ĐẦU prompt (SDXL chỉ đọc rõ phần đầu);
    ảnh mẫu phong cách đi qua IP-Adapter nên không cần câu dặn dò về nó."""
    return (f"Full body character portrait of {character.strip().rstrip('.')}, a single character only, standing "
            "upright like a person, front three-quarter view, centered, friendly neutral pose, plain light grey studio "
            f"background, soft even lighting. {style_anchor}")


def keyframe_prompt(style_anchor: str, character: str, visual: str, has_ref: bool, n_style_refs: int = 0) -> str:
    first = "the FIRST reference image" if n_style_refs else "the reference image"
    keep = (f" Keep the main character EXACTLY as in {first}: same head shape, face, proportions, "
            "clothing, colors and art style. Use it only for the character's look, not for layout.") if has_ref else ""
    if n_style_refs:
        keep += (" The other reference images" if has_ref else " The reference images") +             " are style references only:" + _style_ref_note(n_style_refs).replace(f" the {n_style_refs} attached style reference image(s)", " them")
    return (f"{style_anchor} Main character: {character}. Scene: {visual}{keep} A single cinematic frame, "
            "full scene composition. No text, no letters, no captions, no speech bubbles.")
