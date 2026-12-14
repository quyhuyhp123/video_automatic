"""Mô hình ngôn ngữ dùng để viết kịch bản và dịch: CLI theo gói đăng ký hoặc API key."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .base import TIMEOUT, Provider, ProviderError, Setting, auth_check, http_error
from .config import PROJECTS_DIR

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PING = "Reply with exactly the word OK and nothing else."


class LLMProvider(Provider):
    def complete(self, prompt: str) -> str:
        raise NotImplementedError

    def complete_with_images(self, prompt: str, images: list[Path]) -> str:
        """Gửi prompt kèm ảnh. Mặc định: nhà cung cấp không xem được ảnh thì chỉ gửi chữ."""
        if images:
            prompt += "\n\n(Note: the reference images could not be attached; rely on the text material.)"
        return self.complete(prompt)

    @property
    def sees_images(self) -> bool:
        """Có thật sự xem được ảnh không (để AI chấm ảnh khung hình). Mặc định: không."""
        return False

    @property
    def sees_video(self) -> bool:
        """Xem được nguyên file video, nghe được cả tiếng. Mặc định: không."""
        return False

    @property
    def model(self) -> str:
        return self.setting("model")


# ---------------------------------------------------------------- CLI (gói đăng ký)
MAX_ARG_PROMPT = 20000  # Windows giới hạn ~32k ký tự cho một dòng lệnh
CLI_ENV = {"NODE_USE_SYSTEM_CA": "1"}  # để CLI viết bằng Node nhận chứng chỉ mạng công ty
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")


def task_file(n: int, src: Path | str, prefix: str = "file", default_ext: str = "") -> str:
    """Tên gọn của file thứ n (từ 1) khi chép vào thư mục làm việc của CLI: file_01.png, file_02.mp4…"""
    return f"{prefix}_{n:02d}{Path(src).suffix.lower() or default_ext}"


def _stage(folder: Path, files: list, prefix: str = "file", default_ext: str = "") -> list[str]:
    """Chép các file vào thư mục làm việc của CLI với tên gọn (task_file); trả về tên theo thứ tự."""
    names = []
    for n, src in enumerate(files, 1):
        name = task_file(n, src, prefix, default_ext)
        shutil.copyfile(src, folder / name)
        names.append(name)
    return names


# mức suy nghĩ (reasoning effort): agy ghi trong tên model (gemini-4-neon-high), Codex đặt riêng (-c model_reasoning_effort)
LEVELS = ("low", "medium", "high", "xhigh", "max", "ultra")
LEVEL_LABEL = {"low": "Low – nhanh", "medium": "Medium", "high": "High", "xhigh": "XHigh", "max": "Max",
               "ultra": "Ultra – chậm nhất"}
CODEX_LEVELS = ["low", "medium", "high", "xhigh"]  # khi không đọc được danh mục model của Codex


def split_level(model: str) -> tuple[str, str]:
    """'gemini-4-neon-high' → ('gemini-4-neon', 'high'); model không ghi mức → (model, '')."""
    base, _, lvl = model.rpartition("-")
    return (base, lvl) if base and lvl in LEVELS else (model, "")


def codex_catalog() -> dict[str, dict]:
    """Model Codex đang cho dùng (Codex tự tải danh mục về $CODEX_HOME/models_cache.json khi chạy):
    slug → {"name", "levels", "default"}. Bỏ model ẩn (visibility 'hide')."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        data = json.loads((home / "models_cache.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for m in sorted(data.get("models") or [], key=lambda m: m.get("priority", 999)):
        slug = m.get("slug")
        if not slug or m.get("visibility") == "hide":
            continue
        levels = [x.get("effort") for x in m.get("supported_reasoning_levels") or [] if x.get("effort")]
        out[slug] = {"name": m.get("display_name") or slug, "levels": levels or CODEX_LEVELS,
                     "default": m.get("default_reasoning_level") or ""}
    return out


def find_exe(name: str) -> str | None:
    """Tìm lệnh trong PATH hiện tại + PATH mới nhất của Windows (CLI vừa cài chưa cần khởi động lại)."""
    paths = [os.environ.get("PATH", "")]
    try:
        import winreg
        for hive, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            with winreg.OpenKey(hive, sub) as k:
                paths.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
    except OSError:
        pass
    local = os.environ.get("LOCALAPPDATA", "")
    paths += [os.path.join(local, "agy", "bin"), os.path.expanduser("~/.local/bin"),
              os.path.join(os.environ.get("APPDATA", ""), "npm")]
    search = os.pathsep.join(paths)
    if os.name == "nt" and not os.path.splitext(name)[1]:
        # npm tạo cả file script không đuôi (cho bash) lẫn .cmd/.exe: Windows chỉ chạy được loại sau
        for ext in (".exe", ".cmd", ".bat", ".com"):
            found = shutil.which(name + ext, path=search)
            if found:
                return found
    return shutil.which(name, path=search)


