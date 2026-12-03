export const origin = "https://app.genly.pro";
export const languages = ["es", "en", "pt"];
export const pages = {
  home: { es: "/", en: "/en", pt: "/pt" },
  studio: { es: "/sellos", en: "/labels", pt: "/gravadoras" },
  guide: { es: "/guias/sincronizar-letra", en: "/guides/sync-lyrics", pt: "/guias/sincronizar-letra-pt" },
  example: { es: "/casos/primera-luz", en: "/cases/first-light", pt: "/casos/primeira-luz" },
  privacy: { es: "/privacidad" },
  status: { es: "/status" },
};
export const publicPaths = Object.values(pages).flatMap(Object.values);
