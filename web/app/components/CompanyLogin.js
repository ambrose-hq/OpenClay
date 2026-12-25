import { useEffect, useState } from "react";
import { step } from "../lib/company";
import { call } from "../session";

const PATH = "/company-login";
const FIELDS = [
  ["domain", "Email domain"],
  ["issuer", "Issuer address"],
  ["client_id", "Client ID"],
];

function Copy({ name, value }) {
  return (
    <li>
      <span>
        {name}: <code>{value}</code>
      </span>
      <button
        type="button"
        aria-label={`Copy the ${name.toLowerCase()}`}
        onClick={() => navigator.clipboard.writeText(value)}
      >
        Copy
      </button>
    </li>
  );
}

function Provider({ login, save, cancel }) {
  const [values, setValues] = useState({
    domain: login?.domain || "",
    issuer: login?.issuer || "",
    client_id: login?.client_id || "",
    client_secret: "",
  });
  const set = (key) => (e) => setValues({ ...values, [key]: e.target.value });
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const { client_secret, ...rest } = values;
        save(client_secret ? values : rest);
      }}
    >
      <p>
        Works with Okta, Microsoft Entra ID, Google Workspace and others that
        support OpenID Connect. Create a web app there and copy its details
        here.{login && " Leave the secret empty to keep the saved one."}
      </p>
      {FIELDS.map(([key, label]) => (
        <input
          key={key}
          type={key === "issuer" ? "url" : "text"}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          required
          aria-label={label}
          placeholder={label}
          value={values[key]}
          onChange={set(key)}
        />
      ))}
      <input
        type="password"
        autoComplete="off"
        required={!login}
        aria-label="Client secret"
        placeholder={login ? "New client secret" : "Client secret"}
        value={values.client_secret}
        onChange={set("client_secret")}
      />
      <button>Save</button>
      {login && (
        <span>
          <button type="button" onClick={cancel}>
            Cancel
          </button>
        </span>
      )}
    </form>
  );
}

/** Owners let people sign in with the company's own provider. */
export default function CompanyLogin({ act }) {
  // undefined while loading, null when it is not set up
  const [login, setLogin] = useState();
  const [editing, setEditing] = useState(false);
  // Shown here, because the menu's own message can be off screen.
  const [error, setError] = useState("");
  useEffect(() => {
    act(async () => {
      try {
        setLogin(await call(PATH));
      } catch (e) {
        if (e.status !== 404) throw e;
        setLogin(null);
      }
    });
  }, []);
  if (login === undefined) return null;

  async function change(...args) {
    setError("");
    try {
      setLogin(await call(...args));
      setEditing(false);
    } catch (e) {
      setError(e.message);
    }
  }
  const now = step(login);
  return (
    <section>
      <h2>Company login</h2>
      {now === "provider" && !editing && (
        <>
          <p>Let everyone at your company sign in with their work account.</p>
          <button type="button" onClick={() => setEditing(true)}>
            Set up
          </button>
        </>
      )}
      {editing && (
        <Provider
          login={login}
          save={(body) => change(PATH, body, "PUT")}
          cancel={() => setEditing(false)}
        />
      )}
      {login && !editing && (
        <>
          <p role="status">
            {now === "domain" &&
              `Next, prove that ${login.domain} is yours. Add this TXT record where you manage the domain, and keep it there.`}
            {now === "try" &&
              `${login.domain} is proven. Next, try it: add the callback address to your provider’s app, then sign in from another browser with “Use your company login”.`}
            {now === "done" &&
              `People at ${login.domain} can sign in and join as members.`}
          </p>
          <ul>
            {now === "domain" && (
              <>
                <Copy name="Record name" value={login.record_name} />
                <Copy name="Record value" value={login.record_value} />
              </>
            )}
            <Copy name="Callback address" value={login.callback_url} />
            {now === "done" && (
              <li>
                <label>
                  <input
                    type="checkbox"
                    checked={login.required}
                    onChange={(e) => {
                      const required = e.target.checked;
                      if (
                        !required ||
                        confirm(
                          "Require the company login? Members who signed in by email are signed out, and agents they connected stop working until they connect them again. You can still sign in by email.",
                        )
                      )
                        change(PATH, { required }, "PATCH");
                    }}
                  />{" "}
                  Members must use the company login
                </label>
              </li>
            )}
            <li>
              {now === "domain" && (
                <button
                  type="button"
                  onClick={() => change(PATH + "/verify", {})}
                >
                  Check the record
                </button>
              )}
              <button type="button" onClick={() => setEditing(true)}>
                Change
              </button>
              <button
                type="button"
                onClick={() => {
                  if (
                    confirm(
                      "Remove the company login? People who used it are signed out, and sign in by email from then on.",
                    )
                  )
                    change(PATH, undefined, "DELETE");
                }}
              >
                Remove
              </button>
            </li>
          </ul>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
