"""Phong cách hình ảnh: người que 2D (A1–A9, dựa trên skill stickman-video-director, MIT), 2D khác (B1–B6) và 3D (C1–C6).

Có thêm chế độ ngẫu nhiên (RANDOM_MODES) để mỗi video ra một phong cách khác nhau.

`anchor` được chèn nguyên văn vào đầu MỌI prompt video để giữ nhân vật và nét vẽ đồng nhất.
"""
import random
import re


STYLES = {
    "A1": {
        "name": "🖊️ Người que 2D · A1 · Classic Black & White",
        "use": "Khoa học, tâm lý, phát triển bản thân, giải thích khái niệm",
        "anchor": "2D hand-drawn stickman animation, crisp black ink lines on a pure white background, "
                  "minimalist round-head stick figures with simple expressive poses, a single bright accent color "
                  "only on the key object, clean flat look, smooth limited animation.",
        "character": "a black-ink stick figure with a perfectly round head, dot eyes and thin uniform limbs",
        "kind": "stick", "dim": "2d",
    },
    "A1D": {
        "name": "🖊️ Người que 2D · A1 · Classic (White on Black)",
        "use": "Như A1 nhưng nền đen, kịch tính hơn",
        "anchor": "2D hand-drawn stickman animation, crisp white chalk-like lines on a pure black background, "
                  "minimalist round-head stick figures, one glowing accent color on the key object, high contrast, "
                  "smooth limited animation.",
        "character": "a white-line stick figure with a round head, dot eyes and thin uniform limbs",
        "kind": "stick", "dim": "2d",
    },
    "A2": {
        "name": "🖊️ Người que 2D · A2 · Modern Pop",
        "use": "Công cụ AI, sản phẩm công nghệ, hướng dẫn, trải nghiệm hằng ngày",
        "anchor": "Modern pop 2D stickman animation, clean vector lines, white space with faint grid and soft cyan "
                  "glow, glass-like floating UI panels, bright cinematic lighting, smooth character animation.",
        "character": "a stick figure with a round white head, a red beanie and a yellow t-shirt, thin black limbs",
        "kind": "stick", "dim": "2d",
    },
    "A3": {
        "name": "🖊️ Người que 2D · A3 · Prehistoric Cave",
        "use": "Châm biếm công sở, bản chất con người, hài đen, ngụ ngôn",
        "anchor": "Rough hand-drawn 2D stickman cartoon set in the stone age, earthy brown and ochre palette, caves, "
                  "campfires and animal skins, sketchy ink outlines, big exaggerated reactions, comic timing.",
        "character": "a caveman stick figure with a round head, messy hair tuft and a ragged animal-skin tunic",
        "kind": "stick", "dim": "2d",
    },
    "A4": {
        "name": "🖊️ Người que 2D · A4 · Cozy Storytelling",
        "use": "Cảm xúc đời thường, các mối quan hệ, thói quen, câu chuyện ấm áp",
        "anchor": "Cozy 2D illustrated stickman animation, colorful everyday settings (stations, bedrooms, cafes), "
                  "gentle warm light, soft painted textures, understated gestures, calm cinematic framing.",
        "character": "a stick figure with a round white head, small dot eyes and a soft muted-color sweater",
        "kind": "stick", "dim": "2d",
    },
    "A5": {
        "name": "🖊️ Người que 2D · A5 · Historical Cartoon",
        "use": "Lịch sử thế giới, các nền văn minh, đời sống thời xưa",
        "anchor": "Historical cartoon stickman animation, white round heads, bold ink outlines, colorful detailed "
                  "period settings with era-accurate costumes, buildings and props, playful reactions.",
        "character": "a stick figure with a white round head and bold ink outline, wearing era-appropriate costume",
        "kind": "stick", "dim": "2d",
    },
    "A6": {
        "name": "🖊️ Người que 2D · A6 · Amber Noir",
        "use": "Kịch bản giả định (what-if), ngụ ngôn hiện đại, câu chuyện có cú twist",
        "anchor": "Cinematic noir stickman animation, amber and golden highlights against deep plum shadows, dark "
                  "silhouettes, layered city scenes, restrained slow camera movement, moody atmosphere.",
        "character": "a slim stick figure silhouette wearing an orange hoodie, face hidden in shadow",
        "kind": "stick", "dim": "2d",
    },
    "A7": {
        "name": "🖊️ Người que 2D · A7 · Rubber Hose Animation",
        "use": "Hài phi lý, ngụ ngôn đời thường, phim ngắn theo nhạc",
        "anchor": "1930s rubber-hose cartoon style animation, richly drawn vintage scenery, muted sage, ivory and "
                  "faded red palette, matte painted textures, confident ink contours, elastic bouncy motion.",
        "character": "a fine-line stick figure with a white circular face, two curved hair tufts and a thin-line body",
        "kind": "stick", "dim": "2d",
    },
    "A8": {
        "name": "🖊️ Người que 2D · A8 · Hand-painted Gouache",
        "use": "Du lịch, phiêu lưu đời thường, câu chuyện nghề nghiệp",
        "anchor": "Hand-painted gouache animation, deep blue skies and seas, towering clouds, sun-warmed stone walls, "
                  "rich color blocks and crisp shadows, flat cel-shaded characters, gentle wind movement.",
        "character": "a flat-color stick figure with a round head, dot eyes and thin ink-line limbs",
        "kind": "stick", "dim": "2d",
    },
    "A9": {
        "name": "🧊 Người que 3D · A9 · Voxel Sandbox",
        "use": "Phiêu lưu ngắn, giải đố xây dựng, câu chuyện kiểu game",
        "anchor": "Voxel block-world 3D animation, everything built from cubes, bright game-like lighting, "
                  "clear objective-driven action with visible payoff.",
        "character": "a stick figure with a white cube head, two square black eyes and slim black limbs",
        "kind": "stick", "dim": "3d",
    },

    # ---------- 2D, không phải người que ----------
    "B1": {
        "name": "🎨 2D · B1 · Flat Vector Explainer",
        "use": "Khoa học, công nghệ, kinh tế, giải thích khái niệm",
        "anchor": "Flat 2D vector motion-graphics animation, bold geometric shapes, vibrant saturated palette, "
                  "soft long shadows, clean outlines-free forms, smooth eased motion, polished explainer-video look.",
        "character": "a friendly flat-vector character with simple geometric body and expressive face",
        "kind": "art", "dim": "2d",
    },
    "B2": {
        "name": "🎨 2D · B2 · Anime",
        "use": "Câu chuyện cảm xúc, tuổi trẻ, phiêu lưu, động lực",
        "anchor": "High-quality Japanese anime style 2D animation, clean cel shading, crisp line art, luminous "
                  "skies and detailed painted backgrounds, expressive eyes, cinematic anime lighting.",
        "character": "an anime-style young protagonist with expressive eyes and a distinctive outfit",
        "kind": "art", "dim": "2d",
    },
    "B3": {
        "name": "🎨 2D · B3 · Watercolor Storybook",
        "use": "Truyện thiếu nhi, cổ tích, câu chuyện nhẹ nhàng",
        "anchor": "Soft watercolor storybook illustration animation, gentle bleeding pigments on textured paper, "
                  "pastel palette, delicate pencil outlines, warm whimsical mood, slow gentle motion.",
        "character": "a charming storybook character drawn with soft pencil lines and watercolor washes",
        "kind": "art", "dim": "2d",
    },
    "B4": {
        "name": "🎨 2D · B4 · Retro Comic Book",
        "use": "Hành động, siêu anh hùng, kịch tính, tin tức giật gân",
        "anchor": "Retro comic-book style 2D animation, bold black ink outlines, halftone dot shading, punchy "
                  "primary colors, dynamic angles and speed lines, dramatic panel-like framing.",
        "character": "a bold comic-book hero character with strong ink outlines and a vivid costume",
        "kind": "art", "dim": "2d",
    },
    "B5": {
        "name": "🎨 2D · B5 · Paper Cutout",
        "use": "Giáo dục, lịch sử, thủ công, nội dung vui nhộn",
        "anchor": "Layered paper cutout stop-motion animation, textured craft paper with visible fibers and torn "
                  "edges, subtle drop shadows between layers, handmade charm, slightly jerky stop-motion movement.",
        "character": "a paper cutout character with layered colored-paper body parts and simple drawn face",
        "kind": "art", "dim": "2d",
    },
    "B6": {
        "name": "🎨 2D · B6 · Pixel Art",
        "use": "Game, công nghệ, hoài cổ, phiêu lưu ngắn",
        "anchor": "16-bit pixel art animation, crisp limited-palette pixels, retro video game look, parallax "
                  "scrolling backgrounds, sprite-style character animation, no blur.",
        "character": "a pixel-art sprite hero with a clear silhouette and a bright signature color",
        "kind": "art", "dim": "2d",
    },
    # ---------- 3D ----------
    "C1": {
        "name": "🧊 3D · C1 · 3D Animated Feature",
        "use": "Câu chuyện gia đình, cảm động, hài hước, mọi chủ đề đại chúng",
        "anchor": "Stylized 3D animated feature film look, soft global illumination, appealing rounded character "
                  "design, subsurface-scattered skin, rich detailed environments, shallow depth of field, cinematic camera.",
        "character": "a stylized 3D cartoon character with big expressive eyes and appealing rounded proportions",
        "kind": "art", "dim": "3d",
    },
    "C2": {
        "name": "🧊 3D · C2 · Claymation",
        "use": "Hài hước, ngụ ngôn, nội dung cho trẻ em",
        "anchor": "Claymation stop-motion 3D animation, handmade plasticine characters with visible fingerprints and "
                  "tool marks, miniature practical sets, soft studio lighting, charming slightly stepped motion.",
        "character": "a plasticine clay character with chunky proportions and button eyes",
        "kind": "art", "dim": "3d",
    },
    "C3": {
        "name": "🧊 3D · C3 · Low-poly",
        "use": "Công nghệ, du lịch, khám phá, nội dung tối giản",
        "anchor": "Low-poly 3D render animation, faceted geometric meshes, flat-shaded polygons, clean pastel "
                  "gradients, soft ambient occlusion, minimalist stylized world, smooth camera moves.",
        "character": "a low-poly 3D character made of faceted flat-shaded polygons",
        "kind": "art", "dim": "3d",
    },
    "C4": {
        "name": "🧊 3D · C4 · Cinematic Realistic CGI",
        "use": "Khoa học, vũ trụ, lịch sử, tài liệu, giả tưởng nghiêm túc",
        "anchor": "Photorealistic cinematic 3D CGI, physically based rendering, volumetric lighting, film-grade "
                  "color grading, anamorphic lens look, realistic materials and textures, epic camera movement.",
        "character": "a realistic 3D-rendered human protagonist with lifelike detail",
        "kind": "art", "dim": "3d",
    },
    "C5": {
        "name": "🧊 3D · C5 · Isometric Miniature",
        "use": "Thành phố, quy trình, kinh doanh, giải thích hệ thống",
        "anchor": "Isometric 3D miniature diorama, tilt-shift tiny world, toy-like buildings and props, bright "
                  "soft lighting, clean pastel colors, playful little animated figures, slow orbiting camera.",
        "character": "a tiny toy-like 3D figure in a miniature diorama world",
        "kind": "art", "dim": "3d",
    },
    "C6": {
        "name": "🧊 3D · C6 · Vinyl Toy",
        "use": "Sản phẩm, xu hướng, nội dung mạng xã hội, vui nhộn",
        "anchor": "3D designer vinyl toy style animation, glossy smooth plastic materials, chibi proportions, "
                  "candy-colored studio backdrop, soft rim lighting, bouncy playful motion.",
        "character": "a glossy chibi vinyl-toy character with an oversized head and tiny body",
        "kind": "art", "dim": "3d",
    },
    "CUSTOM": {
        "name": "Tuỳ chỉnh",
        "use": "Tự viết mô tả phong cách",
        "anchor": "",
        "character": "",
        "kind": "custom", "dim": "",
    },
}

