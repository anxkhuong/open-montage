# OpenMontage Drama Studio

Studio AI có thể tự lưu trữ cho phim ngắn, video ngắn viral và quảng cáo sản phẩm.

Giao diện lấy cảm hứng từ các mô thức của những công cụ làm phim ngắn phổ biến:

| Cảm hứng | Thể hiện ở đây như thế nào |
| --- | --- |
| Xưởng sáu bước | Luồng trên cùng **Kịch bản → Nhân vật → Bối cảnh → Đạo cụ → Phân cảnh → Biên tập** |
| Bố cục nhiều bàn làm việc | **Bàn đạo diễn / Canvas / Phòng biên tập** |
| Canvas vô hạn | Sơ đồ node của chuỗi sản xuất + thanh lệnh Agent |
| Hàng đợi tác vụ | Sổ cái bên trái hiển thị trạng thái `shot_jobs` |

Backend đọc các artifact trong `projects/<name>/` (Phương án F). Nó không tự tạo ra một bộ điều phối thứ hai.

Bản tiếng Anh: [README.en.md](README.en.md) · Bản tiếng Trung: [README.md](README.md)

## Chạy (dev)

```bash
# API
python3 studio/server/app.py

# UI
cd studio && npm install && npm run dev
```

Mở http://127.0.0.1:5173 — Vite chuyển tiếp `/api` đến cổng `8787`.

## Chạy (production, một tiến trình)

```bash
cd studio && npm ci && npm run build
HOST=0.0.0.0 PORT=8787 PROJECTS_ROOT=../projects python3 server/app.py
```

## Triển khai (Docker một lệnh)

Hướng dẫn độc lập đầy đủ (xác thực Demo + MinIO đi kèm): [`docs/SELF_HOSTING.md`](../docs/SELF_HOSTING.md).  
Ghi chú về Coolify / bản được lưu trữ: [`DEPLOY.md`](DEPLOY.md). Mẫu biến môi trường: [`.env.example`](.env.example).

```bash
# from repo root
cp studio/.env.example .env
docker compose -f docker-compose.studio.yml up --build
# http://127.0.0.1:8787 → click Demo
```

## Prompt khởi đầu

Các ý tưởng một dòng cho phim ngắn / video ngắn viral / quảng cáo sản phẩm: [`docs/examples.md`](../docs/examples.md).

## API (chọn lọc)

- `GET /api/health` · `/api/config`
- `GET /api/projects` · `/api/project/bundle?name=`
- `GET /api/project/artifact?name=&kind=`
- `GET /api/pipeline/short-drama` · `/api/subgraphs/...`
- `POST /api/project/storyboard/patch` · `/api/project/ledger/invalidate`
