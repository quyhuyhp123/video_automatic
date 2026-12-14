"""Tạo ảnh: ảnh nhân vật tham chiếu và ảnh khung hình cho từng cảnh (có gửi kèm ảnh tham chiếu)."""
from __future__ import annotations

import base64
import os
import re
import textwrap
import threading
import time
from pathlib import Path
from typing import Callable

import requests

from dataclasses import dataclass

from . import config, falapi, gflow, media, muapi, worker_client
from .base import TIMEOUT, Provider, ProviderError, Setting, auth_check, http_error
from .llm import IMAGE_EXT, LLM_PROVIDERS, task_file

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


# ---------------------------------------------------------------- MuAPI (cổng API của Open Generative AI)
MUAPI_IMAGE = ("Text to Image", "Image to Image")


class MuapiImage(ImageProvider):
    """MuAPI: Nano Banana 2 (edit nhận tới 14 ảnh tham chiếu), Flux, Seedream, GPT Image... trả tiền theo ảnh."""

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        return muapi.list_models(self.key, list(MUAPI_IMAGE))

    def generate(self, model, prompt, aspect, refs, out, log):
        props = muapi.schema(model)
        body: dict = {"prompt": prompt}
        ar = props.get("aspect_ratio") or {}
        if ar and (not ar.get("enum") or aspect in ar["enum"]):
            body["aspect_ratio"] = aspect
        if "png" in ((props.get("output_format") or {}).get("enum") or []):
            body["output_format"] = "png"
        for k in ("num_images", "batch_size", "n"):
            if k in props:
                body[k] = 1
        if refs:
            if "images_list" in props or "image_urls" in props:
                k = "images_list" if "images_list" in props else "image_urls"
                cap = (props[k].get("maxItems") or 14)
                log(f"Tải {min(len(refs), cap)} ảnh tham chiếu lên MuAPI...")
                body[k] = [muapi.upload(self.key, Path(r)) for r in refs[:cap]]
            elif "image_url" in props:
                body["image_url"] = muapi.upload(self.key, Path(refs[0]))
            else:
                log("⚠️ Model này không nhận ảnh tham chiếu; nên chọn model có '-edit' / 'i2i' trong tên "
                    "(vd nano-banana-2-edit).")
        res = muapi.run(self.key, model, body, log)
        url = muapi.output_url(res)
        if not url:
            raise ProviderError(f"Không tìm thấy ảnh trong kết quả MuAPI: {str(res)[:300]}")
        return media.to_png(requests.get(url, timeout=120).content, out)


# ---------------------------------------------------------------- Google Flow qua gflow-cli (Nano Banana, theo gói)
class GflowImage(ImageProvider):
    """Vẽ ảnh Nano Banana trên Google Flow qua gflow-cli: tính vào hạn mức ảnh hằng ngày của tài khoản Google, nhận
    nhiều ảnh tham chiếu (Nano Banana 2: 10 ảnh). Dùng chung đường dẫn gflow, hồ sơ đăng nhập, dự án với mục video."""
    REF_CAP = {"nano2": 10, "nano3": 14, "nano-pro": 10, "nano2-lite": 3, "imagen4": 3}

    def setting_key(self, key):
        return f"{self.pid}.{key}" if key == "model" else f"gflow.{key}"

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
        return True, "Connect success", gflow.image_models(self._exe())

    def generate(self, model, prompt, aspect, refs, out, log):
        model = model or "nano2"
        refs = [Path(r) for r in refs or []]
        cap = self.REF_CAP.get(model, 3)
        if len(refs) > cap:
            log(f"⚠️ {model} nhận tối đa {cap} ảnh tham chiếu: bỏ bớt {len(refs) - cap} ảnh cuối.")
            refs = refs[:cap]
        tmp = out.with_name(out.stem + ".gflow.png")
        opts = ["--model", model, "--aspect", aspect if aspect in ("9:16", "16:9", "1:1") else "16:9", "-n", "1",
                "--out-file", str(tmp), *gflow.profile_args(self.setting("profile")), *gflow.project_args()]
        for r in refs:
            opts += ["--ref", str(r)]
        log(f"Đang vẽ ảnh bằng Google Flow ({model}{f', {len(refs)} ảnh tham chiếu' if refs else ''})...")
        code, res, err = gflow.run(["image", "i2i" if refs else "t2i", *opts, "--", prompt], log, timeout=900,
                                   exe_path=self._exe())
        try:
            if code != 0 or not res or res.get("status") != "ok":
                raise ProviderError("Google Flow (gflow): " + gflow.error_text(res, err))
            gflow.remember_project(res)
            f = gflow.result_file(res, tmp)
            if not f:
                raise ProviderError(f"gflow báo xong nhưng không thấy file ảnh: {str(res)[:300]}")
            return media.to_png(f.read_bytes(), out)
        finally:
            tmp.unlink(missing_ok=True)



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


