"use client";
import { useEffect, useRef, useState } from "react";
import CompanyLogin from "./components/CompanyLogin";
import { call, localMode, signedOut } from "./session";

// Shown only when the server runs with sign-in. Sends signed-out visitors to /signin.
// `open` is false, true, or "invite" to open the menu at the invitation form.
export default function Account({ open, setOpen }) {
  const [me, setMe] = useState(null);
  const [spaces, setSpaces] = useState([]);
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
          {me.admin && <a href="/customers">Invite customers</a>}
          {owner && <Team act={act} setMessage={setMessage} invite={open === "invite"} />}
          {owner && <CompanyLogin act={act} />}
          {owner && <AccessKeys act={act} />}
          {owner && <Integrations act={act} />}
          {owner && <Clients act={act} />}
          <button onClick={signOut}>Sign out</button>
        </div>
      )}
      {message && <p role="status">{message}</p>}
    </div>
  );
}

function Team({ act, setMessage, invite }) {
  const [members, setMembers] = useState([]);
  const [invites, setInvites] = useState([]);
  async function load() {
    setMembers(await call("/members"));
    setInvites(await call("/invites"));
  }
  useEffect(() => {
    act(load);
  }, []);

  return (
    <section>
      <h2>Team</h2>
      <ul>
        {members.map((m) => (
          <li key={m.user_id}>
            {m.email} ({m.role}){" "}
            {m.role === "member" && (
              <button
                aria-label={"Remove " + m.email}
                onClick={() =>
                  act(async () => {
                    if (!confirm("Remove " + m.email + "? They lose access right away. If they use your company login, remove them there too, or they can join again.")) return;
                    await call("/members/" + m.user_id, undefined, "DELETE");
                    await load();
                  })
                }
              >
                Remove
              </button>
            )}
          </li>
        ))}
        {invites.map((i) => (
          <li key={i.email}>
            {i.email} (invited){" "}
            <button
              aria-label={"Cancel the invitation to " + i.email}
              onClick={() =>
                act(async () => {
                  await call("/invites/cancel", { email: i.email });
                  await load();
                })
              }
            >
              Cancel invite
            </button>
          </li>
        ))}
      </ul>
      <Invite act={act} setMessage={setMessage} done={load} focus={invite} />
    </section>
  );
}

function Invite({ act, setMessage, done, focus }) {
  const [email, setEmail] = useState("");
  const field = useRef(null);
  useEffect(() => {
    if (focus) field.current.focus();
  }, [focus]);
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          await call("/invites", { email });
          setMessage("Invitation sent to " + email + ". It expires in 48 hours.");
          setEmail("");
          await done();
        });
      }}
    >
      <h2>Invite a teammate</h2>
      <input
        ref={field}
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
  hubspot: { label: "HubSpot", fields: [["token", "Service key"]] },
  salesforce: {
    label: "Salesforce",
    fields: [
      ["instance_url", "Salesforce address (https://….my.salesforce.com)"],
      ["client_id", "Consumer key"],
      ["client_secret", "Consumer secret"],
    ],
    steps: [
      "In Salesforce Setup, open External Client App Manager and create an app.",
      "Enable OAuth. Enter https://localhost as the callback URL, which isn’t used, and add the scope “Manage user data via APIs (api)”.",
      "Turn on the Client Credentials Flow and create the app.",
      "On the app’s Policies tab, turn on the same flow and choose the user it runs as. That user needs access to Accounts.",
      "Copy the consumer key and secret from the app’s OAuth settings.",
    ],
  },
  pipedrive: {
    label: "Pipedrive",
    fields: [
      ["instance_url", "Pipedrive address (https://yourcompany.pipedrive.com)"],
      ["token", "API token"],
    ],
    steps: ["In Pipedrive, open Personal preferences, then API, and copy your personal API token."],
  },
  attio: {
    label: "Attio",
    fields: [["token", "Access token"]],
    steps: [
      "In Attio, open Workspace settings, then Developers, and create an access token.",
      "Let it read and write records, and read object configuration.",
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
  const { label, fields, steps } = PROVIDERS[provider];
  const [values, setValues] = useState({});
  const [events, setEvents] = useState([]);
  const [error, setError] = useState("");
  const toggle = (e) =>
    setEvents(events.includes(e) ? events.filter((x) => x !== e) : [...events, e]);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const body = provider === "slack" ? { ...values, events } : values;
          setError("");
          try {
            await call("/integrations/" + provider, body, "PUT");
          } catch (e) {
            // Next to the form, because the menu's own message can be off screen.
            return setError(e.message);
          }
          await done();
        });
      }}
    >
      <h2>Connect {label}</h2>
      {steps && (
        <ol>
          {steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      )}
      {fields.map(([key, name]) => (
        <input
          key={key}
          type={key === "instance_url" ? "url" : "password"}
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
      {error && <p role="alert">{error}</p>}
    </form>
  );
}

// Partners: client workspaces with monthly caps. Hidden inside a client workspace.
function Clients({ act }) {
  const [clients, setClients] = useState(null);
  const [usage, setUsage] = useState({});
  const [form, setForm] = useState({ name: "", monthly_cap: "" });
  const [fresh, setFresh] = useState(null);

  async function load() {
    const list = await call("/clients");
    setClients(list);
    const spent = {};
    for (const c of list) spent[c.id] = (await call("/clients/" + c.id + "/usage")).spent;
    setUsage(spent);
  }
  useEffect(() => {
    load().catch((e) => {
      if (e.status !== 403) act(() => Promise.reject(e));
    });
  }, []);
  if (!clients) return null;

  return (
    <section>
      <h2>Clients</h2>
      <p>Each client gets its own workspace, key and monthly spending cap.</p>
      {fresh && (
        <p role="status">
          Key for {fresh.name}: <code>{fresh.token}</code>{" "}
          <button onClick={() => navigator.clipboard.writeText(fresh.token)}>Copy</button>
          <br />
          It is shown once. Give it to the client's system.
        </p>
      )}
      <ul>
        {clients.map((c) => (
          <li key={c.id}>
            {c.name}: ${usage[c.id] ?? "…"} of ${c.monthly_cap} this month{" "}
            <button
              onClick={() => {
                const cap = prompt("New monthly cap in dollars for " + c.name, c.monthly_cap);
                if (cap)
                  act(async () => {
                    await call("/clients/" + c.id, { monthly_cap: cap }, "PATCH");
                    await load();
                  });
              }}
            >
              Change cap
            </button>{" "}
            <a href={"/api/v1/clients/" + c.id + "/usage?format=csv"}>Usage CSV</a>
          </li>
        ))}
      </ul>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          act(async () => {
            const made = await call("/clients", form);
            setFresh(made);
            setForm({ name: "", monthly_cap: "" });
            await load();
          });
        }}
      >
        <input
          required
          aria-label="Client name"
          placeholder="Client name"
          value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })}
        />
        <input
          required
          inputMode="decimal"
          aria-label="Monthly cap in dollars"
          placeholder="Monthly cap ($)"
          value={form.monthly_cap}
          onChange={(e) => setForm({ ...form, monthly_cap: e.target.value })}
        />
        <button>Add client</button>
      </form>
    </section>
  );
}
