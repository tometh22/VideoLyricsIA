import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import vm from "node:vm";
import { describe, expect, it } from "vitest";
import { portalExpiryCountdown } from "./portalExpiry";

const htmlPath = resolve(process.cwd(), "../../umg-portal/index.template.html");
const html = readFileSync(htmlPath, "utf8");
const slice = html.slice(html.indexOf("// BEGIN expiry-countdown"), html.indexOf("// END expiry-countdown"));

function portalCopy() {
  const context = {
    escapeHtml: (value) => String(value ?? "")
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"),
  };
  vm.createContext(context);
  vm.runInContext(slice, context);
  return context;
}

const cases = [
  ["normal", "2026-12-20T15:00:00.000Z", "2026-11-29T15:00:00.000Z"],
  ["expiring", "2026-12-05T15:00:00.000Z", "2026-11-29T15:00:00.000Z"],
  ["within a day", "2026-11-30T02:00:00.000Z", "2026-11-29T15:00:00.000Z"],
  ["expired", "2026-11-20T15:00:00.000Z", "2026-11-29T15:00:00.000Z"],
];

describe("cuenta regresiva del portal", () => {
  it.each(cases)("estado %s coincide entre el módulo y el HTML", (_name, expiresAt, now) => {
    const version = { expires_at: expiresAt };
    const clock = new Date(now);
    const fromModule = portalExpiryCountdown(version, clock);
    const fromPortal = portalCopy().portalExpiryCountdown(version, clock);
    expect(fromPortal).toEqual(fromModule);
  });

  it("muestra días, fecha y los tres estados en español sin tapar la descarga", () => {
    const now = new Date("2026-11-29T15:00:00.000Z");
    const normal = portalExpiryCountdown({ expires_at: "2026-12-20T15:00:00.000Z" }, now);
    const expiring = portalExpiryCountdown({ expires_at: "2026-12-03T15:00:00.000Z" }, now);
    const soon = portalExpiryCountdown({ expires_at: "2026-11-30T02:00:00.000Z" }, now);
    const expired = portalExpiryCountdown({ expires_at: "2026-11-28T15:00:00.000Z" }, now);
    expect(normal.state).toBe("normal");
    expect(normal.days).toBe(21);
    expect(normal.message).toContain("Disponible para descargar hasta el");
    expect(normal.message).toContain("Quedan 21 días");
    expect(expiring.state).toBe("expiring");
    expect(expiring.message).toContain("Este archivo se eliminará el");
    expect(expiring.message).toContain("Quedan");
    expect(soon.message).toContain("Queda menos de un día");
    const oneDay = portalExpiryCountdown({ expires_at: "2026-11-30T15:00:00.000Z" }, now);
    expect(oneDay.state).toBe("expiring");
    expect(oneDay.message).toContain("Queda 1 día para descargarlo");
    const grace = portalExpiryCountdown({ expires_at: "2026-12-30T03:00:00.000Z" }, now);
    expect(grace.dateLabel).toMatch(/29/);
    expect(grace.dateLabel.toLowerCase()).toContain("diciembre");
    expect(grace.dateLabel).toContain("2026");
    expect(expired.state).toBe("expired");
    expect(expired.days).toBe(0);
    expect(expired.message).toContain("El plazo de descarga venció el");
    expect(portalExpiryCountdown({}, now)).toBeNull();
    expect(portalExpiryCountdown({ expires_at: "no-es-fecha" }, now)).toBeNull();

    const portal = portalCopy();
    for (const version of [
      { expires_at: "2026-12-20T15:00:00.000Z", downloaded: false },
      { expires_at: "2026-12-03T15:00:00.000Z", downloaded: true },
      { expires_at: "2026-11-28T15:00:00.000Z", downloaded: false },
    ]) {
      const note = portal.expiryNoteHtml(version, now);
      const state = portal.portalExpiryCountdown(version, now).state;
      expect(note).toContain(`data-expiry-state="${state}"`);
      expect(note).not.toContain("onclick");
    }
    expect(portal.expiryNoteHtml({ downloaded: true }, now)).toBe("");
    expect(html).toContain('onclick="downloadDelivery(');
    expect(html.indexOf("expiryNoteHtml(version)")).toBeGreaterThan(html.indexOf("function renderVersionRow("));
  });
});
