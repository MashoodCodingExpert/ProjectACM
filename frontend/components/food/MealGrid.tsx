import type { CSSProperties } from "react";
import type { PlannedMeal, RecipeInfo } from "@/lib/types";

const PORTION_TEXT: Record<string, string> = {
  "3/4": "¾ portion",
  "1": "1 portion",
  "5/4": "1¼ portions",
  "3/2": "1½ portions",
};

/** Meal schedule: one column per day on wide screens, stacked on phones. */
export function MealGrid({
  meals,
  days,
  recipes,
  dailyKcal,
  onReplace,
}: {
  meals: PlannedMeal[];
  days: number;
  recipes: Record<string, RecipeInfo>;
  dailyKcal: (number | null)[];
  /** Shows a "Replace" button per meal; the opener receives focus back when the panel closes. */
  onReplace?: (meal: PlannedMeal, opener: HTMLButtonElement) => void;
}) {
  const byDay = Array.from({ length: days }, (_, d) =>
    meals.filter((m) => m.day === d + 1).sort((a, b) => a.slot - b.slot),
  );
  return (
    <section aria-labelledby="meals-h" className="flex flex-col gap-3">
      <h2 id="meals-h" tabIndex={-1} className="text-xl font-bold">
        Your {days}-day meal schedule
      </h2>
      <div className="meal-grid" style={{ "--days": days } as CSSProperties}>
        {byDay.map((list, d) => (
          <section
            key={d}
            aria-labelledby={`day-${d + 1}`}
            className="panel flex min-w-0 flex-col gap-2 p-3"
          >
            <h3 id={`day-${d + 1}`} className="text-lg font-bold">
              Day {d + 1}
              {dailyKcal[d] != null ? (
                <span className="money block text-sm font-normal text-ink-muted">
                  {Math.round(dailyKcal[d] as number).toLocaleString("en-US")}{" "}
                  kcal
                </span>
              ) : null}
            </h3>
            <ol className="flex flex-col gap-2">
              {list.map((m) => {
                const r = recipes[m.recipe_id];
                return (
                  <li
                    key={m.slot}
                    className="flex flex-col gap-0.5 border-t border-mist pt-2"
                  >
                    <span className="text-sm text-ink-muted">
                      {m.slot_name}
                    </span>
                    <span className="font-bold [overflow-wrap:anywhere]">
                      {m.recipe_name}
                    </span>
                    {m.recipe_key.startsWith("ai-") ? (
                      <span className="self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-2 text-sm">
                        AI idea
                      </span>
                    ) : null}
                    <span className="money text-sm">
                      {m.prep_minutes} min · {m.kcal} kcal · {m.protein_g} g
                      protein
                    </span>
                    <span className="text-sm text-ink-muted">
                      {PORTION_TEXT[m.portion] ?? `${m.portion} portions`}
                    </span>
                    <details className="text-sm">
                      <summary className="inline-flex min-h-11 cursor-pointer items-center underline underline-offset-4">
                        Recipe
                        <span className="sr-only">
                          : {m.recipe_name}, day {d + 1}
                        </span>
                      </summary>
                      <ul className="money list-disc pl-5">
                        {m.ingredients.map((i) => (
                          <li key={i.group}>
                            {i.grams} g {i.name ?? i.group}
                          </li>
                        ))}
                      </ul>
                      {r ? (
                        <>
                          <ol className="mt-1 list-decimal pl-5">
                            {r.instructions.map((step) => (
                              <li key={step}>{step}</li>
                            ))}
                          </ol>
                          {r.storage_note ? (
                            <p className="mt-1">Storage: {r.storage_note}</p>
                          ) : null}
                          {!r.approved ? (
                            <p className="mt-1 font-bold">
                              Draft recipe, not yet reviewed by a person.
                            </p>
                          ) : null}
                        </>
                      ) : null}
                    </details>
                    {onReplace ? (
                      <button
                        type="button"
                        className="btn btn-secondary self-start text-sm"
                        onClick={(e) => onReplace(m, e.currentTarget)}
                      >
                        Replace
                        <span className="sr-only">
                          {" "}
                          {m.recipe_name}, day {d + 1}
                        </span>
                      </button>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          </section>
        ))}
      </div>
    </section>
  );
}
