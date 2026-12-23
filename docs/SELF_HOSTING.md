# Self-hosting

Other languages: [Tiếng Việt](SELF_HOSTING_vi.md) · [中文](SELF_HOSTING_zh-CN.md)

Run Drama Studio on your own server, with your own accounts, storage and model keys.

Related: [`studio/.env.example`](../studio/.env.example) · [`docker-compose.studio.yml`](../docker-compose.studio.yml) · Coolify/hosted notes in [`studio/DEPLOY.md`](../studio/DEPLOY.md).

---

## What ships in Compose vs what you bring

| Component | In `docker-compose.studio.yml`? | Notes |
|:---|:---|:---|
| Studio UI + API + media worker | Yes | Built from this repo |
| PostgreSQL 16 | Yes | Project / secrets / metadata |
| Redis 7 | Yes | Media job queue |
| MinIO (S3-compatible object storage) | **Yes (bundled)** | Service `drama-minio` + `drama-minio-init` (bucket auto-created). Override `MINIO_*` for hosted/external S3. |
| Accounts / sign-in | Built in | Local accounts with `STUDIO_SAAS_MODE=1`, or local demo sign-in |
| Text LLM | You provide | Any OpenAI-compatible key (DeepSeek, OpenAI, Qwen, …) |
| Image generation | You provide | **Seedream** via Volcengine Ark (**paid**), **or** your own ComfyUI server |
| Video shots | You provide | **Seedance** via Volcengine Ark (**paid** third-party API) |
| Voice (TTS) | Default local path | **edge-tts** needs no key; optional OpenAI-compatible speech |


---

## Minimal standalone workflow
### 1. Env for local demo auth + your storage + your keys

```bash
cp studio/.env.example .env
```

Set at least:

```bash
# Public URL of THIS deployment
STUDIO_PUBLIC_URL=http://localhost:8787

STUDIO_AUTH_REQUIRED=true
STUDIO_DEMO_ENABLED=true
STUDIO_DEMO_AUTO_ENTER=false
# Optional but recommended outside a throwaway laptop:
# STUDIO_DEMO_SECRET=replace-with-a-long-random-string

# Object storage: Compose defaults point at in-stack drama-minio.
# Override only when using external MinIO / S3:
# MINIO_ENDPOINT=https://minio-api.example.com
# MINIO_ACCESS_KEY=...
# MINIO_SECRET_KEY=...
# MINIO_BUCKET=openmontage
# MINIO_PUBLIC_BASE=https://minio-api.example.com

# Text LLM (pick one family you have a key for)
DEEPSEEK_API_KEY=sk-...
# or OPENAI_API_KEY=... / LLM_PROVIDER=... etc.

# Video shots (paid) — Volcengine Ark Seedance
VOLCENGINE_API_KEY=...   # or ARK_API_KEY

# Images: Seedream (paid, same Ark key) and/or your ComfyUI
# SEEDREAM_MODEL=...
# COMFYUI_SERVER_URL=https://your-comfy-host
```

Postgres / Redis: keep the Compose defaults (`drama-db`, `drama-redis`) unless you already run your own.

### 2. Object storage

**Default:** `docker compose … up --build` starts `drama-minio` and creates bucket `openmontage`. Console: http://localhost:9001 (`minioadmin` / `minioadmin`). Studio talks to `http://drama-minio:9000` inside the network; browsers use `MINIO_PUBLIC_BASE` (default `http://127.0.0.1:9000`).

**External S3 / hosted MinIO:** set `MINIO_ENDPOINT`, keys, bucket, and `MINIO_PUBLIC_BASE` (or `OSS_*`). The bundled MinIO container can stay unused, or remove/stop it in your override compose.

Health: `GET /api/health` reports object-store reachability.

### 3. Start

```bash
cp studio/.env.example .env
docker compose -f docker-compose.studio.yml up --build
# UI: http://localhost:8787 → Demo
# Health: GET /api/health
# MinIO console: http://localhost:9001
```

### 4. Sign in

- With `STUDIO_SAAS_MODE=1` (and `STUDIO_SAAS_SECRET`), users register and sign in with email and password; accounts live in your own database.
- Otherwise use **Demo** (`POST /api/auth/demo`, `studio/server/demo_auth.py`).

