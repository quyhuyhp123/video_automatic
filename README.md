# 🎬 Video Auto Studio

Từ một chủ đề, app viết kịch bản bằng AI, tạo video cho từng cảnh theo phong cách ngẫu nhiên (người que, 2D hoặc 3D), lồng tiếng và phụ đề nhiều ngôn ngữ, rồi ghép thành MP4. Mỗi ngôn ngữ ra một file video và một file phụ đề riêng.

📖 **Làm video lần đầu?** Đọc [HUONG_DAN_LAM_VIDEO.md](HUONG_DAN_LAM_VIDEO.md): hướng dẫn từng bước từ lúc mở app tới lúc có file MP4.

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
| 1️⃣ **Kịch bản** | Nhập chủ đề (hoặc chỉ đưa tài liệu tham khảo), chọn phong cách (🎲 ngẫu nhiên, hoặc chọn một kiểu cụ thể), khung hình, độ dài cảnh, **độ dài mỗi shot** và mô hình AI, rồi bấm **Viết kịch bản**. Sửa kịch bản trong bảng (mỗi cột *Shot* là một góc máy) rồi bấm **Lưu**. |
| 2️⃣ **Tạo video** | Chọn nguồn tạo video. Nếu dùng ảnh: chọn nhân vật (**📚 ảnh nhân vật từ tài liệu** hoặc ảnh riêng của dự án), rồi tạo **ảnh khung hình** cho từng shot (và ảnh cuối nếu bật **🎯 Ảnh đầu + ảnh cuối**). Bấm **Tạo video**. Cảnh nào chưa ưng thì bấm **🔁 Ảnh** hoặc **🔁 Video** ở cảnh đó. |
| 3️⃣ **Lồng tiếng, nhạc & phụ đề** | Bật/tắt **🎙️ Lồng tiếng** và **💬 Phụ đề**; chọn **🎵 Nhạc nền & tiếng động**: 🤖 Tự động (theo skill) / 🔇 Không có / ⚙️ Thiết đặt. Bật lồng tiếng hoặc phụ đề thì mới hiện các mục: chọn ngôn ngữ (16 thứ tiếng), **👩 Nữ / 👨 Nam** và giọng (chỉ khi lồng tiếng), bấm **Dịch** để AI dịch lời thoại. |
| 4️⃣ **Xuất video** | Chọn kiểu **phụ đề** (nếu bật), **độ phân giải** (720p → 4K) và cách **tăng độ nét**, rồi bấm **Xuất video**. Âm thanh dùng đúng lựa chọn ở tab 3️⃣ (có một dòng tóm tắt). |
| 5️⃣ **Đăng video** | Chọn file đã xuất, bấm **✨ AI gợi ý** (tiêu đề, mô tả, câu mở đầu TikTok, hashtag) rồi sửa lại. Chọn YouTube và/hoặc TikTok, tick **đã xem lại video**, bấm **🚀 Đăng**: một lần bấm đăng lên cả hai. |

Muốn thử hết quy trình mà không tốn tiền: nguồn video **Ảnh tĩnh + zoom/lia máy**, nguồn ảnh **Demo**, giọng **Edge TTS** hoặc **Piper**. Ảnh demo chỉ là người que kèm chữ mô tả, nên video chưa đẹp, nhưng mọi bước đều chạy thật.

## 🎬 Đạo diễn AI (tab 1️⃣)
Bật sẵn ô **🎬 Đạo diễn AI duyệt lại kịch bản**. Sau bản nháp, **cùng mô hình AI đã chọn ở bước 1** đóng vai đạo diễn và viết lại kịch bản:
- mở bài cuốn hơn, cảnh nào cũng đẩy câu chuyện đi tiếp;
- prompt từng shot chi tiết hơn: ngoại hình, màu áo, đạo cụ, nơi chốn, hướng sáng;
- giữ liền mạch giữa các shot;
- chọn cỡ cảnh và góc máy có chủ đích.

Dưới nút viết kịch bản có ghi chú ngắn về những gì đạo diễn đã sửa.

- **Chi phí:** dùng CLI theo gói (Antigravity, Codex, Claude Code) thì không tốn tiền theo lượt, chỉ tính vào hạn mức. Dùng API key thì tốn thêm 1 lượt gọi. Mỗi lần duyệt mất khoảng 1–3 phút; nên chọn mức **High**.
- **Chuyển động hợp với model video:** chọn *🤖 Tự đoán* (theo nguồn video ở bước 2), *💪 Model mạnh* (Google Flow, Omni, Veo, Kling…) hoặc *🧩 Model mở trên GPU* (Wan, LTX, Hunyuan). Với model mở, đạo diễn chỉ cho mỗi shot một cử động nhỏ, máy quay đứng yên hoặc đẩy chậm, ưu tiên cận và trung cảnh. Nó tránh đi lại, quay người hay chạm nhau, vì đó là lúc model nhỏ làm méo mặt và vỡ dáng nhân vật.
- **🔍 AI kiểm tra từng clip** (tab 2️⃣, tắt sẵn): AI xem 6 khung hình rải đều của clip và chấm 0–10: nhân vật có giữ nguyên không, có méo, vỡ hay nhoè không. Dưới 7 điểm thì app tạo lại clip với câu sửa lỗi (vd *Static camera, slow motion*) và giữ clip điểm cao nhất. Mặc định làm tối đa 2 lần, mỗi lần tạo lại tốn thêm thời gian GPU hoặc credit.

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

