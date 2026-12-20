# Workstream 7: onboarding-growth

Branch `saas/onboarding-growth`. Mock only, no real email, no real payment.

## Đã làm
- `studio/config/growth.yaml`: cấu hình landing, các bước onboarding, referral, mẫu email (zh/en/vi) và `plansDraft`.
- `studio/server/growth.py` (+ router `/api/growth/*`):
  - `GET /pricing` (công khai): gói đọc từ `platform.yaml` khóa `plans` (billing). Nếu chưa có thì dùng `plansDraft`. Không hardcode gói trong code.
  - `GET /onboarding`, `POST /onboarding/step`, `POST /onboarding/first-project`: checklist 5 bước; tạo dự án đầu tiên bằng một lần bấm (idempotent) từ `starterTemplate`; đo `withinTarget` (< `targetSeconds` = 180s từ lúc bắt đầu tới lúc tạo dự án).
  - Referral: `GET /referral`, `POST /referral/attribute`. Mã ổn định theo user, chặn tự mời và gán lại. Thưởng phát một lần khi người được mời đạt bước `qualifyingStep` (project); mức thưởng lấy từ `plans[].referral` của gói người mời (gắn với gói), có trần `maxRewardedPerInviter`.
  - Email: `GET /emails/templates`, `POST /emails/preview` chỉ render (welcome, first_project, referral_reward, quota_warning). `EmailSender` mặc định là `NullEmailSender`, không gửi gì.
- Frontend (file mới trong `studio/src/components/growth/`): `GrowthLanding` + `PricingTable` (hiển thị ở `#/welcome` cho khách), `OnboardingChecklist` (thẻ nổi cho user đã đăng nhập, cũng gửi `?ref=` để gán referral).
- Khóa i18n `growth_*` thêm vào `locales/zh.json`, `en.json`; **`locales/vi.json` là file mới chỉ chứa khóa `growth_*`** (chưa có gói vi đầy đủ và `i18n.jsx` chưa nạp vi; cần workstream i18n/shell nạp file này).
- Test: `tests/studio/test_growth.py` (8 test: nguồn gói, onboarding, referral, email không gửi, đủ khóa 3 ngôn ngữ).

## Sửa file dùng chung (tối thiểu, cần chú ý khi merge)
- `studio/server/app.py`: `import growth`, thêm `/api/growth/pricing` vào `AUTH_PUBLIC_GET_PREFIXES`, `include_router(growth.router)` (3 dòng).
- `studio/src/App.jsx`: import 2 component, mount `OnboardingChecklist` khi đã đăng nhập, nhánh `#/welcome` cho landing (khoảng 14 dòng).

## Phụ thuộc (chưa merge)
- **billing (ws2)**: cần `plans:` trong `platform.yaml` (xóa `plansDraft` khi có); cần `CreditGrantor` thật cắm bằng `growth.set_credit_grantor` (hiện là no-op, phần thưởng chỉ ghi vào store growth, chưa vào sổ cái). Cần ghi nhận gói hiện tại của user (`state.plan` hiện mặc định gói miễn phí).
- **auth-tenancy (ws1)**: dùng `current_user_id()`; khi có tenant, chuyển store `.growth/<user>.json` sang theo tenant/DB. Email người dùng chưa có nên không gọi `EmailSender`.
- **metering-quota (ws3)**: mẫu `quota_warning` chưa có trigger.
- Email thật: cắm `growth.set_email_sender(...)`, và gọi `render_email` tại các sự kiện (đăng ký, tạo dự án, thưởng).

## Chưa làm
- Chưa chạy `vite build` / kiểm thử trình duyệt (worktree không có `node_modules`); frontend chưa được kiểm tra bằng chạy thật.
- Chưa có nút nâng cấp thật ở bảng giá (chỉ mở đăng ký). Chưa đo thời gian thực tế trên demo bằng trình duyệt.
- Bước `generate` được đánh dấu qua `POST /onboarding/step`; chưa tự động hóa theo sự kiện sinh nội dung.

## Kiểm thử
`python -m pytest tests/studio/test_growth.py -q` (cần pytest, pyyaml, fastapi). Thủ công: mở `/#/welcome`; đăng nhập demo rồi bấm "Do it" ở bước dự án.
