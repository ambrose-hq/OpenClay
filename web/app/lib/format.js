export const show = (v) =>
  typeof v === "string" ? v : (JSON.stringify(v) ?? "—");
// A yes or no verdict, which the styles mark. Undefined for any other answer.
export const verdict = (column, value) =>
  column.kind === "reasoning" && typeof value === "boolean" ? value : undefined;
export function money(v) {
  if (v == null) return "Unknown";
  const n = Number(v);
  if (n > 0 && n < 0.0001) return "<$0.0001";
  return "$" + n.toLocaleString("en-US", { maximumFractionDigits: 4 });
}
