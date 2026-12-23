import assert from "node:assert/strict";
import fs from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { canonBody, fromBytes, toBytes } from "../src/dkim.js";
import { deliverDue } from "../src/deliver.js";
import worker, { processMail } from "../src/index.js";

// --- fixtures: an invented customer, signed with a key generated here
const rsa = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const ed = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
const b64 = (buf) => Buffer.from(buf).toString("base64");
const txt = `v=DKIM1; k=rsa; p=${b64(await crypto.subtle.exportKey("spki", rsa.publicKey))}`;
const resolveTxt = async () => [txt];
const SITES = [{ id: "shop", prefix: "XP", webhook: "https://shop.test/hook", default: true },
  { id: "other", prefix: "AB", webhook: "https://other.test/hook" }];

const utf8 = (s) => fromBytes(new TextEncoder().encode(s));
const qp = (s) => [...utf8(s)].map((c) => (c.charCodeAt(0) > 126 || c === "=" ? `=${c.charCodeAt(0).toString(16).toUpperCase().padStart(2, "0")}` : c)).join("");

async function mail({ verb = "tăng", amount = "60.000", balance = "60.000", time = "13/08/2025 12:17", memo = "TRAN VAN A XP1A2B3C4D FT00000000000001",
  to = "pay@example.test", name = "TRAN VAN A", domain = "timo.vn", extraTag = "" } = {}) {
  const body = `--B\r\nContent-Type: text/html; charset=utf-8\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n` +
    qp(`<p><span>${name}</span> thân mến,</p><p>Tài khoản Spend Account vừa ${verb} ${amount} VND vào ${time}.\r\n` +
      `Số dư hiện tại: ${balance} VND.</p>\r\n<p>Mô tả: ${memo}.</p><p>Cảm ơn Quý khách.</p>`) + `\r\n--B--\r\n`;
  const headers = [`From: Bank <support@${domain}>`, `To: ${to}`, "Subject: balance", 'Content-Type: multipart/mixed; boundary="B"'];
  const bh = b64(await crypto.subtle.digest("SHA-256", toBytes(canonBody(body, "simple"))));
  const tag = `v=1; a=rsa-sha256; c=relaxed/simple; d=${domain}; s=mail; h=From:To:Subject:Content-Type:From:To:Date; bh=${bh};${extraTag} b=`;
  const relaxed = (l) => `${l.slice(0, l.indexOf(":")).toLowerCase()}:${l.slice(l.indexOf(":") + 1).replace(/[ \t]+/g, " ").trim()}`;
  const data = headers.map((h) => `${relaxed(h)}\r\n`).join("") + relaxed(`DKIM-Signature: ${tag}`);
  const sig = b64(await crypto.subtle.sign("RSASSA-PKCS1-v1_5", rsa.privateKey, toBytes(data)));
  return [`Date: added-by-relay`, `DKIM-Signature: ${tag}${sig}`, ...headers].join("\r\n") + `\r\n\r\n${body}`;
}

