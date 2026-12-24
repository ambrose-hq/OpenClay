import { useState } from "react";
import AiColumn from "./AiColumn";
import CalculatedColumn from "./CalculatedColumn";
import ColumnForm from "./ColumnForm";
import ColumnGroups from "./ColumnGroups";
import HttpColumn from "./HttpColumn";
import WebColumn from "./WebColumn";

export default function AddColumn({ act, table, tableId, save, added }) {
  const [way, setWay] = useState(0);
  return (
    <section>
      <form onSubmit={(e) => e.preventDefault()}>
        <fieldset>
          <legend>Where should the answers come from?</legend>
          {[
            "The web",
            "A field, a supplier or a rule",
            "AI, from this table",
            "A calculation",
            "Another web service",
            "Saved columns",
          ].map((name, i) => (
            <label key={name}>
              <input
                type="radio"
                name="way"
                checked={way === i}
                onChange={() => setWay(i)}
              />
              {name}
            </label>
          ))}
        </fieldset>
      </form>
      {/* Hidden, not removed, so switching keeps what was entered. */}
      <div hidden={way !== 0}>
        <WebColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== 1}>
        <ColumnForm table={table} save={save} />
      </div>
      <div hidden={way !== 2}>
        <AiColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== 3}>
        <CalculatedColumn
          act={act}
          table={table}
          tableId={tableId}
          added={added}
        />
      </div>
      <div hidden={way !== 4}>
        <HttpColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
      <div hidden={way !== 5}>
        <ColumnGroups act={act} table={table} tableId={tableId} added={added} />
      </div>
    </section>
  );
}
