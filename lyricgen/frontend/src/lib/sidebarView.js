import { safeReviewReturnPath } from "./reviewerNavigation";

/** True when this video URL was opened from a campaign list, before /status returns. */
export function openedFromCampaignList(search) {
  const value = safeReviewReturnPath(new URLSearchParams(search || "").get("return_to"));
  if (!value) return false;
  try {
    return /^\/campaigns\/[^/]+$/.test(new URL(value, "https://genly.invalid").pathname);
  } catch {
    return false;
  }
}

export function sidebarActiveView(pathname, { campaignVideo = false } = {}) {
  if (pathname.startsWith("/review/")) return "review_queue";
  if (pathname === "/new" || pathname === "/review" || pathname === "/generating") return "new";
  if (pathname === "/videos") return "history";
  if (pathname.startsWith("/videos/")) return campaignVideo ? "campaigns" : "history";
  if (pathname === "/admin/cola") return "review_queue";
  if (pathname.startsWith("/campaigns")) return "campaigns";
  if (pathname === "/team") return "team";
  if (pathname === "/my-tasks") return "my_tasks";
  if (pathname === "/account") return "settings";
  if (pathname === "/admin") return "admin";
  return "dashboard";
}
