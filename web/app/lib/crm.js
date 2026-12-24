export const CRMS = { hubspot: "HubSpot", salesforce: "Salesforce" };

/** A table that came from this CRM can be brought up to date instead of copied. */
export const cameFrom = (table, provider) =>
  Boolean(table?.fields.includes(provider + "_id"));

/**
 * Read every company, a few thousand at a time. `state` remembers how far this
 * got, so trying again after a failure carries on instead of starting over.
 */
export async function importAll(send, provider, state, start, progress) {
  state.table_id ??= start.table_id;
  do {
    const part = await send(`/v1/tables/import/crm/${provider}`, {
      ...(state.table_id ? { table_id: state.table_id } : { name: start.name }),
      ...(state.cursor && { cursor: state.cursor }),
    });
    state.table_id = part.table_id;
    state.cursor = part.next_cursor;
    state.inserted = (state.inserted || 0) + part.inserted;
    state.updated = (state.updated || 0) + part.updated;
    progress(state.inserted + state.updated);
  } while (state.cursor);
  return {
    table_id: state.table_id,
    inserted: state.inserted,
    updated: state.updated,
    duplicate_lines: [],
    invalid_rows: [],
  };
}
