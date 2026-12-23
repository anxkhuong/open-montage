// D1 ledger. Money out is recorded too: without it the balance chain cannot be followed.

export async function record(db, tx, now) {
  const res = await db
    .prepare(
      "INSERT OR IGNORE INTO txns (event_id,direction,amount,balance,occurred_at,memo,code,site,delivery,next_at,created_at) " +
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    )
    .bind(tx.id, tx.direction, tx.amount, tx.balance, tx.occurredAt, tx.memo, tx.code, tx.site,
      tx.site ? "pending" : "none", now, now)
    .run();
  return res.meta.changes === 1;
}

/** true when some earlier transaction ended exactly where this one started. */
export async function balanceFollows(db, row) {
  const before = row.direction === "in" ? row.balance - row.amount : row.balance + row.amount;
  const hit = await db
    .prepare("SELECT 1 AS ok FROM txns WHERE balance = ? AND event_id <> ? AND occurred_at <= ? AND occurred_at >= ? LIMIT 1")
    .bind(before, row.event_id, row.occurred_at, row.occurred_at - 90 * 86400)
    .first();
  return Boolean(hit);
}

export async function saveMail(db, status, reason, raw, now) {
  await db.prepare("INSERT INTO mails (received_at,status,reason,raw) VALUES (?,?,?,?)")
    .bind(now, status, reason, raw.slice(0, 100_000)).run();
}
