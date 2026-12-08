export const money = (v: number | null | undefined, currency = "USD") =>
  v === null || v === undefined ? "–" : new Intl.NumberFormat("en-AU", { style: "currency", currency,
    minimumFractionDigits: 2, maximumFractionDigits: v !== 0 && Math.abs(v) < 0.01 ? 4 : 2 }).format(v);
export const num = (v: number, digits = 0) => {
  const min = 10 ** -digits;   // a small non-zero quantity reads "< 0.01", never "0"
  if (v > 0 && v < min) return `< ${new Intl.NumberFormat("en-AU", { maximumFractionDigits: digits }).format(min)}`;
  return new Intl.NumberFormat("en-AU", { maximumFractionDigits: digits }).format(v);
};
export const compact = (v: number) => new Intl.NumberFormat("en-AU", { notation: "compact", maximumFractionDigits: 1 }).format(v);
export const when = (iso: string) => new Date(iso).toLocaleString("en-AU", { dateStyle: "medium", timeStyle: "short" });
export const day = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-AU", { day: "numeric", month: "short", timeZone: "UTC" });
