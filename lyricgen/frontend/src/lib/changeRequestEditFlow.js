// Small, deliberately strict URL contract between the UMG change-request
// workspace and the post-render editor.  These values cross navigation and
// may be typed by hand, so never treat an arbitrary return_to URL as trusted.

const PROPOSAL_ID = /^[A-Za-z0-9_-]{1,36}$/;

export function parseChangeRequestId(search = "") {
  const raw = new URLSearchParams(search).get("change_request_id") || "";
  const id = Number(raw);
  return /^\d+$/.test(raw) && Number.isSafeInteger(id) && id > 0 ? id : null;
}

// Old tabs/bookmarks predate proposal_id. Recover their render intent from
// the authenticated server, never merely from the presence of a query param.
export async function recoverChangeRequestEditContext({ search, job, request }) {
  const explicit = parseChangeRequestEditContext(search);
  const changeRequestId = parseChangeRequestId(search);
  if (explicit || !changeRequestId) return explicit;
  // A supplied but malformed proposal is not a legacy link.
  if (new URLSearchParams(search).has("proposal_id")) {
    throw new Error("invalid_change_request_context");
  }
  const response = await request(`/admin/change-requests/${changeRequestId}/proposals/current`);
  if (response.status === 404) {
    const review = await request(`/admin/change-requests/${changeRequestId}/review`);
    if (!review.ok) throw new Error("change_request_context_unavailable");
    const context = await review.json();
    if (context.job_id !== job.job_id || context.resolved) throw new Error("change_request_job_mismatch");
    return { changeRequestId, proposalId: null };
  }
  if (!response.ok) throw new Error("change_request_context_unavailable");
  const { proposal } = await response.json();
  if (proposal?.job_id !== job.job_id || proposal?.change_request_id !== changeRequestId) {
    throw new Error("change_request_job_mismatch");
  }
  if (!["applied", "partially_applied"].includes(proposal.status)) return { changeRequestId, proposalId: null };
  if (!PROPOSAL_ID.test(proposal.id || "")
    || !Number.isInteger(proposal.applied_revision)
    || proposal.applied_revision < 0
    || proposal.applied_revision > (job.segments_revision || 0)) {
    throw new Error("change_request_revision_unavailable");
  }
  return { changeRequestId, proposalId: proposal.id };
}

export function parseChangeRequestEditContext(search = "") {
  const params = new URLSearchParams(search);
  const rawRequestId = params.get("change_request_id") || "";
  const proposalId = params.get("proposal_id") || "";
  if (!/^\d+$/.test(rawRequestId) || !PROPOSAL_ID.test(proposalId)) return null;
  const changeRequestId = Number(rawRequestId);
  if (!Number.isSafeInteger(changeRequestId) || changeRequestId <= 0) return null;
  return { changeRequestId, proposalId };
}

export function changeRequestAdminPath(context, state = null) {
  if (!context?.changeRequestId) return null;
  const params = new URLSearchParams({
    section: "cambios",
    change_request_id: String(context.changeRequestId),
  });
  if (state === "submitted") params.set("render_submitted", "1");
  if (state === "completed") params.set("render_completed", "1");
  return `/admin?${params.toString()}`;
}

// Shadow Quality Gate visibility. Off unless the build opts in, and the
// returned object is a copy: it cannot approve, publish, or edit a request.
export const QUALITY_GATE_SHADOW_FLAG = "VITE_QUALITY_GATE_SHADOW_VISIBLE";