1. Mở **➕ Thêm tài liệu tham khảo mới**. Dán link TikTok / YouTube (mỗi dòng một link), hoặc dán thẳng đường dẫn file/thư mục trên máy (vd `C:\...\video_mau`: app lấy mọi video, ảnh, tài liệu trong thư mục), và/hoặc chọn file: video, ghi âm, ảnh, PDF, Word, văn bản.
2. Ghi thêm điều bạn muốn học theo nếu cần, ví dụ *giữ đúng mèo béo và sếp ngựa, nét vẽ như video thứ 2*.
3. Bấm **🔍 Cho AI xem & phân tích**. App tải video, lấy **12 khung hình mỗi video ở giữa từng cảnh quay** (dò điểm chuyển cảnh), giữ một **bản sao gọn** của video (≤ 960px, ≤ 5 phút), lấy phụ đề hoặc nghe lời nói (chạy trên máy, lần đầu tải model ~480 MB vào `models/whisper/`), đọc tài liệu. Rồi AI viết ra:
   - cách viết kịch bản (mở đầu, nhịp, giọng kể…) và nội dung đáng dùng;
   - mô tả phong cách hình ảnh, tối đa 3 ảnh mẫu phong cách;
   - **🎭 dàn nhân vật**: tên, ngoại hình, giọng, và **ảnh thật của từng nhân vật** cắt từ khung hình gốc (AI khoanh vùng nhân vật trên khung hình rõ nhất);
   - **🔊 thư viện âm thanh** (chỉ khi mô hình nghe được video, xem bảng dưới): tiếng động (nổ, tiền rơi, va đập…), giọng nhân vật lúc giận / khóc / cười…, đoạn nhạc nền, mỗi tiếng cắt đúng đoạn trong video gốc; kèm mô tả nhạc nền và cách video mẫu dùng âm thanh.
4. Phong cách tự chuyển sang **📚 Theo tài liệu tham khảo / skill**. Bấm **✍️ Viết kịch bản**; ô chủ đề có thể để trống. AI dùng đúng tên nhân vật, ghi **nhân vật nào có trong từng shot** và **tiếng nào phát ở giây nào của shot** (cột *nhân vật* và *🔊* trong bảng, sửa được).
5. Tab 2️⃣: mỗi shot gửi kèm **ảnh thật của đúng những nhân vật có trong shot** (tối đa 4) cho mô hình vẽ ảnh, prompt ghi rõ ảnh thứ mấy là ai. AI kiểm tra ảnh so từng nhân vật với ảnh thật của nó. Lúc xuất video, tiếng động được trộn đúng giây (bật/tắt ở tab 3️⃣).

| Mô hình AI ở bước 1 | Xem | Ảnh nhân vật | Thư viện âm thanh |
|---|---|---|---|
| **Antigravity CLI** (khuyên dùng, theo gói, không tốn tiền) | **Xem & nghe nguyên video** + khung hình | ✅ | ✅ |
| Claude Code CLI, Codex CLI, Gemini CLI, API key Claude / OpenAI / Gemini | Ảnh ghép đánh số các khung hình | ✅ | ❌ (không nghe được tiếng) |
| CLI tuỳ chỉnh | Chỉ chữ | ❌ | ❌ |

**Sửa nhân vật** (mục **🎭 Sửa nhân vật**): đổi tên, ngoại hình, nhân vật chính; chọn khung hình khác và kéo vùng cắt; tải ảnh của bạn thay vào; thêm / xoá nhân vật. **🔎 Tìm lại nhân vật** cho AI làm lại từ đầu. Tài liệu phân tích bằng bản cũ (chưa có ảnh nhân vật) bấm **🔎 Tìm nhân vật** là có.

Mỗi nhân vật có mã riêng (`c1`, `c2`…) và mỗi tiếng một mã (`snd01`…); kịch bản ghi nhân vật/tiếng của từng shot bằng mã này. Mã đã xoá không bao giờ được cấp lại; **🔎 Tìm lại nhân vật** và **🎧 Nghe lại** giữ mã cũ cho nhân vật cùng tên và đoạn tiếng trùng đoạn cũ. Đổi tên nhân vật: prompt đã viết tự dùng tên mới (bảng kịch bản hiện tên mới, bấm **Lưu kịch bản** là ghi luôn). Kịch bản viết với bộ tài liệu/skill khác: app cảnh báo, đoán nhân vật theo tên trong prompt và không dùng tiếng động của bộ cũ.

**✨ Vẽ lại ảnh sạch, nền trơn** (cũng trong **🎭 Sửa nhân vật**): ảnh cắt từ video hay dính nhân vật khác, chữ, nền rối. Bấm **✨ Vẽ lại <tên>** hoặc **✨ Vẽ lại sạch tất cả**: AI (Antigravity, Codex, Gemini, fal.ai /edit hoặc OpenAI) vẽ lại đúng nhân vật đó theo ảnh cắt, đứng một mình, toàn thân, nền xám trơn, không chữ. Ảnh sạch thay cho ảnh cắt khi vẽ từng shot (kết quả giống nhân vật hơn). Ảnh cắt gốc vẫn được giữ: bấm **↩️ Dùng lại ảnh cắt từ video** để quay lại. Vẽ lại lần nữa luôn vẽ theo ảnh cắt gốc.

**Thư viện âm thanh** (mục **🔊 Thư viện âm thanh từ video gốc**): nghe thử, xoá, **✂️ tự cắt thêm** một đoạn (chọn nguồn, từ giây – đến giây), **🎧 Nghe lại & cắt lại** bằng Antigravity. ⚠️ Âm thanh và nhạc cắt từ video của người khác: chỉ dùng khi bạn có quyền.

**Lưu thành skill:** đặt tên rồi bấm **🧠 Tạo skill**. Skill lưu trong `skills/<tên>/` gồm chữ đã trích, khung hình, **ảnh nhân vật**, **thư viện âm thanh**, bản sao gọn của video và kết quả phân tích. Lần sau, ở dự án bất kỳ, chỉ cần chọn skill trong ô **Đang dùng**: nhân vật, phong cách, âm thanh giữ nguyên như video gốc, không phải dán lại link. Sửa kết quả phân tích trong **🔎 Xem & sửa kết quả AI phân tích**.

**📥 Thêm skill có sẵn** (ngay dưới phần tài liệu tham khảo): mang skill từ máy khác sang (vd máy công ty → máy nhà). Bấm **📁 Chọn thư mục…** rồi chọn thư mục của skill (có file `skill.json`), thư mục chứa nhiều skill, hoặc dán đường dẫn file `.zip` của chúng → **📥 Thêm skill**. Trùng tên thì thêm bản mới có hậu tố `-2` (hoặc tích ô ghi đè). Thêm đúng một skill thì dự án dùng luôn skill đó. Muốn chép đi: **📂 Mở thư mục skills** rồi copy thư mục skill (hoặc nén zip).

Ghi chú:
- Link YouTube cần Node.js hoặc Deno trên máy (app tự tìm).
- Video riêng tư hoặc cần đăng nhập không tải được. Khi đó app chỉ lấy được tiêu đề và mô tả, nếu có.
- Antigravity xem 3 video TikTok mất khoảng 2–4 phút (tính vào hạn mức của tài khoản).

