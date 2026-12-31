"use client";
import { useEffect, useState } from "react";
import Logo from "../components/Logo";
import { domainOf, problem } from "../lib/company";
import { call } from "../session";

export default function SignIn() {
  const [email, setEmail] = useState("");
  const [state, setState] = useState("idle");
  const [error, setError] = useState("");
  const [google, setGoogle] = useState(false);

  useEffect(() => {
    setError(problem(window.location.hash));
    // One build serves every server, so ask this one. No answer means no Google.
    call("/auth/options")
      .then((options) => setGoogle(options.google === true))
      .catch(() => {});
  }, []);

  // Only the domain is sent, so the address stays out of web server logs.
  function company(e) {
    if (!e.currentTarget.form.reportValidity()) return;
    window.location.assign("/api/v1/auth/company?domain=" + encodeURIComponent(domainOf(email)));
  }

  async function send(e) {
    e.preventDefault();
    setError("");
    setState("sending");
    try {
      await call("/auth/magic-link", { email });
      setState("sent");
    } catch (err) {
      setError(err.status === 404 ? "Sign-in is off on this server." : err.message);
      setState("idle");
    }
  }

  return (
    <main className="signin">
      <Logo />
      <h1>Sign in to Open Prospect</h1>
      {state === "sent" ? (
        <p role="status">
          If {email} has access, a sign-in link is on its way. It works once and expires in
          15 minutes. Open Prospect is invite-only, so if nothing arrives, ask your contact for
          an invitation.
        </p>
      ) : (
        <>
          <form onSubmit={send}>
            <label>
              Work email
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <button disabled={state === "sending"}>
              {state === "sending" ? "Sending…" : "Email me a link"}
            </button>
            <span>
              <button type="button" onClick={company}>
                Use your company login
              </button>
            </span>
          </form>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {/* Last on the page, so nothing moves when it appears. */}
      {google && state !== "sent" && (
        <div>
          <a className="button" href="/api/v1/auth/google">
            Continue with Google
          </a>
        </div>
      )}
    </main>
  );
}
