"""Prompt cho LLM: viết kịch bản + storyboard, và dịch lời thoại."""
from __future__ import annotations

import json
import math

from .base import ProviderError
from .llm import LLMProvider, complete_json
from .tts import LANG_ENGLISH_NAME, NO_SPACE_LANGS


def _length_rule(lang: str, seconds: float) -> str:
    if lang in NO_SPACE_LANGS:
        return f"at most {int(seconds * 4)} characters"
    if lang == "vi":
        return f"at most {int(seconds * 3.2)} words (syllables)"
    return f"at most {int(seconds * 2.4)} words"


def generate_script(llm: LLMProvider, topic: str, style: dict, aspect: str, total_seconds: int,
                    clip_seconds: float, lang: str, extra: str = "", reference: str = "") -> dict:
    n = max(1, math.ceil(total_seconds / clip_seconds))
    prompt = f"""You are the director and screenwriter of a short narrated AI-generated video.

SOURCE / TOPIC:
\"\"\"{topic.strip() or '(no topic given: make the video about the main subject of the reference material)'}\"\"\"

{reference.strip()}

REQUIREMENTS
- Visual style: {style['name']} — {style['anchor']}
- Aspect ratio: {aspect} ({'vertical, frame subjects for portrait' if aspect == '9:16' else 'horizontal'}).
- Total length about {total_seconds} seconds = exactly {n} scenes, each scene is ONE {clip_seconds:g}-second AI video clip
  (real animated motion, like a shot from an animated film); the clips are joined into one video.
- Narration language: {LANG_ENGLISH_NAME.get(lang, lang)}. Each scene's narration must be {_length_rule(lang, clip_seconds)}
  so it can be read aloud naturally within {clip_seconds:g} seconds.
- Strong hook in scene 1, clear story progression, satisfying ending.
{('- Extra instructions from the user: ' + extra.strip()) if extra.strip() else ''}

For every scene write "visual_prompt" IN ENGLISH for an image-to-video / text-to-video model:
- Self-contained (the model sees each prompt alone): describe the setting, the characters, what MOVES during the
  {clip_seconds:g} seconds (body action, facial expression change, objects, other characters), camera framing and
  camera movement, lighting. Write it as continuous action with verbs, not a still description.
- Do NOT restate the art style (it is added automatically). Refer to the protagonist as "the main character";
  describe any other character fully each time it appears.
- One clear action beat per scene that fits in {clip_seconds:g} seconds. No on-screen text, no spoken words in the prompt.

Also write "sound" IN ENGLISH for video models that generate audio: sound effects, ambience and non-verbal
character sounds of the scene (e.g. "office ambience, keyboard clatter, a loud surprised meow"), max 20 words,
no music lyrics, no narration.

Also write "character": one English sentence describing the main character's fixed appearance
(consistent with the visual style and fitting the topic; keep it short).
{('Base it on this look: ' + style['character']) if style.get('character') else ''}

Output ONLY valid JSON, no markdown, in exactly this shape:
{{"title": "...", "character": "...", "scenes": [{{"narration": "...", "visual_prompt": "...", "sound": "..."}}]}}
"""
    data = complete_json(llm, prompt)
    if not isinstance(data, dict) or not isinstance(data.get("scenes"), list) or not data["scenes"]:
        raise ProviderError(f"Kết quả không có danh sách cảnh: {json.dumps(data, ensure_ascii=False)[:300]}")
    scenes = [{"narration": str(s.get("narration", "")).strip(), "visual_prompt": str(s.get("visual_prompt", "")).strip(),
               "sound": str(s.get("sound", "")).strip()}
              for s in data["scenes"] if isinstance(s, dict)]
    return {"title": str(data.get("title", "")).strip(), "character": str(data.get("character", "")).strip(),
            "scenes": scenes}


def translate(llm: LLMProvider, texts: list[str], src: str, dst: str, clip_seconds: float) -> list[str]:
    prompt = f"""Translate these video narration lines from {LANG_ENGLISH_NAME.get(src, src)} to {LANG_ENGLISH_NAME.get(dst, dst)}.
Keep the meaning, tone and natural spoken style. Each line is read over a {clip_seconds:g}-second clip,
so keep each translation {_length_rule(dst, clip_seconds)} when possible.
Return ONLY a JSON array of {len(texts)} strings, same order, no markdown.

{json.dumps(texts, ensure_ascii=False, indent=1)}
"""
    out = complete_json(llm, prompt)
    if isinstance(out, dict):  # một số mô hình bọc trong object
        out = next((v for v in out.values() if isinstance(v, list)), out)
    if not isinstance(out, list) or len(out) != len(texts):
        raise ProviderError(f"Bản dịch sang {dst} không khớp số dòng ({len(out) if isinstance(out, list) else '?'} / {len(texts)}).")
    return [str(x).strip() for x in out]
