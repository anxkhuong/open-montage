import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";

/**
 * First-run checklist. Mount for signed-in users only.
 * `onOpenProject(id)` opens the starter project; `onNavigate(navId)` jumps to keys / refer pages.
 */
export function OnboardingChecklist({ onOpenProject, onNavigate }) {
  const [view, setView] = useState(null);
  const [hidden, setHidden] = useState(false);
  const refresh = useCallback(() => api("/api/growth/onboarding").then(setView).catch(() => {}), []);
  useEffect(() => {
    refresh();
    // Attribute a captured ?ref= code once (see ReferPage capture key).
    try {
      const ref = new URLSearchParams(window.location.search).get("ref");
      if (ref) api("/api/growth/referral/attribute", { method: "POST", body: JSON.stringify({ ref }) }).catch(() => {});
    } catch { /* ignore */ }
  }, [refresh]);

  if (!view || view.complete || hidden) return null;

  const run = async (s) => {
    if (s.id === "project") {
      const r = await api("/api/growth/onboarding/first-project", { method: "POST" });
      setView(r.onboarding);
      if (r.projectId) onOpenProject?.(r.projectId);
    } else if (s.id === "keys") onNavigate?.("keys");
    else if (s.id === "invite") onNavigate?.("refer");
    else setView(await api("/api/growth/onboarding/step", { method: "POST", body: JSON.stringify({ step: s.id }) }));
  };

  return (
    <aside className="fixed bottom-4 right-4 z-40 w-80 rounded-2xl border border-white/10 bg-black/80 p-4 text-sm text-white backdrop-blur">
      <div className="mb-2 flex items-center justify-between">
        <strong>{tr("growth_onb_title")}</strong>
        <button type="button" aria-label={tr("growth_onb_dismiss")} onClick={() => setHidden(true)}>×</button>
      </div>
      <p className="mb-3 text-white/60">{tr("growth_onb_subtitle", { min: Math.round((view.targetSeconds || 0) / 60) })}</p>
      <ol className="space-y-2">
        {view.steps.map((s) => (
          <li key={s.id} className="flex items-start gap-2">
            <span>{s.done ? "✓" : "○"}</span>
            <div className="flex-1">
              <div className={s.done ? "text-white/50 line-through" : ""}>{tr(s.titleKey)}</div>
              {!s.done ? <div className="text-xs text-white/50">{tr(s.descKey)}</div> : null}
            </div>
            {!s.done ? (
              <button type="button" className="rounded-lg bg-white/10 px-2 py-1 text-xs" onClick={() => run(s)}>
                {tr("growth_onb_go")}
              </button>
            ) : null}
          </li>
        ))}
      </ol>
    </aside>
  );
}
