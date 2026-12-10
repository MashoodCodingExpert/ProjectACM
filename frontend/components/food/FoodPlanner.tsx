"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { formatUsd, weeklyToMonthlyCents } from "@/lib/money";
import type { FoodPlanOut, PlannedMeal, ProfileOut } from "@/lib/types";
import {
  ReplaceMealDialog,
  changeText,
} from "@/components/plans/ReplaceMealDialog";
import { AmountInput } from "@/components/ui/AmountInput";
import { RadioGroup, Explain } from "@/components/wizard/fields";
import { formatDate } from "@/components/DemoBadge";
import { AiMealIdeas } from "./AiMealIdeas";
import { MealGrid } from "./MealGrid";
import { ReceiptList } from "./ReceiptList";

type Mode = "savings" | "balanced" | "comfort";
const MODES: readonly (readonly [Mode, string])[] = [
  ["savings", "Lowest cost"],
  ["balanced", "Balanced"],
  ["comfort", "More variety, less prep"],
];
const POLL_MS = 1000;
const PROGRESS: Record<string, string> = {
  queued: "Checking prices…",
  running: "Choosing meals and validating totals…",
};
const NUTRIENTS: [string, string, string][] = [
  ["energy_kcal", "Calories", "kcal"],
  ["protein_g", "Protein", "g"],
  ["carbs_g", "Carbs", "g"],
  ["fat_g", "Fat", "g"],
  ["fiber_g", "Fiber", "g"],
  ["sodium_mg", "Sodium", "mg"],
];

/** Poll a plan job until it finishes; returns null if cancelled (page left or rebuilt). */
async function waitForPlan(
  id: string,
  token: { cancelled: boolean },
  onUpdate: (p: FoodPlanOut) => void,
): Promise<FoodPlanOut | null> {
  for (;;) {
    await new Promise((r) => setTimeout(r, POLL_MS));
    if (token.cancelled) return null;
    const p = await api.foodPlan(id);
    if (token.cancelled) return null;
    onUpdate(p);
    if (p.status !== "queued" && p.status !== "running") return p;
  }
}

