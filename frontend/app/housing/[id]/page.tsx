"use client";

import { use } from "react";
import { PropertyView } from "@/components/housing/PropertyView";

export default function PropertyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <PropertyView id={id} />;
}
