"""One-click short-drama pipeline: brief/script → script → assets → shots → audio → export."""

from __future__ import annotations

import contextvars
import threading
import time
from datetime import datetime, timezone
from typing import Any

from store import ProjectStore, _now, new_id

_STEP_DEFS = [
    ("brief", "Tối ưu yêu cầu sáng tạo"),
    ("script", "Viết kịch bản"),
    ("confirm", "Chốt tập đầu"),
    ("entities", "Tạo ảnh nhân vật/bối cảnh"),
    ("storyboard", "Tách phân cảnh"),
    ("videos", "Tạo video phân cảnh"),
    ("audio", "Lồng tiếng"),
    ("export", "Dựng và xuất phim"),
]

# project_id → live worker thread (process-local; lost on container restart)
_WORKERS: dict[str, threading.Thread] = {}
_WORKERS_LOCK = threading.Lock()
_STALE_RESUME_SECONDS = 20
_AUTO_RESUME_MAX = 8
# Shared across uvicorn workers so a status poll on the other process
# does not start a second pipeline while Comfy is still drawing.
_LOCK_TTL_SECONDS = 120
# Process boot time — deploy/restart resumes running jobs without waiting for stale age.
_PROCESS_BOOT_AT = time.time()
_BOOT_RESUME_WINDOW_SECONDS = 90


def _studio_build_id() -> str:
    import os

    return (
        (os.environ.get("STUDIO_BUILD_ID") or "").strip()
        or (os.environ.get("DEPLOY_ID") or "").strip()
        or (os.environ.get("COOLIFY_BUILD_ID") or "").strip()
        or f"boot-{int(_PROCESS_BOOT_AT)}"
    )


def _in_boot_resume_window() -> bool:
    return (time.time() - _PROCESS_BOOT_AT) < _BOOT_RESUME_WINDOW_SECONDS


def stamp_job_checkpoint(job: dict[str, Any], *, detail: str = "") -> None:
    """Persist resume cursor so version updates can continue from the same step."""
    step_id = str(job.get("step") or "")
    step_detail = detail
    if not step_detail:
        for s in job.get("steps") or []:
            if s.get("id") == step_id:
                step_detail = str(s.get("detail") or "")
                break
    job["checkpoint"] = {
        "step": step_id,
        "detail": step_detail,
        "buildId": _studio_build_id(),
        "at": _now(),
    }


def _empty_job(options: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": new_id("ap_"),
        "status": "queued",
        "step": "",
        "steps": [{"id": sid, "label": label, "status": "pending", "detail": ""} for sid, label in _STEP_DEFS],
        "logs": [],
        "episodeId": "",
        "episodeIds": [],
        "exportUrl": "",
        "exportPath": "",
        "exports": [],
        "seriesUrl": "",
        "seriesPath": "",
        "error": None,
        "options": options or {},
        "startedAt": _now(),
        "updatedAt": _now(),
    }


def get_job(store: ProjectStore, project_id: str) -> dict[str, Any] | None:
    state = store.load(project_id)
    if not state:
        return None
    return (state.get("project") or {}).get("autoProduce")


def _parse_ts(value: Any) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _step_finished(job: dict[str, Any], step_id: str) -> bool:
    for step in job.get("steps") or []:
        if step.get("id") == step_id:
            return step.get("status") in {"done", "skipped"}
    return False


