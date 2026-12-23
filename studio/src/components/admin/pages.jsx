import { WalletTerms } from "./money";
import { useState } from "react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import {
  Badge, Card, ConfirmAction, Donut, KV, Loading, MiniChart, Pager, SearchBox, Select, Stat, Table, Tabs,
  ago, errMsg, fmtBytes, fmtMs, fmtTime, post, qs, useLoad,
} from "./ui";
import { UserActivityCard } from "./pages2";

const go = (hash) => {
  window.location.hash = hash;
};

/* ------------------------------------------------------------------ dashboard */

export function DashboardPage() {
  const { data, error, loading } = useLoad(() => api("/api/admin/dashboard"), []);
  if (loading || error) return <Loading error={error} />;
  const t = data.totals;
  const labels = data.series.map((s) => s.date);
  const palette = ["#7c6cff", "#34d399", "#f59e0b", "#4f8cff", "#f472b6"];
  const social = data.social || {};
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label={tr("adm_users")} value={t.users} sub={tr("adm_new_7d", { n: t.new7d })} />
        <Stat label={tr("adm_active_24h")} value={t.active24h} sub={tr("adm_active_7d", { n: t.active7d })} tone="ok" />
        <Stat label={tr("adm_workspaces")} value={t.orgs} />
        <Stat label={tr("adm_projects")} value={t.projects} />
        <Stat label={tr("adm_failed_logins_24h")} value={t.failedLogins24h} tone={t.failedLogins24h > 20 ? "bad" : t.failedLogins24h ? "warn" : ""} />
        <Stat label={tr("adm_disabled")} value={t.disabled} tone={t.disabled ? "warn" : ""} />
        <Stat label={tr("adm_pending_deletions")} value={t.pendingDeletions} />
        <Stat label={tr("adm_new_30d")} value={t.new30d} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={tr("adm_chart_signups")}>
          <MiniChart type="bar" labels={labels} series={[{ name: tr("adm_signups"), color: palette[0], data: data.series.map((s) => s.signups) }]} />
        </Card>
        <Card title={tr("adm_chart_logins")}>
          <MiniChart
            labels={labels}
            series={[
              { name: tr("adm_login_ok"), color: palette[1], data: data.series.map((s) => s.logins) },
              { name: tr("adm_login_fail"), color: "#f87171", data: data.series.map((s) => s.failed) },
            ]}
          />
        </Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title={tr("adm_plans")}>
          <Donut data={Object.entries(data.plans).map(([name, value], i) => ({ name, value, color: palette[i % palette.length] }))} />
        </Card>
        <Card title={tr("adm_social_jobs")} actions={<button type="button" className="btn-ghost text-xs" onClick={() => go("#/social")}>{tr("adm_open")}</button>}>
          <KV rows={Object.keys(social).map((k) => [tr(`adm_status_${k}`), social[k]])} />
        </Card>
        <Card title={tr("adm_queue")}>
          <KV
            rows={[
              [tr("adm_queue_backend"), data.queue?.backend || "—"],
              [tr("adm_queue_pending"), data.queue?.redisPending ?? "—"],
              [tr("adm_queue_processing"), data.queue?.redisProcessing ?? "—"],
              [tr("adm_queue_workers"), data.queue?.pool?.workers ?? "—"],
            ]}
          />
        </Card>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ users */

function useFilters(initial) {
  const [f, setF] = useState(initial);
  const set = (patch) => setF((x) => ({ ...x, page: 1, ...patch }));
  return [f, set, (page) => setF((x) => ({ ...x, page }))];
}

export function UsersPage() {
  const [f, set, setPage] = useFilters({ q: "", status: "", plan: "", sort: "created", page: 1 });
  const { data, error, loading } = useLoad(() => api(`/api/admin/users${qs({ ...f, limit: 25 })}`), [JSON.stringify(f)]);
  const cols = [
    {
      key: "email", label: tr("adm_user"),
      render: (u) => (
        <div>
          <div className="font-medium">{u.email}</div>
          <div className="text-xs text-[var(--muted)]">{u.name}</div>
        </div>
      ),
    },
    { key: "orgs", label: tr("adm_workspaces"), render: (u) => u.orgs.map((o) => `${o.name} · ${o.plan}`).join(", ") || "—" },
    {
      key: "state", label: tr("adm_status"),
      render: (u) => (
        <span className="flex flex-wrap gap-1">
          {u.disabled ? <Badge tone="bad">{tr("adm_disabled")}</Badge> : <Badge tone="ok">{tr("adm_active")}</Badge>}
          {u.isAdmin ? <Badge tone="info">admin</Badge> : null}
          {u.pendingDeletion ? <Badge tone="warn">{tr("adm_pending_deletion")}</Badge> : null}
          {u.mfa ? <Badge>2FA</Badge> : null}
          {u.emailVerified ? null : <Badge tone="muted">{tr("adm_unverified")}</Badge>}
        </span>
      ),
    },
    { key: "projects", label: tr("adm_projects"), className: "tabular-nums" },
    { key: "lastLoginAt", label: tr("adm_last_login"), render: (u) => ago(u.lastLoginAt) },
    { key: "createdAt", label: tr("adm_created"), render: (u) => fmtTime(u.createdAt) },
  ];
  return (
    <Card>
      <div className="mb-3 flex flex-wrap gap-2">
        <div className="min-w-[220px] flex-1"><SearchBox value={f.q} onChange={(q) => set({ q })} placeholder={tr("adm_search_users")} /></div>
        <Select value={f.status} onChange={(status) => set({ status })} options={[["", tr("adm_all_status")], ["active", tr("adm_active")], ["disabled", tr("adm_disabled")], ["pending_deletion", tr("adm_pending_deletion")]]} />
        <Select value={f.plan} onChange={(plan) => set({ plan })} options={[["", tr("adm_all_plans")], ["free", "free"], ["pro", "pro"], ["team", "team"]]} />
        <Select value={f.sort} onChange={(sort) => set({ sort })} options={[["created", tr("adm_sort_created")], ["last_login", tr("adm_sort_login")], ["email", tr("adm_sort_email")]]} />
      </div>
      {loading || error ? <Loading error={error} /> : (
        <>
          <Table columns={cols} rows={data.users} onRow={(u) => go(`#/users/${u.id}`)} />
          <Pager page={data.page} limit={data.limit} total={data.total} onPage={setPage} />
        </>
      )}
    </Card>
  );
}

function b64url(obj) {
  return btoa(unescape(encodeURIComponent(JSON.stringify(obj)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function UserDetailPage({ uid, me }) {
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/users/${uid}`), [uid]);
  const [dlg, setDlg] = useState(null);
  const [link, setLink] = useState("");
  if (loading || error) return <Loading error={error} />;
  const u = data.user;
  const act = (action, extra) => (reason) => post(`/api/admin/users/${uid}/actions/${action}`, { reason, ...(extra || {}) });
  const open = (cfg) => setDlg(cfg);
  const impersonate = async () => {
    try {
      const r = await post(`/api/admin/users/${uid}/actions/impersonate`, {});
      const d = r.data;
      const frag = b64url({ token: d.token, by: me?.email, user: { userId: d.userId, username: d.username, email: d.email, avatar: "", demo: false, isAdmin: false } });
      window.open(`/#om-imp=${frag}`, "_blank", "noopener");
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const evCols = [
    { key: "ts", label: tr("adm_time"), render: (e) => fmtTime(e.ts) },
    { key: "event", label: tr("adm_event"), render: (e) => tr(`adm_ev_${e.event}`, {}, e.event) },
    { key: "ok", label: tr("adm_result"), render: (e) => <Badge tone={e.ok ? "ok" : "bad"}>{e.ok ? "OK" : e.detail?.reason || "fail"}</Badge> },
    { key: "ip", label: "IP" },
    { key: "ua", label: tr("adm_device"), render: (e) => <span className="block max-w-[260px] truncate text-xs text-[var(--muted)]" title={e.ua}>{e.ua}</span> },
  ];
  const btn = (label, cfg, danger) => (
    <button type="button" className={danger ? "btn-danger" : "btn-secondary"} onClick={() => open(cfg)}>{label}</button>
  );
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <button type="button" className="text-xs text-[var(--muted)] hover:underline" onClick={() => go("#/users")}>← {tr("adm_users")}</button>
          <h2 className="text-xl font-semibold">{u.email}</h2>
          <div className="mt-1 flex flex-wrap gap-1">
            {u.disabled ? <Badge tone="bad">{tr("adm_disabled")}</Badge> : <Badge tone="ok">{tr("adm_active")}</Badge>}
            {u.isAdmin ? <Badge tone="info">admin</Badge> : null}
            {u.mfa ? <Badge>2FA</Badge> : null}
            {u.emailVerified ? <Badge tone="ok">{tr("adm_verified")}</Badge> : <Badge>{tr("adm_unverified")}</Badge>}
            {u.pendingDeletion ? <Badge tone="warn">{tr("adm_pending_deletion")}</Badge> : null}
          </div>
        </div>
        {u.isAdmin ? null : (
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn-primary" disabled={u.disabled} onClick={impersonate}>{tr("adm_impersonate")}</button>
            {u.disabled
              ? btn(tr("adm_enable"), { title: tr("adm_enable"), run: act("enable"), askReason: "optional" })
              : btn(tr("adm_disable"), { title: tr("adm_disable"), text: tr("adm_disable_text"), run: act("disable"), askReason: "optional", danger: true }, true)}
            {btn(tr("adm_revoke_sessions"), { title: tr("adm_revoke_sessions"), text: tr("adm_revoke_text"), run: act("revoke_sessions") })}
            {btn(tr("adm_reset_password"), { title: tr("adm_reset_password"), text: tr("adm_reset_pw_text"), run: async (r) => { const x = await act("reset_password")(r); setLink(x.link); } })}
            {u.mfa ? btn(tr("adm_reset_mfa"), { title: tr("adm_reset_mfa"), text: tr("adm_reset_mfa_text"), run: act("reset_mfa"), danger: true }, true) : null}
            {u.emailVerified ? null : btn(tr("adm_verify_email"), { title: tr("adm_verify_email"), run: act("verify_email") })}
            {u.pendingDeletion ? btn(tr("adm_purge"), { title: tr("adm_purge"), text: tr("adm_purge_text"), run: act("purge"), danger: true }, true) : null}
            {u.pendingDeletion
              ? btn(tr("adm_restore"), { title: tr("adm_restore"), run: act("restore") })
              : btn(tr("adm_soft_delete"), { title: tr("adm_soft_delete"), text: tr("adm_soft_delete_text"), run: act("soft_delete"), danger: true, askReason: "optional" }, true)}
          </div>
        )}
      </div>
      {link ? (
        <div className="rounded-lg border border-amber-400/30 bg-amber-400/10 p-3 text-sm">
          <div className="mb-1 font-medium">{tr("adm_reset_link_title")}</div>
          <input className="field text-xs" readOnly value={link} onFocus={(e) => e.target.select()} />
          <div className="mt-1 text-[11px] text-[var(--muted)]">{tr("adm_reset_link_note")}</div>
        </div>
      ) : null}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title={tr("adm_profile")}>
          <KV rows={[
            ["ID", <code key="i" className="text-xs">{u.id}</code>], [tr("adm_name"), u.name || "—"], [tr("adm_created"), fmtTime(u.createdAt)],
            [tr("adm_last_login"), u.lastLoginAt ? `${fmtTime(u.lastLoginAt)} (${ago(u.lastLoginAt)})` : "—"], [tr("adm_projects"), u.projects],
            [tr("adm_session_version"), data.tokenVersion],
            ...(data.pending ? [[tr("adm_purge_after"), fmtTime(data.pending.purgeAfter)]] : []),
          ]} />
        </Card>
        <Card title={tr("adm_workspaces")} className="lg:col-span-2">
          <Table
            columns={[
              { key: "name", label: tr("adm_name"), render: (o) => <button type="button" className="text-[var(--accent-2)] hover:underline" onClick={() => go(`#/orgs/${o.id}`)}>{o.name}</button> },
              { key: "role", label: tr("adm_role"), render: (o) => <Badge>{o.role}</Badge> },
              { key: "plan", label: tr("adm_plan") },
              { key: "credits", label: tr("adm_credits"), className: "tabular-nums" },
              { key: "members", label: tr("adm_members"), render: (o) => o.members.length },
            ]}
            rows={data.orgs}
          />
        </Card>
      </div>
      <Card title={tr("adm_signin_history")} actions={<button type="button" className="btn-ghost text-xs" onClick={() => go(`#/events?userId=${uid}`)}>{tr("adm_open")}</button>}>
        <Table columns={evCols} rows={data.events} />
      </Card>
      <UserActivityCard uid={uid} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={tr("adm_projects")}>
          <Table onRow={(p) => go(`#/projects/${p.id}`)} columns={[
            { key: "title", label: tr("adm_title") },
            { key: "updatedAt", label: tr("adm_updated"), render: (p) => fmtMs(p.updatedAt) },
            { key: "flags", label: "", render: (p) => (p.deleted ? <Badge tone="warn">{tr("adm_hidden")}</Badge> : p.public ? <Badge>public</Badge> : null) },
          ]} rows={data.projects} />
        </Card>
        <Card title={tr("adm_social_accounts")}>
          <Table columns={[
            { key: "provider", label: tr("adm_provider") },
            { key: "accountName", label: tr("adm_name"), render: (a) => a.accountName || a.name || a.account_name || "—" },
            { key: "needsReauth", label: tr("adm_status"), render: (a) => (a.needsReauth ? <Badge tone="warn">{tr("adm_needs_reauth")}</Badge> : <Badge tone="ok">OK</Badge>) },
          ]} rows={data.social} />
        </Card>
      </div>
      <Card title={tr("adm_admin_actions")}>
        <Table columns={[
          { key: "ts", label: tr("adm_time"), render: (a) => fmtTime(a.ts) },
          { key: "actorEmail", label: tr("adm_actor") },
          { key: "action", label: tr("adm_action") },
          { key: "detail", label: tr("adm_detail"), render: (a) => <span className="text-xs text-[var(--muted)]">{a.detail?.reason || ""}</span> },
        ]} rows={data.audit} />
      </Card>
      {dlg ? <ConfirmAction {...dlg} onClose={(done) => { setDlg(null); if (done) reload(); }} /> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ workspaces */

export function OrgsPage() {
  const [f, set, setPage] = useFilters({ q: "", plan: "", page: 1 });
  const { data, error, loading } = useLoad(() => api(`/api/admin/orgs${qs({ ...f, limit: 25 })}`), [JSON.stringify(f)]);
  return (
    <Card>
      <div className="mb-3 flex flex-wrap gap-2">
        <div className="min-w-[220px] flex-1"><SearchBox value={f.q} onChange={(q) => set({ q })} /></div>
        <Select value={f.plan} onChange={(plan) => set({ plan })} options={[["", tr("adm_all_plans")], ["free", "free"], ["pro", "pro"], ["team", "team"]]} />
      </div>
      {loading || error ? <Loading error={error} /> : (
        <>
          <Table
            onRow={(o) => go(`#/orgs/${o.id}`)}
            columns={[
              { key: "name", label: tr("adm_name"), render: (o) => <span className="font-medium">{o.name}</span> },
              { key: "plan", label: tr("adm_plan"), render: (o) => <Badge tone={o.plan === "free" ? "muted" : "info"}>{o.plan}</Badge> },
              { key: "members", label: tr("adm_members"), className: "tabular-nums" },
              { key: "credits", label: tr("adm_credits"), className: "tabular-nums" },
              { key: "createdAt", label: tr("adm_created"), render: (o) => fmtTime(o.createdAt) },
            ]}
            rows={data.orgs}
          />
          <Pager page={data.page} limit={data.limit} total={data.total} onPage={setPage} />
        </>
      )}
    </Card>
  );
}

export function OrgDetailPage({ oid }) {
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/orgs/${oid}`), [oid]);
  const [delta, setDelta] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  if (loading || error) return <Loading error={error} />;
  const o = data.org;
  const run = async (fn, okMsg) => {
    setBusy(true);
    try {
      await fn();
      toast.success(okMsg || tr("adm_saved"));
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-4">
      <div>
        <button type="button" className="text-xs text-[var(--muted)] hover:underline" onClick={() => go("#/orgs")}>← {tr("adm_workspaces")}</button>
        <h2 className="text-xl font-semibold">{o.name}</h2>
        <code className="text-xs text-[var(--muted)]">{o.id}</code>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        {data.wallet ? <div className="lg:col-span-3"><WalletTerms key={oid} orgId={oid} wallet={data.wallet} onSaved={reload} /></div> : null}
        <Card title={tr("adm_plan")}>
          <Select value={o.plan} onChange={(plan) => run(() => post(`/api/admin/orgs/${oid}/plan`, { plan }))} options={data.plans.map((p) => [p, p])} />
          <p className="mt-2 text-[11px] text-[var(--muted)]">{data.meteringEnabled ? tr("adm_plan_enforced") : tr("adm_plan_not_enforced")}</p>
        </Card>
        <Card title={`${tr("adm_credits")}: ${o.credits}`} className="lg:col-span-2">
          <div className="flex flex-wrap gap-2">
            <input className="field !w-28" type="number" placeholder="+/-" value={delta} onChange={(e) => setDelta(e.target.value)} />
            <input className="field min-w-[200px] flex-1" placeholder={tr("adm_reason")} value={reason} onChange={(e) => setReason(e.target.value)} />
            <button type="button" className="btn-primary" disabled={busy || !delta || !reason.trim()} onClick={() => run(async () => { await post(`/api/admin/orgs/${oid}/credits`, { delta: Number(delta), reason }); setDelta(""); setReason(""); })}>
              {tr("adm_apply")}
            </button>
          </div>
        </Card>
      </div>
      {Object.keys(data.usage || {}).length ? (
        <Card title={tr("adm_usage")}>
          <div className="grid gap-4 md:grid-cols-2">
            {Object.entries(data.usage).map(([period, metrics]) => (
              <div key={period}>
                <div className="mb-2 text-xs uppercase text-[var(--muted)]">{tr(`adm_period_${period}`)}</div>
                {Object.entries(metrics).map(([m, v]) => (
                  <div key={m} className="mb-2">
                    <div className="flex justify-between text-xs"><span>{tr(`adm_metric_${m}`, {}, m)}</span><span className="tabular-nums">{v.used} / {v.limit || "∞"}</span></div>
                    <div className="mt-1 h-1.5 rounded bg-white/10"><div className="h-1.5 rounded bg-[var(--accent)]" style={{ width: `${v.limit ? Math.min(100, (v.used / v.limit) * 100) : 0}%` }} /></div>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </Card>
      ) : null}
      <Card title={tr("adm_members")}>
        <Table
          columns={[
            { key: "email", label: "Email", render: (m) => <button type="button" className="text-[var(--accent-2)] hover:underline" onClick={() => go(`#/users/${m.userId}`)}>{m.email}</button> },
            { key: "name", label: tr("adm_name") },
            { key: "role", label: tr("adm_role"), render: (m) => <Select value={m.role} onChange={(role) => run(() => post(`/api/admin/orgs/${oid}/members/${m.userId}/role`, { role }))} options={["owner", "admin", "member", "viewer"].map((r) => [r, r])} /> },
          ]}
          rows={data.members}
        />
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={tr("adm_ledger")}>
          <Table columns={[
            { key: "ts", label: tr("adm_time"), render: (l) => fmtTime(l.ts) },
            { key: "delta", label: "Δ", render: (l) => <b className={l.delta > 0 ? "text-[var(--ok)]" : "text-red-400"}>{l.delta > 0 ? `+${l.delta}` : l.delta}</b> },
            { key: "balance", label: tr("adm_balance"), className: "tabular-nums" },
            { key: "reason", label: tr("adm_reason") },
          ]} rows={data.ledger} />
        </Card>
        <Card title={tr("adm_projects")}>
          <Table columns={[
            { key: "title", label: tr("adm_title") },
            { key: "updatedAt", label: tr("adm_updated"), render: (p) => fmtMs(p.updatedAt) },
          ]} rows={data.projects} />
        </Card>
      </div>
      <Card title={tr("adm_admin_actions")}>
        <Table columns={[
          { key: "ts", label: tr("adm_time"), render: (a) => fmtTime(a.ts) },
          { key: "actorEmail", label: tr("adm_actor") }, { key: "action", label: tr("adm_action") },
          { key: "detail", label: tr("adm_detail"), render: (a) => <code className="text-xs text-[var(--muted)]">{JSON.stringify(a.detail)}</code> },
        ]} rows={data.audit} />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ logs */

const EVENTS = ["login", "register", "logout", "password_change", "admin_impersonation"];

export function EventsPage({ initial }) {
  const [f, set, setPage] = useFilters({ q: "", event: "", ok: "", userId: initial?.userId || "", page: 1 });
  const { data, error, loading } = useLoad(() => api(`/api/admin/events${qs({ ...f, limit: 50 })}`), [JSON.stringify(f)]);
  return (
    <Card>
      <div className="mb-3 flex flex-wrap gap-2">
        <div className="min-w-[220px] flex-1"><SearchBox value={f.q} onChange={(q) => set({ q })} placeholder={tr("adm_search_events")} /></div>
        <Select value={f.event} onChange={(event) => set({ event })} options={[["", tr("adm_all_events")], ...EVENTS.map((e) => [e, tr(`adm_ev_${e}`, {}, e)])]} />
        <Select value={f.ok} onChange={(ok) => set({ ok })} options={[["", tr("adm_all_results")], ["1", tr("adm_login_ok")], ["0", tr("adm_login_fail")]]} />
        {f.userId ? <button type="button" className="btn-ghost" onClick={() => set({ userId: "" })}>✕ {tr("adm_one_user")}</button> : null}
      </div>
      {loading || error ? <Loading error={error} /> : (
        <>
          <Table
            columns={[
              { key: "ts", label: tr("adm_time"), render: (e) => fmtTime(e.ts) },
              { key: "event", label: tr("adm_event"), render: (e) => tr(`adm_ev_${e.event}`, {}, e.event) },
              { key: "email", label: "Email", render: (e) => (e.user_id ? <button type="button" className="text-[var(--accent-2)] hover:underline" onClick={() => go(`#/users/${e.user_id}`)}>{e.email}</button> : e.email || "—") },
              { key: "ok", label: tr("adm_result"), render: (e) => <Badge tone={e.ok ? "ok" : "bad"}>{e.ok ? "OK" : e.detail?.reason || "fail"}</Badge> },
              { key: "ip", label: "IP" },
              { key: "ua", label: tr("adm_device"), render: (e) => <span className="block max-w-[320px] truncate text-xs text-[var(--muted)]" title={e.ua}>{e.ua}</span> },
            ]}
            rows={data.events}
          />
          <Pager page={data.page} limit={data.limit} total={data.total} onPage={setPage} />
        </>
      )}
    </Card>
  );
}

export function AuditPage() {
  const [f, set, setPage] = useFilters({ q: "", action: "", page: 1 });
  const { data, error, loading } = useLoad(() => api(`/api/admin/audit${qs({ ...f, limit: 50 })}`), [JSON.stringify(f)]);
  return (
    <Card>
      <div className="mb-3 flex flex-wrap gap-2">
        <div className="min-w-[220px] flex-1"><SearchBox value={f.q} onChange={(q) => set({ q })} /></div>
        <input className="field !w-56 !py-2" placeholder={tr("adm_action")} value={f.action} onChange={(e) => set({ action: e.target.value })} />
      </div>
      {loading || error ? <Loading error={error} /> : (
        <>
          <Table
            columns={[
              { key: "ts", label: tr("adm_time"), render: (a) => fmtTime(a.ts) },
              { key: "actorEmail", label: tr("adm_actor") },
              { key: "action", label: tr("adm_action"), render: (a) => <Badge tone="info">{a.action}</Badge> },
              { key: "target", label: tr("adm_target"), render: (a) => <code className="text-xs">{a.target}</code> },
              { key: "detail", label: tr("adm_detail"), render: (a) => <code className="text-xs text-[var(--muted)]">{JSON.stringify(a.detail)}</code> },
            ]}
            rows={data.entries}
          />
          <Pager page={data.page} limit={data.limit} total={data.total} onPage={setPage} />
        </>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ projects, social, system */

export function SocialPage() {
  const [status, setStatus] = useState("");
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/social/jobs${qs({ status })}`), [status]);
  const act = async (id, a) => {
    try {
      await post(`/api/admin/jobs/${id}/${a}`);
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <Card>
      <div className="mb-3">
        <Select value={status} onChange={setStatus} options={[["", tr("adm_all_status")], ...["queued", "processing", "published", "failed", "cancelled"].map((s) => [s, tr(`adm_status_${s}`)])]} />
      </div>
      {loading || error ? <Loading error={error} /> : (
        <Table
          columns={[
            { key: "createdAt", label: tr("adm_time"), render: (j) => fmtTime(j.createdAt) },
            { key: "userEmail", label: tr("adm_user"), render: (j) => <button type="button" className="text-[var(--accent-2)] hover:underline" onClick={() => go(`#/users/${j.userId}`)}>{j.userEmail || j.userId}</button> },
            { key: "provider", label: tr("adm_provider") },
            { key: "title", label: tr("adm_title") },
            { key: "status", label: tr("adm_status"), render: (j) => <Badge tone={j.status === "published" ? "ok" : j.status === "failed" ? "bad" : "muted"}>{tr(`adm_status_${j.status}`)}</Badge> },
            { key: "errorCode", label: tr("adm_error"), render: (j) => (j.errorCode ? <span className="text-xs text-red-300" title={j.errorDetail}>{j.errorCategory} · {j.errorCode}</span> : "") },
            { key: "act", label: "", render: (j) => (j.status === "failed" ? <button type="button" className="btn-ghost text-xs" onClick={() => act(j.id, "retry")}>{tr("adm_retry")}</button> : j.status === "queued" ? <button type="button" className="btn-ghost text-xs" onClick={() => act(j.id, "cancel")}>{tr("adm_cancel_job")}</button> : null) },
          ]}
          rows={data.jobs}
        />
      )}
    </Card>
  );
}

export function SystemPage() {
  const { data, error, loading } = useLoad(() => api("/api/admin/system"), []);
  if (loading || error) return <Loading error={error} />;
  const yn = (v) => <Badge tone={v ? "ok" : "muted"}>{v ? tr("adm_on") : tr("adm_off")}</Badge>;
  const pct = data.disk?.total ? Math.round((data.disk.used / data.disk.total) * 100) : 0;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title={tr("adm_services")}>
        <KV rows={[
          ["Postgres", <Badge key="p" tone={data.postgres.ok ? "ok" : "bad"}>{data.postgres.ok ? "OK" : "down"}</Badge>],
          [tr("adm_projects"), data.postgres.projects ?? "—"],
          ["Redis", <Badge key="r" tone={data.redis ? "ok" : "bad"}>{data.redis ? "OK" : "down"}</Badge>],
          [tr("adm_queue"), `${data.queue?.backend || "—"} · ${data.queue?.redisPending ?? 0} ${tr("adm_queue_pending")}`],
          ["Python", data.python], [tr("adm_host"), data.host],
        ]} />
      </Card>
      <Card title={tr("adm_disk")}>
        {data.disk?.total ? (
          <>
            <div className="mb-1 text-sm">{fmtBytes(data.disk.used)} / {fmtBytes(data.disk.total)} ({pct}%)</div>
            <div className="h-2 rounded bg-white/10"><div className={`h-2 rounded ${pct > 85 ? "bg-red-400" : "bg-[var(--accent)]"}`} style={{ width: `${pct}%` }} /></div>
            <code className="mt-2 block text-xs text-[var(--muted)]">{data.disk.root}</code>
          </>
        ) : "—"}
      </Card>
      <Card title={tr("adm_config")}>
        <KV rows={[
          ["SaaS", yn(data.flags.saasMode)], [tr("adm_metering"), yn(data.flags.metering)], [tr("adm_media_storage"), data.flags.mediaStorage],
          ["STUDIO_SECRETS_KEY", yn(data.flags.secretsKey)], [tr("adm_ip_allowlist"), yn(data.flags.adminAllowlist)],
          ["TikTok", yn(data.flags.tiktok)], ["YouTube", yn(data.flags.youtube)], ["MinIO / S3", yn(data.flags.objectStore)],
        ]} />
      </Card>
      <Card title={tr("adm_admins")}>
        <ul className="space-y-1 text-sm">{data.admins.map((a) => <li key={a}>{a}</li>)}</ul>
        <p className="mt-2 text-[11px] text-[var(--muted)]">{tr("adm_admins_note")}</p>
      </Card>
    </div>
  );
}
