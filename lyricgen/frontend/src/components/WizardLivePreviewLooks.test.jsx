// Preview de los looks de letra (lib/lyricLooks): cada look tiene que
// comunicarse en el preview — composición, color, fondo y franjas — tanto en
// el loop de muestra como con el audio en vivo del editor.

import { render, cleanup, act, waitFor } from "@testing-library/react";
import { afterEach, describe, it, expect, vi } from "vitest";
import { useRef } from "react";
import WizardLivePreview, { lookLineMotionStyle, LOOK_LOOP_S } from "./WizardLivePreview";
import { arcGeometry, ARC_TOP_MIN, musicaRows } from "./lookPreviewLayouts";

vi.mock("../i18n", () => ({
  useI18n: () => ({ t: (_key, fallback) => fallback }),
}));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const renderLook = (props) => render(
  <WizardLivePreview style="oscuro" movementStyle="estatico" effect="" {...props} />,
);

function LiveHarness({ refOut, ...props }) {
  const ref = useRef({ activeLine: "", activeStart: 0, activeEnd: 0, currentTime: 0 });
  refOut.current = ref;
  return <WizardLivePreview style="oscuro" movementStyle="estatico" effect="" playbackTickRef={ref} {...props} />;
}

describe("WizardLivePreview — looks de letra", () => {
  it("sin look renderiza la capa de letra de siempre", () => {
    const { container } = renderLook({});
    expect(container.querySelector("[data-lyric-look]")).toBeNull();
    expect(container.querySelector('[data-testid="look-lyric"]')).toBeNull();
  });

  it("Cine: línea chica arriba + palabra clave grande, franjas y fuente Marcellus", () => {
    const { container } = renderLook({ lyricLook: "cine" });
    const layer = container.querySelector('[data-lyric-look="cine"]');
    expect(layer).not.toBeNull();
    const key = layer.querySelector('[data-look-key="true"]');
    expect(key.textContent).toBe("LETRA");
    expect(layer.textContent).toContain("ESTA ES TU");
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    expect(lyric.style.fontFamily).toContain("Marcellus");
    // Color propio del look (blanco cálido) — el blanco default no lo pisa.
    expect(lyric.style.color).toBe("rgb(246, 238, 226)");
    // Clave más grande que la línea de arriba.
    const [lead, big] = layer.querySelectorAll('[data-testid="look-lyric"] span');
    expect(parseFloat(big.style.fontSize)).toBeGreaterThan(parseFloat(lead.style.fontSize) * 2);
    // Franjas 2.39:1 aunque el formato sea "full".
    const bars = [...container.querySelectorAll("div")].filter((d) => d.style.height === "12.8%");
    expect(bars).toHaveLength(2);
  });

  it("un color elegido por el operador pisa el color del look", () => {
    const { container } = renderLook({ lyricLook: "pelicula", lyricColor: "#FF0000" });
    expect(container.querySelector('[data-testid="look-lyric"]').style.color).toBe("rgb(255, 0, 0)");
  });

  it("Pop 70s: tarjeta de color en vez del fondo, que cambia en cada ciclo", () => {
    vi.useFakeTimers();
    const { container } = renderLook({ lyricLook: "pop70" });
    const card = () => container.querySelector('[data-look-layer="card"]');
    expect(card().getAttribute("data-look-card")).toBe("#EE5FA0");
    // La palabra clave usa el acento de la tarjeta.
    expect(container.querySelector('[data-look-key="true"]').style.color).toBe("rgb(255, 210, 63)");
    act(() => { vi.advanceTimersByTime(LOOK_LOOP_S * 1000); });
    expect(card().getAttribute("data-look-card")).toBe("#6E8EDB");
    act(() => { vi.advanceTimersByTime(LOOK_LOOP_S * 1000 * 2); });
    expect(card().getAttribute("data-look-card")).toBe("#F4ECDD");
    expect(container.querySelector('[data-look-key="true"]').style.color).toBe("rgb(110, 142, 219)");
  });

  it("Pop 70s: filas escalonadas a izquierda y derecha", () => {
    const { container } = renderLook({ lyricLook: "pop70" });
    const rows = [...container.querySelectorAll("[data-look-row]")];
    expect(rows.length).toBeGreaterThan(1);
    expect(rows[0].style.transform).toMatch(/translateX\(-/);
    expect(rows[1].style.transform).toMatch(/translateX\(\d/);
  });

  it("Pincel: grano propio salvo que el operador elija un efecto", () => {
    const { container, rerender } = renderLook({ lyricLook: "pincel" });
    expect(container.querySelector('[data-look-layer="grain"]')).not.toBeNull();
    rerender(<WizardLivePreview style="oscuro" movementStyle="estatico" effect="snow" lyricLook="pincel" />);
    expect(container.querySelector('[data-look-layer="grain"]')).toBeNull();
  });

  it("respeta el textCase elegido", () => {
    const { container } = renderLook({ lyricLook: "cosmico", textCase: "lower" });
    expect(container.querySelector('[data-testid="look-lyric"]').textContent).toBe("esta es tu letra");
  });

  it("el caption nombra el look", () => {
    const { container } = renderLook({ lyricLook: "cosmico" });
    expect(container.textContent).toContain("Look: Cósmico");
  });

  it("en vivo, Pincel arma la línea palabra por palabra al ritmo del canto", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="pincel" textCase="original" />);
    await act(async () => {
      refOut.current.current = {
        activeLine: "pinta todo de negro",
        activeStart: 10,
        activeEnd: 14,
        currentTime: 11.2,
        words: [{ start: 10.2 }, { start: 11.0 }, { start: 12.0 }, { start: 13.0 }],
      };
      await new Promise((res) => setTimeout(res, 80));
    });
    await waitFor(() => expect(container.textContent).toContain("negro"));
    const word = (i) => container.querySelector(`[data-look-word="${i}"]`);
    expect(word(0).style.opacity).toBe("1");
    expect(word(1).style.opacity).toBe("1");
    expect(word(2).style.opacity).toBe("0");
    expect(word(3).style.opacity).toBe("0");
    // "negro" es la clave: va en rojo.
    expect(word(3).getAttribute("data-look-key")).toBe("true");
    expect(word(3).style.color).toBe("rgb(227, 38, 47)");
  });
});

