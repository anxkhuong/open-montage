<p align="center">
  <img src="assets/drama-studio-mark.svg" alt="OpenMontage Drama Studio" width="72"/>
</p>

<h1 align="center">OpenMontage Drama Studio</h1>

<p align="center">
  <strong>Từ một ý tưởng một dòng đến phim ngắn hoàn chỉnh, video ngắn viral hoặc clip sản phẩm.</strong><br/>
  Kịch bản → nhân vật → bối cảnh → đạo cụ → phân cảnh &amp; cảnh quay → lồng tiếng → biên tập, trong một studio web có thể tự lưu trữ.
</p>

<p align="center">
  <a href="https://openmontage.dtok.io/"><img src="assets/badges/live-demo.svg" alt="Bản demo trực tiếp" height="20"/></a>
  <a href="https://github.com/charliewwdev/OpenMontage/stargazers"><img src="assets/badges/stars.svg" alt="Sao GitHub" height="20"/></a>
  <a href="LICENSE"><img src="assets/badges/license.svg" alt="Giấy phép: AGPL-3.0" height="20"/></a>
  <a href="https://github.com/charliewwdev/OpenMontage/releases"><img src="assets/badges/release.svg" alt="Phiên bản phát hành" height="20"/></a>
  <img src="assets/badges/stack.svg" alt="Công nghệ" height="20"/>
  <img src="assets/badges/docker.svg" alt="Docker Compose" height="20"/>
</p>

<p align="center">
  <a href="https://www.heroku.com/deploy?template=https://github.com/charliewwdev/OpenMontage"><img src="assets/deploy-heroku.svg" alt="Triển khai lên Heroku" height="40" width="220"/></a>
  &nbsp;&nbsp;
  <a href="https://cloud.digitalocean.com/apps/new?repo=https://github.com/charliewwdev/OpenMontage/tree/main"><img src="assets/deploy-digitalocean.svg" alt="Triển khai lên DigitalOcean" height="40" width="220"/></a>
</p>
<p align="center"><sub>Triển khai một chạm · sau khi khởi động hãy mở ứng dụng → <b>Demo</b> · dán khóa mô hình trong <i>Cài đặt mô hình</i> · <a href="docs/SELF_HOSTING.md#one-click-heroku--digitalocean">ghi chú</a></sub></p>

<p align="center">⭐ Nếu thấy hữu ích, một ngôi sao sẽ giúp người khác tìm thấy dự án.</p>

<p align="center"><a href="README.md">English</a> · <a href="README_zh-CN.md">简体中文</a> · <b>Tiếng Việt</b></p>

## Demo

<p align="center">
  <a href="https://github.com/charliewwdev/OpenMontage/releases/download/v0.1.0/drama-studio-promo-1080p.mp4"><img src="docs/media/drama-studio-demo.gif" alt="Demo OpenMontage Drama Studio: ý tưởng một dòng, kịch bản, ảnh tham chiếu nhân vật và bối cảnh, bàn làm việc phân cảnh, các cảnh quay đã render" width="880"/></a>
</p>
<p align="center"><em>Ý tưởng một dòng → kịch bản → nhân vật &amp; bối cảnh → bàn làm việc phân cảnh → các cảnh quay đã render (các đoạn trích từ video giới thiệu).</em></p>

<p align="center">
  ▶️ <a href="https://github.com/charliewwdev/OpenMontage/releases/download/v0.1.0/drama-studio-promo-1080p.mp4"><b>Xem video giới thiệu đầy đủ (1080p, 1:41)</b></a> ·
  <a href="https://github.com/charliewwdev/OpenMontage/releases/download/v0.1.0/drama-studio-promo-60s-vertical.mp4">Bản dọc 60 giây</a> ·
  🌐 <a href="https://openmontage.dtok.io/"><b>Dùng thử bản demo trực tiếp</b></a> ·
  💡 <a href="docs/examples.md">Prompt khởi đầu</a>
</p>
<p align="center"><sub>Tự lưu trữ bằng Docker Compose · tự mang khóa LLM của bạn · Seedream / Seedance (trả phí, Volcengine Ark) cho ảnh và cảnh quay video · giọng đọc edge-tts · biên tập bằng FFmpeg · AGPL-3.0</sub></p>

