import type { Metadata } from "next";
import { PlanBuilder } from "@/components/plans/PlanBuilder";

export const metadata: Metadata = { title: "Your plans · UTD Budget Planner" };

export default function PlansPage() {
  return <PlanBuilder />;
}
