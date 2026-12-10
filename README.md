# 🎬 Video Auto Studio

Từ một chủ đề, app viết kịch bản bằng AI, tạo video cho từng cảnh theo phong cách ngẫu nhiên (người que, 2D hoặc 3D), lồng tiếng và phụ đề nhiều ngôn ngữ, rồi ghép thành MP4. Mỗi ngôn ngữ ra một file video và một file phụ đề riêng.

## Chạy app

Bấm đúp **`VideoAuto.vbs`**. App chạy ngầm, không hiện cửa sổ đen, và trình duyệt tự mở http://localhost:8501 khi app sẵn sàng (khoảng 5–10 giây).
- App đang chạy rồi thì file này chỉ mở lại trình duyệt, không chạy thêm bản thứ hai.
- Muốn tắt app: bấm **⏻ Tắt app → Tắt ngay** ở thanh bên trái.
- Muốn có biểu tượng ngoài màn hình: chuột phải `VideoAuto.vbs` → *Send to* → *Desktop (create shortcut)*.

Vẫn dùng được **`run.bat`** khi cần xem lỗi: cách này hiện cửa sổ đen, đóng cửa sổ là tắt app.
Lần chạy đầu tiên (chưa có thư mục `.venv`), cả hai cách đều mở cửa sổ đen để tạo môi trường Python và cài thư viện.

## Các bước

| Tab | Việc cần làm |
|---|---|
| ⚙️ **Kết nối** | Nhập API key và bấm **Kết nối**. Kết nối được thì hiện 🟢 *Connect success*, không được thì hiện 🔴 *Not connected* kèm lý do. |
| 1️⃣ **Kịch bản** | Nhập chủ đề (hoặc chỉ đưa tài liệu tham khảo), chọn phong cách (🎲 ngẫu nhiên, hoặc chọn một kiểu cụ thể), khung hình, độ dài và mô hình AI, rồi bấm **Viết kịch bản**. Sửa kịch bản trong bảng rồi bấm **Lưu**. |
| 2️⃣ **Tạo video** | Chọn nguồn tạo video. Nếu dùng ảnh: tạo **ảnh nhân vật**, rồi **ảnh khung hình** cho từng cảnh. Bấm **Tạo video**. Cảnh nào chưa ưng thì bấm **🔁 Ảnh** hoặc **🔁 Video** ở cảnh đó. |
| 3️⃣ **Giọng đọc & ngôn ngữ** | Chọn các ngôn ngữ cần xuất (Việt, Anh, Trung, Nhật, Hàn… 16 thứ tiếng), chọn **👩 Nữ / 👨 Nam** và giọng cho từng ngôn ngữ, bấm **Nghe thử**. Bấm **Dịch** để AI dịch lời thoại, sửa lại nếu cần. |
| 4️⃣ **Xuất video** | Bật hoặc tắt **lồng tiếng**, chọn kiểu **phụ đề** và **ngôn ngữ phụ đề**, chọn **độ phân giải** (720p → 4K) và cách **tăng độ nét**, chọn **nhạc nền**, rồi bấm **Xuất video**. |

Muốn thử hết quy trình mà không tốn tiền: nguồn video **Ảnh tĩnh + zoom/lia máy**, nguồn ảnh **Demo**, giọng **Edge TTS** hoặc **Piper**. Ảnh demo chỉ là người que kèm chữ mô tả, nên video chưa đẹp, nhưng mọi bước đều chạy thật.

## Phong cách: ngẫu nhiên, 2D và 3D

Ô **Phong cách** ở tab 1️⃣ có 4 nhóm:

| Nhóm | Các kiểu |
|---|---|
| 🎲 **Ngẫu nhiên** | *mọi kiểu* (chia đều người que / 2D / 3D), *chỉ 2D*, *chỉ 3D* |
| 🖊️ **Người que** | A1–A8 (2D), A9 Voxel (3D) |
| 🎨 **2D** | B1 Flat Vector, B2 Anime, B3 Watercolor, B4 Comic, B5 Paper Cutout, B6 Pixel Art |
| 🧊 **3D** | C1 3D Animated Feature, C2 Claymation, C3 Low-poly, C4 Cinematic CGI, C5 Isometric Miniature, C6 Vinyl Toy |