const NEW_LOOKS = ["cinetico", "neon", "chat", "cuaderno", "bloque", "arco", "perspectiva", "escalera", "una_por_una", "ventana", "duotono", "romantico", "degrade", "y2k"];

async function playLine(refOut, tick) {
  await act(async () => {
    refOut.current.current = tick;
    await new Promise((res) => setTimeout(res, 80));
  });
}

const LIVE_TICK = {
  activeLine: "me and my friends at the table doing shots",
  activeStart: 10,
  activeEnd: 14,
  currentTime: 11.5,
  words: [10.1, 10.4, 10.7, 11.0, 11.3, 11.6, 11.9, 12.3, 12.8].map((start) => ({ start })),
};

describe("WizardLivePreview — looks nuevos", () => {
  it("Una por una shows only the word being sung, the key word in green Knewave", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="una_por_una" />);
    await playLine(refOut, LIVE_TICK);
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    expect(lyric.style.fontFamily).toContain("Oswald");
    const shown = [...lyric.querySelectorAll("[data-look-word]")];
    expect(shown.map((w) => w.dataset.lookWord)).toEqual(["3"]);
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.7 });
    const key = lyric.querySelector('[data-look-key="true"]');
    expect(key).not.toBeNull();
    expect(key.style.fontFamily).toContain("Knewave");
    expect(key.style.color).toBe("rgb(119, 237, 89)");
  });

  it("Ventana keeps the last two sung words and dims the older one", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="ventana" />);
    await playLine(refOut, LIVE_TICK);
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    const shown = [...lyric.querySelectorAll("[data-look-word]")];
    expect(shown.map((w) => w.dataset.lookWord)).toEqual(["2", "3"]);
    expect(shown[0].dataset.lookDim).toBe("true");
    expect(shown[1].dataset.lookDim).toBeUndefined();
  });

  it("Escalera types the sung words letter by letter and bursts them at the end", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="escalera" />);
    await playLine(refOut, LIVE_TICK);
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    const rows = [...lyric.querySelectorAll("[data-look-row]")];
    expect(rows.length).toBeGreaterThan(1);
    expect(rows[0].style.transform).not.toBe(rows[1].style.transform);
    const word = (i) => lyric.querySelector(`[data-look-word="${i}"]`);
    expect(word(3).dataset.lookVisible).toBe("true");
    expect(word(4).dataset.lookVisible).toBe("false");
    const letters = (i) => [...word(i).querySelectorAll("[data-look-letter]")];
    expect(letters(3).every((l) => l.style.animation.includes("wlp-type-in"))).toBe(true);
    expect(letters(4).every((l) => l.style.visibility === "hidden")).toBe(true);
    const keyRow = lyric.querySelector('[data-look-row][data-look-key="true"]');
    expect(keyRow.style.fontFamily).toContain("Knewave");
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.95 });
    expect(letters(8).every((l) => l.style.animation.includes("wlp-burst"))).toBe(true);
  });

  it.each(NEW_LOOKS)("%s renderiza en el loop de muestra y nombra el look", (code) => {
    const { container } = renderLook({ lyricLook: code });
    expect(container.querySelector(`[data-lyric-look="${code}"]`)).not.toBeNull();
    expect(container.querySelector('[data-testid="look-lyric"]')).not.toBeNull();
    expect(container.textContent).toMatch(/Look: /);
  });

  it.each(NEW_LOOKS)("%s renderiza en vivo con la línea real", async (code) => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook={code} textCase="upper" />);
    await playLine(refOut, LIVE_TICK);
    await waitFor(() => expect(container.querySelector('[data-testid="look-lyric"]').textContent.toLowerCase()).toContain("friends"));
  });

  it("Cinético: tarjeta navy/celeste que alterna, clave grande en el acento y salida barrida", () => {
    vi.useFakeTimers();
    const { container } = renderLook({ lyricLook: "cinetico" });
    const card = () => container.querySelector('[data-look-layer="card"]').getAttribute("data-look-card");
    expect(card()).toBe("#1F2244");
    const key = container.querySelector('[data-look-key="true"]');
    expect(key.textContent).toBe("LETRA");
    expect(key.style.color).toBe("rgb(255, 122, 69)");
    // Palabras función en manuscrita.
    const script = container.querySelector('[data-look-kind="script"]');
    expect(script.style.fontFamily).toContain("Caveat");
    expect(container.querySelector('[data-testid="look-lyric"]').style.animation).toContain("wlp-look-smear");
    // Grano encima de la tarjeta.
    expect(container.querySelector('[data-look-layer="grain"]')).not.toBeNull();
    act(() => { vi.advanceTimersByTime(LOOK_LOOP_S * 1000); });
    expect(card()).toBe("#86C8EE");
    expect(container.querySelector('[data-look-key="true"]').style.color).toBe("rgb(230, 57, 70)");
  });

  it("Cinético en vivo: línea larga en dos columnas y palabras que entran al cantarse", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="cinetico" textCase="upper" />);
    await playLine(refOut, { ...LIVE_TICK, currentTime: 10.8 });
    await waitFor(() => expect(container.querySelectorAll("[data-look-column]")).toHaveLength(2));
    const rows = [...container.querySelectorAll("[data-look-row]")];
    // Sólo las filas cuya primera palabra ya se cantó están visibles.
    const opacities = rows.map((r) => r.lastElementChild.style.opacity);
    expect(opacities[0]).toBe("1");
    expect(opacities.at(-1)).toBe("0");
  });

  it("Neón: tubo con color por línea, letra encendida y marco", () => {
    vi.useFakeTimers();
    const { container } = renderLook({ lyricLook: "neon" });
    const tube = () => container.querySelector("[data-look-neon]").getAttribute("data-look-neon");
    expect(tube()).toBe("#FF3EA5");
    expect(container.querySelector('[data-look-lit="true"]').style.textShadow.toUpperCase()).toContain("#FF3EA5");
    expect(container.querySelector('[data-look-frame="box"]')).not.toBeNull();
    // Fondo oscurecido.
    expect(container.querySelector('[data-testid="photo-effect-stage"]').style.filter).toMatch(/brightness\(0?\.55\)/);
    act(() => { vi.advanceTimersByTime(LOOK_LOOP_S * 1000); });
    expect(tube()).toBe("#2EE6FF");
    // Línea impar: tubo manuscrito.
    expect(container.querySelector("[data-look-neon]").style.fontFamily).toContain("Neonderthaw");
  });

  it("Chat: burbuja nueva abajo, las anteriores atenuadas y del otro lado; case original", () => {
    vi.useFakeTimers();
    const { container } = renderLook({ lyricLook: "chat", textCase: "upper" });
    let bubbles = [...container.querySelectorAll("[data-look-bubble]")];
    expect(bubbles).toHaveLength(1);
    expect(bubbles[0].textContent).toBe("esta es tu letra");
    expect(bubbles[0].dataset.lookBubble).toBe("in");
    act(() => { vi.advanceTimersByTime(LOOK_LOOP_S * 1000 * 2); });
    bubbles = [...container.querySelectorAll("[data-look-bubble]")];
    expect(bubbles).toHaveLength(3);
    expect(bubbles.map((b) => b.dataset.lookBubble)).toEqual(["in", "out", "in"]);
    expect(bubbles[0].dataset.lookOld).toBe("true");
    expect(bubbles[2].dataset.lookOld).toBeUndefined();
    expect(bubbles[1].style.background).toBe("rgb(31, 139, 255)");
  });

  it("Chat en vivo: la línea anterior queda como burbuja vieja", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="chat" />);
    await playLine(refOut, { activeLine: "Primera línea", activeStart: 1, activeEnd: 3, currentTime: 2 });
    await playLine(refOut, { activeLine: "Segunda línea", activeStart: 3, activeEnd: 5, currentTime: 4 });
    await waitFor(() => expect(container.querySelectorAll("[data-look-bubble]")).toHaveLength(2));
    const [old, cur] = container.querySelectorAll("[data-look-bubble]");
    expect(old.textContent).toBe("Primera línea");
    expect(old.dataset.lookOld).toBe("true");
    expect(cur.textContent).toBe("Segunda línea");
  });

  it("Cuaderno: manuscrita en case original, clave con círculo rojo y dibujitos", () => {
    const { container } = renderLook({ lyricLook: "cuaderno", textCase: "upper" });
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    expect(lyric.style.fontFamily).toContain("Caveat");
    const key = container.querySelector('[data-look-key="true"]');
    expect(key.textContent).toBe("letra");
    expect(key.querySelector('[data-look-circle="true"] ellipse').getAttribute("stroke")).toBe("#E8322E");
    expect(container.querySelector('[data-look-doodle="heart"]')).not.toBeNull();
    expect(container.querySelector('[data-look-doodle="star"]')).not.toBeNull();
    // Cada palabra escrita a mano: revelado por clip y con su inclinación.
    expect(container.querySelector('[data-look-word="0"] span').style.animation).toContain("wlp-look-write");
    expect(container.querySelector('[data-look-word="0"]').style.transform).toMatch(/rotate\(/);
  });

  it("Cuaderno en vivo: las palabras sin cantar quedan sin escribir y el círculo espera a la clave", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="cuaderno" />);
    await playLine(refOut, {
      activeLine: "pinta todo de negro", activeStart: 10, activeEnd: 14, currentTime: 11.2,
      words: [{ start: 10.2 }, { start: 11.0 }, { start: 12.0 }, { start: 13.0 }],
    });
    await waitFor(() => expect(container.querySelector('[data-look-word="3"]')).not.toBeNull());
    expect(container.querySelector('[data-look-word="1"]').dataset.lookVisible).toBe("true");
    expect(container.querySelector('[data-look-word="2"]').dataset.lookVisible).toBe("false");
    expect(container.querySelector('[data-look-circle="true"]')).toBeNull();
    expect(container.querySelector("[data-look-doodle]")).toBeNull();
  });

  it("Bloque: filas fina/gruesa y la clave sola en coral", () => {
    const { container } = renderLook({ lyricLook: "bloque" });
    const rows = [...container.querySelectorAll("[data-look-row]")];
    expect(rows.map((r) => r.textContent)).toEqual(["ESTA ES TU", "LETRA"]);
    expect(rows[0].dataset.lookWeight).toBe("light");
    expect(rows[0].style.fontWeight).toBe("300");
    expect(rows[1].dataset.lookKey).toBe("true");
    expect(rows[1].style.color).toBe("rgb(255, 107, 91)");
    // Estiradas al mismo ancho: la fila corta va en letra más grande.
    expect(parseFloat(rows[1].style.fontSize)).toBeGreaterThan(parseFloat(rows[0].style.fontSize));
  });

  it("Arco: la frase sobre un anillo que gira y la clave grande en el medio", () => {
    const { container } = renderLook({ lyricLook: "arco" });
    const svg = container.querySelector('[data-look-arc="true"]');
    expect(svg.querySelector("circle")).not.toBeNull();
    expect(svg.querySelector("textPath").textContent).toBe("ESTA ES TU");
    const key = svg.querySelector('text[data-look-key="true"]');
    expect(key.textContent).toBe("LETRA");
    expect(key.getAttribute("fill")).toBe("#FFD23F");
    expect(svg.querySelector("g").style.animation).toContain("wlp-arc-spin");
  });

  it("Perspectiva: la letra acostada en el piso, clave en verde agua", () => {
    const { container } = renderLook({ lyricLook: "perspectiva" });
    const floor = container.querySelector('[data-look-floor="true"]');
    expect(floor.style.animation).toContain("wlp-floor");
    expect(container.querySelector('[data-look-key="true"]').style.color).toBe("rgb(124, 245, 214)");
  });

  it("Perspectiva en vivo: avanza hacia la cámara y crece", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="perspectiva" />);
    await playLine(refOut, { activeLine: "hola mundo", activeStart: 0, activeEnd: 4, currentTime: 3 });
    await waitFor(() => expect(container.querySelector('[data-look-floor="true"]')).not.toBeNull());
    expect(container.querySelector('[data-look-floor="true"]').style.transform).toMatch(/rotateX\(48deg\).*scale\(1\.\d+\)/);
  });

  it("Duotono: póster a dos tintas y tinta que cambia por línea", () => {
    vi.useFakeTimers();
    const { container } = renderLook({ lyricLook: "duotono" });
    expect(container.querySelector('[data-look-layer="duotone"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="photo-effect-stage"]').style.filter).toContain("grayscale(1)");
    expect(container.querySelector("[data-look-ink]").getAttribute("data-look-ink")).toBe("#FFF7E6");
    act(() => { vi.advanceTimersByTime(LOOK_LOOP_S * 1000); });
    expect(container.querySelector("[data-look-ink]").getAttribute("data-look-ink")).toBe("#FFD23F");
    expect(container.querySelector('[data-testid="look-lyric"]').style.animation).toContain("wlp-look-boilline");
  });

  it("Romántico: cursiva en case original que se escribe sola, con franjas", () => {
    const { container } = renderLook({ lyricLook: "romantico" });
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    expect(lyric.textContent).toBe("esta es tu letra");
    expect(lyric.style.fontFamily).toContain("Sacramento");
    expect(lyric.style.animation).toContain("wlp-look-writeon");
    const bars = [...container.querySelectorAll("div")].filter((d) => d.style.height === "12.8%");
    expect(bars).toHaveLength(2);
  });

  it("Degradé: reemplaza el fondo por el atardecer con montañas", () => {
    const { container } = renderLook({ lyricLook: "degrade" });
    const stops = [...container.querySelectorAll("stop")].map((s) => s.getAttribute("stop-color"));
    expect(stops).toEqual(["#9D4EDD", "#C850C0", "#FF4F8B"]);
    expect(container.querySelectorAll("svg path").length).toBeGreaterThanOrEqual(2);
  });

  it("Y2K: ecos que convergen, filtraciones de luz y tono helado", () => {
    const { container } = renderLook({ lyricLook: "y2k" });
    expect(container.querySelectorAll('[data-look-echo="l"]')).toHaveLength(4);
    expect(container.querySelectorAll('[data-look-echo="r"]')).toHaveLength(4);
    expect(container.querySelector('[data-look-layer="light-leak"]')).not.toBeNull();
    expect(container.querySelector('[data-look-layer="tint"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="photo-effect-stage"]').style.filter).toContain("hue-rotate");
  });

  it("Y2K en vivo: los ecos aparecen sólo en palabras ya cantadas", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="y2k" />);
    await playLine(refOut, {
      activeLine: "pinta todo de negro", activeStart: 10, activeEnd: 14, currentTime: 11.2,
      words: [{ start: 10.2 }, { start: 11.0 }, { start: 12.0 }, { start: 13.0 }],
    });
    await waitFor(() => expect(container.querySelector('[data-look-word="3"]')).not.toBeNull());
    expect(container.querySelectorAll('[data-look-echo="l"]')).toHaveLength(2);
  });

  it("los looks originales no cambian: Pincel sigue sin ecos ni círculos", () => {
    const { container } = renderLook({ lyricLook: "pincel" });
    expect(container.querySelector("[data-look-echo]")).toBeNull();
    expect(container.querySelector("[data-look-circle]")).toBeNull();
    expect(container.querySelector('[data-look-word="0"]').style.animation).toContain("wlp-look-wordpop");
  });
});

