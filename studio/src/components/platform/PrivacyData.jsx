import { useEffect, useState } from "react";
import { api } from "../../api";
import { authHeaders } from "../../lib/auth";
import { getLocale } from "../../lib/i18n";

// Self-contained: strings come from /api/legal/* (config/locales/security.{zh,en,vi}.json),
// so it works in all three locales without touching the shared zh/en bundles.
// Mount: <PrivacyData doc="privacy" /> / <PrivacyData doc="terms" /> as public pages,
// and <PrivacyData doc="account" /> as the export/delete panel in settings (see docs).
export default function PrivacyData({ doc = "account" }) {
  const [pack, setPack] = useState(null);
  const [confirm, setConfirm] = useState("");
  const [msg, setMsg] = useState("");
  const loc = getLocale();

  useEffect(() => {
    api(`/api/legal/${doc === "terms" ? "terms" : "privacy"}?locale=${loc}`).then(setPack).catch(() => {});
  }, [doc, loc]);

  if (!pack) return null;
  const ui = pack.ui;
  const fmt = (s, v) => s.replace(/\{(\w+)\}/g, (_, k) => v[k] ?? "");

  if (doc !== "account") {
    return (
      <article className="legal-page">
        <h1>{pack.title}</h1>
        <p className="muted">{fmt(ui.legal_updated, { date: pack.updated })}</p>
        <p className="muted">{ui.legal_template_notice}</p>
        {pack.sections.map((s) => (
          <section key={s.h}>
            <h2>{s.h}</h2>
            <p>{s.p}</p>
          </section>
        ))}
      </article>
    );
  }

  const exportData = async () => {
    const res = await fetch("/api/privacy/export", { headers: authHeaders({}) });
    if (!res.ok) return setMsg(res.status === 429 ? ui.privacy_rate_limited : "error");
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: "openmontage-export.zip" });
    a.click();
    URL.revokeObjectURL(url);
  };
  const del = async () => {
    try {
      await api("/api/privacy/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm }),
      });
      setMsg(ui.privacy_deleted);
    } catch (e) {
      setMsg(e.status === 429 ? ui.privacy_rate_limited : e.message);
    }
  };
  return (
    <section className="privacy-data">
      <h2>{ui.privacy_title}</h2>
      <p>{ui.privacy_export_hint}</p>
      <button type="button" onClick={exportData}>{ui.privacy_export}</button>
      <h3>{ui.privacy_delete}</h3>
      <p>{ui.privacy_delete_hint}</p>
      <label>
        {fmt(ui.privacy_delete_confirm, { token: "DELETE" })}
        <input value={confirm} onChange={(e) => setConfirm(e.target.value)} />
      </label>
      <button type="button" disabled={confirm !== "DELETE"} onClick={del}>{ui.privacy_delete}</button>
      {msg && <p role="status">{msg}</p>}
    </section>
  );
}
