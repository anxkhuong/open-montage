# Workstream 5: admin-console

Branch `saas/admin-console` (cắt từ `saas/auth-tenancy`). Chỉ hoạt động khi `STUDIO_SAAS_MODE=1`.

## Đã làm
- `studio/server/admin_console.py`: logic quản trị (người dùng, gói, tín dụng, tác vụ lỗi, khóa/mở tài khoản, audit log). Trả `(status, body)` như `tenancy`; lỗi có `errorKey` (khóa i18n).
- `studio/server/admin_routes.py`: `APIRouter` `/api/admin/*` (overview, users, users/{id}/disable|enable, orgs/{id}/plan, orgs/{id}/credits, jobs/failed, jobs/{id}/retry|cancel, audit).
- **Quyền admin nền tảng** = email nằm trong env `STUDIO_PLATFORM_ADMINS` (phân tách bằng dấu phẩy). Vai trò owner/admin của tổ chức KHÔNG cấp quyền này. Kiểm tra lại với store mỗi request (admin bị khóa mất quyền ngay).
- Khóa tài khoản đặt `disabled` + tăng `token_version` → phiên hiện có chết ngay; không thể khóa chính mình hay admin khác.
- Audit log append-only (bộ nhớ + file JSONL tùy chọn qua `STUDIO_AUDIT_LOG_PATH`); ghi mọi thao tác thay đổi kèm lý do. Điều chỉnh tín dụng bắt buộc có lý do, giới hạn `maxCreditAdjust`, không cho số dư âm.
- Cấu hình: `studio/config/admin.json` (danh sách gói, page size, hạn mức điều chỉnh) — dùng JSON riêng để không đụng `platform.yaml` (tránh xung đột với workstream billing).
- i18n: `studio/config/locales/admin.{zh,en,vi}.json` (đủ 3 ngôn ngữ, có test đồng bộ khóa). File riêng nên không sửa `en.json`/`zh.json`; `platform_config._load_locale_pack` chưa nạp các pack này.
- Test: `tests/studio/test_admin_console.py` (9 test).

## Phụ thuộc (chưa merge)
- **billing**: `CreditsProvider`/`PlanProvider` hiện là `MockBilling` trong bộ nhớ. Thay bằng `admin_console.set_providers(billing=...)`.
- **job-reliability**: `JobProvider` (`list_failed/retry/cancel`) hiện là `MockJobs`. Thay bằng `set_providers(jobs=...)`. Response có cờ `mocked`.
- **metering-quota**: chưa hiển thị usage.
- **auth-tenancy**: dùng thẳng `tenancy.get_store()`; `list_users`/`set_disabled` đọc `MemoryStore.users` hoặc SQL trực tiếp của `PgStore` (chưa chạy thử với Postgres).
- **app.py (file dùng chung, KHÔNG sửa)**: cần thêm hai dòng để mở route: `import admin_routes` và `app.include_router(admin_routes.router)`. Middleware xác thực hiện có đã đặt user vào `get_current_user()`; `/api/admin/` không nằm trong danh sách public nên cần đăng nhập.
- **platform_config**: nạp pack `admin.*.json` vào `messages` (hoặc gộp vào `en/zh.json`); bản `vi` chưa có file locale nào khác trong git.

## Chưa làm
- Giao diện React (trang Admin trong `studio/src`) — chỉ có API + chuỗi i18n.
- Audit log trên Postgres, phân trang theo cursor, xuất audit.
- Xem chi tiết/usage theo tenant, xóa tenant, ép đăng xuất hàng loạt, 2FA cho admin.
- Chưa có test tầng HTTP (môi trường thiếu fastapi).

## Kiểm thử
`pytest tests/studio/test_admin_console.py tests/studio/test_tenancy.py` (22 đạt).

## URL riêng và bảo mật truy cập
- Trang quản trị **không nằm trong menu** của app. Server chỉ phục vụ nó ở `STUDIO_ADMIN_PATH` (mặc định `/admin`; hãy đặt một đường dẫn khó đoán, ví dụ `/console-7f3a9c`). Các đường dẫn khác không chứa giao diện admin.
- Tài khoản phải có email trong `STUDIO_PLATFORM_ADMINS`; người khác đăng nhập vào URL này chỉ thấy "404".
- `STUDIO_ADMIN_ALLOWED_IPS` (tùy chọn, danh sách IP/CIDR cách nhau bằng dấu phẩy): ngoài danh sách thì cả trang và `/api/admin/*` trả 404. Sau reverse proxy cần `STUDIO_TRUST_PROXY=1`.
- Mọi lệnh admin vẫn được kiểm tra lại ở server ở từng request; URL riêng chỉ là lớp thêm, không thay thế kiểm tra quyền.

