import type { Metadata } from "next";
import { AdminOnly } from "@/components/pedago/admin-only";
import { AuditView } from "./audit-view";

export const metadata: Metadata = { title: "Journal d’audit" };

export default function AuditPage() {
  return <AdminOnly><AuditView /></AdminOnly>;
}
