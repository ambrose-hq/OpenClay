"use client";
import { useState } from "react";
import { call } from "../session";
import "../style.css";

export default function SignIn() {
  const [email, setEmail] = useState("");
  const [state, setState] = useState("idle");
  const [error, setError] = useState("");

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
      <h1>Sign in to Open Prospect</h1>
      {state === "sent" ? (
        <p role="status">
          Check {email} for a sign-in link. It works once and expires in 15 minutes.
        </p>
      ) : (
        <>
          <a className="button" href="/api/v1/auth/google">
            Continue with Google
          </a>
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
          </form>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </main>
  );
}