const QUALITY_GATE_STATES = ["PASS", "WARN", "REVIEW", "NOT_EVALUATED", "ERROR"];
const QUALITY_GATE_RANK = { PASS: 0, WARN: 1, NOT_EVALUATED: 2, REVIEW: 3, ERROR: 4 };
const QUALITY_GATE_LABELS = {
  clipped_or_offscreen_text: "Texto recortado o fuera de cuadro",
  low_local_contrast: "Contraste local bajo",
  text_height_below_floor: "Altura de texto por debajo del piso",
  text_not_visible: "El texto aprobado no aparece en el cuadro",
  reflow_unstable: "La línea se mueve durante su vida",
  appearance_early: "La letra aparece antes del tiempo aprobado",
  appearance_late: "La letra aparece después del tiempo aprobado",
  deterministic_inconclusive: "El detector determinista no alcanza",
  asset_missing: "No hay MP4 renderizado para evaluar",
  no_timeline: "No hay tiempos aprobados para evaluar",
  frame_extract_failed: "No se pudo leer un cuadro del MP4",
  infrastructure_error: "El control no pudo completarse",
  ocr_fallback_unconfigured: "El OCR opcional no está configurado",
  stability_not_sampled: "No hubo cuadros suficientes para la estabilidad",
  text_not_confirmed: "No se confirmó el momento en que aparece la letra",
  timing_not_sampled: "No se muestreó el tiempo de aparición",
  visual_not_sampled: "No se muestreó el cuadro de esta línea",
  ink_mask_unreliable: "La máscara de texto no es confiable",
  invalid_segment: "El segmento aprobado no tiene tiempos válidos",
  flagged_window_without_line: "La ventana marcada no tiene una línea aprobada",
  visual_pass: "El cuadro coincide con la geometría esperada",
  timing_pass: "La letra aparece en el tiempo aprobado",
};

export function qualityGateShadowVisible(env) {
  const source = env || (typeof import.meta !== "undefined" ? import.meta.env : {});
  const raw = String(source?.[QUALITY_GATE_SHADOW_FLAG] || source?.QUALITY_GATE_SHADOW_VISIBLE || "")
    .trim()
    .toLowerCase();
  return raw === "1" || raw === "true" || raw === "yes" || raw === "on";
}

function normalizeGateState(value) {
  const text = String(value || "").trim().toUpperCase();
  return QUALITY_GATE_STATES.includes(text) ? text : "ERROR";
}

function worstGateState(states) {
  return states.reduce((worst, state) => (
    QUALITY_GATE_RANK[state] > QUALITY_GATE_RANK[worst] ? state : worst
  ), "PASS");
}

function gatePayload(source) {
  if (!source || typeof source !== "object") return null;
  if (source.schema === "genly.quality_gate.v1" && (source.state || source.items)) return source;
  return source.quality_gate
    || source.delivery_qc?.quality_gate
    || source.job?.delivery_qc?.quality_gate
    || source.job?.transcription_quality?.quality_gate
    || source.transcription_quality?.quality_gate
    || null;
}

function finiteNumber(value) {
  return Number.isFinite(value) ? value : null;
}

export function readOnlyQualityGateView(source, options = {}) {
  const enabled = options.enabled === undefined
    ? qualityGateShadowVisible(options.env)
    : options.enabled === true;
  if (!enabled) return null;
  const gate = gatePayload(source);
  if (!gate) {
    return {
      readOnly: true,
      shadow: true,
      schema: "genly.quality_gate.v1",
      state: "NOT_EVALUATED",
      reason: "not_in_payload",
      items: [],
      counts: { PASS: 0, WARN: 0, REVIEW: 0, NOT_EVALUATED: 0, ERROR: 0 },
      incrementalCostUsd: 0,
    };
  }
  const items = (Array.isArray(gate.items) ? gate.items : []).map((item) => {
    const reasonCode = String(item?.reasonCode || item?.reason_code || "");
    return {
      readOnly: true,
      state: normalizeGateState(item?.state),
      gate: "C",
      category: item?.category || null,
      reasonCode,
      label: QUALITY_GATE_LABELS[reasonCode] || reasonCode || "Control de calidad",
      startMs: finiteNumber(item?.startMs) ?? finiteNumber(item?.start_ms),
      endMs: finiteNumber(item?.endMs) ?? finiteNumber(item?.end_ms),
      severity: item?.severity || null,
      recommendedAction: item?.recommendedAction || item?.recommended_action || "none",
    };
  });
  const declared = gate.state ? normalizeGateState(gate.state) : "NOT_EVALUATED";
  let state = items.length ? worstGateState(items.map((item) => item.state)) : declared;
  if (QUALITY_GATE_RANK[declared] > QUALITY_GATE_RANK[state]) state = declared;
  if (!items.length && state === "PASS") state = "NOT_EVALUATED";
  const counts = { PASS: 0, WARN: 0, REVIEW: 0, NOT_EVALUATED: 0, ERROR: 0 };
  for (const item of items) counts[item.state] += 1;
  return {
    readOnly: true,
    shadow: true,
    schema: "genly.quality_gate.v1",
    state,
    items,
    counts,
    incrementalCostUsd: Number(gate.incremental_cost_usd ?? gate.incrementalCostUsd ?? 0) || 0,
  };
}
