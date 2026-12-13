import type { Metadata } from "next";
import { AdminOnly } from "@/components/pedago/admin-only";
import { UsersAdminView } from "./users-view";

export const metadata: Metadata = { title: "Comptes et affectations" };

export default function UsersAdminPage() {
  return <AdminOnly><UsersAdminView /></AdminOnly>;
}
