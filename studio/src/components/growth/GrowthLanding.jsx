import { PricingTable, usePricing } from "./PricingTable";
import { tr } from "../../lib/i18n";

/** Public landing + pricing. Copy keys and plans are config-driven (growth.yaml / platform.yaml). */
export function GrowthLanding({ onStart }) {
  const data = usePricing();
  const l = data?.landing || {};
  return (
    <main className="mx-auto max-w-5xl px-6 py-16 text-white">
      <section className="mb-14 text-center">
        <h1 className="mb-3 text-4xl font-bold">{l.heroTitleKey ? tr(l.heroTitleKey) : ""}</h1>
        <p className="mb-6 text-white/70">{l.heroSubtitleKey ? tr(l.heroSubtitleKey) : ""}</p>
        <button type="button" className="rounded-xl bg-white px-6 py-3 font-semibold text-black" onClick={() => onStart?.()}>
          {l.ctaKey ? tr(l.ctaKey) : ""}
        </button>
      </section>
      <section className="mb-14 grid gap-4 md:grid-cols-3">
        {(l.features || []).map((f) => (
          <div key={f.titleKey} className="rounded-2xl border border-white/10 bg-white/5 p-5">
            <h3 className="mb-1 font-semibold">{tr(f.titleKey)}</h3>
            <p className="text-sm text-white/70">{tr(f.descKey)}</p>
          </div>
        ))}
      </section>
      <section id="pricing">
        <h2 className="mb-5 text-2xl font-semibold">{tr("growth_pricing_title")}</h2>
        <PricingTable plans={data?.plans} onChoose={() => onStart?.()} />
      </section>
    </main>
  );
}
