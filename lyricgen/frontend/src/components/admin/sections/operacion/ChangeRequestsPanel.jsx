// Workspace operativo de pedidos de cambio de UMG
// (delivery_change_requests). Una cola compacta mantiene el contexto y el
// panel de detalle guía el caso por tres pasos (corregir, generar el video
// nuevo, publicar) con UNA acción principal por estado. El pedido
// seleccionado queda en la URL para que el editor pueda devolver al operador
// al mismo punto del flujo.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { API, fetchJson, fmtDate, fmtAgo } from "../../adminApi";
import FilterBar from "../../primitives/FilterBar";
import EmptyState from "../../primitives/EmptyState";
import TableSkeleton from "../../primitives/TableSkeleton";

const fmtDateTime = (value) => value
  ? new Date(value).toLocaleString("es-AR", { dateStyle: "medium", timeStyle: "short" })
  : "Sin fecha";
import EnableProResModal from "../../../EnableProResModal";
import ChangeRequestQueue from "./ChangeRequestQueue";
import RequestWorkflowStepper from "./RequestWorkflowStepper";
import RequestVideo from "./RequestVideo";
import { byPublicationMode, byRowMode } from "./publicationMode";
import { ClientVisibilityControl } from "./ClientVisibility";
import PublishedRequestChecklist from "./PublishedRequestChecklist";
import PublishedTextReview from "./PublishedTextReview";
import PublishedHumanReview from "./PublishedHumanReview";
import RequestVerification from "./RequestVerification";
import PublishReviewSummary from "../../../PublishReviewSummary";
import {
  PORTAL_LABELS,
  correctionSteps,
  requestSearchText,
  requestWorkflow,
  workflowAllows,
  workflowMatchesFilter,
} from "./changeRequestWorkflow";

// Las justificaciones por punto viajan sólo si hay alguna (los handlers
// conservan su firma de siempre cuando no hace falta).
const withOverrides = (args, overrides) => (
  overrides && Object.keys(overrides).length ? [...args, overrides] : args);

// Estados en los que el job está re-renderizando: publicar ahora no tiene
// sentido porque los archivos se están por reemplazar.
const BUSY_JOB_STATUSES = new Set([
  "queued", "processing", "rendering", "editing", "transcribed_pending",
]);

/**
 * Traduce el bloque `publication` del backend a UNA frase y un tono.
 *
 * El orden importa: es el orden en que los problemas bloquean al operador.
 * Primero lo que impide publicar (render en curso, master desfasado),
 * después lo que falta hacer (publicar), y recién al final los estados de
 * reposo (esperando al cliente / aprobado).
 */
export function publicationStatus(publication) {
  if (!publication) {
    return {
      tone: "idle",
      title: "Publicación por verificar",
      detail: "No tenemos datos suficientes para confirmar la versión del portal. Actualizá el pedido.",
      canPublish: false,
    };
  }
  const revision = publication.revision;
  const prores = publication.prores_pending || [];

  if (BUSY_JOB_STATUSES.has(publication.job_status)) {
    return {
      tone: "busy",
      title: "Re-renderizando",
      detail: byRowMode(publication, {
        snapshot: "Mientras tanto el portal sigue entregando la versión anterior. " +
          "Cuando termine, publicá la actualización desde acá.",
        pointer: "El cliente no ve este video hasta que lo publiques (salvo que esté “Siempre visible”). " +
          "Cuando termine, publicá la actualización desde acá para registrar la versión.",
      }),
      canPublish: false,
    };
  }
  if (publication.render_matches_editor === false) {
    return { tone: "wait", title: "Letra pendiente de generar",
      detail: "Revisá la letra guardada y confirmá Aprobar y re-renderizar. Todavía no se puede publicar esta revisión.", canPublish: false };
  }
  if (prores.length) {
    if (publication.prores_configured === false) {
      return {
        tone: "wait",
        title: "Hay que elegir el formato del archivo profesional",
        detail:
          "Esta entrega vieja perdió la configuración de resolución, cuadros por segundo y perfil. " +
          "Elegilos una vez: generamos el .mov del último render y publicamos el video corregido. Esto no aplica cambios de letra pendientes.",
        canPublish: true,
        publishLabel: "Elegir formato y publicar",
        needsProResSetup: true,
      };
    }
    return {
      tone: "wait",
      title: "Falta actualizar el archivo profesional (.mov)",
      detail:
        "El archivo profesional está pendiente respecto del último render. " +
        "Al publicar se prepara solo (unos minutos) y el video sale cuando termine; no renderiza cambios de letra pendientes.",
      canPublish: true,
      publishLabel: "Publicar en el portal y dar por resuelto",
    };
  }
  if (publication.needs_publish) {
    return {
      tone: "warn",
      title: "El render nuevo está listo para revisar",
      detail: byRowMode(publication, {
        snapshot: "Abrí el video de esta tarjeta y comprobá el cambio. El portal sigue " +
          "entregando el corte anterior hasta que publiques la actualización.",
        pointer: "Abrí el video de esta tarjeta y comprobá el cambio. El cliente no lo ve hasta que lo publiques (salvo que esté “Siempre visible”): " +
          "publicá para registrar la versión nueva y dar por resuelto el pedido.",
      }),
      canPublish: true,
      publishLabel: "Publicar en el portal y dar por resuelto",
    };
  }
  if (!Number.isInteger(revision) || revision < 1) {
    return { tone: "idle", title: "Publicación por verificar",
      detail: "El servidor no confirmó una revisión publicada. No significa que el portal esté actualizado.", canPublish: false };
  }
  if (publication.awaiting_review) {
    return {
      tone: "ok",
      title: `Versión ${revision} publicada · esperando al cliente`,
      detail: "El cliente todavía no aprobó esta versión en el portal.",
      canPublish: false,
    };
  }
  if (publication.approved_at) {
    return {
      tone: "ok",
      title: `Versión ${revision} aprobada por ${publication.approved_by_label || "el cliente"}`,
      detail: `Aprobada el ${fmtDate(publication.approved_at)}.`,
      canPublish: false,
    };
  }
  return {
    tone: "ok",
    title: `Versión ${revision} publicada`,
    detail: publication.render_matches_editor === true
      ? "La revisión publicada coincide con el corte según el registro de entrega."
      : "Existe una publicación registrada; falta confirmar si coincide con el corte actual.",
    canPublish: false,
  };
}

const TONE_STYLES = {
  warn: "bg-amber-500/10 ring-amber-400/30 text-amber-100",
  wait: "bg-amber-500/10 ring-amber-400/25 text-amber-100",
  busy: "bg-brand/10 ring-brand/25 text-brand-light",
  ok: "bg-emerald-500/10 ring-emerald-400/20 text-emerald-100",
  idle: "bg-surface-2/40 ring-white/[0.06] text-gray-300",
};

export function editorUrlWithRequest(jobId, requestId, proposalId, suppliedUrl) {
  const rawUrl = suppliedUrl || (jobId ? `/videos/${jobId}/edit-lyrics` : null);
  if (!rawUrl || requestId == null) return rawUrl;
  const hashIndex = rawUrl.indexOf("#");
  const pathAndQuery = hashIndex >= 0 ? rawUrl.slice(0, hashIndex) : rawUrl;
  const hash = hashIndex >= 0 ? rawUrl.slice(hashIndex) : "";
  const queryIndex = pathAndQuery.indexOf("?");
  const path = queryIndex >= 0 ? pathAndQuery.slice(0, queryIndex) : pathAndQuery;
  const params = new URLSearchParams(
    queryIndex >= 0 ? pathAndQuery.slice(queryIndex + 1) : "",
  );
  params.set("change_request_id", String(requestId));
  if (proposalId) params.set("proposal_id", String(proposalId));
  const query = params.toString();
  return `${path}${query ? `?${query}` : ""}${hash}`;
}

