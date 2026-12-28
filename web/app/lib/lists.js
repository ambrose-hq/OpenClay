const number = (n) => Number(n).toLocaleString("en-US");

// Close to the server's rule, which still checks every address: a host with a
// dot (www. alone does not count), whose last part has a letter, and an
// optional http:// and port.
const SITE =
  /^(https?:\/\/)?(?!www\.[^.\u3002\uff0e\uff61]+\.?([:/?#]|$))([\p{L}\p{M}\p{N}-]+[.\u3002\uff0e\uff61])+[\p{M}\p{N}-]*\p{L}[\p{L}\p{M}\p{N}-]*\.?(:\d*)?([/?#]|$)/iu;

export const isSite = (text) => SITE.test(text);

// Pages about a company that are not its own website.
export const PROFILE =
  /^(https?:\/\/)?([\w-]+\.)*(linkedin|crunchbase|twitter|x|facebook|instagram|youtube|tiktok|github|glassdoor|pitchbook|clearbit|google)\.com([/?#]|$)/i;

/** Throws a message to show when text is more than the server can take. */
export function checkSize(text) {
  if (
    text.length > 10_000_000 ||
    // It is sent as JSON, where accents and line breaks take more room.
    new Blob([JSON.stringify(text)]).size > 10_480_000
  )
    throw new Error("This is too big for one import. Split it into parts.");
}

/** The websites in a paste, as typed. Throws a message to show when there are none. */
export function parseSites(text) {
  const sites = text.split(/[\s,]+/).filter(Boolean);
  if (!sites.length) throw new Error("Paste at least one website address.");
  if (!sites.some(isSite))
    throw new Error(
      "None of this looks like a website address. Write them like acme.com.",
    );
  return sites;
}

/** One site per line, so line 2 of the file is the first site. */
export const sitesCSV = (sites) =>
  [
    "domain",
    ...sites.map((site) => `"${site.replaceAll('"', '""')}"`),
    "",
  ].join("\n");

const CLAY = [
  [
    /^Unexpected number of fields at CSV line (\d+)$/,
    (line) =>
      `Line ${line} has more or fewer values than there are headers. Fix that line, or export it from Clay again.`,
  ],
  [
    /^Invalid row key at CSV line (\d+)$/,
    (line, field) =>
      `Line ${line} has no value for “${field}”, or a very long one. Fix that line, choose another field, or keep every row.`,
  ],
  [
    /^Invalid or oversized field at CSV line (\d+)$/,
    (line) =>
      `The file cannot be read at line ${line}. Look for a missing or extra quote mark there or above it, or a very long value.`,
  ],
  [
    /^Choose a named UTF-8 export/,
    () =>
      "This does not look like a CSV file. Save it as CSV UTF-8 and try again.",
  ],
  [
    /^Choose 1 to 256 columns/,
    () =>
      "This file has too many columns, or a very long header. The limits are 256 columns and 512 characters.",
  ],
  [
    /^Export at least one data row$/,
    () => "This file has headers but no rows.",
  ],
];

/** Says in plain words why the server refused a Clay export. */
export function clayError(message, field) {
  for (const [pattern, say] of CLAY) {
    const found = message.match(pattern);
    if (found) return say(found[1] && number(found[1]), field);
  }
  return message;
}

/** Says which lines an import will skip because their value came up before. */
export function repeats(lines, field) {
  if (!lines.length) return "";
  if (lines.length === 1)
    return `Line ${number(lines[0])} repeats a “${field}” from above, so it will be skipped.`;
  const shown = lines.length > 11 ? lines.slice(0, 10) : lines.slice(0, -1);
  const last =
    lines.length > 11
      ? `${number(lines.length - 10)} more`
      : number(lines.at(-1));
  return `Lines ${shown.map(number).join(", ")} and ${last} repeat a “${field}” from above, so they will be skipped.`;
}
