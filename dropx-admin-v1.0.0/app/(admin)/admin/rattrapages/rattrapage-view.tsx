"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, CalendarClock, Check, ChevronLeft, ChevronRight, History, LoaderCircle, Save } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, createUuid, messageForError } from "@/lib/api-client";
import { formatMinutes, type Page } from "@/lib/pedago-types";

type AdminClass = {
  id: string;
  nom: string;
  promotion: string;
  niveau: string;
  annee_academique_id: string;
  est_active: boolean;
};

type Candidate = {
  seance_id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  duree_minutes: number;
  numero_semaine: number;
  module: string;
  enseignant: string;
  statut: string | null;
  origine: "SIGNATURE_DELEGUE" | "RATTRAPAGE_ADMINISTRATIF" | "NON_RENSEIGNE";
  rattrapage_id: string | null;
  cree_le: string | null;
  acteur: string;
  observation: string;
  peut_saisir: boolean;
};

type Draft = {
  statut: string;
  observation: string;
  rectifie_rattrapage_id?: string;
};

async function fetchCandidates(
  classId: string,
  start: string,
  end: string,
  page: number,
  includeRecorded: boolean,
): Promise<Page<Candidate>> {
  const query = new URLSearchParams({
    classe_id: classId,
    du: start,
    au: end,
    page: String(page),
    inclure_saisies: String(includeRecorded),
  });
  return apiRequest<Page<Candidate>>(`admin/rattrapages/disponibles/?${query}`);
}

const statuses = [
  ["EFFECTUE", "Cours effectué"],
  ["NON_EFFECTUE", "Non effectué"],
  ["ANNULE", "Annulé"],
  ["REPORTE", "Reporté"],
  ["PARTIEL", "Partiellement effectué"],
] as const;

function localDate(date: Date): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Africa/Abidjan",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  const part = (type: "year" | "month" | "day") =>
    parts.find((item) => item.type === type)?.value ?? "";
  const year = part("year");
  const month = part("month");
  const day = part("day");
  return `${year}-${month}-${day}`;
}

function displayDate(value: string): string {
  return new Intl.DateTimeFormat("fr-FR", {
    dateStyle: "medium",
    timeZone: "Africa/Abidjan",
  }).format(
    new Date(`${value}T12:00:00`),
  );
}

function needsObservation(status: string): boolean {
  return status === "ANNULE" || status === "REPORTE" || status === "PARTIEL";
}

function statusLabel(status: string | null): string {
  return statuses.find(([value]) => value === status)?.[1] ?? "À renseigner";
}

