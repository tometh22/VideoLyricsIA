import { JSDOM } from "jsdom";
import { pages, origin } from "../src/publicSite/catalog.js";
import { english, portuguese } from "../src/publicSite/studioCopy.js";

export const doc = html => new JSDOM(html).window.document;
const shell = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="/brand/favicon.ico"></head><body></body></html>';
export const serialize = d => "<!doctype html>\n" + d.documentElement.outerHTML;
function element(d, tag, attrs) {
  const e = d.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}
export function meta(d, name, content) {
  const attr = name.startsWith("og:") ? "property" : "name";
  const e = d.head.querySelector(`meta[${attr}="${name}"]`) || d.head.appendChild(element(d, "meta", {[attr]: name}));
  e.setAttribute("content", content);
}
function script(d, src) { d.body.appendChild(element(d, "script", { type: "module", src })); }
function link(d, attrs) { d.head.appendChild(element(d, "link", attrs)); }
function metadata(d, kind, lang, description, production) {
  const url = origin + pages[kind][lang];
  const image = origin + (kind === "example" || kind === "guide" ? "/demo/primera-luz/thumbnail.jpg" : "/landing/hero/estilos-genly.jpg");
  d.documentElement.lang = lang;
  link(d, {rel: "canonical", href: url});
  if (Object.keys(pages[kind]).length > 1) {
    for (const [language,path] of Object.entries({...pages[kind], "x-default": pages[kind].es}))
      link(d, {rel: "alternate", hreflang: language, href: origin + path});
  }
  for (const [name,content] of Object.entries({
    description, robots: production ? "index,follow,max-image-preview:large" : "noindex,follow",
    "og:type": "website", "og:url":url, "og:site_name":"Genly", "og:title":d.title,
    "og:description":description, "og:image":image, "og:locale":{es:"es_AR",en:"en_US",pt:"pt_BR"}[lang],
    "twitter:card":"summary_large_image", "twitter:title":d.title,"twitter:description":description,"twitter:image":image,
  })) meta(d,name,content);
  const org = {"@id":origin+"/#organization"};
  const graph = [{"@type":"Organization", ...org, name:"Genly", legalName:"FyraPower, LLC",
    url:origin+"/", logo:origin+"/brand/genly-logo-color.png", email:"tomas@genly.pro"},
    {"@type":"WebSite","@id":origin+"/#website",name:"Genly",url:origin+"/",publisher:org,inLanguage:["es","en","pt"]},
    {"@type":"WebPage","@id":url+"#page",url,name:d.title,description,inLanguage:lang,isPartOf:{"@id":origin+"/#website"}}];
  if (kind === "home") graph.push({"@type":"SoftwareApplication",name:"Genly Platform",url,description,
    applicationCategory:"MultimediaApplication", operatingSystem:"Web",publisher:org});
  if (kind === "studio") graph.push({"@type":"Service",name:"Genly Studio",url,description,provider:org});
  const faq = [...d.querySelectorAll("details")].filter(e=>e.querySelector("summary") && e.querySelector("p"));
  if (faq.length) graph.push({"@type":"FAQPage","@id":url+"#faq",inLanguage:lang,
    mainEntity:faq.map(e=>({"@type":"Question",name:e.querySelector("summary").textContent,
      acceptedAnswer:{"@type":"Answer",text:e.querySelector("p").textContent}}))});
  if (kind === "example") graph.push({"@type":"VideoObject",name:d.title,description,thumbnailUrl:image,
    contentUrl:origin+"/demo/primera-luz/lyric.mp4",duration:"PT30S",uploadDate:"2026-12-03T00:00:00-03:00",creator:org});
  const ld = element(d,"script",{type:"application/ld+json"});
  ld.textContent = JSON.stringify({"@context":"https://schema.org","@graph":graph}).replaceAll("<","\\u003c");
  d.head.appendChild(ld);
}

const studioMeta = {
  es:["Genly para sellos — Lyric videos para tu catálogo y lanzamientos","Hacemos lyric videos, cortes verticales y miniaturas para sellos. Vos aprobás cada pieza, nosotros la hacemos y revisamos la letra."],
  en:["Genly for labels — Lyric videos for your catalog and releases","We produce lyric videos, vertical edits and thumbnails for labels. Your team approves each delivery and we review the lyrics."],
  pt:["Genly para gravadoras — Lyric videos para o seu catálogo e lançamentos","Produzimos lyric videos, cortes verticais e miniaturas para gravadoras. Sua equipe aprova as entregas e nós revisamos a letra."],
};
function studio(lang, studioTemplate, asset) {
  const d = doc(studioTemplate);
  if (lang !== "es") {
    const copy = lang === "en" ? english : portuguese;
    for (const n of d.querySelectorAll("[data-i18n]")) {
      if (!Object.hasOwn(copy,n.dataset.i18n)) throw new Error("Missing Studio copy: "+n.dataset.i18n);
      n.innerHTML = copy[n.dataset.i18n];
    }
  }
  d.title = studioMeta[lang][0];
  d.querySelector("#navigation").ariaLabel = {es:"Principal",en:"Main",pt:"Principal"}[lang];
  d.querySelector("#menu-toggle").ariaLabel = {es:"Abrir o cerrar menú",en:"Toggle menu",pt:"Abrir ou fechar menu"}[lang];
  d.querySelector("#feature-video").ariaLabel = {es:"Ocho estilos de letra",en:"Eight lyric styles",pt:"Oito estilos de letra"}[lang];
  d.querySelector('script[type="module"]').src = asset("src/publicSite/studio.js");
  for (const a of d.querySelectorAll(".brand")) a.href = pages.home[lang];
  d.querySelector(`[data-lang="${lang}"]`).setAttribute("aria-current","page");
  const caseLink = element(d,"a",{href:pages.example[lang]});
  caseLink.textContent = {es:"Ver el caso Primera luz",en:"Explore the First Light case study",pt:"Ver o caso Primeira luz"}[lang];
  d.querySelector("#trabajo").appendChild(caseLink);
  return d;
}


export function renderDocument({kind,lang,homeTemplate,studioTemplate,privacyTemplate,app,asset,renderPublic,production}) {
  let d, description;
  if (kind === "studio") {
    d = studio(lang,studioTemplate,asset);
    description = studioMeta[lang][1];
  } else if (kind === "privacy") {
    d = doc(privacyTemplate);
    description = d.querySelector('meta[name="description"]').content;
  } else if (kind === "status") {
    d = doc(serialize(app));
    d.title = "Estado del servicio de Genly";
    description = "Disponibilidad e incidentes de los servicios de Genly.";
    d.querySelector("#root").innerHTML = '<main><h1>Estado del servicio de Genly</h1><p>Consultá las incidencias y la disponibilidad en vivo al activar JavaScript.</p><a href="/">Genly</a></main>';
  } else {
    d = doc(kind === "home" ? homeTemplate : shell);
    const page = renderPublic(kind,lang);
    d.title = page.title;
    description = page.description;
    if (kind === "home") d.querySelector("#root").innerHTML = page.html;
    else {
      d.body.innerHTML = page.html;
      link(d,{rel:"stylesheet",href:"/sellos/style.css"});
      script(d,asset("src/publicSite/entry.js"));
    }
  }
  metadata(d,kind,lang,description,production);
  return serialize(d);
}
