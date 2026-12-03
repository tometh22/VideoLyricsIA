import React, { useState } from "react";
import { bannerDismissKey } from "../lib/serviceStatus";
import { hydrateRoot } from "react-dom/client";
import Landing from "../components/LandingView";
import { rememberEntry, countInteraction } from "./attribution";
import { useServiceStatusSummary } from "../hooks/useServiceStatusSummary";

export function PublicHome({ lang }) {
  const summary = useServiceStatusSummary();
  const status = { es: "Ver estado del servicio", en: "View service status", pt: "Ver status do serviço" }[lang];
  const [dismissed, setDismissed] = useState(null);
  const key = bannerDismissKey(summary);
  let stored = false;
  try { stored = !!key && localStorage.getItem(key) === "1"; } catch { /* optional */ }
  const autoTitle = {es:"Problemas en el servicio", en:"Service disruption", pt:"Problemas no serviço"}[lang];
  const close = {es:"Cerrar",en:"Dismiss",pt:"Fechar"}[lang];
  const banner = summary?.banner && key && dismissed !== key && !stored && <aside className="hm-shell hm-incident" role="status">
    <strong>{summary.incident?.title || autoTitle}</strong>
    <a href={summary.incident ? "/status?incident=" + encodeURIComponent(summary.incident.id) : "/status"}>{status}</a>
    <button type="button" aria-label={close} onClick={() => {
      try { localStorage.setItem(key, "1"); } catch { /* optional */ }
      setDismissed(key);
    }}>×</button>
  </aside>;
  return <Landing lang={lang} banner={banner} />;
}

if (typeof document !== "undefined") {
  const lang = document.documentElement.lang;
  let loggedIn = false;
  try {
    loggedIn = !!localStorage.getItem("genly_token");
    if (!loggedIn) localStorage.setItem("genly_lang", lang);
  } catch { /* Public pages work without storage. */ }
  if (loggedIn) location.replace("/dashboard");
  else {
    const url = new URL(location.href);
    const historic = ["genly.pro", "www.genly.pro"].includes(url.hostname);
    if (historic && import.meta.env.VITE_PUBLIC_HOST_REDIRECTS === "1" && !url.searchParams.has("genly_guest")) {
      url.searchParams.set("genly_guest", "1");
      location.replace(url.href);
    } else {
      rememberEntry();
      countInteraction("view");
    }
    hydrateRoot(document.getElementById("root"), <PublicHome lang={lang} />);
  }
}
