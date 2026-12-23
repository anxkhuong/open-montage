/** Sizes for people: MB below 1 GB, GB above. */
export function formatBytes(bytes) {
  const mb = Number(bytes || 0) / (1024 * 1024);
  const [value, unit] = mb >= 1024 ? [mb / 1024, "GB"] : [mb, "MB"];
  return `${value.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${unit}`;
}
