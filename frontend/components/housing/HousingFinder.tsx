"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { formatUsd } from "@/lib/money";
import type {
  HousingCandidate,
  HousingRankResult,
  ProfileOut,
  ScoreKey,
} from "@/lib/types";
import { formatDate } from "@/components/DemoBadge";
import { Explain, RadioGroup } from "@/components/wizard/fields";

type Priority = "balanced" | "cost" | "commute";
const PRIORITIES: readonly (readonly [Priority, string])[] = [
  ["balanced", "Balanced"],
  ["cost", "Lowest cost"],
  ["commute", "Shortest commute"],
];
const WEIGHTS: Record<Priority, Record<ScoreKey, number> | null> = {
  balanced: null,
  cost: {
    affordability: 0.7,
    commute: 0.1,
    popularity: 0.1,
    preference: 0.05,
    reliability: 0.05,
  },
  commute: {
    affordability: 0.25,
    commute: 0.55,
    popularity: 0.1,
    preference: 0.05,
    reliability: 0.05,
  },
};
export const SCORE_LABEL: Record<ScoreKey, string> = {
  affordability: "Affordability",
  commute: "Commute",
  popularity: "Student mentions",
  preference: "Your preferences",
  reliability: "Listing reliability",
};
export const MODE_LABEL: Record<string, string> = {
  walk: "walk",
  bike: "bike",
  transit: "bus",
  car: "drive",
  rideshare: "rideshare",
};
const ROOM_LABEL: Record<string, string> = {
  private_bedroom: "Private bedroom",
  shared_bedroom: "Shared bedroom",
  other: "Whole unit or studio",
  unknown: "Room type not stated",
};
const UTIL_LABEL: Record<string, string> = {
  included: "included in rent",
  listing_estimate: "estimate from the listing",
  your_estimate: "your estimate",
  unknown: "unknown, not counted",
};

function shortDate(iso: string | null): string {
  return iso ? formatDate(iso) : "not stated";
}