@dataclass
class CLIProvider(LLMProvider):
    """Gọi CLI ở chế độ không tương tác (dùng gói đăng ký, không cần API key)."""
    kind: str = "custom"            # claude | codex | agy | gemini | custom
    exe_name: str = ""
    login_args: list[str] = field(default_factory=list)
    install: str = ""

    @property
    def sees_images(self) -> bool:
        return self.kind in ("claude", "codex", "agy", "gemini")

    @property
    def sees_video(self) -> bool:  # đã thử thật: Antigravity CLI xem được nguyên video và nghe được tiếng
        return self.kind == "agy"

    def exe(self) -> str:
        name = self.exe_name
        extra: list[str] = []
        if self.kind == "custom":
            parts = [p.strip('"') for p in shlex.split(self.setting("command").strip(), posix=False)]
            if not parts:
                raise ProviderError("Chưa nhập lệnh CLI.")
            name, extra = parts[0], parts[1:]
            self._custom_args = extra
        found = find_exe(name)
        if not found:
            raise ProviderError(f"Chưa cài '{name}'. Cài bằng: {self.install or 'xem hướng dẫn của CLI'}")
        return found

    def login_command(self) -> list[str]:
        return [self.exe(), *self.login_args]

    # ---------- chọn model theo dòng (Neon / Hydrogen / Carbon, GPT-6.2-Sol...) + mức suy nghĩ
    @property
    def has_levels(self) -> bool:
        return self.kind in ("agy", "codex")

    def families(self, models: list[str]) -> list[str]:
        """Dòng model: agy gộp các mức của một model (gemini-4-neon-low/high → gemini-4-neon)."""
        if self.kind == "agy":
            return list(dict.fromkeys(split_level(m)[0] for m in models))
        return list(models)

    def model_levels(self, models: list[str], family: str) -> list[str]:
        """Các mức suy nghĩ của một dòng model, từ nhanh đến kỹ."""
        if self.kind == "agy":
            found = {lvl for m in models for base, lvl in [split_level(m)] if base == family and lvl}
            return [x for x in LEVELS if x in found]
        if self.kind == "codex":  # chưa chọn model: mức vẫn áp cho model mặc định của Codex
            return (codex_catalog().get(family) or {}).get("levels") or CODEX_LEVELS
        return []

    def family_label(self, family: str) -> str:
        if self.kind == "codex":
            name = (codex_catalog().get(family) or {}).get("name")
            return f"{name}  ({family})" if name and name != family else family
        return family

    def _build(self, prompt: str, workdir: Path, last_msg: Path | None,
               images: list[str] | None = None, write: bool = False, model: str | None = None,
               effort: str | None = None) -> tuple[list[str], str | None]:
        exe, model = self.exe(), (self.model if model is None else model)
        effort = self.setting("effort") if effort is None else effort
        images = images or []
        if images and self.kind == "gemini":  # Gemini CLI nạp file khi prompt có @đường-dẫn
            prompt += "\n\nReference images: " + " ".join("@" + i for i in images)
        elif images and self.kind != "codex":
            prompt += ("\n\nREFERENCE IMAGES: open and look at each of these image files in the current working "
                       "directory with your file-reading tool before answering: " + ", ".join(images))
        if self.kind == "claude":
            return [exe, "-p", *(["--model", model] if model else []),
                    *(["--allowedTools", "Read"] if images else [])], prompt
        if self.kind == "codex":
            if images:  # ảnh gửi kèm bằng -i: ghi tên theo thứ tự để prompt gọi được "ref_01", "image 2"...
                prompt += "\n\nATTACHED IMAGES (in this order): " + ", ".join(Path(i).name for i in images)
            img_args = [a for i in images for a in ("-i", i)]
            sandbox = ["--sandbox", "workspace-write"] if write else []  # việc cần ghi file kết quả (vd ảnh)
            level = ["-c", f"model_reasoning_effort={effort}"] if effort in LEVELS else []
            return [exe, "exec", "--skip-git-repo-check", *sandbox, *(["-m", model] if model else []), *level,
                    *img_args, "-o", str(last_msg), "-"], prompt
        if self.kind in ("agy", "gemini"):  # nhận prompt làm tham số sau -p
            if len(prompt) > MAX_ARG_PROMPT:  # prompt quá dài cho dòng lệnh → ghi ra file cho CLI tự đọc
                (workdir / "prompt.md").write_text(prompt, encoding="utf-8")
                prompt = ("Read the file prompt.md in the current working directory and follow its instructions "
                          "exactly. Reply only with the requested output.")
            flag = "--model" if self.kind == "agy" else "-m"
            extra = ["--disable-slash-commands"] if self.kind == "agy" else []
            return [exe, *([flag, model] if model else []), *extra, "-p", prompt], None
        exe = self.exe()
        return [exe, *getattr(self, "_custom_args", [])], prompt

    def complete_with_images(self, prompt: str, images: list[Path], timeout: int = 1200) -> str:
        workdir = PROJECTS_DIR / ".llm_workdir"
        # mỗi lần gọi một thư mục riêng: nhiều việc chạy song song (vd AI chấm nhiều ảnh) không xoá ảnh của nhau
        imgdir = workdir / f"refimg_{uuid.uuid4().hex[:8]}"
        imgdir.mkdir(parents=True, exist_ok=True)
        names = [f"{imgdir.name}/{x}" for x in _stage(imgdir, images, "ref", ".jpg")]
        try:
            return self.complete(prompt, timeout=timeout, images=names)
        finally:
            shutil.rmtree(imgdir, ignore_errors=True)

    def complete(self, prompt: str, timeout: int = 900, images: list[str] | None = None) -> str:
        workdir = PROJECTS_DIR / ".llm_workdir"
        workdir.mkdir(exist_ok=True)
        return self._run(prompt, workdir, images, timeout)

    def run_task(self, prompt: str, files: list[Path], timeout: int = 1200, write: bool = False,
                 model: str | None = None, effort: str | None = None) -> tuple[str, Path]:
        """Chạy CLI trong một thư mục riêng có sẵn các file (ảnh, video, âm thanh) đặt tên gọn file_01…; CLI đọc
        chúng bằng công cụ của nó và có thể ghi file kết quả vào đó (write=True). Trả (câu trả lời, thư mục):
        người gọi lấy file kết quả rồi tự xoá thư mục."""
        task = PROJECTS_DIR / ".llm_workdir" / f"task_{uuid.uuid4().hex[:8]}"
        task.mkdir(parents=True)
        prompt = prompt.replace("<TASK_DIR>", str(task.resolve()))  # đường dẫn tuyệt đối (Codex image_gen cần)
        names = _stage(task, files)
        images = [x for x in names if Path(x).suffix in IMAGE_EXT]
        others = [x for x in names if x not in images]
        if others:  # video / âm thanh: chỉ CLI tự mở file được (Antigravity, Gemini CLI)
            prompt += ("\n\nMEDIA FILES: open each of these files in the current working directory with your tools "
                       "(watch the video frames AND listen to the audio track) before answering: " + ", ".join(others))
        try:
            return self._run(prompt, task, images, timeout, write=write, model=model, effort=effort), task
        except Exception:
            shutil.rmtree(task, ignore_errors=True)
            raise

    def _run(self, prompt: str, workdir: Path, images: list[str] | None, timeout: int, write: bool = False,
             model: str | None = None, effort: str | None = None) -> str:
        last_msg = Path(tempfile.mkstemp(suffix=".txt", dir=workdir)[1]) if self.kind == "codex" else None
        cmd, stdin = self._build(prompt, workdir, last_msg, images, write=write, model=model, effort=effort)
        try:
            r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout, cwd=workdir, creationflags=_NO_WINDOW,
                               env={**os.environ, **CLI_ENV})
        except subprocess.TimeoutExpired:
            raise ProviderError(f"CLI quá thời gian ({timeout}s).")
        log = (r.stderr or "") + (r.stdout or "")
        if "all_accounts_blocked" in log:
            raise ProviderError("Tài khoản bị chặn (all_accounts_blocked): mạng công ty chỉ cho phép tài khoản ChatGPT "
                                "thuộc workspace được duyệt. Hãy dùng tài khoản ChatGPT của công ty, mạng khác, "
                                "hoặc chọn cách đăng nhập bằng API key.")
        out = r.stdout
        if last_msg is not None:
            try:
                out = last_msg.read_text(encoding="utf-8").strip() or out
            finally:
                last_msg.unlink(missing_ok=True)
        if r.returncode != 0:
            raise ProviderError(f"CLI lỗi (mã {r.returncode}): {log.strip()[-800:]}")
        if not out.strip():
            raise ProviderError("CLI không trả về nội dung. " + r.stderr.strip()[-400:])
        return out

    def list_models(self) -> list[str]:
        if self.kind == "claude":
            return ["sonnet", "opus", "haiku"]
        if self.kind == "agy":
            r = subprocess.run([self.exe(), "models"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=120, creationflags=_NO_WINDOW, env={**os.environ, **CLI_ENV})
            return [ln.split("\t")[0].strip() for ln in r.stdout.splitlines() if "\t" in ln]
        if self.kind == "codex":
            return list(codex_catalog())
        return []

    def test(self):
        try:
            self.exe()
            models = self.list_models()
            out = self.complete(PING, timeout=240)
        except ProviderError as e:
            return False, str(e), []
        except Exception as e:
            return False, f"Lỗi: {e}", []
        if "OK" in out.upper():
            return True, "Connect success", models
        return False, f"CLI chạy được nhưng trả lời lạ: {out.strip()[:200]}", []


# ---------------------------------------------------------------- API
def _b64(path: Path) -> str:
    from .media import data_uri
    return data_uri(path, 1024).split(",", 1)[1]


class _ImagesViaComplete:
    """API nhận ảnh trực tiếp: complete_with_images chỉ chuyển ảnh sang complete()."""

    sees_images = True

    def complete_with_images(self, prompt: str, images: list[Path]) -> str:
        return self.complete(prompt, images=images)


class AnthropicAPI(_ImagesViaComplete, LLMProvider):
    URL = "https://api.anthropic.com/v1"

    def _h(self):
        return {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models?limit=100", headers=self._h(), timeout=TIMEOUT)
        ok, msg = auth_check(r)
        return ok, msg, [m["id"] for m in r.json().get("data", [])] if ok else []

    def complete(self, prompt: str, images: list[Path] | None = None) -> str:
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                 "data": _b64(p)}} for p in images or []]
        content.append({"type": "text", "text": prompt})
        r = requests.post(f"{self.URL}/messages", headers=self._h(), timeout=600, json={
            "model": self.model, "max_tokens": 8192, "messages": [{"role": "user", "content": content}]})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        return "".join(b.get("text", "") for b in r.json().get("content", []))


