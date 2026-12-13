"use client";

import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useApiResource } from "@/lib/use-api-resource";
import type { Page } from "@/lib/pedago-types";
import { FileSearch, RefreshCw } from "lucide-react";

type AuditEntry = { id: string; actor_type: string; actor_id: string | null; action: string; entity: string; entity_id: string | null; before: Record<string, unknown>; after: Record<string, unknown>; ip: string | null; request_id: string; created_at: string };

export function AuditView() {
  const [action, setAction] = useState("");
  const [entity, setEntity] = useState("");
  const [active, setActive] = useState({ action: "", entity: "" });
  const query = new URLSearchParams({ page_size: "100", ...(active.action ? { action: active.action } : {}), ...(active.entity ? { entity: active.entity } : {}) });
  const { data, loading, error, reload } = useApiResource<Page<AuditEntry>>(`admin/audit/?${query.toString()}`);
  const rows = data?.results ?? [];
  return <>
    <PageHeader title="Journal d’audit" description="Historique des actions sensibles et des changements de référentiel. Les données techniques sont accessibles uniquement à l’administration." actions={<Button size="sm" variant="outline" onClick={reload}><RefreshCw className="h-3.5 w-3.5" />Actualiser</Button>} />
    <Card className="mt-5"><CardContent className="grid gap-3 py-4 sm:grid-cols-[1fr_1fr_auto]"><Input label="Action" value={action} onChange={(event) => setAction(event.target.value)} placeholder="Ex. IMPORT_CONFIRMED" /><Input label="Entité" value={entity} onChange={(event) => setEntity(event.target.value)} placeholder="Ex. import" /><Button className="self-end" variant="outline" onClick={() => setActive({ action: action.trim(), entity: entity.trim() })}><FileSearch className="h-4 w-4" />Filtrer</Button></CardContent></Card>
    {error && <p role="alert" className="mt-3 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive">{error}</p>}
    <Card className="mt-4"><CardHeader className="flex flex-row items-center justify-between"><div><CardTitle>Événements récents</CardTitle><p className="mt-1 text-xs text-muted-foreground">Triés du plus récent au plus ancien · jusqu’à 100 lignes.</p></div><Badge variant="outline">{data?.count ?? 0}</Badge></CardHeader><CardContent>
      {loading && <p className="py-8 text-center text-sm text-muted-foreground">Chargement du journal…</p>}
      {!loading && rows.length === 0 && <p className="py-10 text-center text-sm text-muted-foreground">Aucun événement trouvé pour ce filtre.</p>}
      {rows.length > 0 && <div className="overflow-x-auto"><table className="data-table w-full min-w-[820px] text-left"><thead><tr><th>Date</th><th>Action</th><th>Entité</th><th>Acteur</th><th>IP</th><th>État avant / après</th></tr></thead><tbody>{rows.map((row) => <tr key={row.id}><td className="whitespace-nowrap text-xs">{new Date(row.created_at).toLocaleString("fr-FR")}</td><td><Badge variant="outline">{row.action}</Badge></td><td className="text-xs">{row.entity}<span className="block text-2xs text-muted-foreground">{row.entity_id ?? "—"}</span></td><td className="text-xs"><span>{row.actor_type}</span><span className="block text-2xs text-muted-foreground">{row.actor_id ?? "—"}</span></td><td className="text-xs tabular-nums">{row.ip ?? "—"}</td><td><details><summary className="cursor-pointer text-xs text-primary">Afficher</summary><div className="mt-2 grid gap-2 text-2xs sm:grid-cols-2"><pre className="max-w-72 overflow-auto rounded bg-muted p-2">{JSON.stringify(row.before ?? {}, null, 2)}</pre><pre className="max-w-72 overflow-auto rounded bg-muted p-2">{JSON.stringify(row.after ?? {}, null, 2)}</pre></div></details></td></tr>)}</tbody></table></div>}
    </CardContent></Card>
  </>;
}
