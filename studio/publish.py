"""Đăng video đã xuất lên YouTube / TikTok (tab 5).

Hai cách, chọn riêng cho từng nền tảng:
- "browser": điều khiển Microsoft Edge bằng một hồ sơ riêng của app (thư mục .publish_browser). Đăng nhập một lần
  bằng tay; mỗi lần đăng app mở trang tải lên, điền tiêu đề / mô tả / hashtag rồi bấm Đăng như người dùng. Không cần
  duyệt ứng dụng, video đăng công khai được ngay. Chạy ở tiến trình riêng (studio.publish_browser).
- "api": API chính thức (YouTube Data API v3, TikTok Content Posting API). Cần tự tạo ứng dụng; video bị khoá ở chế độ
  riêng tư cho tới khi ứng dụng qua vòng duyệt (audit) của Google / TikTok.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from . import config
from .base import ProviderError

Log = Callable[[str], None]

PLATFORMS = {"youtube": "YouTube", "tiktok": "TikTok"}
M_BROWSER, M_API = "browser", "api"
METHODS = {M_BROWSER: "🌐 Trình duyệt (đăng nhập 1 lần)", M_API: "🔑 API chính thức"}
PRIVACY = {"public": "Công khai", "unlisted": "Không công khai (ai có link mới xem)", "private": "Riêng tư"}
TIKTOK_PRIVACY = {"public": "PUBLIC_TO_EVERYONE", "friends": "MUTUAL_FOLLOW_FRIENDS", "private": "SELF_ONLY"}

YT_TITLE_MAX, YT_DESC_MAX, YT_TAGS_MAX, TT_CAPTION_MAX = 100, 5000, 500, 2200

PROFILE_DIR = config.ROOT / ".publish_browser"  # hồ sơ Edge riêng: cookie đăng nhập YouTube / TikTok
YT_CLIENT_FILE = config.ROOT / ".youtube_client.json"  # OAuth client (Desktop app) tải từ Google Cloud Console
YT_TOKEN_FILE = config.ROOT / ".youtube_token.json"
TT_TOKEN_FILE = config.ROOT / ".tiktok_token.json"
TT_KEY, TT_SECRET = "TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"  # trong .env
TT_PORT = 3455
TT_REDIRECT = f"http://127.0.0.1:{TT_PORT}/callback/"  # khai báo đúng chuỗi này trong Login Kit (Desktop)
YT_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
TT_SCOPES = "user.info.basic,video.publish"
LOGIN_URLS = {"youtube": "https://studio.youtube.com/", "tiktok": "https://www.tiktok.com/login"}


# ================================================================= nội dung đăng
def parse_tags(text: str | list) -> list[str]:
    """'#meo #cho, hai huoc' → ['meo', 'cho', 'hai', 'huoc']: bỏ dấu #, bỏ ký tự không hợp lệ, bỏ trùng."""
    words = text if isinstance(text, list) else re.split(r"[\s,;]+", text or "")
    out = []
    for w in words:
        w = re.sub(r"[^\w]", "", str(w).strip().lstrip("#"))  # \w gồm chữ có dấu, số, gạch dưới
        if w and w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out


def hashtag_line(tags: list[str]) -> str:
    return " ".join(f"#{t}" for t in tags)


def youtube_meta(meta: dict) -> dict:
    """Tiêu đề ≤100 ký tự (YouTube cấm < >), mô tả kèm hashtag ở cuối, tags (không có #) tổng ≤500 ký tự."""
    title = re.sub(r"[<>]", "", meta.get("title") or "").strip()[:YT_TITLE_MAX] or "Video"
    tags = parse_tags(meta.get("hashtags") or [])
    desc = re.sub(r"[<>]", "", meta.get("description") or "").strip()
    line = hashtag_line(tags)
    if line and line not in desc:
        desc = f"{desc}\n\n{line}".strip()
    keep, total = [], 0
    for t in tags:
        total += len(t) + (3 if " " in t else 1)  # YouTube tính cả dấu phẩy, tag có dấu cách thêm ngoặc kép
        if total > YT_TAGS_MAX:
            break
        keep.append(t)
    return {"title": title, "description": desc[:YT_DESC_MAX], "tags": keep}


