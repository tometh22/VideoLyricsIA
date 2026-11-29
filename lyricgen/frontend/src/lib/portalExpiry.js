// Cuenta regresiva de conservación del portal. El portal estático copia estas
// funciones entre los marcadores BEGIN/END de umg-portal/index.template.html.
// La fecha visible es el último día inclusive en America/Argentina/Buenos_Aires.

export const PORTAL_EXPIRY_COPY = {
  es: {
    normal: (days, date) => `Disponible para descargar hasta el ${date}. Quedan ${days} días.`,
    expiring: (phrase, date) => `Este archivo se eliminará el ${date}. ${phrase} para descargarlo.`,
    expired: (date) => `El plazo de descarga venció el ${date}. Si el archivo sigue visible, descargalo ahora: puede dejar de estar disponible.`,
  },
};

const DAY_MS = 24 * 60 * 60 * 1000;

function expiryPhrase(days, withinDay) {
  if (withinDay) return "Queda menos de un día";
  if (days === 1) return "Queda 1 día";
  return `Quedan ${days} días`;
}

function formatExpiryDate(instant) {
  const label = new Intl.DateTimeFormat("es-AR", {
    timeZone: "America/Argentina/Buenos_Aires",
    day: "numeric",
    month: "long",
    year: "numeric",
  }).format(instant);
  return label || null;
}

export function portalExpiryCountdown(version, now = new Date(), locale = "es") {
  const raw = version && version.expires_at;
  if (!raw) return null;
  const expires = new Date(raw);
  if (Number.isNaN(expires.getTime())) return null;
  const copy = PORTAL_EXPIRY_COPY[locale] || PORTAL_EXPIRY_COPY.es;
  const remaining = expires.getTime() - now.getTime();
  const lastInstant = new Date(expires.getTime() - 1);
  const dateLabel = formatExpiryDate(lastInstant);
  if (!dateLabel) return null;
  if (remaining <= 0) {
    return { state: "expired", days: 0, dateLabel, withinDay: false, message: copy.expired(dateLabel) };
  }
  const days = Math.ceil(remaining / DAY_MS);
  const withinDay = remaining < DAY_MS;
  const state = remaining <= 7 * DAY_MS ? "expiring" : "normal";
  const message = state === "normal"
    ? copy.normal(days, dateLabel)
    : copy.expiring(expiryPhrase(days, withinDay), dateLabel);
  return { state, days, dateLabel, withinDay, message };
}
