# Workstream 8: ops-observability

Branch `saas/ops-observability`. Toàn bộ là file mới; không sửa file hiện có.

## Đã làm
| Hạng mục | File |
|:--|:--|
| CI | `.github/workflows/saas-ci.yml` (lint+test, migration trên Postgres thật, build image không push); `scripts/ops/ci_local.sh` chạy cùng các bước cục bộ |
| Build image | job `image-build` dùng `studio/Dockerfile` + cache GHA |
| Migration có phiên bản | `studio/migrations/NNNN_*.sql`, runner `studio/server/migrate.py` (`--check/--status/--apply`; advisory lock, mỗi file một transaction, bảng `schema_migrations` lưu sha256, chặn sửa file đã áp dụng). `0001_baseline.sql` phản chiếu `pg_backend.SCHEMA_SQL` |
| Backup | `scripts/ops/backup_postgres.sh` (pg_dump custom + kiểm `pg_restore --list` + giữ N ngày), `restore_postgres.sh` (cần `CONFIRM=yes`), `backup_minio.sh` (`mc mirror`) |
| Health/readiness | `studio/server/ops_health.py`: `/api/livez`, `/api/ready` (503 khi Postgres/MinIO lỗi; dịch vụ tùy chọn tắt thì bỏ qua) |
| Dashboard SigNoz | `studio/deploy/observability/signoz-dashboard.json` (widget + cảnh báo đề xuất) |

## Hướng dẫn triển khai SaaS (tóm tắt)
1. Dùng `docker-compose.studio.yml` (+ `.minio.yml` nếu tự host MinIO); đặt `POSTGRES_PASSWORD`, `DATABASE_URL`, `MINIO_*` thật qua secret của Coolify, không commit.
2. Trước khi chạy bản mới: `python studio/server/migrate.py --apply` (bước pre-deploy hoặc init container).
3. Probe: liveness `/api/livez`, readiness `/api/ready`; Docker healthcheck hiện dùng `/api/health`.
4. Quan sát: đặt `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME=drama-studio` (entrypoint tự bật `opentelemetry-instrument`, commit 82cb703); import dashboard JSON.
5. Backup: cron hằng ngày `backup_postgres.sh` và `backup_minio.sh` ra đích ngoài máy (offsite); diễn tập restore vào DB tạm mỗi quý; lưu `redis` AOF đã bật sẵn.
6. Rollback: migration chỉ tiến (additive); muốn lùi thì restore dump trước deploy. Chụp dump trước mỗi lần `--apply`.

## Cách kiểm thử
`bash scripts/ops/ci_local.sh` -> xanh cục bộ (compileall, migrate --check, 7 unittest `tests/studio/test_ops.py`, bash -n, JSON, ruff). Chạy `python3 -m unittest tests/studio/test_ops.py` nếu không có pytest (pytest cũng chạy được).

## Chưa làm / giới hạn
- Chưa chạy được: `shellcheck`, `docker build`, `--apply` trên Postgres thật, pg_dump/mc (môi trường không có/không đụng hạ tầng); job tương ứng nằm trong CI GitHub.
- Dashboard JSON là bản mô tả widget/alert, chưa phải định dạng export gốc của SigNoz; widget "queue depth" cần exporter metric tùy chỉnh.
- Chưa có kiểm tra "backup cũ" tự động (chỉ là cảnh báo đề xuất).

## Phụ thuộc (không tự sửa, tránh trùng file)
- `studio/server/app.py`: thêm `from ops_health import router; app.include_router(router)` và đưa `/api/livez`, `/api/ready` vào danh sách miễn xác thực cạnh `/api/health` (dòng ~117, ~143).
- `studio/server/pg_backend.py`: `init_schema()` nên gọi `migrate.apply_all` (hoặc bỏ để dùng bước pre-deploy); khi đó bảng mới của workstream khác (auth, billing, metering...) phải thêm dưới dạng `studio/migrations/000N_*.sql`.
- `.github/workflows/deploy-drama-studio.yml`: nên thêm `needs` CI xanh và bước migrate.