## Video AI chuyển động thật: clip nhỏ 2–10 giây rồi ghép lại

App làm video giống cách làm trên Gemini: mỗi cảnh là **1 clip AI ngắn** (nhân vật cử động, có thể có tiếng), sau đó ghép tất cả thành 1 video lớn. Ví dụ: 3 clip × 10 giây = video 30 giây.

- **Độ dài mỗi clip nhỏ** (tab 1️⃣): chọn 2, 3, 4, 5, 6, 7, 8, 9 hoặc 10 giây. Số cảnh = tổng thời lượng ÷ độ dài clip.
- **Chia cảnh thành shot** (như Google Flow, xem phần bên dưới): nên dùng thay cho việc kéo dài một clip.
- **Shot dài hơn mức model tạo được trong 1 lần**: app nối dài. Model `ltx-video-0.9.5-i2v` nối từ **17 khung cuối** của đoạn trước (giữ hướng và tốc độ chuyển động); model khác nối từ **khung hình cuối** (dễ nhoè dần, lộ chỗ nối). Ví dụ shot 10 giây: Colab tạo 6s + 4s, Veo tạo 8s + 4s. Tab 2️⃣ hiện rõ mỗi cảnh sẽ được tạo thành mấy đoạn.
- **Model dài hơn mức cần**: app cắt còn đúng độ dài đã chọn (ví dụ Veo chỉ có 4/6/8s, chọn 5s thì tạo 6s rồi cắt còn 5s).
- **Tiếng trong clip**: với model tự tạo tiếng (Gemini Omni, Veo 3, Sora 2, các model fal.ai có `generate_audio`), app gửi kèm cột **Âm thanh (EN)** của kịch bản (tiếng động, không khí) và tự giữ tiếng gốc của clip (100%) khi trộn âm thanh.
- Nguồn **Ảnh tĩnh + zoom/lia máy** *không phải* video AI: ảnh đứng yên, chỉ zoom/lia. Chỉ dùng khi muốn rẻ nhất.

| Nguồn | Chuyển động | Tiếng | Chi phí |
|---|---|---|---|
| Google Gemini Omni Flash (Gemini API) | Đẹp nhất, model video hiện tại của Google | Có | Trả phí theo giây (720p ≈ $0.07/s) |
| Google Veo (Gemini API) | Đẹp, Veo 3.1 Preview đã tắt trên Gemini API từ 22/10/2026 | Có (Veo 3) | Trả phí theo giây |
| Google Flow qua gflow-cli (Veo 3.1 Lite, Omni 1.2 Flash) | Đẹp, đúng model của Flow | Có | Credit Flow của gói Google AI (không cần API key) |
| fal.ai (Kling, Seedance, Hailuo, Veo…) | Đẹp | Tuỳ model | Trả phí theo giây |
| Google Colab (LTX / Wan image-to-video) | Có, chất lượng thấp hơn (LTX 768×448, Wan 2.2 1280×704) | Không | Miễn phí (T4) hoặc gói trả phí (G4/A100), chậm |
| Ảnh tĩnh + zoom/lia máy | Không | Không | Miễn phí |

## Dựng cảnh kiểu Google Flow

App bắt chước cách Google Flow (công cụ làm phim dùng Veo / Gemini Omni) dựng cảnh:

| Flow | Trong app |
|---|---|
| **Scenebuilder / Jump to**: một cảnh gồm nhiều shot ngắn, mỗi shot một góc máy | Tab 1️⃣ chọn **Độ dài mỗi shot** (mặc định 5s). Cảnh 8s → 2 shot × 4s. AI viết sẵn prompt từng shot (cột *Shot 1*, *Shot 2*… trong bảng, thêm cột bằng **➕ Thêm cột shot**). Mỗi shot bắt đầu từ **ảnh khung hình riêng** và ghép với shot trước bằng **cú cắt**, không nối từ khung hình cuối đã nhoè. |
| **Frames to Video**: ảnh đầu + ảnh cuối | Tab 2️⃣ bật **🎯 Ảnh đầu + ảnh cuối cho mỗi shot**. App vẽ thêm ảnh kết thúc (theo cột *Shot · cuối*, gửi kèm ảnh đầu để giữ nhân vật và bối cảnh); model tạo chuyển động đi từ ảnh đầu tới ảnh cuối nên hành động đúng ý, ít trôi hình. Có ở `ltx-video-0.9.5-i2v`, `wan2.1-flf2v-14b-720p` (Colab), Gemini Omni Flash, Google Flow qua gflow-cli, model fal.ai có `end_image` / `tail_image` (vd Kling). Wan 2.2 5B chỉ nhận ảnh đầu. |
| **Extend**: nối dài clip | Shot dài hơn mức model tạo một lần: `ltx-video-0.9.5-i2v` nối từ 17 khung cuối của đoạn trước. |
| Prompt có cấu trúc | AI viết prompt theo thứ tự Google khuyên: chủ thể + hành động, bối cảnh, góc máy, ống kính, không khí; đổi cỡ cảnh giữa các shot (toàn → trung → cận). |
| 24 khung hình/giây | Video xuất ra 24 fps khi mọi clip AI ≤ 25 fps (Veo, Omni, Wan 2.2, LTX), không nhân bản khung hình lên 30 fps. |

Dự án cũ (chưa có shot) vẫn dùng được: mỗi cảnh là 1 shot, ảnh và clip đã tạo giữ nguyên. Muốn chia shot: chọn độ dài shot rồi viết lại kịch bản, hoặc điền cột *Shot 2* trong bảng.

## Giữ nhân vật giống nhau giữa các cảnh

Ở tab 2️⃣, khi nguồn video là **Ảnh tĩnh + zoom/lia máy**, hoặc khi bạn tích **🖼️ Bắt đầu từ ảnh khung hình** với nguồn hỗ trợ image-to-video:

