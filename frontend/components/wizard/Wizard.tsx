"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api";
import {
  emptyDraft,
  incompleteExpenses,
  loadLocalDraft,
  saveLocalDraft,
  sendableDraft,
  upsertExpense,
} from "@/lib/draft";
import type { BudgetResponse, CostDefault, ExpenseInput, ProfileDraft, StepKey } from "@/lib/types";
import { formatUsd } from "@/lib/money";
import { AmountInput } from "@/components/ui/AmountInput";
import { BudgetBar, budgetSummarySentence } from "@/components/ui/BudgetBar";
import { ExpenseField, type ExpenseFieldConfig } from "@/components/ui/ExpenseField";
import { Checkbox, CheckboxGroup, Explain, RadioGroup } from "./fields";

const STEPS: { key: StepKey | "review"; name: string }[] = [
  { key: "budget", name: "Budget" },
  { key: "housing", name: "Housing" },
  { key: "diet", name: "Food" },
  { key: "living_costs", name: "Living costs" },
  { key: "review", name: "Review" },
];

const LIVING: ExpenseFieldConfig[] = [
  { category: "utilities", label: "Utilities", period: "monthly", sliderMax: 30_000, step: 500, chips: [0, 5_000, 7_500] },
  { category: "internet", label: "Internet", period: "monthly", sliderMax: 15_000, step: 500, chips: [0, 3_000, 5_000] },
  { category: "phone", label: "Phone", period: "monthly", sliderMax: 15_000, step: 100, chips: [1_500, 2_500, 4_000] },
  { category: "transport", label: "Transport", period: "monthly", sliderMax: 30_000, step: 500, chips: [0, 2_500, 5_000], help: "Bus, gas, parking, rideshare. We don't assume any pass is free." },
  { category: "laundry", label: "Laundry", period: "monthly", sliderMax: 10_000, step: 500, chips: [0, 1_500, 2_500] },
  { category: "household", label: "Household items", period: "monthly", sliderMax: 15_000, step: 500, chips: [0, 2_000, 4_000] },
  { category: "healthcare", label: "Healthcare and insurance", period: "monthly", sliderMax: 50_000, step: 500, chips: [0, 5_000, 10_000] },
  { category: "personal", label: "Personal", period: "monthly", sliderMax: 20_000, step: 500, chips: [0, 2_500, 5_000] },
  { category: "leisure", label: "Leisure", period: "monthly", sliderMax: 30_000, step: 500, chips: [0, 2_500, 5_000] },
  { category: "other_obligations", label: "Other obligations", period: "monthly", sliderMax: 100_000, step: 500, chips: [0] },
];
const TUITION: ExpenseFieldConfig = {
  category: "tuition_debt",
  label: "Tuition and debt payments",
  period: "monthly",
  sliderMax: 300_000,
  step: 2_500,
  chips: [0],
};
const GROCERIES: ExpenseFieldConfig = {
  category: "groceries",
  label: "Groceries for your weekday meals",
  period: "monthly",
  sliderMax: 80_000,
  step: 500,
  chips: [15_000, 25_000, 35_000],
  help: "Your own estimate for now. The meal planner will replace this with a priced grocery list.",
};

type Errors = Record<string, string>; // field DOM id -> message

const SERVER_FIELD_TO_ID: Record<string, string> = {
  "budget.monthly_budget_cents": "budget-monthly-text",
  "budget.savings_target_cents": "budget-savings-text",
  "budget": "budget-monthly-text",
  "housing": "housing-mode",
  "housing.current_rent_cents": "housing-rent-text",
  "housing.max_rent_cents": "housing-maxrent-text",
  "diet": "diet-adult",
  "diet.calorie_target": "diet-calories-text",
  "diet.protein_target_g": "diet-protein-text",
};

