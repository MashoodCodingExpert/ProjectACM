// Mirrors backend/app/schemas. Keep in sync when the API changes.

export type ExpenseStatus =
  | "fixed"
  | "estimated"
  | "unknown"
  | "not_applicable";
export type Period = "monthly" | "weekly";

export interface ExpenseInput {
  category: string;
  status: ExpenseStatus;
  amount_cents?: number | null;
  lower_cents?: number | null;
  upper_cents?: number | null;
  period?: Period;
  locked?: boolean;
  source?: "user" | "campus_default";
}

export interface BudgetSection {
  monthly_budget_cents: number | null;
  scope: "living_only" | "all_expenses";
  savings_target_cents: number | null;
  upfront_cash_cents: number | null;
  deposit_cents: number | null;
  move_in_fees_cents: number | null;
  first_month_rent_due_upfront: boolean;
  accept_midpoint_risk: boolean;
}

export interface HousingSection {
  mode: "existing" | "search" | null;
  current_rent_cents: number | null;
  utilities_included: "yes" | "no" | "unknown";
  max_rent_cents: number | null;
  room_types: ("private_bedroom" | "shared_bedroom")[];
  max_occupants: number | null;
  max_commute_minutes: number | null;
  transport_modes: ("walk" | "bike" | "transit" | "car" | "rideshare")[];
  move_in_date: string | null;
}

export interface DietSection {
  adult_confirmed: boolean;
  plan_days: number;
  meals_per_day: number;
  snacks: boolean;
  dietary_rules: ("halal" | "kosher" | "vegetarian" | "vegan")[];
  allergies: string[];
  disliked_ingredients: string[];
  cuisine_tags: string[];
  use_general_targets: boolean;
  calorie_target: number | null;
  protein_target_g: number | null;
  max_cooking_minutes: number | null;
  appliances: string[];
  repeat_tolerance: "low" | "medium" | "high";
  weekend_food_allowance_cents: number | null;
}

export type StepKey = "budget" | "housing" | "diet" | "living_costs";

export interface ProfileDraft {
  university_id: string;
  budget: BudgetSection;
  housing: HousingSection;
  diet: DietSection;
  expenses: ExpenseInput[];
  completed_steps: StepKey[];
}

export interface ProfileOut extends ProfileDraft {
  version: number;
}

export interface BudgetLine {
  category: string;
  label: string;
  group: string;
  status: ExpenseStatus;
  basis: string;
  counted_cents: number | null;
  low_cents: number | null;
  high_cents: number | null;
  period_entered: Period;
  conversion_note: string | null;
  locked: boolean;
  note: string | null;
}

export interface BarSegment {
  key: string;
  label: string;
  cents: number;
  fill: "fixed" | "estimated" | "unknown";
  has_unknown: boolean;
}

export interface BudgetResult {
  algorithm_version: string;
  currency: "USD";
  monthly_budget_cents: number;
  scope: string;
  expense_total_cents: number;
  expense_total_low_cents: number;
  savings_target_cents: number | null;
  surplus_cents: number;
  after_savings_cents: number;
  over_budget_cents: number;
  savings_gap_cents: number;
  status: "fits" | "savings_missed" | "over_budget";
  provisional: boolean;
  provisional_reasons: string[];
  lines: BudgetLine[];
  segments: BarSegment[];
  upfront: {
    upfront_cash_cents: number | null;
    items: { label: string; cents: number }[];
    total_cents: number;
    gap_cents: number | null;
  };
  assumptions: string[];
  warnings: string[];
}

export interface SourceRef {
  id: string;
  label: string;
  kind: string;
  is_fixture: boolean;
  observed_at: string | null;
  url: string | null;
}

export interface BudgetResponse {
  result: BudgetResult;
  sources: SourceRef[];
  chosen_plan?: {
    id: string;
    mode: "savings" | "balanced" | "comfort";
    home: string;
  } | null;
}

export interface University {
  id: string;
  slug: string;
  name: string;
  city: string;
  state: string;
  anchor_verified: boolean;
  data_freshness: {
    cost_estimates_updated_at: string | null;
    uses_demo_data: boolean;
  };
}

export interface CostDefault {
  category: string;
  low_cents: number;
  typical_cents: number;
  high_cents: number;
  observed_at: string;
  source_label: string;
  is_fixture: boolean;
  note: string | null;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  field_errors: Record<string, string>;
  retryable: boolean;
}

// ---------------------------------------------------------------- food plans (Phase 3)

export interface MealIngredient {
  group: string;
  name?: string;
  grams: number;
}