def tiktok_caption(meta: dict) -> str:
    """Chú thích TikTok = câu mở đầu (hoặc tiêu đề) + hashtag, tối đa 2200 ký tự."""
    head = (meta.get("caption") or meta.get("title") or "").strip()
    line = hashtag_line(parse_tags(meta.get("hashtags") or []))
    text = head if not line or line in head else f"{head}\n{line}".strip()
    return text[:TT_CAPTION_MAX]


def suggest_meta(llm, title: str, topic: str, narration: list[str], lang_name: str, portrait: bool) -> dict:
    """Nhờ LLM gợi ý tiêu đề, mô tả, câu mở đầu TikTok và hashtag theo kịch bản."""
    from .llm import complete_json

    script = "\n".join(f"- {t}" for t in narration if t)[:6000]
    prompt = (
        f"You write upload metadata for a short video. Write everything in {lang_name}.\n"
        f"Video title draft: {title or '(none)'}\nTopic: {topic or '(none)'}\n"
        f"Format: {'vertical 9:16 (YouTube Shorts / TikTok)' if portrait else 'horizontal 16:9'}\n"
        f"Narration by scene:\n{script or '(no narration)'}\n\n"
        "Return ONLY JSON: {\"title\": catchy YouTube title, at most 70 characters, no hashtags, no clickbait lies, "
        "\"description\": 2-4 sentences for YouTube describing the video, no hashtags, "
        "\"caption\": one short hook sentence for TikTok (at most 120 characters, may use 1 emoji), "
        "\"hashtags\": 5-8 relevant hashtags without '#', no spaces, mix of popular and specific}"
    )
    data = complete_json(llm, prompt)
    if not isinstance(data, dict):
        raise ProviderError("Mô hình không trả về đúng định dạng.")
    return {"title": str(data.get("title") or "").strip()[:YT_TITLE_MAX],
            "description": str(data.get("description") or "").strip(),
            "caption": str(data.get("caption") or "").strip(),
            "hashtags": hashtag_line(parse_tags(data.get("hashtags") or []))}


# ================================================================= 🌐 trình duyệt (Edge, hồ sơ riêng)
def edge_exe() -> str | None:
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(p).exists():
            return p
    return None


def browser_status() -> tuple[bool, str]:
    import importlib.util

    if not importlib.util.find_spec("playwright"):
        return False, "Chưa cài Playwright: chạy `.venv\\Scripts\\pip install playwright` rồi mở lại app."
    if not edge_exe():
        return False, "Không tìm thấy Microsoft Edge trên máy này."
    return True, "Edge + Playwright sẵn sàng"


def open_login(platform: str) -> None:
    """Mở Edge thường (không điều khiển tự động: Google không cho đăng nhập trong trình duyệt bị điều khiển) bằng hồ
    sơ riêng của app. Đăng nhập xong thì ĐÓNG cửa sổ đó: hồ sơ đang mở thì app không dùng được để đăng."""
    exe = edge_exe()
    if not exe:
        raise ProviderError("Không tìm thấy Microsoft Edge.")
    PROFILE_DIR.mkdir(exist_ok=True)
    subprocess.Popen([exe, f"--user-data-dir={PROFILE_DIR}", "--no-first-run", "--no-default-browser-check",
                      "--new-window", LOGIN_URLS[platform]])


def _run_browser(job: dict, log: Log, timeout: int) -> dict:
    """Chạy studio.publish_browser ở tiến trình riêng (Playwright không chạy trong luồng của Streamlit), chuyển từng
    dòng nhật ký ra giao diện, đọc dòng RESULT cuối."""
    import os

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "studio.publish_browser", json.dumps(job, ensure_ascii=False)],
                            cwd=str(config.ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                            text=True, encoding="utf-8", errors="replace")
    result: dict = {}
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if line.startswith("RESULT "):
                try:
                    result = json.loads(line[7:])
                except json.JSONDecodeError:
                    pass
            elif line:
                log(line)
        proc.wait()
    finally:
        timer.cancel()
    if not result:
        raise ProviderError(f"Trình duyệt dừng mà không báo kết quả (mã {proc.returncode}).")
    if not result.get("ok"):
        raise ProviderError(result.get("error") or "Đăng không thành công.")
    return result


def browser_check(platform: str, log: Log) -> bool:
    """Mở ẩn trang tải lên xem hồ sơ đã đăng nhập chưa."""
    try:
        return bool(_run_browser({"action": "check", "platform": platform, "profile": str(PROFILE_DIR)}, log,
                                 timeout=120).get("logged_in"))
    except ProviderError as e:
        log(str(e))
        return False


