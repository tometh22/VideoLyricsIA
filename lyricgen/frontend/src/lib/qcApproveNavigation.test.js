import { describe, expect, it } from "vitest";
import {
  campaignListPath, nextStageReviewQuery, qcApproveDestination, shouldClaimNextQcVideo,
} from "./qcApproveNavigation";

const LIST = "/campaigns/c1?view=qc&portal=changes&version=studio&cls=standard&q=garcia&artist=charly&focus=jobabc123456";
const CHANGES = "/admin?section=cambios&change_request_id=7";
const QUEUE = "/admin/cola?scope=pending";

describe("QC approve navigation by origin", () => {
  it("advances only from the campaign list and keeps the list filters", () => {
    expect(shouldClaimNextQcVideo(LIST)).toBe(true);
    expect(campaignListPath(LIST)).toBe(LIST);
    const query = nextStageReviewQuery(LIST, "jobabc123456");
    expect(query.get("stage")).toBe("final");
    expect(query.get("skip_job_id")).toBe("jobabc123456");
    expect(query.get("search")).toBe("garcia");
    expect(query.get("artist")).toBe("charly");
    expect(query.get("version")).toBe("studio");
    expect(query.get("cls")).toBe("standard");
    expect(query.get("portal")).toBe("changes");
    expect(qcApproveDestination({
      campaignId: "c1", jobId: "jobabc123456", returnTo: LIST,
      next: { job_id: "nextjob123456", open_path: "/videos/nextjob123456" },
    })).toBe(`/videos/nextjob123456?return_to=${encodeURIComponent(LIST)}`);
  });

  it("returns to the same campaign list when there is no later video", () => {
    expect(qcApproveDestination({
      campaignId: "c1", jobId: "jobabc123456", returnTo: LIST, next: { job_id: null, empty: true },
    })).toBe(LIST);
  });

  it("goes back to the change request and does not claim another video", () => {
    expect(shouldClaimNextQcVideo(CHANGES)).toBe(false);
    expect(nextStageReviewQuery(CHANGES, "jobabc123456").get("portal")).toBeNull();
    expect(qcApproveDestination({
      campaignId: "c1", jobId: "jobabc123456", returnTo: CHANGES, next: { job_id: "nextjob123456" },
    })).toBe(CHANGES);
  });

  it("goes back to the review queue when that queue supplied return_to", () => {
    expect(shouldClaimNextQcVideo(QUEUE)).toBe(false);
    expect(qcApproveDestination({
      campaignId: "c1", jobId: "jobabc123456", returnTo: QUEUE, next: { job_id: "nextjob123456" },
    })).toBe(QUEUE);
  });

  it("opens the campaign QC list on the approved video when there is no origin", () => {
    expect(shouldClaimNextQcVideo(null)).toBe(false);
    expect(shouldClaimNextQcVideo("https://evil.test/campaigns/c1")).toBe(false);
    expect(qcApproveDestination({
      campaignId: "c1", jobId: "jobabc123456", returnTo: null, next: { job_id: "nextjob123456" },
    })).toBe("/campaigns/c1?view=qc&focus=jobabc123456");
  });
});
