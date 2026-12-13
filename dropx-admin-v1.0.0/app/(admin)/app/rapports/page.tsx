import type { Metadata } from "next";
import { ReportsView } from "./reports-view";

export const metadata: Metadata = { title: "Rapports pédagogiques" };

export default function ReportsPage() {
  return <ReportsView />;
}
