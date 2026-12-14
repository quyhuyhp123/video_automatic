# 📖 Hướng dẫn làm video từ đầu đến cuối

Hướng dẫn này đi theo **cách miễn phí** mà app được thiết kế cho:

- **Antigravity CLI** (hoặc **Codex CLI** khi ở nhà) xem video mẫu, viết kịch bản, vẽ ảnh và chấm ảnh. Dùng gói đăng ký, không trả tiền theo lần.
- **Google Colab** chỉ dùng để tạo **video** (cần GPU).
- **Edge TTS** để lồng tiếng.

Chi tiết từng tính năng xem thêm ở [README.md](README.md).

---

## Tóm tắt nhanh

| Bước | Ở đâu | Làm gì | Thời gian |
|---|---|---|---|
| 0 | Máy tính | Cài Antigravity CLI (và Codex CLI nếu dùng ở nhà), mở app | 1 lần, ~10 phút |
| 1 | Tab ⚙️ Kết nối | Kết nối Antigravity (viết kịch bản + tạo ảnh), Colab (video), Edge TTS (giọng) | ~5 phút |
| 2 | Thanh bên trái | **➕ Tạo dự án mới** | vài giây |
| 3 | Tab 1️⃣ | Đưa video mẫu cho AI xem → kiểm tra nhân vật, âm thanh → **🧠 Tạo skill** (hoặc chọn skill có sẵn) | 3–6 phút |
| 4 | Tab 1️⃣ | Chọn thời lượng, khung hình → **✍️ Viết kịch bản** → sửa → **💾 Lưu kịch bản** | 1–2 phút |
| 5 | Tab 2️⃣ | **🎨 Tạo ảnh khung hình** → xem lại → **🎬 Tạo video** | ~1–2 phút/ảnh, vài phút/clip |
| 6 | Tab 3️⃣ | Bật/tắt lồng tiếng, phụ đề; chọn nhạc (🤖 Tự động / 🔇 Không có / ⚙️ Thiết đặt); chọn giọng | 1–2 phút |
| 7 | Tab 4️⃣ | Chọn độ phân giải, phụ đề → **🚀 Xuất video** | 1–5 phút |
| 8 | Tab 5️⃣ | ✨ AI gợi ý tiêu đề + hashtag → tick đã xem → **🚀 Đăng** YouTube/TikTok | vài phút |

---

## Bước 0. Chuẩn bị (làm một lần)

### Mở app

Bấm đúp **`VideoAuto.vbs`** trong thư mục này. Trình duyệt tự mở http://localhost:8501 sau khoảng 5–10 giây.

- Lần đầu sẽ hiện cửa sổ đen để cài thư viện Python (vài phút). Cứ để nó chạy.
- Muốn xem lỗi chi tiết thì chạy **`run.bat`** thay cho `VideoAuto.vbs`.
- Tắt app: thanh bên trái → **⏻ Tắt app → Tắt ngay**.

### Cài Antigravity CLI (bắt buộc cho cách miễn phí)

Mở **PowerShell** và chạy:

```powershell
irm https://antigravity.google/cli/install.ps1 | iex
```

Sau đó đăng nhập: ở tab ⚙️ Kết nối, bấm **🔑 Mở cửa sổ đăng nhập**, rồi đăng nhập Google trong trình duyệt.

### Cài Codex CLI (tuỳ chọn, chỉ dùng được ở mạng nhà)

Mạng công ty chặn tài khoản ChatGPT cá nhân (lỗi `all_accounts_blocked`). Ở nhà thì làm như sau:

1. Cài Node.js nếu máy chưa có, rồi chạy `npm install -g @openai/codex`.
2. Chạy `codex login` (hoặc bấm **🔑 Mở cửa sổ đăng nhập** trong app) và đăng nhập bằng tài khoản ChatGPT Plus.

---

## Bước 1. Kết nối dịch vụ (tab ⚙️ Kết nối)

Tab này có 4 ô. Với mỗi ô: chọn dịch vụ → bấm **🔌 Kết nối** → thấy 🟢 *Connect success* là được.

