"""Video Auto Studio: chủ đề → kịch bản (LLM) → video từng cảnh → giọng đọc + phụ đề nhiều ngôn ngữ → MP4.

Chạy:  run.bat   (hoặc .venv\\Scripts\\streamlit run app.py)
"""
from __future__ import annotations

import functools
import hashlib
import itertools
import importlib.util
import json
import os
import queue
import random
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import pandas as pd
import streamlit as st

from studio import config, director, gflow, media, qa
from studio.base import Provider, ProviderError, is_quota_error
from studio.llm import CLI_ENV, LEVEL_LABEL, LLM_GROUPS, LLM_PROVIDERS, CLIProvider, split_level
from studio.project import Project, active_shots, list_projects
from studio.render import SUBS_BURN, SUBS_NONE, SUBS_SOFT, output_fps, render_language
from studio.script import MAX_SHOTS, generate_script, parse_sfx, shots_per_scene, translate
from studio.image import (IMAGE_PROVIDERS, CLIImage, cast_text, character_portrait_prompt, character_sheet_prompt, end_visual,
                          endframe_prompt, keyframe_prompt)
from studio.styles import (RANDOM_MODES, STYLES, build_prompt, estimate_tokens, is_long_prompt_model, open_model_prompt,
                           pick_random, prompt_budget)
from studio import reference as refm
from studio import interp, publish, upscale
from studio.tts import LANGUAGES, TTS_PROVIDERS, synth_scene
from studio.video import (CLIP_CHOICES, VIDEO_PROVIDERS, audio_capable, clip_seconds, fit_duration, make_clip,
                          plan_parts)

st.set_page_config(page_title="Video Auto Studio", page_icon="🎬", layout="wide")
st.markdown("""<style>
.badge{display:inline-block;padding:3px 12px;border-radius:999px;font-weight:600;font-size:0.85rem;color:#fff}
.ok{background:#16a34a}.bad{background:#dc2626}.idle{background:#9ca3af}
</style>""", unsafe_allow_html=True)

LLM = {p.pid: p for p in LLM_PROVIDERS}
VIDEO = {p.pid: p for p in VIDEO_PROVIDERS}
TTS = {p.pid: p for p in TTS_PROVIDERS}
IMG = {p.pid: p for p in IMAGE_PROVIDERS}
FREE = {"demo", "edge", "motion", "demo_img"}  # không cần key
if importlib.util.find_spec("piper_tts"):  # giọng offline: chỉ cần đã cài thư viện, không nạp lúc mở app
    FREE.add("piper")
MODEL_PREFS = {  # model mặc định gợi ý sau khi kết nối (nếu có trong danh sách)
    "anthropic_api": ["sonnet", "opus"], "openai_api": ["gpt-5", "gpt-4.1", "gpt-4o"],
    "gemini_api": ["flash", "pro"], "fal": ["kling-video/v3/standard/text-to-video", "kling", "seedance", "veo3.1/fast"],
    "veo": ["fast", "veo"], "omni": ["gemini-omni-1.2-flash", "omni"], "sora": ["sora-2"], "gemini_tts": ["flash", "tts"],
    "gemini_img": ["flash-image", "image"], "fal_img": ["nano-banana/edit", "/edit"], "openai_img": ["gpt-image"],
    "colab": ["ltx-video-i2v", "ltx-video"],  # Colab: giữ model cũ (T4 miễn phí RAM 12.7 GB không chạy được Wan 14B)
    "local": ["wan2.2-i2v-a14b-480p", "hunyuanvideo1.5", "ltx-video-i2v", "ltx-video"],
    "colab_img": ["flux-schnell", "sdxl"],
    "local_img": ["flux2-klein-4b", "z-image-turbo", "flux-schnell", "sdxl"],
    "agy_img": ["neon-low", "flash", "-low"], "agy_cli": ["neon-high", "pro-high", "neon"],
    "gflow": ["omni-1.2-flash", "veo-lite"], "gflow_img": ["nano2"],
}
# tự chạy trên GPU của mình hoặc dùng gói đăng ký sẵn có (Antigravity, ChatGPT Plus): không tính phí theo ảnh
CLI_IMG = ("agy_img", "codex_img")  # vẽ bằng CLI theo gói (Antigravity, Codex)
PLAN_IMG = (*CLI_IMG, "gflow_img")  # vẽ theo gói đăng ký, nhận nhiều ảnh mẫu (thêm Google Flow qua gflow-cli)
COST_FREE = FREE | {"colab", "local", "colab_img", "local_img", "gflow", *PLAN_IMG}  # gflow: credit Flow của gói
# vẽ theo nhiều ảnh mẫu cùng lúc (thứ tự ưu tiên)
MULTI_REF_IMG = (*PLAN_IMG, "gemini_img", "fal_img", "openai_img")
LINKED = {"colab": "colab_img", "colab_img": "colab", "local": "local_img", "local_img": "local"}  # chung 1 worker
TWINS = {**LINKED, "gflow": "gflow_img", "gflow_img": "gflow"}  # kết nối một mục thì kiểm tra luôn mục còn lại
I2V_HINTS = ("image-to-video", "i2v", "img2vid", "image2video", "reference-to-video", "flf2v")


# ================================================================= tiện ích chung
def conn(pid: str) -> dict:
    return config.load_connections().get(pid, {})


def is_ok(pid: str) -> bool:
    return pid in FREE or bool(conn(pid).get("ok"))


def badge(pid: str) -> str:
    c = conn(pid)
    if pid in FREE - {"edge"}:
        return '<span class="badge ok">Không cần key</span>'
    if not c:
        return '<span class="badge idle">Chưa kết nối</span>'
    return '<span class="badge ok">Connect success</span>' if c["ok"] else '<span class="badge bad">Not connected</span>'


def label_with_status(p: Provider) -> str:
    return ("✅ " if is_ok(p.pid) else "⚪ ") + p.label


def pick_folder(title: str, initial: str = "") -> str:
    """Hộp thoại chọn thư mục của Windows (app chạy trên chính máy này). Chạy tkinter ở tiến trình riêng để không
    đụng luồng của Streamlit. Trả '' nếu bấm Huỷ hoặc không mở được."""
    code = ("import sys, tkinter as tk; from tkinter import filedialog; r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); p = filedialog.askdirectory(title=sys.argv[1], "
            "initialdir=sys.argv[2] or None, mustexist=True); r.destroy(); sys.stdout.write(p or '')")
    try:
        r = subprocess.run([sys.executable, "-c", code, title, initial], capture_output=True, text=True,
                           encoding="utf-8", timeout=900)
        return str(Path(r.stdout.strip())) if r.stdout.strip() else ""
    except Exception:
        return ""


