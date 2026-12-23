import { useState } from "react";
import { api } from "../../api";
import { getLocale, tr } from "../../lib/i18n";
import { formatBytes } from "../../lib/bytes.js";
import { toast } from "../../lib/toast";
import { formatMoney } from "../../lib/money";
import { Card, errMsg, fmtTime, post, qs, useLoad } from "./ui";

/** Approve (optionally correcting the amount actually received) or reject a top-up request. */
async function decideTopup(t, action, currency) {
  let body = {};
  if (action === "approve") {
    const raw = window.prompt(tr("adm_topup_amount_received", { ref: t.ref_code }), String(t.amount));
    if (raw === null) return false;
    const amount = Number(raw.replace(/[^\d]/g, ""));
    if (!amount) { toast.error(tr("admin_invalid_amount")); return false; }
    body = { amount };
  } else if (!window.confirm(tr("adm_topup_confirm_reject", { amount: formatMoney(t.amount, currency), ref: t.ref_code }))) {
    return false;
  }
  try {
    await post(`/api/admin/wallet/topups/${t.id}/${action}`, body);
    toast.success(tr("adm_saved"));
    return true;
  } catch (e) {
    toast.error(errMsg(e));
    return false;
  }
}

/** Approve customer top-ups and see who owes money. */
export function TopupsPage() {
  const [status, setStatus] = useState("pending");
  const [before, setBefore] = useState(0);
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/wallet/topups${qs({ status, before })}`), [status, before]);
  const decide = async (t, action) => {
    if (await decideTopup(t, action, data.currency)) reload();
  };
  return (
    <div className="space-y-4">
      <Card
        title={tr("adm_nav_topups")}
        actions={
          <select className="field !w-44" value={status} onChange={(e) => { setStatus(e.target.value); setBefore(0); }}>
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

const dayOf = (ts) => (ts ? new Date(ts * 1000).toISOString().slice(0, 10) : "");

/** Balance, plan, payment terms, top-ups and history of one workspace. */
export function WalletPanel({ orgId, title, onSaved }) {
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/wallet/orgs/${orgId}`), [orgId]);
  if (error) return <p className="text-sm text-rose-300">{error}</p>;
  if (loading && !data) return null;
  const done = () => { reload(); onSaved?.(); };
  return <WalletForm key={`${orgId}:${data.plan}:${data.planUntil}:${data.mode}:${data.creditLimit}:${data.storage?.overrideMb}`} orgId={orgId} title={title} data={data} onDone={done} />;
}

function StorageTerms({ storage, busy, onSave }) {
  const [own, setOwn] = useState(storage.overrideMb >= 0);
  const [mb, setMb] = useState(storage.overrideMb >= 0 ? storage.overrideMb : storage.planMb);
  const size = (v) => (v ? formatBytes(v * 1024 * 1024) : tr("adm_storage_unlimited"));
  return (
    <div className="flex flex-wrap items-end gap-3">
      <div>
        <span className="label">{tr("adm_storage_used")}</span>
        <div className="py-2">{formatBytes(storage.usedBytes)} / {size(storage.limitMb)}</div>
      </div>
      <label><span className="label">{tr("adm_storage_source")}</span>
        <select className="field !w-56" value={own ? "own" : "plan"} onChange={(e) => setOwn(e.target.value === "own")}>
          <option value="plan">{tr("adm_storage_by_plan", { size: size(storage.planMb) })}</option>
          <option value="own">{tr("adm_storage_own")}</option>
        </select>
      </label>
      {own ? (
        <label><span className="label">{tr("adm_storage_mb")}</span>
          <input type="number" min="0" className="field !w-40" value={mb} onChange={(e) => setMb(e.target.value)} />
        </label>
      ) : null}
      <button type="button" className="btn-secondary !min-h-9" disabled={busy || (own && mb === "")} onClick={() => onSave(own ? Math.round(Number(mb)) : null)}>{tr("adm_storage_save")}</button>
    </div>
  );
}

