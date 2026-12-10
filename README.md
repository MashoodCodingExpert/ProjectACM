# Student Cost-of-Living Optimizer (UT Dallas demo)

A web app that turns a student's monthly budget into a living plan: rent, groceries and everyday
costs, with savings set aside first. It ranks nearby homes, builds a 5-day meal plan with a
priced grocery list, and compares three plans (savings, balanced, comfort).

Grocery prices and recipes are **synthetic demo data**. The homes are real sample listings typed in
by hand with names and phone numbers removed. All money math is done by the app, not by AI.
This is a demo, not financial or nutrition advice.

## What you need (Windows)

- **PostgreSQL 16** running on port 5432
- **Git for Windows** (use the **Git Bash** terminal for the commands below)
- **uv** (Python manager): https://docs.astral.sh/uv/getting-started/installation/
- **Node.js 20 or newer**: https://nodejs.org/

## Setup (first time only)

1. Create the database user and database. In a terminal with `psql`, signed in as the `postgres` user:

   ```sql
   CREATE USER budget WITH PASSWORD 'budget';
   CREATE DATABASE student_budget OWNER budget;
   ```

2. In Git Bash, from this folder:

   ```bash
   scripts/dev-setup.sh
   ```

   This creates `backend/.env`, installs everything, sets up the database and loads the demo data.

## Run it

```bash
scripts/dev.sh
```

Open http://localhost:3000 and choose **Build my plan**. Press Ctrl+C in Git Bash to stop.
A step-by-step walkthrough is in [docs/DEMO.md](docs/DEMO.md).

## Optional: AI meal ideas (Gemini or Anthropic API key)

The "Suggest meals with AI" button on the Meals page uses Gemini or Claude. Everything else works
without it.

1. Get a Gemini key at https://aistudio.google.com/apikey (or an Anthropic key at
   https://console.anthropic.com/).
2. Open `backend/.env` (created by the setup step) in a text editor and paste your key after the
   equals sign: `GEMINI_API_KEY=your-key-here` (or `ANTHROPIC_API_KEY=your-key-here`).
   If both are set, Gemini is used.
3. Stop and restart `scripts/dev.sh`.

`backend/.env` is ignored by Git, so your key stays on your computer. **Never put your key in
`backend/.env.example` or any other file you commit.**

## Getting updates

After you pull a newer version, stop `scripts/dev.sh`, then in Git Bash run:

```bash
cd backend && uv sync && uv run python -m app.cli seed --demo && cd ..
scripts/dev.sh
```

## Notes

- Free bus times: The Pearl and Estates on Frankford show about 4 minutes on the UTD Comet Cruiser
  883 West (ride only; the walk to the stop and the wait are not included).
- The living-costs step asks only about utilities, internet, phone and transport. Other everyday
  costs count as $0.
- The sample listings expire in early January 2027. For a later demo, add newer posts to
  `data/sample/utd_sample_housing.json` and run `uv run python -m app.cli seed --demo` in `backend/`.
- Stack: Next.js (frontend), FastAPI and SciPy (backend), PostgreSQL.
