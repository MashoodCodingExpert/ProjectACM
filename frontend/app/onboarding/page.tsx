import type { Metadata } from "next";
import { Wizard } from "@/components/wizard/Wizard";

export const metadata: Metadata = { title: "Build my plan · UTD Budget Planner" };

export default function OnboardingPage() {
  return <Wizard />;
}
