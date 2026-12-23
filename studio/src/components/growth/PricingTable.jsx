import { useEffect, useState } from "react";
import { api } from "../../api";
import { getLocale, tr } from "../../lib/i18n";

/** Plans come from GET /api/growth/pricing (platform.yaml `plans`); no plan data lives here. */
export function usePricing() {
  const [data, setData] = useState(null);
  useEffect(() => {
    api("/api/growth/pricing").then(setData).catch(() => setData({ plans: [], landing: {} }));
  }, []);
  return data;
}

export function PricingTable({ plans, onChoose }) {
  if (!plans?.length) return null;
  return (
    <div className="grid gap-4 md:grid-cols-3" data-testid="pricing-table">
      {plans.map((p) => (
        <div
          key={p.id}
          className={`rounded-2xl border p-5 ${p.recommended ? "border-[var(--accent,#f5a524)]" : "border-white/10"} bg-white/5`}
        >
          {p.recommended ? <div className="mb-2 text-xs uppercase">{tr("growth_pricing_recommended")}</div> : null}
          <h3 className="text-lg font-semibold">{p.name?.[getLocale()] || p.name?.en || tr(p.nameKey || `growth_plan_${p.id}_name`)}</h3>
          <div className="my-3 text-3xl font-bold">
            {p.priceMonthly ? `${p.currency === "USD" ? "$" : ""}${p.priceMonthly}` : tr("growth_pricing_zero")}
            <span className="ml-1 text-sm font-normal text-white/50">{tr("growth_pricing_per_month")}</span>
          </div>
          {p.desc?.[getLocale()] ? <div className="mb-2 text-sm text-white/60">{p.desc[getLocale()]}</div> : null}
          <div className="mb-3 text-sm text-white/70">{tr("growth_pricing_credits", { n: p.credits })}</div>
          <ul className="mb-4 space-y-1 text-sm text-white/70">
            {(p.highlightKeys || []).map((k) => (
              <li key={k}>• {tr(k)}</li>
            ))}
          </ul>
          <button type="button" className="w-full rounded-xl bg-white/10 py-2 text-sm hover:bg-white/20" onClick={() => onChoose?.(p)}>
            {tr("growth_pricing_choose")}
          </button>
        </div>
      ))}
    </div>
  );
}
