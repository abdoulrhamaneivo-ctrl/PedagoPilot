import type { Metadata } from "next";
import { ImportsView } from "./imports-view";

export const metadata: Metadata = { title: "Imports de planning" };

export default function ImportsPage() {
  return <ImportsView />;
}
