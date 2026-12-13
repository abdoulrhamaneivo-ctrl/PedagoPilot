import type { Metadata } from "next";
import { AdminOnly } from "@/components/pedago/admin-only";
import { AlertThresholdsView } from "./thresholds-view";

export const metadata: Metadata = { title: "Seuils d’alerte" };

export default function AlertThresholdsPage() {
  return <AdminOnly><AlertThresholdsView /></AdminOnly>;
}
