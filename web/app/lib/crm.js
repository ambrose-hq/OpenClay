import { heading } from "./format.js";

export const CRMS = {
  hubspot: "HubSpot",
  salesforce: "Salesforce",
  pipedrive: "Pipedrive",
  attio: "Attio",
};

/** What each CRM calls the place an answer goes, and where to find its name. */
export const PLACES = {
  hubspot: {
    place: "property",
    help: "Use a property’s internal name, from Settings, then Properties.",
  },
  salesforce: {
    place: "field",
    help: "Use an Account field’s API name, from Object Manager. Your own fields end in __c.",
  },
  pipedrive: {
    place: "field",
    help: "Use an organization field’s API key, from Company settings, then Data fields. It has 40 characters. The names name, website and employee_count work too.",
  },
  attio: {
    place: "attribute",
    help: "Use a company attribute’s slug, from the Companies object’s settings.",
  },
};

/** These find a company by the ID it was imported with, not by its website. */
export const needsId = (provider) => ["pipedrive", "attio"].includes(provider);

/** A likely name for a column's place in the CRM. Pipedrive makes up its own. */
export function suggest(provider, name) {
  if (provider === "pipedrive") return "";
  const words = name
    .replace(/[^A-Za-z0-9]+/g, "_")
    .replace(/^[^A-Za-z]+|_+$/g, "");
  if (!words) return "";
  return provider === "salesforce" ? words + "__c" : words.toLowerCase();
}

/**
 * Where a column goes until someone chooses: the CRM's field with the same name,
 * or else a new property in HubSpot, the only one that can make them here.
 */
export function placeFor(provider, name, fields) {
  const likely = suggest(provider, name);
  if (!fields) return likely;
  const same = fields.find(
    (f) =>
      f.key === likely || f.label.toLowerCase() === heading(name).toLowerCase(),
  );
  return same?.key || (provider === "hubspot" ? likely : "");
}

/** Turn the form into the request the server expects, or say what is missing. */
export function buildPush(provider, { chosen, places, only, site }, fields) {
  const mapping = {};
  for (const name of chosen) {
    const place = (places[name] ?? placeFor(provider, name, fields)).trim();
    if (!place)
      throw new Error(
        `Choose the ${CRMS[provider]} ${PLACES[provider].place} for ${heading(name)}.`,
      );
    if (Object.values(mapping).includes(place))
      throw new Error(`Two columns cannot both go to ${place}.`);
    mapping[name] = place;
  }
  if (!chosen.length) throw new Error("Choose at least one column to send.");
  return {
    mapping,
    ...(only && { only }),
    ...(!needsId(provider) && { domain_field: site }),
    ...(provider === "hubspot" && { create_properties: true }),
  };
}

/** Send every part. Pipedrive and Attio take a large table a piece at a time. */
export async function pushAll(send, path, body, progress) {
  const sum = { updated: 0, created: 0, left_out: 0, failed: [] };
  let cursor;
  do {
    let part;
    try {
      part = await send(path, { ...body, ...(cursor && { cursor }) });
    } catch (e) {
      if (sum.updated)
        e.message += ` ${companies(sum.updated)} updated before it stopped.`;
      throw e;
    }
    if (part.test_mode) return part;
    sum.updated += part.updated;
    sum.created += part.created;
    sum.left_out += part.left_out;
    sum.failed.push(...(part.failed || []));
    cursor = part.next_cursor;
    progress(sum.updated + sum.created);
  } while (cursor);
  return sum;
}

const companies = (n) =>
  `${n.toLocaleString("en-US")} ${n === 1 ? "company" : "companies"}`;

/** Say what a push did. */
export function pushed(provider, result) {
  const label = CRMS[provider];
  if (result.test_mode)
    return `Test mode is on, so nothing was sent to ${label}.`;
  const failed = result.failed?.length;
  return [
    `${companies(result.updated)} updated in ${label}`,
    result.created && `, ${companies(result.created)} added`,
    ".",
    failed && ` ${label} refused ${companies(failed)}.`,
    result.left_out &&
      ` ${companies(result.left_out)} left out, because the proof was not accepted.`,
  ]
    .filter(Boolean)
    .join("");
}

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
