import { Button, Kbd } from "./ui";
import { canDiscard, canGenerate, canSend } from "./songModel";

/** Floating bar for the current selection; only shows actions that apply. */
export default function BulkActionBar({ songs, kind, canManage, canReview = canManage, canEditPrompts = false, portalSends = true, onClear, onAction, hiddenCount = 0 }) {
  if (!songs.length) return null;
  // Overview rows do not download render settings. Eligibility is rechecked
  // against fresh creative data before opening the generation confirmation.
  const generate = kind !== "art_track" ? songs.filter(song => song.creative ? canGenerate(song) : song.stage === "ready") : [];
  const approve = canReview ? songs.filter((song) => song.stage === "qc" && song.current_status === "pending_review" && song.current_job_id && song.has_video) : [];
  const send = canManage && portalSends ? songs.filter(canSend) : [];
  const discard = songs.filter(canDiscard);
  const restore = songs.filter((song) => song.stage === "discarded");
  const retry = canManage ? songs.filter((song) => song.stage === "attention" || (song.stage === "audio" && song.upload_state === "error")) : [];
  const style = canManage && kind !== "art_track" ? songs.filter((song) => ["audio", "lyrics", "ready"].includes(song.stage)) : [];
  return <div role="region" aria-label="Acciones sobre la selección"
    className="fixed inset-x-3 bottom-4 z-[70] mx-auto flex max-w-4xl flex-wrap items-center gap-2 rounded-2xl bg-surface-3/95 px-4 py-3 shadow-depth-lg ring-1 ring-white/15 backdrop-blur md:inset-x-6">
    <span className="mr-1 text-sm" aria-live="polite"><strong className="tabular-nums">{songs.length}</strong> {songs.length === 1 ? "seleccionada" : "seleccionadas"}
      {hiddenCount > 0 && <span className="block text-xs text-amber-200">{hiddenCount} fuera del filtro actual</span>}</span>
    <Button size="sm" variant="ghost" onClick={onClear}>Limpiar <Kbd className="hidden sm:inline-flex">Esc</Kbd></Button>
    <div className="ml-auto flex flex-wrap items-center gap-2">
      {style.length > 0 && canEditPrompts && <Button size="sm" variant="secondary" onClick={() => onAction("prompts", style)}>Editar prompts ({style.length})</Button>}
      {style.length > 0 && <Button size="sm" variant="secondary" onClick={() => onAction("style", style)}>Preparar lote ({style.length})</Button>}
      {retry.length > 0 && <Button size="sm" variant="secondary" onClick={() => onAction("retry", retry)}>Reintentar {retry.length}</Button>}
      {restore.length > 0 && <Button size="sm" variant="secondary" onClick={() => onAction("restore", restore)}>Recuperar {restore.length}</Button>}
      {discard.length > 0 && <Button size="sm" variant="danger" onClick={() => onAction("discard", discard)}>Descartar {discard.length}</Button>}
      {approve.length > 0 && <Button size="sm" variant="primary" onClick={() => onAction("approve", approve)}>Aprobar {approve.length} {approve.length === 1 ? "video" : "videos"}</Button>}
      {send.length > 0 && <Button size="sm" variant={generate.length ? "secondary" : "primary"} onClick={() => onAction("send", send)}>Enviar {send.length} al portal</Button>}
      {generate.length > 0 && <Button size="sm" variant="primary" onClick={() => onAction("generate", generate)}>Generar {generate.length} {generate.length === 1 ? "video" : "videos"}</Button>}
    </div>
  </div>;
}
