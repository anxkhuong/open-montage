// Timo "balance changed" e-mail. The bank's own sentence always precedes the customer's
// memo, so the first match cannot be produced by what a payer types.
const SENTENCE =
  /Tài khoản (.{1,60}?) vừa (tăng|giảm) ([\d.]+) VND vào (\d{2})\/(\d{2})\/(\d{4}) (\d{2}):(\d{2})\. ?Số dư hiện tại: (-?[\d.]+) VND\. ?Mô tả: ?/;

const money = (s) => Number(s.replace(/\./g, ""));
const plain = (s) => s.normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/gi, "d").toUpperCase();

/** Returns the transaction, or null when the text is not a balance notification. */
export function parseTimo(text, ownerName) {
  const m = SENTENCE.exec(text);
  if (!m) return null;
  const greeting = plain(text.slice(0, m.index));
  const rest = text.slice(m.index + m[0].length);
  const end = rest.lastIndexOf("Cảm ơn Quý khách");
  if (end < 0) return null;
  const [, , verb, amount, d, mo, y, h, mi, balance] = m;
  return {
    direction: verb === "tăng" ? "in" : "out",
    amount: money(amount),
    balance: money(balance),
    occurredAt: Date.parse(`${y}-${mo}-${d}T${h}:${mi}:00+07:00`) / 1000,
    memo: rest.slice(0, end).trim().replace(/\.$/, "").slice(0, 300),
    ownerOk: greeting.includes(`${plain(ownerName.trim())} THAN MEN`),
  };
}

export async function eventId(tx) {
  // The bank appends its own FT reference last; time, amount and balance make the key unique
  // even when there is none, or when a payer types a fake one.
  const ft = (tx.memo.toUpperCase().match(/FT\d{11,}/g) || []).pop() || "NOFT";
  const seed = [tx.direction, tx.amount, tx.balance, tx.occurredAt].join("|");
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(seed));
  return `${ft}-${[...new Uint8Array(hash).slice(0, 8)].map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

// The same shape as the website's wallet.new_code(): no 0/O/1/I/L, at least one digit.
const CODE_BODY = "(?=[A-HJKMNP-Z]{0,5}[2-9])[2-9A-HJKMNP-Z]{6}";

/** Order code anywhere in the memo; banks add words and drop spaces. */
export function findOrder(memo, sites) {
  const text = plain(memo);
  // A code standing alone wins; otherwise look again with spaces and punctuation removed.
  for (const candidates of [text.split(/[^A-Z0-9]+/), [text.replace(/[^A-Z0-9]/g, "")]]) {
    for (const site of sites) {
      const m = candidates.join(" ").match(new RegExp(`${site.prefix}${CODE_BODY}`));
      if (m) return { site: site.id, code: m[0] };
    }
  }
  return { site: sites.find((s) => s.default)?.id || "", code: "" };
}
