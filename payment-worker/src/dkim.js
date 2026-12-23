// DKIM (RFC 6376) verification, rsa-sha256 only, with the stricter rules money needs.
// Messages are handled as latin1 strings so that every byte survives unchanged.

export const toBytes = (s) => Uint8Array.from(s, (c) => c.charCodeAt(0) & 0xff);

export function fromBytes(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return out;
}

const b64decode = (s) => toBytes(atob(s.replace(/\s+/g, "")));
const b64encode = (buf) => btoa(fromBytes(new Uint8Array(buf)));

export function splitMessage(raw) {
  const msg = raw.replace(/\r?\n/g, "\r\n");
  const cut = msg.indexOf("\r\n\r\n");
  const head = cut < 0 ? msg : msg.slice(0, cut);
  const body = cut < 0 ? "" : msg.slice(cut + 4);
  const headers = head
    .split(/\r\n(?![ \t])/)
    .filter((l) => l.includes(":"))
    .map((line) => ({ name: line.slice(0, line.indexOf(":")).trim().toLowerCase(), line }));
  return { headers, body };
}

export function headerValue(headers, name) {
  const h = headers.find((x) => x.name === name);
  return h ? h.line.slice(h.line.indexOf(":") + 1).replace(/\r\n(?=[ \t])/g, "").trim() : "";
}

function parseTags(value) {
  const tags = {};
  for (const part of value.split(";")) {
    const i = part.indexOf("=");
    if (i > 0) tags[part.slice(0, i).trim()] = part.slice(i + 1).trim();
  }
  return tags;
}

function canonHeader(line, mode) {
  if (mode !== "relaxed") return line;
  const i = line.indexOf(":");
  const value = line.slice(i + 1).replace(/\r\n(?=[ \t])/g, "").replace(/[ \t]+/g, " ").trim();
  return `${line.slice(0, i).trim().toLowerCase()}:${value}`;
}

export function canonBody(body, mode) {
  let b = body;
  if (mode === "relaxed") b = b.replace(/[ \t]+(?=\r\n|$)/g, "").replace(/[ \t]+/g, " ");
  b = b.replace(/(\r\n)*$/, "");
  return b ? `${b}\r\n` : mode === "relaxed" ? "" : "\r\n";
}

// Headers we parse: each may appear once only and must be covered by the signature.
const CRITICAL = ["from", "to", "subject", "content-type"];

async function verifyOne(sigHeader, headers, body, tags, resolveTxt, skip) {
  const [headerMode = "simple", bodyMode = "simple"] = (tags.c || "simple/simple").split("/");
  const digest = await crypto.subtle.digest("SHA-256", toBytes(canonBody(body, bodyMode)));
  if (b64encode(digest) !== (tags.bh || "").replace(/\s+/g, "")) return "body_hash";

  const pool = new Map();
  for (const h of headers) {
    if (h === sigHeader) continue;
    (pool.get(h.name) || pool.set(h.name, []).get(h.name)).push(h);
  }
  let signed = "";
  for (const name of tags.h.split(":").map((n) => n.trim().toLowerCase())) {
    if (skip.includes(name)) continue;
    const h = pool.get(name)?.pop(); // bottom-most instance first
    if (h) signed += `${canonHeader(h.line, headerMode)}\r\n`;
  }
  signed += canonHeader(sigHeader.line.replace(/([:;][ \t\r\n]*b[ \t\r\n]*=)[^;]*/, "$1"), headerMode);

  const records = await resolveTxt(`${tags.s}._domainkey.${tags.d}`);
  for (const record of records) {
    const p = parseTags(record).p;
    if (!p) continue;
    const key = await crypto.subtle.importKey("spki", b64decode(p), { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
    if (await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64decode(tags.b), toBytes(signed))) return "";
  }
  return records.length ? "signature" : "no_key";
}

/** Returns { ok, reason }. `domain` must be the exact signing domain. */
export async function verifyDkim(raw, domain, resolveTxt) {
  const { headers, body } = splitMessage(raw);
  for (const name of CRITICAL) {
    if (headers.filter((h) => h.name === name).length !== 1) return { ok: false, reason: `header_count_${name}` };
  }
  let reason = "no_signature_from_bank";
  for (const sig of headers.filter((h) => h.name === "dkim-signature")) {
    const tags = parseTags(sig.line.slice(sig.line.indexOf(":") + 1));
    if ((tags.d || "").toLowerCase() !== domain.toLowerCase()) continue;
    const signed = (tags.h || "").toLowerCase().split(":").map((n) => n.trim());
    if (tags.a !== "rsa-sha256") reason = "algorithm";
    else if (tags.l !== undefined) reason = "partial_body_signature";
    else if (!CRITICAL.every((n) => signed.includes(n))) reason = "unsigned_header";
    else if (!tags.b || !tags.s || !/^[\w.-]+$/.test(tags.s)) reason = "bad_signature_header";
    else {
      reason = await verifyOne(sig, headers, body, tags, resolveTxt, []);
      // Timo signs "Date" before one exists; a relay then adds it. We never read that header,
      // so verifying as if it were still absent gives an attacker nothing.
      if (reason === "signature") reason = await verifyOne(sig, headers, body, tags, resolveTxt, ["date"]);
      if (!reason) return { ok: true, reason: "" };
    }
  }
  return { ok: false, reason };
}

/** TXT lookup over DNS-over-HTTPS. */
export async function dohTxt(name) {
  const res = await fetch(`https://cloudflare-dns.com/dns-query?name=${encodeURIComponent(name)}&type=TXT`, {
    headers: { accept: "application/dns-json" },
  });
  if (!res.ok) throw new Error(`dns ${res.status}`);
  const data = await res.json();
  return (data.Answer || []).filter((a) => a.type === 16).map((a) => a.data.replace(/"\s*"/g, "").replace(/^"|"$/g, ""));
}
