import type { Metadata } from "next";
import { AdminOnly } from "@/components/pedago/admin-only";
import { ReferentialsView } from "./referentials-view";

export const metadata: Metadata = { title: "Référentiels pédagogiques" };

export default function ReferentialsPage() {
  return <AdminOnly><ReferentialsView /></AdminOnly>;
}
