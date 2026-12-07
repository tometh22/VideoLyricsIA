# Modificaciones sobre jassub 2.5.38

Esta carpeta es jassub 2.5.38 (https://github.com/ThaUnknown/jassub) con un
cambio: se quitó la dependencia `rvfc-polyfill` (GPL-3.0). `src/jassub.ts`,
`dist/jassub.js` y `dist/jassub.d.ts` importan `rvfc-stub` en su lugar.

`rvfc-stub` es código original (MIT) en `../rvfc-stub`. No deriva del
polyfill GPL. El resto del runtime no se tocó. Se quitaron `devDependencies`
y scripts de desarrollo de esta copia: no forman parte del paquete publicado
y npm los instalaba al enlazar la carpeta.

La licencia de jassub no cambia. La cláusula `(FTL OR GPL-2.0-or-later)` es
la de FreeType; este proyecto usa la opción FTL, no la GPL.
