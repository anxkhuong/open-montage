# Workstream 6: security-compliance

Branch `saas/security-compliance`. No paid APIs, no push/PR.

## Đã làm
| Hạng mục | File |
|:--|:--|
| Mã hóa BYOK khi lưu (AES-256-GCM nếu có `cryptography`, fallback stdlib HMAC-CTR + encrypt-then-MAC; AAD/context; xoay khóa) | `studio/server/secret_crypto.py` |
| Móc vào kho khóa (giải mã khi đọc, mã hóa khi ghi disk + Postgres) | `settings_store.py` (5 dòng, đánh dấu `security-compliance`) |
| Rate limit cửa sổ trượt, luật trong config | `rate_limit.py`, `config/security.yaml` |
| CSRF (kiểm Origin/Referer khi có cookie), CORS không cho `*` + credentials, security headers | `security_middleware.py` |
| Xuất dữ liệu (ZIP: project, media, credits; KHÔNG có giá trị khóa) và xóa dữ liệu theo kiểu XÓA MỀM (ẩn ngay, thu hồi phiên, xóa vĩnh viễn sau `privacy.retentionDays`=30 ngày; đăng nhập lại hoặc admin khôi phục trong thời hạn đó; `purge_due` chạy lúc khởi động và qua `/api/admin/privacy/purge`), audit log băm uid | `privacy_data.py`, `privacy_routes.py` |
| Điều khoản / quyền riêng tư zh/en/vi (`GET /api/legal/{terms,privacy}?locale=`) | `config/locales/security.{zh,en,vi}.json` |
| UI: trang pháp lý + panel xuất/xóa | `src/components/platform/PrivacyData.jsx` |
| Test | `tests/studio/test_security_compliance.py` (20 test, gồm xóa dữ liệu cô lập giữa 2 user) |

## Cấu hình (môi trường)
- `STUDIO_SECRETS_KEY` (>=16 ký tự, bắt buộc để bật mã hóa; sinh bằng `openssl rand -base64 32`). Không đặt thì chạy chế độ cũ (plaintext), `is_configured()` = False.
- `STUDIO_SECRETS_KEY_PREVIOUS` (danh sách khóa cũ, phân tách bằng dấu phẩy) để xoay khóa; giá trị cũ được mã hóa lại ở lần lưu kế tiếp. Mất khóa = mất các khóa đã lưu (người dùng nhập lại).
- `STUDIO_TRUST_PROXY=1` chỉ khi sau reverse proxy tin cậy. `STUDIO_CORS_ORIGINS` / `STUDIO_PUBLIC_URL` nên đặt rõ (không `*`).

## Dùng lại cho workstream 9 (token OAuth)
```python
from secret_crypto import encrypt_text, decrypt_text, redact
blob = encrypt_text(access_token, f"oauth:tiktok:{tenant_id}", require=True)  # lưu blob
token = decrypt_text(blob, f"oauth:tiktok:{tenant_id}")                        # context phải khớp
```
Dùng `redact()` khi log. Context gắn với tenant+provider nên blob không dùng lại chéo.

## Checklist bảo mật
- [x] Khóa BYOK mã hóa khi lưu (disk + PG), khóa mã hóa chỉ từ env
- [x] Bản rõ cũ vẫn đọc được, tự mã hóa khi lưu lại (migration lười)
- [x] Rate limit auth/privacy/keys/ghi/đọc, 429 + Retry-After, thông báo zh/en/vi
- [x] CORS không wildcard + credentials; `allow_headers` thu hẹp
- [x] CSRF: chặn cross-origin mutate có cookie (xác thực hiện tại là Bearer nên rủi ro thấp)
- [x] Headers: nosniff, X-Frame-Options, Referrer-Policy, Permissions-Policy, HSTS (https)
- [x] Xuất không chứa giá trị khóa; xóa cần đăng nhập + xác nhận `DELETE`; test cô lập user
## Sửa file dùng chung (tối thiểu)
- `studio/server/app.py`: import 2 dòng, `cors_kwargs`, `install_security` + `include_router`, thêm `/api/legal/` vào `AUTH_PUBLIC_PREFIXES`.
- `studio/server/settings_store.py`: 5 dòng mã hóa/giải mã.
- `studio/server/requirements.txt`: thêm `cryptography`.

## Chưa làm / phụ thuộc
- **Gắn UI**: `PrivacyData.jsx` chưa được mount (`App.jsx`/router thuộc file dùng chung): route công khai `/terms`, `/privacy` (`doc="terms"|"privacy"`) và panel `doc="account"` trong Settings; thêm link chân trang. Chuỗi UI hiện lấy từ API, chưa gộp vào `zh.json/en.json` (hai bundle này chưa có `vi`; workstream i18n cần thêm `vi.json`).
- **workstream 1 (auth-tenancy)**: xóa/xuất hiện khóa theo `ownerId` + `.users/<uid>`. Khi có tenant/workspace cần mở rộng `owned_project_ids`/`kv_keys_for_user` theo tenant, xóa bản ghi tài khoản/phiên, và gọi xóa tài khoản trong auth. Rate limit hiện khóa theo hash token/IP; có thể đổi sang user/tenant id.
- Rate limit ở bộ nhớ từng worker (nhiều worker => giới hạn nhân lên); thay `SlidingWindowLimiter.hit` bằng Redis khi triển khai nhiều instance.
- `github_star_binds`, usage events (không gắn user id) và quota theo IP chưa được xóa/xuất theo user.
- Bản sao lưu Postgres/MinIO không bị xóa ngay (hết hạn theo vòng luân chuyển, đã nêu trong chính sách). Media đã offload MinIO chưa được xóa khỏi bucket (`object_store` cần hàm xóa theo project).
- Văn bản pháp lý là mẫu, cần luật sư duyệt.
- Mã hóa không áp dụng cho `.studio_secrets.json` ở bước `pg_backend._merge_secret_dicts` (hợp nhất bản thô, vẫn giữ nguyên dạng đã mã hóa).

## Kiểm thử
```
pip install pytest fastapi httpx pyyaml python-multipart cryptography
python -m pytest tests/studio/test_security_compliance.py -q
```
(Fallback HMAC được test riêng bằng cách vô hiệu AESGCM.)