describe("lookLineMotionStyle (modo en vivo)", () => {
  it("Cósmico: llega chico, se asienta y pasa de largo al final de SU ventana", () => {
    expect(lookLineMotionStyle("zoom_through", 0, 3).transform).toBe("scale(0.300)");
    expect(lookLineMotionStyle("zoom_through", 1.5, 3)).toMatchObject({ opacity: 1 });
    const end = lookLineMotionStyle("zoom_through", 3, 3);
    expect(end.opacity).toBeCloseTo(0, 6);
    expect(parseFloat(end.transform.slice(6))).toBeGreaterThan(8);
  });

  it("Cine: entra transparente y con letras abiertas que se cierran", () => {
    const start = lookLineMotionStyle("cine", 0, 3);
    expect(start.opacity).toBe(0);
    expect(start.letterSpacing).toBe("0.220em");
    expect(lookLineMotionStyle("cine", 1.5, 3)).toMatchObject({ opacity: 1, letterSpacing: "0.03em" });
  });

  it("Película: fundido corto", () => {
    expect(lookLineMotionStyle("fade", 0, 3).opacity).toBe(0);
    expect(lookLineMotionStyle("fade", 1, 3).opacity).toBe(1);
    expect(lookLineMotionStyle("fade", 3, 3).opacity).toBe(0);
  });
});

