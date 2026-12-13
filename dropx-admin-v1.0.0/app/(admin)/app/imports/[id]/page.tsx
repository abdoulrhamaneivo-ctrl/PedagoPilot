import type { Metadata } from "next";
import { ImportDetailView } from "./view";

export const metadata: Metadata = { title: "Revue du planning" };

export default async function ImportDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ImportDetailView importId={id} />;
}
