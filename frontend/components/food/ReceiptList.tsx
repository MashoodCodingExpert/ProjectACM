import { formatUsd } from "@/lib/money";
import type { ShoppingItem } from "@/lib/types";
import { formatDate } from "@/components/DemoBadge";

const SOURCE_TEXT: Record<string, string> = {
  verified_official: "verified",
  user_reported: "your price",
  admin_csv: "estimate",
  ai_estimate: "AI estimate",
  fixture: "demo estimate",
};

const FRESHNESS_TAG: Record<string, string | null> = {
  fresh: null,
  stale_warning: "Getting old",
  outdated: "Old price",
  excluded: "Very old price",
};

function shortDate(iso: string): string {
  return formatDate(iso).replace(/, \d{4}$/, "");
}

/** The grocery list as a receipt: item, pack size, count, price, subtotal, price age, total. */
export function ReceiptList({
  items,
  totalCents,
  heading = "Shopping list",
}: {
  items: ShoppingItem[];
  totalCents: number;
  heading?: string;
}) {
  return (
    <section aria-labelledby="receipt-h" className="receipt panel flex flex-col gap-3 p-4">
      <h2 id="receipt-h" className="text-xl font-bold">
        {heading}
      </h2>
      <p className="text-sm">Estimate. Verify at checkout.</p>
      <ol className="flex flex-col gap-3">
        {items.map((it) => {
          const tag = FRESHNESS_TAG[it.freshness];
          return (
            <li key={it.product_id} className="flex flex-col gap-0.5">
              <div className="receipt-line">
                <span className="min-w-0">
                  {it.name}
                  {it.brand ? <span className="text-ink-muted">, {it.brand}</span> : null}
                </span>
                <span aria-hidden="true" className="receipt-leader" />
                <span className="money shrink-0 font-bold">{formatUsd(it.cost_cents)}</span>
              </div>
              <p className="money text-sm text-ink-muted">
                {it.pack_count} × {it.pack_label} at {formatUsd(it.unit_price_cents)} each
                <span aria-hidden="true"> · </span>
                <span className="sr-only">, </span>
                {shortDate(it.observed_at)}, {SOURCE_TEXT[it.source_kind] ?? it.source_kind}
                {tag ? (
                  <span className="ml-2 inline-block rounded-[var(--radius-control)] border border-line px-1.5 text-ink">
                    <span aria-hidden="true">⚠ </span>
                    {tag}
                  </span>
                ) : null}
              </p>
            </li>
          );
        })}
      </ol>
      <div className="receipt-line border-t-2 border-dashed border-line pt-2 text-lg font-bold">
        <span>Total at checkout</span>
        <span aria-hidden="true" className="receipt-leader" />
        <span className="money">{formatUsd(totalCents)}</span>
      </div>
    </section>
  );
}
