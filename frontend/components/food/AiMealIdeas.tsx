"use client";

import { useEffect, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { formatUsd } from "@/lib/money";
import type { AiMealsOut } from "@/lib/types";

/** Ask an AI (Gemini or Claude) for new meal ideas. The app checks each idea and prices it from the catalog. */
export function AiMealIdeas({
  onRebuild,
  disabled,
}: {
  onRebuild: () => void;
  disabled: boolean;
}) {
  const [available, setAvailable] = useState<boolean | null>(null);
  const [provider, setProvider] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AiMealsOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api
      .aiMealsStatus()
      .then((s) => {
        if (!live) return;
        setAvailable(s.available);
        setProvider(s.provider);
      })
      .catch(() => live && setAvailable(false));
    return () => {
      live = false;
    };
  }, []);

  const suggest = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await api.suggestAiMeals());
    } catch (e) {
      setError(
        e instanceof ApiError
          ? e.body.message
          : "Something went wrong. Try again.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="ai-h" className="panel flex flex-col gap-3 p-4">
      <h2 id="ai-h" className="text-xl font-bold">
        New meal ideas
      </h2>
      <p className="prose-width">
        {provider === "claude"
          ? "Claude"
          : provider === "gemini"
            ? "Gemini"
            : "An AI"}{" "}
        suggests new recipes using only groceries we have prices for. We check
        each idea against your food rules, and we work out its cost and
        nutrition from store prices. The AI never sets prices.
      </p>
      {available === false ? (
        <p className="text-sm text-ink-muted">
          AI meal ideas are off. To turn them on, add{" "}
          <code>ANTHROPIC_API_KEY</code> to <code>backend/.env</code> and
          restart the app.
        </p>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy || disabled || available === null}
            onClick={() => void suggest()}
          >
            {busy ? "Asking for ideas…" : "Suggest meals with AI"}
          </button>
          {busy ? (
            <span className="text-sm text-ink-muted">
              This can take up to a minute.
            </span>
          ) : null}
        </div>
      )}
      <div aria-live="polite" className="flex flex-col gap-3">
        {error ? (
          <p role="alert" className="field-error">
            <span aria-hidden="true">⚠ </span>
            {error}
          </p>
        ) : null}
        {result ? (
          result.added.length ? (
            <>
              <p className="font-bold">
                Added {result.added.length} new{" "}
                {result.added.length === 1 ? "idea" : "ideas"} to your recipe
                list.
              </p>
              <ul className="flex flex-col gap-2">
                {result.added.map((m) => (
                  <li key={m.key} className="border-t border-mist pt-2">
                    <span className="font-bold">{m.name}</span>{" "}
                    <span className="text-sm text-ink-muted">
                      (
                      {m.meal_type === "main" ? "lunch or dinner" : "breakfast"}
                      )
                    </span>
                    <span className="money block text-sm">
                      About {formatUsd(m.cost_per_serving_cents)} per serving ·{" "}
                      {m.prep_minutes} min · {m.kcal} kcal · {m.protein_g} g
                      protein
                    </span>
                    <span className="block text-sm text-ink-muted">
                      {m.ingredients
                        .map((i) => `${i.grams} g ${i.name}`)
                        .join(", ")}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="text-sm">
                Cost per serving is the share of groceries one serving uses, at
                catalog prices. Estimate. Verify at checkout. AI ideas are
                drafts that no person has reviewed.
              </p>
              {result.used_in_plans ? (
                <button
                  type="button"
                  className="btn btn-primary self-start"
                  disabled={disabled}
                  onClick={onRebuild}
                >
                  Rebuild my meal plan with these ideas
                </button>
              ) : (
                <p className="text-sm">
                  These ideas are used in plans only after a person reviews
                  them.
                </p>
              )}
            </>
          ) : (
            <p>
              None of the AI&apos;s ideas passed our checks this time. Try
              again.
            </p>
          )
        ) : null}
        {result?.rejected.length ? (
          <details className="text-sm">
            <summary className="inline-flex min-h-11 cursor-pointer items-center underline underline-offset-4">
              {result.rejected.length}{" "}
              {result.rejected.length === 1 ? "idea was" : "ideas were"} left
              out
            </summary>
            <ul className="list-disc pl-5">
              {result.rejected.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </section>
  );
}
