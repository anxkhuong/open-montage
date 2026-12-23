import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Loader2, Search, X } from "lucide-react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";

export const J = { "Content-Type": "application/json" };

export function qs(params) {
  const p = new URLSearchParams();
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== "" && v !== null && v !== undefined) p.set(k, String(v));
  });
  const s = p.toString();
  return s ? `?${s}` : "";
}

export function errMsg(e) {
  const key = e?.data?.errorKey;
  const t = key ? tr(key, {}, "") : "";
  return t && t !== key ? t : String(e?.message || e);
}

export function post(path, body) {
  return api(path, { method: "POST", headers: J, body: JSON.stringify(body || {}) });
}

/** Epoch milliseconds (activity log, project index) -> same format as fmtTime. */
export function fmtMs(ms) {
  return ms ? fmtTime(Math.floor(Number(ms) / 1000)) : "—";
}

export function fmtTime(ts) {
  if (!ts) return "—";
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  if (Number.isNaN(d.getTime())) return String(ts);
  return d.toLocaleString(undefined, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function ago(ts) {
  if (!ts) return "—";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - (typeof ts === "number" ? ts : new Date(ts).getTime() / 1000)));
  if (s < 60) return tr("adm_ago_now");
  if (s < 3600) return tr("adm_ago_min", { n: Math.floor(s / 60) });
  if (s < 86400) return tr("adm_ago_hour", { n: Math.floor(s / 3600) });
  return tr("adm_ago_day", { n: Math.floor(s / 86400) });
}

export function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v > 1e12) return `${(v / 1e12).toFixed(1)} TB`;
  if (v > 1e9) return `${(v / 1e9).toFixed(1)} GB`;
  if (v > 1e6) return `${(v / 1e6).toFixed(1)} MB`;
  return `${Math.round(v / 1e3)} KB`;
}

/** Async loader: returns { data, error, loading, reload }. */
export function useLoad(fn, deps) {
  const [state, setState] = useState({ data: null, error: "", loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, loading: true, error: "" }));
    fn()
      .then((data) => live && setState({ data, error: "", loading: false }))
      .catch((e) => live && setState({ data: null, error: errMsg(e), loading: false }));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: () => setTick((t) => t + 1) };
}

export function Card({ title, actions, children, className = "" }) {
  return (
    <section className={`panel p-4 ${className}`}>
      {title || actions ? (
        <div className="mb-3 flex items-center justify-between gap-3">
          <h3 className="text-sm font-semibold">{title}</h3>
          <div className="flex items-center gap-2">{actions}</div>
        </div>
      ) : null}
      {children}
    </section>
  );
}

export function Stat({ label, value, sub, tone }) {
  const color = tone === "bad" ? "text-red-400" : tone === "warn" ? "text-amber-400" : tone === "ok" ? "text-[var(--ok)]" : "";
  return (
    <div className="panel p-4">
      <div className="text-xs text-[var(--muted)]">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${color}`}>{value}</div>
      {sub ? <div className="mt-0.5 text-[11px] text-[var(--muted)]">{sub}</div> : null}
    </div>
  );
}

const TONES = {
  ok: "bg-emerald-500/15 text-emerald-300",
  bad: "bg-red-500/15 text-red-300",
  warn: "bg-amber-500/15 text-amber-300",
  info: "bg-sky-500/15 text-sky-300",
  muted: "bg-white/10 text-[var(--muted)]",
};

export function Badge({ tone = "muted", children }) {
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${TONES[tone]}`}>{children}</span>;
}

export function Loading({ error }) {
  if (error) return <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">{error}</div>;
  return (
    <div className="flex items-center gap-2 p-6 text-sm text-[var(--muted)]">
      <Loader2 className="h-4 w-4 animate-spin" /> {tr("adm_loading")}
    </div>
  );
}

