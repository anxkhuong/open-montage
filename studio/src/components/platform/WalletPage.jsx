import { useEffect, useState } from "react";
import { Loader2, Wallet } from "lucide-react";
import { api } from "../../api";
import { getLocale, tr, useLocale } from "../../lib/i18n";
import { formatBytes } from "../../lib/bytes.js";
import { toast } from "../../lib/toast";
import { formatMoney } from "../../lib/money";
import { PaymentModal } from "./PaymentModal.jsx";

const J = { "Content-Type": "application/json" };

function fail(e) {
  const key = e?.data?.errorKey || e?.data?.error;
  const text = key ? tr(key, {}, "") : "";
  toast.error(text && text !== key ? text : String(e?.message || e));
}

const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString(getLocale() === "vi" ? "vi-VN" : "en-US") : "—");

/** Customer wallet: balance / debt, top-up requests, plans and transaction history. */
/** Ledger notes are written as "metric:amount"; a film maker needs only what was made. */
function friendlyNote(note) {
  const metric = /^(tokens|images|video_seconds):/.exec(note || "")?.[1];
  return metric ? tr(`wallet_note_${metric}`) : note;
}

const priceRows = (data, kind) => (data.modelPrices || []).filter((m) => m.kind === kind);

export function WalletPage() {
  useLocale();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [paying, setPaying] = useState(0);
  const [historyTab, setHistoryTab] = useState("ledger");
  const [tx, setTx] = useState({ items: [], nextBefore: 0 });

  const loadTx = async (before = 0) => {
    const r = await api(`/api/wallet/transactions?before=${before}`);
    setTx((cur) => ({ items: before ? [...cur.items, ...r.items] : r.items, nextBefore: r.nextBefore }));
  };

  const load = async () => {
    try {
      setData(await api("/api/wallet"));
      await loadTx();
    } catch (e) {
      const key = e?.data?.errorKey;
      setError(key ? tr(key, {}, String(e.message || e)) : String(e.message || e));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  // With the payment window closed, still notice when a pending request is paid.
  const waiting = (data?.topups || []).filter((t) => t.status === "pending").map((t) => t.id).join(",");
  useEffect(() => {
    if (!waiting || paying) return undefined;
    const id = window.setInterval(async () => {
      try {
        const next = await api("/api/wallet");
        const paid = next.topups.some((t) => t.status === "approved" && waiting.split(",").includes(String(t.id)));
        setData(next);
        if (paid) {
          toast.success(tr("wallet_paid"));
          await loadTx();
        }
      } catch {
        /* try again on the next tick */
      }
    }, 5000);
    return () => window.clearInterval(id);
  }, [waiting, paying]);

  const act = async (fn, okKey) => {
    setBusy(true);
    try {
      await fn();
      if (okKey) toast.success(tr(okKey));
      await load();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  if (error) return <div className="panel m-6 p-6 text-sm text-[var(--muted)]">{error}</div>;
  if (!data) return <div className="flex justify-center p-10"><Loader2 className="h-5 w-5 animate-spin" /></div>;

  const money = (v) => formatMoney(v, data.currency);
  const locale = getLocale();
  const topup = () => act(async () => {
    const made = await api("/api/wallet/topups", { method: "POST", headers: J, body: JSON.stringify({ amount: Number(amount) || 0 }) });
    setAmount("");
    setPaying(made.topup.id);
  });
  const pending = data.topups.filter((t) => t.status === "pending");
  const subscribe = (p) => {
    if (!window.confirm(tr("wallet_confirm_plan", { plan: p.name?.[locale] || p.id, price: money(p.priceMonthly) }))) return;
    void act(() => api("/api/wallet/subscribe", { method: "POST", headers: J, body: JSON.stringify({ plan: p.id }) }), "wallet_plan_changed");
  };
  const usage = data.usage?.month || {};

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 md:p-6">
      <header>
        <h1 className="flex items-center gap-2 text-xl font-semibold"><Wallet className="h-5 w-5 text-[var(--accent)]" />{tr("wallet_title")}</h1>
        <p className="mt-1 text-sm text-[var(--muted)]">{tr("wallet_subtitle")}</p>
      </header>

      <section className="grid gap-3 sm:grid-cols-3">
        <div className="panel p-4">
          <div className="text-xs text-[var(--muted)]">{data.balance < 0 ? tr("wallet_debt") : tr("wallet_balance")}</div>
          <div className={`mt-1 text-2xl font-semibold ${data.balance < 0 ? "text-amber-300" : ""}`}>{money(Math.abs(data.balance))}</div>
        </div>
        <div className="panel p-4">
          <div className="text-xs text-[var(--muted)]">{tr("wallet_spendable")}</div>
          <div className="mt-1 text-2xl font-semibold">{money(data.spendable)}</div>
          <div className="mt-1 text-xs text-[var(--muted)]">
            {data.mode === "postpaid" ? tr("wallet_mode_postpaid", { limit: money(data.creditLimit) }) : tr("wallet_mode_prepaid")}
          </div>
        </div>
        <div className="panel p-4">
          <div className="text-xs text-[var(--muted)]">{tr("wallet_month_usage")}</div>
          <ul className="mt-1 space-y-0.5 text-sm">
            {["images", "video_seconds", "tokens"].map((m) => (
              <li key={m} className="flex justify-between gap-2">
                <span className="text-[var(--muted)]">{tr(`wallet_metric_${m}`)}</span>
                <span>{usage[m]?.limit && !data.payg ? tr("quota_panel_used", { pct: Math.min(100, Math.round(((usage[m].used || 0) / usage[m].limit) * 100)) }) : tr("wallet_pay_per_use")}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section className="panel space-y-3 p-4">
        <h2 className="text-sm font-semibold">{tr("wallet_topup")}</h2>
        {data.canManage ? (
          <div className="flex flex-wrap items-center gap-2">
            {data.topupAmounts.map((a) => (
              <button key={a} type="button" className={`btn-secondary !min-h-9 ${String(a) === amount ? "!border-[var(--accent)]" : ""}`} onClick={() => setAmount(String(a))}>{money(a)}</button>
            ))}
            <input className="input !w-40" type="number" min={data.minTopup} step="1000" value={amount} placeholder={tr("wallet_amount")} onChange={(e) => setAmount(e.target.value)} />
            <button type="button" className="btn-primary !min-h-9" disabled={busy || Number(amount) < data.minTopup} onClick={topup}>{tr("wallet_topup_send")}</button>
          </div>
        ) : <p className="text-sm text-[var(--muted)]">{tr("wallet_owner_only")}</p>}
        <p className="text-xs text-[var(--muted)]">{tr("wallet_topup_how", { min: money(data.minTopup) })}</p>
        {pending.length ? (
          <div>
            <h3 className="text-xs font-semibold text-[var(--muted)]">{tr("wallet_pending_title")}</h3>
            <ul className="divide-y divide-[var(--line)] text-sm">
              {pending.map((t) => (
                <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span><b>{money(t.amount)}</b> · {tr("wallet_ref")} <code className="rounded bg-white/10 px-1">{t.ref_code}</code> · {when(t.created_at)}</span>
                  <span className="flex items-center gap-2">
                    <button type="button" className="btn-secondary !min-h-7 text-xs" onClick={() => setPaying(t.id)}>{tr("wallet_show_qr")}</button>
                    {data.canManage ? (
                      <button type="button" className="btn-ghost !min-h-7 text-xs" disabled={busy} onClick={() => act(() => api(`/api/wallet/topups/${t.id}`, { method: "DELETE" }))}>{tr("wallet_cancel")}</button>
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-semibold">{tr("wallet_plans")}</h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {data.plans.map((p) => (
            <div key={p.id} className={`panel flex flex-col p-4 ${p.id === data.plan ? "!border-[var(--accent)]" : ""}`}>
              <div className="font-semibold">{p.name?.[locale] || p.name?.vi || p.id}</div>
              <div className="mt-1 text-lg">{p.priceMonthly > 0 ? `${money(p.priceMonthly)} ${tr("wallet_per_month")}` : p.payg ? tr("wallet_payg") : tr("wallet_free")}</div>
              <p className="mt-1 flex-1 text-xs text-[var(--muted)]">{p.desc?.[locale] || p.desc?.vi || ""}</p>
              <p className="mt-2 text-xs">{p.storageMb ? tr("storage_plan", { size: formatBytes(p.storageMb * 1024 * 1024) }) : tr("storage_plan_unlimited")}</p>
              {p.payg ? (
                <ul className="mt-2 text-xs text-[var(--muted)]">
                  {priceRows(data, "image").length
                    ? priceRows(data, "image").map((m) => <li key={m.n}>{m.label || `${tr("wallet_style")} ${m.n}`}: {tr("wallet_price_image", { price: money(m.price) })}</li>)
                    : <li>{tr("wallet_price_image", { price: money(data.prices.images) })}</li>}
                  {priceRows(data, "video").length
                    ? priceRows(data, "video").map((m) => <li key={m.n}>{m.label || `${tr("wallet_style")} ${m.n}`}: {tr("wallet_price_video", { price: money(m.price) })}</li>)
                    : <li>{tr("wallet_price_video", { price: money(data.prices.video_seconds) })}</li>}
                  <li>{tr("wallet_price_writing")}</li>
                </ul>
              ) : null}
              {p.id === data.plan ? (
                <div className="mt-3 text-xs text-[var(--accent)]">{tr("wallet_current_plan")}{data.planUntil ? ` · ${tr("wallet_renews", { date: when(data.planUntil) })}` : ""}</div>
              ) : data.canManage ? (
                <button type="button" className="btn-secondary mt-3 !min-h-9" disabled={busy} onClick={() => subscribe(p)}>{tr("wallet_choose")}</button>
              ) : null}
            </div>
          ))}
        </div>
        {data.overage ? <p className="text-xs text-[var(--muted)]">{tr("wallet_overage_note")}</p> : null}
      </section>

      <section className="panel p-4">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">{tr("wallet_history")}</h2>
          <div className="flex gap-1">
            {["ledger", "requests"].map((tab) => (
              <button key={tab} type="button" aria-pressed={historyTab === tab} className={`btn-ghost !min-h-7 text-xs ${historyTab === tab ? "!border-[var(--accent)] !text-[var(--accent)]" : ""}`} onClick={() => setHistoryTab(tab)}>{tr(`wallet_tab_${tab}`)}</button>
            ))}
          </div>
        </div>
        {historyTab === "requests" ? (
          data.topups.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-[var(--muted)]">
                  <tr><th className="py-1">{tr("wallet_time")}</th><th>{tr("wallet_ref")}</th><th>{tr("wallet_status")}</th><th className="text-right">{tr("wallet_amount")}</th></tr>
                </thead>
                <tbody className="divide-y divide-[var(--line)]">
                  {data.topups.map((t) => (
                    <tr key={t.id}>
                      <td className="py-1.5 whitespace-nowrap">{when(t.created_at)}</td>
                      <td><code className="rounded bg-white/10 px-1">{t.ref_code}</code></td>
                      <td>{tr(`wallet_status_${t.status}`)}</td>
                      <td className="text-right">{money(t.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="text-sm text-[var(--muted)]">{tr("wallet_empty")}</p>
        ) : tx.items.length ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-[var(--muted)]">
                <tr><th className="py-1">{tr("wallet_time")}</th><th>{tr("wallet_kind")}</th><th>{tr("wallet_note")}</th><th className="text-right">{tr("wallet_amount")}</th><th className="text-right">{tr("wallet_balance")}</th></tr>
              </thead>
              <tbody className="divide-y divide-[var(--line)]">
                {tx.items.map((t) => (
                  <tr key={t.id}>
                    <td className="py-1.5 whitespace-nowrap">{when(t.ts)}</td>
                    <td>{tr(`wallet_kind_${t.kind}`, {}, t.kind)}</td>
                    <td className="text-[var(--muted)]">{friendlyNote(t.note)}</td>
                    <td className={`text-right ${t.delta < 0 ? "text-rose-300" : "text-emerald-300"}`}>{t.delta > 0 ? "+" : ""}{money(t.delta)}</td>
                    <td className="text-right">{money(t.balance)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="text-sm text-[var(--muted)]">{tr("wallet_empty")}</p>}
        {historyTab === "ledger" && tx.nextBefore ? <button type="button" className="btn-ghost mt-2 text-xs" onClick={() => void loadTx(tx.nextBefore).catch(fail)}>{tr("wallet_more")}</button> : null}
      </section>

      {paying ? (
        <PaymentModal id={paying} money={money} bankInfo={data.bankInfo} onPaid={() => void load()} onClose={() => { setPaying(0); void load(); }} />
      ) : null}
    </div>
  );
}
