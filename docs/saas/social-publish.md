# Đăng video lên TikTok / YouTube (mỗi người dùng tự liên kết tài khoản của mình)

Chỉ hoạt động khi `STUDIO_SAAS_MODE=1`. Code: `studio/server/social_connect.py` (OAuth), `social_providers.py` (TikTok/YouTube API),
`social_publish.py` (hàng đợi + thông báo), `video_events.py` (móc "video xuất xong"), giao diện `SocialConnectPage.jsx`
(menu "Tài khoản mạng xã hội"), migration `studio/migrations/0005_social_publish.sql`.

## Mô hình
- **Mỗi người dùng liên kết tài khoản của chính họ, không giới hạn số lượng** (nhiều kênh YouTube, nhiều tài khoản TikTok).
  Tài khoản thuộc về một user trong một workspace; **người khác trong cùng workspace (kể cả owner) không thấy và không dùng được**.
  Viewer chỉ đọc nên không liên kết được.
- Đăng bằng tay (`POST /api/social/publish`) hoặc **tự động**: bật "Tự động đăng khi xuất video xong" ở từng tài khoản; khi
  render ra video cuối, hệ thống đăng lên các tài khoản **của chủ dự án** đã bật (quyền riêng tư mặc định "riêng tư" cho an toàn).
- Hàng đợi chạy nền (thread worker, nhiều replica dùng `FOR UPDATE SKIP LOCKED` + lease). Chống đăng trùng: cùng (tài khoản, dự án, file) không đăng hai lần
  trừ khi bấm thử lại. Lỗi tạm thời (5xx, mạng) tự thử lại tối đa 3 lần; vi phạm chính sách / hết hạn ủy quyền / media sai **không** thử lại.
- **Báo lỗi đúng người**: mỗi job lỗi tạo thông báo trong app (và email nếu bạn gắn `social_publish.set_mailer`) chỉ cho người sở hữu tài khoản.
  Lỗi chia nhóm `policy | auth | quota | media | config | transient | unknown` kèm mã gốc của nền tảng (vd `copyright`, `spam_risk_user_banned_from_posting`).
- Ủy quyền hết hạn (refresh bị từ chối) → tài khoản chuyển `needs_reauth`, UI hiện nút "Kết nối lại".

## API
`GET /api/social/accounts` · `POST /api/social/{provider}/authorize` · `GET /api/social/callback/{provider}` (public) ·
`PATCH|DELETE /api/social/accounts/{id}` · `POST /api/social/publish` · `GET /api/social/jobs` · `POST /api/social/jobs/{id}/retry|cancel` ·
`GET /api/social/notifications` · `POST /api/social/notifications/read`.

## Việc của bạn: đăng ký app
Biến môi trường (xem thêm `docs/SELF_HOSTING_vi.md`): `STUDIO_SECRETS_KEY`, `STUDIO_PUBLIC_URL`, và với mỗi nền tảng
`SOCIAL_TIKTOK_CLIENT_ID|CLIENT_SECRET|REDIRECT_URI`, `SOCIAL_YOUTUBE_CLIENT_ID|CLIENT_SECRET|REDIRECT_URI`.
Redirect URI (phải HTTPS, khớp tuyệt đối): `<STUDIO_PUBLIC_URL>/api/social/callback/tiktok` và `.../youtube`.

### TikTok (developers.tiktok.com → Manage apps)
1. Thêm sản phẩm **Login Kit** và **Content Posting API**; điền Redirect URI ở trên.
2. Scope cần: `user.info.basic`, `video.publish` (đăng thẳng) và `video.upload` (gửi vào hộp nháp, dùng khi tài khoản không cấp `video.publish`).
3. Ứng dụng **chưa được TikTok duyệt (audit)** chỉ đăng được ở chế độ riêng tư (`SELF_ONLY`); app tự hạ quyền riêng tư và báo "nền tảng giới hạn chế độ hiển thị". Cần nộp audit để đăng công khai.
4. Trong lúc chưa duyệt, thêm tài khoản thử vào **Sandbox/Target users**.
5. Ghi chú kỹ thuật cần kiểm với app thật: tham số `disable_auto_auth=1` (để chọn tài khoản khác), PKCE dạng hex, endpoint revoke.

### YouTube / Google (console.cloud.google.com)
1. Bật **YouTube Data API v3**; tạo **OAuth client ID** loại *Web application*, thêm Redirect URI ở trên.
2. **OAuth consent screen**: scope `.../auth/youtube.upload` và `.../auth/youtube.readonly` (đọc id/tên kênh để phân biệt các tài khoản). Ở chế độ *Testing*, refresh token hết hạn sau 7 ngày và chỉ user thử dùng được: cần gửi xác minh để dùng thật.
3. Mỗi lần `videos.insert` tốn khoảng 1.600 đơn vị trong hạn mức mặc định 10.000/ngày của **cả project** (kiểm tra bảng quota hiện hành; xin tăng hạn mức khi nhiều người dùng). Quota hết → lỗi `quota` báo cho người dùng.
4. Dự án API chưa qua **API audit** thì video đăng lên có thể bị khóa ở chế độ riêng tư bởi YouTube.
5. Nếu tài khoản Google chưa có kênh YouTube, kết nối báo `no_youtube_channel`.

## Kiểm thử và giới hạn
- `tests/studio/test_social_connect.py` (OAuth, nhiều tài khoản, cô lập, refresh, thu hồi) và `tests/studio/test_social_publish.py` (mạng giả TikTok/YouTube:
  thành công, vi phạm bản quyền, hết quota, hết ủy quyền, thử lại tạm thời, điều chỉnh quyền riêng tư TikTok, inbox, tự đăng, trùng lặp, cô lập người dùng). **Không có lệnh gọi mạng thật nào.**
- **Chưa chạy với API thật** (cần app đã đăng ký): định dạng phản hồi/mã lỗi bám theo tài liệu công khai, hãy thử một video ngắn riêng tư cho từng nền tảng trước khi mở cho khách.
- Upload đọc cả file từ đĩa theo từng chunk; video đã xóa khỏi đĩa nhưng còn trong Postgres sẽ được nạp lại (`ensure_media`).
- Chưa có: đăng ảnh/carousel, lên lịch giờ đăng, chọn thumbnail/playlist/danh mục YouTube (mặc định danh mục 22), email thật (mailer mặc định không gửi gì).
