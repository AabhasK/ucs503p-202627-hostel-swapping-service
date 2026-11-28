import { useState } from "react";
import { api } from "../api";
import { Modal } from "../components/Modal";

interface Props {
  /** Forced after an admin reset: cannot be dismissed until it is done. */
  required?: boolean;
  onDone: () => void;
  onClose: () => void;
}

export function PasswordModal({ required, onDone, onClose }: Props) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (next.length < 8) return setError("Use at least 8 characters.");
    if (next !== again) return setError("The two new passwords do not match.");
    setBusy(true);
    setError("");
    try {
      await api.changePassword(current, next);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change your password.");
      setBusy(false);
    }
  }

  return (
    <Modal
      title={required ? "Choose your own password" : "Change password"}
      description={
        required
          ? "You signed in with a temporary password. Set one only you know to continue."
          : "Other devices you are signed in on will be signed out."
      }
      onClose={required ? () => undefined : onClose}
    >
      <form onSubmit={submit}>
        <div className="field">
          <label htmlFor="pw-current">{required ? "Temporary password" : "Current password"}</label>
          <input id="pw-current" type="password" autoComplete="current-password" required
            value={current} onChange={(e) => setCurrent(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="pw-new">New password</label>
          <input id="pw-new" type="password" autoComplete="new-password" required minLength={8}
            value={next} onChange={(e) => setNext(e.target.value)} />
          <span className="hint">At least 8 characters.</span>
        </div>
        <div className="field">
          <label htmlFor="pw-again">New password again</label>
          <input id="pw-again" type="password" autoComplete="new-password" required
            value={again} onChange={(e) => setAgain(e.target.value)} />
        </div>
        <div className="btn-row">
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save password"}
          </button>
          {required ? null : (
            <button className="btn btn-secondary" type="button" onClick={onClose}>Cancel</button>
          )}
        </div>
        {error ? <p className="err">{error}</p> : null}
      </form>
    </Modal>
  );
}
