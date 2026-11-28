import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { AppShell } from "../components/AppShell";

export function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (next.length < 8) return setError("Use at least 8 characters.");
    if (next !== again) return setError("The two passwords do not match.");
    setBusy(true);
    setError("");
    try {
      await api.resetPassword(token, next);
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reset your password.");
      setBusy(false);
    }
  }

  return (
    <AppShell me={null} width="narrow" subtitle="Reset your password">
      <div className="login-card">
        <h2>Choose a new password</h2>
        {!token ? (
          <p className="err">This link is incomplete. Request a new one from the sign-in page.</p>
        ) : done ? (
          <>
            <p>Your password has been changed. Every other device was signed out.</p>
            <Link className="btn btn-primary btn-block" to="/login">Sign in</Link>
          </>
        ) : (
          <form onSubmit={submit}>
            <div className="field">
              <label htmlFor="rp-new">New password</label>
              <input id="rp-new" type="password" autoComplete="new-password" required minLength={8}
                value={next} onChange={(e) => setNext(e.target.value)} />
              <span className="hint">At least 8 characters.</span>
            </div>
            <div className="field">
              <label htmlFor="rp-again">New password again</label>
              <input id="rp-again" type="password" autoComplete="new-password" required
                value={again} onChange={(e) => setAgain(e.target.value)} />
            </div>
            <button className="btn btn-primary btn-block" type="submit" disabled={busy}>
              {busy ? "Saving…" : "Save password"}
            </button>
            {error ? <p className="err">{error}</p> : null}
          </form>
        )}
      </div>
    </AppShell>
  );
}
