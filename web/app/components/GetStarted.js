import { useEffect, useState } from "react";
import api from "../lib/api";
import { steps } from "../lib/start";
import { call, localMode } from "../session";
import styles from "./GetStarted.module.css";
import { SampleInvite } from "./Sample";

/** The first page a new user sees. `go` opens the place where a step is done. */
export default function GetStarted({
  act,
  tables,
  opened,
  open,
  go,
  hide,
  sample,
}) {
  const [state, setState] = useState(null);
  useEffect(() => {
    act(async () => {
      const role = await call("/me").then(
        (me) => me.role,
        (error) => {
          if (localMode(error)) return "local";
          throw error;
        },
      );
      const [keys, members, invites] = await Promise.all([
        api("/keys"),
        role === "owner" ? call("/members") : [],
        role === "owner" ? call("/invites") : [],
      ]);
      setState({
        role,
        keys: keys.length,
        team: members.length + invites.length,
      });
    });
  }, []);
  if (!state) return null;
  const cards = steps({ ...state, tables }, opened);
  // One button stands out: the next step that sets something up.
  const next = cards.find((card) => !card.done && !card.link)?.id;
  return (
    <section>
      <div className={styles.head}>
        <h2>Get started</h2>
        <p>
          {cards.filter((card) => card.done).length} of {cards.length} done. Do
          them in any order, or skip them.
        </p>
      </div>
      <SampleInvite open={sample} />
      <ol className={styles.cards}>
        {cards.map((card) => (
          <li key={card.id} data-done={card.done}>
            <h3>{card.title}</h3>
            <p>{card.text}</p>
            <div>
              {card.link ? (
                <a
                  className="button"
                  href={card.link}
                  target="_blank"
                  rel="noopener"
                  onClick={() => open(card.id)}
                >
                  {card.action}
                </a>
              ) : (
                <button
                  className={card.id === next ? "primary" : undefined}
                  onClick={() => go(card.id)}
                >
                  {card.action}
                </button>
              )}
              {card.done && (
                <span>
                  <svg viewBox="0 0 16 16" aria-hidden="true">
                    <path d="m3 8.5 3.2 3.2L13 4.8" />
                  </svg>
                  {card.link ? "Opened" : "Done"}
                </span>
              )}
            </div>
          </li>
        ))}
      </ol>
      <button onClick={hide}>Hide this page</button>
    </section>
  );
}
