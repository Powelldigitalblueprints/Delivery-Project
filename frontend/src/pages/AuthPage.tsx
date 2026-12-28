import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { api, API_MODE, setTokens } from "../api";
import { safeReturnPath } from "../lib/auth";
import { isValidGhanaPhone, isValidOtp, normalizeGhanaPhone } from "../lib/validation";

/**
 * Phone auth UI matching the real backend contract:
 * - Sign in: phone + password (no SMS code at sign-in).
 * - Create account: phone + password, then a 6-digit SMS code
 *   verifies the number before the first sign-in.
 * - Forgot password: 6-digit SMS code + new password
 *   (POST /auth/password-reset/request|confirm).
 * Route gates pass state.from so applicants return to /rider or
 * /merchant after signing in instead of landing on /book.
 */
type Mode = "login" | "register" | "otp" | "reset" | "reset-confirm";

const HEADING: Record<Mode, string> = {
  login: "Welcome back",
  register: "Create your YENKOPA account",
  otp: "Enter the SMS code",
  reset: "Reset your password",
  "reset-confirm": "Enter the SMS code",
};
const HINT: Record<Mode, string> = {
  login: "Sign in with your phone number and password.",
  register: "Your phone number is your account. We send a 6-digit code by SMS to verify it.",
  otp: "We sent a 6-digit code by SMS to verify your number.",
  reset: "Enter your phone number and we will send a 6-digit code by SMS to reset your password.",
  "reset-confirm": "Enter the 6-digit code we sent by SMS and choose a new password.",
};

export default function AuthPage() {
  const nav = useNavigate();
  const location = useLocation();
  const returnTo = safeReturnPath(
    (location.state as { from?: unknown } | null)?.from);
  const [mode, setMode] = useState<Mode>("login");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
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
  const switchMode = (m: Mode) => { setMode(m); setMsg(""); setCode(""); };
  const codeInput = (
    <>
      <label>6-digit code sent to {phone}</label>
      <input value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
        inputMode="numeric" autoComplete="one-time-code" placeholder="123456"
        style={{ fontSize: "1.6rem", letterSpacing: ".4rem", textAlign: "center" }} />
    </>
  );

  return (
    <main className="wrap">
      <section className="card" style={{ maxWidth: 480, margin: "2rem auto" }}>
        <h2>{HEADING[mode]}</h2>
        <p className="hint">{HINT[mode]}</p>
        {API_MODE === "mock" && <div className="warn">SAMPLE MODE: use OTP <strong>123456</strong>. No SMS is sent.</div>}
        {msg && <div className="warn" role="alert">{msg}</div>}

        {(mode === "login" || mode === "register" || mode === "reset") && <>
          {mode === "register" && <><label>Full name</label>
          <input value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="e.g. Abdul Mensah" autoComplete="name" /></>}
          <label>Phone number</label>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel"
            placeholder="024 000 0000" autoComplete="tel" />
          {phone && !phoneOk && <div className="err">Enter a valid Ghana mobile number.</div>}
          {mode !== "reset" && <>
            <label>Password {mode === "register" && "(at least 12 characters)"}</label>
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "register" ? "new-password" : "current-password"} />
          </>}
        </>}

        {mode === "login" && <>
          <p><button className="btn block" disabled={busy || !phoneOk || !password}
            onClick={() => run(async () => {
              const t = await api.login(normalizeGhanaPhone(phone), password);
              setTokens(t); nav(returnTo);
            })}>Sign in</button></p>
          <p className="hint">
            <button className="btn ghost" onClick={() => switchMode("reset")}>Forgot your password?</button></p>
          <p className="hint">New to YenkoPa?{" "}
            <button className="btn ghost" onClick={() => switchMode("register")}>Create account</button></p>
        </>}
        {mode === "register" && <>
          <p><button className="btn block" disabled={busy || !phoneOk || password.length < 12 || fullName.trim().length < 2}
            onClick={() => run(async () => {
              const r = await api.register(normalizeGhanaPhone(phone), password, fullName.trim());
              setMsg(r.message); setMode("otp");
            })}>Send SMS code</button></p>
          <p className="hint">Already have an account?{" "}
            <button className="btn ghost" onClick={() => switchMode("login")}>Sign in</button></p>
        </>}
        {mode === "otp" && <>
          {codeInput}
          <p><button className="btn block" disabled={busy || !isValidOtp(code)}
            onClick={() => run(async () => {
              await api.verifyPhone(normalizeGhanaPhone(phone), code);
              const t = await api.login(normalizeGhanaPhone(phone), password);
              setTokens(t); nav(returnTo);
            })}>Verify & sign in</button></p>
          <p className="hint">No code? Wait a minute, then{" "}
            <button className="btn ghost" onClick={() => switchMode("register")}>request a new one</button></p>
        </>}
        {mode === "reset" && <>
          <p><button className="btn block" disabled={busy || !phoneOk}
            onClick={() => run(async () => {
              const r = await api.requestPasswordReset(normalizeGhanaPhone(phone));
              setMsg(r.message); setMode("reset-confirm");
            })}>Send SMS code</button></p>
          <p className="hint">Remembered it?{" "}
            <button className="btn ghost" onClick={() => switchMode("login")}>Sign in</button></p>
        </>}
        {mode === "reset-confirm" && <>
          {codeInput}
          <label>New password (at least 12 characters)</label>
          <input type="password" value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            autoComplete="new-password" />
          <p><button className="btn block"
            disabled={busy || !isValidOtp(code) || newPassword.length < 12}
            onClick={() => run(async () => {
              await api.confirmPasswordReset(
                normalizeGhanaPhone(phone), code, newPassword);
              setPassword(""); setNewPassword(""); setCode("");
              setMode("login");
              setMsg("Password reset. Sign in with your new password.");
            })}>Reset password</button></p>
          <p className="hint">No code? Wait a minute, then{" "}
            <button className="btn ghost" onClick={() => switchMode("reset")}>request a new one</button></p>
        </>}
      </section>
    </main>
  );
}
