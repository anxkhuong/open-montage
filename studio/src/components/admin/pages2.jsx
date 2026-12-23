import { useEffect, useState } from "react";
import { Film, Image as ImageIcon, Music, Play, Plus, RotateCcw, Save, Trash2 } from "lucide-react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import {
  Badge, Card, ConfirmAction, Loading, MiniChart, Modal, SearchBox, Select, Stat, Table,
  errMsg, fmtBytes, fmtMs, fmtTime, post, qs, useLoad,
} from "./ui";

const go = (hash) => {
  window.location.hash = hash;
};
const link = "text-[var(--accent-2)] hover:underline";
const CATEGORIES = ["prompt", "project", "media", "workspace", "account", "billing", "social", "settings", "admin", "other"];
const CAT_TONE = { prompt: "info", project: "ok", media: "ok", workspace: "muted", account: "muted", billing: "warn", social: "info", settings: "warn", admin: "bad", other: "muted" };

/** Cursor-paged list: appends pages, never re-counts the table. */
function useCursorList(path, params, deps) {
  const [rows, setRows] = useState([]);
  const [next, setNext] = useState("");
  const [state, setState] = useState({ loading: true, error: "" });
  const load = async (cursor, append) => {
    setState({ loading: true, error: "" });
    try {
      const d = await api(`${path}${qs({ ...params, cursor })}`);
      const list = d.events || d.projects || [];
      setRows((r) => (append ? [...r, ...list] : list));
      setNext(d.nextCursor || "");
      setState({ loading: false, error: "" });
    } catch (e) {
      setState({ loading: false, error: errMsg(e) });
    }
  };
  useEffect(() => {
    void load("", false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { rows, next, ...state, more: () => load(next, true), reload: () => load("", false) };
}

/* ------------------------------------------------------------------ activity */

function DetailView({ ev }) {
  const d = ev.detail || {};
  const big = ["system", "prompt", "output", "error"].filter((k) => typeof d[k] === "string" && d[k]);
  const input = d.input && typeof d.input === "object" ? d.input : null;
  const rest = Object.fromEntries(Object.entries(d).filter(([k]) => !big.includes(k) && k !== "input"));
  const pre = "max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-black/30 p-3 text-xs";
  return (
    <div className="space-y-3 text-sm">
      <div className="grid grid-cols-2 gap-2 text-xs text-[var(--muted)] md:grid-cols-4">
        <div>{tr("adm_time")}<div className="text-[var(--ink)]">{fmtMs(ev.ts)}</div></div>
        <div>{tr("adm_user")}<div className="text-[var(--ink)]">{ev.email || ev.user_id || "—"}</div></div>
        <div>IP<div className="text-[var(--ink)]">{ev.ip || "—"}</div></div>
        <div>{tr("adm_target")}<div className="break-all text-[var(--ink)]">{ev.target || "—"}</div></div>
      </div>
      {ev.imp ? <Badge tone="warn">{tr("adm_via_impersonation")}</Badge> : null}
      {input ? (
        <div>
          <div className="label">{tr("adm_act_input")}</div>
          {Object.entries(input).map(([k, v]) => (
            <div key={k} className="mb-2">
              <div className="text-xs text-[var(--muted)]">{k}</div>
              <pre className={pre}>{typeof v === "string" ? v : JSON.stringify(v, null, 2)}</pre>
            </div>
          ))}
        </div>
      ) : null}
      {big.map((k) => (
        <div key={k}>
          <div className="label">{tr(`adm_act_${k}`, {}, k)}</div>
          <pre className={pre}>{d[k]}</pre>
        </div>
      ))}
      {Object.keys(rest).length ? <pre className={pre}>{JSON.stringify(rest, null, 2)}</pre> : null}
    </div>
  );
}

export function ActivityPage({ initial }) {
  const [f, setF] = useState({ q: "", category: "", action: "", ok: "", days: initial?.days || "7", userId: initial?.userId || "", target: initial?.target || "", tenantId: initial?.tenantId || "" });
  const set = (p) => setF((x) => ({ ...x, ...p }));
  const [open, setOpen] = useState(null);
  const list = useCursorList("/api/admin/activity", { ...f, limit: 50 }, [JSON.stringify(f)]);
  const sum = useLoad(() => api(`/api/admin/activity/summary${qs({ days: f.days, tenantId: f.tenantId })}`), [f.days, f.tenantId]);
  const s = sum.data;
  return (
    <div className="space-y-4">
      {s ? (
        <div className="grid gap-4 lg:grid-cols-3">
          <div className="grid grid-cols-2 gap-3 lg:col-span-1">
            {["prompt", "project", "media", "workspace"].map((c) => (
              <Stat key={c} label={tr(`adm_cat_${c}`)} value={s.categories[c]?.n || 0} sub={s.categories[c]?.fails ? tr("adm_act_fails", { n: s.categories[c].fails }) : ""} tone={s.categories[c]?.fails ? "warn" : ""} />
            ))}
          </div>
          <Card title={tr("adm_act_chart")} className="lg:col-span-1">
            <MiniChart type="bar" height={130} labels={s.series.map((x) => x.date)} series={[{ name: tr("adm_events"), color: "#7c6cff", data: s.series.map((x) => x.n) }]} />
          </Card>
          <Card title={tr("adm_act_top")} className="lg:col-span-1">
            <div className="space-y-1 text-xs">
              {s.top.slice(0, 7).map((a) => (
                <button key={a.action} type="button" className="flex w-full items-center justify-between rounded px-1 py-0.5 hover:bg-white/5" onClick={() => set({ action: a.action })}>
                  <code>{a.action}</code><span className="text-[var(--muted)]">{a.n}</span>
                </button>
              ))}
              {!s.top.length ? <div className="text-[var(--muted)]">—</div> : null}
            </div>
          </Card>
        </div>
      ) : null}
      <Card>
        <div className="mb-3 flex flex-wrap gap-2">
          <div className="min-w-[220px] flex-1"><SearchBox value={f.q} onChange={(q) => set({ q })} placeholder={tr("adm_act_search")} /></div>
          <Select value={f.category} onChange={(category) => set({ category })} options={[["", tr("adm_all_categories")], ...CATEGORIES.map((c) => [c, tr(`adm_cat_${c}`)])]} />
          <input className="field !w-44 !py-2" placeholder={tr("adm_action")} value={f.action} onChange={(e) => set({ action: e.target.value })} />
          <Select value={f.ok} onChange={(ok) => set({ ok })} options={[["", tr("adm_all_results")], ["1", "OK"], ["0", tr("adm_act_failed")]]} />
          <Select value={f.days} onChange={(days) => set({ days })} options={[["1", tr("adm_days", { n: 1 })], ["7", tr("adm_days", { n: 7 })], ["30", tr("adm_days", { n: 30 })], ["92", tr("adm_days", { n: 92 })]]} />
          {f.userId ? <button type="button" className="btn-ghost" onClick={() => set({ userId: "" })}>✕ {tr("adm_one_user")}</button> : null}
          {f.target ? <button type="button" className="btn-ghost" onClick={() => set({ target: "" })}>✕ {f.target.slice(0, 14)}</button> : null}
          {f.tenantId ? <button type="button" className="btn-ghost" onClick={() => set({ tenantId: "" })}>✕ {tr("adm_workspace")}</button> : null}
        </div>
        {list.error ? <Loading error={list.error} /> : (
          <>
            <Table
              onRow={setOpen}
              columns={[
                { key: "ts", label: tr("adm_time"), render: (e) => fmtMs(e.ts) },
                { key: "email", label: tr("adm_user"), render: (e) => (e.user_id ? <button type="button" className={link} onClick={(ev) => { ev.stopPropagation(); go(`#/users/${e.user_id}`); }}>{e.email || e.user_id.slice(0, 8)}</button> : e.email || "—") },
                { key: "category", label: tr("adm_category"), render: (e) => <Badge tone={CAT_TONE[e.category] || "muted"}>{tr(`adm_cat_${e.category}`, {}, e.category)}</Badge> },
                { key: "action", label: tr("adm_action"), render: (e) => <code className="text-xs">{e.action}</code> },
                { key: "preview", label: tr("adm_detail"), render: (e) => <span className="block max-w-[360px] truncate text-xs text-[var(--muted)]">{e.detail?.title || e.detail?.prompt || e.detail?.rel || Object.values(e.detail?.input || {}).find((v) => typeof v === "string") || e.target}</span> },
                { key: "ok", label: tr("adm_result"), render: (e) => <Badge tone={e.ok ? "ok" : "bad"}>{e.ok ? "OK" : e.status || "fail"}</Badge> },
              ]}
              rows={list.rows}
              empty={list.loading ? "…" : tr("adm_act_empty")}
            />
            <div className="flex items-center justify-between px-3 py-2 text-xs text-[var(--muted)]">
              <span>{tr("adm_act_loaded", { n: list.rows.length })} · {tr("adm_act_retention", { n: s?.retentionDays ?? "—" })}</span>
              {list.next ? <button type="button" className="btn-ghost" disabled={list.loading} onClick={() => void list.more()}>{tr("adm_load_more")}</button> : null}
            </div>
          </>
        )}
      </Card>
      {open ? <Modal wide title={`${open.action}`} onClose={() => setOpen(null)}><DetailView ev={open} /></Modal> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ projects + media */

export function ProjectsPage() {
  const [q, setQ] = useState("");
  const list = useCursorList("/api/admin/projects", { q, limit: 30 }, [q]);
  const [reindexing, setReindexing] = useState(false);
  return (
    <Card actions={<button type="button" className="btn-ghost" disabled={reindexing} onClick={async () => { setReindexing(true); try { await post("/api/admin/projects/reindex"); toast.success(tr("adm_reindex_started")); } catch (e) { toast.error(errMsg(e)); } setReindexing(false); }}><RotateCcw className="h-4 w-4" /> {tr("adm_reindex")}</button>}>
      <div className="mb-3"><SearchBox value={q} onChange={setQ} /></div>
      {list.error ? <Loading error={list.error} /> : (
        <>
          <Table
            onRow={(p) => go(`#/projects/${p.id}`)}
            columns={[
              { key: "title", label: tr("adm_title"), render: (p) => <span className="font-medium">{p.title}</span> },
              { key: "ownerEmail", label: tr("adm_owner"), render: (p) => (p.ownerId ? <button type="button" className={link} onClick={(e) => { e.stopPropagation(); go(`#/users/${p.ownerId}`); }}>{p.ownerEmail || p.ownerId}</button> : "—") },
              { key: "tenantId", label: tr("adm_workspace"), render: (p) => (p.tenantId ? <button type="button" className={link} onClick={(e) => { e.stopPropagation(); go(`#/orgs/${p.tenantId}`); }}>{p.tenantId.slice(0, 8)}</button> : "—") },
              { key: "updatedAt", label: tr("adm_updated"), render: (p) => fmtMs(p.updatedAt) },
              { key: "flags", label: "", render: (p) => (p.deleted ? <Badge tone="warn">{tr("adm_hidden")}</Badge> : p.public ? <Badge>public</Badge> : null) },
            ]}
            rows={list.rows}
            empty={list.loading ? "…" : tr("adm_projects_empty")}
          />
          {list.next ? <div className="p-2 text-center"><button type="button" className="btn-ghost" disabled={list.loading} onClick={() => void list.more()}>{tr("adm_load_more")}</button></div> : null}
        </>
      )}
    </Card>
  );
}

const KIND_ICON = { video: Film, image: ImageIcon, audio: Music, file: Film };

function Player({ pid, file, onClose }) {
  const [url, setUrl] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => {
    post(`/api/admin/projects/${pid}/media-sign`, { rel: file.rel }).then((d) => setUrl(d.url)).catch((e) => setErr(errMsg(e)));
  }, [pid, file.rel]);
  return (
    <Modal wide title={file.name} onClose={onClose}>
      {err ? <Loading error={err} /> : !url ? <Loading /> : file.kind === "video" ? (
        <video src={url} controls autoPlay className="max-h-[70vh] w-full rounded-lg bg-black" />
      ) : file.kind === "audio" ? (
        <audio src={url} controls autoPlay className="w-full" />
      ) : file.kind === "image" ? (
        <img src={url} alt={file.name} className="max-h-[70vh] w-full rounded-lg object-contain" />
      ) : (
        <a className={link} href={url} target="_blank" rel="noreferrer">{file.name}</a>
      )}
      <div className="text-xs text-[var(--muted)]">{file.rel} · {fmtBytes(file.bytes)} · {fmtTime(file.mtime)}</div>
    </Modal>
  );
}

export function ProjectDetailPage({ pid }) {
  const { data, error, loading } = useLoad(() => api(`/api/admin/projects/${encodeURIComponent(pid)}`), [pid]);
  const [play, setPlay] = useState(null);
  const [kind, setKind] = useState("video");
  if (loading || error) return <Loading error={error} />;
  const p = data.project;
  const files = data.files.filter((f) => !kind || f.kind === kind);
  return (
    <div className="space-y-4">
      <button type="button" className="btn-ghost" onClick={() => go("#/projects")}>← {tr("adm_back")}</button>
      <Card title={p.title}>
        <div className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
          <div><div className="label">{tr("adm_owner")}</div>{p.ownerId ? <button type="button" className={link} onClick={() => go(`#/users/${p.ownerId}`)}>{p.ownerEmail || p.ownerId}</button> : "—"}</div>
          <div><div className="label">{tr("adm_workspace")}</div>{p.tenantId ? <button type="button" className={link} onClick={() => go(`#/orgs/${p.tenantId}`)}>{p.tenantId.slice(0, 10)}</button> : "—"}</div>
          <div><div className="label">{tr("adm_updated")}</div>{p.updatedAt ? fmtTime(p.updatedAt) : "—"}</div>
          <div><div className="label">ID</div><code className="break-all text-xs">{p.id}</code></div>
        </div>
        {p.deleted ? <div className="mt-2"><Badge tone="warn">{tr("adm_hidden")}</Badge></div> : null}
      </Card>
      <Card title={tr("adm_media")} actions={
        <Select value={kind} onChange={setKind} options={[["", tr("adm_all_kinds")], ...["video", "image", "audio", "file"].map((k) => [k, `${tr(`adm_kind_${k}`)} (${data.totals[k] || 0})`])]} />
      }>
        {!files.length ? <div className="p-4 text-sm text-[var(--muted)]">{tr("adm_media_empty")}</div> : (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-5">
            {files.map((f) => {
              const Icon = KIND_ICON[f.kind] || Film;
              return (
                <button key={f.rel} type="button" onClick={() => setPlay(f)} className="group rounded-xl border border-[var(--line)] bg-white/[0.03] p-3 text-left hover:border-[var(--accent)]">
                  <div className="mb-2 grid h-20 place-items-center rounded-lg bg-black/30">
                    {f.kind === "video" ? <Play className="h-8 w-8 text-[var(--accent)]" /> : <Icon className="h-7 w-7 text-[var(--muted)]" />}
                  </div>
                  <div className="truncate text-xs font-medium" title={f.rel}>{f.name}</div>
                  <div className="text-[11px] text-[var(--muted)]">{fmtBytes(f.bytes)} · {fmtTime(f.mtime)}</div>
                </button>
              );
            })}
          </div>
        )}
      </Card>
      <Card title={tr("adm_nav_activity")} actions={<button type="button" className="btn-ghost" onClick={() => go(`#/activity?target=${encodeURIComponent(pid)}&days=92`)}>{tr("adm_view_all")}</button>}>
        <Table
          columns={[
            { key: "ts", label: tr("adm_time"), render: (e) => fmtMs(e.ts) },
            { key: "email", label: tr("adm_user"), render: (e) => e.email || "—" },
            { key: "action", label: tr("adm_action"), render: (e) => <code className="text-xs">{e.action}</code> },
            { key: "d", label: tr("adm_detail"), render: (e) => <span className="block max-w-[420px] truncate text-xs text-[var(--muted)]">{e.detail?.title || e.detail?.rel || Object.values(e.detail?.input || {}).find((v) => typeof v === "string") || ""}</span> },
          ]}
          rows={data.activity}
          empty={tr("adm_act_empty")}
        />
      </Card>
      {play ? <Player pid={pid} file={play} onClose={() => setPlay(null)} /> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ pricing */

const METRICS = ["tokens", "images", "video_seconds"];
const num = "field !py-1.5 !text-sm";

function PlanCard({ plan, view, onChange, onRemove, isNew }) {
  const set = (patch) => onChange({ ...plan, ...patch });
  const used = view.orgCounts?.[plan.id] || 0;
  return (
    <div className="panel space-y-3 p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {isNew ? <input className={`${num} !w-36`} placeholder="plan_id" value={plan.id} onChange={(e) => set({ id: e.target.value.toLowerCase() })} /> : <code className="rounded bg-white/10 px-2 py-1 text-xs">{plan.id}</code>}
          {used ? <Badge tone="info">{tr("adm_pr_in_use", { n: used })}</Badge> : null}
        </div>
        <button type="button" className="btn-ghost text-[var(--danger,#f87171)]" disabled={used > 0 || view.draftCount <= 1} title={used ? tr("adm_pr_cannot_remove") : ""} onClick={onRemove}><Trash2 className="h-4 w-4" /></button>
      </div>
      <div className="grid gap-2 md:grid-cols-3">
        {view.locales.map((lc) => (
          <label key={lc} className="block">
            <span className="label">{tr("adm_pr_name")} · {lc}</span>
            <input className={num} value={plan.name?.[lc] || ""} onChange={(e) => set({ name: { ...plan.name, [lc]: e.target.value } })} />
          </label>
        ))}
        {view.locales.map((lc) => (
          <label key={`d${lc}`} className="block">
            <span className="label">{tr("adm_pr_desc")} · {lc}</span>
            <input className={num} value={plan.desc?.[lc] || ""} onChange={(e) => set({ desc: { ...plan.desc, [lc]: e.target.value } })} />
          </label>
        ))}
      </div>
      <div className="grid gap-2 md:grid-cols-3">
        <label className="block"><span className="label">{tr("adm_pr_price", { cur: view.currency })}</span><input type="number" min="0" step="0.01" className={num} value={plan.priceMonthly} onChange={(e) => set({ priceMonthly: e.target.value })} /></label>
        <label className="block"><span className="label">{tr("adm_pr_credits")}</span><input type="number" min="0" className={num} value={plan.monthlyCredits} onChange={(e) => set({ monthlyCredits: e.target.value })} /></label>
        <label className="block"><span className="label">{tr("adm_pr_seats")}</span><input type="number" min="1" className={num} value={plan.seats} onChange={(e) => set({ seats: e.target.value })} /></label>
        <label className="block"><span className="label">{tr("adm_pr_storage")}</span><input type="number" min="0" className={num} value={plan.storageMb} onChange={(e) => set({ storageMb: e.target.value })} /></label>
      </div>
      <label className="flex items-center gap-1.5 text-xs">
        <input type="checkbox" checked={Boolean(plan.payg)} onChange={(e) => set({ payg: e.target.checked })} />
        {tr("adm_pr_payg")}
      </label>
      <div>
        <div className="label">{tr("adm_pr_features")}</div>
        <div className="flex flex-wrap gap-3 text-xs">
          {view.features.map((f) => (
            <label key={f} className="flex items-center gap-1.5">
              <input type="checkbox" checked={plan.features.includes(f)} onChange={(e) => set({ features: e.target.checked ? [...plan.features, f] : plan.features.filter((x) => x !== f) })} />
              {tr(`adm_feature_${f}`, {}, f)}
            </label>
          ))}
        </div>
      </div>
      <div>
        <div className="label">{tr("adm_pr_limits")} <span className="font-normal text-[var(--muted)]">({tr("adm_pr_zero_unlimited")})</span></div>
        <div className="grid grid-cols-[80px_repeat(3,1fr)] items-center gap-2 text-xs">
          <span />
          {METRICS.map((m) => <span key={m} className="text-[var(--muted)]">{tr(`adm_metric_${m}`)}</span>)}
          {["day", "month"].map((per) => (
            <FragmentRow key={per} label={tr(`adm_period_${per}`)}>
              {METRICS.map((m) => (
                <input key={m} type="number" min="0" className={num} value={plan.limits?.[per]?.[m] ?? 0} onChange={(e) => set({ limits: { ...plan.limits, [per]: { ...plan.limits?.[per], [m]: e.target.value } } })} />
              ))}
            </FragmentRow>
          ))}
        </div>
      </div>
    </div>
  );
}

function FragmentRow({ label, children }) {
  return (
    <>
      <span className="text-[var(--muted)]">{label}</span>
      {children}
    </>
  );
}

export function PricingPage() {
  const { data, error, loading, reload } = useLoad(() => api("/api/admin/pricing"), []);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (data) setDraft({ plans: data.plans.map((p) => ({ ...p })), topups: data.topups.map((t) => ({ ...t })), currency: data.currency, defaultPlan: data.defaultPlan });
  }, [data]);
  if (loading || error || !draft) return <Loading error={error} />;
  const view = { ...data, draftCount: draft.plans.length };
  const setPlan = (i, p) => setDraft((d) => ({ ...d, plans: d.plans.map((x, j) => (j === i ? p : x)) }));
  const save = async () => {
    setSaving(true);
    try {
      await post("/api/admin/pricing", { plans: draft.plans, topups: draft.topups, currency: draft.currency, defaultPlan: draft.defaultPlan });
      toast.success(tr("adm_saved"));
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    }
    setSaving(false);
  };
  const blank = { id: "", name: {}, desc: {}, priceMonthly: 0, monthlyCredits: 0, seats: 1, storageMb: 500, features: ["basic_models"], limits: { day: {}, month: {} } };
  return (
    <div className="space-y-4">
      {!data.metering ? <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-sm">{tr("adm_pr_metering_off")} <button type="button" className={link} onClick={() => go("#/settings")}>{tr("adm_nav_settings")}</button></div> : null}
      <Card title={tr("adm_pr_general")}>
        <div className="grid gap-3 md:grid-cols-3">
          <label className="block"><span className="label">{tr("adm_set_currency")}</span><input className={num} maxLength={3} value={draft.currency} onChange={(e) => setDraft({ ...draft, currency: e.target.value.toUpperCase() })} /></label>
          <label className="block"><span className="label">{tr("adm_set_default_plan")}</span>
            <select className={num} value={draft.defaultPlan} onChange={(e) => setDraft({ ...draft, defaultPlan: e.target.value })}>{draft.plans.map((p) => <option key={p.id} value={p.id}>{p.id}</option>)}</select>
          </label>
        </div>
      </Card>
      {draft.plans.map((p, i) => (
        <PlanCard key={i} plan={p} view={view} isNew={!data.plans.some((x) => x.id === p.id)} onChange={(np) => setPlan(i, np)} onRemove={() => setDraft((d) => ({ ...d, plans: d.plans.filter((_, j) => j !== i) }))} />
      ))}
      <button type="button" className="btn-ghost" onClick={() => setDraft((d) => ({ ...d, plans: [...d.plans, { ...blank, limits: { day: {}, month: {} } }] }))}><Plus className="h-4 w-4" /> {tr("adm_pr_add")}</button>
      <Card title={tr("adm_pr_topups")}>
        <div className="space-y-2">
          {draft.topups.map((t, i) => (
            <div key={i} className="grid grid-cols-[1fr_1fr_1fr_auto] items-end gap-2">
              <label className="block"><span className="label">ID</span><input className={num} value={t.id} onChange={(e) => setDraft((d) => ({ ...d, topups: d.topups.map((x, j) => (j === i ? { ...x, id: e.target.value } : x)) }))} /></label>
              <label className="block"><span className="label">{tr("adm_pr_credits")}</span><input type="number" min="1" className={num} value={t.credits} onChange={(e) => setDraft((d) => ({ ...d, topups: d.topups.map((x, j) => (j === i ? { ...x, credits: e.target.value } : x)) }))} /></label>
              <label className="block"><span className="label">{tr("adm_pr_topup_price", { cur: draft.currency })}</span><input type="number" min="0" step="0.01" className={num} value={t.price} onChange={(e) => setDraft((d) => ({ ...d, topups: d.topups.map((x, j) => (j === i ? { ...x, price: e.target.value } : x)) }))} /></label>
              <button type="button" className="btn-ghost" onClick={() => setDraft((d) => ({ ...d, topups: d.topups.filter((_, j) => j !== i) }))}><Trash2 className="h-4 w-4" /></button>
            </div>
          ))}
          <button type="button" className="btn-ghost" onClick={() => setDraft((d) => ({ ...d, topups: [...d.topups, { id: `topup_${d.topups.length + 1}`, credits: 100, price: 5 }] }))}><Plus className="h-4 w-4" /> {tr("adm_pr_add_topup")}</button>
        </div>
      </Card>
      <div className="sticky bottom-3 flex justify-end">
        <button type="button" className="btn-primary" disabled={saving} onClick={save}><Save className="h-4 w-4" /> {tr("adm_save")}</button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ settings */

function Field({ s, planIds, value, onChange }) {
  const locked = s.envLocked;
  if (s.type === "bool") return <input type="checkbox" className="h-5 w-5" checked={!!value} disabled={locked} onChange={(e) => onChange(e.target.checked)} />;
  if (s.type === "plan") return <select className={num} value={value ?? ""} disabled={locked} onChange={(e) => onChange(e.target.value)}>{planIds.map((id) => <option key={id} value={id}>{id}</option>)}</select>;
  const numeric = s.type === "int" || s.type === "float";
  return <input className={`${num} !w-40`} type={numeric ? "number" : "text"} min={s.min} max={s.max} step={s.type === "float" ? "0.05" : undefined} value={value ?? ""} disabled={locked} onChange={(e) => onChange(e.target.value)} />;
}

export function SettingsPage() {
  const { data, error, loading, reload } = useLoad(() => api("/api/admin/settings"), []);
  const [edits, setEdits] = useState({});
  const [saving, setSaving] = useState(false);
  if (loading || error) return <Loading error={error} />;
  const dirty = Object.keys(edits).length;
  const save = async (changes) => {
    setSaving(true);
    try {
      await post("/api/admin/settings", { changes });
      toast.success(tr("adm_saved"));
      setEdits({});
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    }
    setSaving(false);
  };
  return (
    <div className="space-y-4">
      {data.groups.map((g) => (
        <Card key={g.id} title={tr(g.labelKey)}>
          <div className="divide-y divide-[var(--line)]">
            {g.settings.map((s) => {
              const v = s.key in edits ? edits[s.key] : s.value;
              return (
                <div key={s.key} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="min-w-[240px] flex-1">
                    <div className="text-sm font-medium">{tr(s.labelKey)} {s.overridden ? <Badge tone="info">{tr("adm_set_overridden")}</Badge> : null} {s.envLocked ? <Badge tone="warn">{tr("adm_set_env_locked", { env: s.env })}</Badge> : null}</div>
                    <div className="text-xs text-[var(--muted)]">{tr(s.helpKey)} · <code>{s.key}</code></div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Field s={s} planIds={data.planIds} value={v} onChange={(nv) => setEdits((e) => ({ ...e, [s.key]: nv }))} />
                    {s.overridden && !(s.key in edits) ? <button type="button" className="btn-ghost p-1" title={tr("adm_set_reset", { v: String(s.default) })} onClick={() => void save({ [s.key]: null })}><RotateCcw className="h-4 w-4" /></button> : null}
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      ))}
      <div className="sticky bottom-3 flex justify-end gap-2">
        {dirty ? <button type="button" className="btn-ghost" onClick={() => setEdits({})}>{tr("adm_cancel")}</button> : null}
        <button type="button" className="btn-primary" disabled={!dirty || saving} onClick={() => void save(edits)}><Save className="h-4 w-4" /> {tr("adm_save")} {dirty ? `(${dirty})` : ""}</button>
      </div>
    </div>
  );
}

/** Latest actions of one user (prompts, deletions, publishes ...). */
export function UserActivityCard({ uid }) {
  const { data, error, loading } = useLoad(() => api(`/api/admin/activity${qs({ userId: uid, limit: 15, days: 92 })}`), [uid]);
  const [open, setOpen] = useState(null);
  return (
    <Card title={tr("adm_nav_activity")} actions={<button type="button" className="btn-ghost text-xs" onClick={() => go(`#/activity?userId=${uid}&days=92`)}>{tr("adm_view_all")}</button>}>
      {loading || error ? <Loading error={error} /> : (
        <Table
          onRow={setOpen}
          columns={[
            { key: "ts", label: tr("adm_time"), render: (e) => fmtMs(e.ts) },
            { key: "category", label: tr("adm_category"), render: (e) => <Badge tone={CAT_TONE[e.category] || "muted"}>{tr(`adm_cat_${e.category}`, {}, e.category)}</Badge> },
            { key: "action", label: tr("adm_action"), render: (e) => <code className="text-xs">{e.action}</code> },
            { key: "d", label: tr("adm_detail"), render: (e) => <span className="block max-w-[360px] truncate text-xs text-[var(--muted)]">{e.detail?.title || e.detail?.prompt || e.detail?.rel || Object.values(e.detail?.input || {}).find((v) => typeof v === "string") || e.target}</span> },
          ]}
          rows={data.events}
          empty={tr("adm_act_empty")}
        />
      )}
      {open ? <Modal wide title={open.action} onClose={() => setOpen(null)}><DetailView ev={open} /></Modal> : null}
    </Card>
  );
}
