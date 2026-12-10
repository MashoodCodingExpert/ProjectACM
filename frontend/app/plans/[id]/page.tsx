"use client";

import { use } from "react";
import { PlanView } from "@/components/plans/PlanView";

export default function PlanPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <PlanView id={id} />;
}
