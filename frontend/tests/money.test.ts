import { describe, expect, it } from "vitest";
import { formatUsd, parseDollarsToCents, parseWholeNumber, spokenUsd, weeklyToMonthlyCents } from "@/lib/money";

describe("parseDollarsToCents", () => {
  it.each([
    ["450", 45_000],
    ["$450", 45_000],
    ["450.00", 45_000],
    ["1,250", 125_000],
    ["$1,250.50", 125_050],
    ["0.5", 50],
    [" $ 12.3 ", 1_230],
  ])("parses %s", (raw, cents) => {
    expect(parseDollarsToCents(raw)).toEqual({ ok: true, cents });
  });

  it.each(["", "abc", "12abc", "-5", "1,25", "1.234", "1+1", "4e3", "12,34.5"])("rejects %s", (raw) => {
    expect(parseDollarsToCents(raw).ok).toBe(false);
  });

  it("explains negatives and letters", () => {
    expect(parseDollarsToCents("-5")).toEqual({ ok: false, error: "Amounts can't be negative." });
    expect(parseDollarsToCents("ten")).toMatchObject({ ok: false, error: expect.stringContaining("numbers only") });
  });
});

describe("helpers", () => {
  it("formats", () => {
    expect(formatUsd(123_456)).toBe("$1,234.56");
    expect(formatUsd(-500)).toBe("-$5.00");
    expect(formatUsd(100_000, { whole: true })).toBe("$1,000");
  });
  it("speaks", () => {
    expect(spokenUsd(45_000, "per month")).toBe("450 dollars per month");
    expect(spokenUsd(45_050)).toBe("450 dollars and 50 cents");
  });
  it("converts weekly to monthly like the backend", () => {
    expect(weeklyToMonthlyCents(1_200)).toBe(5_200);
    expect(weeklyToMonthlyCents(5_000)).toBe(21_667);
    expect(weeklyToMonthlyCents(1)).toBe(4);
  });
  it("parses whole numbers", () => {
    expect(parseWholeNumber("30")).toEqual({ ok: true, cents: 30 });
    expect(parseWholeNumber("3.5").ok).toBe(false);
  });
});
