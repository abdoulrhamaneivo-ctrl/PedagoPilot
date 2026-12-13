"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CalendarCheck,
  Check,
  CircleAlert,
  Clock3,
  FileText,
  LoaderCircle,
  Plus,
  Save,
} from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, messageForError } from "@/lib/api-client";
import type { ImportDocument, Page } from "@/lib/pedago-types";
import { useApiResource } from "@/lib/use-api-resource";

type ExtractedCell = {
  date: string;
  weekday?: string;
  slot_id: string;
  start?: string;
  end?: string;
  heure_debut?: string;
  heure_fin?: string;
  module_raw?: string;
  teacher_raw?: string;
  teacher_title?: string;
  teacher_name?: string;
  confidence?: number;
  empty?: boolean;
  type_seance?: string;
};
type Canonical = {
  header?: {
    classe?: string;
    class_name?: string;
    semester?: number;
    semestre?: number;
    week?: number;
    numero_semaine?: number;
    date_debut?: string;
    date_fin?: string;
  };
  slots?: Array<{ slot_id: string; start: string; end: string; kind?: string }>;
  cells?: ExtractedCell[];
  anomalies?: Array<{ code?: string; message?: string; detail?: string; severity?: string }>;
};
type Module = {
  id: string;
  semestre: number;
  code: string;
  intitule_officiel: string;
  intitule_normalise: string;
  volume_minutes: number;
};
type Teacher = {
  id: string;
  titre: string;
  nom_complet: string;
  nom_normalise: string;
  aliases: string[];
  statut: string;
};
type PageData<T> = T[] | Page<T>;
const stateLabels: Record<string, string> = {
  UPLOADED: "En attente d’analyse",
  ANALYSING: "Analyse en cours",
  ANALYSED: "Analyse terminée",
  READY_FOR_REVIEW: "À vérifier",
  NEEDS_REVIEW: "Vérification requise",
  BLOCKED: "Bloqué",
  CONFIRMED: "Publié",
  DISCARDED: "Abandonné",
  FAILED: "Échec relançable",
};
const selectResults = <T,>(data: PageData<T> | null): T[] =>
  !data ? [] : Array.isArray(data) ? data : data.results;
