import { useEffect, useRef, useState } from "react";
import { campaignPost, campaignRequest } from "../../lib/campaignApi";
import { PORTALS, portalLabel } from "../../lib/campaignPipeline";
import { Banner, Button, Field, Modal, inputClass } from "./ui";
import PublishReviewSummary from "../PublishReviewSummary";
import { PUBLISH_REVIEW_CODE, publishReviewFrom, tokensOf, totalsOf } from "../../lib/publishReview";

const GUARD_CODE = "change_request_newer_than_version";

function shortDate(value) {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString("es-AR", { day: "numeric", month: "short" }) : "";
}

function newKey(campaignId) {
  return `campaign-${campaignId}-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`}`;
}

/**
 * Durable send of approved cuts to a client portal. A retry after a lost
 * response reuses the same idempotency key, so the backend never creates a
 * second batch for the same selection and portal.
 */
export function SendToPortalDialog({ campaignId, kind = "lyric_video", videos, defaultPortal = "", lockedPortal = "", idempotencyKeys, canClose = false, onClose, onStarted }) {
  const [portal, setPortal] = useState(lockedPortal || defaultPortal);
  const [candidates, setCandidates] = useState([]);
  const [ticked, setTicked] = useState(() => new Set());
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Regla de versión (CHANGE_REQUEST_PUBLISH_GUARD_ENABLED): canciones con un
  // pedido abierto más nuevo que su letra aprobada. No se envían salvo
  // "Publicar igual" con motivo; el backend vuelve a decidir al enviar.
  const [guardBlocked, setGuardBlocked] = useState([]);
  const [publishAnyway, setPublishAnyway] = useState(false);
  const [overrideReason, setOverrideReason] = useState("");
  const [qualityRows, setQualityRows] = useState([]);
  const [lyricsAnyway, setLyricsAnyway] = useState(false);
  const [lyricsReason, setLyricsReason] = useState("");
  const [backgroundAnyway, setBackgroundAnyway] = useState(false);
  const [backgroundReason, setBackgroundReason] = useState("");
  // Resumen antes de publicar (PUBLISH_REVIEW_SUMMARY=prompt): por canción,
  // líneas que nadie escuchó y avisos precisos sin mirar. Una sola
  // confirmación para todo el envío; el backend exige los tokens vistos.
  const [reviewSummaries, setReviewSummaries] = useState([]);
  const localKeys = useRef(new Map());
  const keys = idempotencyKeys || localKeys.current;
  // Requests this send could close: the backend decides with the same rule the
  // worker re-checks. Nothing is ticked by default.
  useEffect(() => {
    if (!canClose || kind === "art_track") return undefined;
    const abort = new AbortController();
    campaignRequest(`/batch/campaigns/${encodeURIComponent(campaignId)}/change-requests?status=open&limit=200`, { signal: abort.signal })
      .then((result) => { if (!abort.signal.aborted) setCandidates((result.items || []).filter((item) => item.closable_on_publish)); })
      .catch(() => { if (!abort.signal.aborted) setCandidates([]); });
    return () => abort.abort();
  }, [campaignId, canClose, kind]);
  const jobList = videos.map((video) => video.job_id).filter(Boolean).join(",");
  useEffect(() => {
    if (!jobList) return undefined;
    const abort = new AbortController();
    campaignRequest(`/batch/campaigns/${encodeURIComponent(campaignId)}/deliveries/change-request-guard?job_ids=${encodeURIComponent(jobList)}`, { signal: abort.signal })
      .then((result) => {
        if (abort.signal.aborted) return;
        setGuardBlocked(Array.isArray(result?.blocked) ? result.blocked : []);
        setQualityRows(Array.isArray(result?.quality_gate) ? result.quality_gate : []);
      })
      .catch(() => { if (!abort.signal.aborted) { setGuardBlocked([]); setQualityRows([]); } });
    return () => abort.abort();
  }, [campaignId, jobList]);
  useEffect(() => {
    if (!jobList || kind === "art_track") return undefined;
    const abort = new AbortController();
    campaignRequest(`/batch/campaigns/${encodeURIComponent(campaignId)}/deliveries/publish-review?job_ids=${encodeURIComponent(jobList)}`, { signal: abort.signal })
      .then((result) => { if (!abort.signal.aborted) setReviewSummaries(result?.mode === "prompt" && Array.isArray(result.summaries) ? result.summaries : []); })
      .catch(() => { if (!abort.signal.aborted) setReviewSummaries([]); });
    return () => abort.abort();
  }, [campaignId, jobList, kind]);
  const selectedJobs = new Set(videos.map((video) => video.job_id));
  const blocked = guardBlocked.filter((entry) => selectedJobs.has(entry.job_id));
  const blockedJobs = new Set(blocked.map((entry) => entry.job_id));
  const qualityHeld = qualityRows.filter((entry) => selectedJobs.has(entry.job_id) && (entry.lyrics_blocked || entry.background_blocked || entry.blocked));
  const lyricsHeld = qualityHeld.filter((entry) => entry.lyrics_blocked || (entry.blocked && entry.code !== "sensitive_background_unresolved"));
  const backgroundHeld = qualityHeld.filter((entry) => entry.background_blocked || entry.code === "sensitive_background_unresolved");
  const qualityNotes = qualityRows.filter((entry) => selectedJobs.has(entry.job_id) && !entry.blocked && !entry.lyrics_blocked && !entry.background_blocked);
  const heldJobs = new Set([
    ...(publishAnyway ? [] : blockedJobs),
    ...(lyricsAnyway ? [] : lyricsHeld.map((entry) => entry.job_id)),
    ...(backgroundAnyway ? [] : backgroundHeld.map((entry) => entry.job_id)),
  ]);
  const sendable = videos.filter((video) => !heldJobs.has(video.job_id)).length;
  const overrideMissingReason = publishAnyway && blocked.length > 0 && !overrideReason.trim();
  const lyricsMissingReason = lyricsAnyway && lyricsHeld.length > 0 && !lyricsReason.trim();
  const backgroundMissingReason = backgroundAnyway && backgroundHeld.length > 0 && !backgroundReason.trim();
  const reviewShown = reviewSummaries.filter((summary) => selectedJobs.has(summary.job_id)
    && (publishAnyway || !blockedJobs.has(summary.job_id)));
  const songIds = new Set(videos.map((video) => video.item_id));
  const closable = candidates.filter((item) => songIds.has(item.song_id) && item.portal_id === portal);
  const chosen = closable.filter((item) => ticked.has(item.id));
  const toggle = (id) => setTicked((old) => { const copy = new Set(old); if (copy.has(id)) copy.delete(id); else copy.add(id); return copy; });
  const send = async () => {
    if (busy || !portal) return;
    setBusy(true); setError("");
    // Art-track sends select campaign items; lyric sends select jobs. Either
    // way the backend only publishes exactly this list.
    const selection = kind === "art_track"
      ? { item_ids: videos.map((video) => video.item_id) }
      : { job_ids: videos.map((video) => video.job_id) };
    const ids = Object.values(selection)[0];
    const resolve = {};
    chosen.forEach((item) => {
      const video = videos.find((entry) => entry.item_id === item.song_id);
      if (video) resolve[video.job_id] = [...(resolve[video.job_id] || []), item.id].sort((a, b) => a - b);
    });
    const closing = Object.keys(resolve).length > 0;
    const overriding = publishAnyway && blocked.length > 0;
    const override = overriding
      ? { publish_anyway: true, override_reason: overrideReason.trim(), override_job_ids: blocked.map((entry) => entry.job_id) }
      : {};
    const lyricsOverride = lyricsAnyway && lyricsHeld.length > 0
      ? { lyrics_override: true, lyrics_override_reason: lyricsReason.trim(), lyrics_override_job_ids: lyricsHeld.map((entry) => entry.job_id) }
      : {};
    const backgroundOverride = backgroundAnyway && backgroundHeld.length > 0
      ? { background_override: true, background_override_reason: backgroundReason.trim() }
      : {};
    const reviewTokens = reviewShown.length ? { publish_review_tokens: tokensOf(reviewShown) } : {};
    const signature = JSON.stringify([kind, portal, [...ids].sort(), resolve, closing ? note.trim() : "", override, lyricsOverride, backgroundOverride]);
    if (!keys.has(signature)) keys.set(signature, newKey(campaignId));
    try {
      const operation = await campaignPost(`/batch/campaigns/${encodeURIComponent(campaignId)}/deliveries`, {
        ...selection, destination_portal: portal, idempotency_key: keys.get(signature),
        ...(closing ? { resolve_requests: resolve, ...(note.trim() ? { resolution_note: note.trim() } : {}) } : {}),
        ...override,
        ...lyricsOverride,
        ...backgroundOverride,
        ...reviewTokens,
      });
      // The key exists to make a LOST response safe to retry. Once the operation
      // is confirmed, forget it: sending the same selection later (after a partial
      // failure, or a re-render of the same job) is a new send, not a replay.
      keys.delete(signature);
      onStarted?.(operation, portal, ids.length);
    } catch (sendError) {
      if (sendError.code === PUBLISH_REVIEW_CODE) {
        // Cambió algo desde que se abrió el envío (o el resumen no había
        // cargado): mostrar el resumen actual y pedir otra confirmación.
        const review = publishReviewFrom(sendError.detail);
        if (review) setReviewSummaries(review.summaries);
        setError("Antes de enviar, mirá el resumen de líneas sin escuchar y avisos sin mirar. Si está bien, confirmá «Publicar igual».");
        return;
      }
      if (sendError.code === "official_lyrics_unresolved" || sendError.code === "sensitive_background_unresolved") {
        const rows = Array.isArray(sendError.detail?.blocked) ? sendError.detail.blocked : [];
        if (rows.length) setQualityRows(rows);
        setError(sendError.message || "Hay canciones con pendientes del control de calidad. Corregilas, o publicá igual con un motivo.");
        return;
      }
      if (sendError.code === GUARD_CODE) {
        // Llegó un pedido entre la consulta y el envío: mostrar las canciones.
        if (Array.isArray(sendError.detail?.blocked)) setGuardBlocked(sendError.detail.blocked);
        setError("Las canciones elegidas tienen pedidos del cliente más nuevos que su letra aprobada. Corregilas, o marcá «Publicar igual» y explicá el motivo.");
        return;
      }
      setError(sendError.code === "change_request_not_closable"
        ? "Uno de los pedidos elegidos ya no se puede cerrar con este envío (cambió o lo cerró otra persona). Volvé a abrir el envío para ver la lista actual."
        : sendError.message || "No se pudo iniciar el envío.");
    } finally {
      setBusy(false);
    }
  };
  return <Modal label="Enviar videos aprobados" busy={busy} onClose={onClose}>
    <div className="space-y-4">
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[.18em] text-brand-light">Entrega</p>
        <h2 className="mt-1 text-xl font-semibold">Enviar {videos.length} {videos.length === 1 ? "video aprobado" : "videos aprobados"}</h2>
        <p className="mt-2 text-sm text-ink-secondary">Se publican sólo los videos de esta lista. El envío sigue en segundo plano y podés ver su avance en la campaña.</p>
      </div>
      <Field label="Portal de destino">
        <select aria-label="Portal de destino" className={inputClass} value={portal} disabled={Boolean(lockedPortal)} onChange={(event) => setPortal(event.target.value)}>
          <option value="">Elegí un portal</option>
          {Object.entries(PORTALS).map(([id, value]) => <option key={id} value={id}>{value.label} · {value.host}</option>)}
        </select>
      </Field>
      {lockedPortal && <p className="-mt-2 text-xs text-ink-secondary">Portal fijo de esta campaña.</p>}
      <ul className="max-h-44 space-y-1 overflow-auto rounded-xl bg-black/20 p-3 text-sm text-ink-secondary">
        {videos.map((video) => <li key={video.job_id} className="truncate"><span className="text-white">{video.title}</span> · {video.artist}</li>)}
      </ul>
      {(lyricsHeld.length > 0 || backgroundHeld.length > 0 || qualityNotes.length > 0) && <fieldset className="space-y-2 rounded-xl bg-rose-400/[0.06] p-3 ring-1 ring-rose-300/25">
        <legend className="px-1 text-sm font-medium text-rose-100">Control de calidad</legend>
        {lyricsHeld.length > 0 && <div className="space-y-2">
          <p className="text-xs text-ink-secondary">Estas canciones no se envían: la letra oficial tiene pendientes. Corregí la letra, o publicá igual con un motivo.</p>
          <ul className="space-y-1 text-sm">
            {lyricsHeld.map((entry) => <li key={`lyrics-${entry.job_id}`}>
              <span className="text-white">{entry.title || entry.job_id}</span>
              {entry.message ? <span className="block text-xs text-ink-secondary">{entry.message}</span> : null}
            </li>)}
          </ul>
          <label className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" checked={lyricsAnyway} disabled={busy} onChange={(event) => setLyricsAnyway(event.target.checked)} aria-label="Publicar igual la letra oficial" />
            Publicar igual estas canciones
          </label>
          {lyricsAnyway && <label className="block text-xs text-ink-secondary">Motivo (obligatorio; queda registrado)
            <textarea aria-label="Motivo para publicar igual la letra" className={`${inputClass} mt-1 min-h-[56px]`} maxLength={1000} value={lyricsReason} disabled={busy} onChange={(event) => setLyricsReason(event.target.value)} />
          </label>}
        </div>}
        {backgroundHeld.length > 0 && <div className="space-y-2">
          <p className="text-xs text-ink-secondary">El fondo de estas canciones está marcado. Cambiá el fondo, o publicá igual con un motivo.</p>
          <ul className="space-y-1 text-sm">
            {backgroundHeld.map((entry) => <li key={`bg-${entry.job_id}`}>
              <span className="text-white">{entry.title || entry.job_id}</span>
              {entry.message ? <span className="block text-xs text-ink-secondary">{entry.message}</span> : null}
            </li>)}
          </ul>
          <label className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" checked={backgroundAnyway} disabled={busy} onChange={(event) => setBackgroundAnyway(event.target.checked)} aria-label="Publicar igual el fondo" />
            Publicar igual este fondo
          </label>
          {backgroundAnyway && <label className="block text-xs text-ink-secondary">Motivo (obligatorio; queda registrado)
            <textarea aria-label="Motivo para publicar igual el fondo" className={`${inputClass} mt-1 min-h-[56px]`} maxLength={1000} value={backgroundReason} disabled={busy} onChange={(event) => setBackgroundReason(event.target.value)} />
          </label>}
        </div>}
        {qualityNotes.length > 0 && <ul className="space-y-1 text-xs text-ink-secondary">
          {qualityNotes.map((entry) => <li key={`note-${entry.job_id}`}>{entry.title || entry.job_id}: {entry.message || "Hay un aviso. No frena el envío."}</li>)}
        </ul>}
      </fieldset>}
      {blocked.length > 0 && <fieldset className="space-y-2 rounded-xl bg-rose-400/[0.06] p-3 ring-1 ring-rose-300/25">
        <legend className="px-1 text-sm font-medium text-rose-100">Pedidos del cliente más nuevos que la letra aprobada</legend>
        <p className="text-xs text-ink-secondary">
          {blocked.length === 1 ? "Esta canción no se envía" : `Estas ${blocked.length} canciones no se envían`}: el cliente pidió cambios después de que se aprobó la letra, y publicarla le mostraría la misma versión que reclamó. Corregí y aprobá la letra primero.
        </p>
        <ul className="space-y-1.5 text-sm">
          {blocked.map((entry) => <li key={entry.job_id}>
            <span className="text-white">{entry.title || entry.job_id}</span>{entry.artist ? ` · ${entry.artist}` : ""}
            {(entry.requests || []).map((request) => <span key={request.id} className="block text-xs text-ink-secondary">
              Pedido #{request.id}{shortDate(request.submitted_at) ? ` del ${shortDate(request.submitted_at)}` : ""}{request.comment ? `: ${request.comment}` : ""}
            </span>)}
          </li>)}
        </ul>
        {!publishAnyway && <p className="text-xs text-ink-secondary">{sendable ? `Se ${sendable === 1 ? "envía la otra canción" : `envían las otras ${sendable}`}.` : "No queda ninguna canción para enviar."}</p>}
        <label className="flex cursor-pointer items-center gap-2 text-sm">
          <input type="checkbox" checked={publishAnyway} disabled={busy} onChange={(event) => setPublishAnyway(event.target.checked)} aria-label="Publicar igual" />
          Publicar igual {blocked.length === 1 ? "esta canción" : "estas canciones"}
        </label>
        {publishAnyway && <label className="block text-xs text-ink-secondary">Motivo (obligatorio; queda registrado)
          <textarea aria-label="Motivo para publicar igual" className={`${inputClass} mt-1 min-h-[56px]`} maxLength={1000} value={overrideReason} disabled={busy} onChange={(event) => setOverrideReason(event.target.value)} placeholder="Ej.: UMG pidió reenviar esta versión mientras corregimos." />
        </label>}
      </fieldset>}
      {closable.length > 0 && <fieldset className="space-y-2 rounded-xl bg-amber-400/[0.06] p-3 ring-1 ring-amber-300/20">
        <legend className="px-1 text-sm font-medium text-amber-100">Pedidos del cliente que este envío puede resolver</legend>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs text-ink-secondary">Si corregiste estos pedidos, marcalos: quedan resueltos al publicar. Los que no marques siguen abiertos.</p>
          {chosen.length < closable.length && <Button variant="ghost" size="sm" disabled={busy} onClick={() => setTicked(new Set(closable.map((item) => item.id)))}>Marcar todos ({closable.length})</Button>}
        </div>
        <ul className="space-y-1.5">
          {closable.map((item) => <li key={item.id}><label className="flex cursor-pointer items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1" checked={ticked.has(item.id)} disabled={busy} onChange={() => toggle(item.id)} aria-label={`Resolver el pedido de ${item.song}`} />
            <span><span className="text-white">{item.song}</span> · {portalLabel(item.portal_id)}<span className="block text-xs text-ink-secondary">{item.comment}</span></span>
          </label></li>)}
        </ul>
        {chosen.length > 0 && <label className="block text-xs text-ink-secondary">Qué cambió (lo ve el cliente; opcional)
          <textarea aria-label="Qué cambió" className={`${inputClass} mt-1 min-h-[64px]`} maxLength={2000} value={note} disabled={busy} onChange={(event) => setNote(event.target.value)} placeholder="Ej.: Corregimos la palabra del segundo verso." />
        </label>}
      </fieldset>}
      {reviewShown.length > 0 && <div className="rounded-xl bg-amber-400/[0.06] p-3 ring-1 ring-amber-300/20">
        <PublishReviewSummary embedded hideActions summaries={reviewShown} totals={totalsOf(reviewShown)} />
      </div>}
      {error && <Banner tone="danger">{error}</Banner>}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="ghost" disabled={busy} onClick={onClose}>Cancelar</Button>
        <Button variant="primary" disabled={busy || !portal || !videos.length || sendable === 0 || overrideMissingReason || lyricsMissingReason || backgroundMissingReason} onClick={send}>{busy ? "Enviando…" : reviewShown.length ? "Publicar igual" : "Confirmar envío"}</Button>
      </div>
    </div>
  </Modal>;
}

/** Record a delivery made outside Genly (does not move any file). */
export function RecordDeliveryDialog({ campaignId, song, onClose, onDone }) {
  const [destination, setDestination] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sha = song.video?.evidence?.video_sha256;
  const save = async () => {
    setBusy(true); setError("");
    try {
      await campaignPost(`/batch/campaigns/${encodeURIComponent(campaignId)}/creative/deliveries`, {
        job_id: song.current_job_id, video_sha256: sha, destination: destination.trim(),
      });
      onDone?.();
    } catch (saveError) {
      setError(saveError.message || "No se pudo registrar la entrega.");
    } finally {
      setBusy(false);
    }
  };
  return <Modal label="Registrar entrega" busy={busy} onClose={onClose}>
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Registrar entrega de {song.title}</h2>
      <p className="text-sm text-ink-secondary">Dejá constancia de dónde entregaste esta versión aprobada fuera de Genly. No envía ningún archivo.</p>
      <Field label="Destino y referencia">
        <input aria-label="Destino de entrega" autoFocus className={inputClass} value={destination} onChange={(event) => setDestination(event.target.value)} placeholder="Portal, carpeta o destinatario y referencia" />
      </Field>
      {!sha && <Banner tone="warning">Todavía no hay huella del archivo aprobado; recargá cuando termine de verificarse.</Banner>}
      {error && <Banner tone="danger">{error}</Banner>}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" disabled={busy} onClick={onClose}>Cancelar</Button>
        <Button variant="primary" disabled={busy || !sha || destination.trim().length < 3} onClick={save}>Confirmar entrega realizada</Button>
      </div>
    </div>
  </Modal>;
}
