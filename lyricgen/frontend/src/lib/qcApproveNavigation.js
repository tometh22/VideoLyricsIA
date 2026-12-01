import { safeReviewReturnPath } from "./reviewerNavigation";

const CAMPAIGN_LIST = /^\/campaigns\/[^/]+$/;

/** Sanitized return path only when the operator opened the video from a campaign list. */
export function campaignListPath(returnTo) {
  const safe = safeReviewReturnPath(returnTo);
  if (!safe) return null;
  try {
    const url = new URL(safe, "https://genly.invalid");
    return CAMPAIGN_LIST.test(url.pathname) ? safe : null;
  } catch {
    return null;
  }
}

export function shouldClaimNextQcVideo(returnTo) {
  return Boolean(campaignListPath(returnTo));
}

/** Filters the campaign list was showing, mapped onto the next-video request. */
export function nextStageReviewQuery(returnTo, jobId) {
  const params = new URLSearchParams({ stage: "final", skip_job_id: jobId });
  let filters = new URLSearchParams();
  try {
    filters = new URL(String(returnTo || ""), "https://genly.invalid").searchParams;
  } catch { /* keep the stage and the job we just left */ }
  const copy = [
    ["q", "search"],
    ["artist", "artist"],
    ["version", "version"],
    ["cls", "cls"],
    ["portal", "portal"],
  ];
  for (const [from, to] of copy) {
    const value = filters.get(from);
    if (value) params.set(to, value);
  }
  return params;
}

/**
 * Where Approve lands.
 * Campaign list → the next claimed video, or back to that same list.
 * Change request, review queue, or any other return_to → that return path.
 * No origin → the campaign QC list, focused on the video just approved.
 */
export function qcApproveDestination({ campaignId, jobId, returnTo, next }) {
  const listReturn = campaignListPath(returnTo);
  if (listReturn) {
    if (next?.job_id) {
      const path = next.open_path || `/videos/${next.job_id}`;
      const joiner = path.includes("?") ? "&" : "?";
      return `${path}${joiner}return_to=${encodeURIComponent(listReturn)}`;
    }
    return listReturn;
  }
  const safe = safeReviewReturnPath(returnTo);
  if (safe) return safe;
  if (campaignId && jobId) {
    return `/campaigns/${encodeURIComponent(campaignId)}?view=qc&focus=${encodeURIComponent(jobId)}`;
  }
  return null;
}