| Ô | Chọn | Ghi chú |
|---|---|---|
| ✍️ **Viết kịch bản (LLM)** | Nhà cung cấp **Google (Antigravity / Gemini)** → cách đăng nhập **💻 Antigravity CLI (agy)** | Ở nhà có thể thêm **ChatGPT (OpenAI)** → **💻 Codex CLI** |
| 🖼️ **Tạo ảnh** | **Antigravity CLI (Nano Banana, theo gói…)** | Bấm Kết nối thì app vẽ thử 1 ảnh (~1 phút). Ở nhà có thể thêm **Codex CLI (ChatGPT Plus – GPT Image)** |
| 🎬 **Tạo video** | **Google Colab (Wan / LTX…)** | Dán URL + TOKEN từ notebook (xem bên dưới). Ô 🖼️ *Google Colab* tự kết nối theo |
| 🔊 **Giọng đọc** | **Edge TTS (miễn phí)** | Không cần key |

**Tuỳ chọn thay cho Colab** (video đẹp hơn, không cần GPU):

| Cách | Làm một lần | Chi phí |
|---|---|---|
| **Google Flow qua gflow-cli** (Veo 3.1 Lite, Omni 1.2 Flash; ảnh Nano Banana) | Chạy `uv tool install gflow-cli` trong PowerShell → ô 🎬 chọn **Google Flow qua gflow-cli** → **🔑 Mở cửa sổ đăng nhập**, đăng nhập Google → **🔌 Kết nối**. Nên điền **Giới hạn credit mỗi clip**. Ô 🖼️ chọn **Google Flow qua gflow-cli (Nano Banana)** → Kết nối | Credit Flow của gói Google AI Pro/Ultra. ⚠️ Không phải API chính thức của Google, dùng với tài khoản bạn chấp nhận rủi ro |

### Mở worker trên Google Colab (mỗi lần làm video)

1. Vào https://colab.research.google.com → **File → Upload notebook** → chọn `worker/stickman_colab.ipynb`.
2. **Runtime → Change runtime type** → chọn GPU → **Save**:
   - **T4** (miễn phí): dùng model `ltx-video-0.9.5-i2v`.
   - **L4 / G4 / A100** (gói trả phí): dùng được `wan2.2-ti2v-5b`, chuyển động đẹp hơn.
3. **Runtime → Run all**. Colab hỏi thì bấm **Run anyway**.
4. Đợi ô **③** in ra **URL** (`https://….trycloudflare.com`) và **TOKEN** (1–3 phút). Dán cả hai vào app ở ô 🎬 → Google Colab → **🔌 Kết nối**.

> ⚠️ Giữ tab Colab mở suốt lúc tạo video. Mỗi lần chạy lại notebook thì **URL và TOKEN đều đổi**, phải dán lại.

---

## Bước 2. Tạo dự án

Thanh bên trái → ô **Dự án** → **➕ Tạo dự án mới** → nhập tên (vd *Mèo béo đi làm*) → **Tạo**.

Mỗi dự án là một thư mục trong `projects/`, chứa kịch bản, ảnh, clip và video xuất ra.

---

## Bước 3. Cho AI học theo video mẫu (tab 1️⃣, phần tài liệu tham khảo)

Bỏ qua bước này nếu bạn chỉ muốn tự mô tả phong cách (chọn ở ô **Phong cách**).

### Cách A: phân tích video mẫu mới

1. Ô **Mô hình AI (xem tài liệu, viết kịch bản & dịch)**: chọn **Antigravity CLI**. Đây là mô hình duy nhất **xem và nghe được nguyên video**. Codex và các mô hình khác chỉ xem ảnh ghép các khung hình và không nghe được tiếng.
2. Mở **➕ Thêm tài liệu tham khảo mới**, dán link TikTok / YouTube (mỗi dòng một link), hoặc đường dẫn thư mục video trên máy.
3. (Tuỳ chọn) Ô **Bạn muốn học theo điều gì?**, ví dụ *giữ đúng mèo béo và sếp ngựa, nhạc vui như video 1*.
4. Bấm **🔍 Cho AI xem & phân tích**. Với 3 video TikTok, bước này mất khoảng 2–4 phút.

### Kiểm tra kết quả

