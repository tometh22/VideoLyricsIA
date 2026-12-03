import { readFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { pages } from "../src/publicSite/catalog.js";
import { resolvePublicRequest, applicationRoutes } from "../src/publicSite/routing.js";

const html = file => readFile(file, "utf8");
export function publicSite() {
  return {
    name: "genly-public-routes",
    configureServer(server) {
      server.middlewares.use(async (req,res,next) => {
        if (!req.url || !["HEAD","GET"].includes(req.method)) return next();
        try {
          const url = new URL(req.url,"http://localhost");
          const route = resolvePublicRequest(url);
          if (!route) {
            // Document navigation uses the editor entry even when a path such
            // as /settings also has a same-origin JSON API behind Vite.
            if (req.headers.accept?.includes("text/html") && applicationRoutes.some(pattern=>pattern.test(url.pathname))) {
              req.url = "/index.html" + url.search;
            }
            return next();
          }
          if (route.redirect) {
            const dest = new URL(route.redirect);
            res.writeHead(308,{Location:dest.pathname+dest.search+dest.hash}).end();
            return;
          }
          if (route.private) { req.url = "/index.html"+url.search; return next(); }
          const [kind, variants] = Object.entries(pages).find(([,v])=>Object.values(v).includes(url.pathname));
          const lang = Object.keys(variants).find(l=>variants[l]===url.pathname);
          const { doc, renderDocument } = await import("./public-documents.mjs");
          const { renderPublic } = await server.ssrLoadModule("/src/publicSite/render.jsx");
          const [homeTemplate,studioTemplate,privacyTemplate,appHtml] = await Promise.all([
            html("marketing.html"),html("public/sellos/index.html"),html("public/privacidad/index.html"),html("index.html"),
          ]);
          const page = renderDocument({kind,lang,homeTemplate,studioTemplate,privacyTemplate,
            app:doc(appHtml),asset:src=>"/"+src,renderPublic,production:false});
          res.setHeader("Content-Type","text/html; charset=utf-8");
          res.end(await server.transformIndexHtml(url.pathname,page));
        } catch (err) { next(err); }
      });
    },
    configurePreviewServer(server) {
      server.middlewares.use((req,res,next)=>{
        const url = new URL(req.url,"http://localhost");
        const result = resolvePublicRequest(url);
        if (result?.redirect) {
          const dest = new URL(result.redirect);
          res.writeHead(308,{Location:dest.pathname+dest.search+dest.hash}).end();
          return;
        }
        if (result || applicationRoutes.some(r=>r.test(url.pathname))) req.url=result?.file || "/app-shell.html";
        else if (!existsSync("dist"+url.pathname) && !existsSync("dist"+url.pathname+"/index.html")) {
          res.writeHead(404,{"Content-Type":"text/html"});
          html("dist/404.html").then(text=>res.end(text),next);
          return;
        }
        next();
      });
    },
  };
}
