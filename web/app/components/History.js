import { useEffect, useRef } from "react";
import { money, show } from "../lib/format";

export default function History({ cell, close }) {
  const ref = useRef();
  useEffect(() => {
    ref.current.showModal();
  }, []);
  return (
    <dialog ref={ref} onClose={close}>
      <button onClick={() => ref.current.close()}>Close</button>
      <h2>{cell.title}</h2>
      {!cell.history.length && <p>No results yet</p>}
      {cell.history.map((h) => (
        <article key={h.id}>
          <h3>
            {h.current ? "Current" : "Past"} · {show(h.value)}
          </h3>
          <p>
            {new Date(h.date).toLocaleString()} · {h.mode} · Rule {h.rule} ·{" "}
            {h.model || "No model"} · {money(h.cost)}{" "}
            {h.scenario && "· Scenario " + h.scenario}
          </p>
          {h.evidence.map((e, i) => (
            <blockquote key={i}>
              {/^https?:\/\//i.test(e.url) ? (
                <a href={e.url} target="_blank" rel="noreferrer">
                  {e.url}
                </a>
              ) : (
                e.url
              )}
              <p>{e.quote}</p>
            </blockquote>
          ))}
        </article>
      ))}
    </dialog>
  );
}
