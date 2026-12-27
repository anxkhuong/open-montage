import { useEffect, useState } from "react";
import { ChevronDown, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Sun } from "lucide-react";
import { api } from "../api";
import { resolveIcon } from "../lib/icons";
import { useLocale } from "../lib/i18n";

import { formatMoney } from "../lib/money";

const THEME_KEY = "om.theme.v1";
const NAV_COLLAPSE_KEY = "om.nav.collapsed.v1";

function readTheme() {
  try {
    return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

function readCollapsed() {
  try {
    return localStorage.getItem(NAV_COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

function applyTheme(theme) {
  if (typeof document === "undefined") return;
  document.documentElement.setAttribute("data-theme", theme);
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    /* ignore */
  }
}

function fmtUsd(n) {
  const v = Number(n) || 0;
  if (v < 0.01 && v > 0) return `$${v.toFixed(4)}`;
  return `$${v.toFixed(2)}`;
}


export function PlatformShell({
  active = "workshop",
  brand,
  tagline,
  config,
  user,
  onNavigate,
  onLogout,
  onLogin,
  immersive = false,
  collapsed: collapsedProp,
  onCollapsedChange,
  children,
}) {
  const { t, locale, setLocale } = useLocale();
  const caps = config?.capabilities || {};
  const ready = caps.configured ?? 0;
  const nav = (config?.nav?.length ? config.nav : []).filter((item) => !item.adminOnly || user?.isAdmin);
  // Prefer i18n so locale switch works; explicit props still override.
  const displayBrand = brand || config?.brand || t("shell_brand_name");
  const displayTagline = tagline || t("shell_brand_tagline");
  const displayName = user?.username || t("auth_page_guest");
  const [usageToday, setUsageToday] = useState(null);
  const [creditsBalance, setCreditsBalance] = useState(null);
  const [theme, setTheme] = useState(() => readTheme());
  const [collapsedLocal, setCollapsedLocal] = useState(() => readCollapsed());
  const collapsed = typeof collapsedProp === "boolean" ? collapsedProp : collapsedLocal;

  const setCollapsed = (next) => {
    const value = typeof next === "function" ? next(collapsed) : Boolean(next);
    if (typeof collapsedProp !== "boolean") setCollapsedLocal(value);
    onCollapsedChange?.(value);
    try {
      localStorage.setItem(NAV_COLLAPSE_KEY, value ? "1" : "0");
    } catch {
      /* ignore */
    }
  };

  // Groups come from config; a folded group opens by itself when it holds the current page.
  const groups = config?.navGroups?.length ? config.navGroups : [{ id: "" }];
  const [openGroups, setOpenGroups] = useState({});
  const groupOf = (item) => (groups.some((g) => g.id === item.group) ? item.group : groups[0].id);

  const navLabel = (item) => t(`shell_nav_${item.id}_label`, null, item.label || item.id);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const [usage, credits] = await Promise.all([
          api("/api/settings/usage?range=today&log_limit=1"),
          api("/api/wallet").catch(() => null),
        ]);
        if (!cancelled) {
          setUsageToday(usage);
          setCreditsBalance(credits ? formatMoney(credits.balance, credits.currency) : null);
        }
      } catch {
        /* sidebar summary is optional */
      }
    };
    void load();
    const id = window.setInterval(load, 60_000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, []);

  const toggleTheme = (event) => {
    event.stopPropagation();
    setTheme((current) => (current === "light" ? "dark" : "light"));
  };

  return (
    <div className="flex min-h-screen bg-[var(--stage)] text-[var(--ink)]">
      <aside
        className={`sticky top-0 h-screen shrink-0 flex-col overflow-hidden border-r border-[var(--line)] bg-[#0a0b10] transition-[width] duration-200 ${
          collapsed ? "w-[72px]" : "w-[220px]"
        } ${immersive ? "hidden" : "hidden md:flex"}`}
      >
        <div className={`shrink-0 ${collapsed ? "px-2 py-4" : "px-4 py-5"}`}>
          <div className={`flex items-center ${collapsed ? "justify-center gap-1" : "gap-2.5"}`}>
            <span className="flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-[var(--gradient)] text-white shadow-[0_0_24px_rgba(124,108,255,.35)]">
              <img src="/favicon.svg" alt="" className="h-8 w-8" width={32} height={32} />
            </span>
            {!collapsed ? (
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1">
                  <div className="min-w-0 flex-1 truncate text-sm font-semibold tracking-wide">{displayBrand}</div>
                  <button
                    type="button"
                    className="shrink-0 rounded-md p-0.5 text-white/40 transition hover:bg-white/[.06] hover:text-white"
                    onClick={() => setCollapsed(true)}
                    title={t("shell_nav_collapse")}
                    aria-label={t("shell_nav_collapse")}
                  >
                    <PanelLeftClose className="h-3.5 w-3.5" />
                  </button>
                </div>
                <div className="truncate text-[10px] text-[var(--muted)]">{displayTagline}</div>
              </div>
            ) : (
              <button
                type="button"
                className="shrink-0 rounded-md p-0.5 text-white/45 transition hover:bg-white/[.06] hover:text-white"
                onClick={() => setCollapsed(false)}
                title={t("shell_nav_expand")}
                aria-label={t("shell_nav_expand")}
              >
                <PanelLeftOpen className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
          {!collapsed ? (
            <div className="mt-3 flex rounded-lg border border-[var(--line)] p-0.5 text-[10px]">
              <button
                type="button"
                className={`flex-1 rounded-md px-2 py-1 ${locale === "en" ? "bg-white/10 text-white" : "text-white/45"}`}
                onClick={() => setLocale("en")}
              >
                {t("shell_locale_en")}
              </button>
              <button
                type="button"
                className={`flex-1 rounded-md px-2 py-1 ${locale === "vi" ? "bg-white/10 text-white" : "text-white/45"}`}
                onClick={() => setLocale("vi")}
              >
                {t("shell_locale_vi")}
              </button>
            </div>
          ) : null}
        </div>

        <nav className={`scrollbar-thin min-h-0 flex-1 space-y-0.5 overflow-y-auto pb-3 ${collapsed ? "px-1.5" : "px-2"}`}>
          {groups.map((group, index) => {
            const items = nav.filter((item) => groupOf(item) === group.id);
            if (!items.length) return null;
            const open = openGroups[group.id] ?? (!group.collapsed || items.some((item) => item.id === active));
            const heading = group.id ? t(`shell_nav_group_${group.id}`) : "";
            return (
              <div key={group.id} className={`space-y-0.5 ${index ? "mt-2 border-t border-[var(--line)] pt-2" : ""}`}>
                {!heading ? null : group.collapsed ? (
                  <button
                    type="button"
                    className={`flex w-full items-center gap-1 rounded-lg py-1.5 text-[11px] font-semibold text-white/45 hover:text-white ${
                      collapsed ? "justify-center" : "px-3"
                    }`}
                    onClick={() => setOpenGroups((value) => ({ ...value, [group.id]: !open }))}
                    title={heading}
                    aria-label={heading}
                    aria-expanded={open}
                  >
                    {!collapsed ? <span className="flex-1 text-left">{heading}</span> : null}
                    <ChevronDown className={`h-3.5 w-3.5 transition ${open ? "rotate-180" : ""}`} />
                  </button>
                ) : !collapsed ? (
                  <div className="px-3 py-1 text-[11px] font-semibold text-white/45">{heading}</div>
                ) : null}
                {open ? items.map((item) => {
            const Icon = resolveIcon(item.icon);
            const selected = active === item.id;
            const label = navLabel(item);
            const baseBtn = `flex w-full items-center rounded-xl text-left text-sm transition ${
              selected ? "nav-active text-white" : "text-white/70 hover:bg-white/[.04] hover:text-white"
            } ${collapsed ? "justify-center px-2 py-2.5" : "gap-2.5 px-3 py-2.5"}`;

            if (item.id === "usage") {
              const cost = usageToday?.hero?.cost_usd;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={baseBtn}
                  title={label}
                  onClick={() => onNavigate?.(item.id, item)}
                >
                  <Icon className={`h-4 w-4 shrink-0 ${selected ? "text-[#b7acff]" : ""}`} />
                  {!collapsed ? (
                    <>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{label}</span>
                        <span className="block text-[10px] tabular-nums text-white/45">
                          {t("shell_nav_usage_today", { cost: cost == null ? "—" : fmtUsd(cost) })}
                        </span>
                      </span>
                    </>
                  ) : null}
                </button>
              );
            }
            if (item.id === "wallet") {
              return (
                <button
                  key={item.id}
                  type="button"
                  className={baseBtn}
                  title={label}
                  onClick={() => onNavigate?.(item.id, item)}
                >
                  <Icon className={`h-4 w-4 shrink-0 ${selected ? "text-[#b7acff]" : ""}`} />
                  {!collapsed ? (
                    <>
                      <span className="min-w-0 flex-1 truncate">{label}</span>
                      <span className="shrink-0 text-[10px] tabular-nums text-white/45">
                        {creditsBalance == null ? "—" : creditsBalance}
                      </span>
                    </>
                  ) : null}
                </button>
              );
            }
            return (
              <button
                key={item.id}
                type="button"
                className={baseBtn}
                title={label}
                onClick={() => onNavigate?.(item.id, item)}
              >
                <Icon className={`h-4 w-4 shrink-0 ${selected ? "text-[#b7acff]" : ""}`} />
                {!collapsed ? <span className="min-w-0 flex-1 truncate">{label}</span> : null}
              </button>
            );
                }) : null}
              </div>
            );
          })}
        </nav>

        <div className={`shrink-0 border-t border-[var(--line)] bg-[#0a0b10] ${collapsed ? "p-2" : "p-3"}`}>
          <button
            type="button"
            className={`mb-2 flex w-full items-center rounded-xl border border-[var(--line)] bg-white/[.03] text-left transition hover:border-[#7c6cff]/40 ${
              collapsed ? "justify-center px-2 py-2" : "gap-2 px-3 py-2.5"
            }`}
            onClick={() => onNavigate?.("wallet")}
            title={displayName}
          >
            <span className="flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[var(--gradient)] text-xs font-bold">
              {user?.avatar ? <img src={user.avatar} alt="" className="h-full w-full object-cover" /> : (displayName || "TI").slice(0, 2).toUpperCase()}
            </span>
            {!collapsed ? (
              <>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-xs font-semibold">{displayName}</div>
                  <div className="text-[10px] text-[var(--muted)]">{t("shell_nav_account_hint")}</div>
                </div>
                <span
                  role="button"
                  tabIndex={0}
                  title={theme === "light" ? t("shell_nav_theme_to_dark") : t("shell_nav_theme_to_light")}
                  className="rounded-lg p-1 text-white/45 hover:bg-white/[.06] hover:text-white"
                  onClick={toggleTheme}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") toggleTheme(e);
                  }}
                >
                  {theme === "light" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
                </span>
              </>
            ) : null}
          </button>
          {!collapsed ? (
            <>
              {user ? (
                <button
                  type="button"
                  className="mb-3 flex w-full items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-[11px] text-white/45 hover:bg-white/[.04] hover:text-white"
                  onClick={() => onLogout?.()}
                >
                  <LogOut className="h-3 w-3" />
                  {t("auth_page_logout")}
                </button>
              ) : (
                <button
                  type="button"
                  className="btn-primary mb-3 w-full text-[12px]"
                  onClick={() => onLogin?.()}
                >
                  {t("auth_page_sign_in_cta")}
                </button>
              )}
              <p className="px-1 text-[10px] leading-5 text-white/30">{t("shell_nav_footer")}</p>
              {config?.links?.source ? (
                <a
                  className="px-1 text-[10px] leading-5 text-white/40 underline hover:text-white/70"
                  href={config.links.source}
                  target="_blank"
                  rel="noreferrer"
                >
                  {t("shell_source_link")}
                </a>
              ) : null}
            </>
          ) : null}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {!immersive ? (
          <div className="flex items-center justify-between gap-2 border-b border-[var(--line)] bg-[#0a0b10] px-3 py-2 md:hidden">
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold tracking-wide">{displayBrand}</div>
              <div className="truncate text-[10px] text-[var(--muted)]">{displayTagline}</div>
            </div>
          </div>
        ) : null}
        <div className="min-w-0 flex-1">{children}</div>
      </div>
    </div>
  );
}
