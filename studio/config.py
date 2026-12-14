"""Đường dẫn, API key (.env) và trạng thái kết nối."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from dotenv import load_dotenv, set_key

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
PROJECTS_DIR = ROOT / "projects"
CONN_FILE = ROOT / ".connections.json"  # chỉ lưu kết quả kiểm tra, KHÔNG lưu key
SETTINGS_FILE = ROOT / ".settings.json"  # model đã chọn, base url, lệnh CLI...

PROJECTS_DIR.mkdir(exist_ok=True)
load_dotenv(ENV_FILE, override=False)


def get_key(name: str) -> str:
    return os.environ.get(name, "").strip()


def save_key(name: str, value: str) -> None:
    value = value.strip()
    ENV_FILE.touch(exist_ok=True)
    set_key(str(ENV_FILE), name, value, quote_mode="never")
    os.environ[name] = value


_JSON_CACHE: dict[Path, tuple[tuple[int, int], dict]] = {}


def _load_json(path: Path, cached: bool = True) -> dict:
    """Đọc file JSON nhỏ (kết nối, cài đặt). Giao diện đọc hàng trăm lần mỗi lần chạy lại → nhớ bản đã đọc, chỉ đọc
    lại khi file đổi. Bản nhớ dùng chung: chỉ đọc, muốn sửa thì lấy bản mới (cached=False) rồi _save_json."""
    try:
        st = path.stat()
        key = (st.st_mtime_ns, st.st_size)
        hit = _JSON_CACHE.get(path)
        if cached and hit and hit[0] == key:
            return hit[1]
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if cached:
        _JSON_CACHE[path] = (key, data)
    return data


def _save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_connections() -> dict:
    return _load_json(CONN_FILE)


def save_connection(pid: str, ok: bool, message: str, models: list[str] | None = None) -> None:
    data = _load_json(CONN_FILE, cached=False)
    data[pid] = {"ok": ok, "message": message, "models": models or []}
    _save_json(CONN_FILE, data)


def get_setting(key: str, default=None):
    return _load_json(SETTINGS_FILE).get(key, default)


def set_setting(key: str, value) -> None:
    data = _load_json(SETTINGS_FILE, cached=False)
    data[key] = value
    _save_json(SETTINGS_FILE, data)


def ffmpeg_exe() -> str:
    """ffmpeg của hệ thống nếu có, nếu không dùng bản đi kèm imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()
