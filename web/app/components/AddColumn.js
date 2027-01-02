import { useState } from "react";
import AiColumn from "./AiColumn";
import CalculatedColumn from "./CalculatedColumn";
import CheckEmails from "./CheckEmails";
import Choose from "./Choose";
import ColumnForm from "./ColumnForm";
import ColumnGroups from "./ColumnGroups";
import FindPeople from "./FindPeople";
import HttpColumn from "./HttpColumn";
import LookupColumn from "./LookupColumn";
import WebColumn from "./WebColumn";

const WAYS = [
  ["The web", "Answers a question about each row from pages on the web."],
  ["Check email addresses", "Says whether the addresses in your file work."],
  [
    "A person at each company",
    "Finds who has a job, such as Head of Sales, on the web or with a work email from Hunter or Apollo.",
  ],
  [
    "A field, a supplier or a rule",
    "Uses an imported field, a data supplier or your own yes or no rule.",
  ],
  [
    "AI, from this table",
    "Writes, sorts, scores or summarizes what is already in the table.",
  ],
  ["A calculation", "Works out numbers or text from other columns, for free."],
  [
    "Another web service",
    "Calls a service you use and keeps the part of its reply you pick.",
  ],
  [
    "Another table",
    "Copies a value from a matching row, or counts the matches.",
  ],
  ["Saved columns", "Adds a group of columns you saved earlier."],
];

export default function AddColumn({ act, table, tableId, save, added }) {
  const [way, setWay] = useState(WAYS[0][0]);
  return (
    <section>
      <Choose
        title="Add a column"
        text="Each column answers one thing about every row. Nothing is spent until you start a run."
        legend="Where should the answers come from?"
        ways={WAYS}
        way={way}
        pick={setWay}
      />
      {/* Hidden, not removed, so switching keeps what was entered. */}
      <div hidden={way !== WAYS[0][0]}>
        <WebColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== WAYS[1][0]}>
        <CheckEmails
          act={act}
          table={table}
          tableId={tableId}
          added={added}
          open={way === WAYS[1][0]}
        />
      </div>
      <div hidden={way !== WAYS[2][0]}>
        <FindPeople
          act={act}
          table={table}
          tableId={tableId}
          added={added}
          open={way === WAYS[2][0]}
        />
      </div>
      <div hidden={way !== WAYS[3][0]}>
        <ColumnForm table={table} save={save} />
      </div>
      <div hidden={way !== WAYS[4][0]}>
        <AiColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== WAYS[5][0]}>
        <CalculatedColumn
          act={act}
          table={table}
          tableId={tableId}
          added={added}
        />
      </div>
      <div hidden={way !== WAYS[6][0]}>
        <HttpColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== WAYS[7][0]}>
        <LookupColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== WAYS[8][0]}>
        <ColumnGroups act={act} table={table} tableId={tableId} added={added} />
      </div>
    </section>
  );
}
