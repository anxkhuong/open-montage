/**
 * Best-effort UI deterrents for casual inspection.
 * Not real anti-tamper — anyone can bypass via browser settings.
 */

const WARNING_STYLE_TITLE = "color:#ef4444;font-size:42px;font-weight:800;font-family:sans-serif;";
const WARNING_STYLE_BODY = "color:#fca5a5;font-size:14px;line-height:1.6;font-family:sans-serif;";

export function printConsoleWarning() {
  try {
    // eslint-disable-next-line no-console
    console.log("%cThonIT: không dán mã lạ vào đây. Do not paste unknown code here.", WARNING_STYLE_TITLE);
    // eslint-disable-next-line no-console
    console.log(
      "%cThonIT: không dán mã lạ vào đây. Do not paste unknown code here.",
      WARNING_STYLE_BODY,
    );
    // eslint-disable-next-line no-console
    console.log("%cThonIT: không dán mã lạ vào đây. Do not paste unknown code here.", "color:#a78bfa;font-size:12px;");
  } catch {
    /* ignore */
  }
}

function isTypingTarget(el) {
  if (!el || !(el instanceof Element)) return false;
  const tag = el.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (el.isContentEditable) return true;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true']"));
}

/**
 * Block common DevTools / view-source shortcuts (easily bypassed).
 * Returns a cleanup function.
 */
export function installShortcutBlocker() {
  const onKeyDown = (event) => {
    if (isTypingTarget(event.target)) return;
    const key = String(event.key || "").toLowerCase();
    const ctrl = event.ctrlKey || event.metaKey;
    const shift = event.shiftKey;
    const blocked =
      key === "f12" ||
      (ctrl && shift && (key === "i" || key === "j" || key === "c" || key === "k")) ||
      (ctrl && key === "u");
    if (!blocked) return;
    event.preventDefault();
    event.stopPropagation();
    printConsoleWarning();
  };
  window.addEventListener("keydown", onKeyDown, true);
  return () => window.removeEventListener("keydown", onKeyDown, true);
}

export function installShellGuard() {
  printConsoleWarning();
  const stopShortcuts = installShortcutBlocker();
  // Re-print if someone clears console (best-effort; not reliable).
  let timer = window.setInterval(() => {
    try {
      if (typeof console.clear === "function") {
        /* leave console alone periodically — only warn once at boot */
      }
    } catch {
      /* ignore */
    }
  }, 60_000);
  return () => {
    stopShortcuts();
    window.clearInterval(timer);
  };
}
