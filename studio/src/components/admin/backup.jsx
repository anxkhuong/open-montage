import { useEffect, useState } from "react";
import { api } from "../../api";
import { tr } from "../../lib/i18n";
import { toast } from "../../lib/toast";
import { Card, Loading, errMsg, fmtBytes, fmtTime, post, useLoad } from "./ui";

/** Scheduled backups: last result, the recent copies, and "back up now". */
export function BackupCard() {
  const { data, error, loading, reload } = useLoad(() => api("/api/admin/backup"), []);
  const [busy, setBusy] = useState(false);
  const running = data?.running;
  useEffect(() => {
    if (!running && !busy) return undefined;
    const timer = setTimeout(() => { setBusy(false); reload(); }, 3000);
    return () => clearTimeout(timer);
  }, [running, busy, data]);
  if (error || (loading && !data)) return <Card title={tr("adm_backup_title")}><Loading error={error} /></Card>;
  const start = async () => {
    setBusy(true);
    try {
      await post("/api/admin/backup/run", {});
      toast.success(tr("adm_backup_started"));
    } catch (e) {
      setBusy(false);
      toast.error(errMsg(e));
    }
  };
  return (
    <Card title={tr("adm_backup_title")}>
      <div className="space-y-2 text-sm">
        <p>{data.enabled ? tr("adm_backup_schedule", { hours: data.intervalHours, keep: data.keep }) : tr("adm_backup_off")}</p>
        {data.lastError ? <p className="text-rose-300">{tr("adm_backup_error", { time: fmtTime(data.lastError.ts), error: data.lastError.error })}</p> : null}
        {data.items.length ? (
          <ul className="space-y-1 text-xs">
            {data.items.map((b) => (
              <li key={b.name}>
                {fmtTime(b.createdAt)} · {b.database ? tr("adm_backup_db", { size: fmtBytes(b.database.bytes) }) : tr("adm_backup_no_db")}
                {b.files ? ` · ${tr("adm_backup_files", { count: b.files.count, size: fmtBytes(b.files.bytes) })}` : ""}
              </li>
            ))}
          </ul>
        ) : <p className="text-[var(--muted)]">{tr("adm_backup_none")}</p>}
        <code className="block break-all text-xs text-[var(--muted)]">{data.dir}</code>
        <p className="text-xs text-[var(--muted)]">{tr("adm_backup_offsite")}</p>
        <button type="button" className="btn-secondary !min-h-9" disabled={busy || running} onClick={start}>
          {busy || running ? tr("adm_backup_running") : tr("adm_backup_now")}
        </button>
      </div>
    </Card>
  );
}
