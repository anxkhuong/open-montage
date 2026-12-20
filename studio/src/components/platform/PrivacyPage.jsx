import { useState } from "react";
import { PageShell } from "./PageShell";
import PrivacyData from "./PrivacyData";
import { tr, useLocale } from "../../lib/i18n";

/** Privacy & data: account export/delete panel + terms/privacy documents. `publicDoc` renders one document standalone (#/terms, #/privacy). */
export function PrivacyPage({ publicDoc = "" }) {
  useLocale();
  const [doc, setDoc] = useState("account");
  if (publicDoc) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <PrivacyData doc={publicDoc} />
      </main>
    );
  }
  const tabs = [["account", "ui_privacy_tab_account"], ["privacy", "ui_privacy_tab_policy"], ["terms", "ui_privacy_tab_terms"]];
  return (
    <PageShell eyebrow={tr("ui_privacy_eyebrow")} title={tr("shell_nav_privacy_label")} description={tr("ui_privacy_description")}>
      <div className="mb-4 flex gap-2" role="tablist">
        {tabs.map(([id, key]) => (
          <button key={id} type="button" role="tab" aria-selected={doc === id}
            className={`rounded-lg px-3 py-1.5 text-sm ${doc === id ? "nav-active text-white" : "text-white/70 hover:bg-white/[.04]"}`}
            onClick={() => setDoc(id)}>{tr(key)}</button>
        ))}
      </div>
      <div className="max-w-3xl"><PrivacyData doc={doc} /></div>
    </PageShell>
  );
}
