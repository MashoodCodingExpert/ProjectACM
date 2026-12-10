"use client";

import type { BudgetResult } from "@/lib/types";
import { formatUsd } from "@/lib/money";

const SEG_VAR: Record<string, string> = {
  housing: "var(--seg-housing)",
  food: "var(--seg-food)",
  transport: "var(--seg-transport)",
  utilities: "var(--seg-utilities)",
  phone: "var(--seg-phone)",
  other: "var(--seg-other)",
  savings: "var(--seg-savings)",
  remaining: "var(--seg-remaining)",
};

const FILL_TEXT = { fixed: "exact", estimated: "estimate", unknown: "unknown" } as const;

/**
 * The live Budget Bar. Every segment is labeled in text (never color alone), estimated segments
 * are hatched, unknown ones dashed, and an overspend extends past the budget line in Tomato.
 * The list under the bar is the text equivalent of the chart.
 */
/** Names the costs inside a segment that holds more than one ("Laundry, Leisure"). */
function partsOf(result: BudgetResult, key: string): string | null {
  const parts = result.lines.filter((l) => l.group === key && (l.counted_cents ?? 0) > 0);
  return parts.length > 1 ? parts.map((l) => l.label).join(", ") : null;
}

export function BudgetBar({ result, compact = false }: { result: BudgetResult | null; compact?: boolean }) {
  if (!result) {
    return (
      <div className="flex flex-col gap-3" aria-busy="true">
        <div className="h-10 rounded-[var(--radius-control)] bg-mist" />
        <p className="text-sm text-ink-muted">Enter your monthly budget to see where it goes.</p>
      </div>
    );
  }

  const budget = result.monthly_budget_cents;
  const over = result.over_budget_cents;
  const scale = budget + over;
  const pct = (c: number) => `${(c / scale) * 100}%`;
  const visible = result.segments.filter((s) => s.cents > 0);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-baseline justify-between gap-2">
        <p className="text-sm text-ink-muted">Monthly budget</p>
        <p className="money text-xl font-bold">{formatUsd(budget)}</p>
      </div>

      <div
        className="relative flex h-10 w-full overflow-hidden rounded-[var(--radius-control)] border-2 border-line bg-mist"
        aria-hidden="true"
        data-testid="budget-bar"
      >
        {visible.map((s) => (
          <div
            key={s.key}
            className={`seg ${s.fill === "estimated" ? "seg-estimated" : ""}`}
            style={{ width: pct(s.cents), background: SEG_VAR[s.key] }}
            title={`${s.label}: ${formatUsd(s.cents)}`}
          />
        ))}
        {over > 0 ? (
          <div className="seg overflow-seg" style={{ width: pct(over) }} title="Over budget" />
        ) : null}
        {over > 0 ? (
          <div
            className="absolute top-0 h-full w-1 bg-ink"
            style={{ left: `calc(${(budget / scale) * 100}% - 2px)` }}
          />
        ) : null}
      </div>

      {over > 0 ? (
        <p className="field-error money">
          <span aria-hidden="true">▲ </span>Over budget by {formatUsd(over)}
        </p>
      ) : null}

      {!compact ? (
        <ul className="grid grid-cols-1 gap-1 text-sm" aria-label="Budget breakdown">
          {result.segments.map((s) => (
            <li key={s.key} className="flex items-center gap-2">
              <span
                className={`swatch ${s.fill === "unknown" ? "swatch-unknown" : ""} ${
                  s.fill === "estimated" ? "seg-estimated" : ""
                }`}
                style={{ background: SEG_VAR[s.key] }}
                aria-hidden="true"
              />
              <span className="flex-1">
                {s.label}
                {s.key !== "savings" && s.key !== "remaining" && s.cents > 0 ? (
                  <span className="text-ink-muted"> ({FILL_TEXT[s.fill]})</span>
                ) : null}
                {s.has_unknown ? <span className="text-ink-muted"> · some unknown</span> : null}
                {partsOf(result, s.key) ? (
                  <span className="block text-xs text-ink-muted">{partsOf(result, s.key)}</span>
                ) : null}
              </span>
              <span className="money font-bold">{formatUsd(s.cents)}</span>
            </li>
          ))}
        </ul>
      ) : null}

      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 border-t border-mist pt-3">
        <dt>Spending</dt>
        <dd className="money text-right font-bold">{formatUsd(result.expense_total_cents)}</dd>
        <dt>Savings target</dt>
        <dd className="money text-right">
          {result.savings_target_cents === null ? "None set" : formatUsd(result.savings_target_cents)}
        </dd>
        <dt>{result.after_savings_cents >= 0 ? "Left after savings" : "Short after savings"}</dt>
        <dd
          className={`money text-right font-bold ${result.after_savings_cents < 0 ? "text-tomato" : ""}`}
        >
          {formatUsd(result.after_savings_cents)}
        </dd>
      </dl>

      {result.provisional ? (
        <p className="rounded-[var(--radius-control)] border-2 border-dashed border-line p-2 text-sm">
          <strong>Provisional:</strong> some costs unknown.
        </p>
      ) : null}
    </div>
  );
}

/** One sentence for the polite live region. */
export function budgetSummarySentence(r: BudgetResult): string {
  if (r.status === "over_budget") return `Over budget by ${formatUsd(r.over_budget_cents)}.`;
  if (r.status === "savings_missed")
    return `Spending ${formatUsd(r.expense_total_cents)}. Savings target missed by ${formatUsd(
      r.savings_gap_cents,
    )}.`;
  return `Spending ${formatUsd(r.expense_total_cents)}. ${formatUsd(r.after_savings_cents)} left after savings.`;
}