- Dự án mới mặc định là **🎲 Ngẫu nhiên · mọi kiểu** và tự bốc một phong cách. Bấm **🎲 Bốc phong cách khác** để đổi; lần bốc mới luôn khác nhóm với lần trước.
- Với kiểu 2D/3D không phải người que, AI tự viết mô tả nhân vật chính hợp với chủ đề khi viết kịch bản. Kiểu người que giữ nguyên nhân vật mẫu.
- Muốn tự viết mô tả phong cách và nhân vật thì bật **✏️ Sửa tay mô tả phong cách & nhân vật**.

## Tài liệu tham khảo & skill (tab 1️⃣)

Thay vì tự mô tả phong cách, bạn đưa mẫu cho AI xem:

1. Mở **➕ Thêm tài liệu tham khảo mới**. Dán link TikTok / YouTube (mỗi dòng một link), hoặc dán thẳng đường dẫn file/thư mục trên máy (vd `C:\...\video_mau`: app lấy mọi video, ảnh, tài liệu trong thư mục), và/hoặc chọn file: video, ghi âm, ảnh, PDF, Word, văn bản. AI ghi lại cả nhân vật chính lẫn các nhân vật phụ hay xuất hiện (vd sếp ngựa) để kịch bản mô tả họ giống video mẫu.
2. Ghi thêm điều bạn muốn học theo nếu cần, ví dụ *cách mở đầu, nét vẽ như video thứ 2*.
3. Bấm **🔍 Cho AI xem & phân tích**. App tải video, lấy 6 khung hình mỗi video, lấy phụ đề hoặc nghe lời nói (chạy trên máy, lần đầu tải model ~480 MB vào `models/whisper/`), đọc tài liệu. Mô hình AI đã chọn xem ảnh và chữ, rồi viết ra:
   - cách viết kịch bản (mở đầu, nhịp, giọng kể…) và nội dung đáng dùng;
   - mô tả phong cách hình ảnh và nhân vật, cùng tối đa 3 ảnh mẫu phong cách.
4. Phong cách tự chuyển sang **📚 Theo tài liệu tham khảo / skill**. Bấm **✍️ Viết kịch bản**; ô chủ đề có thể để trống.
5. Ở tab 2️⃣, ảnh mẫu phong cách được gửi kèm khi vẽ ảnh nhân vật và ảnh khung hình (ô **Gửi kèm ảnh mẫu phong cách**).

**Lưu thành skill:** đặt tên rồi bấm **🧠 Tạo skill**. Skill lưu trong `skills/<tên>/` gồm chữ đã trích, khung hình và kết quả phân tích, không lưu video gốc. Lần sau, ở dự án bất kỳ, chỉ cần chọn skill trong ô **Đang dùng**, không phải dán lại link hay chọn lại file. Sửa kết quả phân tích trong **🔎 Xem & sửa kết quả AI phân tích**.

Ghi chú:
- Link YouTube cần Node.js hoặc Deno trên máy (app tự tìm).
- AI xem được ảnh khi dùng Claude Code CLI, Codex CLI, Gemini CLI, Antigravity CLI, hoặc API key Claude / OpenAI / Gemini. CLI tuỳ chỉnh chỉ nhận chữ.
- Video riêng tư hoặc cần đăng nhập không tải được. Khi đó app chỉ lấy được tiêu đề và mô tả, nếu có.

## Video AI chuyển động thật: clip nhỏ 2–10 giây rồi ghép lại

App làm video giống cách làm trên Gemini: mỗi cảnh là **1 clip AI ngắn** (nhân vật cử động, có thể có tiếng), sau đó ghép tất cả thành 1 video lớn. Ví dụ: 3 clip × 10 giây = video 30 giây.

- **Độ dài mỗi clip nhỏ** (tab 1️⃣): chọn 2, 3, 4, 5, 6, 7, 8, 9 hoặc 10 giây. Số cảnh = tổng thời lượng ÷ độ dài clip.
- **Model không tạo đủ dài trong 1 lần**: app tạo đoạn đầu, lấy **khung hình cuối** làm ảnh bắt đầu cho đoạn tiếp theo, rồi nối lại và cắt đúng độ dài. Ví dụ clip 10 giây: Colab tạo 6s + 4s, Veo tạo 8s + 4s. Tab 2️⃣ hiện rõ mỗi cảnh sẽ được tạo thành mấy đoạn.
- **Model dài hơn mức cần**: app cắt còn đúng độ dài đã chọn (ví dụ Veo chỉ có 4/6/8s, chọn 5s thì tạo 6s rồi cắt còn 5s).
- **Tiếng trong clip**: với model tự tạo tiếng (Veo 3, Sora 2, các model fal.ai có `generate_audio`), app gửi kèm cột **Âm thanh (EN)** của kịch bản (tiếng động, không khí) và tự bật **🔈 Giữ âm thanh gốc của clip** ở bước xuất.
- Nguồn **Ảnh tĩnh + zoom/lia máy** *không phải* video AI: ảnh đứng yên, chỉ zoom/lia. Chỉ dùng khi muốn rẻ nhất.