# ---------------------------------------------------------------- CLI theo gói (Antigravity, Codex)
CLI_IMAGE_TASK = """TASK: create exactly ONE image with your built-in IMAGE GENERATION tool and save it as {out} in the
current working directory (<TASK_DIR>).
- Do NOT write code and do NOT draw the image programmatically (no Python/PIL/SVG/HTML/canvas/ffmpeg).
- Do NOT search the web, do NOT ask questions, do NOT create any other file.
- Aspect ratio: {orient}.
{refs}{save}- Use the IMAGE PROMPT below as the generation prompt, unchanged.

IMAGE PROMPT:
\"\"\"{prompt}\"\"\"

When the file is saved reply with exactly: SAVED {out}
If you have no image generation tool reply with exactly: NO_IMAGE_TOOL"""


@dataclass
class CLIImage(ImageProvider):
    """Vẽ ảnh bằng công cụ tạo ảnh có sẵn trong CLI theo gói đăng ký: Antigravity (Nano Banana), Codex (ChatGPT
    Plus). Không tốn tiền theo ảnh, chỉ tính vào hạn mức của tài khoản. Nhận nhiều ảnh tham chiếu (nhân vật, khung
    hình đầu, ảnh mẫu phong cách) như Nano Banana trên API. Mỗi ảnh mất khoảng 1–2 phút."""
    cli: str = ""  # pid của CLI trong LLM_PROVIDERS (agy_cli / codex_cli)

    def _p(self):
        return next(p for p in LLM_PROVIDERS if p.pid == self.cli)

    def test(self):
        p = self._p()
        try:
            p.exe()
        except ProviderError as e:
            return False, str(e), []
        try:
            models = p.list_models()
        except Exception:
            models = []
        tmp = config.PROJECTS_DIR / ".llm_workdir" / f"probe_{self.pid}.png"
        t0 = time.time()
        try:  # chỉ báo kết nối được khi CLI vẽ ra ảnh thật
            self.generate(self.setting("model"), "A simple flat icon of a red apple on a plain white background.",
                          "16:9", [], tmp, lambda m: None)
        except ProviderError as e:
            return False, str(e)[:400], []
        finally:
            tmp.unlink(missing_ok=True)
        return True, f"Connect success (vẽ thử 1 ảnh mất {time.time() - t0:.0f} giây)", models

    def generate(self, model, prompt, aspect, refs, out, log):
        p = self._p()
        orient = {"9:16": "vertical 9:16 (portrait)", "16:9": "horizontal 16:9 (landscape)",
                  "1:1": "square 1:1"}.get(aspect, aspect)
        refs = [Path(r) for r in refs or []]
        ref_txt = ""
        if refs:  # đường dẫn tuyệt đối: công cụ tạo ảnh của Codex chỉ nhận đường dẫn tuyệt đối
            names = [f"<TASK_DIR>{os.sep}{task_file(n, r)}" for n, r in enumerate(refs, 1)]
            ref_txt = ("- Give these reference image files to the image generation tool as input images, in this order "
                       "(the prompt calls them the first, second... reference image): " + ", ".join(names) + ".\n")
        save = ""
        if p.kind == "codex":  # image_gen của Codex lưu vào $CODEX_HOME/generated_images/… → phải chép về thư mục này
            save = ("- Your image tool saves its output under $CODEX_HOME/generated_images/. After generating, COPY "
                    "that file to <TASK_DIR>" + os.sep + "result.png (a plain file copy, not a re-drawing).\n")
        task = CLI_IMAGE_TASK.format(out="result.png", orient=orient, refs=ref_txt, save=save, prompt=prompt.strip())
        log(f"Đang vẽ ảnh bằng {p.label}…")
        t0 = time.time()
        answer, folder = p.run_task(task, refs, timeout=900, write=True, model=model or None)
        try:
            inputs = {Path(task_file(n, r)).stem for n, r in enumerate(refs, 1)}
            made = sorted((x for x in folder.rglob("*") if x.suffix.lower() in IMAGE_EXT and x.stem not in inputs),
                          key=lambda x: (x.name != "result.png", -x.stat().st_mtime))
            if not made and p.kind == "codex":  # Codex không chép được (sandbox): lấy ảnh mới nhất nó vừa tạo
                made = _codex_generated_since(t0)
            if not made:
                if "NO_IMAGE_TOOL" in answer:
                    raise ProviderError(f"{p.label} không có công cụ tạo ảnh.")
                raise ProviderError(f"{p.label} không tạo ra ảnh: {answer.strip()[-300:]}")
            return media.to_png(made[0].read_bytes(), out)
        finally:
            import shutil
            shutil.rmtree(folder, ignore_errors=True)


_CODEX_CLAIMED: set[str] = set()
_CODEX_LOCK = threading.Lock()


