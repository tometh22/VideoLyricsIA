import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import LyricsEditor from "./LyricsEditor";

vi.mock("../i18n", () => ({ useI18n: () => ({ t: (_key, fallback) => fallback }) }));
vi.mock("./OnboardingTour", () => ({ EditorTour: () => null }));
const toastSpy = vi.fn();
vi.mock("./ToastProvider", () => ({
  useToast: () => ({ toast: toastSpy, dismiss: vi.fn() }),
  ToastProvider: ({ children }) => children,
}));

const JOB = "job-review-scope";
const USER = { id: 7, username: "operator", tenant_id: "team-a", features: { editor_v2: true } };
const SEGMENTS = [{ _id: "line-1", segment_id: "line-1", start: 0, end: 1, text: "verso pendiente" }];
const REVIEW = {
  mode: "enforce",
  require_agreeing: true,
  items: [{
    id: "wording-1",
    required: true,
    kind: "wording",
    occurrences: [{
      line_segment_id: "line-1",
      start: 0,
      end: 1,
      fix: { type: "replace", find: "verso", replacement: "coro" },
    }],
  }],
};

function reply(body, status = 200) {
  return { ok: status >= 200 && status < 300, status, clone: () => ({ json: async () => body }) };
}

function editorRequest() {
  return vi.fn(async (path, options = {}) => {
    if (path === `/editor/${JOB}` && !options.method) {
      return reply({
        job_id: JOB,
        revision: 3,
        segments: SEGMENTS,
        original_segments: SEGMENTS,
        lyric_review: REVIEW,
        lock: { active: true, user: USER },
      });
    }
    if (path.endsWith("/lock/heartbeat")) {
      return reply({ acquired: true, user: USER, expires_at: "2099-01-01T00:00:00Z" });
    }
    if (path.endsWith("/lock") && options.method === "DELETE") return reply({ released: true });
    if (path === `/editor/${JOB}` && options.method === "PATCH") {
      return reply({ revision: 4, version_id: "version-4", saved_at: "2026-12-29T00:00:00Z", applied: true });
    }
    return reply({}, 404);
  });
}

function renderEditor(props = {}) {
  const onApprove = props.onApprove || vi.fn(async () => ({ ok: true }));
  render(<LyricsEditor
    segments={SEGMENTS}
    filename="song.wav"
    user={USER}
    transcribeJobId={JOB}
    storeKey={`${JOB}-${Math.random()}`}
    editorRequest={editorRequest()}
    onPersistSegments={vi.fn(async () => ({ ok: true, revision: 3 }))}
    onApprove={onApprove}
    onBack={vi.fn()}
    submitLabel="Aprobar cambios y generar video"
    {...props}
  />);
  return onApprove;
}

afterEach(() => {
  cleanup();
  toastSpy.mockClear();
});

describe("LyricsEditor — el guard de revisión sigue el alcance del edit", () => {
  it("no bloquea un edit de tipografía, metadata o fondo", async () => {
    const onApprove = renderEditor({ lyricReviewScope: "none" });
    const approve = await screen.findByRole("button", { name: /Aprobar cambios y generar video/i });
    await waitFor(() => expect(approve).toBeEnabled());
    fireEvent.click(approve);
    await waitFor(() => expect(onApprove).toHaveBeenCalled());
    expect(toastSpy).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining("revisión rápida"),
    }));
  });

  it("un pedido de cambio no exige decidir puntos que no son letra faltante", async () => {
    const onApprove = renderEditor({ lyricReviewScope: "missing_only" });
    const approve = await screen.findByRole("button", { name: /Aprobar cambios y generar video/i });
    await waitFor(() => expect(approve).toBeEnabled());
    fireEvent.click(approve);
    await waitFor(() => expect(onApprove).toHaveBeenCalled());
  });

  it("la aprobación de letra sigue exigiendo cada punto obligatorio", async () => {
    const onApprove = renderEditor({ lyricReviewScope: "full" });
    const approve = await screen.findByRole("button", { name: /Aprobar cambios y generar video/i });
    await waitFor(() => expect(approve).toBeEnabled());
    fireEvent.click(approve);
    await waitFor(() => expect(toastSpy).toHaveBeenCalledWith(expect.objectContaining({
      tone: "error",
      message: expect.stringContaining("revisión rápida"),
    })));
    expect(onApprove).not.toHaveBeenCalled();
  });
});
