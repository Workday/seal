import { describe, test, expect, vi, beforeEach, afterEach } from "vitest";
import axios from "axios";
import { fetchEvaluation } from "./EvalStudioSlice";

// ADR-028 Phase 1 §4 — verify that fetchEvaluation routes the lifecycle_phase
// toggle value into a ?phase= query string (and omits it for "all"/undefined).

describe("fetchEvaluation — lifecycle_phase routing", () => {
  let getSpy;

  beforeEach(() => {
    getSpy = vi.spyOn(axios, "get").mockResolvedValue({ data: { data: [] } });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("no argument → bare list endpoint (backwards compatible)", async () => {
    await fetchEvaluation()(() => {}, () => {}, undefined);
    expect(getSpy).toHaveBeenCalledTimes(1);
    const [url] = getSpy.mock.calls[0];
    expect(url).toMatch(/\/evaluation\/get_evaluation_list$/);
    expect(url).not.toContain("phase=");
  });

  test("phase='all' → bare endpoint (explicit escape hatch, no filter)", async () => {
    await fetchEvaluation("all")(() => {}, () => {}, undefined);
    const [url] = getSpy.mock.calls[0];
    expect(url).not.toContain("phase=");
  });

  test("phase='development' → ?phase=development", async () => {
    await fetchEvaluation("development")(() => {}, () => {}, undefined);
    const [url] = getSpy.mock.calls[0];
    expect(url).toContain("phase=development");
  });

  test("phase='production' → ?phase=production", async () => {
    await fetchEvaluation("production")(() => {}, () => {}, undefined);
    const [url] = getSpy.mock.calls[0];
    expect(url).toContain("phase=production");
  });

  test("URL-encodes the phase value", async () => {
    await fetchEvaluation("with space")(() => {}, () => {}, undefined);
    const [url] = getSpy.mock.calls[0];
    expect(url).toContain("phase=with%20space");
  });
});