function WalletForm({ orgId, title, data, onDone }) {
  const [op, setOp] = useState("topup");
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [plan, setPlan] = useState(data.plan);
  const [renew, setRenew] = useState(dayOf(data.planUntil));
  const [mode, setMode] = useState(data.mode);
  const [limit, setLimit] = useState(data.creditLimit);
  const [busy, setBusy] = useState(false);
  const money = (v) => formatMoney(v, data.currency);
  const run = async (path, body, after) => {
    setBusy(true);
    try {
      await post(`/api/admin/wallet/orgs/${orgId}${path}`, body);
      toast.success(tr("adm_saved"));
      after?.();
      onDone();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  const applyMoney = () => {
    const value = Number(amount);
    if (!window.confirm(tr(`adm_money_confirm_${op}`, { amount: money(value), balance: money(data.balance) }))) return;
    void run("/money", { op, amount: value, reason }, () => { setAmount(""); setReason(""); });
  };
  return (
    <Card title={`${title || tr("adm_wallet_title")} · ${tr("adm_balance")}: ${money(data.balance)}`}>
      <div className="space-y-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={data.bankBlocked} disabled={busy} onChange={(e) => void run("/bank-block", { blocked: e.target.checked })} />
          <span>{tr("adm_bank_block_org")}</span>
        </label>
        <StorageTerms storage={data.storage} busy={busy} onSave={(storageMb) => void run("/storage", { storageMb })} />
        <div className="flex flex-wrap items-end gap-3">
          <label><span className="label">{tr("adm_money_op")}</span>
            <select className="field !w-48" value={op} onChange={(e) => setOp(e.target.value)}>
              {["topup", "deduct", "set"].map((v) => <option key={v} value={v}>{tr(`adm_money_${v}`)}</option>)}
            </select>
          </label>
          <label><span className="label">{tr("adm_money_amount")} ({data.currency})</span>
            <input className="field !w-44" type="number" step="1000" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </label>
          <label className="min-w-[220px] flex-1"><span className="label">{tr("adm_reason")}</span>
            <input className="field w-full" value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button type="button" className="btn-primary !min-h-9" disabled={busy || amount === "" || !reason.trim()} onClick={applyMoney}>{tr("adm_apply")}</button>
        </div>
        <div className="flex flex-wrap items-end gap-3 border-t border-[var(--line)] pt-3">
          <label><span className="label">{tr("adm_plan")}</span>
            <select className="field !w-48" value={plan} onChange={(e) => setPlan(e.target.value)}>
              {data.plans.map((p) => <option key={p.id} value={p.id}>{p.name?.[getLocale()] || p.name?.vi || p.id}</option>)}
            </select>
          </label>
          <label><span className="label">{tr("adm_plan_renew_at")}</span>
            <input className="field !w-44" type="date" value={renew} onChange={(e) => setRenew(e.target.value)} />
          </label>
          <button type="button" className="btn-primary !min-h-9" disabled={busy}
            onClick={() => void run("/plan", { plan, renewAt: renew ? Math.floor(new Date(`${renew}T23:59:59`).getTime() / 1000) : 0 })}>
            {tr("adm_plan_save")}
          </button>
          <p className="w-full text-[11px] text-[var(--muted)]">{tr("adm_plan_renew_hint")}</p>
        </div>
        <div className="flex flex-wrap items-end gap-3 border-t border-[var(--line)] pt-3">
          <label><span className="label">{tr("adm_wallet_mode")}</span>
            <select className="field !w-48" value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="prepaid">{tr("adm_wallet_prepaid")}</option>
              <option value="postpaid">{tr("adm_wallet_postpaid")}</option>
            </select>
          </label>
          <label><span className="label">{tr("adm_wallet_limit")}</span>
            <input className="field !w-48" type="number" min="0" step="10000" value={limit} disabled={mode !== "postpaid"} onChange={(e) => setLimit(e.target.value)} />
          </label>
          <button type="button" className="btn-primary !min-h-9" disabled={busy} onClick={() => void run("", { mode, creditLimit: Number(limit) || 0 })}>{tr("adm_wallet_save")}</button>
        </div>
        {data.topups.length ? (
          <div className="border-t border-[var(--line)] pt-3">
            <div className="label">{tr("adm_topup_requests")}</div>
            <ul className="divide-y divide-[var(--line)]">
              {data.topups.map((t) => (
                <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
                  <span><b>{money(t.amount)}</b> · <code className="rounded bg-white/10 px-1">{t.ref_code}</code> · {fmtTime(t.created_at)}</span>
                  {t.status === "pending" ? (
                    <span className="flex gap-2">
                      <button type="button" className="btn-primary !min-h-8 !px-3" onClick={async () => { if (await decideTopup(t, "approve", data.currency)) onDone(); }}>{tr("adm_topup_approve")}</button>
                      <button type="button" className="btn-secondary !min-h-8 !px-3" onClick={async () => { if (await decideTopup(t, "reject", data.currency)) onDone(); }}>{tr("adm_topup_reject")}</button>
                    </span>
                  ) : <span className="text-xs text-[var(--muted)]">{tr(`wallet_status_${t.status}`)}</span>}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <div className="border-t border-[var(--line)] pt-3">
          <div className="label">{tr("adm_money_history")}</div>
          {data.transactions.length ? (
            <ul className="divide-y divide-[var(--line)]">
              {data.transactions.map((x) => (
                <li key={x.id} className="flex flex-wrap justify-between gap-2 py-1.5">
                  <span>{fmtTime(x.ts)} · {tr(`wallet_kind_${x.kind}`, {}, x.kind)} {x.note ? `· ${x.note}` : ""} {x.actor && x.actor !== "system" ? `· ${x.actor}` : ""}</span>
                  <span className="tabular-nums"><b className={x.delta > 0 ? "text-[var(--ok)]" : "text-red-400"}>{x.delta > 0 ? "+" : ""}{money(x.delta)}</b> → {money(x.balance)}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-[var(--muted)]">{tr("wallet_empty")}</p>}
        </div>
      </div>
    </Card>
  );
}
