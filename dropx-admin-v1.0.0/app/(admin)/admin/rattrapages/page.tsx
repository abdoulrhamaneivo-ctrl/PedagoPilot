import type { Metadata } from "next";
import { AdminOrDirectorOnly } from "@/components/pedago/admin-only";
import { RattrapageView } from "./rattrapage-view";

export const metadata: Metadata = { title: "Reprise des semaines précédentes" };

export default function RattrapagesPage() {
  return (
    <AdminOrDirectorOnly>
      <RattrapageView />
    </AdminOrDirectorOnly>
  );
}