- **🎭 Nhân vật**: mỗi nhân vật có một ảnh cắt từ video gốc. Mở **🎭 Sửa nhân vật** nếu cần:
  - Sửa tên hoặc ngoại hình, đặt **⭐ Nhân vật chính**.
  - Ảnh cắt chưa chuẩn: chọn khung hình khác, kéo 2 thanh **Vùng cắt** → **✂️ Cắt lại ảnh nhân vật**. Hoặc **Hoặc thay bằng ảnh của bạn**.
  - **✨ Vẽ lại ảnh sạch, nền trơn** (nên làm): ảnh cắt từ video hay dính nhân vật khác, chữ hoặc nền rối. Chọn **Vẽ bằng** (Antigravity, hoặc Codex khi ở nhà) → **✨ Vẽ lại sạch tất cả** (~1–2 phút mỗi nhân vật). AI vẽ lại đúng nhân vật đó: đứng một mình, toàn thân, nền xám trơn. Hai ảnh hiện cạnh nhau để so sánh. Không ưng thì bấm **↩️ Dùng lại ảnh cắt từ video**.
  - Thiếu nhân vật: **➕ Thêm nhân vật**, hoặc **🔎 Tìm lại nhân vật**.
- **🔊 Thư viện âm thanh**: tiếng động, giọng nhân vật và đoạn nhạc cắt từ video gốc. Nghe thử từng tiếng, xoá tiếng sai, hoặc tự cắt thêm (chọn nguồn, từ giây, đến giây → **✂️ Cắt**). Thư viện trống thì bấm **🎧 Nghe & cắt tiếng**.
- **🔎 Xem & sửa kết quả AI phân tích**: cách viết kịch bản và mô tả phong cách. Sửa xong bấm **💾 Lưu chỉnh sửa**.

### Lưu thành skill để dùng lại

Đặt tên skill → **🧠 Tạo skill**. Skill lưu trong `skills/<tên>/`, gồm nhân vật (cả ảnh sạch), âm thanh, khung hình và kết quả phân tích. Video sau chỉ cần chọn skill ở ô **Đang dùng**, không phải phân tích lại.

### Cách B: dùng skill có sẵn hoặc mang từ máy khác

- Skill đã có trên máy: chọn ở ô **Đang dùng**.
- Skill từ máy khác (vd mang từ máy công ty về nhà):
  1. Ở máy cũ: **📥 Thêm skill có sẵn → 📂 Mở thư mục skills**. Copy thư mục skill (hoặc nén `.zip`) sang USB hoặc Drive.
  2. Ở máy mới: mở **📥 Thêm skill có sẵn (từ thư mục hoặc file .zip)** → **📁 Chọn thư mục…** → chọn thư mục skill. Bạn cũng có thể chọn thư mục chứa nhiều skill, hoặc dán đường dẫn file `.zip`.
  3. App báo **Tìm thấy: …** → bấm **📥 Thêm skill**. Nếu chỉ thêm một skill, dự án dùng luôn skill đó.
  4. Trùng tên thì app thêm bản mới có hậu tố `-2`. Muốn thay bản cũ thì tích **Ghi đè skill trùng tên**.

---

## Bước 4. Viết kịch bản (tab 1️⃣)

1. **Chủ đề, bài viết hoặc kịch bản có sẵn**: ghi nội dung video. Có skill thì có thể để trống: AI viết theo kiểu của video mẫu.
2. **Phong cách**: có skill thì để **📚 Theo tài liệu tham khảo / skill**. Không có thì chọn 🎲 ngẫu nhiên hoặc một kiểu cụ thể.
3. **Khung hình**: `9:16` cho TikTok/Shorts, `16:9` cho YouTube.
4. **Tổng thời lượng (giây)**, **Độ dài mỗi clip nhỏ (giây)**, **Độ dài mỗi shot (giây)**. Ví dụ 32 giây, clip 8 giây, shot 4 giây → 4 cảnh × 2 shot.
5. Để bật **🎬 Đạo diễn AI duyệt lại kịch bản**. Ở ô **Chuyển động hợp với model video**, để *🤖 Tự đoán*; nếu làm video bằng Colab hoặc card NVIDIA ở nhà thì chọn *🧩 Model mở trên GPU*. Đạo diễn sẽ giữ mỗi shot một cử động nhỏ để nhân vật không bị méo. Dùng CLI theo gói thì không tốn tiền.
6. Bấm **✍️ Viết kịch bản** (~1 phút, thêm ~1–3 phút nếu bật đạo diễn). Đọc ghi chú *Lần trước đạo diễn đã sửa…* để biết AI đã đổi gì.
7. Sửa trong bảng:
   - Mỗi cột **Shot** là một góc máy.
   - Bật **Cột nhân vật & 🔊 tiếng động của từng shot** để xem hoặc sửa ai có mặt trong shot, và tiếng nào phát ở giây nào (vd `snd03@1.5` là tiếng snd03 ở giây 1.5 của shot).
