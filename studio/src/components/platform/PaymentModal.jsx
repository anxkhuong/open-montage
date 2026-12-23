import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Clock, Copy, Loader2, X } from "lucide-react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import { ModalOverlay } from "../ModalPortal";

const EVERY_MS = 2500;
const FINAL = ["paid", "cancelled", "rejected"];

/** One top-up: the QR code to pay with, and the result as soon as the bank's notice arrives. */
export function PaymentModal({ id, money, bankInfo, onClose, onPaid }) {
  const [info, setInfo] = useState(null);
  const paidRef = useRef(false);

  useEffect(() => {
    let timer = 0;
    let stopped = false;
    const check = async () => {
      window.clearTimeout(timer);
      let state = "";
      try {
        const next = await api(`/api/wallet/topups/${id}`);
        if (stopped) return;
        state = next.state;
        setInfo(next);
        if (state === "paid" && !paidRef.current) {
          paidRef.current = true;
          onPaid();
        }
      } catch {
        /* offline for a moment: ask again */
      }
      if (!stopped && !FINAL.includes(state)) timer = window.setTimeout(check, EVERY_MS);
    };
    // Phones pause timers while the customer is in their banking app: ask at once on return.
    const back = () => {
      if (document.visibilityState === "visible") void check();
    };
    document.addEventListener("visibilitychange", back);
    void check();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", back);
    };
  }, [id]);

  const copy = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(tr("wallet_copied"));
    } catch {
      toast.error(tr("wallet_copy_failed"));
    }
  };
  const topup = info?.topup;
  const state = info?.state;

  return (
    <ModalOverlay role="dialog">
      <div className="panel relative my-auto w-full max-w-md space-y-3 p-5 text-center">
        <button type="button" className="absolute right-3 top-3 rounded-full p-1.5 text-[var(--muted)] hover:bg-white/10" onClick={onClose} aria-label={tr("wallet_close")}>
          <X className="h-4 w-4" />
        </button>
        {!info ? <Loader2 className="mx-auto h-6 w-6 animate-spin" /> : null}
        {state === "paid" ? (
          <div className="space-y-3 py-4" role="status">
            <CheckCircle2 className="mx-auto h-16 w-16 text-emerald-400" />
            <h2 className="text-lg font-semibold">{tr("wallet_pay_success")}</h2>
            <p className="text-sm">{tr("wallet_pay_success_detail", { amount: money(topup.amount), balance: money(info.balance) })}</p>
            <button type="button" className="btn-primary !min-h-9" onClick={onClose}>{tr("wallet_done")}</button>
          </div>
        ) : null}
        {state === "cancelled" || state === "rejected" ? <p className="py-6 text-sm">{tr(`wallet_status_${state}`)}</p> : null}
        {state === "waiting" || state === "review" ? (
          <>
            <h2 className="text-base font-semibold">{tr("wallet_qr_title")}</h2>
            {info.qrUrl ? (
              <img src={info.qrUrl} alt={tr("wallet_qr_alt", { code: topup.ref_code })} className="mx-auto w-64 rounded-lg bg-white" />
            ) : (
              <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm">{tr(bankInfo ? "wallet_qr_missing_info" : "wallet_qr_missing")}</p>
            )}
            {!info.qrUrl && bankInfo ? <p className="whitespace-pre-line rounded-lg border border-[var(--line)] p-3 text-sm">{bankInfo}</p> : null}
            <div className="space-y-1 text-sm">
              <p>{tr("wallet_amount")}: <b>{money(topup.amount)}</b></p>
              <p className="flex items-center justify-center gap-2">
                {tr("wallet_qr_content")}: <code className="rounded bg-white/10 px-2 text-lg">{topup.ref_code}</code>
                <button type="button" className="btn-ghost !min-h-7 !px-2 text-xs" onClick={() => void copy(topup.ref_code)}><Copy className="h-3.5 w-3.5" />{tr("wallet_copy")}</button>
              </p>
            </div>
            {state === "review" ? (
              <p className="flex items-center justify-center gap-2 rounded-lg bg-amber-500/10 p-3 text-sm text-amber-200" role="status">
                <Clock className="h-4 w-4 shrink-0" />{tr("wallet_pay_review")}
              </p>
            ) : (
              <p className="flex items-center justify-center gap-2 text-sm text-[var(--muted)]" role="status">
                <Loader2 className="h-4 w-4 animate-spin" />{tr("wallet_pay_waiting")}
              </p>
            )}
            <p className="text-xs text-[var(--muted)]">{tr("wallet_qr_hint")}</p>
          </>
        ) : null}
      </div>
    </ModalOverlay>
  );
}
