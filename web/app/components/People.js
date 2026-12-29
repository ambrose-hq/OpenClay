import { personDetails } from "../lib/people";
import styles from "./People.module.css";

/** One block for each person that a people search found. All of it is text. */
export default function People({ value }) {
  return (
    <ul
      className={styles.people}
      aria-label={value.length === 1 ? "1 person" : `${value.length} people`}
    >
      {value.map(personDetails).map((person, i) => (
        <li key={i}>
          <strong>{person.name}</strong>
          {person.title && <p>{person.title}</p>}
          {person.email && (
            <p>
              Email:{" "}
              {person.link ? (
                <a href={person.link}>{person.email}</a>
              ) : (
                person.email
              )}
              {person.status && <small>{person.status}</small>}
            </p>
          )}
          {person.mobile && <p>Mobile: {person.mobile}</p>}
          <small>{person.source}</small>
        </li>
      ))}
    </ul>
  );
}
