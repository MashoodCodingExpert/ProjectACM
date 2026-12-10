import type { Metadata } from "next";
import { FoodPlanner } from "@/components/food/FoodPlanner";

export const metadata: Metadata = { title: "Meals and groceries · UTD Budget Planner" };

export default function FoodPage() {
  return <FoodPlanner />;
}
