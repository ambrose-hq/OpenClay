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

/** Turn the form into the request the server expects, or say what is missing. */
export function buildPush(provider, { chosen, places, only, site, create }) {
  const mapping = {};
  for (const name of chosen) {
    const place = (places[name] ?? suggest(provider, name)).trim();
    if (!place)
      throw new Error(
        `Write the ${CRMS[provider]} ${PLACES[provider].place} for ${heading(name)}.`,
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
    ...(provider === "hubspot" && create && { create_properties: true }),
  };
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
