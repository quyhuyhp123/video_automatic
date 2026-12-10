"""Giọng đọc đa ngôn ngữ. Mỗi câu được đọc riêng nên biết chính xác thời gian để làm phụ đề."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import time
import wave
from pathlib import Path

import requests

from .base import TIMEOUT, Provider, ProviderError, Setting, auth_check, http_error
from . import media

LANGUAGES = {
    "vi": "Tiếng Việt", "en": "English", "zh": "中文", "ja": "日本語", "ko": "한국어", "th": "ไทย",
    "id": "Bahasa Indonesia", "fr": "Français", "de": "Deutsch", "es": "Español", "pt": "Português",
    "it": "Italiano", "ru": "Русский", "tr": "Türkçe", "hi": "हिन्दी", "ar": "العربية",
}
LANG_ENGLISH_NAME = {
    "vi": "Vietnamese", "en": "English", "zh": "Simplified Chinese", "ja": "Japanese", "ko": "Korean",
    "th": "Thai", "id": "Indonesian", "fr": "French", "de": "German", "es": "Spanish", "pt": "Portuguese",
    "it": "Italian", "ru": "Russian", "tr": "Turkish", "hi": "Hindi", "ar": "Arabic",
}
NO_SPACE_LANGS = {"zh", "ja", "th"}
GAP = 0.12  # khoảng nghỉ giữa các câu (giây)


# ---------------------------------------------------------------- tách câu
def split_sentences(text: str, lang: str, max_len: int | None = None) -> list[str]:
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    max_len = max_len or (40 if lang in NO_SPACE_LANGS else 110)
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+|(?<=[。！？])", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        if len(p) <= max_len:
            out.append(p)
            continue
        chunk = ""
        for piece in re.split(r"(?<=[,;:，、；：])\s*", p):
            if chunk and len(chunk) + len(piece) > max_len:
                out.append(chunk.strip())
                chunk = ""
            chunk += piece + ("" if lang in NO_SPACE_LANGS else " ")
        if chunk.strip():
            out.append(chunk.strip())
    merged: list[str] = []
    for s in out:  # gộp mẩu quá ngắn vào câu trước
        if merged and len(s) < 6:
            merged[-1] += ("" if lang in NO_SPACE_LANGS else " ") + s
        else:
            merged.append(s)
    return merged


# ---------------------------------------------------------------- nhà cung cấp
# Giọng mặc định khi chọn Nữ / Nam (Edge TTS)
EDGE_DEFAULTS = {
    "vi": ("vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"), "en": ("en-US-AvaNeural", "en-US-AndrewNeural"),
    "zh": ("zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural"), "ja": ("ja-JP-NanamiNeural", "ja-JP-KeitaNeural"),
    "ko": ("ko-KR-SunHiNeural", "ko-KR-InJoonNeural"), "th": ("th-TH-PremwadeeNeural", "th-TH-NiwatNeural"),
    "id": ("id-ID-GadisNeural", "id-ID-ArdiNeural"), "fr": ("fr-FR-DeniseNeural", "fr-FR-HenriNeural"),
    "de": ("de-DE-KatjaNeural", "de-DE-ConradNeural"), "es": ("es-ES-ElviraNeural", "es-ES-AlvaroNeural"),
    "pt": ("pt-BR-FranciscaNeural", "pt-BR-AntonioNeural"), "it": ("it-IT-ElsaNeural", "it-IT-DiegoNeural"),
    "ru": ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural"), "tr": ("tr-TR-EmelNeural", "tr-TR-AhmetNeural"),
    "hi": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"), "ar": ("ar-SA-ZariyahNeural", "ar-SA-HamedNeural"),
}
GENDER_LABEL = {"F": "Nữ", "M": "Nam"}


class TTSProvider(Provider):
    def voices(self, lang: str) -> list[tuple[str, str]]:
        """[(voice_id, nhãn hiển thị)] phù hợp ngôn ngữ."""
        raise NotImplementedError

    def genders(self, lang: str) -> dict[str, str]:
        """{voice_id: "F" | "M"} cho các giọng biết giới tính."""
        return {}

    def default_voice(self, lang: str, gender: str, ids: list[str]) -> str:
        g = self.genders(lang)
        same = [i for i in ids if g.get(i) == gender]
        return same[0] if same else ids[0]

    def synth(self, text: str, voice: str, rate: int, lang: str, out_wav: Path) -> None:
        raise NotImplementedError


class EdgeTTS(TTSProvider):
    _cache: list[dict] | None = None

    def _all(self) -> list[dict]:
        if EdgeTTS._cache is None:
            import edge_tts
            EdgeTTS._cache = asyncio.run(edge_tts.list_voices())
        return EdgeTTS._cache

    def test(self):
        try:
            n = len(self._all())
        except Exception as e:
            return False, f"Không tải được danh sách giọng: {e}", []
        return True, f"Connect success ({n} giọng)", []

    def voices(self, lang):
        vs = [v for v in self._all() if v["Locale"].lower().startswith(lang.lower() + "-")]
        vs.sort(key=lambda v: (v["Locale"] != {"zh": "zh-CN", "en": "en-US", "pt": "pt-BR", "es": "es-ES",
                                               "fr": "fr-FR", "ar": "ar-SA"}.get(lang, v["Locale"]), v["ShortName"]))
        return [(v["ShortName"], f"{v['ShortName'].split('-', 2)[-1].removesuffix('Neural')} · {v['Locale']} · "
                                 f"{'Nữ' if v['Gender'] == 'Female' else 'Nam'}") for v in vs]

    def genders(self, lang):
        return {v["ShortName"]: "F" if v["Gender"] == "Female" else "M" for v in self._all()
                if v["Locale"].lower().startswith(lang.lower() + "-")}

    def default_voice(self, lang, gender, ids):
        pref = EDGE_DEFAULTS.get(lang)
        if pref:
            want = pref[0] if gender == "F" else pref[1]
            if want in ids:
                return want
        return super().default_voice(lang, gender, ids)

    def _synth_once(self, text, voice, rate, out_wav, tries: int = 7):
        import edge_tts
        mp3 = out_wav.with_suffix(".mp3")
        last = None
        for attempt in range(tries):  # dịch vụ Edge thỉnh thoảng trả rỗng theo từng đợt → thử lại, chờ lâu dần
            try:
                asyncio.run(edge_tts.Communicate(text, voice, rate=f"{rate:+d}%").save(str(mp3)))
                if mp3.exists() and mp3.stat().st_size > 0:
                    break
            except Exception as e:
                last = e
            time.sleep(min(2 + 2 * attempt, 10))
        else:
            raise ProviderError(f"Edge TTS không trả âm thanh sau {tries} lần thử ({last}). Câu: {text[:80]}")
        media.to_wav(mp3, out_wav)
        mp3.unlink(missing_ok=True)

    def synth(self, text, voice, rate, lang, out_wav):
        try:
            self._synth_once(text, voice, rate, out_wav)
            return
        except ProviderError as e:
            parts = _halves(text, lang)
            if not parts:
                raise
            first_err = e
        # Edge hay từ chối nguyên câu nhưng đọc được từng nửa: đọc 2 nửa rồi nối lại
        wavs = []
        try:
            for k, part in enumerate(parts):
                w = out_wav.with_name(f"{out_wav.stem}.part{k}.wav")
                self._synth_once(part, voice, rate, w, tries=5)
                wavs.append(w)
        except ProviderError:
            raise first_err
        frames, params = [], None
        for w in wavs:
            with wave.open(str(w), "rb") as r:
                params = r.getparams()
                frames.append(r.readframes(r.getnframes()))
        gap = b"\x00" * int(0.08 * params.framerate) * params.nchannels * params.sampwidth
        with wave.open(str(out_wav), "wb") as o:
            o.setparams(params)
            o.writeframes(gap.join(frames))
        for w in wavs:
            w.unlink(missing_ok=True)


def _halves(text: str, lang: str) -> list[str]:
    """Tách câu làm 2 nửa ở dấu phẩy gần giữa nhất (không có thì ở khoảng trắng gần giữa)."""
    text = text.strip()
    if len(text) < 8:
        return []
    mid = len(text) / 2
    cuts = [m.end() for m in re.finditer(r"[,;:，、；：]\s*", text)]
    if not cuts:
        cuts = [m.start() for m in re.finditer(r"\s", text)] if lang not in NO_SPACE_LANGS else [len(text) // 2]
    if not cuts:
        return []
    cut = min(cuts, key=lambda c: abs(c - mid))
    a, b = text[:cut].strip(), text[cut:].strip()
    return [a, b] if a and b else []


class OpenAITTS(TTSProvider):
    URL = "https://api.openai.com/v1"
    VOICES = ["alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse"]
    GENDER = {"ash": "M", "ballad": "M", "coral": "F", "echo": "M", "fable": "M", "nova": "F", "onyx": "M",
              "sage": "F", "shimmer": "F", "verse": "M"}

    def genders(self, lang):
        return self.GENDER

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models", headers={"Authorization": f"Bearer {self.key}"}, timeout=TIMEOUT)
        ok, msg = auth_check(r)
        ids = sorted(m["id"] for m in r.json().get("data", []) if "tts" in m["id"]) if ok else []
        return ok, msg, ids

    def voices(self, lang):
        return [(v, f"{v} · {GENDER_LABEL.get(self.GENDER.get(v), 'trung tính')} (đa ngôn ngữ)") for v in self.VOICES]

    def synth(self, text, voice, rate, lang, out_wav):
        r = requests.post(f"{self.URL}/audio/speech", headers={"Authorization": f"Bearer {self.key}"}, timeout=120,
                          json={"model": self.setting("model"), "voice": voice, "input": text,
                                "response_format": "wav", "speed": round(1 + rate / 100, 2)})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        raw = out_wav.with_suffix(".raw.wav")
        raw.write_bytes(r.content)
        media.to_wav(raw, out_wav)
        raw.unlink(missing_ok=True)


class ElevenLabsTTS(TTSProvider):
    URL = "https://api.elevenlabs.io/v1"
    _voices: list[tuple[str, str]] | None = None
    _genders: dict[str, str] = {}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/voices", headers={"xi-api-key": self.key}, timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if ok:
            vs = r.json().get("voices", [])
            ElevenLabsTTS._genders = {v["voice_id"]: {"female": "F", "male": "M"}.get(
                str((v.get("labels") or {}).get("gender", "")).lower(), "") for v in vs}
            ElevenLabsTTS._voices = [(v["voice_id"], f"{v['name']} · {GENDER_LABEL.get(ElevenLabsTTS._genders[v['voice_id']], '?')}"
                                      " (đa ngôn ngữ)") for v in vs]
        return ok, msg, []

    def voices(self, lang):
        if ElevenLabsTTS._voices is None:
            self.test()
        return ElevenLabsTTS._voices or []

    def genders(self, lang):
        if ElevenLabsTTS._voices is None:
            self.test()
        return {k: v for k, v in ElevenLabsTTS._genders.items() if v}

    def synth(self, text, voice, rate, lang, out_wav):
        r = requests.post(f"{self.URL}/text-to-speech/{voice}?output_format=mp3_44100_128",
                          headers={"xi-api-key": self.key}, timeout=120,
                          json={"text": text, "model_id": self.setting("model"),
                                "voice_settings": {"speed": max(0.7, min(1.2, 1 + rate / 100))}})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        mp3 = out_wav.with_suffix(".mp3")
        mp3.write_bytes(r.content)
        media.to_wav(mp3, out_wav)
        mp3.unlink(missing_ok=True)


class GeminiTTS(TTSProvider):
    URL = "https://generativelanguage.googleapis.com/v1beta"
    VOICES = ["Kore", "Puck", "Charon", "Zephyr", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
              "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi",
              "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird",
              "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat"]
    FEMALE = {"Kore", "Zephyr", "Leda", "Aoede", "Callirrhoe", "Autonoe", "Despina", "Erinome", "Laomedeia",
              "Achernar", "Gacrux", "Pulcherrima", "Vindemiatrix", "Sulafat"}

    def genders(self, lang):
        return {v: "F" if v in self.FEMALE else "M" for v in self.VOICES}

    def test(self):
        if not self.key:
            return False, "Chưa nhập API key.", []
        r = requests.get(f"{self.URL}/models?pageSize=1000", headers={"x-goog-api-key": self.key}, timeout=TIMEOUT)
        ok, msg = auth_check(r)
        if not ok:
            return ok, msg, []
        ids = [m["name"].removeprefix("models/") for m in r.json().get("models", []) if "tts" in m["name"]]
        if not ids:
            return False, "Key hợp lệ nhưng không thấy model TTS nào.", []
        return True, msg, ids

    def voices(self, lang):
        return [(v, f"{v} · {'Nữ' if v in self.FEMALE else 'Nam'} (đa ngôn ngữ)") for v in self.VOICES]

    def synth(self, text, voice, rate, lang, out_wav):
        r = requests.post(f"{self.URL}/models/{self.setting('model')}:generateContent",
                          headers={"x-goog-api-key": self.key}, timeout=180, json={
                              "contents": [{"parts": [{"text": text}]}],
                              "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                                  "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}})
        if r.status_code >= 400:
            raise ProviderError(http_error(r))
        try:
            data = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
        except (KeyError, IndexError):
            raise ProviderError(f"Gemini TTS không trả âm thanh: {r.text[:300]}")
        pcm = out_wav.with_suffix(".pcm")
        pcm.write_bytes(base64.b64decode(data))
        media.ffmpeg(["-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(pcm), "-ar", "44100", "-ac", "2", str(out_wav)])
        pcm.unlink(missing_ok=True)


class PiperTTS(TTSProvider):
    """Giọng đọc offline (chạy bằng CPU). Giọng được tải từ HuggingFace một lần rồi dùng mãi."""
    BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
    _voices: dict | None = None
    _loaded: dict = {}

    @property
    def folder(self) -> Path:
        from .config import ROOT
        d = ROOT / "models" / "piper"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _catalog(self) -> dict:
        if PiperTTS._voices is None:
            cache = self.folder / "voices.json"
            if not cache.exists():
                r = requests.get(self.BASE + "voices.json", timeout=60)
                r.raise_for_status()
                cache.write_bytes(r.content)
            import json
            PiperTTS._voices = json.loads(cache.read_text(encoding="utf-8"))
        return PiperTTS._voices

    def test(self):
        try:
            n = len(self._catalog())
        except Exception as e:
            return False, f"Không tải được danh sách giọng Piper: {e}", []
        try:
            import piper_tts  # noqa: F401
        except ImportError:
            return False, "Chưa cài thư viện: .venv\\Scripts\\pip install piper-tts", []
        return True, f"Connect success ({n} giọng, chạy offline sau khi tải)", []

    # Giới tính theo tên giọng (danh mục Piper không ghi). Giọng không có ở đây chỉ hiện khi chọn "Tất cả".
    FEMALE = {"amy", "lessac", "kristin", "kathleen", "ljspeech", "hfc_female", "alba", "jenny_dioco", "cori",
              "southern_english_female", "siwis", "eva_k", "kerstin", "ramona", "huayan", "xiao_ya", "paola",
              "irina", "25hours_single", "vais1000", "natia", "berta", "anna", "lili", "gosia", "ona", "daniela"}
    MALE = {"ryan", "joe", "john", "norman", "bryce", "kusal", "hfc_male", "alan", "northern_english_male",
            "thorsten", "karlsson", "pavoque", "gilles", "tom", "riccardo", "dmitri", "denis", "ruslan", "dfki",
            "carlfm", "davefx", "faber", "edresson", "cadu", "jeff", "danny", "fahrettin"}

    def genders(self, lang):
        out = {}
        for key, v in self._catalog().items():
            if v["language"]["family"] == lang:
                name = v.get("name", "")
                out[key] = "F" if name in self.FEMALE else "M" if name in self.MALE else ""
        return {k: g for k, g in out.items() if g}

    def voices(self, lang):
        out = []
        g = self.genders(lang)
        for key, v in sorted(self._catalog().items()):
            if v["language"]["family"] == lang:
                done = (self.folder / f"{key}.onnx").exists()
                out.append((key, f"{key} · {GENDER_LABEL.get(g.get(key), '?')} ({v.get('quality', '')})"
                                 f"{' ✓ đã tải' if done else ''}"))
        return out

    def _load(self, key: str):
        if key in PiperTTS._loaded:
            return PiperTTS._loaded[key]
        info = self._catalog()[key]
        for f in info["files"]:
            if f.endswith((".onnx", ".onnx.json")):
                dst = self.folder / Path(f).name
                if not dst.exists():
                    r = requests.get(self.BASE + f, timeout=600)
                    r.raise_for_status()
                    tmp = dst.with_suffix(dst.suffix + ".part")
                    tmp.write_bytes(r.content)
                    tmp.replace(dst)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from piper_tts import PiperVoice
        voice = PiperVoice.load(self.folder / f"{key}.onnx")
        PiperTTS._loaded[key] = voice
        return voice

    def synth(self, text, voice, rate, lang, out_wav):
        from piper_tts import SynthesisConfig
        v = self._load(voice)
        raw = out_wav.with_suffix(".raw.wav")
        with wave.open(str(raw), "wb") as wf:
            v.synthesize_wav(text, wf, syn_config=SynthesisConfig(length_scale=1 / max(0.5, 1 + rate / 100)))
        media.to_wav(raw, out_wav)
        raw.unlink(missing_ok=True)


MODEL = Setting("model", "Model")

TTS_PROVIDERS: list[TTSProvider] = [
    EdgeTTS("edge", "Edge TTS (miễn phí)", "Hơn 400 giọng, hơn 100 ngôn ngữ, có tiếng Việt. Không cần key."),
    OpenAITTS("openai_tts", "OpenAI TTS", "Giọng tự nhiên, tự đọc được nhiều ngôn ngữ.", key_env="OPENAI_API_KEY",
              key_link="https://platform.openai.com/api-keys", settings=[Setting("model", "Model", "gpt-4o-mini-tts")]),
    ElevenLabsTTS("elevenlabs", "ElevenLabs", "Giọng tự nhiên nhất, hỗ trợ nhân bản giọng.",
                  key_env="ELEVENLABS_API_KEY", key_link="https://elevenlabs.io/app/settings/api-keys",
                  settings=[Setting("model", "Model", "eleven_multilingual_v2")]),
    GeminiTTS("gemini_tts", "Gemini TTS", "Dùng chung key Gemini API.", key_env="GEMINI_API_KEY",
              key_link="https://aistudio.google.com/apikey", settings=[MODEL]),
    PiperTTS("piper", "Piper (offline, miễn phí)",
             "Chạy bằng CPU trên máy, không cần mạng sau khi tải giọng (~60 MB/giọng). Có tiếng Việt, Anh, Trung..."),
]


# ---------------------------------------------------------------- đọc một cảnh
def _wav_frames(path: Path) -> tuple[bytes, wave._wave_params]:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes()), w.getparams()


def synth_scene(provider: TTSProvider, voice: str, rate: int, lang: str, text: str,
                cache_dir: Path, out_wav: Path) -> dict:
    """Đọc từng câu (có cache), nối lại thành một file. Trả về thời lượng và mốc phụ đề."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    sentences = split_sentences(text, lang)
    chunks, cues, t = [], [], 0.0
    params = None
    for s in sentences:
        h = hashlib.sha1(f"{provider.pid}|{voice}|{rate}|{s}".encode("utf-8")).hexdigest()[:16]
        wav = cache_dir / f"{h}.wav"
        if not wav.exists():
            provider.synth(s, voice, rate, lang, wav)
        frames, params = _wav_frames(wav)
        d = len(frames) / (params.framerate * params.nchannels * params.sampwidth)
        cues.append({"start": round(t, 3), "end": round(t + d, 3), "text": s})
        chunks.append(frames)
        t += d + GAP
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as w:
        if params is None:
            w.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        else:
            w.setparams(params)
            gap = b"\x00" * int(GAP * params.framerate) * params.nchannels * params.sampwidth
            w.writeframes(gap.join(chunks))
    return {"wav": str(out_wav), "duration": round(max(t - GAP, 0), 3), "cues": cues}