describe("lookLineMotionStyle — movimientos nuevos", () => {
  it("smear: quieto hasta el final y se barre de costado", () => {
    expect(lookLineMotionStyle("smear", 1, 3)).toMatchObject({ opacity: 1, transform: "none" });
    const end = lookLineMotionStyle("smear", 3, 3);
    expect(end.opacity).toBeCloseTo(0, 6);
    expect(end.transform).toBe("scaleX(2.300)");
  });

  it("boil: crece al entrar y se estira al salir", () => {
    expect(lookLineMotionStyle("boil", 0, 3)).toMatchObject({ opacity: 0, transform: "scale(0.700)" });
    expect(lookLineMotionStyle("boil", 1.5, 3)).toMatchObject({ opacity: 1, transform: "none" });
    expect(lookLineMotionStyle("boil", 3, 3).opacity).toBeCloseTo(0, 6);
  });

  it("write_on: se escribe de izquierda a derecha y se desvanece al final", () => {
    expect(lookLineMotionStyle("write_on", 0, 3, { textLen: 16 }).clipPath).toBe("inset(-40% 100.00% -40% -5%)");
    expect(lookLineMotionStyle("write_on", 1.5, 3, { textLen: 16 })).toMatchObject({ clipPath: "inset(-40% -5.00% -40% -5%)", opacity: 1 });
    expect(lookLineMotionStyle("write_on", 3, 3, { textLen: 16 }).opacity).toBeCloseTo(0, 6);
  });
});

