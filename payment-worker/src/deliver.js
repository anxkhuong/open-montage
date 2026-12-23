// Signed webhooks with retry. Signature: Ed25519 over "<timestamp>.<site>.<body>".
import { fromBytes, toBytes } from "./dkim.js";
import { balanceFollows } from "./ledger.js";

const WAIT_FOR_EARLIER_MAIL = 600; // a predecessor e-mail may simply be late
const MAX_ATTEMPTS = 14;           // 1,2,4..min then hourly: about 9 hours

/** Optional chat notification (ALERT_URL: Slack / Discord incoming webhook). */
export async function alert(env, text, send = fetch) {
  if (!env.ALERT_URL) return;
  try {
    await send(env.ALERT_URL, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text, content: text }) });
  } catch (e) {
    console.error("alert failed", String(e));
  }
}

export async function sign(privateKeyB64, message) {
  const key = await crypto.subtle.importKey("pkcs8", toBytes(atob(privateKeyB64.trim())), { name: "Ed25519" }, false, ["sign"]);
  return btoa(fromBytes(new Uint8Array(await crypto.subtle.sign("Ed25519", key, new TextEncoder().encode(message)))));
}

export async function deliverOne(env, sites, row, now, send = fetch) {
  const db = env.DB;
  const site = sites.find((s) => s.id === row.site);
  if (!site) return;
  const follows = await balanceFollows(db, row);
  if (!follows && now - row.created_at < WAIT_FOR_EARLIER_MAIL) {
    await db.prepare("UPDATE txns SET next_at = ? WHERE event_id = ?").bind(now + 60, row.event_id).run();
    return;
  }
  const body = JSON.stringify({
    id: row.event_id, direction: row.direction, amount: row.amount, balance: row.balance,
    occurredAt: row.occurred_at, memo: row.memo, code: row.code, balanceOk: follows,
  });
  const ts = String(now);
  let ok = false;
  try {
    const res = await send(site.webhook, {
      method: "POST",
      redirect: "manual",
      headers: {
        "content-type": "application/json",
        "x-bank-timestamp": ts,
        "x-bank-signature": await sign(env.SIGNING_KEY, `${ts}.${site.id}.${body}`),
      },
      body,
    });
    ok = res.status === 200;
    if (!ok) console.error("webhook", site.id, row.event_id, res.status);
  } catch (e) {
    console.error("webhook", site.id, row.event_id, String(e));
  }
  const attempts = row.attempts + 1;
  const state = ok ? "sent" : attempts >= MAX_ATTEMPTS ? "failed" : "pending";
  if (state === "failed") await alert(env, `Payment webhook to ${site.id} gave up: ${row.event_id}`);
  await db.prepare("UPDATE txns SET delivery = ?, attempts = ?, next_at = ?, balance_ok = ? WHERE event_id = ?")
    .bind(state, attempts, now + Math.min(3600, 60 * 2 ** row.attempts), follows ? 1 : 0, row.event_id).run();
}

export async function deliverDue(env, sites, now, send = fetch) {
  const { results } = await env.DB
    .prepare("SELECT * FROM txns WHERE delivery = 'pending' AND next_at <= ? ORDER BY occurred_at LIMIT 20")
    .bind(now).all();
  for (const row of results) await deliverOne(env, sites, row, now, send);
}
