# rvfc-stub

Reemplazo propio (MIT) de `rvfc-polyfill` (GPL-3.0). El código es original:
no copia ese polyfill.

En Chrome 83+, Firefox 100+ y Safari 15.4+ el método nativo ya existe y este
archivo no lo pisa. En el resto, programa el callback con
`requestAnimationFrame` y no vuelve a pintar hasta que cambia `currentTime`.

`vendor/jassub` (jassub 2.5.38 parcheado) lo importa en lugar del paquete GPL.
