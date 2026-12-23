import { endImpersonation, impersonationInfo } from "../../lib/auth";
import { tr } from "../../lib/i18n";

/** Shown in tabs opened by the admin console ("view as user"). */
export function ImpersonationBanner() {
  const info = impersonationInfo();
  if (!info) return null;
  return (
    <div className="fixed inset-x-0 top-0 z-[400] flex items-center justify-center gap-3 bg-amber-500 px-3 py-1.5 text-xs font-medium text-black">
      {tr("adm_viewing_as", { email: info.email, by: info.by })}
      <button
        type="button"
        className="rounded bg-black/80 px-2 py-0.5 text-white"
        onClick={() => {
          endImpersonation();
          window.close();
          window.location.replace("/");
        }}
      >
        {tr("adm_exit_view_as")}
      </button>
    </div>
  );
}