8. Bấm **💾 Lưu kịch bản**.

---

## Bước 5. Tạo ảnh và video (tab 2️⃣)

### 5.1 Chọn nguồn

- **Nguồn tạo video**: **Google Colab**, model `ltx-video-0.9.5-i2v` (T4) hoặc `wan2.2-ti2v-5b` (L4/G4/A100).
  - Hoặc **Google Flow qua gflow-cli**: model `omni-1.2-flash` (3–15 giây, nhận ảnh đầu + ảnh cuối tối đa 10 giây) hoặc `veo-lite` (4/6/8 giây).
- Tích **🖼️ Bắt đầu từ ảnh khung hình** để giữ nhân vật giống nhau giữa các cảnh.
- (Tuỳ chọn) **🎯 Ảnh đầu + ảnh cuối cho mỗi shot**: hành động đúng ý hơn. Cách này vẽ gấp đôi số ảnh. Trên Colab chỉ dùng được với `ltx-video-0.9.5-i2v` hoặc `wan2.1-flf2v-14b-720p`; Google Flow (gflow-cli) cũng nhận ảnh đầu + ảnh cuối.
- **Nguồn tạo ảnh**: **Antigravity CLI** (hoặc **Codex CLI** khi ở nhà).
- **Lấy nhân vật từ**: **📚 Ảnh nhân vật từ tài liệu**. Mỗi shot gửi kèm ảnh của đúng những nhân vật có trong shot đó.

### 5.2 Vẽ ảnh khung hình

1. Để bật **🔍 AI kiểm tra từng ảnh…**. Ô **Chấm bằng** chọn mô hình AI chấm điểm:
   - mặc định là mô hình ở bước 1;
   - ở nhà nên **vẽ bằng Antigravity, chấm bằng Codex** (hoặc ngược lại) để chấm khách quan hơn.
   
   Ảnh dưới 8/10 điểm được vẽ lại tự động, tối đa số lần ở ô **Vẽ tối đa**.
2. Bấm **🎨 Tạo ảnh khung hình (N ảnh)**. Mỗi ảnh mất khoảng 1–2 phút, cộng ~10 giây mỗi lần chấm.
3. Xem từng ảnh, cùng điểm và lỗi AI ghi dưới ảnh. Ảnh chưa ưng thì sửa prompt shot đó ở tab 1️⃣, hoặc bấm **🔁 Ảnh** ở cảnh đó.

### 5.3 Tạo video

1. Bấm **🎬 Tạo video (N cảnh)**. Colab miễn phí nên để **Số cảnh chạy song song** = 1.
2. Clip đầu tiên lâu hơn vì Colab phải nạp model. Các clip sau mất vài phút mỗi clip.
3. Clip nào chưa ưng thì bấm **🔁 Video** ở cảnh đó.
4. (Tuỳ chọn) Bật **🔍 AI kiểm tra từng clip**: AI xem 6 khung hình của clip, clip nào nhân vật bị méo, vỡ hay nhoè (dưới 7 điểm) thì app tự tạo lại, tối đa 2 lần. Cách này tốn thêm thời gian GPU, nên hợp với model mở.

> 💡 Nên tạo **hết ảnh trước rồi mới tạo video**: worker Colab chỉ phải đổi model một lần.
>
> 💡 Nếu tab 2️⃣ báo **prompt dài quá**, model mở sẽ bỏ phần cuối prompt (LTX đọc ~256 token, Wan 512). Rút gọn prompt shot đó.

---

## Bước 6. Lồng tiếng, nhạc nền và phụ đề (tab 3️⃣)

### Video này có

- **🎙️ Lồng tiếng**: bật nếu muốn giọng đọc lời thoại. Video kiểu TikTok mẫu thường chỉ có nhạc và tiếng động, khi đó tắt.
- **💬 Phụ đề**: bật hoặc tắt.

### 🎵 Nhạc nền & tiếng động

| Chọn | Kết quả |
|---|---|
| 🤖 **Tự động (theo skill)** | Nhạc nền là đoạn nhạc của skill (15%, tự nhỏ lại khi có lời đọc). Tiếng động và giọng nhân vật phát đúng giây ở cột 🔊. Giữ tiếng gốc của clip nếu có. Bên dưới có dòng tóm tắt và nút nghe thử nhạc. |
| 🔇 **Không có** | Không nhạc nền, không tiếng động thêm. |
| ⚙️ **Thiết đặt** | Tự chọn hoặc tải nhạc (mp3/wav…), chọn đoạn nhạc **🎵 Từ video mẫu**, chỉnh âm lượng nhạc, ducking, tiếng gốc của clip, bật/tắt và âm lượng tiếng động. |

