"""Publishing to TikTok/YouTube accounts the user linked, with a fake network (no real API is ever called)."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio" / "server"))
os.environ["STUDIO_SAAS_MODE"] = "1"
os.environ["STUDIO_SAAS_SECRET"] = "test-secret"
os.environ["STUDIO_SECRETS_KEY"] = "unit-test-master-key-0123456789"
for p in ("TIKTOK", "YOUTUBE"):
    os.environ[f"SOCIAL_{p}_CLIENT_ID"] = "cid"
    os.environ[f"SOCIAL_{p}_CLIENT_SECRET"] = "csecret"
    os.environ[f"SOCIAL_{p}_REDIRECT_URI"] = f"https://studio.test/api/social/callback/{p.lower()}"

import social_connect as sc  # noqa: E402
import social_providers as sp  # noqa: E402
import social_publish as pub  # noqa: E402
import tenancy  # noqa: E402

PW = "correct-horse-battery"
PROVIDERS = {
    "tiktok": {"id": "tiktok", "label": "TikTok", "authorizeUrl": "https://tt.test/auth", "tokenUrl": "https://tt.test/token",
               "revokeUrl": "https://tt.test/revoke", "clientIdParam": "client_key", "scopes": ["user.info.basic", "video.publish"],
               "scopeSeparator": ",", "challengeEncoding": "hex", "extraAuthParams": {}},
    "youtube": {"id": "youtube", "label": "YouTube", "authorizeUrl": "https://g.test/auth", "tokenUrl": "https://g.test/token",
                "revokeUrl": "https://g.test/revoke", "scopes": ["yt"], "scopeSeparator": " ", "extraAuthParams": {}},
}


class FakeNet(sp.Transport):
    """Scriptable TikTok + YouTube. ``yt_poll`` / ``tt_poll`` / ``*_fail`` steer the scenarios."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.scope = "user.info.basic,video.publish"
        self.channel = {"id": "UC1", "snippet": {"title": "My Channel", "thumbnails": {"default": {"url": "http://a/p.png"}}}}
        self.tt_user = {"open_id": "tt1", "display_name": "Tik Tok One", "avatar_url": "http://a/t.png"}
        self.yt_poll = [{"uploadStatus": "processed"}]
        self.tt_poll = [{"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": ["7123"]}]
        self.yt_init_fail: tuple[int, dict] | None = None
        self.yt_put_fail: list[tuple[int, dict]] = []
        self.tt_init_fail: tuple[int, dict] | None = None
        self.tt_options = ["PUBLIC_TO_EVERYONE", "SELF_ONLY"]
        self.init_payloads: list[dict] = []
        self.put_sizes: list[int] = []

    def post_form(self, url, data):
        self.calls.append(("POST", url))
        if url.endswith("/revoke"):
            return 200, {}
        n = len([c for c in self.calls if c[1].endswith("/token")])
        return 200, {"access_token": f"AT{n}", "refresh_token": f"RT{n}", "expires_in": 3600,
                     "scope": self.scope, **({"open_id": "tt1"} if "tt.test" in url else {})}

    def request(self, method, url, *, headers=None, json_body=None, data=None):
        self.calls.append((method, url))
        # ---- YouTube
        if "youtube/v3/channels" in url:
            return 200, {}, {"items": [self.channel] if self.channel else []}
        if "upload/youtube/v3/videos" in url:
            if self.yt_init_fail:
                return self.yt_init_fail[0], {}, self.yt_init_fail[1]
            self.init_payloads.append(json_body)
            return 200, {"location": "https://up.test/yt-session"}, {}
        if url == "https://up.test/yt-session":
            if self.yt_put_fail:
                st, body = self.yt_put_fail.pop(0)
                return st, {}, body
            self.put_sizes.append(len(data))
            return 200, {}, {"id": "VID1"}
        if "youtube/v3/videos?part=status" in url:
            st = self.yt_poll.pop(0) if len(self.yt_poll) > 1 else self.yt_poll[0]
            return 200, {}, {"items": [{"status": st}]}
        # ---- TikTok
        if "user/info" in url:
            return 200, {}, {"data": {"user": self.tt_user}, "error": {"code": "ok"}}
        if "creator_info" in url:
            return 200, {}, {"data": {"privacy_level_options": self.tt_options}, "error": {"code": "ok"}}
        if "video/init" in url:
            if self.tt_init_fail:
                return self.tt_init_fail[0], {}, self.tt_init_fail[1]
            self.init_payloads.append(json_body)
            return 200, {}, {"data": {"publish_id": "PUB1", "upload_url": "https://up.test/tt"}, "error": {"code": "ok"}}
        if url == "https://up.test/tt":
            self.put_sizes.append(len(data))
            return 201, {}, {}
        if "status/fetch" in url:
            st = self.tt_poll.pop(0) if len(self.tt_poll) > 1 else self.tt_poll[0]
            return 200, {}, {"data": st, "error": {"code": "ok"}}
        raise AssertionError(f"unexpected call {method} {url}")


