"""Prompt cho LLM: viết kịch bản + storyboard, và dịch lời thoại."""
from __future__ import annotations

import json
import math
import re

from . import director
from .base import ProviderError
from .llm import LLMProvider, complete_json
from .tts import LANG_ENGLISH_NAME, NO_SPACE_LANGS


def _length_rule(lang: str, seconds: float) -> str:
    if lang in NO_SPACE_LANGS:
        return f"at most {int(seconds * 4)} characters"
    if lang == "vi":
        return f"at most {int(seconds * 3.2)} words (syllables)"
    return f"at most {int(seconds * 2.4)} words"


def shots_per_scene(clip_seconds: float, shot_seconds: float) -> int:
    """Số shot mỗi cảnh (như Flow: mỗi shot ≤ shot_seconds giây, ghép bằng cú cắt)."""
    if not shot_seconds or shot_seconds >= clip_seconds:
        return 1
    return max(1, min(MAX_SHOTS, math.ceil(clip_seconds / shot_seconds - 0.01)))


MAX_SHOTS = 4


def generate_script(llm: LLMProvider, topic: str, style: dict, aspect: str, total_seconds: int,
                    clip_seconds: float, lang: str, extra: str = "", reference: str = "",
                    shot_seconds: float = 0, cast_ids: list[str] | None = None,
                    sound_ids: list[str] | None = None, tier: str = "", direct: bool = False,
                    log=lambda m: None) -> dict:
    """cast_ids / sound_ids: id nhân vật và id âm thanh của tài liệu tham khảo (đã liệt kê trong `reference`):
    mỗi shot ghi nhân vật nào xuất hiện ("cast") và tiếng nào phát lúc nào ("sfx").
    tier (strong | open | still): luật chuyển động theo sức của model video (xem director.py).
    direct: đạo diễn AI duyệt lại bản nháp thêm một lượt (cùng mô hình), trả kèm "notes" là những gì đã sửa."""
    n = max(1, math.ceil(total_seconds / clip_seconds))
    k = shots_per_scene(clip_seconds, shot_seconds)
    per = clip_seconds / k
    cast_ids, sound_ids = list(cast_ids or []), list(sound_ids or [])
    who_rule = ('Call every character by its exact CAST name and list the ids of the characters on screen in "cast"; '
                "any character not in the CAST must be described fully each time it appears."
                if cast_ids else 'Refer to the protagonist as "the main character"; describe any other character '
                                 "fully each time it appears.")
    extra_fields = ""
    extra_text = ""
    if cast_ids:
        extra_fields += ', "cast": ["c1"]'
        extra_text += (f'\nFor every shot also write "cast": the ids ({", ".join(cast_ids)}) of the CAST characters '
                       "visible in that shot (empty list if none).")
    if sound_ids:
        extra_fields += ', "sfx": [{"id": "snd01", "at": 0.5}]'
        extra_text += (f'\nFor every shot also write "sfx": sounds from the SOUND LIBRARY ({", ".join(sound_ids)}) to play '
                       f'in that shot, "at" = seconds from the start of the shot (0-{per:g}). Use them where the action '
                       "really matches (impacts, money, explosions, a character's angry/crying/laughing voice...), "
                       "usually 0-2 per shot; empty list if none fits.")
    shots_rule = (f"exactly {k} SHOTS of about {per:g} seconds each, like an editor cutting between camera angles "
                  f"(the shots are joined with hard cuts and together last {clip_seconds:g} seconds)"
                  if k > 1 else f"ONE SHOT of {clip_seconds:g} seconds")
    prompt = f"""You are the director and screenwriter of a short narrated AI-generated video.

SOURCE / TOPIC:
\"\"\"{topic.strip() or '(no topic given: make the video about the main subject of the reference material)'}\"\"\"

{reference.strip()}

REQUIREMENTS
- Visual style: {style['name']} — {style['anchor']}
- Aspect ratio: {aspect} ({'vertical, frame subjects for portrait' if aspect == '9:16' else 'horizontal'}).
- Total length about {total_seconds} seconds = exactly {n} scenes. Each scene = one narration line shown over
  {shots_rule}. Every shot is one AI video clip with real animated motion, like a shot from an animated film.
- Narration language: {LANG_ENGLISH_NAME.get(lang, lang)}. Each scene's narration must be {_length_rule(lang, clip_seconds)}
  so it can be read aloud naturally within {clip_seconds:g} seconds.
- Strong hook in scene 1, clear story progression, satisfying ending.
{(director.MOTION_RULES.get(tier, '') + chr(10)) if tier else ''}{('- Extra instructions from the user: ' + extra.strip()) if extra.strip() else ''}

For every shot write "prompt" IN ENGLISH for an image-to-video / text-to-video model, structured like a Google
Veo / Flow prompt, in this order:
1. Subject and action: who is on screen and what MOVES during the shot (body action, facial expression change,
   objects, other characters), with strong verbs. ONE clear action beat that fits in {per:g} seconds.
2. Setting: where it happens, background details, the important props.
3. Camera: shot size (wide / medium / close-up / extreme close-up), camera angle, and camera movement (static,
   slow push-in, pan, tracking, orbit, crane...).
4. Lens and focus, only when useful (shallow depth of field, rack focus...).
5. Ambiance: lighting, colors, mood.
Rules for shot prompts:
- Self-contained (the model sees each prompt alone): never write "same as before" or "the previous shot".
- Do NOT restate the art style (it is added automatically). {who_rule}
{'- Inside a scene, vary shot size and angle between consecutive shots (e.g. wide establishing shot, then medium, then close-up reaction) while keeping the same place, the same characters and one continuous moment.' if k > 1 else ''}
- No on-screen text, no spoken words in the prompt.

For every shot also write "end" IN ENGLISH: one sentence describing the LAST frame of that shot (final pose,
position and expression of the characters, same setting and camera framing). It is used to draw the shot's ending
keyframe, so describe a still moment, not a movement.{extra_text}

Also write "sound" IN ENGLISH for video models that generate audio: sound effects, ambience and non-verbal
character sounds of the scene (e.g. "office ambience, keyboard clatter, a loud surprised meow"), max 20 words,
no music lyrics, no narration.

Also write "character": one English sentence describing the main character's fixed appearance
(consistent with the visual style and fitting the topic; keep it short).
{('Base it on this look: ' + style['character']) if style.get('character') else ''}

Output ONLY valid JSON, no markdown, in exactly this shape:
{{"title": "...", "character": "...", "scenes": [{{"narration": "...", "shots": [{{"prompt": "...", "end": "..."{extra_fields}}}], "sound": "..."}}]}}
"""
    log("Viết bản nháp kịch bản…")
    data = complete_json(llm, prompt)
    if not isinstance(data, dict) or not isinstance(data.get("scenes"), list) or not data["scenes"]:
        raise ProviderError(f"Kết quả không có danh sách cảnh: {json.dumps(data, ensure_ascii=False)[:300]}")
    notes: list[str] = []
    if direct:
        log("🎬 Đạo diễn AI đang duyệt và viết lại kịch bản…")
        draft = {**data, "scenes": [{**s, "shots": parse_shots(s, cast_ids, sound_ids, per)}
                                    for s in data["scenes"] if isinstance(s, dict)]}
        try:
            final = director.review(llm, draft, style=style["name"], aspect=aspect, per=per, clip=clip_seconds,
                                    lang=LANG_ENGLISH_NAME.get(lang, lang), tier=tier or "strong", extra=extra,
                                    cast_ids=cast_ids, sound_ids=sound_ids)
            notes = [str(x).strip() for x in final.get("notes") or [] if str(x).strip()][:6]
            for new, old in zip(final["scenes"], draft["scenes"]):  # đạo diễn bỏ sót "cast"/"sfx" → giữ của bản nháp
                for nsh, osh in zip(new.get("shots") or [], old.get("shots") or []):
                    if isinstance(nsh, dict):
                        for key in ("cast", "sfx"):
                            if key not in nsh and key in osh:
                                nsh[key] = osh[key]
            data = {**data, **{k: v for k, v in final.items() if k in ("title", "character") and v},
                    "scenes": final["scenes"]}
        except Exception as e:  # đạo diễn lỗi (hết hạn mức, JSON hỏng...) → vẫn dùng bản nháp
            notes = [f"⚠️ Đạo diễn AI chưa duyệt được ({str(e)[:160]}), đang dùng bản nháp."]
    scenes = []
    for s in data["scenes"]:
        if not isinstance(s, dict):
            continue
        shots = parse_shots(s, cast_ids, sound_ids, per)
        scenes.append({"narration": str(s.get("narration", "")).strip(),
                       "visual_prompt": shots[0]["prompt"] if shots else "", "shots": shots,
                       "sound": str(s.get("sound", "")).strip()})
    return {"title": str(data.get("title", "")).strip(), "character": str(data.get("character", "")).strip(),
            "scenes": scenes, "notes": notes}