def open_in_explorer(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.startfile(str(path))  # Windows
    except AttributeError:
        subprocess.Popen(["xdg-open", str(path)])


def pick_default(pid: str, models: list[str]) -> str:
    for pref in MODEL_PREFS.get(pid, []):
        for m in models:
            if pref in m:
                return m
    return models[0] if models else ""


def upgrade_model(pid: str, models: list[str], old_models: list[str]) -> None:
    """Sau khi kết nối: chưa chọn model → chọn model gợi ý. Model gợi ý tốt hơn vừa MỚI xuất hiện (vd worker bản
    mới có flux-schnell) → chuyển sang nó; model người dùng tự chọn mà vẫn còn thì giữ nguyên."""
    cur, best = config.get_setting(f"{pid}.model"), pick_default(pid, models)
    if not cur or (best and old_models and best not in old_models and best != cur):
        config.set_setting(f"{pid}.model", best)


def cli_of(p: Provider) -> CLIProvider | None:
    """CLI đứng sau một nguồn (mục Viết kịch bản là chính CLI; mục vẽ ảnh bằng CLI dùng CLI đã đăng nhập)."""
    if isinstance(p, CLIProvider):
        return p
    return p._p() if isinstance(p, CLIImage) else None


def level_selector(p: Provider, cli: CLIProvider, key: str, models: list[str]) -> str:
    """Chọn dòng model (agy: Neon / Hydrogen / Carbon...; Codex: GPT-6.2-Sol, 6.1, 6, 5.6...) rồi chọn mức suy nghĩ
    (Low … XHigh). agy ghi mức vào tên model (gemini-4-neon-high); Codex lưu mức riêng ở cài đặt 'effort'."""
    current = p.setting("model")
    if cli.kind == "agy":
        fam, lvl = split_level(current)
    else:
        fam, lvl = current, p.setting("effort") or getattr(p, "effort", "")
    is_img = isinstance(p, CLIImage)
    fams = [f for f in cli.families(models) if f]
    options = list(dict.fromkeys([fam, "", *fams])) + ["✏️ Tự nhập..."]
    c1, c2 = st.columns([3, 2])
    choice = c1.selectbox("Model", options, index=0, key=f"{key}_fam",
                          format_func=lambda o: cli.family_label(o) if o else "(mặc định của CLI)")
    if choice == "✏️ Tự nhập...":
        choice = c1.text_input("Tên model", value=current, key=f"{key}_txt").strip()
        if cli.kind == "agy":  # tên tự nhập đã gồm mức (vd gemini-4-neon-high)
            if choice != current:
                config.set_setting(f"{p.pid}.model", choice)
            return choice
    levels = cli.model_levels(models, choice) if choice or cli.kind == "codex" else []
    if cli.kind == "codex" and not is_img:
        levels = ["", *levels]  # "" = theo config.toml của Codex
    if levels:
        want = lvl if lvl in levels else ("low" if is_img and "low" in levels else
                                          "high" if "high" in levels and cli.kind == "agy" else levels[0])
        level = c2.selectbox("Mức suy nghĩ", levels, index=levels.index(want), key=f"{key}_lvl_{choice}",
                             format_func=lambda x: LEVEL_LABEL.get(x, x) if x else "(mặc định của CLI)",
                             help="Low: nhanh, tốn ít hạn mức. High/XHigh: suy nghĩ kỹ hơn, chậm hơn. "
                                  + ("Vẽ ảnh nên để Low (ảnh do công cụ vẽ ảnh làm)." if is_img else
                                     "Viết kịch bản / đạo diễn nên để High."))
    else:
        level = ""
    if cli.kind == "agy":
        model = f"{choice}-{level}" if level else choice
        if level and model not in models and choice in models:
            model = choice
        if model != current:
            config.set_setting(f"{p.pid}.model", model)
        return model
    if choice != current:
        config.set_setting(f"{p.pid}.model", choice)
    if level != p.setting("effort"):
        config.set_setting(f"{p.pid}.effort", level)
    return choice


def model_selector(p: Provider, key: str, filt=None) -> str:
    """Chọn model từ danh sách lấy được lúc kết nối (có thể lọc), hoặc tự nhập."""
    models = conn(p.pid).get("models", [])
    if filt:
        models = [m for m in models if filt(m)]
    cli = cli_of(p)
    if cli is not None and cli.has_levels and not filt:
        return level_selector(p, cli, key, models)
    current = p.setting("model")
    if filt and current and not filt(current) and models:
        current = pick_default(p.pid, models)
        config.set_setting(f"{p.pid}.model", current)
    is_cli = isinstance(p, CLIProvider)
    options = list(dict.fromkeys([current] + ([""] if is_cli else []) + models))
    options = [o for o in options if o or is_cli] + ["✏️ Tự nhập..."]
    choice = st.selectbox("Model", options, index=0, key=f"{key}_sel",
                          format_func=lambda o: o or "(mặc định của CLI)")
    if choice == "✏️ Tự nhập...":
        choice = st.text_input("Tên model", value=current, key=f"{key}_txt").strip()
    if choice != current and (choice or is_cli):
        config.set_setting(f"{p.pid}.model", choice)
    return choice


def open_login_window(p: Provider) -> None:
    """Mở một cửa sổ terminal mới để đăng nhập CLI (đăng nhập qua trình duyệt)."""
    env = gflow.env() if p.pid in ("gflow", "gflow_img") else {**os.environ, **CLI_ENV}  # gflow: tin chứng chỉ Windows
    subprocess.Popen(p.login_command(), creationflags=subprocess.CREATE_NEW_CONSOLE, env=env)


def provider_card(p: Provider) -> None:
    with st.container(border=True):
        top = st.columns([4, 1.6])
        top[0].markdown(f"**{p.label}**  \n<small>{p.help}</small>", unsafe_allow_html=True)
        top[1].markdown(badge(p.pid) if p.available else '<span class="badge idle">Sắp có</span>', unsafe_allow_html=True)
        if not p.available or p.pid in ("demo",):
            return
        cli_ready = True
        is_cli = isinstance(p, CLIProvider) and p.kind != "custom"
        is_gflow = p.pid in ("gflow", "gflow_img")  # gflow-cli: cài như CLI, đăng nhập Google một lần qua trình duyệt
        if is_cli or is_gflow:
            try:
                st.caption(f"💻 Đã cài: `{p.exe() if is_cli else gflow.exe(p.setting('exe'))}`")
            except ProviderError:
                cli_ready = is_gflow  # gflow: còn ô nhập đường dẫn để tự chỉ tới file
                st.warning("Chưa cài CLI này. Chạy lệnh sau trong terminal rồi bấm Kết nối:")
                st.code(p.install if is_cli else gflow.INSTALL, language="powershell")
        new_key = None
        if p.key_env:
            new_key = st.text_input(f"API key `{p.key_env}`", value=config.get_key(p.key_env), type="password",
                                    key=f"key_{p.pid}", help="Lưu trong file .env trên máy này.")
            if p.key_link:
                st.caption(f"[Lấy key ở đây ↗]({p.key_link})")
        new_settings = {}
        for s in p.settings:
            if s.key != "model":
                new_settings[s.key] = st.text_input(s.label, value=p.setting(s.key), key=f"set_{p.pid}_{s.key}", help=s.help)
        bcols = st.columns(2)
        if (is_cli or is_gflow) and cli_ready:
            if bcols[1].button("🔑 Mở cửa sổ đăng nhập", key=f"login_{p.pid}",
                               help="Mở terminal để đăng nhập tài khoản (qua trình duyệt). Xong thì bấm Kết nối."):
                try:
                    open_login_window(p)
                    st.toast("Đã mở cửa sổ đăng nhập. Đăng nhập xong hãy bấm 🔌 Kết nối.")
                except ProviderError as e:
                    st.error(str(e))
        if bcols[0].button("🔌 Kết nối", key=f"btn_{p.pid}", type="primary", disabled=not cli_ready):
            if p.key_env and new_key is not None and new_key.strip() != config.get_key(p.key_env):
                config.save_key(p.key_env, new_key)
            twin = {**VIDEO, **IMG}.get(TWINS.get(p.pid, ""))
            for k, v in new_settings.items():
                config.set_setting(p.setting_key(k), v.strip())
                if twin:
                    need_save_editor(f"set_{twin.pid}_{k}")
            with st.spinner("Đang kiểm tra..."):
                try:
                    ok, msg, models = p.test()
                except Exception as e:  # mạng, timeout...
                    ok, msg, models = False, f"Lỗi kết nối: {e}", []
            old_models = conn(p.pid).get("models") or []
            config.save_connection(p.pid, ok, msg, models)
            if ok and models:
                upgrade_model(p.pid, models, old_models)
            if twin:  # cùng một worker phục vụ cả ảnh lẫn video → kết nối luôn mục còn lại
                try:
                    ok2, msg2, models2 = twin.test()
                except Exception as e:
                    ok2, msg2, models2 = False, f"Lỗi kết nối: {e}", []
                old2 = conn(twin.pid).get("models") or []
                config.save_connection(twin.pid, ok2, msg2, models2)
                if ok2 and models2:
                    upgrade_model(twin.pid, models2, old2)
            st.rerun()
        c = conn(p.pid)
        if c and not c["ok"]:
            st.caption(f"⚠️ {c['message']}")
        elif c and c["ok"] and c["message"] != "Connect success":
            st.caption(c["message"])
        if c.get("ok") and any(s.key == "model" for s in p.settings):
            model_selector(p, f"conn_{p.pid}")


def fhash(path: Path | None) -> str:
    """Dấu vân tay nội dung file (ảnh khung hình, ảnh nhân vật) để biết ảnh/clip đã cũ chưa."""
    if not path:
        return ""
    try:
        st_ = path.stat()
    except OSError:
        return ""
    return _fhash(str(path), st_.st_mtime_ns, st_.st_size)


@functools.lru_cache(maxsize=4096)
def _fhash(path: str, _mtime: int, _size: int) -> str:
    # giao diện chạy lại cả trang mỗi lần bấm: chỉ băm lại khi file đổi (ảnh mới luôn ghi bằng file tạm + replace)
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()[:10]


def run_status(label: str, done: str, failed: str, work) -> None:
    """Chạy work(log) trong một hộp trạng thái (log hiện từng dòng). Xong: tải lại trang; lỗi: hiện lỗi."""
    with st.status(label, expanded=True) as stt:
        try:
            work(st.write)
        except Exception as e:
            stt.update(label=failed, state="error")
            st.error(str(e))
            return
        stt.update(label=done, state="complete")
    st.rerun()


def run_jobs(indices: list, work, conc: int, status, on_ok, on_err, what: str = "Cảnh", label=None) -> None:
    """Chạy song song work(i, log) cho từng việc (i = số thứ tự cảnh, hoặc khoá bất kỳ kèm label(i) để hiện tên);
    cập nhật trạng thái trên màn hình (luồng chính)."""
    label = label or (lambda i: f"{what} {i + 1}")
    q: queue.Queue = queue.Queue()
    lines = {i: "⏳ chờ..." for i in indices}
    stopped = ""  # nguồn hết hạn mức / hết credit → bỏ các việc chưa chạy (chạy tiếp chỉ nhận cùng lỗi)
    with ThreadPoolExecutor(conc) as ex:
        futs = {ex.submit(work, i, lambda m, i=i: q.put((i, m))): i for i in indices}
        pending = set(futs)
        while pending:
            done, pending = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
            while not q.empty():
                i, m = q.get()
                lines[i] = "🔄 " + m
            for f in done:
                i = futs[f]
                if f.cancelled():
                    lines[i] = "⏹ chưa chạy (nguồn đã hết hạn mức)"
                    continue
                try:
                    on_ok(i, f.result())
                    lines[i] = "✅ xong"
                except Exception as e:
                    on_err(i, e)
                    lines[i] = f"❌ {str(e)[:300]}"
                    if not stopped and is_quota_error(str(e)):
                        stopped = str(e)[:200]
                        for g in pending:
                            g.cancel()
            note = (chr(10) + chr(10) + "⏹ **Đã dừng các việc còn lại: nguồn hết hạn mức / hết credit.** Chờ hạn mức "
                    "hồi lại, hoặc đổi nguồn ở tab ⚙️ Kết nối, rồi bấm tạo lại: app chỉ làm phần còn thiếu.") if stopped else ""
            status.markdown(chr(10).join(f"- **{label(i)}**: {lines[i]}" for i in indices) + note)


def qa_caption(res: dict) -> str:
    issues = "; ".join(res.get("issues") or [])
    return f"🔍 AI chấm {res.get('score', '?')}/10" + (f" · {issues[:220]}" if issues else "")


def need_save_editor(key: str) -> None:
    if key in st.session_state:
        del st.session_state[key]


def reset_scene_editor() -> None:
    """Xoá trạng thái mọi bảng kịch bản (khoá đổi theo số cột shot) để bảng đọc lại từ dự án."""
    pre = K("scene_editor")
    for k in [k for k in st.session_state if isinstance(k, str) and k.startswith(pre)]:
        del st.session_state[k]


def scene_shots(sc: dict) -> list[dict]:
    """Các shot của một cảnh (như Flow: cảnh = nhiều shot ghép bằng cú cắt). Dự án cũ chưa có shot: 1 shot gồm
    prompt hình ảnh + ảnh khung hình cũ của cảnh."""
    if not sc.get("shots"):
        sc["shots"] = [{"prompt": sc.get("visual_prompt", ""), "end": "",
                        **{k: sc[k] for k in ("frame", "frame_sig", "frame_qa", "frame_error") if k in sc}}]
    return sc["shots"]


# ================================================================= chọn dự án (sidebar)
st.sidebar.title("🎬 Video Auto Studio")
with st.sidebar.popover("⏻ Tắt app", help="App chạy ngầm khi mở bằng VideoAuto.vbs. Tắt ở đây để giải phóng máy."):
    st.caption("Dừng app. Muốn dùng lại thì bấm đúp VideoAuto.vbs.")
    if st.button("Tắt ngay", type="primary"):
        import threading
        st.success("Đã tắt app. Có thể đóng tab này.")
        threading.Timer(1.0, lambda: os._exit(0)).start()
        st.stop()
projects = list_projects()
names = {p.name: p for p in projects}
current = st.session_state.get("project")
options = ["➕ Tạo dự án mới"] + list(names)
idx = options.index(current) if current in options else (1 if projects else 0)
choice = st.sidebar.selectbox("Dự án", options, index=idx)
if choice == "➕ Tạo dự án mới":
    new_name = st.sidebar.text_input("Tên dự án", placeholder="vd: Lịch sử chiếc bánh mì")
    if st.sidebar.button("Tạo", type="primary", disabled=not new_name.strip()):
        st.session_state.project = Project.create(new_name).path.name
        st.rerun()
    proj = None
else:
    st.session_state.project = choice
    proj = Project(names[choice])
    st.sidebar.caption(f"📁 `{proj.path}`")
    if st.sidebar.button("Mở thư mục dự án"):
        open_in_explorer(proj.path)

st.sidebar.divider()
st.sidebar.markdown("**Quy trình**  \n⚙️ Kết nối dịch vụ  \n1️⃣ Viết kịch bản  \n2️⃣ Tạo video từng cảnh  \n"
                    "3️⃣ Giọng đọc, nhạc & phụ đề  \n4️⃣ Xuất video  \n5️⃣ Đăng YouTube / TikTok  \n\n📖 Hướng dẫn: `HUONG_DAN_LAM_VIDEO.md`")

tabs = st.tabs(["⚙️ Kết nối", "1️⃣ Kịch bản", "2️⃣ Tạo video", "3️⃣ Lồng tiếng, nhạc & phụ đề", "4️⃣ Xuất video",
                "5️⃣ Đăng video"])

# ================================================================= ⚙️ KẾT NỐI
with tabs[0]:
    st.subheader("Kết nối dịch vụ")
    connected = [p for p in [*LLM_PROVIDERS, *VIDEO_PROVIDERS, *IMAGE_PROVIDERS, *TTS_PROVIDERS]
                 if p.available and p.pid not in FREE and conn(p.pid).get("ok")]
    st.markdown("**Đã kết nối:** " + (" ".join(f'<span class="badge ok">{p.label}</span>' for p in connected)
                                      or "<i>chưa có</i>"), unsafe_allow_html=True)
    st.caption("Chọn dịch vụ ở danh sách, chọn cách đăng nhập, rồi bấm **Kết nối**. API key lưu trong file `.env` cạnh app. "
               "Key dùng chung: `OPENAI_API_KEY` (GPT, Sora, OpenAI TTS), `GEMINI_API_KEY` (Gemini, Veo, Gemini TTS).")

    def mark(pids: list[str]) -> str:
        return "✅ " if any(conn(x).get("ok") for x in pids) else "⚪ "

    def first_ok(seq, ok) -> int:
        return next((i for i, x in enumerate(seq) if ok(x)), 0)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("### ✍️ Viết kịch bản (LLM)")
        groups = list(LLM_GROUPS)
        group = st.selectbox("Nhà cung cấp", groups, key="conn_llm_group",
                             index=first_ok(groups, lambda g: any(conn(x).get("ok") for x in LLM_GROUPS[g])),
                             format_func=lambda g: mark(LLM_GROUPS[g]) + g)
        methods = LLM_GROUPS[group]
        method = st.radio("Cách đăng nhập", methods, key=f"conn_llm_method_{group}", horizontal=True,
                          index=first_ok(methods, lambda x: conn(x).get("ok")),
                          format_func=lambda x: mark([x]) + ("💻 " if isinstance(LLM[x], CLIProvider) else "🔑 ")
                          + LLM[x].label)
        provider_card(LLM[method])
    with c2:
        st.markdown("### 🎬 Tạo video")
        vids = [p.pid for p in VIDEO_PROVIDERS]
        vsel = st.selectbox("Nguồn tạo video", vids, key="conn_video",
                            index=first_ok(vids, lambda x: x not in FREE and conn(x).get("ok")),
                            format_func=lambda x: ("✅ " if is_ok(x) else "⚪ ") + VIDEO[x].label)
        provider_card(VIDEO[vsel])
    c3, c4 = st.columns(2)
    with c3:
        st.markdown("### 🖼️ Tạo ảnh (nhân vật, khung hình)")
        iids = [p.pid for p in IMAGE_PROVIDERS]
        isel = st.selectbox("Nguồn tạo ảnh", iids, key="conn_image",
                            index=first_ok(iids, lambda x: x not in FREE and conn(x).get("ok")),
                            format_func=lambda x: ("✅ " if is_ok(x) else "⚪ ") + IMG[x].label)
        provider_card(IMG[isel])
    with c4:
        st.markdown("### 🔊 Giọng đọc")
        tids = [p.pid for p in TTS_PROVIDERS]
        tsel = st.selectbox("Dịch vụ giọng đọc", tids, key="conn_tts",
                            format_func=lambda x: ("✅ " if is_ok(x) else "⚪ ") + TTS[x].label)
        provider_card(TTS[tsel])

if proj is None:
    for t in tabs[1:]:
        with t:
            st.info("Tạo hoặc chọn một dự án ở thanh bên trái để bắt đầu.")
    st.stop()

D = proj.data
K = lambda name: f"{proj.path.name}:{name}"  # noqa: E731  khoá widget riêng cho từng dự án

# ================================================================= 1️⃣ KỊCH BẢN
REF_STYLE = {"name": "📚 Theo tài liệu tham khảo / skill", "use": "Phong cách hình rút ra từ video và ảnh mẫu bạn đưa",
             "kind": "ref"}


def active_ref() -> dict | None:
    src = D.get("ref_source") or ""
    if src == "draft":
        return refm.load_ref(proj.path / "ref")
    if src.startswith("skill:"):
        return refm.load_ref(refm.SKILLS_DIR / src.split(":", 1)[1])
    return None


REF = active_ref()
MAX_CAST_REFS = 4  # ảnh nhân vật gửi kèm tối đa cho một shot


def restyle_from_ref() -> None:
    """Nhân vật / phân tích của tài liệu vừa đổi: dự án đang theo phong cách tài liệu thì cập nhật mô tả, rồi lưu."""
    if D["style"] == "REF":
        apply_style("REF")
    proj.save()


def ref_llm():
    p = LLM.get(D.get("llm") or "")
    return p if p and is_ok(p.pid) else None


@st.cache_data(max_entries=32, show_spinner=False)
def crop_preview(frame: str, _mtime: int, box: tuple):
    """Ảnh xem trước vùng cắt nhân vật (khung trong expander chạy lại mỗi lần bấm: nhớ theo khung hình + vùng cắt)."""
    return refm.crop_image(Path(frame), list(box), margin=0.0)


def ref_cast_panel(ref: dict, src: str) -> None:
    """Dàn nhân vật lấy từ tài liệu: ảnh cắt từ khung hình gốc, sửa tên/mô tả, cắt lại, thay ảnh, thêm/xoá."""
    cast = refm.cast_of(ref)
    llm_p = ref_llm()
    ek = K(f"cast:{src}")
    if cast:
        st.markdown("**🎭 Nhân vật lấy từ tài liệu** — ảnh thật cắt từ video gốc, gửi kèm làm ảnh mẫu khi vẽ từng shot "
                    "(lưu cùng skill nên dùng lại skill là giữ đúng nhân vật).")
        cols = st.columns(min(6, max(3, len(cast))))
        for n, c in enumerate(cast):
            with cols[n % len(cols)]:
                if c["path"]:
                    st.image(str(c["path"]), width="stretch")
                else:
                    st.caption("(chưa có ảnh)")
                st.caption(("⭐ " if c.get("main") else "") + f"**{c['name']}**"
                           + (f" · {c['name_vi']}" if c.get("name_vi") else "") + f" · `{c['id']}`")
    elif ref.get("analysis"):
        st.caption("🎭 Tài liệu này chưa có ảnh nhân vật (phân tích bằng bản cũ). Bấm **🔎 Tìm nhân vật** để AI tìm và "
                   "cắt ảnh từng nhân vật từ khung hình gốc.")
    with st.expander("🎭 Sửa nhân vật" if cast else "🎭 Tìm / thêm nhân vật"):
        c0 = st.columns([2, 3])
        if c0[0].button("🔎 Tìm lại nhân vật" if cast else "🔎 Tìm nhân vật", key=ek + "find", disabled=not llm_p,
                        help="AI xem lại các khung hình (Antigravity: xem cả video), liệt kê nhân vật, khoanh vùng và cắt "
                             "ảnh từng nhân vật. Thay toàn bộ danh sách hiện tại."):
            def find(log):
                refm.refresh(llm_p, ref, {"cast"}, log=log)
                restyle_from_ref()
            run_status("Đang tìm nhân vật…", "Đã tìm xong nhân vật", "Không tìm được nhân vật", find)
        c0[1].caption("Ảnh nhân vật nên thấy rõ cả người, ít bị che. Chưa ưng thì chọn khung hình khác rồi kéo vùng cắt, "
                      "hoặc tải ảnh của bạn lên.")
        if cast:
            pick = st.selectbox("Nhân vật", [c["id"] for c in cast], key=ek + "pick",
                                format_func=lambda i: next(f"{c['name']} ({i})" for c in cast if c["id"] == i))
            c = next(x for x in cast if x["id"] == pick)
            a, b = st.columns([3, 2])
            with a:
                name = st.text_input("Tên (EN, dùng trong prompt)", c["name"], key=ek + pick + "n")
                name_vi = st.text_input("Tên tiếng Việt", c.get("name_vi", ""), key=ek + pick + "nv")
                look = st.text_area("Ngoại hình (EN)", c["look"], key=ek + pick + "l", height=110)
                voice = st.text_input("Giọng / tiếng kêu (EN)", c.get("voice", ""), key=ek + pick + "v")
                main = st.checkbox("⭐ Nhân vật chính", bool(c.get("main")), key=ek + pick + "m")
                bc = st.columns(2)
                if bc[0].button("💾 Lưu nhân vật", key=ek + pick + "save"):
                    refm.update_cast_member(ref, pick, name=name, name_vi=name_vi, look=look, voice=voice, main=main)
                    restyle_from_ref()
                    st.rerun()
                if bc[1].button("🗑️ Xoá nhân vật", key=ek + pick + "del"):
                    refm.remove_cast_member(ref, pick)
                    proj.save()
                    st.rerun()
            with b:
                frames = refm.all_frame_paths(ref)
                names = [f.name for f in frames]
                if names:
                    cur = c.get("frame") if c.get("frame") in names else (c.get("frames") or names)[0]
                    fr = st.selectbox("Cắt từ khung hình", names, index=names.index(cur) if cur in names else 0,
                                      key=ek + pick + "fr")
                    box = c.get("box") if fr == c.get("frame") and c.get("box") else [0, 0, 1000, 1000]
                    xs = st.slider("Vùng cắt ngang (0 = trái, 1000 = phải)", 0, 1000, (int(box[1]), int(box[3])),
                                   step=10, key=ek + pick + fr + "x")
                    ys = st.slider("Vùng cắt dọc (0 = trên, 1000 = dưới)", 0, 1000, (int(box[0]), int(box[2])),
                                   step=10, key=ek + pick + fr + "y")
                    nb = [ys[0], xs[0], ys[1], xs[1]]
                    fpath = refm.ref_dir(ref) / "frames" / fr
                    st.image(crop_preview(str(fpath), fpath.stat().st_mtime_ns,
                                          (nb[0], nb[1], max(nb[0] + 10, nb[2]), max(nb[1] + 10, nb[3]))),
                             caption="Xem trước vùng cắt", width=180)
                    if st.button("✂️ Cắt lại ảnh nhân vật", key=ek + pick + "crop",
                                 disabled=nb[3] - nb[1] < refm.MIN_BOX or nb[2] - nb[0] < refm.MIN_BOX):
                        refm.recrop(ref, pick, fr, nb)
                        st.rerun()
                upl = st.file_uploader("Hoặc thay bằng ảnh của bạn", type=["png", "jpg", "jpeg", "webp"],
                                       key=ek + pick + "up")
                if upl is not None and st.button("⬆️ Dùng ảnh này", key=ek + pick + "useup"):
                    refm.set_cast_image(ref, pick, upl.getvalue())
                    st.rerun()
            # ---- vẽ lại ảnh sạch: một mình, toàn thân, nền trơn (theo ảnh cắt từ video gốc)
            st.markdown("**✨ Vẽ lại ảnh sạch, nền trơn**")
            clean_ids = [x for x in MULTI_REF_IMG if is_ok(x)]
            if not clean_ids:
                st.caption("Cần một nguồn ảnh nhận ảnh mẫu đã kết nối (khuyên dùng **Antigravity CLI** – miễn phí theo "
                           "gói; hoặc Codex CLI, Gemini, fal.ai /edit, OpenAI) ở tab ⚙️ Kết nối → 🖼️ Tạo ảnh.")
            else:
                cur_ip = D.get("image", {}).get("provider")
                cc = st.columns([2, 2, 2, 2])
                cpid = cc[0].selectbox("Vẽ bằng", clean_ids, index=clean_ids.index(cur_ip) if cur_ip in clean_ids else 0,
                                       format_func=lambda x: IMG[x].label.split(" (")[0], key=ek + "cleanprov")
                cmodel = IMG[cpid].setting("model")

                def do_clean(ids: list[str]) -> None:
                    def work(log):
                        for cid in ids:
                            log(f"✨ {next(x['name'] for x in cast if x['id'] == cid)}…")
                            refm.redraw_clean(ref, cid, IMG[cpid], cmodel, D.get("style_anchor") or
                                              ref.get("analysis", {}).get("style_anchor", ""), log)
                    run_status(f"Đang vẽ lại {len(ids)} ảnh nhân vật…", "Đã vẽ lại xong", "Không vẽ lại được", work)
                cc[1].markdown("<br>", unsafe_allow_html=True)
                if cc[1].button(f"✨ Vẽ lại {c['name']}", key=ek + pick + "clean", disabled=not c["path"],
                                help="AI vẽ lại nhân vật này giống hệt ảnh cắt từ video, nhưng đứng một mình, toàn thân, "
                                     "nền xám trơn, không dính nhân vật/đồ vật khác → ảnh mẫu sạch cho mọi shot. Ảnh cắt "
                                     "gốc vẫn được giữ."):
                    do_clean([pick])
                cc[2].markdown("<br>", unsafe_allow_html=True)
                if cc[2].button("✨ Vẽ lại sạch tất cả", key=ek + "cleanall",
                                help=f"Vẽ lại {len([x for x in cast if x['path']])} nhân vật (~1–2 phút mỗi ảnh)."):
                    do_clean([x["id"] for x in cast if x["path"]])
                if c.get("clean"):
                    cc[3].markdown("<br>", unsafe_allow_html=True)
                    if cc[3].button("↩️ Dùng lại ảnh cắt từ video", key=ek + pick + "restore"):
                        refm.restore_crop(ref, pick)
                        st.rerun()
                    crop_p = refm.ref_dir(ref) / (c.get("crop") or refm.char_rel(pick, "_crop"))
                    if crop_p.exists() and c["path"]:
                        ic = st.columns(4)
                        ic[0].image(str(crop_p), caption="Ảnh cắt từ video", width="stretch")
                        ic[1].image(str(c["path"]), caption="Ảnh vẽ lại sạch (đang dùng)", width="stretch")
        st.markdown("**➕ Thêm nhân vật**")
        ac = st.columns([1, 2, 1])
        new_name = ac[0].text_input("Tên (EN)", key=ek + "newn", placeholder="vd: Rich Dog")
        new_look = ac[1].text_input("Ngoại hình (EN)", key=ek + "newl", placeholder="vd: a fat white dog in a gold suit")
        ac[2].markdown("<br>", unsafe_allow_html=True)
        if ac[2].button("➕ Thêm", key=ek + "add", disabled=not (new_name.strip() and new_look.strip())):
            refm.add_cast_member(ref, new_name, new_look)
            st.rerun()


def ref_sound_panel(ref: dict, src: str) -> None:
    """Thư viện âm thanh cắt từ video gốc: nghe thử, đổi tên, xoá, tự cắt thêm, cho AI nghe lại."""
    a = ref.get("analysis", {})
    snd = refm.sounds_of(ref)
    llm_p = ref_llm()
    listen_ok = bool(llm_p) and refm.can_listen(llm_p, ref)
    av = refm.media_paths(ref)
    ek = K(f"snd:{src}")
    title = f"🔊 Thư viện âm thanh từ video gốc ({len(snd)})" if snd else "🔊 Thư viện âm thanh từ video gốc"
    with st.expander(title):
        if a.get("music"):
            st.caption(f"🎵 Nhạc nền của video mẫu: {a['music']}")
        if a.get("sound_notes"):
            st.caption(f"🎚️ Cách dùng âm thanh: {a['sound_notes']}")
        if not snd:
            st.caption("Chưa có đoạn âm thanh nào. " + (
                "Bấm **🎧 Nghe & cắt tiếng** để AI nghe video gốc và cắt tiếng động, giọng nhân vật, nhạc." if listen_ok else
                "Cần mô hình AI nghe được video (chọn **Antigravity CLI** ở ô Mô hình AI) và tài liệu còn bản sao video "
                "(tài liệu phân tích từ bản này trở đi)." if av else
                "Tài liệu này phân tích bằng bản cũ nên không giữ bản sao video: thêm lại video ở mục ➕ để có âm thanh."))
        else:
            st.caption("Kịch bản tự gắn các tiếng này vào đúng shot (cột 🔊 ở bảng kịch bản), lúc xuất video chúng được "
                       "trộn đúng giây. ⚠️ Âm thanh cắt từ video của người khác: chỉ dùng khi bạn có quyền.")
        for s in snd:
            c = st.columns([3, 4, 1])
            c[0].audio(str(s["path"]))
            c[1].markdown(f"`{s['id']}` **{refm.SOUND_KINDS.get(s['kind'], s['kind'])}** · {refm.sound_label(s)}"
                          + (f" · “{s['words'][:60]}”" if s.get("words") else "")
                          + f"  \n<small>nguồn {s.get('source', '?')} · {s.get('start', 0):g}s–{s.get('end', 0):g}s</small>",
                          unsafe_allow_html=True)
            if c[2].button("🗑️", key=ek + "del" + s["id"], help="Xoá đoạn này"):
                refm.remove_sound(ref, s["id"])
                st.rerun()
        if st.button("🎧 Nghe & cắt tiếng" if not snd else "🎧 Nghe lại & cắt lại toàn bộ", key=ek + "listen",
                     disabled=not listen_ok,
                     help="Antigravity xem & nghe lại video gốc, tìm tiếng động, giọng nhân vật (giận, khóc, cười…), nhạc "
                          "và cắt đúng đoạn. Thay thư viện hiện tại."):
            run_status("AI đang nghe video gốc…", "Đã cắt xong âm thanh", "Không nghe được",
                       lambda log: refm.refresh(llm_p, ref, {"sounds"}, log=log))
        if av:
            st.markdown("**✂️ Tự cắt thêm một đoạn**")
            cc = st.columns([2, 1, 1, 2, 1, 1])
            labels = {n: (ref["sources"][n - 1].get("title") or ref["sources"][n - 1]["label"])[:40] for n, _ in av}
            sn = cc[0].selectbox("Nguồn", list(labels), format_func=lambda n: f"{n}. {labels[n]}", key=ek + "msrc")
            t0 = cc[1].number_input("Từ giây", 0.0, 600.0, 0.0, 0.1, key=ek + "mt0")
            t1 = cc[2].number_input("Đến giây", 0.0, 600.0, 1.0, 0.1, key=ek + "mt1")
            lab = cc[3].text_input("Tên", key=ek + "mlab", placeholder="vd: tiền rơi")
            kind = cc[4].selectbox("Loại", list(refm.SOUND_KINDS), format_func=refm.SOUND_KINDS.get, key=ek + "mkind")
            cc[5].markdown("<br>", unsafe_allow_html=True)
            if cc[5].button("✂️ Cắt", key=ek + "mcut", disabled=t1 - t0 < 0.1 or not lab.strip()):
                try:
                    refm.add_sound(ref, sn, t0, t1, lab, kind)
                    st.rerun()
                except Exception as e:
                    st.error(str(e))
            with st.popover("▶️ Xem video gốc để tìm giây"):
                st.video(str(dict(av)[sn]))


def with_characters(visual: str, txt: str) -> str:
    """Mô tả cảnh kèm nhân vật có trong shot (prompt cho model mở và prompt video khi lấy nhân vật từ tài liệu)."""
    return f"{visual} Characters: {txt}."


def script_ids_ok() -> bool:
    """Id nhân vật/tiếng (c1, snd02) ghi trong kịch bản thuộc bộ tài liệu đang dùng không. Kịch bản viết với bộ tài
    liệu khác (đã đổi skill) → không dùng id: đoán nhân vật theo tên trong prompt, bỏ tiếng động."""
    want = D.get("script_ref") or ""
    return not want or not REF or refm.ref_uid(REF) == want


def named(text: str) -> str:
    """Prompt viết lúc nhân vật còn tên cũ → tên hiện tại (đổi tên ở 🎭 Sửa nhân vật)."""
    return refm.current_names(text, (REF.get("analysis") or {}).get("cast") or []) if REF and text else text


def shot_cast_ids(sh: dict, cast: list[dict]) -> list[str]:
    """Nhân vật (id) trong một shot: kịch bản ghi sẵn ("cast"); kịch bản cũ thì đoán theo tên trong prompt, không
    thấy ai thì là nhân vật chính."""
    ids = {c["id"] for c in cast}
    if isinstance(sh.get("cast"), list) and script_ids_ok():
        return [i for i in sh["cast"] if i in ids]
    text = named(sh.get("prompt") or "").lower()
    found = [c["id"] for c in cast if c["name"].lower() in text]
    if not found and cast:
        main = next((c for c in cast if c.get("main")), cast[0])
        found = [main["id"]]
    return found


# ---------------------------------------------------------------- 🎵 nhạc nền & tiếng động (chọn ở tab 3, dùng ở tab 4)
MUSIC_DIR = config.ROOT / "music"
AUDIO_EXT = sorted(refm.AUDIO_EXT)
AUDIO_MODES = {"auto": "🤖 Tự động (theo skill)", "none": "🔇 Không có", "custom": "⚙️ Thiết đặt"}
AUTO_MUSIC_VOL = 15  # % nhạc nền ở chế độ tự động
AUTO_SFX_VOL = 80


def audio_state() -> dict:
    A = D.setdefault("audio", {"music": "", "music_volume": 12, "ducking": True, "keep_clip_audio": False,
                               "clip_volume": 50})
    if A.get("mode") not in AUDIO_MODES:  # dự án cũ đã tự chọn nhạc → giữ nguyên thiết đặt đó
        A["mode"] = "custom" if A.get("music") else "auto"
    if any(s.get("clip_audio") for s in proj.scenes) and not A.get("auto_clip_audio"):
        A.update(keep_clip_audio=True, clip_volume=100, auto_clip_audio=True)  # clip AI có tiếng: giữ như video Gemini
        need_save_editor(K("keepca"))
        need_save_editor(K("cvol"))
    return A


def skill_music(ref: dict | None) -> dict | None:
    """Nhạc nền tự động: đoạn 'nhạc' dài nhất trong thư viện âm thanh của skill."""
    music = [s for s in refm.sounds_of(ref) if s.get("kind") == "music"]
    return max(music, key=lambda s: float(s.get("duration") or 0)) if music else None


def sfx_library() -> tuple[dict, int]:
    """(id → file) của skill và số chỗ kịch bản gắn tiếng (cột 🔊)."""
    files = {s["id"]: str(s["path"]) for s in refm.sounds_of(REF)}
    if not script_ids_ok():  # kịch bản gắn tiếng của bộ tài liệu khác
        return files, 0
    cues = sum(1 for sc in proj.scenes for sh in scene_shots(sc) for f in sh.get("sfx") or []
               if isinstance(f, dict) and f.get("id") in files)
    return files, cues


def custom_music_path(A: dict) -> Path | None:
    m = A.get("music") or ""
    if m.startswith("ref:"):
        return refm.sound_path(REF, m[4:])
    return MUSIC_DIR / m if m and (MUSIC_DIR / m).exists() else None


def audio_plan(voice_on: bool) -> tuple[dict, str]:
    """Tuỳ chọn âm thanh cho render + một dòng mô tả, theo chế độ đã chọn ở tab 3."""
    A = audio_state()
    files, cues = sfx_library()
    clip_audio = any(s.get("clip_audio") for s in proj.scenes)
    if A["mode"] == "custom":
        music = custom_music_path(A)
        opts = {"music": str(music) if music else "", "music_volume": int(A["music_volume"]) / 100,
                "ducking": bool(A["ducking"]), "keep_clip_audio": bool(A["keep_clip_audio"]),
                "clip_volume": int(A["clip_volume"]) / 100,
                "sfx_files": files if cues and A.get("use_sfx", True) else {},
                "sfx_volume": int(A.get("sfx_volume", AUTO_SFX_VOL)) / 100}
    else:
        m = skill_music(REF) if A["mode"] == "auto" else None
        opts = {"music": str(m["path"]) if m else "", "music_volume": AUTO_MUSIC_VOL / 100, "ducking": True,
                "keep_clip_audio": clip_audio, "clip_volume": 1.0,
                "sfx_files": files if A["mode"] == "auto" and cues else {}, "sfx_volume": AUTO_SFX_VOL / 100}
    parts = [AUDIO_MODES[A["mode"]]]
    if opts["music"]:
        parts.append(f"nhạc nền {Path(opts['music']).name} {round(opts['music_volume'] * 100)}%"
                     + (" (tự giảm khi có lời đọc)" if opts["ducking"] and voice_on else ""))
    else:
        why = ("" if A["mode"] != "auto" else " (dự án chưa dùng skill / tài liệu tham khảo)" if not REF
               else " (skill chưa có đoạn nhạc nào)")
        parts.append("không nhạc nền" + why)
    if opts["sfx_files"]:
        parts.append(f"{cues} tiếng động/giọng nhân vật từ skill")
    if opts["keep_clip_audio"]:
        parts.append(f"giữ tiếng gốc của clip {round(opts['clip_volume'] * 100)}%")
    return opts, " · ".join(parts)


def audio_settings(voice_on: bool) -> None:
    """Tab 3: chọn Tự động / Không có / ⚙️ Thiết đặt (bảng chỉnh đầy đủ)."""
    A = audio_state()
    MUSIC_DIR.mkdir(exist_ok=True)
    with st.container(border=True):
        st.markdown("##### 🎵 Nhạc nền & tiếng động")
        modes = list(AUDIO_MODES)
        A["mode"] = st.radio("Nhạc nền & tiếng động", modes, index=modes.index(A["mode"]), horizontal=True,
                             format_func=AUDIO_MODES.get, key=K("audiomode"), label_visibility="collapsed",
                             help="Tự động: lấy đoạn nhạc của skill/tài liệu tham khảo làm nhạc nền và chèn tiếng động "
                                  "đúng giây đã ghi ở cột 🔊 của kịch bản. Không có: chỉ lời đọc (và tiếng gốc của clip "
                                  "nếu model tạo tiếng). Thiết đặt: tự chọn nhạc, âm lượng, tiếng động.")
        if A["mode"] != "custom":
            _, note = audio_plan(voice_on)
            st.caption(note)
            m = skill_music(REF) if A["mode"] == "auto" else None
            if m:
                st.audio(str(m["path"]))
            elif A["mode"] == "auto" and (REF or {}).get("analysis", {}).get("music"):
                st.caption(f"Nhạc của video mẫu (chưa cắt được đoạn nào): {REF['analysis']['music']} → bấm "
                           "**🎧 Nghe & cắt tiếng** ở phần tài liệu tham khảo (tab 1️⃣), hoặc chọn ⚙️ Thiết đặt để tự "
                           "thêm nhạc.")
            return
        cols = st.columns([3, 2, 2])
        up = cols[0].file_uploader("Thêm nhạc nền (mp3, wav, m4a...)", type=[e[1:] for e in AUDIO_EXT], key=K("musicup"))
        if up is not None:
            dst = MUSIC_DIR / Path(up.name).name
            marker = f"{dst.name}:{up.size}"
            if st.session_state.get(K("music_up")) != marker:  # file mới tải lên: tự chọn đúng 1 lần
                if not dst.exists() or dst.stat().st_size != up.size:
                    dst.write_bytes(up.getvalue())
                st.session_state[K("music_up")] = marker
                A["music"] = dst.name
                need_save_editor(K("music"))
        tracks = sorted(x.name for x in MUSIC_DIR.iterdir() if x.suffix.lower() in AUDIO_EXT)
        ref_music = {f"ref:{s['id']}": s for s in refm.sounds_of(REF) if s["kind"] == "music"}
        opts = [""] + list(ref_music) + tracks
        A["music"] = cols[0].selectbox("Nhạc nền", opts, index=opts.index(A["music"]) if A["music"] in opts else 0,
                                       format_func=lambda x: (f"🎵 Từ video mẫu: {refm.sound_label(ref_music[x])}"
                                                              if x in ref_music else x or "(không có nhạc)"),
                                       key=K("music"), help=f"Thư viện nhạc: {MUSIC_DIR}. Đoạn nhạc 'Từ video mẫu' "
                                                            "cắt từ tài liệu tham khảo (lặp lại cho đủ dài) – chỉ dùng "
                                                            "khi bạn có quyền dùng nhạc đó.")
        music_path = custom_music_path(A)
        if music_path:
            cols[0].audio(str(music_path))
        elif (REF or {}).get("analysis", {}).get("music"):
            cols[0].caption(f"🎵 Nhạc của video mẫu: {REF['analysis']['music']}")
        A["music_volume"] = cols[1].slider("Âm lượng nhạc", 0, 60, int(A["music_volume"]), format="%d%%",
                                           key=K("mvol"), disabled=not A["music"])
        A["ducking"] = cols[1].checkbox("Tự giảm nhạc khi có lời đọc", bool(A["ducking"]), key=K("duck"),
                                        disabled=not A["music"] or not voice_on)
        A["keep_clip_audio"] = cols[2].toggle("🔈 Giữ âm thanh gốc của clip", bool(A["keep_clip_audio"]), key=K("keepca"),
                                              help="Dùng với model có tạo tiếng (Veo, Seedance, Kling...): bật "
                                                   "generate_audio trong tham số model ở bước 2.")
        A["clip_volume"] = cols[2].slider("Âm lượng tiếng gốc", 0, 100, int(A["clip_volume"]), format="%d%%",
                                          key=K("cvol"), disabled=not A["keep_clip_audio"])
        files, n_cues = sfx_library()
        if files:
            c2 = st.columns([3, 2])
            val = c2[0].toggle(f"🔊 Tiếng động & giọng nhân vật từ video mẫu ({n_cues} chỗ trong kịch bản)",
                               bool(A.get("use_sfx", True)) if n_cues else False, disabled=not n_cues,
                               key=K("usesfx"), help="Mỗi tiếng phát đúng giây đã ghi ở cột 🔊 của shot (vd snd03@1.5 "
                                                     "= giây 1.5 của shot).")
            if n_cues:
                A["use_sfx"] = val
            else:
                c2[0].caption("Kịch bản chưa gắn tiếng nào: viết lại kịch bản (AI tự gắn tiếng hợp cảnh) hoặc điền "
                              "cột 🔊 trong bảng kịch bản ở bước 1.")
            A["sfx_volume"] = c2[1].slider("Âm lượng tiếng động", 0, 100, int(A.get("sfx_volume", AUTO_SFX_VOL)),
                                           format="%d%%", key=K("sfxvol"),
                                           disabled=not (n_cues and A.get("use_sfx", True)))


with tabs[1]:
    st.subheader("1. Nội dung & kịch bản")
    left, right = st.columns([3, 2])
    with left:
        D["topic"] = st.text_area("Chủ đề, bài viết hoặc kịch bản có sẵn", D["topic"], height=180, key=K("topic"),
                                  placeholder="Dán bài viết hoặc mô tả ý tưởng... "
                                              "(có thể để trống nếu đã có tài liệu tham khảo bên dưới)")
        D["extra"] = st.text_area("Yêu cầu thêm (tuỳ chọn)", D["extra"], height=70, key=K("extra"),
                                  placeholder="vd: giọng hài hước, kết thúc có twist, đối tượng trẻ em...")
    with right:
        def apply_style(key: str) -> None:
            D["style_pick"] = key
            if key == "REF":
                a = (REF or {}).get("analysis", {})
                D["style_anchor"], D["character"] = a.get("style_anchor", ""), a.get("character", "")
            elif key != "CUSTOM":
                D["style_anchor"], D["character"] = STYLES[key]["anchor"], STYLES[key]["character"]
            for k in ("anchor", "character"):
                need_save_editor(K(k))

        ALL_STYLES = {**({"REF": REF_STYLE} if REF else {}), **RANDOM_MODES, **STYLES}
        style_keys = list(ALL_STYLES)
        if D["style"] not in ALL_STYLES:
            D["style"] = "RND_ALL"
        style = st.selectbox("Phong cách", style_keys, index=style_keys.index(D["style"]),
                             format_func=lambda k: ALL_STYLES[k]["name"], key=K("style"),
                             help="🎲 Ngẫu nhiên: mỗi dự án mới tự bốc một phong cách (người que, 2D hoặc 3D).")
        if style != D["style"]:
            D["style"] = style
            apply_style(pick_random(style, D.get("style_pick")) if style in RANDOM_MODES else style)
        if style in RANDOM_MODES:
            if D.get("style_pick") not in STYLES:
                apply_style(pick_random(style))
            pick = STYLES[D["style_pick"]]
            st.caption(f"Đã bốc: **{pick['name']}** · hợp với: {pick['use']}")
            if st.button("🎲 Bốc phong cách khác", key=K("reroll")):
                apply_style(pick_random(style, D["style_pick"]))
                proj.save()
                st.rerun()
        else:
            st.caption(f"Hợp với: {ALL_STYLES[style]['use']}")
        cols = st.columns(2)
        D["aspect"] = cols[0].radio("Khung hình", ["16:9", "9:16"], index=["16:9", "9:16"].index(D["aspect"]),
                                    horizontal=True, key=K("aspect"))
        lang_keys = list(LANGUAGES)
        D["primary_lang"] = cols[1].selectbox("Ngôn ngữ chính", lang_keys, index=lang_keys.index(D["primary_lang"]),
                                              format_func=LANGUAGES.get, key=K("plang"))
        cols = st.columns(3)
        D["total_seconds"] = int(cols[0].number_input("Tổng thời lượng (giây)", 10, 1800, int(D["total_seconds"]), 5,
                                                      key=K("total")))
        D["clip_seconds"] = cols[1].selectbox("Độ dài mỗi clip nhỏ (giây)", CLIP_CHOICES,
                                              index=CLIP_CHOICES.index(int(D["clip_seconds"])) if int(D["clip_seconds"]) in CLIP_CHOICES else 3,
                                              key=K("clip"), help="Mỗi cảnh = 1 clip AI chuyển động thật dài đúng chừng này giây. "
                                                                  "Model không tạo đủ dài trong 1 lần (Veo 8s, Colab 6s...) thì app "
                                                                  "tạo tiếp từ khung hình cuối rồi nối lại cho liền mạch.")
        shot_choices = [0, 3, 4, 5, 6, 8, 10]
        cur = int(D.get("shot_seconds", 5) or 0)
        D["shot_seconds"] = cols[2].selectbox(
            "Độ dài mỗi shot (giây)", shot_choices, index=shot_choices.index(cur) if cur in shot_choices else 3,
            format_func=lambda x: "cả cảnh 1 shot" if not x else f"{x}s", key=K("shotlen"),
            help="Như Google Flow (Scenebuilder): một cảnh dài được cắt thành vài shot ngắn, mỗi shot có ảnh khung hình "
                 "riêng (góc máy khác nhau) rồi ghép bằng cú cắt. Shot ngắn (≤ mức model tạo một lần, vd 5s) nét và "
                 "đúng ý hơn nhiều so với kéo dài 1 clip từ khung hình cuối. Có hiệu lực khi viết lại kịch bản.")
        n_clips = max(1, -(-D['total_seconds'] // D['clip_seconds']))
        k_sh = shots_per_scene(D["clip_seconds"], D["shot_seconds"])
        st.caption(f"≈ {n_clips} cảnh × {D['clip_seconds']}s → ghép thành 1 video ~{n_clips * D['clip_seconds']}s"
                   + (f" · mỗi cảnh {k_sh} shot × ~{D['clip_seconds'] / k_sh:.1f}s (cắt góc máy như Flow)" if k_sh > 1
                      else " · mỗi cảnh 1 shot"))

    llm_ids = sorted((p.pid for p in LLM_PROVIDERS), key=lambda x: not is_ok(x))  # đã kết nối lên đầu
    default_llm = D.get("llm") or next((p for p in llm_ids if is_ok(p)), llm_ids[0])
    D["llm"] = st.selectbox("Mô hình AI (xem tài liệu, viết kịch bản & dịch)", llm_ids, index=llm_ids.index(default_llm),
                            format_func=lambda pid: label_with_status(LLM[pid]), key=K("llm"))
    if not is_ok(D["llm"]):
        st.warning("Dịch vụ này chưa kết nối. Vào tab ⚙️ Kết nối trước.")
    proj.save()

    # ---------- 📚 tài liệu tham khảo & skill
    def use_ref_source(src: str) -> None:
        """Đổi tài liệu/skill đang dùng. Có tài liệu mà dự án đang để phong cách ngẫu nhiên → theo phong cách tài
        liệu; bỏ tài liệu mà dự án đang theo tài liệu → về ngẫu nhiên."""
        global REF
        D["ref_source"] = src
        need_save_editor(K("refsrc"))
        REF = active_ref()
        if REF and (D["style"] == "REF" or D["style"] in RANDOM_MODES):
            D["style"] = "REF"
            apply_style("REF")
        elif not REF and D["style"] == "REF":
            D["style"] = "RND_ALL"
            apply_style(pick_random("RND_ALL"))
        need_save_editor(K("style"))
        proj.save()

    @st.cache_data(max_entries=8, show_spinner=False)
    def skills_in(path: str, _mtime: int) -> list[str]:
        """Tên các skill trong thư mục người dùng chọn (nhớ theo thời điểm sửa thư mục: không quét lại mỗi lần bấm)."""
        return [(refm.load_ref(d) or {}).get("name") or d.name for d in refm.find_skill_dirs(Path(path))]

    with st.container(border=True):
        st.markdown("#### 📚 Tài liệu tham khảo & skill")
        st.caption("Đưa link TikTok / YouTube, video trên máy, tài liệu hoặc ảnh mẫu. AI xem qua rồi viết kịch bản và chọn "
                   "hình ảnh theo đúng kiểu đó. Lưu thành **skill** để lần sau chỉ cần chọn lại, không phải dán link nữa.")
        draft_dir = proj.path / "ref"
        has_draft = (draft_dir / "skill.json").exists()
        skills = refm.list_skills()
        ref_opts = ["", *(["draft"] if has_draft else []), *[f"skill:{x}" for x in skills]]

        def ref_label(o: str) -> str:
            if not o:
                return "— Không dùng tài liệu tham khảo —"
            if o == "draft":
                return "📝 Tài liệu vừa phân tích của dự án này (chưa lưu skill)"
            r = refm.load_ref(refm.SKILLS_DIR / o.split(":", 1)[1]) or {}
            return f"🧠 Skill: {r.get('name') or o.split(':', 1)[1]}"

        cur = D.get("ref_source") or ""
        if cur not in ref_opts:
            cur = D["ref_source"] = ""
            need_save_editor(K("refsrc"))
        src = st.selectbox("Đang dùng", ref_opts, index=ref_opts.index(cur), format_func=ref_label, key=K("refsrc"))
        if src != cur:
            use_ref_source(src)
            st.rerun()

        if REF:
            A = REF.get("analysis", {})
            st.info(A.get("summary_vi") or "Đã phân tích.")
            thumbs = refm.style_ref_paths(REF) or refm.all_frame_paths(REF)[:4]
            if thumbs:
                st.image([str(t) for t in thumbs], width=150,
                         caption=["ảnh mẫu phong cách"] * len(thumbs) if refm.style_ref_paths(REF) else None)
            st.caption("Nguồn: " + " · ".join((x.get("title") or x["label"])[:60] + (f" ⚠️ {x['note']}" if x.get("note") else "")
                                               for x in REF.get("sources", [])))
            ref_cast_panel(REF, src)
            ref_sound_panel(REF, src)
            with st.expander("🔎 Xem & sửa kết quả AI phân tích"):
                ek = K(f"refedit:{src}")
                new_a = dict(A)
                new_a["script_guide"] = st.text_area("Cách viết kịch bản (EN)", A.get("script_guide", ""), key=ek + "g")
                new_a["content_notes"] = st.text_area("Nội dung đáng dùng (EN)", A.get("content_notes", ""), key=ek + "c")
                new_a["style_anchor"] = st.text_area("Phong cách hình ảnh (EN)", A.get("style_anchor", ""), key=ek + "s")
                if A.get("cast"):
                    st.caption("Nhân vật: sửa ở mục 🎭 phía trên (mô tả chữ tự cập nhật theo đó).")
                else:
                    new_a["character"] = st.text_input("Nhân vật chính (EN)", A.get("character", ""), key=ek + "ch")
                    new_a["other_characters"] = st.text_area("Nhân vật phụ hay xuất hiện (EN, mỗi dòng một nhân vật)",
                                                             A.get("other_characters", ""), key=ek + "oc")
                if st.button("💾 Lưu chỉnh sửa", key=ek + "save"):
                    REF["analysis"] = new_a
                    refm.save_ref(refm.ref_dir(REF), REF)  # save_ref tự bỏ khoá _dir
                    restyle_from_ref()
                    st.success("Đã lưu.")
                    st.rerun()
            if src == "draft":
                c = st.columns([3, 1])
                sk_name = c[0].text_input("Tên skill", REF.get("name") or D.get("title") or "", key=K("skname"),
                                          placeholder="vd: Kênh kể chuyện lịch sử 3D")
                exists = bool(sk_name.strip()) and refm.slugify(sk_name) in skills
                over = c[0].checkbox("Ghi đè skill trùng tên", key=K("skover")) if exists else False
                c[1].markdown("<br>", unsafe_allow_html=True)
                if c[1].button("🧠 Tạo skill", type="primary", disabled=not sk_name.strip() or (exists and not over),
                               key=K("mkskill")):
                    slug = refm.create_skill(draft_dir, sk_name.strip(), overwrite=over)
                    D["ref_source"] = f"skill:{slug}"
                    need_save_editor(K("refsrc"))
                    proj.save()
                    st.toast(f"Đã tạo skill “{sk_name.strip()}”. Dự án nào cũng chọn lại được ở ô Đang dùng.")
                    st.rerun()
            elif src.startswith("skill:"):
                if st.button("🗑️ Xoá skill này", key=K("delskill")):
                    refm.delete_skill(src.split(":", 1)[1])
                    D["ref_source"] = ""
                    need_save_editor(K("refsrc"))
                    if D["style"] == "REF":
                        D["style"] = "RND_ALL"
                        apply_style(pick_random("RND_ALL"))
                    proj.save()
                    st.rerun()

        with st.expander("➕ Thêm tài liệu tham khảo mới", expanded=not REF):
            links_txt = st.text_area("Link video hoặc đường dẫn trên máy (mỗi dòng một mục)", key=K("reflinks"), height=90,
                                     placeholder="https://www.tiktok.com/@kenh/video/...\nhttps://www.youtube.com/watch?v=...\n"
                                                 "C:\\Users\\...\\video_mau  (thư mục hoặc file video/ảnh/tài liệu)")
            ups = st.file_uploader("Hoặc chọn file trên máy: video, ảnh, PDF, Word, văn bản", type=refm.UPLOAD_TYPES,
                                   accept_multiple_files=True, key=K("refups"))
            goal = st.text_input("Bạn muốn học theo điều gì? (tuỳ chọn)", key=K("refgoal"),
                                 placeholder="vd: cách mở đầu gây tò mò, nhịp nhanh, nét vẽ 3D như video thứ 2")
            want_speech = st.checkbox("Nghe cả lời nói trong video (chuyển giọng nói thành chữ, chạy trên máy)", True,
                                      key=K("refspeech"),
                                      help="Dùng khi video không có phụ đề. Lần đầu tải model nhận giọng nói ~480 MB.")
            links = [x.strip() for x in links_txt.splitlines() if x.strip().startswith("http")]
            local, bad_paths = refm.local_files([x for x in links_txt.splitlines() if x.strip() and not x.strip().startswith("http")])
            if local:
                st.caption("📁 Trên máy: " + ", ".join(p.name for p in local[:12]) + (" …" if len(local) > 12 else ""))
            if bad_paths:
                st.warning("Không tìm thấy (hoặc không đọc được loại file): " + "; ".join(bad_paths))
            sel = LLM.get(D["llm"])
            if sel and sel.sees_video:
                st.caption(f"🎧 {sel.label} xem & nghe trực tiếp video: lấy phong cách, **ảnh từng nhân vật** (cắt từ "
                           "khung hình gốc), **tiếng động, giọng nhân vật, nhạc nền** (cắt đúng đoạn) – lưu cùng skill.")
            else:
                st.caption(f"ℹ️ {sel.label if sel else 'Mô hình này'} chỉ xem khung hình (không nghe được tiếng): vẫn có ảnh "
                           "từng nhân vật, nhưng không có thư viện tiếng động/giọng nhân vật. Muốn có: chọn **Antigravity "
                           "CLI** ở ô Mô hình AI phía trên (miễn phí theo gói).")
            if st.button("🔍 Cho AI xem & phân tích", type="primary",
                         disabled=not (links or ups or local) or not is_ok(D["llm"]), key=K("refgo")):
                with st.status("Đang xử lý tài liệu tham khảo…", expanded=True) as status:
                    try:
                        files = [(u.name, u.getvalue()) for u in ups or []] + [(p.name, p.read_bytes()) for p in local]
                        work = proj.path / "ref.new"
                        sources = refm.collect(links, files, work, want_speech, st.write)
                        if not any(x["text"] or x["frames"] for x in sources):
                            raise ProviderError("Không lấy được nội dung nào: " +
                                                "; ".join(x["note"] for x in sources if x["note"]))
                        analysis = refm.analyze(LLM[D["llm"]], sources, work, goal, log=st.write)
                        refm.save_ref(work, refm.new_ref("", goal, sources, analysis))
                        shutil.rmtree(draft_dir, ignore_errors=True)
                        work.replace(draft_dir)
                        D["ref_source"] = "draft"
                        need_save_editor(K("refsrc"))
                        REF = active_ref()
                        D["style"] = "REF"
                        apply_style("REF")
                        need_save_editor(K("style"))
                        proj.save()
                        status.update(label="Phân tích xong", state="complete")
                        st.rerun()
                    except Exception as e:
                        status.update(label="Không phân tích được", state="error")
                        st.error(str(e))

        with st.expander("📥 Thêm skill có sẵn (từ thư mục hoặc file .zip)"):
            st.caption("Dùng khi chép skill từ máy khác (vd máy công ty → máy nhà): chọn thư mục của skill (có file "
                       "skill.json), thư mục chứa nhiều skill, hoặc file .zip của chúng. Skill nằm trong "
                       f"`{refm.SKILLS_DIR}`.")
            pk = K("skimport")
            c = st.columns([5, 2, 2])
            if c[1].button("📁 Chọn thư mục…", key=pk + "pick", help="Mở hộp thoại chọn thư mục của Windows"):
                chosen_dir = pick_folder("Chọn thư mục chứa skill")
                if chosen_dir:
                    st.session_state[pk + "path"] = chosen_dir
            if c[2].button("📂 Mở thư mục skills", key=pk + "open", help="Mở thư mục skills trong File Explorer để "
                                                                       "chép skill sang máy khác"):
                open_in_explorer(refm.SKILLS_DIR)
            imp_path = c[0].text_input("Thư mục / file .zip", key=pk + "path",
                                       placeholder="vd D:\\skill_meo_beo  hoặc  D:\\skills.zip")
            folder_path = imp_path.strip() if not imp_path.strip().lower().endswith(".zip") else ""
            if folder_path:
                fp = Path(folder_path.strip('"'))
                found = skills_in(folder_path, fp.stat().st_mtime_ns if fp.is_dir() else 0)
                if found:
                    st.caption("Tìm thấy: " + ", ".join(f"**{x}**" for x in found))
                else:
                    st.warning("Thư mục này không có skill (cần file skill.json).")
            over_imp = st.checkbox("Ghi đè skill trùng tên (không chọn: thêm bản mới có hậu tố -2)", key=pk + "over")
            if st.button("📥 Thêm skill", key=pk + "go", type="primary", disabled=not imp_path.strip()):
                try:
                    slugs = refm.import_skills(imp_path, overwrite=over_imp)
                    if len(slugs) == 1:  # một skill: dùng luôn cho dự án này
                        use_ref_source(f"skill:{slugs[0]}")
                    st.toast(f"Đã thêm {len(slugs)} skill: {', '.join(slugs)}")
                    st.rerun()
                except Exception as e:
                    st.error(str(e))

    if st.toggle("✏️ Sửa tay mô tả phong cách & nhân vật (chèn vào mọi prompt hình)", value=style == "CUSTOM",
                 key=K("manualstyle")):
        D["style_anchor"] = st.text_area("Phong cách (tiếng Anh)", D["style_anchor"], key=K("anchor"))
        D["character"] = st.text_input("Nhân vật chính (tiếng Anh)", D["character"], key=K("character"))
    proj.save()

    # ---------- đạo diễn AI: duyệt lại kịch bản + lên shot theo sức của model video
    with st.container(border=True):
        dc = st.columns([3, 3])
        D["director"] = dc[0].toggle(
            "🎬 Đạo diễn AI duyệt lại kịch bản", bool(D.get("director", True)), key=K("director"),
            help="Sau bản nháp, cùng mô hình AI ở trên đóng vai đạo diễn: làm mở bài cuốn hơn, prompt từng shot chi "
                 "tiết hơn (ngoại hình, đạo cụ, ánh sáng), giữ liền mạch giữa các shot và chỉnh chuyển động hợp với "
                 "model video. Thêm 1 lượt gọi AI (~1–3 phút); CLI theo gói (Antigravity, Codex, Claude) không tốn "
                 "tiền theo lượt.")
        tier_keys = list(director.TIERS)
        cur_tier = D.get("motion_tier") if D.get("motion_tier") in tier_keys else "auto"
        D["motion_tier"] = dc[1].selectbox(
            "Chuyển động hợp với model video", tier_keys, index=tier_keys.index(cur_tier), key=K("motion_tier"),
            format_func=director.TIERS.get,
            help="Model mở nhỏ (Wan 5B, LTX, Hunyuan trên Colab / card NVIDIA) dễ méo mặt, vỡ dáng khi nhân vật đi "
                 "lại, quay người hay máy quay chạy nhanh: chọn mục này để mỗi shot chỉ có một cử động nhỏ, máy quay "
                 "ổn định, ưu tiên cận cảnh. Google Flow / Omni / Veo / Kling chịu được hành động phức tạp.")
        planned = D["video"].get("provider") or next(
            (p.pid for p in VIDEO_PROVIDERS if p.available and not p.single_shot and is_ok(p.pid)), "")
        TIER = director.motion_tier(planned, D["motion_tier"])
        if D["motion_tier"] == "auto":
            dc[1].caption(f"Đang theo: {director.TIERS[TIER]}"
                          + (f" (nguồn {VIDEO[planned].label.split(' (')[0]})" if planned in VIDEO else ""))
        if D.get("director_notes"):
            st.caption("🎬 Lần trước đạo diễn đã sửa: " + " · ".join(D["director_notes"]))

    overwrite_ok = True
    if proj.scenes:
        overwrite_ok = st.checkbox("Viết lại sẽ thay toàn bộ kịch bản hiện tại (các clip đã tạo sẽ không khớp nữa)",
                                   key=K("overwrite"))
    if st.button("✍️ Viết kịch bản", type="primary", disabled=not (D["topic"].strip() or REF) or not overwrite_ok):
        with st.status(f"{LLM[D['llm']].label} đang viết kịch bản...", expanded=True) as wstat:
            try:
                used = REF_STYLE if D["style"] == "REF" else STYLES[D.get("style_pick") or D["style"]]
                res = generate_script(LLM[D["llm"]], D["topic"],
                                      {"name": used["name"], "anchor": D["style_anchor"], "character": D["character"]},
                                      D["aspect"], D["total_seconds"], D["clip_seconds"], D["primary_lang"], D["extra"],
                                      refm.script_context(REF), shot_seconds=D.get("shot_seconds", 0),
                                      cast_ids=[c["id"] for c in refm.cast_of(REF)],
                                      sound_ids=[s["id"] for s in refm.sounds_of(REF)],
                                      tier=TIER, direct=D["director"], log=wstat.write)
                D["title"] = res["title"] or D["name"]
                D["director_notes"] = res.get("notes") or []
                D["script_ref"] = refm.ref_uid(REF)  # id nhân vật/tiếng trong kịch bản thuộc bộ tài liệu này
                if res["character"] and used["kind"] != "stick":  # 2D/3D/tuỳ chỉnh: nhân vật hợp với chủ đề
                    D["character"] = res["character"]
                    need_save_editor(K("character"))
                D["scenes"] = [{"id": uuid.uuid4().hex[:8], "narration": {D["primary_lang"]: s["narration"]},
                                "visual_prompt": s["visual_prompt"], "shots": s["shots"], "sound": s.get("sound", "")}
                               for s in res["scenes"]]
                proj.save()
                reset_scene_editor()
                st.rerun()
            except ProviderError as e:
                st.error(str(e))

    if proj.scenes:
        st.markdown(f"#### 📝 {D.get('title') or D['name']}")
        D["title"] = st.text_input("Tiêu đề", D.get("title", ""), key=K("title"))
        pl = D["primary_lang"]
        nsh = min(MAX_SHOTS, max([len(scene_shots(s)) for s in proj.scenes]
                                 + [shots_per_scene(D["clip_seconds"], D.get("shot_seconds", 0))]))
        cols = st.columns([1, 1, 2])
        if nsh < MAX_SHOTS and cols[0].button("➕ Thêm cột shot", help="Thêm một shot (góc máy) cho mỗi cảnh; để trống "
                                                                         "ô nào thì cảnh đó không dùng shot ấy."):
            for s in proj.scenes:
                scene_shots(s).append({"prompt": "", "end": ""})
            proj.save()
            reset_scene_editor()
            st.rerun()
        show_end = cols[1].toggle("Cột 'ảnh cuối'", bool(D["video"].get("end_frames")), key=K("show_end"),
                                  help="Mô tả khung hình KẾT THÚC của mỗi shot (dùng khi bật 'Ảnh đầu + ảnh cuối' ở bước 2).")
        CAST = refm.cast_of(REF)
        SNDS = {s["id"]: s for s in refm.sounds_of(REF)}
        show_cs = bool(CAST or SNDS) and cols[2].toggle(
            "Cột nhân vật & 🔊 tiếng động của từng shot", True, key=K("show_cs"),
            help="Nhân vật nào có trong shot (ảnh của họ được gửi kèm khi vẽ) và tiếng nào trong thư viện âm thanh phát "
                 "ở giây thứ mấy của shot, dạng snd03@1.5 (cách nhau dấu phẩy).")
        name_of = {c["id"]: c["name"] for c in CAST}
        id_of = ({n.strip().lower(): c["id"] for c in CAST for n in c.get("aka") or []}
                 | {c["name"].lower(): c["id"] for c in CAST} | {c["id"]: c["id"] for c in CAST})
        ids_ok = script_ids_ok()
        if not ids_ok and proj.scenes:
            st.warning("⚠️ Kịch bản này viết với bộ tài liệu/skill khác: nhân vật được đoán theo tên trong prompt, "
                       "tiếng động 🔊 của bộ cũ không dùng. Kiểm tra cột nhân vật rồi bấm **💾 Lưu kịch bản** để gắn "
                       "với bộ tài liệu đang dùng.")
        SH = [f"Shot {j + 1} (EN)" for j in range(nsh)]
        EN = [f"Shot {j + 1} · cuối (EN)" for j in range(nsh)] if show_end else []
        CS = [f"Shot {j + 1} · nhân vật" for j in range(nsh)] if show_cs and CAST else []
        FX = [f"Shot {j + 1} · 🔊" for j in range(nsh)] if show_cs and SNDS else []
        rows = []
        for s in proj.scenes:
            shots = scene_shots(s)
            row = {"id": s["id"], "Lời thoại": s["narration"].get(pl, "")}
            for j in range(nsh):
                x = shots[j] if j < len(shots) else {}
                row[SH[j]] = named(x.get("prompt", ""))  # nhân vật đã đổi tên → hiện tên mới (lưu là ghi luôn)
                if show_end:
                    row[EN[j]] = named(x.get("end", ""))
                if CS:
                    row[CS[j]] = ", ".join(name_of[i] for i in shot_cast_ids(x, CAST)) if x.get("prompt") else ""
                if FX:
                    row[FX[j]] = ", ".join(f"{f['id']}@{f['at']:g}" for f in x.get("sfx") or []
                                           if ids_ok and f.get("id") in SNDS)
            row["Âm thanh (EN)"] = s.get("sound", "")
            rows.append(row)
        per_shot = [c for j in range(nsh) for c in [SH[j], *(EN[j:j + 1]), *(CS[j:j + 1]), *(FX[j:j + 1])]]
        df = pd.DataFrame(rows, columns=["id", "Lời thoại", *per_shot, "Âm thanh (EN)"])
        order = [c for c in df.columns if c != "id"]
        ccfg = {"Lời thoại": st.column_config.TextColumn(width="large"),
                "Âm thanh (EN)": st.column_config.TextColumn(
                    width="medium", help="Tiếng động/không khí của cảnh, gửi cho model video có tạo tiếng (Veo 3, Omni, Sora 2...)")}
        for j in range(nsh):
            ccfg[SH[j]] = st.column_config.TextColumn(
                width="large", help="Prompt kiểu Flow: chủ thể + hành động, bối cảnh, góc máy, ống kính, không khí. "
                                    "Mỗi shot là một góc máy riêng, ghép bằng cú cắt.")
            if show_end:
                ccfg[EN[j]] = st.column_config.TextColumn(width="medium", help="Khung hình cuối của shot trông thế nào.")
            if CS:
                ccfg[CS[j]] = st.column_config.TextColumn(
                    width="small", help="Tên nhân vật có trong shot, cách nhau dấu phẩy: " + ", ".join(name_of.values()))
            if FX:
                ccfg[FX[j]] = st.column_config.TextColumn(
                    width="small", help="id@giây, vd snd03@1.5. Thư viện: " + "; ".join(
                        f"{i} = {refm.sound_label(s)}" for i, s in SNDS.items()))
        edited = st.data_editor(df, num_rows="dynamic", width="stretch", hide_index=False,
                                key=K(f"scene_editor_{nsh}_{int(show_end)}_{len(CS)}{len(FX)}"), column_order=order,
                                column_config=ccfg)
        st.caption("Sửa trực tiếp trong bảng (thêm/xoá dòng được), rồi bấm **Lưu kịch bản**. Mỗi cột Shot là một góc máy "
                   "của cảnh (như Flow · Scenebuilder); để trống thì cảnh đó ít shot hơn.")

        def cell(row, col) -> str:
            v = row.get(col)
            return str(v).strip() if isinstance(v, str) else ""

        if st.button("💾 Lưu kịch bản"):
            old = {s["id"]: s for s in proj.scenes}
            new_scenes = []
            for _, row in edited.iterrows():
                sid = row.get("id") if isinstance(row.get("id"), str) else None
                sc = old.get(sid, {"id": uuid.uuid4().hex[:8], "narration": {}})
                sc["narration"][pl] = cell(row, "Lời thoại")
                prev = scene_shots(sc) if sid in old else []
                shots = []
                for j in range(nsh):
                    x = dict(prev[j]) if j < len(prev) else {}
                    x["prompt"] = cell(row, SH[j])
                    if show_end:
                        x["end"] = cell(row, EN[j])
                    x.setdefault("end", "")
                    if CS:
                        x["cast"] = list(dict.fromkeys(id_of[n.strip().lower()] for n in cell(row, CS[j]).split(",")
                                                       if n.strip().lower() in id_of))
                    if FX:
                        x["sfx"] = parse_sfx([t for t in cell(row, FX[j]).split(",") if t.strip()], list(SNDS),
                                             float(D["clip_seconds"]))
                    shots.append(x)
                shots += [dict(x) for x in prev[nsh:]]  # shot ngoài số cột đang hiện: giữ nguyên
                while len(shots) > 1 and not shots[-1]["prompt"] and not shots[-1].get("frame"):
                    shots.pop()  # bỏ cột shot trống ở cuối
                sc["shots"] = shots
                sc["visual_prompt"] = next((x["prompt"] for x in shots if x["prompt"]), "")
                sc["sound"] = cell(row, "Âm thanh (EN)")
                new_scenes.append(sc)
            D["scenes"] = new_scenes
            if CS or FX:  # cột nhân vật/tiếng vừa lưu theo bộ tài liệu đang dùng
                D["script_ref"] = refm.ref_uid(REF)
            proj.save()
            reset_scene_editor()
            st.success("Đã lưu.")
            st.rerun()
        with st.expander("Xem prompt đầy đủ gửi cho model video (cảnh 1 · shot 1)"):
            st.code(build_prompt(D["style_anchor"], D["character"], scene_shots(proj.scenes[0])[0]["prompt"]), language=None)
        proj.save()

# ================================================================= 2️⃣ TẠO VIDEO
with tabs[2]:
    st.subheader("2. Hình ảnh & video từng cảnh")
    if not proj.scenes:
        st.info("Viết kịch bản ở bước 1 trước.")
    else:
        V = D["video"]
        I = D.setdefault("image", {"provider": "", "price_per_image": 0.04, "use_ref": True})
        # chỉ làm một đoạn cảnh (thử nhanh cảnh 1–2 trước khi làm cả video): áp dụng cho nút tạo ảnh và tạo video
        n_sc = len(proj.scenes)
        lo, hi = (D.get("scene_range") or [1, n_sc])[:2]
        lo, hi = max(1, min(int(lo), n_sc)), max(1, min(int(hi), n_sc))
        if n_sc > 1:
            lo, hi = st.select_slider("Làm cảnh", options=list(range(1, n_sc + 1)), value=(min(lo, hi), max(lo, hi)),
                                      key=K("scrange"), format_func=lambda k: f"cảnh {k}",
                                      help="Nút 🎨 Tạo ảnh khung hình và 🎬 Tạo video chỉ làm các cảnh trong khoảng này "
                                           "(vd thử cảnh 1–2 trước). Kéo hết hai đầu = cả video.")
        D["scene_range"] = [lo, hi]
        SCN = set(range(lo - 1, hi))
        if len(SCN) < n_sc:
            st.caption(f"🎯 Đang làm cảnh {lo}–{hi} / {n_sc}: xem clip từng cảnh ở danh sách bên dưới. Xuất video ở "
                           "bước 4 cần đủ clip của mọi cảnh.")
        I2V_CAPABLE = {"fal", "replicate", "veo", "omni", "sora", "colab", "local", "demo", "gflow"}

        # ---------- nguồn video
        vids = [p.pid for p in VIDEO_PROVIDERS if p.available]
        vids.sort(key=lambda x: (VIDEO[x].single_shot, not is_ok(x)))  # video AI thật đã kết nối lên đầu
        if V.get("provider") not in vids:
            V["provider"] = vids[0]
        cols = st.columns([2, 3])
        V["provider"] = cols[0].selectbox("Nguồn tạo video", vids, index=vids.index(V["provider"]) if V["provider"] in vids else 0,
                                          format_func=lambda pid: label_with_status(VIDEO[pid]), key=K("vprov"))
        vp = VIDEO[V["provider"]]
        if vp.needs_image:
            use_image = True
            cols[0].caption("🖼️ Nguồn này dựng video từ ảnh khung hình của từng cảnh.")
        elif V["provider"] in I2V_CAPABLE:
            use_image = cols[0].checkbox("🖼️ Bắt đầu từ ảnh khung hình (image-to-video, giữ nhân vật đồng nhất)",
                                         bool(V.get("use_image")), key=K("use_image"))
        else:
            use_image = False
        V["use_image"] = use_image
        with cols[1]:
            if vp.single_shot:  # ảnh tĩnh + zoom, demo
                model = V["provider"]
                if V["provider"] == "demo":
                    real = [VIDEO[x].label for x in vids if x not in FREE and is_ok(x)]
                    st.warning("⚠️ **Demo KHÔNG phải video AI.** Không có ảnh khung hình thì nó chỉ vẽ một người que đứng yên. "
                               + (f"Bạn đã kết nối: **{', '.join(real)}**." if real else
                                  "Rẻ nhất: **Ảnh tĩnh + zoom/lia máy**. Video AI chuyển động thật: kết nối fal.ai, Veo, Sora, Replicate hoặc Colab."))
                else:
                    real = [VIDEO[x].label for x in vids if x not in FREE and is_ok(x)]
                    st.warning("⚠️ **Đây KHÔNG phải video AI**: ảnh đứng yên, app chỉ zoom/lia máy. Nhân vật không cử động. "
                               + (f"Muốn chuyển động thật như video Gemini: chọn **{real[0]}**." if real else
                                  "Muốn chuyển động thật như video Gemini: kết nối Veo, fal.ai, Sora, Replicate hoặc Colab."))
            elif not is_ok(V["provider"]):
                model = ""
                st.warning("Chưa kết nối. Vào tab ⚙️ Kết nối, nhập key/URL và bấm Kết nối.")
            else:
                filt = None
                if V["provider"] in ("fal", "replicate", "colab", "local"):
                    filt = (lambda m: any(h in m for h in I2V_HINTS)) if use_image else \
                        (lambda m: not any(h in m for h in I2V_HINTS))
                model = model_selector(vp, K(f"vmodel_{int(use_image)}"), filt)
                if use_image and model and V["provider"] in ("fal", "replicate"):
                    st.caption("Đang lọc các model image-to-video.")
        if model and model != V.get("model"):
            V["model"] = model
            V["params"] = {}

        # ---------- tham số model video (dựng trước: số shot / số đoạn quyết định cách dựng cảnh và ảnh cần vẽ)
        static = vp.single_shot  # ảnh tĩnh + zoom, demo: một ảnh cho cả cảnh
        if model:
            params_for = f"{D['aspect']}|{D['clip_seconds']}"  # đổi khung hình/độ dài cảnh → dựng lại tham số
            if not V.get("params") or V.get("params_for") != params_for:
                try:
                    V["params"] = vp.default_params(model, D["aspect"], D["clip_seconds"])
                except Exception as e:
                    st.warning(f"Không đọc được schema của model: {e}")
                    V["params"] = {}
                V["params_for"] = params_for
                need_save_editor(K("vparams"))
            # giá tham khảo theo model + tham số (Omni: bảng giá), tra 1 lần mỗi
            # lần đổi model/khung hình/độ dài; dự án cũ đã có giá người dùng nhập thì giữ nguyên
            price_for = f"{V['provider']}|{model}|{params_for}"
            if V.get("price_for") != price_for and V["provider"] not in COST_FREE:
                if V.get("price_for") or not V.get("price_per_second"):
                    try:
                        pps = vp.price_per_second(model, V["params"])
                    except Exception:
                        pps = None
                    if pps is not None:
                        V["price_per_second"] = pps
                        need_save_editor(K("price_0"))
                V["price_for"] = price_for
        try:
            vprops = vp.schema(model) if model else {}
        except Exception:
            vprops = {}

        def used_shots(sc: dict) -> list[dict]:
            """Các shot sẽ dựng của cảnh (bỏ shot trống). Nguồn ảnh tĩnh/demo: chỉ shot 1."""
            sh = active_shots(scene_shots(sc))
            return sh[:1] if static else sh

        try:
            end_ok = bool(model) and use_image and not static and vp.supports_end_image(model)
            cond_ok = bool(model) and not static and vp.supports_cond_video(model)
        except Exception:
            end_ok = cond_ok = False
        if model and not static:
            with st.container(border=True):
                st.markdown("#### 🎬 Dựng cảnh kiểu Google Flow")
                k_max = max(len(used_shots(s)) for s in proj.scenes)
                per0 = float(D["clip_seconds"]) / k_max
                cap = clip_seconds(fit_duration(vprops, {**V.get("params", {}), "_aspect": D["aspect"]}, 999), 999)
                if k_max > 1:
                    st.markdown(f"✂️ Mỗi cảnh {D['clip_seconds']}s = **{k_max} shot × ~{per0:.1f}s** (như Flow · "
                                "Scenebuilder / Jump to): mỗi shot bắt đầu từ ảnh khung hình riêng của nó và ghép với "
                                "shot trước bằng cú cắt, không nối từ khung hình cuối đã nhoè.")
                else:
                    st.caption(f"Mỗi cảnh 1 shot {D['clip_seconds']}s. Muốn cắt nhiều góc máy như Flow: chọn "
                               "'Độ dài mỗi shot' nhỏ hơn ở bước 1 rồi viết lại kịch bản, hoặc điền cột Shot 2 trong "
                               "bảng kịch bản.")
                if per0 > cap + 0.25:
                    if cond_ok:
                        st.markdown(f"🔗 Shot ~{per0:.1f}s dài hơn mức model tạo một lần ({cap:g}s) → **nối dài như "
                                    "Flow · Extend**: đoạn sau tạo tiếp từ 17 khung hình cuối của đoạn trước, giữ hướng "
                                    "và tốc độ chuyển động.")
                    else:
                        st.warning(f"🔗 Shot ~{per0:.1f}s dài hơn mức model tạo một lần ({cap:g}s) → đoạn sau nối từ "
                                   "1 khung hình cuối của đoạn trước (dễ mờ dần, lộ chỗ nối). Nên chọn 'Độ dài mỗi "
                                   f"shot' ≤ {cap:g}s ở bước 1, hoặc dùng ltx-video-0.9.5-i2v (nối từ 17 khung cuối).")
                if use_image:
                    val = st.checkbox("🎯 Ảnh đầu + ảnh cuối cho mỗi shot (như Flow · Frames to Video)",
                                      bool(V.get("end_frames")) and end_ok, disabled=not end_ok, key=K("endframes"),
                                      help="Vẽ thêm ảnh khung hình KẾT THÚC của mỗi shot (theo cột 'cuối' của kịch bản); "
                                           "model tạo chuyển động đi từ ảnh đầu tới ảnh cuối nên hành động đúng ý, ít "
                                           "trôi hình. Tốn thêm 1 ảnh mỗi shot.")
                    if end_ok:
                        V["end_frames"] = val
                    else:
                        st.caption("Model này không nhận ảnh cuối. Có ảnh cuối: ltx-video-0.9.5-i2v và "
                                   "wan2.1-flf2v-14b-720p (Colab), Gemini Omni Flash, model fal có end_image / "
                                   "tail_image (vd Kling). Wan 2.2 5B chỉ nhận ảnh đầu.")
        use_end = end_ok and bool(V.get("end_frames"))

        # ---------- ảnh nhân vật + ảnh khung hình
        char_path = proj.path / D["character_image"] if D.get("character_image") else None
        char_path = char_path if char_path and char_path.exists() else None
        style_refs = refm.style_ref_paths(REF) if D["style"] == "REF" else []
        CAST_IMG = [c for c in refm.cast_of(REF) if c["path"]]  # nhân vật có ảnh thật cắt từ tài liệu
        CAST_BY_ID = {c["id"]: c for c in CAST_IMG}
        FK = {"start": ("frame", "frame_sig", "frame_qa", "frame_error"),
              "end": ("end_frame", "end_sig", "end_qa", "end_error")}
        KINDS = ("start", "end") if use_end else ("start",)

        def shot_frame(i: int, j: int, kind: str = "start") -> Path | None:
            shots = used_shots(proj.scenes[i])
            rel = shots[j].get(FK[kind][0]) if j < len(shots) else None
            p = proj.path / rel if rel else None
            return p if p and p.exists() else None

        def frame_label(key) -> str:
            i, j, kind = key
            many = len(used_shots(proj.scenes[i])) > 1
            return f"Cảnh {i + 1}" + (f" · shot {j + 1}" if many else "") + (" · ảnh cuối" if kind == "end" else "")

        imodel = ""
        if use_image:
            with st.container(border=True):
                st.markdown("#### 🖼️ Ảnh khung hình cho từng " + ("cảnh" if static else "shot"))
                iids = [p.pid for p in IMAGE_PROVIDERS]
                iids.sort(key=lambda x: (x in FREE, not is_ok(x)))  # nguồn thật đã kết nối lên đầu
                if I.get("provider") not in iids:
                    I["provider"] = iids[0]
                cols = st.columns([2, 3])
                I["provider"] = cols[0].selectbox("Nguồn tạo ảnh", iids, index=iids.index(I["provider"]),
                                                  format_func=lambda pid: label_with_status(IMG[pid]), key=K("iprov"))
                ip = IMG[I["provider"]]
                with cols[1]:
                    if I["provider"] == "demo_img":
                        imodel = "demo"
                        st.caption("Ảnh demo: người que đơn giản + chữ mô tả, để thử quy trình miễn phí.")
                    elif not is_ok(I["provider"]):
                        imodel = ""
                        st.warning("Chưa kết nối nguồn ảnh này (tab ⚙️ Kết nối → 🖼️ Tạo ảnh).")
                    else:
                        imodel = model_selector(ip, K("imodel"))
                        if I["provider"] in LINKED:
                            st.caption("Ảnh vẽ trên GPU của worker, miễn phí. Ảnh đầu tiên lâu (tải model ~8 GB); "
                                       "worker vẽ lần lượt từng ảnh.")
                        elif I["provider"] in PLAN_IMG:
                            st.caption("Vẽ bằng công cụ tạo ảnh có sẵn trong gói đăng ký: không tính tiền theo ảnh, "
                                       "mỗi ảnh ~1–2 phút. Nhận nhiều ảnh mẫu cùng lúc (nhân vật + phong cách).")
                # worker có model vẽ theo nhiều ảnh mẫu (FLUX.2 klein): giữ nhân vật như Nano Banana
                worker_multi = I["provider"] in LINKED and bool(imodel) and ip.ref_cap(imodel) > 1
                if CAST_IMG and I["provider"] not in MULTI_REF_IMG and not worker_multi:
                    better = next((IMG[x].label for x in PLAN_IMG if is_ok(x)), None)
                    st.warning("⚠️ Nguồn ảnh này " + ("chỉ nhận 1 ảnh mẫu (SDXL) hoặc không nhận ảnh mẫu (FLUX)"
                                                      if I["provider"] in LINKED else "không nhận ảnh mẫu") +
                               ", nên nhân vật sẽ không giống video gốc bằng. " +
                               (f"Nên chọn **{better}** (miễn phí theo gói, nhận ảnh của từng nhân vật)." if better else
                                "Nên kết nối **Antigravity CLI (Nano Banana)** ở tab ⚙️ Kết nối → 🖼️ Tạo ảnh: miễn phí "
                                "theo gói, nhận ảnh của từng nhân vật nên vẽ giống video gốc."))
                worker_img = I["provider"] in LINKED
                long_prompt = worker_img and is_long_prompt_model(imodel)  # FLUX: prompt dài, không ảnh tham chiếu
                ref_ok = not worker_img or (bool(imodel) and ip.ref_cap(imodel) > 0)
                # AI chấm ảnh: mặc định mô hình ở bước 1, đổi được (vd vẽ bằng Antigravity, chấm bằng Codex)
                qa_ids = [p.pid for p in LLM_PROVIDERS if p.available and is_ok(p.pid) and p.sees_images]
                want_qa = st.session_state.get(K("iqallm"), I.get("qa_llm") or D.get("llm"))
                qa_pid = want_qa if want_qa in qa_ids else (D.get("llm") if D.get("llm") in qa_ids else
                                                            (qa_ids[0] if qa_ids else ""))
                llm_p = LLM.get(qa_pid)
                qa_possible = bool(llm_p)
                others = (REF or {}).get("analysis", {}).get("other_characters") or ""
                others = "; ".join(others) if isinstance(others, list) else str(others)

                def draw_checked(prompt: str, out: Path, visual: str, refs: list[Path], aspect: str, log,
                                 seed: int | None = None, qa_cast: list[tuple[dict, Path]] | None = None
                                 ) -> tuple[dict | None, int | None]:
                    """Vẽ một ảnh; bật AI kiểm tra thì chấm + vẽ lại tối đa N lần, giữ ảnh điểm cao nhất.
                    Trả về (kết quả chấm, seed của ảnh được giữ). Seed chỉ dùng cho worker (FLUX/SDXL): ảnh cuối của
                    shot vẽ cùng seed với ảnh đầu để giữ bố cục, màu sắc giống nhau.
                    qa_cast = nhân vật của shot kèm ảnh thật: AI chấm so từng nhân vật với ảnh thật của nó."""
                    if qa_cast is not None:  # nhân vật lấy từ tài liệu: chỉ những nhân vật có trong shot này
                        q_char = (cast_text([(c["name"], c["look"]) for c, _ in qa_cast])
                                  or "(none: only what the scene description names)")
                        q_refs, q_others = [(c["name"], p) for c, p in qa_cast], ""
                    else:
                        q_char, q_refs, q_others = D["character"], None, others
                    tries = itertools.count()

                    def draw(pr, dst):
                        kw = {"seed": seed + next(tries)} if worker_img and seed is not None else {}
                        ip.generate(imodel, pr, aspect, refs, dst, log, **kw)
                    if not (qa_possible and I.get("qa", True)):
                        tmp = out.with_name(out.stem + ".new" + out.suffix)
                        draw(prompt, tmp)
                        tmp.replace(out)
                        return None, seed
                    res = qa.best_of(draw, lambda path: qa.check_image(llm_p, path, visual, q_char, D["style_anchor"],
                                                                      q_others, refs=q_refs),
                                     prompt, out, int(I.get("qa_tries", 3)), log)
                    return res, (seed + int((res or {}).get("try", 0)) if seed is not None else None)

                left, right = st.columns([1, 2])
                with left:
                    st.markdown("**🧍 Nhân vật tham chiếu**")
                    cast_mode = False
                    if CAST_IMG:
                        CSRC = {"ref": f"📚 Ảnh nhân vật từ tài liệu ({len(CAST_IMG)} nhân vật)",
                                "own": "🧍 Ảnh nhân vật riêng của dự án"}
                        I["char_src"] = st.radio("Lấy nhân vật từ", list(CSRC), format_func=CSRC.get,
                                                 index=0 if I.get("char_src", "ref") == "ref" else 1, key=K("charsrc"),
                                                 help="Tài liệu: mỗi shot gửi kèm ảnh thật (cắt từ video gốc) của đúng "
                                                      "những nhân vật có trong shot đó → giống video gốc nhất.")
                        cast_mode = I["char_src"] == "ref"
                    if cast_mode:
                        cc = st.columns(min(3, len(CAST_IMG)))
                        for n, c in enumerate(CAST_IMG):
                            cc[n % len(cc)].image(str(c["path"]), caption=("⭐ " if c.get("main") else "") + c["name"],
                                                  width="stretch")
                        st.caption("Sửa / cắt lại ảnh nhân vật ở bước 1 → 📚 Tài liệu tham khảo → 🎭. Nhân vật của từng "
                                   "shot: cột 'nhân vật' trong bảng kịch bản.")
                    elif char_path:
                        st.image(str(char_path), width="stretch")
                        if D.get("character_qa"):
                            st.caption(qa_caption(D["character_qa"]))
                    else:
                        st.caption("Chưa có. Tạo bằng AI hoặc tải ảnh của bạn lên. Ảnh này được gửi kèm khi vẽ mọi cảnh "
                                   "để nhân vật giống nhau.")
                    if not cast_mode and st.button("✨ Tạo ảnh nhân vật", key=K("mkchar"), disabled=not imodel):
                        with st.spinner("Đang vẽ ảnh nhân vật..."):
                            try:
                                char_prompt = character_portrait_prompt if I["provider"] in LINKED else character_sheet_prompt
                                D["character_qa"] = draw_checked(
                                    char_prompt(D["style_anchor"], D["character"], len(style_refs)),
                                    proj.path / "character.png", "Full body character portrait of the main character "
                                    "alone on a plain background.", style_refs, "16:9", lambda m: None)[0]
                                D["character_image"] = "character.png"
                                proj.save()
                                st.rerun()
                            except Exception as e:
                                st.error(str(e))
                    up = None if cast_mode else st.file_uploader("Hoặc tải ảnh nhân vật lên",
                                                                 type=["png", "jpg", "jpeg", "webp"], key=K("charup"))
                    if up is not None:
                        data = up.getvalue()
                        if hashlib.sha1(data).hexdigest()[:10] != D.get("character_upload"):
                            media.to_png(data, proj.path / "character.png")
                            D["character_image"], D["character_upload"] = "character.png", hashlib.sha1(data).hexdigest()[:10]
                            D.pop("character_qa", None)
                            proj.save()
                            st.rerun()
                with right:
                    I["use_ref"] = st.checkbox("Gửi kèm ảnh nhân vật khi vẽ từng cảnh", bool(I.get("use_ref", True)),
                                               key=K("useref"), disabled=not (char_path or cast_mode) or not ref_ok)
                    use_ref = bool(I["use_ref"] and (char_path or cast_mode) and ref_ok)
                    if not ref_ok:
                        st.caption(f"ℹ️ {imodel or 'Model này'} không nhận ảnh tham chiếu: nhân vật được giữ giống nhau nhờ mô tả nhân vật "
                                   "đầy đủ (bước 1) đưa vào prompt mọi cảnh.")
                    elif cast_mode and use_ref:
                        st.caption(f"Mỗi shot gửi kèm ảnh của tối đa {MAX_CAST_REFS} nhân vật có trong shot đó, đặt tên "
                                   "từng ảnh trong prompt (ảnh 1 là ai, ảnh 2 là ai…)."
                                   + (" Worker SDXL chỉ dùng được ảnh đầu tiên." if worker_img and not worker_multi
                                      else ""))
                    use_style = False
                    if style_refs and ref_ok:
                        I["use_style_refs"] = st.checkbox(f"Gửi kèm {len(style_refs)} ảnh mẫu phong cách từ tài liệu tham khảo",
                                                          bool(I.get("use_style_refs", True)), key=K("usestyle"),
                                                          help="Giúp AI vẽ đúng nét như video mẫu. Nguồn Colab (SDXL) chỉ dùng "
                                                               "được 1 ảnh tham chiếu nên sẽ ưu tiên ảnh nhân vật.")
                        use_style = bool(I["use_style_refs"])
                    # có ảnh nhân vật thật thì bớt ảnh phong cách (ảnh nhân vật đã mang phong cách của video gốc)
                    srefs = (style_refs[:2] if cast_mode and use_ref else style_refs) if use_style else []
                    ref_sig = (fhash(char_path) if use_ref and not cast_mode else "") + "".join(fhash(x) for x in srefs)
                    base_refs = ([char_path] if use_ref and not cast_mode else []) + srefs

                    def shot_cast(sh: dict) -> list[tuple[dict, Path]]:
                        """Nhân vật (có ảnh thật) của một shot, theo thứ tự kịch bản ghi."""
                        if not cast_mode:
                            return []
                        return [(CAST_BY_ID[x], CAST_BY_ID[x]["path"]) for x in shot_cast_ids(sh, CAST_IMG)][:MAX_CAST_REFS]

                    def ref_room() -> int:
                        """Số ảnh mẫu tối đa nguồn vẽ nhận mỗi lần (gửi thừa thì công cụ bỏ bớt hoặc báo lỗi)."""
                        if worker_img:
                            return ip.ref_cap(imodel) if worker_multi else 1
                        if I["provider"] == "agy_img":
                            return 3  # công cụ vẽ ảnh của Antigravity nhận tối đa 3 ảnh
                        if I["provider"] == "gflow_img":
                            return IMG["gflow_img"].REF_CAP.get(imodel or "nano2", 3)
                        return 99

                    def frame_spec(i: int, j: int, kind: str) -> dict:
                        """Prompt, ảnh tham chiếu và chữ ký của một ảnh khung hình (ảnh đầu / ảnh cuối của shot).
                        Nguồn vẽ nhận ít ảnh mẫu: ưu tiên ảnh đầu của shot (khi vẽ ảnh cuối) → ảnh nhân vật → ảnh
                        phong cách; nhân vật không còn chỗ gửi ảnh thì tả bằng chữ (prompt không nhắc ảnh không gửi)."""
                        sh = used_shots(proj.scenes[i])[j]
                        end = kind == "end"
                        start = shot_frame(i, j, "start") if end else None
                        first = [start] if start else []  # ảnh cuối: ảnh đầu của shot là ảnh tham chiếu thứ nhất
                        room = max(0, ref_room() - len(first))
                        all_cast = shot_cast(sh)
                        cast = all_cast[:room] if use_ref and not (worker_img and not worker_multi) else all_cast
                        text_only = [(c["name"], c["look"]) for c, _ in all_cast[len(cast):]]
                        pairs = [(c["name"], c["look"]) for c, _ in cast]
                        cast_refs = [p for _, p in cast] if use_ref else []
                        # ảnh phong cách: chỉ gửi phần chỗ còn lại sau ảnh đầu + ảnh nhân vật
                        srefs_f = (srefs[:max(0, room - len(cast_refs))] if cast_mode else
                                   srefs[:max(0, room - (1 if use_ref and char_path else 0))])
                        char_txt = (cast_text(pairs) if pairs else "") if cast_mode else D["character"]
                        tail = ("|ref:" + ref_sig + "|" + D["aspect"]
                                + ("|cast:" + "".join(fhash(p) for p in cast_refs) if cast_mode else ""))
                        sh = {**sh, "prompt": named(sh["prompt"]), "end": named(sh.get("end", ""))}  # tên nhân vật mới
                        visual = end_visual(sh.get("end", ""), sh["prompt"]) if end else sh["prompt"]
                        if worker_img and not worker_multi:  # model mở: cảnh + hành động lên đầu; FLUX: tả đủ nhân vật.
                            # Không nhận ảnh khung hình làm tham chiếu: ảnh cuối vẽ cùng seed với ảnh đầu
                            pr = open_model_prompt(D["style_anchor"], "" if cast_mode else D["character"],
                                                   with_characters(visual, char_txt) if cast_mode and pairs else visual,
                                                   still=True, detail=long_prompt)
                            refs = (cast_refs[:1] + srefs) if cast_mode else base_refs  # SDXL chỉ dùng ảnh đầu tiên
                        elif cast_mode:  # (ảnh đầu của shot,) ảnh từng nhân vật, rồi ảnh phong cách
                            cast_arg = pairs if cast_refs else None
                            to = text_only or None
                            if not cast_refs:  # không gửi ảnh nhân vật nào: tả mọi nhân vật bằng chữ
                                char_txt = cast_text(pairs + text_only) if pairs or text_only else char_txt
                                to = None
                            pr = (endframe_prompt(D["style_anchor"], char_txt, sh.get("end", ""), sh["prompt"], False,
                                                  len(srefs_f), cast=cast_arg, text_only=to) if end else
                                  keyframe_prompt(D["style_anchor"], char_txt, visual, False, len(srefs_f), cast=cast_arg,
                                                  text_only=to))
                            refs = first + cast_refs + srefs_f
                        else:
                            char_ok = use_ref and room > 0
                            pr = (endframe_prompt(D["style_anchor"], D["character"], sh.get("end", ""), sh["prompt"],
                                                  char_ok, len(srefs_f)) if end else
                                  keyframe_prompt(D["style_anchor"], D["character"], visual, char_ok, len(srefs_f)))
                            refs = first + ([char_path] if char_ok and char_path else []) + srefs_f
                        spec = {"prompt": pr, "visual": visual, "refs": refs, "sig": pr + tail, "cast": cast}
                        if end:
                            spec.update(start=start, sig=spec["sig"] + f"|start:{fhash(start)}")
                        return spec

                    def draw_frame(key, log):
                        i, j, kind = key
                        sh = used_shots(proj.scenes[i])[j]
                        spec = frame_spec(i, j, kind)
                        if kind == "end" and not spec.get("start"):
                            raise ProviderError("Shot này chưa có ảnh đầu.")
                        sid = proj.scenes[i]["id"]
                        out = proj.dir("frames") / (f"scene_{sid}" + (f"_s{j}" if j else "")
                                                    + ("_end" if kind == "end" else "") + ".png")
                        seed = random.randrange(1, 2 ** 31 - 64) if kind == "start" else int(
                            sh.get("seed") or random.randrange(1, 2 ** 31 - 64))
                        res, kept = draw_checked(spec["prompt"], out, spec["visual"], spec["refs"], D["aspect"], log,
                                                 seed, qa_cast=spec["cast"] if cast_mode else None)
                        return out, res, kept, spec["sig"]

                    def frame_saved(key, result):
                        i, j, kind = key
                        out, res, kept, sig = result
                        sc = proj.scenes[i]
                        sh = used_shots(sc)[j]
                        f, s_, q, e = FK[kind]
                        sh[f], sh[s_], sh[q], sh[e] = str(out.relative_to(proj.path)), sig, res, ""
                        if kind == "start":
                            sh["seed"] = kept
                            if j == 0:  # ảnh shot 1 = ảnh khung hình của cảnh (ảnh tĩnh + zoom, xuất 4K dùng ảnh này)
                                sc["frame"], sc["frame_sig"], sc["frame_qa"], sc["frame_error"] = sh[f], sig, res, ""
                        proj.save()

                    def frame_failed(key, err):
                        i, j, kind = key
                        used_shots(proj.scenes[i])[j][FK[kind][3]] = str(err)
                        proj.save()

                    def draw_all(keys: list, conc: int, status) -> None:
                        """Vẽ ảnh đầu trước, rồi ảnh cuối (ảnh cuối cần ảnh đầu của chính shot đó)."""
                        starts = [k for k in keys if k[2] == "start"]
                        ends = [k for k in keys if k[2] == "end"]
                        if use_end:  # ảnh đầu vẽ lại thì ảnh cuối cũng phải vẽ lại cho khớp
                            ends += [(i, j, "end") for i, j, _ in starts if (i, j, "end") not in ends]
                        if starts:
                            run_jobs(starts, draw_frame, conc, status, frame_saved, frame_failed, label=frame_label)
                        if ends:
                            run_jobs(ends, draw_frame, conc, status, frame_saved, frame_failed, label=frame_label)

                    all_keys = [(i, j, kind) for i, s in enumerate(proj.scenes) for j in range(len(used_shots(s)))
                                for kind in KINDS]
                    specs = {key: frame_spec(*key) for key in all_keys}
                    ib = prompt_budget(I["provider"], imodel)
                    if ib and specs:
                        over = [k for k, sp in specs.items() if estimate_tokens(sp["prompt"]) > ib]
                        if over:
                            st.caption(f"🔤 {imodel} chỉ đọc ~{ib} token đầu của prompt: {len(over)}/{len(specs)} ảnh bị "
                                       "cắt bớt phần cuối (nhân vật + hành động đã đặt lên đầu). Antigravity/Nano Banana "
                                       "đọc hết prompt và nhận nhiều ảnh nhân vật.")

                    def frame_ok(key) -> bool:
                        i, j, kind = key
                        sh = used_shots(proj.scenes[i])[j]
                        return shot_frame(i, j, kind) is not None and sh.get(FK[kind][1]) == specs[key]["sig"]

                    ftodo = [k for k in all_keys if not frame_ok(k) and k[0] in SCN]
                    c = st.columns(3)
                    I["price_per_image"] = c[0].number_input("Giá (USD / ảnh)", 0.0, 2.0, float(I.get("price_per_image", 0.04)),
                                                             0.005, format="%.3f", key=K("iprice"))
                    redo_all = c[1].checkbox("Vẽ lại tất cả", key=K("iredo"))
                    ftargets = [k for k in all_keys if k[0] in SCN] if redo_all else ftodo
                    c[2].metric("Ước tính", f"${len(ftargets) * (0 if I['provider'] in COST_FREE else I['price_per_image']):.2f}",
                                f"{len(ftargets)} ảnh", delta_color="off")
                    qc = st.columns([3, 1.4, 1])
                    if qa_ids:
                        I["qa_llm"] = qc[1].selectbox("Chấm bằng", qa_ids, index=qa_ids.index(qa_pid), key=K("iqallm"),
                                                      format_func=lambda x: LLM[x].label.split(" (")[0],
                                                      help="Mô hình AI xem ảnh và chấm điểm. Mặc định là mô hình ở bước "
                                                           "1; chọn mô hình khác với nguồn vẽ (vd vẽ bằng Antigravity, "
                                                           "chấm bằng Codex) để chấm khách quan hơn.")
                    I["qa"] = qc[0].checkbox(
                        "🔍 AI kiểm tra từng ảnh (đủ nhân vật, đúng dáng béo/gầy, đúng hành động, bối cảnh) và tự vẽ lại "
                        "nếu sai", bool(I.get("qa", True)) and qa_possible, key=K("iqa"), disabled=not qa_possible,
                        help=(f"{llm_p.label} xem ảnh vừa vẽ, chấm điểm 0–10 so với mô tả cảnh; dưới "
                              f"{qa.PASS_SCORE} điểm thì vẽ lại với câu sửa lỗi đặt đầu prompt, giữ ảnh điểm cao nhất."
                              if qa_possible else "Cần kết nối một mô hình AI xem được ảnh (Antigravity/Codex/Claude/Gemini "
                                                  "CLI hoặc API) ở tab ⚙️ Kết nối → Viết kịch bản."))
                    I["qa_tries"] = int(qc[2].number_input("Vẽ tối đa (lần/ảnh)", 1, 5, int(I.get("qa_tries", 3)),
                                                           key=K("iqatries"), disabled=not I["qa"]))
                    iconc = st.slider("Số ảnh vẽ song song", 1, 4, 3, key=K("iconc"),
                                      help="Worker GPU vẽ lần lượt; chạy song song giúp AI chấm ảnh này trong lúc "
                                           "worker vẽ ảnh khác.")
                    if st.button(f"🎨 Tạo ảnh khung hình ({len(ftargets)} ảnh)", type="primary",
                                 disabled=not ftargets or not imodel, key=K("mkframes")):
                        draw_all(ftargets, iconc, st.empty())
                        st.rerun()
                    if ftodo:
                        st.caption(f"⚠️ {len(ftodo)} ảnh khung hình chưa có (hoặc prompt/nhân vật/ảnh đầu đã đổi).")

        # ---------- tham số model video
        if model:
            with st.expander("⚙️ Tham số gửi cho model video (tự điền từ schema, sửa được)"):
                txt = st.text_area("JSON", json.dumps(V["params"], ensure_ascii=False, indent=2), height=160, key=K("vparams"))
                try:
                    V["params"] = json.loads(txt or "{}")
                except json.JSONDecodeError as e:
                    st.error(f"JSON sai: {e}")
                if st.button("↺ Dựng lại từ schema", key=K("vreset")):
                    V["params"] = {}
                    proj.save()
                    st.rerun()
                if st.checkbox("Xem các tham số model hỗ trợ", key=K("vschema")):
                    st.json({k: {x: v[x] for x in ("type", "enum", "default", "description") if x in v}
                             for k, v in vprops.items()}, expanded=False)

            target = float(D["clip_seconds"])
            with_sound = audio_capable(vp, model, vprops)
            plan_params = {**V["params"], "_aspect": D["aspect"]}

            def scene_parts(i: int) -> list[float]:  # các đoạn model phải tạo cho cảnh i (tính tiền)
                return plan_parts(vprops, plan_params, target, len(used_shots(proj.scenes[i]))) or [target]

            if not static:
                p0 = scene_parts(0)
                k0 = len(used_shots(proj.scenes[0]))
                if len(p0) > k0:
                    st.info(f"🎞️ Cảnh 1 ({target:g}s, {k0} shot): model tạo {' + '.join(f'{p:g}s' for p in p0)} rồi "
                            f"{'cắt ghép' if k0 > 1 else 'nối'} và cắt đúng {target:g}s.")
                elif p0[0] > target / k0 + 0.25:
                    st.caption(f"Model tạo {p0[0]:g}s mỗi shot, app cắt còn đúng phần của shot.")
                st.caption("🔊 Model này tự tạo tiếng (tiếng động, không khí): cột 'Âm thanh (EN)' ở bước 1 được gửi kèm prompt."
                           if with_sound else "🔇 Model này tạo video không có tiếng: thêm giọng đọc/nhạc nền ở bước 4.")

            vid_cast = bool(CAST_IMG) and I.get("char_src", "ref") == "ref"  # nhân vật lấy từ tài liệu

            def video_prompt(s: dict, sh: dict) -> str:
                visual, char = named(sh["prompt"]), D["character"]
                if vid_cast:  # mô tả đúng những nhân vật có trong shot (không có ai thì không chèn nhân vật chính)
                    txt = cast_text([(CAST_BY_ID[x]["name"], CAST_BY_ID[x]["look"]) for x in shot_cast_ids(sh, CAST_IMG)])
                    char, visual = "", (with_characters(visual, txt) if txt else visual)
                if V["provider"] in ("colab", "local"):  # LTX/Wan: chỉ đọc phần đầu prompt → hành động lên đầu
                    return open_model_prompt(D["style_anchor"], char, visual)
                p = build_prompt(D["style_anchor"], char, visual)
                return p + (f" Audio: {s['sound']}" if with_sound and s.get("sound") else "")

            def frame_of(i: int) -> Path | None:  # ảnh khung hình của cảnh (= ảnh đầu của shot 1)
                return shot_frame(i, 0, "start")

            def shot_specs(i: int) -> list[dict]:
                """Các shot gửi cho make_clip: prompt video + ảnh đầu (+ ảnh cuối nếu bật Frames to Video)."""
                sc = proj.scenes[i]
                return [{"prompt": video_prompt(sc, sh),
                         "image": shot_frame(i, j, "start") if use_image else None,
                         "end": shot_frame(i, j, "end") if use_end else None}
                        for j, sh in enumerate(used_shots(sc))]

            def clip_sig(specs: list[dict]) -> str:
                # 1 shot, không ảnh cuối: chữ ký y như bản trước → clip cũ vẫn dùng được
                sig = " || ".join(x["prompt"] for x in specs)
                if use_image:
                    sig += "|img:" + ",".join(fhash(x["image"]) for x in specs)
                if use_end:
                    sig += "|end:" + ",".join(fhash(x["end"]) for x in specs)
                return sig + ("" if V["provider"] == "motion" else f"|{target:g}s") + f"|{V['provider']}:{model}"

            SPECS = [shot_specs(i) for i in range(len(proj.scenes))]
            sigs = [clip_sig(x) for x in SPECS]
            budget = prompt_budget(V["provider"], model, V.get("params"))
            if budget:  # model mở trên worker chỉ đọc N token đầu của prompt: báo shot nào bị cắt chữ
                lens = [(estimate_tokens(x["prompt"]), i) for i, specs in enumerate(SPECS) for x in specs]
                over = sorted({i + 1 for n, i in lens if n > budget})
                longest = max(n for n, _ in lens)
                msg = (f"🔤 {model} đọc tối đa **{budget} token** đầu của prompt; prompt dài nhất ≈ {longest} token.")
                if over:
                    st.warning(msg + f" Cảnh {', '.join(map(str, over[:12]))}{'…' if len(over) > 12 else ''} bị cắt bớt phần "
                               "cuối (thường là phần ánh sáng/không khí: hành động và nhân vật đã đặt lên đầu nên vẫn "
                               "giữ). Muốn đọc hết: rút gọn prompt shot, dùng Wan (512 token) hoặc model API (Veo/Omni/"
                               "Kling đọc hàng nghìn token).")
                else:
                    st.caption(msg + " Không shot nào bị cắt chữ.")

            def set_clip(i: int, out: Path, params: dict) -> None:
                sc = proj.scenes[i]
                sc["clip"], sc["clip_prompt"], sc["clip_error"] = str(out.relative_to(proj.path)), sigs[i], ""
                sc.pop("clip_src", None)
                sc.pop("clip_smooth", None)
                sc["clip_audio"] = media.has_audio(out)
                fr = frame_of(i) if use_image else None
                if V["provider"] == "motion" and fr:  # ghi lại để lúc xuất dựng lại ở 1080p/2K/4K từ ảnh gốc
                    m = params.get("motion", "auto")
                    sc["clip_src"] = {"type": "motion", "frame": str(fr.relative_to(proj.path)), "frame_hash": fhash(fr),
                                      "motion": media.MOTIONS[i % len(media.MOTIONS)] if m == "auto" else m}

            def smooth_now(i: int, out: Path, log) -> str:
                """Làm mượt clip vừa tạo (nội suy RIFE, như lúc xuất) để xem thử thấy ngay; lúc xuất dùng lại bản
                này (cache theo nội dung clip). Trả đường dẫn bản đã làm mượt (tương đối), "" nếu không cần/không làm."""
                if (V["provider"] in ("motion", "demo") or not D.get("quality", {}).get("smooth", True)
                        or not interp.status()[0]):
                    return ""
                try:
                    target = output_fps(proj, extra=[media.video_info(out)[2]], skip=i)
                    sm = interp.smooth_clip(out, target, proj.dir("hd"), log)
                    return str(sm.relative_to(proj.path)) if sm != out else ""
                except Exception as e:  # thiếu model, card đồ hoạ lỗi… → lúc xuất thử lại, không chặn việc tạo clip
                    log(f"⚠️ chưa làm mượt được ({str(e)[:150]}); lúc xuất sẽ thử lại")
                    return ""

            def needs(i: int) -> bool:
                s = proj.scenes[i]
                return not s.get("clip") or not (proj.path / s["clip"]).exists() or s.get("clip_prompt") != sigs[i]

            todo_all = [i for i in range(len(proj.scenes)) if needs(i) and i in SCN]
            cols = st.columns(4)
            only_missing = cols[0].checkbox("Chỉ tạo cảnh chưa có / đã đổi", True, key=K("onlymiss"))
            todo = todo_all if only_missing else sorted(SCN)
            free_video = V["provider"] in COST_FREE
            V["price_per_second"] = cols[1].number_input("Giá (USD / giây video)", 0.0, 10.0,
                                                         0.0 if free_video else float(V.get("price_per_second", 0.0)), 0.01,
                                                         format="%.3f", key=K(f"price_{int(free_video)}"),
                                                         disabled=free_video, help="Tham khảo trang giá của nhà cung cấp.")
            if V["provider"] == "fal" and cols[1].button("Tra giá fal.ai", key=K("falprice")):
                hint = vp.price_hint(model)
                st.info(f"Giá fal.ai: {hint}" if hint else "Không tra được giá tự động, xem trang model trên fal.ai.")
            elif V["provider"] in ("omni", "gflow") and model:
                cols[1].caption("Giá: " + vp.price_hint(model))
            conc = cols[2].slider("Số cảnh chạy song song", 1, 4, 2, key=K("conc"))
            # AI kiểm tra clip: xem 6 khung hình của clip, chấm nhân vật có méo / vỡ / nhoè không, hỏng thì tạo lại
            cqa_ids = [p.pid for p in LLM_PROVIDERS if p.available and is_ok(p.pid) and p.sees_images]
            want_cqa = I.get("qa_llm") or D.get("llm")
            cqa_llm = LLM.get(want_cqa if want_cqa in cqa_ids else (cqa_ids[0] if cqa_ids else ""))
            real_video = not vp.single_shot
            vq = st.columns([3, 1])
            V["clip_qa"] = vq[0].checkbox(
                "🔍 AI kiểm tra từng clip (nhân vật méo / vỡ / nhoè) và tạo lại nếu hỏng",
                bool(V.get("clip_qa", False)) and bool(cqa_llm) and real_video, key=K("clip_qa"),
                disabled=not (cqa_llm and real_video),
                help=(f"{cqa_llm.label} xem 6 khung hình rải đều của clip, chấm 0–10 (giữ nhân vật, không méo, không "
                      "nhoè); dưới 7 điểm thì tạo lại với câu sửa lỗi (vd chuyển động chậm hơn) và giữ clip tốt nhất. "
                      "Tạo lại tốn thêm thời gian GPU / credit." if cqa_llm else
                      "Cần kết nối một mô hình AI xem được ảnh ở tab ⚙️ Kết nối → Viết kịch bản."))
            V["clip_tries"] = int(vq[1].number_input("Tạo tối đa (lần/clip)", 1, 4, int(V.get("clip_tries", 2)),
                                                     key=K("clip_tries"), disabled=not V["clip_qa"]))
            CLIP_QA = cqa_llm if V["clip_qa"] else None
            secs = sum(sum(scene_parts(i)) for i in todo)  # số giây model thật sự tạo (tính tiền)
            cost = secs * V["price_per_second"]
            cols[3].metric("Ước tính chi phí video", f"${cost:.2f}", f"{len(todo)} cảnh · {secs:g}s video", delta_color="off")
            proj.save()

            no_frame = [i + 1 for i in todo if use_image and any(
                not shot_frame(i, j, kind) for j in range(len(used_shots(proj.scenes[i]))) for kind in KINDS)]
            if no_frame:
                st.warning(f"Các cảnh chưa đủ ảnh khung hình{' (ảnh đầu + ảnh cuối)' if use_end else ''}: {no_frame}. "
                           "Tạo ảnh ở khung phía trên trước.")
            def checked_clip(i: int, prm: dict, tmp: Path, log) -> None:
                """make_clip; bật AI kiểm tra clip thì chấm và tạo lại tối đa clip_tries lần, giữ clip điểm cao nhất."""
                sc, specs = proj.scenes[i], shot_specs(i)
                prm = {**prm, "_label": f"Cảnh {i + 1}", "_index": i, "_aspect": D["aspect"],
                       "_caption": sc["visual_prompt"]}
                if not CLIP_QA:
                    make_clip(vp, model, specs, prm, tmp, log, target)
                    sc.pop("clip_qa", None)
                    return

                def draw(fix: str, path: Path) -> None:
                    fix = fix.strip().rstrip(".").strip()
                    make_clip(vp, model, [{**x, "prompt": qa.with_fix(x["prompt"], fix)} for x in specs], prm, path,
                              log, target)

                sc["clip_qa"] = qa.best_of(
                    draw, lambda path: qa.check_clip(CLIP_QA, path, " | ".join(x["prompt"] for x in specs)[:1500],
                                                     D["character"], D["style_anchor"], ref=specs[0].get("image")),
                    "", tmp, V["clip_tries"], log, pass_score=7)

            if st.button(f"🎬 Tạo video ({len(todo)} cảnh)", type="primary", disabled=not todo or bool(no_frame)):
                params = dict(V["params"])

                def clip_job(i, log):
                    sc = proj.scenes[i]
                    out = proj.dir("clips") / f"scene_{sc['id']}.mp4"
                    tmp = out.with_name(out.stem + ".new.mp4")
                    checked_clip(i, params, tmp, log)
                    tmp.replace(out)
                    return out, smooth_now(i, out, log)

                def clip_done(i, res):
                    out, smooth = res
                    set_clip(i, out, params)
                    if smooth:
                        proj.scenes[i]["clip_smooth"] = smooth
                    proj.save()

                def clip_fail(i, e):
                    proj.scenes[i]["clip_error"] = str(e)
                    proj.save()

                run_jobs(todo, clip_job, conc, st.empty(), clip_done, clip_fail)
                st.rerun()

        # ---------- lưới các cảnh
        st.divider()
        per_row = 3 if D["aspect"] == "16:9" else 4
        for start in range(0, len(proj.scenes), per_row):
            cols = st.columns(per_row)
            for j, i in enumerate(range(start, min(start + per_row, len(proj.scenes)))):
                sc = proj.scenes[i]
                with cols[j], st.container(border=True):
                    clip = proj.path / sc["clip"] if sc.get("clip") else None
                    stale = bool(model) and clip is not None and sc.get("clip_prompt") != sigs[i]
                    shots = used_shots(sc)
                    st.markdown(f"**Cảnh {i + 1}**" + (f" · {len(shots)} shot" if len(shots) > 1 else "")
                                + (" · ⚠️ cần tạo lại" if stale else ""))
                    if use_image:
                        imgs = [(shot_frame(i, k, kind), ("Shot " + str(k + 1) if len(shots) > 1 else "Ảnh khung hình")
                                 + (" · cuối" if kind == "end" else "")) for k in range(len(shots)) for kind in KINDS]
                        imgs = [(str(p), cap) for p, cap in imgs if p]
                        if len(imgs) == 1:
                            st.image(imgs[0][0], caption=imgs[0][1], width="stretch")
                        elif imgs:
                            icols = st.columns(2 if use_end else min(len(imgs), 3))
                            for n, (p, cap) in enumerate(imgs):
                                icols[n % len(icols)].image(p, caption=cap, width="stretch")
                        if sc.get("frame_qa"):
                            st.caption(qa_caption(sc["frame_qa"]))
                        errs = [sh.get(FK[kind][3]) for sh in shots for kind in KINDS if sh.get(FK[kind][3])]
                        if errs:
                            st.error("Ảnh: " + errs[0][:300])
                    if clip and clip.exists():
                        sm = proj.path / sc["clip_smooth"] if sc.get("clip_smooth") else None
                        sm = sm if sm and sm.exists() and D.get("quality", {}).get("smooth", True) else None
                        st.video(str(sm or clip))
                        if sm:
                            st.caption(f"🎞️ Đã làm mượt {media.video_info(clip)[2]:g} → {media.video_info(sm)[2]:g} "
                                       "khung/giây (clip gốc vẫn giữ)")
                        if sc.get("clip_qa"):
                            st.caption(qa_caption(sc["clip_qa"]).replace("AI chấm", "AI chấm clip"))
                    else:
                        st.caption("Chưa có clip")
                    if sc.get("clip_error"):
                        st.error(sc["clip_error"][:400])
                    st.caption(sc["narration"].get(D["primary_lang"], "")[:200])
                    bc = st.columns(2)
                    if use_image and imodel and bc[0].button("🔁 Ảnh", key=K(f"regenimg_{sc['id']}"),
                                                             help="Vẽ lại ảnh khung hình của cảnh này (mọi shot)"):
                        with st.spinner(f"Đang vẽ ảnh cảnh {i + 1}..."):
                            draw_all([(i, k, "start") for k in range(len(shots))], 1, st.empty())
                        st.rerun()
                    can_video = model and (not use_image or frame_of(i))
                    if can_video and bc[1].button("🔁 Video", key=K(f"regen_{sc['id']}"), help="Tạo lại clip cảnh này"):
                        with st.spinner(f"Đang tạo clip cảnh {i + 1}..."):
                            out = proj.dir("clips") / f"scene_{sc['id']}.mp4"
                            tmp = out.with_name(out.stem + ".new.mp4")
                            try:
                                checked_clip(i, V["params"], tmp, lambda m: None)
                                tmp.replace(out)
                                set_clip(i, out, V["params"])
                                smooth = smooth_now(i, out, lambda m: None)
                                if smooth:
                                    sc["clip_smooth"] = smooth
                            except Exception as e:
                                sc["clip_error"] = str(e)
                            proj.save()
                        st.rerun()

# ================================================================= 3️⃣ LỒNG TIẾNG & PHỤ ĐỀ
with tabs[3]:
    st.subheader("3. Lồng tiếng, nhạc nền & phụ đề")
    if not proj.scenes:
        st.info("Viết kịch bản ở bước 1 trước.")
    else:
        with st.container(border=True):
            st.markdown("##### Video này có:")
            c = st.columns(2)
            D["want_voice"] = c[0].toggle("🎙️ Lồng tiếng (giọng đọc lời thoại)", bool(D.get("want_voice", True)),
                                          key=K("want_voice"))
            D["want_subs"] = c[1].toggle("💬 Phụ đề", bool(D.get("want_subs", True)), key=K("want_subs"))
        want_voice, want_subs = D["want_voice"], D["want_subs"]
        audio_settings(want_voice)
        proj.save()
        if not (want_voice or want_subs):
            st.info("Không lồng tiếng, không phụ đề → chọn nhạc ở trên rồi sang thẳng tab **4️⃣ Xuất video**. Video gồm "
                    "các clip + nhạc nền + tiếng động (và tiếng gốc của clip nếu có); mỗi cảnh dài đúng bằng clip của nó.")
        else:
            pl = D["primary_lang"]
            chosen = st.multiselect("Các ngôn ngữ muốn xuất (mỗi ngôn ngữ = 1 file video + 1 file phụ đề)" if want_voice else
                                    "Các ngôn ngữ phụ đề", list(LANGUAGES),
                                    default=[pl] + [l for l in D["langs"] if l != pl and l in LANGUAGES],
                                    format_func=LANGUAGES.get, key=K("langs"))
            if pl not in chosen:
                chosen.insert(0, pl)
            D["langs"] = {l: D["langs"].get(l, {"provider": "edge", "voice": "", "rate": 0, "gender": "F"}) for l in chosen}

            if want_voice:
                st.markdown("##### Giọng đọc cho từng ngôn ngữ")
                st.caption("Chọn **Nữ** hoặc **Nam** để lọc giọng; app tự chọn giọng mặc định hợp với ngôn ngữ đó.")
                tts_ids = [p.pid for p in TTS_PROVIDERS]
                GENDERS = {"F": "👩 Nữ", "M": "👨 Nam", "*": "Tất cả"}
                for l in chosen:
                    cfg = D["langs"][l]
                    cols = st.columns([1.2, 1.8, 1.4, 2.6, 1.6, 1.1])
                    cols[0].markdown(f"**{LANGUAGES[l]}**" + (" (chính)" if l == pl else ""))
                    cfg["provider"] = cols[1].selectbox("Dịch vụ", tts_ids, index=tts_ids.index(cfg["provider"]),
                                                        format_func=lambda pid: label_with_status(TTS[pid]), key=K(f"tp_{l}"),
                                                        label_visibility="collapsed")
                    tp = TTS[cfg["provider"]]
                    try:
                        voices = tp.voices(l) if is_ok(tp.pid) else []
                        gmap = tp.genders(l) if voices else {}
                    except Exception as e:
                        voices, gmap = [], {}
                        cols[3].caption(f"Lỗi tải giọng: {e}")
                    if "gender" not in cfg:  # dự án cũ: đoán theo giọng đang chọn
                        cfg["gender"] = gmap.get(cfg.get("voice", ""), "F" if not cfg.get("voice") else "*")
                    gender = cols[2].radio("Giới tính", list(GENDERS), index=list(GENDERS).index(cfg["gender"]),
                                           format_func=GENDERS.get, horizontal=True, key=K(f"tg_{l}"), label_visibility="collapsed")
                    if voices and gender in ("F", "M"):
                        same = [v for v in voices if gmap.get(v[0]) == gender]
                        if same:
                            voices = same
                        else:
                            cols[3].caption(f"Dịch vụ này không có giọng {GENDERS[gender][2:].lower()} cho {LANGUAGES[l]}.")
                    if voices:
                        ids = [v[0] for v in voices]
                        if gender != cfg.get("gender") or cfg.get("voice") not in ids:
                            cfg["voice"] = tp.default_voice(l, gender if gender != "*" else "F", ids)
                            need_save_editor(K(f"tv_{l}_{tp.pid}"))
                        cfg["gender"] = gender
                        cfg["voice"] = cols[3].selectbox("Giọng", ids, index=ids.index(cfg["voice"]), format_func=dict(voices).get,
                                                         key=K(f"tv_{l}_{tp.pid}"), label_visibility="collapsed")
                    else:
                        cols[3].caption("Kết nối dịch vụ này ở tab ⚙️ để chọn giọng.")
                    cfg["rate"] = cols[4].slider("Tốc độ %", -30, 30, int(cfg.get("rate", 0)), 5, key=K(f"tr_{l}"),
                                                 label_visibility="collapsed", format="%d%%")
                    if cols[5].button("▶️ Nghe thử", key=K(f"try_{l}"), disabled=not voices or not proj.scenes[0]["narration"].get(l)):
                        with st.spinner("Đang đọc cảnh 1..."):
                            try:
                                r = synth_scene(tp, cfg["voice"], int(cfg["rate"]), l, proj.scenes[0]["narration"][l],
                                                proj.dir("audio", l, "cache"), proj.dir("audio", l) / "preview.wav")
                                st.audio(r["wav"])
                            except Exception as e:
                                st.error(str(e))

            proj.save()

            st.markdown("##### Lời thoại theo từng ngôn ngữ")
            others = [l for l in chosen if l != pl]
            missing = [l for l in others if any(not s["narration"].get(l, "").strip() for s in proj.scenes)]
            cols = st.columns([2, 2, 3])
            redo = cols[1].checkbox("Dịch lại tất cả", key=K("redo"))
            targets = others if redo else missing
            if cols[0].button(f"🌐 Dịch sang {len(targets)} ngôn ngữ", type="primary", disabled=not targets):
                llm = LLM[D.get("llm") or "claude_cli"]
                src = [s["narration"].get(pl, "") for s in proj.scenes]
                for l in targets:
                    with st.spinner(f"Đang dịch sang {LANGUAGES[l]} bằng {llm.label}..."):
                        try:
                            out = translate(llm, src, pl, l, D["clip_seconds"])
                            for s, t in zip(proj.scenes, out):
                                s["narration"][l] = t
                            proj.save()
                            need_save_editor(K(f"ed_{l}"))
                        except ProviderError as e:
                            st.error(f"{LANGUAGES[l]}: {e}")
                st.rerun()
            cols[2].caption(f"Dùng mô hình đã chọn ở bước 1: {LLM[D.get('llm') or 'claude_cli'].label}")

            ltabs = st.tabs([LANGUAGES[l] for l in chosen])
            for l, lt in zip(chosen, ltabs):
                with lt:
                    df = pd.DataFrame([{"Cảnh": i + 1, LANGUAGES[l]: s["narration"].get(l, ""),
                                        **({} if l == pl else {f"Gốc ({LANGUAGES[pl]})": s["narration"].get(pl, "")})}
                                       for i, s in enumerate(proj.scenes)])
                    ed = st.data_editor(df, width="stretch", hide_index=True, key=K(f"ed_{l}"),
                                        disabled=["Cảnh", f"Gốc ({LANGUAGES[pl]})"])
                    if st.button("💾 Lưu", key=K(f"save_{l}")):
                        for s, t in zip(proj.scenes, ed[LANGUAGES[l]].tolist()):
                            s["narration"][l] = str(t or "").strip()
                        proj.save()
                        need_save_editor(K(f"ed_{l}"))
                        st.rerun()

# ================================================================= 4️⃣ XUẤT VIDEO
with tabs[4]:
    st.subheader("4. Xuất video")
    if not proj.scenes:
        st.info("Viết kịch bản ở bước 1 trước.")
    else:
        ready = proj.languages_with_text()
        no_clip = [i + 1 for i, s in enumerate(proj.scenes) if not s.get("clip") or not (proj.path / s["clip"]).exists()]
        if no_clip:
            st.warning(f"Các cảnh chưa có clip: {no_clip}. Tạo ở bước 2.")
        voice_on, want_subs = bool(D.get("want_voice", True)), bool(D.get("want_subs", True))
        st.caption("Video này: " + ("🎙️ có lồng tiếng" if voice_on else "🔇 không lồng tiếng") + " · "
                   + ("💬 có phụ đề" if want_subs else "không phụ đề") + " (đổi ở tab 3️⃣).")
        if (voice_on or want_subs) and set(D["langs"]) - set(ready):
            st.warning("Chưa có lời thoại cho: " + ", ".join(LANGUAGES[l] for l in D["langs"] if l not in ready)
                       + ". Dịch ở bước 3.")
        cols = st.columns([3, 3])
        if voice_on:
            langs = cols[0].multiselect("Ngôn ngữ giọng đọc (mỗi ngôn ngữ = 1 file video)", ready, default=ready,
                                        format_func=LANGUAGES.get, key=K("outlangs"))
        else:  # không lồng tiếng: một file video (phụ đề, nếu có, chọn ngôn ngữ bên dưới)
            langs = [D["primary_lang"]]
        subs = SUBS_NONE
        if want_subs:
            subs = cols[1].radio("💬 Kiểu phụ đề", [SUBS_SOFT, SUBS_BURN], key=K("subs2"), format_func={
                SUBS_SOFT: "Track phụ đề (bật/tắt trong trình phát)", SUBS_BURN: "In cứng vào hình"}.get)
        SUB_SAME = "same"
        sub_sel = []
        if subs != SUBS_NONE:
            cols = st.columns([3, 5])
            sub_opts = [SUB_SAME, *ready] if voice_on else ready
            sub_sel = cols[0].multiselect(
                "Ngôn ngữ phụ đề", sub_opts, key=K(f"sublangs_{int(voice_on)}"),
                default=[x for x in D.get("sub_langs") or [] if x in sub_opts]
                or ([SUB_SAME] if voice_on else [x for x in [D["primary_lang"]] if x in ready]),
                format_func=lambda x: "Cùng ngôn ngữ giọng đọc" if x == SUB_SAME else LANGUAGES[x],
                help="Ví dụ: giọng tiếng Việt kèm phụ đề tiếng Anh và tiếng Trung. Ngôn ngữ phải có lời thoại (dịch ở bước 3).")
            D["sub_langs"] = sub_sel
            if subs == SUBS_SOFT:
                cols[1].caption("Track phụ đề: mọi ngôn ngữ đã chọn nằm trong cùng file MP4, người xem tự bật/tắt và đổi "
                                "ngôn ngữ (VLC, PotPlayer, YouTube khi tải file .srt lên).")
            else:
                cols[1].caption("In cứng: tối đa 2 ngôn ngữ. Ngôn ngữ đầu ở dưới (chữ trắng), ngôn ngữ thứ hai ở trên "
                                "đầu khung hình (chữ vàng).")
                if len(sub_sel) > 2:
                    cols[1].warning("Chỉ 2 ngôn ngữ đầu được in vào hình; các ngôn ngữ còn lại vẫn có file .srt riêng.")

        def subs_for(l: str) -> list[str]:
            return list(dict.fromkeys(l if x == SUB_SAME else x for x in sub_sel))

        if voice_on:
            st.caption("Mỗi ngôn ngữ giọng đọc xuất ra 1 file MP4, kèm file .srt cho từng ngôn ngữ phụ đề. "
                       "Độ dài từng cảnh tự khớp với lời đọc của ngôn ngữ đó.")
        else:
            st.caption("Không lồng tiếng: xuất 1 file MP4, mỗi cảnh dài đúng bằng clip của nó"
                       + (", phụ đề chia đều theo từng cảnh." if want_subs else "."))

        # ---------- 🖼️ chất lượng hình
        Q = D.setdefault("quality", {"res": 1080, "method": upscale.M_FAST, "sharpen": 35})
        with st.container(border=True):
            st.markdown("##### 🖼️ Chất lượng hình (tăng độ nét)")
            cols = st.columns([3, 4, 2])
            Q["res"] = cols[0].radio("Độ phân giải xuất", list(upscale.RESOLUTIONS),
                                     index=list(upscale.RESOLUTIONS).index(int(Q.get("res", 1080))),
                                     format_func=upscale.RESOLUTIONS.get, key=K("qres"))
            Q["method"] = cols[1].radio("Cách tăng độ nét", list(upscale.METHODS),
                                        index=list(upscale.METHODS).index(Q.get("method", upscale.M_FAST)),
                                        format_func=upscale.METHODS.get, key=K("qmethod"))
            Q["sharpen"] = cols[2].slider("Làm nét thêm", 0, 100, int(Q.get("sharpen", 35)), 5, format="%d%%",
                                          key=K("qsharp"), help="Bộ lọc unsharp. 30–50% là vừa; cao quá sẽ thấy viền gắt.")
            ai_ok, ai_msg = upscale.ai_status()
            if Q["method"] != upscale.M_FAST and not ai_ok:
                st.warning(ai_msg)
            try:
                pl_ = upscale.plan(proj, int(Q["res"]), Q["method"])
            except Exception:
                pl_ = {"stills": 0, "videos": 0, "ai_seconds": 0}
            fw, fh = upscale.frame_size(D["aspect"], int(Q["res"]))
            note = (f"Khung hình xuất: **{fw}×{fh}**. {pl_['stills']} cảnh làm từ ảnh tĩnh → phóng to ảnh gốc rồi dựng lại "
                    f"chuyển động ở {fw}×{fh} (nét như gốc). {pl_['videos']} cảnh là video thật → ")
            note += ("phóng to từng khung hình bằng AI (gấp 2), rồi Lanczos tới khung đích." if Q["method"] != upscale.M_FAST
                     else "phóng to bằng Lanczos + làm nét.")
            if pl_["ai_seconds"] > 0:
                secs_ = pl_["ai_seconds"]
                eta = f"{secs_ / 60:.0f} phút" if secs_ >= 90 else f"{max(5, round(secs_))} giây"
                note += f" Thời gian AI ước tính: ~{eta} (chỉ lần đầu; lần xuất sau dùng lại kết quả)."
            st.caption(note)
            if Q["method"] == upscale.M_AI_BEST:
                st.caption("Nét nhất dùng model ảnh thật (Real-ESRGAN x4plus) cho ảnh tĩnh: khoảng 30 giây/ảnh trên card "
                           "Intel Arc. Video thật vẫn dùng model nhanh vì model này quá chậm cho từng khung hình.")
            # 🎞️ làm mượt: nội suy khung hình cho clip ít khung/giây hơn video xuất (Wan 16 fps → 24 fps)
            out_fps = output_fps(proj)
            low = interp.plan(proj, out_fps)
            rife_ok, rife_msg = interp.status()
            Q["smooth"] = st.checkbox(
                "🎞️ Làm mượt chuyển động: nội suy khung hình (RIFE)", bool(Q.get("smooth", True)) and rife_ok,
                key=K("qsmooth"), disabled=not rife_ok,
                help="Clip ít khung/giây hơn video xuất (vd Wan 16 khung/giây, video xuất 24) thì phải lặp khung không "
                     "đều → chuyển động giật cục. RIFE vẽ khung trung gian nên chuyển động trơn. Chỉ làm mượt, không "
                     "làm nét; chỗ cắt cảnh giữ nguyên. Chạy trên card đồ hoạ (Vulkan) của máy này, không cần Colab.")
            if not rife_ok:
                st.caption("⚠️ " + rife_msg)
            elif low:
                rates = sorted({f"{f:g}" for _, f in low})
                st.caption(f"🎞️ {len(low)} cảnh có {'/'.join(rates)} khung/giây, video xuất {out_fps} khung/giây: "
                           + ("sẽ vẽ thêm khung trung gian (lần đầu vài giây – vài chục giây mỗi cảnh, lần sau dùng "
                              "lại). " if Q["smooth"] else "đang tắt → lặp khung, chuyển động có thể giật. ")
                           + rife_msg + ".")
            else:
                st.caption(f"🎞️ Mọi clip đã đủ {out_fps} khung/giây: không cần nội suy.")
            if int(Q["res"]) >= 1440:
                st.caption("2K/4K: file lớn hơn nhiều và ghép lâu hơn (vài phút). Video thật nguồn thấp (Colab 768×448) "
                           "phóng lên 4K sẽ mượt hơn nhưng không thể có chi tiết như quay 4K thật.")

        audio_opts, audio_note = audio_plan(voice_on)
        st.caption(f"🎵 Âm thanh: {audio_note} (đổi ở tab 3️⃣).")
        proj.save()
        bad_tts = [l for l in langs if voice_on and not is_ok(D["langs"].get(l, {}).get("provider", ""))]
        if bad_tts:
            st.warning("Dịch vụ giọng đọc chưa kết nối cho: " + ", ".join(LANGUAGES[l] for l in bad_tts))
        missing_sub = sorted({x for l in langs for x in subs_for(l) if x not in ready})
        no_sub_lang = subs != SUBS_NONE and not sub_sel
        if missing_sub:
            st.warning("Chưa có lời thoại cho phụ đề: " + ", ".join(LANGUAGES[x] for x in missing_sub) + ". Dịch ở bước 3.")
        if no_sub_lang:
            st.warning("Chọn ít nhất một ngôn ngữ phụ đề (hoặc tắt phụ đề ở tab 3️⃣).")
        if st.button("🚀 Xuất video", type="primary",
                     disabled=not langs or bool(no_clip) or bool(bad_tts) or bool(missing_sub) or no_sub_lang):
            log_box = st.empty()
            for l in langs:
                try:
                    res = render_language(proj, l, voice_on, subs,
                                          TTS[D["langs"][l]["provider"]] if voice_on else None,
                                          lambda m: log_box.info(m), audio=audio_opts, quality=dict(Q),
                                          sub_langs=subs_for(l))
                    st.success(f"{LANGUAGES[l]}: {res['video']} ({res['seconds']}s, {res['size']})")
                except Exception as e:
                    st.error(f"{LANGUAGES[l]}: {e}")
            log_box.empty()

        if D["outputs"]:
            st.divider()
            st.markdown("#### 📦 Kết quả")
            if st.button("📂 Mở thư mục output"):
                open_in_explorer(proj.dir("output"))
            items = [(k, v) for k, v in D["outputs"].items() if Path(v["video"]).exists()]
            per_row = 2 if D["aspect"] == "16:9" else 3
            for start in range(0, len(items), per_row):
                cols = st.columns(per_row)
                for col, (k, v) in zip(cols, items[start:start + per_row]):
                    with col, st.container(border=True):
                        lang = k.split("_")[0]
                        st.markdown(f"**{LANGUAGES.get(lang, 'Không lồng tiếng')}** · {Path(v['video']).name}")
                        srts = v.get("srts") if "srts" in v else {lang: v["srt"]}
                        srts = {sl: f for sl, f in srts.items() if Path(f).exists()}
                        burned = v.get("burned", "phude-cung" in k)
                        subs_arg = {LANGUAGES.get(sl, sl): f for sl, f in srts.items()} if srts and not burned else None
                        st.video(v["video"], subtitles=subs_arg)
                        st.caption(f"⏱ {v['seconds']}s" + (f" · 🖼️ {v['size']}" if v.get("size") else "")
                                   + (" · 📝 " + ", ".join(LANGUAGES.get(sl, sl) for sl in srts) if srts else ""))

# ================================================================= 5️⃣ ĐĂNG VIDEO
with tabs[5]:
    st.subheader("5. Đăng lên YouTube / TikTok")
    outs = [(k, v) for k, v in D.get("outputs", {}).items() if Path(v["video"]).exists()]
    if not outs:
        st.info("Xuất video ở bước 4 trước, xem lại cho ưng rồi quay lại đây đăng.")
    else:
        P = D.setdefault("publish", {})
        keys = [k for k, _ in outs]
        out_map = dict(outs)

        def out_label(k: str) -> str:
            v = out_map[k]
            return (f"{LANGUAGES.get(k.split('_')[0], 'Không lồng tiếng')} · {Path(v['video']).name} "
                    f"({v['seconds']}s{', ' + v['size'] if v.get('size') else ''})")

        cols = st.columns([5, 3])
        with cols[0]:
            P["video"] = st.selectbox("Video sẽ đăng (file đã xuất ở bước 4)", keys,
                                      index=keys.index(P["video"]) if P.get("video") in keys else 0,
                                      format_func=out_label, key=K("pubvideo"))
            vout = out_map[P["video"]]
            vpath = Path(vout["video"])
            portrait = D.get("aspect") == "9:16"
            vlang = P["video"].split("_")[0] if P["video"].split("_")[0] in LANGUAGES else D["primary_lang"]

            # ---------- nội dung đăng
            with st.container(border=True):
                st.markdown("##### 📝 Tiêu đề, mô tả & hashtag")
                llm_p = ref_llm()
                if st.button("✨ AI gợi ý theo kịch bản", disabled=llm_p is None, key=K("pubsuggest"),
                             help="Dùng mô hình AI đã chọn ở bước 1, viết bằng ngôn ngữ của video đang chọn."
                             if llm_p else "Kết nối mô hình AI ở tab ⚙️ trước."):
                    narr = [(s.get("narration") or {}).get(vlang, "") for s in proj.scenes]
                    try:
                        with st.spinner("Đang viết tiêu đề và hashtag..."):
                            sug = publish.suggest_meta(llm_p, D.get("title", ""), D.get("topic", ""), narr,
                                                       LANGUAGES.get(vlang, vlang), portrait)
                        for f in ("title", "description", "caption", "hashtags"):
                            P[f] = sug[f]
                            st.session_state.pop(K(f"pub_{f}"), None)  # ô nhập lấy lại giá trị mới từ P
                        proj.save()
                        st.rerun()
                    except Exception as e:
                        st.error(f"Không gợi ý được: {e}")
                P.setdefault("title", D.get("title", ""))
                P["title"] = st.text_input(f"Tiêu đề YouTube (tối đa {publish.YT_TITLE_MAX} ký tự)", P.get("title", ""),
                                           max_chars=publish.YT_TITLE_MAX, key=K("pub_title"))
                P["description"] = st.text_area("Mô tả YouTube", P.get("description", ""), height=110,
                                                 key=K("pub_description"))
                P["caption"] = st.text_area("Chú thích TikTok (câu mở đầu; để trống thì dùng tiêu đề)",
                                            P.get("caption", ""), height=70, key=K("pub_caption"))
                P["hashtags"] = st.text_input("Hashtag (cách nhau bằng dấu cách)", P.get("hashtags", ""),
                                              placeholder="#hoathinh #khampha #shorts", key=K("pub_hashtags"))
                tags = publish.parse_tags(P["hashtags"])
                ytm = publish.youtube_meta(P)
                if tags:
                    st.caption("Hashtag: " + publish.hashtag_line(tags)
                               + (f" · YouTube nhận {len(ytm['tags'])}/{len(tags)} thẻ (giới hạn 500 ký tự)"
                                  if len(ytm["tags"]) < len(tags) else ""))
                with st.expander("👀 Xem trước nội dung sẽ đăng"):
                    st.markdown("**YouTube**")
                    st.text(f"{ytm['title']}\n\n{ytm['description']}")
                    st.markdown("**TikTok**")
                    st.text(publish.tiktok_caption(P))
        with cols[1]:
            st.video(str(vpath))

        # ---------- nơi đăng
        st.markdown("##### 📤 Đăng lên đâu")
        PLAT = {}
        pcols = st.columns(2)
        for col, plat in zip(pcols, publish.PLATFORMS):
            S = P.setdefault(plat, {"on": True, "privacy": "public", "ai_label": plat == "tiktok"})
            with col, st.container(border=True):
                S["on"] = st.checkbox(f"**{publish.PLATFORMS[plat]}**", bool(S.get("on", True)), key=K(f"pub_{plat}_on"))
                methods = list(publish.METHODS)
                saved_m = config.get_setting(f"publish_method_{plat}", publish.M_BROWSER)
                method = st.radio("Cách đăng", methods, index=methods.index(saved_m) if saved_m in methods else 0,
                                  format_func=publish.METHODS.get, horizontal=True, key=f"pub_method_{plat}")
                if method != saved_m:
                    config.set_setting(f"publish_method_{plat}", method)
                privs = list(publish.PRIVACY) if plat == "youtube" else ["public", "friends", "private"]
                plabel = {**publish.PRIVACY, "friends": "Bạn bè (theo dõi nhau)"}
                if method == publish.M_BROWSER and plat == "tiktok":
                    S["privacy"] = "public"
                    st.caption("Chế độ xem: Mọi người (mặc định của TikTok Studio).")
                else:
                    S["privacy"] = st.radio("Chế độ xem", privs, horizontal=True, format_func=plabel.get,
                                            index=privs.index(S.get("privacy")) if S.get("privacy") in privs else 0,
                                            key=K(f"pub_{plat}_priv"))
                S["ai_label"] = st.checkbox(
                    "Khai báo nội dung do AI tạo" if plat == "tiktok" else "Khai báo nội dung thay đổi / tổng hợp (AI trông như thật)",
                    bool(S.get("ai_label")), key=K(f"pub_{plat}_ai"),
                    help="TikTok yêu cầu gắn nhãn video AI trông như thật; YouTube yêu cầu khai báo nội dung tổng hợp "
                         "dễ nhầm là thật (người thật, sự kiện thật). Hoạt hình / người que thì YouTube không bắt buộc.")
                ok_m, msg_m = publish.method_status(plat, method)
                st.markdown(("✅ " if ok_m else "⚪ ") + msg_m)
                if method == publish.M_BROWSER:
                    b = st.columns(2)
                    if b[0].button("🔑 Đăng nhập", key=f"pub_login_{plat}",
                                   help="Mở Edge bằng hồ sơ riêng của app. Đăng nhập xong thì ĐÓNG cửa sổ Edge đó."):
                        try:
                            publish.open_login(plat)
                            st.info("Đăng nhập trong cửa sổ Edge vừa mở, xong thì đóng cửa sổ đó rồi bấm 🔍 Kiểm tra.")
                        except Exception as e:
                            st.error(str(e))
                    if b[1].button("🔍 Kiểm tra", key=f"pub_check_{plat}"):
                        with st.spinner("Đang mở ẩn trang tải lên..."):
                            logged = publish.browser_check(plat, lambda m: None)
                        config.set_setting(f"publish_login_{plat}", time.strftime("%d/%m %H:%M") if logged else "")
                        st.rerun()
                if plat == "tiktok" and S["on"] and not portrait:
                    st.caption("⚠️ Video ngang 16:9: TikTok vẫn nhận nhưng hiện viền đen; nên xuất dọc 9:16.")
                if plat == "youtube" and S["on"]:
                    st.caption("Video dọc ≤ 3 phút được YouTube tự xếp vào Shorts." if portrait else
                               "Video ngang: đăng như video thường.")
            PLAT[plat] = (method, ok_m)

        with st.expander("🔧 Cài đặt API chính thức (chỉ cần khi chọn 🔑 API)"):
            st.markdown(
                "**Lưu ý:** API của cả YouTube và TikTok **khoá video ở chế độ riêng tư** cho tới khi ứng dụng của bạn "
                "qua vòng duyệt (audit). YouTube khoá vĩnh viễn video đã đăng lúc chưa duyệt; TikTok còn bắt tài khoản "
                "phải để riêng tư. Muốn đăng công khai ngay thì dùng 🌐 Trình duyệt.")
            a1, a2 = st.columns(2)
            with a1:
                st.markdown("**YouTube Data API v3**")
                st.caption("1) console.cloud.google.com → tạo project → bật *YouTube Data API v3*. 2) *OAuth consent "
                           "screen*: External, thêm email của bạn vào Test users (hoặc Publish app để token không hết hạn "
                           "sau 7 ngày). 3) *Credentials* → Create OAuth client ID → **Desktop app** → tải file JSON lên "
                           "đây. 4) Bấm Đăng nhập YouTube.")
                up = st.file_uploader("File OAuth client (JSON)", type=["json"], key="pub_yt_client")
                if up is not None and st.button("💾 Lưu file client", key="pub_yt_save"):
                    try:
                        publish.yt_save_client(up.getvalue())
                        st.success("Đã lưu. Bấm Đăng nhập YouTube.")
                    except Exception as e:
                        st.error(str(e))
                if st.button("🔐 Đăng nhập YouTube (API)", disabled=not publish.YT_CLIENT_FILE.exists(), key="pub_yt_conn"):
                    try:
                        with st.spinner("Cấp quyền trong trình duyệt vừa mở (tối đa 5 phút)..."):
                            publish.yt_connect()
                        st.success("Đã đăng nhập YouTube.")
                    except Exception as e:
                        st.error(f"Không đăng nhập được: {e}")
            with a2:
                st.markdown("**TikTok Content Posting API**")
                st.caption("1) developers.tiktok.com → Manage apps → tạo app, nền tảng **Desktop**. 2) Thêm *Login Kit* "
                           f"với Redirect URI `{publish.TT_REDIRECT}` và *Content Posting API* (bật Direct Post). "
                           "3) Thêm tài khoản của bạn vào Sandbox / Target users. 4) Dán Client key + secret, Lưu, "
                           "rồi Đăng nhập TikTok.")
                ck = st.text_input("Client key", config.get_key(publish.TT_KEY), type="password", key="pub_tt_key")
                cs = st.text_input("Client secret", config.get_key(publish.TT_SECRET), type="password", key="pub_tt_secret")
                c = st.columns(2)
                if c[0].button("💾 Lưu", key="pub_tt_save", disabled=not (ck.strip() and cs.strip())):
                    config.save_key(publish.TT_KEY, ck)
                    config.save_key(publish.TT_SECRET, cs)
                    st.success("Đã lưu vào .env")
                if c[1].button("🔐 Đăng nhập TikTok (API)", key="pub_tt_conn",
                               disabled=not (config.get_key(publish.TT_KEY) and config.get_key(publish.TT_SECRET))):
                    try:
                        with st.spinner("Cấp quyền trong trình duyệt vừa mở (tối đa 5 phút)..."):
                            publish.tt_connect()
                            info = publish.tt_creator()
                        st.success(f"Đã đăng nhập TikTok: {info.get('creator_nickname') or info.get('creator_username', '')}"
                                   f" · được phép: {', '.join(info.get('privacy_level_options') or [])}")
                    except Exception as e:
                        st.error(f"Không đăng nhập được: {e}")

        # ---------- đăng (1 click)
        targets = [p for p in publish.PLATFORMS if P[p].get("on")]
        mtime = int(vpath.stat().st_mtime)
        posted = [r for r in D.get("published", []) if r.get("video") == str(vpath) and r.get("mtime") == mtime
                  and r.get("platform") in targets]
        not_ready = [publish.PLATFORMS[p] for p in targets if not PLAT[p][1]]
        if not_ready:
            st.warning("Chưa sẵn sàng: " + ", ".join(not_ready) + " (xem trạng thái ở từng ô bên trên).")
        again = True
        if posted:
            st.warning("File này đã đăng lên " + ", ".join(sorted({publish.PLATFORMS[r['platform']] for r in posted}))
                       + " rồi.")
            again = st.checkbox("Vẫn đăng thêm lần nữa", key=K("pub_again"))
        reviewed = st.checkbox("Tôi đã xem lại video ở bước 4 và muốn đăng", key=K("pub_reviewed"))
        proj.save()
        go = st.button("🚀 Đăng " + " + ".join(publish.PLATFORMS[p] for p in targets) if targets else "🚀 Đăng",
                       type="primary", key=K("pub_go"),
                       disabled=not targets or bool(not_ready) or not reviewed or not again or not P.get("title", "").strip())
        if go:
            log_box = st.empty()
            for plat in targets:
                method = PLAT[plat][0]
                name = publish.PLATFORMS[plat]
                try:
                    res = publish.publish(plat, method, vpath, P, dict(P[plat]),
                                          lambda m, n=name: log_box.info(f"{n}: {m}" if not m.startswith(n) else m),
                                          proj.dir("output"))
                    D.setdefault("published", []).append({
                        "platform": plat, "method": method, "video": str(vpath), "mtime": mtime,
                        "title": P.get("title", ""), "url": res.get("url", ""), "privacy": res.get("privacy", ""),
                        "time": time.strftime("%Y-%m-%d %H:%M")})
                    proj.save()
                    st.success(f"✅ {name}: đã đăng" + (f" → {res['url']}" if res.get("url") else "")
                               + (f" ({res['note']})" if res.get("note") else ""))
                except Exception as e:
                    st.error(f"❌ {name}: {e}")
            log_box.empty()

        if D.get("published"):
            st.divider()
            st.markdown("#### 🗂️ Đã đăng")
            for r in reversed(D["published"][-20:]):
                st.markdown(f"- {r['time']} · **{publish.PLATFORMS.get(r['platform'], r['platform'])}** "
                            f"({publish.METHODS.get(r['method'], r['method'])}) · {r.get('title', '')} · "
                            f"{Path(r['video']).name}" + (f" · [{r['url']}]({r['url']})" if r.get("url") else ""))