def _setup(tmp_path):
    tenancy.set_store(tenancy.MemoryStore())
    sc.set_store(sc.MemoryStore())
    pub.set_store(pub.MemoryStore())
    sc.set_providers(PROVIDERS)
    net = FakeNet()
    sc.set_transport(net)
    videos = tmp_path / "videos"
    videos.mkdir(exist_ok=True)
    (videos / "final.mp4").write_bytes(b"0" * 3000)
    projects = {"p1": {"title": "My drama", "ownerId": "", "tenantId": ""}}
    pub.configure(lambda pid, rel: (videos / Path(rel).name) if pid in projects else None, lambda pid: projects.get(pid))
    pub.set_mailer(None)
    return net, projects


def _signup(email):
    status, body = tenancy.register({"email": email, "password": PW, "name": email.split("@")[0]})
    assert status == 201, body
    return tenancy.resolve_token(body["data"]["token"])


def _link(user, provider="youtube", code="c"):
    _, body = sc.start_authorize(user, provider)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(body["data"]["url"]).query))
    assert sc.handle_callback(provider, {"state": q["state"], "code": code}) == "connected"
    return [a for a in sc.list_status(user)[1]["data"]["accounts"] if a["provider"] == provider][-1]


def _publish(user, acc_ids, **kw):
    body = {"accountIds": acc_ids, "projectId": "p1", "videoPath": "media/exports/final.mp4", "title": "Hello", **kw}
    return pub.enqueue(user, body)


def _drain(rounds=6):
    for _ in range(rounds):
        for j in list(pub.get_store().jobs.values()):
            j["next_run_at"] = 0
            j["lease_until"] = 0
        pub.run_pending()


def _jobs(user):
    return pub.list_jobs(user)[1]["data"]["jobs"]


def test_youtube_happy_path(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user)
    assert acc["accountName"] == "My Channel" and acc["accountId"] == "UC1"
    st, body = _publish(user, [acc["id"]], privacy="public", tags=["x"])
    assert st == 202 and body["data"]["jobs"][0]["status"] == "queued"
    _drain()
    (job,) = _jobs(user)
    assert job["status"] == "published" and job["postUrl"] == "https://www.youtube.com/watch?v=VID1"
    assert net.init_payloads[0]["status"]["privacyStatus"] == "public" and net.init_payloads[0]["snippet"]["tags"] == ["x"]
    assert net.put_sizes == [3000]
    note = pub.list_notifications(user)[1]["data"]
    assert note["unread"] == 1 and note["notifications"][0]["kind"] == "published"


def test_youtube_policy_rejection_is_reported_to_the_owner_only(tmp_path):
    net, _ = _setup(tmp_path)
    mails = []
    owner, other = _signup("a@a.test"), _signup("b@b.test")
    pub.set_mailer(mails.append)
    acc = _link(owner)
    net.yt_poll = [{"uploadStatus": "uploaded"}, {"uploadStatus": "rejected", "rejectionReason": "copyright"}]
    _publish(owner, [acc["id"]])
    _drain()
    (job,) = _jobs(owner)
    assert job["status"] == "failed" and job["errorCategory"] == "policy" and job["errorCode"] == "copyright"
    n = pub.list_notifications(owner)[1]["data"]["notifications"][0]
    assert n["kind"] == "failed" and n["category"] == "policy" and n["code"] == "copyright" and n["accountName"] == "My Channel"
    assert [m["to"] for m in mails] == ["a@a.test"] and mails[0]["category"] == "policy"
    # nobody else hears about it or sees the job
    assert _jobs(other) == [] and pub.list_notifications(other)[1]["data"]["notifications"] == []
    assert pub.retry(other, job["id"])[0] == 404 and pub.cancel(other, job["id"])[0] == 404


