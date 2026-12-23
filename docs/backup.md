# Sao lưu và khôi phục

## Tự động

Khi website chạy và có `DATABASE_URL`, mỗi 24 giờ hệ thống tạo một bản sao lưu và giữ 14 bản
(đổi ở Admin → Cài đặt hệ thống → Sao lưu). Trang Admin → Hệ thống cho xem kết quả và bấm
"Sao lưu ngay". Nếu đặt `BANK_ALERT_WEBHOOK`, lỗi sao lưu sẽ được báo qua Slack/Discord.

Mỗi bản là một thư mục `<thời gian UTC>/` gồm `db.dump` (cơ sở dữ liệu), `files/` (thư mục dự án)
và `manifest.json`. Tệp không đổi giữa hai bản chỉ chiếm chỗ một lần.

Thư mục mặc định là `backups/` cạnh thư mục dự án. **Nên đặt `BACKUP_DIR` sang ổ đĩa khác**,
hoặc định kỳ chép ra máy khác.

**Không nằm trong bản sao lưu:** tệp `.env`. Hãy cất riêng một bản ở nơi an toàn: thiếu
`STUDIO_SECRETS_KEY` và `STUDIO_SAAS_SECRET` thì dữ liệu mã hoá khôi phục ra cũng không đọc được.

Máy chủ cần `pg_dump`/`pg_restore` cùng phiên bản hoặc mới hơn Postgres (gói `postgresql-client`).

## Lệnh

```bash
set -a; . ./.env; set +a; .venv/bin/python studio/server/backup.py run
```

```bash
set -a; . ./.env; set +a; .venv/bin/python studio/server/backup.py list
```

## Khôi phục

Khôi phục **ghi đè** dữ liệu ở đích. Nên thử vào một database trống trước.

1. Dừng website.
2. Chạy, thay tên bản sao lưu và địa chỉ database:

```bash
set -a; . ./.env; set +a; RESTORE_DATABASE_URL=postgresql://user:password@127.0.0.1:5432/tên_db .venv/bin/python studio/server/backup.py restore 20260101-000000 --yes --files projects
```

3. Bật lại website.

Lệnh không bao giờ tự dùng `DATABASE_URL`, nên database đang chạy chỉ bị ghi đè khi bạn ghi rõ
nó vào `RESTORE_DATABASE_URL`. Bỏ `--files` nếu chỉ khôi phục cơ sở dữ liệu.
