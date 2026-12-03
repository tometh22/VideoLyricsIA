import { rememberEntry, countInteraction } from "./attribution";
rememberEntry();
countInteraction("view");
try { localStorage.setItem("genly_lang", document.documentElement.lang); } catch { /* optional */ }