export function FoodPlanner() {
  const [profile, setProfile] = useState<ProfileOut | null>(null);
  const [plan, setPlan] = useState<FoodPlanOut | null>(null);
  const [state, setState] = useState<"loading" | "empty" | "ready" | "error">(
    "loading",
  );
  const [mode, setMode] = useState<Mode>("balanced");
  const [cap, setCap] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [announce, setAnnounce] = useState("");
  const cancel = useRef<{ cancelled: boolean }>({ cancelled: false });
  const [swap, setSwap] = useState<PlannedMeal | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const planId = plan?.id ?? null;
  const loadAlternatives = useCallback(
    (day: number, slot: number) =>
      api.foodAlternatives(planId as string, day, slot),
    [planId],
  );

  const poll = useCallback((id: string) => {
    cancel.current.cancelled = true;
    const token = { cancelled: false };
    cancel.current = token;
    waitForPlan(id, token, setPlan)
      .then((p) => {
        if (!p) return;
        setBusy(false);
        setAnnounce(
          p.status === "feasible"
            ? `Meal plan ready. Checkout ${formatUsd(p.result?.checkout_cents ?? 0)} per week.`
            : "No meal plan could be built. The reasons are listed.",
        );
      })
      .catch(() => {
        setBusy(false);
        setAnnounce(
          "We lost touch with the server. Reload to check on your plan.",
        );
      });
  }, []);

  useEffect(() => {
    api
      .getProfile()
      .then((p) => {
        setProfile(p);
        return api.latestFoodPlan().then(
          (fp) => {
            setPlan(fp);
            setMode(fp.mode ?? "balanced");
            setCap(fp.weekly_cap_cents);
            if (fp.status === "queued" || fp.status === "running") {
              setBusy(true);
              poll(fp.id); // survives reloads: pick up a plan that is still being built
            }
          },
          (err: unknown) => {
            if (!(err instanceof ApiError && err.status === 404)) throw err;
          },
        );
      })
      .then(() => setState("ready"))
      .catch((err: unknown) => {
        setState(
          err instanceof ApiError && err.status === 404 ? "empty" : "error",
        );
      });
    const token = cancel;
    return () => {
      token.current.cancelled = true;
    };
  }, [poll]);

  const build = async () => {
    setBusy(true);
    setError(null);
    setAnnounce(PROGRESS.queued);
    try {
      const { id } = await api.createFoodPlan({ mode, weekly_cap_cents: cap });
      setPlan((p) => (p ? { ...p, id, status: "queued", result: null } : p));
      poll(id);
    } catch (err) {
      setBusy(false);
      setError(err instanceof ApiError ? err : null);
      setAnnounce(
        err instanceof ApiError
          ? err.body.message
          : "Something went wrong. Try again.",
      );
    }
  };

  const replaceMeal = async (recipeId: string, change: number | null) => {
    if (!plan || !swap) return;
    const { id } = await api.replaceFoodMeal(plan.id, {
      day: swap.day,
      slot: swap.slot,
      selected_recipe_id: recipeId,
    });
    setSwap(null);
    setBusy(true);
    setAnnounce(
      `Replacing the meal. ${changeText(change)}. Updating your shopping list…`,
    );
    setPlan((p) => (p ? { ...p, id, status: "queued", result: null } : p));
    poll(id);
  };

  const closeSwap = () => {
    setSwap(null);
    const el = opener.current;
    if (el?.isConnected) el.focus();
    else
      (
        document.getElementById("meals-h") ?? document.getElementById("prog-h")
      )?.focus();
  };

  const chooseForBudget = async () => {
    if (!plan) return;
    try {
      setPlan(await api.selectFoodPlan(plan.id));
      setAnnounce("This meal plan is now your groceries cost in the budget.");
    } catch (err) {
      setAnnounce(
        err instanceof ApiError
          ? err.body.message
          : "We couldn't save. Try again.",
      );
    }
  };

  if (state === "loading") {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Meals and groceries</h1>
        <p className="text-ink-muted">Loading…</p>
        <div className="h-40 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }
  if (state === "empty" || !profile) {
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-bold">Meals and groceries</h1>
        <p>
          {state === "error"
            ? "Your meal plan is unavailable right now. Check your connection and reload the page."
            : "Answer a few questions first so we know your budget and food needs."}
        </p>
        {state === "empty" ? (
          <Link href="/onboarding" className="btn btn-primary">
            Build my plan
          </Link>
        ) : null}
      </div>
    );
  }

  const diet = profile.diet;
  const res = plan?.result ?? null;
  const running =
    busy || plan?.status === "queued" || plan?.status === "running";
  const pricesDate = res?.shopping.length
    ? res.shopping
        .map((s) => s.observed_at)
        .sort()
        .at(-1)!
    : null;
  const weekend = diet.weekend_food_allowance_cents;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold">Meals and groceries</h1>
        <p className="prose-width">
          A {diet.plan_days}-day plan with {diet.meals_per_day} meals a day,
          built from your food rules
          {diet.allergies.length ? " and allergies" : ""}. Allergies and
          religious rules are never relaxed.
        </p>
        {plan?.store?.is_fixture ? (
          <p className="inline-flex flex-wrap items-center gap-2 self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-3 py-1 text-sm">
            <strong>Demo data</strong>
            <span>
              Prices, products and recipes are synthetic, not real store data.
            </span>
          </p>
        ) : null}
        {pricesDate ? (
          <p className="text-sm text-ink-muted">
            Prices updated {formatDate(pricesDate)}
            {plan?.store ? ` · ${plan.store.name}` : ""}
          </p>
        ) : null}
      </div>

      <section
        aria-labelledby="opts-h"
        className="panel flex flex-col gap-4 p-4"
      >
        <h2 id="opts-h" className="text-xl font-bold">
          Plan options
        </h2>
        <RadioGroup
          legend="What matters most"
          name="food-mode"
          value={mode}
          options={MODES}
          onChange={setMode}
        />
        <AmountInput
          id="food-cap"
          label="Most you want to spend at checkout, per week (optional)"
          value={cap}
          onChange={setCap}
          sliderMin={0}
          sliderMax={15_000}
          step={500}
          max={200_000}
          spokenUnit="per week"
          chips={[3_000, 4_000, 5_000]}
          hint="Leave empty for no limit. We'll find the cheapest plan that fits your rules."
        />
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            className="btn btn-primary"
            disabled={running}
            onClick={() => void build()}
          >
            {res ? "Rebuild my meal plan" : "Build my meal plan"}
          </button>
          {cap !== null ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setCap(null)}
            >
              Remove limit
            </button>
          ) : null}
        </div>
        {error ? (
          <div role="alert" className="field-error flex flex-col gap-1">
            <p>
              <span aria-hidden="true">⚠ </span>
              {error.body.message}
            </p>
            {error.body.code === "targets_required" ||
            error.body.code === "adults_only" ? (
              <Link href="/onboarding" className="underline">
                Go to the food questions
              </Link>
            ) : null}
          </div>
        ) : null}
      </section>

      <AiMealIdeas onRebuild={() => void build()} disabled={running} />

      {running ? (
        <section
          aria-busy="true"
          aria-labelledby="prog-h"
          className="flex flex-col gap-3"
        >
          <h2 id="prog-h" tabIndex={-1} className="text-xl font-bold">
            Building your plan
          </h2>
          <p>
            {PROGRESS[plan?.status ?? "queued"] ?? PROGRESS.queued} This can
            take up to 15 seconds.
          </p>
          <div className="h-48 rounded-[var(--radius-panel)] bg-mist" />
        </section>
      ) : null}

      {!running && res && plan?.status === "feasible" ? (
        <>
          <section
            aria-labelledby="sum-h"
            className="panel flex flex-col gap-3 p-4"
          >
            <h2 id="sum-h" className="text-xl font-bold">
              Your grocery cost
            </h2>
            <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1">
              <dt>Checkout for this plan, per week</dt>
              <dd className="money text-right font-bold">
                {formatUsd(res.checkout_cents ?? 0)}
              </dd>
              <dt>Groceries, per month (52 weeks ÷ 12)</dt>
              <dd className="money text-right font-bold">
                {formatUsd(res.monthly_food_cents ?? 0)}
              </dd>
              <dt>Weekend food, per month</dt>
              <dd className="money text-right">
                {weekend === null
                  ? "Not included"
                  : formatUsd(weeklyToMonthlyCents(weekend))}
              </dd>
            </dl>
            {weekend === null ? (
              <p className="text-sm">
                <span aria-hidden="true">⚠ </span>
                Weekend food is not included, so your food cost is provisional.
                Add a weekend food allowance in{" "}
                <Link href="/onboarding">your answers</Link>.
              </p>
            ) : null}
            <Explain term="checkout cost">
              Checkout is what you pay for whole packs this week. Some food is
              left over for later weeks, so counting a full checkout every week
              is a conservative (higher) estimate.
            </Explain>
            <div className="flex flex-wrap items-center gap-3">
              {plan.selected ? (
                <p className="font-bold">
                  <span aria-hidden="true">✓ </span>This plan is your groceries
                  cost. <Link href="/dashboard">See your budget</Link>
                </p>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => void chooseForBudget()}
                >
                  Use this plan in my budget
                </button>
              )}
            </div>
            {res.warnings.length ? (
              <ul className="flex flex-col gap-1 text-sm">
                {res.warnings.map((w) => (
                  <li key={w}>
                    <span aria-hidden="true">⚠ </span>
                    {w}
                  </li>
                ))}
              </ul>
            ) : null}
          </section>

          <MealGrid
            meals={res.meals}
            days={res.plan_days}
            recipes={plan.recipes}
            dailyKcal={res.daily_nutrition.map((d) => d.energy_kcal)}
            onReplace={(m, el) => {
              opener.current = el;
              setSwap(m);
            }}
          />

          <div className="grid grid-cols-1 gap-6 min-[900px]:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] min-[900px]:items-start">
            <ReceiptList
              items={res.shopping}
              totalCents={res.checkout_cents ?? 0}
            />
            <div className="flex min-w-0 flex-col gap-6">
              <section aria-labelledby="nut-h" className="flex flex-col gap-2">
                <h2 id="nut-h" className="text-xl font-bold">
                  Nutrition per day
                </h2>
                <p className="text-sm">
                  Target {res.targets.calorie_range[0].toLocaleString("en-US")}{" "}
                  to {res.targets.calorie_range[1].toLocaleString("en-US")} kcal
                  and at least {res.targets.protein_g_per_day} g protein a day
                  {res.targets.uses_general_reference
                    ? " (general adult reference, not medical advice)"
                    : ""}
                  .
                </p>
                <div
                  className="overflow-x-auto"
                  tabIndex={0}
                  role="region"
                  aria-label="Nutrition per day table"
                >
                  <table className="w-full border-collapse text-left text-sm">
                    <caption className="sr-only">
                      Nutrition totals for each day of the plan
                    </caption>
                    <thead>
                      <tr className="border-b-2 border-line">
                        <th scope="col" className="py-1 pr-2">
                          Nutrient
                        </th>
                        {res.daily_nutrition.map((d) => (
                          <th
                            key={String(d.day)}
                            scope="col"
                            className="py-1 pr-2 text-right"
                          >
                            Day {d.day}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {NUTRIENTS.map(([k, label, unit]) => (
                        <tr key={k} className="border-b border-mist">
                          <th scope="row" className="py-1 pr-2 font-normal">
                            {label} ({unit})
                          </th>
                          {res.daily_nutrition.map((d) => (
                            <td
                              key={String(d.day)}
                              className="money py-1 pr-2 text-right"
                            >
                              {d[k] == null
                                ? "Unknown"
                                : Math.round(d[k] as number).toLocaleString(
                                    "en-US",
                                  )}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              {res.leftovers.length ? (
                <section
                  aria-labelledby="left-h"
                  className="flex flex-col gap-2"
                >
                  <h2 id="left-h" className="text-xl font-bold">
                    Left over after this plan
                  </h2>
                  <ul className="money flex flex-col gap-1">
                    {res.leftovers.map((l) => (
                      <li key={l.group}>
                        {l.grams.toLocaleString("en-US")} g {l.name}
                      </li>
                    ))}
                  </ul>
                  <p className="text-sm text-ink-muted">
                    Check storage times before using perishables later.
                  </p>
                </section>
              ) : null}

              {res.pantry_used.length ? (
                <section
                  aria-labelledby="pantry-h"
                  className="flex flex-col gap-2"
                >
                  <h2 id="pantry-h" className="text-xl font-bold">
                    From your pantry
                  </h2>
                  <ul className="money flex flex-col gap-1">
                    {res.pantry_used.map((p) => (
                      <li key={p.group}>
                        {p.grams.toLocaleString("en-US")} g {p.name}
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}

              <p className="text-sm text-ink-muted">
                Calculation version {plan.algorithm_version}.
              </p>
            </div>
          </div>
        </>
      ) : null}

      {!running && res && plan && plan.status !== "feasible" ? (
        <section
          aria-labelledby="inf-h"
          className="panel flex flex-col gap-3 border-2 border-tomato p-4"
        >
          <h2 id="inf-h" className="text-xl font-bold">
            <span aria-hidden="true">⚠ </span>
            {plan.status === "timed_out"
              ? "We ran out of time"
              : plan.status === "failed"
                ? "Something went wrong building your plan"
                : "No meal plan fits these rules"}
          </h2>
          {plan.status === "failed" ? (
            <p>Try again in a minute. Nothing was charged or saved.</p>
          ) : null}
          <ul className="list-disc pl-6">
            {(res.reason_messages ?? []).map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
          {res.minimum_known_cost_cents != null ? (
            <p className="money font-bold">
              Lowest cost we found: {formatUsd(res.minimum_known_cost_cents)}{" "}
              per week
              {res.shortfall_cents
                ? `, ${formatUsd(res.shortfall_cents)} over your limit`
                : ""}
              .
            </p>
          ) : null}
          {res.suggested_input_changes?.length ? (
            <>
              <h3 className="font-bold">What you can change</h3>
              <ul className="list-disc pl-6">
                {res.suggested_input_changes.map((m) => (
                  <li key={m}>{m}</li>
                ))}
              </ul>
            </>
          ) : null}
          <p className="text-sm">
            We never make up a meal plan when the rules can&apos;t all be met.
          </p>
        </section>
      ) : null}

      <ReplaceMealDialog
        meal={swap}
        day={swap?.day ?? 1}
        load={loadAlternatives}
        onConfirm={replaceMeal}
        onClose={closeSwap}
      />
      <div aria-live="polite" className="sr-only" data-testid="live-region">
        {announce}
      </div>
    </div>
  );
}