def _sorted_episodes(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    return sorted(
        [e for e in ((state or {}).get("episodes") or []) if not e.get("deletedAt")],
        key=lambda e: int(e.get("episodeNumber") or 0),
    )


def _target_episodes(state: dict[str, Any] | None, opts: dict[str, Any], job: dict[str, Any]) -> list[dict[str, Any]]:
    """Episodes to produce for this job (1–10).

    Prefer contiguous episodes by number once enough exist. Stale job.episodeIds
    from a mid-script resume must not drop later episodes.
    """
    episodes = _sorted_episodes(state)
    want = max(1, min(10, int(opts.get("episodeCount") or 1)))
    if len(episodes) >= want:
        return episodes[:want]
    saved_ids = [str(x) for x in (job.get("episodeIds") or []) if x]
    if saved_ids:
        by_id = {str(e.get("id")): e for e in episodes}
        picked = [by_id[i] for i in saved_ids if i in by_id]
        if picked:
            return picked[:want]
    return episodes[:want]


def _concat_series_exports(
    store: ProjectStore,
    project_id: str,
    exports: list[dict[str, Any]],
) -> dict[str, str] | None:
    """Join per-episode finals into one continuous-play MP4 (episode order)."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    if len(exports) < 2:
        return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    root = store._dir(project_id)
    if not root:
        return None
    ordered = sorted(exports, key=lambda x: int(x.get("episodeNumber") or 0))
    paths: list[Path] = []
    for item in ordered:
        rel = str(item.get("path") or "").strip()
        if not rel:
            continue
        ensured = store.ensure_media(project_id, rel)
        p = Path(ensured) if ensured else (root / rel)
        if p.is_file() and p.stat().st_size > 0:
            paths.append(p)
    if len(paths) < 2:
        return None
    out_rel = "media/exports/series-full.mp4"
    out_path = root / out_rel
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="om-series-") as tmp:
        list_file = Path(tmp) / "concat.txt"
        # Re-encode lightly via concat demuxer copy first; fall back to re-encode if needed.
        list_file.write_text(
            "".join(f"file '{p.resolve().as_posix()}'\n" for p in paths),
            encoding="utf-8",
        )
        cmd = [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size <= 0:
            cmd_re = [
                ffmpeg,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc2 = subprocess.run(cmd_re, capture_output=True, text=True)
            if proc2.returncode != 0 or not out_path.is_file():
                return None
    try:
        store.persist_media(project_id, out_rel)
    except Exception:
        pass
    return {
        "path": out_rel,
        "url": f"/api/media/{project_id}/{out_rel}",
    }


def _worker_alive(project_id: str) -> bool:
    with _WORKERS_LOCK:
        thread = _WORKERS.get(project_id)
        return bool(thread and thread.is_alive())


def _cfg_default(key: str, fallback: Any) -> Any:
    try:
        from platform_config import load_platform_config

        return ((load_platform_config() or {}).get("defaults") or {}).get(key, fallback)
    except Exception:
        return fallback


def _bind_project_owner(store: ProjectStore, project_id: str) -> None:
    """Background threads have no request user, so they must read that account's keys."""
    try:
        state = store.load(project_id) or {}
        owner = str((state.get("project") or {}).get("ownerId") or "").strip()
        if not owner:
            return
        from auth_context import set_current_user

        user: dict[str, Any] = {"userId": owner}
        tenant = str((state.get("project") or {}).get("tenantId") or "").strip()
        if tenant:
            # The workspace pays for what its film uses; without it metering sees nobody and bills nobody.
            user.update({"tenantId": tenant, "saas": True, "role": "member", "id": owner})
        set_current_user(user)
    except Exception:
        return


def _auto_lock_key(project_id: str) -> str:
    return f"om:auto-produce-lock:{project_id}"


def _lock_redis():
    try:
        from job_queue import get_redis

        return get_redis()
    except Exception:
        return None


def _lock_value(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode(errors="ignore")
    return str(raw)


def _claim_auto_lock(project_id: str, job_id: str) -> bool:
    redis = _lock_redis()
    if redis is None:
        return True
    try:
        return bool(redis.set(_auto_lock_key(project_id), job_id, nx=True, ex=_LOCK_TTL_SECONDS))
    except Exception:
        return True


def _refresh_auto_lock(project_id: str, job_id: str) -> None:
    redis = _lock_redis()
    if redis is None:
        return
    try:
        key = _auto_lock_key(project_id)
        current = _lock_value(redis.get(key))
        if not current or current == job_id:
            redis.set(key, job_id, ex=_LOCK_TTL_SECONDS)
    except Exception:
        return


def _release_auto_lock(project_id: str, job_id: str) -> None:
    redis = _lock_redis()
    if redis is None:
        return
    try:
        key = _auto_lock_key(project_id)
        if _lock_value(redis.get(key)) == job_id:
            redis.delete(key)
    except Exception:
        return


def _auto_lock_held(project_id: str) -> bool:
    redis = _lock_redis()
    if redis is None:
        return False
    try:
        return bool(redis.get(_auto_lock_key(project_id)))
    except Exception:
        return False


def _spawn_worker(store: ProjectStore, project_id: str, job_id: str) -> None:
    def _target() -> None:
        stop = threading.Event()

        def _beat() -> None:
            while not stop.wait(20):
                _refresh_auto_lock(project_id, job_id)

        beater = threading.Thread(target=_beat, name=f"auto-produce-beat-{project_id}", daemon=True)
        beater.start()
        try:
            _refresh_auto_lock(project_id, job_id)
            _bind_project_owner(store, project_id)
            _run_pipeline(store, project_id, job_id)
        finally:
            stop.set()
            _release_auto_lock(project_id, job_id)

    thread = threading.Thread(
        target=_target,
        name=f"auto-produce-{project_id}",
        daemon=True,
    )
    with _WORKERS_LOCK:
        _WORKERS[project_id] = thread
    thread.start()


def _failure_can_resume(job: dict[str, Any]) -> bool:
    if str(job.get("status") or "") == "paused":
        return False
    err = str(job.get("error") or "")
    if not any(s in err for s in ("Tư liệu không đạt kiểm tra", "Tất cả video phân cảnh đều lỗi", "Xuất phim thất bại")):
        return False
    return int(job.get("autoResumeCount") or 0) < _AUTO_RESUME_MAX


def resume_after_boot(store: ProjectStore) -> int:
    """Immediately re-attach running jobs after deploy/restart (before stale timer)."""
    n = 0
    try:
        items = store.list_items(owner_id="")
    except Exception:
        return 0
    for item in items:
        pid = str(item.get("id") or "")
        job = item.get("autoProduce") if isinstance(item.get("autoProduce"), dict) else None
        if not pid or not job or not job.get("id"):
            continue
        if str(job.get("status") or "") != "running":
            continue
        try:
            before = _worker_alive(pid)
            ensure_auto_produce_worker(store, pid)
            if not before and _worker_alive(pid):
                n += 1
        except Exception:
            continue
    return n


def sweep_auto_produce(store: ProjectStore) -> None:
    """One process resumes interrupted full-drama jobs. User pause stays paused."""
    redis = _lock_redis()
    if redis is not None:
        try:
            if not redis.set("om:auto-produce-sweeper", "1", nx=True, ex=55):
                return
        except Exception:
            pass
    try:
        items = store.list_items(owner_id="")
    except Exception:
        return
    for item in items:
        pid = str(item.get("id") or "")
        job = item.get("autoProduce") if isinstance(item.get("autoProduce"), dict) else None
        if not pid or not job or not job.get("id"):
            continue
        status = str(job.get("status") or "")
        if status == "paused":
            continue
        try:
            if status == "failed" and _failure_can_resume(job):
                start_auto_produce(store, pid, {"resume": True})
            elif status == "running":
                ensure_auto_produce_worker(store, pid)
        except Exception:
            continue


def ensure_auto_produce_worker(store: ProjectStore, project_id: str) -> dict[str, Any] | None:
    """If a running job has no live worker (e.g. after deploy), resume from current step."""
    job = get_job(store, project_id)
    if not job or job.get("status") != "running":
        return job
    if _worker_alive(project_id):
        return job
    if _auto_lock_held(project_id):
        return job
    updated = _parse_ts(job.get("updatedAt")) or 0
    age = time.time() - updated
    # After version deploy / process restart, resume immediately — do not wait for stale age.
    prev_build = str(((job.get("checkpoint") or {}) if isinstance(job.get("checkpoint"), dict) else {}).get("buildId") or "")
    build_changed = bool(prev_build) and prev_build != _studio_build_id()
    boot_resume = _in_boot_resume_window() or build_changed
    if not boot_resume and age < _STALE_RESUME_SECONDS:
        return job
    job_id = str(job.get("id") or "")
    if not _claim_auto_lock(project_id, job_id):
        return job
    reason = "Chạy tiếp sau khi cập nhật phiên bản" if boot_resume else f"khoảng {int(age)} giây không có tiến triển"
    ck = job.get("checkpoint") if isinstance(job.get("checkpoint"), dict) else {}
    step_label = (ck or {}).get("step") or job.get("step") or "bước hiện tại"
    _log(job, f"Phát hiện tác vụ bị gián đoạn ({reason}), đang chạy tiếp từ “{step_label}”…")
    stamp_job_checkpoint(job)
    _save_job(store, project_id, job)
    _spawn_worker(store, project_id, job_id)
    return get_job(store, project_id)


def cancel_auto_produce(
    store: ProjectStore,
    project_id: str,
    *,
    reason: str = "Đã tạm dừng: hãy sửa kịch bản/phân cảnh/tạo hình trước khi dựng",
) -> dict[str, Any]:
    """Stop idle resume loops so entity fixes can run without the video worker thrashing."""
    job = get_job(store, project_id)
    if not job:
        raise FileNotFoundError("no auto-produce job")
    if job.get("status") not in {"running", "queued"}:
        return job
    job["status"] = "paused"
    job["error"] = reason
    _set_step(job, str(job.get("step") or "videos"), "pending", reason)
    _log(job, reason, ok=False)
    _save_job(store, project_id, job)
    return job


def _job_cancelled(store: ProjectStore, project_id: str, job_id: str) -> bool:
    fresh = get_job(store, project_id) or {}
    if str(fresh.get("id") or "") != str(job_id or ""):
        return True
    return fresh.get("status") in {"paused", "cancelled", "failed"}


def _save_job(store: ProjectStore, project_id: str, job: dict[str, Any]) -> dict[str, Any]:
    state = store.load(project_id)
    if not state:
        raise FileNotFoundError("project not found")
    job["updatedAt"] = _now()
    if job.get("status") == "running":
        stamp_job_checkpoint(job)
    state.setdefault("project", {})["autoProduce"] = job
    state["project"]["updatedAt"] = job["updatedAt"]
    store.save(state)
    return job


def _log(job: dict[str, Any], text: str, ok: bool = True) -> None:
    job.setdefault("logs", []).append({"at": _now(), "text": text, "ok": ok})
    if len(job["logs"]) > 200:
        job["logs"] = job["logs"][-200:]


def _set_step(job: dict[str, Any], step_id: str, status: str, detail: str = "") -> None:
    job["step"] = step_id
    now = _now()
    for step in job.get("steps") or []:
        if step.get("id") != step_id:
            continue
        prev = step.get("status")
        step["status"] = status
        if detail:
            step["detail"] = detail
        if status == "running" and prev != "running":
            step["startedAt"] = now
            step.pop("endedAt", None)
        if status in {"done", "failed", "skipped"}:
            step["endedAt"] = now
            started = _parse_ts(step.get("startedAt"))
            ended = _parse_ts(now)
            if started is not None and ended is not None:
                step["elapsedMs"] = int(max(0, (ended - started) * 1000))
        break


def _privacy_error(err: str | None) -> bool:
    text = (err or "").lower()
    return any(
        token in text
        for token in (
            "privacy",
            "sensitive",
            "inputimagesensitive",
            "copyright",
            "版权", "bản quyền", "copyright",
            "真人",
            "实人",
        )
    )


def _wait_shots(
    store: ProjectStore,
    project_id: str,
    shot_ids: list[str],
    timeout_s: int = 900,
    job: dict[str, Any] | None = None,
) -> list[dict]:
    from drama_service import poll_shot

    deadline = time.time() + timeout_s
    wanted = set(shot_ids)
    last_beat = 0.0
    while time.time() < deadline:
        state = store.load(project_id) or {}
        shots = [s for s in (state.get("shots") or []) if s.get("id") in wanted and not s.get("deletedAt")]
        # Re-attach polling after container restart (daemon poll threads die).
        for sh in shots:
            if sh.get("status") == "generating" and sh.get("providerTaskId"):
                try:
                    poll_shot(store, project_id, sh["id"])
                except Exception:
                    pass
        state = store.load(project_id) or {}
        shots = [s for s in (state.get("shots") or []) if s.get("id") in wanted and not s.get("deletedAt")]
        ok_n = sum(1 for s in shots if s.get("status") == "success")
        gen_n = sum(1 for s in shots if s.get("status") == "generating")
        fail_n = sum(1 for s in shots if s.get("status") == "failed")
        if job is not None and time.time() - last_beat >= 20:
            _set_step(job, "videos", "running", f"Thành công {ok_n} · Đang tạo {gen_n} · Lỗi {fail_n}")
            _save_job(store, project_id, job)
            last_beat = time.time()
        if shots and all(s.get("status") in {"success", "failed"} for s in shots):
            return shots
        time.sleep(5)
    state = store.load(project_id) or {}
    return [s for s in (state.get("shots") or []) if s.get("id") in wanted and not s.get("deletedAt")]


def start_auto_produce(store: ProjectStore, project_id: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
    state = store.load(project_id)
    if not state:
        raise FileNotFoundError("project not found")
    existing = (state.get("project") or {}).get("autoProduce") or {}
    if existing.get("status") == "running":
        raise RuntimeError("Quy trình tự động đang chạy")

    opts = {
        # Full short-drama series: up to 10 episodes (not a single sample clip).
        "episodeCount": max(1, min(10, int((options or {}).get("episodeCount") or 1))),
        # Target density: 12–30 shots / ep (default 24 ≈ 3–5 min @ 6–12s).
        "maxShots": max(12, min(30, int((options or {}).get("maxShots") or 24))),
        "maxCharacters": max(1, min(48, int((options or {}).get("maxCharacters") or 24))),
        "maxScenes": max(1, min(48, int((options or {}).get("maxScenes") or 24))),
        "maxProps": max(0, min(48, int((options or {}).get("maxProps") or 24))),
        "forceDubbing": bool((options or {}).get("forceDubbing", False)),
        "optimizeBrief": bool((options or {}).get("optimizeBrief", True)),
        "generateEntities": bool((options or {}).get("generateEntities", True)),
        "textOnlyVideo": bool((options or {}).get("textOnlyVideo", False)),
        # Short-drama defaults: cinematic locks + 720p (not flat illustration / 480p).
        "forceIllustration": bool((options or {}).get("forceIllustration", False)),
        "resolution": str((options or {}).get("resolution") or "720p"),
        "model": str((options or {}).get("model") or ""),
        "skipAudio": bool((options or {}).get("skipAudio", False)),
        "skipExport": bool((options or {}).get("skipExport", False)),
        "requireEntityQa": bool((options or {}).get("requireEntityQa", True)),
        "requireVideoQa": bool((options or {}).get("requireVideoQa", True)),
    }

    # Resume a failed/paused job from the first unfinished step, keeping prior done work.
    if (options or {}).get("resume") and existing.get("status") in {"failed", "paused"} and existing.get("steps"):
        job = dict(existing)
        job["options"] = {**(existing.get("options") or {}), **opts}
        job["status"] = "running"
        job["error"] = None
        for step in job.get("steps") or []:
            if step.get("status") in {"failed", "pending"} and step.get("id") == (existing.get("step") or step.get("id")):
                step["status"] = "pending"
                if "tạm dừng" in str(step.get("detail") or "") or "hãy sửa" in str(step.get("detail") or ""):
                    step["detail"] = ""
            if step.get("status") == "failed":
                step["status"] = "pending"
                step["detail"] = ""
        _log(job, "Đang chạy tiếp quy trình từ bước tạm dừng/lỗi…")
        _save_job(store, project_id, job)
        _spawn_worker(store, project_id, str(job.get("id") or ""))
        return job

    job = _empty_job(opts)
    job["status"] = "running"
    _log(job, "Đã xếp hàng, bắt đầu sản xuất phim ngắn trọn quy trình")
    _save_job(store, project_id, job)
    _spawn_worker(store, project_id, job["id"])
    return job


def _run_pipeline(store: ProjectStore, project_id: str, job_id: str) -> None:
    from drama_service import (
        ensure_edit_draft,
        ensure_segment_video_qa,
        export_edit_mp4,
        generate_entity_image,
        generate_script,
        generate_storyboard,
        group_shots_by_segment,
        optimize_brief,
        set_episode_status,
        start_shot_video,
    )
    from platform_config import seedance_models
    from script_parse import dialogue_lines_for_episode
    from audio_tts import generate_bgm_mp3, synthesize_dialogue_mp3, synthesize_mp3
    from providers.media import resolve_video_model

    state = store.load(project_id)
    if not state:
        return
    job = (state.get("project") or {}).get("autoProduce") or {}
    if job.get("id") != job_id:
        return
    opts = job.get("options") or {}

    try:
        brief = str((state.get("project") or {}).get("brief") or "").strip()
        if not brief:
            raise RuntimeError("Hãy nhập một câu ý tưởng hoặc dán kịch bản trước")

        # Resolve target episodes early so resumed jobs can skip completed head steps.
        state = store.load(project_id) or state
        target_eps = _target_episodes(state, opts, job)
        episode = target_eps[0] if target_eps else None
        episode_id = str(job.get("episodeId") or (episode or {}).get("id") or "")
        if target_eps:
            job["episodeIds"] = [str(e.get("id")) for e in target_eps if e.get("id")]
            job["episodeId"] = str(target_eps[0].get("id") or episode_id)

        # 1) brief optimize (short ideas only, or forced)
        if not _step_finished(job, "brief"):
            should_optimize = bool(opts.get("optimizeBrief")) and len(brief) < 800
            if should_optimize:
                _set_step(job, "brief", "running")
                _log(job, "Đang tối ưu yêu cầu sáng tạo…")
                _save_job(store, project_id, job)
                try:
                    proj = state.get("project") or {}
                    result = optimize_brief(
                        store,
                        {
                            "title": proj.get("title") or "",
                            "brief": brief,
                            "genre": proj.get("genre") or "",
                            "visualStyle": proj.get("visualStyle") or "",
                            "ratio": proj.get("ratio") or "",
                        },
                    )
                    new_brief = str(result.get("brief") or "").strip()
                    if new_brief and new_brief != brief:
                        state = store.load(project_id) or state
                        state.setdefault("project", {})["brief"] = new_brief
                        store.save(state)
                        brief = new_brief
                        _log(job, "Đã mở rộng yêu cầu sáng tạo")
                    else:
                        _log(job, "Yêu cầu đã đủ chi tiết, không cần mở rộng")
                    _set_step(job, "brief", "done", "Đã tối ưu")
                except Exception as exc:
                    _log(job, f"Tối ưu yêu cầu thất bại, dùng nguyên văn: {exc}", ok=False)
                    _set_step(job, "brief", "skipped", str(exc)[:120])
            else:
                _set_step(job, "brief", "skipped", "Nội dung đã đủ dài hoặc đã tắt tối ưu")
                _log(job, "Bỏ qua tối ưu, viết kịch bản luôn")
            _save_job(store, project_id, job)

        # 2) script — generate full series (1–10 episodes) in ≤3-ep batches
        want_eps = max(1, min(10, int(opts.get("episodeCount") or 1)))
        if not _step_finished(job, "script"):
            _set_step(job, "script", "running")
            _log(job, f"Đang viết trọn kịch bản {want_eps} tập (mỗi đợt tối đa 3 tập)…")
            _save_job(store, project_id, job)
            # Prefer incremental batches with live logs (resume-safe if some eps already exist).
            state = store.load(project_id) or {}
            have = len([e for e in (state.get("episodes") or []) if not e.get("deletedAt")])
            if have <= 0:
                first = min(3, want_eps)
                _log(job, f"Đợt kịch bản: viết tập 1–{first}…")
                _save_job(store, project_id, job)
                generate_script(store, project_id, first, planned=want_eps)
            state = store.load(project_id) or {}
            have = len([e for e in (state.get("episodes") or []) if not e.get("deletedAt")])
            while have < want_eps:
                # After first batch, continue 1 ep at a time — large JSON batches truncate/break often.
                chunk = 1 if have >= 3 else min(3, want_eps - have)
                chunk = min(chunk, want_eps - have)
                _log(job, f"Đợt kịch bản: viết tiếp tập {have + 1}–{have + chunk}…")
                _set_step(job, "script", "running", f"{have}/{want_eps}")
                _save_job(store, project_id, job)
                from drama_service import continue_script as _continue_script

                last_exc: Exception | None = None
                for attempt in range(1, 4):
                    try:
                        _continue_script(
                            store,
                            project_id,
                            chunk,
                            instruction=(
                                f"Viết tiếp tập {have + 1}–{have + chunk}, nối mạch truyện đã có, tổng dự kiến {want_eps} tập. Chỉ xuất JSON hợp lệ, gọn (episodes/entities), mỗi tập content không quá 800 từ."
                            ),
                            as_finale=have + chunk >= want_eps,
                        )
                        last_exc = None
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_exc = exc
                        _log(job, f"Viết tiếp kịch bản thất bại (lần {attempt}/3): {exc}", ok=False)
                        _save_job(store, project_id, job)
                        time.sleep(2 * attempt)
                if last_exc is not None:
                    raise last_exc
                state = store.load(project_id) or {}
                now = len([e for e in (state.get("episodes") or []) if not e.get("deletedAt")])
                if now <= have:
                    raise RuntimeError(f"Viết tiếp kịch bản không tăng số tập (vẫn {have}/{want_eps})")
                have = now
                _log(job, f"Tiến độ kịch bản: xong {have}/{want_eps} tập")
            state = store.load(project_id) or {}
            target_eps = _target_episodes(state, opts, job)
            if not target_eps:
                raise RuntimeError("Kịch bản tạo ra không có tập nào")
            job["episodeIds"] = [str(e.get("id")) for e in target_eps if e.get("id")]
            episode = target_eps[0]
            episode_id = str(episode["id"])
            job["episodeId"] = episode_id
            titles = "、".join(
                f"Tập {e.get('episodeNumber')} “{e.get('title') or ''}”" for e in target_eps[:3]
            )
            more = f" và các tập khác ({len(target_eps)} tập)" if len(target_eps) > 3 else f" tổng {len(target_eps)} tập"
            _set_step(job, "script", "done", f"{titles}{more}")
            _log(job, f"Kịch bản đã sẵn sàng: {len(target_eps)} tập")
            _save_job(store, project_id, job)
        else:
            state = store.load(project_id) or {}
            target_eps = _target_episodes(state, opts, job)
            if not target_eps:
                raise RuntimeError("Không chạy tiếp được: không tìm thấy tập kịch bản")
            job["episodeIds"] = [str(e.get("id")) for e in target_eps if e.get("id")]
            episode = target_eps[0]
            episode_id = str(episode["id"])
            job["episodeId"] = episode_id

        # 3) confirm — lock all target episodes (re-run if any still draft after expansion)
        need_confirm = [e for e in target_eps if str(e.get("status") or "") != "confirmed"]
        if need_confirm or not _step_finished(job, "confirm"):
            _set_step(job, "confirm", "running")
            _save_job(store, project_id, job)
            ids = [str(e["id"]) for e in target_eps if e.get("id")]
            set_episode_status(store, project_id, ids, "confirmed")
            job["episodeIds"] = ids
            _set_step(job, "confirm", "done", f"{len(ids)} tập")
            _log(job, f"Đã chốt {len(ids)} tập")
            _save_job(store, project_id, job)

        # 4) entity images — full cast / scenes / props with QA bar
        if not _step_finished(job, "entities"):
            if opts.get("generateEntities"):
                _set_step(job, "entities", "running")
                _log(job, "Đang tạo ảnh tham chiếu nhân vật/bối cảnh/đạo cụ (không đạt kiểm tra sẽ tự làm lại kỹ hơn)…")
                _save_job(store, project_id, job)
                state = store.load(project_id) or {}
                entities = [e for e in (state.get("entities") or []) if not e.get("deletedAt")]
                ep_nums = {int(e.get("episodeNumber") or 0) for e in target_eps}
                scoped = [
                    e
                    for e in entities
                    if not e.get("episodes")
                    or any(int(n) in ep_nums for n in (e.get("episodes") or []))
                ]
                chars = [e for e in scoped if e.get("kind") == "character"][
                    : int(opts.get("maxCharacters") or 24)
                ]
                scenes = [e for e in scoped if e.get("kind") == "scene"][
                    : int(opts.get("maxScenes") or 24)
                ]
                props = [e for e in scoped if e.get("kind") == "prop"][
                    : int(opts.get("maxProps") or 24)
                ]
                targets = chars + scenes + props
                total_n = len(targets)
                _log(
                    job,
                    f"Tổng {total_n} ảnh tư liệu (nhân vật {len(chars)} + bối cảnh {len(scenes)} + đạo cụ {len(props)})",
                )
                _set_step(job, "entities", "running", f"0/{total_n}")
                _save_job(store, project_id, job)

                def _ent_live(eid: str) -> dict[str, Any] | None:
                    st2 = store.load(project_id) or {}
                    return next(
                        (
                            x
                            for x in (st2.get("entities") or [])
                            if x.get("id") == eid and not x.get("deletedAt")
                        ),
                        None,
                    )

                def _ent_qa_ok(ent: dict[str, Any] | None) -> bool:
                    if not ent or not ent.get("selectedImageId"):
                        return False
                    img = next(
                        (
                            i
                            for i in (ent.get("images") or [])
                            if i.get("id") == ent.get("selectedImageId")
                        ),
                        None,
                    )
                    if not img:
                        return False
                    if img.get("qaPass") is True:
                        return True
                    if not opts.get("requireEntityQa", True):
                        return True
                    qa = img.get("qa") or {}
                    if qa.get("skipped"):
                        return True
                    return False

                ok_n = sum(1 for e in targets if _ent_qa_ok(_ent_live(str(e.get("id")))))
                for idx, ent in enumerate(targets, start=1):
                    eid = str(ent.get("id") or "")
                    name = ent.get("name") or eid
                    kind_label = {"character": "Nhân vật", "scene": "Bối cảnh", "prop": "Đạo cụ"}.get(
                        ent.get("kind"), "Tư liệu"
                    )
                    live = _ent_live(eid)
                    if _ent_qa_ok(live):
                        _log(job, f"Ảnh đã đạt, bỏ qua {idx}/{total_n}: {name}")
                        _set_step(job, "entities", "running", f"{ok_n}/{total_n} · đã có “{name}”")
                        _save_job(store, project_id, job)
                        continue
                    # Injury ladder already exhausted — do not burn more attempts on re-runs.
                    live_img = None
                    if live and live.get("selectedImageId"):
                        live_img = next(
                            (
                                i
                                for i in (live.get("images") or [])
                                if i.get("id") == live.get("selectedImageId")
                            ),
                            None,
                        )
                    if live and live.get("qaFailed") and ((live_img or {}).get("qa") or {}).get(
                        "ladderExhausted"
                    ):
                        _log(
                            job,
                            f"Đã thử hết cách, bỏ qua làm lại {idx}/{total_n}: {name}",
                            ok=False,
                        )
                        _set_step(job, "entities", "running", f"{ok_n}/{total_n} · “{name}” đã hết lượt thử")
                        _save_job(store, project_id, job)
                        continue
                    t0 = time.time()
                    _set_step(
                        job,
                        "entities",
                        "running",
                        f"{idx - 1}/{total_n} · đang tạo {kind_label} “{name}”",
                    )
                    _log(job, f"Bắt đầu tạo ảnh {idx}/{total_n}: {kind_label} “{name}”…")
                    _save_job(store, project_id, job)
                    try:
                        version = generate_entity_image(
                            store,
                            project_id,
                            eid,
                            force_illustration=bool(opts.get("forceIllustration")),
                        )
                        took = int(time.time() - t0)
                        qa = (version or {}).get("qa") or {}
                        if (version or {}).get("qaPass"):
                            ok_n += 1
                            _log(
                                job,
                                f"Ảnh đạt {idx}/{total_n}: {name} ({took} giây, score={qa.get('score')}, attempts={qa.get('attempts')})",
                            )
                        else:
                            _log(
                                job,
                                f"Ảnh chưa đạt {idx}/{total_n}: {name} ({took} giây, reason={qa.get('reason')})",
                                ok=False,
                            )
                        _set_step(job, "entities", "running", f"{ok_n}/{total_n} · 「{name}」")
                        _save_job(store, project_id, job)
                    except Exception as exc:
                        took = int(time.time() - t0)
                        _log(job, f"Tạo ảnh lỗi {idx}/{total_n} ({name}, {took} giây): {exc}", ok=False)
                        _set_step(job, "entities", "running", f"{ok_n}/{total_n} · “{name}” lỗi")
                        _save_job(store, project_id, job)

                ok_n = sum(1 for e in targets if _ent_qa_ok(_ent_live(str(e.get("id")))))
                char_ok = sum(1 for e in chars if _ent_qa_ok(_ent_live(str(e.get("id")))))
                if total_n and ok_n < total_n:
                    if opts.get("requireEntityQa", True) and char_ok < 1:
                        _set_step(job, "entities", "failed", f"{ok_n}/{total_n}")
                        raise RuntimeError(
                            f"Tư liệu không đạt kiểm tra ({ok_n}/{total_n}, nhân vật đạt {char_ok}/{len(chars)}). Đã chặn bước dựng video; hãy kiểm tra máy tạo ảnh và thử lại."
                        )
                    _log(
                        job,
                        f"Ảnh tư liệu đạt một phần ({ok_n}/{total_n}, nhân vật {char_ok}/{len(chars)}), tiếp tục phân cảnh",
                        ok=False,
                    )
                    _set_step(job, "entities", "done", f"{ok_n}/{total_n} partial")
                else:
                    _set_step(job, "entities", "done", f"{ok_n}/{total_n}")
            else:
                _set_step(job, "entities", "skipped")
                _log(job, "Bỏ qua tạo ảnh tư liệu, video sau sẽ tạo chủ yếu từ mô tả chữ")
            _save_job(store, project_id, job)

        target_ids = {str(e.get("id")) for e in target_eps if e.get("id")}
        max_shots = max(12, min(30, int(opts.get("maxShots") or 24)))

        # 5) storyboard — every target episode
        if not _step_finished(job, "storyboard"):
            _set_step(job, "storyboard", "running")
            _log(job, f"Đang tách phân cảnh cho {len(target_eps)} tập…")
            _save_job(store, project_id, job)
            total_shots = 0
            # Density floor: skip only when an episode already has a dense board.
            density_floor = max(12, min(max_shots, 12))
            for ep in target_eps:
                eid = str(ep.get("id") or "")
                if not eid:
                    continue
                state = store.load(project_id) or {}
                existing = [
                    s
                    for s in (state.get("shots") or [])
                    if s.get("episodeId") == eid and not s.get("deletedAt")
                ]
                existing_dur = sum(int(s.get("duration") or 0) for s in existing)
                if existing and len(existing) >= density_floor and existing_dur >= 180:
                    total_shots += min(len(existing), max_shots)
                    _log(
                        job,
                        f"Tập {ep.get('episodeNumber')} đã có phân cảnh chi tiết ({len(existing)} cảnh / {existing_dur} giây), bỏ qua",
                    )
                    continue
                if existing:
                    _log(
                        job,
                        f"Tập {ep.get('episodeNumber')} phân cảnh cũ quá thưa ({len(existing)} cảnh / {existing_dur} giây), tách lại theo 12–30 cảnh / 3–6 phút…",
                    )
                _log(job, f"Tách phân cảnh: tập {ep.get('episodeNumber')} “{ep.get('title') or ''}”…")
                _set_step(job, "storyboard", "running", f"Tập {ep.get('episodeNumber')}")
                _save_job(store, project_id, job)
                shots = generate_storyboard(store, project_id, eid)
                if len(shots) > max_shots:
                    keep_ids = {s["id"] for s in shots[:max_shots]}
                    state = store.load(project_id) or {}
                    trimmed = []
                    for s in state.get("shots") or []:
                        if s.get("episodeId") != eid:
                            trimmed.append(s)
                        elif s.get("id") in keep_ids:
                            trimmed.append(s)
                        else:
                            trimmed.append({**s, "deletedAt": _now()})
                    state["shots"] = trimmed
                    store.save(state)
                    shots = shots[:max_shots]
                    _log(job, f"Tập {ep.get('episodeNumber')} chỉ giữ {max_shots} cảnh đầu")
                shot_dur = sum(int(s.get("duration") or 0) for s in shots)
                total_shots += len(shots)
                _log(
                    job,
                    f"Tập {ep.get('episodeNumber')} đã tách xong: {len(shots)} cảnh / khoảng {shot_dur} giây",
                )
            _set_step(job, "storyboard", "done", f"{len(target_eps)} tập / {total_shots} cảnh")
            _log(job, f"Đã tách xong phân cảnh: {len(target_eps)} tập, {total_shots} cảnh")
            _save_job(store, project_id, job)

        state = store.load(project_id) or {}
        shots = [
            s
            for s in (state.get("shots") or [])
            if s.get("episodeId") in target_ids and not s.get("deletedAt")
        ]
        # Cap per episode for resume / video stage.
        by_ep: dict[str, list[dict[str, Any]]] = {}
        for s in shots:
            by_ep.setdefault(str(s.get("episodeId")), []).append(s)
        capped: list[dict[str, Any]] = []
        for eid, group in by_ep.items():
            group.sort(key=lambda x: int(x.get("shotOrder") or 0))
            capped.extend(group[:max_shots])
        shots = capped

        # 6) videos — segment leads with prompt-fit QA revise loop
        if not _step_finished(job, "videos"):
            _set_step(job, "videos", "running")
            models = seedance_models() or []
            model = str(opts.get("model") or "").strip()
            if not model:
                try:
                    model = resolve_video_model("")
                except Exception:
                    model = ""
            if not model:
                pro = next(
                    (
                        m
                        for m in models
                        if "fast" not in str(m.get("id") or "").lower()
                        and "mini" not in str(m.get("id") or "").lower()
                    ),
                    None,
                )
                fast = next((m for m in models if "fast" in str(m.get("id") or "")), None)
                model = (pro or fast or (models[0] if models else {})).get("id") or "MiniMax-Hailuo-02 / H3"
            resolution = str(opts.get("resolution") or "720p")
            text_only = bool(opts.get("textOnlyVideo"))
            require_vqa = bool(opts.get("requireVideoQa", True))

            # Prefer segment-level generation (segment desk); fall back to per-shot.
            segment_jobs: list[dict[str, Any]] = []
            for ep in target_eps:
                eid = str(ep.get("id") or "")
                if not eid:
                    continue
                ep_shots = [
                    s
                    for s in shots
                    if str(s.get("episodeId") or "") == eid and not s.get("deletedAt")
                ]
                segs = group_shots_by_segment(ep_shots)
                if segs:
                    for seg in segs:
                        segment_jobs.append(
                            {
                                "episodeId": eid,
                                "episodeNumber": ep.get("episodeNumber"),
                                "segmentOrder": int(seg.get("segmentOrder") or 0),
                                "leadId": str((seg.get("lead") or {}).get("id") or ""),
                            }
                        )
                else:
                    for s in ep_shots:
                        if s.get("isSegmentLead") or int(s.get("beatIndex") or 0) in {0, 1}:
                            segment_jobs.append(
                                {
                                    "episodeId": eid,
                                    "episodeNumber": ep.get("episodeNumber"),
                                    "segmentOrder": int(s.get("segmentOrder") or s.get("shotOrder") or 0),
                                    "leadId": str(s.get("id") or ""),
                                    "shotOnly": True,
                                }
                            )

            total_segs = len(segment_jobs) or len(shots)
            _log(
                job,
                f"Bắt đầu tạo video: {len(target_eps)} tập / {total_segs} đoạn (model={model}, {resolution}, QA={'on' if require_vqa else 'off'})…",
            )
            _save_job(store, project_id, job)

            ok_vids = 0
            fail_vids = 0
            if segment_jobs and require_vqa:
                from concurrent.futures import ThreadPoolExecutor, as_completed

                from drama_service import (
                    entity_ref_qa_blockers,
                    fill_entity_stills,
                    reset_zombie_generating_shots,
                )

                # Clear deploy/crash zombies so we do not spin on「正在生成」forever.
                zapped = reset_zombie_generating_shots(store, project_id)
                if zapped:
                    _log(job, f"Đã đặt lại {zapped} trạng thái dựng bị treo, tiếp tục gửi")

                remaining = list(segment_jobs)
                cycles = 0
                # Bounded parallel segments — same QA path; overlaps wait only.
                # Align with STUDIO_MEDIA_WORKERS / mediaJobWorkers (default 3, max 4).
                import os as _os

                _raw_par = (
                    str((opts or {}).get("videoParallel") or "").strip()
                    or (_os.environ.get("STUDIO_VIDEO_PARALLEL") or "").strip()
                    or (_os.environ.get("STUDIO_MEDIA_WORKERS") or "").strip()
                    or "3"
                )
                try:
                    video_parallel = max(1, min(4, int(_raw_par)))
                except Exception:
                    video_parallel = 3
                _log(job, f"Số video dựng song song={video_parallel} (vẫn bật kiểm tra chất lượng)")

                def _produce_one_segment(job_seg: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
                    """Returns (ok|defer|fail, job_seg, message)."""
                    so = int(job_seg.get("segmentOrder") or 0)
                    eid = str(job_seg.get("episodeId") or "")
                    epn = job_seg.get("episodeNumber")
                    st = store.load(project_id) or {}
                    ents = {
                        e["id"]: e for e in (st.get("entities") or []) if not e.get("deletedAt")
                    }
                    ep_shots = [
                        s
                        for s in (st.get("shots") or [])
                        if str(s.get("episodeId") or "") == eid
                        and int(s.get("segmentOrder") or 0) == so
                        and not s.get("deletedAt")
                    ]
                    ref_ids: list[str] = []
                    for s in ep_shots:
                        for rid in s.get("referenceEntityIds") or []:
                            if rid not in ref_ids:
                                ref_ids.append(rid)
                    blockers = entity_ref_qa_blockers(ents, ref_ids) if not text_only else []
                    if blockers:
                        try:
                            fill_entity_stills(
                                store,
                                project_id,
                                entity_ids=[str(b.get("entityId") or "") for b in blockers],
                                kinds=["character", "scene", "prop"],
                                only_missing=True,
                                wait_generate=False,
                            )
                        except Exception as exc:
                            return ("defer", job_seg, f"Tập {epn} đoạn {so} gửi tạo ảnh thất bại: {exc}")
                        names = "、".join(
                            str(b.get("name") or b.get("entityId") or "") for b in blockers[:4]
                        )
                        return ("defer", job_seg, f"Tập {epn} đoạn {so} đang chờ tư liệu: {names}")
                    try:
                        if job_seg.get("shotOnly") and job_seg.get("leadId"):
                            lead_id = str(job_seg["leadId"])
                            try:
                                start_shot_video(
                                    store,
                                    project_id,
                                    lead_id,
                                    model=model,
                                    resolution=resolution,
                                    skip_refs=text_only,
                                )
                            except RuntimeError as exc:
                                if "Đang tạo" not in str(exc):
                                    raise
                            finished = _wait_shots(
                                store,
                                project_id,
                                [lead_id],
                                timeout_s=1200,
                                job=None,
                            )
                            lead = finished[0] if finished else {}
                            if lead.get("status") == "success":
                                return ("ok", job_seg, f"Đoạn đạt: tập {epn} · đoạn {so}")
                            return (
                                "fail",
                                job_seg,
                                f"Đoạn lỗi: tập {epn} đoạn {so}: {lead.get('error')}",
                            )
                        try:
                            ensure_segment_video_qa(
                                store,
                                project_id,
                                eid,
                                so,
                                model=model,
                                resolution=resolution,
                                skip_refs=text_only,
                            )
                        except RuntimeError as exc:
                            msg = str(exc)
                            if "Đang tạo" not in msg:
                                raise
                            # Wait out the in-flight render instead of counting as fail.
                            lead_id = str(job_seg.get("leadId") or "")
                            if not lead_id and ep_shots:
                                lead = next(
                                    (
                                        s
                                        for s in ep_shots
                                        if s.get("isSegmentLead")
                                        or int(s.get("beatIndex") or 0) in {0, 1}
                                    ),
                                    ep_shots[0],
                                )
                                lead_id = str(lead.get("id") or "")
                            if lead_id:
                                finished = _wait_shots(
                                    store,
                                    project_id,
                                    [lead_id],
                                    timeout_s=1200,
                                    job=None,
                                )
                                lead = finished[0] if finished else {}
                                if lead.get("status") == "success":
                                    # Re-enter QA path once the take lands.
                                    ensure_segment_video_qa(
                                        store,
                                        project_id,
                                        eid,
                                        so,
                                        model=model,
                                        resolution=resolution,
                                        skip_refs=text_only,
                                    )
                                    return ("ok", job_seg, f"Đoạn đạt: tập {epn} · đoạn {so}")
                                return (
                                    "fail",
                                    job_seg,
                                    f"Đoạn chưa đạt: tập {epn} đoạn {so} — {lead.get('error') or msg}",
                                )
                            raise
                        return ("ok", job_seg, f"Đoạn đạt: tập {epn} · đoạn {so}")
                    except Exception as exc:
                        err: BaseException | None = exc
                        while err is not None:  # out of money or quota: more rounds would only fail the same way
                            if type(err).__name__ == "MeteringError":
                                return ("halt", job_seg, f"Dừng làm phim: {exc}")
                            err = err.__cause__ or err.__context__
                        return ("fail", job_seg, f"Đoạn chưa đạt: tập {epn} đoạn {so} — {exc}")

                halted = ""
                max_video_cycles = max(1, int(_cfg_default("autoProduceMaxVideoCycles", 3)))
                while remaining:
                    if _job_cancelled(store, project_id, job_id):
                        _log(job, "Quy trình đã tạm dừng, ngừng vòng dựng video")
                        return
                    cycles += 1
                    if cycles > 1:
                        zapped = reset_zombie_generating_shots(store, project_id)
                        if zapped:
                            _log(job, f"Trước vòng {cycles} đã đặt lại {zapped} trạng thái bị treo")
                    deferred: list[dict[str, Any]] = []
                    batch = remaining
                    _set_step(
                        job,
                        "videos",
                        "running",
                        f"Dựng video {ok_vids}/{total_segs} · song song ≤{video_parallel} · vòng {cycles}",
                    )
                    _log(
                        job,
                        f"Dựng + kiểm tra: vòng {cycles}, còn {len(batch)} đoạn (song song {min(video_parallel, len(batch))})…",
                    )
                    _save_job(store, project_id, job)
                    with ThreadPoolExecutor(max_workers=min(video_parallel, len(batch))) as pool:
                        futs = [pool.submit(contextvars.copy_context().run, _produce_one_segment, js) for js in batch]
                        for fut in as_completed(futs):
                            if _job_cancelled(store, project_id, job_id):
                                _log(job, "Quy trình đã tạm dừng, ngừng vòng dựng video")
                                return
                            kind, job_seg, msg = fut.result()
                            if kind == "ok":
                                ok_vids += 1
                                _log(job, msg)
                            elif kind == "halt":
                                halted = msg
                                deferred.append(job_seg)
                                _log(job, msg, ok=False)
                            elif kind == "defer":
                                deferred.append(job_seg)
                                _log(job, msg, ok=False)
                            else:
                                fail_vids += 1
                                deferred.append(job_seg)
                                _log(job, msg, ok=False)
                            _set_step(job, "videos", "running", f"{ok_vids}/{total_segs}")
                            _save_job(store, project_id, job)
                    if not deferred:
                        break
                    if halted:
                        break
                    # Every round of a failing segment is paid work: stop after a few, whatever else succeeded.
                    if cycles >= max_video_cycles:
                        _log(job, f"Đã thử {cycles} vòng mà còn {len(deferred)} đoạn chưa đạt, dừng lại để khỏi tốn thêm. Bạn có thể sửa lời nhắc rồi làm lại các đoạn này.", ok=False)
                        break
                    _log(
                        job,
                        f"Vòng này còn {len(deferred)}/{total_segs} đoạn chưa đạt, tiếp tục tạo hoặc thử lại (vòng {cycles})",
                        ok=False,
                    )
                    _set_step(job, "videos", "running", f"Vòng lặp {ok_vids}/{total_segs} · còn {len(deferred)}")
                    _save_job(store, project_id, job)
                    remaining = deferred
                    time.sleep(12)
            else:
                # Legacy per-shot path (no segment QA)
                shot_ids = [s["id"] for s in shots]
                wait_s = min(7200, max(1200, 180 * max(1, len(shot_ids))))
                for shot in shots:
                    status = shot.get("status")
                    if status in {"success", "generating"} and (
                        shot.get("selectedVideoId") or shot.get("providerTaskId")
                    ):
                        continue
                    try:
                        start_shot_video(
                            store,
                            project_id,
                            shot["id"],
                            model=model,
                            resolution=resolution,
                            skip_refs=text_only,
                        )
                    except Exception as exc:
                        _log(job, f"Gửi cảnh quay thất bại: {exc}", ok=False)
                    time.sleep(1.5)
                finished = _wait_shots(store, project_id, shot_ids, timeout_s=wait_s, job=job)
                ok_vids = sum(
                    1 for s in finished if s.get("status") == "success" and s.get("selectedVideoId")
                )
                fail_vids = sum(1 for s in finished if s.get("status") == "failed")
                total_segs = len(shot_ids)

            _log(job, f"Xong bước video: thành công {ok_vids}/{total_segs}, lỗi {fail_vids}")
            if ok_vids <= 0:
                _set_step(job, "videos", "failed", f"Thành công {ok_vids}/{total_segs}")
                raise RuntimeError(
                    f"Tất cả video phân cảnh đều lỗi (thành công {ok_vids}/{total_segs}), đã dừng lồng tiếng và xuất phim."
                )
            if ok_vids < total_segs:
                _log(
                    job,
                    f"Một số đoạn bị lỗi (thành công {ok_vids}/{total_segs}), tiếp tục lồng tiếng/xuất với các đoạn thành công",
                    ok=False,
                )
            _set_step(job, "videos", "done", f"{ok_vids}/{total_segs}")
            _save_job(store, project_id, job)

        # 7) audio — BGM per episode (optional forced TTS dub)
        if not _step_finished(job, "audio"):
            if not opts.get("skipAudio"):
                _set_step(job, "audio", "running")
                force_dub = bool(opts.get("forceDubbing"))
                try:
                    for ep in target_eps:
                        eid = str(ep.get("id") or "")
                        if not eid:
                            continue
                        state = store.load(project_id) or {}
                        ep_shots = [
                            s
                            for s in (state.get("shots") or [])
                            if s.get("episodeId") == eid and not s.get("deletedAt")
                        ]
                        if not ep_shots:
                            continue
                        has_inline = any(str(s.get("dialogue") or "").strip() for s in ep_shots)
                        audios = [a for a in (state.get("audios") or []) if a.get("episodeId") != eid]
                        total_dur = sum(max(4, int(s.get("duration") or 7)) for s in ep_shots) or 40
                        bgm_rel = f"media/audio/{eid}-bgm.mp3"
                        bgm_meta = generate_bgm_mp3(
                            store._dir(project_id) / bgm_rel,
                            duration_sec=max(24.0, float(total_dur) + 6),
                            mood="drama",
                        )
                        store.persist_media(project_id, bgm_rel)
                        audios.append(
                            {
                                "id": f"{eid}-bgm",
                                "episodeId": eid,
                                "kind": "bgm",
                                "path": bgm_rel,
                                "url": f"/api/media/{project_id}/{bgm_rel}",
                                "provider": bgm_meta.get("provider"),
                                "bytes": bgm_meta.get("bytes"),
                                "updatedAt": _now(),
                            }
                        )
                        if force_dub and not has_inline:
                            lines = dialogue_lines_for_episode((ep or {}).get("content") or "", ep_shots)
                            if lines:
                                _log(job, f"Tập {ep.get('episodeNumber')}: đang lồng tiếng theo từng nhân vật…")
                                rel = f"media/audio/{eid}.mp3"
                                out = store._dir(project_id) / rel
                                meta = synthesize_dialogue_mp3(lines, out)
                                store.persist_media(project_id, rel)
                                audios.append(
                                    {
                                        "id": eid,
                                        "episodeId": eid,
                                        "kind": "dialogue",
                                        "path": rel,
                                        "url": f"/api/media/{project_id}/{rel}",
                                        "lines": len(lines),
                                        "mode": meta.get("mode") or "dialogue",
                                        "voices": meta.get("voices") or [],
                                        "provider": meta.get("provider"),
                                        "bytes": meta.get("bytes"),
                                        "updatedAt": _now(),
                                    }
                                )
                        state = store.load(project_id) or {}
                        state["audios"] = audios
                        store.save(state)
                        _log(job, f"Tập {ep.get('episodeNumber')} đã ghép nhạc xong")
                    _set_step(job, "audio", "done", f"{len(target_eps)} tập nhạc nền")
                    _log(job, f"Đã ghép nhạc: {len(target_eps)} tập")
                except Exception as exc:
                    _set_step(job, "audio", "failed", str(exc)[:120])
                    raise RuntimeError(f"Chưa ghép được nhạc, đã dừng xuất: {exc}") from exc
            else:
                _set_step(job, "audio", "skipped")
            _save_job(store, project_id, job)

        # 8) export — one final cut per episode
        if not _step_finished(job, "export"):
            if not opts.get("skipExport"):
                _set_step(job, "export", "running")
                _log(job, f"Đang dựng và xuất {len(target_eps)} tập phim…")
                _save_job(store, project_id, job)
                exports: list[dict[str, Any]] = list(job.get("exports") or [])
                exported_ids = {str(x.get("episodeId")) for x in exports if x.get("episodeId")}
                for ep in target_eps:
                    eid = str(ep.get("id") or "")
                    if not eid:
                        continue
                    if eid in exported_ids:
                        _log(job, f"Tập {ep.get('episodeNumber')} đã có phim, bỏ qua")
                        continue
                    state = store.load(project_id) or {}
                    ep_shots = [
                        s
                        for s in (state.get("shots") or [])
                        if s.get("episodeId") == eid and not s.get("deletedAt")
                    ]
                    ready = [
                        s
                        for s in ep_shots
                        if s.get("status") == "success" and s.get("selectedVideoId")
                    ]
                    if not ready:
                        _log(
                            job,
                            f"Tập {ep.get('episodeNumber')} không có video dùng được, không xuất",
                            ok=False,
                        )
                        continue
                    if len(ready) < len(ep_shots):
                        _log(
                            job,
                            f"Tập {ep.get('episodeNumber')} thiếu video một số cảnh ({len(ready)}/{len(ep_shots)}), chỉ xuất các cảnh thành công",
                            ok=False,
                        )
                    _set_step(job, "export", "running", f"Tập {ep.get('episodeNumber')}")
                    _save_job(store, project_id, job)
                    ensure_edit_draft(store, project_id, eid)
                    result = export_edit_mp4(store, project_id, eid)
                    if not (result.get("path") or result.get("url")):
                        _log(job, f"Tập {ep.get('episodeNumber')} xuất xong nhưng không có đường dẫn", ok=False)
                        continue
                    item = {
                        "episodeId": eid,
                        "episodeNumber": ep.get("episodeNumber"),
                        "title": ep.get("title") or "",
                        "path": result.get("path") or "",
                        "url": result.get("url") or "",
                    }
                    exports.append(item)
                    exported_ids.add(eid)
                    job["exports"] = exports
                    job["exportPath"] = item["path"]
                    job["exportUrl"] = item["url"]
                    _log(job, f"Phim tập {ep.get('episodeNumber')}: {item['url'] or item['path']}")
                    _save_job(store, project_id, job)
                if not exports:
                    raise RuntimeError("Xuất phim thất bại: không có bản phim nào")
                job["exports"] = exports
                job["exportPath"] = exports[0].get("path") or ""
                job["exportUrl"] = exports[0].get("url") or ""
                # Continuous play: stitch all episode finals into one series file.
                if len(exports) >= 2:
                    _log(job, f"Đang ghép {len(exports)} tập thành một bản phát liền mạch…")
                    _save_job(store, project_id, job)
                    series = _concat_series_exports(store, project_id, exports)
                    if series:
                        job["seriesPath"] = series["path"]
                        job["seriesUrl"] = series["url"]
                        job["exportPath"] = series["path"]
                        job["exportUrl"] = series["url"]
                        _log(job, f"Bản phát liền mạch đã sẵn sàng: {series['url']}")
                    else:
                        _log(job, "Chưa ghép liền mạch được (vẫn giữ bản từng tập)", ok=False)
                _set_step(job, "export", "done", f"{len(exports)}/{len(target_eps)} tập thành phim")
                _log(job, f"Đã xuất xong: {len(exports)}/{len(target_eps)} tập")
            else:
                _set_step(job, "export", "skipped")

        job["status"] = "success"
        job["error"] = None
        n_done = len(job.get("exports") or []) or len(target_eps)
        _log(job, f"Hoàn tất toàn bộ quy trình: {n_done} tập phim ngắn" + (f"; phát liền mạch {job.get('seriesUrl')}" if job.get("seriesUrl") else ""))
        _save_job(store, project_id, job)
    except Exception as exc:
        text = str(exc)
        resumes = int(job.get("autoResumeCount") or 0)
        retryable = any(s in text for s in ("Tư liệu không đạt kiểm tra", "Tất cả video phân cảnh đều lỗi", "Xuất phim thất bại"))
        if retryable and resumes < _AUTO_RESUME_MAX:
            job["autoResumeCount"] = resumes + 1
            job["status"] = "running"
            job["error"] = text
            step_id = str(job.get("step") or "entities")
            _set_step(job, step_id, "pending", f"Chạy tiếp {resumes + 1}/{_AUTO_RESUME_MAX}")
            _log(
                job,
                f"Chưa xong, sẽ tự chạy tiếp từ “{step_id}” ({resumes + 1}/{_AUTO_RESUME_MAX}): {text}",
                ok=False,
            )
        else:
            job["status"] = "failed"
            job["error"] = text
            if job.get("step"):
                _set_step(job, str(job["step"]), "failed", text[:160])
            _log(job, f"Quy trình thất bại: {text}", ok=False)
        try:
            _save_job(store, project_id, job)
        except Exception:
            pass
    finally:
        with _WORKERS_LOCK:
            current = _WORKERS.get(project_id)
            if current is threading.current_thread():
                _WORKERS.pop(project_id, None)
