"""Provider clients for TikTok and YouTube: profile lookup, video upload, status polling, error mapping.

Everything talks to the network through an injected ``Transport`` (tests use a fake; real traffic
is never made from the test-suite). Provider failures are turned into ``PublishError`` carrying a
*category* the UI can explain to the user and a short machine ``code`` taken from the provider:

    policy     the platform rejected the content / account for a policy reason (copyright, spam, ban...)
    auth       token revoked/expired or scope missing  -> the user must reconnect the account
    quota      daily/API quota or posting cap reached  -> try later
    media      the file/metadata is invalid (format, duration, size, title...)
    config     the platform app itself is restricted (e.g. TikTok app not audited yet)
    transient  temporary provider/network problem      -> retried automatically
    unknown    anything else (the provider code is shown as-is)

Provider response bodies are never logged; only the short code/reason ends up in a job.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from typing import Any, BinaryIO

# --------------------------------------------------------------------------- transport


class Transport(ABC):
    @abstractmethod
    def post_form(self, url: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
        """POST application/x-www-form-urlencoded; return (http_status, parsed_json_or_{})."""

    def request(self, method: str, url: str, *, headers: dict[str, str] | None = None,
                json_body: Any = None, data: bytes | None = None) -> tuple[int, dict[str, str], dict[str, Any]]:
        """Generic call -> (status, lower-cased response headers, parsed JSON or {}). 0 = network failure."""
        raise NotImplementedError


class UrllibTransport(Transport):
    def post_form(self, url: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
        status, _h, body = self._do("POST", url, {"Content-Type": "application/x-www-form-urlencoded",
                                                  "Accept": "application/json"},
                                    urllib.parse.urlencode(data).encode(), 15)
        return status, body

    def request(self, method, url, *, headers=None, json_body=None, data=None):
        hdrs = dict(headers or {})
        if json_body is not None:
            data = json.dumps(json_body).encode()
            hdrs.setdefault("Content-Type", "application/json; charset=UTF-8")
        return self._do(method, url, hdrs, data, 120 if data and len(data) > 65536 else 30)

    @staticmethod
    def _do(method, url, headers, data, timeout):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status, raw, hdrs = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as exc:
            status, raw, hdrs = exc.code, exc.read(), exc.headers
        except Exception:
            return 0, {}, {}
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}
        return status, {k.lower(): v for k, v in hdrs.items()}, body if isinstance(body, dict) else {}


# --------------------------------------------------------------------------- errors


class PublishError(Exception):
    def __init__(self, category: str, code: str, detail: str = "", retryable: bool = False) -> None:
        super().__init__(f"{category}:{code}")
        self.category, self.code, self.detail, self.retryable = category, code, detail[:200], retryable


def _short(value: Any) -> str:
    return str(value or "")[:200]


def _http_error(status: int) -> PublishError:
    if status == 0 or status >= 500 or status == 429:
        return PublishError("transient", f"http_{status}", retryable=True)
    if status in (401, 403):
        return PublishError("auth", f"http_{status}")
    return PublishError("unknown", f"http_{status}")


# --------------------------------------------------------------------------- YouTube

_YT_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
_YT_API = "https://www.googleapis.com/youtube/v3"
YT_CHUNK = 8 * 1024 * 1024  # multiple of 256 KiB, as the resumable protocol requires

_YT_REASON = {
    "quotaExceeded": "quota", "dailyLimitExceeded": "quota", "rateLimitExceeded": "quota",
    "uploadLimitExceeded": "quota", "userRateLimitExceeded": "quota",
    "authError": "auth", "unauthorized": "auth", "youtubeSignupRequired": "auth", "insufficientPermissions": "auth",
    "forbidden": "policy", "channelClosed": "policy", "channelSuspended": "policy", "channelForbidden": "policy",
    "accountClosed": "policy", "accountSuspended": "policy", "videoRejected": "policy",
    "invalidVideoMetadata": "media", "invalidTitle": "media", "invalidDescription": "media", "invalidTags": "media",
    "mediaBodyRequired": "media", "badRequest": "media", "invalidCategoryId": "media",
    "backendError": "transient", "internalError": "transient", "serviceUnavailable": "transient",
}
_YT_REJECTION = {  # videos.status.rejectionReason
    "length": "media", "uploaderAccountClosed": "policy", "uploaderAccountSuspended": "policy",
}  # everything else (copyright, duplicate, inappropriate, termsOfUse, trademark, claim) is policy
_YT_FAILURE = "media"  # videos.status.failureReason: codec, conversion, emptyFile, invalidFile, tooSmall, uploadAborted


def _yt_error(status: int, body: dict[str, Any]) -> PublishError:
    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    reasons = [str(e.get("reason") or "") for e in (err.get("errors") or []) if isinstance(e, dict)]
    for r in reasons:
        if r in _YT_REASON:
            cat = _YT_REASON[r]
            return PublishError(cat, r, _short(err.get("message")), retryable=(cat == "transient"))
    base = _http_error(status)
    if reasons:
        base.code = reasons[0]
    return base


class YouTubeClient:
    provider = "youtube"

    def profile(self, token: str, t: Transport) -> dict[str, str]:
        status, _h, body = t.request("GET", f"{_YT_API}/channels?part=snippet&mine=true",
                                     headers={"Authorization": f"Bearer {token}"})
        items = body.get("items") or []
        if status != 200 or not items:
            raise PublishError("config" if status == 200 else "auth", "no_youtube_channel" if status == 200 else f"http_{status}")
        ch = items[0]
        thumbs = (ch.get("snippet") or {}).get("thumbnails") or {}
        return {"account_id": str(ch.get("id") or ""), "name": _short((ch.get("snippet") or {}).get("title")),
                "avatar": _short((thumbs.get("default") or {}).get("url"))}

    def upload(self, token: str, t: Transport, fh: BinaryIO, size: int, meta: dict[str, Any], scope: str) -> dict[str, str]:
        """Resumable upload. Returns {"ref": video_id}."""
        privacy = {"public": "public", "friends": "unlisted", "private": "private"}.get(str(meta.get("privacy")), "private")
        snippet = {"title": (meta.get("title") or "Untitled")[:100], "description": (meta.get("description") or "")[:5000],
                   "categoryId": "22"}
        if meta.get("tags"):
            snippet["tags"] = [str(x)[:60] for x in meta["tags"]][:30]
        auth = {"Authorization": f"Bearer {token}"}
        status, hdrs, body = t.request(
            "POST", f"{_YT_UPLOAD}?uploadType=resumable&part=snippet,status",
            headers={**auth, "X-Upload-Content-Type": "video/*", "X-Upload-Content-Length": str(size)},
            json_body={"snippet": snippet, "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}})
        if status != 200 or not hdrs.get("location"):
            raise _yt_error(status, body)
        url, sent = hdrs["location"], 0
        while True:
            chunk = fh.read(YT_CHUNK)
            end = sent + len(chunk) - 1
            rng = f"bytes {sent}-{end}/{size}" if chunk else f"bytes */{size}"
            status, h2, body = t.request("PUT", url, data=chunk, headers={**auth, "Content-Length": str(len(chunk)),
                                                                          "Content-Range": rng, "Content-Type": "video/*"})
            sent += len(chunk)
            if status in (200, 201):
                vid = str(body.get("id") or "")
                if not vid:
                    raise PublishError("unknown", "no_video_id")
                return {"ref": vid}
            if status == 308:
                if sent >= size:
                    raise PublishError("transient", "upload_incomplete", retryable=True)
                continue
            raise _yt_error(status, body)

    def poll(self, token: str, t: Transport, ref: str, meta: dict[str, Any]) -> dict[str, Any]:
        status, _h, body = t.request("GET", f"{_YT_API}/videos?part=status&id={urllib.parse.quote(ref)}",
                                     headers={"Authorization": f"Bearer {token}"})
        if status != 200:
            raise _yt_error(status, body)
        items = body.get("items") or []
        if not items:  # deleted/removed by YouTube right after upload
            raise PublishError("policy", "video_removed")
        st = items[0].get("status") or {}
        up = st.get("uploadStatus")
        if up == "processed":
            return {"state": "published", "url": f"https://www.youtube.com/watch?v={ref}"}
        if up == "rejected":
            reason = str(st.get("rejectionReason") or "rejected")
            raise PublishError(_YT_REJECTION.get(reason, "policy"), reason)
        if up == "failed":
            raise PublishError(_YT_FAILURE, str(st.get("failureReason") or "failed"))
        if up == "deleted":
            raise PublishError("policy", "video_removed")
        return {"state": "processing"}


# --------------------------------------------------------------------------- TikTok

_TT = "https://open.tiktokapis.com/v2"
_TT_PRIVACY = {"public": "PUBLIC_TO_EVERYONE", "friends": "MUTUAL_FOLLOW_FRIENDS", "private": "SELF_ONLY"}
_TT_CODE = {
    "spam_risk_user_banned_from_posting": "policy", "spam_risk": "policy", "content_violation": "policy",
    "spam_risk_too_many_posts": "quota", "spam_risk_too_many_pending_share": "quota", "rate_limit_exceeded": "quota",
    "reached_active_user_cap": "quota",
    "access_token_invalid": "auth", "access_token_expired": "auth", "scope_not_authorized": "auth",
    "scope_permission_missed": "auth", "token_not_authorized_for_specified_user": "auth",
    "unaudited_client_can_only_post_to_private_accounts": "config", "url_ownership_unverified": "config",
    "privacy_level_option_mismatch": "config",
    "file_format_check_failed": "media", "duration_check_failed": "media", "frame_rate_check_failed": "media",
    "picture_size_check_failed": "media", "invalid_file_upload": "media", "invalid_params": "media",
    "video_pull_failed": "transient", "internal_error": "transient", "internal": "transient", "timeout": "transient",
    "publish_cancelled": "unknown",
}


def _tt_error(status: int, body: dict[str, Any], fallback: str = "") -> PublishError:
    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    code = str(err.get("code") or fallback or "")
    if code and code != "ok":
        cat = _TT_CODE.get(code)
        if cat:
            return PublishError(cat, code, _short(err.get("message")), retryable=(cat == "transient"))
        return PublishError("unknown", code, _short(err.get("message")))
    return _http_error(status)


class TikTokClient:
    provider = "tiktok"
    CHUNK = 10 * 1024 * 1024

    def profile(self, token: str, t: Transport) -> dict[str, str]:
        status, _h, body = t.request("GET", f"{_TT}/user/info/?fields=open_id,display_name,avatar_url",
                                     headers={"Authorization": f"Bearer {token}"})
        user = ((body.get("data") or {}).get("user")) or {}
        if status != 200 or not user.get("open_id"):
            raise _tt_error(status, body)
        return {"account_id": str(user["open_id"]), "name": _short(user.get("display_name")),
                "avatar": _short(user.get("avatar_url"))}

    def upload(self, token: str, t: Transport, fh: BinaryIO, size: int, meta: dict[str, Any], scope: str) -> dict[str, str]:
        auth = {"Authorization": f"Bearer {token}"}
        direct = "video.publish" in (scope or "")
        chunk = size if size < 5 * 1024 * 1024 else self.CHUNK
        total = max(1, size // chunk)  # the remainder is folded into the last chunk
        source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk if total > 1 else size,
                  "total_chunk_count": total}
        adjusted = False
        if direct:
            status, _h, body = t.request("POST", f"{_TT}/post/publish/creator_info/query/", headers=auth, json_body={})
            if status != 200 or (body.get("error") or {}).get("code") not in ("ok", None, ""):
                raise _tt_error(status, body)
            info = body.get("data") or {}
            options = info.get("privacy_level_options") or []
            want = _TT_PRIVACY.get(str(meta.get("privacy")), "SELF_ONLY")
            level = want if want in options else ("SELF_ONLY" if "SELF_ONLY" in options else (options[0] if options else want))
            adjusted = level != want
            post_info = {"title": (meta.get("title") or "")[:2200], "privacy_level": level,
                         "disable_duet": False, "disable_comment": False, "disable_stitch": False}
            if meta.get("description"):
                post_info["title"] = f"{post_info['title']}\n{meta['description']}"[:2200]
            payload = {"post_info": post_info, "source_info": source}
            url = f"{_TT}/post/publish/video/init/"
        else:
            payload, url = {"source_info": source}, f"{_TT}/post/publish/inbox/video/init/"
        status, _h, body = t.request("POST", url, headers=auth, json_body=payload)
        data = body.get("data") or {}
        if status != 200 or not data.get("publish_id") or not data.get("upload_url"):
            raise _tt_error(status, body)
        sent = 0
        for i in range(total):
            n = size - sent if i == total - 1 else chunk
            part = fh.read(n)
            st, _h, b = t.request("PUT", data["upload_url"], data=part, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(part)),
                "Content-Range": f"bytes {sent}-{sent + len(part) - 1}/{size}"})
            sent += len(part)
            if st not in (200, 201, 206):
                raise _tt_error(st, b)
        return {"ref": str(data["publish_id"]), "privacyAdjusted": "1" if adjusted else ""}

    def poll(self, token: str, t: Transport, ref: str, meta: dict[str, Any]) -> dict[str, Any]:
        status, _h, body = t.request("POST", f"{_TT}/post/publish/status/fetch/",
                                     headers={"Authorization": f"Bearer {token}"}, json_body={"publish_id": ref})
        if status != 200:
            raise _tt_error(status, body)
        data = body.get("data") or {}
        st = str(data.get("status") or "")
        if st == "PUBLISH_COMPLETE":
            ids = data.get("publicaly_available_post_id") or data.get("publicly_available_post_id") or []
            return {"state": "published", "url": "", "postId": str(ids[0]) if ids else ""}
        if st == "SEND_TO_USER_INBOX":  # inbox/draft mode: the user finishes posting in the TikTok app
            return {"state": "published", "url": "", "inbox": True}
        if st == "FAILED":
            reason = str(data.get("fail_reason") or "failed")
            cat = _TT_CODE.get(reason) or ("policy" if "spam" in reason or "violation" in reason else "unknown")
            raise PublishError(cat, reason, retryable=(cat == "transient"))
        return {"state": "processing"}


CLIENTS: dict[str, Any] = {"tiktok": TikTokClient(), "youtube": YouTubeClient()}


def get_client(provider: str) -> Any | None:
    return CLIENTS.get(provider)
