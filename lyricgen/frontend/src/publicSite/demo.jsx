import React from "react";
import { pages, languages } from "./catalog";
import { demoCopy } from "./demoCopy";

export const mediaDir = "/demo/primera-luz";
export function Demo({ lang, kind }) {
  const c = demoCopy[lang];
  const guide = kind === "guide";
  return <main className="shell demo-page">
    <header><a href={pages.home[lang]}>Genly</a><nav aria-label="ES / EN / PT">{languages.map(l =>
      <a hrefLang={l} key={l} href={pages[kind][l]} aria-current={l === lang ? "page" : undefined}>{l.toUpperCase()}</a>)}</nav></header>
    <article><h1>{c[kind]}</h1><p>{guide ? c.intro : c.brief}</p>
      <video controls playsInline preload="none" width="1280" height="720" aria-label={c.play} poster={mediaDir+"/thumbnail.jpg"} src={mediaDir+"/lyric.mp4"}>
        <track default kind="captions" srcLang="es" label="Español" src={mediaDir+"/lyrics.vtt"} />
      </video>
      {guide ? <ol>{c.steps.map(step => <li key={step}>{step}</li>)}</ol> : <p>{c.review}</p>}
      <h2>{c.lyrics}</h2><ol lang="es">{["00:00 · Primera luz", "00:07,5 · Despierta el mar", "00:15 · Mi voz dibuja", "00:22,5 · Un nuevo lugar"].map(line => <li key={line}>{line}</li>)}</ol>
      <h2>{c.files}</h2><ul>{[["WAV","primera-luz.wav"],["MP4 · 16:9","lyric.mp4"],["MP4 · 9:16","vertical.mp4"],["JPG · 1280×720","thumbnail.jpg"]].map(([label,file]) =>
        <li key={file}><a download href={mediaDir+"/"+file}>{label}</a></li>)}</ul>
      <p>{c.credit}</p><a className="button primary" href={guide ? "/login?mode=register" : pages.studio[lang]+"#consulta"}>{guide ? c.start : c.contact}</a>
      <p><a href={guide ? pages.example[lang] : pages.guide[lang]}>{guide ? c.example : c.guide}</a></p>
    </article></main>;
}
