"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { CalendarDays, Check, Clock3, RefreshCw, Save, Users } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, createUuid, messageForError } from "@/lib/api-client";
import { formatMinutes } from "@/lib/pedago-types";
import { useApiResource } from "@/lib/use-api-resource";

type Programme = {
  id: string;
  classe_id: string;
  numero_semaine: number;
  date_debut: string;
  date_fin: string;
  version_courante_id: string | null;
};

type Seance = {
  id: string;
  seance_id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  duree_minutes: number;
  module_id: string | null;
  intitule_source: string;
  enseignant_id: string | null;
  enseignant_source: string;
  type_seance: string;
  statut_suivi: string;
  conflit_revision: boolean;
};

type Module = {
  id: string;
  semestre: number;
  intitule_officiel: string;
  volume_minutes: number;
  statut?: string;
};

type Teacher = {
  id: string;
  titre: string;
  nom_complet: string;
  statut: string;
};

type Version = {
  id: string;
  numero_version: number;
  statut: string;
  diff: {
    ajoutees?: unknown[];
    supprimees?: unknown[];
    modifiees?: unknown[];
  };
};

type PageData<T> = T[] | { results: T[] };

const rowsOf = <T,>(value: PageData<T> | null): T[] =>
  !value ? [] : Array.isArray(value) ? value : value.results;

const suiviLabels: Record<
  string,
  {
    label: string;
    variant: "default" | "success" | "warning" | "destructive" | "info" | "secondary";
  }
> = {
  NON_RENSEIGNE: { label: "À renseigner", variant: "warning" },
  EFFECTUE: { label: "Effectué", variant: "success" },
  NON_EFFECTUE: { label: "Non effectué", variant: "destructive" },
  ANNULE: { label: "Annulé", variant: "secondary" },
  REPORTE: { label: "Reporté", variant: "info" },
  PARTIEL: { label: "Partiel", variant: "warning" },
};

function formatDate(date: string, options: Intl.DateTimeFormatOptions) {
  return new Date(`${date}T12:00:00`).toLocaleDateString("fr-FR", options);
}

function teacherLabel(teacher: Teacher) {
  return `${teacher.titre} ${teacher.nom_complet}`.trim();
}

export function PlanningView({ initialProgrammeId }: { initialProgrammeId?: string }) {
  const { selectedClassId } = useSession();
  return <PlanningContent key={selectedClassId} initialProgrammeId={initialProgrammeId} />;
}

