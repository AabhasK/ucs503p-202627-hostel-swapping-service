import { useState } from "react";
import { api, ApiError } from "../api";
import { AppShell } from "../components/AppShell";
import type { Me } from "../types";

export function Login({ onSignedIn }: { onSignedIn: (me: Me) => void }) {
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [forgot, setForgot] = useState(false);
  const [resetEmail, setResetEmail] = useState("");
  const [resetBusy, setResetBusy] = useState(false);
  const [resetNote, setResetNote] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onSignedIn(await api.login(identifier.trim(), password));
    } catch (err) {
      setError(
        err instanceof ApiError && err.unauthorized
          ? "That roll number, email or password is not right."
          : err instanceof ApiError && err.status === 429
            ? err.message
          : err instanceof Error ? err.message : "Sign-in failed.",
      );
      setBusy(false);
    }
  }

  async function sendReset(e: React.FormEvent) {
    e.preventDefault();
    setResetBusy(true);
    setResetNote("");
    try {
      setResetNote((await api.forgotPassword(resetEmail.trim())).message);
    } catch (err) {
      setResetNote(err instanceof Error ? err.message : "Could not send the reset link.");
    } finally {
      setResetBusy(false);
    }
  }

  return (
    <AppShell
      me={null}
      width="narrow"
      subtitle="UCS503 Software Engineering Project · TIET Patiala · Team Axiom"
    >
      <div className="login-card">
        <h2>Sign in</h2>
        <p className="lede">Use your institute roll number or email.</p>
        <p className="muted" style={{ marginTop: 0 }}>
          For testing, the default password for every roll number is{" "}
          <strong>swap1234</strong>. You can change it after you sign in.
        </p>
        <form onSubmit={submit}>
          <div className="field">
            <label htmlFor="identifier">Roll number or email</label>
            <input
              id="identifier" autoComplete="username" required autoFocus
              value={identifier} onChange={(e) => setIdentifier(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password" type="password" autoComplete="current-password" required
              value={password} onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button className="btn btn-primary btn-block" type="submit" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
          {error ? <p className="err">{error}</p> : null}
        </form>
        <p style={{ marginBottom: 0, marginTop: 14 }}>
          <button
            type="button" className="link-btn" aria-expanded={forgot}
            onClick={() => setForgot(!forgot)}
          >
            Forgot your password?
          </button>
        </p>
        {forgot ? (
          <form onSubmit={sendReset} style={{ marginTop: 10 }}>
            <div className="field">
              <label htmlFor="reset-email">Your email</label>
              <input
                id="reset-email" type="email" required autoComplete="email"
                value={resetEmail} onChange={(e) => setResetEmail(e.target.value)}
              />
              <span className="hint">
                We will email a reset link to the address saved in your profile.
              </span>
            </div>
            <button className="btn btn-secondary btn-block" type="submit" disabled={resetBusy}>
              {resetBusy ? "Sending…" : "Send reset link"}
            </button>
            {resetNote ? <p className="muted" style={{ marginBottom: 0 }}>{resetNote}</p> : null}
          </form>
        ) : null}
      </div>
    </AppShell>
  );
}
