# Portal de entregables UMG

Build estático compartido por `umg.genly.pro` y `umgchile.genly.pro`.
El dominio determina el país; la API valida el token y el destino de cada fila.

Argentina muestra las cinco categorías pedidas por UMG, además de **Todos los
entregables** y **Otros videos** para material histórico sin canal. La API
entrega la categoría guardada al publicar; el portal no la infiere del nombre
de archivo. Chile conserva su división actual.

Todos los videos publicados ofrecen **Generar y descargar** en ProRes,
incluidos lyrics y art tracks históricos sin master guardado. Un click prepara
el archivo, muestra **Preparando…** y descarga automáticamente al terminar.
Los masters existentes se descargan directamente. La primera preparación puede
tardar minutos según la duración y la cola; no se generan masters al abrir el
portal ni al publicar una campaña.

La generación usa el MP4 de la última versión publicada en ese portal,
preserva resolución/FPS y exporta ProRes 422 HQ con audio PCM 24 bits/48 kHz
estéreo. No usa archivos temporales ni masters de un Job que pueda contener
correcciones sin publicar. Una corrección publicada durante la preparación
cambia la identidad de la descarga y el portal sigue la nueva versión. Las publicaciones con un puntero al último render conservan ese modo: el caché se vincula al ETag del MP4, sin fijar una copia que deje de seguir correcciones.

Las tres rutas del flujo usan el mismo backend `/api/deliveries/`:

- `POST /{id}/download/{file_type}` verifica el archivo vigente y entrega una
  URL temporal, o indica que necesita preparación.
- `POST /{id}/prepare-prores` encola una exportación de la fuente publicada;
  deduplica solicitudes simultáneas y permite reintentar fallos.
- `GET /{id}/prepare-prores` consulta estado sin iniciar un render.

Los enlaces de ProRes (`umg_master`, `umg_short`) vencen a las 6 horas
(`PRORES_DOWNLOAD_URL_TTL_SECONDS`, entre 60 s y 7 días) para que Chrome pueda
reanudar una descarga cortada; el resto conserva 30 minutos
(`PORTAL_DOWNLOAD_URL_TTL_SECONDS`). La respuesta incluye `expires_in`.
Un doble click no abre dos descargas: el botón muestra **Preparando descarga…**
y después **Descarga iniciada** unos segundos, y queda **Reintentar descarga**
para pedir un enlace nuevo.

Los archivos grandes se transfieren directamente desde R2. El worker elimina
sus temporales locales; el master queda como caché en R2 y se puede regenerar
si expira. Este cambio no modifica políticas de retención ni borra material.

Para generar el shell, ejecutar `gen_page.py` con `DELIVERY_PASSWORD` o
`PORTAL_SHELL_SOURCE` apuntando al HTML vigente para conservar su acceso.
No guardar contraseñas ni `dist/` en Git. El template se incorporó desde la
versión existente del portal en `origin/main`; los cambios de esta rama afectan
el recorrido de descarga. El proyecto Vercel existente tiene su directorio
local en `/Users/tomi/genly-deliveries`.

Desplegar primero API y workers que incluyan `portal_prores.py`, verificar el
flujo en el entorno de prueba y después publicar el shell. Requiere ambos
deploys; cambiar sólo el HTML no habilita el backend. No necesita migraciones.

Validación de JavaScript: `node --test umg-portal/tests/download.test.cjs`.

### Antes de publicar el shell

`vercel.json` reescribe `/api/deliveries/*` a la API de producción
(`https://api.genly.pro`). El despliegue reemplaza la configuración entera: un
destino equivocado deja los dos portales sin listado ni descargas.

Partir siempre de lo que está en vivo. Con el HTML vigente como
`PORTAL_SHELL_SOURCE`, el build de esta carpeta tiene que diferir del vivo sólo
en el cambio que se quiere publicar (`diff` contra `https://umg.genly.pro/`).
Subir primero una vista previa (`vercel deploy`), comprobar con
`vercel curl /api/deliveries/items --deployment <url>` que responde la API
(`Invalid portal token` sin token) y recién después `vercel deploy --prod`.
Verificar los dos dominios al terminar.

## Aprobación de una revisión concreta

El botón **Aprobar** envía `expected_revision` y
`expected_content_updated_at` del listado que el cliente revisó. La API
responde 409 si esa entrega cambió, está oculta o su archivo por puntero
sigue actualizándose. El cliente debe recargar y revisar el corte vigente;
una pestaña vieja no puede aprobar una publicación posterior por accidente.

Para desplegar este contrato, publicar primero el shell de ambos dominios
conservando el acceso actual mediante `PORTAL_SHELL_SOURCE`. Después desplegar
la API que exige esos dos campos. Las pestañas antiguas pueden recibir 422
hasta recargar; ninguna aprobación se pierde ni se aplica a otro corte.
