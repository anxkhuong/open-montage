"""Request-scoped UI locale for user-visible API status / error strings.

The frontend sends ``X-Studio-Locale: zh|en|vi`` (the language picked in the UI).
Only plain status/error text shown to the user is localized here; LLM prompts,
stored project data and messages raised deep inside services stay unchanged.
"""

from __future__ import annotations

from contextvars import ContextVar

SUPPORTED = ("zh", "en", "vi")
DEFAULT_LOCALE = "zh"

_current_locale: ContextVar[str] = ContextVar("om_ui_locale", default=DEFAULT_LOCALE)

MESSAGES: dict[str, dict[str, str]] = {
    "entity_qa_force_hint": {
        "zh": "传入 forceEntityQa=true 可强制出片（仍会使用未过检参考图）",
        "en": "Pass forceEntityQa=true to force video generation (reference images that failed QA will still be used).",
        "vi": "Truyền forceEntityQa=true để ép tạo video (các ảnh tham chiếu không đạt kiểm tra chất lượng vẫn sẽ được dùng).",
    },
    "keys_import_none_in_env": {
        "zh": "进程环境里没有可用的文本大模型 / 火山 Key。请在本页直接粘贴保存即可（运行时动态读取，不必依赖环境变量）。",
        "en": "No text LLM / Volcengine key is available in the process environment. Paste and save keys on this page instead (they are read at runtime; environment variables are not required).",
        "vi": "Không có khóa LLM văn bản / Volcengine khả dụng trong môi trường tiến trình. Hãy dán và lưu khóa ngay trên trang này (khóa được đọc động khi chạy; không cần biến môi trường).",
    },
    "keys_no_llm": {
        "zh": "未配置任何文本大模型 API Key",
        "en": "No text LLM API key configured",
        "vi": "Chưa cấu hình khóa API LLM văn bản nào",
    },
    "keys_no_cursor": {
        "zh": "未配置 CURSOR_API_KEY",
        "en": "CURSOR_API_KEY is not configured",
        "vi": "Chưa cấu hình CURSOR_API_KEY",
    },
    "keys_no_volcengine": {
        "zh": "未配置 VOLCENGINE_API_KEY / ARK_API_KEY",
        "en": "VOLCENGINE_API_KEY / ARK_API_KEY is not configured",
        "vi": "Chưa cấu hình VOLCENGINE_API_KEY / ARK_API_KEY",
    },
    "keys_volcengine_note": {
        "zh": "火山 Key 已写入进程；图片/视频任务会在实际出图出片时校验。",
        "en": "Volcengine key loaded; image/video jobs validate it when they actually run.",
        "vi": "Đã nạp khóa Volcengine; các tác vụ ảnh/video sẽ xác thực khóa khi thực sự chạy.",
    },
    "keys_no_comfyui": {
        "zh": "未配置 COMFYUI_SERVER_URL（智川云租 GPU 后填写）",
        "en": "COMFYUI_SERVER_URL is not configured (fill it in after renting a GPU on Zhichuan cloud)",
        "vi": "Chưa cấu hình COMFYUI_SERVER_URL (hãy điền sau khi thuê GPU trên đám mây Zhichuan)",
    },
    "jobs_note_error": {
        "zh": "无独立 cron；媒体队列 + 一键全流程为后台任务源。",
        "en": "No separate cron; background jobs come from the media queue and one-click full pipelines.",
        "vi": "Không có cron riêng; tác vụ nền đến từ hàng đợi media và các quy trình trọn gói một chạm.",
    },
    "jobs_note": {
        "zh": "无独立 cron / 定时表；后台任务来自 Redis 媒体队列与项目一键全流程。",
        "en": "No separate cron / schedule; background jobs come from the Redis media queue and project one-click full pipelines.",
        "vi": "Không có cron / lịch riêng; tác vụ nền đến từ hàng đợi media Redis và quy trình trọn gói một chạm của dự án.",
    },
    "upload_media_qa_failed": {
        "zh": "文件未通过质量检测：{error}",
        "en": "File failed the quality check: {error}",
        "vi": "File không đạt kiểm tra chất lượng: {error}",
    },
    "share_missing_text": {
        "zh": "缺少文案 text",
        "en": "Missing post text",
        "vi": "Thiếu nội dung bài đăng",
    },
    "share_browser_failed": {
        "zh": "浏览器发帖失败: {error}",
        "en": "Browser posting failed: {error}",
        "vi": "Đăng bài bằng trình duyệt thất bại: {error}",
    },
    "audio_no_dialogue": {
        "zh": "episode has no dialogue text（请用「角色：台词」格式）",
        "en": "Episode has no dialogue text (use the \"Character: line\" format)",
        "vi": "Tập không có văn bản thoại (hãy dùng định dạng \"Nhân vật: lời thoại\")",
    },
    "video_backend_missing": {
        "zh": "未配置出片后端，或顶部所选后端不可用。请在顶部模型切换选择 ComfyUI / Seedance，并确认 Key 或租机地址。",
        "en": "No video backend configured, or the backend selected at the top is unavailable. Pick ComfyUI / Seedance in the model switcher at the top and check your key or rented GPU URL.",
        "vi": "Chưa cấu hình backend tạo video, hoặc backend được chọn ở trên cùng không khả dụng. Hãy chọn ComfyUI / Seedance ở bộ chuyển mô hình trên cùng và kiểm tra khóa hoặc địa chỉ GPU thuê.",
    },
    "quota_exceeded": {
        "zh": "已超出{plan}套餐的{period}{metric}额度（上限 {limit}）。请升级套餐或等待额度重置。",
        "en": "You have reached the {period} {metric} limit of the {plan} plan ({limit}). Upgrade your plan or wait for the reset.",
        "vi": "Bạn đã đạt giới hạn {metric} {period} của gói {plan} ({limit}). Hãy nâng cấp gói hoặc chờ đặt lại hạn mức.",
    },
    "quota_metric_tokens": {"zh": "Token", "en": "token", "vi": "token"},
    "quota_metric_images": {"zh": "图片", "en": "image", "vi": "ảnh"},
    "quota_metric_video_seconds": {"zh": "视频秒数", "en": "video-second", "vi": "giây video"},
    "quota_period_day": {"zh": "每日", "en": "daily", "vi": "hằng ngày"},
    "quota_period_month": {"zh": "每月", "en": "monthly", "vi": "hằng tháng"},
    "auto_produce_missing_brief": {
        "zh": "请输入一句话想法或粘贴剧本",
        "en": "Enter a one-line idea or paste a script",
        "vi": "Hãy nhập ý tưởng một dòng hoặc dán kịch bản",
    },
}


def normalize_locale(value: str | None) -> str:
    raw = (value or "").strip().lower().replace("_", "-")
    base = raw.split("-", 1)[0]
    return base if base in SUPPORTED else DEFAULT_LOCALE


def set_request_locale(value: str | None) -> str:
    locale = normalize_locale(value)
    _current_locale.set(locale)
    return locale


def get_request_locale() -> str:
    return _current_locale.get()


def ui_msg(key: str, **params: object) -> str:
    entry = MESSAGES[key]
    text = entry.get(get_request_locale()) or entry[DEFAULT_LOCALE]
    return text.format(**params) if params else text
