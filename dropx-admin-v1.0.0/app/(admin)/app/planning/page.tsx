import type { Metadata } from "next";
import { PlanningView } from "./planning-view";

export const metadata: Metadata = { title: "Planning pédagogique" };

export default async function PlanningPage({ searchParams }: { searchParams: Promise<{ programme?: string }> }) {
  const params = await searchParams;
  return <PlanningView initialProgrammeId={params.programme} />;
}
