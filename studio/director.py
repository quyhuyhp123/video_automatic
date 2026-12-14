"""Đạo diễn AI: lên shot hợp với sức của model video và duyệt lại kịch bản trước khi vẽ.

Dùng chính mô hình viết kịch bản đã chọn (Antigravity / Codex / Claude CLI theo gói đăng ký thì không tốn tiền theo
lượt; API key thì tính thêm 1 lượt gọi). Model video mở nhỏ (Wan 5B, LTX, Hunyuan trên Colab / máy nhà) hay méo mặt,
vỡ dáng khi nhân vật đi lại, quay người hoặc máy quay di chuyển nhanh: đạo diễn chia hành động thành các động tác nhỏ,
giữ máy quay ổn định và ưu tiên cận / trung cảnh để clip nét và giữ nhân vật hơn.
"""
from __future__ import annotations

import json

from .base import ProviderError
from .llm import LLMProvider, complete_json

# nguồn video theo sức chuyển động
STRONG = {"gflow", "omni", "veo", "sora", "fal", "replicate"}  # model lớn trên mây: chịu được hành động phức tạp
OPEN = {"colab", "local"}                                       # model mở trên GPU riêng: dễ méo khi cử động nhiều
STILL = {"motion", "demo"}                                      # ảnh tĩnh + zoom/lia máy: không có chuyển động thật
TIERS = {"auto": "🤖 Tự đoán theo nguồn video ở bước 2",
         "strong": "💪 Model mạnh (Google Flow, Omni, Veo, Kling, Sora…)",
         "open": "🧩 Model mở trên GPU (Wan, LTX, Hunyuan…): shot ngắn, ít cử động",
         "still": "🖼️ Ảnh tĩnh + zoom/lia máy"}

MOTION_RULES = {
    "strong": """VIDEO MODEL: a strong cloud model (Veo / Omni / Kling class). It handles full-body action, several
characters interacting and moving cameras well, but still give each shot ONE clear action beat with a clear start and
end state, and keep characters' clothing, colors and props identical across shots.""",
    "open": """VIDEO MODEL: a SMALL open-source model (Wan / LTX / Hunyuan class). It blurs and deforms characters
(faces melt, limbs multiply, bodies morph) whenever motion is large. Design every shot to stay sharp:
- ONE small, slow, physically simple motion per shot: a head turn, a blink, a smile turning into surprise, a hand
  gesture, leaning forward, an object falling or sliding, hair/clothes/steam/leaves moving, lights flickering.
- Camera: static, or a slow push-in / slow pan / gentle tilt. Never fast moves, orbits, whip pans or zoom-outs that
  reveal new characters.
- Prefer medium shots and close-ups; at most 2 characters in frame; characters stay roughly where they are.
- AVOID: walking or running across/toward the camera, turning around, spinning, dancing, fighting, jumping, hugging or
  touching other characters, fine hand work with small objects, crowds, transformations, text or screens with text.
- Express big story events through reactions, cutaways to objects, lighting changes and editing (several short
  shots) instead of one big movement.
- The END frame of a shot must be very close to its start: same place, same framing, only the small change.""",
    "still": """VIDEO: each shot is a STILL image that the editor slowly zooms or pans. There is no character motion,
so design every shot as a strong still composition that shows the moment at its peak (a frozen expressive pose, a
clear prop, a readable background). The "end" frame is the same image, so describe the same moment.""",
}


def motion_tier(provider: str, choice: str = "auto") -> str:
    """Sức chuyển động của nguồn video: strong | open | still. `choice` khác 'auto' thì theo người dùng chọn."""
    if choice in MOTION_RULES:
        return choice
    if provider in OPEN:
        return "open"
    if provider in STILL:
        return "still"
    return "strong"


