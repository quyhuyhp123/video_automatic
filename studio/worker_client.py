"""Gọi worker/stickman_worker.py (chạy trên Colab qua đường hầm, hoặc trên máy có card NVIDIA).

Một worker phục vụ cả ảnh (SDXL) lẫn video (LTX, Wan), nên nguồn ảnh và nguồn video dùng chung URL + token.
"""
from __future__ import annotations

import re
import time
from typing import Callable
from urllib.parse import urlparse

import requests

from .base import TIMEOUT, ProviderError, auth_check, http_error

POLL_SECONDS = 5
MAX_WAIT = 90 * 60  # lần đầu worker phải tải model nhiều GB


def normalize_url(url: str) -> str:
    """Bỏ khoảng trắng/dấu nháy/dấu / cuối; nếu dán cả dòng 'URL : https://...' thì tự trích URL."""
    url = (url or "").strip()
    m = re.search(r"https?://[^\s'\"<>]+", url)
    if m:
        url = m.group(0)
    url = url.strip().strip("'\"").strip().rstrip("/")
    if url and "://" not in url:
        url = ("https://" if "trycloudflare.com" in url else "http://") + url
    return url


def url_problem(url: str, colab: bool) -> str:
    """Bắt lỗi dán nhầm địa chỉ nội bộ (vd. http://0.0.0.0:8000 trong log của worker)."""
    host = (urlparse(url).hostname or "").lower()
    internal = host in ("0.0.0.0", "localhost", "127.0.0.1", "::", "::1")
    if colab and internal:
        return (f"“{url}” là địa chỉ nội bộ bên trong Colab (dòng log của worker), máy bạn không vào được. "
                "Hãy dán URL dạng https://….trycloudflare.com ở dòng «URL :» của ô ③ trong notebook.")
    if host == "0.0.0.0":
        return f"“{url}” không truy cập được. Dùng http://localhost:{urlparse(url).port or 8000} thay thế."
    return ""


def health(url: str, token: str, colab: bool = False) -> tuple[bool, str, dict]:
    if not url:
        return False, "Chưa nhập URL của worker.", {}
    problem = url_problem(url, colab)
    if problem:
        return False, problem, {}
    try:
        r = requests.get(f"{url}/health", headers={"X-Token": token}, timeout=20)
    except requests.RequestException as e:
        return False, f"Không kết nối được worker: {e}", {}
    ok, msg = auth_check(r)
    if not ok:
        return False, ("Sai token. " if r.status_code in (401, 403) else "") + msg, {}
    try:
        info = r.json()
    except ValueError:
        return False, "URL này không phải worker Stickman (trả về không phải JSON).", {}
    return True, f"Connect success · GPU: {info.get('gpu', '?')} · {info.get('queue', 0)} việc đang chờ", info


def run_job(url: str, token: str, job: dict, log: Callable[[str], None]) -> bytes:
    """Gửi việc, chờ xong, trả về nội dung file kết quả (png hoặc mp4)."""
    h = {"X-Token": token}
    try:
        r = requests.post(f"{url}/jobs", headers=h, json=job, timeout=60)
    except requests.RequestException as e:
        raise ProviderError(f"Không gửi được việc cho worker (notebook Colab còn chạy không?): {e}") from e
    if r.status_code >= 400:
        raise ProviderError(http_error(r))
    jid = r.json()["id"]
    t0, misses = time.time(), 0
    while True:
        if time.time() - t0 > MAX_WAIT:
            raise ProviderError("Quá thời gian chờ worker.")
        time.sleep(POLL_SECONDS)
        try:
            s = requests.get(f"{url}/jobs/{jid}", headers=h, timeout=TIMEOUT).json()
            misses = 0
        except (requests.RequestException, ValueError) as e:  # đường hầm chập chờn: thử lại vài lần
            misses += 1
            if misses >= 6:
                raise ProviderError(f"Mất kết nối với worker: {e}") from e
            continue
        if s.get("status") == "done":
            break
        if s.get("status") == "error":
            raise ProviderError(f"Worker lỗi: {s.get('error')}")
        if s.get("status") is None:
            raise ProviderError("Worker không còn biết việc này (notebook đã chạy lại?). Hãy tạo lại.")
        log(f"Worker: {s.get('progress') or s.get('status')} ({int(time.time() - t0)}s)")
    r = requests.get(f"{url}/jobs/{jid}/file", headers=h, timeout=300)
    if r.status_code == 404:  # worker bản cũ
        r = requests.get(f"{url}/jobs/{jid}/video", headers=h, timeout=300)
    if r.status_code >= 400:
        raise ProviderError(http_error(r))
    return r.content


_INFO: dict[str, tuple[float, dict]] = {}


def info(url: str, token: str, ttl: float = 300) -> dict:
    """/health của worker, nhớ `ttl` giây theo URL: khả năng từng model (caps, image_caps, features) mà không hỏi lại
    cho từng ảnh / từng clip. Không hỏi được thì trả {} (người gọi dùng quy tắc theo tên model như worker cũ)."""
    hit = _INFO.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    ok, _, data = health(url, token)
    if ok:
        _INFO[url] = (time.time(), data)
    return data if ok else {}
