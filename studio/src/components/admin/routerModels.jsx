import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api } from "../../api";
import { tr, useLocale } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import { errMsg, post } from "./ui";

const blank = { type: "text", id: "", label: "", priceIn: "", priceOut: "", tokens: "", default: false };

/** The models sold through the platform's router, with their prices.  Customers pick only from these. */
export function RouterModelsCard() {
  useLocale();
  const [rows, setRows] = useState(null);
  const [ready, setReady] = useState(true);
  const [busy, setBusy] = useState(false);
  const [markup, setMarkup] = useState(0);
  const [tokenPrice, setTokenPrice] = useState(0);
  const load = (data) => {
    setRows(data.models);
    setMarkup(data.markup);
    setTokenPrice(data.tokenPrice);
    setReady(data.routerReady);
  };
  const reload = () => api("/api/admin/models").then(load).catch((e) => toast.error(errMsg(e)));
  useEffect(() => {
    void reload();
    // The gateway's address and key are saved by the provider editor on the same page.
    window.addEventListener("studio-keys-changed", reload);
    return () => window.removeEventListener("studio-keys-changed", reload);
  }, []);
  if (!rows) return null;
  const set = (i, patch) => setRows(rows.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  const makeDefault = (i) => setRows(rows.map((r, n) => (r.type === rows[i].type ? { ...r, default: n === i } : r)));
  const save = async () => {
    setBusy(true);
    try {
      load(await post("/api/admin/models", { models: rows, markup }));
      toast.success(tr("ui_keys_settings_saved"));
      window.dispatchEvent(new CustomEvent("studio-models-changed"));
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  const field = (i, key, placeholder, extra = "") => (
    <input className={`field !py-1.5 text-sm ${extra}`} value={rows[i][key] ?? ""} placeholder={tr(placeholder)}
      aria-label={tr(placeholder)} onChange={(e) => set(i, { [key]: e.target.value })} />
  );
  // Same formula as the server (model_catalog.unit_price_of), shown while typing.
  const priceOf = (row) => Math.ceil((Number(row.tokens) || 0) * tokenPrice * (100 + (Number(markup) || 0)) / 100000);
  return (
    <div className="panel space-y-3 px-5 py-4">
      <h3 className="text-[15px] font-semibold">{tr("adm_models_title")}</h3>
      <p className="text-sm text-[var(--muted)]">{tr("adm_models_hint")}</p>
      {ready ? null : <p className="text-sm text-amber-300">{tr("adm_models_no_router")}</p>}
      <label className="flex flex-wrap items-center gap-2 text-sm">
        {tr("adm_models_markup")}
        <input className="field !w-24 !py-1.5 text-sm" value={markup} onChange={(e) => setMarkup(e.target.value)} />
        <span className="text-xs text-[var(--muted)]">{tr("adm_models_formula", { price: tokenPrice.toLocaleString("vi-VN") })}</span>
      </label>
      {rows.map((row, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2">
          <select className="field !w-24 !py-1.5 text-sm" value={row.type} aria-label={tr("adm_models_type")}
            onChange={(e) => set(i, { type: e.target.value, default: false })}>
            <option value="text">{tr("adm_models_type_text")}</option>
            <option value="image">{tr("adm_models_type_image")}</option>
            <option value="video">{tr("adm_models_type_video")}</option>
          </select>
          {field(i, "id", "adm_models_id", "!w-60")}
          {field(i, "label", "adm_models_label", "!w-44")}
          {row.type === "text" ? (
            <>
              {field(i, "priceIn", "adm_models_price_in", "!w-32")}
              {field(i, "priceOut", "adm_models_price_out", "!w-32")}
            </>
          ) : (
            <>
              {field(i, "tokens", "adm_models_tokens", "!w-36")}
              <span className="text-xs text-[var(--muted)]">
                {priceOf(row) ? tr(row.type === "image" ? "wallet_price_image" : "wallet_price_video", { price: priceOf(row).toLocaleString("vi-VN") }) : tr("adm_models_flat")}
              </span>
            </>
          )}
          <label className={row.type === "video" ? "hidden" : "flex items-center gap-1 text-xs"}>
            <input type="radio" name={`default-${row.type}`} checked={Boolean(row.default)} onChange={() => makeDefault(i)} />
            {tr("adm_models_default")}
          </label>
          <button type="button" className="btn-ghost !px-2" aria-label={tr("adm_models_remove")}
            onClick={() => setRows(rows.filter((_, n) => n !== i))}>
            <Trash2 className="h-4 w-4" />
          </button>
        </div>
      ))}
      <div className="flex gap-2">
        <button type="button" className="btn-secondary !min-h-9" onClick={() => setRows([...rows, { ...blank }])}>
          <Plus className="h-4 w-4" /> {tr("adm_models_add")}
        </button>
        <button type="button" className="btn-secondary !min-h-9" disabled={busy} onClick={() => void save()}>
          {tr("adm_models_save")}
        </button>
      </div>
    </div>
  );
}