def _ids(raw, allowed: list[str]) -> list[str]:
    """Id hợp lệ (có trong allowed), bỏ trùng; không phân biệt hoa/thường, bỏ khoảng trắng ("C1 " → "c1")."""
    canon = {a.lower(): a for a in allowed}
    vals = raw if isinstance(raw, list) else str(raw or "").replace(";", ",").split(",")
    return [x for x in dict.fromkeys(canon.get(str(v).strip().lower()) for v in vals) if x]


def parse_sfx(raw, allowed: list[str], shot_len: float) -> list[dict]:
    """[{"id", "at"}] hợp lệ: id có trong thư viện, at trong khoảng 0..độ dài shot. Nhận cả chuỗi "snd03@1.5"
    (ô bảng kịch bản, có thể có khoảng trắng sau dấu phẩy)."""
    canon = {a.lower(): a for a in allowed}
    out = []
    for x in raw if isinstance(raw, list) else []:
        if isinstance(x, dict):
            sid, at = str(x.get("id") or ""), x.get("at", 0)
        else:
            sid, _, at = str(x).partition("@")
        sid = canon.get(sid.strip().lower(), "")
        try:
            num = re.search(r"-?\d+(?:\.\d+)?", str(at if at is not None else 0))  # "1.5", 1.5, "1.5s"
            at = max(0.0, min(float(num.group()) if num else 0.0, max(0.0, shot_len - 0.1)))
        except (TypeError, ValueError):
            at = 0.0
        if sid:
            out.append({"id": sid, "at": round(at, 2)})
    return out[:4]


