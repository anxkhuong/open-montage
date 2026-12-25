"""Request-scoped UI locale for user-visible API status / error strings.

The frontend sends ``X-Studio-Locale: zh|en|vi`` (the language picked in the UI).
Only plain status/error text shown to the user is localized here; LLM prompts,
stored project data and messages raised deep inside services stay unchanged.
"""

from __future__ import annotations

from contextvars import ContextVar

SUPPORTED = ("vi", "en")
DEFAULT_LOCALE = "vi"

_current_locale: ContextVar[str] = ContextVar("om_ui_locale", default=DEFAULT_LOCALE)

MESSAGES: dict[str, dict[str, str]] = {
    "entity_qa_force_hint": {
        "en": "Pass forceEntityQa=true to force video generation (reference images that failed QA will still be used).",
        "vi": "Truyền forceEntityQa=true để ép tạo video (các ảnh tham chiếu không đạt kiểm tra chất lượng vẫn sẽ được dùng).",
    },
    "keys_import_none_in_env": {
        "en": "No text LLM / Volcengine key is available in the process environment. Paste and save keys on this page instead (they are read at runtime; environment variables are not required).",
        "vi": "Không có khóa LLM văn bản / Volcengine khả dụng trong môi trường tiến trình. Hãy dán và lưu khóa ngay trên trang này (khóa được đọc động khi chạy; không cần biến môi trường).",
    },
    "keys_no_llm": {
        "en": "No text LLM API key configured",
        "vi": "Chưa cấu hình khóa API LLM văn bản nào",
    },
    "keys_no_cursor": {
        "en": "CURSOR_API_KEY is not configured",
        "vi": "Chưa cấu hình CURSOR_API_KEY",
    },
    "keys_no_volcengine": {
        "en": "VOLCENGINE_API_KEY / ARK_API_KEY is not configured",
        "vi": "Chưa cấu hình VOLCENGINE_API_KEY / ARK_API_KEY",
    },
    "keys_volcengine_note": {
        "en": "Volcengine key loaded; image/video jobs validate it when they actually run.",
        "vi": "Đã nạp khóa Volcengine; các tác vụ ảnh/video sẽ xác thực khóa khi thực sự chạy.",
    },
    "keys_no_comfyui": {
        "en": "COMFYUI_SERVER_URL is not configured (fill it in after renting a GPU on Zhichuan cloud)",
        "vi": "Chưa cấu hình COMFYUI_SERVER_URL (hãy điền sau khi thuê GPU trên đám mây Zhichuan)",
    },
    "jobs_note_error": {
        "en": "No separate cron; background jobs come from the media queue and one-click full pipelines.",
        "vi": "Không có cron riêng; tác vụ nền đến từ hàng đợi media và các quy trình trọn gói một chạm.",
    },
    "jobs_note": {
        "en": "No separate cron / schedule; background jobs come from the Redis media queue and project one-click full pipelines.",
        "vi": "Không có cron / lịch riêng; tác vụ nền đến từ hàng đợi media Redis và quy trình trọn gói một chạm của dự án.",
    },
    "upload_media_qa_failed": {
        "en": "File failed the quality check: {error}",
        "vi": "File không đạt kiểm tra chất lượng: {error}",
    },
    "share_missing_text": {
        "en": "Missing post text",
        "vi": "Thiếu nội dung bài đăng",
    },
    "share_browser_failed": {
        "en": "Browser posting failed: {error}",
        "vi": "Đăng bài bằng trình duyệt thất bại: {error}",
    },
    "audio_no_dialogue": {
        "en": "Episode has no dialogue text (use the \"Character: line\" format)",
        "vi": "Tập không có văn bản thoại (hãy dùng định dạng \"Nhân vật: lời thoại\")",
    },
    "video_backend_missing": {
        "en": "No video backend configured, or the backend selected at the top is unavailable. Pick ComfyUI / Seedance in the model switcher at the top and check your key or rented GPU URL.",
        "vi": "Chưa cấu hình backend tạo video, hoặc backend được chọn ở trên cùng không khả dụng. Hãy chọn ComfyUI / Seedance ở bộ chuyển mô hình trên cùng và kiểm tra khóa hoặc địa chỉ GPU thuê.",
    },
    "quota_exceeded": {
        "en": "You have reached the {period} {metric} limit of the {plan} plan ({limit}). Upgrade your plan or wait for the reset.",
        "vi": "Bạn đã đạt giới hạn {metric} {period} của gói {plan} ({limit}). Hãy nâng cấp gói hoặc chờ đặt lại hạn mức.",
    },
    "not_your_item": {
        "en": "Only the person who shared this can change it.",
        "vi": "Chỉ người đã chia sẻ mục này mới được sửa.",
    },
    "server_error": {
        "en": "Something went wrong. Please try again.",
        "vi": "Có lỗi xảy ra, vui lòng thử lại.",
    },
    "storage_full": {
        "en": "Your storage is full. Delete some files or projects, or choose a plan with more space.",
        "vi": "Dung lượng lưu trữ đã đầy. Hãy xoá bớt tệp hoặc dự án, hoặc chọn gói có dung lượng lớn hơn.",
    },
    "insufficient_balance": {
        "en": "Not enough balance. Top up your wallet or choose a plan.",
        "vi": "Số dư không đủ. Hãy nạp thêm tiền hoặc chọn gói cước.",
    },
    "quota_metric_tokens": {"en": "token", "vi": "token"},
    "quota_metric_images": {"en": "image", "vi": "ảnh"},
    "quota_metric_video_seconds": {"en": "video-second", "vi": "giây video"},
    "quota_period_day": {"en": "daily", "vi": "hằng ngày"},
    "quota_period_month": {"en": "monthly", "vi": "hằng tháng"},
    "auto_produce_missing_brief": {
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