1. **Ảnh nhân vật**: có tài liệu tham khảo / skill đã có ảnh nhân vật thì chọn **📚 Ảnh nhân vật từ tài liệu** (giống video gốc nhất: mỗi shot gửi ảnh thật của đúng những nhân vật trong shot). Không thì bấm **✨ Tạo ảnh nhân vật** (AI vẽ nhân vật ở 3 góc), hoặc tải ảnh của bạn lên.
2. **Ảnh khung hình**: bấm **🎨 Tạo ảnh khung hình**. Mỗi shot được vẽ một ảnh, có gửi kèm ảnh nhân vật để AI vẽ cùng một nhân vật.
3. **Tạo video**: mỗi clip bắt đầu từ ảnh khung hình của cảnh đó.
   - **Ảnh tĩnh + zoom/lia máy**: app chỉ zoom và lia máy, luân phiên 5 kiểu. Nhân vật không cử động.
   - **fal.ai / Google Flow / Veo / Sora / Replicate / worker**: model image-to-video làm cho ảnh chuyển động thật. Khi tích ô này, danh sách model chỉ hiện model image-to-video.

Sửa prompt hoặc đổi ảnh nhân vật thì cảnh đó tự được đánh dấu **⚠️ cần tạo lại**. Ảnh và clip cũ vẫn được giữ cho tới khi tạo xong cái mới.

**Cách miễn phí, giống nhân vật nhất:** nguồn ảnh **Antigravity CLI (Nano Banana)**: dùng tài khoản Antigravity đã đăng nhập (cùng tài khoản dùng viết kịch bản), không tính tiền theo ảnh, nhận nhiều ảnh mẫu cùng lúc (từng nhân vật + phong cách), đọc hết prompt dài. Mỗi ảnh ~1–2 phút. Ảnh có một dấu ✦ nhỏ ở góc dưới phải. **Codex CLI (ChatGPT Plus – GPT Image)** làm được như Antigravity (vẽ theo nhiều ảnh mẫu, xem khung hình tài liệu, AI kiểm tra ảnh), trừ việc xem/nghe nguyên video, nếu mạng cho phép tài khoản ChatGPT của bạn (mạng công ty chặn: thử ở nhà). Chỉ phần **video** mới cần GPU (Colab) hoặc dịch vụ trả phí.

**Cách miễn phí khác:** vẽ ảnh trên Google Colab (FLUX/SDXL, xem phần *Chạy model mở miễn phí* bên dưới). SDXL chỉ nhận 1 ảnh mẫu, FLUX không nhận ảnh mẫu, nên nhân vật kém giống video gốc hơn.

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
- **🎞️ Làm mượt chuyển động (nội suy khung hình RIFE)**, bật sẵn: clip ít khung/giây hơn video xuất (Wan 16 khung/giây, video xuất 24) được vẽ thêm khung trung gian thay vì lặp khung không đều (giật cục). Chạy trên card đồ hoạ qua Vulkan của máy này (clip 5 giây ~10 giây trên Intel Arc), model `rife-v4.6` (~10 MB) tự tải lần đầu vào `models/`. Chỗ cắt cảnh giữ nguyên, không sinh khung lai. Chỉ làm mượt, không làm nét: nhân vật đã méo trong clip gốc thì vẫn méo.
  Clip được làm mượt ngay khi tạo xong ở tab 2️⃣ (ô xem thử hiện bản mượt, ghi "🎞️ Đã làm mượt 16 → 24"; clip gốc vẫn giữ trong `clips/`). Lúc xuất video tổng dùng lại bản đó, không làm lần hai: nội suy lại khung đã nội suy chỉ làm lỗi nhoè tăng lên, còn nội suy qua chỗ nối 2 cảnh sẽ sinh khung lai.

## Nhạc nền & tiếng động (tab 3️⃣)

Chọn một trong ba:

| Chế độ | App làm gì |
|---|---|
| 🤖 **Tự động (theo skill)** (mặc định) | Nhạc nền = đoạn nhạc dài nhất trong thư viện âm thanh của skill / tài liệu, âm lượng 15%, tự giảm khi có lời đọc; chèn tiếng động & giọng nhân vật đúng giây ở cột 🔊 (80%); giữ tiếng gốc của clip nếu model tạo tiếng. Skill chưa có nhạc thì không có nhạc nền. |
| 🔇 **Không có** | Không nhạc nền, không tiếng động thêm. Chỉ còn lời đọc (nếu bật) và tiếng gốc của clip (nếu có). |
| ⚙️ **Thiết đặt** | Hiện bảng chỉnh đầy đủ như dưới đây. Dự án cũ đã chọn nhạc sẵn thì mở ở chế độ này. |

Bảng **⚙️ Thiết đặt**:

- **Nhạc nền**: tải file mp3/wav/m4a lên. File được lưu vào thư mục `music/` và dùng lại được cho mọi dự án. Tài liệu tham khảo có đoạn nhạc trong thư viện âm thanh thì chọn được **🎵 Từ video mẫu** (lặp cho đủ dài).
- **🔊 Tiếng động & giọng nhân vật từ video mẫu**: các tiếng trong thư viện âm thanh của tài liệu, phát đúng giây đã ghi ở cột 🔊 của từng shot (vd `snd03@1.5` = giây 1.5 của shot). Có thanh âm lượng riêng.
- **Tự giảm nhạc khi có lời đọc** (ducking): nhạc nhỏ xuống khi có giọng đọc, rồi to lên lại khi giọng dừng.
- **🔈 Giữ âm thanh gốc của clip**: dùng với model có tạo tiếng (Veo 3, Sora 2, Seedance, Kling…). App bật `generate_audio` sẵn trong tham số model, và tự bật ô này (âm lượng 100%) khi clip có tiếng.

## Dịch vụ hỗ trợ

**Viết kịch bản (LLM)**
- Dùng gói đăng ký, không cần API key: Claude Code CLI, Codex CLI (ChatGPT Plus), Antigravity CLI (`agy`, có cả Gemini, Claude và GPT), Gemini CLI, hoặc một CLI tuỳ chỉnh (Ollama…).
- **Chọn model và mức suy nghĩ:** ở tab ⚙️ Kết nối (và ô Model ở tab 2️⃣ khi vẽ ảnh bằng CLI), chọn dòng model rồi chọn mức.
  - **Antigravity**: Gemini 4 Neon, Hydrogen, Carbon, Claude…, mức Low / Medium / High / XHigh.
  - **Codex**: GPT-6.2-Sol, 6.1-Sol, 6-Sol, 5.6-Sol, Astra, Terra, Luna…, mức Low … Ultra. Danh sách lấy từ danh mục mà Codex tự tải về.
  - Viết kịch bản và đạo diễn nên dùng **High**. Vẽ ảnh nên dùng **Low** (mặc định), vì ảnh do Nano Banana hoặc GPT Image vẽ, mức cao chỉ làm chậm.
