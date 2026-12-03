// Render the same React tree that hydrates the public home. Studio's existing
// editorial HTML is also the Spanish source for its two translated documents.
import { readFile, writeFile, mkdir, rm } from "node:fs/promises";
import { dirname, join } from "node:path";
import { createHash } from "node:crypto";
import { createServer } from "vite";
import { doc, meta, serialize, renderDocument } from "./public-documents.mjs";
import { pages, origin } from "../src/publicSite/catalog.js";

const dist = "dist";
const read = file => readFile(file, "utf8");
const production = process.env.VERCEL_ENV === "production" ||
  (!process.env.VERCEL_ENV && process.env.PUBLIC_INDEXABLE === "1");
const manifest = JSON.parse(await read(join(dist, ".vite/manifest.json")));
const asset = src => "/" + manifest[src].file;
const app = doc(await read(join(dist, "index.html")));
const build = process.env.VERCEL_DEPLOYMENT_ID || createHash("sha256")
  .update(JSON.stringify(manifest)).digest("hex").slice(0, 24);
await writeFile(join(dist, "build.json"), JSON.stringify({ build }));
const homeTemplate = await read(join(dist, "marketing.html"));
const studioTemplate = await read(join(dist, "sellos/index.html"));
const privacyTemplate = await read(join(dist, "privacidad/index.html"));
async function save(path, html) {
  const file = join(dist, path, "index.html");
  await mkdir(dirname(file), { recursive: true });
  await writeFile(file, html);
}
meta(app, "genly-build", build);
await writeFile(join(dist, "app-shell.html"), serialize(app));
await rm(join(dist, "marketing.html"));

const ssr = await createServer({optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false,watch:null},appType:"custom"});
try {
  const { renderPublic } = await ssr.ssrLoadModule("/src/publicSite/render.jsx");
  for (const [kind, variants] of Object.entries(pages)) {
    for (const [lang,path] of Object.entries(variants)) {
      const html = renderDocument({kind,lang,homeTemplate,studioTemplate,privacyTemplate,app,asset,renderPublic,production});
      await save(path,html);
    }
  }
} finally { await ssr.close(); }
const urls = Object.values(pages).flatMap(Object.values);
await writeFile(join(dist,"sitemap.xml"),'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+urls.map(p=>'  <url><loc>'+origin+p+'</loc></url>').join('\n')+'\n</urlset>\n');