# Chế độ ngẫu nhiên: mỗi lần viết kịch bản, app bốc một phong cách trong nhóm.
RANDOM_MODES = {
    "RND_ALL": {"name": "🎲 Ngẫu nhiên · mọi kiểu (2D, 3D, người que)", "use": "Mỗi video một phong cách khác nhau"},
    "RND_2D": {"name": "🎲 Ngẫu nhiên · chỉ 2D", "use": "Bốc ngẫu nhiên một phong cách 2D"},
    "RND_3D": {"name": "🎲 Ngẫu nhiên · chỉ 3D", "use": "Bốc ngẫu nhiên một phong cách 3D"},
}


def random_pool(mode: str) -> list[str]:
    keys = [k for k, v in STYLES.items() if v["kind"] != "custom"]
    if mode == "RND_2D":
        keys = [k for k in keys if STYLES[k]["dim"] == "2d"]
    elif mode == "RND_3D":
        keys = [k for k in keys if STYLES[k]["dim"] == "3d"]
    return keys


def pick_random(mode: str, avoid: str | None = None) -> str:
    """Bốc một phong cách trong nhóm, tránh lặp lại phong cách vừa dùng nếu được."""
    pool = random_pool(mode)
    if mode == "RND_ALL":  # chia đều 3 nhóm: người que / 2D khác / 3D khác
        groups = {"stick": [k for k in pool if STYLES[k]["kind"] == "stick"],
                  "2d": [k for k in pool if STYLES[k]["kind"] == "art" and STYLES[k]["dim"] == "2d"],
                  "3d": [k for k in pool if STYLES[k]["kind"] == "art" and STYLES[k]["dim"] == "3d"]}
        if avoid in STYLES and STYLES[avoid]["kind"] != "custom":  # đổi nhóm so với lần trước
            last = "stick" if STYLES[avoid]["kind"] == "stick" else STYLES[avoid]["dim"]
            groups.pop(last, None)
        pool = list(random.choice(list(groups.values())))
    if avoid in pool and len(pool) > 1:
        pool.remove(avoid)
    return random.choice(pool)