- Ở tab Kết nối: chọn **nhà cung cấp** → chọn **cách đăng nhập** (💻 CLI hoặc 🔑 API key) → bấm **Kết nối**. CLI chưa đăng nhập thì bấm **🔑 Mở cửa sổ đăng nhập**.
- Dùng API key: Claude, OpenAI, Gemini, hoặc API tương thích OpenAI (OpenRouter, Ollama…).

**Tạo ảnh**
- **Antigravity CLI (Nano Banana, theo gói, không tốn tiền theo ảnh)**, **Codex CLI (ChatGPT Plus – GPT Image, theo gói)**: bấm Kết nối để vẽ thử 1 ảnh; chỉ báo kết nối được khi CLI vẽ ra ảnh thật.
- **Google Flow qua gflow-cli (Nano Banana, theo gói Google AI)**: dùng chung cài đặt và đăng nhập với mục video Google Flow; tính vào hạn mức ảnh hằng ngày, nhận tới 10 ảnh tham chiếu (nano3: 14).
- Demo (miễn phí), **Google Colab / card NVIDIA (FLUX.1-schnell hoặc SDXL, miễn phí)**, Gemini (Nano Banana, cần bật thanh toán), fal.ai (Flux, Nano Banana, Seedream, Qwen…), OpenAI (GPT Image).
- **🔍 AI kiểm tra ảnh** (bật sẵn, dùng cho mọi nguồn ảnh): mô hình AI ở bước 1 (Claude/Codex/Gemini/Antigravity CLI hoặc API, phải xem được ảnh) chấm từng ảnh 0–10 so với mô tả cảnh (và so với **ảnh thật của từng nhân vật** khi dùng ảnh nhân vật từ tài liệu): đủ nhân vật, đúng dáng (béo/gầy), mặt, màu, trang phục, hành động, bối cảnh. Dưới 8 điểm thì vẽ lại với câu sửa lỗi đặt đầu prompt (tối đa 3 lần, chỉnh được), giữ ảnh điểm cao nhất. Điểm và lỗi hiện dưới từng ảnh. Mỗi lần chấm khoảng 10 giây.