function PlanningContent({ initialProgrammeId }: { initialProgrammeId?: string }) {
  const { user, selectedClass, selectedClassId } = useSession();
  const programmePath = selectedClassId
    ? `programmations/?classe=${encodeURIComponent(selectedClassId)}`
    : null;
  const {
    data: programmesData,
    loading,
    error,
    reload,
  } = useApiResource<Programme[]>(programmePath);
  const programmes = programmesData ?? [];

  const [programmeId, setProgrammeId] = useState(initialProgrammeId ?? "");
  const programme = programmes.find((item) => item.id === programmeId) ?? programmes[0];
  const sessionsPath =
    selectedClassId && programme
      ? `seances/?classe=${encodeURIComponent(selectedClassId)}&du=${programme.date_debut}&au=${programme.date_fin}`
      : null;
  const {
    data: sessionData,
    loading: sessionsLoading,
    error: sessionsError,
    reload: reloadSessions,
  } = useApiResource<Seance[]>(sessionsPath);
  const sessions = useMemo(() => sessionData ?? [], [sessionData]);

  const { data: moduleData, error: modulesError } = useApiResource<PageData<Module>>(
    selectedClassId
      ? `referentiel/modules/?classe_id=${encodeURIComponent(selectedClassId)}`
      : null,
  );
  const isDirector = user?.role === "DIRECTEUR";
  const { data: teacherData, error: teachersError } = useApiResource<PageData<Teacher>>(
    isDirector ? "admin/enseignants/?page_size=100" : null,
  );
  const modules = rowsOf(moduleData);
  const teachers = rowsOf(teacherData);

  const [overrides, setOverrides] = useState<Record<string, Partial<Seance>>>({});
  const [reason, setReason] = useState("");
  const [revision, setRevision] = useState<Version | null>(null);
  const [validated, setValidated] = useState(false);
  const [busy, setBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const [success, setSuccess] = useState("");

  const grouped = useMemo(() => {
    const byDate = new Map<string, Seance[]>();
    sessions.forEach((item) => {
      byDate.set(item.date, [...(byDate.get(item.date) ?? []), item]);
    });
    return [...byDate.entries()].sort(([left], [right]) => left.localeCompare(right));
  }, [sessions]);

  const isCompletedSession = (session: Seance) =>
    session.statut_suivi === "EFFECTUE" || session.statut_suivi === "PARTIEL";
  const changedSessionCount = sessions.filter((session) => {
    const override = overrides[session.id];
    return (
      (override?.module_id !== undefined && override.module_id !== session.module_id) ||
      (override?.enseignant_id !== undefined && override.enseignant_id !== session.enseignant_id)
    );
  }).length;
  const lockedChanges = sessions.filter((session) => {
    const override = overrides[session.id];
    const changed =
      (override?.module_id !== undefined && override.module_id !== session.module_id) ||
      (override?.enseignant_id !== undefined && override.enseignant_id !== session.enseignant_id);
    return changed && isCompletedSession(session);
  });

  function resetRevisionState() {
    setRevision(null);
    setValidated(false);
    setSuccess("");
    setActionError("");
  }

  async function createRevision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!programme?.version_courante_id || changedSessionCount === 0) return;
    if (lockedChanges.length > 0) {
      setActionError("Une séance déjà effectuée ou partiellement effectuée ne peut pas être modifiée. Corrigez d’abord sa déclaration si nécessaire.");
      return;
    }

    setBusy("create");
    setActionError("");
    setSuccess("");

    try {
      const seances = sessions.map((source) => {
        const item = { ...source, ...overrides[source.id] };
        const matchedModule = modules.find((row) => row.id === item.module_id);
        const teacher = teachers.find((row) => row.id === item.enseignant_id);
        const teacherSource = teacher
          ? teacherLabel(teacher)
          : item.enseignant_id === source.enseignant_id
            ? source.enseignant_source
            : "";

        return {
          date: item.date,
          heure_debut: item.heure_debut,
          heure_fin: item.heure_fin,
          module_id: item.module_id,
          intitule_source: matchedModule?.intitule_officiel ?? item.intitule_source,
          match_methode: "HUMAN",
          match_confiance: null,
          enseignant_id: item.enseignant_id,
          enseignant_source: teacherSource,
          type_seance: item.type_seance === "RATTRAPAGE" ? "RATTRAPAGE" : "REGULIERE",
          origine_seance_id: item.seance_id,
        };
      });

      const result = await apiRequest<Version>(`programmations/${programme.id}/revisions/`, {
        method: "POST",
        headers: { "Idempotency-Key": createUuid() },
        body: JSON.stringify({
          base_version_id: programme.version_courante_id,
          motif_revision: reason.trim(),
          seances,
        }),
      });
      setRevision(result);
      setValidated(false);
      setSuccess(
        "La révision est préparée. Vérifiez le résumé avant de la valider et de la publier.",
      );
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  async function validateRevision() {
    if (!programme || !revision) return;
    setBusy("validate");
    setActionError("");

    try {
      await apiRequest(`programmations/${programme.id}/versions/${revision.id}/validate/`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setValidated(true);
      setSuccess("La révision est validée. Vous pouvez publier cette version du planning.");
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  async function publishRevision() {
    if (!programme || !revision || !validated) return;
    setBusy("publish");
    setActionError("");

    try {
      await apiRequest(`programmations/${programme.id}/versions/${revision.id}/confirm/`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setSuccess("La nouvelle version du planning est publiée pour la classe.");
      setRevision(null);
      setOverrides({});
      setReason("");
      reload();
      reloadSessions();
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <PageHeader
        title="Planning pédagogique"
        description={
          selectedClass
            ? `Semaines et séances officielles de ${selectedClass.nom} · ${selectedClass.promotion}.`
            : "Consultez les semaines et les séances officielles de votre classe."
        }
        actions={
          <Link
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-border px-3 text-sm font-medium transition-colors hover:bg-accent"
            href="/app/calendar"
          >
            <CalendarDays className="h-4 w-4" />
            Vue calendrier
          </Link>
        }
      />

      <Card className="mt-5">
        <CardContent className="grid gap-3 py-4 sm:grid-cols-[minmax(220px,1fr)_auto]">
          <Select
            label="Semaine indiquée sur le planning"
            value={programme?.id ?? ""}
            onChange={(event) => {
              setProgrammeId(event.target.value);
              setOverrides({});
              setReason("");
              resetRevisionState();
            }}
            disabled={loading || programmes.length === 0}
          >
            <option value="">
              {loading ? "Chargement des semaines…" : "Aucune semaine planifiée"}
            </option>
            {programmes.map((item) => (
              <option key={item.id} value={item.id}>
                Semaine {item.numero_semaine} ·{" "}
                {formatDate(item.date_debut, { day: "numeric", month: "short" })} –{" "}
                {formatDate(item.date_fin, { day: "numeric", month: "short", year: "numeric" })}
              </option>
            ))}
          </Select>
          <Button
            className="self-end"
            variant="outline"
            size="sm"
            onClick={() => {
              reload();
              reloadSessions();
            }}
            disabled={loading || sessionsLoading}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Actualiser
          </Button>
        </CardContent>
      </Card>

      {(error || sessionsError || modulesError || teachersError || actionError) && (
        <p
          role="alert"
          className="mt-3 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive"
        >
          {actionError || error || sessionsError || modulesError || teachersError}
        </p>
      )}
      {success && (
        <p
          role="status"
          className="mt-3 rounded-lg border border-success/25 bg-success/5 p-3 text-sm text-success"
        >
          {success}
        </p>
      )}

      {!programme && !loading && (
        <Card className="mt-4">
          <CardContent className="py-12 text-center">
            <CalendarDays className="mx-auto h-8 w-8 text-muted-foreground" />
            <p className="mt-3 font-semibold">Aucune semaine de planning pour cette classe</p>
            <p className="mt-1 text-sm text-muted-foreground">
              Les semaines et leurs dates sont créées à partir des plannings officiels importés.
            </p>
          </CardContent>
        </Card>
      )}

      {programme && (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Badge variant="info">Semaine {programme.numero_semaine}</Badge>
            <Badge variant={programme.version_courante_id ? "success" : "secondary"}>
              {programme.version_courante_id ? "Version officielle publiée" : "Pas encore publiée"}
            </Badge>
            <span className="text-xs text-muted-foreground">
              {sessionsLoading
                ? "Chargement des séances…"
                : `${sessions.length} séances · ${formatMinutes(sessions.reduce((sum, item) => sum + item.duree_minutes, 0))}`}
            </span>
          </div>

          {sessions.length === 0 && !sessionsLoading && (
            <Card className="mt-4">
              <CardContent className="py-10 text-center text-sm text-muted-foreground">
                {programme.version_courante_id
                  ? "Aucune séance n’est prévue pendant cette semaine."
                  : "Les séances s’afficheront ici après publication du planning de cette semaine."}
              </CardContent>
            </Card>
          )}

          <div className="mt-4 space-y-4">
            {grouped.map(([date, daySessions]) => (
              <Card key={date}>
                <CardHeader className="flex flex-row items-center justify-between">
                  <CardTitle>
                    {formatDate(date, { weekday: "long", day: "numeric", month: "long" })}
                  </CardTitle>
                  <Badge variant="outline">{daySessions.length} séances</Badge>
                </CardHeader>
                <CardContent className="space-y-2">
                  {daySessions.map((session) => {
                    const edited = { ...session, ...overrides[session.id] };
                    const currentTeacher = teachers.find(
                      (item) => item.id === edited.enseignant_id,
                    );
                    const unknownTeacherIsSelected =
                      Boolean(edited.enseignant_id) && !currentTeacher;
                    const suivi =
                      suiviLabels[session.statut_suivi] ??
                      ({ label: "Statut inconnu", variant: "secondary" } as const);

                    return (
                      <div
                        key={session.id}
                        className="grid gap-3 rounded-lg border border-border p-3 lg:grid-cols-[150px_minmax(180px,1fr)_minmax(180px,0.8fr)] lg:items-end"
                      >
                        <div className="space-y-2">
                          <div className="flex items-center gap-2 text-sm font-semibold tabular-nums">
                            <Clock3 className="h-4 w-4 text-primary" />
                            {session.heure_debut}–{session.heure_fin}
                          </div>
                          <p className="text-xs text-muted-foreground">
                            {formatMinutes(session.duree_minutes)}
                          </p>
                          <div className="flex flex-wrap gap-1">
                            <Badge variant={suivi.variant}>{suivi.label}</Badge>
                            {session.conflit_revision && (
                              <Badge variant="destructive">Conflit à résoudre</Badge>
                            )}
                            {isCompletedSession(session) && (
                              <Badge variant="secondary">Planning verrouillé · séance déclarée</Badge>
                            )}
                          </div>
                        </div>

                        {isDirector && programme.version_courante_id ? (
                          <Select
                            label="Module"
                            value={edited.module_id ?? ""}
                            disabled={Boolean(revision) || Boolean(busy) || isCompletedSession(session)}
                            onChange={(event) => {
                              setOverrides((old) => ({
                                ...old,
                                [session.id]: {
                                  ...old[session.id],
                                  module_id: event.target.value || null,
                                },
                              }));
                              resetRevisionState();
                            }}
                          >
                            <option value="">Sans module associé</option>
                            {modules.map((module) => (
                              <option key={module.id} value={module.id}>
                                S{module.semestre} · {module.intitule_officiel}
                              </option>
                            ))}
                          </Select>
                        ) : (
                          <div>
                            <p className="text-sm font-semibold">
                              {modules.find((item) => item.id === session.module_id)
                                ?.intitule_officiel ?? session.intitule_source}
                            </p>
                            <p className="mt-1 text-xs text-muted-foreground">
                              {session.type_seance === "RATTRAPAGE"
                                ? "Rattrapage"
                                : "Séance régulière"}
                            </p>
                          </div>
                        )}

                        {isDirector && programme.version_courante_id ? (
                          <Select
                            label="Enseignant"
                            value={edited.enseignant_id ?? ""}
                            disabled={Boolean(revision) || Boolean(busy) || isCompletedSession(session)}
                            onChange={(event) => {
                              setOverrides((old) => ({
                                ...old,
                                [session.id]: {
                                  ...old[session.id],
                                  enseignant_id: event.target.value || null,
                                },
                              }));
                              resetRevisionState();
                            }}
                          >
                            <option value="">Aucun enseignant associé</option>
                            {unknownTeacherIsSelected && (
                              <option value={edited.enseignant_id ?? ""}>
                                {session.enseignant_source || "Enseignant actuellement associé"}
                              </option>
                            )}
                            {teachers.map((teacher) => (
                              <option
                                key={teacher.id}
                                value={teacher.id}
                                disabled={
                                  teacher.statut !== "ACTIF" && teacher.id !== edited.enseignant_id
                                }
                              >
                                {teacherLabel(teacher)}
                                {teacher.statut !== "ACTIF" ? " · inactif" : ""}
                              </option>
                            ))}
                          </Select>
                        ) : (
                          <div className="flex items-center gap-2 text-sm text-muted-foreground">
                            <Users className="h-4 w-4" />
                            {session.enseignant_source || "Enseignant non renseigné"}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </CardContent>
              </Card>
            ))}
          </div>

          {isDirector && programme.version_courante_id && sessions.length > 0 && (
            <Card className="mt-5">
              <CardHeader>
                <CardTitle>Modifier le planning publié</CardTitle>
                <p className="mt-1 text-sm text-muted-foreground">
                  Modifiez le module ou l’enseignant de chaque séance. La plateforme prépare une
                  nouvelle version auditée; la version actuelle reste officielle jusqu’à sa
                  publication. Les séances déjà effectuées ou partiellement effectuées sont
                  verrouillées.
                </p>
              </CardHeader>
              <CardContent>
                <form onSubmit={(event) => void createRevision(event)} className="space-y-3">
                  <Input
                    label="Motif de la modification"
                    minLength={5}
                    maxLength={500}
                    required
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                    placeholder="Ex. changement d’enseignant ou correction d’un module"
                    disabled={Boolean(revision) || Boolean(busy)}
                  />
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      type="submit"
                      isLoading={busy === "create"}
                      disabled={
                      Boolean(busy) ||
                        Boolean(revision) ||
                      lockedChanges.length > 0 ||
                        !reason.trim() ||
                        changedSessionCount === 0
                      }
                    >
                      <Save className="h-4 w-4" />
                      Préparer la révision
                    </Button>
                    <span className="text-xs text-muted-foreground">
                      {lockedChanges.length > 0
                        ? `${lockedChanges.length} séance${lockedChanges.length > 1 ? "s" : ""} effectuée${lockedChanges.length > 1 ? "s" : "e"} ne peut pas être modifiée.`
                        : changedSessionCount === 0
                        ? "Aucune modification détectée."
                        : `${changedSessionCount} séance${changedSessionCount > 1 ? "s" : ""} modifiée${changedSessionCount > 1 ? "s" : ""}.`}
                    </span>
                  </div>
                </form>

                {revision && (
                  <div className="mt-4 rounded-lg border border-border bg-muted/35 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="font-semibold">
                        Révision {revision.numero_version} · {revision.statut}
                      </p>
                      <Badge variant="outline">
                        {revision.diff?.modifiees?.length ?? 0} modifications ·{" "}
                        {revision.diff?.ajoutees?.length ?? 0} ajouts ·{" "}
                        {revision.diff?.supprimees?.length ?? 0} suppressions
                      </Badge>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Après validation, publiez la nouvelle version pour qu’elle devienne le
                      planning officiel.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button
                        variant="outline"
                        onClick={() => void validateRevision()}
                        isLoading={busy === "validate"}
                        disabled={Boolean(busy) || validated}
                      >
                        <Check className="h-4 w-4" />
                        {validated ? "Révision validée" : "Valider la révision"}
                      </Button>
                      <Button
                        onClick={() => void publishRevision()}
                        isLoading={busy === "publish"}
                        disabled={Boolean(busy) || !validated}
                      >
                        <Check className="h-4 w-4" />
                        Publier le planning
                      </Button>
                      {!busy && (
                        <Button
                          variant="ghost"
                          onClick={() => {
                            setRevision(null);
                            setValidated(false);
                            setSuccess("");
                          }}
                        >
                          Reprendre les modifications
                        </Button>
                      )}
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          )}
        </>
      )}
    </>
  );
}
