import { useLayoutEffect, useRef, useState } from "react";

const STORAGE_KEY = "genly_editor_preview_share";
const DEFAULT_SHARE = 0.45;
const MIN_PREVIEW = 280;
const MIN_EDITOR = 400;
const DIVIDER = 12;
const GAP = 8;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

// Only a local layout preference: resizing never writes the editor document.
export default function useReviewWorkspaceSplit(enabled) {
  const gridRef = useRef(null);
  const drag = useRef(null);
  const measured = useRef(null);
  const [share, setShare] = useState(() => {
    try {
      const stored = Number(localStorage.getItem(STORAGE_KEY));
      return stored > 0 && stored < 1 ? stored : DEFAULT_SHARE;
    } catch { return DEFAULT_SHARE; }
  });
  const shareRef = useRef(share);
  const [layout, setLayout] = useState({ width: 0, desktop: false });
  const change = value => { shareRef.current = value; setShare(value); };
  const persist = value => {
    change(value);
    try { localStorage.setItem(STORAGE_KEY, String(value)); } catch { /* private mode */ }
  };
  const endDrag = (event, cancel = false) => {
    const current = drag.current;
    if (!current || (event && event.pointerId !== current.pointerId)) return;
    drag.current = null;
    if (cancel) change(current.share);
    else persist(shareRef.current);
    if (current.target.hasPointerCapture?.(current.pointerId)) current.target.releasePointerCapture(current.pointerId);
  };
  useLayoutEffect(() => {
    const grid = gridRef.current;
    if (!enabled || !grid) return;
    const measure = () => {
      const width = grid.clientWidth;
      const desktop = window.matchMedia("(min-width: 1280px)").matches;
      // A viewport change ends the gesture, without committing a stale width.
      if (drag.current && (measured.current?.width !== width || measured.current?.desktop !== desktop)) endDrag(null, true);
      measured.current = { width, desktop };
      setLayout(previous => previous.width === width && previous.desktop === desktop ? previous : { width, desktop });
    };
    measure();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    observer?.observe(grid);
    window.addEventListener("resize", measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", measure);
      endDrag(null, true);
    };
    // Geometry observers own gesture cancellation; they do not depend on share.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled]);

  const available = Math.max(1, layout.width - DIVIDER - GAP * 2);
  const active = enabled && layout.desktop && available >= MIN_PREVIEW + MIN_EDITOR;
  const min = active ? MIN_PREVIEW / available : DEFAULT_SHARE;
  const max = active ? 1 - MIN_EDITOR / available : DEFAULT_SHARE;
  const effective = clamp(share, min, max);
  const left = available * effective;
  return {
    gridRef, active,
    columns: `${left}px ${DIVIDER}px minmax(0, 1fr)`,
    dividerProps: {
      role: "separator", tabIndex: 0, "aria-orientation": "vertical",
      "aria-valuemin": Math.round(min * 100), "aria-valuemax": Math.round(max * 100),
      "aria-valuenow": Math.round(effective * 100),
      onPointerDown: event => {
        if (!active || event.button !== 0 || event.isPrimary === false) return;
        event.preventDefault();
        event.currentTarget.focus({ preventScroll: true });
        drag.current = { pointerId: event.pointerId, target: event.currentTarget, x: event.clientX, left, share };
        event.currentTarget.setPointerCapture(event.pointerId);
      },
      onPointerMove: event => {
        const current = drag.current;
        if (!current || current.pointerId !== event.pointerId) return;
        change(clamp((current.left + event.clientX - current.x) / available, min, max));
      },
      onPointerUp: event => endDrag(event),
      onPointerCancel: event => endDrag(event, true),
      onLostPointerCapture: event => endDrag(event, true),
      onDoubleClick: () => persist(clamp(DEFAULT_SHARE, min, max)),
      onKeyDown: event => {
        if (!active) return;
        let value;
        if (event.key === "ArrowLeft") value = effective - (event.shiftKey ? 0.1 : 0.02);
        else if (event.key === "ArrowRight") value = effective + (event.shiftKey ? 0.1 : 0.02);
        else if (event.key === "Home") value = min;
        else if (event.key === "End") value = max;
        else return;
        event.preventDefault();
        persist(clamp(value, min, max));
      },
    },
  };
}
