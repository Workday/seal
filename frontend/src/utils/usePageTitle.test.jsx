import React from "react";
import { describe, it, expect, beforeEach } from "vitest";
import { render } from "@testing-library/react";

import usePageTitle from "./usePageTitle";

function TitleSetter({ title }) {
  usePageTitle(title);
  return null;
}

describe("usePageTitle (ADR-028 iter 97)", () => {
  beforeEach(() => {
    document.title = "";
  });

  it("prefixes the provided title with 'SEAL — '", () => {
    render(<TitleSetter title="Ground Truth" />);
    expect(document.title).toBe("SEAL — Ground Truth");
  });

  it("updates the title when the prop changes", () => {
    const { rerender } = render(<TitleSetter title="Evaluation" />);
    expect(document.title).toBe("SEAL — Evaluation");
    rerender(<TitleSetter title="Reports" />);
    expect(document.title).toBe("SEAL — Reports");
  });

  it("falls back to 'SEAL' when title is empty / undefined", () => {
    render(<TitleSetter title="" />);
    expect(document.title).toBe("SEAL");
  });

  it("does not restore the previous title on unmount (documents iter 97 behaviour)", () => {
    document.title = "something else";
    const { unmount } = render(<TitleSetter title="Admin" />);
    expect(document.title).toBe("SEAL — Admin");
    unmount();
    // Intentionally: the hook leaves the title as-is. The next-mounted route's
    // own usePageTitle call will overwrite it.
    expect(document.title).toBe("SEAL — Admin");
  });
});
