# Lộ trình phát triển OpenMontage Drama Studio thành sản phẩm SaaS

Mục tiêu: biến studio tự lưu trữ (BYOK, xác thực demo) thành dịch vụ SaaS nhiều người dùng, có thanh toán, hạn mức và vận hành ổn định.

## Quy tắc chung cho mọi agent
- Mỗi workstream làm trên **branch riêng** (`saas/<tên>`), dùng git worktree; **không push, không merge, không mở PR**.
- Không gọi API trả phí thật (Seedream/Seedance/LLM/cổng thanh toán); dùng mock. **Tích hợp model AI thật và thanh toán thật do chủ dự án bổ sung sau** — chỉ giữ lại các interface/điểm cắm.
- Không dùng thông tin đăng nhập OAuth thật; chủ dự án sẽ tự đăng ký app TikTok/Google và điền khóa.
- Không hardcode danh sách/copy/model trong `studio/` — dùng `studio/config/platform.yaml` (xem `.cursor/rules/studio-no-hardcode.mdc`).
- Mọi chuỗi giao diện mới phải có đủ `zh`, `en`, `vi` (`studio/config/locales/`).
- Mỗi workstream kết thúc bằng: commit trên branch, kèm file `docs/saas/<tên>.md` ghi lại đã làm gì, chưa làm gì, cách kiểm thử.
- Hai workstream không được sửa cùng một file; nếu cần, ghi vào mục "phụ thuộc" thay vì sửa.

## Workstreams

| # | Tên | Phạm vi | Tiêu chí hoàn thành |
|:-:|:---|:---|:---|
| 1 | `auth-tenancy` | **ĐÃ VIẾT BẢN ĐẦU** trên branch `saas/auth-tenancy` (worktree `../OpenMontage-charlie-auth-tenancy`, xem `docs/saas/auth-tenancy.md` trên branch đó). **Lúc 3h10 KHÔNG viết lại — chỉ phản biện và vá lỗi**. Tài khoản thật (email + OAuth), tổ chức/workspace, vai trò (owner/member), thay thế xác thực demo ở chế độ SaaS, cô lập dữ liệu theo tenant | Migration + API + test cô lập dữ liệu giữa hai tenant |
| 2 | `billing` | **HOÃN tích hợp thanh toán thật (chủ dự án sẽ bổ sung sau).** Chỉ làm khung: định nghĩa gói (Free/Pro/Team) trong `platform.yaml`, sổ cái tín dụng, interface `PaymentProvider` với bản stub/mock, không tích hợp Stripe hay cổng nào | Sổ cái cân bằng, interface rõ ràng để cắm cổng thanh toán sau, test với stub |
| 3 | `metering-quota` | Đo lường sử dụng theo tenant (token, ảnh, giây video), hạn mức theo gói, mở rộng cơ chế quota hằng ngày hiện có | Chặn khi vượt hạn mức, hiển thị trong trang Mức sử dụng |
| 4 | `job-reliability` | Hàng đợi media: retry, idempotency, dead-letter, hủy tác vụ, giới hạn đồng thời theo tenant | Test chịu lỗi worker, không tạo job trùng |
| 5 | `admin-console` | Trang quản trị: người dùng, gói, tín dụng, tác vụ lỗi, khóa/mở tài khoản, audit log | Chỉ admin truy cập được, có audit log |
| 6 | `security-compliance` | Mã hóa khóa BYOK khi lưu, rate limit, CSRF/CORS, xuất và xóa dữ liệu người dùng, trang điều khoản/quyền riêng tư | Checklist bảo mật đạt, test xóa dữ liệu |
| 7 | `onboarding-growth` | Landing + bảng giá, onboarding lần đầu, email giao dịch (mẫu, chưa gửi thật), chương trình giới thiệu gắn với gói | Luồng đăng ký → dự án đầu tiên < 3 phút trên bản demo |
| 9 | `social-connect` | Cho user kết nối tài khoản **TikTok** và **YouTube** qua OAuth 2.0 (PKCE, tham số `state`): luồng authorize/callback, lưu access/refresh token **mã hóa** theo tenant, tự refresh token, ngắt kết nối + thu hồi token, trang "Kết nối mạng xã hội" trong UI, interface `SocialPublisher` (hàm `publish(video, meta)` chỉ là stub) để sau này mở rộng tự động đăng bài. Client ID/secret đọc từ biến môi trường (chủ dự án tự điền), không hardcode | Kết nối/ngắt kết nối chạy được với OAuth mock, token không bao giờ lộ ra API/log, test refresh và thu hồi |
| 8 | `ops-observability` | CI, build image, migration có phiên bản, backup Postgres/MinIO, dashboard SigNoz/OTEL mở rộng, health/readiness, hướng dẫn triển khai SaaS | `docs/saas/ops.md` + pipeline CI chạy xanh cục bộ |

## Workstream 1: chế độ PHẢN BIỆN (không viết lại)
Agent phản biện làm việc trên branch `saas/auth-tenancy` (checkout worktree của branch đó), đọc `docs/saas/auth-tenancy.md` mục "Lỗ hổng / việc chưa làm", rồi: (a) kiểm chứng từng điểm, thử tấn công cô lập tenant bằng test; (b) chỉ ra lỗi mới; (c) vá những lỗi nhỏ-vừa bằng commit riêng, lỗi lớn (ví dụ media công khai) thì ghi đề xuất rõ ràng; (d) ghi kết quả vào `docs/saas/auth-tenancy-review.md`. Không viết lại kiến trúc, không xóa test hiện có.

## Thứ tự đề xuất
1 → (2, 3 song song) → 4 → (5, 6) → 9 (cần 6 cho mã hóa token) → (7, 8). Workstream 1 là nền tảng; các workstream sau ghi rõ phụ thuộc nếu chưa có.

## Việc chủ dự án cần làm thủ công (ngoài phạm vi agent)
- Đăng ký app trên TikTok for Developers (Login Kit + Content Posting API; đăng bài công khai cần app được duyệt/audit) và Google Cloud (YouTube Data API, scope `youtube.upload`; cần xác minh OAuth consent screen và có thể phải qua audit quota).
- Điền client ID/secret và redirect URI vào biến môi trường; soạn chính sách quyền riêng tư vì app xin quyền truy cập tài khoản người dùng.
- Sau này: tích hợp model AI thật, cổng thanh toán, và triển khai `SocialPublisher.publish`.
