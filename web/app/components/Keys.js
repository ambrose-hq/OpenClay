import api from "../lib/api";
import { PROVIDERS, providerName } from "../lib/providers";

export default function Keys({ act, keys, refresh }) {
  return (
    <section className="keys">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          act(async () => {
            await api("/keys", Object.fromEntries(new FormData(form)));
            form.reset();
            await refresh();
          });
        }}
      >
        <h2>Provider keys</h2>
        <p>
          To research the web, add one AI model and one search service. You pay
          them directly, at their price. A saved key is encrypted, and only its
          last four characters are shown again.
        </p>
        <label>
          Provider
          <select name="provider">
            {Object.entries(PROVIDERS).map(([group, names]) => (
              <optgroup key={group} label={group}>
                {Object.entries(names).map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <label>
          API key
          <input required type="password" name="key" autoComplete="off" />
        </label>
        <button>Save key</button>
      </form>
      {!!keys.length && <h3>Saved keys</h3>}
      {keys.map((k) => (
        <p key={k.id}>
          {providerName(k.provider)} {k.masked}{" "}
          <button
            onClick={() =>
              confirm(`Delete your ${providerName(k.provider)} key?`) &&
              act(async () => {
                await api("/keys/" + k.id, null, "DELETE");
                await refresh();
              })
            }
          >
            Delete
          </button>
        </p>
      ))}
    </section>
  );
}