def build_prompt(style_anchor: str, character: str, visual: str) -> str:
    parts = [style_anchor.strip()]
    if character.strip():
        parts.append(f"Main character: {character.strip()}.")
    parts.append(visual.strip())
    parts.append("No text, no letters, no subtitles in the image.")
    return " ".join(p for p in parts if p)


_MAIN = re.compile(r"\bthe main character\b('s)?", re.I)
_OUTFIT = re.compile(r"\bthe main character\b[^.]{0,100}?\b(?:wearing|dressed|in (?:a|an|his|the) [^.,]{0,30}?"
                     r"(?:suit|shirt|jacket|tuxedo|robe|uniform|outfit|coat|pajamas))", re.I)


def inline_character(character: str, visual: str, detail: bool = False) -> str:
    """Thay "the main character" bằng chính mô tả nhân vật.

    Model mở (SDXL, LTX, FLUX) không hiểu "the main character" là ai nếu mô tả nằm ở câu khác, nên hay vẽ sai con
    vật hoặc bỏ mất nhân vật. Lần đầu: mô tả GỌN (thân hình + trang phục, bỏ chi tiết mặt/lông: ảnh tham chiếu đã giữ
    ngoại hình; mô tả dài chiếm hết phần đầu prompt làm model bỏ qua hành động); các lần sau: tên ngắn
    (vd "orange tabby cat"). Cảnh đã tự ghi trang phục mới (vd "now wearing a sharp suit") thì bỏ trang phục cũ.
    detail=True (FLUX: đọc được ~256 token, không có ảnh tham chiếu): lần đầu dùng TOÀN BỘ mô tả (mặt, lông, màu
    mắt...), vì chỉ có chữ giữ cho nhân vật giống nhau giữa các cảnh."""
    desc = re.sub(r"^[^:,.]{1,30}:\s*", "", character.strip().rstrip("."))  # "The cat: a very chubby…" → bỏ nhãn
    desc = re.sub(r"^(an?|the)\s+", "", desc, flags=re.I)
    if not desc:
        return visual
    head = re.split(r"\s+(?:with|wearing|who|that|in|dressed)\s+", desc, maxsplit=1)[0].strip(" ,")
    short = " ".join(head.replace(",", " ").split()[-3:])
    outfit = re.split(r"\s+(?:wearing|dressed in)\s+", desc, maxsplit=1)
    new_outfit = bool(_OUTFIT.search(visual))
    if detail:
        full = outfit[0].strip(" ,") if new_outfit else desc
    else:
        full = f"{head} wearing {outfit[1]}" if len(outfit) > 1 and not new_outfit else head
    seen = []

    def rep(m: re.Match) -> str:
        poss = m.group(1) or ""
        use_full = not (seen or poss)
        text = "the " + (full if use_full else short) + poss
        if use_full and "," in full and re.match(r" [a-z]", m.string[m.end():m.end() + 2]):
            text += ","  # mô tả dài chen giữa câu: "The cat …, wearing …, sits at a desk"
        seen.append(1)
        return text[0].upper() + text[1:] if m.group(0)[0].isupper() else text

    return _MAIN.sub(rep, visual)


