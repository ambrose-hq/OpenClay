import { useState } from "react";
import api from "../lib/api";
import { checkFile, importError, sameFields } from "../lib/imports";

export default function Upload({ act, table, tableId, imported }) {
  const [csv, setCSV] = useState("");
  const [headers, setHeaders] = useState([]);
  const [fields, setFields] = useState([]);
  const [destination, setDestination] = useState("");
  const [name, setName] = useState("Companies");
  const [kind, setKind] = useState("domain");
  const matches = sameFields(table?.fields, fields.filter(Boolean));
  const adding = matches && destination === "add";
  async function choose(file) {
    setHeaders([]);
    setDestination("");
    setName("Companies");
    setKind("domain");
    if (!file) return;
    const csv_text = await file.text();
    checkFile(csv_text);
    const names = await api("/csv/headers", { csv_text });
    setFields(names.map((h) => h.trim().toLowerCase().replace(/\W+/g, "_")));
    setHeaders(names);
    setCSV(csv_text);
  }
  async function send(form) {
    const mapping = Object.fromEntries(
      headers.map((h, i) => [h, fields[i]]).filter(([, v]) => v),
    );
    const body = {
      csv_text: csv,
      mapping,
      row_key_field: mapping[form.get("key")] || "",
    };
    if (!adding)
      return api("/tables/import", { ...body, name, key_type: kind });
    try {
      return await api("/tables/" + tableId + "/import", body);
    } catch (e) {
      throw new Error(importError(e.message, table.name));
    }
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        act(async () => {
          const report = await send(form);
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
      <h2>Import CSV</h2>
      <label>
        CSV file
        <input
          type="file"
          required
          accept=".csv"
          onChange={(e) => act(() => choose(e.target.files[0]))}
        />
      </label>
      {!!headers.length && (
        <>
          <label>
            Row key
            <select
              name="key"
              defaultValue={headers.find((h) => /domain|site/i.test(h))}
            >
              {headers.map((h) => (
                <option key={h}>{h}</option>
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
            <fieldset style={{ flexBasis: "100%" }}>
              <legend>
                This file has the same fields as “{table.name}”. Where should
                the rows go?
              </legend>
              <label style={{ flexWrap: "nowrap" }}>
                <input
                  type="radio"
                  name="destination"
                  required
                  checked={adding}
                  onChange={() => setDestination("add")}
                />
                Add to “{table.name}”. Rows already in it stay as they are.
              </label>
              <label style={{ flexWrap: "nowrap" }}>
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