Ở chế độ Tự động, nếu skill chưa có đoạn nhạc nào thì quay lại tab 1️⃣ bấm **🎧 Nghe & cắt tiếng**, hoặc chuyển sang ⚙️ Thiết đặt và tải nhạc lên.

### Giọng đọc (khi bật lồng tiếng)

1. Chọn **ngôn ngữ** muốn xuất. Mỗi ngôn ngữ ra một file video.
2. Mỗi ngôn ngữ: dịch vụ **Edge TTS**, chọn **👩 Nữ / 👨 Nam**, giọng, tốc độ → **▶️ Nghe thử**.
3. Có ngôn ngữ thứ hai trở đi thì bấm **🌐 Dịch sang N ngôn ngữ**, rồi sửa lời thoại trong bảng → **💾 Lưu**.

---

## Bước 7. Xuất video (tab 4️⃣)

1. Kiểm tra các dòng tóm tắt: có lồng tiếng/phụ đề không, và dòng **🎵 Âm thanh: …** (đổi ở tab 3️⃣).
2. **Kiểu phụ đề** (nếu bật): *Track phụ đề* (người xem tự bật/tắt) hoặc *In cứng vào hình* (cho TikTok).
3. **Độ phân giải xuất**: TikTok/Shorts dùng 1080p là đủ. **Cách tăng độ nét**:
   - ⚡ Nhanh, hoặc
   - 🧠 AI Real-ESRGAN cho hoạt hình (lâu hơn, nét hơn).
   - Giữ **🎞️ Làm mượt chuyển động** bật khi dùng clip Wan (16 khung/giây): chuyển động trơn, hết giật.
4. Bấm **🚀 Xuất video**.
5. Xem kết quả ở mục **📦 Kết quả**. Bấm **📂 Mở thư mục output** để lấy file `.mp4` và `.srt`.

---

## Bước 8. Đăng lên YouTube / TikTok (tab 5️⃣)

**Lần đầu (mỗi nền tảng một lần):** giữ cách **🌐 Trình duyệt** → bấm **🔑 Đăng nhập** → đăng nhập YouTube (hoặc TikTok) trong cửa sổ Edge vừa mở → **đóng cửa sổ Edge đó** → bấm **🔍 Kiểm tra**, thấy ✅ là xong.

**Mỗi video:**
1. Chọn file video đã xuất (mỗi ngôn ngữ giọng đọc là một file).
2. Bấm **✨ AI gợi ý theo kịch bản**, rồi sửa tiêu đề, mô tả, câu mở đầu TikTok, hashtag. Mở **👀 Xem trước** để xem đúng nội dung sẽ đăng.
3. Tick YouTube/TikTok, chọn chế độ xem. Video AI trông như thật thì tick ô khai báo nội dung AI.
4. Tick **Tôi đã xem lại video ở bước 4**, bấm **🚀 Đăng YouTube + TikTok**. Cửa sổ Edge tự làm hết; đừng đóng nó cho tới khi app báo ✅.

Cách **🔑 API chính thức** cần tự tạo ứng dụng ở Google Cloud / TikTok Developers (hướng dẫn trong mục **🔧 Cài đặt API chính thức**), và video bị khoá riêng tư cho tới khi ứng dụng qua duyệt.

---

## Làm Codex ở nhà: kiểm tra từng bước

Phần Codex chưa chạy thử được ở công ty vì mạng chặn. Ở nhà, kiểm tra theo thứ tự sau. Bước nào lỗi thì chụp lại dòng lỗi màu đỏ trong app.

1. Tab ⚙️ → ✍️ **ChatGPT (OpenAI)** → **💻 Codex CLI** → **🔌 Kết nối** → phải thấy 🟢.
2. Tab ⚙️ → 🖼️ **Codex CLI (ChatGPT Plus – GPT Image)** → **🔌 Kết nối**. App vẽ thử 1 quả táo; phải thấy 🟢 *Connect success (vẽ thử 1 ảnh mất … giây)*.
3. Tab 1️⃣ → **🎭 Sửa nhân vật** → **Vẽ bằng: Codex CLI** → **✨ Vẽ lại {tên}**. Ảnh mới phải đúng nhân vật, nền trơn.
4. Tab 2️⃣ → **Nguồn tạo ảnh: Codex CLI**, **Chấm bằng: Antigravity** (hoặc ngược lại: vẽ Antigravity, chấm Codex) → vẽ 1–2 ảnh khung hình. Dưới mỗi ảnh phải có điểm chấm.

