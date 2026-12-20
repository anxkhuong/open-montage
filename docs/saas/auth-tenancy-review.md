# Review: auth-tenancy (phản biện)

Branch `saas/auth-tenancy`. Môi trường thiếu pytest/fastapi/psycopg2, nên test chạy bằng runner stdlib tự viết (gọi từng hàm `test_*`); tầng HTTP chưa chạy thật, các vá ở `app.py` được kiểm bằng test AST tĩnh (`tests/studio/test_route_guards.py`) và test logic ở `tenancy.py`/`store.py`.

Test mới: `tests/studio/test_tenancy_review.py` (11 test tấn công), `tests/studio/test_route_guards.py` (2 test). Test cũ giữ nguyên, trừ một assertion đổi 403 → 400 (xem commit 1). Kết quả: 24/24 đạt (13 cũ + 11 mới).

## 1. Kiểm chứng các lỗ hổng đã liệt kê

| # | Mục | Kết quả |
|:-:|:---|:---|
| 1 | `/api/media/` công khai | **Xác nhận** (lộ bất kỳ file của tenant nào nếu biết slug). **Đã vá** (commit `77510b8`), xem mục 3. |
| 2 | Route không qua `_assert_project_access` | **Xác nhận, nặng hơn mô tả**: 5 route portrait-match, `DELETE /api/platform/assets`, `POST /api/share/x`. **Đã vá** (`e56cfec`). Đã rà toàn bộ decorator trong `app.py`, danh sách ở mục 2. |
| 3 | Token demo/DTok còn hoạt động ở SaaS mode | **Xác nhận**. **Đã vá** (`77510b8`): từ chối, bật lại bằng `STUDIO_SAAS_ALLOW_LEGACY_AUTH=1` (chỉ dev). |
| 4 | BYOK/credits/usage theo `userId` không theo tenant | **Xác nhận, chưa vá** (lớn, xem mục 5). |
| 5 | `register` không transaction | **Xác nhận bằng đọc code**: lỗi giữa chừng để lại user không có org, `login` trả 403 "no workspace" và không đăng ký lại được (409). Chưa vá (cần `delete_user`/transaction trong cả hai store; PgStore chưa chạy được). |
| 6 | Khóa đăng nhập theo email, trong bộ nhớ | **Xác nhận**: kẻ tấn công khóa được nạn nhân 15 phút bằng 5 lần sai; không chia sẻ giữa replica. Chưa vá (cần khóa theo cặp email+IP và kho dùng chung, thuộc workstream security-compliance). |
| 7-9 | Thiếu verify email, quên mật khẩu, UI, test HTTP | Đúng là chưa có. Không thuộc phạm vi vá. |

## 2. Lỗi mới tìm thấy

| Mức | Lỗi | Trạng thái |
|:-:|:---|:---|
| Cao | `POST /api/projects/{id}/portrait-match/{generate,refresh-frames,prepare-assets,assemble}`: không kiểm quyền; user bất kỳ chạy sinh (tốn tiền) hoặc ghi đè dự án của tenant khác. | Đã vá `e56cfec` |
| Cao | `GET /api/projects/{id}/portrait-match/quality`: thuộc prefix GET công khai `/api/projects`, nên **ẩn danh** đọc được báo cáo dự án riêng tư. | Đã vá `e56cfec` |
| Cao | `GET /api/platform/assets` và `/api/platform/exports` (GET công khai) dùng `STORE.list_items()`; khi không có user, `list_items` trả **mọi dự án của mọi tenant** (tiêu đề + URL media, rồi tải qua media công khai). | Đã vá `0fab2bd` (ẩn danh chỉ thấy public/seed khi SaaS bật) |
| Cao | `DELETE /api/platform/assets`: user đăng nhập bất kỳ xóa file của dự án bất kỳ qua `projectId`/`path`. | Đã vá `e56cfec` (kiểm write; thư viện chung bị cấm xóa ở SaaS mode) |
| Cao | `POST /api/share/x`: đăng video của dự án bất kỳ lên tài khoản X dùng chung; session X (`/api/share/x/session`, `login`) là một credential toàn nền tảng. | Đã vá `e56cfec` (kiểm project; 403 ở SaaS mode) |
| Vừa | `accept_invite` tiêu thụ lời mời trước khi kiểm email: user đăng nhập khác có token (hoặc đoán lộ) làm cháy lời mời. | Đã vá `2e01f7f` (gắn email vào thao tác consume nguyên tử; trả 400 thay vì 403 để không xác nhận token hợp lệ) |
| Vừa | `set_role`: admin nâng member lên admin / hạ admin khác, trái quy tắc "chỉ owner tạo admin" của `invite`. | Đã vá `2e01f7f` |
| Vừa | `change_password` không giới hạn thử `currentPassword`: session bị đánh cắp dò được mật khẩu. | Đã vá `2e01f7f` (dùng chung bộ đếm khóa) |
| Thấp | `_failed_logins` tăng vô hạn với email ngẫu nhiên (rò bộ nhớ). | Đã vá `2e01f7f` (giới hạn 10000) |
| Thấp | `GET /api/projects/{id}` gọi `ensure_portrait_workshop_assets` có thể ghi dữ liệu, kể cả khi người gọi là `viewer`. | Chưa vá (cần tách đọc/ghi trong portrait_match) |
| Thấp | `register` trả 409 cho email đã tồn tại (liệt kê tài khoản); đăng ký mở, không rate limit. | Chưa vá (security-compliance) |
| Thấp | Slug dự án sinh từ tiêu đề trên không gian tên toàn cục: tạo `x` thấy `x-2` là biết có dự án tên đó ở tenant khác. | Chưa vá |
| Thấp | `POST /api/settings/jobs/purge-satisfied-stills` xóa hàng đợi toàn cục (mọi tenant); `/api/settings/jobs` trả số liệu hàng đợi chung. | Chưa vá (job-reliability: hàng đợi theo tenant) |

