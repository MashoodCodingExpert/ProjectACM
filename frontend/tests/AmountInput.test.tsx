import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { AmountInput } from "@/components/ui/AmountInput";

function Harness({ onValue }: { onValue?: (v: number | null) => void }) {
  const [v, setV] = useState<number | null>(45_000);
  return (
    <AmountInput
      id="rent"
      label="Rent, per month"
      value={v}
      onChange={(n) => {
        setV(n);
        onValue?.(n);
      }}
      sliderMin={0}
      sliderMax={200_000}
      step={2_500}
      max={2_000_000}
      spokenUnit="per month"
      chips={[0, 50_000]}
    />
  );
}

const text = () => screen.getByLabelText("Rent, per month") as HTMLInputElement;
const slider = () => screen.getByLabelText("Rent, per month slider") as HTMLInputElement;

describe("AmountInput", () => {
  it("has a visible label, human aria-valuetext and steppers", () => {
    render(<Harness />);
    expect(text().value).toBe("450.00");
    expect(slider()).toHaveAttribute("aria-valuetext", "450 dollars per month");
    expect(screen.getByRole("button", { name: "Increase Rent, per month by $25" })).toBeInTheDocument();
  });

  it("slider updates the text box", () => {
    render(<Harness />);
    fireEvent.change(slider(), { target: { value: "60000" } });
    expect(text().value).toBe("600.00");
  });

  it("typing updates the slider after a 150 ms debounce", () => {
    vi.useFakeTimers();
    render(<Harness />);
    fireEvent.change(text(), { target: { value: "1,250" } });
    expect(slider().value).toBe("45000");
    act(() => vi.advanceTimersByTime(160));
    expect(slider().value).toBe("125000");
    vi.useRealTimers();
  });

  it("normalizes on Enter and accepts values beyond the slider range", () => {
    render(<Harness />);
    fireEvent.change(text(), { target: { value: "$2,500.5" } });
    fireEvent.keyDown(text(), { key: "Enter" });
    expect(text().value).toBe("2,500.50");
    expect(slider().value).toBe("200000");
    expect(screen.getByText("Beyond slider range")).toBeInTheDocument();
  });

  it("rejects letters with a linked inline error", () => {
    render(<Harness />);
    fireEvent.change(text(), { target: { value: "45o" } });
    fireEvent.blur(text());
    expect(text()).toHaveAttribute("aria-invalid", "true");
    const err = screen.getByText(/numbers only/);
    expect(text().getAttribute("aria-describedby")).toContain(err.closest("p")!.id);
  });

  it("rejects values above the validated max", () => {
    render(<Harness />);
    fireEvent.change(text(), { target: { value: "30000" } });
    fireEvent.blur(text());
    expect(screen.getByText("Enter $20,000 or less.")).toBeInTheDocument();
  });

  it("empty optional field stores null, not zero", () => {
    const onValue = vi.fn();
    render(<Harness onValue={onValue} />);
    fireEvent.change(text(), { target: { value: "" } });
    fireEvent.blur(text());
    expect(onValue).toHaveBeenLastCalledWith(null);
  });

  it("steppers and chips set exact values", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: /Increase/ }));
    expect(text().value).toBe("475.00");
    fireEvent.click(screen.getByRole("button", { name: "$0" }));
    expect(text().value).toBe("0.00");
    expect(screen.getByRole("button", { name: "$0" })).toHaveAttribute("aria-pressed", "true");
  });

  it("PageUp moves ten steps", () => {
    render(<Harness />);
    fireEvent.keyDown(slider(), { key: "PageUp" });
    expect(text().value).toBe("700.00");
  });
});
