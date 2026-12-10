"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ApiError } from "@/lib/api";
import { formatUsd } from "@/lib/money";
import type { AlternativesOut, PlannedMeal } from "@/lib/types";

export function changeText(cents: number | null): string {
  if (cents === null) return "";
  if (cents === 0) return "No change to checkout";
  return `${cents > 0 ? "+" : "−"}${formatUsd(Math.abs(cents))} per week`;
}

/**
 * "Replace this meal": a modal panel listing valid alternatives with their checkout change.
 * Native <dialog> traps focus and closes with Escape; focus returns to the Replace button.
 */
export function ReplaceMealDialog({
  meal,
  day,
  load,
  onConfirm,
  onClose,
}: {
  meal: PlannedMeal | null;
  day: number;
  load: (day: number, slot: number) => Promise<AlternativesOut>;
  onConfirm: (recipeId: string, change: number | null) => Promise<void>;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const uid = useId();
  const [data, setData] = useState<AlternativesOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [choice, setChoice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (meal && !d.open) d.showModal();
    if (!meal && d.open) d.close();
  }, [meal]);

  useEffect(() => {
    if (!meal) return;
    let live = true;
    load(day, meal.slot)
      .then((r) => {
        if (!live) return;
        setData(r);
        setChoice(r.items.find((i) => i.available)?.recipe_id ?? null);
      })
      .catch((e: unknown) => {
        if (live) setError(e instanceof ApiError ? e.body.message : "We couldn't load other meals. Try again.");
      });
    return () => {
      live = false;
      setData(null);
      setError(null);
      setChoice(null);
    };
  }, [meal, day, load]);

  const usable = data?.items.filter((i) => i.available) ?? [];
  const blocked = data?.items.filter((i) => !i.available) ?? [];
  const picked = usable.find((i) => i.recipe_id === choice) ?? null;

  const confirm = async () => {
    if (!picked) return;
    setBusy(true);
    try {
      await onConfirm(picked.recipe_id, picked.change_cents);
    } catch (e) {
      setError(e instanceof ApiError ? e.body.message : "We couldn't replace the meal. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${uid}-h`}
      className="panel m-auto w-[min(36rem,calc(100vw-2rem))] max-h-[calc(100vh-2rem)] overflow-y-auto p-5 text-ink backdrop:bg-black/50"
      onClose={onClose}
    >
      {meal ? (
        <div className="flex flex-col gap-4">
          <h2 id={`${uid}-h`} className="text-xl font-bold">
            Replace day {day} {meal.slot_name.toLowerCase()}
          </h2>
          <p>
            Now: <strong>{meal.recipe_name}</strong>. Your other meals stay the same; the shopping list is
            recalculated for the cheapest whole packs.
          </p>
          {error ? (
            <p role="alert" className="field-error">
              <span aria-hidden="true">⚠ </span>
              {error}
            </p>
          ) : null}
          {!data && !error ? (
            <p aria-busy="true" className="text-ink-muted">
              Checking which meals fit your rules…
            </p>
          ) : null}
          {data && usable.length === 0 ? (
            <p>No other recipe fits this meal with your rules and daily targets.</p>
          ) : null}
          {usable.length ? (
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-1 font-bold">Choose a meal</legend>
              {usable.map((a) => (
                <label
                  key={a.recipe_id}
                  className="flex min-h-11 cursor-pointer items-start gap-3 rounded-[var(--radius-control)] border border-mist p-2"
                >
                  <input
                    type="radio"
                    name={`${uid}-alt`}
                    className="mt-1 size-5 shrink-0"
                    checked={choice === a.recipe_id}
                    onChange={() => setChoice(a.recipe_id)}
                  />
                  <span className="flex min-w-0 flex-col">
                    <span className="font-bold [overflow-wrap:anywhere]">{a.name}</span>
                    <span className="money text-sm">
                      {a.prep_minutes} min · {a.kcal} kcal · {a.protein_g} g protein
                    </span>
                    <span className="money text-sm font-bold">{changeText(a.change_cents)}</span>
                  </span>
                </label>
              ))}
            </fieldset>
          ) : null}
          {blocked.length ? (
            <details className="text-sm">
              <summary className="inline-flex min-h-11 cursor-pointer items-center underline underline-offset-4">
                {blocked.length} {blocked.length === 1 ? "recipe doesn't" : "recipes don't"} fit here, and why
              </summary>
              <ul className="list-disc pl-5">
                {blocked.map((b) => (
                  <li key={b.recipe_id}>
                    {b.name}: {b.reason}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          {picked && data ? (
            <p className="money" role="status">
              New checkout: {formatUsd(picked.checkout_cents ?? 0)} per week (
              {changeText(picked.change_cents).toLowerCase()}). Estimate. Verify at checkout.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!picked || busy}
              onClick={() => void confirm()}
            >
              Replace this meal
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => ref.current?.close()}>
              Keep the current meal
            </button>
          </div>
        </div>
      ) : null}
    </dialog>
  );
}