// Beats reales (hooks/useJobBeats): con audio en vivo, Cinético y Neón pulsan
// sobre uno de cada dos beats de la canción; en muestra, reloj fijo.
describe("WizardLivePreview — beats reales en Cinético y Neón", () => {
  // Pulso: 12.9 y 13.5 (índices pares); 13.2 no pulsa.
  const BEATS = [12.9, 13.2, 13.5, 13.8];
  const keyPulse = (c) => c.querySelector('[data-look-key="true"] [data-beat-pulse]');

  it("Cinético: la clave patea justo después de un beat de pulso y no entre beats", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="cinetico" textCase="upper" beats={BEATS} />);
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.0 });
    await waitFor(() => expect(keyPulse(container)?.getAttribute("data-beat-pulse")).toBe("on"));
    expect(keyPulse(container).style.transform).toBe("scale(1.1)");
    expect(keyPulse(container).style.animation).toBe("");
    // 13.3: el último beat de pulso fue 12.9 (13.2 es el beat intermedio).
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.3 });
    await waitFor(() => expect(keyPulse(container).getAttribute("data-beat-pulse")).toBe("off"));
    expect(keyPulse(container).style.transform).toBe("scale(1)");
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.55 });
    await waitFor(() => expect(keyPulse(container).getAttribute("data-beat-pulse")).toBe("on"));
  });

  it("Cinético sin beats (o si fallaron) sigue con el pulso de reloj fijo", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="cinetico" textCase="upper" beats={null} />);
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.0 });
    await waitFor(() => expect(container.querySelector('[data-look-key="true"]')).not.toBeNull());
    expect(container.querySelector("[data-beat-pulse]")).toBeNull();
    const inner = container.querySelector('[data-look-key="true"]').lastElementChild.firstElementChild;
    expect(inner.style.animation).toContain("wlp-kin-pulse");
  });

  it("Neón: el marco titila sobre el beat de pulso", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="neon" textCase="upper" beats={BEATS} />);
    const frame = () => container.querySelector("[data-look-neon] [data-beat-pulse]");
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.0 });
    await waitFor(() => expect(frame()?.getAttribute("data-beat-pulse")).toBe("on"));
    expect(frame().style.opacity).toBe("0.35");
    expect(frame().style.animation).toBe("");
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.3 });
    await waitFor(() => expect(frame().getAttribute("data-beat-pulse")).toBe("off"));
    expect(frame().style.opacity).toBe("1");
  });

  it("en el loop de muestra (sin audio) ignora los beats y usa el reloj fijo", () => {
    const { container } = renderLook({ lyricLook: "neon", beats: BEATS });
    expect(container.querySelector("[data-beat-pulse]")).toBeNull();
    expect(container.innerHTML).toContain("wlp-neon-blink");
  });

  it("un look sin beat_sync no usa los beats aunque vengan", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="bloque" textCase="upper" beats={BEATS} />);
    await playLine(refOut, { ...LIVE_TICK, currentTime: 13.0 });
    await waitFor(() => expect(container.querySelector('[data-testid="look-lyric"]')).not.toBeNull());
    expect(container.querySelector("[data-beat-pulse]")).toBeNull();
  });
});

