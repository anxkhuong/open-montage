# Workstream 2: billing (khung)

Branch `saas/billing`. Chỉ có khung; KHÔNG tích hợp Stripe/cổng thật.

## Đã làm
- `studio/config/platform.yaml` mục `billing:` — gói Free/Pro/Team (giá, tín dụng/tháng, số seat, tính năng), gói nạp thêm, `provider: mock`.
- `studio/server/billing_plans.py` — đọc gói từ YAML (`list_plans`, `get_plan`, `get_topup`).
- `studio/server/billing_ledger.py` — sổ cái bút toán kép (SQLite): mỗi giao dịch tổng = 0, tài khoản tenant không âm, idempotency key, `verify_balanced()`. Thao tác: grant / purchase / spend / refund.
- `studio/server/payment_provider.py` — interface `PaymentProvider` (`create_checkout`, `parse_webhook`, `cancel_subscription`), `MockPaymentProvider`, `register_provider`, `get_provider`, `start_checkout`, `apply_payment_event` (idempotent theo id sự kiện).
- Chuỗi i18n tên/mô tả gói + 2 thông báo lỗi: thêm vào `en.json`, `zh.json`.
- Test: `tests/studio/test_billing.py` (5 test).

## Chưa làm
- Cổng thanh toán thật (Stripe...) và xác minh chữ ký webhook: chủ dự án bổ sung bằng cách subclass `PaymentProvider` + `register_provider`.
- Không nối vào API (`app.py`), không có UI, không có chu kỳ gia hạn/hết hạn tín dụng, không lưu gói hiện tại của tenant, không dùng Postgres (SQLite mặc định `:memory:`).
- Locale `vi` chưa tồn tại trong worktree: cần bổ sung các khóa `billing_*` (8 khóa, xem cuối `en.json`) khi có `vi.json`.

## Phụ thuộc
- Sửa file dùng chung ở mức tối thiểu (chỉ thêm cuối): `platform.yaml`, `locales/en.json`, `locales/zh.json`.
- `credits_store.py` hiện có (số dư mềm theo user) chưa được thay bằng sổ cái này; cần quyết định tích hợp cùng `auth-tenancy` (tenant_id) và `metering-quota` (gọi `Ledger.spend`).
- Cần workstream `auth-tenancy` cung cấp `tenant_id`; `admin-console` sẽ dùng `grant/refund`.

## Kiểm thử
`python -m pytest tests/studio/test_billing.py -q` (cần pytest + pyyaml).
