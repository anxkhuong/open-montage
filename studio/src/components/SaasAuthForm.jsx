import { useState } from "react";
import { Loader2 } from "lucide-react";
import { api } from "../api";
import { setSession } from "../lib/auth";
import { useLocale } from "../lib/i18n";
import { toast } from "../lib/toast";

const inputClass =
  "w-full rounded-xl border border-[var(--line)] bg-white/[.04] px-3 py-2.5 text-sm text-white outline-none focus:border-[#7c6cff]/60";

const post = (path, body) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/** SaaS accounts: email + password, optional 2FA code, workspace name on sign-up, password reset. */
export function SaasAuthForm({ onAuthed }) {
  const { t } = useLocale();
  const [mode, setMode] = useState("login"); // login | register | forgot | reset
  const [busy, setBusy] = useState(false);
  const [needCode, setNeedCode] = useState(false);
  const [f, setF] = useState({ email: "", password: "", name: "", orgName: "", code: "", token: "" });
  const set = (k) => (e) => setF((v) => ({ ...v, [k]: e.target.value }));

  const finish = (res) => {
    const d = res?.data || res || {};
    if (!d.token) throw new Error(res?.error || "missing token");
    setSession({ token: d.token, user: { userId: d.userId, username: d.username || f.email, tenantId: d.tenantId, role: d.role, saas: true, expiresIn: d.expiresIn } });
    onAuthed?.(d);
  };

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      if (mode === "register") {
        finish(await post("/api/saas/register", { email: f.email, password: f.password, name: f.name, orgName: f.orgName }));
        toast.success(t("saas_auth_registered"));
      } else if (mode === "login") {
        try {
          finish(await post("/api/saas/login", { email: f.email, password: f.password, code: f.code }));
        } catch (err) {
          if (err?.data?.mfaRequired) {
            setNeedCode(true);
            toast.info(t("saas_auth_need_code"));
            return;
          }
          throw err;
        }
      } else if (mode === "forgot") {
        await post("/api/saas/password/forgot", { email: f.email });
        toast.success(t("saas_auth_reset_sent"));
        setMode("reset");
      } else if (mode === "reset") {
        await post("/api/saas/password/reset", { token: f.token, newPassword: f.password });
        toast.success(t("saas_auth_reset_done"));
        setMode("login");
      }
    } catch (err) {
      toast.error(String(err.message || err));
    } finally {
      setBusy(false);
    }
  };

  const title = { login: "saas_auth_login", register: "saas_auth_register", forgot: "saas_auth_forgot", reset: "saas_auth_reset" }[mode];
  return (
    <form className="mt-5 space-y-3" onSubmit={submit}>
      {mode === "register" ? (
        <>
          <input className={inputClass} placeholder={t("saas_auth_name")} value={f.name} onChange={set("name")} autoComplete="name" />
          <input className={inputClass} placeholder={t("saas_auth_org")} value={f.orgName} onChange={set("orgName")} />
        </>
      ) : null}
      {mode !== "reset" ? (
        <input className={inputClass} type="email" placeholder={t("saas_auth_email")} value={f.email} onChange={set("email")} autoComplete="email" required />
      ) : (
        <input className={inputClass} placeholder={t("saas_auth_token")} value={f.token} onChange={set("token")} required />
      )}
      {mode !== "forgot" ? (
        <input
          className={inputClass}
          type="password"
          placeholder={mode === "reset" ? t("saas_auth_new_password") : t("saas_auth_password")}
          value={f.password}
          onChange={set("password")}
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          minLength={mode === "login" ? undefined : 10}
          required
        />
      ) : null}
      {mode === "login" && needCode ? (
        <input className={inputClass} inputMode="numeric" maxLength={6} placeholder={t("saas_auth_code")} value={f.code} onChange={set("code")} autoComplete="one-time-code" required />
      ) : null}
      <button type="submit" className="btn-primary mt-2 w-full" disabled={busy}>
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
        {t(title)}
      </button>
      <div className="flex justify-between gap-3 pt-1 text-sm font-semibold text-white/80">
        {mode === "login" ? (
          <>
            <button type="button" className="py-1 hover:text-white hover:underline" onClick={() => setMode("register")}>{t("saas_auth_register")}</button>
            <button type="button" className="py-1 hover:text-white hover:underline" onClick={() => setMode("forgot")}>{t("saas_auth_forgot")}</button>
          </>
        ) : (
          <button type="button" className="py-1 hover:text-white hover:underline" onClick={() => setMode("login")}>{t("saas_auth_back")}</button>
        )}
      </div>
    </form>
  );
}
