/** Fetch-based client for the Open Prospect v1 API. Supply the origin without /v1. */
export type Named = { id: number; name: string };
export type Column = Named & { version: string; spec: Record<string, unknown> };
export type Grid = { name: string; fields: string[]; run: Run | null; scenarios: (Named & {status:string})[]; columns: (Named & {hidden:boolean; kind:string; value_type:string; signals:Signal["kind"][]})[]; rows: {
  id: number; inputs: Record<string, string>; values: Record<string, unknown>; account_note: string | null; domain: string | null; outdated: number[]; tags: string[]; weak: number[]
}[] };
export type Run = { id: number; status: string; spent: string; total?: number; done?: number; failed?: number; skipped?: number; unsupported?: number;
  reason?: string | null; failures?: Record<string, number> };
export type LastTry = { run_id: number; status: string; reason: string | null };
export type Criterion = { name: string; formula?: string; prompt?: string; depends_on?: string[];
  params?: Record<string, number | string | boolean>; use_examples?: boolean };
export type Page = { limit?: number; offset?: number };
type Target = { field: string; column_id?: never } | { column_id: number; field?: never };
export type Filter = Target & {
  op: "eq" | "ne" | "contains" | "gt" | "gte" | "lt" | "lte" | "in" | "blank" | "filled" | "failed" | "weak" | "proven";
  value?: string | number | boolean | (string | number)[] | null;
};
export type Sort = Target & { direction?: "asc" | "desc"; numeric?: boolean };
export type Query = { filters?: Filter[]; sort?: Sort[] };
export type View = Named & { query: Query };
export type Selection = {
  first?: number; only?: "all" | "blank" | "failed"; run_if?: Filter[];
  row_ids?: number[]; column_ids?: number[]; max_age_days?: number; refresh_before?: string;
};
export type Estimate = { rough?: boolean; rows: number; cells: number; memory_hits: number; unpriced_cells: number; estimated_cost: string | null };
export type Limits = { budget: string; cell_budget: string };
export type Signal = { column_id: number; kind: "funding" | "hiring" | "news" | "job_change" | "new_hire" | "promotion" | "question" };
export type Schedule = Limits & { frequency: "daily" | "weekly"; column_ids?: number[]; alert_if?: string; signals?: Signal[] };
export type ScheduleInfo = Schedule & { next_run: string; test_mode: boolean };
export type Alert = {
  id: number; table_id: number; row_id: number; column_id: number; run_id: number;
  created_at: string; old: unknown; new: unknown; signal?: Signal["kind"];
  observed_at?: string; event_date?: string | null; source?: { url: string; provider: string; quote?: string };
};
export type Plan = {
  answer: "count" | "sum" | "average" | "min" | "max" | "list" | "read" | "missing" | "unclear";
  message?: string | null; [key: string]: unknown;
};
export type Question = { question: string; budget?: string; provider?: string; model?: string;
  earlier?: { question: string; plan: Plan }[] };
export type Answer = {
  plan: Plan; query: Query; total: number; matched: number; value: number | null;
  groups: Record<string,unknown>[]; rows: Record<string,unknown>[]; columns: string[]; text: string | null;
  read: number; gaps: {column: string; rows: number}[]; partial: string[]; weak: number; cost: string; test_mode: boolean;
};
export type CRMImport = { table_id: number; inserted: number; updated: number; next_cursor: string | null };
export type ColumnGroup = Named & { columns: string[]; fields: string[] };
export type Match = { field: string; match?: "text" | "domain" };
export type Merge = Match & { row_ids: number[]; keep_id: number };
export type MergePreview = {
  keep_id: number; remove_ids: number[]; inputs: Record<string,string>; tags: string[];
  conflicts: Record<string,{row_id:number; value:string}[]>;
  discarded_cells: {row_id:number; column_id:number}[]; approval: string;
};
export type Layout = Named & { hidden: boolean; position: number };

function params(values: Record<string,string | number | undefined>) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return query.size ? "?" + query : "";
}

function page({limit, offset}: Page) {
  return params({limit, offset});
}

export class OpenClay {
  constructor(private origin: string, private token: string, private send: typeof fetch = fetch) {}

