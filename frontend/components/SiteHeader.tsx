import Link from "next/link";
import { ThemeToggle } from "./ThemeToggle";

export function SiteHeader() {
  return (
    <header className="border-b border-mist">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <Link href="/" className="font-display text-lg font-bold no-underline">
          UTD Budget Planner
        </Link>
        <nav aria-label="Main">
          <ul className="flex flex-wrap items-center gap-1">
            <li>
              <Link className="btn btn-quiet" href="/onboarding">
                My answers
              </Link>
            </li>
            <li>
              <Link className="btn btn-quiet" href="/dashboard">
                Dashboard
              </Link>
            </li>
            <li>
              <Link className="btn btn-quiet" href="/plans">
                Plans
              </Link>
            </li>
            <li>
              <Link className="btn btn-quiet" href="/food">
                Meals
              </Link>
            </li>
            <li>
              <Link className="btn btn-quiet" href="/housing">
                Housing
              </Link>
            </li>
            <li>
              <ThemeToggle />
            </li>
          </ul>
        </nav>
      </div>
    </header>
  );
}