// El badge "Vista previa en vivo" ocupa ~el 12 % superior del cuadro: el
// anillo de Arco (radio + letra por fuera) no puede subir hasta ahí.
describe("Arco — el anillo queda debajo del badge", () => {
  const BADGE_H = 1080 * 0.12;

  it.each([
    ["corta", "ESTA ES TU", 72],
    ["media", "ME AND MY FRIENDS AT THE TABLE DOING SHOTS", 64],
    ["larga", "Y SI TE VAS NO ME DIGAS NADA PORQUE YA SÉ LO QUE ME VAS A DECIR ESTA NOCHE OTRA VEZ", 64],
    ["enorme", "PALABRA ".repeat(30).trim(), 96],
  ])("línea %s: el borde de arriba no pisa el badge y el de abajo entra", (_n, line, basePx) => {
    const geo = arcGeometry(line.split(" "), basePx, { glyphWidth: 0.72 });
    expect(geo.top).toBeGreaterThanOrEqual(ARC_TOP_MIN - 0.5);
    expect(ARC_TOP_MIN).toBeGreaterThan(BADGE_H);
    expect(geo.bottom).toBeLessThanOrEqual(1080);
    expect(geo.r).toBeGreaterThan(0);
  });

  it("en el preview, el top del anillo queda debajo del badge (muestra y en vivo)", async () => {
    const { container } = renderLook({ lyricLook: "arco" });
    const top = () => parseFloat(container.querySelector('[data-look-arc="true"]').getAttribute("data-arc-top"));
    expect(top()).toBeGreaterThan(BADGE_H);
    cleanup();
    const refOut = { current: null };
    const live = render(<LiveHarness refOut={refOut} lyricLook="arco" textCase="upper" />);
    await playLine(refOut, { ...LIVE_TICK, activeLine: "Y si te vas no me digas nada porque ya sé lo que me vas a decir esta noche", currentTime: 13.0 });
    await waitFor(() => expect(live.container.querySelector('[data-look-arc="true"]')).not.toBeNull());
    expect(parseFloat(live.container.querySelector('[data-look-arc="true"]').getAttribute("data-arc-top"))).toBeGreaterThan(BADGE_H);
  });
});

describe("WizardLivePreview — variante resuelta del look", () => {
  const RESOLVED = {
    look: "cine", genre: "metal", family: "heavy", variant: 3,
    fonts: { main: { id: "rubik-dirt", css_family: "Rubik Dirt", weight: 400 }, key: { id: "metal-mania", css_family: "Metal Mania", weight: 400 } },
    colors: { ink: "#F2EEE6", alt: "#CFC9BE", accent: "#D0101E" },
    overridden: {}, background: "source", warnings: [],
  };

  it("usa las fuentes (css_family) y colores resueltos en vez de los fijos del look", () => {
    const { container } = renderLook({ lyricLook: "cine", lookResolved: RESOLVED });
    const lyric = container.querySelector('[data-testid="look-lyric"]');
    expect(lyric.style.fontFamily).toContain("Rubik Dirt");
    expect(lyric.style.color).toBe("rgb(242, 238, 230)");
    const key = container.querySelector('[data-look-key="true"]');
    expect(key.style.fontFamily).toContain("Metal Mania");
  });

  it("Cinético con fondo 'source': sin tarjetas propias, palabra clave en el acento", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lookResolved: { ...RESOLVED, look: "cinetico" } });
    expect(container.querySelector('[data-look-layer="card"]')).toBeNull();
    const key = container.querySelector('[data-look-kind="key"]');
    expect(key).not.toBeNull();
    expect(key.style.color).toBe("rgb(208, 16, 30)");
    expect(key.style.fontFamily).toContain("Metal Mania");
  });

  it("un resolve de otro look se ignora (cae al look fijo)", () => {
    const { container } = renderLook({ lyricLook: "cine", lookResolved: { ...RESOLVED, look: "neon" } });
    expect(container.querySelector('[data-testid="look-lyric"]').style.fontFamily).toContain("Marcellus");
  });

  it("sin resolve todavía aplica los overrides crudos (fuente del catálogo, acento)", () => {
    const { container } = renderLook({ lyricLook: "cine", lyricFontMain: "pirata-one", lyricFontKey: "creepster" });
    expect(container.querySelector('[data-testid="look-lyric"]').style.fontFamily).toContain("Pirata One");
    expect(container.querySelector('[data-look-key="true"]').style.fontFamily).toContain("Creepster");
  });
});

