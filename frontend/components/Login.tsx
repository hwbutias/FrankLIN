"use client";

import { useState, type FormEvent } from "react";
import { api } from "@/lib/api";

export function Login({ ready }: { ready: boolean }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    try {
      await api("session", "POST", { password: new FormData(e.currentTarget).get("password") });
      location.reload();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <h1>FrankLIN</h1>
      {ready ? (
        <form onSubmit={submit}>
          <input type="text" name="username" autoComplete="username" value="franklin" readOnly hidden />
          <label>
            Password
            <input type="password" name="password" autoComplete="current-password" required autoFocus />
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>Sign in</button>
          <p className="hint">The start script shows the password. It is also in the .env file on your computer.</p>
        </form>
      ) : (
        <p>No password is set. On your computer, put one of at least 8 characters after FRANKLIN_PASSWORD= in the .env file and start FrankLIN again.</p>
      )}
    </main>
  );
}
