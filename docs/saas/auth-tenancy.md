# Workstream 1: auth-tenancy

Branch `saas/auth-tenancy`. Bật bằng `STUDIO_SAAS_MODE=1` + `STUDIO_SAAS_SECRET=<chuỗi ngẫu nhiên dài>` (thiếu secret thì server từ chối ký token). Khi tắt cờ, demo/DTok hoạt động như cũ.

## Đã làm
- `studio/server/tenancy.py` (mới): user (email + scrypt), tổ chức = tenant, membership với vai trò `owner|admin|member|viewer`, lời mời dùng một lần (chỉ lưu hash SHA-256, hết hạn 7 ngày), token HMAC `omsaas.` mang `uid`/`tid`/`ver`.
- Mỗi request đều đọc lại user + membership từ store, nên xóa thành viên, hạ vai trò, đổi mật khẩu, đăng xuất có hiệu lực ngay (`token_version`).
- Khóa tài khoản sau 5 lần sai trong 15 phút; đăng nhập luôn chạy một lần hash để không lộ email có tồn tại hay không.
- Không thể xóa/hạ owner cuối cùng; admin không mời được admin, không đụng được owner.
- `store.py`: dự án mới gắn `tenantId` theo workspace đang hoạt động; `list_items` lọc theo tenant cho user SaaS.
- `app.py`: route `/api/saas/*` (register, login, password, orgs, orgs/switch, members, invites, invites/accept); `_assert_project_access` áp quy tắc tenant (khác tenant → 404, viewer chỉ đọc); `/api/auth/me|logout` hiểu token SaaS.
- Schema Postgres (`saas_users/orgs/members/invites`) tự tạo khi khởi động `PgStore`.
- Test: `tests/studio/test_tenancy.py` (13 test, gồm cô lập danh sách dự án giữa hai tenant).

## Cách kiểm thử
`pytest tests/studio/test_tenancy.py` (cần pytest; test chỉ dùng thư viện chuẩn + MemoryStore). Đã chạy tay 13/13 đạt, trong quá trình đó bắt được 1 lỗi parse token và đã sửa.

## Lỗ hổng / việc chưa làm — người phản biện hãy soi kỹ
1. **`/api/media/` là public** (`AUTH_PUBLIC_PREFIXES`, vì `<img>/<video>` không gửi Bearer). Ai biết/đoán được `project_id` (slug từ tiêu đề) đều tải được media của tenant khác. **Chưa vá — đây là lỗi cô lập nghiêm trọng nhất.** Hướng sửa: URL ký có hạn hoặc cookie phiên + kiểm tenant.
2. Chưa rà toàn bộ ~2700 dòng `app.py`: chỉ các route đi qua `_assert_project_access` được kiểm tenant. Cần liệt kê route nhận `project_id`/`name` mà không gọi hàm đó (job, export, cover, portrait-match, ops…).
3. Chế độ SaaS vẫn chấp nhận token demo và token DTok; user `demo` bị bỏ qua các kiểm tra owner. Cần tắt hai đường này khi `STUDIO_SAAS_MODE=1`.
4. Khóa BYOK, tín dụng, usage, quota vẫn theo `userId`, chưa theo tenant.
5. `PgStore` chưa chạy thử (môi trường thiếu psycopg2). `register` gồm 3 lệnh riêng (user → org → member) không nằm trong một transaction → có thể sinh user mồ côi nếu lỗi giữa chừng.
6. Khóa đăng nhập lưu trong bộ nhớ từng process (không dùng chung nhiều replica) và theo email, nên kẻ tấn công có thể cố ý khóa tài khoản nạn nhân.
7. Chưa có: xác minh email, quên mật khẩu, gửi email mời (token mời hiện trả thẳng trong response), refresh token SaaS, 2FA, xóa tenant/chuyển quyền owner, migration cho dự án cũ chưa có `tenantId`.
8. Chưa có giao diện (đăng ký/đăng nhập, chuyển workspace, quản lý thành viên) và chuỗi i18n zh/en/vi.
9. Chưa có test tầng HTTP (môi trường thiếu fastapi).