| Nguồn | Chuyển động | Tiếng | Chi phí |
|---|---|---|---|
| Google Veo (Gemini API) | Đẹp nhất, giống video Gemini | Có (Veo 3) | Trả phí theo giây |
| fal.ai (Kling, Seedance, Hailuo, Veo…) | Đẹp | Tuỳ model | Trả phí theo giây |
| Google Colab (LTX image-to-video) | Có, chất lượng thấp hơn (768×448) | Không | Miễn phí, chậm |
| Ảnh tĩnh + zoom/lia máy | Không | Không | Miễn phí |

## Giữ nhân vật giống nhau giữa các cảnh

Ở tab 2️⃣, khi nguồn video là **Ảnh tĩnh + zoom/lia máy**, hoặc khi bạn tích **🖼️ Bắt đầu từ ảnh khung hình** với nguồn hỗ trợ image-to-video:

1. **Ảnh nhân vật**: bấm **✨ Tạo ảnh nhân vật** (AI vẽ nhân vật ở 3 góc), hoặc tải ảnh của bạn lên.
2. **Ảnh khung hình**: bấm **🎨 Tạo ảnh khung hình**. Mỗi cảnh được vẽ một ảnh, có gửi kèm ảnh nhân vật để AI vẽ cùng một nhân vật.
3. **Tạo video**: mỗi clip bắt đầu từ ảnh khung hình của cảnh đó.
   - **Ảnh tĩnh + zoom/lia máy**: app chỉ zoom và lia máy, luân phiên 5 kiểu. Nhân vật không cử động.
   - **fal.ai / Veo / Sora / Replicate / worker**: model image-to-video làm cho ảnh chuyển động thật. Khi tích ô này, danh sách model chỉ hiện model image-to-video.

Sửa prompt hoặc đổi ảnh nhân vật thì cảnh đó tự được đánh dấu **⚠️ cần tạo lại**. Ảnh và clip cũ vẫn được giữ cho tới khi tạo xong cái mới.

**Cách miễn phí để có hình thật:** vẽ ảnh trên Google Colab (xem phần *Chạy model mở miễn phí* bên dưới).

**Cách trả phí rẻ:** dùng key Gemini cho nguồn ảnh **Gemini (Nano Banana)** và nguồn video **Ảnh tĩnh + zoom/lia máy** (không phải video AI). Chi phí là khoảng giá 1 ảnh × số cảnh; xem giá ở trang Gemini API. Key Gemini **phải bật thanh toán**: ở gói miễn phí mọi model tạo ảnh đều có hạn mức 0 và báo lỗi `HTTP 429 ... limit: 0`. Nên chọn model *flash-image*, vì model *pro-image* đắt hơn nhiều.

## Phụ đề nhiều ngôn ngữ (tab 4️⃣)

- **Ngôn ngữ giọng đọc**: mỗi ngôn ngữ ra một file video riêng.
- **Ngôn ngữ phụ đề**: chọn một hoặc nhiều, ví dụ giọng tiếng Việt kèm phụ đề tiếng Anh và tiếng Trung. Ngôn ngữ phụ đề phải có lời thoại (bấm **Dịch** ở tab 3️⃣).
  - *Track phụ đề*: mọi ngôn ngữ nằm trong cùng file MP4, người xem tự đổi trong trình phát.
  - *In cứng vào hình*: tối đa 2 ngôn ngữ. Ngôn ngữ đầu ở dưới (chữ trắng), ngôn ngữ thứ hai ở trên đầu khung hình (chữ vàng).
- Mỗi ngôn ngữ phụ đề luôn có thêm một file `.srt` riêng cạnh file video, để tải lên YouTube/TikTok.

## Độ phân giải & tăng độ nét (tab 4️⃣)

Chọn **720p, 1080p, 2K hoặc 4K** và một trong ba cách:

