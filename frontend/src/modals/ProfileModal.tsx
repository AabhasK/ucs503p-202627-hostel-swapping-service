import { useEffect, useState } from "react";
import { api } from "../api";
import { Modal } from "../components/Modal";
import type { Me } from "../types";

interface Props {
  /** First sign-in: cannot be dismissed until it is saved. */
  required?: boolean;
  onSaved: (me: Pick<Me, "name" | "rollNo">) => void;
  onClose: () => void;
}

export function ProfileModal({ required, onSaved, onClose }: Props) {
  const [name, setName] = useState("");
  const [rollNo, setRollNo] = useState("");
  const [email, setEmail] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api.profile()
      .then((p) => {
        setName(p.name);
        setRollNo(p.rollNo);
        // Seeded placeholder addresses are not the student's own.
        setEmail(/^\d+@thapar\.edu$/i.test(p.email) ? "" : p.email);
      })
      .catch(() => undefined)
      .finally(() => setLoaded(true));
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = await api.saveProfile(name.trim(), rollNo.trim(), email.trim());
      onSaved({ name: saved.name, rollNo: saved.rollNo });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save your details.");
      setBusy(false);
    }
  }

  return (
    <Modal
      title={required ? "Complete your profile" : "Your details"}
      description={
        required
          ? "Confirm your details before you continue. Your email is how you reset a forgotten password."
          : "Your email is how you reset a forgotten password."
      }
      onClose={required ? () => undefined : onClose}
    >
      <form onSubmit={submit}>
        <div className="field">
          <label htmlFor="pf-name">Full name</label>
          <input id="pf-name" required minLength={2} maxLength={100} autoComplete="name"
            value={name} disabled={!loaded} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="pf-roll">Roll number</label>
          <input id="pf-roll" required minLength={4} maxLength={20} pattern="[A-Za-z0-9]+"
            value={rollNo} disabled={!loaded} onChange={(e) => setRollNo(e.target.value)} />
          <span className="hint">Letters and digits only. You sign in with this.</span>
        </div>
        <div className="field">
          <label htmlFor="pf-email">Email</label>
          <input id="pf-email" type="email" required autoComplete="email"
            value={email} disabled={!loaded} onChange={(e) => setEmail(e.target.value)} />
          <span className="hint">Use an address you can open. Reset links are sent here.</span>
        </div>
        <div className="btn-row">
          <button className="btn btn-primary" type="submit" disabled={busy || !loaded}>
            {busy ? "Saving…" : "Save and continue"}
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
