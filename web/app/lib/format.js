export const show = (v) => (typeof v === "string" ? v : (JSON.stringify(v) ?? "—"));
export const money = (v) => (v == null ? "Unknown" : "$" + Number(v));