| Cách | Hợp với | Tốc độ |
|---|---|---|
| ⚡ **Nhanh** (Lanczos + làm nét) | mọi thứ | vài giây mỗi cảnh |
| 🧠 **AI Real-ESRGAN, nhanh** | hoạt hình, 2D, 3D | ~1–3 giây mỗi ảnh; ~1 giây mỗi khung hình video 720p |
| 🧠 **AI Real-ESRGAN, nét nhất** | ảnh thật, CGI | ~30 giây mỗi ảnh |

- Cảnh làm từ **ảnh tĩnh** (nguồn *Ảnh tĩnh + zoom/lia máy*): app phóng to ảnh gốc rồi dựng lại chuyển động ở độ phân giải đích, nên nét thật sự chứ không chỉ phóng to video 720p.
- Cảnh là **video thật** (Colab, fal.ai…): cách AI phóng to từng khung hình gấp 2 trên card đồ hoạ, rồi phóng tiếp bằng Lanczos. Video nguồn thấp (Colab 768×448) lên 4K sẽ mượt và đỡ nhoè hơn, nhưng không thể có chi tiết như quay 4K thật.
- AI chạy trên card đồ hoạ qua Vulkan (Intel Arc, AMD, NVIDIA), không cần mạng. Kết quả lưu trong thư mục `hd/` của dự án và dùng lại cho mọi ngôn ngữ và lần xuất sau.
- **Làm nét thêm** 30–50% là vừa; cao quá sẽ thấy viền gắt.
- 2K/4K cho file lớn hơn nhiều và ghép lâu hơn (3 cảnh 4K lần đầu khoảng 3 phút trên Intel Core Ultra 7).

## Âm thanh (tab 4️⃣)

- **Nhạc nền**: tải file mp3/wav/m4a lên. File được lưu vào thư mục `music/` và dùng lại được cho mọi dự án.
- **Tự giảm nhạc khi có lời đọc** (ducking): nhạc nhỏ xuống khi có giọng đọc, rồi to lên lại khi giọng dừng.
- **🔈 Giữ âm thanh gốc của clip**: dùng với model có tạo tiếng (Veo 3, Sora 2, Seedance, Kling…). App bật `generate_audio` sẵn trong tham số model, và tự bật ô này (âm lượng 100%) khi clip có tiếng.

## Dịch vụ hỗ trợ

**Viết kịch bản (LLM)**
- Dùng gói đăng ký, không cần API key: Claude Code CLI, Codex CLI (ChatGPT Plus), Antigravity CLI (`agy`, có cả Gemini, Claude và GPT), Gemini CLI, hoặc một CLI tuỳ chỉnh (Ollama…).
- Ở tab Kết nối: chọn **nhà cung cấp** → chọn **cách đăng nhập** (💻 CLI hoặc 🔑 API key) → bấm **Kết nối**. CLI chưa đăng nhập thì bấm **🔑 Mở cửa sổ đăng nhập**.
- Dùng API key: Claude, OpenAI, Gemini, hoặc API tương thích OpenAI (OpenRouter, Ollama…).

**Tạo ảnh**
- Demo (miễn phí), **Google Colab / card NVIDIA (FLUX.1-schnell hoặc SDXL, miễn phí)**, Gemini (Nano Banana, cần bật thanh toán), fal.ai (Flux, Nano Banana, Seedream, Qwen…), OpenAI (GPT Image).
- **🔍 AI kiểm tra ảnh** (bật sẵn, dùng cho mọi nguồn ảnh): mô hình AI ở bước 1 (Claude/Codex/Gemini CLI hoặc API, phải xem được ảnh) chấm từng ảnh 0–10 so với mô tả cảnh: đủ nhân vật, đúng dáng (béo/gầy), màu, trang phục, hành động, bối cảnh. Dưới 8 điểm thì vẽ lại với câu sửa lỗi đặt đầu prompt (tối đa 3 lần, chỉnh được), giữ ảnh điểm cao nhất. Điểm và lỗi hiện dưới từng ảnh. Mỗi lần chấm khoảng 10 giây.

**Tạo video**
- Ảnh tĩnh + zoom/lia máy (không phải video AI; phần video miễn phí, chỉ tốn tiền ảnh).
- fal.ai: một key dùng được nhiều model như Kling, Veo 3.1, Seedance, Hailuo, Wan, LTX…; danh sách model lấy trực tiếp từ fal.ai.
- Google Veo (Gemini API, cần bật thanh toán và có quyền dùng Veo), OpenAI Sora, Replicate.
- Google Colab hoặc máy có card NVIDIA, chạy model mở LTX-Video và Wan 2.1 (xem phần bên dưới).
- Demo: chỉ là ảnh giữ chỗ, không phải video AI.

