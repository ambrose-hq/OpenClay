import api from "../lib/api";

export default function Keys({ act, keys, refresh }) {
  return (
    <section className="keys">
      <h2>Provider keys</h2>
      {keys.map((k) => (
        <p key={k.id}>
          {k.provider} {k.masked}{" "}
          <button
            onClick={() =>
              confirm("Delete " + k.provider + " key?") &&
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
        <label>
          Provider
          <select name="provider">
            {[
              "openai",
              "anthropic",
              "adaption",
              "serper",
              "youcom",
              "firecrawl",
              "zenrows",
              "pdl",
              "reoon",
              "fullenrich",
            ].map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
        <label>
          API key
          <input required type="password" name="key" autoComplete="off" />
        </label>
        <button>Save key</button>
      </form>
    </section>
  );
}
