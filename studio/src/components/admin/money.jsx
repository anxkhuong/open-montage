import { useState } from "react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import { formatMoney } from "../../lib/money";
import { Card, errMsg, fmtTime, post, qs, useLoad } from "./ui";

/** Approve customer top-ups and see who owes money. */
export function TopupsPage() {
  const [status, setStatus] = useState("pending");
  const [before, setBefore] = useState(0);
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/wallet/topups${qs({ status, before })}`), [status, before]);
  const decide = async (t, action) => {
    if (!window.confirm(tr(`adm_topup_confirm_${action}`, { amount: formatMoney(t.amount, data.currency), ref: t.ref_code }))) return;
    try {
      await post(`/api/admin/wallet/topups/${t.id}/${action}`);
      toast.success(tr("adm_saved"));
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <div className="space-y-4">
      <Card
        title={tr("adm_nav_topups")}
        actions={
          <select className="input !w-44" value={status} onChange={(e) => { setStatus(e.target.value); setBefore(0); }}>
            {["pending", "approved", "rejected", "cancelled", ""].map((s) => (
              <option key={s || "all"} value={s}>{s ? tr(`wallet_status_${s}`) : tr("adm_topup_all")}</option>
            ))}
          </select>
        }
      >
        {error ? <p className="text-sm text-rose-300">{error}</p> : null}
        {!loading && !data?.items?.length ? <p className="text-sm text-[var(--muted)]">{tr("wallet_empty")}</p> : null}
        <ul className="divide-y divide-[var(--line)] text-sm">
          {(data?.items || []).map((t) => (
            <li key={t.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
              <span>
                <b>{formatMoney(t.amount, data.currency)}</b> · <code className="rounded bg-white/10 px-1">{t.ref_code}</code> ·{" "}
                <a className="underline" href={`#/orgs/${t.org_id}`}>{t.email || t.org_id}</a> · {fmtTime(t.created_at)}
              </span>
              {t.status === "pending" ? (
                <span className="flex gap-2">
                  <button type="button" className="btn-primary !min-h-8 !px-3" onClick={() => void decide(t, "approve")}>{tr("adm_topup_approve")}</button>
                  <button type="button" className="btn-secondary !min-h-8 !px-3" onClick={() => void decide(t, "reject")}>{tr("adm_topup_reject")}</button>
                </span>
              ) : <span className="text-xs text-[var(--muted)]">{tr(`wallet_status_${t.status}`)} · {t.decided_by}</span>}
            </li>
          ))}
        </ul>
        {data?.nextBefore ? <button type="button" className="btn-ghost mt-2 text-xs" onClick={() => setBefore(data.nextBefore)}>{tr("wallet_more")}</button> : null}
      </Card>
      {data?.debtors?.length ? (
        <Card title={tr("adm_topup_debtors")}>
          <ul className="divide-y divide-[var(--line)] text-sm">
            {data.debtors.map((d) => (
              <li key={d.orgId} className="flex justify-between gap-3 py-2">
                <a className="underline" href={`#/orgs/${d.orgId}`}>{d.name}</a>
                <span className="text-amber-300">{formatMoney(-d.balance, data.currency)} / {formatMoney(d.creditLimit, data.currency)}</span>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}
    </div>
  );
}

/** Prepaid/postpaid terms for one workspace (organization detail page). */
export function WalletTerms({ orgId, wallet, onSaved }) {
  const [mode, setMode] = useState(wallet.mode);
  const [limit, setLimit] = useState(wallet.creditLimit);
  const save = async () => {
    try {
      await post(`/api/admin/wallet/orgs/${orgId}`, { mode, creditLimit: Number(limit) || 0 });
      toast.success(tr("adm_saved"));
      onSaved?.();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <Card title={tr("adm_wallet_terms")}>
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <label><span className="label">{tr("adm_wallet_mode")}</span>
          <select className="input !w-48" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="prepaid">{tr("adm_wallet_prepaid")}</option>
            <option value="postpaid">{tr("adm_wallet_postpaid")}</option>
          </select>
        </label>
        <label><span className="label">{tr("adm_wallet_limit")}</span>
          <input className="input !w-48" type="number" min="0" step="10000" value={limit} disabled={mode !== "postpaid"} onChange={(e) => setLimit(e.target.value)} />
        </label>
        <button type="button" className="btn-primary !min-h-9" onClick={() => void save()}>{tr("adm_wallet_save")}</button>
      </div>
    </Card>
  );
}
