export function DemoBadge({ updatedAt }: { updatedAt?: string | null }) {
  return (
    <p className="inline-flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border-2 border-dashed border-line px-3 py-1 text-sm">
      <strong>Demo data</strong>
      <span>Campus estimates are synthetic, not real UTD figures.</span>
      {updatedAt ? <span className="text-ink-muted">Updated {formatDate(updatedAt)}</span> : null}
    </p>
  );
}

export function formatDate(iso: string): string {
  // Source dates are calendar dates; show the date as recorded, without shifting time zones.
  const d = new Date(`${iso.slice(0, 10)}T12:00:00Z`);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}
