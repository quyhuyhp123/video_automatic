"""Google Flow qua gflow-cli (github.com/ffroliva/gflow-cli): tạo video Veo 3.1 / Omni và ảnh Nano Banana bằng tài
khoản Google đã đăng nhập Flow, tính vào credit của gói Google AI (không cần API key).

gflow-cli không phải API chính thức: nó điều khiển trình duyệt đã đăng nhập Flow và gọi các API nội bộ của Flow.
Google có thể đổi giao diện bất cứ lúc nào; dùng là chấp nhận rủi ro với điều khoản của Google cho tài khoản."""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from .base import ProviderError

INSTALL = "uv tool install gflow-cli   (hoặc: pip install gflow-cli)"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ENV = {
    "GFLOW_CLI_TELEMETRY": "off", "DO_NOT_TRACK": "1",  # không gửi thống kê sử dụng
    "GFLOW_CLI_UPDATE_CHECK": "0",
    "GFLOW_CLI_LEASE_WAIT_SECONDS": "3600",  # nhiều cảnh song song: chờ nhau dùng hồ sơ trình duyệt thay vì báo lỗi
    "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "TERM": "dumb",
}
_CA_LOCK = threading.Lock()


def ca_bundle() -> str:
    """Windows: file PEM gồm chứng chỉ gốc của certifi + chứng chỉ trong kho Windows. Mạng công ty kiểm tra SSL bằng
    chứng chỉ riêng (chỉ có trong kho Windows) nên Python của gflow báo "self-signed certificate in certificate chain"
    khi kiểm tra phiên Flow → đăng nhập xong vẫn báo lỗi mạng. Tạo lại mỗi ngày; "" nếu không phải Windows / lỗi."""
    if sys.platform != "win32":
        return ""
    path = Path(tempfile.gettempdir()) / "video_auto_ca_bundle.pem"
    with _CA_LOCK:
        try:
            if path.exists() and time.time() - path.stat().st_mtime < 86400:
                return str(path)
            import certifi
            pems = [Path(certifi.where()).read_text(encoding="utf-8")]
            for store in ("ROOT", "CA"):
                pems += [ssl.DER_cert_to_PEM_cert(der) for der, enc, _ in ssl.enum_certificates(store)
                         if enc == "x509_asn"]
            tmp = path.with_suffix(".tmp")
            tmp.write_text(chr(10).join(pems), encoding="ascii", errors="ignore")
            tmp.replace(path)
            return str(path)
        except Exception:
            return str(path) if path.exists() else ""


def env() -> dict:
    """Biến môi trường khi chạy gflow (cả cửa sổ đăng nhập): tắt thống kê, tin chứng chỉ của Windows."""
    out = {**os.environ, **ENV}
    if not os.environ.get("SSL_CERT_FILE"):
        ca = ca_bundle()
        if ca:
            out["SSL_CERT_FILE"] = ca
    return out


# dự phòng khi không đọc được `gflow models` (gflow-cli 0.118, 12/2026)
VIDEO_FALLBACK = {"omni-1.2-flash": list(range(3, 16)), "veo-lite": [4, 6, 8], "veo-lite-lp": [4, 6, 8]}
IMAGE_FALLBACK = ["nano2", "nano3", "nano2-lite", "imagen4"]
OMNI_END_FRAME_MAX = 10  # omni-1.2-flash giữ ảnh cuối tối đa 10 giây
PROJECT_NAME = "Video Auto Studio"


def exe(custom: str = "") -> str:
    """Đường dẫn gflow: ô cài đặt, PATH (cả ~/.local/bin của uv), hoặc môi trường Python của app."""
    from .llm import find_exe

    if custom.strip():
        p = Path(custom.strip().strip('"'))
        if p.is_file():
            return str(p)
        raise ProviderError(f"Không thấy file gflow: {p}")
    found = find_exe("gflow")
    if found:
        return found
    here = Path(sys.executable).parent / ("gflow.exe" if os.name == "nt" else "gflow")
    if here.is_file():
        return str(here)
    raise ProviderError(f"Chưa cài gflow-cli. Cài bằng: {INSTALL} rồi đăng nhập Google một lần.")


def _last_json(text: str) -> dict | None:
    """Đối tượng JSON cuối cùng trong stdout (gflow --json in 1 đối tượng, có thể kèm dòng khác)."""
    text = text.strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        pass
    dec = json.JSONDecoder()
    found = None
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text[i:])
            except ValueError:
                continue
            if isinstance(obj, dict) and "status" in obj:
                found = obj
    return found


def error_text(res: dict | None, stderr: str = "") -> str:
    err = (res or {}).get("error") or {}
    if isinstance(err, dict) and err:
        parts = [err.get("title"), err.get("detail"), err.get("remediation_hint")]
        msg = " · ".join(str(p) for p in parts if p)
        kind = str(err.get("type", ""))
        if "no-profile" in kind or "no-default-profile" in kind:
            msg = "Chưa đăng nhập Google cho gflow: bấm 🔑 Mở cửa sổ đăng nhập ở tab ⚙️ Kết nối. " + msg
        return msg[:600]
    if res and res.get("error_message"):
        return str(res["error_message"])[:600]
    if res and res.get("failure_reasons"):
        return "Flow từ chối: " + ", ".join(map(str, res["failure_reasons"]))[:600]
    tail = [ln for ln in stderr.strip().splitlines() if ln.strip()][-4:]
    return " ".join(tail)[-600:] or "gflow lỗi không rõ lý do."


