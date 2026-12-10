"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { formatUsd } from "@/lib/money";
import type { PropertyDetails } from "@/lib/types";
import { formatDate } from "@/components/DemoBadge";
import { MODE_LABEL } from "./HousingFinder";

const BASIS: Record<string, string> = {
  per_person: "per person",
  whole_unit: "for the whole unit",
  unknown: "basis not stated",
};
const UTIL: Record<string, string> = { yes: "included", no: "not included", unknown: "not stated" };
const ROOM: Record<string, string> = {
  private_bedroom: "Private bedroom",
  shared_bedroom: "Shared bedroom",
  other: "Whole unit or studio",
  unknown: "Room type not stated",
};

function d(iso: string | null | undefined): string {
  return iso ? formatDate(iso) : "not stated";
}

export function PropertyView({ id }: { id: string }) {
  const [p, setP] = useState<PropertyDetails | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "missing" | "error">("loading");

  useEffect(() => {
    api
      .property(id)
      .then((r) => {
        setP(r);
        setState("ready");
      })
      .catch((err: unknown) => setState(err instanceof ApiError && err.status === 404 ? "missing" : "error"));
  }, [id]);

  if (state === "loading") {
    return (
      <div aria-busy="true" className="flex flex-col gap-4">
        <h1 className="text-2xl font-bold">Property details</h1>
        <div className="h-40 rounded-[var(--radius-panel)] bg-mist" />
      </div>
    );
  }
  if (state !== "ready" || !p) {
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-bold">Property details</h1>
        <p>{state === "missing" ? "This property isn't listed." : "Details are unavailable right now. Reload the page."}</p>
        <Link href="/housing" className="btn btn-secondary">
          Back to housing
        </Link>
      </div>
    );
  }
  const pop = p.popularity;
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <p>
          <Link href="/housing">Back to housing</Link>
        </p>
        <h1 className="text-2xl font-bold">{p.name}</h1>
        {p.address ? (
          <p>
            {p.address}
            {p.address_verified ? "" : " (address not verified)"}
          </p>
        ) : null}
        {p.is_fixture ? (
          <p className="inline-flex flex-wrap items-center gap-2 self-start rounded-[var(--radius-control)] border-2 border-dashed border-line px-3 py-1 text-sm">
            <strong>Demo data</strong>
            <span>This property and its listings are synthetic.</span>
          </p>
        ) : null}
        {p.permitted_occupants ? <p className="text-sm">Lease allows up to {p.permitted_occupants} people per unit.</p> : null}
      </div>

      <section aria-labelledby="lst-h" className="flex flex-col gap-3">
        <h2 id="lst-h" className="text-xl font-bold">
          Listings
        </h2>
        {p.listings.length ? (
          <ul className="flex flex-col gap-3">
            {p.listings.map((l) => (
              <li key={l.id} className="panel flex flex-col gap-1 p-4">
                <p className="money font-bold">
                  {l.rent_cents === null
                    ? "Rent not stated"
                    : `${formatUsd(l.rent_cents)}${l.rent_high_cents !== null ? ` to ${formatUsd(l.rent_high_cents)}` : ""} per month, ${BASIS[l.rent_basis] ?? l.rent_basis}`}
                  {l.rent_converted_from_weekly ? " (converted from weekly rent, 52 ÷ 12)" : ""}
                </p>
                <p className="text-sm">
                  {ROOM[l.room_type] ?? l.room_type}
                  {l.bedrooms !== null ? ` · ${l.bedrooms} bed` : ""}
                  {l.bathrooms !== null ? ` · ${l.bathrooms} bath` : ""}
                  {l.occupancy !== null ? ` · ${l.occupancy} people` : ""}
                  {` · utilities ${UTIL[l.utilities_status] ?? l.utilities_status}`}
                  {l.utilities_estimate_cents !== null ? ` (about ${formatUsd(l.utilities_estimate_cents)})` : ""}
                </p>
                <p className="text-sm">
                  Available {d(l.available_from)}
                  {l.available_until ? ` to ${d(l.available_until)}` : ""} · posted {d(l.published_at)} ·{" "}
                  {l.current ? `listing expires ${d(l.expires_at)}` : "expired"}
                </p>
                <p className="text-sm text-ink-muted">
                  Source: {l.source?.label}
                  {l.source?.is_fixture ? " (synthetic)" : ""}. Read with {Math.round(l.confidence * 100)}% confidence.
                  {l.source?.url ? (
                    <>
                      {" "}
                      <a href={l.source.url} rel="noopener noreferrer nofollow">
                        Original post
                      </a>
                    </>
                  ) : null}
                </p>
                {!l.current ? (
                  <p className="text-sm font-bold">
                    <span aria-hidden="true">⚠ </span>Expired: ask the property if it&apos;s still available.
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p>No approved listings yet.</p>
        )}
      </section>

      <section aria-labelledby="com-h" className="flex flex-col gap-2">
        <h2 id="com-h" className="text-xl font-bold">
          Getting to campus
        </h2>
        {p.commutes.length ? (
          <table className="w-full border-collapse text-left text-sm">
            <caption className="sr-only">Commute estimates to UTD by travel mode</caption>
            <thead>
              <tr className="border-b-2 border-line">
                <th scope="col" className="py-1 pr-2">
                  Mode
                </th>
                <th scope="col" className="py-1 pr-2 text-right">
                  Minutes
                </th>
                <th scope="col" className="py-1 pr-2 text-right">
                  Cost per month
                </th>
                <th scope="col" className="py-1 text-right">
                  Checked
                </th>
              </tr>
            </thead>
            <tbody>
              {p.commutes.map((c) => (
                <tr key={c.mode} className="border-b border-mist">
                  <th scope="row" className="py-1 pr-2 font-normal">
                    {MODE_LABEL[c.mode] ?? c.mode}
                    {c.mode === "transit" ? " (ride only, walk to the stop not included)" : ""}
                  </th>
                  <td className="money py-1 pr-2 text-right">{c.minutes ?? "Unknown"}</td>
                  <td className="money py-1 pr-2 text-right">
                    {c.monthly_cost_cents === null ? "Unknown" : formatUsd(c.monthly_cost_cents)}
                  </td>
                  <td className="py-1 text-right">{d(c.observed_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>No verified commute estimate yet.</p>
        )}
      </section>

      <section aria-labelledby="pop-h" className="flex flex-col gap-2">
        <h2 id="pop-h" className="text-xl font-bold">
          What students say
        </h2>
        {pop && pop.label !== "none" ? (
          <>
            <p>
              {pop.label === "popularity"
                ? `${pop.sample_size} mentions in the last ${pop.window_days} days: ${pop.recommendations} positive, ${pop.complaints} negative, ${pop.discussion} neutral.`
                : `${pop.advertisements} listing ads in the last ${pop.window_days} days. That shows listing activity, not popularity.`}
            </p>
            <p className="text-sm text-ink-muted">{pop.limitations}</p>
          </>
        ) : (
          <p>No approved student mentions yet.</p>
        )}
      </section>

      <ul className="flex flex-col gap-1 text-sm text-ink-muted">
        {p.notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </div>
  );
}
