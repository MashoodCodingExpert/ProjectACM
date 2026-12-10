import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { ExpenseField } from "@/components/ui/ExpenseField";
import type { ExpenseInput } from "@/lib/types";

function Harness({ onState }: { onState: (e: ExpenseInput | undefined) => void }) {
  const [v, setV] = useState<ExpenseInput | undefined>(undefined);
  return (
    <ExpenseField
      config={{ category: "phone", label: "Phone", period: "monthly", sliderMax: 15_000, step: 100 }}
      value={v}
      onChange={(e) => {
        setV(e);
        onState(e);
      }}
      campusDefault={{
        category: "phone",
        low_cents: 1_500,
        typical_cents: 3_000,
        high_cents: 5_000,
        observed_at: "2026-12-01",
        source_label: "Synthetic",
        is_fixture: true,
        note: null,
      }}
    />
  );
}

describe("ExpenseField", () => {
  it("keeps unknown, not applicable and zero distinct", () => {
    let last: ExpenseInput | undefined;
    render(<Harness onState={(e) => (last = e)} />);
    // Default: nothing answered = unknown (never zero).
    expect(screen.getByLabelText("I don't know")).toBeChecked();
    expect(screen.getByText(/counts the typical demo estimate, \$30/)).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Not applicable ($0)"));
    expect(last).toMatchObject({ status: "not_applicable" });
    expect(last?.amount_cents).toBeUndefined();

    fireEvent.click(screen.getByLabelText("Enter amount"));
    fireEvent.change(screen.getByLabelText(/^Phone, per month( \(required\))?$/), { target: { value: "0" } });
    fireEvent.blur(screen.getByLabelText(/^Phone, per month( \(required\))?$/));
    expect(last).toMatchObject({ status: "estimated", amount_cents: 0 });

    fireEvent.click(screen.getByLabelText("I don't know"));
    expect(last).toEqual({ category: "phone", status: "unknown", period: "monthly" });
  });

  it("can accept the labeled typical estimate", () => {
    let last: ExpenseInput | undefined;
    render(<Harness onState={(e) => (last = e)} />);
    fireEvent.click(screen.getByLabelText("Enter amount"));
    fireEvent.click(screen.getByRole("button", { name: "Use typical estimate" }));
    expect(last).toMatchObject({ amount_cents: 3_000, source: "campus_default", status: "estimated" });
    expect(screen.getByText(/Typical for UTD \(demo estimate\)/)).toBeInTheDocument();
  });
});
