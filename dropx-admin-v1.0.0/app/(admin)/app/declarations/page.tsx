import type { Metadata } from "next";
import { DailyDeclarationView } from "./daily-view";

export const metadata: Metadata = { title: "Suivi des séances" };

export default function DeclarationsPage() {
  return <DailyDeclarationView />;
}
