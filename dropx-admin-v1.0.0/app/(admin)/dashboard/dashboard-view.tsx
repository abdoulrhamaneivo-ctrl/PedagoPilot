"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useSession } from "@/components/pedago/session-context";
import { messageForError } from "@/lib/api-client";
import { classQuery, formatMinutes } from "@/lib/pedago-types";
import type { AttentionItem, DashboardKpis, DashboardSeries } from "@/lib/pedago-types";
import { Activity, AlertTriangle, ArrowRight, BookOpen, CalendarDays, CheckCircle2, Clock3, FileUp, History, RefreshCw, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { apiRequest } from "@/lib/api-client";

type DashboardData = { kpis: DashboardKpis; series: DashboardSeries; attention: AttentionItem[] };

function Metric({ title, value, detail, icon: Icon, accent = "primary" }: { title: string; value: string; detail: string; icon: LucideIcon; accent?: "primary" | "warning" | "info" }) {
  const accentClass = accent === "warning" ? "bg-warning/10 text-warning" : accent === "info" ? "bg-info/10 text-info" : "bg-primary/8 text-primary";
  return (
    <Card className="group transition-[transform,border-color,box-shadow] duration-180 hover:-translate-y-0.5 hover:border-primary/25 hover:shadow-dropdown motion-reduce:transform-none">
      <CardContent className="flex items-start justify-between gap-3 pt-5">
        <div className="min-w-0">
          <p className="text-xs font-medium text-muted-foreground">{title}</p>
          <p className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">{value}</p>
          <p className="mt-1 text-xs text-muted-foreground">{detail}</p>
        </div>
        <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${accentClass}`}>
          <Icon className="h-5 w-5" strokeWidth={1.8} />
        </span>
      </CardContent>
    </Card>
  );
}

export function DashboardView() {
  const { user, selectedClass, selectedClassId, classesLoading } = useSession();
  const [snapshot, setSnapshot] = useState<{ key: string; data: DashboardData | null; error: string } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const isAdmin = user?.role === "ADMIN_PLATEFORME";
  const requestKey = `${selectedClassId}:${refreshKey}`;
  const snapshotIsCurrent = snapshot?.key === requestKey;
  const data = snapshotIsCurrent ? snapshot.data : null;
  const error = snapshotIsCurrent ? snapshot.error : "";
  const loading = !isAdmin && (classesLoading || (Boolean(selectedClassId) && !snapshotIsCurrent));

  useEffect(() => {
    if (isAdmin || classesLoading || !selectedClassId) return;
    let cancelled = false;
    const query = classQuery(selectedClassId);
    Promise.all([
      apiRequest<DashboardKpis>(`dashboard/kpis/${query}`),
      apiRequest<DashboardSeries>(`dashboard/series/${query}`),
      apiRequest<{ modules: AttentionItem[] }>(`dashboard/attention/${query}`),
    ])
      .then(([kpis, series, attentionResponse]) => {
        if (!cancelled) setSnapshot({ key: requestKey, data: { kpis, series, attention: attentionResponse.modules }, error: "" });
      })
      .catch((cause: unknown) => {
        if (!cancelled) setSnapshot({ key: requestKey, data: null, error: messageForError(cause) });
      });
    return () => { cancelled = true; };
  }, [classesLoading, isAdmin, requestKey, selectedClassId]);

  if (isAdmin) {
    return (
      <>
        <PageHeader title="Administration EMSP" description="Gérez les accès et les référentiels de l’établissement." />
        <div className="mt-6 grid gap-4 sm:grid-cols-2">
          <QuickLink href="/admin/utilisateurs" icon={Activity} title="Comptes et affectations" detail="Créer les comptes et attribuer les rôles autorisés." />
          <QuickLink href="/admin/rattrapages" icon={History} title="Reprise des semaines passées" detail="Saisir les séances historiques de chaque classe, avec motif et traçabilité." />
          <QuickLink href="/admin/referentiels" icon={BookOpen} title="Référentiels pédagogiques" detail="Établissements, filières, classes, modules et enseignants." />
          <QuickLink href="/admin/alertes" icon={AlertTriangle} title="Seuils d’alerte" detail="Ajuster les délais de suivi et les seuils de vigilance." />
          <QuickLink href="/admin/audit" icon={CheckCircle2} title="Journal d’audit" detail="Consulter les opérations tracées par la plateforme." />
        </div>
      </>
    );
  }

  const kpis = data?.kpis;
  const series = data?.series;
  const completion = kpis?.modules.volume_officiel_minutes
    ? Math.min(100, Math.round((kpis.modules.effectue_minutes / kpis.modules.volume_officiel_minutes) * 100))
    : 0;

  return (
    <>
      <PageHeader
        title={`Bonjour ${user?.nom.split(" ")[0] ?? ""}`}
        description={selectedClass ? `Voici la situation pédagogique de ${selectedClass.nom} · ${selectedClass.promotion}.` : "Vue de synthèse sur les classes rattachées à votre compte."}
        actions={<Button variant="outline" size="sm" onClick={() => setRefreshKey((value) => value + 1)}><RefreshCw className="h-3.5 w-3.5" />Actualiser</Button>}
      />

      {error && (
        <div className="mt-5 flex items-start gap-3 rounded-xl border border-destructive/25 bg-destructive/5 p-4 text-sm" role="alert">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <div className="flex-1"><p className="font-medium text-destructive">Les données du tableau de bord ne sont pas accessibles.</p><p className="mt-1 text-muted-foreground">{error}</p></div>
          <Button variant="outline" size="sm" onClick={() => setRefreshKey((value) => value + 1)}>Réessayer</Button>
        </div>
      )}

      {!loading && !error && !selectedClassId && (
        <div className="mt-5 rounded-xl border border-warning/30 bg-warning/8 p-4 text-sm text-warning">Aucune classe n’est actuellement rattachée à votre compte. Contactez l’administration EMSP pour vérifier votre affectation.</div>
      )}

      <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {loading ? Array.from({ length: 4 }, (_, index) => <div key={index} className="h-32 animate-pulse rounded-xl border border-border bg-muted/70" />) : (
          <>
            <Metric title="Heures déclarées" value={formatMinutes(kpis?.seances.minutes_effectuees ?? 0)} detail={`sur ${formatMinutes(kpis?.seances.minutes_programmees ?? 0)} programmées`} icon={Activity} />
            <Metric title="Séances à renseigner" value={String(kpis?.seances.non_renseignees ?? 0)} detail={`${kpis?.seances.echues ?? 0} séance(s) échue(s)`} icon={Clock3} accent={(kpis?.seances.non_renseignees ?? 0) > 0 ? "warning" : "primary"} />
            <Metric title="Modules suivis" value={String(kpis?.modules.total ?? 0)} detail={`${completion}% du volume officiel effectué`} icon={BookOpen} />
            <Metric title="Volume restant" value={formatMinutes(kpis?.modules.restant_minutes ?? 0)} detail={`${formatMinutes(kpis?.modules.capacite_future_minutes ?? 0)} de capacité future`} icon={CalendarDays} accent="info" />
          </>
        )}
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(300px,0.9fr)]">
        <Card>
          <CardHeader className="flex flex-row items-start justify-between gap-3">
            <div><CardTitle>Activité pédagogique</CardTitle><p className="mt-1 text-xs text-muted-foreground">Heures programmées et effectuées, selon les déclarations enregistrées.</p></div>
            <Badge variant="outline">Données réelles</Badge>
          </CardHeader>
          <CardContent>
            {loading ? <div className="h-48 animate-pulse rounded-lg bg-muted" /> : (series?.heures.length ?? 0) === 0 ? <p className="py-16 text-center text-sm text-muted-foreground">Aucune activité sur la période consultée.</p> : (
              <div className="space-y-3">
                {series!.heures.slice(-8).map((day) => {
                  const max = Math.max(1, ...series!.heures.map((item) => item.minutes_programmees));
                  const width = Math.min(100, Math.round((day.minutes_programmees / max) * 100));
                  const done = day.minutes_programmees ? Math.min(width, Math.round((day.minutes_effectuees / max) * 100)) : 0;
                  return <div key={day.date} className="grid grid-cols-[5.5rem_minmax(0,1fr)_4.5rem] items-center gap-3 text-xs"><span className="text-muted-foreground">{new Date(`${day.date}T12:00:00`).toLocaleDateString("fr-FR", { day: "2-digit", month: "short" })}</span><div className="h-2.5 overflow-hidden rounded-full bg-muted"><div className="relative h-full rounded-full bg-primary/20" style={{ width: `${width}%` }}><span className="absolute inset-y-0 left-0 rounded-full bg-primary transition-[width] duration-500" style={{ width: width ? `${Math.min(100, (done / width) * 100)}%` : "0%" }} /></div></div><span className="text-right tabular-nums text-muted-foreground">{formatMinutes(day.minutes_effectuees)}</span></div>;
                })}
                <div className="flex justify-end gap-4 pt-1 text-2xs text-muted-foreground"><span><i className="mr-1 inline-block h-2 w-2 rounded-full bg-primary" />Effectué</span><span><i className="mr-1 inline-block h-2 w-2 rounded-full bg-primary/20" />Programmé</span></div>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-start justify-between"><div><CardTitle>Points à suivre</CardTitle><p className="mt-1 text-xs text-muted-foreground">Éléments détectés dans le périmètre autorisé.</p></div><span className="flex h-9 w-9 items-center justify-center rounded-lg bg-warning/10 text-warning"><AlertTriangle className="h-4 w-4" /></span></CardHeader>
          <CardContent className="space-y-2">
            {loading ? <div className="h-36 animate-pulse rounded-lg bg-muted" /> : data?.attention.length ? data.attention.slice(0, 5).map((item) => (
              <Link key={item.module_id} href="/app/modules" className="flex items-center justify-between gap-3 rounded-lg border border-border/80 px-3 py-2.5 transition-colors duration-150 hover:border-warning/40 hover:bg-warning/5">
                <span className="min-w-0"><span className="block truncate text-sm font-medium">{item.module}</span><span className="mt-0.5 block text-xs text-muted-foreground">{item.classe} · reste {formatMinutes(item.restant_minutes)}</span></span>
                <ArrowRight className="h-4 w-4 shrink-0 text-muted-foreground" />
              </Link>
            )) : <p className="py-10 text-center text-sm text-muted-foreground">Aucun point de vigilance signalé.</p>}
          </CardContent>
        </Card>
      </div>

      <div className="mt-4 grid gap-3 md:grid-cols-3">
        <QuickLink href="/app/planning" icon={CalendarDays} title="Consulter le planning" detail="Semaines, journées et séances officielles." />
        {user?.role === "DIRECTEUR" ? <QuickLink href="/app/imports" icon={FileUp} title="Importer un emploi du temps" detail="Déposer un PDF et vérifier les propositions extraites." /> : <QuickLink href="/app/declarations" icon={CheckCircle2} title="Renseigner ma journée" detail="Déclarer les séances puis signer le lot du jour." />}
        <QuickLink href="/app/modules" icon={BookOpen} title="Suivre les modules" detail="Volumes officiels, heures effectuées et restantes." />
      </div>
    </>
  );
}

function QuickLink({ href, icon: Icon, title, detail }: { href: string; icon: LucideIcon; title: string; detail: string }) {
  return <Link href={href} className="group flex gap-3 rounded-xl border border-border bg-card p-4 shadow-card transition-[transform,border-color,box-shadow] duration-180 hover:-translate-y-0.5 hover:border-primary/30 hover:shadow-dropdown motion-reduce:transform-none"><span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/8 text-primary"><Icon className="h-5 w-5" /></span><span className="min-w-0 flex-1"><span className="block text-sm font-semibold">{title}</span><span className="mt-1 block text-xs leading-relaxed text-muted-foreground">{detail}</span></span><ArrowRight className="mt-1 h-4 w-4 shrink-0 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5 group-hover:text-primary" /></Link>;
}