def open_model_prompt(style_anchor: str, character: str, visual: str, still: bool = False,
                      detail: bool = False) -> str:
    """Prompt cho model mở trên Colab/card NVIDIA (FLUX/SDXL vẽ khung hình, LTX tạo video).

    Bộ mã hoá chữ của các model này chỉ đọc được ~75–256 token đầu (phần sau bị cắt hoặc rất mờ nhạt), nên đặt
    cảnh + hành động lên ĐẦU, phong cách để sau. Bỏ các câu dặn dò ("giữ giống ảnh tham chiếu"...) vì model
    không làm theo câu lệnh. Chữ/phụ đề đã nằm trong prompt loại trừ. Vài chữ đầu của phong cách (vd "3D CGI
    animated-film style") vẫn để đầu prompt để model không vẽ sai chất liệu khi phần đuôi bị cắt.
    detail=True: mô tả nhân vật đầy đủ (cho model đọc prompt dài như FLUX)."""
    scene = inline_character(character, visual.strip(), detail)
    anchor = style_anchor.strip()
    m = re.match(r"([^,.;]{8,160})[,.;]\s*(.*)", anchor, re.S)  # vế đầu của phong cách (thường là chất liệu 2D/3D)
    head, rest = (m.group(1).strip() + ".", m.group(2).strip()) if m else (anchor, "")
    tail = " Cinematic film still, full scene, detailed background." if still else ""
    if detail:  # FLUX không có prompt loại trừ → nói rõ không chữ/phụ đề ở cuối
        tail += " No captions, no subtitles, no watermark."
    return " ".join(x for x in (head, scene, rest) if x) + tail


