import type { Metadata } from "next";
import { AdminOnly } from "@/components/pedago/admin-only";
import { RattrapageView } from "./rattrapage-view";

export const metadata: Metadata = { title: "Reprise des semaines précédentes" };

export default function RattrapagesPage() {
  return (
    <AdminOnly>
      <RattrapageView />
    </AdminOnly>
  );
}
