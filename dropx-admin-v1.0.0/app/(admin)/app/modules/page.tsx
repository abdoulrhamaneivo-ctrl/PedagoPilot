import type { Metadata } from "next";
import { ModulesView } from "./modules-view";

export const metadata: Metadata = { title: "Modules et progression" };

export default function ModulesPage() {
  return <ModulesView />;
}