def estimate_tokens(text: str) -> int:
    """Ước lượng số token của bộ mã hoá chữ T5/CLIP (~1.35 token mỗi từ tiếng Anh, dấu câu tính riêng)."""
    words = re.findall(r"[A-Za-z0-9']+", text)
    return int(len(words) * 1.35 + len(re.findall(r"[^\w\s]", text)))


def prompt_budget(provider: str, model: str, params: dict | None = None) -> int | None:
    """Số token đầu tiên của prompt mà model mở trên worker THỰC SỰ đọc (phần sau bị bỏ). None = không giới hạn đáng kể
    (Veo, Omni, Kling, Nano Banana… đọc hàng nghìn token)."""
    if provider not in ("colab", "local", "colab_img", "local_img"):
        return None
    m = (model or "").lower()
    if "ltx" in m:
        return int((params or {}).get("max_seq") or 128)
    if "wan" in m or "z-image" in m or "flux2" in m:  # UMT5 / Qwen3 (Z-Image, FLUX.2 klein) đọc 512 token
        return 512
    if "hunyuan" in m:  # Qwen2.5-VL: đọc prompt dài
        return None
    if "flux" in m:
        return 256
    if "sdxl" in m:
        return 225  # CLIP 77 token × 3 đoạn (worker ghép prompt dài)
    return None


def is_long_prompt_model(model: str) -> bool:
    """Model ảnh đọc được prompt dài (bộ mã hoá T5): mô tả nhân vật đầy đủ, không cần ảnh tham chiếu."""
    m = (model or "").lower()
    return "flux" in m or "z-image" in m
