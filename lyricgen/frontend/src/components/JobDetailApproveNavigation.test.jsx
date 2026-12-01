import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { AlertProvider } from "./AlertProvider";
import JobDetail from "./JobDetail";

vi.mock("../i18n", () => ({
  useI18n: () => ({ t: (key) => key }),
}));

vi.mock("../mediaUrl", () => ({
  getDownloadUrl: vi.fn(),
  useMediaUrl: vi.fn(() => null),
}));

vi.mock("./OnboardingTour", () => ({
  JobDetailTour: () => null,
}));

const JOB_ID = "jobabc123456";
const CAMPAIGN_ID = "camp12345678";
const LIST = `/campaigns/${CAMPAIGN_ID}?view=qc&portal=changes&version=studio&cls=standard&q=garcia&artist=charly&focus=${JOB_ID}`;
const CHANGES = "/admin?section=cambios&change_request_id=7";
const QUEUE = "/admin/cola?scope=pending";

const job = {
  job_id: JOB_ID,
  campaign_id: CAMPAIGN_ID,
  filename: "tema.wav",
  song_title: "Tema",
  artist: "Artista",
  status: "pending_review",
  progress: 100,
  delivery_profile: "youtube",
  files: { video_url: `/download/${JOB_ID}/video` },
  s3_keys: { video: "tenant/job/lyric_video.mp4" },
};

function json(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

function LocationEcho() {
  const location = useLocation();
  return <p data-testid="location">{`${location.pathname}${location.search}`}</p>;
}

function mount(entry, { releaseOk = true, next = { job_id: "nextjob123456", open_path: "/videos/nextjob123456" } } = {}) {
  const calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url, options = {}) => {
    const path = String(url);
    const method = options.method || "GET";
    calls.push({ path, method });
    if (path.includes(`/approve/${JOB_ID}`)) return json(200, {});
    if (path.includes(`/status/${JOB_ID}`)) return json(200, { ...job, status: "done" });
    if (path.includes(`/editor/${JOB_ID}/lock`) && method === "DELETE") return json(releaseOk ? 200 : 409, {});
    if (path.includes("/review-queue/next")) return json(200, next);
    return json(200, {});
  }));
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AlertProvider>
        <LocationEcho />
        <Routes>
          <Route path="/videos/:id" element={<JobDetail job={job} onBack={vi.fn()} onJobUpdate={vi.fn()} />} />
          <Route path="*" element={null} />
        </Routes>
      </AlertProvider>
    </MemoryRouter>,
  );
  return calls;
}

function claimed(calls) {
  return calls.filter((call) => call.path.includes("/review-queue/next"));
}

describe("JobDetail approve navigation by origin", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("claims the next filtered video only when opened from the campaign list", async () => {
    const calls = mount(`/videos/${JOB_ID}?return_to=${encodeURIComponent(LIST)}`);
    fireEvent.click(screen.getByRole("button", { name: "review.approve" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(
      `/videos/nextjob123456?return_to=${encodeURIComponent(LIST)}`,
    ));
    const next = claimed(calls);
    expect(next).toHaveLength(1);
    const url = new URL(next[0].path, "https://genly.invalid");
    expect(url.searchParams.get("stage")).toBe("final");
    expect(url.searchParams.get("skip_job_id")).toBe(JOB_ID);
    expect(url.searchParams.get("portal")).toBe("changes");
    expect(url.searchParams.get("version")).toBe("studio");
    expect(url.searchParams.get("cls")).toBe("standard");
    expect(url.searchParams.get("search")).toBe("garcia");
    expect(url.searchParams.get("artist")).toBe("charly");
  });

  it("returns to the change request without claiming another video", async () => {
    const calls = mount(`/videos/${JOB_ID}?return_to=${encodeURIComponent(CHANGES)}`);
    fireEvent.click(screen.getByRole("button", { name: "review.approve" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(CHANGES));
    expect(claimed(calls)).toHaveLength(0);
  });

  it("returns to the review queue without claiming another video", async () => {
    const calls = mount(`/videos/${JOB_ID}?return_to=${encodeURIComponent(QUEUE)}`);
    fireEvent.click(screen.getByRole("button", { name: "review.approve" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(QUEUE));
    expect(claimed(calls)).toHaveLength(0);
  });

  it("opens campaign QC focused on the approved video when there is no origin", async () => {
    const calls = mount(`/videos/${JOB_ID}`);
    fireEvent.click(screen.getByRole("button", { name: "review.approve" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(
      `/campaigns/${CAMPAIGN_ID}?view=qc&focus=${JOB_ID}`,
    ));
    expect(claimed(calls)).toHaveLength(0);
  });

  it("does not claim the next video when the editor lock cannot be released", async () => {
    const calls = mount(`/videos/${JOB_ID}?return_to=${encodeURIComponent(LIST)}`, { releaseOk: false });
    fireEvent.click(screen.getByRole("button", { name: "review.approve" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(LIST));
    expect(claimed(calls)).toHaveLength(0);
  });
});
