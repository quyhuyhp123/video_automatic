"""AI kiểm tra ảnh khung hình: mô hình AI (có xem ảnh) chấm ảnh vừa vẽ so với mô tả cảnh + nhân vật, chỉ ra chỗ sai
(thiếu nhân vật, sai dáng người béo/gầy, sai hành động, sai bối cảnh...). Ảnh chưa đạt thì vẽ lại với câu sửa lỗi
đặt lên đầu prompt, giữ ảnh có điểm cao nhất. Dùng cho mọi nguồn ảnh và mọi dự án."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .llm import LLMProvider, complete_json

PASS_SCORE = 8

CHECK_PROMPT = """You are a strict quality checker for AI-generated keyframes of an animated video.
The keyframe to check is the image file named at the end of this message (whatever its file name is, that file
IS the generated keyframe). Open it, look carefully, then compare it with the descriptions below.

SCENE DESCRIPTION: {visual}
MAIN CHARACTER: {character}{others}
VISUAL STYLE: {style}

Check in this order of importance:
1. Every character named in the scene description is present, each as a SEPARATE character (no merged/hybrid
   creatures), and there are no unwanted extra main characters.
2. Each character matches its description: species, BODY SHAPE AND BUILD (e.g. very chubby / round / fat vs thin),
   colors, clothing.
3. The key action, pose and facial emotion of the scene.
4. The setting and the important props.
5. The visual style.
6. Obvious defects: extra or missing limbs, garbled faces, unwanted text or watermarks.

Return ONLY a JSON object:
{{"score": <integer 0-10>, "issues": ["<short issue>", ...],
  "fix": "<ONE English sentence of at most 50 words for an image prompt, describing what must be visible to fix the
           most important issues (missing characters first), written as a description, not an instruction; empty if
           nothing to fix>"}}
Give 8 or more only if points 1-3 are all correct."""


def check_image(llm: LLMProvider, image: Path, visual: str, character: str, style: str, others: str = "") -> dict:
    prompt = CHECK_PROMPT.format(visual=visual.strip(), character=character.strip(), style=style.strip(),
                                 others=f"\nOTHER RECURRING CHARACTERS: {others.strip()}" if others.strip() else "")
    data = complete_json(llm, prompt, images=[image])
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    try:
        score = max(0, min(10, int(round(float(data.get("score", 0))))))
    except (TypeError, ValueError):
        score = 0
    issues = data.get("issues") or []
    if isinstance(issues, str):
        issues = [issues]
    fix = " ".join(str(data.get("fix") or "").split())
    if len(fix) > 420:  # cắt ở dấu phẩy/khoảng trắng gần nhất, không cắt giữa từ
        cut = fix[:420]
        fix = cut[:max(cut.rfind(","), cut.rfind(" "))].rstrip(" ,")
    return {"score": score, "issues": [str(x)[:160] for x in issues][:6], "fix": fix}


def with_fix(prompt: str, fix: str) -> str:
    """Đặt câu sửa lỗi lên ĐẦU prompt: model ảnh chú ý phần đầu nhiều nhất."""
    fix = fix.strip().rstrip(".")
    return f"{fix}. {prompt}" if fix else prompt


def best_of(draw: Callable[[str, Path], None], check: Callable[[Path], dict], prompt: str, out: Path, tries: int,
            log: Callable[[str], None], pass_score: int = PASS_SCORE) -> dict | None:
    """Vẽ tối đa `tries` lần: chấm từng ảnh, chưa đạt thì vẽ lại với câu sửa lỗi; ghi ảnh điểm cao nhất ra `out`.
    Trả về kết quả chấm của ảnh được giữ (None nếu không chấm được). AI chấm lỗi thì giữ ảnh vừa vẽ, không chặn."""
    best: tuple[Path, dict] | None = None
    fix = ""
    try:
        for t in range(max(1, tries)):
            tmp = out.with_name(f"{out.stem}.try{t}{out.suffix}")
            if t:
                log(f"vẽ lại lần {t + 1}/{tries}: {fix[:120]}")
            try:
                draw(with_fix(prompt, fix), tmp)
            except Exception as e:
                if best is None:
                    raise
                log(f"vẽ lại lỗi, giữ ảnh tốt nhất: {str(e)[:150]}")
                break
            log(f"AI đang chấm ảnh (lần {t + 1})…")
            try:
                res = check(tmp)
            except Exception as e:  # AI chấm lỗi (hết hạn mức, mạng...) → dùng ảnh này
                log(f"không chấm được ảnh: {str(e)[:150]}")
                res = None
            if res is None:
                if best:
                    best[0].unlink(missing_ok=True)
                best = (tmp, None)
                break
            log(f"điểm {res['score']}/10" + (f" · {'; '.join(res['issues'][:3])}" if res["issues"] else ""))
            if best is None or best[1] is None or res["score"] > best[1]["score"]:
                if best:
                    best[0].unlink(missing_ok=True)
                best = (tmp, res)
            else:
                tmp.unlink(missing_ok=True)
            if res["score"] >= pass_score:
                break
            fix = res["fix"]  # rỗng thì vẽ lại với seed ngẫu nhiên khác
        best[0].replace(out)
        return best[1]
    finally:
        for t in range(max(1, tries)):
            out.with_name(f"{out.stem}.try{t}{out.suffix}").unlink(missing_ok=True)
