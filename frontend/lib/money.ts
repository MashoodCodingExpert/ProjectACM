/** Money helpers. Values are integer cents; parsing never goes through floating point. */

export type ParseResult = { ok: true; cents: number } | { ok: false; error: string };

const GROUPED = /^\d{1,3}(,\d{3})+(\.\d{1,2})?$/;
const PLAIN = /^\d+(\.\d{1,2})?$/;

/** Parse "450", "$450", "450.00", "1,250", "$1,250.50" into integer cents. No arithmetic. */
export function parseDollarsToCents(raw: string): ParseResult {
  const text = raw.trim().replace(/^\$\s*/, "");
  if (text === "") return { ok: false, error: "Enter an amount." };
  if (text.startsWith("-")) return { ok: false, error: "Amounts can't be negative." };
  if (/[^\d.,]/.test(text)) {
    return { ok: false, error: "Use numbers only, like 450 or 1,250.50." };
  }
  if (!GROUPED.test(text) && !PLAIN.test(text)) {
    return { ok: false, error: "Use a format like 450, 1,250 or 450.50." };
  }
  const [whole, frac = ""] = text.replace(/,/g, "").split(".");
  const cents = Number(whole) * 100 + Number(frac.padEnd(2, "0"));
  if (!Number.isSafeInteger(cents)) return { ok: false, error: "That amount is too large." };
  return { ok: true, cents };
}

/** Parse a whole-number field such as minutes or calories. */
export function parseWholeNumber(raw: string): ParseResult {
  const text = raw.trim().replace(/,/g, "");
  if (text === "") return { ok: false, error: "Enter a number." };
  if (text.startsWith("-")) return { ok: false, error: "This can't be negative." };
  if (!/^\d+$/.test(text)) return { ok: false, error: "Use whole numbers only, like 30." };
  return { ok: true, cents: Number(text) };
}

export function formatUsd(cents: number, opts: { whole?: boolean } = {}): string {
  const sign = cents < 0 ? "-" : "";
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100).toLocaleString("en-US");
  if (opts.whole && abs % 100 === 0) return `${sign}$${dollars}`;
  return `${sign}$${dollars}.${String(abs % 100).padStart(2, "0")}`;
}

/** Human-readable text for screen readers, e.g. "450 dollars per month". */
export function spokenUsd(cents: number, period?: string): string {
  const dollars = Math.floor(cents / 100);
  const rest = cents % 100;
  const base = rest ? `${dollars} dollars and ${rest} cents` : `${dollars} dollars`;
  return period ? `${base} ${period}` : base;
}

/** 52 weeks / 12 months, half-up, matching the backend exactly. */
export function weeklyToMonthlyCents(weekly: number): number {
  return Math.floor((weekly * 52 * 2 + 12) / 24);
}