Ghi chú:

- Codex lưu ảnh vào `%USERPROFILE%\.codex\generated_images\`. App dặn Codex chép ảnh về. Nếu Codex không chép được, app tự lấy ảnh mới nhất trong thư mục đó.
- Codex **không xem và nghe được video**. Khi phân tích video mẫu, Codex chỉ xem ảnh ghép các khung hình và không cắt được thư viện âm thanh. Phần phân tích nên làm bằng Antigravity, lưu thành skill, rồi mang skill về nhà (Bước 3, Cách B).

---

## Sự cố thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Codex báo `all_accounts_blocked` | Mạng công ty chặn. Dùng ở mạng nhà |
| Antigravity vẽ chậm hoặc báo hết hạn mức | Mỗi ảnh ~1–2 phút và tính vào hạn mức của tài khoản. Gặp lỗi hết hạn mức / hết credit, app dừng các ảnh (clip) chưa chạy thay vì thử từng cái. Giảm **Vẽ tối đa**, giảm số ảnh song song, hoặc đợi hạn mức hồi lại / đổi nguồn rồi bấm tạo lại: app chỉ làm phần còn thiếu |
| Ảnh có dấu ✦ nhỏ ở góc dưới phải | Dấu của Nano Banana (Antigravity). Có thể cắt bớt khi xuất, hoặc vẽ bằng Codex |
| Nhân vật vẽ ra không giống | Dùng **✨ Vẽ lại ảnh sạch, nền trơn** cho nhân vật. Kiểm tra cột nhân vật của shot. Bật **🔍 AI kiểm tra** |
| Colab không kết nối được | Ô cuối notebook còn chạy không? URL/TOKEN đã dán bản mới nhất chưa? |
| Colab báo thiếu bộ nhớ | Để 1 cảnh chạy song song. Dùng LTX trên T4; Wan cần L4/G4/A100 |
| Video không có nhạc dù chọn Tự động | Skill chưa có đoạn nhạc: bấm **🎧 Nghe & cắt tiếng** ở tab 1️⃣, hoặc dùng ⚙️ Thiết đặt |
| Edge TTS lỗi | App tự thử lại 6 lần. Đợi một lúc rồi xuất lại; các câu đã đọc được giữ trong cache |
| gflow báo *Chưa đăng nhập Google* | Bấm **🔑 Mở cửa sổ đăng nhập** ở thẻ Google Flow, đăng nhập lại rồi **🔌 Kết nối** |
| gflow từ chối vì vượt giới hạn credit | Flow báo giá cao hơn ô **Giới hạn credit mỗi clip**: tăng giới hạn, chọn `veo-lite`, hoặc giảm độ dài shot. Không tốn credit |
| gflow báo lỗi sau khi Google đổi Flow | Cập nhật: `uv tool upgrade gflow-cli`. Vẫn lỗi thì dùng Colab |
| Đăng video báo cửa sổ Edge đăng nhập vẫn đang mở | Đóng cửa sổ Edge mở bằng **🔑 Đăng nhập** rồi bấm đăng lại |
| Đăng video lỗi "không thấy ô …" | YouTube/TikTok đổi giao diện. Xem ảnh `loi_dang_*.png` trong thư mục output; tạm đăng tay |
| **📁 Chọn thư mục…** không hiện hộp thoại | Hộp thoại có thể nằm sau cửa sổ trình duyệt. Hoặc dán thẳng đường dẫn vào ô bên cạnh |

---

## ⚠️ Lưu ý bản quyền

Nhân vật, nhạc và tiếng động lấy từ video TikTok/YouTube của người khác **thuộc quyền của họ**. Chỉ đăng video dùng những thứ đó khi bạn có quyền: video của chính bạn, nhạc miễn phí bản quyền, hoặc đã được cho phép. Khi không chắc, hãy dùng ⚙️ Thiết đặt với nhạc trong thư mục `music/` mà bạn có quyền dùng.