## Lưu media
`STUDIO_MEDIA_STORAGE=disk` lưu tệp media chỉ trên ổ đĩa (`PROJECTS_ROOT`), Postgres không giữ bản BYTEA. Bỏ biến này để quay lại hành vi cũ (MinIO nếu có, nếu không thì bản sao trong Postgres).

## Chức năng của bảng điều khiển (v2)
- **Tổng quan**: số người dùng, hoạt động 24h/7 ngày, đăng nhập thất bại, biểu đồ đăng ký và đăng nhập 30 ngày, phân bố gói, tác vụ đăng bài, hàng đợi.
- **Người dùng**: tìm kiếm, lọc (trạng thái / gói), sắp xếp, phân trang. Trang chi tiết: hồ sơ, workspace và thành viên, lịch sử đăng nhập (thời gian, IP, thiết bị, lý do thất bại), dự án, tài khoản mạng xã hội, thao tác quản trị đã làm trên người đó.
  Hành động: vô hiệu hóa / bật lại, đăng xuất mọi thiết bị, tạo liên kết đặt lại mật khẩu (hiện một lần), đặt lại 2FA, đánh dấu email đã xác minh, xóa mềm / khôi phục / xóa vĩnh viễn, **xem với tư cách người dùng**.
- **Xem với tư cách người dùng**: mở tab mới, phiên chỉ nằm trong tab đó (sessionStorage), hết hạn sau 30 phút, có thanh cảnh báo màu cam. Không đổi được mật khẩu/2FA/khóa API/mô hình/tài khoản mạng xã hội/thành viên/xóa tài khoản; thoát không làm người dùng bị đăng xuất. Không áp dụng cho quản trị viên khác. Mỗi lần dùng được ghi vào nhật ký quản trị và nhật ký đăng nhập của người đó.
- **Workspace**: gói (quyết định hạn mức khi bật `STUDIO_METERING_ENABLED=1`), sổ tín dụng và điều chỉnh có lý do, mức dùng, đổi vai trò thành viên.
- **Nhật ký đăng nhập & hoạt động**: đăng nhập (thành công/thất bại + lý do), đăng ký, đăng xuất, đổi mật khẩu, xem-với-tư-cách; lọc theo email/IP/sự kiện/kết quả. Lưu trong bảng `saas_login_events`.
- **Nhật ký quản trị**: mọi thao tác của admin, lưu bền trong `saas_admin_audit`.
- **Dự án**, **Tác vụ đăng bài** (thử lại / hủy), **Hệ thống** (Postgres, Redis, đĩa, cấu hình, danh sách admin).

## v3: hoạt động người dùng, xem video, giá gói, cài đặt

- **Nhật ký hoạt động** (`activity.py`, `activity_mw.py`, bảng `saas_activity`): ghi prompt/lệnh (LLM, kịch bản, storyboard, tạo media…), xóa dự án (kèm tên), thao tác không gian/thành viên, đăng bài, video/âm thanh được tạo. Quy tắc khai báo trong `studio/config/activity.json` (thêm một dòng = thêm một loại sự kiện). Khóa nhạy cảm bị che, văn bản dài bị cắt.
- **Không làm chậm DB**: ghi bất đồng bộ theo lô (hàng đợi giới hạn, đầy thì bỏ sự kiện thay vì chặn người dùng); bảng chia partition theo tháng, hết hạn lưu thì bỏ nguyên partition; đọc luôn có cửa sổ thời gian + phân trang keyset; bộ đếm tổng hợp theo ngày (`saas_activity_daily`) cho biểu đồ; chỉ mục dự án (`saas_project_index`) thay cho việc quét thư mục; danh sách người dùng/workspace phân trang bằng SQL; tổng đếm lớn hiển thị `10000+`.
- **Xem video của người dùng**: Dự án → chi tiết → danh sách tệp, phát bằng liên kết ký HMAC sống 10 phút (mỗi lần xem ghi vào nhật ký quản trị).
- **Cài đặt hệ thống** và **Gói & giá**: ghi đè `platform.yaml` lưu trong `saas_settings`, cache 10 giây, áp dụng cho mọi tiến trình. Thêm cài đặt mới = thêm một mục vào `studio/config/admin_settings.json`.
