"use client";

import { useRef, useState, type FormEvent } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, createUuid, messageForError } from "@/lib/api-client";
import { useApiResource } from "@/lib/use-api-resource";
import type { Page } from "@/lib/pedago-types";
import { Check, Clock3, FileClock, RotateCcw, Send } from "lucide-react";

type Session = {
  id: string;
  seance_id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  module_id: string | null;
  intitule_source: string;
  enseignant_source: string;
  statut_suivi: string;
};

type Declaration = {
  id: string;
  seance_id: string;
  statut: string;
  observation: string;
  date_report: string | null;
  heure_debut_report: string | null;
  heure_fin_report: string | null;
  declare_le: string;
  version: number;
  est_courante: boolean;
  tardive: boolean;
  rectifie_declaration_id: string | null;
  motif_rectification: string;
};

type CorrectionStatus = "EFFECTUE" | "NON_EFFECTUE" | "ANNULE" | "REPORTE" | "PARTIEL";
const statusLabels: Record<string, string> = {
  NON_RENSEIGNE: "Non renseignée",
  EFFECTUE: "Effectuée",
  NON_EFFECTUE: "Non effectuée",
  ANNULE: "Annulée",
  REPORTE: "Reportée",
  PARTIEL: "Partielle",
};
const statusVariants: Record<string, "success" | "warning" | "destructive" | "info" | "secondary" | "outline"> = {
  NON_RENSEIGNE: "warning",
  EFFECTUE: "success",
  NON_EFFECTUE: "destructive",
  ANNULE: "secondary",
  REPORTE: "info",
  PARTIEL: "warning",
};
const correctionStatuses: CorrectionStatus[] = ["EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL"];
const dateValue = (offset: number) => {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Africa/Abidjan",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(date);
};

export function DeclarationHistoryView() {
  const { selectedClass, selectedClassId } = useSession();
  const [from, setFrom] = useState(dateValue(-30));
  const [to, setTo] = useState(dateValue(0));
  const path = selectedClassId
    ? `seances/?classe=${encodeURIComponent(selectedClassId)}&du=${from}&au=${to}`
    : null;
  const { data, loading, error } = useApiResource<Session[]>(path);
  const sessions = data ?? [];

  return (
    <>
      <PageHeader
        title="Historique des déclarations"
        description={selectedClass ? `Déclarations signées pour ${selectedClass.nom}.` : "Consultez les séances et leurs déclarations signées."}
      />
      <Card className="mt-5">
        <CardContent className="grid gap-3 py-4 sm:grid-cols-2">
          <Input label="Du" type="date" value={from} max={to} onChange={(event) => setFrom(event.target.value)} />
          <Input label="Au" type="date" min={from} value={to} onChange={(event) => setTo(event.target.value)} />
        </CardContent>
      </Card>
      {error && <p role="alert" className="mt-3 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive">{error}</p>}
      {loading && <p className="py-8 text-center text-sm text-muted-foreground">Chargement des séances…</p>}
      {!loading && sessions.length === 0 && (
        <Card className="mt-4"><CardContent className="py-10 text-center text-sm text-muted-foreground">Aucune séance trouvée pour la période choisie.</CardContent></Card>
      )}
      <div className="mt-4 space-y-2">
        {sessions.map((session) => <HistoryItem key={session.id} session={session} />)}
      </div>
    </>
  );
}