<table>
  <tr>
    <td align="center" width="33%"><img src="docs/screenshots/04-workshop.png" alt="Thư viện dự án của xưởng"/><br/><sub>Thư viện dự án của xưởng</sub></td>
    <td align="center" width="33%"><img src="docs/screenshots/05-workshop-script.png" alt="Bàn kịch bản"/><br/><sub>Bàn kịch bản</sub></td>
    <td align="center" width="33%"><img src="docs/screenshots/06-workshop-character.png" alt="Diện mạo nhân vật"/><br/><sub>Diện mạo nhân vật</sub></td>
  </tr>
  <tr>
    <td align="center" width="33%"><img src="docs/screenshots/07-workshop-storyboard.png" alt="Bàn phân cảnh"/><br/><sub>Bàn phân cảnh</sub></td>
    <td align="center" width="33%"><img src="docs/screenshots/03-agent.png" alt="Agent sáng tạo"/><br/><sub>Agent sáng tạo</sub></td>
    <td align="center" width="33%"><img src="docs/screenshots/10-canvas.png" alt="Canvas vô hạn (sơ đồ node 7 giai đoạn)"/><br/><sub>Canvas vô hạn (sơ đồ node 7 giai đoạn)</sub></td>
  </tr>
</table>

---

## Đây là gì

OpenMontage Drama Studio là một studio web để làm video ngắn bằng AI. Bạn mô tả ý tưởng chỉ trong một
câu (ví dụ *"phim trả thù 10 tập, 9:16, có hook trong 3 giây đầu"*), studio sẽ soạn kịch bản, và bạn
đưa nó đi qua một dây chuyền sản xuất nơi mọi giai đoạn đều có thể chỉnh sửa. Nhân vật, bối cảnh và đạo cụ
trở thành các ảnh tham chiếu để tạo cảnh quay video, nhờ đó bạn có thể làm lại riêng một nhân vật hoặc một cảnh quay mà không phải bắt đầu lại từ đầu.

- **Tự mang khóa của bạn.** Mô hình văn bản, mô hình ảnh và mô hình video được cấu hình theo từng tài khoản trong *Cài đặt mô hình*.
- **Xem trước khi đăng nhập.** Bảng cảm hứng, trang kỹ năng và trang tài sản có thể duyệt xem mà không cần đăng nhập; cần đăng nhập
  để gọi mô hình và lưu dự án.
- **Từng bước hoặc một chạm.** Tự chạy từng giai đoạn, hoặc để agent chạy toàn bộ quy trình ở nền
  rồi chạy lại bất kỳ giai đoạn nào hoặc đổi sang phiên bản khác.

