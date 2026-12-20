import { useCallback, useEffect, useState } from "react";
import { Loader2, Share2 } from "lucide-react";
import { api } from "../../api";
import { PageShell } from "./PageShell";
import { tr, useLocale } from "../../lib/i18n";

/** "Social connections": link / unlink TikTok and YouTube (tokens never reach the browser). */
export function SocialConnectPage() {
  useLocale();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [state, setState] = useState({ providers: [], canManage: false });

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await api("/api/social/connections");
      setState(res?.data || { providers: [], canManage: false });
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
    void load();
  }, [load]);

  const connect = async (id) => {
    setBusy(id);
    setError("");
    try {
      const res = await api(`/api/social/${id}/authorize`, { method: "POST" });
      if (res?.data?.url) window.location.assign(res.data.url);
    } catch (e) {
      setError(e.data?.error === "provider_not_configured" ? tr("ui_social_not_configured") : String(e.message || e));
      setBusy("");
    }
  };

  const disconnect = async (id) => {
    setBusy(id);
    setError("");
    try {
      const res = await api(`/api/social/${id}`, { method: "DELETE" });
      setNotice(tr(res?.data?.revoked ? "ui_social_disconnected_revoked" : "ui_social_disconnected", { provider: id }));
      await load();
    } catch (e) {
      setError(String(e.message || e));
    } finally {
      setBusy("");
    }
  };

  return (
    <PageShell
      eyebrow={tr("ui_social_eyebrow")}
      title={tr("ui_social_title")}
      description={tr("ui_social_description")}
    >
      {error ? <div className="mb-3 text-sm text-red-500">{error}</div> : null}
      {notice ? <div className="mb-3 text-sm text-[var(--muted)]">{notice}</div> : null}
      {loading ? (
        <Loader2 className="h-5 w-5 animate-spin" />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {state.providers.map((p) => (
            <div key={p.provider} className="rounded-xl border border-[var(--line)] p-4">
              <div className="flex items-center gap-2 font-semibold">
                <Share2 className="h-4 w-4" /> {p.label}
              </div>
              <div className="mt-2 text-sm text-[var(--muted)]">
                {p.status === "needs_reauth"
                  ? tr("ui_social_status_needs_reauth")
                  : p.connected
                    ? tr("ui_social_status_connected")
                    : p.configured
                      ? tr("ui_social_status_disconnected")
                      : tr("ui_social_not_configured")}
              </div>
              {state.canManage ? (
                <div className="mt-3 flex gap-2">
                  {p.connected ? (
                    <button type="button" className="btn" disabled={busy === p.provider} onClick={() => void disconnect(p.provider)}>
                      {tr("ui_social_disconnect")}
                    </button>
                  ) : null}
                  {!p.connected || p.status === "needs_reauth" ? (
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={!p.configured || busy === p.provider}
                      onClick={() => void connect(p.provider)}
                    >
                      {p.status === "needs_reauth" ? tr("ui_social_reconnect") : tr("ui_social_connect")}
                    </button>
                  ) : null}
                </div>
              ) : (
                <div className="mt-3 text-xs text-[var(--muted)]">{tr("ui_social_admin_only")}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </PageShell>
  );
}
