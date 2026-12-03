import { pages, origin } from "./catalog.js";

const legacyHosts = new Set(["www.genly.pro", "genly.pro"]);
const callbacks = ["verify_email", "reset_password", "billing", "view"];

export function resolvePublicRequest(url, { redirectHosts = false } = {}) {
  const path = url.pathname.replace(/\/index\.html$/, "/").replace(/\/+$/, "") || "/";
  if (path === "/" && callbacks.some(key => url.searchParams.has(key))) return { file: "/app-shell.html", private: true };
  const group = Object.values(pages).find(variants => Object.values(variants).includes(path));
  if (!group && path !== "/privacy") return null;

  const dest = new URL(url);
  let canonical = path === "/privacy" ? "/privacidad" : path;
  const lang = dest.searchParams.get("lang");
  if (group && Object.hasOwn(group, lang)) {
    canonical = group[lang];
    dest.searchParams.delete("lang");
  }
  dest.pathname = canonical;
  if (path === "/privacy") dest.hash = "en";
  // Legacy sessions live in origin-scoped localStorage. The home bootstrap
  // marks anonymous visitors before the edge may move them across origins.
  if (redirectHosts && legacyHosts.has(url.hostname) && (path !== "/" || url.searchParams.get("genly_guest") === "1")) {
    dest.searchParams.delete("genly_guest");
    dest.protocol = "https:";
    dest.host = new URL(origin).host;
  }
  if (dest.href !== url.href) return { redirect: dest.href };
  return { file: canonical === "/" ? "/index.html" : canonical + "/index.html" };
}

export const applicationRoutes = [
  /^\/(?:login|new|dashboard|team|my-tasks|generating|history|account|staff|settings)$/,
  /^\/(?:review|campaigns|videos)(?:\/[^/]+)?$/,
  /^\/videos\/[^/]+\/(?:edit-lyrics|variant)$/,
  /^\/admin(?:\/cola)?$/, /^\/(?:annotate|v)\/[^/]+$/,
];
