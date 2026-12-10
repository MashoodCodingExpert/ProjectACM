import type { ExpenseInput, ProfileDraft } from "./types";

const DRAFT_KEY = "sb.draft";

export function emptyDraft(universityId: string): ProfileDraft {
  return {
    university_id: universityId,
    budget: {
      monthly_budget_cents: null,
      scope: "living_only",
      savings_target_cents: null,
      upfront_cash_cents: null,
      deposit_cents: null,
      move_in_fees_cents: null,
      first_month_rent_due_upfront: false,
      accept_midpoint_risk: false,
    },
    housing: {
      mode: null,
      current_rent_cents: null,
      utilities_included: "unknown",
      max_rent_cents: null,
      room_types: [],
      max_occupants: null,
      max_commute_minutes: null,
      transport_modes: [],
      move_in_date: null,
    },
    diet: {
      adult_confirmed: false,
      plan_days: 5,
      meals_per_day: 3,
      snacks: false,
      dietary_rules: [],
      allergies: [],
      disliked_ingredients: [],
      cuisine_tags: [],
      use_general_targets: false,
      calorie_target: null,
      protein_target_g: null,
      max_cooking_minutes: null,
      appliances: [],
      repeat_tolerance: "medium",
      weekend_food_allowance_cents: null,
    },
    expenses: [],
    completed_steps: [],
  };
}

export function saveLocalDraft(d: ProfileDraft, version: number | null): void {
  try {
    window.localStorage.setItem(DRAFT_KEY, JSON.stringify({ d, version }));
  } catch {
    /* storage full or disabled: the server copy is still saved on each step */
  }
}

export function loadLocalDraft(): { d: ProfileDraft; version: number | null } | null {
  try {
    const raw = window.localStorage.getItem(DRAFT_KEY);
    return raw ? (JSON.parse(raw) as { d: ProfileDraft; version: number | null }) : null;
  } catch {
    return null;
  }
}

export function clearLocalDraft(): void {
  window.localStorage.removeItem(DRAFT_KEY);
}

export function upsertExpense(list: ExpenseInput[], next: ExpenseInput): ExpenseInput[] {
  const rest = list.filter((e) => e.category !== next.category);
  return [...rest, next];
}

/** Expenses that the server would reject (amount mode but nothing entered yet). */
export function incompleteExpenses(list: ExpenseInput[]): string[] {
  return list
    .filter(
      (e) =>
        (e.status === "fixed" || e.status === "estimated") &&
        (e.amount_cents === null || e.amount_cents === undefined) &&
        (e.lower_cents === null || e.lower_cents === undefined),
    )
    .map((e) => e.category);
}

/** What the server accepts: drop amount-mode lines that have no amount yet. */
export function sendableDraft(d: ProfileDraft): ProfileDraft {
  const bad = new Set(incompleteExpenses(d.expenses));
  return { ...d, expenses: d.expenses.filter((e) => !bad.has(e.category)) };
}
