import { useState } from "react";
import api from "../lib/api";
import { nothingAdded } from "../lib/imports";
import { checkSize, parseSites, sitesCSV } from "../lib/lists";

export default function PasteList({ act, open }) {
  const [text, setText] = useState("");
  const [name, setName] = useState("Companies");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const pasted = parseSites(text);
          const csv_text = sitesCSV(pasted);
          checkSize(csv_text);
          const report = await api("/tables/import", {
            csv_text,
            mapping: { domain: "domain" },
            row_key_field: "domain",
            key_type: "domain",
            name,
          }).catch((e) => {
            throw new Error(nothingAdded(e.message, pasted));
          });
          // The rows are saved, so clear the form to stop a second import.
          setText("");
          await open({ ...report, pasted }, name);
        });
      }}
    >
      <h2>Paste websites</h2>
      <p>One per line, or separated by commas or spaces.</p>
      {/* A fieldset takes the full width, so the name goes below. */}
      <fieldset>
        <label>
          Websites
          <textarea
            rows={8}
            value={text}
            placeholder={"acme.com\nhttps://www.example.com"}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
      </fieldset>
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
      <button>Add websites</button>
    </form>
  );
}
