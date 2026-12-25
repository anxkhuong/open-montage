import { useEffect, useState } from "react";
import { api } from "../../api";
import { pickLocale, tr, useLocale } from "../../lib/i18n";

const METRICS = ["tokens", "images", "video_seconds"];
const PERIODS = ["day", "month"];

function Meter({ label, row }) {
  const limit = row?.limit || 0;
  const pct = limit ? Math.min(100, Math.round(((row?.used || 0) / limit) * 100)) : 0;
  const full = limit > 0 && pct >= 100;
  return (
    <div className="usage-hero">
      <div className="text-[13px] text-[var(--muted)]">{label}</div>
      <div className="mt-1.5 text-lg font-semibold tracking-tight">
        {limit ? tr("quota_panel_left", { pct: 100 - pct }) : tr("quota_panel_unlimited")}
      </div>
      {limit ? (
        <>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--line,rgba(127,127,127,.25))]">
            <div className={full ? "h-full bg-rose-400" : "h-full bg-violet-400"} style={{ width: `${pct}%` }} />
          </div>
          <div className={`mt-1 text-[11px] ${full ? "text-rose-400" : "text-[var(--muted)]"}`}>
            {full ? tr("quota_panel_exhausted") : tr("quota_panel_used", { pct })}
          </div>
        </>
      ) : null}
    </div>
  );
}

/** Per-tenant plan quota meters for the Usage page (GET /api/settings/quota). */
export function QuotaPanel() {
  useLocale();
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    api("/api/settings/quota")
      .then((res) => alive && setData(res))
      .catch(() => alive && setErr(tr("quota_panel_load_failed")));
    return () => {
      alive = false;
    };
  }, []);

  if (err) return <div className="panel px-4 py-3 text-sm text-[var(--muted)]">{err}</div>;
  if (!data) return null;
  const plan = (data.plans || []).find((p) => p.id === data.plan);
  const planName = pickLocale(plan?.label) || data.plan;

  return (
    <section className="panel space-y-3 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="label">{tr("quota_panel_title")}</div>
        <div className="text-xs text-[var(--muted)]">
          {data.enabled ? tr("quota_panel_plan", { plan: planName }) : tr("quota_panel_disabled")}
        </div>
      </div>
      {PERIODS.map((period) => (
        <div key={period}>
          <div className="mb-1.5 text-xs text-[var(--muted)]">{tr(`quota_panel_${period}`)}</div>
          <div className="grid gap-3 sm:grid-cols-3">
            {METRICS.map((m) => (
              <Meter key={m} label={tr(`quota_metric_${m}`)} row={data.periods?.[period]?.[m]} />
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}
