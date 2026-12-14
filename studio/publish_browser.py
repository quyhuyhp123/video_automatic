"""Đăng video bằng Microsoft Edge (Playwright) với hồ sơ riêng của app. Chạy ở tiến trình riêng:

    python -m studio.publish_browser '{"action": "upload"|"check", "platform": "youtube"|"tiktok", ...}'

In nhật ký từng dòng; dòng cuối là `RESULT {json}`. Giao diện YouTube Studio / TikTok Studio có thể đổi: mọi bộ chọn
nằm ở SEL bên dưới. Lỗi thì chụp màn hình vào shot_dir để dễ sửa.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

URLS = {"youtube_upload": "https://www.youtube.com/upload",
        "tiktok_upload": "https://www.tiktok.com/tiktokstudio/upload?from=upload",
        "tiktok_done": "tiktokstudio/content"}
SEL = {
    "file": 'input[type="file"]',
    # YouTube Studio
    "yt_title": "#title-textarea #textbox",
    "yt_desc": "#description-textarea #textbox",
    "yt_not_kids": 'tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]',
    "yt_more": "#toggle-button",
    "yt_altered": 'tp-yt-paper-radio-button[name="VIDEO_HAS_ALTERED_CONTENT_{}"]',
    "yt_next": "#next-button",
    "yt_privacy": 'tp-yt-paper-radio-button[name="{}"]',
    "yt_done": "#done-button",
    "yt_link": 'a[href*="youtu.be/"], a[href*="youtube.com/shorts/"]',
    "yt_error": "ytcp-uploads-dialog .error-area, #error-message",
    "yt_progress": "ytcp-video-upload-progress .progress-label, ytcp-uploads-dialog .progress-label",
    # TikTok Studio
    "tt_caption": 'div[contenteditable="true"]',
    "tt_post": 'button[data-e2e="post_video_button"]',
    "tt_modal_primary": 'div[role="dialog"] button.TUXButton--primary, .TUXModal button.TUXButton--primary',
    "tt_aigc": '[data-e2e="aigc_container"] input[type="checkbox"], [data-e2e="aigc_container"] [role="switch"]',
    "tt_more": '[data-e2e="advanced_settings_container"] [class*="more"], [data-e2e="advanced_settings_container"]',
}
UPLOAD_DONE = r"upload complete|checks complete|đã tải lên|tải lên xong|đã hoàn tất|đã kiểm tra xong"
YT_PRIVACY = {"public": "PUBLIC", "unlisted": "UNLISTED", "private": "PRIVATE"}


def log(msg: str) -> None:
    print(msg, flush=True)


def done(**res) -> None:
    print("RESULT " + json.dumps(res, ensure_ascii=False), flush=True)


class NeedLogin(Exception):
    pass


def launch(pw, profile: str, headless: bool):
    """Edge với hồ sơ riêng. Bỏ cờ --enable-automation để trang không hiện thanh 'đang bị điều khiển'."""
    try:
        return pw.chromium.launch_persistent_context(
            profile, channel="msedge", headless=headless, viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled", "--no-first-run"],
            ignore_default_args=["--enable-automation"])
    except Exception as e:
        if "user data directory is already in use" in str(e).lower() or "existing browser session" in str(e).lower():
            raise RuntimeError("Cửa sổ Edge đăng nhập của app vẫn đang mở: đóng nó rồi bấm lại.") from e
        raise


def _visible(page, sel: str, timeout: float = 0) -> bool:
    try:
        page.locator(sel).first.wait_for(state="visible", timeout=timeout * 1000 if timeout else 1)
        return True
    except Exception:
        return False


def _fill_box(page, sel: str, text: str) -> None:
    """Ô soạn thảo contenteditable: chọn hết, xoá, chèn chữ (insert_text gõ được tiếng Việt / emoji)."""
    box = page.locator(sel).first
    box.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    if text:
        page.keyboard.insert_text(text)


def _click_if(page, sel: str, timeout: float = 3) -> bool:
    if _visible(page, sel, timeout):
        page.locator(sel).first.click()
        return True
    return False


# ================================================================= YouTube Studio
def youtube_logged_in(page) -> bool:
    page.goto(URLS["youtube_upload"], wait_until="domcontentloaded", timeout=60000)
    for _ in range(30):
        if "accounts.google.com" in page.url or "ServiceLogin" in page.url:
            return False
        if "studio.youtube.com" in page.url:
            return True
        time.sleep(1)
    return "accounts.google.com" not in page.url


def youtube_upload(page, job: dict) -> dict:
    final = {"ok": False}

    def on_response(resp):  # gói cuối của phiên tải lên trả x-goog-upload-status: final
        try:
            if "upload.youtube.com" in resp.url and resp.headers.get("x-goog-upload-status") == "final":
                final["ok"] = True
        except Exception:
            pass

    page.on("response", on_response)
    if not youtube_logged_in(page):
        raise NeedLogin("Chưa đăng nhập YouTube trong hồ sơ của app.")
    log("YouTube: chọn file video...")
    page.locator(SEL["file"]).first.wait_for(state="attached", timeout=60000)
    page.locator(SEL["file"]).first.set_input_files(job["video"])
    if not _visible(page, SEL["yt_title"], 120):
        raise RuntimeError("Không thấy ô tiêu đề sau khi chọn file (YouTube có thể đã đổi giao diện).")
    time.sleep(1.5)
    log("YouTube: điền tiêu đề, mô tả...")
    _fill_box(page, SEL["yt_title"], job.get("title", ""))
    _fill_box(page, SEL["yt_desc"], job.get("description", ""))
    page.keyboard.press("Escape")  # đóng gợi ý hashtag nếu có
    if not _click_if(page, SEL["yt_not_kids"], 20):
        log("⚠️ Không thấy lựa chọn 'Không dành cho trẻ em': bỏ qua.")
    _click_if(page, SEL["yt_more"], 2)
    alt = SEL["yt_altered"].format("YES" if job.get("ai_label") else "NO")
    if not _click_if(page, alt, 3):
        log("(Không thấy mục 'Nội dung bị thay đổi / tổng hợp': bỏ qua.)")
    link = ""
    for step in range(3):  # Chi tiết → Thành phần video → Kiểm tra → Chế độ hiển thị
        btn = page.locator(SEL["yt_next"]).first
        btn.wait_for(state="visible", timeout=30000)
        for _ in range(60):
            if btn.get_attribute("aria-disabled") != "true" and btn.is_enabled():
                break
            time.sleep(1)
        btn.click()
        time.sleep(1.5)
    privacy = SEL["yt_privacy"].format(YT_PRIVACY.get(job.get("privacy") or "public", "PUBLIC"))
    if not _click_if(page, privacy, 30):
        raise RuntimeError("Không thấy lựa chọn chế độ hiển thị (YouTube có thể đã đổi giao diện).")
    try:
        link = page.locator(SEL["yt_link"]).first.get_attribute("href", timeout=10000) or ""
    except Exception:
        pass
    log("YouTube: chờ tải lên xong...")
    deadline = time.time() + 3000
    while not final["ok"] and time.time() < deadline:
        if _visible(page, SEL["yt_error"]):
            txt = page.locator(SEL["yt_error"]).first.inner_text().strip()
            if txt:
                raise RuntimeError(f"YouTube báo lỗi: {txt[:300]}")
        try:  # dự phòng: dòng tiến độ báo tải xong (không còn % đang tải)
            label = page.locator(SEL["yt_progress"]).first.inner_text(timeout=500)
            if "%" not in label and re.search(UPLOAD_DONE, label, re.I):
                break
        except Exception:
            pass
        time.sleep(2)
    else:
        if not final["ok"]:
            raise RuntimeError("Quá thời gian chờ tải lên.")
    btn = page.locator(SEL["yt_done"]).first
    for _ in range(60):
        if btn.get_attribute("aria-disabled") != "true" and btn.is_enabled():
            break
        time.sleep(1)
    btn.click()
    log("YouTube: đã bấm Lưu / Đăng.")
    time.sleep(6)
    return {"url": link, "privacy": job.get("privacy") or "public"}


# ================================================================= TikTok Studio
def tiktok_logged_in(page) -> bool:
    page.goto(URLS["tiktok_upload"], wait_until="domcontentloaded", timeout=60000)
    for _ in range(30):
        if "/login" in page.url:
            return False
        if page.locator(SEL["file"]).count():
            return True
        time.sleep(1)
    return "/login" not in page.url and page.locator(SEL["file"]).count() > 0


def _tt_type_caption(page, text: str) -> None:
    """Gõ chú thích: chữ thường chèn thẳng; hashtag gõ từng ký tự để TikTok nhận là hashtag, rồi Escape đóng gợi ý."""
    _fill_box(page, SEL["tt_caption"], "")
    for part in re.split(r"(#\w+)", text):
        if not part:
            continue
        if part.startswith("#"):
            page.keyboard.type(part, delay=60)
            time.sleep(1.2)
            page.keyboard.press("Escape")
        else:
            page.keyboard.insert_text(part)


def tiktok_upload(page, job: dict) -> dict:
    if not tiktok_logged_in(page):
        raise NeedLogin("Chưa đăng nhập TikTok trong hồ sơ của app.")
    log("TikTok: chọn file video...")
    page.locator(SEL["file"]).first.set_input_files(job["video"])
    if not _visible(page, SEL["tt_caption"], 120):
        raise RuntimeError("Không thấy ô chú thích sau khi chọn file (TikTok có thể đã đổi giao diện).")
    time.sleep(2)
    log("TikTok: điền chú thích + hashtag...")
    _tt_type_caption(page, job.get("caption", ""))
    if job.get("ai_label"):
        _click_if(page, SEL["tt_more"], 2)
        sw = page.locator(SEL["tt_aigc"]).first
        try:
            if sw.count() and not (sw.is_checked() if sw.get_attribute("type") == "checkbox"
                                   else sw.get_attribute("aria-checked") == "true"):
                sw.click()
                time.sleep(1)
                _click_if(page, SEL["tt_modal_primary"], 3)  # hộp xác nhận bật nhãn AI
        except Exception:
            log("(Không bật được nhãn 'Nội dung do AI tạo': bỏ qua.)")
    log("TikTok: chờ tải lên xong...")
    btn = page.locator(SEL["tt_post"]).first
    btn.wait_for(state="visible", timeout=60000)
    deadline = time.time() + 3000
    while time.time() < deadline:
        if btn.is_enabled() and btn.get_attribute("aria-disabled") != "true" and btn.get_attribute("data-disabled") != "true":
            break
        time.sleep(2)
    else:
        raise RuntimeError("Quá thời gian chờ tải lên.")
    time.sleep(1)
    btn.click()
    log("TikTok: đã bấm Đăng.")
    for _ in range(90):  # có thể hiện hộp "Vẫn đăng?" khi kiểm tra nội dung chưa xong
        if URLS["tiktok_done"] in page.url:
            break
        _click_if(page, SEL["tt_modal_primary"], 1)
        time.sleep(1)
    else:
        raise RuntimeError("Đã bấm Đăng nhưng TikTok chưa chuyển sang trang quản lý bài: kiểm tra trong TikTok Studio.")
    return {"url": "https://www.tiktok.com/tiktokstudio/content", "privacy": "public"}


# ================================================================= chạy
def main(job: dict) -> None:
    from playwright.sync_api import sync_playwright

    platform = job["platform"]
    check = job.get("action") == "check"
    with sync_playwright() as pw:
        ctx = launch(pw, job["profile"], headless=check or bool(job.get("headless")))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            if check:
                ok = youtube_logged_in(page) if platform == "youtube" else tiktok_logged_in(page)
                log(("✅ Đã đăng nhập " if ok else "⚪ Chưa đăng nhập ") + platform)
                done(ok=True, logged_in=ok)
                return
            res = youtube_upload(page, job) if platform == "youtube" else tiktok_upload(page, job)
            done(ok=True, **res)
        except NeedLogin as e:
            done(ok=False, error=f"{e} Bấm 🔑 Đăng nhập ở tab 5, đăng nhập xong đóng cửa sổ Edge đó rồi thử lại.")
        except Exception as e:
            shot = ""
            if job.get("shot_dir"):
                try:
                    Path(job["shot_dir"]).mkdir(parents=True, exist_ok=True)
                    shot = str(Path(job["shot_dir"]) / f"loi_dang_{platform}_{time.strftime('%Y%m%d_%H%M%S')}.png")
                    page.screenshot(path=shot, full_page=True)
                except Exception:
                    shot = ""
            done(ok=False, error=f"{e}" + (f" (ảnh chụp màn hình: {shot})" if shot else ""), screenshot=shot)
        finally:
            ctx.close()


if __name__ == "__main__":
    try:
        main(json.loads(sys.argv[1]))
    except Exception as e:  # lỗi trước khi mở được trình duyệt
        done(ok=False, error=str(e))
