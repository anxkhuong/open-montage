import { getLocale } from "./i18n";

export function formatMoney(value, currency = "VND") {
  const v = Number(value) || 0;
  try {
    return new Intl.NumberFormat(getLocale() === "vi" ? "vi-VN" : "en-US", { style: "currency", currency }).format(v);
  } catch {
    return `${v.toLocaleString()} ${currency}`;
  }
}
