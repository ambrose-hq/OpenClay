import { useEffect, useRef, useState } from "react";
import { skippedRows, summary } from "../lib/imports";

export default function ImportResult({ report, close }) {
  const ref = useRef();
  const list = useRef();
  const [limit, setLimit] = useState(10);
  const skipped = skippedRows(report);
  // Importing removes the form that had focus, so move it here. This also
  // makes screen readers announce the result.
  useEffect(() => {
    setLimit(10);
    ref.current.focus();
  }, [report]);
  return (
    <section
      ref={ref}
      className="notice"
      tabIndex={-1}
      aria-labelledby="import-result"
    >
      <strong id="import-result">{summary(report)}</strong>
      <button type="button" onClick={close}>
        Close
      </button>
      {!!skipped.length && (
        <div style={{ flexBasis: "100%" }}>
          {report.pasted
            ? "Skipped, as you typed them:"
            : "Skipped rows, by line number in your file. The header is line 1."}
          <ul
            ref={list}
            tabIndex={-1}
            aria-label="Skipped rows"
            style={{ margin: "6px 0" }}
          >
            {skipped.slice(0, limit).map(({ line, typed, text }, i) => (
              <li key={i}>
                {typed ?? "Line " + line.toLocaleString("en-US")}: {text}
              </li>
            ))}
          </ul>
          {skipped.length > limit && (
            <button
              type="button"
              onClick={() => {
                // The last click removes this button, so keep focus nearby.
                if (skipped.length <= limit + 100)
                  list.current.focus({ preventScroll: true });
                setLimit(limit + 100);
              }}
            >
              Show more ({(skipped.length - limit).toLocaleString("en-US")}{" "}
              left)
            </button>
          )}
        </div>
      )}
    </section>
  );
}
