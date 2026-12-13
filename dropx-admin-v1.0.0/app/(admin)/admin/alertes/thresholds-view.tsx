"use client";

import { useState, type FormEvent } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { apiRequest, messageForError } from "@/lib/api-client";
import { useApiResource } from "@/lib/use-api-resource";
import { AlertTriangle, BellRing, CalendarDays, Clock3, RefreshCw, Save } from "lucide-react";

type Thresholds = {
  ecart_progression_minutes: number;
  sans_declaration_heures: number;
  report_sans_rattrapage_jours: number;
};

export function AlertThresholdsView() {
  const { data, loading, error: loadError, reload } = useApiResource<Thresholds>("admin/alertes/seuils/");
  const [values, setValues] = useState<Thresholds | null>(null);
  const current = values ?? data;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const updated = await apiRequest<Thresholds>("admin/alertes/seuils/", { method: "PATCH", body: JSON.stringify(current) });
      setValues(updated); setNotice("Les seuils ont été enregistrés. Le changement est inscrit au journal d’audit.");
      reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(false); }
  }

  function change(key: keyof Thresholds, value: string) {
    setValues((draft) => {
      const base = draft ?? data;
      return base ? { ...base, [key]: Number(value) } : null;
    });
  }

  return <>
    <PageHeader title="Seuils d’alerte" description="Réglez les seuils utilisés pour signaler les retards de progression et les déclarations manquantes." actions={<Button size="sm" variant="outline" onClick={() => { setValues(null); reload(); }}><RefreshCw className="h-3.5 w-3.5" />Actualiser</Button>} />
    <div className="mt-5 flex items-start gap-3 rounded-xl border border-info/25 bg-info/5 p-4 text-sm"><span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-info/10 text-info"><BellRing className="h-4 w-4" /></span><p className="pt-1 text-muted-foreground">Ces valeurs s’appliquent à toute la plateforme. Seul l’Administrateur peut les modifier; chaque mise à jour est auditée.</p></div>
    {(loadError || error || notice) && <p role={error || loadError ? "alert" : "status"} className={`mt-4 rounded-lg border p-3 text-sm ${error || loadError ? "border-destructive/25 bg-destructive/5 text-destructive" : "border-success/25 bg-success/5 text-success"}`}>{error || loadError || notice}</p>}
    <form onSubmit={(event) => void save(event)} className="mt-4 grid gap-4 xl:grid-cols-3">
      <ThresholdCard icon={AlertTriangle} title="Écart de progression" suffix="minutes" description="Signaler un module lorsque les heures réellement effectuées accusent au moins cet écart par rapport aux séances échues." value={current?.ecart_progression_minutes} loading={loading} min={1} max={10080} onChange={(value) => change("ecart_progression_minutes", value)} />
      <ThresholdCard icon={Clock3} title="Séance non déclarée" suffix="heures" description="Délai après l’heure prévue d’une séance avant de la signaler comme non renseignée." value={current?.sans_declaration_heures} loading={loading} min={1} max={10080} onChange={(value) => change("sans_declaration_heures", value)} />
      <ThresholdCard icon={CalendarDays} title="Report sans rattrapage" suffix="jours" description="Délai avant de signaler un report qui n’a pas encore reçu de nouvelle date de rattrapage." value={current?.report_sans_rattrapage_jours} loading={loading} min={1} max={3650} onChange={(value) => change("report_sans_rattrapage_jours", value)} />
      <div className="flex flex-wrap items-center gap-3 xl:col-span-3"><Button type="submit" isLoading={busy} disabled={busy || !current || loading || Boolean(loadError)}><Save className="h-4 w-4" />Enregistrer les seuils</Button>{current && <Badge variant="outline">Valeurs actuellement chargées depuis le serveur</Badge>}</div>
    </form>
  </>;
}

function ThresholdCard({ icon: Icon, title, suffix, description, value, loading, min, max, onChange }: { icon: typeof AlertTriangle; title: string; suffix: string; description: string; value?: number; loading: boolean; min: number; max: number; onChange: (value: string) => void }) {
  return <Card><CardHeader><CardTitle className="flex items-center gap-2"><span className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/8 text-primary"><Icon className="h-4 w-4" /></span>{title}</CardTitle></CardHeader><CardContent className="space-y-3"><p className="min-h-16 text-sm leading-relaxed text-muted-foreground">{description}</p><div className="grid grid-cols-[minmax(0,1fr)_auto] items-end gap-2"><Input label={`Seuil (${suffix})`} type="number" min={min} max={max} step={1} required disabled={loading || value === undefined} value={value ?? ""} onChange={(event) => onChange(event.target.value)} /><span className="pb-2 text-xs text-muted-foreground">{suffix}</span></div><p className="text-2xs text-muted-foreground">Plage autorisée : {min} à {max} {suffix}.</p></CardContent></Card>;
}

