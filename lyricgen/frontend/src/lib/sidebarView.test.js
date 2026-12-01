import { describe, expect, it } from "vitest";
import { openedFromCampaignList, sidebarActiveView } from "./sidebarView";

describe("sidebar highlight for campaign videos", () => {
  it("keeps Historial on the video list and on videos that are not in a campaign", () => {
    expect(sidebarActiveView("/videos")).toBe("history");
    expect(sidebarActiveView("/videos/jobabc123456")).toBe("history");
    expect(sidebarActiveView("/videos/jobabc123456/edit-lyrics")).toBe("history");
  });

  it("highlights Campañas for a campaign video on every /videos route", () => {
    expect(sidebarActiveView("/videos/jobabc123456", { campaignVideo: true })).toBe("campaigns");
    expect(sidebarActiveView("/videos/jobabc123456/edit-lyrics", { campaignVideo: true })).toBe("campaigns");
    expect(sidebarActiveView("/videos/jobabc123456/variant", { campaignVideo: true })).toBe("campaigns");
    expect(sidebarActiveView("/videos", { campaignVideo: true })).toBe("history");
  });

  it("highlights Campañas immediately when the video was opened from the campaign list", () => {
    const search = `?return_to=${encodeURIComponent("/campaigns/c1?view=qc&portal=changes")}`;
    expect(openedFromCampaignList(search)).toBe(true);
    expect(sidebarActiveView("/videos/jobabc123456", {
      campaignVideo: openedFromCampaignList(search),
    })).toBe("campaigns");
  });

  it("does not treat a change request or the review queue as the campaign list", () => {
    expect(openedFromCampaignList(`?return_to=${encodeURIComponent("/admin?section=cambios&change_request_id=7")}`)).toBe(false);
    expect(openedFromCampaignList(`?return_to=${encodeURIComponent("/admin/cola?scope=pending")}`)).toBe(false);
    expect(openedFromCampaignList("")).toBe(false);
  });
});
