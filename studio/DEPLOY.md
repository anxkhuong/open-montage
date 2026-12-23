# Deploy

See [docs/SELF_HOSTING.md](../docs/SELF_HOSTING.md) ([Tiếng Việt](../docs/SELF_HOSTING_vi.md)). Environment template: [`.env.example`](.env.example).

## Local without Docker

```bash
cd studio && npm ci && npm run build
cd .. && ./start-studio.sh   # reads .env, serves http://127.0.0.1:8787
```

## Docker

```bash
cp studio/.env.example .env
docker compose -f docker-compose.studio.yml -f docker-compose.studio.minio.yml up --build
```

Keep the root `Dockerfile` and `studio/Dockerfile` in sync. Product lists, copy and defaults live in [`config/platform.yaml`](config/platform.yaml).

## Health

`GET /api/health` returns `{ "ok": true, ... }`.
