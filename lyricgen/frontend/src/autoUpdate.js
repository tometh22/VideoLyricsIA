export function initAutoUpdate({ pollMs = 10 * 60 * 1000, env = import.meta.env } = {}) {
  if (!env || !env.PROD) return; // dev: hashes churn, never reload
  if (typeof document === "undefined" || typeof fetch === "undefined") return;

  const build = document.querySelector('meta[name="genly-build"]')?.content;
  let pending = false;

  const fetchBuild = async () => {
    try {
      const res = await fetch("/build.json", { cache: "no-store" });
      if (!res.ok) return null;
      return (await res.json()).build;
    } catch {
      return null; // offline / transient — try again next tick
    }
  };

  const reloadOnce = () => {
    // Circuit breaker: never reload twice in quick succession (guards against a
    // CDN flapping old/new index.html mid-rollout).
    const last = parseInt(sessionStorage.getItem("__autoupdate_reload_at") || "0", 10);
    if (Date.now() - last < 60_000) return;
    sessionStorage.setItem("__autoupdate_reload_at", String(Date.now()));
    // Expected lifecycle, not an alert. Keep it as a replay breadcrumb
    // without forwarding it through the warn-level Sentry integration.
    // eslint-disable-next-line no-console
    console.info("[auto-update] new build detected — reloading to update");
    window.location.reload();
  };

  const check = async () => {
    const latest = await fetchBuild();
    if (!latest || !build) return;
    if (latest !== build) {
      pending = true;
      // Only apply while hidden so we never interrupt active editing.
      if (document.visibilityState === "hidden") reloadOnce();
    }
  };

  check();

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      if (pending) reloadOnce();
      else check();
    } else {
      check(); // returned to the tab — refresh the pending flag
    }
  });

  setInterval(check, pollMs);
}