describe("WizardLivePreview — Cinético con resolve.style", () => {
  const BASE = {
    look: "cinetico", genre: "metal", family: "heavy", variant: 1,
    fonts: { main: { id: "rubik-dirt", css_family: "Rubik Dirt", weight: 400 }, key: { id: "metal-mania", css_family: "Metal Mania", weight: 400 } },
    colors: { ink: "#F2EEE6", alt: "#CFC9BE", accent: "#D0101E" },
    overridden: {}, background: "source", warnings: [],
  };
  const HEAVY_STYLE = {
    decorations: ["slash"], connector_font: "big-shoulders", connector_color: "#CFC9BE",
    connector_tilt: false, beat_shake: true, cascade: false, letterbox: false, effect: "film",
  };
  // Línea con conectores (palabras función) y una clave.
  const LYRIC = "y vos de la tormenta";

  const decos = (container) => [...container.querySelectorAll("[data-look-deco]")].map((d) => d.dataset.lookDeco);

  it("decoraciones sólo de style.decorations: 'slash' dibuja el zarpazo, sin globo", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lyric: LYRIC, lookResolved: { ...BASE, style: HEAVY_STYLE } });
    expect(decos(container)).toEqual(["slash"]);
    const lines = container.querySelectorAll('[data-look-deco="slash"] line');
    expect(lines).toHaveLength(3);
    expect(lines[0].getAttribute("stroke")).toBe("#CFC9BE");
  });

  it("decorations vacío = sin decoración", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lyric: LYRIC, lookResolved: { ...BASE, style: { ...HEAVY_STYLE, decorations: [] } } });
    expect(decos(container)).toEqual([]);
  });

  it("conectores en connector_font / connector_color y rectos sin connector_tilt", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lyric: LYRIC, lookResolved: { ...BASE, style: HEAVY_STYLE } });
    const scripts = [...container.querySelectorAll('[data-look-kind="script"]')];
    expect(scripts.length).toBeGreaterThan(0);
    for (const row of scripts) {
      expect(row.style.fontFamily).toContain("Big Shoulders Display");
      expect(row.style.fontFamily).not.toContain("Metal Mania");
      expect(row.style.color).toBe("rgb(207, 201, 190)");
      expect(row.style.transform).toBe("");
    }
  });

  it("beat_shake: la clave sacude (keyframe en muestra, giro en el beat en vivo)", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lyric: LYRIC, lookResolved: { ...BASE, style: HEAVY_STYLE } });
    const pulse = container.querySelector('[data-look-kind="key"] [data-beat-shake="true"]');
    expect(pulse).not.toBeNull();
    expect(pulse.style.animation).toContain("wlp-kin-shake");
  });

  it("style.letterbox prende las franjas aunque el look no las tenga", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lookResolved: { ...BASE, style: { ...HEAVY_STYLE, letterbox: true } } });
    expect([...container.querySelectorAll("div")].filter((d) => d.style.height === "12.8%")).toHaveLength(2);
  });

  it("Cine: style.letterbox=false saca las franjas propias del look", () => {
    const cine = { ...BASE, look: "cine", style: { decorations: [], letterbox: false } };
    const { container } = renderLook({ lyricLook: "cine", lookResolved: cine });
    expect([...container.querySelectorAll("div")].filter((d) => d.style.height === "12.8%")).toHaveLength(0);
  });

  it("sin style se conserva el Cinético de siempre (conectores inclinados, decos clásicas)", () => {
    const { container } = renderLook({ lyricLook: "cinetico", lyric: LYRIC, lookResolved: BASE });
    expect(decos(container).every((d) => ["rays", "bubble", "swoosh"].includes(d))).toBe(true);
    expect(container.querySelector('[data-beat-shake="true"]')).toBeNull();
  });
});

describe("WizardLivePreview — composiciones aprobadas", () => {
  it.each(["golpe", "recorte", "diptico", "diario", "nube", "puntada"])("%s conecta el selector con su preview propio", (code) => {
    const { container } = renderLook({ lyricLook: code });
    expect(container.querySelector(`[data-lyric-look="${code}"]`)).not.toBeNull();
    expect(container.querySelector(`[data-editorial-look="${code}"]`)).not.toBeNull();
    if (["diario", "nube", "puntada"].includes(code)) {
      const texts = [...container.querySelectorAll("[data-editorial-look] text")].map(n => n.textContent).join(" ");
      expect(texts).toBe(texts.toLowerCase());
    }
  });
});

describe("WizardLivePreview — «Música Nuestra»", () => {
  // La muestra del preview es la frase fija "esta es tu letra".
  it.each([["mn_folklore", "rise"], ["mn_zamba", "sway"], ["mn_cumbia", "pop"], ["mn_cuarteto", "slam"]])(
    "%s arma el bloque palabra por palabra con la clave y su trazo", (code, enter) => {
      const { container } = renderLook({ lyricLook: code });
      const block = container.querySelector("[data-look-musica]");
      expect(block.dataset.lookMusica).toBe(enter);
      const words = [...block.querySelectorAll("[data-look-word]")];
      expect(words).toHaveLength(4);
      expect(words.every((w) => w.style.animation.includes(`wlp-mn-${enter}`))).toBe(true);
      const keys = block.querySelectorAll('[data-look-key="true"]');
      expect(keys).toHaveLength(1);
      expect(keys[0].textContent.toLowerCase()).toBe("letra");
      expect(keys[0].querySelector("[data-look-stroke]")).not.toBeNull();
      expect(block.querySelectorAll("[data-look-row]")).toHaveLength(2);
    },
  );

  it("zamba conserva las minúsculas de la letra; el resto respeta el case elegido", () => {
    const text = (code) => [...renderLook({ lyricLook: code, textCase: "upper" }).container
      .querySelectorAll("[data-look-word]")].map((w) => w.textContent).join(" ");
    expect(text("mn_zamba")).toBe("esta es tu letra");
    cleanup();
    expect(text("mn_folklore")).toBe("ESTA ES TU LETRA");
  });

  it("ninguna fila termina en un conector (igual que el render)", () => {
    const tokens = "AUNQUE TE IMPORTE POCO LO QUE ESTÉ DICIENDO".split(" ");
    const widths = tokens.map((tok) => tok.length * 60);
    const { rows, fit } = musicaRows(tokens, widths, 40, 1536);
    expect(rows.flat()).toEqual(tokens.map((_, i) => i));
    expect(fit).toBeGreaterThan(0);
    const ends = rows.slice(0, -1).map((r) => tokens[r[r.length - 1]]);
    expect(ends.some((w) => ["LO", "QUE", "TE"].includes(w))).toBe(false);
    // Tres palabras o menos: una sola fila; una palabra sola nunca se parte.
    expect(musicaRows(["A", "TI", "SOLA"], [60, 120, 240], 40, 1536).rows).toEqual([[0, 1, 2]]);
    expect(musicaRows(["VIVO"], [240], 40, 100).rows).toEqual([[0]]);
    expect(musicaRows([], [], 40, 1536)).toEqual({ rows: [], fit: 1 });
  });

  it("una línea de 70 palabras se parte sin colgar el preview", () => {
    const tokens = Array.from({ length: 70 }, (_, i) => `PALABRA${i}`);
    const t0 = performance.now();
    const { rows } = musicaRows(tokens, tokens.map(() => 200), 40, 1536, { capPx: 120, maxH: 648 });
    expect(performance.now() - t0).toBeLessThan(500);
    expect(rows.flat()).toEqual(tokens.map((_, i) => i));
  });

  it("una línea muy larga toma más filas antes de achicarse", () => {
    const tokens = Array.from({ length: 24 }, (_, i) => `PALABRA${i}`);
    const widths = tokens.map(() => 300);
    const { rows, fit } = musicaRows(tokens, widths, 40, 1536, { capPx: 120, maxH: 648 });
    expect(rows.length).toBeGreaterThanOrEqual(4);
    expect(rows.length).toBeLessThanOrEqual(5);
    expect(fit).toBeLessThan(1);
  });
});

