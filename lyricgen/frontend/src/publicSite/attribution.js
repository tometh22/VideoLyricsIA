import { publicPaths } from "./catalog";

const key = "genly_marketing_entry";
const sources = ["google", "bing", "chatgpt", "perplexity", "copilot", "other", "unknown"];

export function entryAttribution() {
  try {
    const entry = JSON.parse(sessionStorage.getItem(key));
    if (entry && publicPaths.includes(entry.entry_page) && sources.includes(entry.source)
        && ["es", "en", "pt"].includes(entry.language)) return entry;
  } catch { /* Storage can be disabled. */ }
  return {};
}

export function rememberEntry() {
  if (entryAttribution().entry_page || !publicPaths.includes(location.pathname)) return;
  const campaign = new URLSearchParams(location.search).get("utm_source")?.toLowerCase();
  let source = sources.includes(campaign) ? campaign : "unknown";
  if (campaign && source === "unknown") source = "other";
  if (!campaign && document.referrer) {
    const host = new URL(document.referrer).hostname;
    if (host === location.hostname) return;
    source = sources.find(s => host === s + ".com" || host.endsWith("." + s + ".com"))
      || (/^(www\.)?google\.(?:[a-z]{2}|com\.[a-z]{2}|co\.[a-z]{2})$/.test(host) ? "google" : undefined)
      || (host === "copilot.microsoft.com" ? "copilot" : undefined)
      || (host.endsWith(".perplexity.ai") || host === "perplexity.ai" ? "perplexity" : "other");
  }
  try {
    sessionStorage.setItem(key, JSON.stringify({ entry_page: location.pathname, language: document.documentElement.lang, source }));
  } catch { /* Attribution is optional. */ }
}

// Anonymous, bounded counters. Failure cannot block a CTA or change lead state.
export function countInteraction(action) {
  if (!publicPaths.includes(location.pathname) || navigator.globalPrivacyControl) return;
  void fetch((import.meta.env.VITE_API_URL || "") + "/api/marketing/interactions", {
    method: "POST", keepalive: true, credentials: "omit", referrerPolicy: "no-referrer",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({action, page: location.pathname, source: entryAttribution().source || "unknown"}),
  }).catch(() => {});
}