class OpenAICompatAPI(_ImagesViaComplete, LLMProvider):
    """OpenAI hoặc bất kỳ dịch vụ tương thích OpenAI (OpenRouter, Ollama, DeepSeek...)."""

    def _base(self) -> str:
        return (self.setting("base_url") or "https://api.openai.com/v1").rstrip("/")

    def _h(self):
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def test(self):
        if self.key_env and not self.key and "localhost" not in self._base():
            return False, "Chưa nhập API key.", []
        try:
            r = requests.get(f"{self._base()}/models", headers=self._h(), timeout=TIMEOUT)
        except requests.RequestException as e:
            return False, f"Không kết nối được: {e}", []
        ok, msg = auth_check(r)
        if not ok:
            return ok, msg, []
        ids = sorted(m["id"] for m in r.json().get("data", []))
        if self.pid == "openai_api":
            ids = [i for i in ids if re.match(r"^(gpt|o\d|chatgpt)", i) and not re.search(
                r"audio|realtime|tts|transcribe|image|search|embedding", i)]
        return True, msg, ids

    def complete(self, prompt: str, images: list[Path] | None = None) -> str:
        content = prompt if not images else [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _b64(p)}} for p in images]
        r = requests.post(f"{self._base()}/chat/completions", headers=self._h(), timeout=600, json={
            "model": self.model, "messages": [{"role": "user", "content": content}]})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        return r.json()["choices"][0]["message"]["content"]


