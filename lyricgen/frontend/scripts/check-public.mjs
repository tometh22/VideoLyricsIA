import assert from "node:assert/strict";
import { readFile, access } from "node:fs/promises";
import { join } from "node:path";
import { JSDOM } from "jsdom";
import { origin, pages, publicPaths } from "../src/publicSite/catalog.js";
import { resolvePublicRequest, applicationRoutes } from "../src/publicSite/routing.js";

const sitemap = new JSDOM(await readFile("dist/sitemap.xml","utf8"),{contentType:"application/xml"}).window.document;
assert.deepEqual([...sitemap.querySelectorAll("loc")].map(e=>e.textContent).sort(),publicPaths.map(p=>origin+p).sort());
for (const [kind, variants] of Object.entries(pages)) {
  for (const [lang,path] of Object.entries(variants)) {
    const d = new JSDOM(await readFile(join("dist",path,"index.html"),"utf8"),{url:origin+path}).window.document;
    assert.equal(d.documentElement.lang,lang);
    assert.equal(d.querySelector('link[rel="canonical"]').href,origin+path);
    assert.ok(d.querySelector("h1")?.textContent.trim(),path);
    assert.ok(d.querySelector('meta[property="og:image"]').content);
    JSON.parse(d.querySelector('script[type="application/ld+json"]').textContent);
    if (Object.keys(variants).length>1) {
      for (const [l,p] of Object.entries(variants)) assert.equal(d.querySelector(`link[hreflang="${l}"]`).href,origin+p);
      assert.equal(d.querySelector('link[hreflang="x-default"]').href, origin+variants.es);
    }
    if (kind === "home") {
      assert.ok(d.querySelector(`a[href="${pages.studio[lang]}"]`));
      assert.ok(d.querySelector('a[href="/login?mode=register"]'));
      assert.ok(!d.querySelector('link[href*="sample-reef"],link[href*="i18n-"],link[href*="tour-vendor"],link[href*="fonts.googleapis"]'));
    }
    if (kind === "studio") {
      const pilot = d.querySelector(".plan.featured");
      assert.equal(pilot.querySelector(".plan-price strong").textContent, "25", path);
      const description = pilot.querySelector(".plan-desc").textContent;
      assert.match(description, /\b5\b.*\b5\b.*\b4\b.*\b20\b/, path);
      const files = [...pilot.querySelectorAll('.plan-list [data-i18n^="inc"]')];
      assert.equal(files.length, 4, path);
      assert.ok(files.every(file => /^5\s/.test(file.textContent)), path);
      const canvas = pilot.querySelector('[data-i18n="incCanvas"]').textContent;
      assert.ok(canvas.includes(d.querySelector('#entrega [data-i18n="fCanvas"]').textContent), path);
    }
    for (const a of d.querySelectorAll("a[href]")) {
      const u = new URL(a.href);
      if (u.origin!==origin || publicPaths.includes(u.pathname) || applicationRoutes.some(r=>r.test(u.pathname))) continue;
      await access(join("dist",u.pathname));
    }
  }
}
for (const key of ["verify_email","reset_password","view","billing"]) {
  assert.equal(resolvePublicRequest(new URL("https://genly.pro/?"+key+"=x"),{redirectHosts:true}).file,"/app-shell.html");
}
assert.equal(resolvePublicRequest(new URL(origin+"/labels/?lang=pt&utm_source=bing")).redirect,origin+"/gravadoras?utm_source=bing");
assert.equal(resolvePublicRequest(new URL(origin+"/privacy")).redirect,origin+"/privacidad#en");
assert.equal(resolvePublicRequest(new URL(origin+"/not-real")),null);
assert.equal(resolvePublicRequest(new URL("https://genly.pro/"),{redirectHosts:true}).file,"/index.html");
assert.equal(resolvePublicRequest(new URL("https://genly.pro/?genly_guest=1"),{redirectHosts:true}).redirect,origin+"/");
console.log("Verified HTML, metadata, links, sitemap and redirects for "+publicPaths.length+" pages.");
