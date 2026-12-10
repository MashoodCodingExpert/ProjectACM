import type { Metadata } from "next";
import { HousingFinder } from "@/components/housing/HousingFinder";

export const metadata: Metadata = { title: "Housing · UTD Budget Planner" };

export default function HousingPage() {
  return <HousingFinder />;
}