class GeminiAPI(_ImagesViaComplete, LLMProvider):
    URL = "https://generativelanguage.googleapis.com/v1beta"

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models?pageSize=1000", headers={"x-goog-api-key": self.key}, timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return ok, msg, []
        ids = [m["name"].removeprefix("models/") for m in r.json().get("models", [])
               if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m["name"]
               and not re.search(r"tts|image|embedding|live|audio", m["name"])]
        return True, msg, ids

    def complete(self, prompt: str, images: list[Path] | None = None) -> str:
        parts = [{"inline_data": {"mime_type": "image/jpeg", "data": _b64(p)}} for p in images or []]
        parts.append({"text": prompt})
        r = requests.post(f"{self.URL}/models/{self.model}:generateContent", headers={"x-goog-api-key": self.key},
                          timeout=600, json={"contents": [{"parts": parts}],
                                             "generationConfig": {"responseMimeType": "application/json"}})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        cands = r.json().get("candidates", [])
        if not cands:
            raise ProviderError(f"Gemini không trả lời: {r.text[:300]}")
        return "".join(p.get("text", "") for p in cands[0]["content"].get("parts", []))


MODEL = Setting("model", "Model")

LLM_PROVIDERS: list[LLMProvider] = [
    CLIProvider("claude_cli", "Claude Code CLI",
                "Dùng gói đăng ký Claude (Pro/Max/Team), không cần API key.",
                settings=[MODEL], kind="claude", exe_name="claude", login_args=["auth", "login"],
                install="npm install -g @anthropic-ai/claude-code"),
    CLIProvider("codex_cli", "Codex CLI (ChatGPT Plus)",
                "Dùng gói ChatGPT Plus/Pro, không cần API key. Chọn dòng model (GPT-6.2-Sol, 6.1, 6, 5.6...) và "
                "mức suy nghĩ: viết kịch bản nên dùng High.",
                settings=[MODEL], kind="codex", exe_name="codex", login_args=["login"],
                install="npm install -g @openai/codex"),
    CLIProvider("agy_cli", "Antigravity CLI (agy)",
                "Dùng tài khoản Google Antigravity: có Gemini (Neon, Hydrogen, Carbon), Claude và GPT theo hạn mức của "
                "tài khoản. Chọn dòng model rồi chọn mức suy nghĩ (Low nhanh … XHigh kỹ nhất).",
                settings=[MODEL], kind="agy", exe_name="agy", login_args=[],
                install="irm https://antigravity.google/cli/install.ps1 | iex   (PowerShell)"),
    CLIProvider("gemini_cli", "Gemini CLI", "Dùng tài khoản Google.", settings=[MODEL], kind="gemini",
                exe_name="gemini", login_args=[], install="npm install -g @google/gemini-cli"),
    CLIProvider("custom_cli", "CLI tuỳ chỉnh",
                "Bất kỳ lệnh nào nhận prompt qua stdin và in câu trả lời ra stdout. Ví dụ: `ollama run qwen3`.",
                settings=[Setting("command", "Lệnh", "")], kind="custom"),
    AnthropicAPI("anthropic_api", "Claude API key", "Tính phí theo token.", key_env="ANTHROPIC_API_KEY",
                 key_link="https://console.anthropic.com/settings/keys", settings=[MODEL]),
    OpenAICompatAPI("openai_api", "OpenAI API key", "Key API riêng, không dùng chung gói ChatGPT Plus.",
                    key_env="OPENAI_API_KEY", key_link="https://platform.openai.com/api-keys", settings=[MODEL]),
    GeminiAPI("gemini_api", "Gemini API key", "Có gói miễn phí. Key này dùng chung cho Veo và Gemini TTS.",
              key_env="GEMINI_API_KEY", key_link="https://aistudio.google.com/apikey", settings=[MODEL]),
    OpenAICompatAPI("openai_compat", "API tương thích OpenAI",
                    "OpenRouter, Ollama, LM Studio... Nhập Base URL, ví dụ https://openrouter.ai/api/v1 "
                    "hoặc http://localhost:11434/v1",
                    key_env="OPENAI_COMPAT_API_KEY",
                    settings=[Setting("base_url", "Base URL", "https://openrouter.ai/api/v1"), MODEL]),
]