`STUDIO_AUTH_REQUIRED=false` turns off the login gate.

---

## Which stages need paid external APIs

| Stage | Runs locally / on your stack | Needs a third-party paid API? |
|:---|:---|:---|
| 1 Script (剧本) | Studio + your LLM endpoint | Only if your chosen LLM is paid (BYOK) |
| 2 Characters (角色) | Studio + storage | **Seedream** (Volcengine Ark, paid) **or** your own **ComfyUI** |
| 3 Scenes (场景) | same as characters | same as characters |
| 4 Props (道具) | same as characters | same as characters |
| 5 Storyboard & shots (分镜) | LLM breakdown locally via your LLM; shot video via provider | **Seedance** via Volcengine Ark — **paid third-party API** (your own key) |
| 6 Voice (配音) | **edge-tts** by default | No key for edge-tts; optional paid OpenAI-compatible speech |
| 7 Edit (剪辑) | FFmpeg export in the studio/worker | No generation API |

Summary: a full “idea → finished clip” path on self-host needs **(a)** an LLM key, **(b)** image path (Seedream **or** ComfyUI), and **(c)** Seedance for video shots unless you only stop at stills/script. TTS can stay on edge-tts.

---

## Owner-controlled model endpoints

Configured via env and/or **Model settings** in the UI:

- **Text:** Prefer free tiers first — **NVIDIA NIM**, **Groq**, **Gemini**, Cloudflare Workers AI — then DeepSeek / OpenAI / Claude / Qwen / gpuhome / etc. See [`FREE_GPU.md`](FREE_GPU.md).
- **Images:** Free **NVIDIA NIM FLUX** (`NVIDIA_API_KEY`), optional HF Inference; or paid Seedream / rented ComfyUI.
- **Video:** Volcengine Ark **Seedance** (`VOLCENGINE_API_KEY` / `ARK_API_KEY`).
- **Speech:** edge-tts default; optional OpenAI-compatible TTS keys.


---

## One-click: Heroku / DigitalOcean

README badges deploy from the public GitHub repo:

| Platform | Manifest | Provisions |
|:---|:---|:---|
| [Deploy to Heroku](https://www.heroku.com/deploy?template=https://github.com/charliewwdev/OpenMontage) | `app.json` + `heroku.yml` + root `Dockerfile` | Web container + Postgres + Redis |
| [Deploy to DigitalOcean](https://cloud.digitalocean.com/apps/new?repo=https://github.com/charliewwdev/OpenMontage/tree/main) | `.do/deploy.template.yaml` + root `Dockerfile` | App Platform service + Dev Postgres |

Notes:

- **Demo auth** is on by default (`STUDIO_DEMO_ENABLED=true`, `STUDIO_REQUIRE_GITHUB_STAR=0`). Open the app and click **Demo**.
- **Model keys** are optional at create time — paste them in the platform form or later under *Model settings*.
- **DigitalOcean** button allows only one Dev Database; Redis is omitted and the media queue falls back to the in-process pool. Add managed Redis later if you need multi-replica workers.
- **MinIO** is not bundled on PaaS — media can stay in Postgres / ephemeral disk for trials; attach S3-compatible storage (`MINIO_*`) for production.
- After Heroku deploy, set `STUDIO_PUBLIC_URL=https://YOURAPP.herokuapp.com` if links/CORS look wrong. DigitalOcean binds `${APP_URL}` in the template.
- Coolify / Compose remains the full-stack path (Postgres + Redis + MinIO). Keep root `Dockerfile` and `studio/Dockerfile` identical when editing image layers.

---

## Checklist before you call it “fully self-hosted”

- [ ] `STUDIO_PUBLIC_URL` is your own host
- [ ] Sign-in works (your own accounts, or Demo)
- [ ] Object storage OK: bundled MinIO (default) or your own `MINIO_*` / `OSS_*`
- [ ] LLM key set; image path (Seedream or ComfyUI) set; Seedance key set if you need video shots
- [ ] `GET /api/health` shows Postgres + object storage OK
