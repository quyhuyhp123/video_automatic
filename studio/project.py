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
        "aspect": "16:9", "total_seconds": 30, "clip_seconds": 5, "primary_lang": "vi",
        "scenes": [],  # {"narration": {lang: text}, "visual_prompt": str, "sound": str, "clip": str, "clip_prompt": str, "clip_error": str}
        "video": {"provider": "", "model": "", "params": {}, "price_per_second": 0.0, "use_image": True},  # "" = tự chọn nguồn video AI đã kết nối
        "image": {"provider": "", "price_per_image": 0.04, "use_ref": True},
        "character_image": "",
        "audio": {"music": "", "music_volume": 12, "ducking": True, "keep_clip_audio": False, "clip_volume": 50},
        "langs": {"vi": {"provider": "edge", "voice": "vi-VN-HoaiMyNeural", "rate": 0}},
        "outputs": {},
    }


class Project:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict = json.loads((path / "project.json").read_text(encoding="utf-8"))

    @classmethod
    def create(cls, name: str) -> "Project":
        folder = PROJECTS_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(name)}"
        folder.mkdir(parents=True)
        (folder / "project.json").write_text(json.dumps(new_data(name), ensure_ascii=False, indent=2), encoding="utf-8")
        return cls(folder)

    def save(self) -> None:
        tmp = self.path / "project.json.tmp"
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path / "project.json")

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
