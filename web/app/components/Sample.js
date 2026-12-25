import { researchDate } from "../lib/sample";
import styles from "./Sample.module.css";

export function SampleInvite({ open }) {
  return (
    <aside className={styles.strip}>
      <div>
        <h3>Explore a researched list</h3>
        <p>Read the sources and try Simulate. No keys needed.</p>
      </div>
      <button type="button" onClick={open}>
        See a sample
      </button>
    </aside>
  );
}

export function SampleNotice({ day, addKeys }) {
  return (
    <aside className={styles.strip}>
      <div>
        <strong>
          Sample table · Researched{" "}
          <time dateTime={day}>{researchDate(day)}</time>
        </strong>
        <p>Open an answer to read its proof, or try a new rule in Simulate.</p>
      </div>
      <button type="button" onClick={addKeys}>
        Add keys to research your own list
      </button>
    </aside>
  );
}