def run(args: list[str], log: Callable[[str], None] | None = None, timeout: int = 1800, exe_path: str = "",
        json_out: bool = True) -> tuple[int, dict | None, str]:
    """Chạy `gflow <args> --json`; log từng dòng tiến trình (stderr). Trả (mã thoát, JSON kết quả, stderr)."""
    if json_out:  # trước dấu "--" (sau nó là prompt, kể cả prompt bắt đầu bằng "-")
        cut = args.index("--") if "--" in args else len(args)
        args = [*args[:cut], "--json", *args[cut:]]
    cmd = [exe(exe_path), *args]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                         encoding="utf-8", errors="replace", creationflags=_NO_WINDOW, env=env())
    err_lines: list[str] = []
    out_parts: list[str] = []

    def pump():
        for line in p.stderr:
            line = line.strip()
            if line:
                err_lines.append(line)
                if log:
                    log("gflow: " + line[:200])

    readers = [threading.Thread(target=pump, daemon=True),
               threading.Thread(target=lambda: out_parts.append(p.stdout.read()), daemon=True)]
    for t in readers:
        t.start()
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        raise ProviderError(f"gflow quá thời gian ({timeout // 60} phút).")
    for t in readers:
        t.join(10)
    out = "".join(out_parts)
    return p.returncode, _last_json(out) if json_out else None, "\n".join(err_lines) or out


def profile_args(profile: str) -> list[str]:
    return ["--profile", profile] if profile.strip() else []


def project_args() -> list[str]:
    """Dùng lại một dự án Flow cho mọi clip/ảnh (lần đầu tự tạo dự án tên PROJECT_NAME) thay vì mỗi lượt một dự án."""
    from .config import get_setting

    project = str(get_setting("gflow.project", "") or "").strip()
    return ["--project", project] if project else ["--project-name", PROJECT_NAME]


def remember_project(res: dict | None) -> None:
    """Lưu project id Flow vừa tạo (lượt đầu) để các lượt sau vào cùng dự án."""
    from .config import get_setting, set_setting

    if res and res.get("project_id") and not str(get_setting("gflow.project", "") or "").strip():
        set_setting("gflow.project", str(res["project_id"]))


def check_login(exe_path: str = "", profile: str = "") -> tuple[bool, str]:
    """`gflow auth status`: hồ sơ đã có phiên đăng nhập Flow hợp lệ chưa (không mở trình duyệt, không tốn credit)."""
    code, _, text = run(["auth", "status", *profile_args(profile)], timeout=120, exe_path=exe_path, json_out=False)
    if code == 0:
        return True, ""
    if any(x in text for x in ("network problem", "ConnectError", "CERTIFICATE_VERIFY_FAILED")):
        return False, ("Không kiểm tra được phiên Flow do lỗi mạng (mạng công ty chặn / kiểm tra SSL?). Thử lại hoặc "
                       "dùng mạng khác. " + text[-200:])
    return False, ("Chưa đăng nhập Google cho gflow (hoặc phiên đã hết hạn): bấm 🔑 Mở cửa sổ đăng nhập, đăng nhập "
                   "tài khoản có gói Google AI rồi bấm Kết nối lại. " + text[-200:])


@functools.lru_cache(maxsize=4)
def models(exe_path: str = "") -> dict:
    """`gflow models --json` (gflow giữ bản chụp 24 giờ nên nhanh); {} nếu lỗi."""
    try:
        code, res, _ = run(["models"], timeout=120, exe_path=exe_path)
        return res if code == 0 and res else {}
    except Exception:
        return {}


def _retired(m: dict) -> bool:
    day = m.get("retires_on")
    return bool(day) and str(day) <= dt.date.today().isoformat()


def video_models(exe_path: str = "") -> dict[str, list[int]]:
    """{tên model cho --model: các độ dài (giây)} của model video còn dùng được."""
    out: dict[str, list[int]] = {}
    for m in ((models(exe_path).get("video") or {}).get("models") or []):
        if m.get("aliases") and not _retired(m):
            out[m["aliases"][0]] = [int(d) for d in m.get("durations") or []] or [8]
    return out or dict(VIDEO_FALLBACK)


def image_models(exe_path: str = "") -> list[str]:
    ims = [m for m in ((models(exe_path).get("image") or {}).get("models") or []) if m.get("aliases") and not _retired(m)]
    ims.sort(key=lambda m: not m.get("default"))
    return [m["aliases"][0] for m in ims] or list(IMAGE_FALLBACK)


def result_file(res: dict | None, want: Path) -> Path | None:
    """File gflow đã lưu: ưu tiên đường dẫn đã yêu cầu (--out-file), không thì local_path trong JSON."""
    if want.is_file() and want.stat().st_size > 0:
        return want
    paths = [(res or {}).get("local_path")] + [i.get("local_path") for i in (res or {}).get("images") or []]
    for p in paths:
        if p and Path(p).is_file():
            return Path(p)
    return None
