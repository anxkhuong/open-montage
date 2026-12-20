# Workstream 4: job-reliability

Branch `saas/job-reliability`. Mock only, no paid APIs.

## Đã làm
- `studio/server/job_reliability.py` (file mới, độc lập): `JobManager` + `JobStore` (bản `InMemoryJobStore`).
  - **Idempotency**: khóa = sha256(tenant, kind, payload chuẩn hóa) hoặc khóa do client đưa; job đang chạy/đã xong (trong TTL) được dùng lại, không tạo trùng (kể cả submit đồng thời). Job `dead`/`cancelled` không chặn lần gửi mới.
  - **Retry**: backoff mũ (`base * 2^(n-1)`, trần `backoffMaxSec`), `NonRetryable` vào dead-letter ngay.
  - **Dead-letter**: sau `maxAttempts` -> trạng thái `dead` kèm lịch sử lỗi; `requeue_dead` để thử lại thủ công.
  - **Chịu lỗi worker**: lease + heartbeat; `reap_expired` đưa job của worker chết về hàng đợi (hoặc dead-letter nếu hết lượt); worker "zombie" hoàn tất muộn bị từ chối (fencing theo `worker`).
  - **Hủy**: job queued hủy ngay; job running đặt `cancel_requested`, handler poll `is_cancelled()`; chỉ đúng tenant được hủy.
  - **Giới hạn theo tenant**: `tenantMaxConcurrent` (chạy đồng thời), `tenantMaxQueued` (`QuotaExceeded`); chọn job công bằng (tenant ít job đang chạy nhất trước).
- Cấu hình: `defaults.jobReliability` trong `studio/config/platform.yaml` (không hardcode).
- Chuỗi UI zh/en/vi: `studio/config/locales/job_reliability.{zh,en,vi}.json` (đủ 3 ngôn ngữ, có test đồng bộ khóa).
- Test: `tests/studio/test_job_reliability.py` (13 test).

## Chưa làm / phụ thuộc
- **Phụ thuộc workstream 1 (auth-tenancy)**: `tenant` hiện là chuỗi tham số; cần lấy từ ngữ cảnh tenant thật.
- **Nối vào `studio/server/job_queue.py` (`enqueue`, `reserve_job`, `ack_job`) và `media_worker.py` (hiện luôn ack, không retry)**: file dùng chung, chưa sửa. Cần: `enqueue` gọi `JobManager.submit`; worker dùng `claim/heartbeat/run_one`; thay `reclaim_processing` bằng `reap`.
- Cần `JobStore` bền (Redis/Postgres) cho đa tiến trình — `InMemoryJobStore` chỉ đủ cho một process/test. Interface `JobStore` đã định nghĩa.
- API/UI: route hủy, danh sách dead-letter, và render khóa locale mới (file locale riêng chưa được loader `platform_config` gộp, cần gộp khi tích hợp). Trang admin (workstream 5) hiển thị dead-letter.
- Dùng `Policy.tenant_max_*` theo gói (workstream 2/3).

## Kiểm thử
`python -m pytest tests/studio/test_job_reliability.py -q`
