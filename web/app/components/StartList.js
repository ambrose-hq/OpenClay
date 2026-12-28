import { useState } from "react";
import Choose from "./Choose";
import ClayImport from "./ClayImport";
import CrmImport from "./CrmImport";
import PasteList from "./PasteList";
import { Goal } from "./Plan";
import { SampleInvite } from "./Sample";
import Upload from "./Upload";

const ABOUT = {
  "Upload a CSV": "A file from a spreadsheet or another tool.",
  "Google Sheets": "Reads a sheet from its share link.",
  "Bring a Clay export": "Your Clay table, with the answers already in it.",
  "Paste websites": "A list of website addresses is enough.",
  "Your CRM":
    "Copies the companies from HubSpot, Salesforce, Pipedrive or Attio. Nothing there changes.",
};

export default function StartList({
  act,
  table,
  tableId,
  imported,
  clearError,
  account,
  sample,
  goal,
  setGoal,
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
    "Your CRM": (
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
      <Goal goal={goal} change={setGoal}>
        <p>
          Optional. Once your companies are in, you get a research plan to check
          and change. Nothing runs by itself.
        </p>
      </Goal>
      <Choose
        title="Start a list"
        text="Bring in the companies you want to research. Nothing runs until you start it."
        legend="How do you want to start?"
        ways={Object.entries(ABOUT)}
        way={way}
        pick={(name) => {
          setWay(name);
          // An error from one form says nothing about the next.
          clearError();
        }}
      />
      <SampleInvite open={sample} />
      {/* Hidden, not removed, so switching keeps what was entered. */}
      {Object.entries(ways).map(([name, form]) => (
        <div key={name} hidden={name !== way}>
          {form}
        </div>
      ))}
    </section>
  );
}
