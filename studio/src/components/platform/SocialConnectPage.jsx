import { useCallback, useEffect, useState } from "react";
import { Loader2, Share2 } from "lucide-react";
import { api } from "../../api";
import { PageShell } from "./PageShell";
import { toast } from "../../lib/toast";
import { tr, useLocale } from "../../lib/i18n";

const post = (path, body) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

const PRIVACY = ["private", "friends", "public"];
const ERR_KEYS = new Set(["policy", "auth", "quota", "media", "config", "transient", "unknown"]);

/** My social accounts (any number per platform), publish a finished video to them, and see why a post failed. */
export function SocialConnectPage() {
  useLocale();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [state, setState] = useState({ providers: [], accounts: [], canConnect: false });
  const [jobs, setJobs] = useState([]);
  const [notes, setNotes] = useState({ notifications: [], unread: 0 });
  const [exportsList, setExports] = useState([]);
  const [form, setForm] = useState({ video: "", title: "", description: "", privacy: "private", ids: [] });

  const loadAll = useCallback(async () => {
    try {
      const [a, j, n] = await Promise.all([api("/api/social/accounts"), api("/api/social/jobs"), api("/api/social/notifications")]);
      setState(a?.data || { providers: [], accounts: [], canConnect: false });
      setJobs(j?.data?.jobs || []);
      setNotes(n?.data || { notifications: [], unread: 0 });
    } catch (e) {
      setError(String(e.message || e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get("social");
    if (outcome) {
      const key = outcome === "connected" ? "ui_social_connected" : "ui_social_failed";
      setNotice(tr(key, { provider: params.get("provider") || "", reason: outcome }));
      window.history.replaceState({}, "", `${window.location.pathname}?nav=social`);
    }
    void loadAll();
    api("/api/platform/exports").then((r) => setExports(r?.exports || [])).catch(() => {});
  }, [loadAll]);

  // While something is uploading/processing, keep the history fresh.
  const active = jobs.some((j) => j.status === "queued" || j.status === "processing");
  useEffect(() => {
    if (!active) return undefined;
    const t = setInterval(() => void loadAll(), 8000);
    return () => clearInterval(t);
  }, [active, loadAll]);

  const run = async (key, fn) => {
    setBusy(key);
    setError("");
    try {
      await fn();
    } catch (e) {
      const code = e?.data?.error;
      setError(code === "provider_not_configured" ? tr("ui_social_not_configured") : code ? tr(`ui_social_api_${code}`, null, code) : String(e.message || e));
    } finally {
      setBusy("");
    }
  };

  const connect = (provider) =>
    run(provider, async () => {
      const res = await post(`/api/social/${provider}/authorize`);
      if (res?.data?.url) window.location.assign(res.data.url);
    });

  const disconnect = (acc) =>
    run(acc.id, async () => {
      const res = await api(`/api/social/accounts/${acc.id}`, { method: "DELETE" });
      setNotice(tr(res?.data?.revoked ? "ui_social_disconnected_revoked" : "ui_social_disconnected", { provider: acc.accountName || acc.label }));
      await loadAll();
    });

  const patch = (acc, body) =>
    run(acc.id, async () => {
      await api(`/api/social/accounts/${acc.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await loadAll();
    });

  const publish = (e) => {
    e.preventDefault();
    const exp = exportsList.find((x) => `${x.projectId}|${x.outputPath}` === form.video);
    if (!exp || !form.ids.length) return;
    void run("publish", async () => {
      await post("/api/social/publish", {
        accountIds: form.ids, projectId: exp.projectId, videoPath: exp.outputPath,
        title: form.title || exp.projectTitle, description: form.description, privacy: form.privacy,
      });
      toast.info(tr("ui_social_publish_queued"));
      await loadAll();
    });
  };

  const markRead = () => run("notes", async () => { await post("/api/social/notifications/read"); await loadAll(); });
  const jobAct = (id, action) => run(id, async () => { await post(`/api/social/jobs/${id}/${action}`); await loadAll(); });

  const errText = (j) => {
    const cat = ERR_KEYS.has(j.errorCategory) ? j.errorCategory : "unknown";
    return `${tr(`ui_social_err_${cat}`)}${j.errorCode ? ` (${j.errorCode})` : ""}`;
  };
  const usable = state.accounts.filter((a) => a.status === "connected");

  return (
    <PageShell eyebrow={tr("ui_social_eyebrow")} title={tr("ui_social_title")} description={tr("ui_social_description")}>
      {error ? <div className="mb-3 text-sm text-red-500" role="alert">{error}</div> : null}
      {notice ? <div className="mb-3 text-sm text-[var(--muted)]">{notice}</div> : null}
      {loading ? <Loader2 className="h-5 w-5 animate-spin" /> : (
        <div className="space-y-8">
          {notes.unread > 0 ? (
            <div className="flex items-center justify-between rounded-xl border border-amber-400/40 p-3 text-sm">
              <span>{tr("ui_social_unread", { n: notes.unread })}</span>
              <button type="button" className="btn" onClick={() => void markRead()}>{tr("ui_social_mark_read")}</button>
            </div>
          ) : null}

          <section>
            <h2 className="mb-2 font-semibold">{tr("ui_social_my_accounts")}</h2>
            <div className="mb-3 flex flex-wrap gap-2">
              {state.providers.map((p) => (
                <button key={p.provider} type="button" className="btn btn-primary" disabled={!state.canConnect || !p.configured || busy === p.provider}
                  title={p.configured ? "" : tr("ui_social_not_configured")} onClick={() => void connect(p.provider)}>
                  <Share2 className="mr-1 inline h-4 w-4" />{tr("ui_social_add_account", { provider: p.label })}
                </button>
              ))}
            </div>
            {!state.accounts.length ? <p className="text-sm text-[var(--muted)]">{tr("ui_social_no_accounts")}</p> : (
              <div className="grid gap-3 md:grid-cols-2">
                {state.accounts.map((a) => (
                  <div key={a.id} className="rounded-xl border border-[var(--line)] p-4 text-sm">
                    <div className="flex items-center gap-2 font-semibold">
                      {a.avatarUrl ? <img src={a.avatarUrl} alt="" className="h-7 w-7 rounded-full" referrerPolicy="no-referrer" /> : <Share2 className="h-4 w-4" />}
                      <span>{a.accountName || a.accountId}</span>
                      <span className="rounded bg-white/10 px-1.5 text-xs font-normal">{a.label}</span>
                    </div>
                    <div className="mt-1 text-[var(--muted)]">
                      {a.status === "needs_reauth" ? tr("ui_social_status_needs_reauth") : tr("ui_social_status_connected")}
                    </div>
                    <label className="mt-2 flex items-center gap-2">
                      <input type="checkbox" checked={a.autoPublish} disabled={busy === a.id || a.status !== "connected"}
                        onChange={(e) => void patch(a, { autoPublish: e.target.checked })} />
                      {tr("ui_social_auto_publish")}
                    </label>
                    <label className="mt-1 flex items-center gap-2">
                      {tr("ui_social_default_privacy")}
                      <select className="rounded border border-white/10 bg-transparent px-1.5 py-0.5" value={a.defaults?.privacy || "private"}
                        onChange={(e) => void patch(a, { defaults: { ...a.defaults, privacy: e.target.value } })}>
                        {PRIVACY.map((p) => <option key={p} value={p}>{tr(`ui_social_privacy_${p}`)}</option>)}
                      </select>
                    </label>
                    <div className="mt-3 flex gap-2">
                      {a.status === "needs_reauth" ? <button type="button" className="btn btn-primary" onClick={() => void connect(a.provider)}>{tr("ui_social_reconnect")}</button> : null}
                      <button type="button" className="btn" disabled={busy === a.id} onClick={() => void disconnect(a)}>{tr("ui_social_disconnect")}</button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-2 font-semibold">{tr("ui_social_publish_title")}</h2>
            {!usable.length ? <p className="text-sm text-[var(--muted)]">{tr("ui_social_publish_need_account")}</p> : (
              <form className="max-w-2xl space-y-3 text-sm" onSubmit={publish}>
                <select className="w-full rounded border border-white/10 bg-transparent px-2 py-1.5" value={form.video} required
                  onChange={(e) => setForm({ ...form, video: e.target.value })}>
                  <option value="">{tr("ui_social_pick_video")}</option>
                  {exportsList.map((x) => <option key={`${x.projectId}|${x.outputPath}`} value={`${x.projectId}|${x.outputPath}`}>{x.projectTitle} · {x.filename}</option>)}
                </select>
                <input className="w-full rounded border border-white/10 bg-transparent px-2 py-1.5" placeholder={tr("ui_social_field_title")}
                  value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
                <textarea className="w-full rounded border border-white/10 bg-transparent px-2 py-1.5" rows={3} placeholder={tr("ui_social_field_description")}
                  value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
                <div className="flex flex-wrap gap-3">
                  {usable.map((a) => (
                    <label key={a.id} className="flex items-center gap-1.5">
                      <input type="checkbox" checked={form.ids.includes(a.id)}
                        onChange={(e) => setForm({ ...form, ids: e.target.checked ? [...form.ids, a.id] : form.ids.filter((i) => i !== a.id) })} />
                      {a.label} · {a.accountName || a.accountId}
                    </label>
                  ))}
                </div>
                <label className="flex items-center gap-2">
                  {tr("ui_social_default_privacy")}
                  <select className="rounded border border-white/10 bg-transparent px-1.5 py-0.5" value={form.privacy} onChange={(e) => setForm({ ...form, privacy: e.target.value })}>
                    {PRIVACY.map((p) => <option key={p} value={p}>{tr(`ui_social_privacy_${p}`)}</option>)}
                  </select>
                </label>
                <button type="submit" className="btn btn-primary" disabled={busy === "publish" || !form.video || !form.ids.length}>{tr("ui_social_publish_btn")}</button>
              </form>
            )}
          </section>

          <section>
            <h2 className="mb-2 font-semibold">{tr("ui_social_history")}</h2>
            {!jobs.length ? <p className="text-sm text-[var(--muted)]">{tr("ui_social_history_empty")}</p> : (
              <table className="w-full text-left text-sm">
                <thead><tr className="text-[var(--muted)]"><th className="py-1">{tr("ui_social_col_account")}</th><th>{tr("ui_social_field_title")}</th><th>{tr("ui_social_col_status")}</th><th /></tr></thead>
                <tbody>
                  {jobs.map((j) => (
                    <tr key={j.id} className="border-t border-white/10 align-top">
                      <td className="py-1.5">{j.accountName || j.provider}</td>
                      <td className="max-w-xs truncate">{j.title}</td>
                      <td>
                        <div>{tr(`ui_social_job_${j.status}`)}</div>
                        {j.status === "failed" ? <div className="text-red-400">{errText(j)}{j.errorDetail ? ` — ${j.errorDetail}` : ""}</div> : null}
                        {j.privacyAdjusted ? <div className="text-amber-300">{tr("ui_social_privacy_adjusted")}</div> : null}
                        {j.inbox ? <div className="text-[var(--muted)]">{tr("ui_social_inbox_hint")}</div> : null}
                        {j.postUrl ? <a className="underline" href={j.postUrl} target="_blank" rel="noreferrer">{tr("ui_social_open_post")}</a> : null}
                      </td>
                      <td className="space-x-2 text-right">
                        {j.status === "failed" ? <button type="button" className="btn" disabled={busy === j.id} onClick={() => void jobAct(j.id, "retry")}>{tr("ui_social_retry")}</button> : null}
                        {j.status === "queued" ? <button type="button" className="btn" disabled={busy === j.id} onClick={() => void jobAct(j.id, "cancel")}>{tr("ui_social_cancel")}</button> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </div>
      )}
    </PageShell>
  );
}