def browser_upload(platform: str, video: Path, meta: dict, opts: dict, log: Log, shot_dir: Path) -> dict:
    job = {"action": "upload", "platform": platform, "profile": str(PROFILE_DIR), "video": str(video),
           "shot_dir": str(shot_dir), **opts}
    if platform == "youtube":
        job.update(youtube_meta(meta))
    else:
        job["caption"] = tiktok_caption(meta)
    return _run_browser(job, log, timeout=3600)


# ================================================================= 🔑 YouTube Data API v3
def yt_status() -> tuple[bool, str]:
    if not YT_CLIENT_FILE.exists():
        return False, "Chưa có file OAuth client của Google Cloud"
    if not YT_TOKEN_FILE.exists():
        return False, "Chưa đăng nhập tài khoản YouTube"
    return True, "Đã đăng nhập YouTube (API)"


def yt_save_client(raw: bytes) -> None:
    data = json.loads(raw.decode("utf-8"))
    if "installed" not in data:
        raise ProviderError("File không đúng loại: cần OAuth client kiểu **Desktop app** (khoá \"installed\").")
    YT_CLIENT_FILE.write_text(json.dumps(data), encoding="utf-8")
    YT_TOKEN_FILE.unlink(missing_ok=True)


def yt_connect() -> None:
    """Mở trình duyệt mặc định để cấp quyền tải video lên kênh; lưu token (tự làm mới về sau)."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(YT_CLIENT_FILE), YT_SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=300,
                                  authorization_prompt_message="", success_message="Đã cấp quyền. Quay lại Video Auto Studio.")
    if not creds:
        raise ProviderError("Hết thời gian chờ cấp quyền.")
    YT_TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")


def _yt_creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not YT_TOKEN_FILE.exists():
        raise ProviderError("Chưa đăng nhập YouTube (API).")
    creds = Credentials.from_authorized_user_file(str(YT_TOKEN_FILE), YT_SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except Exception as e:
            raise ProviderError(f"Token YouTube hết hạn, đăng nhập lại ({e}). Nếu ứng dụng Google Cloud đang ở chế độ "
                                "Testing thì token chỉ sống 7 ngày: chuyển sang In production.")
        YT_TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


def yt_upload(video: Path, meta: dict, opts: dict, log: Log, session=None) -> dict:
    """Tải lên kiểu resumable (từng đoạn 8 MB, lỗi mạng thì hỏi máy chủ đã nhận tới đâu rồi gửi tiếp)."""
    if session is None:
        from google.auth.transport.requests import AuthorizedSession
        session = AuthorizedSession(_yt_creds())
    m = youtube_meta(meta)
    size = video.stat().st_size
    body = {"snippet": {"title": m["title"], "description": m["description"], "tags": m["tags"],
                        "categoryId": str(opts.get("category") or "22")},
            "status": {"privacyStatus": opts.get("privacy") or "public", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": bool(opts.get("ai_label"))}}
    r = session.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                     json=body, headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
    if r.status_code >= 300 or "Location" not in r.headers:
        raise ProviderError(f"YouTube từ chối ({r.status_code}): {r.text[:400]}")
    url, chunk, pos, fails = r.headers["Location"], 8 * 1024 * 1024, 0, 0
    with open(video, "rb") as f:
        while True:
            f.seek(pos)
            data = f.read(chunk)
            end = pos + len(data) - 1
            try:
                r = session.put(url, data=data, headers={"Content-Range": f"bytes {pos}-{end}/{size}"})
            except requests.RequestException as e:
                r, err = None, str(e)
            if r is not None and r.status_code in (200, 201):
                vid = r.json().get("id", "")
                log("YouTube: tải lên xong.")
                return {"url": f"https://youtu.be/{vid}" if vid else "", "id": vid}
            if r is not None and r.status_code == 308:
                rng = r.headers.get("Range", "")
                pos = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
                fails = 0
                log(f"YouTube: đã gửi {pos * 100 // size}%")
                continue
            if r is not None and r.status_code < 500 and r.status_code != 429:
                raise ProviderError(f"YouTube lỗi {r.status_code}: {r.text[:400]}")
            fails += 1
            if fails > 5:
                raise ProviderError(f"YouTube: mạng lỗi liên tục ({err if r is None else r.status_code}).")
            time.sleep(2 ** fails)
            q = session.put(url, data=b"", headers={"Content-Range": f"bytes */{size}"})  # hỏi đã nhận tới đâu
            rng = q.headers.get("Range", "") if q.status_code == 308 else ""
            pos = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0


# ================================================================= 🔑 TikTok Content Posting API (Direct Post)
TT_API = "https://open.tiktokapis.com/v2"


def tt_status() -> tuple[bool, str]:
    if not (config.get_key(TT_KEY) and config.get_key(TT_SECRET)):
        return False, "Chưa nhập Client key / Client secret"
    if not TT_TOKEN_FILE.exists():
        return False, "Chưa đăng nhập tài khoản TikTok"
    return True, "Đã đăng nhập TikTok (API)"


def pkce_pair() -> tuple[str, str]:
    """TikTok Desktop: code_challenge = SHA256 của verifier, mã HEX (khác chuẩn base64url)."""
    verifier = secrets.token_urlsafe(48)[:64]
    return verifier, hashlib.sha256(verifier.encode()).hexdigest()


def _tt_save(tok: dict) -> dict:
    if "access_token" not in tok:
        raise ProviderError(f"TikTok không cấp token: {tok.get('error_description') or tok}")
    now = time.time()
    tok["expires_at"] = now + int(tok.get("expires_in", 0)) - 120
    tok["refresh_expires_at"] = now + int(tok.get("refresh_expires_in", 0))
    TT_TOKEN_FILE.write_text(json.dumps(tok), encoding="utf-8")
    return tok


def tt_connect(timeout: int = 300) -> None:
    """Đăng nhập TikTok (Login Kit for Desktop, PKCE): mở trình duyệt, chờ TikTok gọi về 127.0.0.1:3455/callback/."""
    key, secret = config.get_key(TT_KEY), config.get_key(TT_SECRET)
    if not (key and secret):
        raise ProviderError("Nhập Client key và Client secret trước.")
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = parse_qs(urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got.update({k: v[0] for k, v in q.items()})
            ok = "code" in got
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<h3>" + ("Đã cấp quyền. Quay lại Video Auto Studio." if ok else
                                        "Không nhận được mã cấp quyền.") + "</h3>").encode("utf-8"))

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", TT_PORT), Handler)
    srv.timeout = 1
    webbrowser.open("https://www.tiktok.com/v2/auth/authorize/?" + urlencode({
        "client_key": key, "scope": TT_SCOPES, "response_type": "code", "redirect_uri": TT_REDIRECT, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"}))
    deadline = time.time() + timeout
    try:
        while not got and time.time() < deadline:
            srv.handle_request()
    finally:
        srv.server_close()
    if "code" not in got:
        raise ProviderError(f"Không nhận được mã từ TikTok: {got.get('error_description') or got.get('error') or 'hết giờ'}")
    r = requests.post(f"{TT_API}/oauth/token/", timeout=60, data={
        "client_key": key, "client_secret": secret, "code": got["code"], "grant_type": "authorization_code",
        "redirect_uri": TT_REDIRECT, "code_verifier": verifier})
    _tt_save(r.json())


def _tt_token() -> str:
    try:
        tok = json.loads(TT_TOKEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        raise ProviderError("Chưa đăng nhập TikTok (API).")
    if time.time() < tok.get("expires_at", 0):
        return tok["access_token"]
    r = requests.post(f"{TT_API}/oauth/token/", timeout=60, data={
        "client_key": config.get_key(TT_KEY), "client_secret": config.get_key(TT_SECRET),
        "grant_type": "refresh_token", "refresh_token": tok.get("refresh_token", "")})
    try:
        return _tt_save(r.json())["access_token"]
    except ProviderError as e:
        raise ProviderError(f"Token TikTok hết hạn, đăng nhập lại. {e}")


def _tt_call(path: str, body: dict, token: str) -> dict:
    r = requests.post(f"{TT_API}{path}", json=body, timeout=60,
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"})
    try:
        data = r.json()
    except ValueError:
        raise ProviderError(f"TikTok lỗi {r.status_code}: {r.text[:300]}")
    err = data.get("error") or {}
    if err.get("code") not in (None, "", "ok"):
        hint = (" Ứng dụng chưa qua audit: tài khoản TikTok phải để chế độ riêng tư và video chỉ đăng được ở chế độ "
                "Chỉ mình tôi." if "unaudited" in str(err.get("code")) else "")
        raise ProviderError(f"TikTok: {err.get('code')} {err.get('message', '')}{hint}")
    return data.get("data") or {}


def tt_creator() -> dict:
    """Tên tài khoản + các chế độ riêng tư được phép (bắt buộc gọi trước khi đăng)."""
    return _tt_call("/post/publish/creator_info/query/", {}, _tt_token())


def tt_chunks(size: int, chunk: int = 10 * 1024 * 1024) -> tuple[int, int]:
    """Luật chia đoạn của TikTok: đoạn 5–64 MB, đoạn cuối gộp phần dư (≤128 MB); file < 5 MB gửi một lần."""
    if size < 5 * 1024 * 1024:
        return size, 1
    return chunk, max(1, size // chunk)


def tt_upload(video: Path, meta: dict, opts: dict, log: Log) -> dict:
    token = _tt_token()
    info = _tt_call("/post/publish/creator_info/query/", {}, token)
    allowed = info.get("privacy_level_options") or ["SELF_ONLY"]
    want = TIKTOK_PRIVACY.get(opts.get("privacy") or "public", "PUBLIC_TO_EVERYONE")
    privacy = want if want in allowed else ("SELF_ONLY" if "SELF_ONLY" in allowed else allowed[0])
    if privacy != want:
        log(f"TikTok chỉ cho phép {', '.join(allowed)} với ứng dụng / tài khoản này → đăng ở chế độ {privacy}.")
    size = video.stat().st_size
    chunk, count = tt_chunks(size)
    data = _tt_call("/post/publish/video/init/", {
        "post_info": {"title": tiktok_caption(meta), "privacy_level": privacy,
                      "disable_duet": False, "disable_comment": False, "disable_stitch": False,
                      "video_cover_timestamp_ms": 1000, "is_aigc": bool(opts.get("ai_label"))},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                        "total_chunk_count": count}}, token)
    pid, url = data.get("publish_id", ""), data.get("upload_url", "")
    if not url:
        raise ProviderError(f"TikTok không trả link tải lên: {data}")
    with open(video, "rb") as f:
        for k in range(count):
            start = k * chunk
            length = size - start if k == count - 1 else chunk
            f.seek(start)
            r = requests.put(url, data=f.read(length), timeout=600, headers={
                "Content-Type": "video/mp4", "Content-Length": str(length),
                "Content-Range": f"bytes {start}-{start + length - 1}/{size}"})
            if r.status_code not in (200, 201, 206):
                raise ProviderError(f"TikTok từ chối đoạn {k + 1}/{count} ({r.status_code}): {r.text[:300]}")
            log(f"TikTok: đã gửi {k + 1}/{count} đoạn")
    deadline = time.time() + 900
    while time.time() < deadline:
        st = _tt_call("/post/publish/status/fetch/", {"publish_id": pid}, token)
        s = st.get("status", "")
        if s == "PUBLISH_COMPLETE":
            ids = st.get("publicaly_available_post_id") or []
            user = info.get("creator_username", "")
            link = f"https://www.tiktok.com/@{user}/video/{ids[0]}" if ids and user else ""
            log("TikTok: đã đăng.")
            return {"url": link, "id": pid, "privacy": privacy}
        if s == "FAILED":
            raise ProviderError(f"TikTok xử lý video thất bại: {st.get('fail_reason', '')}")
        log(f"TikTok: {s or 'đang xử lý'}...")
        time.sleep(5)
    return {"url": "", "id": pid, "privacy": privacy, "note": "TikTok vẫn đang xử lý, kiểm tra lại trong app TikTok."}


# ================================================================= đăng (1 click)
def publish(platform: str, method: str, video: Path, meta: dict, opts: dict, log: Log, shot_dir: Path) -> dict:
    if not video.exists():
        raise ProviderError(f"Không thấy file video: {video}")
    if method == M_BROWSER:
        return browser_upload(platform, video, meta, opts, log, shot_dir)
    if platform == "youtube":
        return yt_upload(video, meta, opts, log)
    return tt_upload(video, meta, opts, log)


def method_status(platform: str, method: str) -> tuple[bool, str]:
    if method == M_BROWSER:
        ok, msg = browser_status()
        if not ok:
            return ok, msg
        logged = config.get_setting(f"publish_login_{platform}")
        return True, ("Đã đăng nhập (kiểm tra lúc " + logged + ")" if logged else
                      "Chưa kiểm tra đăng nhập: bấm 🔑 Đăng nhập, xong bấm 🔍 Kiểm tra")
    return yt_status() if platform == "youtube" else tt_status()
