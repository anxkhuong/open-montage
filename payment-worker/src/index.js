import { dohTxt, fromBytes, headerValue, splitMessage, verifyDkim } from "./dkim.js";
import { alert, deliverDue } from "./deliver.js";
import { record, saveMail } from "./ledger.js";
import { addressList, messageText } from "./mime.js";
import { SITES } from "./sites.js";
import { eventId, findOrder, parseTimo } from "./timo.js";

const MAX_BYTES = 200_000;

/** Verify and record one raw message. Returns "ignored" | "quarantined" | "duplicate" | "recorded". */
export async function processMail(env, raw, { resolveTxt = dohTxt, sites = SITES, now = Math.floor(Date.now() / 1000) } = {}) {
  const { headers } = splitMessage(raw);
  const from = addressList(headerValue(headers, "from"));
  if (!from.some((a) => a.endsWith(`@${env.BANK_DOMAIN}`))) return "ignored"; // OTP etc. of others: not ours

  const reject = async (reason) => {
    console.warn("quarantined", reason);
    await saveMail(env.DB, "quarantined", reason, raw, now);
    await alert(env, `Bank mail quarantined: ${reason}`);
    return "quarantined";
  };
  const tx = parseTimo(messageText(raw), env.OWNER_NAME || "");
  // Bank mail that is not a balance change (OTP, news...) is never stored.
  if (!tx) return /số dư/i.test(messageText(raw)) && /VND/.test(messageText(raw)) ? reject("unknown_template") : "ignored";

  const dkim = await verifyDkim(raw, env.BANK_DOMAIN, resolveTxt);
  if (!dkim.ok) return reject(`dkim_${dkim.reason}`);
  const to = addressList(headerValue(headers, "to"));
  if (!env.RECIPIENT || to.length !== 1 || to[0] !== env.RECIPIENT.toLowerCase()) return reject("wrong_recipient");
  if (!env.OWNER_NAME || !tx.ownerOk) return reject("wrong_owner");
  if (!(tx.amount > 0) || tx.occurredAt > now + 600) return reject("bad_values");

  const order = tx.direction === "in" ? findOrder(tx.memo, sites) : { site: "", code: "" };
  const fresh = await record(env.DB, { ...tx, ...order, id: await eventId(tx) }, now);
  await saveMail(env.DB, fresh ? "recorded" : "duplicate", "", raw, now);
  return fresh ? "recorded" : "duplicate";
}

async function status(env) {
  const all = async (sql) => (await env.DB.prepare(sql).bind().all()).results;
  return Response.json({
    deliveries: await all("SELECT delivery, COUNT(*) AS n FROM txns GROUP BY delivery"),
    quarantined: await all("SELECT reason, COUNT(*) AS n, MAX(received_at) AS last FROM mails WHERE status='quarantined' GROUP BY reason"),
    lastMail: (await all("SELECT MAX(received_at) AS at FROM mails"))[0]?.at || null,
    recentQuarantined: await all("SELECT id, reason, received_at FROM mails WHERE status='quarantined' ORDER BY id DESC LIMIT 20"),
    failed: await all("SELECT event_id, site, amount, occurred_at, attempts FROM txns WHERE delivery='failed' ORDER BY occurred_at DESC LIMIT 20"),
  });
}

export default {
  async email(message, env) {
    // Forward first, and everything: a bug below must never swallow an OTP or a reset mail.
    if (env.FORWARD_TO) {
      try {
        await message.forward(env.FORWARD_TO);
      } catch (e) {
        console.error("forward failed", String(e));
      }
    }
    if (message.rawSize > MAX_BYTES) return;
    const raw = fromBytes(new Uint8Array(await new Response(message.raw).arrayBuffer()));
    // A thrown error makes the sending server try again later; recording is idempotent.
    if ((await processMail(env, raw)) === "recorded") await deliverDue(env, SITES, Math.floor(Date.now() / 1000));
  },

  async scheduled(_event, env) {
    const now = Math.floor(Date.now() / 1000);
    await deliverDue(env, SITES, now);
    await env.DB.prepare("DELETE FROM mails WHERE received_at < ?").bind(now - 90 * 86400).run();
  },

  async fetch(request, env) {
    const ok = env.STATUS_TOKEN && request.headers.get("authorization") === `Bearer ${env.STATUS_TOKEN}`;
    const path = new URL(request.url).pathname;
    if (ok && path === "/status") return status(env);
    if (ok && path === "/retry" && request.method === "POST") {
      const res = await env.DB.prepare("UPDATE txns SET delivery='pending', attempts=0, next_at=0 WHERE delivery='failed'").bind().run();
      return Response.json({ retried: res.meta.changes });
    }
    return new Response("not found", { status: 404 });
  },
};
