"""Video Auto Studio: chủ đề → kịch bản (LLM) → video từng cảnh → giọng đọc + phụ đề nhiều ngôn ngữ → MP4.

Chạy:  run.bat   (hoặc .venv\\Scripts\\streamlit run app.py)
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import subprocess
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import pandas as pd
import streamlit as st

from studio import config, media, qa
from studio.base import Provider, ProviderError
from studio.llm import CLI_ENV, LLM_GROUPS, LLM_PROVIDERS, CLIProvider
from studio.project import Project, list_projects
from studio.render import SUBS_BURN, SUBS_NONE, SUBS_SOFT, render_language
from studio.script import generate_script, translate
from studio.image import (IMAGE_PROVIDERS, character_portrait_prompt, character_sheet_prompt, keyframe_prompt,
                          uses_ref_image)
from studio.styles import RANDOM_MODES, STYLES, build_prompt, is_long_prompt_model, open_model_prompt, pick_random
from studio import reference as refm
from studio import upscale
from studio.tts import LANGUAGES, TTS_PROVIDERS, synth_scene
from studio.video import CLIP_CHOICES, VIDEO_PROVIDERS, audio_capable, make_clip, plan_parts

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
try:
    import piper_tts  # noqa: F401  (giọng offline: không cần key, chỉ cần đã cài thư viện)
    FREE.add("piper")
except ImportError:
    pass
MODEL_PREFS = {  # model mặc định gợi ý sau khi kết nối (nếu có trong danh sách)
    "anthropic_api": ["sonnet", "opus"], "openai_api": ["gpt-5", "gpt-4.1", "gpt-4o"],
    "gemini_api": ["flash", "pro"], "fal": ["kling-video/v3/standard/text-to-video", "kling", "seedance", "veo3.1/fast"],
    "veo": ["fast", "veo"], "sora": ["sora-2"], "gemini_tts": ["flash", "tts"],
    "gemini_img": ["flash-image", "image"], "fal_img": ["nano-banana/edit", "/edit"], "openai_img": ["gpt-image"],
    "colab": ["ltx-video-i2v", "ltx-video"], "local": ["ltx-video-i2v", "ltx-video"],
    "colab_img": ["flux", "sdxl"], "local_img": ["flux", "sdxl"],
}
COST_FREE = FREE | {"colab", "local", "colab_img", "local_img"}  # tự chạy trên GPU của mình: không tính phí
LINKED = {"colab": "colab_img", "colab_img": "colab", "local": "local_img", "local_img": "local"}  # chung 1 worker
I2V_HINTS = ("image-to-video", "i2v", "img2vid", "image2video", "reference-to-video")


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


def model_selector(p: Provider, key: str, filt=None) -> str:
    """Chọn model từ danh sách lấy được lúc kết nối (có thể lọc), hoặc tự nhập."""
    models = conn(p.pid).get("models", [])
    if filt:
        models = [m for m in models if filt(m)]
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


def open_login_window(p: CLIProvider) -> None:
    """Mở một cửa sổ terminal mới để đăng nhập CLI (đăng nhập qua trình duyệt)."""
    subprocess.Popen(p.login_command(), creationflags=subprocess.CREATE_NEW_CONSOLE, env={**os.environ, **CLI_ENV})


def provider_card(p: Provider) -> None:
    with st.container(border=True):
        top = st.columns([4, 1.6])
        top[0].markdown(f"**{p.label}**  \n<small>{p.help}</small>", unsafe_allow_html=True)
        top[1].markdown(badge(p.pid) if p.available else '<span class="badge idle">Sắp có</span>', unsafe_allow_html=True)
        if not p.available or p.pid in ("demo",):
            return
        cli_ready = True
        if isinstance(p, CLIProvider) and p.kind != "custom":
            try:
                st.caption(f"💻 Đã cài: `{p.exe()}`")
            except ProviderError:
                cli_ready = False
                st.warning("Chưa cài CLI này. Chạy lệnh sau trong terminal rồi bấm Kết nối:")
                st.code(p.install, language="powershell")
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
        if isinstance(p, CLIProvider) and p.kind != "custom" and cli_ready:
            if bcols[1].button("🔑 Mở cửa sổ đăng nhập", key=f"login_{p.pid}",
                               help="Mở terminal để đăng nhập tài khoản (qua trình duyệt). Xong thì bấm Kết nối."):
                open_login_window(p)
                st.toast("Đã mở cửa sổ đăng nhập. Đăng nhập xong hãy bấm 🔌 Kết nối.")
        if bcols[0].button("🔌 Kết nối", key=f"btn_{p.pid}", type="primary", disabled=not cli_ready):
            if p.key_env and new_key is not None and new_key.strip() != config.get_key(p.key_env):
                config.save_key(p.key_env, new_key)
            twin = {**VIDEO, **IMG}.get(LINKED.get(p.pid, ""))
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
    return hashlib.sha1(path.read_bytes()).hexdigest()[:10] if path and path.exists() else ""


def run_jobs(indices: list[int], work, conc: int, status, on_ok, on_err, what: str = "Cảnh") -> None:
    """Chạy song song work(i, log) cho từng cảnh; cập nhật trạng thái trên màn hình (luồng chính)."""
    q: queue.Queue = queue.Queue()
    lines = {i: "⏳ chờ..." for i in indices}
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
                try:
                    on_ok(i, f.result())
                    lines[i] = "✅ xong"
                except Exception as e:
                    on_err(i, e)
                    lines[i] = f"❌ {str(e)[:300]}"
            status.markdown(chr(10).join(f"- **{what} {i + 1}**: {lines[i]}" for i in indices))


def qa_caption(res: dict) -> str:
    issues = "; ".join(res.get("issues") or [])
    return f"🔍 AI chấm {res.get('score', '?')}/10" + (f" · {issues[:220]}" if issues else "")


def need_save_editor(key: str) -> None:
    if key in st.session_state:
        del st.session_state[key]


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
        os.startfile(proj.path)  # noqa: S606 (Windows)

st.sidebar.divider()
st.sidebar.markdown("**Quy trình**  \n⚙️ Kết nối dịch vụ  \n1️⃣ Viết kịch bản  \n2️⃣ Tạo video từng cảnh  \n"
                    "3️⃣ Giọng đọc & ngôn ngữ  \n4️⃣ Xuất video")

tabs = st.tabs(["⚙️ Kết nối", "1️⃣ Kịch bản", "2️⃣ Tạo video", "3️⃣ Giọng đọc & ngôn ngữ", "4️⃣ Xuất video"])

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
        cols = st.columns(2)
        D["total_seconds"] = int(cols[0].number_input("Tổng thời lượng (giây)", 10, 1800, int(D["total_seconds"]), 5,
                                                      key=K("total")))
        D["clip_seconds"] = cols[1].selectbox("Độ dài mỗi clip nhỏ (giây)", CLIP_CHOICES,
                                              index=CLIP_CHOICES.index(int(D["clip_seconds"])) if int(D["clip_seconds"]) in CLIP_CHOICES else 3,
                                              key=K("clip"), help="Mỗi cảnh = 1 clip AI chuyển động thật dài đúng chừng này giây. "
                                                                  "Model không tạo đủ dài trong 1 lần (Veo 8s, Colab 6s...) thì app "
                                                                  "tạo tiếp từ khung hình cuối rồi nối lại cho liền mạch.")
        n_clips = max(1, -(-D['total_seconds'] // D['clip_seconds']))
        st.caption(f"≈ {n_clips} clip × {D['clip_seconds']}s → ghép thành 1 video ~{n_clips * D['clip_seconds']}s "
                   "(giống video Gemini: mỗi lần tạo 1 clip ngắn rồi ghép lại)")

    llm_ids = sorted((p.pid for p in LLM_PROVIDERS), key=lambda x: not is_ok(x))  # đã kết nối lên đầu
    default_llm = D.get("llm") or next((p for p in llm_ids if is_ok(p)), llm_ids[0])
    D["llm"] = st.selectbox("Mô hình AI (xem tài liệu, viết kịch bản & dịch)", llm_ids, index=llm_ids.index(default_llm),
                            format_func=lambda pid: label_with_status(LLM[pid]), key=K("llm"))
    if not is_ok(D["llm"]):
        st.warning("Dịch vụ này chưa kết nối. Vào tab ⚙️ Kết nối trước.")
    proj.save()

    # ---------- 📚 tài liệu tham khảo & skill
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
            D["ref_source"] = src
            REF = active_ref()
            if REF and D["style"] in RANDOM_MODES | {"REF": 0}:  # dùng luôn phong cách của tài liệu
                D["style"] = "REF"
                apply_style("REF")
            elif not REF and D["style"] == "REF":
                D["style"] = "RND_ALL"
                apply_style(pick_random("RND_ALL"))
            need_save_editor(K("style"))
            proj.save()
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
            with st.expander("🔎 Xem & sửa kết quả AI phân tích"):
                ek = K(f"refedit:{src}")
                new_a = dict(A)
                new_a["script_guide"] = st.text_area("Cách viết kịch bản (EN)", A.get("script_guide", ""), key=ek + "g")
                new_a["content_notes"] = st.text_area("Nội dung đáng dùng (EN)", A.get("content_notes", ""), key=ek + "c")
                new_a["style_anchor"] = st.text_area("Phong cách hình ảnh (EN)", A.get("style_anchor", ""), key=ek + "s")
                new_a["character"] = st.text_input("Nhân vật chính (EN)", A.get("character", ""), key=ek + "ch")
                new_a["other_characters"] = st.text_area("Nhân vật phụ hay xuất hiện (EN, mỗi dòng một nhân vật)",
                                                         A.get("other_characters", ""), key=ek + "oc")
                if st.button("💾 Lưu chỉnh sửa", key=ek + "save"):
                    REF["analysis"] = new_a
                    folder = Path(REF.pop("_dir"))
                    refm.save_ref(folder, REF)
                    REF["_dir"] = str(folder)
                    if D["style"] == "REF":
                        apply_style("REF")
                    proj.save()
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
                        n_img = sum(len(x["frames"]) for x in sources)
                        st.write(f"{LLM[D['llm']].label} đang xem {n_img} ảnh và đọc tài liệu…")
                        analysis = refm.analyze(LLM[D["llm"]], sources, work, goal)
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

    if st.toggle("✏️ Sửa tay mô tả phong cách & nhân vật (chèn vào mọi prompt hình)", value=style == "CUSTOM",
                 key=K("manualstyle")):
        D["style_anchor"] = st.text_area("Phong cách (tiếng Anh)", D["style_anchor"], key=K("anchor"))
        D["character"] = st.text_input("Nhân vật chính (tiếng Anh)", D["character"], key=K("character"))
    proj.save()

    overwrite_ok = True
    if proj.scenes:
        overwrite_ok = st.checkbox("Viết lại sẽ thay toàn bộ kịch bản hiện tại (các clip đã tạo sẽ không khớp nữa)",
                                   key=K("overwrite"))
    if st.button("✍️ Viết kịch bản", type="primary", disabled=not (D["topic"].strip() or REF) or not overwrite_ok):
        with st.spinner(f"{LLM[D['llm']].label} đang viết kịch bản..."):
            try:
                used = REF_STYLE if D["style"] == "REF" else STYLES[D.get("style_pick") or D["style"]]
                res = generate_script(LLM[D["llm"]], D["topic"],
                                      {"name": used["name"], "anchor": D["style_anchor"], "character": D["character"]},
                                      D["aspect"], D["total_seconds"], D["clip_seconds"], D["primary_lang"], D["extra"],
                                      refm.script_context(REF))
                D["title"] = res["title"] or D["name"]
                if res["character"] and used["kind"] != "stick":  # 2D/3D/tuỳ chỉnh: nhân vật hợp với chủ đề
                    D["character"] = res["character"]
                    need_save_editor(K("character"))
                D["scenes"] = [{"id": uuid.uuid4().hex[:8], "narration": {D["primary_lang"]: s["narration"]},
                                "visual_prompt": s["visual_prompt"], "sound": s.get("sound", "")} for s in res["scenes"]]
                proj.save()
                need_save_editor(K("scene_editor"))
                st.rerun()
            except ProviderError as e:
                st.error(str(e))

    if proj.scenes:
        st.markdown(f"#### 📝 {D.get('title') or D['name']}")
        D["title"] = st.text_input("Tiêu đề", D.get("title", ""), key=K("title"))
        pl = D["primary_lang"]
        df = pd.DataFrame([{"id": s["id"], "Lời thoại": s["narration"].get(pl, ""), "Prompt hình ảnh (EN)": s["visual_prompt"],
                            "Âm thanh (EN)": s.get("sound", "")}
                           for s in proj.scenes])
        edited = st.data_editor(df, num_rows="dynamic", width="stretch", hide_index=False, key=K("scene_editor"),
                                column_order=["Lời thoại", "Prompt hình ảnh (EN)", "Âm thanh (EN)"],
                                column_config={"Lời thoại": st.column_config.TextColumn(width="large"),
                                               "Prompt hình ảnh (EN)": st.column_config.TextColumn(width="large"),
                                               "Âm thanh (EN)": st.column_config.TextColumn(
                                                   width="medium", help="Tiếng động/không khí của cảnh, gửi cho model video có tạo tiếng (Veo 3, Sora 2...)")})
        st.caption("Sửa trực tiếp trong bảng (thêm/xoá dòng được), rồi bấm **Lưu kịch bản**.")
        if st.button("💾 Lưu kịch bản"):
            old = {s["id"]: s for s in proj.scenes}
            new_scenes = []
            for _, row in edited.iterrows():
                sid = row.get("id") if isinstance(row.get("id"), str) else None
                sc = old.get(sid, {"id": uuid.uuid4().hex[:8], "narration": {}})
                sc["narration"][pl] = str(row["Lời thoại"] or "").strip()
                sc["visual_prompt"] = str(row["Prompt hình ảnh (EN)"] or "").strip()
                snd = row.get("Âm thanh (EN)")
                sc["sound"] = str(snd).strip() if isinstance(snd, str) else ""
                new_scenes.append(sc)
            D["scenes"] = new_scenes
            proj.save()
            need_save_editor(K("scene_editor"))
            st.success("Đã lưu.")
            st.rerun()
        with st.expander("Xem prompt đầy đủ gửi cho model video (cảnh 1)"):
            st.code(build_prompt(D["style_anchor"], D["character"], proj.scenes[0]["visual_prompt"]), language=None)
        proj.save()

# ================================================================= 2️⃣ TẠO VIDEO
with tabs[2]:
    st.subheader("2. Hình ảnh & video từng cảnh")
    if not proj.scenes:
        st.info("Viết kịch bản ở bước 1 trước.")
    else:
        V = D["video"]
        I = D.setdefault("image", {"provider": "", "price_per_image": 0.04, "use_ref": True})
        I2V_CAPABLE = {"fal", "replicate", "veo", "sora", "colab", "local", "demo"}

        # ---------- nguồn video
        vids = [p.pid for p in VIDEO_PROVIDERS if p.available]
        vids.sort(key=lambda x: (x in ("motion", "demo"), not is_ok(x)))  # video AI thật đã kết nối lên đầu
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
            if V["provider"] in ("demo", "motion"):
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

        # ---------- ảnh nhân vật + ảnh khung hình
        char_path = proj.path / D["character_image"] if D.get("character_image") else None
        char_path = char_path if char_path and char_path.exists() else None
        frame_prompts, frame_sigs = [], []
        style_refs = refm.style_ref_paths(REF) if D["style"] == "REF" else []
        if use_image:
            with st.container(border=True):
                st.markdown("#### 🖼️ Ảnh khung hình cho từng cảnh")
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
                worker_img = I["provider"] in LINKED
                long_prompt = worker_img and is_long_prompt_model(imodel)  # FLUX: prompt dài, không ảnh tham chiếu
                ref_ok = not worker_img or uses_ref_image(imodel)
                llm_p = LLM.get(D.get("llm") or "")
                qa_possible = bool(llm_p and is_ok(llm_p.pid) and llm_p.sees_images)
                others = (REF or {}).get("analysis", {}).get("other_characters") or ""
                others = "; ".join(others) if isinstance(others, list) else str(others)

                def draw_checked(prompt: str, out: Path, visual: str, refs: list[Path], aspect: str, log) -> dict | None:
                    """Vẽ một ảnh; bật AI kiểm tra thì chấm + vẽ lại tối đa N lần, giữ ảnh điểm cao nhất."""
                    def draw(pr, dst):
                        ip.generate(imodel, pr, aspect, refs, dst, log)
                    if not (qa_possible and I.get("qa", True)):
                        tmp = out.with_name(out.stem + ".new" + out.suffix)
                        draw(prompt, tmp)
                        tmp.replace(out)
                        return None
                    return qa.best_of(draw, lambda path: qa.check_image(llm_p, path, visual, D["character"],
                                                                       D["style_anchor"], others),
                                      prompt, out, int(I.get("qa_tries", 3)), log)

                left, right = st.columns([1, 2])
                with left:
                    st.markdown("**🧍 Nhân vật tham chiếu**")
                    if char_path:
                        st.image(str(char_path), width="stretch")
                        if D.get("character_qa"):
                            st.caption(qa_caption(D["character_qa"]))
                    else:
                        st.caption("Chưa có. Tạo bằng AI hoặc tải ảnh của bạn lên. Ảnh này được gửi kèm khi vẽ mọi cảnh "
                                   "để nhân vật giống nhau.")
                    if st.button("✨ Tạo ảnh nhân vật", key=K("mkchar"), disabled=not imodel):
                        with st.spinner("Đang vẽ ảnh nhân vật..."):
                            try:
                                char_prompt = character_portrait_prompt if I["provider"] in LINKED else character_sheet_prompt
                                D["character_qa"] = draw_checked(
                                    char_prompt(D["style_anchor"], D["character"], len(style_refs)),
                                    proj.path / "character.png", "Full body character portrait of the main character "
                                    "alone on a plain background.", style_refs, "16:9", lambda m: None)
                                D["character_image"] = "character.png"
                                proj.save()
                                st.rerun()
                            except Exception as e:
                                st.error(str(e))
                    up = st.file_uploader("Hoặc tải ảnh nhân vật lên", type=["png", "jpg", "jpeg", "webp"], key=K("charup"))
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
                                               key=K("useref"), disabled=not char_path or not ref_ok)
                    use_ref = bool(I["use_ref"] and char_path and ref_ok)
                    if not ref_ok:
                        st.caption("ℹ️ FLUX không nhận ảnh tham chiếu: nhân vật được giữ giống nhau nhờ mô tả nhân vật "
                                   "đầy đủ (bước 1) đưa vào prompt mọi cảnh.")
                    use_style = False
                    if style_refs and ref_ok:
                        I["use_style_refs"] = st.checkbox(f"Gửi kèm {len(style_refs)} ảnh mẫu phong cách từ tài liệu tham khảo",
                                                          bool(I.get("use_style_refs", True)), key=K("usestyle"),
                                                          help="Giúp AI vẽ đúng nét như video mẫu. Nguồn Colab (SDXL) chỉ dùng "
                                                               "được 1 ảnh tham chiếu nên sẽ ưu tiên ảnh nhân vật.")
                        use_style = bool(I["use_style_refs"])
                    srefs = style_refs if use_style else []
                    ref_sig = (fhash(char_path) if use_ref else "") + "".join(fhash(x) for x in srefs)
                    for s in proj.scenes:
                        if worker_img:  # model mở trên worker: cảnh + hành động lên đầu; FLUX: mô tả nhân vật đầy đủ
                            fp = open_model_prompt(D["style_anchor"], D["character"], s["visual_prompt"], still=True,
                                                   detail=long_prompt)
                        else:
                            fp = keyframe_prompt(D["style_anchor"], D["character"], s["visual_prompt"], use_ref, len(srefs))
                        frame_prompts.append(fp)
                        frame_sigs.append(fp + "|ref:" + ref_sig + "|" + D["aspect"])

                    def frame_ok(i: int) -> bool:
                        s = proj.scenes[i]
                        return bool(s.get("frame")) and (proj.path / s["frame"]).exists() and s.get("frame_sig") == frame_sigs[i]

                    ftodo = [i for i in range(len(proj.scenes)) if not frame_ok(i)]
                    c = st.columns(3)
                    I["price_per_image"] = c[0].number_input("Giá (USD / ảnh)", 0.0, 2.0, float(I.get("price_per_image", 0.04)),
                                                             0.005, format="%.3f", key=K("iprice"))
                    redo_all = c[1].checkbox("Vẽ lại tất cả", key=K("iredo"))
                    ftargets = list(range(len(proj.scenes))) if redo_all else ftodo
                    c[2].metric("Ước tính", f"${len(ftargets) * (0 if I['provider'] in COST_FREE else I['price_per_image']):.2f}",
                                f"{len(ftargets)} ảnh", delta_color="off")
                    qc = st.columns([3, 1])
                    I["qa"] = qc[0].checkbox(
                        "🔍 AI kiểm tra từng ảnh (đủ nhân vật, đúng dáng béo/gầy, đúng hành động, bối cảnh) và tự vẽ lại "
                        "nếu sai", bool(I.get("qa", True)) and qa_possible, key=K("iqa"), disabled=not qa_possible,
                        help=(f"{llm_p.label} xem ảnh vừa vẽ, chấm điểm 0–10 so với mô tả cảnh; dưới "
                              f"{qa.PASS_SCORE} điểm thì vẽ lại với câu sửa lỗi đặt đầu prompt, giữ ảnh điểm cao nhất."
                              if qa_possible else "Cần mô hình AI xem được ảnh (Claude/Codex/Gemini CLI hoặc API) "
                                                  "ở bước 1 và đã kết nối."))
                    I["qa_tries"] = int(qc[1].number_input("Vẽ tối đa (lần/ảnh)", 1, 5, int(I.get("qa_tries", 3)),
                                                           key=K("iqatries"), disabled=not I["qa"]))
                    iconc = st.slider("Số ảnh vẽ song song", 1, 4, 3, key=K("iconc"),
                                      help="Worker GPU vẽ lần lượt; chạy song song giúp AI chấm ảnh này trong lúc "
                                           "worker vẽ ảnh khác.")
                    if st.button(f"🎨 Tạo ảnh khung hình ({len(ftargets)} cảnh)", type="primary",
                                 disabled=not ftargets or not imodel, key=K("mkframes")):
                        refs = ([char_path] if use_ref else []) + srefs

                        def frame_job(i, log):
                            out = proj.dir("frames") / f"scene_{proj.scenes[i]['id']}.png"
                            res = draw_checked(frame_prompts[i], out, proj.scenes[i]["visual_prompt"], refs,
                                               D["aspect"], log)
                            return out, res

                        def frame_done(i, result):
                            out, res = result
                            s = proj.scenes[i]
                            s["frame"], s["frame_sig"], s["frame_error"] = str(out.relative_to(proj.path)), frame_sigs[i], ""
                            s["frame_qa"] = res
                            proj.save()

                        def frame_fail(i, e):
                            proj.scenes[i]["frame_error"] = str(e)
                            proj.save()

                        run_jobs(ftargets, frame_job, iconc, st.empty(), frame_done, frame_fail, "Ảnh cảnh")
                        st.rerun()
                    if ftodo:
                        st.caption(f"⚠️ {len(ftodo)} cảnh chưa có ảnh khung hình (hoặc prompt/nhân vật đã đổi).")

        # ---------- tham số model video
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
                    try:
                        st.json({k: {x: v[x] for x in ("type", "enum", "default", "description") if x in v}
                                 for k, v in vp.schema(model).items()}, expanded=False)
                    except Exception as e:
                        st.caption(str(e))

            target = float(D["clip_seconds"])
            try:
                vprops = vp.schema(model)
            except Exception:
                vprops = {}
            with_sound = audio_capable(vp, model, vprops)
            parts = plan_parts(vprops, {**V["params"], "_aspect": D["aspect"]}, target) or [target]
            secs = sum(parts)  # số giây model thật sự tạo (tính tiền)
            if V["provider"] not in ("motion", "demo"):
                if len(parts) > 1:
                    st.info(f"🎞️ Mỗi cảnh {target:g}s: model tạo tối đa {max(parts):g}s/lần → app tạo "
                            f"{' + '.join(f'{p:g}s' for p in parts)} (đoạn sau bắt đầu từ khung hình cuối của đoạn trước) "
                            f"rồi nối và cắt đúng {target:g}s.")
                elif parts[0] > target + 0.25:
                    st.caption(f"Model tạo {parts[0]:g}s, app cắt còn đúng {target:g}s mỗi cảnh.")
                st.caption("🔊 Model này tự tạo tiếng (tiếng động, không khí): cột 'Âm thanh (EN)' ở bước 1 được gửi kèm prompt."
                           if with_sound else "🔇 Model này tạo video không có tiếng: thêm giọng đọc/nhạc nền ở bước 4.")

            def video_prompt(s: dict) -> str:
                if V["provider"] in ("colab", "local"):  # LTX/Wan: chỉ đọc ~128 token đầu → hành động lên đầu
                    return open_model_prompt(D["style_anchor"], D["character"], s["visual_prompt"])
                p = build_prompt(D["style_anchor"], D["character"], s["visual_prompt"])
                return p + (f" Audio: {s['sound']}" if with_sound and s.get("sound") else "")

            final_prompts = [video_prompt(s) for s in proj.scenes]

            def frame_of(i: int) -> Path | None:
                s = proj.scenes[i]
                p = proj.path / s["frame"] if s.get("frame") else None
                return p if p and p.exists() else None

            def clip_sig(i: int) -> str:
                return (final_prompts[i] + (f"|img:{fhash(frame_of(i))}" if use_image else "")
                        + ("" if V["provider"] == "motion" else f"|{target:g}s") + f"|{V['provider']}:{model}")

            sigs = [clip_sig(i) for i in range(len(proj.scenes))]

            def set_clip(i: int, out: Path, params: dict) -> None:
                sc = proj.scenes[i]
                sc["clip"], sc["clip_prompt"], sc["clip_error"] = str(out.relative_to(proj.path)), sigs[i], ""
                sc.pop("clip_src", None)
                sc["clip_audio"] = media.has_audio(out)
                fr = frame_of(i) if use_image else None
                if V["provider"] == "motion" and fr:  # ghi lại để lúc xuất dựng lại ở 1080p/2K/4K từ ảnh gốc
                    m = params.get("motion", "auto")
                    sc["clip_src"] = {"type": "motion", "frame": sc["frame"], "frame_hash": fhash(fr),
                                      "motion": media.MOTIONS[i % len(media.MOTIONS)] if m == "auto" else m}

            def needs(i: int) -> bool:
                s = proj.scenes[i]
                return not s.get("clip") or not (proj.path / s["clip"]).exists() or s.get("clip_prompt") != sigs[i]

            todo_all = [i for i in range(len(proj.scenes)) if needs(i)]
            cols = st.columns(4)
            only_missing = cols[0].checkbox("Chỉ tạo cảnh chưa có / đã đổi", True, key=K("onlymiss"))
            todo = todo_all if only_missing else list(range(len(proj.scenes)))
            free_video = V["provider"] in COST_FREE
            V["price_per_second"] = cols[1].number_input("Giá (USD / giây video)", 0.0, 10.0,
                                                         0.0 if free_video else float(V.get("price_per_second", 0.0)), 0.01,
                                                         format="%.3f", key=K(f"price_{int(free_video)}"),
                                                         disabled=free_video, help="Tham khảo trang giá của nhà cung cấp.")
            if V["provider"] == "fal" and cols[1].button("Tra giá fal.ai", key=K("falprice")):
                hint = vp.price_hint(model)
                st.info(f"Giá fal.ai: {hint}" if hint else "Không tra được giá tự động, xem trang model trên fal.ai.")
            conc = cols[2].slider("Số cảnh chạy song song", 1, 4, 2, key=K("conc"))
            cost = len(todo) * secs * V["price_per_second"]
            cols[3].metric("Ước tính chi phí video", f"${cost:.2f}", f"{len(todo)} cảnh × {secs:g}s", delta_color="off")
            proj.save()

            no_frame = [i + 1 for i in todo if use_image and not frame_of(i)]
            if no_frame:
                st.warning(f"Các cảnh chưa có ảnh khung hình: {no_frame}. Tạo ảnh ở khung phía trên trước.")
            if st.button(f"🎬 Tạo video ({len(todo)} cảnh)", type="primary", disabled=not todo or bool(no_frame)):
                params = dict(V["params"])

                def clip_job(i, log):
                    sc = proj.scenes[i]
                    out = proj.dir("clips") / f"scene_{sc['id']}.mp4"
                    tmp = out.with_name(out.stem + ".new.mp4")
                    make_clip(vp, model, final_prompts[i], {**params, "_label": f"Cảnh {i + 1}", "_index": i, "_aspect": D["aspect"],
                                                            "_caption": sc["visual_prompt"]},
                              tmp, log, frame_of(i) if use_image else None, target)
                    tmp.replace(out)
                    return out

                def clip_done(i, out):
                    set_clip(i, out, params)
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
                    st.markdown(f"**Cảnh {i + 1}**" + (" · ⚠️ cần tạo lại" if stale else ""))
                    if use_image:
                        fr = proj.path / sc["frame"] if sc.get("frame") else None
                        if fr and fr.exists():
                            st.image(str(fr), caption="Ảnh khung hình", width="stretch")
                            if sc.get("frame_qa"):
                                st.caption(qa_caption(sc["frame_qa"]))
                        if sc.get("frame_error"):
                            st.error("Ảnh: " + sc["frame_error"][:300])
                    if clip and clip.exists():
                        st.video(str(clip))
                    else:
                        st.caption("Chưa có clip")
                    if sc.get("clip_error"):
                        st.error(sc["clip_error"][:400])
                    st.caption(sc["narration"].get(D["primary_lang"], "")[:200])
                    bc = st.columns(2)
                    if use_image and imodel and bc[0].button("🔁 Ảnh", key=K(f"regenimg_{sc['id']}"), help="Vẽ lại ảnh cảnh này"):
                        with st.spinner(f"Đang vẽ ảnh cảnh {i + 1}..."):
                            out = proj.dir("frames") / f"scene_{sc['id']}.png"
                            try:
                                sc["frame_qa"] = draw_checked(frame_prompts[i], out, sc["visual_prompt"],
                                                              ([char_path] if use_ref else []) + srefs, D["aspect"],
                                                              lambda m: None)
                                sc["frame"], sc["frame_sig"], sc["frame_error"] = str(out.relative_to(proj.path)), frame_sigs[i], ""
                            except Exception as e:
                                sc["frame_error"] = str(e)
                            proj.save()
                        st.rerun()
                    can_video = model and (not use_image or frame_of(i))
                    if can_video and bc[1].button("🔁 Video", key=K(f"regen_{sc['id']}"), help="Tạo lại clip cảnh này"):
                        with st.spinner(f"Đang tạo clip cảnh {i + 1}..."):
                            out = proj.dir("clips") / f"scene_{sc['id']}.mp4"
                            tmp = out.with_name(out.stem + ".new.mp4")
                            try:
                                make_clip(vp, model, final_prompts[i], {**V["params"], "_label": f"Cảnh {i + 1}", "_index": i, "_aspect": D["aspect"],
                                                                        "_caption": sc["visual_prompt"]},
                                          tmp, lambda m: None, frame_of(i) if use_image else None, target)
                                tmp.replace(out)
                                set_clip(i, out, V["params"])
                            except Exception as e:
                                sc["clip_error"] = str(e)
                            proj.save()
                        st.rerun()

# ================================================================= 3️⃣ GIỌNG ĐỌC & NGÔN NGỮ
with tabs[3]:
    st.subheader("3. Giọng đọc & ngôn ngữ")
    if not proj.scenes:
        st.info("Viết kịch bản ở bước 1 trước.")
    else:
        pl = D["primary_lang"]
        chosen = st.multiselect("Các ngôn ngữ muốn xuất (mỗi ngôn ngữ = 1 file video + 1 file phụ đề)", list(LANGUAGES),
                                default=[pl] + [l for l in D["langs"] if l != pl and l in LANGUAGES],
                                format_func=LANGUAGES.get, key=K("langs"))
        if pl not in chosen:
            chosen.insert(0, pl)
        D["langs"] = {l: D["langs"].get(l, {"provider": "edge", "voice": "", "rate": 0, "gender": "F"}) for l in chosen}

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
        if set(D["langs"]) - set(ready):
            st.warning("Chưa có lời thoại cho: " + ", ".join(LANGUAGES[l] for l in D["langs"] if l not in ready)
                       + ". Dịch ở bước 3.")
        cols = st.columns([3, 2, 3])
        langs = cols[0].multiselect("Ngôn ngữ giọng đọc (mỗi ngôn ngữ = 1 file video)", ready, default=ready,
                                    format_func=LANGUAGES.get, key=K("outlangs"))
        voice_on = cols[1].toggle("🔊 Lồng tiếng", True, key=K("voice_on"))
        subs = cols[2].radio("💬 Phụ đề", [SUBS_SOFT, SUBS_BURN, SUBS_NONE], key=K("subs"), format_func={
            SUBS_SOFT: "Track phụ đề (bật/tắt trong trình phát)", SUBS_BURN: "In cứng vào hình",
            SUBS_NONE: "Không phụ đề"}.get)
        SUB_SAME = "same"
        sub_sel = []
        if subs != SUBS_NONE:
            cols = st.columns([3, 5])
            sub_sel = cols[0].multiselect(
                "Ngôn ngữ phụ đề", [SUB_SAME, *ready], key=K("sublangs"),
                default=[x for x in D.get("sub_langs") or [] if x == SUB_SAME or x in ready] or [SUB_SAME],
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

        st.caption("Mỗi ngôn ngữ giọng đọc xuất ra 1 file MP4, kèm file .srt cho từng ngôn ngữ phụ đề. "
                   "Độ dài từng cảnh tự khớp với lời đọc của ngôn ngữ đó.")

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
            if int(Q["res"]) >= 1440:
                st.caption("2K/4K: file lớn hơn nhiều và ghép lâu hơn (vài phút). Video thật nguồn thấp (Colab 768×448) "
                           "phóng lên 4K sẽ mượt hơn nhưng không thể có chi tiết như quay 4K thật.")

        A = D.setdefault("audio", {"music": "", "music_volume": 12, "ducking": True, "keep_clip_audio": False,
                                   "clip_volume": 50})
        if any(s.get("clip_audio") for s in proj.scenes) and not A.get("auto_clip_audio"):
            A.update(keep_clip_audio=True, clip_volume=100, auto_clip_audio=True)  # clip AI có tiếng: giữ như video Gemini
            need_save_editor(K("keepca"))
            need_save_editor(K("cvol"))
        music_dir = config.ROOT / "music"
        music_dir.mkdir(exist_ok=True)
        with st.container(border=True):
            st.markdown("##### 🎵 Âm thanh")
            cols = st.columns([3, 2, 2])
            up = cols[0].file_uploader("Thêm nhạc nền (mp3, wav, m4a...)", type=["mp3", "wav", "m4a", "ogg", "flac", "aac"],
                                       key=K("musicup"))
            if up is not None:
                dst = music_dir / Path(up.name).name
                marker = f"{dst.name}:{up.size}"
                if st.session_state.get(K("music_up")) != marker:  # file mới tải lên: tự chọn đúng 1 lần
                    if not dst.exists() or dst.stat().st_size != up.size:
                        dst.write_bytes(up.getvalue())
                    st.session_state[K("music_up")] = marker
                    A["music"] = dst.name
                    need_save_editor(K("music"))
            tracks = sorted(x.name for x in music_dir.iterdir()
                            if x.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"))
            opts = [""] + tracks
            A["music"] = cols[0].selectbox("Nhạc nền", opts, index=opts.index(A["music"]) if A["music"] in opts else 0,
                                           format_func=lambda x: x or "(không có nhạc)", key=K("music"),
                                           help=f"Thư viện nhạc: {music_dir}")
            if A["music"]:
                cols[0].audio(str(music_dir / A["music"]))
            A["music_volume"] = cols[1].slider("Âm lượng nhạc", 0, 60, int(A["music_volume"]), format="%d%%",
                                               key=K("mvol"), disabled=not A["music"])
            A["ducking"] = cols[1].checkbox("Tự giảm nhạc khi có lời đọc", bool(A["ducking"]), key=K("duck"),
                                            disabled=not A["music"])
            A["keep_clip_audio"] = cols[2].toggle("🔈 Giữ âm thanh gốc của clip", bool(A["keep_clip_audio"]), key=K("keepca"),
                                                  help="Dùng với model có tạo tiếng (Veo, Seedance, Kling...): bật "
                                                       "generate_audio trong tham số model ở bước 2.")
            A["clip_volume"] = cols[2].slider("Âm lượng tiếng gốc", 0, 100, int(A["clip_volume"]), format="%d%%",
                                              key=K("cvol"), disabled=not A["keep_clip_audio"])
        proj.save()
        audio_opts = {"music": str(music_dir / A["music"]) if A["music"] else "", "music_volume": A["music_volume"] / 100,
                      "ducking": A["ducking"], "keep_clip_audio": A["keep_clip_audio"], "clip_volume": A["clip_volume"] / 100}
        bad_tts = [l for l in langs if voice_on and not is_ok(D["langs"][l]["provider"])]
        if bad_tts:
            st.warning("Dịch vụ giọng đọc chưa kết nối cho: " + ", ".join(LANGUAGES[l] for l in bad_tts))
        missing_sub = sorted({x for l in langs for x in subs_for(l) if x not in ready})
        if missing_sub:
            st.warning("Chưa có lời thoại cho phụ đề: " + ", ".join(LANGUAGES[x] for x in missing_sub) + ". Dịch ở bước 3.")
        if st.button("🚀 Xuất video", type="primary",
                     disabled=not langs or bool(no_clip) or bool(bad_tts) or bool(missing_sub)):
            log_box = st.empty()
            for l in langs:
                try:
                    res = render_language(proj, l, voice_on, subs, TTS[D["langs"][l]["provider"]],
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
                os.startfile(proj.dir("output"))  # noqa: S606
            items = [(k, v) for k, v in D["outputs"].items() if Path(v["video"]).exists()]
            per_row = 2 if D["aspect"] == "16:9" else 3
            for start in range(0, len(items), per_row):
                cols = st.columns(per_row)
                for col, (k, v) in zip(cols, items[start:start + per_row]):
                    with col, st.container(border=True):
                        lang = k.split("_")[0]
                        st.markdown(f"**{LANGUAGES.get(lang, lang)}** · {Path(v['video']).name}")
                        srts = v.get("srts") or {lang: v["srt"]}
                        srts = {sl: f for sl, f in srts.items() if Path(f).exists()}
                        burned = v.get("burned", "phude-cung" in k)
                        subs_arg = {LANGUAGES.get(sl, sl): f for sl, f in srts.items()} if srts and not burned else None
                        st.video(v["video"], subtitles=subs_arg)
                        st.caption(f"⏱ {v['seconds']}s" + (f" · 🖼️ {v['size']}" if v.get("size") else "")
                                   + " · 📝 " + ", ".join(LANGUAGES.get(sl, sl) for sl in srts))
