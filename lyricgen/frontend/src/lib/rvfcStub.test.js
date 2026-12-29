import { readFileSync } from "node:fs";
import { join } from "node:path";

const source = readFileSync(join(process.cwd(), "vendor/rvfc-stub/index.js"), "utf8");

function install() {
  (0, eval)(source);
}

function flush(frames) {
  const batch = frames.splice(0, frames.length);
  for (const frame of batch) frame.cb(frame.now);
}

describe("rvfc-stub", () => {
  let frames;

  beforeEach(() => {
    frames = [];
    let seq = 0;
    vi.stubGlobal("requestAnimationFrame", (cb) => {
      const id = ++seq;
      frames.push({ id, cb, now: 1000 + id });
      return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (id) => {
      const index = frames.findIndex((frame) => frame.id === id);
      if (index >= 0) frames.splice(index, 1);
    });
    delete HTMLVideoElement.prototype.requestVideoFrameCallback;
    delete HTMLVideoElement.prototype.cancelVideoFrameCallback;
  });

  afterEach(() => {
    delete HTMLVideoElement.prototype.requestVideoFrameCallback;
    delete HTMLVideoElement.prototype.cancelVideoFrameCallback;
    vi.unstubAllGlobals();
  });

  it("no reemplaza una implementación nativa", () => {
    const native = vi.fn();
    HTMLVideoElement.prototype.requestVideoFrameCallback = native;
    install();
    expect(HTMLVideoElement.prototype.requestVideoFrameCallback).toBe(native);
  });

  it("entrega mediaTime y el tamaño del video en el siguiente frame", () => {
    install();
    const video = {
      currentTime: 1.25,
      paused: true,
      ended: false,
      videoWidth: 1920,
      videoHeight: 1080,
    };
    const callback = vi.fn();
    HTMLVideoElement.prototype.requestVideoFrameCallback.call(video, callback);
    expect(callback).not.toHaveBeenCalled();
    flush(frames);
    expect(callback).toHaveBeenCalledTimes(1);
    const [now, metadata] = callback.mock.calls[0];
    expect(now).toBeGreaterThan(0);
    expect(metadata).toMatchObject({
      mediaTime: 1.25,
      width: 1920,
      height: 1080,
    });
  });

  it("mientras reproduce, espera a que avance el reloj del medio", () => {
    install();
    const video = {
      currentTime: 2,
      paused: false,
      ended: false,
      videoWidth: 1280,
      videoHeight: 720,
    };
    const callback = vi.fn();
    HTMLVideoElement.prototype.requestVideoFrameCallback.call(video, callback);
    flush(frames);
    expect(callback).toHaveBeenCalledTimes(1);

    HTMLVideoElement.prototype.requestVideoFrameCallback.call(video, callback);
    flush(frames);
    expect(callback).toHaveBeenCalledTimes(1);
    expect(frames.length).toBe(1);

    video.currentTime = 2.04;
    flush(frames);
    expect(callback).toHaveBeenCalledTimes(2);
    expect(callback.mock.calls[1][1].mediaTime).toBe(2.04);
  });

  it("jassub vendido importa el reemplazo y no el polyfill GPL", () => {
    const shipped = readFileSync(join(process.cwd(), "vendor/jassub/dist/jassub.js"), "utf8");
    expect(shipped.startsWith("import 'rvfc-stub';")).toBe(true);
    expect(shipped).not.toContain("rvfc-polyfill");
  });

  it("cancelVideoFrameCallback evita el callback", () => {
    install();
    const video = { currentTime: 0, paused: true, ended: false, videoWidth: 1, videoHeight: 1 };
    const callback = vi.fn();
    const ticket = HTMLVideoElement.prototype.requestVideoFrameCallback.call(video, callback);
    HTMLVideoElement.prototype.cancelVideoFrameCallback.call(video, ticket);
    flush(frames);
    expect(callback).not.toHaveBeenCalled();
  });
});
