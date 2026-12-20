import { useCallback, useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { api } from "../../api";
import { PageShell } from "./PageShell";
import { toast } from "../../lib/toast";
import { tr, useLocale } from "../../lib/i18n";

const TABS = ["users", "jobs", "audit", "privacy"];

/** Platform admin console (backend: /api/admin/*, server/admin_console.py). Admin-only; every call is re-checked server-side. */
export function AdminPage() {
  useLocale();
  const [tab, setTab] = useState("users");
  const [overview, setOverview] = useState(null);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState("");

  const fail = useCallback((e) => {
    if (e?.status === 403) setForbidden(true);
    const key = e?.data?.errorKey;
    setError(key ? tr(key) : String(e?.message || e));
  }, []);

  useEffect(() => {
    api("/api/admin/overview").then(setOverview).catch(fail);
  }, [fail]);

  if (forbidden) {
    return (
      <PageShell title={tr("admin_nav")}>
        <p className="text-sm text-[var(--muted)]">{tr("admin_forbidden")}</p>
      </PageShell>
    );
  }

  return (
    <PageShell eyebrow={tr("ui_admin_eyebrow")} title={tr("admin_nav")} description={tr("ui_admin_description")}>
      {overview ? (
        <div className="mb-4 flex flex-wrap gap-3 text-sm">
          <span className="rounded-lg border border-white/10 px-3 py-1.5">{tr("ui_admin_total_users", { n: overview.users })}</span>
          <span className="rounded-lg border border-white/10 px-3 py-1.5">{tr("ui_admin_disabled_users", { n: overview.disabled })}</span>
          {overview.mocked ? <span className="rounded-lg border border-amber-400/40 px-3 py-1.5 text-amber-300">{tr("admin_provider_unavailable")}</span> : null}
        </div>
      ) : null}
      <div className="mb-4 flex gap-2" role="tablist">
        {TABS.map((id) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`rounded-lg px-3 py-1.5 text-sm ${tab === id ? "nav-active text-white" : "text-white/70 hover:bg-white/[.04]"}`}
            onClick={() => { setTab(id); setError(""); }}
          >
            {tr({ users: "admin_users", jobs: "admin_failed_jobs", audit: "admin_audit", privacy: "ui_admin_tab_privacy" }[id])}
          </button>
        ))}
      </div>
      {error ? <p className="mb-3 text-sm text-red-400" role="alert">{error}</p> : null}
      {tab === "users" ? <UsersTab plans={overview?.plans || []} fail={fail} /> : null}
      {tab === "jobs" ? <JobsTab fail={fail} /> : null}
      {tab === "audit" ? <AuditTab fail={fail} /> : null}
      {tab === "privacy" ? <PrivacyTab fail={fail} /> : null}
    </PageShell>
  );
}

function useList(path, key, fail) {
  const [rows, setRows] = useState(null);
  const load = useCallback(async () => {
    setRows(null);
    try {
      const res = await api(path);
      setRows(res?.[key] || []);
    } catch (e) {
      fail(e);
      setRows([]);
    }
  }, [path, key, fail]);
  useEffect(() => { void load(); }, [load]);
  return [rows, load];
}

function Loading() {
  return <Loader2 className="h-4 w-4 animate-spin" aria-label={tr("ui_admin_loading")} />;
}

const post = (path, body) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

