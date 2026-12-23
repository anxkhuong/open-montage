import { useState } from "react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import { formatMoney } from "../../lib/money";
import { Badge, Card, Loading, errMsg, fmtTime, post, qs, useLoad } from "./ui";

const FILTERS = ["open", "credited", "manual", "reversed", "dismissed", ""];
const TONE = { credited: "ok", manual: "ok", held: "warn", unmatched: "warn", reversed: "bad", dismissed: "muted" };

/** Everything about money reported by the bank: waiting items, history, reconciliation, Worker health. */
export function BankPage() {
  const [status, setStatus] = useState("open");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [before, setBefore] = useState(0);
  const { data, error, loading, reload } = useLoad(() => api(`/api/admin/wallet/bank${qs({ status, q, before })}`), [status, q, before]);

  const send = async (t, body) => {
    try {
      await post(`/api/admin/wallet/bank/${encodeURIComponent(t.event_id)}`, body);
    } catch (e) {
      if (e?.data?.errorKey !== "bank_tx_order_settled") return toast.error(errMsg(e));
      if (!window.confirm(tr("adm_bank_confirm_extra", { ref: body.ref }))) return undefined;
      return send(t, { ...body, confirmExtra: true });
    }
    toast.success(tr("adm_saved"));
    reload();
    window.dispatchEvent(new Event("bank-changed"));
    return undefined;
  };
  const money = (v) => formatMoney(v, data?.currency);
  const credit = (t) => {
    const ref = window.prompt(tr("adm_bank_ask_ref", { amount: money(t.amount) }), t.code);
    if (ref?.trim()) void send(t, { ref: ref.trim().toUpperCase() });
  };
  const reverse = (t) => {
    const reason = window.prompt(tr("adm_bank_ask_reverse", { amount: money(t.amount) }));
    if (reason?.trim()) void send(t, { action: "reverse", reason: reason.trim() });
  };
  const s = data?.summary;

  return (
    <div className="space-y-4">
      {s ? (
        <Card>
          <div className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
            <span>{tr("adm_bank_waiting")}: <b>{s.open}</b></span>
            <span>{tr("adm_bank_auto_today")}: <b>{money(s.autoToday)}</b> / {money(s.autoDailyCap)}</span>
            <span><Badge tone={s.autoApprove ? "ok" : "muted"}>{tr(s.autoApprove ? "adm_bank_auto_on" : "adm_bank_auto_off")}</Badge>{" "}
              <a className="underline" href="#/settings">{tr("adm_nav_settings")}</a></span>
            {!data.configured ? <span className="text-amber-300">{tr("adm_bank_not_configured")}</span> : null}
          </div>
        </Card>
      ) : null}

      <Card
        title={tr("adm_bank_history")}
        actions={
          <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); setBefore(0); setQ(search.trim()); }}>
            <input className="field !w-52" value={search} placeholder={tr("adm_bank_search")} onChange={(e) => setSearch(e.target.value)} />
            <select className="field !w-44" value={status} onChange={(e) => { setStatus(e.target.value); setBefore(0); }}>
              {FILTERS.map((f) => <option key={f || "all"} value={f}>{tr(`adm_bank_status_${f || "all"}`)}</option>)}
            </select>
          </form>
        }
      >
        {error || (loading && !data) ? <Loading error={error} /> : null}
        {data && !data.items.length ? <p className="text-sm text-[var(--muted)]">{tr("adm_bank_none")}</p> : null}
        <ul className="divide-y divide-[var(--line)] text-sm">
          {(data?.items || []).map((t) => (
            <li key={t.event_id} className="flex flex-wrap items-center justify-between gap-3 py-2">
              <span>
                <b>{money(t.amount)}</b> · {fmtTime(t.occurred_at)} · <span className="text-[var(--muted)]">{t.memo}</span>
                <span className="mt-0.5 flex flex-wrap items-center gap-2 text-xs">
                  <Badge tone={TONE[t.status]}>{tr(`adm_bank_status_${t.status}`)}</Badge>
                  {t.reason ? <span className="text-amber-300">{tr(`adm_bank_reason_${t.reason}`, {}, t.reason)}</span> : null}
                  {t.order ? <a className="underline" href={`#/orgs/${t.org_id}`}>{t.code} · {t.order.email}</a> : null}
                  {t.decided_by ? <span className="text-[var(--muted)]">{t.decided_by} · {fmtTime(t.decided_at)}</span> : null}
                </span>
              </span>
              <span className="flex gap-2">
                {t.status === "held" || t.status === "unmatched" ? (
                  <>
                    <button type="button" className="btn-primary !min-h-8 !px-3" onClick={() => credit(t)}>{tr("adm_bank_credit")}</button>
                    <button type="button" className="btn-secondary !min-h-8 !px-3" onClick={() => window.confirm(tr("adm_bank_confirm_dismiss")) && void send(t, { action: "dismiss" })}>{tr("adm_bank_dismiss")}</button>
                  </>
                ) : null}
                {t.status === "credited" || t.status === "manual" ? (
                  <button type="button" className="btn-secondary !min-h-8 !px-3" onClick={() => reverse(t)}>{tr("adm_bank_reverse")}</button>
                ) : null}
                {t.status === "dismissed" || t.status === "reversed" ? (
                  <button type="button" className="btn-secondary !min-h-8 !px-3" onClick={() => void send(t, { action: "reopen" })}>{tr("adm_bank_reopen")}</button>
                ) : null}
              </span>
            </li>
          ))}
        </ul>
        <div className="mt-2 flex gap-2">
          {before ? <button type="button" className="btn-ghost text-xs" onClick={() => setBefore(0)}>{tr("adm_bank_newest")}</button> : null}
          {data?.nextBefore ? <button type="button" className="btn-ghost text-xs" onClick={() => setBefore(data.nextBefore)}>{tr("wallet_more")}</button> : null}
        </div>
      </Card>

      <Reconcile />
      <WorkerHealth />
    </div>
  );
}

