"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { formatUsd } from "@/lib/money";
import type { BudgetResult, PlanDetail, PlannedMeal } from "@/lib/types";
import { BudgetBar } from "@/components/ui/BudgetBar";
import { MealGrid } from "@/components/food/MealGrid";
import { ReceiptList } from "@/components/food/ReceiptList";
import { formatDate } from "@/components/DemoBadge";
import { MODE_LABEL } from "@/components/housing/HousingFinder";
import { MODE_TITLE, statusText } from "./PlanBuilder";
import { ReplaceMealDialog, changeText } from "./ReplaceMealDialog";

const POLL_MS = 1000;
const UTIL: Record<string, string> = { yes: "included in rent", no: "not included", unknown: "not stated" };
const LINE_TAG: Record<string, string> = {
  estimate: "estimate",
  estimate_range: "estimate",
  campus_default: "UTD typical estimate",
  unknown_default_placeholder: "unknown, estimate counted",
  unknown_not_counted: "unknown, not counted",
  included_in_rent: "included in rent",
};

function asBudget(p: PlanDetail): BudgetResult {
  return {
    algorithm_version: p.algorithm_version,
    currency: "USD",
    monthly_budget_cents: p.monthly_budget_cents,
    scope: "",
    expense_total_cents: p.expense_total_cents,
    expense_total_low_cents: p.expense_total_cents,
    savings_target_cents: p.savings_target_cents,
    surplus_cents: p.surplus_cents,
    after_savings_cents: p.after_savings_cents,
    over_budget_cents: p.over_budget_cents,
    savings_gap_cents: p.savings_gap_cents,
    status: p.status === "feasible" ? "fits" : p.status,
    provisional: p.provisional,
    provisional_reasons: p.provisional_reasons,
    lines: p.lines,
    segments: p.segments,
    upfront: p.upfront ?? { upfront_cash_cents: null, items: [], total_cents: 0, gap_cents: null },
    assumptions: p.assumptions,
    warnings: p.warnings,
  };
}