Dùng thử bản được lưu trữ sẵn: **[openmontage.dtok.io](https://openmontage.dtok.io/)** · Prompt khởi đầu: [`docs/examples.md`](docs/examples.md) · Hạn mức GPU miễn phí: [`docs/FREE_GPU.md`](docs/FREE_GPU.md) · Cẩm nang Comfy trên Colab: [`docs/COMFY_COLAB.md`](docs/COMFY_COLAB.md) · Tài liệu Studio: [`studio/README.vi.md`](studio/README.vi.md)

## Xưởng phim 7 giai đoạn

| # | Giai đoạn | Điều gì diễn ra |
|:-:|:---|:---|
| 1 | **Kịch bản** (剧本) | Thể loại, tỷ lệ khung hình, phong cách hình ảnh, tóm tắt hoặc tư liệu nguồn; tạo, viết tiếp, viết lại, chốt tập |
| 2 | **Nhân vật** (角色) | Ảnh nhân vật (Seedream, hoặc ComfyUI trên GPU của bạn), lịch sử phiên bản, ảnh xoay các góc, vẽ lại từ tham chiếu, tải ảnh từ máy lên |
| 3 | **Bối cảnh** (场景) | Thiết lập không gian và ánh sáng, concept art bối cảnh |
| 4 | **Đạo cụ** (道具) | Đạo cụ then chốt và chi tiết chất liệu |
| 5 | **Phân cảnh & cảnh quay** (分镜) | LLM tách cảnh quay; Seedance tạo từng cảnh quay dựa trên ảnh tham chiếu nhân vật / bối cảnh / đạo cụ |
| 6 | **Lồng tiếng** (配音) | TTS cho thuyết minh và hội thoại (mặc định edge-tts, giọng nói tương thích OpenAI làm phương án dự phòng), được trộn vào khi xuất |
| 7 | **Biên tập** (剪辑) | Sắp xếp các đoạn trên dòng thời gian và xuất tập phim |

Trong giao diện hiện tại, các giai đoạn 1–4 có tab riêng còn các giai đoạn 5–7 được thực hiện cùng nhau theo từng đoạn trong tab
**Bàn làm việc** (工作台). **Canvas vô hạn** hiển thị cùng bảy giai đoạn đó dưới dạng sơ đồ node, tô màu theo tiến độ.

## Bạn có thể làm gì

- **Phim ngắn.** Mẫu dự án cho 爽剧 (phim ngắn "sảng văn" ăn khách), 短剧 (phim ngắn) và 正剧 (chính kịch), hoặc tải lên kịch bản của riêng bạn.
- **Video ngắn viral.** *Quảng trường viral* (爆款内容广场) có các cẩm nang theo từng nhịp cho Douyin, TikTok, Xiaohongshu,
  Instagram Reels, YouTube Shorts và Bilibili (hook, nhịp độ, CTA) mà bạn có thể đưa thẳng vào dự án.
  Đây là các mẫu cấu trúc dựa trên những mô thức phổ biến của bảng tin, không phải bảng xếp hạng thịnh hành được thu thập.
- **Video quảng cáo và sản phẩm.** Một mẫu chuyển đổi thương mại điện tử có sẵn (điểm đau → cận cảnh demo sản phẩm →
  phụ đề lợi ích → CTA), một cẩm nang Reels đặt sản phẩm tinh tế, và các kỹ năng marketing / thương mại điện tử trong
  chợ kỹ năng. Chúng chạy qua cùng một xưởng phim; không có trình biên tập quảng cáo riêng.

## Các mô-đun nền tảng

| Mô-đun | Chức năng |
|:---|:---|
| Quảng trường viral (爆款内容广场) | Cẩm nang theo nền tảng, prompt có thể sao chép, bức tường ảnh tham khảo hình ảnh |
| Trung tâm sáng tạo (创作中心) | Lối vào văn bản / hình ảnh / âm thanh / video / xưởng / canvas |
| Agent sáng tạo (创作 Agent) | Thiết lập dự án từ một dòng: thể loại, số tập, tỷ lệ khung hình, hook; tạo các kịch bản đầu tiên và kiểm tra mô hình nào đã được cấu hình |
| Xưởng phim (影视工坊) | Thư viện dự án và dây chuyền sản xuất 7 giai đoạn |
| Tài sản (个人资产) | Thư viện media và prompt, lọc theo nhân vật / bối cảnh / đạo cụ / phân cảnh / bản dựng cuối |
| Chợ kỹ năng (Skill 专家) | Kỹ năng chính thức và cộng đồng (kịch bản từng tập, prompt cảnh quay, diện mạo nhân vật, quy trình đạo diễn) mà bạn có thể cài vào agent |
| Canvas vô hạn (无限画布) | Quy trình dự án dưới dạng sơ đồ node có thể kéo thả |
| Cài đặt mô hình (模型配置) | Nhà cung cấp văn bản và media, kiểm tra kết nối, áp dụng nóng không cần khởi động lại |
| Ngoài ra | Kênh tác phẩm, thử thách, tài nguyên, thống kê sử dụng, hàng đợi tác vụ, trung tâm trợ giúp, tín dụng, chương trình giới thiệu |

<details>
<summary><b>Ảnh chụp màn hình</b></summary>

Quảng trường viral
![Quảng trường viral](docs/screenshots/01-inspire.png)

Trung tâm sáng tạo
![Trung tâm sáng tạo](docs/screenshots/02-tools.png)

Agent sáng tạo
![Agent sáng tạo](docs/screenshots/03-agent.png)

Xưởng phim
![Xưởng phim](docs/screenshots/04-workshop.png)

Bàn kịch bản
![Kịch bản](docs/screenshots/05-workshop-script.png)

Diện mạo nhân vật
![Nhân vật](docs/screenshots/06-workshop-character.png)

Bàn phân cảnh
![Phân cảnh](docs/screenshots/07-workshop-storyboard.png)

Tài sản
![Tài sản](docs/screenshots/08-assets.png)

Chợ kỹ năng
![Kỹ năng](docs/screenshots/09-skills.png)

Canvas vô hạn
![Canvas](docs/screenshots/10-canvas.png)

</details>

## Kiến trúc

```text
  React UI (studio/src)
       │
       ▼
  FastAPI (studio/server) ──▶ PostgreSQL  (projects · studio_kv · meta)
       │            └──────▶ Redis       (media job queue)
       └──▶ MinIO / S3     (inspire · media blobs)
```

| Đường dẫn | Nội dung |
|:---|:---|
| `studio/` | Giao diện front end và API của Drama Studio |
| `studio/config/platform.yaml` | Điều hướng, các giai đoạn của xưởng, công cụ, nội dung chữ (nguồn sự thật duy nhất) |
| `pipeline_defs/` · `skills/` | Quy trình agent và kỹ năng đạo diễn |
| `lib/` · `tools/` | Registry công cụ |
| `docs/screenshots/` | Ảnh chụp màn hình dùng trong README này |

## Yêu cầu (hãy đọc trước khi tự lưu trữ)

| | Có trong `docker-compose.studio.yml`? |
|:---|:---|
| Ứng dụng Studio (UI + API) và media worker | ✅ được build từ repo này |
| PostgreSQL 16 | ✅ đi kèm |
| Redis 7 (hàng đợi tác vụ media) | ✅ đi kèm |
| MinIO (lưu trữ đối tượng tương thích S3) | ✅ đi kèm (`drama-minio`, bucket được tạo tự động) |
| Khóa LLM văn bản | ❌ **bạn tự cung cấp** để tạo kịch bản/nội dung: DeepSeek, OpenAI, Claude, Gemini, Qwen, … |
| Tạo ảnh + video | ❌ **bạn tự cung cấp**: Volcengine Ark **Seedream** / **Seedance** (**trả phí**), hoặc ComfyUI của riêng bạn cho ảnh |
| TTS | Mặc định edge-tts (không cần khóa); tùy chọn endpoint giọng nói tương thích OpenAI |

Compose khởi động với **xác thực Demo cục bộ** (không cần API tài khoản bên ngoài) và MinIO nằm trong stack. Hãy thêm khóa mô hình vào `.env` hoặc *Cài đặt mô hình* khi bạn muốn tạo nội dung. Ghi đè cho bản được lưu trữ: **[docs/SELF_HOSTING.md](docs/SELF_HOSTING.md)** · [中文](docs/SELF_HOSTING_zh-CN.md).

Bản được lưu trữ sẵn có trang tín dụng / nạp tiền. Với bản tự lưu trữ, bạn trả tiền trực tiếp cho các nhà cung cấp mô hình.

## Bắt đầu nhanh

Các nút triển khai một chạm nằm ở **đầu README này** (Heroku / DigitalOcean). Chi tiết: [`docs/SELF_HOSTING.md`](docs/SELF_HOSTING.md#one-click-heroku--digitalocean).

### Docker Compose (cục bộ / VPS)

Docker — một lệnh (Postgres + Redis + MinIO + Studio):

```bash
cp studio/.env.example .env
docker compose -f docker-compose.studio.yml up --build
# open http://localhost:8787 → click Demo
# health: GET http://localhost:8787/api/health
# MinIO console: http://localhost:9001 (minioadmin / minioadmin)
```

Phát triển cục bộ:

```bash
cp studio/.env.example studio/.env
# fill in DATABASE_URL, MinIO (OSS_*), provider keys, then export them into your shell

cd studio/server && pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8787

cd studio && npm install && npm run dev   # http://127.0.0.1:5173, /api is proxied to 8787
```

Ghi chú về quy trình Agent / CLI: [`AGENT_GUIDE.md`](AGENT_GUIDE.md).

## Công nghệ sử dụng

Python · FastAPI · React · PostgreSQL · Redis · MinIO / S3 · Seedream · Seedance · edge-tts · FFmpeg · Docker / Coolify

## Giới thiệu

OpenMontage Drama Studio là sản phẩm độc lập của [@charliewwdev](https://github.com/charliewwdev).

Liên kết bạn bè: [LINUX DO](https://linux.do)

## Giấy phép

Được cấp phép theo **GNU AGPL-3.0**; xem [`LICENSE`](LICENSE).

Nếu bạn chạy một phiên bản đã chỉnh sửa như một dịch vụ mạng, AGPL-3.0 §13 yêu cầu bạn cung cấp mã nguồn của nó cho người dùng.
