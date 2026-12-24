import { useState } from "react";
import ClayImport from "./ClayImport";
import CrmImport from "./CrmImport";
import PasteList from "./PasteList";
import Upload from "./Upload";

export default function StartList({
  act,
  table,
  tableId,
  imported,
  clearError,
  account,
}) {
  const [way, setWay] = useState("Upload a CSV");
  // The rows are saved by now, so say so if only opening the table fails.
  async function open(report, name) {
    try {
      await imported(report);
    } catch {
      throw new Error(
        `Your rows were imported, but the table did not open. Reload the page and pick “${name}”.`,
      );
    }
  }
  const ways = {
    "Upload a CSV": (
      <Upload act={act} table={table} tableId={tableId} imported={imported} />
    ),
    "Google Sheets": (
      <Upload
        sheet
        act={act}
        table={table}
        tableId={tableId}
        imported={imported}
      />
    ),
    "Bring a Clay export": (
      <ClayImport act={act} open={open} clearError={clearError} />
    ),
    "Paste websites": <PasteList act={act} open={open} />,
    "HubSpot or Salesforce": (
      <CrmImport
        act={act}
        table={table}
        tableId={tableId}
        open={open}
        account={account}
      />
    ),
  };
  return (
    <section>
      {/* Enter on a choice would otherwise submit this form and reload the page. */}
      <form onSubmit={(e) => e.preventDefault()}>
        <h2>Start a list</h2>
        <p>
          Bring in the companies you want to research. Nothing runs until you
          start it.
        </p>
        <fieldset>
          <legend>How do you want to start?</legend>
          {Object.keys(ways).map((name) => (
            <label key={name}>
              <input
                type="radio"
                name="way"
                checked={name === way}
                onChange={() => {
                  setWay(name);
                  // An error from one form says nothing about the next.
                  clearError();
                }}
              />
              {name}
            </label>
          ))}
        </fieldset>
      </form>
      {/* Hidden, not removed, so switching keeps what was entered. */}
      {Object.entries(ways).map(([name, form]) => (
        <div key={name} hidden={name !== way}>
          {form}
        </div>
      ))}
    </section>
  );
}