**Giọng đọc**
- Edge TTS: miễn phí, hơn 300 giọng, có tiếng Việt. Cần mạng.
- **Piper (offline)**: miễn phí, chạy bằng CPU. Mỗi giọng (~60 MB) được tải một lần vào `models/piper/`, sau đó đọc được không cần mạng. Có 3 giọng tiếng Việt, giọng nghe máy hơn Edge.
- OpenAI TTS, ElevenLabs, Gemini TTS.

Tham số gửi cho model video được điền tự động theo schema của model (thời lượng, khung hình, độ phân giải…). Bạn sửa được trong mục "⚙️ Tham số gửi cho model video". Đổi khung hình hoặc độ dài cảnh ở tab 1 thì tham số tự được dựng lại.

## Chạy model mở miễn phí: Google Colab hoặc card NVIDIA

Thư mục `worker/` chứa một chương trình nhỏ (*worker*). Nó chạy model mở trên GPU và nhận việc từ app qua mạng.
Cùng một worker vẽ được cả **ảnh** lẫn **video**.

| Model | Loại | Ghi chú |
|---|---|---|
| `flux-schnell` | chữ → ảnh | **Nên dùng.** FLUX.1-schnell 4-bit (Apache-2.0, không cần tài khoản HF). Đọc prompt dài (~256 token) nên vẽ đúng dáng nhân vật, nhiều nhân vật khác nhau, hành động, bối cảnh. Không nhận ảnh tham chiếu: app đưa mô tả nhân vật đầy đủ vào mọi cảnh. ~1 phút/ảnh trên T4 |
| `sdxl` | chữ → ảnh | SDXL + IP-Adapter: lấy màu lông, chất liệu, nét vẽ từ ảnh nhân vật nhưng không chép bố cục. Chỉ đọc ~75 token đầu prompt, hay trộn 2 nhân vật thành một. Dùng khi cần bám ảnh tham chiếu |
| `ltx-video-i2v` | ảnh → video | LTX-Video 0.9.1, 768×448 (dọc 448×768), không có tiếng. Model ~25 GB, notebook tải trước trong nền |

Text encoder T5-XXL được nạp **một lần**, dạng 4-bit tính bằng fp32 (~3 GB, không tràn số trên T4), dùng chung cho FLUX và LTX. Nếu ảnh/video ra toàn màu đen (fp16 tràn số), worker tự nạp lại model ở bf16 và tạo lại.
| `ltx-video` | chữ → video | thử nghiệm, 768×448 |
| `wan2.1-t2v-1.3b` | chữ → video | thử nghiệm, 832×480, chậm hơn |

### Google Colab (miễn phí, không cần card): cách được khuyên dùng

**Ảnh vẽ trên Colab + chuyển động do app làm** là cách miễn phí mà có hình thật:

1. Mở https://colab.research.google.com → **File → Upload notebook** → chọn `worker/stickman_colab.ipynb`.
2. **Runtime → Change runtime type → T4 GPU → Save**, rồi **Runtime → Run all**. Nếu Colab cảnh báo notebook không phải của Google, bấm **Run anyway**.
3. Đợi ô **③** in ra **URL** (`https://….trycloudflare.com`) và **TOKEN**, khoảng 1–3 phút.
4. Trong app: tab ⚙️ Kết nối → 🖼️ Tạo ảnh → **Google Colab** → dán URL và TOKEN → **🔌 Kết nối**. Worker bản mới có `flux-schnell` thì app tự chuyển sang model này.
   Mục 🎬 Tạo video → Google Colab tự kết nối theo.
5. Tab 2️⃣: nguồn video **Google Colab** (model `ltx-video-i2v`, chuyển động thật) hoặc **Ảnh tĩnh + zoom/lia máy** (nhanh hơn), nguồn ảnh **Google Colab** (model `flux-schnell`) → **🎨 Tạo ảnh khung hình** → **🎬 Tạo video**. Nên tạo hết ảnh trước rồi mới tạo video: worker chỉ phải đổi model một lần.