export function RattrapageView() {
  const { user } = useSession();
  const today = useMemo(() => localDate(new Date()), []);
  const initialStart = useMemo(() => {
    const date = new Date(`${today}T12:00:00Z`);
    date.setUTCDate(date.getUTCDate() - 13);
    return date.toISOString().slice(0, 10);
  }, [today]);
  const [classes, setClasses] = useState<AdminClass[]>([]);
  const [classId, setClassId] = useState("");
  const [start, setStart] = useState(initialStart);
  const [end, setEnd] = useState(today);
  const [page, setPage] = useState(1);
  const [showRecorded, setShowRecorded] = useState(false);
  const [rows, setRows] = useState<Candidate[]>([]);
  const [count, setCount] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [reason, setReason] = useState("");
  const [loadingClasses, setLoadingClasses] = useState(true);
  const [loadingRows, setLoadingRows] = useState(false);
  const [saving, setSaving] = useState(false);
  const [requestKey, setRequestKey] = useState("");
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    async function loadInitialData() {
      try {
        const classEndpoint = user?.role === "ADMIN_PLATEFORME"
          ? "admin/classes/?page_size=100&est_active=true"
          : "referentiel/classes/?page_size=100";
        const response = await apiRequest<Page<AdminClass> | AdminClass[]>(classEndpoint);
        if (!active) return;
        const classRows = Array.isArray(response) ? response : response.results;
        const activeClasses = classRows.filter((item) => item.est_active);
        setClasses(activeClasses);
        const params = new URLSearchParams(window.location.search);
        const requestedStart = params.get("du") ?? initialStart;
        const requestedEnd = params.get("au") ?? today;
        const validRange = /^\d{4}-\d{2}-\d{2}$/.test(requestedStart)
          && /^\d{4}-\d{2}-\d{2}$/.test(requestedEnd)
          && requestedStart <= requestedEnd
          && requestedEnd <= today;
        const selectedStart = validRange ? requestedStart : initialStart;
        const selectedEnd = validRange ? requestedEnd : today;
        setStart(selectedStart);
        setEnd(selectedEnd);
        const requestedClass = params.get("classe");
        const initialClass = activeClasses.find((item) => item.id === requestedClass) ?? activeClasses[0];
        if (initialClass) {
          setClassId(initialClass.id);
          setLoadingRows(true);
          const candidates = await fetchCandidates(initialClass.id, selectedStart, selectedEnd, 1, false);
          if (!active) return;
          setRows(candidates.results);
          setCount(candidates.count);
        }
      } catch (cause) {
        if (active) setLoadError(messageForError(cause));
      } finally {
        if (active) setLoadingClasses(false);
        if (active) setLoadingRows(false);
      }
    }
    void loadInitialData();
    return () => {
      active = false;
    };
  }, [initialStart, today, user?.role]);

  const loadRows = useCallback(async (
    requestedPage: number,
    requestedClassId = classId,
    includeRecorded = showRecorded,
  ) => {
    if (!requestedClassId || !start || !end) return;
    setLoadingRows(true);
    setLoadError("");
    setActionError("");
    setNotice("");
    try {
      const response = await fetchCandidates(requestedClassId, start, end, requestedPage, includeRecorded);
      setRows(response.results);
      setCount(response.count);
      setPage(requestedPage);
      setDrafts({});
      setRequestKey("");
    } catch (cause) {
      setLoadError(messageForError(cause));
      setRows([]);
      setCount(0);
    } finally {
      setLoadingRows(false);
    }
  }, [classId, end, showRecorded, start]);

  function toggleSession(row: Candidate, checked: boolean) {
    setRequestKey("");
    setActionError("");
    setDrafts((current) => {
      if (!checked) {
        const next = { ...current };
        delete next[row.seance_id];
        return next;
      }
      return {
        ...current,
        [row.seance_id]: {
          statut: row.statut ?? "EFFECTUE",
          observation: row.observation,
          ...(row.rattrapage_id ? { rectifie_rattrapage_id: row.rattrapage_id } : {}),
        },
      };
    });
  }

  function updateDraft(id: string, update: Partial<Draft>) {
    setRequestKey("");
    setActionError("");
    setDrafts((current) => ({ ...current, [id]: { ...current[id], ...update } }));
  }

  function setDayStatus(dayRows: Candidate[], statut: string) {
    setRequestKey("");
    setActionError("");
    setDrafts((current) => {
      const next = { ...current };
      for (const row of dayRows) {
        if (row.origine === "SIGNATURE_DELEGUE") continue;
        const previous = next[row.seance_id];
        const rectificationId = previous?.rectifie_rattrapage_id ?? row.rattrapage_id;
        next[row.seance_id] = {
          statut,
          observation: previous?.observation ?? row.observation,
          ...(rectificationId ? { rectifie_rattrapage_id: rectificationId } : {}),
        };
      }
      return next;
    });
  }

  async function saveBackfill() {
    const entries = Object.entries(drafts);
    if (entries.length === 0) {
      setActionError("Sélectionnez au moins une séance à saisir.");
      return;
    }
    if (reason.trim().length < 10) {
      setActionError("Indiquez une source ou un motif d’au moins 10 caractères.");
      return;
    }
    const missing = entries.find(([, draft]) => needsObservation(draft.statut) && !draft.observation.trim());
    if (missing) {
      setActionError("Ajoutez une observation aux séances annulées, reportées ou partielles.");
      return;
    }
    setSaving(true);
    setActionError("");
    setNotice("");
    const idempotencyKey = requestKey || createUuid();
    setRequestKey(idempotencyKey);
    try {
      await apiRequest("admin/rattrapages/", {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({
          classe_id: classId,
          motif: reason.trim(),
          cle_idempotence: idempotencyKey,
          declarations: entries.map(([seance_id, draft]) => ({ seance_id, ...draft })),
        }),
      });
      setDrafts({});
      setReason("");
      setRequestKey("");
      setShowRecorded(false);
      await loadRows(1, classId, false);
      setNotice("La reprise historique a été enregistrée et ajoutée au calcul de progression. Elle n’apparaît plus parmi les séances à renseigner.");
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setSaving(false);
    }
  }

  const pageCount = Math.max(1, Math.ceil(count / 100));
  const selectedCount = Object.keys(drafts).length;
  const rowsByDate = useMemo(() => {
    const groups = new Map<string, Candidate[]>();
    for (const row of rows) groups.set(row.date, [...(groups.get(row.date) ?? []), row]);
    return [...groups.entries()];
  }, [rows]);

  return (
    <div className="space-y-5">
      <PageHeader
        title="Reprise des semaines précédentes"
        description="Mettez à jour le suivi de séances passées à partir du planning officiel publié."
        actions={
          <Badge variant="outline" className="gap-1.5 px-3 py-1.5">
            <History className="h-3.5 w-3.5" /> Saisie historique auditée
          </Badge>
        }
      />

      <Card className="border-l-4 border-l-warning">
        <CardContent className="flex items-start gap-3 py-4">
          <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-warning" />
          <div className="space-y-1 text-sm">
            <p className="font-semibold">Les reprises sont distinctes des signatures.</p>
            <p className="text-muted-foreground">
              Seules les séances déjà terminées du planning publié de l’année en cours sont proposées. Une séance déjà signée par le Délégué reste verrouillée. Chaque saisie et correction est attribuée à votre compte et inscrite au journal d’audit. Le Directeur ne peut agir que sur les classes de son affectation.
            </p>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Choisir la classe et les semaines</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-[minmax(16rem,1.5fr)_1fr_1fr_auto] md:items-end">
          <Select
            label="Classe"
            value={classId}
            onChange={(event) => {
              const nextClassId = event.target.value;
              setClassId(nextClassId);
              void loadRows(1, nextClassId);
            }}
            disabled={loadingClasses || classes.length === 0}
          >
            <option value="">{loadingClasses ? "Chargement des classes…" : "Choisir une classe"}</option>
            {classes.map((item) => (
              <option key={item.id} value={item.id}>{item.nom} · {item.promotion}</option>
            ))}
          </Select>
          <label className="space-y-1.5 text-sm font-medium">
            À partir du
            <input className="w-full rounded-lg border border-input bg-transparent px-3 py-2 text-sm" type="date" value={start} max={end} onChange={(event) => setStart(event.target.value)} />
          </label>
          <label className="space-y-1.5 text-sm font-medium">
            Jusqu’au
            <input className="w-full rounded-lg border border-input bg-transparent px-3 py-2 text-sm" type="date" value={end} min={start} max={today} onChange={(event) => setEnd(event.target.value)} />
          </label>
          <Button onClick={() => void loadRows(1)} disabled={!classId || loadingRows || loadingClasses} isLoading={loadingRows}>
            <CalendarClock className="h-4 w-4" /> Afficher
          </Button>
        </CardContent>
      </Card>

      {loadError && <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{loadError}</div>}
      {notice && <div role="status" className="rounded-lg border border-success/30 bg-success/5 px-4 py-3 text-sm text-success">{notice}</div>}

      <Card>
        <CardHeader className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>{showRecorded ? "Séances et reprises administratives" : "Séances à renseigner"}</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              {count} séance(s) sur la période · les séances déjà signées par le Délégué sont exclues
              {showRecorded ? " · reprises administratives incluses pour correction" : " · numérotation issue du planning"}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              aria-pressed={showRecorded}
              disabled={loadingRows || !classId}
              onClick={() => {
                const next = !showRecorded;
                setShowRecorded(next);
                void loadRows(1, classId, next);
              }}
            >
              <History className="h-4 w-4" />
              {showRecorded ? "Masquer les reprises saisies" : "Afficher les reprises saisies"}
            </Button>
            {count > 100 && (
              <div className="flex items-center gap-2 text-sm">
              <Button variant="outline" size="sm" onClick={() => void loadRows(page - 1)} disabled={page <= 1 || loadingRows} aria-label="Page précédente"><ChevronLeft className="h-4 w-4" /></Button>
              <span>Page {page} / {pageCount}</span>
              <Button variant="outline" size="sm" onClick={() => void loadRows(page + 1)} disabled={page >= pageCount || loadingRows} aria-label="Page suivante"><ChevronRight className="h-4 w-4" /></Button>
              </div>
            )}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {loadingRows ? (
            <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted-foreground" role="status"><LoaderCircle className="h-4 w-4 animate-spin" /> Chargement des séances…</div>
          ) : rows.length === 0 ? (
            <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
              {showRecorded
                ? "Aucune séance disponible pour cette période. Vérifiez les dates et le planning publié de la classe."
                : "Toutes les séances de cette période sont déjà renseignées ou signées. Les reprises administratives existantes restent consultables avec le bouton ci-dessus."}
            </p>
          ) : rowsByDate.map(([day, dayRows]) => (
            <section key={day} className="space-y-2 border-t border-border pt-4 first:border-0 first:pt-0">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-semibold">{displayDate(day)}</h3>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" disabled={loadingRows} onClick={() => setDayStatus(dayRows, "EFFECTUE")}>Tout effectué</Button>
                  <Button size="sm" variant="outline" disabled={loadingRows} onClick={() => setDayStatus(dayRows, "NON_EFFECTUE")}>Tout non effectué</Button>
                </div>
              </div>
              {dayRows.map((row) => {
            const draft = drafts[row.seance_id];
            const signed = row.origine === "SIGNATURE_DELEGUE";
            const correction = Boolean(row.rattrapage_id);
            return (
              <article key={row.seance_id} className="rounded-xl border border-border p-4 transition-colors hover:bg-accent/20">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
                  <label className="flex shrink-0 items-start gap-2 pt-0.5 text-sm">
                    <input
                      type="checkbox"
                      className="mt-0.5 h-4 w-4 accent-primary"
                      checked={Boolean(draft)}
                      disabled={signed || loadingRows}
                      onChange={(event) => toggleSession(row, event.target.checked)}
                      aria-label={`${correction ? "Corriger" : "Saisir"} ${row.module} du ${displayDate(row.date)}`}
                    />
                    <span className="font-medium">{correction ? "Corriger" : "Saisir"}</span>
                  </label>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="font-semibold">{row.module}</h3>
                      <Badge variant={signed ? "secondary" : correction ? "outline" : "default"}>
                        {signed ? "Signée par le Délégué" : correction ? "Reprise saisie · correction possible" : statusLabel(row.statut)}
                      </Badge>
                    </div>
                    <p className="mt-1 text-sm text-muted-foreground">
                      {displayDate(row.date)} · Semaine {row.numero_semaine} · {row.heure_debut.slice(0, 5)}–{row.heure_fin.slice(0, 5)} · {formatMinutes(row.duree_minutes)}
                    </p>
                    <p className="mt-1 text-sm text-muted-foreground">Enseignant : {row.enseignant}</p>
                    {(row.statut || correction) && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        {statusLabel(row.statut)} · {row.origine === "SIGNATURE_DELEGUE" ? "signée" : "saisie par"} {row.acteur}
                        {row.cree_le ? ` le ${new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short", timeZone: "Africa/Abidjan" }).format(new Date(row.cree_le))}` : ""}
                      </p>
                    )}
                    {draft && (
                      <div className="mt-4 grid gap-3 sm:grid-cols-2">
                        <Select label="État de la séance" value={draft.statut} onChange={(event) => updateDraft(row.seance_id, { statut: event.target.value })}>
                          {statuses.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                        </Select>
                        <Textarea
                          label={needsObservation(draft.statut) ? "Observation obligatoire" : "Observation (facultative)"}
                          value={draft.observation}
                          maxLength={1000}
                          rows={2}
                          placeholder="Ex. cours annulé par l’établissement, séance partiellement réalisée…"
                          onChange={(event) => updateDraft(row.seance_id, { observation: event.target.value })}
                        />
                      </div>
                    )}
                  </div>
                </div>
              </article>
            );
              })}
            </section>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Source de la reprise</CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">Ce motif est conservé avec la saisie et dans le journal d’audit.</p>
        </CardHeader>
        <CardContent className="space-y-4">
          <Textarea
            label="Document ou justification"
            value={reason}
            maxLength={1000}
            rows={3}
            placeholder="Ex. relevé pédagogique remis par la Direction, semaine 4 à 7 — vérifié le 12/12/2026"
            onChange={(event) => { setRequestKey(""); setActionError(""); setReason(event.target.value); }}
            hint="Au moins 10 caractères. Pour une correction, indiquez aussi ce qui est rectifié."
          />
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm text-muted-foreground">{selectedCount} séance(s) sélectionnée(s)</p>
            <Button onClick={() => void saveBackfill()} disabled={saving || selectedCount === 0} isLoading={saving}>
              {saving ? null : <><Save className="h-4 w-4" /> Enregistrer le rattrapage</>}
            </Button>
          </div>
          {actionError && (
            <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
              <p className="font-medium">Le rattrapage n’a pas été enregistré.</p>
              <p className="mt-1">{actionError}</p>
            </div>
          )}
          <p className="flex items-start gap-2 text-xs text-muted-foreground"><Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />Les séances effectuées alimentent les heures réalisées et la progression cumulée. Les entrées restent identifiées comme rattrapage administratif dans les exports.</p>
        </CardContent>
      </Card>
    </div>
  );
}
