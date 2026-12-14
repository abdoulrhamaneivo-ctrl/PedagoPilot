"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { apiRequest, messageForError } from "@/lib/api-client";
import { formatMinutes, type AlertPage } from "@/lib/pedago-types";
import { useApiResource } from "@/lib/use-api-resource";
import { AlertTriangle, Bell, Check, CheckCheck, CircleAlert, Clock3, RefreshCw } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

const knownTypes: Record<string, string> = {
  IMPORT_A_VERIFIER: "Import à vérifier",
  IMPORT_BLOQUE: "Import bloqué",
  NOUVELLE_SEMAINE: "Nouvelle semaine publiée",
  REVISION_A_VALIDER: "Révision à valider",
  CONFLIT_REVISION_RESOLU: "Conflit de révision résolu",
  SEANCES_JOUR_NON_DECLAREES: "Séances du jour à renseigner",
  DECLARATION_EN_RETARD: "Déclaration en retard",
  MODULE_A_SURVEILLER: "Progression du module à surveiller",
  FIN_MODULE_A_SIGNALER: "Fin de module à signaler",
  VOLUME_ATTEINT: "Volume officiel atteint",
  DEPASSEMENT_VOLUME: "Dépassement du volume officiel",
  FIN_MODULE_SIGNALEE: "Fin de module signalée",
  MODULE_REOUVERTURE: "Module réouvert",
  REPORT_SANS_NOUVELLE_DATE: "Report sans nouvelle date",
  DEMANDE_RECTIFICATION: "Demande de rectification",
  SEMAINE_SANS_PROGRAMMATION: "Semaine sans programmation",
  DECLARATION_LOT_SIGNEE: "Déclarations signées",
};

const urgentTypes = new Set(["IMPORT_BLOQUE", "DECLARATION_EN_RETARD", "DEPASSEMENT_VOLUME", "REPORT_SANS_NOUVELLE_DATE", "DEMANDE_RECTIFICATION"]);
const positiveTypes = new Set(["CONFLIT_REVISION_RESOLU", "VOLUME_ATTEINT", "FIN_MODULE_SIGNALEE", "MODULE_REOUVERTURE", "DECLARATION_LOT_SIGNEE"]);

function payloadDescription(payload: Record<string, unknown>): string {
  const labels: Record<string, string> = {
    date_reference: "Date concernée",
    periode_debut: "Début de période",
    periode_fin: "Fin de période",
    numero_semaine: "Semaine du planning",
    nombre_seances: "Séances concernées",
    heures_effectuees_min: "Heures effectuées",
    heures_restantes_min: "Heures restantes",
  };
  return Object.entries(payload).map(([key, value]) => {
    if (!(key in labels) || (typeof value !== "string" && typeof value !== "number")) return "";
    const display = key.endsWith("_min") && typeof value === "number" ? formatMinutes(value) : String(value);
    return `${labels[key]} : ${display}`;
  }).filter(Boolean).join(" · ");
}

