/** Fetch-based client for the Open Prospect v1 API. Supply the origin without /v1. */
export type Named = { id: number; name: string };
export type Column = Named & { version: string; spec: Record<string, unknown> };
export type Grid = { name: string; fields: string[]; columns: Named[]; rows: {
  id: number; inputs: Record<string, string>; values: Record<string, unknown>; account_note: string | null; domain: string | null; outdated: number[]
}[] };
export type Run = { id: number; status: string; spent: string };
export type Criterion = { name: string; formula?: string; prompt?: string; depends_on?: string[];
  params?: Record<string, number | string | boolean>; use_examples?: boolean };
type Page = { limit?: number; offset?: number };
function page({limit, offset}: Page) {
  const query = new URLSearchParams();
  if (limit !== undefined) query.set("limit", String(limit));
  if (offset !== undefined) query.set("offset", String(offset));
  return query.size ? "?" + query : "";
}

export class OpenClay {
  constructor(private origin: string, private token: string, private send: typeof fetch = fetch) {}

  private async request<T>(path: string, body?: object): Promise<T> {
    const response = await this.send(this.origin.replace(/\/+$/, "") + "/v1" + path, {
      method: body === undefined ? "GET" : "POST",
      headers: { Authorization: "Bearer " + this.token, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      redirect: "error",
    });
    if (!response.ok) {
      const result = await response.json().catch(() => null);
      throw new Error(result?.message || "HTTP " + response.status);
    }
    return response.json() as Promise<T>;
  }

  tables(options: Page = {}) { return this.request<Named[]>("/tables" + page(options)); }
  table(id: number, options: Page = {}) { return this.request<Grid>("/tables/" + id + page(options)); }
  createTable(data: {name: string; row_key_field: string; fields?: string[]; key_type?: "text" | "domain"}) {
    return this.request<{table_id: number}>("/tables", data);
  }
  importCSV(data: {csv_text: string; mapping: Record<string,string>; row_key_field: string; name?: string}) {
    return this.request<{table_id:number; inserted:number; invalid_rows:unknown[]; duplicate_lines:number[]}>("/tables/import", data);
  }
  research(id: number, data: {name: string; prompt: string; input_field: string; source?: string; waterfall?: string[]; checker?: boolean}) {
    return this.request<Column>("/tables/" + id + "/research", data);
  }
  reasoning(id: number, data: Criterion) {
    return this.request<Column>("/tables/" + id + "/reasoning", data);
  }
  startRun(id: number, limits: {budget: string; cell_budget: string; row_ids?: number[]; column_ids?: number[]}) {
    return this.request<Run>("/tables/" + id + "/runs", limits);
  }
  run(id: number) { return this.request<Run>("/runs/" + id); }
  simulate(id: number, draft: {name: string; criterion: Criterion; target_count?: number; budget?: string}) {
    return this.request<Named & {summary: Record<string,unknown>; rows: unknown[]}>("/tables/" + id + "/simulate", draft);
  }
  history(id: number, row: number, column: number, options: Page = {}) {
    return this.request<{id:number; current:boolean; value:unknown; evidence:unknown[]; change:unknown}[]>(
      "/tables/" + id + "/cells/" + row + "/" + column + page(options));
  }
}
