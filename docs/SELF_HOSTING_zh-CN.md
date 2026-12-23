# 自托管

在自己的服务器上运行 Drama Studio，账号、存储和模型密钥都由你自己掌握。

相关文件：[`studio/.env.example`](../studio/.env.example) · [`docker-compose.studio.yml`](../docker-compose.studio.yml) · 托管/Coolify 说明见 [`studio/DEPLOY.md`](../studio/DEPLOY.md)。英文版：[SELF_HOSTING.md](SELF_HOSTING.md)。

---

## Compose 自带 vs 需自备

| 组件 | `docker-compose.studio.yml` 是否包含 | 说明 |
|:---|:---|:---|
| Studio 前端 + API + media worker | 是 | 本仓库构建 |
| PostgreSQL 16 | 是 | 项目 / 密钥 / 元数据 |
| Redis 7 | 是 | 媒体任务队列 |
| MinIO（S3 兼容对象存储） | **是（已内置）** | `drama-minio` + `drama-minio-init`（自动建桶）。托管/外部 S3 时覆盖 `MINIO_*`。 |
| 账号 / 登录 | 内置 | `STUDIO_SAAS_MODE=1` 时使用自有账号，否则用本地 Demo 登录 |
| 文本大模型 | 需自备（可先用免费层） | 优先 NVIDIA NIM / Groq / Gemini；详见 [FREE_GPU.md](FREE_GPU.md) |
| 出图 | 需自备 | 火山方舟 **Seedream**（**付费**），**或**自有 ComfyUI |
| 分镜出视频 | 需自备 | 火山方舟 **Seedance**（**付费第三方 API**） |
| 配音 TTS | 默认本地路径 | **edge-tts** 无需密钥；可选 OpenAI 兼容语音 |


---

## 最小独立流程
### 1. 环境变量：本地 Demo + 自管存储 + 自备密钥

```bash
cp studio/.env.example .env
```

至少设置：

```bash
STUDIO_PUBLIC_URL=http://localhost:8787

STUDIO_AUTH_REQUIRED=true
STUDIO_DEMO_ENABLED=true
STUDIO_DEMO_AUTO_ENTER=false
# STUDIO_DEMO_SECRET=换成足够长的随机串


# 只用 Demo 登录时不需要那条路径。

# 对象存储：Compose 默认指向栈内 drama-minio。
# 仅在使用外部 MinIO / S3 时覆盖：
# MINIO_ENDPOINT=https://minio-api.example.com
# MINIO_ACCESS_KEY=...
# MINIO_SECRET_KEY=...
# MINIO_PUBLIC_BASE=https://minio-api.example.com

DEEPSEEK_API_KEY=sk-...
VOLCENGINE_API_KEY=...   # 或 ARK_API_KEY；Seedance（及可选 Seedream）
# COMFYUI_SERVER_URL=https://your-comfy-host
```

Postgres / Redis 可沿用 Compose 默认服务。

### 2. 对象存储

**默认：** `docker compose … up --build` 会启动 `drama-minio` 并创建桶 `openmontage`。控制台：http://localhost:9001（`minioadmin` / `minioadmin`）。容器内 Studio 访问 `http://drama-minio:9000`；浏览器侧用 `MINIO_PUBLIC_BASE`（默认 `http://127.0.0.1:9000`）。

**外部 S3 / 托管 MinIO：** 设置 `MINIO_ENDPOINT`、密钥、桶与 `MINIO_PUBLIC_BASE`（或 `OSS_*`）。栈内 MinIO 可闲置，或在覆盖 compose 中去掉。

健康检查：`GET /api/health` 会报告对象存储可达性。

### 3. 启动

```bash
cp studio/.env.example .env
docker compose -f docker-compose.studio.yml up --build
# http://localhost:8787 → Demo
# GET /api/health
# MinIO 控制台：http://localhost:9001
```

### 4. 登录

- 设置 `STUDIO_SAAS_MODE=1`（以及 `STUDIO_SAAS_SECRET`）后，用户用邮箱和密码注册登录，账号保存在你自己的数据库。
- 否则使用 **Demo**（`POST /api/auth/demo`，`studio/server/demo_auth.py`）。

`STUDIO_AUTH_REQUIRED=false` 会关闭登录门禁。

---

## 各阶段是否依赖付费外部 API

| 步骤 | 本地 / 自管栈 | 是否需要付费第三方 API |
|:---|:---|:---|
| 1 剧本 | Studio + 自备 LLM | 仅当你选的 LLM 本身收费（BYOK） |
| 2 角色 | Studio + 存储 | **Seedream**（火山方舟，付费）**或**自有 **ComfyUI** |
| 3 场景 | 同角色 | 同角色 |
| 4 道具 | 同角色 | 同角色 |
| 5 分镜 | 拆镜走自备 LLM；镜头视频走供应商 | **Seedance**（火山方舟，**付费第三方 API**，自备 Key） |
| 6 配音 | 默认 **edge-tts** | edge-tts 无需密钥；可选付费语音接口 |
| 7 剪辑 | Studio/worker 内 FFmpeg | 无生成类 API |

完整「一句话 → 成片」自托管路径通常需要：LLM Key + 出图（Seedream 或 ComfyUI）+ Seedance（要出视频时）。TTS 可继续用 edge-tts。

---

## 一键部署：Heroku / DigitalOcean

README 徽章从公开 GitHub 仓库一键拉起：

| 平台 | 清单文件 | 会创建 |
|:---|:---|:---|
| [Deploy to Heroku](https://www.heroku.com/deploy?template=https://github.com/charliewwdev/OpenMontage) | `app.json` + `heroku.yml` + 根目录 `Dockerfile` | Web 容器 + Postgres + Redis |
| [Deploy to DigitalOcean](https://cloud.digitalocean.com/apps/new?repo=https://github.com/charliewwdev/OpenMontage/tree/main) | `.do/deploy.template.yaml` + 根目录 `Dockerfile` | App Platform 服务 + Dev Postgres |

说明：

- 默认开启 **Demo 鉴权**（`STUDIO_DEMO_ENABLED=true`，`STUDIO_REQUIRE_GITHUB_STAR=0`），打开站点点 **Demo** 即可。
- **模型密钥**创建时可空，之后在平台环境变量或「模型配置」里补。
- **DigitalOcean** 按钮只支持一个 Dev Database，故不带 Redis，媒体队列回退到进程内线程池；以后要多副本再加托管 Redis。
- **MinIO** 不会随 PaaS 一键带上；试用可走 Postgres / 临时盘，生产请接 S3 兼容存储（`MINIO_*`）。
- Heroku 部署后若 CORS/外链异常，设 `STUDIO_PUBLIC_URL=https://YOURAPP.herokuapp.com`。DigitalOcean 模板已绑定 `${APP_URL}`。
- 完整栈（Postgres + Redis + MinIO）仍用 Coolify / Compose。改镜像层时请保持根目录 `Dockerfile` 与 `studio/Dockerfile` 一致。

---

## 上线前核对

- [ ] `STUDIO_PUBLIC_URL` 是你自己的地址
- [ ] 能正常登录（自有账号或 Demo）
- [ ] 对象存储正常：默认栈内 MinIO，或自管 `MINIO_*` / `OSS_*`
- [ ] 已配置 LLM；出图路径（Seedream 或 ComfyUI）；需要视频时已配置 Seedance
- [ ] `GET /api/health` 中 Postgres 与对象存储正常
