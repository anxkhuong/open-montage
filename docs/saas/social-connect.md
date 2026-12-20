# Workstream 9: social-connect

> **Đã được thay thế một phần**: mô hình "kết nối theo workspace, chỉ owner/admin" ở dưới đã đổi thành "mỗi người dùng tự liên kết nhiều tài khoản của riêng mình" và đã có đăng video thật. Xem `docs/saas/social-publish.md`.

Branch `saas/social-connect` (tạo từ `saas/auth-tenancy`). Chỉ hoạt động khi `STUDIO_SAAS_MODE=1`.

## Đã làm
- `studio/server/social_connect.py`: OAuth 2.0 Authorization Code + **PKCE (S256)** + tham số **`state`** ngẫu nhiên dùng một lần (lưu phía server cùng verifier, tenant, user; TTL 10 phút) cho TikTok và YouTube. Kết nối theo **tenant + provider**; chỉ owner/admin được kết nối/ngắt, mọi thành viên xem được trạng thái. Callback kiểm lại người khởi tạo vẫn còn là owner/admin.
- Tự refresh: `get_access_token(tenant, provider)` (chỉ dùng phía server) refresh khi còn < 60 giây; Google không trả refresh token mới thì giữ token cũ; refresh bị từ chối -> trạng thái `needs_reauth` (UI hiện nút "Kết nối lại").
- Ngắt kết nối: gọi `revokeUrl` thu hồi access + refresh token (best effort), luôn xóa bản ghi cục bộ; trả `revoked: true/false`.
- `studio/server/token_vault.py`: mã hóa token khi lưu (encrypt-then-MAC bằng thư viện chuẩn, khóa từ `STUDIO_SECRETS_KEY`, AAD = tenant|provider|loại token nên chép ciphertext sang tenant khác sẽ không giải mã được).
- Token không bao giờ ra API: `public_view` dùng whitelist; log chỉ ghi provider + HTTP status, không ghi body.
- `SocialPublisher.publish(video, meta)` + `StubPublisher` (trả `not_implemented`).
- API: `GET /api/social/connections`, `POST /api/social/{provider}/authorize` (trả URL), `GET /api/social/callback/{provider}` (public, redirect về `/?nav=social&social=<kết quả>`), `DELETE /api/social/{provider}`.
- Cấu hình provider (endpoint, scope) trong `studio/config/platform.yaml` mục `socialConnect`; nav "社交账号". UI: `studio/src/components/platform/SocialConnectPage.jsx`; chuỗi `ui_social_*` trong `en.json`/`zh.json` (+ nhãn nav trong `platform.en.json`).
- Schema Postgres `social_connections`, `social_oauth_states` tự tạo trong `PgStore` (chưa chạy thử, thiếu psycopg2).

## Biến môi trường (chủ dự án điền)
`STUDIO_SECRETS_KEY` (bắt buộc, dùng chung với mã hóa BYOK), và với mỗi provider `SOCIAL_TIKTOK_*` / `SOCIAL_YOUTUBE_*`: `CLIENT_ID`, `CLIENT_SECRET`, `REDIRECT_URI` (= `<STUDIO_PUBLIC_URL>/api/social/callback/<provider>`). Thiếu biến nào thì provider hiện "chưa cấu hình".

## Phụ thuộc / việc chưa làm
- **ws6 (security-compliance)**: ĐÃ HỢP NHẤT trên `saas/integration`: `token_vault` giờ là adapter mỏng gọi `secret_crypto` (hỗ trợ xoay khóa).
- **vi**: repo chưa có `studio/config/locales/vi.json`; các khóa `ui_social_*` cần được thêm vào khi file `vi` được tạo (dùng lại bộ khóa en).
- `platform.yaml`, `app.py`, `App.jsx`, `icons.js`, locale là file dùng chung: có thể xung đột khi merge với workstream khác (chỉ thêm khối mới).
- PKCE TikTok: dùng challenge dạng hex theo tài liệu TikTok — chủ dự án kiểm tra lại với app thật. Chưa lấy tên tài khoản (YouTube cần gọi thêm API); TikTok lưu `open_id`.
- `get_access_token` chưa được gọi bởi publisher thật; chưa có đăng bài, chưa có test tầng HTTP (thiếu fastapi), `PgStore` chưa chạy thử; state pending dùng chung qua store nên chạy được nhiều replica khi có Postgres.
- Kết nối ở mức tenant (không theo từng user).

## Kiểm thử
`python -m pytest tests/studio/test_social_connect.py` (hoặc chạy trực tiếp các hàm `test_*`; không cần pytest/fastapi). Dùng `MockIdp` thay OAuth thật. Phủ: mã hóa + ràng buộc AAD, luồng kết nối, state dùng một lần/hết hạn/bị từ chối, **refresh** (giữ refresh token, không refresh thừa, thất bại -> `needs_reauth`), **thu hồi** (cả access và refresh token bị gửi tới revoke, bản ghi bị xóa), cô lập tenant + vai trò, token không lộ trong API/log, publisher là stub.