**Tạo video**
- Ảnh tĩnh + zoom/lia máy (không phải video AI; phần video miễn phí, chỉ tốn tiền ảnh).
- fal.ai: một key dùng được nhiều model như Kling, Veo 3.1, Seedance, Hailuo, Wan, LTX…; danh sách model lấy trực tiếp từ fal.ai.
- **Google Gemini Omni Flash** (`gemini-omni-1.2-flash`, Gemini API, dùng chung `GEMINI_API_KEY`, cần bật thanh toán): clip 3–15 giây (ảnh đầu + ảnh cuối tối đa 10 giây), 24 fps, 360p–4K, luôn có tiếng. App dặn model không nói lời thoại (lời đọc do app lồng tiếng). Giá tham khảo mỗi giây: 360p $0.023, 720p $0.07, 1080p $0.104, 4K $0.209.
- **Google Flow qua [gflow-cli](https://github.com/ffroliva/gflow-cli)** (Veo 3.1 Lite, Omni 1.2 Flash): xem mục *Google Flow qua gflow-cli* bên dưới.
- Google Veo (Gemini API, cần bật thanh toán và có quyền dùng Veo), OpenAI Sora, Replicate.
- Google Colab hoặc máy có card NVIDIA, chạy model mở LTX-Video, Wan 2.2 và Wan 2.1 (xem phần bên dưới).
- Demo: chỉ là ảnh giữ chỗ, không phải video AI.

**Giọng đọc**
- Edge TTS: miễn phí, hơn 300 giọng, có tiếng Việt. Cần mạng.
- **Piper (offline)**: miễn phí, chạy bằng CPU. Mỗi giọng (~60 MB) được tải một lần vào `models/piper/`, sau đó đọc được không cần mạng. Có 3 giọng tiếng Việt, giọng nghe máy hơn Edge.
- OpenAI TTS, ElevenLabs, Gemini TTS.

Tham số gửi cho model video được điền tự động theo schema của model (thời lượng, khung hình, độ phân giải…). Bạn sửa được trong mục "⚙️ Tham số gửi cho model video". Đổi khung hình hoặc độ dài cảnh ở tab 1 thì tham số tự được dựng lại.

## Google Flow qua gflow-cli

[gflow-cli](https://github.com/ffroliva/gflow-cli) tạo video/ảnh trên [Google Flow](https://labs.google/flow) bằng chính tài khoản Google của bạn, tính vào **credit Flow của gói Google AI Pro/Ultra** (không cần API key, không trả theo giây).

1. Cài một lần (ngoài môi trường của app): `uv tool install gflow-cli` (hoặc `pip install gflow-cli`).
2. Tab ⚙️ Kết nối → 🎬 Tạo video → **Google Flow qua gflow-cli** → **🔑 Mở cửa sổ đăng nhập**: đăng nhập tài khoản Google có gói AI trong trình duyệt hiện ra → bấm **🔌 Kết nối** (app kiểm tra phiên đăng nhập và báo số credit còn lại; không tốn credit).
3. Kết nối luôn cả mục ảnh **Google Flow qua gflow-cli (Nano Banana)**.

- Model: `omni-1.2-flash` (3–15 giây, 360p/720p, ảnh đầu + ảnh cuối tối đa 10 giây) và `veo-lite` / `veo-lite-lp` (4/6/8 giây). App chỉ hiện model chưa bị Google ngừng (omni-flash, veo-fast, veo-quality đã ngừng từ 07/12/2026).
- Nhận ảnh đầu, và ảnh đầu + ảnh cuối như **Frames to video** của Flow. Clip có tiếng; app dặn model không nói lời thoại.
- **Giới hạn credit mỗi clip**: gflow từ chối trước khi gửi nếu Flow báo giá vượt mức (không tốn credit). Nên đặt.
- Mọi clip/ảnh vào chung một dự án Flow tên *Video Auto Studio* (lần đầu tự tạo, id lưu ở ô **Project id trên Flow**).
- Nhiều cảnh chạy song song thì gflow xếp hàng dùng chung hồ sơ trình duyệt. Đã tắt thống kê sử dụng (telemetry) của gflow.
- ⚠️ gflow-cli **không phải API chính thức** của Google: nó điều khiển trình duyệt đã đăng nhập và gọi API nội bộ của Flow. Google đổi giao diện có thể làm hỏng, và tự động hoá có thể trái điều khoản của Google. Chỉ dùng với tài khoản bạn chấp nhận rủi ro.

## Chạy model mở miễn phí: Google Colab hoặc card NVIDIA

Thư mục `worker/` chứa một chương trình nhỏ (*worker*). Nó chạy model mở trên GPU và nhận việc từ app qua mạng.
Cùng một worker vẽ được cả **ảnh** lẫn **video**.

| Model | Loại | Ghi chú |
|---|---|---|
| `z-image-turbo` | chữ → ảnh | **Nên dùng trên card 12 GB trở lên.** Z-Image-Turbo 6B (Apache-2.0), 9 bước, ảnh đẹp và đúng bố cục hơn FLUX.1-schnell/SDXL. Transformer GGUF Q8_0. Không nhận ảnh tham chiếu. Cần GPU ≥ 10 GB, RAM ≥ 20 GB |
| `flux2-klein-4b` | chữ/ảnh → ảnh | FLUX.2 klein 4B (Apache-2.0), 4 bước. Nhận **tối đa 4 ảnh tham chiếu** (nhân vật, bối cảnh) để giữ nhân vật giống nhau giữa các cảnh. Cần GPU ≥ 10 GB, RAM ≥ 20 GB |
| `flux-schnell` | chữ → ảnh | **Nên dùng trên Colab T4.** FLUX.1-schnell 4-bit (Apache-2.0, không cần tài khoản HF). Đọc prompt dài (~256 token) nên vẽ đúng dáng nhân vật, nhiều nhân vật khác nhau, hành động, bối cảnh. Không nhận ảnh tham chiếu: app đưa mô tả nhân vật đầy đủ vào mọi cảnh. ~1 phút/ảnh trên T4 |
| `sdxl` | chữ → ảnh | SDXL + IP-Adapter: lấy màu lông, chất liệu, nét vẽ từ ảnh nhân vật nhưng không chép bố cục. Chỉ đọc ~75 token đầu prompt, hay trộn 2 nhân vật thành một. Dùng khi cần bám ảnh tham chiếu |
| `ltx-video-0.9.5-i2v` | ảnh → video | **Nên dùng cho kiểu Flow trên T4.** LTX-Video 0.9.5, 768×448, 24 fps, tối đa 6 giây/đoạn. Nhận **ảnh đầu + ảnh cuối** và **nối dài từ 17 khung cuối**. Dùng chung T5 với 0.9.1, notebook tải trước trong nền |
| `ltx-video-i2v` | ảnh → video | LTX-Video 0.9.1, 768×448 (dọc 448×768), không có tiếng. Model ~25 GB, notebook tải trước trong nền. Hay nhoè khi nhân vật cử động nhanh |
| `wan2.2-i2v-a14b-480p-fast` | ảnh (đầu + cuối) → video | **Nên dùng cho video trên card 12 GB.** Wan 2.2 I2V 14B chưng cất 4 bước (lightx2v), dạng GGUF; 832×480 (dọc 480×832), 16 fps, tối đa 5 giây. Chuyển động mượt, nhân vật ít biến dạng hơn hẳn Wan 5B/1.3B. Nhận **ảnh đầu + ảnh cuối**. Tải ~31 GB. Cần GPU ≥ 10 GB, RAM ≥ 28 GB |
| `wan2.2-i2v-a14b-720p-fast` | ảnh (đầu + cuối) → video | Như trên nhưng 1280×720, bản chưng cất mới (04/2026) chi tiết hơn, chậm ~3 lần. Chỉ hiện khi GPU ≥ 16 GB |
| `hunyuanvideo1.5-i2v-480p-distilled` | ảnh → video | HunyuanVideo 1.5 I2V 8.3B chưng cất 8 bước, 848×480, 24 fps, tối đa 5 giây; mặt và nhân vật rõ. Card < 24 GB: nạp nf4. Tải ~35 GB. Giấy phép Tencent không cho dùng ở EU/Anh/Hàn Quốc |
| `wan2.2-ti2v-5b` | ảnh → video | Wan 2.2 TI2V 5B, 1280×704 (dọc 704×1280), 24 fps, tối đa 5 giây/cảnh. Model ~34 GB, hiện khi GPU ≥ 11 GB và RAM ≥ 20 GB (card 12–20 GB: đưa từng khối lên GPU khi chạy nên chậm). Notebook tải trước trong nền khi GPU ≥ 20 GB |
| `wan2.1-i2v-14b-480p` / `-fast` | ảnh → video | Wan 2.1 I2V 14B, 832×480, 16 fps. Rất nặng (~90 GB, không tải trước), chỉ hiện khi GPU ≥ 38 GB. Bản `-fast` dùng LoRA lightx2v 4 bước |
| `wan2.1-flf2v-14b-720p` | ảnh đầu + cuối → video | Wan 2.1 FLF2V 14B, 1280×720, 16 fps, tối đa 5 giây. Rất nặng (~80 GB, không tải trước), chỉ hiện khi GPU ≥ 38 GB (nên A100 80 GB / H100) |
| `ltx-video` | chữ → video | thử nghiệm, 768×448 |
| `wan2.1-t2v-1.3b` | chữ → video | thử nghiệm, 832×480, chậm hơn. Không nhận ảnh nên không giữ được nhân vật |

**Độ dài prompt model mở đọc được** (phần sau bị bỏ): LTX 256 token (worker bản 7; bản cũ 128), Wan 512, Z-Image/FLUX.2 klein 512, FLUX.1 256, SDXL ~225. Tab 2️⃣ báo cảnh nào có prompt dài quá. Prompt cho model mở luôn đặt nhân vật + hành động lên đầu. Model API (Veo, Omni, Kling, Nano Banana…) đọc hàng nghìn token.

Text encoder T5-XXL được nạp **một lần**, dạng 4-bit tính bằng fp32 (~3 GB, không tràn số trên T4), dùng chung cho FLUX và LTX. Nếu ảnh/video ra toàn màu đen (fp16 tràn số), worker tự nạp lại model ở bf16 và tạo lại.

### Google Colab (miễn phí, không cần card): cách được khuyên dùng

**Ảnh vẽ trên Colab + chuyển động do app làm** là cách miễn phí mà có hình thật:

1. Mở https://colab.research.google.com → **File → Upload notebook** → chọn `worker/stickman_colab.ipynb`.
2. **Runtime → Change runtime type → T4 GPU → Save**, rồi **Runtime → Run all**. Nếu Colab cảnh báo notebook không phải của Google, bấm **Run anyway**.
3. Đợi ô **③** in ra **URL** (`https://….trycloudflare.com`) và **TOKEN**, khoảng 1–3 phút.
4. Trong app: tab ⚙️ Kết nối → 🖼️ Tạo ảnh → **Google Colab** → dán URL và TOKEN → **🔌 Kết nối**. Worker bản mới có `flux-schnell` thì app tự chuyển sang model này.
   Mục 🎬 Tạo video → Google Colab tự kết nối theo.
5. Tab 2️⃣: nguồn video **Google Colab** (model `ltx-video-0.9.5-i2v` trên T4, `wan2.2-ti2v-5b` trên G4/L4/A100; chuyển động thật) hoặc **Ảnh tĩnh + zoom/lia máy** (nhanh hơn), nguồn ảnh **Google Colab** (model `flux-schnell`) → **🎨 Tạo ảnh khung hình** → **🎬 Tạo video**. Nên tạo hết ảnh trước rồi mới tạo video: worker chỉ phải đổi model một lần.

Lưu ý:
- **Giữ tab Colab mở** trong lúc tạo. Ô ④ cuối notebook hiển thị tiến độ, cứ để nó chạy.
- Ảnh đầu tiên lâu hơn vì phải nạp model (notebook đã tải trước trong nền: FLUX + T5 trước, rồi LTX, cuối cùng SDXL). Sau đó mỗi ảnh FLUX khoảng 1 phút trên T4. Worker vẽ lần lượt từng ảnh; để nhiều ảnh song song thì AI chấm ảnh này trong lúc worker vẽ ảnh khác.
- **Video trên Colab miễn phí là thử nghiệm.** Clip đầu tiên phải tải ~27 GB, mỗi clip vài phút, và có thể báo thiếu bộ nhớ. Nếu dùng, chỉ để **1 cảnh chạy song song**.
- Colab miễn phí giới hạn số giờ GPU mỗi ngày và có thể ngắt kết nối. Mỗi lần chạy lại, **URL và TOKEN đều đổi**, nên phải dán lại vào app.

### Máy có card NVIDIA (Windows, card ≥ 12 GB VRAM, RAM ≥ 32 GB)

Ví dụ RTX 3060 12 GB, RTX 4070/5070 12 GB, card 16–24 GB càng tốt. Cần:

- **Driver NVIDIA mới** (bản 570 trở lên; RTX 50xx bắt buộc). Kiểm tra bằng `nvidia-smi`: dòng `CUDA Version` phải ≥ 12.8.
- **Python 3.12** (https://www.python.org/downloads/, tick *Add python.exe to PATH*).
- **Ổ đĩa trống ~100 GB** cho model (mặc định lưu ở `%USERPROFILE%\.cache\huggingface`; muốn để ổ khác thì đặt biến môi trường `HF_HOME`, vd `D:\hf`).
- RTX 50xx (Blackwell) chỉ chạy được với PyTorch bản **CUDA ≥ 12.8** (`cu128`, `cu130`…). Bản `cu124` cũ báo lỗi *no kernel image*.

**Cài một lần:** bấm đúp `worker\setup_local_gpu.bat`. Script tạo môi trường riêng `worker\.venv`, tự chọn bản PyTorch hợp với
driver (`cu132`/`cu130`/`cu128`), cài diffusers, gguf, bitsandbytes, nvidia-ml-py… rồi chạy thử một phép tính trên GPU.
Chạy lại script để cập nhật thư viện. Muốn chọn bản PyTorch: `powershell -ExecutionPolicy Bypass -File worker\setup_local_gpu.ps1 -Cuda cu128`.

**Mỗi lần dùng:** bấm đúp `worker\run_local_gpu.bat`. Cửa sổ in ra URL `http://localhost:8000` và TOKEN (tạo một lần, lưu ở
`worker\local_token.txt`, lần sau giữ nguyên). Đóng cửa sổ = tắt worker.

Trong app: tab ⚙️ Kết nối → **Máy có card NVIDIA** → URL `http://localhost:8000` và TOKEN → **🔌 Kết nối**. Mục tạo ảnh
dùng chung worker. Chọn model:

| Việc | Model nên dùng trên card 12 GB | Thời gian (ước tính, chưa đo trên máy thật) |
|---|---|---|
| Video từ ảnh khung hình (ảnh đầu, hoặc ảnh đầu + cuối) | `wan2.2-i2v-a14b-480p-fast` | ~3–8 phút/clip 5 giây; clip đầu thêm 5–15 phút tải + nạp model |
| Video, phương án 2 | `hunyuanvideo1.5-i2v-480p-distilled` | ~5–12 phút/clip 5 giây |
| Ảnh khung hình | `z-image-turbo` | ~15–40 giây/ảnh |
| Ảnh giữ nhân vật theo ảnh mẫu | `flux2-klein-4b` | ~15–40 giây/ảnh |

Thời gian là ước tính từ số liệu cộng đồng (RTX 3060/4070 chạy Wan 2.2 14B 4 bước ~6 phút/clip qua ComfyUI), chưa đo
trên RTX 5070; worker còn nghỉ thêm ~20–25 % để giữ tải quanh 80 %. Đổi model tốn thời gian nạp lại (30 giây – vài phút), nên
tạo hết ảnh rồi mới tạo video. Nếu Windows báo thiếu RAM, tăng *virtual memory* (page file) lên ~32 GB hoặc đóng bớt
chương trình.

**Giữ GPU mát, không chạy 100 %:** mặc định worker giữ tải GPU trong khoảng 70–85 % (nhắm ~80 %) và tạm dừng khi GPU
nóng hơn 83 °C. Cách làm: sau mỗi khối transformer (vài trăm ms) nghỉ một quãng ngắn tỉ lệ với thời gian vừa bận, nên đồng
hồ tải (Task Manager, Afterburner) đứng đều thay vì nhảy 100 % ↔ 0 %; một luồng đọc % tải thật của GPU 4 lần/giây và cứ
2 giây chỉnh lại độ dài quãng nghỉ cho tải trung bình về ~80 %. 3–5 giây đầu mỗi việc (nạp model, mã hoá prompt) chưa
chỉnh. `GET /health` (mục `throttle`) cho xem nhiệt độ, % tải hiện tại và trung bình (`gpu_util_avg`), hệ số nghỉ
(`pause_factor`) và tổng thời gian đã nghỉ. Đổi bằng tham số khi chạy, vd:

```powershell
worker\run_local_gpu.bat --min-load 65 --max-load 75 --max-temp 80   # mát hơn, chậm hơn
worker\run_local_gpu.bat --vram-fraction 0.9             # chừa 10 % VRAM cho Windows, trình duyệt
worker\run_local_gpu.bat --gguf-quant Q5_K_M             # mức GGUF của Wan 2.2 14B (mặc định theo RAM: 32 GB → Q4_K_M)
worker\run_local_gpu.bat --max-load 100 --max-temp 0     # tắt giới hạn
```

Cài tay (Linux hoặc không dùng script):

```powershell
cd worker
pip install -U torch torchvision --index-url https://download.pytorch.org/whl/cu130   # RTX 50xx: cu128 trở lên
pip install -U diffusers transformers accelerate bitsandbytes gguf peft sentencepiece protobuf ftfy imageio imageio-ffmpeg pillow psutil nvidia-ml-py
python stickman_worker.py --port 8000 --token <mật-khẩu-tự-đặt> --min-load 70 --max-load 85 --max-temp 83
```

Worker tự liệt kê model vừa GPU/RAM của máy. Card 24 GB trở lên thì thêm `--offload none` (nhanh hơn với LTX/Wan 1.3B).
Muốn thử kết nối mà không cần GPU: `python stickman_worker.py --dry-run`. Worker trả về ảnh/clip giả.

## Đăng lên YouTube / TikTok (tab 5️⃣)

Mỗi nền tảng chọn một trong hai cách:

| | 🌐 Trình duyệt (mặc định) | 🔑 API chính thức |
|---|---|---|
| Cài đặt | Bấm **🔑 Đăng nhập**: Edge mở bằng hồ sơ riêng của app (`.publish_browser/`). Đăng nhập YouTube/TikTok, **đóng cửa sổ Edge đó**, bấm **🔍 Kiểm tra** | Tự tạo ứng dụng trên Google Cloud (OAuth client *Desktop app*, bật YouTube Data API v3) và TikTok Developers (app *Desktop*, Login Kit + Content Posting API, Redirect URI `http://127.0.0.1:3455/callback/`). Hướng dẫn ở mục **🔧 Cài đặt API chính thức** trong tab 5 |
| Chế độ xem | Công khai ngay | **Bị khoá riêng tư** cho tới khi ứng dụng qua audit của Google/TikTok (YouTube khoá vĩnh viễn video đã đăng lúc chưa duyệt; TikTok bắt tài khoản để riêng tư) |
| Khi đăng | Edge tự mở trang tải lên, điền tiêu đề, mô tả, hashtag, chọn chế độ xem rồi bấm Đăng. **Đừng đóng cửa sổ Edge đó** cho tới khi app báo xong | Tải thẳng file lên máy chủ, không mở trình duyệt |
| Rủi ro | Phụ thuộc giao diện web: YouTube/TikTok đổi giao diện thì có thể phải sửa bộ chọn ở `studio/publish_browser.py`. Lỗi thì có ảnh chụp màn hình trong `output/`. Điều khoản nền tảng không khuyến khích tự động hoá | Ổn định, đúng điều khoản |

- **Nội dung AI:** ô *Khai báo nội dung do AI tạo* (TikTok, bật sẵn) và *nội dung thay đổi / tổng hợp* (YouTube, chỉ cần khi video trông như người/sự kiện thật).
- Video dọc 9:16 dưới 3 phút được YouTube tự xếp vào Shorts. TikTok nhận video ngang nhưng hiện viền đen.
- App nhớ file nào đã đăng lên đâu (mục **🗂️ Đã đăng**) và hỏi lại trước khi đăng trùng.
- Phụ đề `.srt` chưa tự tải lên: dùng phụ đề in cứng, hoặc tải `.srt` thủ công trong YouTube Studio.

## File và thư mục

```
gen_video/
├─ run.bat              ← bấm để chạy
├─ app.py               ← giao diện
├─ studio/              ← code xử lý (LLM, ảnh, video, TTS, ghép)
├─ worker/              ← worker GPU (Colab notebook + script cho máy NVIDIA)
├─ music/               ← thư viện nhạc nền
├─ skills/<tên>/        ← skill: skill.json, frames/, characters/ (ảnh nhân vật), sounds/ (tiếng động, giọng, nhạc), media/ (bản sao gọn video gốc)
├─ models/piper/        ← giọng Piper đã tải
├─ .env                 ← API key (tự tạo khi bấm Kết nối, KHÔNG chia sẻ file này)
├─ .publish_browser/    ← hồ sơ Edge đã đăng nhập YouTube/TikTok (KHÔNG chia sẻ)
├─ .youtube_*.json, .tiktok_token.json ← khoá/token API đăng video (KHÔNG chia sẻ)
└─ projects/<dự án>/
   ├─ project.json      ← kịch bản, cài đặt
   ├─ ref/              ← tài liệu tham khảo vừa phân tích (cùng cấu trúc với skill)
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
- **Đăng video báo "Cửa sổ Edge đăng nhập của app vẫn đang mở":** đóng cửa sổ Edge mở bằng nút 🔑 Đăng nhập rồi bấm đăng lại.
- **Đăng video lỗi "không thấy ô …":** YouTube/TikTok vừa đổi giao diện. Xem ảnh chụp `loi_dang_*.png` trong thư mục output; tạm thời đăng tay hoặc dùng 🔑 API.
- **ffmpeg:** dùng bản đi kèm thư viện `imageio-ffmpeg`, không cần cài thêm.