function Reconcile() {
  const [text, setText] = useState("");
  const [result, setResult] = useState(null);
  const run = async () => {
    try {
      setResult(await post("/api/admin/wallet/bank-reconcile", { statement: text }));
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <Card title={tr("adm_bank_reconcile")}>
      <p className="mb-2 text-xs text-[var(--muted)]">{tr("adm_bank_reconcile_help")}</p>
      <textarea className="field w-full" rows={4} value={text} onChange={(e) => setText(e.target.value)} />
      <button type="button" className="btn-secondary mt-2 !min-h-8 !px-3" disabled={!text.trim()} onClick={() => void run()}>{tr("adm_bank_reconcile_run")}</button>
      {result ? (
        <div className="mt-3 space-y-2 text-sm">
          <p>{tr("adm_bank_reconcile_result", { checked: result.checked, matched: result.matched })}</p>
          {result.missing.length ? (
            <ul className="text-amber-300">
              <li>{tr("adm_bank_missing")}:</li>
              {result.missing.map((m) => <li key={m.code}>{m.code} × {m.times}{m.email ? ` · ${m.email}` : ""}</li>)}
            </ul>
          ) : null}
          {result.noCode.length ? (
            <ul className="text-[var(--muted)]">
              <li>{tr("adm_bank_no_code_lines")}:</li>
              {result.noCode.map((line, i) => <li key={i}>{line}</li>)}
            </ul>
          ) : null}
          {result.extra.length ? (
            <ul className="text-rose-300">
              <li>{tr("adm_bank_extra")}:</li>
              {result.extra.map((t) => <li key={t.event_id}>{formatMoney(t.amount, result.currency)} · {fmtTime(t.occurred_at)} · {t.memo}</li>)}
            </ul>
          ) : null}
          {!result.missing.length && !result.extra.length ? <p><Badge tone="ok">{tr("adm_bank_reconcile_ok")}</Badge></p> : null}
        </div>
      ) : null}
    </Card>
  );
}

function WorkerHealth() {
  const { data, error, reload } = useLoad(() => api("/api/admin/wallet/bank-worker"), []);
  const w = data?.worker;
  const retry = async () => {
    try {
      const r = await post("/api/admin/wallet/bank-worker/retry");
      if (r.worker.ok) toast.success(tr("adm_bank_retried", { n: r.worker.retried }));
      else toast.error(tr("adm_bank_worker_down"));
      reload();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <Card title={tr("adm_bank_worker")} actions={<button type="button" className="btn-ghost text-xs" onClick={reload}>{tr("wallet_refresh")}</button>}>
      {error ? <p className="text-sm text-rose-300">{error}</p> : null}
      {w && !w.configured ? <p className="text-sm text-[var(--muted)]">{tr("adm_bank_worker_off")}</p> : null}
      {w?.configured && !w.ok ? <p className="text-sm text-rose-300">{tr("adm_bank_worker_down")}</p> : null}
      {w?.ok ? (
        <div className="space-y-3 text-sm">
          <p>{tr("adm_bank_last_mail")}: <b>{fmtTime(w.lastMail)}</b></p>
          {w.recentQuarantined.length ? (
            <ul className="text-amber-300">
              <li>{tr("adm_bank_quarantined")}:</li>
              {w.recentQuarantined.map((m) => <li key={m.id}>#{m.id} · {fmtTime(m.received_at)} · {m.reason}</li>)}
            </ul>
          ) : <p className="text-[var(--muted)]">{tr("adm_bank_no_quarantine")}</p>}
          {w.failed.length ? (
            <div className="text-rose-300">
              <p>{tr("adm_bank_failed")}:</p>
              <ul>{w.failed.map((f) => <li key={f.event_id}>{f.event_id} · {f.site} · {fmtTime(f.occurred_at)}</li>)}</ul>
              <button type="button" className="btn-secondary mt-2 !min-h-8 !px-3" onClick={() => void retry()}>{tr("adm_bank_retry")}</button>
            </div>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}