function UsersTab({ plans, fail }) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [rows, reload] = useList(`/api/admin/users${query ? `?q=${encodeURIComponent(query)}` : ""}`, "users", fail);

  const run = async (fn) => {
    try {
      await fn();
      toast.info(tr("ui_admin_done"));
      await reload();
    } catch (e) {
      fail(e);
    }
  };
  const askReason = () => {
    const reason = window.prompt(tr("admin_reason"));
    if (!reason || !reason.trim()) {
      if (reason !== null) toast.info(tr("admin_reason_required"));
      return null;
    }
    return reason.trim();
  };
  const toggle = (u) => {
    const reason = askReason();
    if (reason) void run(() => post(`/api/admin/users/${u.id}/${u.disabled ? "enable" : "disable"}`, { reason }));
  };
  const adjust = (o) => {
    const raw = window.prompt(tr("admin_credits_delta"));
    const delta = Number.parseInt(raw ?? "", 10);
    if (raw === null) return;
    if (!Number.isFinite(delta) || delta === 0) return toast.info(tr("admin_invalid_amount"));
    const reason = askReason();
    if (reason) void run(() => post(`/api/admin/orgs/${o.id}/credits`, { delta, reason }));
  };

  return (
    <div>
      <form className="mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}>
        <input className="w-72 rounded-lg border border-white/10 bg-transparent px-3 py-1.5 text-sm" value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("ui_admin_search")} />
        <button type="submit" className="rounded-lg border border-white/10 px-3 py-1.5 text-sm">{tr("ui_admin_search_btn")}</button>
      </form>
      {rows === null ? <Loading /> : rows.length === 0 ? <p className="text-sm text-[var(--muted)]">{tr("ui_admin_empty")}</p> : (
        <div className="space-y-3">
          {rows.map((u) => (
            <div key={u.id} className="rounded-xl border border-white/10 p-3 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-medium">{u.email}</span>
                  {u.name ? <span className="ml-2 text-[var(--muted)]">{u.name}</span> : null}
                  {u.isAdmin ? <span className="ml-2 rounded bg-white/10 px-1.5 text-xs">{tr("ui_admin_badge_admin")}</span> : null}
                  {u.disabled ? <span className="ml-2 rounded bg-red-500/20 px-1.5 text-xs text-red-300">{tr("admin_disabled_badge")}</span> : null}
                </div>
                {!u.isAdmin ? (
                  <button type="button" className="rounded-lg border border-white/10 px-2.5 py-1" onClick={() => toggle(u)}>
                    {tr(u.disabled ? "admin_enable" : "admin_disable")}
                  </button>
                ) : null}
              </div>
              <ul className="mt-2 space-y-1.5">
                {(u.orgs || []).map((o) => (
                  <li key={o.id} className="flex flex-wrap items-center gap-3 text-[var(--muted)]">
                    <span>{o.name} · {o.role}</span>
                    <label className="flex items-center gap-1">
                      {tr("admin_plans")}
                      <select
                        className="rounded border border-white/10 bg-transparent px-1.5 py-0.5"
                        value={o.plan}
                        onChange={(e) => void run(() => post(`/api/admin/orgs/${o.id}/plan`, { plan: e.target.value }))}
                      >
                        {[...new Set([...plans, o.plan])].map((p) => <option key={p} value={p}>{p}</option>)}
                      </select>
                    </label>
                    <span>{tr("admin_credits")}: {o.credits}</span>
                    <button type="button" className="rounded border border-white/10 px-2 py-0.5" onClick={() => adjust(o)}>{tr("admin_adjust_credits")}</button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function JobsTab({ fail }) {
  const [rows, reload] = useList("/api/admin/jobs/failed", "jobs", fail);
  const act = async (id, action) => {
    try {
      await post(`/api/admin/jobs/${encodeURIComponent(id)}/${action}`);
      toast.info(tr("ui_admin_done"));
      await reload();
    } catch (e) {
      fail(e);
    }
  };
  if (rows === null) return <Loading />;
  if (!rows.length) return <p className="text-sm text-[var(--muted)]">{tr("ui_admin_empty")}</p>;
  return (
    <table className="w-full text-left text-sm">
      <thead><tr className="text-[var(--muted)]"><th className="py-1">ID</th><th>{tr("ui_admin_col_status")}</th><th>{tr("ui_admin_col_error")}</th><th /></tr></thead>
      <tbody>
        {rows.map((j) => (
          <tr key={j.id} className="border-t border-white/10">
            <td className="py-1.5 font-mono text-xs">{j.id}</td>
            <td>{j.status}</td>
            <td className="max-w-md truncate">{j.error || j.lastError || ""}</td>
            <td className="space-x-2 text-right">
              <button type="button" className="rounded border border-white/10 px-2 py-0.5" onClick={() => void act(j.id, "retry")}>{tr("admin_retry_job")}</button>
              <button type="button" className="rounded border border-white/10 px-2 py-0.5" onClick={() => void act(j.id, "cancel")}>{tr("admin_cancel_job")}</button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AuditTab({ fail }) {
  const [rows] = useList("/api/admin/audit?limit=200", "entries", fail);
  if (rows === null) return <Loading />;
  if (!rows.length) return <p className="text-sm text-[var(--muted)]">{tr("ui_admin_empty")}</p>;
  return (
    <table className="w-full text-left text-sm">
      <thead><tr className="text-[var(--muted)]"><th className="py-1">{tr("admin_audit_time")}</th><th>{tr("admin_audit_actor")}</th><th>{tr("admin_audit_action")}</th><th>{tr("admin_audit_target")}</th></tr></thead>
      <tbody>
        {rows.map((e) => (
          <tr key={e.id} className="border-t border-white/10">
            <td className="py-1.5 whitespace-nowrap">{new Date(e.ts * 1000).toLocaleString()}</td>
            <td>{e.actorEmail}</td>
            <td>{e.action}</td>
            <td className="font-mono text-xs">{e.target}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PrivacyTab({ fail }) {
  const [rows, reload] = useList("/api/admin/privacy/pending", "pending", fail);
  const act = async (path, confirm) => {
    if (confirm && !window.confirm(tr("ui_admin_privacy_confirm"))) return;
    try {
      await post(path);
      toast.info(tr("ui_admin_done"));
      await reload();
    } catch (e) {
      fail(e);
    }
  };
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : "");
  if (rows === null) return <Loading />;
  return (
    <div>
      <button type="button" className="mb-3 rounded-lg border border-white/10 px-3 py-1.5 text-sm" onClick={() => void act("/api/admin/privacy/purge", true)}>
        {tr("ui_admin_privacy_purge_due")}
      </button>
      {!rows.length ? <p className="text-sm text-[var(--muted)]">{tr("ui_admin_empty")}</p> : (
        <table className="w-full text-left text-sm">
          <thead><tr className="text-[var(--muted)]"><th className="py-1">ID</th><th>{tr("ui_admin_privacy_requested")}</th><th>{tr("ui_admin_privacy_purge_after")}</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.uid} className="border-t border-white/10">
                <td className="py-1.5 font-mono text-xs">{r.uid} · {tr("ui_admin_privacy_projects", { n: r.projects })}</td>
                <td>{when(r.requestedAt)}</td>
                <td>{when(r.purgeAfter)}</td>
                <td className="space-x-2 text-right">
                  <button type="button" className="rounded border border-white/10 px-2 py-0.5" onClick={() => void act(`/api/admin/privacy/${encodeURIComponent(r.uid)}/restore`)}>{tr("ui_admin_privacy_restore")}</button>
                  <button type="button" className="rounded border border-red-500/40 px-2 py-0.5 text-red-300" onClick={() => void act(`/api/admin/privacy/purge?uid=${encodeURIComponent(r.uid)}`, true)}>{tr("ui_admin_privacy_purge")}</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