REVIEW_PROMPT = """You are an award-winning film director and story editor. Below is the DRAFT script of a short
narrated AI-generated video (JSON). Rewrite it into the final shooting script.

VIDEO SETTINGS
- Visual style: {style} (the style text is added to every prompt automatically, do not restate it).
- Aspect ratio: {aspect}. Each scene has exactly the same number of shots as in the draft; each shot lasts about
  {per:g} seconds.
- Narration language: {lang}. Each scene's narration must still be readable aloud in about {clip:g} seconds: never
  make a narration line longer than the draft's; you may tighten or sharpen it.
{extra}
{motion}

WHAT TO IMPROVE
1. Story: a scroll-stopping hook in scene 1, rising tension, a clear payoff or twist at the end; every scene must
   move the story forward and the visuals must SHOW what the narration says (no generic filler shots).
2. Shot prompts (English, 60-120 words each, order: subject+action, setting, camera, lens/focus if useful, lighting
   and mood): concrete and specific — character appearance anchors (body shape, clothing and its colors, accessories),
   the exact props, the place, time of day, light direction and color palette. Each prompt is self-contained (the
   video model sees it alone): repeat the important appearance details every time, never write "same as before".
3. Continuity: inside a scene keep the same place, clothing, props and time of day; the "end" of a shot should lead
   naturally into the next shot. Across scenes keep each character's look identical.
4. Camera language: vary shot size and angle between consecutive shots with a purpose (establishing → medium →
   close-up reaction), motivated camera moves only, and respect the motion rules above.
5. "end": one sentence describing the still LAST frame of the shot (final pose, expression, same framing).
6. Keep "sound" (English ambience / effects, max 20 words, no speech) and keep "cast" / "sfx" fields, using only the
   ids that already appear in the draft or in these lists: CAST ids {cast}; SOUND ids {sounds}.
7. No on-screen text, no spoken words in the prompts.

Also write "notes": 2-5 very short bullet strings IN {lang} telling the user what you changed and why.

DRAFT:
{draft}

Output ONLY valid JSON with exactly the same shape as the draft plus "notes":
{{"title": "...", "character": "...", "notes": ["..."], "scenes": [{{"narration": "...", "shots": [{{"prompt": "...",
"end": "..."{extra_fields}}}], "sound": "..."}}]}}
"""


def review(llm: LLMProvider, draft: dict, *, style: str, aspect: str, per: float, clip: float, lang: str,
           tier: str, extra: str = "", cast_ids: list[str] | None = None,
           sound_ids: list[str] | None = None) -> dict:
    """Lượt 2 của đạo diễn: viết lại bản nháp (cùng số cảnh, cùng số shot mỗi cảnh) theo luật chuyển động của
    model video. Trả JSON thô (chưa chuẩn hoá) có thêm "notes"; bản trả về sai khung thì báo lỗi."""
    cast_ids, sound_ids = list(cast_ids or []), list(sound_ids or [])
    extra_fields = (', "cast": ["c1"]' if cast_ids else "") + (', "sfx": [{"id": "snd01", "at": 0.5}]' if sound_ids else "")
    slim = {"title": draft.get("title", ""), "character": draft.get("character", ""),
            "scenes": [{"narration": s.get("narration", ""), "sound": s.get("sound", ""),
                        "shots": [{k: v for k, v in sh.items() if k in ("prompt", "end", "cast", "sfx")}
                                  for sh in s.get("shots") or []]} for s in draft.get("scenes") or []]}
    prompt = REVIEW_PROMPT.format(style=style, aspect=aspect, per=per, clip=clip, lang=lang,
                                  extra=f"- Extra instructions from the user: {extra.strip()}" if extra.strip() else "",
                                  motion=MOTION_RULES.get(tier, MOTION_RULES["strong"]),
                                  cast=", ".join(cast_ids) or "(none)", sounds=", ".join(sound_ids) or "(none)",
                                  draft=json.dumps(slim, ensure_ascii=False, indent=1), extra_fields=extra_fields)
    data = complete_json(llm, prompt)
    scenes = data.get("scenes") if isinstance(data, dict) else None
    if not isinstance(scenes, list) or len(scenes) != len(slim["scenes"]):
        raise ProviderError("Đạo diễn AI trả kịch bản sai số cảnh.")
    for new, old in zip(scenes, slim["scenes"]):
        if not isinstance(new, dict) or len(new.get("shots") or []) != len(old["shots"]):
            raise ProviderError("Đạo diễn AI trả kịch bản sai số shot.")
    return data
