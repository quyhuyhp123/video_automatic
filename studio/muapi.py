"""MuAPI (api.muapi.ai): cổng API trả phí mà Open Generative AI (github.com/anil-matcha/open-generative-ai) dùng.
Một key gọi được hàng trăm model ảnh/video (Kling, Seedance, Veo 3.1, Wan, Hailuo, Vidu, Nano Banana, Flux...).

Gọi model: POST /api/v1/{model} → request_id; hỏi kết quả: GET /api/v1/predictions/{id}/result. Ảnh đầu vào phải là
URL nên app tải ảnh lên bằng /upload_file trước. Danh mục model, schema tham số và báo giá là API công khai."""
from __future__ import annotations

import functools
import threading
import time
from pathlib import Path
from typing import Callable

import requests

from .base import TIMEOUT, ProviderError, auth_check, http_error

API = "https://api.muapi.ai/api/v1"
POLL_SECONDS = 5
MAX_WAIT = 30 * 60
CATALOG_TTL = 3600
TYPES = {"int": "integer", "float": "number", "bool": "boolean", "str": "string", "list": "array"}
DONE = ("completed", "succeeded", "success")
FAILED = ("failed", "cancelled", "canceled", "error")

_catalog: tuple[float, list[dict], dict[str, dict]] = (0.0, [], {})  # (lúc tải, danh sách, tra theo tên)
_catalog_lock = threading.Lock()


def headers(key: str) -> dict:
    return {"x-api-key": key}


def _load() -> tuple[float, list[dict], dict[str, dict]]:
    """Danh mục model công khai (tên, nhóm, giá gốc/lượt), giữ 1 giờ."""
    global _catalog
    with _catalog_lock:
        if time.time() - _catalog[0] > CATALOG_TTL or not _catalog[1]:
            r = requests.get(f"{API}/models", timeout=60)
            if r.status_code >= 400:
                raise ProviderError(http_error(r))
            ms = [m for m in r.json().get("models", []) if m.get("is_enabled", 1) and not m.get("is_coming_soon")]
            idx = {m["name"]: m for m in ms if m.get("name")}
            idx.update({m["endpoint_url"]: m for m in ms if m.get("endpoint_url")})
            _catalog = (time.time(), ms, idx)
        return _catalog


def catalog() -> list[dict]:
    return _load()[1]


def info(model: str) -> dict:
    """Thông tin một model trong danh mục ({} nếu không thấy hoặc không tải được danh mục)."""
    try:
        return _load()[2].get(model, {})
    except Exception:
        return {}


def list_models(key: str, categories: list[str]) -> tuple[bool, str, list[str]]:
    """Kiểm tra key (xem số dư ví) rồi lấy các model thuộc nhóm cần dùng, rẻ trước."""
    r = requests.get(f"{API}/account/balance", headers=headers(key), timeout=TIMEOUT)
    ok, msg = auth_check(r)
    if not ok:
        return False, msg, []
    try:
        data = r.json()
        bal = data.get("balance", data.get("credits", data.get("amount")))
        if bal is not None:
            msg = f"Connect success · số dư ví ${float(bal):.2f}"
    except Exception:
        pass
    models = sorted((m for m in catalog() if m.get("category") in categories),
                    key=lambda m: (float(m.get("cost") or 0), m.get("endpoint_url") or ""))
    return True, msg, list(dict.fromkeys(m.get("endpoint_url") or m["name"] for m in models))


@functools.lru_cache(maxsize=128)
def schema(model: str) -> dict:
    """Thuộc tính đầu vào của model: {tên: {type, enum, default, ...}} (kiểu 'int' đổi thành 'integer')."""
    r = requests.get(f"{API}/models/{model}", timeout=TIMEOUT)
    if r.status_code >= 400:
        raise ProviderError(http_error(r))
    sch = r.json().get("input_schema") or {}
    props = ((sch.get("schemas") or {}).get("input_data") or sch).get("properties") or {}
    out = {}
    for name, spec in props.items():
        spec = dict(spec)
        spec["type"] = TYPES.get(spec.get("type"), spec.get("type"))
        out[name] = spec
    return out


def estimate(model: str, body: dict) -> float | None:
    """Báo giá đúng như lúc tính tiền (USD) cho model + tham số; None nếu không tra được."""
    try:
        r = requests.post(f"{API}/models/{model}/estimate-cost", json=body, timeout=TIMEOUT)
        return float(r.json()["cost"]) if r.status_code < 400 else None
    except Exception:
        return None


@functools.lru_cache(maxsize=256)
def _upload(key: str, path: str, _mtime: int, _size: int) -> str:
    with open(path, "rb") as fh:
        r = requests.post(f"{API}/upload_file", headers=headers(key), files={"file": (Path(path).name, fh)},
                          timeout=300)
    if r.status_code >= 400:
        raise ProviderError(f"Tải ảnh lên MuAPI lỗi: {http_error(r)}")
    data = r.json()
    url = data.get("url") or data.get("file_url") or (data.get("data") or {}).get("url")
    if not url:
        raise ProviderError(f"MuAPI không trả đường dẫn ảnh đã tải lên: {str(data)[:200]}")
    return url


def upload(key: str, path: Path) -> str:
    """Tải file lên kho của MuAPI, trả URL (cùng một file chỉ tải một lần)."""
    st = Path(path).stat()
    return _upload(key, str(path), st.st_mtime_ns, st.st_size)


def output_url(res: dict) -> str | None:
    outs = res.get("outputs") or res.get("output") or []
    if isinstance(outs, dict):
        outs = [outs.get("url")]
    if isinstance(outs, str):
        outs = [outs]
    for o in outs:
        if isinstance(o, dict):
            o = o.get("url")
        if isinstance(o, str) and o.startswith("http"):
            return o
    url = res.get("url")
    return url if isinstance(url, str) and url.startswith("http") else None


def run(key: str, model: str, body: dict, log: Callable[[str], None]) -> dict:
    """Gửi việc rồi chờ kết quả (kết quả có outputs = danh sách URL)."""
    r = requests.post(f"{API}/{model}", headers=headers(key), json=body, timeout=120)
    if r.status_code >= 400:
        raise ProviderError(http_error(r))
    sub = r.json()
    rid = sub.get("request_id") or sub.get("id")
    if not rid:
        if output_url(sub):
            return sub
        raise ProviderError(f"MuAPI không trả request_id: {str(sub)[:300]}")
    log(f"Đã gửi lên MuAPI ({model}), đang chờ...")
    t0 = time.time()
    while True:
        if time.time() - t0 > MAX_WAIT:
            raise ProviderError("Quá thời gian chờ MuAPI.")
        time.sleep(POLL_SECONDS)
        g = requests.get(f"{API}/predictions/{rid}/result", headers=headers(key), timeout=TIMEOUT)
        if g.status_code >= 400:
            if g.status_code in (401, 403, 404):
                raise ProviderError(http_error(g))
            continue  # lỗi tạm thời của máy chủ: hỏi lại
        res = g.json()
        status = str(res.get("status") or "").lower()
        if status in DONE:
            return res
        if status in FAILED:
            raise ProviderError(f"MuAPI {status}: {str(res.get('error') or res)[:400]}")
        log(f"MuAPI: {status or 'đang chạy'} ({int(time.time() - t0)}s)")
