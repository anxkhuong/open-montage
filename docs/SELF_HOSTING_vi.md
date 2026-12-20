# Tự lưu trữ mà không cần tài khoản DTok

Bản demo trực tiếp tại [openmontage.dtok.io](https://openmontage.dtok.io/) dùng đăng nhập tài khoản DTok và MinIO do DTok lưu trữ. **Bạn không cần tài khoản DTok để tự chạy Drama Studio.** Trang này mô tả con đường độc lập: xác thực demo cục bộ, lưu trữ đối tượng của riêng bạn và các endpoint mô hình của riêng bạn.

Liên quan: [`studio/.env.example`](../studio/.env.example) · [`docker-compose.studio.yml`](../docker-compose.studio.yml) · Ghi chú Coolify/bản lưu trữ trong [`studio/DEPLOY.md`](../studio/DEPLOY.md).

Các bản ngôn ngữ khác: [English](SELF_HOSTING.md) · [中文](SELF_HOSTING_zh-CN.md)

---

## Những gì có sẵn trong Compose và những gì bạn phải tự mang

| Thành phần | Có trong `docker-compose.studio.yml`? | Ghi chú |
|:---|:---|:---|
| Studio UI + API + media worker | Có | Được build từ repo này |
| PostgreSQL 16 | Có | Dự án / khóa bí mật / siêu dữ liệu |
| Redis 7 | Có | Hàng đợi tác vụ media |
| MinIO (lưu trữ đối tượng tương thích S3) | **Có (đi kèm)** | Dịch vụ `drama-minio` + `drama-minio-init` (bucket được tạo tự động). Ghi đè `MINIO_*` nếu dùng S3 bên ngoài / được lưu trữ. |
| Dịch vụ tài khoản / đăng nhập | **Không cần DTok** | Dùng **xác thực demo cục bộ** (có sẵn), hoặc trỏ `API_BASE_URL` đến API tài khoản tương thích của riêng bạn |
| LLM văn bản | Bạn tự cung cấp | Bất kỳ khóa nào tương thích OpenAI (DeepSeek, OpenAI, Qwen, …) |
| Tạo ảnh | Bạn tự cung cấp | **Seedream** qua Volcengine Ark (**trả phí**), **hoặc** máy chủ ComfyUI của riêng bạn |
| Cảnh quay video | Bạn tự cung cấp | **Seedance** qua Volcengine Ark (**API bên thứ ba trả phí**) |
| Giọng nói (TTS) | Đường dẫn cục bộ mặc định | **edge-tts** không cần khóa; tùy chọn giọng nói tương thích OpenAI |

Các tính năng bổ sung của bản lưu trữ (tín dụng / nạp tiền, Google Sign-In của DTok, giới thiệu bạn bè) dành cho bản demo công khai. Với bản tự lưu trữ, bạn trả tiền trực tiếp cho các nhà cung cấp mô hình.

---

## Quy trình độc lập tối thiểu (không cần DTok)

### 1. Biến môi trường cho xác thực demo cục bộ + lưu trữ của bạn + khóa của bạn

```bash
cp studio/.env.example .env
```

Hãy đặt ít nhất các biến sau:

```bash
# Public URL of THIS deployment (not openmontage.dtok.io)
STUDIO_PUBLIC_URL=http://localhost:8787

# Auth: local demo session — does NOT call DTok
STUDIO_AUTH_REQUIRED=true
STUDIO_DEMO_ENABLED=true
STUDIO_DEMO_AUTO_ENTER=false
# Optional but recommended outside a throwaway laptop:
# STUDIO_DEMO_SECRET=replace-with-a-long-random-string

# Leave password/Google on DTok unused. Demo login is enough for a private studio.
# If you must hide Google on the login page:
STUDIO_GOOGLE_ENABLED=false

# Do NOT rely on the sample API_BASE_URL for standalone use.
# Password / register / Google still proxy to whatever API_BASE_URL is set
# (shipped default is the DTok account API). With demo auth you never need that path.
# API_BASE_URL=

# Object storage: Compose defaults point at in-stack drama-minio.
# Override only when using external MinIO / S3:
# MINIO_ENDPOINT=https://minio-api.example.com
# MINIO_ACCESS_KEY=...
# MINIO_SECRET_KEY=...
# MINIO_BUCKET=openmontage
# MINIO_PUBLIC_BASE=https://minio-api.example.com

# Text LLM (pick one family you have a key for)
DEEPSEEK_API_KEY=sk-...
# or OPENAI_API_KEY=... / LLM_PROVIDER=... etc.

# Video shots (paid) — Volcengine Ark Seedance
VOLCENGINE_API_KEY=...   # or ARK_API_KEY

# Images: Seedream (paid, same Ark key) and/or your ComfyUI
# SEEDREAM_MODEL=...
# COMFYUI_SERVER_URL=https://your-comfy-host
```

Postgres / Redis: hãy giữ nguyên mặc định của Compose (`drama-db`, `drama-redis`) trừ khi bạn đã có sẵn dịch vụ riêng.

### 2. Lưu trữ đối tượng

**Mặc định:** `docker compose … up --build` khởi động `drama-minio` và tạo bucket `openmontage`. Bảng điều khiển: http://localhost:9001 (`minioadmin` / `minioadmin`). Studio giao tiếp với `http://drama-minio:9000` bên trong mạng; trình duyệt dùng `MINIO_PUBLIC_BASE` (mặc định `http://127.0.0.1:9000`).

**S3 bên ngoài / MinIO được lưu trữ:** hãy đặt `MINIO_ENDPOINT`, các khóa, bucket và `MINIO_PUBLIC_BASE` (hoặc `OSS_*`). Container MinIO đi kèm có thể để không dùng, hoặc xóa/dừng nó trong compose ghi đè của bạn.

Kiểm tra sức khỏe: `GET /api/health` báo cáo khả năng truy cập kho đối tượng.

### 3. Khởi động

```bash
cp studio/.env.example .env
docker compose -f docker-compose.studio.yml up --build
# UI: http://localhost:8787 → Demo
# Health: GET /api/health
# MinIO console: http://localhost:9001
```

### 4. Đăng nhập mà không cần DTok

1. Mở URL của studio.
2. Ở màn hình xác thực, dùng **Demo** (một cú nhấp), hoặc tên người dùng/mật khẩu demo hiển thị trong cấu hình UI (mặc định là `demo` / `demo` khi bật điền sẵn).
3. Thao tác đó gọi `POST /api/auth/demo` và cấp một token `omdemo.*` cục bộ (`studio/server/demo_auth.py`). **Không gọi đến `api-app.dtok.io`.**
4. Cấu hình khóa mô hình trong **Cài đặt mô hình** (theo từng tài khoản / BYOK) nếu bạn chưa đặt chúng trong `.env`.

Đăng nhập bằng mật khẩu, đăng ký, mã điện thoại và Google Sign-In vẫn đi qua `API_BASE_URL` (`studio/server/auth_proxy.py`). Với bản tự lưu trữ riêng tư, hãy để nguyên các phần đó, hoặc trỏ `API_BASE_URL` đến một API tài khoản do bạn kiểm soát có cùng các route.

`STUDIO_AUTH_REQUIRED=false` tắt cổng đăng nhập (xem và chỉnh sửa mà không cần phiên). Hãy ưu tiên xác thực demo khi bạn muốn có ranh giới khóa bí mật/dự án theo từng người dùng mà không cần DTok.

---

## Giai đoạn nào cần API bên ngoài trả phí

| Giai đoạn | Chạy cục bộ / trên stack của bạn | Cần API bên thứ ba trả phí? |
|:---|:---|:---|
| 1 Kịch bản (剧本) | Studio + endpoint LLM của bạn | Chỉ khi LLM bạn chọn là loại trả phí (BYOK) |
| 2 Nhân vật (角色) | Studio + lưu trữ | **Seedream** (Volcengine Ark, trả phí) **hoặc** **ComfyUI** của riêng bạn |
| 3 Bối cảnh (场景) | giống nhân vật | giống nhân vật |
| 4 Đạo cụ (道具) | giống nhân vật | giống nhân vật |
| 5 Phân cảnh & cảnh quay (分镜) | Tách cảnh quay bằng LLM cục bộ qua LLM của bạn; video cảnh quay qua nhà cung cấp | **Seedance** qua Volcengine Ark — **API bên thứ ba trả phí** (khóa của riêng bạn) |
| 6 Lồng tiếng (配音) | Mặc định **edge-tts** | edge-tts không cần khóa; tùy chọn giọng nói tương thích OpenAI trả phí |
| 7 Biên tập (剪辑) | Xuất bằng FFmpeg trong studio/worker | Không cần API tạo nội dung |

Tóm tắt: một đường đi “ý tưởng → clip hoàn chỉnh” đầy đủ trên bản tự lưu trữ cần **(a)** khóa LLM, **(b)** đường tạo ảnh (Seedream **hoặc** ComfyUI), và **(c)** Seedance cho các cảnh quay video, trừ khi bạn chỉ dừng ở ảnh tĩnh/kịch bản. TTS có thể giữ nguyên edge-tts.

---

## Các chế độ xác thực (tra cứu nhanh)

| Chế độ | Biến môi trường | Có giao tiếp với DTok? |
|:---|:---|:---|
| Demo cục bộ (khuyến nghị cho bản độc lập) | `STUDIO_DEMO_ENABLED=true`, dùng thông tin đăng nhập Demo / demo | Không |
| Tài khoản DTok được lưu trữ (demo công khai) | `API_BASE_URL=https://api-app.dtok.io/api/v1`, mật khẩu/Google | Có |
| API tài khoản của riêng bạn | `API_BASE_URL=https://your-api/...` triển khai cùng cấu trúc `/auth/*` | Không (API của bạn) |
| Mở cổng | `STUDIO_AUTH_REQUIRED=false` | Không |

Gợi ý về cài đặt: `studio/server/demo_auth.py`, `studio/server/auth_proxy.py`, `POST /api/auth/demo` trong `studio/server/app.py`.

---

## Endpoint mô hình do chủ sở hữu kiểm soát

Được cấu hình qua biến môi trường và/hoặc **Cài đặt mô hình** trong UI:

- **Văn bản:** Ưu tiên các gói miễn phí trước — **NVIDIA NIM**, **Groq**, **Gemini**, Cloudflare Workers AI — rồi mới đến DeepSeek / OpenAI / Claude / Qwen / gpuhome / v.v. Xem [`FREE_GPU.md`](FREE_GPU.md).
- **Ảnh:** **NVIDIA NIM FLUX** miễn phí (`NVIDIA_API_KEY`), tùy chọn HF Inference; hoặc Seedream trả phí / ComfyUI thuê.
- **Video:** Volcengine Ark **Seedance** (`VOLCENGINE_API_KEY` / `ARK_API_KEY`).
- **Giọng nói:** mặc định edge-tts; tùy chọn khóa TTS tương thích OpenAI.

Khi tự lưu trữ, không bắt buộc phải dùng tín dụng tính phí của DTok.

---

## Một chạm: Heroku / DigitalOcean

Các huy hiệu trong README triển khai từ repo GitHub công khai:

| Nền tảng | Manifest | Cung cấp |
|:---|:---|:---|
| [Triển khai lên Heroku](https://www.heroku.com/deploy?template=https://github.com/charliewwdev/OpenMontage) | `app.json` + `heroku.yml` + `Dockerfile` ở thư mục gốc | Container web + Postgres + Redis |
| [Triển khai lên DigitalOcean](https://cloud.digitalocean.com/apps/new?repo=https://github.com/charliewwdev/OpenMontage/tree/main) | `.do/deploy.template.yaml` + `Dockerfile` ở thư mục gốc | Dịch vụ App Platform + Dev Postgres |

Ghi chú:

- **Xác thực demo** được bật theo mặc định (`STUDIO_DEMO_ENABLED=true`, `STUDIO_REQUIRE_GITHUB_STAR=0`). Hãy mở ứng dụng và nhấn **Demo**.
- **Khóa mô hình** là tùy chọn khi tạo — hãy dán chúng vào biểu mẫu của nền tảng hoặc sau đó trong *Cài đặt mô hình*.
- Nút **DigitalOcean** chỉ cho phép một Dev Database; Redis bị bỏ qua và hàng đợi media chuyển sang dùng nhóm tiến trình trong cùng process. Hãy thêm Redis được quản lý sau nếu bạn cần worker nhiều bản sao.
- **MinIO** không đi kèm trên PaaS — media có thể nằm trong Postgres / đĩa tạm thời khi dùng thử; hãy gắn lưu trữ tương thích S3 (`MINIO_*`) cho môi trường production.
- Sau khi triển khai Heroku, hãy đặt `STUDIO_PUBLIC_URL=https://YOURAPP.herokuapp.com` nếu liên kết/CORS có vẻ sai. DigitalOcean gắn `${APP_URL}` trong template.
- Coolify / Compose vẫn là đường đi full-stack (Postgres + Redis + MinIO). Hãy giữ `Dockerfile` ở thư mục gốc và `studio/Dockerfile` giống hệt nhau khi chỉnh sửa các lớp image.

---

## Danh sách kiểm tra trước khi bạn gọi nó là “tự lưu trữ hoàn toàn”

- [ ] `STUDIO_PUBLIC_URL` là host của bạn, không phải `openmontage.dtok.io`
- [ ] Đăng nhập hoạt động qua **Demo** (hoặc `API_BASE_URL` của riêng bạn), mà không cần tạo tài khoản DTok
- [ ] Lưu trữ đối tượng ổn: MinIO đi kèm (mặc định) hoặc `MINIO_*` / `OSS_*` của riêng bạn (không phải `minio-api.dtok.io` trừ khi bạn chủ ý)
- [ ] Đã đặt khóa LLM; đã đặt đường tạo ảnh (Seedream hoặc ComfyUI); đã đặt khóa Seedance nếu bạn cần cảnh quay video
- [ ] `GET /api/health` cho thấy Postgres + lưu trữ đối tượng đều ổn