function validateStep(step: StepKey | "review", d: ProfileDraft): Errors {
  const e: Errors = {};
  if (step === "budget" || step === "review") {
    if (d.budget.monthly_budget_cents === null)
      e["budget-monthly-text"] = "Enter how much you have to spend each month.";
    else if (
      d.budget.savings_target_cents !== null &&
      d.budget.savings_target_cents >= d.budget.monthly_budget_cents
    )
      e["budget-savings-text"] =
        "Your savings target is as large as your whole budget. Lower the savings target.";
  }
  if (step === "housing" || step === "review") {
    if (d.housing.mode === null) e["housing-mode"] = "Choose whether you already have housing.";
    if (d.housing.mode === "existing" && d.housing.current_rent_cents === null)
      e["housing-rent-text"] = "Enter your current rent, or choose to search for housing.";
    if (d.housing.mode === "search" && d.housing.max_rent_cents === null)
      e["housing-maxrent-text"] = "Enter the most you'd pay in rent each month.";
    if (
      d.budget.monthly_budget_cents !== null &&
      ((d.housing.mode === "existing" && (d.housing.current_rent_cents ?? 0) > d.budget.monthly_budget_cents) ||
        (d.housing.mode === "search" && (d.housing.max_rent_cents ?? 0) > d.budget.monthly_budget_cents))
    ) {
      const id = d.housing.mode === "existing" ? "housing-rent-text" : "housing-maxrent-text";
      e[id] = "Rent is higher than your monthly budget. Raise your budget or lower the rent.";
    }
  }
  if (step === "diet" || step === "review") {
    if (!d.diet.adult_confirmed) e["diet-adult"] = "This planner is for adults 18 and over. Confirm to continue.";
    if (!d.diet.use_general_targets && d.diet.calorie_target === null)
      e["diet-targets"] = "Enter a calorie target, or choose to use general adult targets.";
    if (incompleteExpenses(d.expenses).includes("groceries"))
      e["expense-groceries-text"] = "Enter a grocery amount, or choose \"I don't know\".";
  }
  if (step === "living_costs" || step === "review") {
    for (const c of incompleteExpenses(d.expenses)) {
      if (c !== "groceries") e[`expense-${c}-text`] = "Enter an amount, or choose \"I don't know\".";
    }
  }
  return e;
}

