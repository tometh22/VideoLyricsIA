/**
 * Lyrics timing workspace.
 *
 * The timeline intentionally follows a DAW interaction model:
 * - click anywhere on the canvas/ruler/waveform to seek;
 * - drag the empty canvas to marquee-select lines;
 * - Cmd/Ctrl-click toggles individual lines;
 * - dragging a selected line moves the whole group;
 * - the left/right edges adjust entry/exit independently.
 *
 * The component is still a view over LyricsEditor state. It owns only visual
 * interaction state; persistence and autosave remain in the parent.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useI18n } from "../i18n";
import {
  clampResizeTiming,
  clampSelectionShiftDelta,
  rippleResizeEnd,
  shiftTimingWithAdjacent,
} from "../lib/segmentTiming";

const ZOOM_DEFAULT = 48;
const ZOOM_MIN = 8;
const ZOOM_MAX = 260;
const ZOOM_STEP = 20;
const ROW_H = 48;
const WAVE_H = 46;
const MIN_BLOCK_PX = 2;
const EDGE_PX = 22;
const MOVE_HIT_MIN_PX = 28;
const MIN_DUR_S = 0.3;
const CLICK_SLOP_PX = 5;
const FOLLOW_SUPPRESS_MS = 2500;
const DEFAULT_LABEL_W = 264;
const MIN_LABEL_W = 180;
const MAX_LABEL_W = 560;

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function clampMoveDelta(segments, selectedIds, requestedDelta, duration, gap) {
  const bounded = clampSelectionShiftDelta(segments, selectedIds, requestedDelta, duration, gap);
  // Imported outliers can already violate the audio bound. Clamping an
  // outward request must block it, never turn a right gesture into a left
  // edit. An inward request may still recover the line into valid bounds.
  return Math.sign(bounded) === Math.sign(requestedDelta) ? bounded : 0;
}

function sameTimingDocument(snapshot, segments) {
  if (!snapshot || snapshot.length !== segments.length) return false;
  const currentById = new Map(segments.map(segment => [segment._id, segment]));
  return snapshot.every(previous => {
    const current = currentById.get(previous._id);
    return current && current.segment_id === previous.segment_id
      && current.start === previous.start && current.end === previous.end;
  });
}

function fmt(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function fmtPrecise(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

function nearestTick(step) {
  if (step <= 5) return 1;
  if (step <= 15) return 5;
  if (step <= 45) return 10;
  return 30;
}

function unsafeWindowReasonLabel(window, t) {
  const codes = Array.isArray(window?.reasons) ? window.reasons : [];
  if (codes.some((code) => /structur|cardinal|event_count|motif/.test(String(code)))) {
    return t("editor.quality_reason_structure", "Cantidad o estructura vocal incierta");
  }
  if (codes.some((code) => /timing|align|boundary|overlap|inversion|start|end/.test(String(code)))) {
    return t("editor.quality_reason_timing", "Timing incierto");
  }
  if (codes.some((code) => /voic|coverage|uncovered|vocal/.test(String(code)))) {
    return t("editor.quality_reason_voice", "Voz sin cubrir");
  }
  if (codes.some((code) => /text|lexical|asr|content/.test(String(code)))) {
    return t("editor.quality_reason_text", "Letra incierta");
  }
  return t("editor.quality_reason_uncertain", "Evidencia insuficiente");
}

function normalizeTimelineSegments(input) {
  if (!Array.isArray(input)) return [];
  return input.map((segment, index) => {
    const rawStart = segment?.start ?? segment?.startTime ?? segment?.start_time ?? 0;
    const rawEnd = segment?.end ?? segment?.endTime ?? segment?.end_time;
    const parsedStart = Number(rawStart);
    const parsedEnd = Number(rawEnd);
    const start = Number.isFinite(parsedStart) ? Math.max(0, parsedStart) : 0;
    // Minimum drag-resize distance is a UI constraint, not a normalization rule.
    // Existing valid short vocals must retain their duration when moved.
    const end = Number.isFinite(parsedEnd)
      ? parsedEnd > start ? parsedEnd : start + MIN_DUR_S
      : start + 1;
    return {
      ...segment,
      _id: segment?._id ?? index,
      start,
      end,
      text: segment?.text == null ? "" : String(segment.text),
    };
  });
}

export default function LyricsTimeline({
  segments,
  duration,
  currentTime,
  playbackTimeRef = null,
  isPlaying = false,
  activeId,
  focusedSegId,
  highlightedIds,
  waveform = null,
  waveformLoading = false,
  // Ventanas dudosas del análisis de calidad ({start, end, reasons[]}). Se
  // señalan sobre la guía de audio sin cubrirla: hasta ahora la timeline no recibía NINGUNA
  // señal de calidad, así que para encontrar el punto a corregir el operador
  // sólo podía clickear y escuchar (2,9 seeks medidos por cada corrección).
  unsafeWindows = [],
  gapS = 0.05,
  saveStatus = "idle",
  onSeek,
  onDragStart,
  onTimingChange,
  onTimingChangeBatch,
  onTextChange,
  onTextEditStart,
  onTextEditCommit,
  interactionBlocked = false,
  onTogglePlayback,
  onAddAtTime,
  repeatProposal,
  onDuplicateLine,
  onFocus,
  onReset,
  onDeleteSelection,
  onSelectionCreated,
  onGroupMoved,
  focusMode = false,
}) {
  const i18n = useI18n?.() || {};
  const t = (key, fallback) => i18n.t?.(key) || fallback || key;
  const workspaceRef = useRef(null);
  const scrollRef = useRef(null);
  const trackRef = useRef(null);
  const canvasRef = useRef(null);
  const dragRef = useRef(null);
  const marqueeRef = useRef(null);
  const followTimerRef = useRef(null);
  const selectionAnchorRef = useRef(null);
  const lastInteractionRef = useRef(0);
  const lastFollowTargetRef = useRef(null);
  const clickSuppressRef = useRef(false);
  const playheadRef = useRef(null);
  const activePlayheadRef = useRef(null);
  const semanticTimeRef = useRef(currentTime);
  semanticTimeRef.current = currentTime;
  const [viewportWidth, setViewportWidth] = useState(0);
  const [preferredLabelWidth, setPreferredLabelWidth] = useState(DEFAULT_LABEL_W);
  const railResizeRef = useRef(null);
  const maxLabelWidth = Math.min(MAX_LABEL_W, Math.max(MIN_LABEL_W, (viewportWidth || 960) - 180));
  const labelWidth = clamp(preferredLabelWidth, MIN_LABEL_W, maxLabelWidth);
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [marquee, setMarquee] = useState(null);
  const [preview, setPreview] = useState(null);
  const [pxPerSec, setPxPerSec] = useState(ZOOM_DEFAULT);
  const [moreActionsOpen, setMoreActionsOpen] = useState(false);
  const [editingTextId, setEditingTextId] = useState(null);
  const [editingSurface, setEditingSurface] = useState("block");
  const [editingPosition, setEditingPosition] = useState(null);
  const [textDraft, setTextDraft] = useState("");
  const textEditRef = useRef(null);
  const editingRowHeight = useRef(ROW_H);
  const textInputRef = useRef(null);
  const labelRailRef = useRef(null);
  const [rowHeights, setRowHeights] = useState({});
  const [insertTime, setInsertTime] = useState(null);
  const [followEnabled, setFollowEnabled] = useState(true);
  const [followSuppressed, setFollowSuppressed] = useState(false);
  const [limitFeedback, setLimitFeedback] = useState("");
  // Right-edge trimming defaults to the professional, collision-safe ripple
  // behaviour. Keep the existing optional chain movement separate so moving
  // a whole block never becomes surprising just because resize got smarter.
  const [rightEdgeRipple, setRightEdgeRipple] = useState(true);
  const [rippleEditing, setRippleEditing] = useState(false);

  const normalizedSegments = useMemo(() => normalizeTimelineSegments(segments), [segments]);
  const waveformDuration = Number(waveform?.duration);
  const knownWaveformDuration = Number.isFinite(waveformDuration) && waveformDuration > 0 ? waveformDuration : 0;
  const audioDuration = Number(duration);
  const knownAudioDuration = Number.isFinite(audioDuration) && audioDuration > 0 ? audioDuration : 0;
  const total = Math.max(knownAudioDuration, knownWaveformDuration, ...normalizedSegments.map((s) => s.end), 1);
  // The canvas can extend past the audio (padding, minimum width or legacy
  // outliers). Those display bounds must never authorize edits past the file.
  const editDuration = knownAudioDuration || knownWaveformDuration || total;
  const focusedSegmentAvailable = normalizedSegments.some(item => item._id === focusedSegId);
  const trackWidth = Math.max(Math.max(320, (viewportWidth || 960) - labelWidth), total * pxPerSec + 24);
  const surfaceWidth = labelWidth + trackWidth;
  const rowLayout = useMemo(() => {
    let top = 0;
    return normalizedSegments.map(segment => {
      const height = rowHeights[segment._id] || ROW_H;
      const row = { top, height };
      top += height;
      return row;
    });
  }, [normalizedSegments, rowHeights]);
  const trackHeight = Math.max(ROW_H, rowLayout.reduce((sum, row) => sum + row.height, 0));
  useLayoutEffect(() => {
    const rail = labelRailRef.current;
    if (!rail) return;
    const measure = () => {
      const next = {};
      for (const row of rail.children) next[row.dataset.lineId] = Math.max(ROW_H, row.getBoundingClientRect().height);
      setRowHeights(previous => JSON.stringify(previous) === JSON.stringify(next) ? previous : next);
    };
    measure();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    for (const row of rail.children) observer?.observe(row);
    return () => observer?.disconnect();
  }, [normalizedSegments, editingTextId]);
  useLayoutEffect(() => {
    if (!interactionBlocked) return;
    // The field lives in a portal; preserve the parent's inert/approval gate.
    // Current keystrokes are already in parent state and its save queue.
    textEditRef.current = null;
    setEditingTextId(null);
    setEditingPosition(null);
  }, [interactionBlocked]);
  // Keep the editing field outside all scrollports. A focused input inside
  // the sticky rail makes Chromium reveal its *unscrolled* layout position
  // on caret/text changes, jumping the canvas and outer app scroll container.
  useLayoutEffect(() => {
    if (editingTextId == null) { setEditingPosition(null); return; }
    const container = editingSurface === "label" ? labelRailRef.current : trackRef.current;
    const anchor = Array.from(container?.children || []).find(node => node.dataset.lineId === String(editingTextId));
    if (!anchor) { setEditingPosition(null); return; }
    const place = () => {
      const rect = anchor.getBoundingClientRect();
      const width = Math.min(Math.max(160, editingSurface === "label" ? rect.width - 48 : Math.max(240, rect.width)), 480, Math.max(120, window.innerWidth - 16));
      const next = {
        left: clamp(rect.left + 8, 8, Math.max(8, window.innerWidth - width - 8)),
        top: clamp(rect.top + (rect.height - 30) / 2, 80, Math.max(80, window.innerHeight - 126)),
        width,
      };
      setEditingPosition(previous => previous && previous.left === next.left && previous.top === next.top && previous.width === next.width ? previous : next);
    };
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => { window.removeEventListener("scroll", place, true); window.removeEventListener("resize", place); };
  }, [editingTextId, editingSurface, normalizedSegments, rowHeights, labelWidth]);
  const editingFieldReady = editingPosition != null;
  useLayoutEffect(() => {
    if (editingTextId == null || !editingFieldReady) return;
    const input = textInputRef.current;
    if (!input) return;
    // Make the field visible once, before typing. Native caret scrolling
    // otherwise starts on the first keystroke when a sticky footer covers it.
    const rect = input.getBoundingClientRect();
    const safeTop = 80;
    const safeBottom = window.innerHeight - 96;
    const delta = rect.bottom > safeBottom ? rect.bottom - safeBottom : rect.top < safeTop ? rect.top - safeTop : 0;
    const previousBehavior = document.documentElement.style.scrollBehavior;
    document.documentElement.style.scrollBehavior = "auto";
    if (rect.height > 0) {
      window.scrollTo({ top: window.scrollY, left: window.scrollX, behavior: "instant" });
      if (delta) window.scrollBy({ top: delta, behavior: "instant" });
    }
    input.focus({ preventScroll: true });
    return () => { document.documentElement.style.scrollBehavior = previousBehavior; };
  }, [editingTextId, editingSurface, editingFieldReady]);
  const rowOfId = useMemo(() => new Map(normalizedSegments.map((s, index) => [s._id, index])), [normalizedSegments]);
  const activeRowIndex = activeId == null ? null : rowOfId.get(activeId);
  const ticks = useMemo(() => {
    const step = nearestTick(120 / pxPerSec);
    const out = [];
    for (let time = 0; time <= total + step; time += step) out.push(time);
    return out;
  }, [pxPerSec, total]);

  const markInteraction = useCallback(() => {
    lastInteractionRef.current = Date.now();
    setFollowSuppressed(true);
    if (followTimerRef.current) clearTimeout(followTimerRef.current);
    followTimerRef.current = setTimeout(() => setFollowSuppressed(false), FOLLOW_SUPPRESS_MS);
  }, []);

  useEffect(() => () => {
    if (followTimerRef.current) clearTimeout(followTimerRef.current);
  }, []);

  useEffect(() => {
    const node = scrollRef.current;
    if (!node) return undefined;
    const measure = () => setViewportWidth(Math.max(320, node.clientWidth || 960));
    measure();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const fitZoom = useCallback(() => (
    clamp((Math.max(viewportWidth, 960) - labelWidth - 24) / Math.max(total, 1), ZOOM_MIN, ZOOM_MAX)
  ), [total, viewportWidth, labelWidth]);

  useEffect(() => {
    const valid = new Set(normalizedSegments.map((s) => s._id));
    setEditingTextId(previous => valid.has(previous) ? previous : null);
    setSelectedIds((previous) => {
      const next = new Set([...previous].filter((id) => valid.has(id)));
      return next.size === previous.size ? previous : next;
    });
  }, [normalizedSegments]);

  useEffect(() => {
    if (!focusedSegmentAvailable) return;
    // Keep a multiselection when focus enters one of its members. Zooming or
    // resizing after "Clear" must not reselect an old focused line.
    setSelectedIds(previous => previous.has(focusedSegId) ? previous : new Set([focusedSegId]));
    selectionAnchorRef.current = focusedSegId;
  }, [focusedSegId, focusedSegmentAvailable]);

  useEffect(() => {
    const segment = normalizedSegments.find(item => item._id === focusedSegId);
    const scroll = scrollRef.current;
    if (!segment || !scroll) return;
    // A deliberate line focus (including entering from campaign review) must
    // reveal its horizontal time range. Playback activeId never triggers this.
    const viewport = scroll.clientWidth || viewportWidth;
    if (!viewport) return;
    const startX = segment.start * pxPerSec;
    const endX = segment.end * pxPerSec;
    const visibleStart = scroll.scrollLeft + 12;
    const visibleEnd = scroll.scrollLeft + viewport - labelWidth - 12;
    if (startX < visibleStart || endX > visibleEnd) {
      const left = Math.max(0, startX - 24);
      if (typeof scroll.scrollTo === "function") scroll.scrollTo({ left, behavior: "auto" });
      else scroll.scrollLeft = left;
    }
  // Only explicit focus or viewport/zoom changes reveal a range; autosave,
  // typing and playback must not reset the user's scroll or selection.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusedSegId, focusedSegmentAvailable, viewportWidth, pxPerSec, labelWidth]);

  const xToTime = useCallback((clientX) => {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect) return 0;
    return clamp((clientX - rect.left) / pxPerSec, 0, editDuration);
  }, [editDuration, pxPerSec]);

  const seekAt = useCallback((clientX) => {
    markInteraction();
    onSeek?.(xToTime(clientX));
  }, [markInteraction, onSeek, xToTime]);

  const suppressNextClick = useCallback(() => {
    clickSuppressRef.current = true;
    window.setTimeout(() => { clickSuppressRef.current = false; }, 0);
  }, []);

  const toggleSelection = useCallback((id) => {
    selectionAnchorRef.current = id;
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      onSelectionCreated?.({ count: next.size, method: "modifier" });
      return next;
    });
  }, [onSelectionCreated]);

  const selectRangeTo = useCallback((id) => {
    const targetIndex = rowOfId.get(id);
    const anchorIndex = rowOfId.get(selectionAnchorRef.current);
    if (targetIndex == null || anchorIndex == null) {
      selectionAnchorRef.current = id;
      setSelectedIds(new Set([id]));
      return;
    }
    const from = Math.min(anchorIndex, targetIndex);
    const to = Math.max(anchorIndex, targetIndex);
    const next = new Set(normalizedSegments.slice(from, to + 1).map((segment) => segment._id));
    setSelectedIds(next);
    onSelectionCreated?.({ count: next.size, method: "range" });
  }, [normalizedSegments, onSelectionCreated, rowOfId, rowLayout]);

  const navigateToLine = useCallback((id) => {
    const segment = normalizedSegments.find((item) => item._id === id);
    if (!segment) return;
    selectionAnchorRef.current = id;
    setSelectedIds(new Set([id]));
    onFocus?.(id);
    onSeek?.(segment.start, segment);
    markInteraction();
  }, [markInteraction, normalizedSegments, onFocus, onSeek]);

  const beginMarquee = useCallback((event, anchorId = null) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    workspaceRef.current?.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture?.(event.pointerId);
    marqueeRef.current = {
      captureTarget: event.currentTarget,
      pointerId: event.pointerId,
      originX: event.clientX,
      originY: event.clientY,
      currentX: event.clientX,
      currentY: event.clientY,
      anchorId,
      shiftKey: event.shiftKey,
      additive: event.metaKey || event.ctrlKey,
      moved: false,
      startedAt: performance.now(),
    };
    setMarquee({ originX: event.clientX, originY: event.clientY, currentX: event.clientX, currentY: event.clientY, anchorId });
  }, []);

  const updateMarquee = useCallback((event) => {
    const current = marqueeRef.current;
    if (!current) return;
    current.currentX = event.clientX;
    current.currentY = event.clientY;
    if (Math.abs(current.currentX - current.originX) > CLICK_SLOP_PX || Math.abs(current.currentY - current.originY) > CLICK_SLOP_PX) {
      current.moved = true;
    }
    setMarquee({ ...current });
  }, []);

  const finishMarquee = useCallback((event) => {
    const current = marqueeRef.current;
    marqueeRef.current = null;
    setMarquee(null);
    if (!current) return;
    event.stopPropagation();
    if (!current.moved) {
      suppressNextClick();
      if (current.anchorId != null) {
        if (current.shiftKey) selectRangeTo(current.anchorId);
        else if (current.additive) toggleSelection(current.anchorId);
        else navigateToLine(current.anchorId);
      }
      else seekAt(event.clientX);
      return;
    }
    const trackRect = trackRef.current?.getBoundingClientRect();
    if (!trackRect) return;
    const left = Math.min(current.originX, current.currentX) - trackRect.left;
    const right = Math.max(current.originX, current.currentX) - trackRect.left;
    const top = Math.min(current.originY, current.currentY) - trackRect.top;
    const bottom = Math.max(current.originY, current.currentY) - trackRect.top;
    const from = clamp(left / pxPerSec, 0, total);
    const to = clamp(right / pxPerSec, 0, total);
    const ids = normalizedSegments
      .filter((segment) => {
        const row = rowOfId.get(segment._id) ?? 0;
        const rowTop = rowLayout[row]?.top ?? 0;
        const rowBottom = rowTop + (rowLayout[row]?.height ?? ROW_H);
        const rowIntersects = rowBottom >= top && rowTop <= bottom;
        return current.anchorId != null
          ? rowIntersects
          : rowIntersects && segment.end >= from && segment.start <= to;
      })
      .map((segment) => segment._id);
    setSelectedIds(new Set(ids));
    onSelectionCreated?.({
      count: ids.length,
      method: "paint",
      durationMs: Math.max(0, performance.now() - current.startedAt),
    });
    if (ids.length) selectionAnchorRef.current = ids[0];
    markInteraction();
  }, [markInteraction, navigateToLine, normalizedSegments, onSelectionCreated, pxPerSec, rowOfId, rowLayout, seekAt, selectRangeTo, suppressNextClick, toggleSelection, total]);

  const startDrag = useCallback((event, segment, mode) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    // Preventing native pointer focus must not strand Delete/arrow shortcuts
    // on the toolbar button that opened the timeline. Inline inputs stop
    // pointer propagation before reaching this handler and keep their caret.
    workspaceRef.current?.focus({ preventScroll: true });
    if ((event.metaKey || event.ctrlKey) && !event.shiftKey) {
      toggleSelection(segment._id);
      return;
    }
    if (mode === "move" && event.shiftKey) {
      selectRangeTo(segment._id);
      return;
    }
    const movingGroup = mode === "move" && selectedIds.has(segment._id) && selectedIds.size > 1;
    const ripple = !movingGroup && (
      mode === "end" ? rightEdgeRipple : mode === "move" && rippleEditing
    );
    const segmentIndex = normalizedSegments.findIndex((item) => item._id === segment._id);
    const resizeNeighbour = mode === "start"
      ? normalizedSegments[segmentIndex - 1]
      : mode === "end" ? normalizedSegments[segmentIndex + 1] : null;
    const snapshotSegments = movingGroup
      ? normalizedSegments.filter((item) => selectedIds.has(item._id))
      : ripple && mode === "move"
        ? normalizedSegments
        : ripple && mode === "end"
          ? normalizedSegments
        : ripple
          ? [segment, resizeNeighbour].filter(Boolean)
          : [segment];
    const snapshots = snapshotSegments
      .map((item) => ({ id: item._id, start: item.start, end: item.end }));
    if (!selectedIds.has(segment._id)) {
      selectionAnchorRef.current = segment._id;
      setSelectedIds(new Set([segment._id]));
    }
    dragRef.current = {
      captureTarget: event.currentTarget,
      pointerId: event.pointerId,
      id: segment._id,
      mode,
      originX: event.clientX,
      snapshots,
      // Every neighbour participates in collision/ripple bounds. Text-only
      // updates remain safe, but a changed timing document invalidates this
      // gesture rather than letting its stale preview overwrite newer data.
      timingDocument: normalizedSegments.map(({ _id, segment_id, start, end }) => ({ _id, segment_id, start, end })),
      origStart: segment.start,
      origEnd: segment.end,
      movingGroup,
      ripple,
      moved: false,
      pxPerSec,
      startedAt: performance.now(),
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    markInteraction();
    setLimitFeedback("");
    setPreview(movingGroup ? { changes: snapshots, mode } : { id: segment._id, start: segment.start, end: segment.end, mode });
  }, [markInteraction, normalizedSegments, pxPerSec, rightEdgeRipple, rippleEditing, selectRangeTo, selectedIds, toggleSelection]);

  const updateDrag = useCallback((event) => {
    const drag = dragRef.current;
    if (!drag) {
      updateMarquee(event);
      return;
    }
    const resizing = drag.mode === "start" || drag.mode === "end";
    const fineScale = resizing && event.altKey ? 0.1 : 1;
    const delta = ((event.clientX - drag.originX) / drag.pxPerSec) * fineScale;
    const movementThreshold = resizing ? 1 : CLICK_SLOP_PX;
    if (Math.abs(event.clientX - drag.originX) > movementThreshold) {
      drag.moved = true;
    }
    if (drag.movingGroup) {
      const safeDelta = clampMoveDelta(
        normalizedSegments,
        new Set(drag.snapshots.map((item) => item.id)),
        delta,
        editDuration,
        gapS,
      );
      setLimitFeedback(Math.abs(delta) > 1e-4 && Math.abs(safeDelta) < 1e-4
        ? "No hay espacio para mover esta selección."
        : "");
      setPreview({ changes: drag.snapshots.map((item) => ({ id: item.id, start: item.start + safeDelta, end: item.end + safeDelta })), mode: drag.mode });
      return;
    }
    let start = drag.origStart;
    let end = drag.origEnd;
    if (drag.mode === "start" || drag.mode === "end") {
      const requestedStart = drag.mode === "start" ? drag.origStart + delta : drag.origStart;
      const requestedEnd = drag.mode === "end" ? drag.origEnd + delta : drag.origEnd;
      const resize = drag.ripple && drag.mode === "end"
        ? rippleResizeEnd(
          normalizedSegments, drag.id, requestedEnd, editDuration, gapS, MIN_DUR_S,
        )
        : (() => {
          const bounded = clampResizeTiming(
            normalizedSegments, drag.id, requestedStart, requestedEnd,
            editDuration, gapS, MIN_DUR_S, drag.mode,
          );
          return bounded ? {
            changes: [{ id: drag.id, start: bounded.start, end: bounded.end }],
            blocked: bounded.blocked,
          } : null;
        })();
      const ownChange = resize?.changes?.find((change) => change.id === drag.id);
      if (ownChange) ({ start, end } = ownChange);
      const appliedBoundary = drag.mode === "start" ? start : end;
      const requestedBoundary = drag.mode === "start" ? requestedStart : requestedEnd;
      const limited = Math.abs(requestedBoundary - appliedBoundary) > 1e-4;
      setLimitFeedback(resize?.blocked || limited
        ? drag.ripple && drag.mode === "end"
          ? t("timeline.ripple_limit", "El ajuste llegó a su límite; las líneas no se superpusieron.")
          : "Ese borde toca otra línea. Para no modificarla, el ajuste se detuvo."
        : "");
      if (resize?.changes?.length > 1) {
        setPreview({ changes: resize.changes, mode: drag.mode });
        return;
      }
    } else {
      if (drag.ripple) {
        const move = shiftTimingWithAdjacent(
          normalizedSegments, drag.id, delta, editDuration, gapS,
        );
        const ownChange = move.changes.find((change) => change.id === drag.id);
        if (ownChange) ({ start, end } = ownChange);
        setLimitFeedback(move.blocked ? "La cadena llegó al límite disponible." : "");
        if (move.changes.length > 1) {
          setPreview({ changes: move.changes, mode: drag.mode });
          return;
        }
      } else {
        const safeDelta = clampMoveDelta(
          normalizedSegments, new Set([drag.id]), delta, editDuration, gapS,
        );
        start = drag.origStart + safeDelta;
        end = drag.origEnd + safeDelta;
        setLimitFeedback(Math.abs(delta) > 1e-4 && Math.abs(safeDelta) < 1e-4
          ? "No hay espacio para mover sólo esta línea. Ajustá uno de sus bordes o elegí En cadena."
          : "");
      }
    }
    setPreview({ id: drag.id, start, end, mode: drag.mode });
  }, [editDuration, gapS, normalizedSegments, t, updateMarquee]);

  const cancelPointerInteraction = useCallback((event, message = "Edición cancelada; se restauraron los tiempos anteriores.") => {
    for (const interaction of [dragRef.current, marqueeRef.current]) {
      const target = interaction?.captureTarget;
      if (target?.hasPointerCapture?.(interaction.pointerId)) {
        target.releasePointerCapture?.(interaction.pointerId);
      }
    }
    dragRef.current = null;
    marqueeRef.current = null;
    setPreview(null);
    setMarquee(null);
    setLimitFeedback(message);
    event?.stopPropagation?.();
  }, []);

  const documentChangedMessage = t("timeline.document_changed", "El documento cambió durante el ajuste. Volvé a arrastrar la línea.");
  const finishDrag = useCallback((event, segment) => {
    if (marqueeRef.current) {
      finishMarquee(event);
      return;
    }
    const drag = dragRef.current;
    if (drag && !sameTimingDocument(drag.timingDocument, normalizedSegments)) {
      cancelPointerInteraction(event, documentChangedMessage);
      return;
    }
    dragRef.current = null;
    const current = preview;
    setPreview(null);
    if (!drag || !current) return;
    event.stopPropagation();
    if (!drag.moved) {
      onFocus?.(segment._id);
      onSeek?.(xToTime(event.clientX), segment);
      markInteraction();
      return;
    }
    if (current.changes?.length > 1) {
      const changes = current.changes.filter((change) => {
        const original = drag.snapshots.find((item) => item.id === change.id);
        return original && (Math.abs(original.start - change.start) > 1e-3 || Math.abs(original.end - change.end) > 1e-3);
      });
      const durationMs = Math.max(0, performance.now() - drag.startedAt);
      if (changes.length) onDragStart?.();
      if (changes.length) onTimingChangeBatch?.(changes, {
        durationMs,
        operation: drag.mode === "end" && drag.ripple ? "ripple_resize" : drag.mode === "move" ? "move" : "resize",
      });
      if (changes.length && drag.movingGroup) onGroupMoved?.({ count: changes.length, delta: changes[0].start - drag.snapshots[0].start });
      return;
    }
    if (Math.abs(current.start - segment.start) > 1e-3 || Math.abs(current.end - segment.end) > 1e-3) {
      onDragStart?.();
      onTimingChange?.(segment._id, current.start, current.end, {
        operation: drag.mode === "end" && drag.ripple ? "ripple_resize" : drag.mode === "move" ? "move" : "resize",
      });
    }
  }, [cancelPointerInteraction, documentChangedMessage, finishMarquee, markInteraction, normalizedSegments, onDragStart, onFocus, onGroupMoved, onSeek, onTimingChange, onTimingChangeBatch, preview, xToTime]);

  useEffect(() => {
    const drag = dragRef.current;
    if (drag && !sameTimingDocument(drag.timingDocument, normalizedSegments)) {
      cancelPointerInteraction(undefined, documentChangedMessage);
    }
  }, [cancelPointerInteraction, documentChangedMessage, normalizedSegments]);

  const pointerInteractionActive = preview != null || marquee != null;
  useEffect(() => {
    if (!pointerInteractionActive) return undefined;
    // Pointer-down prevents browser focus changes. Escape must still cancel
    // when the previously focused control lives outside this workspace.
    const onEscape = (event) => {
      if (event.key !== "Escape" || event.isComposing || (!dragRef.current && !marqueeRef.current)) return;
      event.preventDefault();
      cancelPointerInteraction(event);
    };
    window.addEventListener("keydown", onEscape, true);
    return () => window.removeEventListener("keydown", onEscape, true);
  }, [cancelPointerInteraction, pointerInteractionActive]);

  const fitTimeline = useCallback(() => {
    setPxPerSec(fitZoom());
    setMoreActionsOpen(false);
  }, [fitZoom]);

  const nudgeSelection = useCallback((delta) => {
    const snapshots = normalizedSegments.filter((segment) => selectedIds.has(segment._id));
    if (!snapshots.length) return;
    if (rippleEditing && snapshots.length === 1) {
      const move = shiftTimingWithAdjacent(normalizedSegments, snapshots[0]._id, delta, editDuration, gapS);
      if (!move.changes.length) {
        setLimitFeedback("La cadena llegó al límite disponible.");
        return;
      }
      onDragStart?.();
      onTimingChangeBatch?.(move.changes, { operation: "move" });
      markInteraction();
      return;
    }
    const safeDelta = clampMoveDelta(normalizedSegments, selectedIds, delta, editDuration, gapS);
    if (Math.abs(safeDelta) < 1e-6) {
      setLimitFeedback(snapshots.length === 1
        ? "No hay espacio para mover sólo esta línea. Ajustá uno de sus bordes o elegí En cadena."
        : "No hay espacio para mover esta selección.");
      return;
    }
    onDragStart?.();
    onTimingChangeBatch?.(snapshots.map((segment) => ({
      id: segment._id,
      start: segment.start + safeDelta,
      end: segment.end + safeDelta,
    })));
    markInteraction();
  }, [editDuration, gapS, markInteraction, normalizedSegments, onDragStart, onTimingChangeBatch, rippleEditing, selectedIds]);

  const scrollToPlayhead = useCallback(() => {
    const sc = scrollRef.current;
    if (!sc || typeof sc.scrollTo !== "function" || Date.now() - lastInteractionRef.current < FOLLOW_SUPPRESS_MS) return;
    const x = labelWidth + currentTime * pxPerSec;
    const left = sc.scrollLeft;
    const right = left + sc.clientWidth;
    if (x < left + 80 || x > right - 120) {
      const target = Math.max(0, x - sc.clientWidth * 0.4);
      if (lastFollowTargetRef.current != null && Math.abs(target - lastFollowTargetRef.current) < 80) return;
      lastFollowTargetRef.current = target;
      sc.scrollTo({ left: target, behavior: "auto" });
    } else {
      lastFollowTargetRef.current = null;
    }
  }, [currentTime, pxPerSec, labelWidth]);

  useEffect(() => {
    if (isPlaying && followEnabled && editingTextId == null) scrollToPlayhead();
  }, [isPlaying, followEnabled, scrollToPlayhead, editingTextId]);

  // This surface owns horizontal scrolling only. scrollIntoView on a lyric
  // row also scrolls the outer editor/page and used to recenter the complete
  // workspace whenever the active lyric changed.

  const positionPlayheads = useCallback((time) => {
    const x = Math.max(0, Number(time) || 0) * pxPerSec;
    const transform = `translate3d(${x}px, 0, 0)`;
    if (playheadRef.current) playheadRef.current.style.transform = transform;
    if (activePlayheadRef.current) activePlayheadRef.current.style.transform = transform;
  }, [pxPerSec]);

  useEffect(() => {
    if (!isPlaying) positionPlayheads(currentTime);
  }, [currentTime, isPlaying, positionPlayheads]);

  useEffect(() => {
    if (!isPlaying) return undefined;
    let frame = 0;
    const paint = () => {
      positionPlayheads(playbackTimeRef?.current ?? semanticTimeRef.current);
      frame = requestAnimationFrame(paint);
    };
    frame = requestAnimationFrame(paint);
    return () => cancelAnimationFrame(frame);
  }, [isPlaying, playbackTimeRef, positionPlayheads]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const peaks = waveform?.peaks;
    if (!canvas || !peaks?.length) return;
    const ctx = canvas.getContext?.("2d");
    if (!ctx) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(trackWidth * dpr);
    canvas.height = Math.round(WAVE_H * dpr);
    canvas.style.width = `${trackWidth}px`;
    canvas.style.height = `${WAVE_H}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, trackWidth, WAVE_H);
    // Peaks span the source audio, never viewport padding or lyric outliers.
    // Keep their x coordinates on the same seconds scale as blocks/playhead.
    const waveformSeconds = knownWaveformDuration || (Number(duration) > 0 ? Number(duration) : total);
    const waveformWidth = waveformSeconds * pxPerSec;
    const stride = Math.max(1, Math.ceil(peaks.length / Math.max(1, Math.floor(waveformWidth / 4))));
    ctx.fillStyle = "rgba(139,124,246,0.45)";
    for (let i = 0; i < peaks.length; i += stride) {
      const x = (i / peaks.length) * waveformWidth;
      const magnitude = clamp(Math.abs(Number(peaks[i])) || 0, 0, 1);
      const height = Math.max(2, magnitude * (WAVE_H - 8));
      const visualStep = (stride / peaks.length) * waveformWidth;
      const barWidth = Math.max(1, Math.min(3, visualStep - 1));
      ctx.fillRect(x, (WAVE_H - height) / 2, barWidth, height);
    }
  }, [duration, knownWaveformDuration, pxPerSec, total, trackWidth, waveform]);

  useEffect(() => {
    if (editingTextId == null) return;
    const current = normalizedSegments.find(row => row._id === editingTextId);
    if (current) setTextDraft(current.text || "");
    else { textEditRef.current = null; setEditingTextId(null); }
  }, [normalizedSegments, editingTextId]);
  const startTextEdit = (segment, surface = "block") => {
    if (interactionBlocked) return;
    dragRef.current = null;
    marqueeRef.current = null;
    setPreview(null);
    setMarquee(null);
    markInteraction();
    editingRowHeight.current = rowHeights[segment._id] || ROW_H;
    textEditRef.current = { id: segment._id, original: segment.text || "" };
    setTextDraft(segment.text || "");
    setEditingPosition(null);
    setEditingSurface(surface);
    setEditingTextId(segment._id);
    onTextEditStart?.(segment._id, segment.text || "");
  };
  const commitTextEdit = (cancel = false, returnFocus = false) => {
    const edit = textEditRef.current;
    if (!edit) return;
    textEditRef.current = null;
    // Typing is already autosaved. Escape closes the field; it must not
    // restore an old snapshot over a reconciled remote correction.
    if (!cancel) onTextEditCommit?.(edit.id, textDraft);
    setEditingTextId(null);
    markInteraction();
    if (returnFocus) workspaceRef.current?.focus({ preventScroll: true });
  };
  const textInput = (index) => editingPosition && createPortal(
    <div className="fixed z-[100] pointer-events-auto" style={editingPosition}>
    <input ref={textInputRef} disabled={interactionBlocked} data-editor-task="text"
      aria-label={`${t("review_workspace.text", "Letra de esta línea")} ${index + 1}`}
      type="text" value={textDraft}
      onChange={event => { setTextDraft(event.target.value); onTextChange?.(editingTextId, event.target.value); }}
      onPointerDown={event => event.stopPropagation()} onClick={event => event.stopPropagation()}
      onDoubleClick={event => event.stopPropagation()}
      onBlur={() => commitTextEdit()}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing) return;
        if (["Enter", "Escape", "Tab"].includes(event.key)) event.stopPropagation();
        // The portal is outside DOM tab order of the workspace. Finish there
        // explicitly rather than stranding focus at the end of document.body.
        if (event.key === "Tab") { event.preventDefault(); commitTextEdit(false, true); }
        if (event.key === "Enter") { event.preventDefault(); commitTextEdit(false, true); }
        if (event.key === "Escape") { event.preventDefault(); commitTextEdit(true, true); }
      }}
      className="pointer-events-auto min-w-0 w-full rounded border border-brand/50 bg-surface-1 px-2 py-1 text-xs text-white outline-none"
    />
    </div>, document.body, `timeline-text-${editingTextId}`,
  );

  const clearSelection = useCallback(() => {
    selectionAnchorRef.current = null;
    setSelectedIds(new Set());
  }, []);

  const deleteSelection = useCallback(() => {
    if (!selectedIds.size || editingTextId != null) return;
    const deleted = onDeleteSelection?.([...selectedIds]);
    if (deleted !== false) clearSelection();
  }, [clearSelection, editingTextId, onDeleteSelection, selectedIds]);

  const deleteLine = useCallback((event, id) => {
    event.preventDefault();
    event.stopPropagation();
    const deleted = onDeleteSelection?.([id]);
    if (deleted !== false) {
      setSelectedIds((previous) => {
        if (!previous.has(id)) return previous;
        const next = new Set(previous);
        next.delete(id);
        return next;
      });
      if (selectionAnchorRef.current === id) selectionAnchorRef.current = null;
    }
  }, [onDeleteSelection]);

  const handleKeyDown = (event) => {
    const target = event.target;
    const typing = target?.isContentEditable || target?.closest?.("input, textarea, select, [contenteditable='true']");
    const nativeControl = target?.closest?.("button, a, summary");
    if ((event.code === "Space" || event.key === " ") && !typing
      && (!nativeControl || nativeControl.hasAttribute("data-timeline-line"))) {
      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat) onTogglePlayback?.();
      return;
    }
    if (event.key === "Escape") clearSelection();
    const targetIsEditable = ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(event.target?.tagName)
      || event.target?.isContentEditable;
    if ((event.key === "Delete" || event.key === "Backspace")
      && selectedIds.size > 0
      && !targetIsEditable) {
      event.preventDefault();
      deleteSelection();
      return;
    }
    if ((event.key === "ArrowLeft" || event.key === "ArrowRight")
      && selectedIds.size > 0
      && !targetIsEditable) {
      event.preventDefault();
      const amount = event.shiftKey ? 0.5 : event.altKey ? 0.01 : 0.1;
      nudgeSelection(event.key === "ArrowLeft" ? -amount : amount);
    }
  };

  const tickStep = nearestTick(120 / pxPerSec);
  const renderedPlayheadTime = isPlaying
    ? (playbackTimeRef?.current ?? currentTime)
    : currentTime;

  return (
    <div
      ref={workspaceRef}
      data-editor-task="timing"
      className="rounded-2xl bg-surface-2/40 ring-1 ring-white/[0.07] overflow-hidden outline-none focus-visible:ring-2 focus-visible:ring-brand-light"
      tabIndex={0}
      onKeyDown={handleKeyDown}
      aria-label={t("timeline.workspace", "Studio de tiempos")}
    >
      <div className="flex flex-wrap items-center gap-2 border-b border-white/10 p-3">
        <button type="button" className="rounded bg-brand/20 px-3 py-2 text-xs text-white"
          onClick={() => setInsertTime(Number(Math.min(editDuration, Math.max(0, currentTime)).toFixed(2)))}>{t("timeline.add_at_cursor")}</button>
        {insertTime != null && <form className="flex flex-wrap items-center gap-2" onSubmit={event => {
          event.preventDefault();
          const id = onAddAtTime?.(Number(insertTime));
          if (id != null) { setInsertTime(null); setEditingSurface("label"); setEditingTextId(id); setTextDraft(""); textEditRef.current = { id, original: "" }; onTextEditStart?.(id, ""); }
        }}>
          <label className="text-xs text-white">{t("timeline.insert_time")} <input aria-label={t("timeline.insert_time_label")} type="number" step="0.01" min="0" max={editDuration} value={insertTime} onChange={event => setInsertTime(event.target.value)} className="w-24 rounded bg-surface-1 p-2" required /></label>
          <button type="submit" className="rounded bg-brand px-3 py-2 text-xs text-white">{t("timeline.insert_and_edit")}</button>
          <button type="button" className="text-xs text-white" onClick={() => setInsertTime(null)}>{t("common.cancel")}</button>
        </form>}
      </div>
      {repeatProposal}
      <div className="relative flex items-center justify-between gap-4 px-4 sm:px-5 py-4 border-b border-white/[0.07] flex-wrap bg-gradient-to-r from-white/[0.025] to-brand/[0.035]">
        <div className="flex items-center gap-3 min-w-0">
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-brand/15 text-brand-light ring-1 ring-brand/25" aria-hidden="true">
            <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" viewBox="0 0 24 24">
              <path d="M4 7h7v4H4zM13 13h7v4h-7z" /><path d="M4 3v18" strokeLinecap="round" />
            </svg>
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <p className="text-sm font-semibold text-white tracking-tight">{t("timeline.title", "Ajustar tiempos")}</p>
              <span className="text-[10px] text-ink-tertiary tabular-nums">{normalizedSegments.length} {t("timeline.lines_count", "líneas")}</span>
            </div>
            <p className="text-[11px] text-ink-tertiary truncate">{t("timeline.subtitle", "Click reproduce · arrastrá el fondo para seleccionar")}</p>
          </div>
          {saveStatus === "saving" && <span className="text-[10px] text-ink-tertiary animate-pulse">{t("timeline.saving", "Guardando…")}</span>}
          {saveStatus === "saved" && <span className="text-[10px] text-emerald-300">✓ {t("timeline.saved", "Guardado")}</span>}
          {saveStatus === "local" && <span className="text-[10px] text-amber-300">{t("timeline.local_changes", "Cambios locales")}</span>}
          {saveStatus === "offline" && <span className="text-[10px] text-red-300">{t("timeline.offline", "Sin conexión")}</span>}
          {saveStatus === "error" && <span className="text-[10px] text-red-300">{t("timeline.save_error", "Sin guardar")}</span>}
          {saveStatus === "conflict" && <span className="text-[10px] text-amber-300">{t("timeline.conflict", "Conflicto detectado")}</span>}
        </div>
        <div className="relative flex items-center gap-2" data-testid="timeline-primary-actions" data-selected-count={selectedIds.size}>
          <div role="group" aria-label={t("timeline.edit_behavior", "Comportamiento del ajuste")} className="hidden sm:inline-flex h-9 overflow-hidden rounded-xl bg-black/15 ring-1 ring-white/[0.1]">
            <button
              type="button"
              aria-pressed={rightEdgeRipple}
              onClick={() => { setRightEdgeRipple(true); setLimitFeedback(""); }}
              className={`px-3 text-[10px] font-medium transition-colors ${rightEdgeRipple ? "bg-brand/25 text-brand-light" : "text-ink-tertiary hover:bg-white/[0.05] hover:text-white"}`}
              title={t("timeline.ripple_trim_hint", "Al extender una línea, empuja sólo las siguientes que choquen")}
            >
              {t("timeline.ripple_trim", "Empujar siguientes")}
            </button>
            <button
              type="button"
              aria-pressed={!rightEdgeRipple}
              onClick={() => { setRightEdgeRipple(false); setLimitFeedback(""); }}
              className={`border-l border-white/[0.08] px-3 text-[10px] font-medium transition-colors ${!rightEdgeRipple ? "bg-emerald-400/15 text-emerald-200" : "text-ink-tertiary hover:bg-white/[0.05] hover:text-white"}`}
              title={t("timeline.safe_mode_hint", "Modo seguro: nunca modifica otras líneas")}
            >
              {t("timeline.safe_mode", "Solo esta línea")}
            </button>
          </div>
          <button type="button" onClick={fitTimeline} title={t("timeline.fit_hint", "Ver la canción completa")} className="h-9 px-3 rounded-xl text-[11px] font-medium text-white bg-white/[0.055] ring-1 ring-white/[0.1] hover:bg-white/[0.09] transition-colors">{t("timeline.fit", "Ver canción completa")}</button>
          <button
            type="button"
            aria-expanded={moreActionsOpen}
            aria-controls="timeline-more-actions"
            onClick={() => setMoreActionsOpen((value) => !value)}
            aria-label={t("editor.more_actions", "Más acciones")}
            className="grid h-9 w-9 place-items-center rounded-xl text-ink-secondary ring-1 ring-white/[0.1] hover:text-white hover:bg-white/[0.06] transition-colors"
          >
            <svg className="h-4 w-4" fill="currentColor" viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>
          </button>
          {moreActionsOpen && (
            <>
            <button type="button" tabIndex={-1} aria-hidden="true" onClick={() => setMoreActionsOpen(false)} className="fixed inset-0 z-40 cursor-default" />
            <div id="timeline-more-actions" role="menu" className="absolute right-0 top-full z-50 mt-2 w-64 overflow-hidden rounded-2xl bg-surface-1 p-1.5 ring-1 ring-white/[0.1] shadow-2xl shadow-black/50">
              <button
                type="button"
                onClick={() => {
                  if (followEnabled && followSuppressed) {
                    if (followTimerRef.current) clearTimeout(followTimerRef.current);
                    followTimerRef.current = null;
                    lastInteractionRef.current = 0;
                    lastFollowTargetRef.current = null;
                    setFollowSuppressed(false);
                    scrollToPlayhead();
                  } else setFollowEnabled(value => !value);
                }}
                aria-pressed={followEnabled}
                title={t("timeline.follow_hint", "Mantener la línea activa visible")}
                role="menuitem"
                className={`w-full rounded-xl px-3 py-2.5 text-left text-[11px] transition-colors ${followEnabled && !followSuppressed ? "text-brand-light bg-brand/10" : "text-ink-secondary hover:text-white hover:bg-white/[0.05]"}`}
              >
                <span className="block font-medium">{followEnabled && followSuppressed ? t("timeline.resume", "Reanudar seguimiento") : t("timeline.follow", "Seguir reproducción")}</span>
                <span className="mt-0.5 block text-[10px] text-ink-tertiary">{t("timeline.follow_desc", "Mantiene el playhead visible")}</span>
              </button>
              <div className="my-1 flex items-center justify-between rounded-xl px-3 py-2 text-[11px] text-ink-secondary hover:bg-white/[0.04]">
                <span>{t("timeline.zoom", "Zoom")}</span>
                <div className="inline-flex items-center h-7 rounded-lg ring-1 ring-white/[0.1] overflow-hidden">
                  <button type="button" onClick={() => setPxPerSec((value) => Math.max(ZOOM_MIN, value - ZOOM_STEP))} className="w-7 h-full hover:text-white hover:bg-white/[0.06]" aria-label={t("timeline.zoom_out", "Alejar")}>−</button>
                  <span data-testid="timeline-zoom" className="w-16 text-center text-[9px] text-ink-tertiary tabular-nums">{Math.round(pxPerSec)} px/s</span>
                  <button type="button" onClick={() => setPxPerSec((value) => Math.min(ZOOM_MAX, value + ZOOM_STEP))} className="w-7 h-full hover:text-white hover:bg-white/[0.06]" aria-label={t("timeline.zoom_in", "Acercar")}>+</button>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setRippleEditing((value) => !value)}
                aria-checked={rippleEditing}
                role="menuitemcheckbox"
                className={`w-full rounded-xl px-3 py-2.5 text-left text-[11px] transition-colors ${rippleEditing ? "text-brand-light bg-brand/10" : "text-ink-secondary hover:text-white hover:bg-white/[0.05]"}`}
              >
                <span className="block font-medium">{t("timeline.move_ripple", "Mover en cadena")}</span>
                <span className="mt-0.5 block text-[10px] text-ink-tertiary">{t("timeline.move_ripple_hint", "Al mover un bloque, desplaza las líneas pegadas")}</span>
              </button>
              <button type="button" role="menuitem" onClick={() => { onReset?.(); setMoreActionsOpen(false); }} className="w-full rounded-xl px-3 py-2.5 text-left text-[11px] text-ink-secondary hover:text-white hover:bg-white/[0.05]">
                <span className="block font-medium">{t("timeline.reset", "Restaurar tiempos originales")}</span>
                <span className="mt-0.5 block text-[10px] text-ink-tertiary">{t("timeline.reset_desc", "Deshace todos los ajustes de timing")}</span>
              </button>
            </div>
            </>
          )}
        </div>
      </div>

      <div className="flex border-b border-white/[0.06] sm:hidden" role="group" aria-label={t("timeline.edit_behavior_mobile", "Comportamiento del ajuste móvil")}>
        <button type="button" aria-pressed={rightEdgeRipple} onClick={() => { setRightEdgeRipple(true); setLimitFeedback(""); }} className={`flex-1 px-3 py-2 text-[10px] font-medium ${rightEdgeRipple ? "bg-brand/20 text-brand-light" : "text-ink-tertiary"}`}>{t("timeline.ripple_trim", "Empujar siguientes")}</button>
        <button type="button" aria-pressed={!rightEdgeRipple} onClick={() => { setRightEdgeRipple(false); setLimitFeedback(""); }} className={`flex-1 border-l border-white/[0.06] px-3 py-2 text-[10px] font-medium ${!rightEdgeRipple ? "bg-emerald-400/12 text-emerald-200" : "text-ink-tertiary"}`}>{t("timeline.safe_mode", "Solo esta línea")}</button>
      </div>

      {limitFeedback && (
        <div data-testid="timeline-limit-feedback" role="status" className="flex items-center gap-2 border-b border-amber-300/15 bg-amber-300/[0.07] px-4 sm:px-5 py-2 text-[10px] text-amber-100">
          <span aria-hidden="true">↔</span>
          <span>{limitFeedback}</span>
        </div>
      )}

      {(
        <div data-testid="timeline-selection-help" aria-live="polite" className="flex items-center gap-2.5 border-b border-brand/20 bg-gradient-to-r from-brand/20 via-brand/10 to-transparent px-4 sm:px-5 py-2.5 flex-wrap">
          <span className="inline-flex h-7 min-w-[76px] items-center justify-center whitespace-nowrap rounded-lg bg-brand px-2.5 text-[11px] font-semibold tabular-nums text-white shadow-lg shadow-brand/20">{selectedIds.size} {selectedIds.size === 1 ? "línea" : "líneas"}</span>
          <span className="text-[11px] text-ink-secondary">{t("timeline.move_selection", "Mover selección")}</span>
          <div className="inline-flex overflow-hidden rounded-lg ring-1 ring-white/[0.12]">
            <button type="button" disabled={!selectedIds.size} onClick={() => nudgeSelection(-0.1)} className="h-7 px-2.5 text-[10px] text-ink-secondary hover:bg-white/[0.07] hover:text-white">{t("timeline.nudge_back", "−100 ms")}</button>
            <button type="button" disabled={!selectedIds.size} onClick={() => nudgeSelection(0.1)} className="h-7 border-l border-white/[0.08] px-2.5 text-[10px] text-ink-secondary hover:bg-white/[0.07] hover:text-white">{t("timeline.nudge_forward", "+100 ms")}</button>
          </div>
          <span className="hidden sm:inline text-[10px] text-ink-tertiary">{t("timeline.paint_rows_hint", "Arrastrá para seleccionar varias líneas")}</span>
          <div className="ml-auto flex items-center gap-1.5">
            {onDuplicateLine && (
              <button
                type="button"
                disabled={selectedIds.size !== 1}
                onClick={() => {
                  const copiedId = onDuplicateLine([...selectedIds][0]);
                  if (copiedId != null) {
                    setSelectedIds(new Set([copiedId]));
                    selectionAnchorRef.current = copiedId;
                  }
                }}
                className="h-8 rounded-lg bg-white/[0.08] px-3 text-[11px] font-medium text-white ring-1 ring-white/[0.15] hover:bg-white/[0.14] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-light disabled:opacity-40 disabled:cursor-not-allowed"
              >
                {t("timeline.duplicate_line", "Duplicar línea")}
              </button>
            )}
            <button
              type="button"
              onClick={deleteSelection}
              disabled={!selectedIds.size}
              aria-keyshortcuts="Delete Backspace"
              className="inline-flex h-8 min-w-[144px] items-center justify-center gap-1.5 whitespace-nowrap rounded-lg bg-red-400/10 px-3 text-[10px] font-semibold text-red-200 ring-1 ring-red-300/20 transition-colors hover:bg-red-400/20 hover:ring-red-300/35 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-200"
            >
              <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth="1.8" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13M10 11v5m4-5v5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              {(selectedIds.size === 1
                ? t("timeline.delete_selected_one", "Eliminar 1 línea")
                : t("timeline.delete_selected_many", "Eliminar {n} líneas")
              ).replace("{n}", selectedIds.size)}
            </button>
            <button type="button" onClick={clearSelection} disabled={!selectedIds.size} className="h-7 px-2.5 rounded-lg text-[10px] text-ink-secondary hover:text-white hover:bg-white/[0.06]" aria-label={t("timeline.clear_selection", "Limpiar selección")}>{t("timeline.clear", "Limpiar")}</button>
          </div>
        </div>
      )}
      <div
        ref={scrollRef}
        data-testid="timeline-scroll"
        data-scroll-owner="horizontal-only"
        className="overflow-x-auto overflow-y-hidden overscroll-x-contain"
        style={{ scrollPaddingLeft: labelWidth + 12 }}
        onWheel={markInteraction}
      >
        <div className="relative min-w-full" style={{ width: surfaceWidth }}>
          <div className="pointer-events-none sticky left-0 z-50" style={{ width: labelWidth, height: 0 }}>
            <div role="separator" aria-orientation="vertical" tabIndex={0}
              data-testid="timeline-sidebar-resizer"
              aria-label={t("timeline.resize_sidebar")}
              title={t("timeline.resize_sidebar_hint")}
              aria-valuemin={MIN_LABEL_W} aria-valuemax={maxLabelWidth} aria-valuenow={Math.round(labelWidth)}
              className="pointer-events-auto absolute top-0 w-2.5 cursor-col-resize touch-none select-none outline-none group focus-visible:bg-brand/30 hover:bg-brand/20"
              style={{ left: labelWidth - 5, height: trackHeight + 36 + 56 }}
              onPointerDown={event => {
                if (event.button !== 0) return;
                event.preventDefault(); event.stopPropagation();
                event.currentTarget.focus({ preventScroll: true });
                railResizeRef.current = { pointerId: event.pointerId, x: event.clientX, width: labelWidth };
                event.currentTarget.setPointerCapture?.(event.pointerId);
                markInteraction();
              }}
              onPointerMove={event => {
                const drag = railResizeRef.current;
                if (!drag || drag.pointerId !== event.pointerId) return;
                event.preventDefault(); event.stopPropagation();
                setPreferredLabelWidth(clamp(drag.width + event.clientX - drag.x, MIN_LABEL_W, maxLabelWidth));
                markInteraction();
              }}
              onPointerUp={event => {
                const drag = railResizeRef.current;
                if (!drag || drag.pointerId !== event.pointerId) return;
                event.stopPropagation();
                setPreferredLabelWidth(clamp(drag.width + event.clientX - drag.x, MIN_LABEL_W, maxLabelWidth));
                railResizeRef.current = null;
                if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
              }}
              onPointerCancel={event => {
                const drag = railResizeRef.current;
                if (!drag || drag.pointerId !== event.pointerId) return;
                setPreferredLabelWidth(drag.width);
                railResizeRef.current = null;
              }}
              onLostPointerCapture={() => { railResizeRef.current = null; }}
              onDoubleClick={event => { event.preventDefault(); event.stopPropagation(); setPreferredLabelWidth(DEFAULT_LABEL_W); }}
              onKeyDown={event => {
                if (event.key === "Escape" && railResizeRef.current) {
                  event.preventDefault(); event.stopPropagation();
                  setPreferredLabelWidth(railResizeRef.current.width);
                  railResizeRef.current = null;
                  return;
                }
                const delta = event.shiftKey ? 40 : 20;
                const next = event.key === "ArrowLeft" ? labelWidth - delta : event.key === "ArrowRight" ? labelWidth + delta
                  : event.key === "Home" ? MIN_LABEL_W : event.key === "End" ? maxLabelWidth : null;
                if (next == null) return;
                event.preventDefault(); event.stopPropagation();
                setPreferredLabelWidth(clamp(next, MIN_LABEL_W, maxLabelWidth));
                markInteraction();
              }}>
              <span aria-hidden="true" className="absolute inset-y-0 left-1 w-px bg-white/15 group-hover:bg-brand-light group-focus-visible:bg-brand-light" />
            </div>
          </div>
          <div data-testid="timeline-ruler" className="relative h-9 border-b border-white/[0.06] bg-surface-1/90">
            <div className="sticky left-0 z-40 flex h-full items-center border-r border-white/[0.08] bg-surface-1/95 px-4 text-[9px] font-semibold uppercase tracking-[0.16em] text-ink-tertiary" style={{ width: labelWidth }}>{t("timeline.lyrics_rail", "Letras")}<button type="button" className="ml-auto rounded px-2 py-1 text-base text-white hover:bg-brand/20" aria-label={t("timeline.add_from_sidebar")} onClick={() => setInsertTime(Number(Math.max(0, Math.min(editDuration, currentTime)).toFixed(2)))}>+</button></div>
            <div className="absolute inset-y-0 cursor-pointer" style={{ left: labelWidth, width: trackWidth }} onClick={(event) => seekAt(event.clientX)}>
              {ticks.map((time) => (
                <div key={time} className="absolute top-0 bottom-0 border-l border-white/[0.08] pointer-events-none" style={{ left: time * pxPerSec }}>
                  <span className="absolute top-1 left-1 text-[9px] text-ink-tertiary tabular-nums whitespace-nowrap">{fmt(time)}</span>
                </div>
              ))}
            </div>
          </div>

          <div className="relative h-14 border-b border-white/[0.06] bg-brand/[0.035]">
            <div className="sticky left-0 z-40 flex h-full items-center border-r border-white/[0.08] bg-surface-1/95 px-4 text-[10px] text-ink-tertiary" style={{ width: labelWidth }}>
              <span className="inline-flex min-w-0 items-center gap-2">
                <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-brand-light/70" />
                <span className="min-w-0">
                  <span className="block truncate font-medium text-ink-secondary">{t("timeline.waveform", "Audio de la canción")}</span>
                  <span className="mt-0.5 hidden truncate text-[8px] text-ink-tertiary xl:block">{t("timeline.waveform_hint", "Picos = voz o sonido")}</span>
                </span>
              </span>
            </div>
            <div className="absolute inset-y-0 cursor-pointer" style={{ left: labelWidth, width: trackWidth }} onClick={(event) => seekAt(event.clientX)}>
              {waveform?.peaks?.length ? <canvas ref={canvasRef} className="absolute inset-0 pointer-events-none opacity-80" aria-hidden="true" /> : null}
              {!waveform?.peaks?.length && waveformLoading && (
                <div className="absolute inset-0 flex items-center gap-1.5 overflow-hidden px-4" role="status">
                  {[20, 44, 68, 34, 55, 28, 62, 39, 71, 31, 48, 24].map((height, index) => (
                    <span key={index} className="w-1 animate-pulse rounded-full bg-brand-light/35" style={{ height: `${height}%`, animationDelay: `${index * 65}ms` }} aria-hidden="true" />
                  ))}
                  <span className="ml-2 text-[10px] text-ink-tertiary">{t("timeline.waveform_loading", "Preparando guía de audio…")}</span>
                </div>
              )}
              {!waveform?.peaks?.length && !waveformLoading && (
                <div className="absolute inset-0 flex items-center px-4 text-[10px] text-ink-tertiary" role="status">
                  {t("timeline.waveform_unavailable", "Guía visual no disponible · podés escuchar y ajustar normalmente")}
                </div>
              )}
              {unsafeWindows.map((qualityWindow, index) => {
                const from = Number(qualityWindow?.start);
                const to = Number(qualityWindow?.end);
                if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
                // Clamp contra la duración: algunas razones (p.ej.
                // live_structural_disagreement) generan ventanas que terminan
                // después del audio, y sin esto la banda estiraba el track y
                // creaba scroll fantasma.
                const fromClamped = Math.max(0, Math.min(from, total));
                const toClamped = Math.max(fromClamped, Math.min(to, total));
                const left = fromClamped * pxPerSec;
                const width = Math.max(2, (toClamped - fromClamped) * pxPerSec);
                return (
                  <div
                    key={qualityWindow?.id ?? `unsafe-${index}`}
                    className="pointer-events-none absolute top-0 h-1.5 rounded-b-sm bg-amber-300/80 shadow-[0_0_8px_rgba(252,211,77,.28)]"
                    style={{ left, width }}
                    title={`${t("timeline.unsafe_window", "Zona a revisar")}: ${unsafeWindowReasonLabel(qualityWindow, t)}`}
                    data-testid="timeline-unsafe-window"
                    aria-hidden="true"
                  />
                );
              })}
            </div>
          </div>

          <div className="relative" style={{ width: surfaceWidth, height: trackHeight }}>
            <div className="sticky left-0 z-40 border-r border-white/[0.08] bg-surface-1/95 shadow-[12px_0_24px_rgba(0,0,0,.18)]" ref={labelRailRef} style={{ width: labelWidth }}>
              {normalizedSegments.map((segment, index) => {
                const isSelected = selectedIds.has(segment._id);
                const isActive = activeId === segment._id;
                return (
                  <div
                    key={`label-${segment._id}`}
                    data-line-id={segment._id}
                    data-testid="timeline-label-row"
                    data-active={isActive ? "true" : "false"}
                    data-playing={isActive && isPlaying ? "true" : "false"}
                    data-selected={isSelected ? "true" : "false"}
                    aria-current={isActive ? "true" : undefined}
                    className={`relative flex select-none cursor-crosshair items-center gap-2 border-b px-3 transition-colors ${isActive ? "border-cyan-300/30 bg-cyan-300/[0.11]" : isSelected ? "border-brand/20 bg-brand/15" : "border-white/[0.045] hover:bg-white/[0.035]"}`}
                    style={{ minHeight: ROW_H, height: editingTextId === segment._id ? editingRowHeight.current : undefined, overflow: editingTextId === segment._id ? "hidden" : undefined, touchAction: "pan-y" }}
                    title={t("timeline.paint_rows_hint", "Arrastrá para seleccionar varias líneas")}
                    onDoubleClick={event => { if (event.target.closest("input, [data-testid=timeline-delete-line]")) return; event.preventDefault(); event.stopPropagation(); startTextEdit(segment, "label"); }}
                    onPointerDown={(event) => beginMarquee(event, segment._id)}
                    onPointerMove={updateMarquee}
                    onPointerUp={finishMarquee}
                    onPointerCancel={cancelPointerInteraction}
                  >
                    {editingTextId === segment._id && editingSurface === "label" ? <div className="min-w-0 flex-1 py-2">{textInput(index)}</div> : <button type="button" data-timeline-line className="flex min-w-0 flex-1 items-center gap-2 self-stretch text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-light"
                      aria-label={`${t("timeline.go_to_line", "Ir a la línea")} ${index + 1}: ${segment.text}`}
                      onClick={(event) => {
                        if (event.detail === 0) { event.stopPropagation(); navigateToLine(segment._id); }
                      }}>
                    {isActive && <span className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-cyan-300 shadow-[0_0_10px_rgba(103,232,249,.8)]" aria-hidden="true" />}
                    <span className={`grid h-5 w-5 shrink-0 place-items-center rounded-md text-[9px] font-semibold tabular-nums ${isActive ? "bg-cyan-300 text-slate-950" : isSelected ? "bg-brand text-white" : "bg-white/[0.05] text-ink-tertiary"}`}>{isActive ? (isPlaying ? "▶" : "•") : index + 1}</span>
                    <span className={`min-w-0 flex-1 whitespace-pre-wrap break-words py-2 text-[11px] font-medium leading-5 ${isActive ? "text-white" : "text-ink-secondary"}`}>{segment.text || "Línea sin texto"}</span>
                    {isActive && <span className="absolute right-12 top-0.5 hidden text-[8px] font-semibold uppercase tracking-[0.12em] text-cyan-200 xl:inline">{isPlaying ? t("timeline.playing", "Sonando") : t("timeline.current", "Actual")}</span>}
                    <span className="shrink-0 text-[9px] tabular-nums text-ink-tertiary">{fmt(segment.start)}</span>
                    </button>}
                    <button
                      type="button"
                      data-testid="timeline-delete-line"
                      onPointerDown={(event) => event.stopPropagation()}
                      onClick={(event) => deleteLine(event, segment._id)}
                      aria-label={`${t("timeline.delete_line", "Eliminar línea")} ${index + 1}`}
                      title={t("timeline.delete_line_hint", "Eliminar esta línea")}
                      className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-red-300/70 ring-1 ring-transparent transition-colors hover:bg-red-400/12 hover:text-red-200 hover:ring-red-300/20 focus-visible:bg-red-400/12 focus-visible:text-red-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-200"
                    >
                      <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth="1.8" viewBox="0 0 24 24" aria-hidden="true">
                        <path d="M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13M10 11v5m4-5v5" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    </button>
                  </div>
                );
              })}
            </div>

            <div
              ref={trackRef}
              data-testid="timeline-lane"
              data-px-per-sec={pxPerSec}
              className="absolute top-0 cursor-crosshair bg-[linear-gradient(90deg,rgba(255,255,255,.018)_1px,transparent_1px)]"
              style={{ left: labelWidth, width: trackWidth, height: trackHeight, backgroundSize: `${Math.max(24, tickStep * pxPerSec)}px 100%` }}
              onContextMenu={event => { if (event.target.closest("input, textarea")) return; event.preventDefault(); event.stopPropagation(); setInsertTime(Number(xToTime(event.clientX).toFixed(2))); }}
              onPointerDown={(event) => beginMarquee(event)}
              onPointerMove={updateMarquee}
              onPointerUp={finishMarquee}
              onPointerCancel={cancelPointerInteraction}
              onClick={(event) => {
                event.stopPropagation();
                if (!marqueeRef.current && !clickSuppressRef.current) seekAt(event.clientX);
              }}
            >
            {normalizedSegments.map((segment, index) => {
              const previewItem = preview?.changes
                ? preview.changes.find((change) => change.id === segment._id) || null
                : preview?.id === segment._id ? preview : null;
              const start = previewItem?.start ?? segment.start;
              const end = previewItem?.end ?? segment.end;
              const width = Math.max(MIN_BLOCK_PX, (end - start) * pxPerSec);
              const moveHitWidth = Math.max(width, MOVE_HIT_MIN_PX);
              const moveHitOverflow = (moveHitWidth - width) / 2;
              const isSelected = selectedIds.has(segment._id);
              const isActive = activeId === segment._id;
              const isFocused = focusedSegId === segment._id;
              const isRecent = highlightedIds?.has?.(segment._id);
              return (
                <div
                  key={segment._id}
                  title={`${fmt(start)} → ${fmt(end)}`}
                  data-testid="timeline-segment"
                  data-line-id={segment._id}
                  tabIndex={editingTextId === segment._id ? -1 : 0}
                  role={editingTextId === segment._id ? undefined : "button"}
                  aria-pressed={editingTextId === segment._id ? undefined : isSelected}
                  aria-label={`Línea ${index + 1}: ${segment.text}. ${fmt(start)} a ${fmt(end)}`}
                  className={`absolute z-10 cursor-grab active:cursor-grabbing rounded-lg ring-1 transition-colors select-none ${isSelected ? "bg-brand/30" : isActive ? "bg-cyan-400/25 shadow-[0_0_22px_rgba(34,211,238,.16)]" : "bg-surface-3/95"} ${isSelected ? "ring-2 ring-brand-light shadow-[0_0_0_3px_rgba(139,92,246,.13)]" : isActive ? "ring-cyan-300/60" : "ring-white/[0.18] hover:ring-white/[0.32]"} ${isFocused ? "outline outline-1 outline-white/80" : ""} ${isRecent ? "ring-accent" : ""}`}
                  style={{ left: start * pxPerSec, top: rowLayout[index].top + 7, width, height: rowLayout[index].height - 14, touchAction: "none", scrollMarginLeft: labelWidth + 12 }}
                  onClick={(event) => event.stopPropagation()}
                  onKeyDown={(event) => {
                    if (event.target !== event.currentTarget) return;
                    if (event.key === "Enter") {
                      event.preventDefault();
                      toggleSelection(segment._id);
                    }
                  }}
                >
                  <div
                    data-testid="timeline-segment-body"
                    className="absolute bottom-0 top-0 left-1/2 z-30 cursor-grab active:cursor-grabbing"
                    style={{ width: moveHitWidth, transform: "translateX(-50%)", touchAction: "none" }}
                    title={t("timeline.move_range_hint", "Arrastrá para mover · Shift+click selecciona un rango")}
                    onPointerDown={(event) => startDrag(event, segment, "move")}
                    onPointerMove={updateDrag}
                    onPointerUp={(event) => finishDrag(event, segment)}
                    onPointerCancel={cancelPointerInteraction}
                    onDoubleClick={(event) => {
                      event.preventDefault();
                      event.stopPropagation();
                      startTextEdit(segment);
                    }}
                  />
                  <div data-testid="timeline-edge-start" className="group/edge absolute top-0 bottom-0 z-20 cursor-ew-resize" style={{ width: EDGE_PX, left: -(moveHitOverflow + EDGE_PX), touchAction: "none" }} title={t("timeline.drag_start", "Arrastrá: cuándo ENTRA la línea · Alt para ajuste fino")} onPointerDown={(event) => startDrag(event, segment, "start")} onPointerMove={updateDrag} onPointerUp={(event) => finishDrag(event, segment)} onPointerCancel={cancelPointerInteraction}>
                    <span className="absolute inset-y-1 right-0 w-1 rounded-full bg-brand-light/70 transition-all group-hover/edge:inset-y-0.5 group-hover/edge:bg-white group-hover/edge:shadow-[0_0_8px_rgba(255,255,255,.7)]" />
                  </div>
                  <div data-testid="timeline-edge-end" className="group/edge absolute top-0 bottom-0 z-20 cursor-ew-resize" style={{ width: EDGE_PX, right: -(moveHitOverflow + EDGE_PX), touchAction: "none" }} title={t("timeline.drag_end", "Arrastrá: cuándo SALE la línea · Alt para ajuste fino")} onPointerDown={(event) => startDrag(event, segment, "end")} onPointerMove={updateDrag} onPointerUp={(event) => finishDrag(event, segment)} onPointerCancel={cancelPointerInteraction}>
                    <span className="absolute inset-y-1 left-0 w-1 rounded-full bg-brand-light/70 transition-all group-hover/edge:inset-y-0.5 group-hover/edge:bg-white group-hover/edge:shadow-[0_0_8px_rgba(255,255,255,.7)]" />
                  </div>
                  <div
                    className={`absolute inset-0 flex items-center gap-2 px-3 pl-4 pointer-events-none ${editingTextId === segment._id ? "z-40" : "z-10"}`}
                  >
                    {width >= 54 && <span className="text-[9px] text-ink-tertiary tabular-nums shrink-0">{fmt(start)}</span>}
                    {editingTextId === segment._id && editingSurface === "block" ? (
                      <div className="pointer-events-auto relative z-50 min-w-[240px]">{textInput(index)}</div>
                    ) : width >= 32 ? (
                      <span className="min-w-0 truncate text-xs text-white/90 pointer-events-auto cursor-text" onDoubleClick={(event) => { event.stopPropagation(); startTextEdit(segment); }} title={`${segment.text}\n\n— Doble-click para corregir`}>{segment.text}</span>
                    ) : null}
                  </div>
                  {isFocused && editingTextId == null && <button type="button"
                    aria-label={t("timeline.delete_in_editor").replace("{n}", index + 1)}
                    onPointerDown={event => event.stopPropagation()}
                    onClick={event => deleteLine(event, segment._id)}
                    className="absolute -right-8 top-0 z-50 h-8 w-8 rounded bg-surface-1 text-red-200 ring-1 ring-white/20">×</button>}
                  {previewItem && (preview?.mode === "start" || preview?.mode === "end") && (
                    <span className="pointer-events-none absolute -top-7 right-0 z-40 rounded-md bg-black/90 px-2 py-1 text-[9px] font-medium text-white shadow-xl ring-1 ring-white/[0.12] tabular-nums whitespace-nowrap">
                      {fmtPrecise(start)} → {fmtPrecise(end)}
                    </span>
                  )}
                </div>
              );
            })}

            {normalizedSegments.map((segment, index) => (
              <div key={`row-${segment._id}`} className="absolute left-0 right-0 border-b border-white/[0.035] pointer-events-none" style={{ top: rowLayout[index].top + rowLayout[index].height - 1 }} />
            ))}

            {normalizedSegments.length === 0 && (
              <div className="absolute inset-0 grid place-items-center text-center pointer-events-none">
                <div className="rounded-xl bg-surface-2/80 ring-1 ring-white/[0.1] px-4 py-3">
                  <p className="text-xs text-white">{t("timeline.empty_title", "No hay líneas para ajustar")}</p>
                  <p className="mt-1 text-[10px] text-ink-tertiary">{t("timeline.empty_hint", "Volvé a Revisar letra o recargá la letra")}</p>
                </div>
              </div>
            )}

            {marquee && (
              <div className="absolute z-20 rounded-lg bg-brand/15 ring-1 ring-brand/70 pointer-events-none" style={{ left: marquee.anchorId != null ? 0 : Math.min(marquee.originX, marquee.currentX) - (trackRef.current?.getBoundingClientRect().left || 0), top: Math.min(marquee.originY, marquee.currentY) - (trackRef.current?.getBoundingClientRect().top || 0), width: marquee.anchorId != null ? trackWidth : Math.abs(marquee.currentX - marquee.originX), height: Math.abs(marquee.currentY - marquee.originY) }} aria-hidden="true" />
            )}

            <div ref={playheadRef} data-testid="timeline-playhead" className="absolute top-0 bottom-0 left-0 z-30 w-px bg-cyan-200/15 pointer-events-none will-change-transform" style={{ transform: `translate3d(${renderedPlayheadTime * pxPerSec}px, 0, 0)` }}>
              <span className="absolute -top-1 -left-1.5 w-3 h-3 rounded-full bg-cyan-300 shadow-[0_0_10px_rgba(103,232,249,.8)]" />
            </div>
            {activeRowIndex != null && (
              <div ref={activePlayheadRef} data-testid="timeline-active-playhead" className="absolute left-0 z-30 w-0.5 bg-cyan-200 shadow-[0_0_10px_rgba(103,232,249,.75)] pointer-events-none will-change-transform" style={{ transform: `translate3d(${renderedPlayheadTime * pxPerSec}px, 0, 0)`, top: rowLayout[activeRowIndex].top + 4, height: rowLayout[activeRowIndex].height - 8 }} aria-hidden="true" />
            )}
            </div>
          </div>
        </div>
      </div>

      <div className="flex items-center gap-x-5 gap-y-1.5 px-4 sm:px-5 py-2.5 border-t border-white/[0.06] text-[10px] text-ink-tertiary flex-wrap">
        <span><strong className="text-ink-secondary">{t("timeline.click_label", "Click")}</strong> {t("timeline.click_help", "reproduce desde ese punto")}</span>
        <span><strong className="text-ink-secondary">{t("timeline.drag_label", "Arrastrar fondo")}</strong> {t("timeline.drag_help", "selecciona líneas")}</span>
        <span><strong className="text-ink-secondary">{t("timeline.modifier_label", "Cmd/Ctrl-click")}</strong> {t("timeline.modifier_help", "agrega o quita una línea")}</span>
      </div>
    </div>
  );
}
