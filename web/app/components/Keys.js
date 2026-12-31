import { useState } from "react";
import api from "../lib/api";
import { KEY_HELP, PROVIDERS, providerName } from "../lib/providers";

export default function Keys({ act, keys, refresh }) {
  const [provider, setProvider] = useState("openai");
  const { does, note, link } = KEY_HELP[provider];
  return (
    <section className="keys">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          act(async () => {
            await api("/keys", Object.fromEntries(new FormData(form)));
            form.elements.key.value = "";
            await refresh();
          });
        }}
      >
        <h2>Provider keys</h2>
        <p>
          An API key is like a password that lets Open Prospect use your own
          account at another service. You make it on that service’s website, and
          you pay the service directly, at its price.
        </p>
        <p>
          To research the web, add one AI model and one search service. A saved
          key is encrypted, and only its last four characters are shown again.
        </p>
        <label>
          Provider
          <select
            name="provider"
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            aria-describedby="key-help"
          >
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
        <p id="key-help" aria-live="polite">
          {does} {note}{" "}
          <a href={link} target="_blank" rel="noopener noreferrer">
            Get your {providerName(provider)} key
          </a>
        </p>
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