export function AlertsView() {
  const { data, loading, error, reload } = useApiResource<AlertPage>("alertes/?page_size=100");
  const [busyId, setBusyId] = useState("");
  const [markingAll, setMarkingAll] = useState(false);
  const [actionError, setActionError] = useState("");
  const alerts = data?.results ?? [];
  const unread = data?.unread_count ?? alerts.filter((item) => !item.lue_le).length;

  async function markRead(id: string) {
    setBusyId(id);
    setActionError("");
    try {
      await apiRequest(`alertes/${id}/lue/`, { method: "PATCH", body: JSON.stringify({}) });
      reload();
      window.dispatchEvent(new Event("pedago:alerts-updated"));
      toast.success("Alerte marquée comme lue.");
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setBusyId("");
    }
  }

  async function markAllRead() {
    setMarkingAll(true);
    setActionError("");
    try {
      const result = await apiRequest<{ modifiees: number }>("alertes/toutes/lues/", {
        method: "PATCH",
        body: JSON.stringify({}),
      });
      reload();
      window.dispatchEvent(new Event("pedago:alerts-updated"));
      toast.success(
        result.modifiees === 0
          ? "Toutes les alertes sont déjà lues."
          : `${result.modifiees} alerte${result.modifiees > 1 ? "s" : ""} marquée${result.modifiees > 1 ? "s" : ""} comme lue${result.modifiees > 1 ? "s" : ""}.`,
      );
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setMarkingAll(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Alertes"
        description="Les points de vigilance de votre périmètre, avec leur état de lecture."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {unread > 0 && (
              <Button variant="outline" size="sm" onClick={() => void markAllRead()} disabled={markingAll || busyId !== ""}>
                <CheckCheck className="h-3.5 w-3.5" />
                {markingAll ? "Mise à jour…" : "Tout marquer comme lu"}
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={reload}>
              <RefreshCw className="h-3.5 w-3.5" />Actualiser
            </Button>
          </div>
        }
      />
      <div className="mt-5 grid gap-3 sm:grid-cols-3"><Count icon={Bell} label="Total des alertes" value={loading ? "…" : String(data?.count ?? alerts.length)} /><Count icon={CircleAlert} label="Non lues" value={loading ? "…" : String(unread)} warn={unread > 0} /><Count icon={CheckCheck} label="Déjà lues" value={loading ? "…" : String(Math.max(0, (data?.count ?? alerts.length) - unread))} /></div>
      {error && <div role="alert" className="mt-4 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive">{error}</div>}
      {actionError && <div role="alert" className="mt-3 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive">{actionError}</div>}
      <div className="mt-4 space-y-2.5">
        {loading && [1, 2, 3].map((item) => <div key={item} className="h-24 animate-pulse rounded-xl bg-muted" />)}
        {!loading && alerts.length === 0 && <Card><CardContent className="py-14 text-center"><Check className="mx-auto h-8 w-8 text-success" /><h2 className="mt-3 font-semibold">Aucune alerte</h2><p className="mt-1 text-sm text-muted-foreground">La situation pédagogique ne signale aucun point de vigilance dans ce périmètre.</p></CardContent></Card>}
        {!loading && alerts.map((alert) => {
          const title = knownTypes[alert.type] ?? alert.type.replaceAll("_", " ").toLowerCase();
          const description = payloadDescription(alert.payload ?? {});
          const variant = urgentTypes.has(alert.type) ? "destructive" : positiveTypes.has(alert.type) ? "success" : "warning";
          const accent = alert.lue_le ? "border-l-border bg-card" : urgentTypes.has(alert.type) ? "border-l-destructive bg-destructive/[0.035]" : positiveTypes.has(alert.type) ? "border-l-success bg-success/[0.035]" : "border-l-warning bg-warning/[0.035]";
          const iconTone = alert.lue_le ? "bg-muted text-muted-foreground" : urgentTypes.has(alert.type) ? "bg-destructive/10 text-destructive" : positiveTypes.has(alert.type) ? "bg-success/10 text-success" : "bg-warning/10 text-warning";
          return <Card key={alert.id} className={`border-l-[3px] transition-colors duration-150 ${accent}`}><CardContent className="flex items-start gap-3 py-4"><span className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${iconTone}`}><AlertTriangle className="h-4 w-4" /></span><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><h2 className="text-sm font-semibold">{title}</h2><Badge variant={alert.lue_le ? "secondary" : variant}>{alert.lue_le ? "Lue" : urgentTypes.has(alert.type) ? "Action requise" : positiveTypes.has(alert.type) ? "Information" : "À consulter"}</Badge>{alert.module_intitule && <Badge variant="outline">{alert.module_intitule}</Badge>}</div>{description && <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{description}</p>}<p className="mt-2 flex items-center gap-1 text-2xs text-muted-foreground"><Clock3 className="h-3 w-3" />{new Date(alert.cree_le).toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" })}</p></div>{!alert.lue_le && <Button size="sm" variant="outline" onClick={() => void markRead(alert.id)} disabled={busyId === alert.id || markingAll} aria-label={`Marquer comme lue : ${title}`}><Check className="h-3.5 w-3.5" /><span className="hidden sm:inline">Marquer lue</span></Button>}</CardContent></Card>;
        })}
      </div>
    </>
  );
}

function Count({ icon: Icon, label, value, warn = false }: { icon: typeof Bell; label: string; value: string; warn?: boolean }) {
  return <Card><CardContent className="flex items-center gap-3 py-4"><span className={`flex h-9 w-9 items-center justify-center rounded-lg ${warn ? "bg-warning/12 text-warning" : "bg-primary/8 text-primary"}`}><Icon className="h-4 w-4" /></span><div><p className="text-xs text-muted-foreground">{label}</p><p className={`mt-1 text-lg font-semibold tabular-nums ${warn ? "text-warning" : ""}`}>{value}</p></div></CardContent></Card>;
}
