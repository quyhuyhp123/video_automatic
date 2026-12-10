"""Hàm dùng chung cho fal.ai (video và ảnh): danh sách model, schema tham số, chạy qua hàng đợi."""
from __future__ import annotations

import functools

import time
from typing import Callable

import requests

from .base import TIMEOUT, ProviderError, auth_check, http_error

API = "https://api.fal.ai/v1"
QUEUE = "https://queue.fal.run"
POLL_SECONDS = 5
MAX_WAIT = 30 * 60


def headers(key: str) -> dict:
    return {"Authorization": f"Key {key}"}


def list_models(key: str, categories: list[str]) -> tuple[bool, str, list[str]]:
    models: list[str] = []
    for cat in categories:
        cursor = None
        for _ in range(5):
            url = f"{API}/models?category={cat}&limit=100" + (f"&cursor={cursor}" if cursor else "")
            r = requests.get(url, headers=headers(key), timeout=TIMEOUT)
            ok, msg = auth_check(r)
            if not ok:
                return False, msg, []
            data = r.json()
            models += [m["endpoint_id"] for m in data.get("models", [])
                       if m.get("metadata", {}).get("status", "active") == "active"]
            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")
    return True, "Connect success", list(dict.fromkeys(models))


def resolve(spec: dict, schemas: dict) -> dict:
    """Gộp $ref / allOf / anyOf để lấy type, enum, default."""
    out = dict(spec)
    for key in ("allOf", "anyOf", "oneOf"):
        for sub in spec.get(key, []) or []:
            if "$ref" in sub:
                sub = schemas.get(sub["$ref"].split("/")[-1], {})
            if sub.get("type") == "null":
                continue
            for k in ("type", "enum", "minimum", "maximum", "items"):
                if k in sub and k not in out:
                    out[k] = sub[k]
    if "$ref" in spec:
        out.update(schemas.get(spec["$ref"].split("/")[-1], {}))
    return out


@functools.lru_cache(maxsize=64)
def schema(key: str, model: str) -> dict:
    r = requests.get(f"{API}/models", params={"endpoint_id": model, "expand": "openapi-3.0"},
                     headers=headers(key) if key else {}, timeout=TIMEOUT)
    if r.status_code >= 400:
        return {}
    items = r.json().get("models", [])
    if not items or "openapi" not in items[0]:
        return {}
    schemas = items[0]["openapi"].get("components", {}).get("schemas", {})
    inp = next((s for n, s in schemas.items() if n.endswith("Input")), {})
    return {k: resolve(v, schemas) for k, v in inp.get("properties", {}).items()}


def price_hint(key: str, model: str) -> str:
    try:
        r = requests.get(f"{API}/models/pricing", params={"endpoint_id": model}, headers=headers(key), timeout=TIMEOUT)
        if r.status_code < 400:
            p = (r.json().get("prices") or [{}])[0]
            if p.get("unit_price") is not None:
                return f"{p['unit_price']} {p.get('currency', 'USD')} / {p.get('unit', 'đơn vị')}"
    except Exception:
        pass
    return ""


def run(key: str, model: str, body: dict, log: Callable[[str], None]) -> dict:
    """Gửi vào hàng đợi fal.ai, chờ xong, trả về kết quả JSON."""
    r = requests.post(f"{QUEUE}/{model}", headers=headers(key), json=body, timeout=120)
    if r.status_code >= 400:
        raise ProviderError(http_error(r))
    job = r.json()
    status_url, response_url = job["status_url"], job["response_url"]
    log(f"Đã gửi lên fal.ai (request {job.get('request_id', '')[:8]}), đang chờ...")
    t0 = time.time()
    while time.time() - t0 < MAX_WAIT:
        time.sleep(POLL_SECONDS)
        s = requests.get(status_url, headers=headers(key), timeout=TIMEOUT)
        st = s.json().get("status", "") if s.status_code < 400 else ""
        if st == "COMPLETED":
            break
        if s.status_code >= 400 and s.status_code != 404:
            raise ProviderError(http_error(s))
        log(f"fal.ai: {st or 'đang chờ'} ({int(time.time() - t0)}s)")
    else:
        raise ProviderError("Quá thời gian chờ fal.ai.")
    res = requests.get(response_url, headers=headers(key), timeout=TIMEOUT)
    if res.status_code >= 400:
        raise ProviderError(http_error(res))
    return res.json()