  private async request<T>(path: string, body?: object, method = body === undefined ? "GET" : "POST"): Promise<T> {
    const response = await this.send(this.origin.replace(/\/+$/, "") + "/v1" + path, {
      method,
      headers: { Authorization: "Bearer " + this.token, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      redirect: "error",
    });
    if (!response.ok) {
      const result = await response.json().catch(() => null);
      throw new Error(result?.message || "HTTP " + response.status);
    }
    if (response.status === 204) return undefined as T;
    return response.json() as Promise<T>;
  }

  tables(options: Page = {}) { return this.request<Named[]>("/tables" + page(options)); }
  table(id: number, options: Page & {query?: Query; view_id?: number} = {}) {
    const {limit, offset, view_id, query} = options;
    return this.request<Grid>("/tables/" + id + params({limit, offset, view_id, query: JSON.stringify(query)}));
  }
  askTable(id: number, question: Question) {
    return this.request<Answer>(`/tables/${id}/ask`, question);
  }
  listViews(id: number, options: Page = {}) {
    return this.request<View[]>(`/tables/${id}/views` + page(options));
  }
  saveView(id: number, data: Omit<View, "id">, viewId?: number) {
    const path = `/tables/${id}/views`;
    return viewId === undefined ? this.request<View>(path, data)
      : this.request<View>(path + "/" + viewId, data, "PUT");
  }
  deleteView(id: number, viewId: number) {
    return this.request<void>(`/tables/${id}/views/${viewId}`, undefined, "DELETE");
  }
  estimateRun(id: number, selection: Selection = {}) {
    return this.request<Estimate>(`/tables/${id}/runs/estimate`, selection);
  }
  scheduleRefresh(id: number, schedule: Schedule) {
    return this.request<ScheduleInfo>(`/tables/${id}/schedule`, schedule, "PUT");
  }
  getSchedule(id: number) {
    return this.request<ScheduleInfo>(`/tables/${id}/schedule`);
  }
  cancelSchedule(id: number) {
    return this.request<void>(`/tables/${id}/schedule`, undefined, "DELETE");
  }
  listAlerts(id: number, {signal, limit, offset}: Page & {signal?: Signal["kind"]} = {}) {
    return this.request<Alert[]>(`/tables/${id}/alerts` + params({signal, limit, offset}));
  }
  async importCRM(provider: "hubspot" | "salesforce", data: {table_id?: number; name?: string; cursor?: string} = {}) {
    if (provider !== "hubspot" && provider !== "salesforce") throw new Error("Choose hubspot or salesforce");
    const path = "/tables/import/crm/" + provider;
    const result = await this.request<CRMImport>(path, data);
    const seen = new Set([data.cursor]);
    while (result.next_cursor) {
      const {table_id, next_cursor: cursor} = result;
      if (seen.has(cursor)) throw new Error("CRM returned a repeated cursor");
      seen.add(cursor);
      let batch: CRMImport;
      try {
        batch = await this.request<CRMImport>(path, {table_id, cursor});
      } catch (cause) {
        throw new Error(`Earlier batches saved. Retry with table_id=${table_id}.`, {cause});
      }
      if (batch.table_id !== table_id) throw new Error("CRM returned another table");
      result.inserted += batch.inserted;
      result.updated += batch.updated;
      result.next_cursor = batch.next_cursor;
    }
    return result;
  }
  listColumnGroups(options: Page = {}) {
    return this.request<ColumnGroup[]>("/column-groups" + page(options));
  }
  saveColumnGroup(id: number, data: {name: string; column_ids: number[]}) {
    return this.request<ColumnGroup>(`/tables/${id}/column-groups`, data);
  }
  installColumnGroup(id: number, groupId: number, mapping: Record<string,string> = {}) {
    return this.request<{columns: (Named & {kind: string})[]}>(`/tables/${id}/column-groups/${groupId}`, {mapping});
  }
  deleteColumnGroup(groupId: number) {
    return this.request<void>("/column-groups/" + groupId, undefined, "DELETE");
  }
  editRow(id: number, rowId: number, data: {inputs?: Record<string,string>; tags?: string[]}) {
    return this.request<{id: number; inputs: Record<string,string>; tags: string[]}>(`/tables/${id}/rows/${rowId}`, data, "PATCH");
  }
  findDuplicates(id: number, {field, match, limit, offset}: Match & Page) {
    return this.request<{key: string; row_ids: number[]}[]>(`/tables/${id}/rows/duplicates` + params({field, match, limit, offset}));
  }
  previewRowMerge(id: number, data: Merge) {
    return this.request<MergePreview>(`/tables/${id}/rows/merge/preview`, data);
  }
  mergeRows(id: number, data: Merge & {approval: string}) {
    return this.request<{keep_id: number; deleted: number}>(`/tables/${id}/rows/merge`, data);
  }
  deleteRows(id: number, rowIds: number[], confirm: true) {
    if (confirm !== true) throw new Error("Confirm the selected row IDs before deleting");
    return this.request<{deleted: number}>(`/tables/${id}/rows/delete`, {row_ids: rowIds});
  }
  updateColumn(id: number, columnId: number, changes: Partial<Omit<Layout, "id">>) {
    return this.request<Layout>(`/tables/${id}/columns/${columnId}`, changes, "PATCH");
  }
  columnDependencies(id: number, columnId: number) {
    return this.request<{columns: string[]; views: string[]; scheduled: boolean}>(`/tables/${id}/columns/${columnId}/dependencies`);
  }
  deleteColumn(id: number, columnId: number, confirm: string) {
    return this.request<void>(`/tables/${id}/columns/${columnId}` + params({confirm}), undefined, "DELETE");
  }
  createTable(data: {name: string; row_key_field: string; fields?: string[]; key_type?: "text" | "domain"}) {
    return this.request<{table_id: number}>("/tables", data);
  }
  importCSV(data: {csv_text: string; mapping: Record<string,string>; row_key_field: string; name?: string}) {
    return this.request<{table_id:number; inserted:number; invalid_rows:unknown[]; duplicate_lines:number[]}>("/tables/import", data);
  }
  research(id: number, data: {name: string; prompt: string; input_field: string; source?: string; waterfall?: string[]; checker?: boolean; answers?: {name: string; prompt: string; value_type?: string}[]}) {
    return this.request<Column>("/tables/" + id + "/research", data);
  }
  reasoning(id: number, data: Criterion) {
    return this.request<Column>("/tables/" + id + "/reasoning", data);
  }
  startRun(id: number, limits: Limits & Selection) {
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
  lastTry(id: number, row: number, column: number) {
    return this.request<LastTry | null>("/tables/" + id + "/cells/" + row + "/" + column + "/last-try");
  }
}
