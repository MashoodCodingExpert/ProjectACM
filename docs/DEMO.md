# Demo and testing guide

A short script for running the whole app locally and walking through it end to end.
Prices and recipes in the demo are **synthetic** and labeled "Demo data". The homes are **real
sample listings** typed in by hand from UTD student group posts (Dec 2026), with names and phone
numbers removed, and labeled "Sample listings".

## 1. Start it

```bash
scripts/dev-setup.sh     # first time only: env file, install, migrate, seed UTD demo data
scripts/dev.sh           # API on :8000 (with the plan worker inside it) and web app on :3000
```

Open http://localhost:3000. Each browser gets its own anonymous student, so a private window starts
a fresh demo.

## 2. Walkthrough (about 5 minutes)

1. **Landing.** UT Dallas is the only campus, the demo badge shows the data date. Choose **Build my plan**.
2. **Questionnaire.** Enter a monthly budget (for example $1,500) and a savings target. Under housing,
   choose to look for a place, with a max rent around $800, a move-in date in January 2027, a
   30-minute commute, and walk and bus as travel modes. On the diet step,
   confirm you are 18+ and accept the general targets. On living costs, try the three states on one
   line: an amount, "I don't know" and "Not applicable ($0)". The Budget Bar on the right updates live.
3. **Dashboard.** Shows the month split into housing, food, transport and the rest, and whether it fits.
   Drag the budget slider to see the totals change, then **Compare my plans**.
4. **Plans.** **Build my plans** runs as a background job with progress steps (it survives a page reload).
   You get up to three plans: savings, balanced and comfort, each with its home, meals and totals.
5. **Plan details.** Open one. Show the monthly totals, the 5-day meal schedule and the receipt-style
   grocery list with price dates. Press **Replace** on a meal to see valid alternatives with the cost
   change, then confirm. Press **Use this plan in my budget**: the dashboard and meals page now follow it.
6. **Meals and housing pages.** `/food` shows the chosen meal plan. `/housing` ranks the real listings
   (Northside, The Pearl on Frankford, ...) with the score broken down (cost, commute, popularity,
   preferences, data quality). Open "listings left out, and why" to show the app being honest: an ad
   that doesn't say whether rent is per person and rents over your cap. The Pearl and Estates on
   Frankford show a free 4-minute bus ride (ride only, walk to the stop not included). Living-room spaces appear under "Places to look into", not as ranked homes.

## 3. Run the tests (optional)

```bash
cd backend && uv run pytest      # needs an empty database named student_budget_test
cd frontend && npm test
```

## 4. What is real and what is synthetic

- **Real logic:** the budget engine, meal optimizer (SciPy MILP), housing extraction and ranking,
  background jobs. All money and nutrition math is deterministic; no AI computes totals.
- **Synthetic data:** grocery prices, stores, recipes and campus cost estimates in `data/fixtures/`.
  Every screen that uses them shows a demo label.
- **Real sample data:** homes in `data/sample/utd_sample_housing.json`. Listings expire 30 days
  after posting unless the post gives an end date, so for a demo after early January 2027 add
  newer posts to that file and re-run `uv run python -m app.cli seed --demo` in `backend/`.
- **Left out on purpose:** admin screens, listing paste-in, AI price estimates, security
  hardening and live data sources.
