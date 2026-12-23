import { toast } from "./toast";

import { tr } from "./i18n";

/** A model backend is not configured by the platform: customers cannot fix that themselves. */
export function isKeyError(message) {
  return /API.?[Kk]ey|DEEPSEEK|VOLCENGINE|ARK_API|api[_ ]?key/i.test(String(message || ""));
}

export function requireCapability(caps, key, onNeedKeys, label) {
  if (caps?.[key]) return true;
  toast.error(tr("ui_lib_keys_configure_first", { 0: label || key }));
  return false;
}

/** Errors from generation calls. An empty wallet leads to the wallet page. */
export function toastMaybeKeys(error, onNeedKeys) {
  const message = String(error?.message || error || tr("ui_lib_keys_request_failed"));
  const broke = error?.data?.errorKey === "insufficient_balance" || /Số dư không đủ|Not enough balance/.test(message);
  toast.error(isKeyError(message) ? tr("ui_lib_keys_service_unavailable") : message);
  if (broke) onNeedKeys?.();
}
