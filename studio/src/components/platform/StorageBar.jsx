import React from "react";
import { formatBytes } from "../../lib/bytes.js";
import { tr } from "../../lib/i18n";

/** How much of the workspace's disk quota is used. */
export default function StorageBar({ storage }) {
  if (!storage) return null;
  const cap = storage.limitMb * 1024 * 1024;
  const percent = cap ? Math.min(100, Math.round((storage.usedBytes / cap) * 100)) : 0;
  const full = cap && storage.usedBytes >= cap;
  return (
    <div className="mb-4 space-y-1 text-xs">
      <div className={full ? "text-rose-300" : "text-[var(--muted)]"}>
        {cap
          ? tr("storage_used_of", { used: formatBytes(storage.usedBytes), limit: formatBytes(cap) })
          : tr("storage_used_unlimited", { used: formatBytes(storage.usedBytes) })}
        {full ? ` · ${tr("storage_full_hint")}` : ""}
      </div>
      {cap ? (
        <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
          <div className={`h-full ${percent >= 90 ? "bg-rose-400" : "bg-emerald-400"}`} style={{ width: `${percent}%` }} />
        </div>
      ) : null}
    </div>
  );
}
