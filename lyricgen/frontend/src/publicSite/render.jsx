import React from "react";
import { renderToString } from "react-dom/server";
import { PublicHome } from "./home";
import { COPY } from "../components/LandingView";
import { Demo } from "./demo";
import { demoCopy } from "./demoCopy";
export function renderPublic(kind, lang) {
  if (kind === "home") {
    const { metaTitle: title, metaDescription: description } = COPY[lang];
    return { title, description, html: renderToString(<PublicHome lang={lang} />) };
  }
  const c = demoCopy[lang];
  return { title: c[kind], description: kind === "guide" ? c.intro : c.brief,
    html: renderToString(<Demo lang={lang} kind={kind} />) };
}
