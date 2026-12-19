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