export function PlanView({ id }: { id: string }) {
  const router = useRouter();
  const [plan, setPlan] = useState<PlanDetail | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "missing" | "error">("loading");
  const [swap, setSwap] = useState<PlannedMeal | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [announce, setAnnounce] = useState("");
  const opener = useRef<HTMLButtonElement | null>(null);
  const [choosing, setChoosing] = useState(false);

  const choose = async () => {
    if (!plan) return;
    setChoosing(true);
    setProblem(null);
    try {
      await api.choosePlan(plan.id);
      setPlan({ ...plan, chosen: true });
      setAnnounce("This plan is now used on your dashboard and meals page.");
    } catch {
      setProblem("We couldn't save your choice. Try again.");
    } finally {
      setChoosing(false);
    }
  };

  useEffect(() => {
    let live = true;
    api
      .plan(id)
      .then((p) => {
        if (!live) return;
        setPlan(p);
        setState("ready");
      })
      .catch((e: unknown) => live && setState(e instanceof ApiError && e.status === 404 ? "missing" : "error"));
    return () => {
      live = false;
    };
  }, [id]);

  const load = useCallback((day: number, slot: number) => api.planAlternatives(id, day, slot), [id]);

  const confirm = async (recipeId: string, change: number | null) => {
    if (!swap) return;
    const { job_id } = await api.replacePlanMeal(id, {
      day: swap.day,
      slot: swap.slot,
      selected_recipe_id: recipeId,
    });
    setSwap(null);
    setProblem(null);
    setWorking("Updating your shopping list and totals…");
    setAnnounce(`Replacing the meal. ${changeText(change)}.`);
    for (;;) {
      await new Promise((r) => setTimeout(r, POLL_MS));
      const j = await api.planJob(job_id);
      setWorking(j.stage ?? "Working…");
      if (j.status === "queued" || j.status === "running") continue;
      setWorking(null);
      if (j.status === "succeeded" && j.plan_ids[0]) {
        setAnnounce("Meal replaced. Showing your updated plan.");
        router.push(`/plans/${j.plan_ids[0]}`);
      } else {
        const msg = j.reason_messages[0] ?? j.error?.message ?? "We couldn't replace that meal.";
        setProblem(msg);
        setAnnounce(msg);
      }
      return;
    }
  };

  const closeSwap = () => {
    setSwap(null);
    if (opener.current?.isConnected) opener.current.focus();
  };

  if (state === "loading") {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Plan details</h1>
        <p className="text-ink-muted">Loading…</p>
        <div className="h-40 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }
  if (state !== "ready" || !plan) {
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-bold">Plan details</h1>
        <p>
          {state === "missing"
            ? "This plan doesn't exist or isn't yours."
            : "This plan is unavailable right now. Check your connection and reload the page."}
        </p>
        <Link href="/plans" className="btn btn-primary">
          Back to your plans
        </Link>
      </div>
    );
  }

  const h = plan.housing;
  const food = plan.food_plan;
  const res = food?.result ?? null;
  const over = plan.status === "over_budget";
  const budget = asBudget(plan);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link href="/plans">Back to your plans</Link>
        <h1 className="text-2xl font-bold">{MODE_TITLE[plan.mode]}</h1>
        {plan.also_modes.length ? (
          <p>Also the {plan.also_modes.map((m) => MODE_TITLE[m].toLowerCase()).join(" and ")}.</p>
        ) : null}
        <p className="text-sm text-ink-muted">
          Built {plan.created_at ? formatDate(plan.created_at) : "recently"}
          {plan.replaced_from_id ? ", after you replaced a meal" : ""}. {plan.label}
        </p>
        {plan.demo_data ? (
          <p className="inline-flex flex-wrap items-center gap-2 self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-3 py-1 text-sm">
            <strong>Demo data</strong>
            <span>Homes, prices and recipes are synthetic.</span>
          </p>
        ) : null}
        {plan.provisional ? (
          <p className="self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-2 font-bold">
            Provisional: some costs unknown
          </p>
        ) : null}
        {plan.chosen ? (
          <p className="flex flex-wrap items-center gap-3">
            <strong>
              <span aria-hidden="true">✓ </span>This plan is in your budget.
            </strong>
            <Link href="/dashboard">See your dashboard</Link>
          </p>
        ) : (
          <div className="flex flex-col gap-1 self-start">
            <button type="button" className="btn btn-primary" onClick={choose} disabled={choosing}>
              {choosing ? "Saving…" : "Use this plan in my budget"}
            </button>
            <p className="text-sm text-ink-muted">Your dashboard and meals page will follow this plan.</p>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-6 min-[900px]:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] min-[900px]:items-start">
        <div className="flex min-w-0 flex-col gap-6">
          <section aria-labelledby="tot-h" className={`panel flex flex-col gap-3 p-4 ${over ? "border-2 border-tomato" : ""}`}>
            <h2 id="tot-h" className="text-xl font-bold">
              Monthly totals
            </h2>
            <p className={`font-bold ${over ? "text-tomato" : ""}`}>
              <span aria-hidden="true">{over ? "⚠ " : "✓ "}</span>
              {statusText(plan)}
            </p>
            <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Costs in this plan">
              <table className="money w-full border-collapse text-left text-sm">
                <caption className="sr-only">Each cost in this plan, per month</caption>
                <thead>
                  <tr className="border-b-2 border-line">
                    <th scope="col" className="py-1 pr-2">
                      Cost
                    </th>
                    <th scope="col" className="py-1 pr-2 text-right">
                      Per month
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {plan.lines
                    .filter((l) => l.basis !== "excluded_by_scope" && (l.counted_cents !== 0 || l.status !== "not_applicable"))
                    .map((l) => (
                      <tr key={l.category} className="border-b border-mist">
                        <th scope="row" className="py-1 pr-2 font-normal">
                          {l.label}
                          {LINE_TAG[l.basis] ? <span className="text-ink-muted"> ({LINE_TAG[l.basis]})</span> : null}
                          {l.note ? <span className="block text-ink-muted">{l.note}</span> : null}
                        </th>
                        <td className="py-1 pr-2 text-right">
                          {l.counted_cents == null ? "Unknown" : formatUsd(l.counted_cents)}
                        </td>
                      </tr>
                    ))}
                </tbody>
                <tfoot>
                  <tr>
                    <th scope="row" className="py-1 pr-2 text-left">
                      Total spending
                    </th>
                    <td className="py-1 pr-2 text-right font-bold">{formatUsd(plan.expense_total_cents)}</td>
                  </tr>
                  <tr>
                    <th scope="row" className="py-1 pr-2 text-left font-normal">
                      Savings set aside
                    </th>
                    <td className="py-1 pr-2 text-right">{formatUsd(plan.savings_target_cents ?? 0)}</td>
                  </tr>
                  <tr>
                    <th scope="row" className="py-1 pr-2 text-left font-normal">
                      {plan.after_savings_cents >= 0 ? "Left over" : "Short by"}
                    </th>
                    <td className="py-1 pr-2 text-right font-bold">{formatUsd(Math.abs(plan.after_savings_cents))}</td>
                  </tr>
                </tfoot>
              </table>
            </div>
            {plan.upfront && plan.upfront.items.length ? (
              <p className="text-sm">
                Upfront cash needed (separate from monthly costs): {formatUsd(plan.upfront.total_cents)}
                {plan.upfront.gap_cents && plan.upfront.gap_cents > 0
                  ? `, ${formatUsd(plan.upfront.gap_cents)} more than you have`
                  : ""}
                .
              </p>
            ) : null}
          </section>

          <section aria-labelledby="home-h" className="panel flex flex-col gap-2 p-4">
            <h2 id="home-h" className="text-xl font-bold">
              Home
            </h2>
            <p className="font-bold">
              {h.label}
              {h.locked ? " (locked)" : ""}
            </p>
            <p className="text-sm">{h.why}</p>
            <dl className="money grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 text-sm">
              <dt>Rent, your share</dt>
              <dd className="text-right">{h.rent_cents == null ? "Not set" : formatUsd(h.rent_cents)}</dd>
              {h.fees_cents ? (
                <>
                  <dt>Recurring fees</dt>
                  <dd className="text-right">{formatUsd(h.fees_cents)}</dd>
                </>
              ) : null}
              <dt>Utilities</dt>
              <dd className="text-right">{UTIL[h.utilities_status]}</dd>
              {h.commute ? (
                <>
                  <dt>Commute</dt>
                  <dd className="text-right">
                    {h.commute.minutes} min by {MODE_LABEL[h.commute.mode] ?? h.commute.mode}
                  </dd>
                </>
              ) : null}
            </dl>
            {h.property_id ? (
              <Link href={`/housing/${h.property_id}`} className="self-start">
                See {h.property_name ?? "this property"} details
              </Link>
            ) : null}
          </section>
        </div>
        <aside aria-label="Budget Bar" className="panel flex flex-col gap-3 p-4">
          <h2 className="text-xl font-bold">Where the money goes</h2>
          <BudgetBar result={budget} />
        </aside>
      </div>

      {working ? (
        <section aria-busy="true" className="panel p-4">
          <h2 className="text-xl font-bold">Updating your plan</h2>
          <p>{working}</p>
        </section>
      ) : null}
      {problem ? (
        <p role="alert" className="field-error">
          <span aria-hidden="true">⚠ </span>
          {problem}
        </p>
      ) : null}

      {food && res && food.status === "feasible" ? (
        <>
          <MealGrid
            meals={res.meals}
            days={res.plan_days}
            recipes={food.recipes}
            dailyKcal={res.daily_nutrition.map((d) => d.energy_kcal)}
            onReplace={
              working
                ? undefined
                : (m, el) => {
                    opener.current = el;
                    setSwap(m);
                  }
            }
          />
          <ReceiptList items={res.shopping} totalCents={res.checkout_cents ?? 0} />
        </>
      ) : (
        <p className="panel p-4">This plan has no meal plan, so groceries use your own estimate.</p>
      )}

      <section aria-labelledby="as-h" className="flex flex-col gap-2">
        <h2 id="as-h" className="text-xl font-bold">
          Assumptions and warnings
        </h2>
        <ul className="list-disc pl-6">
          {plan.assumptions.map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
        {plan.warnings.length ? (
          <ul className="flex flex-col gap-1">
            {plan.warnings.map((w) => (
              <li key={w}>
                <span aria-hidden="true">⚠ </span>
                {w}
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {plan.sources.length ? (
        <section aria-labelledby="src-h" className="flex flex-col gap-2">
          <h2 id="src-h" className="text-xl font-bold">
            Sources
          </h2>
          <ul className="list-disc pl-6 text-sm">
            {plan.sources.map((s) => (
              <li key={s.id}>
                {s.label}
                {s.observed_at ? `, ${formatDate(s.observed_at)}` : ""}
                {s.is_fixture ? " (synthetic demo data)" : ""}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {plan.other_plans.length ? (
        <section aria-labelledby="oth-h" className="flex flex-col gap-2">
          <h2 id="oth-h" className="text-xl font-bold">
            Other plans from the same run
          </h2>
          <ul className="flex flex-col gap-1">
            {plan.other_plans.map((o) => (
              <li key={o.id}>
                <Link href={`/plans/${o.id}`}>
                  {MODE_TITLE[o.mode]}: {formatUsd(o.expense_total_cents)} a month
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <p className="text-sm text-ink-muted">
        Calculation version {plan.algorithm_version}. Financial and nutrition planning estimates, not professional
        advice.
      </p>

      <ReplaceMealDialog meal={swap} day={swap?.day ?? 1} load={load} onConfirm={confirm} onClose={closeSwap} />
      <div aria-live="polite" className="sr-only" data-testid="live-region">
        {announce}
      </div>
    </div>
  );
}
