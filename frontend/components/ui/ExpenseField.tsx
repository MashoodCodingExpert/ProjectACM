"use client";

import { useId } from "react";
import type { CostDefault, ExpenseInput } from "@/lib/types";
import { formatUsd, weeklyToMonthlyCents } from "@/lib/money";
import { AmountInput } from "./AmountInput";

export interface ExpenseFieldConfig {
  category: string;
  label: string;
  period: "monthly" | "weekly";
  sliderMax: number;
  step: number;
  chips?: number[];
  help?: string;
}

interface Props {
  config: ExpenseFieldConfig;
  value: ExpenseInput | undefined;
  onChange: (next: ExpenseInput) => void;
  campusDefault?: CostDefault;
  error?: string | null;
}

type Mode = "amount" | "unknown" | "not_applicable";

/**
 * One expense line: "Enter amount", "I don't know" (stored as null) or "Not applicable ($0)".
 * These three states stay distinct all the way to the budget engine.
 */
export function ExpenseField({ config, value, onChange, campusDefault, error }: Props) {
  const uid = useId();
  const periodText = config.period === "weekly" ? "per week" : "per month";
  const mode: Mode =
    value === undefined || value.status === "unknown"
      ? "unknown"
      : value.status === "not_applicable"
        ? "not_applicable"
        : "amount";
  const amount = value?.amount_cents ?? null;

  const setMode = (m: Mode) => {
    if (m === "unknown") onChange({ category: config.category, status: "unknown", period: config.period });
    else if (m === "not_applicable")
      onChange({ category: config.category, status: "not_applicable", period: config.period });
    else
      onChange({
        category: config.category,
        status: "estimated",
        amount_cents: amount ?? null,
        period: config.period,
      });
  };

  const typical =
    campusDefault && config.period === "monthly"
      ? {
          value: campusDefault.typical_cents,
          label: campusDefault.is_fixture ? "Typical for UTD (demo estimate)" : "Typical for UTD",
        }
      : null;

  return (
    <fieldset className="panel flex flex-col gap-3 p-4" data-expense={config.category}>
      <legend className="sr-only">{config.label}</legend>
      <p className="text-lg font-bold" aria-hidden="true">
        {config.label}
      </p>
      <div className="segmented" role="radiogroup" aria-label={`How do you want to enter ${config.label}?`}>
        {(
          [
            ["amount", "Enter amount"],
            ["unknown", "I don't know"],
            ["not_applicable", "Not applicable ($0)"],
          ] as const
        ).map(([m, text]) => (
          <label key={m}>
            <input
              type="radio"
              name={`${uid}-mode`}
              value={m}
              checked={mode === m}
              onChange={() => setMode(m)}
            />
            <span>{text}</span>
          </label>
        ))}
      </div>

      {mode === "amount" ? (
        <>
          <AmountInput
            id={`expense-${config.category}`}
            label={`${config.label}, ${periodText}`}
            value={amount}
            onChange={(v) =>
              onChange({
                category: config.category,
                status: value?.status === "fixed" ? "fixed" : "estimated",
                amount_cents: v,
                period: config.period,
                source: "user",
              })
            }
            sliderMin={0}
            sliderMax={config.sliderMax}
            step={config.step}
            max={2_000_000}
            spokenUnit={periodText}
            chips={config.chips}
            typical={typical}
            onUseTypical={
              typical
                ? () =>
                    onChange({
                      category: config.category,
                      status: "estimated",
                      amount_cents: typical.value,
                      period: config.period,
                      source: "campus_default",
                    })
                : undefined
            }
            hint={config.help}
            error={error}
            required
          />
          <label className="flex min-h-11 items-center gap-3">
            <input
              type="checkbox"
              className="h-6 w-6 accent-[var(--pine)]"
              checked={value?.status === "fixed"}
              onChange={(e) =>
                onChange({
                  category: config.category,
                  status: e.target.checked ? "fixed" : "estimated",
                  amount_cents: amount,
                  period: config.period,
                  source: value?.source ?? "user",
                })
              }
            />
            <span>This is an exact amount (not an estimate)</span>
          </label>
          {value?.source === "campus_default" ? (
            <p className="text-sm text-ink-muted">Using the typical estimate. You can edit it.</p>
          ) : null}
          {config.period === "weekly" && amount !== null ? (
            <p className="text-sm text-ink-muted tabular">
              {formatUsd(amount)}/week is about {formatUsd(weeklyToMonthlyCents(amount))}/month
              (52 weeks ÷ 12 months).
            </p>
          ) : null}
        </>
      ) : null}

      {mode === "unknown" ? (
        <p className="text-sm">
          <span aria-hidden="true">? </span>
          {campusDefault
            ? `Until you know, your budget counts the typical ${
                campusDefault.is_fixture ? "demo" : "UTD"
              } estimate, ${formatUsd(campusDefault.typical_cents, { whole: true })} ${periodText} (range ${formatUsd(
                campusDefault.low_cents,
                { whole: true },
              )}–${formatUsd(campusDefault.high_cents, { whole: true })}). Your plan is marked provisional.`
            : "Not counted yet, so your real costs may be higher. Your plan is marked provisional."}
        </p>
      ) : null}
      {mode === "not_applicable" ? (
        <p className="text-sm">Counted as $0 {periodText}.</p>
      ) : null}
    </fieldset>
  );
}
