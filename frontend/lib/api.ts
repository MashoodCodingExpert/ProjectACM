import type {
  AiMealsOut,
  AlternativesOut,
  ApiErrorBody,
  PlanDetail,
  PlanJob,
  PlanRun,
  BudgetResponse,
  CostDefault,
  FoodPlanOut,
  HousingRankResult,
  PropertyDetails,
  ProfileDraft,
  ProfileOut,
  University,
} from "./types";

const TOKEN_KEY = "sb.token";

export class ApiError extends Error {
  constructor(
    public status: number,
    public body: ApiErrorBody,
  ) {
    super(body.message);
  }
}

function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function clearSession(): void {
  window.localStorage.removeItem(TOKEN_KEY);
}

async function ensureSession(): Promise<string> {
  const existing = getToken();
  if (existing) return existing;
  const res = await fetch("/api/v1/auth/session", { method: "POST" });
  if (!res.ok) throw await toError(res);
  const { token } = (await res.json()) as { token: string };
  window.localStorage.setItem(TOKEN_KEY, token);
  return token;
}

async function toError(res: Response): Promise<ApiError> {
  let body: ApiErrorBody;
  try {
    body = (await res.json()) as ApiErrorBody;
  } catch {
    body = {
      code: "network_error",
      message:
        "We couldn't reach the server. Check your connection and try again.",
      field_errors: {},
      retryable: true,
    };
  }
  return new ApiError(res.status, body);
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  opts: { auth?: boolean; signal?: AbortSignal } = { auth: true },
): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (opts.auth !== false)
    headers.set("Authorization", `Bearer ${await ensureSession()}`);
  let res = await fetch(`/api/v1${path}`, {
    ...init,
    headers,
    signal: opts.signal,
  });
  if (res.status === 401 && opts.auth !== false) {
    // The stored session expired or was deleted: start a fresh one once.
    clearSession();
    headers.set("Authorization", `Bearer ${await ensureSession()}`);
    res = await fetch(`/api/v1${path}`, {
      ...init,
      headers,
      signal: opts.signal,
    });
  }
  if (!res.ok) throw await toError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  universities: () =>
    request<{ items: University[]; demo_mode: boolean }>(
      "/universities",
      {},
      { auth: false },
    ),
  costDefaults: (universityId: string) =>
    request<{ items: CostDefault[] }>(
      `/universities/${universityId}/cost-defaults`,
      {},
      { auth: false },
    ),
  getProfile: () => request<ProfileOut>("/profile"),
  putProfile: (draft: ProfileDraft, expectedVersion: number | null) =>
    request<ProfileOut>("/profile", {
      method: "PUT",
      body: JSON.stringify({ ...draft, expected_version: expectedVersion }),
    }),
  preview: (
    draft: Omit<ProfileDraft, "completed_steps">,
    signal?: AbortSignal,
  ) =>
    request<BudgetResponse>(
      "/budget/preview",
      { method: "POST", body: JSON.stringify(draft) },
      { auth: true, signal },
    ),
  budget: () => request<BudgetResponse>("/budget"),
  deleteAccount: () => request<void>("/account", { method: "DELETE" }),
  createFoodPlan: (body: { mode: string; weekly_cap_cents: number | null }) =>
    request<{ id: string; status: string }>("/food-plans", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  foodPlan: (id: string) => request<FoodPlanOut>(`/food-plans/${id}`),
  latestFoodPlan: () => request<FoodPlanOut>("/food-plans/latest"),
  aiMealsStatus: () =>
    request<{ available: boolean; provider: "gemini" | "claude" | null }>(
      "/ai-meals/status",
    ),
  suggestAiMeals: () => request<AiMealsOut>("/ai-meals", { method: "POST" }),
  rankHousing: (body: {
    weights?: Record<string, number> | null;
    prefer_utilities_included?: boolean;
  }) =>
    request<HousingRankResult>("/housing/rank", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  property: (id: string) =>
    request<PropertyDetails>(`/housing/properties/${id}`),
  me: () =>
    request<{ user_id: string; role: string; demo_mode: boolean }>("/me"),
  foodAlternatives: (id: string, day: number, slot: number) =>
    request<AlternativesOut>(
      `/food-plans/${id}/alternatives?day=${day}&slot=${slot}`,
    ),
  replaceFoodMeal: (
    id: string,
    body: { day: number; slot: number; selected_recipe_id: string },
  ) =>
    request<{ id: string; status: string; job_id: string }>(
      `/food-plans/${id}/replace-meal`,
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  createPlans: (body: {
    profile_version?: number | null;
    locks?: {
      housing_listing_id?: string | null;
      grocery_weekly_cap_cents?: number | null;
    };
    idempotency_key?: string;
  }) =>
    request<{ job_id: string; status: string; created: boolean }>("/plans", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  planJob: (id: string) => request<PlanJob>(`/plan-jobs/${id}`),
  cancelPlanJob: (id: string) =>
    request<PlanJob>(`/plan-jobs/${id}/cancel`, { method: "POST" }),
  planHistory: (cursor?: string | null) =>
    request<{ items: PlanRun[]; next_cursor: string | null }>(
      `/plans${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`,
    ),
  plan: (id: string) => request<PlanDetail>(`/plans/${id}`),
  choosePlan: (id: string) =>
    request<{ chosen_plan_id: string }>(`/plans/${id}/choose`, {
      method: "POST",
    }),
  planAlternatives: (id: string, day: number, slot: number) =>
    request<AlternativesOut>(
      `/plans/${id}/alternatives?day=${day}&slot=${slot}`,
    ),
  replacePlanMeal: (
    id: string,
    body: {
      day: number;
      slot: number;
      selected_recipe_id: string;
      idempotency_key?: string;
    },
  ) =>
    request<{ job_id: string; status: string }>(`/plans/${id}/replace-meal`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  selectFoodPlan: (id: string) =>
    request<FoodPlanOut>(`/food-plans/${id}/select`, { method: "POST" }),
};