export default function ChangeRequestsPanel({
  changeRequests,
  crStatusFilter,
  setCrStatusFilter,
  crPendingCount,
  crResolvedCount,
  crLoading,
  crResolvingId,
  resolveChangeRequest,
  confirmChangeRequestPublication,
  reopenChangeRequest,
  crPublishingId,
  crPublishNotice,
  reconcilePublication,
  dismissPublishNotice,
  publishDeliveryUpdate,
  prepareProRes = () => {},
  proposalEnabled = false,
  proposalApplyEnabled = false,
  proposalBusyId = null,
  proposalDetails = {},
  generateProposal = () => {},
  loadProposal = () => {},
  adjustProposal = () => {},
  applyProposal = () => {},
  dismissProposal = () => {},
  regenerateBackground = () => {},
  onProResConfigured = () => {},
  reviewForRender = () => {},
  refreshChangeRequests = () => {},
  visibilityBusyId = null,
  setDeliveryVisibility = () => {},
}) {
  // Draft local del input de "respuesta" por CR. Clave = id del CR.
  const [drafts, setDrafts] = useState({});
  const [proResSetup, setProResSetup] = useState(null);
  const [search, setSearch] = useState("");
  const [stageFilter, setStageFilter] = useState("all");
  const searchInputRef = useRef(null);
  const initialRequestId = useMemo(() => {
    if (typeof window === "undefined") return null;
    const params = new URLSearchParams(window.location.search);
    return params.get("change_request_id") || params.get("request");
  }, []);
  const [selectedId, setSelectedId] = useState(initialRequestId);
  // Only the FACT is stored; the wording depends on the publication mode, which
  // the list load sets after this first render, so it is chosen when rendering.
  const [returnNotice, setReturnNotice] = useState(() => (
    typeof window !== "undefined"
    && new URLSearchParams(window.location.search).get("render_submitted") === "1"
  ));
  const setDraft = (id, val) => setDrafts((d) => ({ ...d, [id]: val }));

  const filterOptions = [
    { id: "pending", label: "Pendientes", badge: crPendingCount },
    { id: "resolved", label: "Resueltos", badge: crResolvedCount },
    { id: "all", label: "Todos" },
  ];

  const filteredRequests = useMemo(() => {
    const query = search.trim().toLocaleLowerCase("es");
    return changeRequests.filter((item) => {
      if (query && !requestSearchText(item).includes(query)) return false;
      const workflow = requestWorkflow(item, proposalDetails[item.id], proposalEnabled);
      return workflowMatchesFilter(workflow, stageFilter);
    });
  }, [changeRequests, proposalDetails, proposalEnabled, search, stageFilter]);

  const selectedItem = useMemo(() => (
    filteredRequests.find((item) => String(item.id) === String(selectedId))
    || filteredRequests[0]
    || null
  ), [filteredRequests, selectedId]);

  const [qualityPreview, setQualityPreview] = useState(null);
  useEffect(() => {
    const jobId = selectedItem?.delivery?.job_id;
    if (!jobId) {
      setQualityPreview(null);
      return undefined;
    }
    const abort = new AbortController();
    let alive = true;
    setQualityPreview(null);
    fetchJson(`${API}/jobs/${encodeURIComponent(jobId)}/quality-gate`, { signal: abort.signal })
      .then((view) => { if (alive) setQualityPreview(view && typeof view === "object" ? view : null); })
      .catch(() => {});
    return () => { alive = false; abort.abort(); };
  }, [selectedItem?.delivery?.job_id]);

  const selectRequest = useCallback((id) => {
    setSelectedId(id);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("change_request_id", id);
      url.searchParams.delete("request");
      window.history.replaceState(window.history.state, "", url);
    }
  }, []);

  useEffect(() => {
    if (selectedItem && String(selectedItem.id) !== String(selectedId)) {
      selectRequest(selectedItem.id);
    }
  }, [selectRequest, selectedId, selectedItem]);

  useEffect(() => {
    const handleKeyDown = (event) => {
      if (event.defaultPrevented) return;
      const target = event.target;
      const typing = target instanceof HTMLInputElement
        || target instanceof HTMLTextAreaElement
        || target instanceof HTMLSelectElement
        || target?.isContentEditable;
      if (event.key === "/" && !typing) {
        event.preventDefault();
        searchInputRef.current?.focus();
        return;
      }
      if (typing || !["j", "k", "ArrowDown", "ArrowUp"].includes(event.key)) return;
      if (!filteredRequests.length) return;
      event.preventDefault();
      const currentIndex = Math.max(0, filteredRequests.findIndex(
        (item) => String(item.id) === String(selectedItem?.id),
      ));
      const direction = event.key === "j" || event.key === "ArrowDown" ? 1 : -1;
      const nextIndex = Math.min(
        filteredRequests.length - 1,
        Math.max(0, currentIndex + direction),
      );
      selectRequest(filteredRequests[nextIndex].id);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [filteredRequests, selectRequest, selectedItem?.id]);

  const publishItem = useCallback((item, pointOverrides) => {
    const status = publicationStatus(item.publication);
    if (status.needsProResSetup) {
      setProResSetup({
        jobId: item.delivery?.job_id,
        requestId: item.id,
        frameSize: item.delivery?.frame_size,
      });
      return;
    }
    if (item.publication?.render_fingerprint && !window.confirm(
      `¿Revisaste el video y confirmás publicar esta actualización en UMG ${item.delivery?.portal_id === "chile" ? "Chile" : "Argentina"}? El pedido quedará resuelto en ese portal.`,
    )) return;
    publishDeliveryUpdate(...withOverrides(
      [item.delivery?.job_id, item.delivery?.portal_id, item.id, item.publication], pointOverrides));
  }, [prepareProRes, publishDeliveryUpdate]);

  const publishDespiteQuality = useCallback((item, qualityOverride) => {
    if (!qualityOverride?.reason?.trim()) return;
    publishDeliveryUpdate(
      item.delivery?.job_id, item.delivery?.portal_id, item.id, item.publication,
      undefined, undefined, qualityOverride,
    );
  }, [publishDeliveryUpdate]);

  // Resumen antes de publicar visto: reenviar la MISMA acción con su token.
  const confirmPublishReview = useCallback((review) => {
    const token = review?.summaries?.[0]?.token || null;
    const args = [...(review?.args || [])];
    while (args.length < 5) args.push(undefined);
    if (review?.action === "confirm") confirmChangeRequestPublication?.(...args, token);
    else publishDeliveryUpdate(...args, token);
  }, [confirmChangeRequestPublication, publishDeliveryUpdate]);

  useEffect(() => {
    if (!returnNotice || typeof window === "undefined") return;
    const url = new URL(window.location.href);
    url.searchParams.delete("render_submitted");
    window.history.replaceState(window.history.state, "", url);
  }, [returnNotice]);

  return (
    <div className="space-y-4">
      <FilterBar>
        <FilterBar.Chips
          value={crStatusFilter}
          onChange={setCrStatusFilter}
          options={filterOptions}
          label="Estado"
        />
      </FilterBar>

      {crPublishNotice && crPublishNotice.requestId !== selectedItem?.id && (
        <div role={crPublishNotice.tone === "error" ? "alert" : "status"} aria-label="Resultado del pedido"
          className="rounded-xl bg-sky-500/10 p-3 text-caption text-sky-100">
          Pedido #{crPublishNotice.requestId}: {crPublishNotice.text}
          {crPublishNotice.outcomeUnknown && (
            <button type="button" onClick={() => reconcilePublication?.(crPublishNotice.requestId)} className="ml-3 underline">
              Consultar estado
            </button>
          )}
          <button type="button" onClick={dismissPublishNotice} className="ml-3 underline">Cerrar</button>
        </div>
      )}

      {returnNotice && (
        <div role="status" className="flex items-start justify-between gap-3 rounded-xl bg-sky-500/[0.08] p-3 text-caption text-sky-100 ring-1 ring-sky-400/20">
          <span>{byPublicationMode({
            snapshot: "El render corregido fue enviado. Podés seguir su progreso desde este pedido; el portal conserva el corte anterior hasta que lo publiques.",
            pointer: "El render corregido fue enviado. Podés seguir su progreso desde este pedido; el cliente no lo ve hasta que lo publiques (salvo que esté “Siempre visible”).",
          })}</span>
          <button type="button" onClick={() => setReturnNotice(false)} className="shrink-0 text-label opacity-70 hover:opacity-100">
            Cerrar
          </button>
        </div>
      )}

      {crPublishNotice && crPublishNotice.requestId == null && (
        <div
          role="status"
          className={`rounded-card p-3 text-caption ring-1 flex items-start justify-between gap-3 ${
            TONE_STYLES[crPublishNotice.tone === "ok" ? "ok" : "wait"]
          }`}
        >
          <span>{crPublishNotice.text}</span>
          <button
            onClick={dismissPublishNotice}
            className="text-label opacity-70 hover:opacity-100 shrink-0"
          >
            Cerrar
          </button>
        </div>
      )}

      {crLoading && changeRequests.length === 0 ? (
        <div className="glass rounded-card p-2">
          <TableSkeleton rows={3} cols={3} />
        </div>
      ) : changeRequests.length === 0 ? (
        <EmptyState
          title={
            crStatusFilter === "pending"
              ? "Sin pedidos pendientes"
              : crStatusFilter === "resolved"
                ? "Sin pedidos resueltos"
                : "Sin pedidos de cambio"
          }
          message={
            crStatusFilter === "pending"
              ? "No hay pedidos de cambio pendientes."
              : "Todavía no hay pedidos en esta categoría."
          }
        />
      ) : (
        <div className="grid min-w-0 gap-4 xl:grid-cols-[minmax(17rem,0.72fr)_minmax(0,2.28fr)]">
          <ChangeRequestQueue
            items={filteredRequests}
            allItems={changeRequests}
            selectedId={selectedItem?.id}
            onSelect={selectRequest}
            proposals={proposalDetails}
            proposalEnabled={proposalEnabled}
            search={search}
            onSearchChange={setSearch}
            stageFilter={stageFilter}
            onStageFilterChange={setStageFilter}
            searchInputRef={searchInputRef}
          />
          {selectedItem ? (
            <ChangeRequestCard
              key={selectedItem.id}
              item={selectedItem}
              draft={drafts[selectedItem.id] || ""}
              onDraftChange={(value) => setDraft(selectedItem.id, value)}
              resolving={crResolvingId === selectedItem.id}
              publishing={crPublishingId === selectedItem.id}
              actionNotice={crPublishNotice?.requestId === selectedItem.id ? crPublishNotice : null}
              qualityPreview={qualityPreview}
              onResolve={(overrides) => resolveChangeRequest(...withOverrides([selectedItem.id, drafts[selectedItem.id]], overrides))}
              onConfirmPublication={(confirmedItems, textReview, overrides) => confirmChangeRequestPublication?.(
                ...withOverrides([selectedItem.id, selectedItem.publication, confirmedItems, textReview], overrides))}
              onReopen={() => reopenChangeRequest(selectedItem.id)}
              onPublish={(overrides) => publishItem(selectedItem, overrides)}
              onPublishDespiteQuality={(override) => publishDespiteQuality(selectedItem, override)}
              onPrepareOnly={() => prepareProRes(selectedItem.delivery?.job_id, selectedItem.id)}
              onReviewRender={() => reviewForRender(selectedItem.id)}
              onRefresh={() => refreshChangeRequests()}
              onReconcile={() => reconcilePublication?.(selectedItem.id)}
              visibilityBusy={visibilityBusyId != null && visibilityBusyId === selectedItem.delivery?.id}
              onChangeVisibility={setDeliveryVisibility}
              onConfirmPublishReview={confirmPublishReview}
              onDismissNotice={dismissPublishNotice}
              proposalEnabled={proposalEnabled}
              proposalApplyEnabled={proposalApplyEnabled}
              proposalBusy={proposalBusyId === selectedItem.id}
              proposal={proposalDetails[selectedItem.id] || null}
              onGenerateProposal={() => generateProposal(selectedItem.id)}
              onLoadProposal={() => loadProposal(selectedItem.id)}
              onAdjustProposal={(proposalId, operationId, requestedText, baseRevision, contentHash) =>
                adjustProposal(
                  selectedItem.id, proposalId, operationId, requestedText, baseRevision, contentHash,
                )
              }
              onApplyProposal={(proposalId, operationIds, baseRevision, contentHash) =>
                applyProposal(selectedItem.id, proposalId, operationIds, baseRevision, contentHash)
              }
              onDismissProposal={(proposalId) => dismissProposal(selectedItem.id, proposalId)}
              onRegenerateBackground={(proposalId, operationId, prompt, backgroundMode, contentHash) =>
                regenerateBackground(
                  selectedItem.id, proposalId, operationId, selectedItem.delivery?.job_id,
                  prompt, backgroundMode, contentHash,
                )
              }
            />
          ) : (
            <div className="rounded-2xl bg-surface-2/30 p-8 text-center ring-1 ring-white/[0.06]">
              <p className="text-ui font-semibold text-white">No hay pedidos con estos filtros</p>
              <p className="mt-1 text-caption text-gray-500">Limpiá la búsqueda o elegí otra etapa.</p>
            </div>
          )}
        </div>
      )}

      {proResSetup && (
        <EnableProResModal
          jobId={proResSetup.jobId}
          initialFrameSize={proResSetup.frameSize}
          title="Elegir el formato y publicar"
          description="Elegí el formato que requiere Universal. Vamos a generar el archivo profesional del video corregido y publicarlo en el portal apenas esté listo."
          submitLabel="Guardar formato y publicar"
          onClose={() => setProResSetup(null)}
          onSuccess={(data) => {
            const setup = proResSetup;
            setProResSetup(null);
            onProResConfigured(setup.requestId, data);
            // The operator just asked for exactly this: keep going instead of
            // stopping at "format saved" and making them press Publish again.
            const item = changeRequests.find((row) => row.id === setup.requestId);
            if (item) publishDeliveryUpdate(item.delivery?.job_id, item.delivery?.portal_id, item.id, item.publication);
          }}
        />
      )}
    </div>
  );
}

function QualityGateNotice({ preview, notice, publishing, onPublishAnyway }) {
  const gate = notice?.qualityGate;
  const blocked = Boolean(preview?.blocked || gate);
  const alerts = [...(preview?.alerts || []), ...(gate?.items || [])];
  const warnings = preview?.warnings || [];
  const [reason, setReason] = useState("");
  if (!blocked && !alerts.length && !warnings.length) return null;
  const lyrics = Boolean(preview?.official_lyrics?.blocked || gate?.lyrics);
  const background = Boolean(preview?.background?.blocked || gate?.background);
  const lines = [...new Set(
    [...alerts, ...warnings].map((item) => item?.message).filter(Boolean),
  )].slice(0, 6);
  return (
    <div
      role={blocked ? "alert" : "status"}
      aria-label="Control de calidad"
      className={`w-full rounded-lg p-3 text-caption ${blocked ? "bg-rose-500/10 text-rose-100" : "bg-amber-400/10 text-amber-100"}`}
    >
      <p className="font-semibold">
        {blocked ? "Este corte no se puede publicar así" : "Aviso del control de calidad"}
      </p>
      {lines.map((line) => <p key={line} className="mt-1">{line}</p>)}
      {blocked && (
        <label className="mt-2 block text-xs">
          Motivo para publicar igual (obligatorio; queda registrado)
          <textarea
            aria-label="Motivo para publicar igual"
            className="mt-1 w-full rounded-lg bg-black/20 px-2 py-1 text-white"
            maxLength={1000}
            rows={2}
            value={reason}
            disabled={publishing}
            onChange={(event) => setReason(event.target.value)}
          />
          <button
            type="button"
            className="mt-2 rounded-lg bg-white/10 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
            disabled={publishing || !reason.trim()}
            onClick={() => onPublishAnyway?.({
              lyrics,
              background,
              reason: reason.trim(),
            })}
          >
            Publicar igual
          </button>
        </label>
      )}
    </div>
  );
}

function ChangeRequestCard({
  item, draft, onDraftChange, resolving, publishing, actionNotice,
  qualityPreview = null, onPublishDespiteQuality,
  onResolve, onConfirmPublication, onReopen, onPublish, onPrepareOnly, onReviewRender,
  proposalEnabled, proposalApplyEnabled, proposalBusy, proposal,
  onGenerateProposal, onLoadProposal, onAdjustProposal, onApplyProposal,
  onDismissProposal, onRegenerateBackground, onRefresh, onReconcile,
  visibilityBusy = false, onChangeVisibility, onConfirmPublishReview, onDismissNotice,
}) {
  const d = item.delivery || {};
  const isResolved = !!item.resolved_at;
  const currentCutPublished = item.publication?.needs_publish === false
    && item.publication?.render_matches_editor === true
    && Number.isInteger(item.publication?.revision) && item.publication.revision > 0;
  const status = publicationStatus(item.publication);
  const workflow = requestWorkflow(item, proposal, proposalEnabled);
  const qcGate = item.delivery_qc_gate;
  const lyricsBlock = !isResolved && qcGate?.official_lyrics?.blocked === true
    ? qcGate.official_lyrics
    : null;
  const qcNeedsReview = !isResolved && qcGate?.blocked === true && (
    Array.isArray(workflow.allowed_actions)
      ? workflow.allowed_actions.some((action) => ["publish", "prepare_master"].includes(action))
      : status.canPublish
  );
  const qcReviewHref = d.job_id
    ? `/videos/${encodeURIComponent(d.job_id)}?qc_focus=${qcGate?.reason === "manual_review_required" ? "manual" : "findings"}&return_to=${encodeURIComponent(`/admin?section=cambios&change_request_id=${item.id}`)}`
    : null;
  const qcReviewLabel = qcGate?.reason === "fresh_preflight_required"
    ? "Revisar este corte antes de publicar"
    : "Completar revisión del video";
  const qcReviewMessage = qcGate?.reason === "fresh_preflight_required"
    ? "Este corte todavía no tiene una revisión al día. Abrilo, revisalo y después publicá."
    : qcGate?.reason === "manual_review_required"
      ? "Falta completar la revisión del video antes de publicar."
      : "La revisión del video encontró puntos pendientes que hay que resolver antes de publicar.";
  const videoRef = useRef(null);
  const proposalRef = useRef(null);
  // Un pedido resuelto AL PUBLICAR no necesita que nadie confirme nada: la
  // corrección ya está en el portal. Uno cerrado a mano sí se explica.
  const closedByPublication = item.resolution_source === "publication";

  const seekVideo = useCallback((seconds) => {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = Math.max(0, Number(seconds) || 0);
    video.play?.().catch?.(() => {});
    video.scrollIntoView?.({ behavior: "smooth", block: "center" });
  }, []);

  const effectiveProposal = proposal || item.proposal;
  const editorUrl = editorUrlWithRequest(
    d.job_id, item.id, ["applied", "partially_applied"].includes(effectiveProposal?.status) ? effectiveProposal?.id : null,
  );

  // UNA acción principal por estado y enlaces chicos debajo. Qué mostrar lo
  // decide `correctionSteps` (puro y testeado); acá sólo se le conecta cada
  // acción con su handler o su enlace.
  const [closeOpen, setCloseOpen] = useState(false);
  const [humanReviewOpen, setHumanReviewOpen] = useState(false);
  const humanReviewRef = useRef(null);
  const canReviewPublication = !isResolved && item.published_review?.review_token && d.published_video_url;
  useEffect(() => { setHumanReviewOpen(false); }, [item.id, isResolved, item.published_review?.review_token]);
  useEffect(() => {
    if (humanReviewOpen) humanReviewRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }, [humanReviewOpen]);
  const closeRef = useRef(null);
  // A different request, or this one resolved/reopened, never inherits an open form.
  useEffect(() => { setCloseOpen(false); }, [item.id, isResolved]);
  // Closing by publication needs every point of the request ticked against the
  // cut. The checklist is keyed by the cut, so a new render starts it over.
  const confirmsPublication = !isResolved && Array.isArray(workflow.allowed_actions)
    && workflow.allowed_actions.includes("confirm_publication");
  const [checklist, setChecklist] = useState({ ready: false, count: 0 });
  const onChecklistChange = useCallback((ready, count) => setChecklist({ ready, count }), []);
  // Verificación automática punto por punto: cada ✘ necesita una
  // justificación interna antes de cualquier cierre (manual o publicación).
  const [verificationGate, setVerificationGate] = useState({ ready: true, overrides: {} });
  const loadVerification = useCallback(
    () => fetchJson(`${API}/admin/change-requests/${item.id}/verification`), [item.id]);
  const verificationKey = [item.updated_at, item.publication?.editor_revision,
    item.publication?.render_fingerprint, item.publication?.revision].join("|");
  const pointOverrides = verificationGate.overrides;
  const textReview = confirmsPublication
    && actionNotice?.textReview?.renderFingerprint === item.publication?.render_fingerprint
    && actionNotice?.textReview?.editorRevision === item.publication?.editor_revision
    ? actionNotice.textReview : null;
  const view = correctionSteps(workflow, {
    isResolved,
    hasJob: Boolean(d.job_id),
    publication: item.publication,
    status,
    effectiveProposal,
    loadedProposal: proposal,
    summaryProposal: item.proposal,
    proposalEnabled,
    qcReview: qcNeedsReview && qcReviewHref ? { label: qcReviewLabel } : null,
    busy: { proposal: proposalBusy, publishing, resolving, noNote: !draft.trim() || !verificationGate.ready,
      unchecked: confirmsPublication && (!checklist.ready || Boolean(textReview) || !verificationGate.ready) },
  });
  const scrollToProposal = () => proposalRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  const primaryWiring = {
    qc_review: { href: qcReviewHref },
    edit: { href: editorUrl },
    see_error: { href: editorUrl },
    refresh: { onClick: onRefresh },
    reopen: { onClick: onReopen },
    publish: { onClick: () => onPublish(pointOverrides) },
    prepare_master: { onClick: () => onPublish(pointOverrides) },
    review_proposal: { onClick: proposal ? scrollToProposal : onLoadProposal },
    render: { onClick: onReviewRender },
    close: { onClick: () => onResolve(pointOverrides) },
    confirm_publication: { onClick: () => onConfirmPublication?.(checklist.count, undefined, pointOverrides) },
  };
  const primaryAction = { ...view.primary, ...(primaryWiring[view.primary.key] || {}) };
  const closeForm = !isResolved && (closeOpen || view.primary.key === "close");
  const allows = (action) => workflowAllows(workflow, action);

  useEffect(() => {
    if (closeOpen) closeRef.current?.focus();
  }, [closeOpen]);

  useEffect(() => {
    const handleShortcut = (event) => {
      if (!(event.metaKey || event.ctrlKey) || event.key !== "Enter") return;
      // A focused button/link owns the keypress (for example "Confirmar cierre"):
      // the shortcut must never run the PRIMARY action, which may be publishing.
      if (event.defaultPrevented || event.target?.closest?.("input, textarea, select, button, a, summary, [contenteditable='true'], [role='dialog']")
        || document.querySelector("[role='dialog'][aria-modal='true']")) return;
      if (primaryAction.disabled || humanReviewOpen) return;
      event.preventDefault();
      if (primaryAction.onClick) primaryAction.onClick();
      else if (primaryAction.href) window.location.assign(primaryAction.href);
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [primaryAction.disabled, primaryAction.href, primaryAction.onClick, humanReviewOpen]);

  return (
    <article className="min-w-0 rounded-2xl bg-surface-2/25 ring-1 ring-white/[0.07]">
      {/* Contexto del delivery */}
      <header className="flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.06] px-4 py-4 sm:px-5">
        <div className="min-w-0">
          <p className="text-label uppercase tracking-[0.18em] text-brand-light font-bold mb-1">
            {d.artist || "(sin artista)"}
          </p>
          <h3 className="text-xl font-bold leading-tight text-white">
            {d.song || "(canción eliminada)"}
          </h3>
          <div className="flex items-center gap-2 mt-2 flex-wrap text-label text-gray-500">
            {d.label && <span>{d.label}</span>}
            {d.portal_id && (<><span>·</span><span>{PORTAL_LABELS[d.portal_id] || d.portal_id}</span></>)}
            {d.frame_size && (<><span>·</span><span className="text-brand-light">{d.frame_size}</span></>)}
            {d.job_id && (<><span>·</span><span className="font-mono">job {d.job_id}</span></>)}
            {d.tenant && (<><span>·</span><span>{d.tenant}</span></>)}
            {(d.owner_email || d.owner_username) && (
              <>
                <span>·</span>
                <span title="Usuario que generó el video">
                  por <span className="text-gray-300">{d.owner_email || d.owner_username}</span>
                </span>
              </>
            )}
            {d.removed_at && <span className="text-red-300">· entrega eliminada</span>}
          </div>
        </div>
        <span
          className={`text-label font-semibold px-2.5 py-1 rounded-full shrink-0 ring-1 ${
            isResolved ? "bg-emerald-500/15 text-emerald-300" : "bg-amber-500/15 text-amber-300"
          }`}
        >
          {isResolved ? "Resuelto" : currentCutPublished ? "Publicado · pedido abierto" : "Pendiente"}
        </span>
      </header>

      <div className="grid min-w-0 gap-5 p-4 sm:p-5"
        style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 18rem), 1fr))" }}>
        <div className="min-w-0 space-y-4 lg:sticky lg:top-4 lg:self-start">
          <RequestWorkflowStepper workflow={workflow} steps={view.steps} sentence={view.sentence} />

          <div className="overflow-hidden rounded-2xl bg-black/30 ring-1 ring-white/[0.08]">
            {d.video_url ? (
              <RequestVideo
                videoRef={videoRef}
                url={d.video_url}
                poster={d.thumbnail_url}
                renderIdentity={JSON.stringify([
                  d.job_id, item.publication?.job_status, item.publication?.revision,
                  item.publication?.content_updated_at, item.publication?.needs_publish,
                ])}
                label={`Video de ${d.artist || "artista"} — ${d.song || "canción"}`}
              />
            ) : d.thumbnail_url ? (
              <img
                src={d.thumbnail_url}
                alt="Preview del video"
                loading="lazy"
                className="aspect-video max-h-[25rem] w-full bg-black object-contain"
              />
            ) : (
              <div className="flex aspect-video items-center justify-center text-caption text-gray-600">
                Sin preview disponible
              </div>
            )}
            {(d.video_url || d.thumbnail_url) && (
              <div className="flex items-center justify-between gap-3 border-t border-white/[0.06] px-3 py-2">
                <span className="text-label text-gray-500">Corte actual del operador</span>
                <a
                  href={d.video_url || d.thumbnail_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-label text-brand-light hover:text-white"
                >
                  Abrir original ↗
                </a>
              </div>
            )}
          </div>

          {d.published_video_url && (
            <a href={d.published_video_url} target="_blank" rel="noopener noreferrer"
              className="block rounded-xl bg-white/[0.03] p-3 text-caption text-brand-light ring-1 ring-white/[0.08]"
              aria-label="Ver versión publicada">
              Ver versión publicada{Number.isInteger(d.published_revision) ? ` ${d.published_revision}` : ""} ↗
              <span className="mt-1 block text-label text-gray-400">Archivo de la publicación registrada, separado del corte candidato de arriba.</span>
            </a>
          )}

          {/* La frase del paso ya explica qué falta; acá sólo queda la versión
              publicada y, si corresponde, cuánto hace que hay cambios en curso. */}
          {status.tone === "ok" && (
            <div className={`rounded-xl ring-1 p-3 ${TONE_STYLES.ok}`}>
              <p className="text-caption font-semibold">{status.title}</p>
              <p className="text-label opacity-80 mt-0.5 leading-relaxed">{status.detail}</p>
            </div>
          )}
          {item.publication?.stale_since && (
            <p className="text-label text-gray-400">
              Cambios en curso desde {fmtAgo(item.publication.stale_since)}.
            </p>
          )}
          <ClientVisibilityControl
            publication={item.publication}
            deliveryId={d.id}
            busy={visibilityBusy}
            onChange={onChangeVisibility}
          />
        </div>

        <div className="min-w-0 space-y-4">
          <section className="rounded-2xl bg-white/[0.025] p-4 ring-1 ring-white/[0.07]">
            <div className="flex items-center justify-between gap-3">
              <p className="text-label font-semibold uppercase tracking-[0.16em] text-gray-500">Pedido original</p>
              <span className="text-[10px] text-gray-600">{fmtAgo(item.submitted_at)}</span>
            </div>
            <p className="mt-3 whitespace-pre-wrap text-ui leading-relaxed text-gray-100">
              {item.comment}
            </p>
            <p className="mt-3 text-label text-gray-600">Enviado el {fmtDate(item.submitted_at)}</p>
            <p className="mt-1 text-label text-gray-500">
              Última actualización: {fmtDateTime(item.updated_at || item.resolved_at || item.submitted_at)}
            </p>
          </section>

          {!isResolved && (
            <RequestVerification
              load={loadVerification}
              refreshKey={verificationKey}
              onChange={setVerificationGate}
              onSeek={seekVideo}
            />
          )}

          {humanReviewOpen && canReviewPublication && (
            <div ref={humanReviewRef}>
              <PublishedHumanReview key={item.published_review.review_token} item={item}
                busy={resolving} verificationReady={verificationGate.ready}
                onConfirm={(count, review) => onConfirmPublication?.(count, review, pointOverrides)}
                onCancel={() => setHumanReviewOpen(false)} />
            </div>
          )}

          {confirmsPublication && !humanReviewOpen && (
            <PublishedRequestChecklist
              key={`${item.id}:${item.publication?.render_fingerprint || ""}`}
              requestId={item.id}
              comment={item.comment}
              onReadyChange={onChecklistChange}
              onSeek={seekVideo}
            />
          )}

          {textReview && (
            <PublishedTextReview
              key={textReview.token}
              review={textReview}
              checklistReady={checklist.ready}
              busy={resolving}
              onConfirm={(reason) => onConfirmPublication?.(checklist.count, { token: textReview.token, reason }, pointOverrides)}
            />
          )}

          {!isResolved && proposalEnabled && (
            <div ref={proposalRef} className="scroll-mt-4">
              <ChangeRequestProposal
                summary={item.proposal}
                proposal={proposal}
                requestComment={item.comment}
                busy={proposalBusy}
                applyEnabled={proposalApplyEnabled}
                jobId={d.job_id}
                onGenerate={onGenerateProposal}
                onLoad={onLoadProposal}
                onAdjust={onAdjustProposal}
                onApply={onApplyProposal}
                onDismiss={onDismissProposal}
                onRegenerateBackground={onRegenerateBackground}
                onSeek={seekVideo}
                requestId={item.id}
              />
            </div>
          )}

          {isResolved ? (
            <div className="rounded-2xl bg-emerald-500/[0.06] p-4 text-label text-gray-400 ring-1 ring-emerald-400/15">
              <span className="text-emerald-300 font-medium">
                {closedByPublication
                  ? `Resuelto al publicar la versión ${item.resolved_by_revision}`
                  : "Cerrado manualmente · no acredita una nueva publicación"}
              </span>
              {!closedByPublication && item.resolved_by && <> por <b>{item.resolved_by}</b></>}
              {" "}el {fmtDate(item.resolved_at)}
              {item.resolution_note && (
                <p className="mt-2 whitespace-pre-wrap text-gray-300">
                  <span className="text-gray-500">Respuesta: </span>{item.resolution_note}
                </p>
              )}
            </div>
          ) : closeForm ? (
            <section aria-label="Cerrar pedido" className="space-y-2 rounded-xl bg-white/[0.02] p-4 ring-1 ring-white/[0.06]">
              <p className="text-label text-gray-400">
                {view.primary.key === "close"
                  ? "Escribí una nota para el cliente y tocá “Dar por resuelto”. El cliente la ve en el portal."
                  : "Cierra el pedido en el portal sin generar ni publicar otro video. El cliente ve tu nota."}
              </p>
              <textarea
                ref={closeRef}
                placeholder="Nota para el cliente (obligatoria)"
                aria-label="Motivo del cierre sin publicar"
                required
                rows={3}
                value={draft}
                onChange={(event) => onDraftChange(event.target.value)}
                maxLength={2000}
                className="w-full rounded-xl bg-surface-3/40 px-3 py-2 text-caption text-white ring-1 ring-white/[0.06] placeholder:text-gray-600 focus:outline-none focus:ring-brand/40"
              />
              {view.primary.key !== "close" && (
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setCloseOpen(false)}
                    className="rounded-lg px-3 py-1.5 text-caption text-gray-400 hover:text-white">
                    Cancelar
                  </button>
                  <button
                    type="button"
                    onClick={() => onResolve(pointOverrides)}
                    disabled={resolving || !draft.trim() || !allows("resolve") || !verificationGate.ready}
                    className="rounded-lg bg-white/[0.07] px-3 py-1.5 text-caption font-medium text-white hover:bg-white/[0.12] disabled:opacity-50"
                  >
                    {resolving ? "Guardando…" : "Confirmar cierre"}
                  </button>
                </div>
              )}
            </section>
          ) : null}
        </div>
      </div>

      <footer className="sticky bottom-0 z-10 flex flex-wrap items-start justify-between gap-3 rounded-b-2xl border-t border-white/[0.08] bg-surface-2/95 px-4 py-3 shadow-[0_-18px_40px_rgba(0,0,0,0.24)] backdrop-blur sm:px-5">
        <QualityGateNotice
          preview={qualityPreview}
          notice={actionNotice}
          publishing={publishing}
          onPublishAnyway={onPublishDespiteQuality}
        />
        {actionNotice && <div role={actionNotice.tone === "error" ? "alert" : "status"}
          aria-label="Estado de la acción"
          className={`w-full rounded-lg p-3 text-caption ${actionNotice.tone === "error" ? "bg-red-500/10 text-red-200" : "bg-sky-500/10 text-sky-100"}`}>
          {actionNotice.text}
          {actionNotice.outcomeUnknown && (
            <button type="button" onClick={onReconcile}
              className="mt-2 inline-flex min-h-9 items-center rounded-lg bg-white/10 px-3 py-1.5 font-semibold text-white hover:bg-white/15">
              Consultar estado
            </button>
          )}
          {actionNotice.actionHref && (
            <a
              href={actionNotice.actionHref}
              className="mt-2 inline-flex min-h-9 items-center rounded-lg bg-white/10 px-3 py-1.5 font-semibold text-white hover:bg-white/15"
            >
              {actionNotice.actionLabel || "Revisar el video"}
            </a>
          )}
          {actionNotice.publishReview && (
            <div className="mt-3 text-left">
              <PublishReviewSummary
                embedded
                summaries={actionNotice.publishReview.summaries}
                totals={actionNotice.publishReview.totals}
                busy={publishing || resolving}
                confirmLabel={actionNotice.publishReview.action === "confirm" ? "Dar por resuelto igual" : "Publicar igual"}
                onConfirm={() => onConfirmPublishReview?.(actionNotice.publishReview)}
                onCancel={onDismissNotice}
              />
            </div>
          )}
        </div>}
        {lyricsBlock && !actionNotice && (
          <div role="alert" aria-label="Letra oficial pendiente"
            className="w-full rounded-lg bg-rose-500/10 p-3 text-caption text-rose-100 ring-1 ring-rose-300/20">
            <p className="font-semibold">La letra oficial tiene pendientes</p>
            <p className="mt-0.5 text-label text-rose-50/80">
              {lyricsBlock.message || "Corregí la letra o publicá igual con un motivo."}
            </p>
          </div>
        )}
        {qcNeedsReview && !actionNotice && (
          <div role="status" aria-label="Revisión del video pendiente"
            className="w-full rounded-lg bg-amber-400/[0.08] p-3 text-caption text-amber-100 ring-1 ring-amber-300/20">
            <p className="font-semibold">La publicación está pausada</p>
            <p className="mt-0.5 text-label text-amber-50/80">{qcReviewMessage}</p>
          </div>
        )}
        <p className="min-w-0 flex-1 self-center text-label text-gray-500">
          {isResolved ? "Podés reabrirlo si el cliente necesita otra corrección." : ""}
        </p>
        <div className="ml-auto flex flex-col items-end gap-1.5">
          {canReviewPublication && <button type="button" disabled={resolving || publishing}
            onClick={() => setHumanReviewOpen(true)}
            className="rounded-xl bg-emerald-600 px-4 py-2.5 text-caption font-semibold text-white disabled:opacity-40">
            Resolver con revisión humana
          </button>}
          {!humanReviewOpen && (primaryAction.href ? (
            <a
              href={primaryAction.href}
              className="rounded-xl bg-brand px-4 py-2.5 text-caption font-semibold text-white shadow-lg shadow-brand/15 hover:bg-brand-light"
            >
              {primaryAction.label}
            </a>
          ) : (
            <button
              type="button"
              aria-label={primaryAction.label}
              onClick={primaryAction.onClick}
              disabled={primaryAction.disabled}
              className="rounded-xl bg-brand px-4 py-2.5 text-caption font-semibold text-white shadow-lg shadow-brand/15 hover:bg-brand-light disabled:cursor-not-allowed disabled:opacity-45"
            >
              {primaryAction.label}
              {!primaryAction.disabled && <span className="ml-2 hidden text-[10px] opacity-60 sm:inline">⌘↵</span>}
            </button>
          ))}
          {view.secondary.length > 0 && (
            <div role="group" aria-label="Otras acciones" className="flex flex-wrap justify-end gap-x-3 gap-y-1">
              {view.secondary.map((link) => {
                const linkClass = "text-label text-gray-400 underline-offset-2 hover:text-white hover:underline disabled:cursor-not-allowed disabled:opacity-50";
                if (link.key === "edit") {
                  return <a key={link.key} href={editorUrl} className={linkClass}>{link.label}</a>;
                }
                const onClick = link.key === "suggest" ? onGenerateProposal
                  : link.key === "render" ? onReviewRender
                    : link.key === "prepare_only" ? onPrepareOnly
                      : () => setCloseOpen((open) => !open);
                return (
                  <button key={link.key} type="button" onClick={onClick} disabled={link.disabled}
                    aria-expanded={link.key === "close" ? closeForm : undefined}
                    className={linkClass}>
                    {link.label}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </footer>
    </article>
  );
}

const PROPOSAL_LABELS = {
  interpreting: "Interpretando el pedido…",
  ready: "Lista para revisar",
  partial: "Propuesta parcial",
  needs_input: "Necesita intervención",
  applied: "Guardada en la letra",
  partially_applied: "Guardada parcialmente en la letra",
  stale: "Desactualizada",
  dismissed: "Descartada",
};

const MANUAL_LABELS = {
  timing_review: "Revisar timing en el editor",
  structure_review: "Revisar estructura de líneas",
  background_review: "Cambio de fondo manual",
  audio_review: "Verificar identidad del audio",
  manual_review: "Interpretación manual requerida",
};

const BACKGROUND_BLOCK_REASONS = {
  multi_scene_background_requires_scene_editor: "Este video usa varias escenas; el cambio debe hacerse escena por escena.",
  background_constraints_exceed_prompt_limit: "Las condiciones obligatorias superan el límite del prompt. Revisá el alcance a mano; no vamos a recortar ni omitir restricciones del cliente.",
  unresolved_visual_constraint: "Hay una restricción visual que necesita aclaración. Revisá el pedido completo y definí qué se debe conservar o excluir antes de regenerar.",
  unresolved_request_requires_review: "Hay partes del pedido que no se pudieron interpretar con seguridad. Revisalas a mano antes de regenerar el fondo.",
};

function samePreviewSegment(left, right) {
  if (!left || !right) return false;
  if (left._id != null && right._id != null) {
    return String(left._id) === String(right._id);
  }
  return (
    Math.abs(Number(left.start || 0) - Number(right.start || 0)) < 0.000001
    && Math.abs(Number(left.end || 0) - Number(right.end || 0)) < 0.000001
    && String(left.text || "") === String(right.text || "")
  );
}

export function buildLyricsPreview(
  segments = [], operations = [], selected = [], textDrafts = {},
) {
  const selectedIds = new Set(selected.map(String));
  const replacements = operations.filter((operation) => (
    operation?.applicable
    && operation.status === "pending"
    && selectedIds.has(String(operation.id))
    && operation.current_segments?.length >= 1
    && operation.proposed_segments?.length === 1
  ));
  const rows = [];
  for (let index = 0; index < segments.length; index += 1) {
    const segment = segments[index];
    const operation = replacements.find((candidate) => {
      const currentRows = candidate.current_segments || [];
      if (!samePreviewSegment(segment, currentRows[0])) return false;
      return currentRows.every((row, offset) => (
        samePreviewSegment(segments[index + offset], row)
      ));
    });
    const currentRows = operation?.current_segments || [segment];
    const currentText = String(segment?.text || "");
    const resultText = operation
      ? String(
        textDrafts[operation.id]
        ?? operation.proposed_segments?.[0]?.text
        ?? currentRows.map((row) => row?.text || "").join(" "),
      )
      : currentText;
    rows.push({
      key: segment?._id != null
        ? `segment-${segment._id}`
        : `segment-${index}-${segment?.start}-${segment?.end}`,
      start: Number(segment?.start || 0),
      currentText: operation
        ? currentRows.map((row) => String(row?.text || "")).join(" / ")
        : currentText,
      resultText,
      changed: Boolean(operation) && (
        currentRows.length > 1 || resultText !== currentText
      ),
      operationId: operation?.id || null,
    });
    if (operation) index += currentRows.length - 1;
  }
  return rows;
}

function previewTimestamp(value) {
  const seconds = Math.max(0, Math.round(Number(value) || 0));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function LyricsProposalPreview({
  requestComment, lyricsContext, operations, selected, textDrafts, onSeek,
}) {
  if (!lyricsContext?.segments?.length) {
    return (
      <div className="rounded-button bg-amber-500/10 ring-1 ring-amber-400/20 p-3">
        <p className="text-caption text-amber-100 font-medium">
          No pudimos cargar la letra completa para esta propuesta.
        </p>
        <p className="text-label text-amber-100/70 mt-1">
          Recalculá antes de aplicar para revisar el resultado con contexto.
        </p>
      </div>
    );
  }
  if (lyricsContext.matches_base === false) {
    return (
      <div className="rounded-button bg-amber-500/10 ring-1 ring-amber-400/20 p-3">
        <p className="text-caption text-amber-100 font-medium">
          La letra cambió después de generar esta propuesta.
        </p>
        <p className="text-label text-amber-100/70 mt-1">
          Recalculá para comparar el pedido con la revisión actual.
        </p>
      </div>
    );
  }

  const rows = buildLyricsPreview(
    lyricsContext.segments, operations, selected, textDrafts,
  );
  const changedCount = rows.filter((row) => row.changed).length;
  return (
    <div
      aria-label="Vista previa de la letra resultante"
      className="rounded-button bg-black/20 ring-1 ring-white/[0.08] overflow-hidden"
    >
      <div className="p-3 border-b border-white/[0.08] space-y-2">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div>
            <p className="text-caption font-semibold text-white">
              Así quedaría la letra completa
            </p>
            <p className="text-label text-gray-400">
              Vista previa solamente · todavía no modifica el editor
            </p>
          </div>
          <span className="text-label text-emerald-200 bg-emerald-500/10 ring-1 ring-emerald-400/20 px-2 py-1 rounded-button">
            {changedCount} cambio(s) seleccionado(s)
          </span>
        </div>
        <div className="rounded-button bg-surface-2/50 p-2 ring-1 ring-white/[0.05]">
          <p className="text-label uppercase tracking-wider text-gray-500 mb-1">
            Pedido original
          </p>
          <p className="text-label text-gray-200 whitespace-pre-wrap font-mono leading-relaxed">
            {requestComment}
          </p>
        </div>
      </div>
      <div className="max-h-96 overflow-y-auto divide-y divide-white/[0.04]">
        {rows.map((row) => (
          <div
            key={row.key}
            data-testid={`lyrics-preview-${row.key}`}
            className={`grid grid-cols-[3rem_minmax(0,1fr)] gap-2 px-3 py-2 ${
              row.changed ? "bg-emerald-500/[0.08]" : ""
            }`}
          >
            <button
              type="button"
              onClick={() => onSeek?.(row.start)}
              disabled={!onSeek}
              className="pt-0.5 text-left text-label font-mono text-gray-500 hover:text-brand-light disabled:cursor-default disabled:hover:text-gray-500"
              title={onSeek ? "Reproducir desde este momento" : undefined}
            >
              {previewTimestamp(row.start)}
            </button>
            <div className="min-w-0">
              {row.changed && (
                <p className="text-label text-gray-500 line-through break-words">
                  {row.currentText}
                </p>
              )}
              <p className={`text-caption break-words ${
                row.changed ? "text-emerald-200 font-medium" : "text-gray-300"
              }`}>
                {row.resultText}
              </p>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function clock(value) {
  const seconds = Number(value);
  if (!Number.isFinite(seconds)) return "--:--";
  return `${Math.floor(seconds / 60)}:${(seconds % 60).toFixed(1).padStart(4, "0")}`;
}

// Un cambio de tiempo: la línea y qué borde se mueve, con el valor anterior.
function TimingChange({ operation }) {
  const before = operation.current_segments?.[0] || {};
  const after = operation.proposed_segments?.[0] || {};
  const edges = [["start", "Aparece"], ["end", "Termina"]]
    .filter(([key]) => Number(before[key]) !== Number(after[key]));
  return (
    <div>
      <p className="text-caption text-white break-words">{before.text}</p>
      {edges.map(([key, label]) => (
        <p key={key} className="text-label text-gray-400">
          {label} <span className="text-gray-500 line-through">{clock(before[key])}</span>{" "}
          <span className="text-emerald-200">{clock(after[key])}</span>
        </p>
      ))}
    </div>
  );
}

function ChangeRequestProposal({
  summary, proposal, requestComment, busy, applyEnabled, jobId, requestId,
  onGenerate, onLoad, onAdjust, onApply, onDismiss, onRegenerateBackground, onSeek,
}) {
  const operations = proposal?.operations || [];
  const applicable = operations.filter(
    (operation) => operation.applicable && operation.status === "pending",
  );
  const [selected, setSelected] = useState([]);
  const [textDrafts, setTextDrafts] = useState({});
  const [backgroundDrafts, setBackgroundDrafts] = useState({});
  const [saveStates, setSaveStates] = useState({});
  const saveTimersRef = useRef(new Map());
  const draftBaselineRef = useRef({ id: null, values: {} });

  useEffect(() => {
    if (!proposal) {
      saveTimersRef.current.forEach(timer => clearTimeout(timer));
      saveTimersRef.current.clear();
      return;
    }
    const previous = draftBaselineRef.current;
    const values = Object.fromEntries(applicable.map((operation) => [
      operation.id,
      operation.proposed_segments?.[0]?.text || "",
    ]));
    setSelected(current => previous.id === proposal?.id
      ? current.filter(id => applicable.some(operation => operation.id === id))
      : applicable.map(operation => operation.id));
    setTextDrafts(current => Object.fromEntries(Object.entries(values).map(([id, value]) => [id,
      previous.id === proposal?.id && current[id] != null && current[id] !== previous.values[id]
        ? current[id] : value,
    ])));
    draftBaselineRef.current = { id: proposal?.id, values };
    // A timer captured the previous preview hash. Do not dispatch an old
    // patch after a remote update; retain drafts for explicit review/blur.
    saveTimersRef.current.forEach(timer => clearTimeout(timer));
    saveTimersRef.current.clear();
    setBackgroundDrafts(Object.fromEntries(operations
      .filter((operation) => operation.visual_action === "regenerate_background")
      .map((operation) => [operation.id, operation.suggested_prompt || ""])));
    setSaveStates({});
  }, [proposal?.id, proposal?.updated_at, proposal?.content_hash]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => () => {
    saveTimersRef.current.forEach((timer) => clearTimeout(timer));
    saveTimersRef.current.clear();
  }, []);

  const saveTextDraft = useCallback(async (operation, value) => {
    if (!proposal || !operation || !value.trim()) return;
    const original = operation.proposed_segments?.[0]?.text || "";
    if (value === original) {
      setSaveStates((current) => ({ ...current, [operation.id]: null }));
      return;
    }
    const timer = saveTimersRef.current.get(operation.id);
    if (timer) clearTimeout(timer);
    saveTimersRef.current.delete(operation.id);
    setSaveStates((current) => ({ ...current, [operation.id]: "saving" }));
    const result = await onAdjust(
      proposal.id, operation.id, value, proposal.base_revision, proposal.content_hash,
    );
    setSaveStates((current) => ({
      ...current,
      [operation.id]: result ? "saved" : "error",
    }));
  }, [onAdjust, proposal]);

  const updateTextDraft = useCallback((operation, value) => {
    setTextDrafts((current) => ({ ...current, [operation.id]: value }));
    setSaveStates((current) => ({ ...current, [operation.id]: "pending" }));
    const existing = saveTimersRef.current.get(operation.id);
    if (existing) clearTimeout(existing);
    const timer = setTimeout(() => saveTextDraft(operation, value), 700);
    saveTimersRef.current.set(operation.id, timer);
  }, [saveTextDraft]);

  const hasUnsavedDrafts = applicable.some((operation) => (
    operation.current_segments?.length === 1
    && operation.proposed_segments?.length === 1
    && (textDrafts[operation.id] ?? operation.proposed_segments?.[0]?.text ?? "")
      !== (operation.proposed_segments?.[0]?.text ?? "")
  ));

  const effective = proposal || summary;
  const status = effective?.status;
  const previewCurrent = ["ready", "partial"].includes(status)
    && !!proposal?.content_hash && proposal?.lyrics_context?.matches_base === true
    && (!summary?.content_hash || summary.content_hash === proposal.content_hash);
  const savedChecks = appliedTextChecks(proposal);
  const savedMatches = savedChecks.length > 0 && savedChecks.every(check => check.matches);
  const editorUrl = editorUrlWithRequest(
    jobId, requestId, ["applied", "partially_applied"].includes(status) ? effective?.id : null,
  );

  // Sin propuesta no hay nada que mostrar: pedirla a la IA es una ayuda
  // opcional ("Pedir sugerencia a la IA") junto a la acción principal.
  if (!effective) return null;

  if (!proposal) {
    return (
      <div className="rounded-2xl bg-brand/[0.06] ring-1 ring-brand/20 p-4">
        <div>
          <p className="text-caption font-semibold text-brand-light">
            {PROPOSAL_LABELS[status] || status}
          </p>
          <p className="text-label text-gray-400">
            {summary.visual_action_count
              ? `${summary.visual_action_count} fondo(s) listo(s) para regenerar`
              : `${summary.applicable_count || 0} cambio(s) aplicable(s)`}
          </p>
        </div>
        <button type="button" onClick={onLoad} disabled={busy}
          className="mt-3 rounded-lg bg-white/[0.07] px-3 py-2 text-caption text-white disabled:opacity-50">
          {busy ? "Cargando comparación…" : "Ver propuesta y letra guardada"}
        </button>
        {["applied", "partially_applied"].includes(status) && <p className="mt-2 text-label text-gray-400">
          Este estado registra el guardado, no confirma que el video esté actualizado. Abrí la comparación para verificarlo.
        </p>}
      </div>
    );
  }

  const toggle = (id) => setSelected((current) => (
    current.includes(id) ? current.filter((value) => value !== id) : [...current, id]
  ));

  return (
    <section className="rounded-2xl bg-brand/[0.045] ring-1 ring-brand/20 p-4 space-y-4" aria-label="Propuesta de cambios">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="text-caption font-semibold text-brand-light">
            {PROPOSAL_LABELS[status] || status}
          </p>
          <p className="text-label text-gray-400">
            Basada en la revisión {proposal.base_revision}
          </p>
        </div>
        {(status === "ready" || status === "partial" || status === "needs_input") && (
          <button
            type="button"
            onClick={() => onDismiss(proposal.id)}
            disabled={busy}
            className="text-label text-gray-400 hover:text-gray-200 disabled:opacity-50"
          >
            Descartar
          </button>
        )}
      </div>

      {status === "interpreting" && (
        <div role="status" data-testid="change-request-interpreting"
          className="flex items-center gap-3 rounded-button bg-white/[0.04] p-3 ring-1 ring-white/[0.08]">
          <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-white/20 border-t-brand-light" aria-hidden="true" />
          <p className="text-caption text-gray-300">
            Leyendo el pedido y ubicando cada cambio en la letra. Tarda alrededor de un minuto; podés seguir con otra cosa.
          </p>
        </div>
      )}

      {operations.map((operation) => {
        const currentText = (operation.current_segments || [])
          .map((row) => row?.text || "")
          .join(" / ");
        const proposedText = operation.kind === "relayout"
          ? (operation.proposed_segments || []).map((row) => row?.text || "").join(" / ")
          : textDrafts[operation.id] ?? operation.proposed_segments?.[0]?.text ?? "";
        if (!operation.applicable) {
          if (operation.status === "already_satisfied") {
            return (
              <div key={operation.id} className="rounded-button bg-white/[0.04] ring-1 ring-white/[0.1] p-3">
                <p className="text-caption font-semibold text-gray-200">Ya coincide en la letra guardada</p>
                {(operation.verified_segments || []).map((segment, index) => (
                  <p key={segment._id || index} className="mt-2 text-caption text-gray-300 whitespace-pre-wrap">{segment.text}</p>
                ))}
                <p className="mt-2 text-label text-gray-400">Verificación textual de la revisión {proposal.lyrics_context?.revision ?? proposal.base_revision}. No confirma el render ni la publicación.</p>
              </div>
            );
          }
          if (operation.visual_action === "regenerate_background") {
            const backgroundPrompt = backgroundDrafts[operation.id]
              ?? operation.suggested_prompt ?? "";
            const supported = operation.regeneration_supported !== false;
            const blockedReasons = [...new Set(operation.warnings || [])]
              .filter(reason => BACKGROUND_BLOCK_REASONS[reason]);
            const multiScene = blockedReasons.includes("multi_scene_background_requires_scene_editor");
            return (
              <div
                key={operation.id}
                className="rounded-button bg-sky-500/10 ring-1 ring-sky-400/25 p-3 space-y-3"
              >
                <div>
                  <p className="text-caption text-sky-100 font-semibold">
                    Fondo nuevo sugerido
                  </p>
                  <p className="text-label text-sky-100/70 mt-1">
                    Revisá y ajustá el prompt. Regenerar inicia un render, pero no publica ni cierra el pedido.
                  </p>
                </div>
                {operation.current_prompt && (
                  <div className="rounded-button bg-black/20 p-2 ring-1 ring-white/[0.05]">
                    <p className="text-label uppercase tracking-wider text-gray-500 mb-1">
                      Prompt usado hasta ahora
                    </p>
                    <p className="text-label text-gray-300 whitespace-pre-wrap">
                      {operation.current_prompt}
                    </p>
                  </div>
                )}
                <label className="block">
                  <span className="text-label text-gray-300">Prompt para rehacer el fondo</span>
                  <textarea
                    aria-label="Prompt sugerido para el fondo"
                    value={backgroundPrompt}
                    onChange={(event) => setBackgroundDrafts((current) => ({
                      ...current, [operation.id]: event.target.value,
                    }))}
                    maxLength={4000}
                    rows={6}
                    className="mt-1 w-full bg-surface-3/60 ring-1 ring-white/[0.08] focus:ring-sky-400/40 focus:outline-none rounded-button px-3 py-2 text-caption text-white leading-relaxed"
                  />
                </label>
                <div className="flex items-center justify-between gap-3 flex-wrap">
                  <p className="text-label text-gray-400">
                    {operation.background_mode === "imagen"
                      ? "Modo actual: Imagen animada"
                      : "Modo actual: Video IA"}
                    {" · validación de contenido obligatoria"}
                  </p>
                  {supported ? (
                    <button
                      type="button"
                      onClick={() => onRegenerateBackground(
                        proposal.id,
                        operation.id,
                        backgroundPrompt,
                        operation.background_mode,
                        proposal.content_hash,
                      )}
                      disabled={busy || !backgroundPrompt.trim() || !previewCurrent}
                      title={!previewCurrent ? "Actualizá y revisá la comparación antes de generar" : undefined}
                      className="bg-sky-500 hover:bg-sky-400 text-white text-caption font-semibold px-3 py-2 rounded-button disabled:opacity-40"
                    >
                      {busy ? "Iniciando…" : "Regenerar fondo con este prompt"}
                    </button>
                  ) : (
                    <div>
                      {(blockedReasons.length ? blockedReasons : ["unknown"]).map(reason => (
                        <p key={reason} className="text-label text-amber-200 mt-1">
                          {BACKGROUND_BLOCK_REASONS[reason] || "Este pedido requiere revisión manual antes de regenerar. Abrí el editor de fondo y contrastalo con el pedido original."}
                        </p>
                      ))}
                      {editorUrl && (
                        <a
                          href={editorUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex mt-2 bg-white/[0.08] hover:bg-white/[0.14] text-white text-label font-medium px-2.5 py-1.5 rounded-button"
                        >
                          {multiScene ? "Abrir editor de escenas" : "Abrir editor de fondo"}
                        </a>
                      )}
                    </div>
                  )}
                </div>
              </div>
            );
          }
          return (
            <div key={operation.id} className="rounded-button bg-amber-500/10 ring-1 ring-amber-400/20 p-2">
              <p className="text-caption text-amber-200">
                {MANUAL_LABELS[operation.kind] || "Revisión manual"}
              </p>
              {operation.source_excerpt && <p className="mt-1 text-label text-gray-300 whitespace-pre-wrap">{operation.source_excerpt}</p>}
              {operation.reason === "instruction_requires_manual_interpretation" && (
                <p className="mt-1 text-label text-amber-100">No podemos distinguir con certeza la letra de las indicaciones. Conservamos el pedido completo: revisá esta parte en el editor.</p>
              )}
              {operation.timecode_seconds != null && (
                <p className="text-label text-gray-400">Cerca de {Math.floor(operation.timecode_seconds / 60)}:{String(Math.round(operation.timecode_seconds % 60)).padStart(2, "0")}</p>
              )}
              {operation.kind === "background_review" && editorUrl && (
                <a
                  href={editorUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex mt-2 bg-white/[0.08] hover:bg-white/[0.14] text-white text-label font-medium px-2.5 py-1.5 rounded-button"
                >
                  Abrir editor de fondo
                </a>
              )}
            </div>
          );
        }
        const textEditable = (
          operation.current_segments?.length === 1
          && operation.proposed_segments?.length === 1
          && operation.kind !== "timing"
        );
        return (
          <div key={operation.id} className="block rounded-button bg-black/20 ring-1 ring-white/[0.06] p-2">
            <div className="flex items-start gap-2">
              {operation.status === "pending" && (
                <input
                  type="checkbox"
                  aria-label={`Seleccionar cambio: ${currentText}`}
                  checked={selected.includes(operation.id)}
                  onChange={() => toggle(operation.id)}
                  className="mt-1"
                />
              )}
              <div className="min-w-0 flex-1">
                {operation.origin === "interpreter" && operation.source_excerpt && (
                  <p className="mb-1 text-label text-gray-400 break-words">
                    <span className="text-gray-500">UMG: </span>«{operation.source_excerpt}»
                  </p>
                )}
                {operation.kind === "timing" ? (
                  <TimingChange operation={operation} />
                ) : (
                <p className="text-label text-gray-500 line-through break-words">{currentText}</p>
                )}
                {operation.status === "pending" && textEditable ? (
                  <div className="mt-1 flex gap-2">
                    <input
                      value={proposedText}
                      disabled={busy || !previewCurrent}
                      onChange={(event) => updateTextDraft(operation, event.target.value)}
                      onBlur={() => saveTextDraft(operation, proposedText)}
                      className="min-w-0 flex-1 rounded-lg bg-surface-3/60 px-2.5 py-1.5 text-caption text-emerald-200 ring-1 ring-white/[0.08] focus:outline-none focus:ring-emerald-400/35"
                    />
                    <span className={`shrink-0 self-center text-[10px] ${
                      saveStates[operation.id] === "error" ? "text-red-300"
                        : saveStates[operation.id] === "saved" ? "text-emerald-300"
                          : "text-gray-500"
                    }`}>
                      {saveStates[operation.id] === "saving" ? "Guardando…"
                        : saveStates[operation.id] === "saved" ? "Guardado"
                          : saveStates[operation.id] === "error" ? "Reintentar al salir"
                            : saveStates[operation.id] === "pending" ? "Autoguardado pendiente" : ""}
                    </span>
                  </div>
                ) : operation.kind !== "timing" && (
                  <p className="text-caption text-emerald-200 break-words">{proposedText}</p>
                )}
                <p className="text-label text-gray-500 mt-1">
                  {operation.operator_adjusted
                    ? "Ajustado por operador"
                    : operation.origin === "interpreter"
                      ? (operation.why || "Interpretado del pedido")
                    : operation.kind === "remove_terminal_period"
                      ? "Formato determinístico"
                      : operation.kind === "merge_phrase"
                        ? "Frase completa en una sola pantalla"
                      : "Pedido explícito del cliente"}
                  {operation.scope === "all_matching" ? " · todas las apariciones" : ""}
                  {operation.repetition_of
                    ? ` · misma línea que en ${Math.floor((operation.repetition_of_start || 0) / 60)}:${String(Math.floor((operation.repetition_of_start || 0) % 60)).padStart(2, "0")}: el mismo cambio en esta repetición (destildala si no va)`
                    : ""}
                  {operation.status === "applied" ? " · aplicado" : ""}
                </p>
              </div>
            </div>
          </div>
        );
      })}

      {(status === "ready" || status === "partial" || status === "needs_input") && (
        <LyricsProposalPreview
          requestComment={requestComment}
          lyricsContext={proposal.lyrics_context}
          operations={operations}
          selected={selected}
          textDrafts={textDrafts}
          onSeek={onSeek}
        />
      )}

      {hasUnsavedDrafts && (
        <p className="text-label text-amber-200">
          Tenés ajustes sin guardar. Salí del campo para guardarlos y revisá la comparación antes de aplicar.
        </p>
      )}

      {["applied", "partially_applied"].includes(status) && (
        <>
          <AppliedLyricsVerification proposal={proposal} onSeek={onSeek} />
          <button type="button" onClick={onLoad} disabled={busy} className="text-caption text-brand-light underline">
            Actualizar comparación
          </button>
        </>
      )}

      <div className="flex flex-wrap gap-2">
        {(status === "ready" || status === "partial") && applicable.length > 0 && (
          <button
            type="button"
            onClick={() => onApply(proposal.id, selected, proposal.base_revision, proposal.content_hash)}
            disabled={(
              busy || !applyEnabled || !previewCurrent || selected.length === 0 || hasUnsavedDrafts
            )}
            title={
              !applyEnabled
                ? "La aplicación está deshabilitada por configuración"
                : !proposal.content_hash
                  ? "Actualizá la comparación para verificar su versión"
                : hasUnsavedDrafts
                  ? "Guardá los ajustes de texto antes de aplicar"
                  : undefined
            }
            className="rounded-xl bg-brand px-4 py-2.5 text-caption font-semibold text-white hover:bg-brand-light disabled:opacity-40"
          >
            {busy ? "Aplicando…" : `Aplicar seleccionadas (${selected.length})`}
          </button>
        )}
        {(status === "applied" || status === "partially_applied") && editorUrl && (
          <a
            href={editorUrl}
            className="rounded-xl bg-brand px-4 py-2.5 text-caption font-semibold text-white hover:bg-brand-light"
          >
            Revisar y re-renderizar
          </a>
        )}
        {(["stale", "dismissed", "applied", "partially_applied"].includes(status)) && (
          <button
            type="button"
            onClick={onGenerate}
            disabled={busy || (status === "applied" && savedMatches)}
            title={status === "applied" && savedMatches ? "La letra ya coincide. Generá el corte para actualizar el video." : undefined}
            className="bg-white/[0.07] text-white text-caption px-3 py-1.5 rounded-button disabled:opacity-50"
          >
            {["applied", "partially_applied"].includes(status) ? "Volver a analizar con la letra actual" : "Recalcular"}
          </button>
        )}
      </div>
      {!proposal.content_hash && ["ready", "partial", "needs_input"].includes(status) && (
        <button type="button" onClick={onLoad} disabled={busy} className="text-caption text-brand-light underline">
          Actualizar comparación antes de aplicar
        </button>
      )}
    </section>
  );
}

export function appliedTextChecks(proposal) {
  const current = proposal?.lyrics_context?.segments || [];
  return (proposal?.operations || [])
    .filter(op => op.status === "applied" && op.proposed_segments?.length)
    .map(operation => {
      const actual = operation.proposed_segments.map(expected => {
        const byId = expected._id == null ? [] : current.filter(row => (
          row._id != null && String(row._id) === String(expected._id)
        ));
        if (byId.length) return byId.length === 1 ? byId[0] : undefined;
        // Local editor ids may be regenerated on save/render. Like the
        // backend's segments_equivalent contract, use unchanged timing when
        // that id no longer exists. Never infer identity from matching text:
        // another chorus occurrence must not hide an unapplied correction.
        const byTiming = current.filter(row => (
          [row.start, row.end, expected.start, expected.end]
            .every(value => value != null && Number.isFinite(Number(value)))
          && Math.abs(Number(row.start) - Number(expected.start)) < 0.05
          && Math.abs(Number(row.end) - Number(expected.end)) < 0.05
        ));
        return byTiming.length === 1 ? byTiming[0] : undefined;
      });
      const located = actual.every(Boolean);
      const matches = located && actual.every((row, index) => row.text === operation.proposed_segments[index].text);
      return { operation, actual, located, matches };
    });
}

function AppliedLyricsVerification({ proposal, onSeek }) {
  const current = proposal.lyrics_context?.segments;
  if (!Array.isArray(current)) return <p role="alert" className="text-amber-200 text-caption">
    No se pudo verificar la letra guardada. Volvé a cargar la propuesta antes de aprobar.
  </p>;
  const checks = appliedTextChecks(proposal);
  return <section aria-label="Verificación de la letra guardada" className="space-y-3 rounded-xl bg-black/20 p-3">
    <p className="text-caption font-semibold text-white">Letra guardada ahora · revisión {proposal.lyrics_context.revision}</p>
    <p className="text-label text-gray-400">Comparación contra la letra actual del servidor. El video sólo cambia después de renderizar.</p>
    {checks.map(({ operation, actual, located, matches }) => {
      return <div key={operation.id} className="text-caption">
        <p className={matches ? "text-emerald-200" : "text-amber-200"}>
          {matches ? "Coincide con el pedido" : located ? "No coincide con el pedido: volvé a analizar" : "No se pudo localizar la línea: volvé a analizar"}
        </p>
        <p className="text-gray-300">Guardado: {actual.filter(Boolean).map(row => row.text).join(" / ") || "Sin coincidencia"}</p>
      </div>;
    })}
    <details className="text-label text-gray-300">
      <summary className="cursor-pointer">Ver letra completa guardada ({current.length} líneas)</summary>
      {current.map((row, index) => <p key={row._id || index} className="mt-2">
        <button type="button" onClick={() => onSeek?.(row.start)} className="mr-2 text-brand-light">{previewTimestamp(row.start)}</button>
        {row.text}
      </p>)}
    </details>
  </section>;
}