# Nhóm hiển thị ở tab Kết nối: chọn nhà cung cấp → chọn cách đăng nhập
LLM_GROUPS: dict[str, list[str]] = {
    "Claude (Anthropic)": ["claude_cli", "anthropic_api"],
    "ChatGPT (OpenAI)": ["codex_cli", "openai_api"],
    "Google (Antigravity / Gemini)": ["agy_cli", "gemini_cli", "gemini_api"],
    "Khác (OpenRouter, Ollama, CLI tuỳ chỉnh)": ["openai_compat", "custom_cli"],
}


# ---------------------------------------------------------------- tiện ích JSON
def extract_json(text: str):
    text = re.sub(r"```(?:json)?", "", text).strip()
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise ProviderError(f"Mô hình không trả về JSON: {text[:300]}")
    start = min(starts)
    end = max(text.rfind("}"), text.rfind("]"))
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ProviderError(f"JSON không hợp lệ ({e}): {text[start:start + 300]}")


def complete_json(provider: LLMProvider, prompt: str, retries: int = 1, images: list[Path] | None = None):
    last = None
    for _ in range(retries + 1):
        try:
            out = provider.complete_with_images(prompt, images) if images else provider.complete(prompt)
            return extract_json(out)
        except ProviderError as e:
            last = e
            prompt += "\n\nIMPORTANT: Your previous answer was not valid JSON. Output ONLY valid JSON."
    raise last
