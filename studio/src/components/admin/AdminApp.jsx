import { useEffect, useState } from "react";
import { Activity, Building2, FolderKanban, History, LayoutDashboard, LogOut, ScrollText, Server, Settings2, Share2, Tags, Users, ShieldCheck, KeyRound, Banknote, Landmark } from "lucide-react";
import { tr, useLocale } from "../../lib/i18n";
import {
  AuditPage, DashboardPage, EventsPage, OrgDetailPage, OrgsPage, SocialPage, SystemPage, UserDetailPage, UsersPage,
} from "./pages";
import { ActivityPage, PricingPage, ProjectDetailPage, ProjectsPage, SettingsPage } from "./pages2";
import { BankPage } from "./bank";
import { TopupsPage } from "./money";
import { RouterModelsCard } from "./routerModels";
import { KeysSettings } from "../platform/KeysSettings";
import { api } from "../../api";

const NAV = [
  ["dashboard", LayoutDashboard, "adm_nav_dashboard"],
  ["users", Users, "adm_nav_users"],
  ["orgs", Building2, "adm_nav_orgs"],
  ["activity", History, "adm_nav_activity"],
  ["events", Activity, "adm_nav_events"],
  ["projects", FolderKanban, "adm_nav_projects"],
  ["pricing", Tags, "adm_nav_pricing"],
  ["topups", Banknote, "adm_nav_topups"],
  ["bank", Landmark, "adm_nav_bank"],
  ["keys", KeyRound, "adm_nav_keys"],
  ["social", Share2, "adm_nav_social"],
  ["audit", ScrollText, "adm_nav_audit"],
  ["settings", Settings2, "adm_nav_settings"],
  ["system", Server, "adm_nav_system"],
];

function parseHash() {
  const [path, query = ""] = (window.location.hash || "#/dashboard").replace(/^#\/?/, "").split("?");
  const [page = "dashboard", id = ""] = path.split("/");
  return { page: page || "dashboard", id, params: Object.fromEntries(new URLSearchParams(query)) };
}

/** Standalone admin console (served only at STUDIO_ADMIN_PATH). */
export function AdminApp({ user, brand, onLogout }) {
  useLocale();
  const [route, setRoute] = useState(parseHash());
  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const { page, id, params } = route;
  const [config, setConfig] = useState(null);
  useEffect(() => {
    api("/api/config").then(setConfig).catch(() => {});
  }, []);
  // Badge: bank transfers waiting for a person.
  const [waiting, setWaiting] = useState(0);
  useEffect(() => {
    const load = () => api("/api/admin/wallet/bank?status=open&limit=1").then((r) => setWaiting(r.summary.open)).catch(() => {});
    void load();
    const timer = window.setInterval(load, 30_000);
    window.addEventListener("bank-changed", load);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("bank-changed", load);
    };
  }, [page]);
  let body;
  if (page === "users") body = id ? <UserDetailPage key={id} uid={id} me={user} /> : <UsersPage />;
  else if (page === "orgs") body = id ? <OrgDetailPage key={id} oid={id} /> : <OrgsPage />;
  else if (page === "events") body = <EventsPage key={params.userId || "all"} initial={params} />;
  else if (page === "activity") body = <ActivityPage key={JSON.stringify(params)} initial={params} />;
  else if (page === "projects") body = id ? <ProjectDetailPage key={id} pid={decodeURIComponent(id)} /> : <ProjectsPage />;
  else if (page === "pricing") body = <PricingPage />;
  else if (page === "settings") body = <SettingsPage />;
  else if (page === "topups") body = <TopupsPage />;
  else if (page === "bank") body = <BankPage />;
  else if (page === "keys") body = <div className="space-y-4"><RouterModelsCard /><KeysSettings config={config} /></div>;
  else if (page === "social") body = <SocialPage />;
  else if (page === "audit") body = <AuditPage />;
  else if (page === "system") body = <SystemPage />;
  else body = <DashboardPage />;
  return (
    <div className="flex min-h-screen bg-[var(--stage)] text-[var(--ink)]">
      <aside className="hidden w-56 shrink-0 flex-col border-r border-[var(--line)] bg-[var(--stage-elevated)] md:flex">
        <div className="flex items-center gap-2 px-4 py-4 text-sm font-semibold">
          <ShieldCheck className="h-5 w-5 text-[var(--accent)]" />
          <span className="truncate">{brand || "ThonIT"}</span>
        </div>
        <nav className="flex-1 space-y-0.5 px-2">
          {NAV.map(([key, Icon, label]) => (
            <a
              key={key}
              href={`#/${key}`}
              className={`flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm ${page === key ? "bg-[var(--accent)]/15 font-medium text-[var(--ink)]" : "text-[var(--muted)] hover:bg-white/5"}`}
            >
              <Icon className="h-4 w-4" />
              {tr(label)}
              {key === "bank" && waiting ? <span className="ml-auto rounded-full bg-amber-500/20 px-1.5 text-[11px] text-amber-300">{waiting}</span> : null}
            </a>
          ))}
        </nav>
        <div className="border-t border-[var(--line)] p-3 text-xs text-[var(--muted)]">
          <div className="mb-2 truncate">{user?.email || user?.username}</div>
          <button type="button" className="btn-ghost w-full justify-start" onClick={() => void onLogout()}>
            <LogOut className="h-4 w-4" /> {tr("ui_admin_console_logout")}
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="flex items-center justify-between border-b border-[var(--line)] px-5 py-3">
          <h1 className="text-lg font-semibold">{tr(NAV.find((n) => n[0] === page)?.[2] || "adm_nav_dashboard")}</h1>
          <div className="flex gap-1 md:hidden">
            {NAV.map(([key, Icon]) => (
              <a key={key} href={`#/${key}`} className={`rounded p-1.5 ${page === key ? "bg-white/10" : ""}`}><Icon className="h-4 w-4" /></a>
            ))}
          </div>
        </header>
        <div className="p-5">{body}</div>
      </main>
    </div>
  );
}