export interface PlannedMeal {
  day: number;
  slot: number;
  slot_name: string;
  recipe_id: string;
  recipe_key: string;
  recipe_name: string;
  portion: string;
  prep_minutes: number;
  kcal: number;
  protein_g: number;
  ingredients: MealIngredient[];
  recipe_approved: boolean;
}

export interface ShoppingItem {
  product_id: string;
  name: string;
  brand: string | null;
  pack_label: string;
  pack_grams: number;
  pack_count: number;
  unit_price_cents: number;
  cost_cents: number;
  observed_at: string;
  source_kind: string;
  freshness: "fresh" | "stale_warning" | "outdated" | "excluded";
  price_observation_id: string;
  is_users_own: boolean;
}

export interface FoodPlanResult {
  status:
    | "feasible"
    | "infeasible"
    | "timed_out"
    | "invalid_request"
    | "failed";
  solver_status: string;
  solve_ms: number;
  optimality_gap: number | null;
  plan_days: number;
  meals_per_day: number;
  mode: string;
  targets: {
    calories_per_day: number;
    calorie_range: [number, number];
    protein_g_per_day: number;
    uses_general_reference: boolean;
  };
  meals: PlannedMeal[];
  shopping: ShoppingItem[];
  checkout_cents: number | null;
  consumed_value_cents: number | null;
  monthly_food_cents: number | null;
  leftovers: { group: string; name: string; grams: number }[];
  pantry_used: { group: string; name: string; grams: number }[];
  daily_nutrition: Record<string, number | null>[];
  nutrients_missing_data: string[];
  warnings: string[];
  reason_codes: string[];
  reason_messages: string[];
  minimum_known_cost_cents: number | null;
  shortfall_cents: number | null;
  suggested_input_changes: string[];
}

export interface RecipeInfo {
  name: string;
  instructions: string[];
  storage_note: string | null;
  equipment: string[];
  approved: boolean;
}

export interface FoodPlanOut {
  id: string;
  status: "queued" | "running" | FoodPlanResult["status"];
  selected: boolean;
  created_at: string | null;
  mode: "savings" | "balanced" | "comfort";
  weekly_cap_cents: number | null;
  store: {
    id: string;
    name: string;
    zip: string | null;
    is_fixture: boolean;
  } | null;
  algorithm_version: string;
  result: FoodPlanResult | null;
  recipes: Record<string, RecipeInfo>;
  progress: string;
}

// ---------------------------------------------------------------- housing (Phase 4)

export interface PopularityInfo {
  recommendations: number;
  complaints: number;
  discussion: number;
  advertisements: number;
  sample_size: number;
  weighted_mentions: number;
  label: "popularity" | "listing_activity" | "none";
  window_days: number;
  half_life_days: number;
  limitations: string;
}

export interface CommuteInfo {
  mode: string;
  minutes: number | null;
  distance_meters: number | null;
  monthly_cost_cents: number | null;
  observed_at: string | null;
  confidence: number;
}

export type ScoreKey =
  | "affordability"
  | "commute"
  | "popularity"
  | "preference"
  | "reliability";

export interface HousingCandidate {
  rank: number;
  listing_id: string;
  property_id: string;
  property_name: string;
  score: number;
  components: Record<ScoreKey, number | null>;
  weights_used: Partial<Record<ScoreKey, number>>;
  missing_factors: ScoreKey[];
  rent_cents: number;
  rent_listed_cents: number | null;
  rent_high_cents: number | null;
  rent_basis: "per_person" | "whole_unit" | "unknown";
  rent_converted_from_weekly: boolean;
  occupancy: number | null;
  room_type: string;
  utilities_status: "yes" | "no" | "unknown";
  utilities_cents: number | null;
  utilities_basis:
    | "included"
    | "listing_estimate"
    | "your_estimate"
    | "unknown";
  fees_cents: number;
  commute: CommuteInfo | null;
  effective_cost_cents: number;
  available_from: string | null;
  available_until: string | null;
  observed_at: string;
  confidence: number;
  popularity: PopularityInfo;
  is_fixture: boolean;
}

export interface HousingRankResult {
  algorithm_version: string;
  weights: Record<ScoreKey, number>;
  housing_cap_cents: number | null;
  existing: {
    property_name: string;
    rent_cents: number;
    effective_cost_cents: number;
  } | null;
  candidates: HousingCandidate[];
  exclusions: {
    listing_id: string;
    property_id: string;
    property_name: string;
    code: string;
    message: string;
  }[];
  discovery: {
    property_id: string;
    property_name: string;
    why: string;
    popularity: PopularityInfo;
  }[];
  notes: string[];
  utilities_estimate: { cents: number | null; label: string };
  demo_data: boolean;
}

