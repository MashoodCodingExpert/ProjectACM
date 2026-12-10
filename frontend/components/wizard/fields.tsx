"use client";

import { useId, type ReactNode } from "react";

/** Radio group with a visible legend; every option is a real radio for keyboard and AT. */
export function RadioGroup<T extends string | number>({
  legend,
  name,
  value,
  options,
  onChange,
  hint,
  error,
  id,
}: {
  legend: string;
  name: string;
  value: T | null;
  options: readonly (readonly [T, string])[];
  onChange: (v: T) => void;
  hint?: string;
  error?: string | null;
  id?: string;
}) {
  const uid = useId();
  return (
    <fieldset
      className="flex flex-col gap-2"
      id={id}
      aria-describedby={[hint ? `${uid}-h` : null, error ? `${uid}-e` : null].filter(Boolean).join(" ") || undefined}
    >
      <legend className="mb-1 font-bold">{legend}</legend>
      {hint ? (
        <p id={`${uid}-h`} className="text-sm text-ink-muted">
          {hint}
        </p>
      ) : null}
      <div className="segmented">
        {options.map(([v, label]) => (
          <label key={String(v)}>
            <input
              type="radio"
              name={name}
              value={String(v)}
              checked={value === v}
              onChange={() => onChange(v)}
            />
            <span>{label}</span>
          </label>
        ))}
      </div>
      {error ? (
        <p id={`${uid}-e`} className="field-error">
          <span aria-hidden="true">⚠ </span>
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}

export function CheckboxGroup<T extends string>({
  legend,
  values,
  options,
  onChange,
  hint,
}: {
  legend: string;
  values: T[];
  options: readonly (readonly [T, string])[];
  onChange: (v: T[]) => void;
  hint?: string;
}) {
  const uid = useId();
  return (
    <fieldset className="flex flex-col gap-2" aria-describedby={hint ? `${uid}-h` : undefined}>
      <legend className="mb-1 font-bold">{legend}</legend>
      {hint ? (
        <p id={`${uid}-h`} className="text-sm text-ink-muted">
          {hint}
        </p>
      ) : null}
      <div className="segmented">
        {options.map(([v, label]) => (
          <label key={v}>
            <input
              type="checkbox"
              checked={values.includes(v)}
              onChange={(e) =>
                onChange(e.target.checked ? [...values, v] : values.filter((x) => x !== v))
              }
            />
            <span>{label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function Checkbox({
  id,
  checked,
  onChange,
  children,
  error,
}: {
  id: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  children: ReactNode;
  error?: string | null;
}) {
  return (
    <div className="flex flex-col gap-1">
      <label className="flex min-h-11 items-start gap-3" htmlFor={id}>
        <input
          id={id}
          type="checkbox"
          className="mt-1 h-6 w-6 flex-none accent-[var(--pine)]"
          checked={checked}
          onChange={(e) => onChange(e.target.checked)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
        />
        <span>{children}</span>
      </label>
      {error ? (
        <p id={`${id}-error`} className="field-error">
          <span aria-hidden="true">⚠ </span>
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** Plain-language explanation behind a button (never hover-only). */
export function Explain({ term, children }: { term: string; children: ReactNode }) {
  return (
    <details className="text-sm">
      <summary className="inline-flex min-h-11 cursor-pointer items-center underline underline-offset-4">
        What does &ldquo;{term}&rdquo; mean?
      </summary>
      <div className="prose-width pt-1">{children}</div>
    </details>
  );
}
