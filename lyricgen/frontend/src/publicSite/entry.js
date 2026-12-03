import { rememberEntry } from "./attribution";
rememberEntry();
try { localStorage.setItem("genly_lang", document.documentElement.lang); } catch { /* optional */ }