Rà route: mọi route có `{project_id}` hoặc `projectId` đọc từ body nay đều qua `_assert_project_access` / `_assert_media_access` / `_assert_asset_delete_allowed` / `_assert_x_share_allowed`; `test_route_guards.py` sẽ đỏ nếu thêm route mới thiếu kiểm. Ngoại lệ có chủ ý: `legacy_generate` (luôn 400).

## 3. Thiết kế vá media (lỗi lớn nhất)

- `<img>/<video>` không gửi Bearer, nên `/api/media/` vẫn nằm trong `AUTH_PUBLIC_PREFIXES`; việc kiểm đặt trong route.
- SaaS mode: dự án có `tenantId` (không `public`) chỉ phục vụ khi (a) request có Bearer của user đúng tenant, hoặc (b) có `?mt=<exp>.<hmac>` còn hạn (1 giờ), gắn với đúng `project_id`. Sai/thiếu thì 404 (giống file không tồn tại). Dự án cũ không `tenantId`, seed, public, thư viện chung giữ hành vi cũ.
- Cấp mã: `GET /api/saas/media-token?projectId=...` (cần đăng nhập + quyền đọc dự án) trả `{mt, expiresIn}`.
- Header cache của media riêng tư đổi sang `private`.
- **Việc frontend (chưa làm, vì chưa có UI SaaS):** gắn `?mt=` vào mọi URL `/api/media/...` của dự án (cover, shot, export). Danh sách assets/exports trả URL không kèm `mt`.
- Hạn chế: ai có URL kèm `mt` dùng được tới khi hết hạn (giống signed URL); khóa ký là `STUDIO_SAAS_SECRET`, không thu hồi riêng lẻ được.

## 4. Đã vá (mỗi lỗi một commit)

1. `2e01f7f` invite burn, admin escalation, brute-force đổi mật khẩu, map khóa không giới hạn
2. `0fab2bd` ẩn danh không liệt kê dự án tenant
3. `e56cfec` kiểm tenant cho portrait-match, xóa asset, X share
4. `77510b8` media ký + tắt token demo/DTok ở SaaS mode

## 5. Chưa vá và đề xuất

1. **BYOK / credits / usage / quota theo user (mục 4 danh sách cũ).** `usage_store` không ghi `userId`/`tenantId`, `/api/settings/usage` lại công khai: mọi người (kể cả ẩn danh) thấy nhật ký gọi model toàn hệ thống; `credits_store` là một KV chung. Đề xuất: thêm `tenantId` vào sự kiện usage, lọc theo tenant, bắt đăng nhập ở SaaS mode (phối hợp workstream metering-quota/billing). Khóa BYOK nên khóa theo tenant và mã hóa (security-compliance).
2. **Thư viện tài sản chung `_library`.** Upload (`/api/platform/assets/upload`) ghi vào một thư mục dùng chung và hiện cho tất cả; tenant A upload thì tenant B thấy. Chưa vá vì cần tách thư viện theo tenant (đổi `library_id()` thành `_library-<tenantId>`). Tạm thời xóa bị cấm ở SaaS mode; nên chặn upload nếu chưa tách.
3. **Prompt library toàn cục:** `POST/DELETE /api/platform/prompts` cho user bất kỳ sửa/xóa kho chung. Cần quyền admin nền tảng (admin-console) hoặc kho theo tenant.
4. **Hàng đợi media/job dùng chung:** cần gắn `tenantId` vào job, giới hạn đồng thời và hủy theo tenant (job-reliability).
5. **register không atomic, khóa đăng nhập trong bộ nhớ, PgStore chưa chạy thử:** cần transaction thật, kho khóa dùng chung (Redis/PG), và test với Postgres.
6. **Frontend:** thêm `?mt=` cho media, UI đăng ký/đăng nhập/workspace, chuỗi i18n zh/en/vi (không có chuỗi UI mới trong đợt này).
7. Verify email, quên mật khẩu, mời qua email (token mời hiện trả thẳng trong response), 2FA, chuyển quyền owner, migrate dự án cũ thiếu `tenantId` (hiện chỉ owner cũ + public đọc được).

## 6. Cách chạy test

`pytest tests/studio/test_tenancy.py tests/studio/test_tenancy_review.py tests/studio/test_route_guards.py`. Các test này chỉ dùng thư viện chuẩn (không cần fastapi/psycopg2). Khi có môi trường đủ, nên thêm test HTTP (TestClient) cho: media 404 khác tenant, `mt` hợp lệ trả 200, token demo bị 401 ở SaaS mode.

## Cập nhật trên `saas/integration`
- Đã vá (chế độ SaaS): `/api/settings/usage`, `POST /api/settings/jobs/purge-satisfied-stills` và `POST /api/platform/assets/upload` chỉ dành cho admin nền tảng (`STUDIO_PLATFORM_ADMINS`), vì dữ liệu/hàng đợi/thư viện đó dùng chung cho mọi tenant. Self-hosted không đổi.
- Đã có test tầng HTTP thật (`tests/studio/test_saas_http.py`): hai tenant không đọc/xóa dự án của nhau, khách ẩn danh không thấy.
- Prompt library hiện chỉ có route GET nên không có nguy cơ ghi như phản biện lo ngại.
- Vẫn còn: khóa BYOK/tín dụng theo user chứ chưa theo tenant, `register` không nguyên tử trên Postgres, khóa đăng nhập theo từng process, chưa có xác minh email / quên mật khẩu / 2FA.
