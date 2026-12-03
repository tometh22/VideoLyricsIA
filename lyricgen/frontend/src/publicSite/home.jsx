import React from "react";
import { hydrateRoot } from "react-dom/client";
import Landing from "../components/LandingView";
import { rememberEntry } from "./attribution";
import { useServiceStatusSummary } from "../hooks/useServiceStatusSummary";

export function PublicHome({ lang }) {
  const summary = useServiceStatusSummary();
  const status = { es: "Ver estado del servicio", en: "View service status", pt: "Ver status do serviço" }[lang];
  const banner = summary?.banner && <aside className="hm-shell" role="status">
    <a href="/status">{summary.incident?.title} {status}</a>
  </aside>;
  return <Landing lang={lang} banner={banner} />;
}

if (typeof document !== "undefined") {
  const lang = document.documentElement.lang;
  let loggedIn = false;
  try {
    loggedIn = !!localStorage.getItem("genly_token");
    localStorage.setItem("genly_lang", lang);
  } catch { /* Public pages work without storage. */ }
  if (loggedIn) location.replace("/dashboard");
  else {
    if (["genly.pro", "www.genly.pro"].includes(location.hostname)
        && import.meta.env.VITE_PUBLIC_HOST_REDIRECTS === "1" && navigator.cookieEnabled
        && !document.cookie.includes("genly_public_guest=1")) {
      document.cookie = "genly_public_guest=1; Path=/; Max-Age=90; SameSite=Lax; Secure";
      if (document.cookie.includes("genly_public_guest=1")) location.reload();
    }
    rememberEntry();
    hydrateRoot(document.getElementById("root"), <PublicHome lang={lang} />);
  }
}
