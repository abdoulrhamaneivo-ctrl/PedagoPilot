import type { Metadata } from "next";
import { AlertsView } from "./alerts-view";

export const metadata: Metadata = { title: "Alertes pédagogiques" };

export default function AlertsPage() {
  return <AlertsView />;
}