export function Wizard() {
  const router = useRouter();
  const [draft, setDraft] = useState<ProfileDraft | null>(null);
  const [version, setVersion] = useState<number | null>(null);
  const [step, setStep] = useState(0);
  const [errors, setErrors] = useState<Errors>({});
  const [summaryVisible, setSummaryVisible] = useState(false);
  const [defaults, setDefaults] = useState<Record<string, CostDefault>>({});
  const [preview, setPreview] = useState<BudgetResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [announce, setAnnounce] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveState, setSaveState] = useState<string>("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const firstRender = useRef(true);

  // ---------------------------------------------------------------- load
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const unis = await api.universities();
        const utd = unis.items[0];
        if (!utd) throw new Error("no campus");
        const cd = await api.costDefaults(utd.id).catch(() => ({ items: [] as CostDefault[] }));
        if (cancelled) return;
        setDefaults(Object.fromEntries(cd.items.map((c) => [c.category, c])));

        let loaded: ProfileDraft | null = null;
        let ver: number | null = null;
        try {
          const p = await api.getProfile();
          const { version: v, ...rest } = p;
          loaded = rest;
          ver = v;
        } catch (err) {
          if (!(err instanceof ApiError && err.status === 404)) throw err;
        }
        const local = loadLocalDraft();
        // A newer unsaved local draft wins over the last server copy.
        if (local && (ver === null || (local.version ?? 0) >= ver)) {
          loaded = { ...local.d, university_id: utd.id };
        }
        if (cancelled) return;
        setDraft(loaded ?? emptyDraft(utd.id));
        setVersion(ver);
      } catch {
        if (!cancelled) setLoadError("We couldn't load your answers. Check your connection and reload.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // ---------------------------------------------------------------- autosave draft locally
  useEffect(() => {
    if (draft) saveLocalDraft(draft, version);
  }, [draft, version]);

  // ---------------------------------------------------------------- live preview (debounced)
  useEffect(() => {
    if (!draft || draft.budget.monthly_budget_cents === null) return;
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      const { completed_steps: _ignored, ...rest } = sendableDraft(draft);
      void _ignored;
      api
        .preview(rest, ctrl.signal)
        .then((r) => {
          setPreview(r);
          setPreviewError(null);
        })
        .catch((err: unknown) => {
          if (ctrl.signal.aborted) return;
          setPreviewError(err instanceof ApiError ? err.body.message : "Live summary unavailable.");
        });
    }, 250);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [draft]);

  // Announce the new total politely, without moving focus, after the user pauses.
  useEffect(() => {
    if (!preview) return;
    const t = setTimeout(() => setAnnounce(budgetSummarySentence(preview.result)), 900);
    return () => clearTimeout(t);
  }, [preview]);

  // Move focus to the step heading on step change (not on first load).
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    headingRef.current?.focus();
  }, [step]);

  const update = useCallback((fn: (d: ProfileDraft) => ProfileDraft) => {
    setDraft((d) => (d ? fn(d) : d));
  }, []);
  const setExpense = useCallback(
    (e: ExpenseInput) => update((d) => ({ ...d, expenses: upsertExpense(d.expenses, e) })),
    [update],
  );
  const expense = (cat: string) => draft?.expenses.find((e) => e.category === cat);

  const current = STEPS[step];

  const saveToServer = async (d: ProfileDraft): Promise<boolean> => {
    setSaving(true);
    setSaveState("Saving…");
    try {
      const out = await api.putProfile(sendableDraft(d), version);
      setVersion(out.version);
      setSaveState("Saved");
      return true;
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.body.code === "version_conflict") {
          setErrors({ _form: err.body.message });
        } else {
          const mapped: Errors = {};
          for (const [k, v] of Object.entries(err.body.field_errors)) {
            const id = SERVER_FIELD_TO_ID[k] ?? (k.startsWith("expenses.") ? `expense-${k.split(".")[1]}-text` : "_form");
            mapped[id] = v;
          }
          setErrors(Object.keys(mapped).length ? mapped : { _form: err.body.message });
        }
      } else {
        setErrors({ _form: "We couldn't save. Your answers are kept on this device; try again." });
      }
      setSummaryVisible(true);
      setSaveState("");
      requestAnimationFrame(() => summaryRef.current?.focus());
      return false;
    } finally {
      setSaving(false);
    }
  };

  const goTo = async (next: number) => {
    if (!draft) return;
    if (next > step) {
      const errs = validateStep(current.key, draft);
      setErrors(errs);
      if (Object.keys(errs).length) {
        setSummaryVisible(true);
        requestAnimationFrame(() => summaryRef.current?.focus());
        return;
      }
      const done = current.key === "review" ? [] : [current.key as StepKey];
      const nextDraft = {
        ...draft,
        completed_steps: Array.from(new Set([...draft.completed_steps, ...done])),
      };
      setDraft(nextDraft);
      if (!(await saveToServer(nextDraft))) return;
    } else {
      setErrors({});
    }
    setSummaryVisible(false);
    setStep(next);
  };

  const finish = async () => {
    if (!draft) return;
    const errs = validateStep("review", draft);
    setErrors(errs);
    if (Object.keys(errs).length) {
      setSummaryVisible(true);
      requestAnimationFrame(() => summaryRef.current?.focus());
      return;
    }
    const finalDraft: ProfileDraft = {
      ...draft,
      completed_steps: ["budget", "housing", "diet", "living_costs"],
    };
    if (await saveToServer(finalDraft)) router.push("/plans?auto=1");
  };

  const errorFor = (id: string) => (summaryVisible ? errors[id] ?? null : null);
  const budget = draft?.budget;
  const typical = (cat: string) => defaults[cat];

  const shownPreview = budget?.monthly_budget_cents == null ? null : preview;
  const sidebar = useMemo(
    () => (
      <aside aria-labelledby="live-summary" className="panel flex flex-col gap-3 p-4 min-[900px]:sticky min-[900px]:top-4">
        <h2 id="live-summary" className="text-lg font-bold">
          Your month so far
        </h2>
        <BudgetBar result={shownPreview?.result ?? null} />
        {previewError ? <p className="field-error">{previewError}</p> : null}
        {shownPreview?.sources.some((s) => s.is_fixture) ? (
          <p className="text-sm text-ink-muted">Includes demo estimates, not real UTD figures.</p>
        ) : null}
      </aside>
    ),
    [shownPreview, previewError],
  );

  if (loadError) {
    return (
      <p role="alert" className="field-error">
        {loadError}
      </p>
    );
  }
  if (!draft || !budget) {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <p className="text-ink-muted">Loading your answers…</p>
        <div className="h-64 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }

  const errorEntries = Object.entries(errors);

  return (
    <div className="flex flex-col gap-6">
      <nav aria-label="Steps">
        <ol className="flex flex-wrap gap-2 text-sm">
          {STEPS.map((s, i) => (
            <li
              key={s.key}
              aria-current={i === step ? "step" : undefined}
              className={`rounded-[var(--radius-control)] border-2 px-3 py-1 ${
                i === step ? "border-pine bg-pine text-on-pine font-bold" : "border-mist"
              }`}
            >
              <span className="sr-only">Step </span>
              {i + 1}
              <span className="sr-only"> of {STEPS.length}</span>. {s.name}
              {draft.completed_steps.includes(s.key as StepKey) && i !== step ? (
                <span> ✓<span className="sr-only"> done</span></span>
              ) : null}
            </li>
          ))}
        </ol>
      </nav>

      <div className="grid grid-cols-1 gap-6 min-[900px]:grid-cols-[minmax(0,1fr)_360px] min-[900px]:items-start">
        <form
          noValidate
          className="flex min-w-0 flex-col gap-6"
          onSubmit={(e) => {
            e.preventDefault();
            if (current.key === "review") void finish();
            else void goTo(step + 1);
          }}
        >
          <h1 ref={headingRef} tabIndex={-1} className="text-2xl font-bold">
            Step {step + 1} of {STEPS.length}: {current.name}
          </h1>

          {summaryVisible && errorEntries.length ? (
            <div ref={summaryRef} tabIndex={-1} role="alert" className="rounded-[var(--radius-panel)] border-2 border-tomato p-4" aria-labelledby="err-title">
              <h2 id="err-title" className="font-bold text-tomato">
                <span aria-hidden="true">⚠ </span>
                {errorEntries.length === 1 ? "1 answer needs fixing" : `${errorEntries.length} answers need fixing`}
              </h2>
              <ul className="mt-2 list-disc pl-6">
                {errorEntries.map(([id, msg]) => (
                  <li key={id}>
                    {id === "_form" ? (
                      msg
                    ) : (
                      <a
                        href={`#${id}`}
                        className="underline underline-offset-4"
                        onClick={(e) => {
                          e.preventDefault();
                          const el = document.getElementById(id);
                          el?.focus();
                          el?.scrollIntoView({ block: "center" });
                        }}
                      >
                        {msg}
                      </a>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {current.key === "budget" ? (
            <>
              <AmountInput
                id="budget-monthly"
                label="Money you have to spend, per month"
                hint="What's available after income or aid, not your total income. Don't count savings you already put aside."
                value={budget.monthly_budget_cents}
                onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, monthly_budget_cents: v } }))}
                sliderMin={0}
                sliderMax={300_000}
                step={2_500}
                min={100}
                max={5_000_000}
                spokenUnit="per month"
                chips={[80_000, 100_000, 150_000]}
                error={errorFor("budget-monthly-text")}
                required
              />
              <RadioGroup
                legend="What should this budget cover?"
                name="scope"
                value={budget.scope}
                options={[
                  ["living_only", "Living costs only"],
                  ["all_expenses", "Everything, including tuition and debt"],
                ]}
                onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, scope: v } }))}
                hint="Choose living costs only if tuition is paid separately, for example by aid or family."
              />
              <AmountInput
                id="budget-savings"
                label="Minimum savings, per month (optional)"
                hint="Set aside before anything else. It's never counted as spending."
                value={budget.savings_target_cents}
                onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, savings_target_cents: v } }))}
                sliderMin={0}
                sliderMax={50_000}
                step={1_000}
                max={5_000_000}
                spokenUnit="per month"
                chips={[0, 5_000, 10_000]}
                error={errorFor("budget-savings-text")}
              />
              <section aria-labelledby="upfront-h" className="panel flex flex-col gap-4 p-4">
                <h2 id="upfront-h" className="text-lg font-bold">
                  One-time move-in cash (optional)
                </h2>
                <p className="text-sm text-ink-muted">
                  Kept separate from your monthly budget, so a deposit never looks like a monthly cost.
                </p>
                <AmountInput
                  id="budget-upfront"
                  label="Cash available for moving in, one time"
                  value={budget.upfront_cash_cents}
                  onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, upfront_cash_cents: v } }))}
                  sliderMin={0}
                  sliderMax={500_000}
                  step={5_000}
                  max={60_000_000}
                  spokenUnit="one time"
                />
                <AmountInput
                  id="budget-deposit"
                  label="Security deposit, one time"
                  value={budget.deposit_cents}
                  onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, deposit_cents: v } }))}
                  sliderMin={0}
                  sliderMax={200_000}
                  step={2_500}
                  max={2_000_000}
                  spokenUnit="one time"
                />
                <AmountInput
                  id="budget-fees"
                  label="Application and move-in fees, one time"
                  value={budget.move_in_fees_cents}
                  onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, move_in_fees_cents: v } }))}
                  sliderMin={0}
                  sliderMax={100_000}
                  step={2_500}
                  max={2_000_000}
                  spokenUnit="one time"
                />
                <Checkbox
                  id="budget-firstmonth"
                  checked={budget.first_month_rent_due_upfront}
                  onChange={(v) => update((d) => ({ ...d, budget: { ...d.budget, first_month_rent_due_upfront: v } }))}
                >
                  First month&apos;s rent is due at move-in
                </Checkbox>
              </section>
            </>
          ) : null}

          {current.key === "housing" ? (
            <>
              <RadioGroup
                id="housing-mode"
                legend="Do you already have housing?"
                name="housing-mode"
                value={draft.housing.mode}
                options={[
                  ["existing", "Yes, I have a place"],
                  ["search", "No, I'm looking"],
                ]}
                onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, mode: v } }))}
                error={errorFor("housing-mode")}
              />
              {draft.housing.mode === "existing" ? (
                <>
                  <AmountInput
                    id="housing-rent"
                    label="Your rent, per month"
                    hint="Your share only, if you split rent."
                    value={draft.housing.current_rent_cents}
                    onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, current_rent_cents: v } }))}
                    sliderMin={0}
                    sliderMax={200_000}
                    step={2_500}
                    max={2_000_000}
                    spokenUnit="per month"
                    error={errorFor("housing-rent-text")}
                    required
                  />
                  <RadioGroup
                    legend="Are utilities included in your rent?"
                    name="housing-util"
                    value={draft.housing.utilities_included}
                    options={[
                      ["yes", "Yes"],
                      ["no", "No"],
                      ["unknown", "Not sure"],
                    ]}
                    onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, utilities_included: v } }))}
                    hint="If yes, we won't count utilities twice."
                  />
                </>
              ) : null}
              {draft.housing.mode === "search" ? (
                <>
                  <p className="prose-width rounded-[var(--radius-control)] bg-mist p-3 text-sm">
                    Housing suggestions arrive in a later update. Until then, your plan uses your maximum
                    rent, so the numbers stay on the safe side.
                  </p>
                  <AmountInput
                    id="housing-maxrent"
                    label="Most you'd pay in rent, per month"
                    hint="Your share only."
                    value={draft.housing.max_rent_cents}
                    onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, max_rent_cents: v } }))}
                    sliderMin={0}
                    sliderMax={200_000}
                    step={2_500}
                    max={2_000_000}
                    spokenUnit="per month"
                    chips={[50_000, 70_000, 90_000]}
                    error={errorFor("housing-maxrent-text")}
                    required
                  />
                  <CheckboxGroup
                    legend="Room type you'd accept"
                    values={draft.housing.room_types}
                    options={[
                      ["private_bedroom", "Private bedroom"],
                      ["shared_bedroom", "Shared bedroom"],
                    ]}
                    onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, room_types: v } }))}
                  />
                  <AmountInput
                    id="housing-occupants"
                    kind="number"
                    label="Most people in the unit, including you"
                    value={draft.housing.max_occupants}
                    onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, max_occupants: v } }))}
                    sliderMin={1}
                    sliderMax={8}
                    step={1}
                    min={1}
                    max={8}
                    unit="people"
                    spokenUnit="people"
                  />
                  <AmountInput
                    id="housing-commute"
                    kind="number"
                    label="Longest acceptable commute to campus, one way"
                    value={draft.housing.max_commute_minutes}
                    onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, max_commute_minutes: v } }))}
                    sliderMin={5}
                    sliderMax={60}
                    step={5}
                    min={5}
                    max={120}
                    unit="min"
                    spokenUnit="minutes"
                    chips={[15, 30, 45]}
                  />
                  <div className="flex flex-col gap-2">
                    <label htmlFor="housing-movein" className="font-bold">
                      Expected move-in date (optional)
                    </label>
                    <input
                      id="housing-movein"
                      type="date"
                      className="field-input max-w-xs"
                      value={draft.housing.move_in_date ?? ""}
                      onChange={(e) =>
                        update((d) => ({ ...d, housing: { ...d.housing, move_in_date: e.target.value || null } }))
                      }
                    />
                  </div>
                </>
              ) : null}
              <CheckboxGroup
                legend="How you'll get to campus"
                values={draft.housing.transport_modes}
                options={[
                  ["walk", "Walk"],
                  ["bike", "Bike"],
                  ["transit", "Bus or train"],
                  ["car", "Car"],
                  ["rideshare", "Rideshare"],
                ]}
                onChange={(v) => update((d) => ({ ...d, housing: { ...d.housing, transport_modes: v } }))}
              />
            </>
          ) : null}

          {current.key === "diet" ? (
            <>
              <Checkbox
                id="diet-adult"
                checked={draft.diet.adult_confirmed}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, adult_confirmed: v } }))}
                error={errorFor("diet-adult")}
              >
                I&apos;m 18 or older
              </Checkbox>
              <ExpenseField
                config={GROCERIES}
                value={expense("groceries")}
                onChange={setExpense}
                campusDefault={typical("groceries")}
                error={errorFor("expense-groceries-text")}
              />
              <AmountInput
                id="diet-weekend"
                label="Weekend food, per week"
                hint="The meal plan covers weekdays. This covers Saturday and Sunday. Leave it empty if you're not sure; we'll say it's not included."
                value={draft.diet.weekend_food_allowance_cents}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, weekend_food_allowance_cents: v } }))}
                sliderMin={0}
                sliderMax={15_000}
                step={500}
                max={2_000_000}
                spokenUnit="per week"
                chips={[2_000, 4_000, 6_000]}
              />
              <RadioGroup
                legend="Meals per day"
                name="meals"
                value={draft.diet.meals_per_day}
                options={[
                  [2, "2"],
                  [3, "3"],
                  [4, "4"],
                  [5, "5"],
                ]}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, meals_per_day: v } }))}
                hint={`${draft.diet.plan_days} days × ${draft.diet.meals_per_day} meals = ${draft.diet.plan_days * draft.diet.meals_per_day} planned meals.`}
              />
              <CheckboxGroup
                legend="Dietary rules"
                values={draft.diet.dietary_rules}
                options={[
                  ["halal", "Halal"],
                  ["kosher", "Kosher"],
                  ["vegetarian", "Vegetarian"],
                  ["vegan", "Vegan"],
                ]}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, dietary_rules: v } }))}
                hint="Halal and kosher items need verified certification. Items with unknown certification are left out."
              />
              <CheckboxGroup
                legend="Allergies"
                values={draft.diet.allergies}
                options={[
                  ["peanut", "Peanut"],
                  ["tree_nut", "Tree nuts"],
                  ["milk", "Milk"],
                  ["egg", "Egg"],
                  ["wheat", "Wheat"],
                  ["soy", "Soy"],
                  ["fish", "Fish"],
                  ["shellfish", "Shellfish"],
                  ["sesame", "Sesame"],
                ]}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, allergies: v } }))}
                hint="We can't guarantee against cross-contact. Always check labels."
              />
              <fieldset id="diet-targets" tabIndex={-1} className="panel flex flex-col gap-4 p-4">
                <legend className="sr-only">Nutrition targets</legend>
                <p className="text-lg font-bold" aria-hidden="true">
                  Nutrition targets
                </p>
                <Checkbox
                  id="diet-general"
                  checked={draft.diet.use_general_targets}
                  onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, use_general_targets: v } }))}
                  error={errorFor("diet-targets")}
                >
                  Use general adult targets (about 2,000 calories a day). These are general planning figures,
                  not medical or weight-loss advice.
                </Checkbox>
                <AmountInput
                  id="diet-calories"
                  kind="number"
                  label="Calorie target, per day (optional)"
                  value={draft.diet.calorie_target}
                  onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, calorie_target: v } }))}
                  sliderMin={1_400}
                  sliderMax={3_500}
                  step={50}
                  min={1_400}
                  max={4_000}
                  unit="kcal"
                  spokenUnit="calories per day"
                  hint="Between 1,400 and 4,000. Outside that range, please talk to a dietitian."
                />
                <AmountInput
                  id="diet-protein"
                  kind="number"
                  label="Protein target, per day (optional)"
                  value={draft.diet.protein_target_g}
                  onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, protein_target_g: v } }))}
                  sliderMin={0}
                  sliderMax={200}
                  step={5}
                  max={250}
                  unit="g"
                  spokenUnit="grams per day"
                />
              </fieldset>
              <AmountInput
                id="diet-cooking"
                kind="number"
                label="Most time you want to cook a meal (optional)"
                value={draft.diet.max_cooking_minutes}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, max_cooking_minutes: v } }))}
                sliderMin={5}
                sliderMax={90}
                step={5}
                min={5}
                max={180}
                unit="min"
                spokenUnit="minutes"
                chips={[15, 30, 45]}
              />
              <CheckboxGroup
                legend="Kitchen equipment you have"
                values={draft.diet.appliances}
                options={[
                  ["stove", "Stove"],
                  ["oven", "Oven"],
                  ["microwave", "Microwave"],
                  ["rice_cooker", "Rice cooker"],
                  ["air_fryer", "Air fryer"],
                  ["fridge", "Fridge"],
                  ["freezer", "Freezer"],
                ]}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, appliances: v } }))}
                hint="Tick everything you have. Meals that need something you don't tick are left out. Leave all empty if you have a normal kitchen."
              />
              <RadioGroup
                legend="How much repetition is OK?"
                name="repeat"
                value={draft.diet.repeat_tolerance}
                options={[
                  ["low", "Mix it up"],
                  ["medium", "Some repeats"],
                  ["high", "Same meals are fine"],
                ]}
                onChange={(v) => update((d) => ({ ...d, diet: { ...d.diet, repeat_tolerance: v } }))}
              />
            </>
          ) : null}

          {current.key === "living_costs" ? (
            <>
              <p className="prose-width text-ink-muted">
                Pick &quot;I don&apos;t know&quot; for anything you&apos;re unsure about. We&apos;ll use a labeled estimate and mark
                your plan provisional, never $0.
              </p>
              {[...LIVING, ...(budget.scope === "all_expenses" ? [TUITION] : [])].map((cfg) => (
                <ExpenseField
                  key={cfg.category}
                  config={cfg}
                  value={expense(cfg.category)}
                  onChange={setExpense}
                  campusDefault={typical(cfg.category)}
                  error={errorFor(`expense-${cfg.category}-text`)}
                />
              ))}
              {draft.housing.utilities_included === "yes" ? (
                <p className="text-sm">Your rent includes utilities, so the Utilities line isn&apos;t counted.</p>
              ) : null}
            </>
          ) : null}

          {current.key === "review" ? (
            <section aria-labelledby="review-h" className="flex flex-col gap-4">
              <h2 id="review-h" className="text-xl font-bold">
                Check your answers
              </h2>
              <dl className="panel grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-2 p-4">
                <dt>Monthly budget</dt>
                <dd className="money text-right font-bold">
                  {budget.monthly_budget_cents !== null ? formatUsd(budget.monthly_budget_cents) : "Not set"}
                </dd>
                <dt>Savings target</dt>
                <dd className="money text-right">
                  {budget.savings_target_cents !== null ? formatUsd(budget.savings_target_cents) : "None"}
                </dd>
                <dt>Housing</dt>
                <dd className="money text-right">
                  {draft.housing.mode === "existing"
                    ? `${formatUsd(draft.housing.current_rent_cents ?? 0)} rent`
                    : draft.housing.mode === "search"
                      ? `Looking, up to ${formatUsd(draft.housing.max_rent_cents ?? 0)}`
                      : "Not answered"}
                </dd>
                <dt>Meals</dt>
                <dd className="text-right">
                  {draft.diet.plan_days * draft.diet.meals_per_day} meals over {draft.diet.plan_days} days
                </dd>
              </dl>
              <Explain term="provisional">
                A provisional plan includes at least one cost you marked &quot;I don&apos;t know&quot;. We count a labeled
                estimate for it, on the high side, until you enter the real amount.
              </Explain>
            </section>
          ) : null}

          <div className="flex flex-wrap items-center gap-3 border-t border-mist pt-4">
            {step > 0 ? (
              <button type="button" className="btn btn-secondary" onClick={() => void goTo(step - 1)}>
                Back
              </button>
            ) : null}
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {current.key === "review" ? "Build my plan" : `Save and continue to ${STEPS[step + 1].name}`}
            </button>
            <span className="text-sm text-ink-muted" aria-hidden="true">
              {saveState}
            </span>
          </div>
        </form>

        {sidebar}
      </div>

      <div aria-live="polite" className="sr-only" data-testid="live-region">
        {announce}
      </div>
    </div>
  );
}