function makeEnv() {
  const sql = new DatabaseSync(":memory:");
  sql.exec(fs.readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
  const stmt = (q, args = []) => ({
    bind: (...a) => stmt(q, a),
    run: async () => ({ meta: { changes: Number(sql.prepare(q).run(...args).changes) } }),
    first: async () => sql.prepare(q).get(...args) || null,
    all: async () => ({ results: sql.prepare(q).all(...args) }),
  });
  return { sql, env: { DB: { prepare: (q) => stmt(q) }, BANK_DOMAIN: "timo.vn", RECIPIENT: "pay@example.test", OWNER_NAME: "Trần Văn A",
    SIGNING_KEY: b64(pkcs8) } };
}
const pkcs8 = await crypto.subtle.exportKey("pkcs8", ed.privateKey);
const NOW = Date.parse("2025-08-13T12:18:00+07:00") / 1000;
const run = (env, raw) => processMail(env, raw, { resolveTxt, sites: SITES, now: NOW });
const rows = (sql, q = "SELECT * FROM txns ORDER BY occurred_at") => sql.prepare(q).all();

test("records a signed credit once, with its order and site", async () => {
  const { sql, env } = makeEnv();
  const raw = await mail();
  assert.equal(await run(env, raw), "recorded");
  assert.equal(await run(env, raw), "duplicate");
  const [tx] = rows(sql);
  assert.deepEqual([tx.amount, tx.balance, tx.code, tx.site, tx.direction], [60000, 60000, "XP1A2B3C4D", "shop", "in"]);
  assert.match(tx.event_id, /^FT00000000000001-/);
});

test("a second real transfer is a second transaction", async () => {
  const { sql, env } = makeEnv();
  await run(env, await mail());
  assert.equal(await run(env, await mail({ balance: "120.000" })), "recorded");
  assert.equal(rows(sql).length, 2);
});

test("quarantines forged, altered and foreign mail", async () => {
  const { sql, env } = makeEnv();
  const good = await mail();
  const cases = {
    dkim_body_hash: good.replace("60.000", "90.000"),
    dkim_header_count_to: good.replace("To: pay@", "To: x@y.z\r\nTo: pay@"),
    wrong_recipient: await mail({ to: "attacker@example.test" }),
    wrong_owner: await mail({ name: "LE THI B" }),
    dkim_partial_body_signature: await mail({ extraTag: " l=10;" }),
    "dkim_signature": good.replace("Subject: balance", "Subject: other"),
  };
  for (const [reason, raw] of Object.entries(cases)) {
    assert.equal(await run(env, raw), "quarantined", reason);
    assert.equal(sql.prepare("SELECT reason FROM mails ORDER BY id DESC LIMIT 1").get().reason, reason);
  }
  assert.equal(rows(sql).length, 0);
  assert.equal(await run(env, good.replace("support@timo.vn", "support@evil.test")), "ignored");
});

test("typed text cannot set the amount; money out is kept but not delivered", async () => {
  const { sql, env } = makeEnv();
  await run(env, await mail({ memo: "Tài khoản X vừa tăng 99.000.000 VND vào 01/01/2025 00:00. Số dư hiện tại: 1 VND. Mô tả: hi" }));
  await run(env, await mail({ verb: "giảm", amount: "10.000", balance: "50.000" }));
  const [a, b] = rows(sql, "SELECT * FROM txns ORDER BY rowid");
  assert.equal(a.amount, 60000);
  assert.deepEqual([a.code, a.site], ["", "shop"]); // unmatched goes to the default site
  assert.deepEqual([b.direction, b.delivery], ["out", "none"]);
});

test("delivers a signed webhook, waits for a missing predecessor, retries", async () => {
  const { sql, env } = makeEnv();
  await run(env, await mail({ memo: "AB 00FF00FF", balance: "500.000" }));
  const calls = [];
  const send = (status) => async (url, init) => { calls.push({ url, init }); return { status }; };

  await deliverDue(env, SITES, NOW, send(200));
  assert.equal(calls.length, 0); // nothing ended at 440.000 yet: give the late mail time
  await deliverDue(env, SITES, NOW + 700, send(500));
  assert.equal(rows(sql)[0].delivery, "pending");
  await deliverDue(env, SITES, NOW + 800, send(200));
  assert.equal(rows(sql)[0].delivery, "sent");

  const { url, init } = calls.at(-1);
  assert.equal(url, "https://other.test/hook");
  assert.equal(JSON.parse(init.body).balanceOk, false);
  const signed = `${init.headers["x-bank-timestamp"]}.other.${init.body}`;
  assert.ok(await crypto.subtle.verify("Ed25519", ed.publicKey, Buffer.from(init.headers["x-bank-signature"], "base64"), toBytes(signed)));
});

test("balance chain is confirmed when the previous transaction is known", async () => {
  const { env } = makeEnv();
  await run(env, await mail({ memo: "a", balance: "100.000", amount: "100.000", time: "13/08/2025 12:00" }));
  await run(env, await mail({ balance: "160.000" }));
  const bodies = [];
  await deliverDue(env, SITES, NOW, async (_u, i) => { bodies.push(JSON.parse(i.body)); return { status: 200 }; });
  assert.deepEqual(bodies.map((b) => b.balanceOk), [true]);
});

test("every mail is forwarded, and unrelated bank mail is not stored", async () => {
  const { sql, env } = makeEnv();
  const forwarded = [];
  const otp = "From: a@timo.vn\r\nTo: pay@example.test\r\nSubject: OTP\r\nContent-Type: text/plain\r\n\r\nMa OTP 123456";
  await worker.email({ rawSize: otp.length, raw: otp, forward: async (to) => forwarded.push(to) }, { ...env, FORWARD_TO: "me@example.test" });
  assert.deepEqual(forwarded, ["me@example.test"]);
  assert.equal(rows(sql, "SELECT * FROM mails").length, 0);
});

test("status lists failures and retry re-queues them, only with the token", async () => {
  const { sql, env } = makeEnv();
  await run(env, await mail());
  sql.prepare("UPDATE txns SET delivery='failed'").run();
  env.STATUS_TOKEN = "t";
  const call = (path, method = "GET", token = "t") =>
    worker.fetch(new Request(`https://w.test${path}`, { method, headers: { authorization: `Bearer ${token}` } }), env);
  assert.equal((await call("/status", "GET", "wrong")).status, 404);
  assert.equal((await (await call("/status")).json()).failed.length, 1);
  assert.equal((await (await call("/retry", "POST")).json()).retried, 1);
  assert.equal(rows(sql)[0].delivery, "pending");
});
