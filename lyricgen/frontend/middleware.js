import { next, rewrite } from "@vercel/edge";
import { resolvePublicRequest, applicationRoutes } from "./src/publicSite/routing.js";

export default function middleware(request) {
  const url = new URL(request.url);
  const productionHost = ["app.genly.pro","genly.pro","www.genly.pro"].includes(url.hostname);
  const result = resolvePublicRequest(url, {
    redirectHosts: process.env.VITE_PUBLIC_HOST_REDIRECTS === "1",
    anonymousRoot: /(?:^|;\s*)genly_public_guest=1(?:;|$)/.test(request.headers.get("cookie") || ""),
  });
  const headers = {};
  if (!productionHost || result?.private || applicationRoutes.some(r => r.test(url.pathname))
      || url.pathname.startsWith("/muestra/") || url.pathname === "/app-shell.html") headers["X-Robots-Tag"] = "noindex, follow";
  if (result?.private) headers["Referrer-Policy"] = "no-referrer";
  if (result?.redirect) {
    headers.Location = result.redirect;
    headers["Cache-Control"] = "no-store";
    if (url.pathname === "/" && new URL(result.redirect).host !== url.host)
      headers["Set-Cookie"] = "genly_public_guest=; Max-Age=0; Path=/; SameSite=Lax; Secure";
    return new Response(null, {status:308, headers});
  }
  if (result?.file || applicationRoutes.some(r => r.test(url.pathname))) {
    url.pathname = result?.file || "/app-shell.html";
    return rewrite(url,{headers});
  }
  return next({headers});
}

export const config = { matcher: ["/((?!assets/|landing/|brand/|samples/|demo/|sellos/assets/).*)"] };