def test_youtube_quota_media_and_account_errors_are_categorised(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user)
    cases = [
        ((403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}), "quota", "quotaExceeded"),
        ((400, {"error": {"errors": [{"reason": "invalidTitle"}]}}), "media", "invalidTitle"),
        ((403, {"error": {"errors": [{"reason": "channelSuspended"}]}}), "policy", "channelSuspended"),
    ]
    for fail, cat, code in cases:
        net.yt_init_fail = fail
        _, b = _publish(user, [acc["id"]], force=True, title=code)
        _drain()
        job = next(j for j in _jobs(user) if j["title"] == code)
        assert (job["status"], job["errorCategory"], job["errorCode"]) == ("failed", cat, code)


def test_expired_authorisation_marks_account_for_reconnect_and_tells_the_user(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user)
    net.yt_init_fail = (401, {"error": {"errors": [{"reason": "authError"}]}})
    _publish(user, [acc["id"]])
    _drain()
    (job,) = _jobs(user)
    assert job["errorCategory"] == "auth"
    assert sc.list_status(user)[1]["data"]["accounts"][0]["status"] == "needs_reauth"
    # the next publish to that account fails fast without touching the provider
    calls = len(net.calls)
    _publish(user, [acc["id"]], force=True, title="again")
    _drain()
    assert len(net.calls) == calls
    assert [j for j in _jobs(user) if j["title"] == "again"][0]["errorCode"] == "needs_reauth"


def test_transient_error_is_retried_then_succeeds_but_policy_is_not_retried(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user)
    net.yt_put_fail = [(503, {})]
    _publish(user, [acc["id"]])
    _drain(8)
    (job,) = _jobs(user)
    assert job["status"] == "published" and job["attempts"] == 1
    net.yt_poll = [{"uploadStatus": "rejected", "rejectionReason": "inappropriate"}]
    _publish(user, [acc["id"]], force=True, title="bad")
    _drain(8)
    bad = [j for j in _jobs(user) if j["title"] == "bad"][0]
    assert bad["status"] == "failed" and bad["attempts"] == 1 and bad["errorCategory"] == "policy"


def test_tiktok_direct_post_adjusts_privacy_and_reports_policy_failure(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user, "tiktok")
    assert acc["accountName"] == "Tik Tok One" and acc["accountId"] == "tt1"
    net.tt_options = ["SELF_ONLY"]  # unaudited app: only private allowed
    _publish(user, [acc["id"]], privacy="public")
    _drain()
    (job,) = _jobs(user)
    assert job["status"] == "published" and job["privacyAdjusted"] is True
    assert net.init_payloads[0]["post_info"]["privacy_level"] == "SELF_ONLY"
    # a later FAILED status with a spam reason is a policy problem for this user
    net.tt_poll = [{"status": "PROCESSING_UPLOAD"}, {"status": "FAILED", "fail_reason": "spam_risk_user_banned_from_posting"}]
    _publish(user, [acc["id"]], force=True, title="spam")
    _drain()
    j = [x for x in _jobs(user) if x["title"] == "spam"][0]
    assert j["status"] == "failed" and j["errorCategory"] == "policy" and j["errorCode"] == "spam_risk_user_banned_from_posting"


