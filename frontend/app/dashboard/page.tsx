import type { Metadata } from "next";
import { Dashboard } from "@/components/Dashboard";

export const metadata: Metadata = { title: "Dashboard · UTD Budget Planner" };

export default function DashboardPage() {
  return <Dashboard />;
}
