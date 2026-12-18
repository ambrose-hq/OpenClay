"use client";
import { useEffect, useState } from "react";
import { call, localMode, signedOut } from "./session";

// Shown only when the server runs with sign-in. Sends signed-out visitors to /signin.
export default function Account() {
  const [me, setMe] = useState(null);
  const [spaces, setSpaces] = useState([]);
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    call("/me")
      .then((data) => {
        setMe(data);
        return call("/workspaces").then(setSpaces);
      })
      .catch((e) => {
        if (signedOut(e)) window.location.replace("/sign-in");
        else if (!localMode(e)) setMessage(e.message);
      });
  }, []);

  if (!me) return message ? <p role="alert">{message}</p> : null;
  const owner = me.role === "owner";

  async function act(fn) {
    setMessage("");
    try {
      await fn();
    } catch (e) {
      setMessage(e.message);
    }
  }
  const switchTo = (id) =>
    act(async () => {
      await call("/workspaces/switch", { workspace_id: Number(id) });
      window.location.reload();
    });
  const signOut = () =>
    act(async () => {
      await call("/auth/logout", {});
      window.location.replace("/sign-in");
    });

  return (
    <div className="account">
      {spaces.length > 1 ? (
        <label>
          Workspace
          <select value={me.workspace_id} onChange={(e) => switchTo(e.target.value)}>
            {spaces.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.role})
              </option>
            ))}
          </select>
        </label>
      ) : null}
      <button aria-expanded={open} onClick={() => setOpen(!open)}>
        {me.user.email}
      </button>
      {open && (
        <div className="panel">
          {owner && <Invite act={act} setMessage={setMessage} />}
          {owner && <AccessKeys act={act} />}
          {owner && <Integrations act={act} />}
          <button onClick={signOut}>Sign out</button>
        </div>
      )}
      {message && <p role="status">{message}</p>}
    </div>
  );
}

function Invite({ act, setMessage }) {
  const [email, setEmail] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          await call("/invites", { email });
          setMessage("Invitation sent to " + email + ". It expires in 48 hours.");
          setEmail("");
        });
      }}
    >
      <h2>Invite a teammate</h2>
      <input
        type="email"
        required
        aria-label="Teammate email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
      />
      <button>Send invite</button>
    </form>
  );
}

function AccessKeys({ act }) {
  const [keys, setKeys] = useState([]);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState(null);
  const load = () => call("/access-keys").then(setKeys);
  useEffect(() => {
    act(load);
  }, []);

  return (
    <section>
      <h2>Access keys</h2>
      <p>For the API, CLI and agents over MCP. A key is shown once, when you create it.</p>
      {fresh && (
        <p role="status">
          New key <code>{fresh}</code>{" "}
          <button onClick={() => navigator.clipboard.writeText(fresh)}>Copy</button>
        </p>
      )}
      <ul>
        {keys.map((k) => (
          <li key={k.id}>
            {k.name} <code>{k.masked}</code>{" "}
            <button
              onClick={() =>
                act(async () => {
                  if (!confirm("Revoke " + k.name + "? Anything using it stops working.")) return;
                  await call("/access-keys/" + k.id, undefined, "DELETE");
                  await load();
                })
              }
            >
              Revoke
            </button>
          </li>
        ))}
      </ul>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          act(async () => {
            const key = await call("/access-keys", { name });
            setFresh(key.token);
            setName("");
            await load();
          });
        }}
      >
        <input required aria-label="Key name" placeholder="Key name" value={name} onChange={(e) => setName(e.target.value)} />
        <button>Create key</button>
      </form>
    </section>
  );
}

const PROVIDERS = {
  hubspot: { label: "HubSpot", fields: [["token", "Private app token"]] },
  salesforce: {
    label: "Salesforce",
    fields: [
      ["instance_url", "Instance URL (https://….my.salesforce.com)"],
      ["token", "Access token"],
    ],
  },
  slack: { label: "Slack", fields: [["webhook_url", "Incoming webhook URL"]] },
};

// Owners connect the workspace's CRM and Slack. Saved secrets come back masked only.
function Integrations({ act }) {
  const [saved, setSaved] = useState([]);
  const [editing, setEditing] = useState(null);
  const load = () => call("/integrations").then(setSaved);
  useEffect(() => {
    act(load);
  }, []);
  const find = (p) => saved.find((s) => s.provider === p);

  return (
    <section>
      <h2>Integrations</h2>
      <ul>
        {Object.entries(PROVIDERS).map(([p, { label }]) => (
          <li key={p}>
            {label}: {find(p) ? <code>{find(p).masked}</code> : "not connected"}{" "}
            <button onClick={() => setEditing(editing === p ? null : p)}>
              {find(p) ? "Replace" : "Connect"}
            </button>
            {find(p) && (
              <button
                onClick={() =>
                  act(async () => {
                    if (!confirm("Disconnect " + label + "?")) return;
                    await call("/integrations/" + p, undefined, "DELETE");
                    await load();
                  })
                }
              >
                Disconnect
              </button>
            )}
          </li>
        ))}
      </ul>
      {editing && (
        <Connect
          provider={editing}
          act={act}
          done={async () => {
            setEditing(null);
            await load();
          }}
        />
      )}
    </section>
  );
}

function Connect({ provider, act, done }) {
  const { label, fields } = PROVIDERS[provider];
  const [values, setValues] = useState({});
  const [events, setEvents] = useState([]);
  const toggle = (e) =>
    setEvents(events.includes(e) ? events.filter((x) => x !== e) : [...events, e]);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const body = provider === "slack" ? { ...values, events } : values;
          await call("/integrations/" + provider, body, "PUT");
          await done();
        });
      }}
    >
      <h2>Connect {label}</h2>
      {fields.map(([key, name]) => (
        <input
          key={key}
          type="password"
          autoComplete="off"
          required
          aria-label={name}
          placeholder={name}
          value={values[key] || ""}
          onChange={(e) => setValues({ ...values, [key]: e.target.value })}
        />
      ))}
      {provider === "slack" &&
        [
          ["run.finished", "Post when a run finishes"],
          ["alert.raised", "Post alerts"],
        ].map(([e, text]) => (
          <label key={e}>
            <input type="checkbox" checked={events.includes(e)} onChange={() => toggle(e)} />
            {text}
          </label>
        ))}
      <button>Save</button>
    </form>
  );
}
