"""Một dự án = một thư mục trong projects/ với project.json, clips/, audio/, subs/, output/."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .config import PROJECTS_DIR
from .styles import STYLES, pick_random


def _slug(text: str) -> str:
    s = re.sub(r"[^\w-]+", "-", text.strip().lower(), flags=re.UNICODE).strip("-")
    return s[:40] or "du-an"


def new_data(name: str) -> dict:
    pick = pick_random("RND_ALL")  # dự án mới: phong cách ngẫu nhiên
    return {
        "version": 1, "name": name, "created": time.strftime("%Y-%m-%d %H:%M"),
        "title": "", "topic": "", "extra": "",
        "style": "RND_ALL", "style_pick": pick,
        "style_anchor": STYLES[pick]["anchor"], "character": STYLES[pick]["character"],
        "aspect": "16:9", "total_seconds": 30, "clip_seconds": 5, "shot_seconds": 5, "primary_lang": "vi",
        # cảnh: {"narration": {lang: text}, "visual_prompt": str (= prompt shot 1), "shots": [{"id", "prompt", "end",
        #        "frame", "frame_sig", "end_frame", "end_sig", "seed"...}], "sound": str, "frame": str (= ảnh shot 1),
        #        "clip": str, "clip_prompt": str, "clip_error": str}
        "scenes": [],
        "video": {"provider": "", "model": "", "params": {}, "price_per_second": 0.0, "use_image": True,  # "" = tự chọn
                  "end_frames": False},  # Frames to video: thêm ảnh khung hình cuối cho mỗi shot
        "image": {"provider": "", "price_per_image": 0.04, "use_ref": True},
        "character_image": "",
        "audio": {"music": "", "music_volume": 12, "ducking": True, "keep_clip_audio": False, "clip_volume": 50},
        "langs": {"vi": {"provider": "edge", "voice": "vi-VN-HoaiMyNeural", "rate": 0}},
        "outputs": {},
    }


def active_shots(shots: list[dict]) -> list[dict]:
    """Các shot được dựng của một cảnh: shot có prompt (bỏ shot trống); không shot nào có prompt thì shot đầu. Dùng
    chung cho giao diện, make_clip và rãnh tiếng động để thời điểm từng shot khớp nhau."""
    return [x for x in shots if (x.get("prompt") or "").strip()] or shots[:1]


class Project:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict = json.loads((path / "project.json").read_text(encoding="utf-8"))
        self._saved = self._dump()  # nội dung đã có trên đĩa: save() bỏ qua khi không có gì đổi

    @classmethod
    def create(cls, name: str) -> "Project":
        folder = PROJECTS_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(name)}"
        folder.mkdir(parents=True)
        (folder / "project.json").write_text(json.dumps(new_data(name), ensure_ascii=False, indent=2), encoding="utf-8")
        return cls(folder)

    def _dump(self) -> str:
        return json.dumps(self.data, ensure_ascii=False, indent=2)

    def save(self) -> None:
        """Ghi project.json khi dữ liệu đổi (app gọi save() nhiều lần mỗi lần chạy lại giao diện)."""
        text = self._dump()
        if text == self._saved:
            return
        tmp = self.path / "project.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(20):  # Windows: antivirus / indexer đôi khi giữ file một lúc → thử lại thay vì báo lỗi
            try:
                tmp.replace(self.path / "project.json")
                self._saved = text
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.1)

    def dir(self, *parts: str) -> Path:
        p = self.path.joinpath(*parts)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def scenes(self) -> list[dict]:
        return self.data["scenes"]

    def languages_with_text(self) -> list[str]:
        langs = []
        for lang in self.data["langs"]:
            if self.scenes and all(s.get("narration", {}).get(lang, "").strip() for s in self.scenes):
                langs.append(lang)
        return langs


def list_projects() -> list[Path]:
    return sorted((p for p in PROJECTS_DIR.iterdir() if (p / "project.json").exists()), reverse=True)