def _codex_generated_since(t0: float) -> list[Path]:
    """Ảnh Codex tạo sau t0 trong $CODEX_HOME/generated_images (mặc định ~/.codex). Mỗi ảnh chỉ trao cho một việc
    (vẽ song song nhiều shot không bị lấy nhầm cùng một ảnh); lấy ảnh cũ nhất chưa ai nhận."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "generated_images"
    if not home.is_dir():
        return []
    found = sorted((x for x in home.rglob("*") if x.suffix.lower() in IMAGE_EXT and x.stat().st_mtime >= t0 - 2),
                   key=lambda x: x.stat().st_mtime)
    with _CODEX_LOCK:
        for x in found:
            if str(x) not in _CODEX_CLAIMED:
                _CODEX_CLAIMED.add(str(x))
                return [x]
    return []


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
    GflowImage("gflow_img", "Google Flow qua gflow-cli (Nano Banana, theo gói Google AI)",
               "Vẽ Nano Banana trên Google Flow bằng tài khoản Google đã đăng nhập gflow (dùng chung với mục video "
               "Google Flow): tính vào hạn mức ảnh hằng ngày, không cần API key, nhận tới 10 ảnh tham chiếu. "
               "⚠️ Không phải API chính thức của Google.", settings=[MODEL]),
    MuapiImage("muapi_img", "MuAPI – Open Generative AI (Nano Banana 2, Flux, Seedream, GPT Image...)",
               "Dùng chung key MuAPI. Muốn giữ nhân vật, chọn model '-edit' (vd nano-banana-2-edit: tới 14 ảnh tham "
               "chiếu). Trả tiền theo ảnh.", key_env="MUAPI_API_KEY", key_link="https://muapi.ai/access-keys",
               settings=[MODEL]),
    CLIImage("agy_img", "Antigravity CLI (Nano Banana, theo gói – không tốn tiền theo ảnh)",
             "Dùng tài khoản Antigravity đã đăng nhập ở mục Viết kịch bản. Nano Banana nhận nhiều ảnh tham chiếu nên "
             "giữ nhân vật giống video mẫu. Mỗi ảnh ~1–2 phút, tính vào hạn mức của tài khoản. Bấm Kết nối để vẽ thử "
             "1 ảnh. Model: nên chọn bản '-low' cho nhanh (chỉ là model điều khiển, ảnh vẫn do Nano Banana vẽ).",
             settings=[MODEL], cli="agy_cli"),
    CLIImage("codex_img", "Codex CLI (ChatGPT Plus – GPT Image, theo gói)",
             "Dùng tài khoản ChatGPT đã đăng nhập Codex CLI. Bấm Kết nối để vẽ thử 1 ảnh: chỉ báo kết nối được khi "
             "Codex vẽ ra ảnh thật (một số mạng công ty chặn tài khoản ChatGPT cá nhân).",
             settings=[MODEL], cli="codex_cli"),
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


def _style_ref_them(n: int) -> str:
    """Như _style_ref_note, nhưng gọi các ảnh mẫu phong cách là "them" (câu trước đã nói chúng là ảnh nào)."""
    return _style_ref_note(n).replace(f" the {n} attached style reference image(s)", " them")


def character_sheet_prompt(style_anchor: str, character: str, n_style_refs: int = 0) -> str:
    return (f"{style_anchor} Character design reference sheet of {character}: the same character shown full body "
            "three times side by side — front view, side view, back view — neutral standing pose, plain white "
            "background, consistent proportions and art style." + _style_ref_note(n_style_refs) + " No text, no labels.")


def clean_character_prompt(style_anchor: str, name: str, look: str) -> str:
    """Vẽ lại ảnh nhân vật cắt từ video thành ảnh sạch: một mình, toàn thân, nền trơn – ảnh mẫu tốt hơn cho mọi shot."""
    return (f"{style_anchor} Character reference image of {name}: {look.strip().rstrip('.')}. Draw EXACTLY the same "
            "character as in the reference image: same species, head shape, face, eyes, body proportions and fatness, "
            "fur/skin colors and patterns, clothing, accessories, art style and rendering. Full body, standing, front "
            "three-quarter view, the character alone and centered, on a plain light grey seamless studio background, "
            "soft even lighting. Remove every other character, object, background element, text, logo and watermark.")


def character_portrait_prompt(style_anchor: str, character: str, n_style_refs: int = 0) -> str:
    """Ảnh nhân vật cho SDXL + IP-Adapter (Colab / card NVIDIA): MỘT nhân vật duy nhất. Bảng nhiều góc làm
    IP-Adapter chép luôn bố cục nhiều nhân vật sang mọi cảnh. Nhân vật đặt ĐẦU prompt (SDXL chỉ đọc rõ phần đầu);
    ảnh mẫu phong cách đi qua IP-Adapter nên không cần câu dặn dò về nó."""
    return (f"Full body character portrait of {character.strip().rstrip('.')}, a single character only, standing "
            "upright like a person, front three-quarter view, centered, friendly neutral pose, plain light grey studio "
            f"background, soft even lighting. {style_anchor}")


_ORD = ["FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH"]


def cast_text(cast: list[tuple[str, str]]) -> str:
    """Mô tả chữ các nhân vật có trong shot: 'Fat Cat: ...; Horse Boss: ...'."""
    return "; ".join(f"{n}: {look.strip().rstrip('.')}" for n, look in cast)


def cast_note(cast: list[tuple[str, str]], offset: int = 0) -> str:
    """Câu dặn cho ảnh tham chiếu nhân vật: ảnh thứ mấy là ai, vẽ đúng y như ảnh (ảnh cắt từ video gốc)."""
    if not cast:
        return ""
    who = "; ".join(f"the {_ORD[offset + k] if offset + k < len(_ORD) else str(offset + k + 1) + 'th'} reference image "
                    f"shows {n}" for k, (n, _) in enumerate(cast))
    return (f" Character references: {who}. Draw each of these characters EXACTLY as in its reference image: same "
            "species, head shape, face, eyes, body proportions and fatness, fur/skin colors and patterns, clothing and "
            "accessories. Use the character references only for the characters' look, not for pose, background or "
            "layout.")


def keyframe_prompt(style_anchor: str, character: str, visual: str, has_ref: bool, n_style_refs: int = 0,
                    cast: list[tuple[str, str]] | None = None) -> str:
    """cast = [(tên, mô tả)] theo đúng thứ tự ảnh nhân vật gửi kèm (ảnh cắt từ video gốc); có cast thì thay cho
    ảnh nhân vật chính của dự án."""
    if cast:
        keep = cast_note(cast)
        if n_style_refs:
            keep += " The remaining reference images are style references only." + _style_ref_them(n_style_refs)
        return (f"{style_anchor} Characters in this shot: {cast_text(cast)}. Scene: {visual}{keep} A single cinematic "
                "frame, full scene composition. No text, no letters, no captions, no speech bubbles.")
    first = "the FIRST reference image" if n_style_refs else "the reference image"
    keep = (f" Keep the main character EXACTLY as in {first}: same head shape, face, proportions, "
            "clothing, colors and art style. Use it only for the character's look, not for layout.") if has_ref else ""
    if n_style_refs:
        keep += ((" The other reference images" if has_ref else " The reference images")
                 + " are style references only:" + _style_ref_them(n_style_refs))
    who = f" Main character: {character}." if character.strip() else ""  # giữ y chuỗi cũ: ảnh đã vẽ không bị coi là cũ
    return (f"{style_anchor}{who} Scene: {visual}{keep} A single cinematic frame, "
            "full scene composition. No text, no letters, no captions, no speech bubbles.")


def end_visual(end: str, visual: str) -> str:
    """Mô tả khung hình KẾT THÚC của một shot (Frames to video): trạng thái cuối đặt lên đầu, cảnh để sau."""
    end = (end or "").strip().rstrip(".")
    if not end:
        return f"The final moment of this shot, the action just completed: {visual}"
    return f"{end}. Same shot, final moment of: {visual}"


def endframe_prompt(style_anchor: str, character: str, end: str, visual: str, has_char_ref: bool,
                    n_style_refs: int = 0, cast: list[tuple[str, str]] | None = None) -> str:
    """Ảnh khung hình cuối cho nguồn ảnh nhận ảnh tham chiếu (Antigravity, Gemini, fal /edit, GPT Image): ảnh tham
    chiếu ĐẦU TIÊN là ảnh khung hình đầu của chính shot đó → giữ nguyên bối cảnh, góc máy, ánh sáng; chỉ đổi tư
    thế. Sau đó là ảnh nhân vật (cast, theo thứ tự) hoặc ảnh nhân vật chính, rồi ảnh mẫu phong cách."""
    keep = (" The FIRST reference image is the opening frame of this same shot: keep exactly the same setting, "
            "background, camera framing, lighting, characters and art style; change only poses, positions and "
            "expressions as described.")
    if cast:
        keep += cast_note(cast, offset=1)
    elif has_char_ref:
        keep += " The SECOND reference image shows the main character's exact look."
    if n_style_refs:
        keep += " The remaining reference images are style references only." + _style_ref_them(n_style_refs)
    who = (f" Characters in this shot: {cast_text(cast)}." if cast else
           f" Main character: {character}." if character.strip() else "")
    return (f"{style_anchor}{who} Final frame of the shot: {end_visual(end, visual)}{keep} "
            "A single cinematic frame, full scene composition. No text, no letters, no captions, no speech bubbles.")
