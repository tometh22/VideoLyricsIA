import { afterEach, describe, expect, it, vi } from "vitest";
import { initAutoUpdate } from "./autoUpdate";

describe("build detection", () => {
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
  it("does not poll during development", () => {
    const f = vi.spyOn(globalThis,"fetch");
    initAutoUpdate({env:{PROD:false}});
    expect(f).not.toHaveBeenCalled();
  });
  it("polls the build marker independently of the public home", () => {
    vi.useFakeTimers();
    const f = vi.spyOn(globalThis,"fetch").mockResolvedValue({ok:true,json:async()=>({build:"abc"})});
    initAutoUpdate({env:{PROD:true}});
    expect(f).toHaveBeenCalledWith("/build.json",{cache:"no-store"});
  });
});