Lưu ý:
- **Giữ tab Colab mở** trong lúc tạo. Ô ④ cuối notebook hiển thị tiến độ, cứ để nó chạy.
- Ảnh đầu tiên lâu hơn vì phải nạp model (notebook đã tải trước trong nền: FLUX + T5 trước, rồi LTX, cuối cùng SDXL). Sau đó mỗi ảnh FLUX khoảng 1 phút trên T4. Worker vẽ lần lượt từng ảnh; để nhiều ảnh song song thì AI chấm ảnh này trong lúc worker vẽ ảnh khác.
- **Video trên Colab miễn phí là thử nghiệm.** Clip đầu tiên phải tải ~27 GB, mỗi clip vài phút, và có thể báo thiếu bộ nhớ. Nếu dùng, chỉ để **1 cảnh chạy song song**.
- Colab miễn phí giới hạn số giờ GPU mỗi ngày và có thể ngắt kết nối. Mỗi lần chạy lại, **URL và TOKEN đều đổi**, nên phải dán lại vào app.

### Máy có card NVIDIA (nên có ≥ 16 GB VRAM)

```powershell
cd worker
pip install -U torch --index-url https://download.pytorch.org/whl/cu124
pip install -U diffusers transformers accelerate bitsandbytes sentencepiece ftfy imageio imageio-ffmpeg pillow
python stickman_worker.py --port 8000 --token <mật-khẩu-tự-đặt>
```

Trong app: tab ⚙️ Kết nối → **Máy có card NVIDIA** → URL `http://localhost:8000` và token vừa đặt → **Kết nối**.
Card nhỏ hơn 16 GB thì thêm `--offload sequential` (chậm hơn). Card từ 24 GB trở lên thì thêm `--offload none` (nhanh hơn).

Muốn thử kết nối mà không cần GPU: `python stickman_worker.py --dry-run`. Worker trả về clip giả.

## File và thư mục

```
gen_video/
├─ run.bat              ← bấm để chạy
├─ app.py               ← giao diện
├─ studio/              ← code xử lý (LLM, ảnh, video, TTS, ghép)
├─ worker/              ← worker GPU (Colab notebook + script cho máy NVIDIA)
├─ music/               ← thư viện nhạc nền
├─ models/piper/        ← giọng Piper đã tải
├─ .env                 ← API key (tự tạo khi bấm Kết nối, KHÔNG chia sẻ file này)
└─ projects/<dự án>/
   ├─ project.json      ← kịch bản, cài đặt
   ├─ character.png     ← ảnh nhân vật tham chiếu
   ├─ frames/           ← ảnh khung hình từng cảnh
   ├─ clips/            ← clip từng cảnh
   ├─ audio/            ← giọng đọc (có cache, không đọc lại câu đã đọc)
   └─ output/           ← video_<ngôn ngữ>.mp4 + .srt
```

## Xử lý sự cố

- **Mạng công ty:** app tự dùng kho chứng chỉ của Windows (thư viện `truststore`), nên vẫn chạy được sau proxy kiểm tra HTTPS.
- **Codex báo `all_accounts_blocked`:** mạng công ty chỉ cho phép tài khoản ChatGPT thuộc workspace được duyệt. Dùng tài khoản công ty, mạng khác, hoặc OpenAI API key.
- **Veo báo không có quyền:** key Gemini của bạn chưa được dùng Veo (cần bật thanh toán). Dùng Veo qua fal.ai, hoặc dùng Colab (miễn phí).
- **Antigravity CLI:** cài bằng PowerShell `irm https://antigravity.google/cli/install.ps1 | iex`.
- **Claude, Codex hoặc Gemini CLI báo "không tìm thấy lệnh":** cài bằng `npm install -g @anthropic-ai/claude-code`, `npm install -g @openai/codex` hoặc `npm install -g @google/gemini-cli`, rồi chạy lệnh đó một lần trong terminal để đăng nhập.
- **Edge TTS thỉnh thoảng lỗi:** app tự thử lại 6 lần. Nếu vẫn lỗi, đợi một lúc rồi xuất lại; các câu đã đọc được giữ trong cache.
- **Piper đọc sai vài từ tiếng Việt:** đây là giới hạn của giọng offline. Đổi sang giọng `vi_VN-vais1000-medium`, hoặc dùng Edge TTS.
- **Worker Colab không kết nối được:** kiểm tra ô cuối của notebook còn chạy không, và URL/TOKEN đã dán đúng bản mới nhất chưa.
- **ffmpeg:** dùng bản đi kèm thư viện `imageio-ffmpeg`, không cần cài thêm.
