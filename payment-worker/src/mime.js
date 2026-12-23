// Just enough MIME to read the text of a bank notification.
import { headerValue, splitMessage, toBytes } from "./dkim.js";

function decodeBody(body, encoding) {
  const e = encoding.toLowerCase();
  if (e === "quoted-printable") {
    return toBytes(body.replace(/=\r\n/g, "").replace(/=([0-9A-Fa-f]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16))));
  }
  if (e === "base64") return toBytes(atob(body.replace(/\s+/g, "")));
  return toBytes(body);
}

const ENTITIES = { nbsp: " ", amp: "&", lt: "<", gt: ">", quot: '"' };

function htmlToText(html) {
  return html
    .replace(/<(style|script|title)[\s\S]*?<\/\1>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&#(x?)([0-9a-f]+);/gi, (_, x, n) => String.fromCodePoint(parseInt(n, x ? 16 : 10)))
    .replace(/&([a-z]+);/gi, (m, n) => ENTITIES[n.toLowerCase()] ?? m);
}

/** Plain text of the first HTML (or plain) part, NFC, single spaces. */
export function messageText(raw) {
  const walk = (entity, depth) => {
    const { headers, body } = splitMessage(entity);
    const type = headerValue(headers, "content-type") || "text/plain";
    const boundary = /boundary="?([^";]+)"?/i.exec(type)?.[1];
    if (/^multipart\//i.test(type) && boundary && depth < 4) {
      const parts = body.split(`--${boundary}`).slice(1).filter((p) => !p.startsWith("--"));
      const found = parts.map((p) => walk(p.replace(/^\r\n/, ""), depth + 1)).filter(Boolean);
      return found.find((f) => f.html) || found[0] || null;
    }
    const html = /^text\/html/i.test(type);
    if (!html && !/^text\/plain/i.test(type)) return null;
    const charset = /charset="?([\w-]+)"?/i.exec(type)?.[1] || "utf-8";
    const text = new TextDecoder(charset).decode(decodeBody(body, headerValue(headers, "content-transfer-encoding")));
    return { html, text: html ? htmlToText(text) : text };
  };
  return (walk(raw, 0)?.text || "").normalize("NFC").replace(/\s+/g, " ").trim();
}

export function addressList(value) {
  return (value.match(/[^\s<>,;"']+@[^\s<>,;"']+/g) || []).map((a) => a.toLowerCase());
}
