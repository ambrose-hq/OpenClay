import { useRef, useState } from "react";
import api from "../lib/api";
import { checkFile } from "../lib/imports";
import { checkSize, clayError, repeats } from "../lib/lists";

export default function ClayImport({ act, open, clearError }) {
  const form = useRef();
  const [csv, setCSV] = useState("");
  const [fields, setFields] = useState([]);
  // Empty keeps every row. Otherwise the first row for each value is kept.
  const [key, setKey] = useState("");
  const [preview, setPreview] = useState(null);
  const [name, setName] = useState("Clay export");
  const [problem, setProblem] = useState("");
  const [checking, setChecking] = useState(false);
  const latest = useRef(0);

  async function send(path, csv_text, key_field, more) {
    try {
      return await api("/v1/import/clay" + path, {
        csv_text,
        ...(key_field && { key_field }),
        ...more,
      });
    } catch (e) {
      throw new Error(clayError(e.message, key_field));
    }
  }
  function clear() {
    // A slower answer to an earlier check no longer counts.
    latest.current++;
    clearError();
    setPreview(null);
    setProblem("");
    setChecking(false);
  }
  // Not through act(), which switches the form off and would lose keyboard focus.
  async function check(field, read) {
    clear();
    const turn = latest.current;
    setKey(field);
    setChecking(true);
    try {
      const text = await read();
      const found = await send("/preview", text, field);
      if (turn !== latest.current) return;
      setCSV(text);
      // The server adds a row number of its own. It is not a field to choose.
      if (!field)
        setFields(found.fields.filter((f) => f !== found.row_key_field));
      setPreview(found);
    } catch (e) {
      if (turn !== latest.current) return;
      setProblem(e.message);
      setChecking(false);
      return e;
    }
    setChecking(false);
  }
  async function choose(input) {
    setFields([]);
    const [file] = input.files;
    if (!file) return clear();
    const failed = await check("", async () => {
      const text = await file.text();
      checkSize(text);
      checkFile(text);
      return text;
    });
    // Lets the same file be chosen again once it is fixed.
    if (failed) input.value = "";
  }
  const pick = (field) => check(field, () => csv);
  return (
    <form
      ref={form}
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const report = await send("", csv, key, { name });
          // The rows are saved, so clear the form to stop a second import.
          form.current?.reset();
          clear();
          setFields([]);
          await open({ ...report, invalid_rows: [] }, name);
        });
      }}
    >
      <h2>Bring a Clay export</h2>
      <p>
        In Clay, download your table as a CSV. Its values arrive as plain text.
        Clay's formulas and automations do not come across.
      </p>
      <label>
        Clay CSV file
        <input
          type="file"
          accept=".csv"
          // Browsers ignore choosing the same file twice, even once it is fixed.
          onClick={(e) => {
            if (problem) e.target.value = "";
          }}
          onChange={(e) => choose(e.target)}
        />
      </label>
      {!!fields.length && (
        <>
          <fieldset>
            <legend>Which rows do you want?</legend>
            <label>
              <input
                type="radio"
                name="rows"
                checked={!key}
                onChange={() => pick("")}
              />
              Every row. One company can have several people.
            </label>
            <label>
              <input
                type="radio"
                name="rows"
                checked={!!key}
                onChange={() =>
                  pick(
                    fields.find((f) => /domain|site|url/i.test(f)) || fields[0],
                  )
                }
              />
              One row for each value of a field. The first row is kept.
            </label>
          </fieldset>
          {key && (
            <label>
              Field
              <select value={key} onChange={(e) => pick(e.target.value)}>
                {fields.map((f) => (
                  <option key={f} value={f}>
                    {f}
                  </option>
                ))}
              </select>
            </label>
          )}
        </>
      )}
      {problem && <p role="alert">{problem}</p>}
      <p role="status">
        {checking && "Checking the file…"}
        {preview && (
          <>
            {preview.rows.toLocaleString("en-US")}{" "}
            {preview.rows === 1 ? "row" : "rows"} in this file.{" "}
            {repeats(preview.duplicate_lines, key)} Fields:{" "}
            {preview.fields.map((f) => `“${f}”`).join(", ")}.
            {!key && ` “${preview.row_key_field}” is added to number the rows.`}
          </>
        )}
      </p>
      {preview && (
        <>
          <label>
            Table name
            <input
              required
              maxLength={200}
              pattern=".*\S.*"
              title="Enter a name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <button>Import rows</button>
        </>
      )}
    </form>
  );
}
