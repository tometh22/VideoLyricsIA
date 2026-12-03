import { entryAttribution } from "../publicSite/attribution";
import { useState } from "react";
import { useI18n } from "../i18n";
import BrandLockup from "./BrandLockup";
import { fetchWithTimeout } from "../fetchWithTimeout";

const API = import.meta.env.VITE_API_URL || "";

// Retries on timeout (backend cold start / slow mobile network).
// Fails immediately on any server response (4xx/5xx) to avoid
// locking accounts with repeated bad-credential attempts.
// onRetry(attempt) lets the UI show progress while retrying.
async function fetchWithRetry(url, opts, { timeout = 30000, maxAttempts = 3, onRetry } = {}) {
  let lastErr;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    if (attempt > 1) onRetry?.(attempt);
    try {
      return await fetchWithTimeout(url, opts, timeout);
    } catch (err) {
      lastErr = err;
      if (err.name !== "TimeoutError") throw err;
    }
  }
  throw lastErr;
}

export default function LoginPage({ onLogin, onBack, resetToken, onResetComplete }) {
  const { t, lang, setLang } = useI18n();
  const [mode, setMode] = useState(resetToken ? "reset_password" : new URLSearchParams(location.search).get("mode") === "register" ? "register" : "login"); // login, register, forgot, reset_sent, reset_password, reset_done
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [retryMsg, setRetryMsg] = useState("");
  const [message, setMessage] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const handleLogin = async (e) => {
    e.preventDefault();
    if (!username.trim() || !password.trim()) return;
    setLoading(true);
    setError("");
    setRetryMsg("");
    try {
      const res = await fetchWithRetry(`${API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: username.trim(), password }),
      }, { onRetry: (n) => setRetryMsg(`Servidor arrancando, reintentando (${n}/3)...`) });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || t("login.error"));
      }
      const data = await res.json();
      onLogin(data.token, data.user);
    } catch (err) {
      setError(err.name === "TimeoutError"
        ? "El servidor no responde. Verificá tu conexión e intentá de nuevo."
        : err.message);
    } finally {
      setLoading(false);
      setRetryMsg("");
    }
  };

  const handleRegister = async (e) => {
    e.preventDefault();
    if (!username.trim() || !password.trim()) return;
    if (password !== confirmPassword) {
      setError(t("login.passwords_mismatch"));
      return;
    }
    if (password.length < 8) {
      setError(t("login.password_min"));
      return;
    }
    setLoading(true);
    setError("");
    try {
      const res = await fetchWithRetry(`${API}/auth/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: username.trim(), password, email: email.trim(), ...entryAttribution() }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || t("login.register_error"));
      }
      const data = await res.json();
      onLogin(data.token, data.user);
    } catch (err) {
      setError(err.name === "TimeoutError"
        ? "El servidor no responde. Verificá tu conexión e intentá de nuevo."
        : err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleResetPassword = async (e) => {
    e.preventDefault();
    if (!password.trim()) return;
    if (password !== confirmPassword) {
      setError(t("login.passwords_mismatch"));
      return;
    }
    if (password.length < 8) {
      setError(t("login.password_min"));
      return;
    }
    setLoading(true);
    setError("");
    try {
      const res = await fetchWithTimeout(`${API}/auth/reset-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: resetToken, password }),
      }, 15000);
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || t("login.reset_invalid"));
      }
      const data = await res.json();
      setMessage(data.message || t("login.reset_done"));
      setMode("reset_done");
      onResetComplete?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleForgotPassword = async (e) => {
    e.preventDefault();
    if (!email.trim()) return;
    setLoading(true);
    setError("");
    try {
      const res = await fetchWithTimeout(`${API}/auth/forgot-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), ...entryAttribution() }),
      }, 15000);
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        if (res.status === 429) throw new Error(t("login.forgot_rate_limited"));
        if (res.status >= 500) throw new Error(t("login.forgot_server_error"));
        throw new Error(data.detail || t("login.forgot_request_error"));
      }
      await res.json().catch(() => ({}));
      setMessage(t("login.reset_sent"));
      setMode("reset_sent");
    } catch (err) {
      setError(err?.name === "TimeoutError"
        ? t("login.forgot_network_error")
        : err?.message || t("login.forgot_network_error"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-layout min-h-screen bg-surface relative overflow-hidden">
      <div className="fixed inset-0 pointer-events-none">
        <div className="absolute top-[-20%] left-[10%] w-[700px] h-[700px] bg-brand/[0.05] rounded-full blur-[150px]" />
        <div className="absolute bottom-[-10%] right-[5%] w-[500px] h-[500px] bg-brand-light/[0.04] rounded-full blur-[120px]" />
        <div className="absolute top-[40%] right-[20%] w-[300px] h-[300px] bg-accent/[0.03] rounded-full blur-[100px]" />
      </div>

      {/* Top bar */}
      <div className="fixed top-0 left-0 right-0 z-20 flex items-center justify-between px-6 py-4">
        {onBack && (
          <button onClick={onBack} className="flex items-center gap-2 text-sm text-gray-400 hover:text-white transition-colors">
            <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
              <path d="M19 12H5M12 19l-7-7 7-7" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
            {t("detail.back")}
          </button>
        )}
        <div className="flex items-center gap-1 ml-auto">
          {["es", "en", "pt"].map((code) => (
            <button
              key={code}
              onClick={() => setLang(code)}
              className={`text-[10px] font-bold px-2.5 py-1.5 rounded-lg transition-all uppercase
                ${lang === code ? "text-white bg-white/10" : "text-gray-600 hover:text-gray-400"}`}
            >
              {code}
            </button>
          ))}
        </div>
      </div>

      <section className="auth-brand-panel">
        <div className="auth-brand-content">
          <BrandLockup size="lg" priority />
          <p>{t("login.platform")}</p>
          <div className="auth-video-preview" aria-hidden="true">
            <video autoPlay muted loop playsInline src="/samples/ex1.mp4" />
          </div>
        </div>
      </section>

      <section className="auth-form-panel">
      <div className="relative z-10 w-full max-w-[440px] animate-fade-in">
        {/* Logo — full lockup per brand kit §10 (auth screens use the
            full lockup, not the mark only). */}
        <div className="auth-mobile-logo text-center mb-7">
          <BrandLockup size="lg" className="mx-auto mb-3" />
          <p className="text-xs text-ink-secondary">{t("login.platform")}</p>
        </div>

        {/* Card */}
        <div className="auth-card">
          {/* Login */}
          {mode === "login" && (
            <>
              <h2 className="text-base font-bold mb-1">{t("login.title")}</h2>
              <p className="text-xs text-gray-500 mb-5">{t("login.subtitle")}</p>
              <form onSubmit={handleLogin} className="space-y-3">
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.username")}</label>
                  <input type="text" value={username} onChange={(e) => setUsername(e.target.value)}
                    className="input-field" placeholder={t("login.username_placeholder")}
                    autoComplete="username" autoFocus />
                </div>
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.password")}</label>
                  <div className="relative">
                    <input type={showPassword ? "text" : "password"} value={password} onChange={(e) => setPassword(e.target.value)}
                      className="input-field pr-16" placeholder={t("login.password_placeholder")}
                      autoComplete="current-password" />
                    <button type="button" onClick={() => setShowPassword((value) => !value)} className="absolute inset-y-0 right-3 text-[11px] font-bold text-gray-500 hover:text-white" aria-label={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}>{showPassword ? "Ocultar" : "Ver"}</button>
                  </div>
                </div>
                {error && (
                  <div className="rounded-xl bg-red-500/10 border border-red-500/20 px-4 py-3">
                    <p className="text-sm text-red-400">{error}</p>
                  </div>
                )}
                <button type="submit" disabled={loading || !username.trim() || !password.trim()} className="btn-primary w-full mt-1">
                  {loading ? (
                    <span className="flex items-center justify-center gap-2">
                      <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                      {t("login.loading")}
                    </span>
                  ) : t("login.submit")}
                </button>
              </form>
              <div className="mt-6 space-y-3 text-center">
                <button onClick={() => { setMode("register"); setError(""); }}
                  className="text-sm text-brand hover:text-brand-light transition-colors">
                  {t("login.no_account")}
                </button>
                <br />
                <button onClick={() => { setMode("forgot"); setError(""); }}
                  className="text-xs text-gray-500 hover:text-gray-300 transition-colors">
                  {t("login.forgot_password")}
                </button>
              </div>
            </>
          )}

          {/* Register */}
          {mode === "register" && (
            <>
              <h2 className="text-base font-bold mb-1">{t("login.register_title")}</h2>
              <p className="text-xs text-gray-500 mb-5">{t("login.register_subtitle")}</p>
              <form onSubmit={handleRegister} className="space-y-3">
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.username")}</label>
                  <input type="text" value={username} onChange={(e) => setUsername(e.target.value)}
                    className="input-field" placeholder={t("login.username_placeholder")} autoFocus />
                </div>
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">Email</label>
                  <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
                    className="input-field" placeholder="tu@email.com" />
                </div>
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.password")}</label>
                  <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                    className="input-field" placeholder={t("login.password_min")} />
                </div>
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.confirm_password")}</label>
                  <input type="password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)}
                    className="input-field" placeholder={t("login.confirm_password")} />
                </div>
                {error && (
                  <div className="rounded-xl bg-red-500/10 border border-red-500/20 px-4 py-3">
                    <p className="text-sm text-red-400">{error}</p>
                  </div>
                )}
                <button type="submit" disabled={loading || !username.trim() || !password.trim()}
                  className="btn-primary w-full mt-1">
                  {loading ? (
                    <span className="flex items-center justify-center gap-2">
                      <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                      {t("login.loading")}
                    </span>
                  ) : t("login.register_submit")}
                </button>
              </form>
              <div className="mt-6 text-center">
                <button onClick={() => { setMode("login"); setError(""); }}
                  className="text-sm text-gray-500 hover:text-gray-300 transition-colors">
                  {t("login.has_account")}
                </button>
              </div>
            </>
          )}

          {/* Forgot password */}
          {mode === "forgot" && (
            <>
              <h2 className="text-base font-bold mb-1">{t("login.forgot_title")}</h2>
              <p className="text-xs text-gray-500 mb-5">{t("login.forgot_subtitle")}</p>
              <form onSubmit={handleForgotPassword} className="space-y-3">
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">Email</label>
                  <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
                    className="input-field" placeholder="tu@email.com" autoFocus />
                </div>
                {error && (
                  <div className="rounded-xl bg-red-500/10 border border-red-500/20 px-4 py-3">
                    <p className="text-sm text-red-400">{error}</p>
                  </div>
                )}
                <button type="submit" disabled={loading || !email.trim()} className="btn-primary w-full py-4 mt-2">
                  {loading ? (
                    <span className="flex items-center justify-center gap-2">
                      <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                    </span>
                  ) : t("login.send_reset")}
                </button>
              </form>
              <div className="mt-6 text-center">
                <button onClick={() => { setMode("login"); setError(""); }}
                  className="text-sm text-gray-500 hover:text-gray-300 transition-colors">
                  {t("login.back_to_login")}
                </button>
              </div>
            </>
          )}

          {/* Reset password form (came from email link) */}
          {mode === "reset_password" && (
            <>
              <h2 className="text-lg font-bold mb-1">{t("login.reset_title")}</h2>
              <p className="text-xs text-gray-500 mb-6">{t("login.reset_subtitle")}</p>
              <form onSubmit={handleResetPassword} className="space-y-4">
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.new_password")}</label>
                  <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                    className="input-field" placeholder={t("login.password_min")}
                    autoComplete="new-password" autoFocus />
                </div>
                <div>
                  <label className="block text-xs text-gray-400 mb-1.5 ml-1">{t("login.confirm_password")}</label>
                  <input type="password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)}
                    className="input-field" placeholder={t("login.confirm_password")}
                    autoComplete="new-password" />
                </div>
                {error && (
                  <div className="rounded-xl bg-red-500/10 border border-red-500/20 px-4 py-3">
                    <p className="text-sm text-red-400">{error}</p>
                  </div>
                )}
                <button type="submit" disabled={loading || !password.trim() || !confirmPassword.trim()}
                  className="btn-primary w-full py-4 mt-2">
                  {loading ? (
                    <span className="flex items-center justify-center gap-2">
                      <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                      {t("login.loading")}
                    </span>
                  ) : t("login.reset_submit")}
                </button>
              </form>
            </>
          )}

          {/* Reset done confirmation */}
          {mode === "reset_done" && (
            <div className="text-center py-4">
              <div className="w-14 h-14 mx-auto mb-4 rounded-2xl bg-accent/10 flex items-center justify-center">
                <svg className="w-7 h-7 text-accent" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              </div>
              <h2 className="text-lg font-bold mb-2">{t("login.reset_done_title")}</h2>
              <p className="text-sm text-gray-400 mb-6">{message}</p>
              <button onClick={() => {
                  setMode("login");
                  setError(""); setMessage("");
                  setPassword(""); setConfirmPassword("");
                }}
                className="btn-primary w-full py-4">
                {t("login.go_to_login")}
              </button>
            </div>
          )}

          {/* Reset sent confirmation */}
          {mode === "reset_sent" && (
            <div className="text-center py-4">
              <div className="w-14 h-14 mx-auto mb-4 rounded-2xl bg-accent/10 flex items-center justify-center">
                <svg className="w-7 h-7 text-accent" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              </div>
              <h2 className="text-lg font-bold mb-2">{t("login.reset_sent_title")}</h2>
              <p className="text-sm text-gray-400 mb-6">{message}</p>
              <button onClick={() => { setMode("login"); setError(""); setMessage(""); }}
                className="text-sm text-brand hover:text-brand-light transition-colors">
                {t("login.back_to_login")}
              </button>
            </div>
          )}
        </div>

        <p className="text-center text-[11px] text-gray-600 mt-8">{t("login.footer")}</p>
      </div>
      </section>
    </div>
  );
}
