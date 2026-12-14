"""Lớp cơ sở cho mọi nhà cung cấp (LLM, video, giọng đọc) hiển thị ở tab Kết nối."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import requests

from .config import get_key, get_setting

TIMEOUT = 30


@dataclass
class Setting:
    key: str           # khóa trong .settings.json
    label: str
    default: str = ""
    help: str = ""


@dataclass
class Provider:
    pid: str
    label: str
    help: str = ""
    key_env: str | None = None        # tên biến môi trường chứa API key (None = không cần key)
    key_link: str = ""                # trang lấy key
    settings: list[Setting] = field(default_factory=list)
    available: bool = True            # False = hiển thị nhưng chưa dùng được (giai đoạn sau)

    @property
    def key(self) -> str:
        return get_key(self.key_env) if self.key_env else ""

    def setting_key(self, key: str) -> str:
        """Khóa lưu trong .settings.json (lớp con có thể dùng chung cài đặt với nhà cung cấp khác)."""
        return f"{self.pid}.{key}"

    def setting(self, key: str) -> str:
        for s in self.settings:
            if s.key == key:
                return str(get_setting(self.setting_key(key), s.default) or s.default)
        return str(get_setting(self.setting_key(key), "") or "")

    def test(self) -> tuple[bool, str, list[str]]:
        """Trả về (kết nối được?, thông báo, danh sách model)."""
        raise NotImplementedError


class ProviderError(RuntimeError):
    pass


QUOTA_RE = re.compile(r"quota|resource[_ ]exhausted|not enough credits|insufficient (?:credits|balance)|usage limit"
                      r"|limit: 0\b|out of credits", re.IGNORECASE)


def is_quota_error(msg: str) -> bool:
    """Lỗi hết hạn mức / hết credit của nguồn (Antigravity, Flow, Codex, Gemini...): thử tiếp các việc còn lại chỉ
    nhận cùng lỗi đó."""
    return bool(QUOTA_RE.search(msg or ""))


def _hint_429(msg: str) -> str:
    """Giải thích lỗi 429 bằng tiếng Việt (đặt lên đầu vì giao diện có thể cắt bớt thông báo dài)."""
    if "free_tier" in msg and re.search(r"limit: 0\b", msg):
        m = re.search(r"model: ([\w.\-]+)", msg)
        model = f"model {m.group(1)}" if m else "model này"
        return (f"💳 Key đang ở gói MIỄN PHÍ, mà {model} không có hạn mức miễn phí (limit 0). "
                "Cần bật thanh toán (billing) cho project của key: https://aistudio.google.com/apikey → Set up billing. "
                "Hoặc chọn nguồn khác.")
    return ("⏳ Vượt giới hạn tốc độ / hạn mức của nhà cung cấp. Đợi 1–2 phút rồi thử lại, "
            "hoặc giảm số việc chạy song song.")


def http_error(r: requests.Response) -> str:
    try:
        body = r.json()
        msg = body.get("error", body)
        if isinstance(msg, dict):
            msg = msg.get("message") or msg.get("detail") or msg
        if isinstance(body, dict) and "detail" in body and not body.get("error"):
            msg = body["detail"]
        text = str(msg)
    except Exception:
        text = r.text
    if r.status_code == 429:
        return f"{_hint_429(text)} [HTTP 429: {text[:160]}]"
    return f"HTTP {r.status_code}: {text[:400]}"


def auth_check(r: requests.Response) -> tuple[bool, str]:
    if r.status_code in (401, 403):
        return False, "Key không hợp lệ hoặc không có quyền (" + http_error(r) + ")"
    if r.status_code >= 400:
        return False, http_error(r)
    return True, "Connect success"
