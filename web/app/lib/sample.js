import api from "./api.js";

export async function openSample(open) {
  const { table_id } = await api("/v1/tables/sample", {});
  return open(table_id);
}

export function researchDate(day) {
  return new Intl.DateTimeFormat("en", {
    dateStyle: "long",
    timeZone: "UTC",
  }).format(new Date(day));
}

// Give the first preview a working threshold from this snapshot's own values.
export function sampleRule(table) {
  if (!table.sample_researched_on) return "";
  const facts = table.columns.filter((col) => col.kind === "research");
  for (const col of facts) {
    if (col.value_type !== "number") continue;
    const values = table.rows
      .map((row) => row.values[col.id])
      .filter(Number.isFinite)
      .sort((a, b) => a - b);
    if (values.length)
      return `${col.name} >= ${values[Math.floor(values.length / 2)]}`;
  }
  return facts.find((col) => col.value_type === "bool")?.name || "";
}