export function Table({ columns, rows, onRow, empty }) {
  if (!rows?.length) return <div className="p-6 text-center text-sm text-[var(--muted)]">{empty || tr("adm_empty")}</div>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-[var(--line)] text-xs text-[var(--muted)]">
            {columns.map((c) => (
              <th key={c.key} className={`px-3 py-2 font-medium ${c.className || ""}`}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr
              key={r.id || r.key || i}
              className={`border-b border-[var(--line)] last:border-0 ${onRow ? "cursor-pointer hover:bg-white/[0.03]" : ""}`}
              onClick={onRow ? () => onRow(r) : undefined}
            >
              {columns.map((c) => (
                <td key={c.key} className={`px-3 py-2 align-middle ${c.className || ""}`}>
                  {c.render ? c.render(r) : r[c.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Pager({ page, limit, total, onPage }) {
  const pages = Math.max(1, Math.ceil((total || 0) / limit));
  return (
    <div className="flex items-center justify-between px-3 py-2 text-xs text-[var(--muted)]">
      <span>{tr("adm_total", { n: total > 10000 ? "10000+" : total || 0 })}</span>
      <span className="flex items-center gap-1">
        <button type="button" className="btn-ghost p-1" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          <ChevronLeft className="h-4 w-4" />
        </button>
        {page} / {pages}
        <button type="button" className="btn-ghost p-1" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          <ChevronRight className="h-4 w-4" />
        </button>
      </span>
    </div>
  );
}

export function SearchBox({ value, onChange, placeholder }) {
  const [text, setText] = useState(value || "");
  const t = useRef(0);
  useEffect(() => setText(value || ""), [value]);
  return (
    <label className="relative block">
      <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-[var(--muted)]" />
      <input
        className="field !py-2 pl-8"
        value={text}
        placeholder={placeholder || tr("adm_search")}
        onChange={(e) => {
          setText(e.target.value);
          window.clearTimeout(t.current);
          t.current = window.setTimeout(() => onChange(e.target.value), 300);
        }}
      />
    </label>
  );
}

export function Select({ value, onChange, options }) {
  return (
    <select className="field !w-auto !py-2" value={value} onChange={(e) => onChange(e.target.value)}>
      {options.map(([v, l]) => (
        <option key={v} value={v}>
          {l}
        </option>
      ))}
    </select>
  );
}

export function Modal({ title, onClose, children, footer, wide }) {
  return (
    <div className="fixed inset-0 z-[300] grid place-items-center bg-black/60 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`panel max-h-[90vh] w-full space-y-3 overflow-y-auto p-5 ${wide ? "max-w-4xl" : "max-w-md"}`} role="dialog" aria-modal="true">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-semibold">{title}</h3>
          <button type="button" className="btn-ghost p-1" onClick={onClose}>
            <X className="h-4 w-4" />
          </button>
        </div>
        {children}
        {footer ? <div className="flex justify-end gap-2">{footer}</div> : null}
      </div>
    </div>
  );
}

/** Confirm with an optional reason; runs `run(reason)` and reports errors as toasts. */
export function ConfirmAction({ title, text, askReason, danger, onClose, run, okLabel }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try {
      await run(reason);
      onClose(true);
    } catch (e) {
      toast.error(errMsg(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title={title}
      onClose={() => onClose(false)}
      footer={
        <>
          <button type="button" className="btn-ghost" onClick={() => onClose(false)}>
            {tr("adm_cancel")}
          </button>
          <button type="button" className={danger ? "btn-danger" : "btn-primary"} disabled={busy || (askReason === "required" && !reason.trim())} onClick={go}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : okLabel || tr("adm_confirm")}
          </button>
        </>
      }
    >
      {text ? <p className="text-sm text-[var(--muted)]">{text}</p> : null}
      {askReason ? (
        <label className="block">
          <span className="label">{tr("adm_reason")}</span>
          <input className="field" value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
        </label>
      ) : null}
    </Modal>
  );
}

export function Tabs({ tabs, value, onChange }) {
  return (
    <div className="flex gap-1 border-b border-[var(--line)]">
      {tabs.map(([id, label]) => (
        <button
          key={id}
          type="button"
          onClick={() => onChange(id)}
          className={`px-3 py-2 text-sm ${value === id ? "border-b-2 border-[var(--accent)] font-medium" : "text-[var(--muted)] hover:text-[var(--ink)]"}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

export function KV({ rows }) {
  return (
    <dl className="grid gap-x-4 gap-y-1.5 text-sm" style={{ gridTemplateColumns: "auto 1fr" }}>
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-[var(--muted)]">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Minimal multi-series chart: bars (stacked=false) or lines. series: [{name,color,data:[]}] */
export function MiniChart({ labels, series, height = 170, type = "line" }) {
  const w = 640;
  const pad = 26;
  const max = Math.max(1, ...series.flatMap((s) => s.data));
  const n = Math.max(1, labels.length);
  const x = (i) => pad + (i * (w - pad * 2)) / Math.max(1, n - 1);
  const y = (v) => height - pad - ((v || 0) / max) * (height - pad * 2);
  return (
    <div>
      <svg viewBox={`0 0 ${w} ${height}`} className="w-full" style={{ height }}>
        {[0, 0.5, 1].map((p) => (
          <g key={p}>
            <line x1={pad} x2={w - pad} y1={y(max * p)} y2={y(max * p)} stroke="currentColor" className="text-[var(--line)]" />
            <text x={2} y={y(max * p) + 3} fontSize="9" fill="currentColor" className="text-[var(--muted)]">
              {Math.round(max * p)}
            </text>
          </g>
        ))}
        {series.map((s) =>
          type === "bar" ? (
            s.data.map((v, i) => {
              const bw = Math.max(2, (w - pad * 2) / n / (series.length + 0.6));
              const si = series.indexOf(s);
              return <rect key={i} x={x(i) - (bw * series.length) / 2 + si * bw} y={y(v)} width={bw - 1} height={height - pad - y(v)} fill={s.color} rx="1.5" />;
            })
          ) : (
            <path key={s.name} d={s.data.map((v, i) => `${i ? "L" : "M"} ${x(i)} ${y(v)}`).join(" ")} fill="none" stroke={s.color} strokeWidth="2.2" strokeLinejoin="round" />
          ),
        )}
        {labels.map((l, i) =>
          i % Math.ceil(n / 7) === 0 ? (
            <text key={l} x={x(i)} y={height - 8} fontSize="9" textAnchor="middle" fill="currentColor" className="text-[var(--muted)]">
              {String(l).slice(5)}
            </text>
          ) : null,
        )}
      </svg>
      <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-[var(--muted)]">
        {series.map((s) => (
          <span key={s.name} className="flex items-center gap-1">
            <i className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
            {s.name}
          </span>
        ))}
      </div>
    </div>
  );
}

export function Donut({ data, size = 120 }) {
  const total = data.reduce((a, d) => a + d.value, 0) || 1;
  let acc = 0;
  const r = 40;
  const c = 2 * Math.PI * r;
  return (
    <div className="flex items-center gap-4">
      <svg viewBox="0 0 100 100" width={size} height={size} className="-rotate-90">
        <circle cx="50" cy="50" r={r} fill="none" stroke="currentColor" className="text-[var(--line)]" strokeWidth="14" />
        {data.map((d) => {
          const len = (d.value / total) * c;
          const el = <circle key={d.name} cx="50" cy="50" r={r} fill="none" stroke={d.color} strokeWidth="14" strokeDasharray={`${len} ${c - len}`} strokeDashoffset={-acc} />;
          acc += len;
          return el;
        })}
      </svg>
      <ul className="space-y-1 text-xs">
        {data.map((d) => (
          <li key={d.name} className="flex items-center gap-2">
            <i className="inline-block h-2 w-2 rounded-full" style={{ background: d.color }} />
            {d.name} <b className="tabular-nums">{d.value}</b>
          </li>
        ))}
      </ul>
    </div>
  );
}
