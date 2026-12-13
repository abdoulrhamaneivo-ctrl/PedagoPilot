import { redirect } from "next/navigation";

export default function LegacyConnexionPage() {
  redirect("/auth/split/login");
}