const normalizeReference = (value: string) =>
  value
    .replace(/[’‘‛`´]/g, "'")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLocaleLowerCase()
    .replace(/\s+/g, " ")
    .trim();
const hasOwn = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value, key);

export function ImportDetailView({ importId }: { importId: string }) {
  const { data, loading, error, reload } = useApiResource<ImportDocument>(`imports/${importId}/`);
  useEffect(() => {
    if (!data || !["UPLOADED", "ANALYSING"].includes(data.etat)) return;
    const timer = window.setInterval(reload, 3000);
    return () => window.clearInterval(timer);
  }, [data, reload]);
  if (loading)
    return (
      <div
        role="status"
        className="flex min-h-64 items-center justify-center gap-2 text-sm text-muted-foreground"
      >
        <LoaderCircle className="h-5 w-5 animate-spin" />
        Chargement de l’import…
      </div>
    );
  if (error || !data)
    return (
      <>
        <PageHeader title="Revue du planning" />
        <Card className="mt-5">
          <CardContent className="space-y-3 py-8">
            <p role="alert" className="text-sm text-destructive">
              {error || "Import introuvable."}
            </p>
            <div className="flex gap-2">
              <Button variant="outline" onClick={reload}>
                Réessayer
              </Button>
              <Link
                className="inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm hover:bg-muted"
                href="/app/imports"
              >
                <ArrowLeft className="h-4 w-4" />
                Imports
              </Link>
            </div>
          </CardContent>
        </Card>
      </>
    );
  return <ImportDetailContent key={data.id} importId={importId} document={data} reload={reload} />;
}

function ImportDetailContent({
  importId,
  document,
  reload,
}: {
  importId: string;
  document: ImportDocument;
  reload: () => void;
}) {
  const { user, selectedClassId, classes } = useSession();
  const canonical = (document.resultat_json ?? {}) as Canonical;
  const semester = canonical.header?.semester ?? canonical.header?.semestre ?? 1;
  const [targetClassId, setTargetClassId] = useState(
    document.classe_cible_id ?? document.classe_detectee_id ?? selectedClassId,
  );
  const resolvedTargetClassId = targetClassId;
  const modulePath = resolvedTargetClassId
    ? user?.role === "DIRECTEUR"
      ? `referentiel/modules/?classe_id=${encodeURIComponent(resolvedTargetClassId)}&semestre=${semester}`
      : user?.role === "ADMIN_PLATEFORME"
        ? `admin/modules/?classe_id=${encodeURIComponent(resolvedTargetClassId)}&semestre=${semester}`
        : `modules/?classe=${encodeURIComponent(resolvedTargetClassId)}`
    : null;
  const teacherPath = user?.role === "DIRECTEUR" || user?.role === "ADMIN_PLATEFORME" ? "admin/enseignants/?page_size=100" : null;
  const { data: moduleData, reload: reloadModules } = useApiResource<PageData<Module>>(modulePath);
  const { data: teacherData, reload: reloadTeachers } =
    useApiResource<PageData<Teacher>>(teacherPath);
  const modules = useMemo(() => selectResults(moduleData), [moduleData]);
  const teachers = useMemo(() => selectResults(teacherData), [teacherData]);
  const cells = useMemo(() => canonical.cells ?? [], [canonical.cells]);
  const moduleNames = useMemo(
    () => [
      ...new Set(
        cells.filter((cell) => !cell.empty && cell.module_raw).map((cell) => cell.module_raw!.trim()),
      ),
    ],
    [cells],
  );
  const teacherNames = useMemo(
    () => [
      ...new Map(
        cells
          .filter((cell) => !cell.empty && (cell.teacher_raw || cell.teacher_name))
          .map((cell) => {
            const key = (
              cell.teacher_raw || `${cell.teacher_title ?? ""} ${cell.teacher_name ?? ""}`
            ).trim();
            return [key, { key, label: key }];
          }),
      ).values(),
    ],
    [cells],
  );
  const initialDecisions = document.decisions_humaines_json ?? {};
  const initialMaps = initialDecisions as {
    modules?: Record<string, string>;
    enseignants?: Record<string, string>;
    revue_effectuee?: boolean;
  };
  const [moduleMap, setModuleMap] = useState<Record<string, string>>(initialMaps.modules ?? {});
  const [teacherMap, setTeacherMap] = useState<Record<string, string>>(
    initialMaps.enseignants ?? {},
  );
  const [volumeHours, setVolumeHours] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [errorAction, setErrorAction] = useState("");
  const [success, setSuccess] = useState("");
  const [revisionReason, setRevisionReason] = useState("");
  const [reviewSaved, setReviewSaved] = useState(Boolean(initialMaps.revue_effectuee));

  const suggestedModuleMap = useMemo(() => {
    const suggestions: Record<string, string> = {};
    for (const raw of moduleNames) {
      const normalized = normalizeReference(raw);
      const matches = modules.filter(
        (module) =>
          module.semestre === semester &&
          [module.intitule_officiel, module.intitule_normalise].some(
            (value) => normalizeReference(value) === normalized,
          ),
      );
      if (matches.length === 1) suggestions[raw] = matches[0].id;
    }
    return suggestions;
  }, [moduleNames, modules, semester]);
  const suggestedTeacherMap = useMemo(() => {
    const suggestions: Record<string, string> = {};
    for (const { key: raw } of teacherNames) {
      const normalized = normalizeReference(raw);
      const matches = teachers.filter((teacher) =>
        [
          teacher.nom_complet,
          teacher.nom_normalise,
          `${teacher.titre} ${teacher.nom_complet}`,
          ...(teacher.aliases ?? []),
        ].some((value) => normalizeReference(value) === normalized),
      );
      if (matches.length === 1) suggestions[raw] = matches[0].id;
    }
    return suggestions;
  }, [teacherNames, teachers]);
  const effectiveModuleMap = { ...suggestedModuleMap, ...moduleMap };
  const effectiveTeacherMap = { ...suggestedTeacherMap, ...teacherMap };
  const unreviewedAutoMatch =
    Object.keys(suggestedModuleMap).some((raw) => !hasOwn(initialMaps.modules ?? {}, raw)) ||
    Object.keys(suggestedTeacherMap).some((raw) => !hasOwn(initialMaps.enseignants ?? {}, raw));
  const reviewIsCurrent = reviewSaved && !unreviewedAutoMatch;

  async function retryAnalysis() {
    setBusy("retry");
    setErrorAction("");
    setSuccess("");
    try {
      await apiRequest<ImportDocument>(`imports/${importId}/retry/`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setSuccess("L’analyse a été relancée. Cette page se mettra à jour automatiquement.");
      reload();
    } catch (cause) {
      setErrorAction(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  async function persistReview() {
    if (!document) return;
    setBusy("review");
    setErrorAction("");
    setSuccess("");
    try {
      await apiRequest<ImportDocument>(`imports/${importId}/review/`, {
        method: "PATCH",
        body: JSON.stringify({
          classe_cible_id: resolvedTargetClassId || null,
          decisions_humaines: {
            modules: Object.fromEntries(
              Object.entries(effectiveModuleMap).filter(([, id]) => Boolean(id)),
            ),
            enseignants: Object.fromEntries(
              Object.entries(effectiveTeacherMap).filter(([, id]) => Boolean(id)),
            ),
          },
        }),
      });
      setReviewSaved(true);
      setSuccess(
        "La revue a été enregistrée. Vous pouvez maintenant confirmer la programmation si toutes les vérifications sont résolues.",
      );
      reload();
    } catch (cause) {
      setErrorAction(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  async function confirmImport() {
    setBusy("confirm");
    setErrorAction("");
    setSuccess("");
    try {
      const result = await apiRequest<{ programmation_version_statut: string }>(`imports/${importId}/confirm/`, {
        method: "POST",
        body: JSON.stringify(requiresPublishedRevision ? { motif_revision: revisionReason.trim() } : {}),
      });
      setSuccess(result.programmation_version_statut === "A_VALIDER"
        ? "La correction a été enregistrée. Comme elle touche des séances déjà signées, le Directeur doit maintenant examiner et valider la révision dans le planning officiel."
        : "La programmation a été confirmée. La nouvelle version est publiée pour cette classe.");
      reload();
    } catch (cause) {
      setErrorAction(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  async function createModule(event: FormEvent<HTMLFormElement>, raw: string) {
    event.preventDefault();
    setBusy(`module:${raw}`);
    setErrorAction("");
    setSuccess("");
    try {
      const moduleEndpoint = user?.role === "ADMIN_PLATEFORME" ? "admin/modules/" : "referentiel/modules/";
      const created = await apiRequest<Module>(moduleEndpoint, {
        method: "POST",
        body: JSON.stringify({
          classe_id: resolvedTargetClassId,
          semestre: semester,
          code: "",
          intitule_officiel: raw,
          volume_minutes: Math.round(Number(volumeHours[raw] || 0) * 60),
        }),
      });
      setModuleMap((old) => ({ ...old, [raw]: created.id }));
      setReviewSaved(false);
      setSuccess(
        `« ${created.intitule_officiel} » a été créé et rattaché à la classe avec son volume officiel.`,
      );
      reloadModules();
    } catch (cause) {
      setErrorAction(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  async function addTeacherCandidate(event: FormEvent<HTMLFormElement>, raw: string) {
    event.preventDefault();
    setBusy(`teacher:${raw}`);
    setErrorAction("");
    try {
      if (user?.role === "ADMIN_PLATEFORME") {
        const created = await apiRequest<Teacher>("admin/enseignants/", {
          method: "POST",
          body: JSON.stringify({ titre: "", nom_complet: raw, statut: "CONFIRME" }),
        });
        setTeacherMap((old) => ({ ...old, [raw]: created.id }));
        setReviewSaved(false);
        setSuccess(`« ${raw} » a été ajouté au répertoire des enseignants.`);
      } else {
        await apiRequest("referentiel/enseignants/candidats/", {
          method: "POST",
          body: JSON.stringify({ titre: "", nom_complet: raw }),
        });
        setSuccess(
          `La demande d’ajout de « ${raw} » a été transmise pour vérification. Le candidat restera à confirmer avant son usage officiel.`,
        );
      }
      reloadTeachers();
    } catch (cause) {
      setErrorAction(messageForError(cause));
    } finally {
      setBusy("");
    }
  }

  const canReview =
    ["READY_FOR_REVIEW", "NEEDS_REVIEW", "BLOCKED"].includes(document.etat) &&
    Boolean(canonical.cells?.length);
  const requiresPublishedRevision = Array.isArray(document.anomalies_json) &&
    document.anomalies_json.some((item) => Boolean(item && typeof item === "object" &&
      (item as Record<string, unknown>).code === "V08_REVISION_REQUIRED"));
  const hasNoClassDayConflict = Array.isArray(document.anomalies_json) &&
    document.anomalies_json.some((item) => Boolean(item && typeof item === "object" &&
      (item as Record<string, unknown>).code === "V12_SESSION_ON_NO_CLASS_DAY"));
  const allModulesMapped = moduleNames.every(
    (name) =>
      effectiveModuleMap[name] &&
      modules.some((module) => module.id === effectiveModuleMap[name]),
  );
  const warningCount = document.anomalies_json?.length ?? canonical.anomalies?.length ?? 0;

  return (
    <>
      <PageHeader
        title="Revue du planning"
        description="Vérifiez les propositions de l’analyse avant de publier une version officielle."
        actions={
          <Link
            className="inline-flex h-8 items-center gap-2 rounded-lg border border-border px-3 text-xs font-medium hover:bg-muted"
            href="/app/imports"
          >
            <ArrowLeft className="h-4 w-4" />
            Tous les imports
          </Link>
        }
      />
      <div className="mt-5 grid gap-3 sm:grid-cols-3">
        <Summary label="État" value={stateLabels[document.etat] ?? document.etat} />
        <Summary
          label="Classe"
          value={
            classes.find((item) => item.id === resolvedTargetClassId)?.nom ?? "Classe à confirmer"
          }
        />
        <Summary label="Points signalés" value={String(warningCount)} />
      </div>
      {canReview && hasNoClassDayConflict && (
        <div role="status" className="mt-4 rounded-lg border border-warning/30 bg-warning/5 p-3 text-sm">
          <p className="font-medium">Une séance tombe sur une date actuellement marquée « sans cours ».</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Si le calendrier a été corrigé, cliquez sur « Enregistrer la revue » pour refaire les vérifications avec les nouvelles dates. Sinon, demandez à l’Admin de retirer cette date du calendrier actif avant de confirmer.
          </p>
        </div>
      )}
      {(errorAction || success) && (
        <div
          className={`mt-4 rounded-lg border p-3 text-sm ${errorAction ? "border-destructive/25 bg-destructive/5 text-destructive" : "border-success/25 bg-success/5 text-success"}`}
          role={errorAction ? "alert" : "status"}
        >
          {errorAction || success}
        </div>
      )}
      {document.etat === "CONFIRMED" &&
        user?.role === "ADMIN_PLATEFORME" &&
        resolvedTargetClassId &&
        canonical.header?.date_debut &&
        canonical.header?.date_fin && (
          <Card className="mt-4 border-l-4 border-l-primary">
            <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center">
              <div className="min-w-0 flex-1">
                <p className="font-semibold">Planning publié</p>
                <p className="mt-1 text-sm text-muted-foreground">
                  Indiquez maintenant, date par date, si les séances passées ont eu lieu.
                </p>
              </div>
              <Link
                href={`/admin/rattrapages?classe=${encodeURIComponent(resolvedTargetClassId)}&du=${encodeURIComponent(canonical.header.date_debut)}&au=${encodeURIComponent(canonical.header.date_fin)}`}
                className="inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground hover:bg-primary-600"
              >
                <CalendarCheck className="h-4 w-4" />
                Renseigner les journées
              </Link>
            </CardContent>
          </Card>
        )}
      {!canReview && (
        <Card className="mt-4">
          <CardContent className="flex flex-wrap items-center gap-3 py-5">
            <Clock3 className="h-5 w-5 shrink-0 text-primary" />
            <p className="min-w-0 flex-1 text-sm text-muted-foreground">
              {document.etat === "UPLOADED" || document.etat === "ANALYSING"
                ? "L’analyse est en cours. Cette page vérifie automatiquement son avancement."
                : document.etat === "ANALYSED"
                  ? "L’analyse est terminée, mais le serveur n’a pas encore rendu la revue disponible. Actualisez pour vérifier son état."
                  : document.etat === "FAILED"
                    ? "L’analyse a échoué. Vous pouvez relancer le traitement de ce PDF."
                    : document.etat === "CONFIRMED"
                      ? "Cette version est déjà publiée."
                      : document.etat === "DISCARDED"
                        ? "Cet import a été abandonné."
                        : "La revue n’est pas disponible pour cet état."}
            </p>
            {document.etat === "FAILED" ? (
              <Button
                className="ml-auto"
                size="sm"
                onClick={() => void retryAnalysis()}
                isLoading={busy === "retry"}
              >
                <LoaderCircle className="h-4 w-4" />
                Relancer l’analyse
              </Button>
            ) : (
              <Button className="ml-auto" size="sm" variant="outline" onClick={reload}>
                Actualiser
              </Button>
            )}
          </CardContent>
        </Card>
      )}
      {canReview && (
        <div className="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(320px,0.8fr)_minmax(0,1.2fr)]">
          <div className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle>Classe et rapprochement</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <Select
                  label="Classe de destination"
                  value={resolvedTargetClassId}
                  disabled={user?.role !== "DIRECTEUR" && user?.role !== "ADMIN_PLATEFORME"}
                  onChange={(event) => {
                    setTargetClassId(event.target.value);
                    setModuleMap({});
                    setTeacherMap({});
                    setVolumeHours({});
                    setReviewSaved(false);
                  }}
                >
                  <option value="">Choisir la classe cible</option>
                  {classes.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.nom} · {item.promotion}
                    </option>
                  ))}
                </Select>
                <div className="border-t border-border pt-4">
                  <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Rapprochement des modules
                  </p>
                  <div className="mt-3 space-y-3">
                    {moduleNames.map((raw) => {
                      const options = modules.filter((module) => module.semestre === semester);
                      return (
                        <div key={raw} className="rounded-lg border border-border p-3">
                          <label className="text-xs font-semibold">« {raw} »</label>
                          {!hasOwn(moduleMap, raw) && suggestedModuleMap[raw] && (
                            <p className="mt-1 text-xs text-success">
                              Correspondance exacte retrouvée dans les modules de cette classe.
                            </p>
                          )}
                          <Select
                            aria-label={`Module pour ${raw}`}
                            className="mt-2"
                            value={effectiveModuleMap[raw] ?? ""}
                            onChange={(event) => {
                              setModuleMap((old) => ({ ...old, [raw]: event.target.value }));
                              setReviewSaved(false);
                            }}
                          >
                            <option value="">Choisir un module existant</option>
            {options.map((module) => (
                              <option key={module.id} value={module.id}>
                                {module.intitule_officiel} · S{module.semestre}
                              </option>
                            ))}
                          </Select>
                          {!options.some((module) => module.id === effectiveModuleMap[raw]) &&
                            (user?.role === "DIRECTEUR" || user?.role === "ADMIN_PLATEFORME") && (
                              <form
                                className="mt-3 rounded-md bg-muted/60 p-3"
                                onSubmit={(event) => void createModule(event, raw)}
                              >
                                <p className="text-xs font-medium">Créer ce module dans le référentiel</p>
                                <div className="mt-2 flex items-end gap-2">
                                  <Input
                                    label="Volume officiel (heures)"
                                    type="number"
                                    min="1"
                                    step="0.5"
                                    required
                                    value={volumeHours[raw] ?? ""}
                                    onChange={(event) =>
                                      setVolumeHours((old) => ({
                                        ...old,
                                        [raw]: event.target.value,
                                      }))
                                    }
                                  />
                                  <Button
                                    type="submit"
                                    size="sm"
                                    variant="outline"
                                    isLoading={busy === `module:${raw}`}
                                    disabled={!resolvedTargetClassId || !volumeHours[raw]}
                                  >
                                    <Plus className="h-3.5 w-3.5" />
                                    Créer et rattacher
                                  </Button>
                                </div>
                                <p className="mt-2 text-2xs text-muted-foreground">
                                  Le volume est officiel pour tout le module, pas seulement pour
                                  cette semaine.
                                </p>
                              </form>
                            )}
                          {!options.some((module) => module.id === effectiveModuleMap[raw]) &&
                            user?.role !== "DIRECTEUR" && user?.role !== "ADMIN_PLATEFORME" && (
                              <p className="mt-2 text-xs text-warning">
                                Ce module doit être ajouté ou rattaché au référentiel par le
                                Directeur avant la publication.
                              </p>
                            )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Enseignants extraits</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                {teacherNames.length === 0 ? (
                  <p className="text-sm text-muted-foreground">Aucun enseignant extrait.</p>
                ) : (
                  teacherNames.map(({ key: raw, label }) => (
                    <div key={raw} className="rounded-lg border border-border p-3">
                      <label className="text-xs font-semibold">{label}</label>
                      {!hasOwn(teacherMap, raw) && suggestedTeacherMap[raw] && (
                        <p className="mt-1 text-xs text-success">
                          Enseignant retrouvé dans le répertoire et préselectionné.
                        </p>
                      )}
                      <Select
                        aria-label={`Enseignant pour ${label}`}
                        className="mt-2"
                        value={effectiveTeacherMap[raw] ?? ""}
                        onChange={(event) => {
                          setTeacherMap((old) => ({ ...old, [raw]: event.target.value }));
                          setReviewSaved(false);
                        }}
                      >
                        <option value="">Laisser en attente de confirmation</option>
                        {teachers.map((teacher) => (
                          <option key={teacher.id} value={teacher.id}>
                            {teacher.titre} {teacher.nom_complet}
                            {teacher.statut !== "ACTIF" ? ` · ${teacher.statut}` : ""}
                          </option>
                        ))}
                      </Select>
                      {!teachers.some((teacher) => teacher.id === effectiveTeacherMap[raw]) &&
                        (user?.role === "DIRECTEUR" || user?.role === "ADMIN_PLATEFORME") && (
                          <form
                            className="mt-2"
                            onSubmit={(event) => void addTeacherCandidate(event, raw)}
                          >
                            <Button
                              size="sm"
                              variant="ghost"
                              type="submit"
                              isLoading={busy === `teacher:${raw}`}
                            >
                              <Plus className="h-3.5 w-3.5" />
                              {user?.role === "ADMIN_PLATEFORME" ? "Ajouter au répertoire" : "Demander l’ajout au répertoire"}
                            </Button>
                          </form>
                        )}
                    </div>
                  ))
                )}
              </CardContent>
            </Card>
            <Card>
              <CardContent className="flex flex-wrap gap-2 py-4">
                {requiresPublishedRevision && (
                  <div className="mb-2 w-full rounded-lg border border-warning/30 bg-warning/5 p-3">
                    <p className="text-sm font-medium">Mise à jour d’une semaine déjà publiée</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      La version précédente restera dans l’historique. Le Directeur doit confirmer la correction avec un motif; les séances déjà signées restent protégées.
                    </p>
                    {user?.role === "DIRECTEUR" ? (
                      <div className="mt-3 max-w-xl">
                        <Input
                          label="Motif de la mise à jour"
                          required
                          minLength={5}
                          maxLength={500}
                          value={revisionReason}
                          onChange={(event) => setRevisionReason(event.target.value)}
                          placeholder="Ex. Le planning officiel reçu ajoute des cours le vendredi"
                        />
                        <p className="mt-1 text-xs text-muted-foreground">5 à 500 caractères. Ce motif sera conservé dans l’historique de révision.</p>
                      </div>
                    ) : (
                      <p className="mt-2 text-xs font-medium text-warning">
                        La revue peut être préparée ici, mais la confirmation doit être faite par le Directeur.
                      </p>
                    )}
                  </div>
                )}
                <Button
                  variant="outline"
                  onClick={() => void persistReview()}
                  isLoading={busy === "review"}
                  disabled={Boolean(busy) || !resolvedTargetClassId}
                >
                  <Save className="h-4 w-4" />
                  Enregistrer la revue
                </Button>
                <Button
                  onClick={() => void confirmImport()}
                  isLoading={busy === "confirm"}
                  disabled={Boolean(busy) || !reviewIsCurrent || !allModulesMapped ||
                    (requiresPublishedRevision && (user?.role !== "DIRECTEUR" || revisionReason.trim().length < 5))}
                >
                  <Check className="h-4 w-4" />
                  Confirmer la programmation
                </Button>
              </CardContent>
            </Card>
          </div>
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-3">
              <div>
                <CardTitle>Séances extraites ({cells.length})</CardTitle>
                <p className="mt-1 text-xs text-muted-foreground">
                  Données lues dans le PDF. Toute correction reste contrôlée par le serveur.
                </p>
              </div>
              <a
                className="text-xs font-medium text-primary underline-offset-4 hover:underline"
                href={document.fichier_url.replace(/^https?:\/\/[^/]+/, "")}
                target="_blank"
                rel="noreferrer"
              >
                <FileText className="mr-1 inline h-3.5 w-3.5" />
                PDF source
              </a>
            </CardHeader>
            <CardContent className="max-h-[72vh] space-y-2.5 overflow-y-auto">
              {cells.map((cell, index) => {
                const slot = canonical.slots?.find((item) => item.slot_id === cell.slot_id);
                return (
                  <div
                    key={`${cell.date}-${cell.slot_id}-${index}`}
                    className="rounded-lg border border-border p-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-xs font-semibold">
                        {cell.date} · {slot?.start ?? cell.heure_debut ?? cell.start ?? ""}–
                        {slot?.end ?? cell.heure_fin ?? cell.end ?? ""}
                      </p>
                      {cell.confidence != null && (
                        <Badge variant={cell.confidence >= 0.85 ? "success" : "warning"}>
                          {Math.round(cell.confidence * 100)} %
                        </Badge>
                      )}
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">
                      Enseignant : {cell.teacher_title ? `${cell.teacher_title} ` : ""}
                      {cell.teacher_name ?? cell.teacher_raw ?? "Non détecté"}
                    </p>
                    <p className="mt-1 text-sm font-medium">
                      {cell.module_raw ||
                        (cell.empty ? "Temps libre ou absence de cours" : "Intitulé non détecté")}
                    </p>
                  </div>
                );
              })}
              {cells.length === 0 && (
                <div className="py-12 text-center text-sm text-muted-foreground">
                  <CircleAlert className="mx-auto mb-2 h-5 w-5" />
                  Aucune cellule structurée disponible.
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </>
  );
}

function Summary({ label, value }: { label: string; value: string }) {
  return (
    <Card>
      <CardContent className="py-4">
        <p className="text-xs text-muted-foreground">{label}</p>
        <p className="mt-1 truncate text-sm font-semibold">{value}</p>
      </CardContent>
    </Card>
  );
}
