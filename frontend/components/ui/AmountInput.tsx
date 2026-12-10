"use client";

import { useEffect, useId, useRef, useState } from "react";
import { formatUsd, parseDollarsToCents, parseWholeNumber, spokenUsd } from "@/lib/money";

export interface AmountInputProps {
  id: string;
  /** Visible label, including unit and period, e.g. "Phone, per month". */
  label: string;
  /** Integer cents for money; whole units otherwise. null = nothing entered. */
  value: number | null;
  onChange: (value: number | null) => void;
  kind?: "money" | "number";
  sliderMin: number;
  sliderMax: number;
  step: number;
  /** Validated range for typing. Typing may go beyond the slider range up to max. */
  min?: number;
  max: number;
  /** Suffix for number fields, e.g. "min", "kcal", "g". */
  unit?: string;
  /** Spoken unit for aria-valuetext, e.g. "per month" or "minutes". */
  spokenUnit: string;
  chips?: number[];
  typical?: { value: number; label: string } | null;
  onUseTypical?: () => void;
  hint?: string;
  error?: string | null;
  required?: boolean;
}

const DEBOUNCE_MS = 150;

export function AmountInput({
  id,
  label,
  value,
  onChange,
  kind = "money",
  sliderMin,
  sliderMax,
  step,
  min = 0,
  max,
  unit,
  spokenUnit,
  chips,
  typical,
  onUseTypical,
  hint,
  error,
  required,
}: AmountInputProps) {
  const uid = useId();
  const textId = `${id}-text`;
  const sliderId = `${id}-slider`;
  const hintId = `${uid}-hint`;
  const errorId = `${uid}-error`;
  const rangeId = `${uid}-range`;

  const format = (v: number | null) =>
    v === null ? "" : kind === "money" ? formatUsd(v) : String(v);
  const display = (v: number) =>
    kind === "money" ? formatUsd(v, { whole: true }) : `${v}${unit ? ` ${unit}` : ""}`;
  const spoken = (v: number | null) =>
    v === null
      ? "No amount entered"
      : kind === "money"
        ? spokenUsd(v, spokenUnit)
        : `${v} ${spokenUnit}`;

  const [text, setText] = useState(format(value));
  const [localError, setLocalError] = useState<string | null>(null);
  const editing = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Reflect outside changes (slider, chips, steppers, reloads) unless the user is typing.
  useEffect(() => {
    if (!editing.current) setText(format(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);

  const parse = (raw: string) => (kind === "money" ? parseDollarsToCents(raw) : parseWholeNumber(raw));

  const rangeError = (v: number): string | null => {
    if (v < min) return `Enter at least ${display(min)}.`;
    if (v > max) return `Enter ${display(max)} or less.`;
    return null;
  };

  const commit = (raw: string) => {
    editing.current = false;
    if (timer.current) clearTimeout(timer.current);
    if (raw.trim() === "") {
      setLocalError(required ? "Enter an amount." : null);
      onChange(null);
      setText("");
      return;
    }
    const r = parse(raw);
    if (!r.ok) {
      setLocalError(r.error);
      return;
    }
    const err = rangeError(r.cents);
    if (err) {
      setLocalError(err);
      return;
    }
    setLocalError(null);
    onChange(r.cents);
    setText(format(r.cents));
  };

  const onType = (raw: string) => {
    editing.current = true;
    setText(raw);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const r = parse(raw);
      if (r.ok && rangeError(r.cents) === null) {
        setLocalError(null);
        onChange(r.cents);
      }
    }, DEBOUNCE_MS);
  };

  const setFromControl = (v: number) => {
    const clamped = Math.min(Math.max(v, min), max);
    editing.current = false;
    setLocalError(null);
    onChange(clamped);
    setText(format(clamped));
  };

  const shownError = localError ?? error ?? null;
  const beyond = value !== null && (value > sliderMax || value < sliderMin);
  const sliderValue = Math.min(Math.max(value ?? sliderMin, sliderMin), sliderMax);
  const pct = (v: number) => ((v - sliderMin) / (sliderMax - sliderMin)) * 100;
  const describedBy = [hint || typical ? hintId : null, rangeId, shownError ? errorId : null]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="flex flex-col gap-2" data-amount-input={id}>
      <label htmlFor={textId} className="font-bold">
        {label}
        {required ? <span className="sr-only"> (required)</span> : null}
      </label>
      {hint || typical ? (
        <p id={hintId} className="text-sm text-ink-muted">
          {hint}
          {hint && typical ? " " : null}
          {typical ? `${typical.label}: ${display(typical.value)}.` : null}
        </p>
      ) : null}

      <div className="flex items-center gap-2">
        <button
          type="button"
          className="btn btn-secondary px-0 text-xl"
          aria-label={`Decrease ${label} by ${display(step)}`}
          onClick={() => setFromControl((value ?? sliderMin) - step)}
        >
          <span aria-hidden="true">−</span>
        </button>
        <div className="relative flex-1">
          {kind === "money" ? (
            <span
              aria-hidden="true"
              className="money pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-muted"
            >
              $
            </span>
          ) : null}
          <input
            id={textId}
            type="text"
            inputMode="decimal"
            autoComplete="off"
            className={`field-input money ${kind === "money" ? "has-prefix" : ""}`}
            value={kind === "money" ? text.replace(/^\$/, "") : text}
            aria-invalid={shownError ? true : undefined}
            aria-describedby={describedBy || undefined}
            aria-required={required || undefined}
            onChange={(e) => onType(e.target.value)}
            onBlur={(e) => commit(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                commit((e.target as HTMLInputElement).value);
              }
            }}
          />
        </div>
        {kind === "number" && unit ? <span className="text-ink-muted">{unit}</span> : null}
        <button
          type="button"
          className="btn btn-secondary px-0 text-xl"
          aria-label={`Increase ${label} by ${display(step)}`}
          onClick={() => setFromControl((value ?? sliderMin) + step)}
        >
          <span aria-hidden="true">+</span>
        </button>
      </div>

      <div className="relative">
        <label htmlFor={sliderId} className="sr-only">
          {label} slider
        </label>
        <input
          id={sliderId}
          type="range"
          className="amount-slider"
          min={sliderMin}
          max={sliderMax}
          step={step}
          value={sliderValue}
          aria-valuetext={spoken(value)}
          aria-describedby={rangeId}
          onChange={(e) => setFromControl(Number(e.target.value))}
          onKeyDown={(e) => {
            // ARIA slider pattern: PageUp/PageDown move ten steps (browsers default to 10% of range).
            if (e.key === "PageUp" || e.key === "PageDown") {
              e.preventDefault();
              const dir = e.key === "PageUp" ? 1 : -1;
              const next = Math.min(Math.max(sliderValue + dir * 10 * step, sliderMin), sliderMax);
              setFromControl(next);
            }
          }}
        />
        {typical && typical.value >= sliderMin && typical.value <= sliderMax ? (
          <span
            aria-hidden="true"
            title={typical.label}
            className="pointer-events-none absolute top-1 h-2 w-0.5 bg-ink"
            style={{ left: `calc(${pct(typical.value)}% )` }}
          />
        ) : null}
      </div>
      <div id={rangeId} className="flex justify-between text-sm text-ink-muted tabular">
        <span>
          <span className="sr-only">Slider from </span>
          {display(sliderMin)}
        </span>
        {beyond ? (
          <span className="font-bold text-ink" data-testid="beyond-range">
            Beyond slider range
          </span>
        ) : null}
        <span>
          <span className="sr-only">to </span>
          {display(sliderMax)}
        </span>
      </div>

      {chips?.length || onUseTypical ? (
        <div className="flex flex-wrap gap-2" role="group" aria-label={`Quick picks for ${label}`}>
          {chips?.map((c) => (
            <button
              key={c}
              type="button"
              className="chip money"
              aria-pressed={value === c}
              onClick={() => setFromControl(c)}
            >
              {display(c)}
            </button>
          ))}
          {onUseTypical && typical ? (
            <button type="button" className="chip" onClick={onUseTypical}>
              Use typical estimate
            </button>
          ) : null}
        </div>
      ) : null}

      {shownError ? (
        <p id={errorId} className="field-error">
          <span aria-hidden="true">⚠ </span>
          {shownError}
        </p>
      ) : null}
    </div>
  );
}
