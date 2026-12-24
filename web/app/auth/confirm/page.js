"use client";
import { useEffect, useState } from "react";
import Logo from "../../components/Logo";
import { call } from "../../session";

// The link carries its token in the fragment, which browsers never send to a
// server. It is used only after an explicit click, so mail scanners that open
// links cannot spend it.
export default function Confirm() {
  const [token, setToken] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const value = new URLSearchParams(window.location.hash.slice(1)).get("token");
    history.replaceState(null, "", window.location.pathname);
    setToken(value || "");
  }, []);

  async function confirm() {
    setBusy(true);
    setError("");
    try {
      await call("/auth/confirm", { token });
      window.location.replace("/");
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }

  if (token === null) return <main className="signin" />;
  return (
    <main className="signin">
      <Logo />
      <h1>Continue to Open Prospect</h1>
      {token ? (
        <button onClick={confirm} disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      ) : (
        <p>This link is incomplete. Request a new one.</p>
      )}
      {error && <p role="alert">{error}</p>}
      <p>
        <a href="/sign-in">Request a new link</a>
      </p>
    </main>
  );
}
