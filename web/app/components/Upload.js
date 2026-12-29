import { useState } from "react";
import api from "../lib/api";
import {
  checkFile,
  importError,
  keyType,
  nothingAdded,
  sameFields,
  unreadable,
} from "../lib/imports";

// `sheet` asks for a link to a Google Sheet in place of a file.
export default function Upload({ act, table, tableId, imported, sheet }) {
  const what = sheet ? "sheet" : "file";
  const [csv, setCSV] = useState("");
  const [headers, setHeaders] = useState([]);
  const [fields, setFields] = useState([]);
  const [destination, setDestination] = useState("");
  const [name, setName] = useState("Companies");
  const [key, setKey] = useState("");
  const [kind, setKind] = useState("domain");
  const [odd, setOdd] = useState("");
  const matches = sameFields(table?.fields, fields.filter(Boolean));
  const adding = matches && destination === "add";
  async function choose(read) {
    setHeaders([]);
    setDestination("");
    setName("Companies");
    if (!read) return;
    const csv_text = await read();
    checkFile(csv_text, what);
    const names = await api("/csv/headers", { csv_text });
    setFields(names.map((h) => h.trim().toLowerCase().replace(/\W+/g, "_")));
    setHeaders(names);
    setCSV(csv_text);
    setOdd(unreadable(csv_text));
    pick(
      names.find((h) => /domain|site/i.test(h)) ?? names[0],
      names,
      csv_text,
    );
  }
  function pick(name, names = headers, text = csv) {
    setKey(name);
    setKind(keyType(names, name, text));
  }
  async function send() {
    const mapping = Object.fromEntries(
      headers.map((h, i) => [h, fields[i]]).filter(([, v]) => v),
    );
    const body = {
      csv_text: csv,
      mapping,
      row_key_field: mapping[key] || "",
    };
    try {
      return adding
        ? await api("/tables/" + tableId + "/import", body)
        : await api("/tables/import", { ...body, name, key_type: kind });
    } catch (e) {
      throw new Error(
        adding ? importError(e.message, table.name) : nothingAdded(e.message),
      );
    }
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        if (!headers.length)
          return act(() =>
            choose(async () => {
              const link = form.get("link");
              return (await api("/v1/sheets/read", { link })).csv_text;
            }),
          );
        act(async () => {
          const report = await send();
          try {
            await imported(report);
          } catch {
            // The rows are saved, so clear the form to stop a second import.
            setHeaders([]);
            throw new Error(
              `Your rows were imported, but the table did not open. Reload the page and pick “${adding ? table.name : name}”.`,
            );
          }
        });
      }}
    >
      <h2>{sheet ? "Import a Google Sheet" : "Import CSV"}</h2>
      {sheet ? (
        <>
          <label>
            Link to the sheet
            <input
              type="url"
              name="link"
              required
              placeholder="https://docs.google.com/spreadsheets/d/…"
              onChange={() => setHeaders([])}
            />
          </label>
          <p>
            In Google Sheets choose Share and set General access to “Anyone with
            the link”. You can set it back after the import. To pick a tab, open
            it and copy the link from your browser.
          </p>
          {!headers.length && <button>Read the sheet</button>}
        </>
      ) : (
        <label>
          CSV file
          <input
            type="file"
            required
            accept=".csv"
            onChange={(e) => {
              const [file] = e.target.files;
              act(() => choose(file && (() => file.text())));
            }}
          />
        </label>
      )}
      {!!headers.length && (
        <>
          {odd && (
            <p className="notice" role="status">
              Some letters in this {what} cannot be read, such as “{odd}”.
              {!sheet &&
                " To fix them, save it as CSV UTF-8 and choose it again."}
            </p>
          )}
          <label>
            Row key
            <select value={key} onChange={(e) => pick(e.target.value)}>
              {headers.map((h) => (
                <option key={h} value={h}>
                  {h}
                </option>
              ))}
            </select>
          </label>
          {!adding && (
            <label>
              Key type
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                <option>domain</option>
                <option>text</option>
              </select>
            </label>
          )}
          <p>Map each header to a field. Clear it to skip.</p>
          {headers.map((h, i) => (
            <label key={i}>
              {h}
              <input
                value={fields[i]}
                onChange={(e) => {
                  setFields(
                    fields.map((f, j) => (j === i ? e.target.value : f)),
                  );
                  setDestination("");
                }}
              />
            </label>
          ))}
          {matches && (
            <fieldset>
              <legend>
                This {what} has the same fields as “{table.name}”. Where should
                the rows go?
              </legend>
              <label>
                <input
                  type="radio"
                  name="destination"
                  required
                  checked={adding}
                  onChange={() => setDestination("add")}
                />
                Add to “{table.name}”. Rows already in it stay as they are.
              </label>
              <label>
                <input
                  type="radio"
                  name="destination"
                  required
                  checked={destination === "new"}
                  onChange={() => setDestination("new")}
                />
                Make a new table
              </label>
            </fieldset>
          )}
          {(!matches || destination === "new") && (
            <label>
              Table name
              <input
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
          )}
          <button>Import rows</button>
        </>
      )}
    </form>
  );
}
