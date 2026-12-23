/** @name tags in shot prompts. Vietnamese names contain spaces, so known names are tried first. */
const esc = (s) => String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Regex with one capture group: the whole "@name[-variant]" token. */
export function refTagPattern(names = []) {
  const known = [...names].filter(Boolean).sort((a, b) => b.length - a.length).map(esc);
  const plain = "[^\\s@,，。；;（）().:!?]+";
  const head = known.length ? `(?:(?:${known.join("|")})(?![\\p{L}\\p{N}_])|${plain})` : plain;
  return new RegExp(`(@${head}(?:-[^\\s@,，。；;（）().:!?]+)?)`, "gu");
}

export function parseRefNames(prompt = "", names = []) {
  return [...String(prompt).matchAll(refTagPattern(names))].map((m) => m[1].slice(1).split("-")[0]);
}
