"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { formatUsd } from "@/lib/money";
import type {
  HousingCandidate,
  PlanJob,
  PlanMode,
  PlanRun,
  PlanSummary,
  ProfileOut,
} from "@/lib/types";
import { AmountInput } from "@/components/ui/AmountInput";
import { Explain } from "@/components/wizard/fields";
import { formatDate } from "@/components/DemoBadge";

export const MODE_TITLE: Record<PlanMode, string> = {
  savings: "Savings plan",
  balanced: "Balanced plan",
  comfort: "Comfort plan",
};
export const MODE_BLURB: Record<PlanMode, string> = {
  savings: "The cheapest home and groceries that meet your rules.",
  balanced: "The top-ranked home and a balanced meal plan.",
  comfort: "A shorter commute and more meal variety, if it fits.",
};
const JOB_KEY = "sb.planJob";
/** Set while plans that started right after the questionnaire are building. */
const AUTO_KEY = "sb.planAuto";
const POLL_MS = 1000;
const ACTIVE = new Set(["queued", "running"]);

export function statusText(p: PlanSummary): string {
  if (p.status === "over_budget")
    return `Over budget by ${formatUsd(p.over_budget_cents)} a month`;
  if (p.status === "savings_missed")
    return `Fits, but misses your savings target by ${formatUsd(p.savings_gap_cents)}`;
  return "Fits your budget and savings target";
}

