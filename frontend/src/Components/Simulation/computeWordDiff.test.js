import { describe, test, expect } from "vitest";
import computeWordDiff from "./computeWordDiff";

describe("computeWordDiff", () => {
  test("returns empty arrays when both inputs are null", () => {
    const result = computeWordDiff(null, null);
    expect(result).toEqual({ wordsA: [], wordsB: [] });
  });

  test("returns empty arrays when both inputs are empty strings", () => {
    const result = computeWordDiff("", "");
    expect(result).toEqual({ wordsA: [], wordsB: [] });
  });

  test("returns empty arrays when textA is null", () => {
    const result = computeWordDiff(null, "hello");
    expect(result).toEqual({ wordsA: [], wordsB: [] });
  });

  test("returns empty arrays when textB is null", () => {
    const result = computeWordDiff("hello", null);
    expect(result).toEqual({ wordsA: [], wordsB: [] });
  });

  test("identical strings → all words tagged common", () => {
    const result = computeWordDiff("the quick brown fox", "the quick brown fox");
    const statusesA = result.wordsA.map((w) => w.status);
    const statusesB = result.wordsB.map((w) => w.status);
    expect(statusesA.every((s) => s === "common")).toBe(true);
    expect(statusesB.every((s) => s === "common")).toBe(true);
  });

  test("completely different strings → all only_a and only_b", () => {
    const result = computeWordDiff("alpha", "beta");
    expect(result.wordsA).toEqual([{ word: "alpha", status: "only_a", tokenKey: "a-0" }]);
    expect(result.wordsB).toEqual([{ word: "beta", status: "only_b", tokenKey: "b-0" }]);
  });

  test("partial overlap preserves common words and marks differences", () => {
    const result = computeWordDiff("the quick brown fox", "the slow brown dog");
    // "the" and "brown" are common in both
    const commonA = result.wordsA.filter((w) => w.status === "common").map((w) => w.word.trim()).filter(Boolean);
    const commonB = result.wordsB.filter((w) => w.status === "common").map((w) => w.word.trim()).filter(Boolean);
    expect(commonA).toContain("the");
    expect(commonA).toContain("brown");
    expect(commonB).toContain("the");
    expect(commonB).toContain("brown");

    // "quick" and "fox" only in A
    const onlyA = result.wordsA.filter((w) => w.status === "only_a").map((w) => w.word.trim()).filter(Boolean);
    expect(onlyA).toContain("quick");
    expect(onlyA).toContain("fox");

    // "slow" and "dog" only in B
    const onlyB = result.wordsB.filter((w) => w.status === "only_b").map((w) => w.word.trim()).filter(Boolean);
    expect(onlyB).toContain("slow");
    expect(onlyB).toContain("dog");
  });

  test("preserves whitespace tokens between words", () => {
    const result = computeWordDiff("a b", "a b");
    // Split on /(\s+)/ produces ["a", " ", "b"]
    expect(result.wordsA.length).toBe(3);
    expect(result.wordsA[1].word).toBe(" ");
    expect(result.wordsA[1].status).toBe("common");
  });

  test("single word each — different", () => {
    const result = computeWordDiff("hello", "world");
    expect(result.wordsA).toEqual([{ word: "hello", status: "only_a", tokenKey: "a-0" }]);
    expect(result.wordsB).toEqual([{ word: "world", status: "only_b", tokenKey: "b-0" }]);
  });

  test("single word each — same", () => {
    const result = computeWordDiff("hello", "hello");
    expect(result.wordsA).toEqual([{ word: "hello", status: "common", tokenKey: "a-0" }]);
    expect(result.wordsB).toEqual([{ word: "hello", status: "common", tokenKey: "b-0" }]);
  });

  test("multi-line text with newlines", () => {
    const result = computeWordDiff("line one\nline two", "line one\nline three");
    const commonA = result.wordsA.filter((w) => w.status === "common").map((w) => w.word);
    // "line", whitespace, "one", newline, "line" should all be common
    expect(commonA.join("")).toContain("line");
    expect(commonA.join("")).toContain("one");

    const onlyA = result.wordsA.filter((w) => w.status === "only_a").map((w) => w.word.trim()).filter(Boolean);
    expect(onlyA).toContain("two");

    const onlyB = result.wordsB.filter((w) => w.status === "only_b").map((w) => w.word.trim()).filter(Boolean);
    expect(onlyB).toContain("three");
  });

  test("words added at the end", () => {
    const result = computeWordDiff("a b", "a b c d");
    const commonA = result.wordsA.filter((w) => w.status === "common").map((w) => w.word.trim()).filter(Boolean);
    expect(commonA).toEqual(["a", "b"]);

    const onlyB = result.wordsB.filter((w) => w.status === "only_b").map((w) => w.word.trim()).filter(Boolean);
    expect(onlyB).toContain("c");
    expect(onlyB).toContain("d");
  });

  test("words removed from the start", () => {
    const result = computeWordDiff("x y a b", "a b");
    const onlyA = result.wordsA.filter((w) => w.status === "only_a").map((w) => w.word.trim()).filter(Boolean);
    expect(onlyA).toContain("x");
    expect(onlyA).toContain("y");

    const commonB = result.wordsB.filter((w) => w.status === "common").map((w) => w.word.trim()).filter(Boolean);
    expect(commonB).toEqual(["a", "b"]);
  });
});