def test_tiktok_unaudited_app_and_media_errors(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user, "tiktok")
    net.tt_init_fail = (403, {"error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "x"}})
    _publish(user, [acc["id"]])
    _drain()
    assert _jobs(user)[0]["errorCategory"] == "config"
    net.tt_init_fail = None
    net.tt_poll = [{"status": "FAILED", "fail_reason": "duration_check_failed"}]
    _publish(user, [acc["id"]], force=True, title="long")
    _drain()
    assert [j for j in _jobs(user) if j["title"] == "long"][0]["errorCategory"] == "media"


def test_tiktok_without_publish_scope_uses_inbox_draft(tmp_path):
    net, _ = _setup(tmp_path)
    net.scope = "user.info.basic,video.upload"
    net.tt_poll = [{"status": "SEND_TO_USER_INBOX"}]
    user = _signup("a@a.test")
    acc = _link(user, "tiktok")
    _publish(user, [acc["id"]])
    _drain()
    (job,) = _jobs(user)
    assert job["status"] == "published" and job["inbox"] is True
    assert any("inbox/video/init" in u for _, u in net.calls) and not any("creator_info" in u for _, u in net.calls)


def test_cannot_publish_to_someone_elses_account_and_dedupes(tmp_path):
    net, _ = _setup(tmp_path)
    a, b = _signup("a@a.test"), _signup("b@b.test")
    acc = _link(a)
    assert _publish(b, [acc["id"]])[0] == 404
    assert _publish(dict(a, role="viewer"), [acc["id"]])[0] == 403
    assert _publish(a, [acc["id"]])[0] == 202
    assert _publish(a, [acc["id"]])[0] == 202  # same file+account while queued: no second job
    assert len(_jobs(a)) == 1
    _drain()
    assert _publish(a, [acc["id"]])[0] == 202 and len(_jobs(a)) == 1  # already published: not posted twice
    assert _publish(a, [acc["id"]], force=True)[0] == 202 and len(_jobs(a)) == 2
    for bad in ("../x.mp4", "media/x.exe"):
        assert pub.enqueue(a, {"accountIds": [acc["id"]], "projectId": "p1", "videoPath": bad})[0] == 400
    assert pub.enqueue(a, {"accountIds": [acc["id"]], "projectId": "nope", "videoPath": "media/final.mp4"})[0] == 404


def test_one_video_to_many_accounts_each_gets_its_own_outcome(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    ids = [_link(user, "youtube")["id"], _link(user, "tiktok")["id"]]
    net.tt_poll = [{"status": "FAILED", "fail_reason": "file_format_check_failed"}]
    _publish(user, ids)
    _drain()
    by = {j["provider"]: j["status"] for j in _jobs(user)}
    assert by == {"youtube": "published", "tiktok": "failed"}


def test_auto_publish_posts_to_owner_accounts_with_it_enabled(tmp_path):
    net, projects = _setup(tmp_path)
    user = _signup("a@a.test")
    other = _signup("b@b.test")
    on, off = _link(user, "youtube"), _link(user, "tiktok")
    sc.update_settings(user, on["id"], {"autoPublish": True, "defaults": {"privacy": "public", "description": "d"}})
    projects["p1"].update(ownerId=str(user["id"]), tenantId=user["tenantId"])
    pub.on_video_ready("p1", "media/exports/final.mp4")
    jobs = _jobs(user)
    assert len(jobs) == 1 and jobs[0]["provider"] == "youtube" and jobs[0]["auto"] is True and jobs[0]["title"] == "My drama"
    assert _jobs(other) == []
    _drain()
    assert _jobs(user)[0]["status"] == "published" and net.init_payloads[0]["status"]["privacyStatus"] == "public"
    pub.on_video_ready("p1", "media/exports/final.mp4")  # same render again -> no duplicate
    assert len(_jobs(user)) == 1


def test_disconnect_cancels_waiting_jobs_and_history_is_kept(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user)
    _publish(user, [acc["id"]])
    assert sc.disconnect(user, acc["id"])[0] == 200
    assert _jobs(user)[0]["status"] == "cancelled"
    _drain()
    assert _jobs(user)[0]["status"] == "cancelled"


def test_retry_and_cancel_and_no_secrets_in_api(tmp_path):
    net, _ = _setup(tmp_path)
    user = _signup("a@a.test")
    acc = _link(user)
    net.yt_init_fail = (500, {})
    _publish(user, [acc["id"]])
    _drain(12)
    (job,) = _jobs(user)
    assert job["status"] == "failed" and job["errorCategory"] == "transient" and job["attempts"] == 3
    net.yt_init_fail = None
    assert pub.retry(user, job["id"])[0] == 200
    _drain()
    assert _jobs(user)[0]["status"] == "published"
    assert pub.retry(user, job["id"])[0] == 409
    dumped = json.dumps([_jobs(user), pub.list_notifications(user)[1], sc.list_status(user)[1]])
    for secret in ("AT1", "RT1", "csecret", "yt-session", "up.test"):
        assert secret not in dumped
