"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { University } from "@/lib/types";
import { DemoBadge, formatDate } from "./DemoBadge";

export function CampusStatus() {
  const [uni, setUni] = useState<University | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    api
      .universities()
      .then((r) => setUni(r.items[0] ?? null))
      .catch(() => setFailed(true));
  }, []);

  if (failed) {
    return (
      <p role="status" className="field-error">
        Campus data is unavailable right now. Try again in a minute.
      </p>
    );
  }
  return (
    <div className="flex min-h-16 flex-col gap-2" aria-live="polite">
      {uni ? (
        <>
          <p>
            <span className="text-ink-muted">Campus: </span>
            <strong>{uni.name}</strong> ({uni.city}, {uni.state})
          </p>
          {uni.data_freshness.uses_demo_data ? (
            <DemoBadge updatedAt={uni.data_freshness.cost_estimates_updated_at} />
          ) : uni.data_freshness.cost_estimates_updated_at ? (
            <p className="text-sm text-ink-muted">
              Cost estimates updated {formatDate(uni.data_freshness.cost_estimates_updated_at)}
            </p>
          ) : (
            <p className="text-sm text-ink-muted">Campus cost estimates are unavailable.</p>
          )}
        </>
      ) : (
        <p className="text-ink-muted">Loading campus…</p>
      )}
    </div>
  );
}