export interface HousingListingOut {
  id: string;
  property_id: string | null;
  property_name: string | null;
  status: string;
  rent_cents: number | null;
  rent_high_cents: number | null;
  rent_basis: string;
  rent_converted_from_weekly: boolean;
  room_type: string;
  bedrooms: number | null;
  bathrooms: number | null;
  occupancy: number | null;
  utilities_status: string;
  utilities_estimate_cents: number | null;
  available_from: string | null;
  available_until: string | null;
  expires_at: string | null;
  confidence: number;
  current?: boolean;
  published_at?: string | null;
  source?: {
    label: string;
    kind: string;
    is_fixture: boolean;
    url: string | null;
  };
}

export interface PropertyDetails {
  id: string;
  name: string;
  address: string | null;
  address_verified: boolean;
  permitted_occupants: number | null;
  is_fixture: boolean;
  listings: HousingListingOut[];
  commutes: CommuteInfo[];
  popularity: PopularityInfo | null;
  notes: string[];
}

// ---------------------------------------------------------------- Phase 5: plans and jobs

export type PlanMode = "savings" | "balanced" | "comfort";
export type JobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "infeasible"
  | "failed"
  | "timed_out"
  | "cancelled";

export interface PlanJob {
  id: string;
  kind: string;
  status: JobStatus;
  stage: string | null;
  progress: number;
  plan_ids: string[];
  food_plan_id: string | null;
  error: { code: string; message: string | null } | null;
  reason_codes: string[];
  reason_messages: string[];
  minimum_known_cost_cents: number | null;
  shortfall_cents: number | null;
  attempts: number;
  created_at: string | null;
  finished_at: string | null;
  retryable: boolean;
}

export interface PlanSummary {
  id: string;
  mode: PlanMode;
  also_modes: PlanMode[];
  status: "feasible" | "savings_missed" | "over_budget";
  provisional: boolean;
  monthly_budget_cents: number;
  expense_total_cents: number;
  surplus_cents: number;
  after_savings_cents: number;
  savings_target_cents: number | null;
  over_budget_cents: number;
  savings_gap_cents: number;
  food_weekly_checkout_cents: number | null;
  housing: {
    kind: string;
    label: string;
    rent_cents: number | null;
    property_id: string | null;
  };
  demo_data: boolean;
  replaced_from_id: string | null;
  created_at: string | null;
  key_assumptions: string[];
}

export interface PlanRun extends PlanJob {
  plans: PlanSummary[];
}

export interface HousingChoiceOut {
  kind: "current" | "listing" | "max_rent" | "none";
  label: string;
  locked: boolean;
  listing_id: string | null;
  property_id: string | null;
  property_name: string | null;
  rent_cents: number | null;
  fees_cents: number;
  utilities_status: "yes" | "no" | "unknown";
  utilities_cents: number | null;
  commute: CommuteInfo | null;
  effective_cost_cents: number | null;
  score: number | null;
  rank: number | null;
  is_fixture: boolean;
  why: string;
}

export interface PlanDetail extends Omit<PlanSummary, "housing"> {
  currency: "USD";
  plan_days: number | null;
  upfront: BudgetResult["upfront"] | null;
  segments: BarSegment[];
  provisional_reasons: string[];
  lines: BudgetLine[];
  housing: HousingChoiceOut;
  food_plan: FoodPlanOut | null;
  assumptions: string[];
  warnings: string[];
  sources: SourceRef[];
  locks: {
    housing_listing_id: string | null;
    grocery_weekly_cap_cents: number | null;
  };
  profile_version: number | null;
  source_snapshot_id: string;
  algorithm_version: string;
  other_plans: PlanSummary[];
  label: string;
  chosen: boolean;
}

export interface MealAlternative {
  recipe_id: string;
  name: string;
  prep_minutes: number;
  available: boolean;
  reason: string | null;
  checkout_cents: number | null;
  change_cents: number | null;
  kcal: number | null;
  protein_g: number | null;
}

export interface AlternativesOut {
  day: number;
  slot: number;
  current_checkout_cents: number;
  items: MealAlternative[];
  label: string;
}

export interface AiMealIdea {
  key: string;
  name: string;
  meal_type: "breakfast" | "main";
  prep_minutes: number;
  equipment: string[];
  ingredients: { name: string; grams: number }[];
  kcal: number;
  protein_g: number;
  cost_per_serving_cents: number;
}

export interface AiMealsOut {
  added: AiMealIdea[];
  rejected: string[];
  used_in_plans: boolean;
}