function HistoryItem({ session }: { session: Session }) {
  const [open, setOpen] = useState(false);
  const { user } = useSession();
  const { data, loading, error, reload } = useApiResource<Page<Declaration>>(
    open ? `seances/${session.seance_id}/historique/?page_size=100` : null,
  );
  const declarations = data?.results ?? [];
  const sessionVariant = statusVariants[session.statut_suivi] ?? "outline";

  return (
    <Card>
      <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <CardTitle className="text-sm">{session.intitule_source}</CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">
            {new Date(`${session.date}T12:00:00`).toLocaleDateString("fr-FR", { dateStyle: "medium" })}
            {" · "}{session.heure_debut}–{session.heure_fin}{" · "}{session.enseignant_source || "Enseignant non indiqué"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={sessionVariant}>{statusLabels[session.statut_suivi] ?? session.statut_suivi}</Badge>
          <Button type="button" variant="outline" size="sm" onClick={() => setOpen((value) => !value)}>
            {open ? "Masquer l’historique" : "Voir les déclarations"}
          </Button>
        </div>
      </CardHeader>
      {open && (
        <CardContent className="space-y-3 border-t border-border pt-4">
          {loading && <p className="text-sm text-muted-foreground">Chargement…</p>}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          {!loading && declarations.length === 0 && <p className="text-xs text-muted-foreground">Aucune déclaration signée pour cette séance.</p>}
          {declarations.map((declaration) => (
            <DeclarationRow key={declaration.id} declaration={declaration} role={user?.role} onUpdated={reload} />
          ))}
        </CardContent>
      )}
    </Card>
  );
}

function DeclarationRow({
  declaration,
  role,
  onUpdated,
}: {
  declaration: Declaration;
  role?: string;
  onUpdated: () => void;
}) {
  const [actionOpen, setActionOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [requestSent, setRequestSent] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [status, setStatus] = useState<CorrectionStatus>(
    correctionStatuses.includes(declaration.statut as CorrectionStatus)
      ? declaration.statut as CorrectionStatus
      : "EFFECTUE",
  );
  const [observation, setObservation] = useState(declaration.observation ?? "");
  const [motif, setMotif] = useState("");
  const [dateReport, setDateReport] = useState(declaration.date_report ?? "");
  const [startReport, setStartReport] = useState(declaration.heure_debut_report?.slice(0, 5) ?? "");
  const [endReport, setEndReport] = useState(declaration.heure_fin_report?.slice(0, 5) ?? "");
  const [password, setPassword] = useState("");
  const idempotency = useRef<{ fingerprint: string; key: string } | null>(null);

  const isDirector = role === "DIRECTEUR";
  const isDelegate = role === "DELEGUE";
  const canAct = declaration.est_courante && (isDirector || isDelegate);

  async function requestCorrection(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiRequest(`declarations/${declaration.id}/demande-rectification/`, {
        method: "POST",
        body: JSON.stringify({ motif: motif.trim() }),
      });
      setRequestSent(true);
      setNotice("Demande transmise au Délégué de classe.");
      setActionOpen(false);
    } catch (cause) {
      setError(messageForError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function rectify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    const correction = {
      statut: status,
      observation: observation.trim(),
      motif_rectification: motif.trim(),
      ...(status === "REPORTE"
        ? { date_report: dateReport, heure_debut_report: startReport, heure_fin_report: endReport }
        : {}),
    };
    const fingerprint = JSON.stringify(correction);
    if (!idempotency.current || idempotency.current.fingerprint !== fingerprint) {
      idempotency.current = { fingerprint, key: createUuid() };
    }
    try {
      const auth = await apiRequest<{ token: string }>("auth/reauth/", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      await apiRequest(`declarations/${declaration.id}/rectifier/`, {
        method: "POST",
        body: JSON.stringify({ ...correction, cle_idempotence: idempotency.current.key, reauth_token: auth.token }),
      });
      setPassword("");
      setNotice("Rectification enregistrée. La nouvelle version est ajoutée à l’historique signé.");
      setActionOpen(false);
      idempotency.current = null;
      onUpdated();
    } catch (cause) {
      setError(messageForError(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-lg border border-border bg-muted/30 p-3">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-start gap-2">
          <FileClock className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-medium">{statusLabels[declaration.statut] ?? declaration.statut}{declaration.version > 1 ? ` · version ${declaration.version}` : ""}</p>
              {!declaration.est_courante && <Badge variant="outline">Version remplacée</Badge>}
              {declaration.rectifie_declaration_id && <Badge variant="info">Rectification liée</Badge>}
            </div>
            {declaration.observation && <p className="mt-1 text-xs text-muted-foreground">{declaration.observation}</p>}
            {declaration.motif_rectification && <p className="mt-1 text-xs text-muted-foreground">Motif : {declaration.motif_rectification}</p>}
            {declaration.statut === "REPORTE" && declaration.date_report && <p className="mt-1 text-xs text-muted-foreground">Rattrapage prévu le {new Date(`${declaration.date_report}T12:00:00`).toLocaleDateString("fr-FR")} · {declaration.heure_debut_report?.slice(0, 5)}–{declaration.heure_fin_report?.slice(0, 5)}</p>}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 sm:justify-end">
          <span className="flex items-center gap-1 text-2xs text-muted-foreground"><Clock3 className="h-3 w-3" />{new Date(declaration.declare_le).toLocaleString("fr-FR")}{declaration.tardive ? " · tardive" : ""}</span>
          {canAct && !(isDirector && requestSent) && <Button type="button" size="sm" variant="outline" onClick={() => { setError(""); setActionOpen((value) => !value); }}><RotateCcw className="h-3.5 w-3.5" />{isDirector ? "Demander une rectification" : "Rectifier"}</Button>}
        </div>
      </div>
      {notice && <p role="status" className="mt-3 flex items-center gap-2 rounded-md border border-success/25 bg-success/5 p-2 text-xs text-success"><Check className="h-4 w-4 shrink-0" />{notice}</p>}
      {error && <p role="alert" className="mt-3 rounded-md border border-destructive/25 bg-destructive/5 p-2 text-xs text-destructive">{error}</p>}
      {actionOpen && isDirector && (
        <form onSubmit={(event) => void requestCorrection(event)} className="mt-4 space-y-3 border-t border-border pt-4">
          <p className="text-xs text-muted-foreground">Le Délégué recevra une notification pour corriger cette déclaration. L’historique signé restera conservé.</p>
          <Textarea label="Motif de la demande (facultatif)" maxLength={1000} value={motif} onChange={(event) => setMotif(event.target.value)} placeholder="Ex. Le cours a été annulé, merci de vérifier le statut." />
          <div className="flex flex-wrap gap-2"><Button type="submit" size="sm" isLoading={busy}><Send className="h-3.5 w-3.5" />Transmettre la demande</Button><Button type="button" size="sm" variant="outline" onClick={() => setActionOpen(false)}>Annuler</Button></div>
        </form>
      )}
      {actionOpen && isDelegate && (
        <form onSubmit={(event) => void rectify(event)} className="mt-4 space-y-3 border-t border-border pt-4">
          <p className="text-xs text-muted-foreground">La correction crée une nouvelle version signée et liée à celle-ci. Votre mot de passe est demandé pour confirmer l’action.</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Select label="Statut corrigé" required value={status} onChange={(event) => setStatus(event.target.value as CorrectionStatus)}>
              {correctionStatuses.map((value) => <option key={value} value={value}>{statusLabels[value]}</option>)}
            </Select>
            <Input label="Motif de rectification" required maxLength={1000} value={motif} onChange={(event) => setMotif(event.target.value)} placeholder="Pourquoi cette déclaration est-elle corrigée ?" />
            {status === "REPORTE" && <>
              <Input label="Date du rattrapage" type="date" required value={dateReport} onChange={(event) => setDateReport(event.target.value)} />
              <div className="grid grid-cols-2 gap-3"><Input label="Début" type="time" required value={startReport} onChange={(event) => setStartReport(event.target.value)} /><Input label="Fin" type="time" required value={endReport} onChange={(event) => setEndReport(event.target.value)} /></div>
            </>}
            <div className="sm:col-span-2"><Textarea label="Observation (facultative)" maxLength={1000} value={observation} onChange={(event) => setObservation(event.target.value)} /></div>
            <div className="sm:col-span-2"><Input label="Mot de passe actuel" type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></div>
          </div>
          <div className="flex flex-wrap gap-2"><Button type="submit" size="sm" isLoading={busy}><Check className="h-3.5 w-3.5" />Enregistrer la rectification</Button><Button type="button" size="sm" variant="outline" onClick={() => setActionOpen(false)}>Annuler</Button></div>
        </form>
      )}
    </div>
  );
}