function CandidateCard({ c }: { c: HousingCandidate }) {
  const comps = Object.entries(c.components) as [ScoreKey, number | null][];
  return (
    <li className="panel flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-lg font-bold">
          <span className="text-ink-muted">{c.rank}. </span>
          {c.property_name}
        </h3>
        <p className="money text-lg font-bold">
          {formatUsd(c.effective_cost_cents)}
          <span className="text-sm font-normal"> per month, effective</span>
        </p>
      </div>
      <p className="text-sm">
        {ROOM_LABEL[c.room_type] ?? c.room_type}
        {c.commute
          ? ` · ${c.commute.minutes} min by ${MODE_LABEL[c.commute.mode] ?? c.commute.mode}${
              c.commute.mode === "transit" ? " (ride only, walk to the stop not included)" : ""
            }`
          : " · commute unknown"}
        {` · available ${shortDate(c.available_from)}`}
        {c.available_until ? ` to ${shortDate(c.available_until)}` : ""}
      </p>
      <dl className="money grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-0.5 text-sm">
        <dt>
          Your rent
          {c.rent_basis === "whole_unit" && c.occupancy
            ? ` (${formatUsd(c.rent_listed_cents ?? 0)} split ${c.occupancy} ways)`
            : ""}
          {c.rent_high_cents !== null ? " (upper end of the range)" : ""}
          {c.rent_converted_from_weekly
            ? " (converted from weekly, 52 ÷ 12)"
            : ""}
        </dt>
        <dd className="text-right">{formatUsd(c.rent_cents)}</dd>
        <dt>Utilities, {UTIL_LABEL[c.utilities_basis]}</dt>
        <dd className="text-right">
          {c.utilities_cents === null
            ? "Unknown"
            : formatUsd(c.utilities_cents)}
        </dd>
        <dt>Commute cost</dt>
        <dd className="text-right">
          {c.commute?.monthly_cost_cents == null
            ? "Unknown"
            : formatUsd(c.commute.monthly_cost_cents)}
        </dd>
      </dl>
      <details className="text-sm">
        <summary className="inline-flex min-h-11 cursor-pointer items-center underline underline-offset-4">
          Why it ranks here<span className="sr-only">: {c.property_name}</span>
        </summary>
        <table className="mt-1 w-full border-collapse text-left">
          <caption className="sr-only">
            Score parts for {c.property_name}, from 0 to 100
          </caption>
          <thead>
            <tr className="border-b border-line">
              <th scope="col" className="py-1 pr-2">
                Factor
              </th>
              <th scope="col" className="py-1 pr-2 text-right">
                Score
              </th>
              <th scope="col" className="py-1 text-right">
                Weight
              </th>
            </tr>
          </thead>
          <tbody>
            {comps.map(([k, v]) => (
              <tr key={k} className="border-b border-mist">
                <th scope="row" className="py-1 pr-2 font-normal">
                  {SCORE_LABEL[k]}
                </th>
                <td className="money py-1 pr-2 text-right">
                  {v === null ? "No data" : Math.round(v * 100)}
                </td>
                <td className="money py-1 text-right">
                  {c.weights_used[k] === undefined
                    ? "Left out"
                    : `${Math.round((c.weights_used[k] ?? 0) * 100)}%`}
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" className="py-1 pr-2 text-left">
                Overall
              </th>
              <td className="money py-1 pr-2 text-right font-bold">
                {Math.round(c.score * 100)}
              </td>
              <td />
            </tr>
          </tfoot>
        </table>
        <p className="mt-1">
          {c.popularity.label === "popularity"
            ? `${c.popularity.sample_size} student mentions in ${c.popularity.window_days} days (${c.popularity.recommendations} positive, ${c.popularity.complaints} negative).`
            : c.popularity.label === "listing_activity"
              ? "Only listing ads so far, which shows listing activity, not popularity."
              : "No student mentions yet."}{" "}
          Listing posted {shortDate(c.observed_at)}.
        </p>
      </details>
      <div>
        <Link href={`/housing/${c.property_id}`} className="btn btn-secondary">
          View details<span className="sr-only"> for {c.property_name}</span>
        </Link>
      </div>
    </li>
  );
}

const L = (n: number) => `${n} ${n === 1 ? "listing" : "listings"}`;
const WHY_NONE: Record<string, (n: number) => string> = {
  over_max_rent: (n) =>
    `Over your rent limit: ${L(n)}. Raising the limit is the quickest fix.`,
  commute_unknown: (n) =>
    `No travel time for the ways you get around: ${L(n)}. These posts give walking or driving times only, so try adding walking or car.`,
  commute_too_long: (n) => `Longer than your commute limit: ${L(n)}.`,
  move_in: (n) => `Not available around your move-in date: ${L(n)}.`,
  room_type: (n) => `Not the room type you asked for: ${L(n)}.`,
  room_type_unknown: (n) => `Room type not stated: ${L(n)}.`,
  occupancy_unknown: (n) => `Number of people not stated: ${L(n)}.`,
};

/** Counts the reasons listings were left out, most common first, in plain words. */
function whyNone(exclusions: { code: string }[]): string[] {
  const counts = new Map<string, number>();
  for (const e of exclusions) counts.set(e.code, (counts.get(e.code) ?? 0) + 1);
  const out = [...counts.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([code, n]) => (WHY_NONE[code] ? WHY_NONE[code](n) : null))
    .filter((x): x is string => x !== null);
  return out.length ? out : ["There are no current listings to compare yet."];
}

export function HousingFinder() {
  const [profile, setProfile] = useState<ProfileOut | null>(null);
  const [data, setData] = useState<HousingRankResult | null>(null);
  const [priority, setPriority] = useState<Priority>("balanced");
  const [state, setState] = useState<"loading" | "empty" | "ready" | "error">(
    "loading",
  );
  const [announce, setAnnounce] = useState("");

  const load = useCallback((p: Priority) => {
    return api.rankHousing({ weights: WEIGHTS[p] }).then((r) => {
      setData(r);
      setAnnounce(
        r.candidates.length
          ? `${r.candidates.length} homes ranked. Top: ${r.candidates[0].property_name}.`
          : "No current listings match your answers.",
      );
    });
  }, []);

  useEffect(() => {
    api
      .getProfile()
      .then((p) => {
        setProfile(p);
        return load("balanced");
      })
      .then(() => setState("ready"))
      .catch((err: unknown) =>
        setState(
          err instanceof ApiError && err.status === 404 ? "empty" : "error",
        ),
      );
  }, [load]);

  const changePriority = (p: Priority) => {
    setPriority(p);
    void load(p).catch(() =>
      setAnnounce("We couldn't update the ranking. Try again."),
    );
  };

  if (state === "loading") {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Housing</h1>
        <p className="text-ink-muted">Loading…</p>
        <div className="h-40 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }
  if (state !== "ready" || !data || !profile) {
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-bold">Housing</h1>
        <p>
          {state === "empty"
            ? "Answer a few questions first so we know your budget and housing needs."
            : "Housing is unavailable right now. Check your connection and reload the page."}
        </p>
        {state === "empty" ? (
          <Link href="/onboarding" className="btn btn-primary">
            Build my plan
          </Link>
        ) : null}
      </div>
    );
  }

  const h = profile.housing;
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold">Housing</h1>
        <p className="prose-width">
          Homes near UTD ranked by cost, commute and what students say, using
          listings that students posted in UTD groups. Listings aren&apos;t
          confirmed vacancies: check rent, availability and lease rules with the
          poster and the property.
        </p>
        {data.demo_data ? (
          <p className="inline-flex flex-wrap items-center gap-2 self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-3 py-1 text-sm">
            <strong>Demo data</strong>
            <span>Properties, posts and commute times are synthetic.</span>
          </p>
        ) : (
          <p className="inline-flex flex-wrap items-center gap-2 self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-3 py-1 text-sm">
            <strong>Sample listings</strong>
            <span>
              Copied by hand from UTD student group posts in December 2026, with
              names and phone numbers removed.
            </span>
          </p>
        )}
        <p className="text-sm text-ink-muted">
          Your limits:{" "}
          {h.max_rent_cents
            ? `rent up to ${formatUsd(h.max_rent_cents)}`
            : "no rent limit"}
          {h.max_commute_minutes
            ? `, commute up to ${h.max_commute_minutes} min`
            : ""}
          {h.move_in_date ? `, moving in ${formatDate(h.move_in_date)}` : ""}.{" "}
          <Link href="/onboarding">Change them</Link>
        </p>
      </div>

      {data.existing ? (
        <section
          aria-labelledby="cur-h"
          className="panel flex flex-col gap-1 p-4"
        >
          <h2 id="cur-h" className="text-xl font-bold">
            Your current home (locked)
          </h2>
          <p className="money">
            {formatUsd(data.existing.effective_cost_cents)} per month. Your
            budget uses this. The list below is for comparison.
          </p>
        </section>
      ) : null}

      <section aria-labelledby="rank-h" className="flex flex-col gap-3">
        <h2 id="rank-h" className="text-xl font-bold">
          Ranked homes
        </h2>
        <RadioGroup
          legend="What matters most"
          name="housing-priority"
          value={priority}
          options={PRIORITIES}
          onChange={changePriority}
        />
        <Explain term="effective cost">
          Effective cost is your share of the rent, plus utilities and recurring
          fees, plus what the commute costs each month. We use it to compare
          homes. Your budget still counts each expense once. Unknown utilities
          use {data.utilities_estimate.label}.
        </Explain>
        {data.candidates.length ? (
          <ol className="flex flex-col gap-4">
            {data.candidates.map((c) => (
              <CandidateCard key={c.listing_id} c={c} />
            ))}
          </ol>
        ) : (
          <div className="panel flex flex-col gap-2 p-4">
            <p>
              No current listing meets all your limits. Here is what ruled them
              out:
            </p>
            <ul className="list-disc pl-6">
              {whyNone(data.exclusions).map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
            <p>
              <Link href="/onboarding">Change your answers</Link> or look at the
              places below.
            </p>
          </div>
        )}
      </section>

      {data.discovery.length ? (
        <section aria-labelledby="disc-h" className="flex flex-col gap-2">
          <h2 id="disc-h" className="text-xl font-bold">
            Places to look into
          </h2>
          <p className="text-sm text-ink-muted">
            Students mention these, but there&apos;s no confirmed listing that
            fits.
          </p>
          <ul className="flex flex-col gap-2">
            {data.discovery.map((d) => (
              <li
                key={d.property_id}
                className="flex flex-wrap items-center gap-x-3"
              >
                <Link href={`/housing/${d.property_id}`}>
                  {d.property_name}
                </Link>
                <span className="text-sm text-ink-muted">{d.why}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {data.exclusions.length ? (
        <details
          className="flex flex-col gap-2"
          open={data.candidates.length === 0}
        >
          <summary className="inline-flex min-h-11 cursor-pointer items-center font-bold underline underline-offset-4">
            {data.exclusions.length} listings left out, and why
          </summary>
          <ul className="list-disc pl-6 text-sm">
            {data.exclusions.map((e) => (
              <li key={e.listing_id}>
                {e.property_name}: {e.message}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      <ul className="flex flex-col gap-1 text-sm text-ink-muted">
        {data.notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
        <li>Ranking version {data.algorithm_version}.</li>
      </ul>
      <div aria-live="polite" className="sr-only" data-testid="live-region">
        {announce}
      </div>
    </div>
  );
}
