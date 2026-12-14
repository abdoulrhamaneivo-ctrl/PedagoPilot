"use client";

import { useSession } from "@/components/pedago/session-context";
import { PageHeader } from "@/components/layout/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { ShieldAlert } from "lucide-react";

export function AdminOnly({ children }: { children: React.ReactNode }) {
  return <RoleOnly roles={["ADMIN_PLATEFORME"]}>{children}</RoleOnly>;
}

export function AdminOrDirectorOnly({ children }: { children: React.ReactNode }) {
  return <RoleOnly roles={["ADMIN_PLATEFORME", "DIRECTEUR"]}>{children}</RoleOnly>;
}

function RoleOnly({
  children,
  roles,
}: {
  children: React.ReactNode;
  roles: string[];
}) {
  const { user } = useSession();
  if (user && roles.includes(user.role)) return children;

  return (
    <>
      <PageHeader title="Accès réservé" description="Cette rubrique n’est pas disponible pour le rôle de votre compte." />
      <Card className="mt-5 max-w-2xl">
        <CardContent className="flex items-start gap-3 py-5">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-warning/10 text-warning"><ShieldAlert className="h-5 w-5" /></span>
          <div><h2 className="font-semibold">Votre compte n’a pas accès à cette rubrique</h2><p className="mt-1 text-sm text-muted-foreground">Le serveur détermine vos permissions selon votre rôle et vos affectations.</p></div>
        </CardContent>
      </Card>
    </>
  );
}
