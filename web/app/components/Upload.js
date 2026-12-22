import { useState } from "react";
import api from "../lib/api";

export default function Upload({ act, open }) {
  const [csv, setCSV] = useState("");
  const [headers, setHeaders] = useState([]);
  async function choose(file) {
    if (!file) return;
    setHeaders([]);
    const csv_text = await file.text();
    setHeaders(await api("/csv/headers", { csv_text }));
    setCSV(csv_text);
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const mapping = Object.fromEntries(
          headers.map((h, i) => [h, form.get("f" + i)]).filter(([, v]) => v),
        );
        act(async () =>
          open(
            (
              await api("/tables/import", {
                csv_text: csv,
                name: form.get("name"),
                mapping,
                row_key_field: mapping[form.get("key")] || "",
                key_type: form.get("kind"),
              })
            ).table_id,
          ),
        );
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
            Table name
            <input required name="name" defaultValue="Companies" />
          </label>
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
          <label>
            Key type
            <select name="kind">
              <option>domain</option>
              <option>text</option>
            </select>
          </label>
          <p>Map each header to a field. Clear it to skip.</p>
          {headers.map((h, i) => (
            <label key={i}>
              {h}
              <input
                name={"f" + i}
                defaultValue={h.trim().toLowerCase().replace(/\W+/g, "_")}
              />
            </label>
          ))}
          <button>Import rows</button>
        </>
      )}
    </form>
  );
}
