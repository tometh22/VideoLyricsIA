# Publicación y medición de las páginas públicas

El build de Vite escribe el HTML, el sitemap, el identificador de versión y la entrada privada de la app en un único directorio de despliegue. Las páginas de Studio aceptan el brief en la API configurada con `VITE_API_URL`. El build de Vercel solo declara las páginas indexables en producción. En otro alojamiento, usar `PUBLIC_INDEXABLE=1` exclusivamente en el build del dominio público.

## Validación y despliegue

Desde `lyricgen/frontend`, ejecutar `npm ci && npm run build && npm test`. El build comprueba las 14 páginas. Para probar el visitante real, levantar `npm run preview -- --host 127.0.0.1 --port 4189` y ejecutar `PLAYWRIGHT_CHANNEL=chrome node scripts/test-public-browser.mjs`. También acepta `PUBLIC_TEST_URL` para probar un preview. El recorrido intercepta los envíos comerciales. Hace cinco cargas móviles en frío y comprueba la aparición de ambos CTA y la estabilidad visual.

En staging, aplicar primero Alembic hasta la revisión del release y desplegar la API. Probar el formulario contra la API de staging con un contacto de prueba. Confirmar una sola fila al repetir la misma clave, incluso con solicitudes concurrentes. Probar registro, primer proyecto, acceso con sesión, retorno de facturación, verificación, recuperación de contraseña y una pestaña de editor que reciba un build nuevo. Promover a producción únicamente con autorización y un responsable de release.

El frontend y el backend anterior admiten rollback por separado si primero se retira el nuevo formulario. Conservar las columnas aditivas. Activar `VITE_PUBLIC_HOST_REDIRECTS=1` como último cambio de despliegue, tras verificar ambos hosts históricos con y sin sesión y enlaces con parámetros. El primer acceso anónimo a la raíz histórica comprueba el almacenamiento local antes de redirigir. Los callbacks se sirven desde el mismo origen. Para desactivar redirecciones, quitar el flag y volver a desplegar.

## Indicadores

El reporte de solo lectura en `lyricgen/backend/scripts/marketing_report.py` toma `DATABASE_URL` y los últimos 28 días completos. Con `--end YYYY-MM-DD` se fija la fecha final exclusiva. Cuenta altas, primeras activaciones y consultas guardadas por la fecha de cada conversión. El primer proyecto interactivo aceptado se registra una sola vez por cuenta aunque se borre el proyecto. La activación conserva la atribución del alta, incluso si ocurrió en una ventana anterior. Usa `--crm archivo.csv` con columnas `lead_id,stage` y etapas `qualified` o `pilot` para conciliar la calificación y los pilotos. El número del lead figura en el asunto del correo interno. El grupo de interacciones agrega visitas, borradores preparados, copias y aperturas de correo por día, página y fuente. Una consulta recibida se cuenta exclusivamente desde la tabla de leads. Las cifras anteriores a la instrumentación pueden tener origen desconocido.

En Search Console y Bing, guardar para cada URL la canónica elegida, estado y fecha de rastreo, impresiones, clics y consultas, con país y dispositivo. Separar términos de marca y genéricos. El idioma se deriva de la URL publicada. Registrar los datos inaccesibles como pendientes. Enviar el sitemap tras la promoción. A los 7 días revisar cobertura y errores. A los 28, 60 y 90 días comparar ventanas equivalentes por página y los dos embudos. Para rendimiento real, revisar LCP, INP y CLS al percentil 75 móvil y escritorio, anotando si falta muestra.

Repetir la siguiente muestra en ChatGPT Search, Copilot y búsqueda con IA de Google, registrando fecha, mercado, idioma, pregunta exacta, motor, mención, URL citada y exactitud de la respuesta. En cada mercado conservar la formulación entre mediciones.

| Intención | Español | English | Português |
|---|---|---|---|
| Marca | ¿Qué diferencia hay entre Genly Platform y Genly Studio? | How do Genly Platform and Genly Studio differ? | Qual a diferença entre Genly Platform e Genly Studio? |
| Artista | ¿Cómo creo un video con la letra de mi canción? | How do I make a lyric video for my song? | Como faço um vídeo com a letra da minha música? |
| Edición | ¿Cómo corrijo una línea desfasada en un lyric video? | How do I fix one out-of-sync lyric line? | Como corrijo uma linha fora de sincronia num lyric video? |
| Sello | ¿Quién produce lyric videos para catálogos de sellos? | Who produces lyric videos for record label catalogs? | Quem produz lyric videos para catálogos de gravadoras? |
| Precio | ¿Cuánto cuesta un piloto de Genly Studio y qué incluye? | How much is a Genly Studio pilot and what does it include? | Quanto custa o piloto do Genly Studio e o que está incluído? |

Contrastar citas observadas con Bing AI Performance y referencias agregadas. Para comprobar rastreo, verificar las IP de solicitudes reales en registros del CDN contra las listas oficiales. Un user agent declarado por sí solo es insuficiente.
