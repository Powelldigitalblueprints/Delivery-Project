import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, API_MODE, setAccessToken } from "../api";
import { isValidGhanaPhone, isValidOtp, normalizeGhanaPhone } from "../lib/validation";

/**
 * Phone auth UI matching the real backend contract:
 * register (phone + password) -> 6-digit SMS OTP -> verify -> login.
 * (No passwordless OTP-login endpoint exists yet — see api/types.ts.)
 */
export default function AuthPage() {
  const nav = useNavigate();
  const [mode, setMode] = useState<"login" | "register" | "otp">("login");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<void>) {
    setBusy(true); setMsg("");
    try { await fn(); }
    catch (e) { setMsg(e instanceof Error ? e.message : "Something went wrong."); }
    finally { setBusy(false); }
  }
  const phoneOk = isValidGhanaPhone(phone);

  return (
    <main className="wrap">
      <section className="card" style={{ maxWidth: 480, margin: "2rem auto" }}>
        <h2>{mode === "otp" ? "Enter the SMS code" : mode === "register" ? "Create your YenkoPa account" : "Welcome back"}</h2>
        <p className="hint">Your phone number is your account. We send a 6-digit code by SMS to verify it.</p>
        {API_MODE === "mock" && <div className="warn">SAMPLE MODE: use OTP <strong>123456</strong>. No SMS is sent.</div>}
        {msg && <div className="warn" role="alert">{msg}</div>}

        {mode !== "otp" && <>
          {mode === "register" && <><label>Full name</label>
          <input value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="e.g. Abdul Mensah" autoComplete="name" /></>}
          <label>Phone number</label>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel"
            placeholder="024 000 0000" autoComplete="tel" />
          {phone && !phoneOk && <div className="err">Enter a valid Ghana mobile number.</div>}
          <label>Password {mode === "register" && "(at least 12 characters)"}</label>
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === "register" ? "new-password" : "current-password"} />
        </>}

        {mode === "login" && <>
          <p><button className="btn block" disabled={busy || !phoneOk || !password}
            onClick={() => run(async () => {
              const t = await api.login(normalizeGhanaPhone(phone), password);
              setAccessToken(t.access_token); nav("/book");
            })}>Sign in</button></p>
          <p className="hint">New to YenkoPa?{" "}
            <button className="btn ghost" onClick={() => setMode("register")}>Create account</button></p>
        </>}
        {mode === "register" && <>
          <p><button className="btn block" disabled={busy || !phoneOk || password.length < 12 || fullName.trim().length < 2}
            onClick={() => run(async () => {
              const r = await api.register(normalizeGhanaPhone(phone), password, fullName.trim());
              setMsg(r.message); setMode("otp");
            })}>Send SMS code</button></p>
          <p className="hint">Already have an account?{" "}
            <button className="btn ghost" onClick={() => setMode("login")}>Sign in</button></p>
        </>}
        {mode === "otp" && <>
          <label>6-digit code sent to {phone}</label>
          <input value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
            inputMode="numeric" autoComplete="one-time-code" placeholder="123456"
            style={{ fontSize: "1.6rem", letterSpacing: ".4rem", textAlign: "center" }} />
          <p><button className="btn block" disabled={busy || !isValidOtp(code)}
            onClick={() => run(async () => {
              await api.verifyPhone(normalizeGhanaPhone(phone), code);
              const t = await api.login(normalizeGhanaPhone(phone), password);
              setAccessToken(t.access_token); nav("/book");
            })}>Verify & sign in</button></p>
          <p className="hint">No code? Wait a minute, then{" "}
            <button className="btn ghost" onClick={() => setMode("register")}>request a new one</button></p>
        </>}
      </section>
    </main>
  );
}