// Reporte dd104256a7f1 (16-nov): con el audio corriendo la línea entera
// titilaba y aparecía un recuadro detrás de la letra (el MP4 salía limpio).
// Dos causas en el preview en vivo, ninguna en el render.
describe("WizardLivePreview en vivo — sin titileo ni recuadro", () => {
  const MOTIONS = ["zoom_through", "cine", "fade", "smear", "boil", "write_on"];

  it.each(MOTIONS)("%s: el estilo por tick nunca anima `filter`", (motion) => {
    for (let t = 0; t <= 3; t += 0.05) {
      expect(lookLineMotionStyle(motion, t, 3, { textLen: 16 })).not.toHaveProperty("filter");
    }
  });

  it.each(["duotono", "cosmico", "cine", "cinetico", "pelicula"])(
    "%s: el bloque de letra en vivo no lleva filter ni lo transiciona, ni a mitad de línea ni en la salida",
    async (code) => {
      const refOut = { current: null };
      const { container } = render(<LiveHarness refOut={refOut} lyricLook={code} textCase="upper" />);
      for (const currentTime of [10.05, 12, 13.95]) {
        await playLine(refOut, { ...LIVE_TICK, currentTime });
        await waitFor(() => expect(container.querySelector('[data-testid="look-lyric"]')).not.toBeNull());
        const blocks = [container.querySelector('[data-testid="look-lyric"]'),
          ...container.querySelectorAll('[data-testid="look-lyric"] *')];
        for (const el of blocks) {
          expect(el.style.filter || "").not.toMatch(/blur/);
          expect(el.style.transition || "").not.toMatch(/filter/);
        }
      }
    },
  );

  it.each(["", "cosmico", "duotono"])(
    "look '%s': un hueco entre líneas con el audio corriendo no muestra la frase de muestra",
    async (code) => {
      const refOut = { current: null };
      const { container } = render(<LiveHarness refOut={refOut} lyricLook={code} textCase="original" />);
      await playLine(refOut, { ...LIVE_TICK, activeLine: "y te tengo guardada en el pecho", currentTime: 11.5 });
      await waitFor(() => expect(container.textContent.toLowerCase()).toContain("pecho"));
      // LyricsEditor publica activeLine "" con el reloj real entre dos líneas.
      await playLine(refOut, { activeLine: "", activeStart: 0, activeEnd: 0, currentTime: 14.1 });
      await waitFor(() => expect(container.textContent.toLowerCase()).not.toContain("pecho"));
      expect(container.textContent.toLowerCase()).not.toContain("esta es tu letra");
      expect(container.querySelector('[data-testid="look-lyric"]')).toBeNull();
      // Vuelve la línea siguiente.
      await playLine(refOut, { ...LIVE_TICK, activeLine: "según quién", activeStart: 14.3, activeEnd: 16, currentTime: 14.6 });
      await waitFor(() => expect(container.textContent.toLowerCase()).toContain("según quién"));
      expect(container.textContent.toLowerCase()).not.toContain("esta es tu letra");
    },
  );

  it("canción nueva (App resetea el tick a currentTime 0) vuelve al loop de muestra", async () => {
    const refOut = { current: null };
    const { container } = render(<LiveHarness refOut={refOut} lyricLook="cosmico" textCase="original" />);
    await playLine(refOut, { ...LIVE_TICK, activeLine: "una línea", currentTime: 11.5 });
    await playLine(refOut, { activeLine: "", activeStart: 0, activeEnd: 0, currentTime: 12.5 });
    await waitFor(() => expect(container.textContent).not.toContain("una línea"));
    await playLine(refOut, { activeLine: "", activeStart: 0, activeEnd: 0, currentTime: 0 });
    await waitFor(() => expect(container.textContent.toLowerCase()).toContain("esta es tu letra"));
  });

  it("los clips no usan el atributo autoplay (Safari dibuja su botón de play encima de la letra)", () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play");
    const { container } = render(
      <WizardLivePreview style="oscuro" movementStyle="estandar" effect="snow" lyricLook="cosmico"
        clipSrc="/movement_samples/estandar.mp4" />,
    );
    const videos = [...container.querySelectorAll("video")];
    expect(videos.length).toBeGreaterThanOrEqual(2);
    for (const v of videos) {
      expect(v.hasAttribute("autoplay")).toBe(false);
      expect(v.muted).toBe(true);
      expect(v.loop).toBe(true);
    }
    expect(play).toHaveBeenCalled();
    play.mockRestore();
  });
});
