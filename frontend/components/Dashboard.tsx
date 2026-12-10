"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { clearLocalDraft, sendableDraft } from "@/lib/draft";
import { formatUsd } from "@/lib/money";
import type { BudgetResponse, ProfileOut } from "@/lib/types";
import { AmountInput } from "@/components/ui/AmountInput";
import { BudgetBar, budgetSummarySentence } from "@/components/ui/BudgetBar";
import { DemoBadge, formatDate } from "./DemoBadge";
import { Explain } from "./wizard/fields";

const BASIS_TEXT: Record<string, string> = {
  fixed: "Exact",
  estimate: "Your estimate",
  estimate_range: "Your estimate range",
  campus_default: "Typical estimate you accepted",
  unknown_default_placeholder: "Unknown: estimate counted",
  unknown_not_counted: "Unknown: not counted",
  not_applicable: "Not applicable",
  excluded_by_scope: "Not in this budget",
  included_in_rent: "Included in rent",
};

export function Dashboard() {
  const [profile, setProfile] = useState<ProfileOut | null>(null);
  const [data, setData] = useState<BudgetResponse | null>(null);
  const [budgetCents, setBudgetCents] = useState<number | null>(null);
  const [state, setState] = useState<"loading" | "empty" | "ready" | "error">(
    "loading",
  );
  const [message, setMessage] = useState("");
  const [announce, setAnnounce] = useState("");
  const [saving, setSaving] = useState(false);
  const first = useRef(true);

  useEffect(() => {
    Promise.all([api.getProfile(), api.budget()])
      .then(([p, b]) => {
        setProfile(p);
        setData(b);
        setBudgetCents(p.budget.monthly_budget_cents);
        setState("ready");
      })
      .catch((err: unknown) => {
        if (
          err instanceof ApiError &&
          (err.status === 404 || err.status === 422)
        )
          setState("empty");
        else setState("error");
      });
  }, []);

  // Live recalculation while the budget slider moves; nothing is saved until "Save changes".
  useEffect(() => {
    if (!profile || budgetCents === null) return;
    if (first.current) {
      first.current = false;
      return;
    }
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      const { version: _v, completed_steps: _c, ...rest } = profile;
      void _v;
      void _c;
      api
        .preview(
          {
            ...rest,
            budget: { ...rest.budget, monthly_budget_cents: budgetCents },
          },
          ctrl.signal,
        )
        .then((r) => {
          setData(r);
          setAnnounce(budgetSummarySentence(r.result));
        })
        .catch(() => undefined);
    }, 250);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [budgetCents, profile]);

  const save = async () => {
    if (!profile || budgetCents === null) return;
    setSaving(true);
    try {
      const { version, ...rest } = profile;
      const out = await api.putProfile(
        sendableDraft({
          ...rest,
          budget: { ...rest.budget, monthly_budget_cents: budgetCents },
        }),
        version,
      );
      setProfile(out);
      clearLocalDraft();
      setMessage("Saved. Your plan uses the new budget.");
    } catch (err) {
      setMessage(
        err instanceof ApiError
          ? err.body.message
          : "We couldn't save. Try again.",
      );
    } finally {
      setSaving(false);
    }
  };

  if (state === "loading") {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Your monthly plan</h1>
        <p className="text-ink-muted">Loading your plan…</p>
        <div className="h-40 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }
  if (state === "empty") {
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-bold">Your monthly plan</h1>
        <p>You haven&apos;t built a plan yet. It takes about five minutes.</p>
        <Link href="/onboarding" className="btn btn-primary">
          Build my plan
        </Link>
      </div>
    );
  }
  if (state === "error" || !data || !profile) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Your monthly plan</h1>
        <p role="alert" className="field-error">
          Your plan is unavailable right now. Check your connection and reload
          the page.
        </p>
      </div>
    );
  }

  const r = data.result;
  const fixtures = data.sources.filter((s) => s.is_fixture);
  const changed = budgetCents !== profile.budget.monthly_budget_cents;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold">Your monthly plan</h1>
        {fixtures.length ? (
          <DemoBadge updatedAt={fixtures[0].observed_at} />
        ) : null}
        {data.chosen_plan ? (
          <p>
            Using your {data.chosen_plan.mode} plan ({data.chosen_plan.home}).{" "}
            <Link href={`/plans/${data.chosen_plan.id}`}>View that plan</Link>
          </p>
        ) : (
          <div className="panel flex flex-col gap-2 p-4" data-testid="no-plan">
            <p className="font-bold">You haven&apos;t picked a plan yet.</p>
            <p className="prose-width">
              The amounts below come straight from your answers. Build your
              plans to get a home, a 5-day meal plan and a grocery list, and
              we&apos;ll use the balanced one here.
            </p>
            <Link href="/plans?auto=1" className="btn btn-primary self-start">
              Build my plans
            </Link>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-6 min-[900px]:grid-cols-[minmax(0,1fr)_360px] min-[900px]:items-start">
        <div className="flex min-w-0 flex-col gap-6">
          <section
            aria-labelledby="status-h"
            className="panel flex flex-col gap-2 p-4"
          >
            <h2 id="status-h" className="text-xl font-bold">
              {r.status === "fits"
                ? "Your plan fits your budget"
                : r.status === "savings_missed"
                  ? "Your plan fits, but misses your savings target"
                  : "Your plan is over budget"}
            </h2>
            <p className="money text-lg">
              {r.status === "fits" &&
                `${formatUsd(r.after_savings_cents)} left each month after savings.`}
              {r.status === "savings_missed" &&
                `Savings target missed by ${formatUsd(r.savings_gap_cents)}.`}
              {r.status === "over_budget" &&
                `Over budget by ${formatUsd(r.over_budget_cents)}.`}
            </p>
            {r.provisional ? (
              <div className="rounded-[var(--radius-control)] border-2 border-dashed border-line p-3">
                <p className="font-bold">Provisional: some costs unknown</p>
                <ul className="list-disc pl-6 text-sm">
                  {r.provisional_reasons.map((x) => (
                    <li key={x}>{x}</li>
                  ))}
                </ul>
              </div>
            ) : null}
            {r.warnings.length ? (
              <ul className="flex flex-col gap-1">
                {r.warnings.map((w) => (
                  <li key={w}>
                    <span aria-hidden="true">⚠ </span>
                    {w}
                  </li>
                ))}
              </ul>
            ) : null}
          </section>

          <section
            aria-labelledby="try-h"
            className="panel flex flex-col gap-3 p-4"
          >
            <h2 id="try-h" className="text-xl font-bold">
              Try a different budget
            </h2>
            <AmountInput
              id="dash-budget"
              label="Money you have to spend, per month"
              value={budgetCents}
              onChange={setBudgetCents}
              sliderMin={0}
              sliderMax={300_000}
              step={2_500}
              min={100}
              max={5_000_000}
              spokenUnit="per month"
              required
            />
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                className="btn btn-primary"
                disabled={!changed || saving}
                onClick={() => void save()}
              >
                Save changes
              </button>
              {changed ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() =>
                    setBudgetCents(profile.budget.monthly_budget_cents)
                  }
                >
                  Undo
                </button>
              ) : null}
              <p role="status" className="text-sm">
                {message}
              </p>
            </div>
          </section>

          <section aria-labelledby="lines-h" className="flex flex-col gap-2">
            <h2 id="lines-h" className="text-xl font-bold">
              Where the money goes
            </h2>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <caption className="sr-only">
                  Monthly costs by category, with how each was counted
                </caption>
                <thead>
                  <tr className="border-b-2 border-line">
                    <th scope="col" className="py-2 pr-2">
                      Cost
                    </th>
                    <th scope="col" className="py-2 pr-2">
                      How it&apos;s counted
                    </th>
                    <th scope="col" className="py-2 text-right">
                      Per month
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {r.lines
                    .filter((l) => l.counted_cents !== 0 || l.status !== "not_applicable")
                    .map((l) => (
                    <tr
                      key={l.category}
                      className="border-b border-mist align-top"
                    >
                      <th scope="row" className="py-2 pr-2 font-normal">
                        {l.label}
                        {l.locked ? (
                          <span className="text-sm text-ink-muted">
                            {" "}
                            (locked)
                          </span>
                        ) : null}
                        {l.conversion_note ? (
                          <span className="block text-sm text-ink-muted">
                            {l.conversion_note}
                          </span>
                        ) : null}
                        {l.note ? (
                          <span className="block text-sm text-ink-muted">
                            {l.note}
                          </span>
                        ) : null}
                      </th>
                      <td className="py-2 pr-2 text-sm">
                        {BASIS_TEXT[l.basis] ?? l.basis}
                      </td>
                      <td className="money py-2 text-right">
                        {l.counted_cents === null
                          ? "Unknown"
                          : formatUsd(l.counted_cents)}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t-2 border-line font-bold">
                    <th scope="row" colSpan={2} className="py-2 text-left">
                      Total spending
                    </th>
                    <td className="money py-2 text-right">
                      {formatUsd(r.expense_total_cents)}
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
          </section>

          {r.upfront.items.length || r.upfront.upfront_cash_cents !== null ? (
            <section
              aria-labelledby="up-h"
              className="panel flex flex-col gap-2 p-4"
            >
              <h2 id="up-h" className="text-xl font-bold">
                One-time move-in cash
              </h2>
              <p className="text-sm text-ink-muted">
                Separate from your monthly budget.
              </p>
              <ul className="flex flex-col gap-1">
                {r.upfront.items.map((i) => (
                  <li key={i.label} className="flex justify-between gap-2">
                    <span>{i.label}</span>
                    <span className="money">{formatUsd(i.cents)}</span>
                  </li>
                ))}
              </ul>
              <p className="money font-bold">
                {r.upfront.gap_cents === null
                  ? `Needed at move-in: ${formatUsd(r.upfront.total_cents)}`
                  : r.upfront.gap_cents > 0
                    ? `Short by ${formatUsd(r.upfront.gap_cents)} at move-in`
                    : `${formatUsd(-r.upfront.gap_cents)} cash left after moving in`}
              </p>
            </section>
          ) : null}

          <section aria-labelledby="as-h" className="flex flex-col gap-2">
            <h2 id="as-h" className="text-xl font-bold">
              Assumptions and sources
            </h2>
            <ul className="prose-width list-disc pl-6">
              {r.assumptions.map((a) => (
                <li key={a}>{a}</li>
              ))}
            </ul>
            {data.sources.length ? (
              <ul className="flex flex-col gap-1 text-sm">
                {data.sources.map((s) => (
                  <li key={s.id}>
                    {s.label}
                    {s.observed_at
                      ? `, dated ${formatDate(s.observed_at)}`
                      : ""}
                    {s.is_fixture ? " (synthetic demo data)" : ""}
                  </li>
                ))}
              </ul>
            ) : null}
            <Explain term="estimate ranges use their upper value">
              When a cost could fall anywhere in a range, we count the higher
              end so the plan doesn&apos;t look more affordable than it might
              be.
            </Explain>
            <p className="text-sm text-ink-muted">
              Calculation version {r.algorithm_version}.
            </p>
          </section>

          <div className="flex flex-wrap gap-3">
            <Link href="/plans" className="btn btn-primary">
              Compare my plans
            </Link>
            <Link href="/food" className="btn btn-secondary">
              Plan my meals and groceries
            </Link>
            <Link href="/housing" className="btn btn-secondary">
              Compare housing
            </Link>
            <Link href="/onboarding" className="btn btn-secondary">
              Edit my answers
            </Link>
          </div>
        </div>

        <aside
          aria-labelledby="bar-h"
          className="panel flex flex-col gap-3 p-4 min-[900px]:sticky min-[900px]:top-4"
        >
          <h2 id="bar-h" className="text-lg font-bold">
            Budget Bar
          </h2>
          <BudgetBar result={r} />
        </aside>
      </div>
      <div aria-live="polite" className="sr-only" data-testid="live-region">
        {announce}
      </div>
    </div>
  );
}
