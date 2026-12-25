import styles from "./Choose.module.css";

/** Pick one of several ways to do something. `ways` holds [name, what it does]. */
export default function Choose({ title, text, legend, ways, way, pick }) {
  return (
    // Enter on a choice would otherwise submit this form and reload the page.
    <form className={styles.choose} onSubmit={(e) => e.preventDefault()}>
      <h2>{title}</h2>
      <p>{text}</p>
      <fieldset>
        <legend>{legend}</legend>
        <div className={styles.ways}>
          {ways.map(([name, about]) => (
            <label key={name}>
              <input
                type="radio"
                name="way"
                checked={name === way}
                onChange={() => pick(name)}
              />
              <span>
                <b>{name}</b>
                <small>{about}</small>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
    </form>
  );
}