function PlanCard({ p }: { p: PlanSummary }) {
  const over = p.status === "over_budget";
  return (
    <li
      className={`panel flex min-w-0 flex-col gap-3 p-4 ${over ? "border-2 border-tomato" : ""}`}
    >
      <div className="flex flex-col gap-1">
        <h3 className="text-lg font-bold">{MODE_TITLE[p.mode]}</h3>
        {p.also_modes.length ? (
          <p className="text-sm">
            Also the{" "}
            {p.also_modes.map((m) => MODE_TITLE[m].toLowerCase()).join(" and ")}
            : no distinct plan was found.
          </p>
        ) : (
          <p className="text-sm text-ink-muted">{MODE_BLURB[p.mode]}</p>
        )}
        {p.provisional ? (
          <p className="self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-2 text-sm font-bold">
            Provisional: some costs unknown
          </p>
        ) : null}
      </div>
      <p className={`font-bold ${over ? "text-tomato" : ""}`}>
        {over ? (
          <span aria-hidden="true">⚠ </span>
        ) : (
          <span aria-hidden="true">✓ </span>
        )}
        {statusText(p)}
      </p>
      <dl className="money grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 text-sm">
        <dt>Spending per month</dt>
        <dd className="text-right font-bold">
          {formatUsd(p.expense_total_cents)}
        </dd>
        <dt>
          {p.after_savings_cents >= 0
            ? "Left after savings"
            : "Short after savings"}
        </dt>
        <dd className="text-right font-bold">
          {formatUsd(Math.abs(p.after_savings_cents))}
        </dd>
        <dt>Home</dt>
        <dd className="text-right [overflow-wrap:anywhere]">
          {p.housing.label}
          {p.housing.rent_cents != null
            ? `, ${formatUsd(p.housing.rent_cents)}`
            : ""}
        </dd>
        <dt>Groceries per week</dt>
        <dd className="text-right">
          {p.food_weekly_checkout_cents == null
            ? "Your estimate"
            : formatUsd(p.food_weekly_checkout_cents)}
        </dd>
      </dl>
      {p.key_assumptions.length ? (
        <details className="text-sm">
          <summary className="inline-flex min-h-11 cursor-pointer items-center underline underline-offset-4">
            Key assumptions
            <span className="sr-only">: {MODE_TITLE[p.mode]}</span>
          </summary>
          <ul className="list-disc pl-5">
            {p.key_assumptions.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        </details>
      ) : null}
      <Link
        href={`/plans/${p.id}`}
        className="btn btn-secondary mt-auto self-start"
      >
        View details
        <span className="sr-only">
          {" "}
          of the {MODE_TITLE[p.mode].toLowerCase()}
        </span>
      </Link>
    </li>
  );
}

export function PlanComparison({ plans }: { plans: PlanSummary[] }) {
  return (
    <ul className="grid grid-cols-1 gap-4 min-[768px]:grid-cols-3">
      {plans.map((p) => (
        <PlanCard key={p.id} p={p} />
      ))}
    </ul>
  );
}

function newKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function PlanBuilder() {
  const [profile, setProfile] = useState<ProfileOut | null>(null);
  const [state, setState] = useState<"loading" | "empty" | "ready" | "error">(
    "loading",
  );
  const [homes, setHomes] = useState<HousingCandidate[]>([]);
  const [lockHome, setLockHome] = useState("");
  const [cap, setCap] = useState<number | null>(null);
  const [job, setJob] = useState<PlanJob | null>(null);
  const [history, setHistory] = useState<PlanRun[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [announce, setAnnounce] = useState("");
  const [autoNote, setAutoNote] = useState<string | null>(null);
  const token = useRef({ cancelled: false });
  const startRef = useRef<
    ((p: ProfileOut, opts?: { auto?: boolean }) => Promise<void>) | null
  >(null);
  const resultsRef = useRef<HTMLHeadingElement>(null);

  const refreshHistory = useCallback(async () => {
    const h = await api.planHistory();
    setHistory(h.items);
  }, []);

  const poll = useCallback(
    (id: string) => {
      token.current.cancelled = true;
      const t = { cancelled: false };
      token.current = t;
      const step = async () => {
        if (t.cancelled) return;
        try {
          const j = await api.planJob(id);
          if (t.cancelled) return;
          setJob(j);
          if (ACTIVE.has(j.status)) {
            setTimeout(() => void step(), POLL_MS);
            return;
          }
          window.localStorage.removeItem(JOB_KEY);
          if (
            window.localStorage.getItem(AUTO_KEY) === j.id &&
            j.plan_ids.length
          ) {
            // First build after the questionnaire: put the balanced plan in the budget so the
            // dashboard shows a real home and meal plan straight away.
            window.localStorage.removeItem(AUTO_KEY);
            try {
              const plans = await Promise.all(
                j.plan_ids.map((pid) => api.plan(pid)),
              );
              const pick =
                plans.find(
                  (x) =>
                    x.mode === "balanced" || x.also_modes.includes("balanced"),
                ) ?? plans[0];
              await api.choosePlan(pick.id);
              setAutoNote(
                `Your dashboard now uses the ${MODE_TITLE[pick.mode].toLowerCase()}. To use a different one, open it and choose "Use this plan in my budget".`,
              );
            } catch {
              /* the plans are still shown; choosing can be done by hand */
            }
          }
          await refreshHistory();
          setAnnounce(
            j.status === "succeeded"
              ? `Plans ready: ${j.plan_ids.length} ${j.plan_ids.length === 1 ? "plan" : "plans"} to compare.`
              : j.status === "infeasible"
                ? "Your budget is too low for every plan. The gap is shown."
                : j.status === "cancelled"
                  ? "Plan building was cancelled."
                  : "We couldn't build your plans. The reason is shown.",
          );
        } catch {
          setAnnounce(
            "We lost touch with the server. Reload to check on your plans.",
          );
        }
      };
      setTimeout(() => void step(), POLL_MS);
    },
    [refreshHistory],
  );

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const p = await api.getProfile();
        if (!live) return;
        setProfile(p);
        if (p.budget.monthly_budget_cents == null) {
          setState("empty");
          return;
        }
        const h = await api.planHistory();
        if (!live) return;
        setHistory(h.items);
        if (p.housing.mode === "search") {
          api
            .rankHousing({})
            .then((r) => live && setHomes(r.candidates))
            .catch(() => undefined);
        }
        setState("ready");
        // Survive reloads: pick up a run that is still being built.
        const pending = window.localStorage.getItem(JOB_KEY);
        const latest = h.items[0];
        const resume =
          pending ?? (latest && ACTIVE.has(latest.status) ? latest.id : null);
        const params = new URLSearchParams(window.location.search);
        if (params.get("auto") === "1") {
          // Arrived from "Build my plan": start right away, once. A remembered run that has
          // already finished (or was lost when the server restarted) must not block this.
          window.history.replaceState(null, "", "/plans");
          const old = resume
            ? await api.planJob(resume).catch(() => null)
            : null;
          if (!live) return;
          if (!old || !ACTIVE.has(old.status)) {
            window.localStorage.removeItem(JOB_KEY);
            void startRef.current?.(p, { auto: true });
            return;
          }
        }
        if (resume) {
          const j = await api.planJob(resume).catch(() => null);
          if (!live || !j) return;
          setJob(j);
          if (ACTIVE.has(j.status)) poll(j.id);
          else window.localStorage.removeItem(JOB_KEY);
        }
      } catch (err) {
        if (live)
          setState(
            err instanceof ApiError && err.status === 404 ? "empty" : "error",
          );
      }
    })();
    const t = token;
    return () => {
      live = false;
      t.current.cancelled = true;
    };
  }, [poll]);

  const build = () => (profile ? startBuild(profile) : undefined);

  async function startBuild(p: ProfileOut, opts: { auto?: boolean } = {}) {
    setError(null);
    try {
      const r = await api.createPlans({
        profile_version: p.version,
        locks: opts.auto
          ? { housing_listing_id: null, grocery_weekly_cap_cents: null }
          : {
              housing_listing_id: lockHome || null,
              grocery_weekly_cap_cents: cap,
            },
        idempotency_key: newKey(),
      });
      window.localStorage.setItem(JOB_KEY, r.job_id);
      if (opts.auto) window.localStorage.setItem(AUTO_KEY, r.job_id);
      setJob({
        id: r.job_id,
        kind: "budget_plans",
        status: "queued",
        stage: "Waiting to start",
        progress: 0,
        plan_ids: [],
        food_plan_id: null,
        error: null,
        reason_codes: [],
        reason_messages: [],
        minimum_known_cost_cents: null,
        shortfall_cents: null,
        attempts: 0,
        created_at: null,
        finished_at: null,
        retryable: false,
      });
      setAnnounce("Building your plans. Checking prices.");
      poll(r.job_id);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.body.message
          : "Something went wrong. Try again.",
      );
    }
  }
  useEffect(() => {
    startRef.current = startBuild;
  });

  const cancel = async () => {
    if (!job) return;
    try {
      setJob(await api.cancelPlanJob(job.id));
    } catch {
      setAnnounce("We couldn't cancel. It may already be done.");
    }
  };

  if (state === "loading") {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Your plans</h1>
        <p className="text-ink-muted">Loading…</p>
        <div className="h-40 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }
  if (state !== "ready" || !profile) {
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-bold">Your plans</h1>
        <p>
          {state === "empty"
            ? "Answer a few questions first so we know your budget, housing and food needs."
            : "Your plans are unavailable right now. Check your connection and reload the page."}
        </p>
        {state === "empty" ? (
          <Link href="/onboarding" className="btn btn-primary">
            Build my plan
          </Link>
        ) : null}
      </div>
    );
  }

  const running = job !== null && ACTIVE.has(job.status);
  const current =
    job && !running ? history.find((h) => h.id === job.id) : undefined;
  const shown =
    current ?? (!running ? history.find((h) => h.plans.length) : undefined);
  const earlier = history.filter((h) => h.id !== shown?.id && h.plans.length);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold">Your plans</h1>
        <p className="prose-width">
          We combine a home, a 5-day meal plan and your other costs into up to
          three plans: one that saves the most, a balanced one, and a more
          comfortable one. Savings are set aside first.
        </p>
      </div>

      <section
        aria-labelledby="locks-h"
        className="panel flex flex-col gap-4 p-4"
      >
        <h2 id="locks-h" className="text-xl font-bold">
          Before you build
        </h2>
        {profile.housing.mode === "search" ? (
          <div className="flex flex-col gap-1">
            <label htmlFor="lock-home" className="font-bold">
              Keep one home in every plan (optional)
            </label>
            <p id="lock-home-hint" className="text-sm text-ink-muted">
              Leave this as is to let each plan pick a home.
            </p>
            <select
              id="lock-home"
              className="field-input"
              aria-describedby="lock-home-hint"
              value={lockHome}
              onChange={(e) => setLockHome(e.target.value)}
            >
              <option value="">Let each plan choose</option>
              {homes.map((c) => (
                <option key={c.listing_id} value={c.listing_id}>
                  {c.property_name}, {formatUsd(c.effective_cost_cents)} a month
                  effective
                </option>
              ))}
            </select>
          </div>
        ) : (
          <p className="text-sm">
            You&apos;re already housed, so every plan keeps your current home.{" "}
            <Link href="/onboarding">Change it</Link>
          </p>
        )}
        <AmountInput
          id="plan-cap"
          label="Most to spend on groceries, per week (optional)"
          value={cap}
          onChange={setCap}
          sliderMin={0}
          sliderMax={15_000}
          step={500}
          max={200_000}
          spokenUnit="per week"
          chips={[3_000, 4_000, 5_000]}
          hint="Leave empty for no limit."
        />
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            className="btn btn-primary"
            disabled={running}
            onClick={() => void build()}
          >
            {history.length ? "Rebuild my plans" : "Build my plans"}
          </button>
          {cap !== null ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setCap(null)}
            >
              Remove grocery limit
            </button>
          ) : null}
        </div>
        {error ? (
          <p role="alert" className="field-error">
            <span aria-hidden="true">⚠ </span>
            {error}
          </p>
        ) : null}
      </section>

      {running && job ? (
        <section
          aria-busy="true"
          aria-labelledby="prog-h"
          className="flex flex-col gap-3"
        >
          <h2 id="prog-h" className="text-xl font-bold">
            Building your plans
          </h2>
          <label htmlFor="plan-progress" className="text-sm">
            {job.stage ?? "Waiting to start"}
          </label>
          <progress
            id="plan-progress"
            className="plan-progress"
            max={100}
            value={job.progress}
          >
            {job.progress}%
          </progress>
          <p className="text-sm text-ink-muted">
            This takes up to a minute. You can leave this page; your plans keep
            building.
          </p>
          <div>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void cancel()}
            >
              Stop building
            </button>
          </div>
          <div
            className="grid grid-cols-1 gap-4 min-[768px]:grid-cols-3"
            aria-hidden="true"
          >
            {[0, 1, 2].map((i) => (
              <div
                key={i}
                className="h-64 rounded-[var(--radius-panel)] bg-mist"
              />
            ))}
          </div>
        </section>
      ) : null}

      {job &&
      !running &&
      (job.status === "failed" || job.status === "timed_out") ? (
        <section
          role="alert"
          className="panel flex flex-col gap-2 border-2 border-tomato p-4"
        >
          <h2 className="text-xl font-bold">
            <span aria-hidden="true">⚠ </span>
            We couldn&apos;t build your plans
          </h2>
          <p>
            {job.error?.message ?? "The planner ran out of time. Try again."}
          </p>
          {job.error?.code === "locked_home_unavailable" ? (
            <p>Choose &quot;Let each plan choose&quot; above, then rebuild.</p>
          ) : null}
        </section>
      ) : null}

      {shown ? (
        <section aria-labelledby="results-h" className="flex flex-col gap-3">
          <h2
            id="results-h"
            ref={resultsRef}
            tabIndex={-1}
            className="text-xl font-bold"
          >
            Compare your plans
          </h2>
          <p className="text-sm text-ink-muted">
            Built {shown.created_at ? formatDate(shown.created_at) : "recently"}
            .
            {shown.plans.some((p) => p.demo_data)
              ? " Uses synthetic demo data."
              : ""}{" "}
            Estimates: verify costs, availability and lease rules.
          </p>
          {autoNote ? (
            <p className="font-bold">
              <span aria-hidden="true">✓ </span>
              {autoNote} <Link href="/dashboard">See your dashboard</Link>
            </p>
          ) : null}
          {shown.status === "infeasible" &&
          shown.minimum_known_cost_cents != null ? (
            <p className="panel border-2 border-tomato p-3 font-bold">
              <span aria-hidden="true">⚠ </span>
              The lowest cost we could verify is{" "}
              {formatUsd(shown.minimum_known_cost_cents)} a month, which is{" "}
              {formatUsd(shown.shortfall_cents ?? 0)} over your budget. Raise
              your budget or lower costs in{" "}
              <Link href="/onboarding">your answers</Link>.
            </p>
          ) : null}
          <PlanComparison plans={shown.plans} />
          <Explain term="how plans are chosen">
            The savings plan takes the home with the lowest effective cost and
            the cheapest valid meal plan. The balanced plan takes the top-ranked
            home. The comfort plan weighs commute and your preferences more and
            allows more meal variety. If two plans come out the same, we show
            one.
          </Explain>
        </section>
      ) : !running ? (
        <p className="panel p-4">
          No plans yet. Choose &quot;Build my plans&quot; to see up to three
          options.
        </p>
      ) : null}

      {earlier.length ? (
        <section aria-labelledby="hist-h" className="flex flex-col gap-2">
          <h2 id="hist-h" className="text-xl font-bold">
            Earlier plans
          </h2>
          <ul className="flex flex-col gap-2">
            {earlier.map((run) => (
              <li
                key={run.id}
                className="flex flex-col gap-1 border-t border-mist pt-2"
              >
                <p className="font-bold">
                  {run.created_at ? formatDate(run.created_at) : "Earlier"}
                  {run.kind === "replace_meal"
                    ? ", after you replaced a meal"
                    : ""}
                </p>
                <ul className="flex flex-wrap gap-x-4 gap-y-1">
                  {run.plans.map((p) => (
                    <li key={p.id}>
                      <Link href={`/plans/${p.id}`}>
                        {MODE_TITLE[p.mode]}: {formatUsd(p.expense_total_cents)}{" "}
                        a month
                      </Link>
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <div aria-live="polite" className="sr-only" data-testid="live-region">
        {announce}
      </div>
    </div>
  );
}