def parse_shots(scene: dict, cast_ids: list[str] | None = None, sound_ids: list[str] | None = None,
                shot_len: float = 5.0) -> list[dict]:
    """Danh sách shot của một cảnh từ kết quả LLM; LLM trả kiểu cũ (chỉ có visual_prompt) thì coi là 1 shot."""
    raw = scene.get("shots")
    shots = []
    if isinstance(raw, list):
        for x in raw[:MAX_SHOTS]:
            if isinstance(x, dict):
                pr, end = str(x.get("prompt") or x.get("visual_prompt") or "").strip(), str(x.get("end") or "").strip()
            else:
                pr, end = str(x).strip(), ""
            if pr:
                sh = {"prompt": pr, "end": end}
                if cast_ids and isinstance(x, dict) and "cast" in x:
                    raw_cast = (x["cast"] if isinstance(x["cast"], list)
                                else str(x["cast"] or "").replace(";", ",").split(","))
                    ids = _ids(raw_cast, cast_ids)
                    # thiếu "cast" hoặc chỉ ghi tên/id lạ (vd "Fat Cat") → không đặt: app đoán nhân vật theo tên trong
                    # prompt. Đặt [] thì shot mất hết ảnh nhân vật. Danh sách rỗng thật ([]) = shot không có ai.
                    if ids or not any(str(v).strip() for v in raw_cast):
                        sh["cast"] = ids
                if sound_ids and isinstance(x, dict):
                    sh["sfx"] = parse_sfx(x.get("sfx"), sound_ids, shot_len)
                shots.append(sh)
    if not shots and str(scene.get("visual_prompt") or "").strip():
        shots = [{"prompt": str(scene["visual_prompt"]).strip(), "end": str(scene.get("end") or "").strip()}]
    return shots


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
