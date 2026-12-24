import { useState } from "react";
import ColumnForm from "./ColumnForm";
import HttpColumn from "./HttpColumn";

export default function AddColumn({ act, table, tableId, save, added }) {
  const [http, setHttp] = useState(false);
  return (
    <section>
      <form onSubmit={(e) => e.preventDefault()}>
        <fieldset>
          <legend>Where should the answers come from?</legend>
          {["Research or a rule", "Another web service"].map((name, i) => (
            <label key={name}>
              <input
                type="radio"
                name="way"
                checked={http === !!i}
                onChange={() => setHttp(!!i)}
              />
              {name}
            </label>
          ))}
        </fieldset>
      </form>
      {/* Hidden, not removed, so switching keeps what was entered. */}
      <div hidden={http}>
        <ColumnForm table={table} save={save} />
      </div>
      <div hidden={!http}>
        <HttpColumn act={act} table={table} tableId={tableId} added={added} />
      </div>
    </section>
  );
}
