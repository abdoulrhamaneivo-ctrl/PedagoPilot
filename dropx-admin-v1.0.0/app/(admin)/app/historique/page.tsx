import type { Metadata } from "next";
import { DeclarationHistoryView } from "./history-view";

export const metadata: Metadata = { title: "Historique des déclarations" };

export default function DeclarationHistoryPage() { return <DeclarationHistoryView />; }
