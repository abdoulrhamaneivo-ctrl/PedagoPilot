"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, createUuid, messageForError } from "@/lib/api-client";
import { useApiResource } from "@/lib/use-api-resource";
import { formatMinutes } from "@/lib/pedago-types";
import { CalendarDays, ChevronLeft, ChevronRight, Clock3, FileSignature, RefreshCw, Sparkles, Users } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";

type EventColor = "info" | "success" | "warning" | "destructive";
type SessionOccurrence = {
  id: string;
  classe_id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  duree_minutes: number;
  intitule_source: string;
  enseignant_source: string;
  type_seance: string;
  statut_suivi: "NON_RENSEIGNE" | "EFFECTUE" | "NON_EFFECTUE" | "ANNULE" | "REPORTE" | "PARTIEL";
  conflit_revision: boolean;
};
type WeeklyProgramme = {
  id: string;
  numero_semaine: number;
  date_debut: string;
  date_fin: string;
  version_courante_id: string | null;
};
type PageData<T> = T[] | { results: T[] };
type CalendarEvent = SessionOccurrence & { day: number; color: EventColor };
type CompletedModule = {
  id: string;
  intitule_officiel: string;
  statut: string;
  dernier_examen_type?: ExamEvent["type"] | null;
};
type ExamEvent = {
  id: string;
  examen_id: string;
  module_id: string;
  module_nom: string;
  type: "PROGRAMME" | "REPROGRAMME" | "COMPOSE" | "ANNULE";
  date: string;
  heure_debut: string;
  heure_fin: string;
  lieu: string;
};

const colorStyles: Record<EventColor, { dot: string; chip: string }> = {
  info: { dot: "bg-info", chip: "border-info/60 bg-info/10 text-info" },
  success: { dot: "bg-success", chip: "border-success/60 bg-success/10 text-success" },
  warning: { dot: "bg-warning", chip: "border-warning/60 bg-warning/10 text-warning" },
  destructive: { dot: "bg-destructive", chip: "border-destructive/60 bg-destructive/10 text-destructive" },
};
const weekDays = ["Dim", "Lun", "Mar", "Mer", "Jeu", "Ven", "Sam"];
const dateKey = (date: Date) =>
  date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" + String(date.getDate()).padStart(2, "0");
const statusColor = (session: SessionOccurrence): EventColor => {
  if (session.conflit_revision || session.statut_suivi === "NON_EFFECTUE") return "destructive";
  if (session.statut_suivi === "ANNULE" || session.statut_suivi === "REPORTE") return "warning";
  if (session.statut_suivi === "EFFECTUE" || session.statut_suivi === "PARTIEL") return "success";
  return "info";
};
const statusLabel: Record<SessionOccurrence["statut_suivi"], string> = {
  NON_RENSEIGNE: "À renseigner",
  EFFECTUE: "Effectuée",
  NON_EFFECTUE: "Non effectuée",
  ANNULE: "Annulée",
  REPORTE: "Reportée",
  PARTIEL: "Partielle",
};

export default function CalendarPage() {
  const { user, selectedClass, selectedClassId } = useSession();
  const [viewDate, setViewDate] = useState<Date | null>(null);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [examModuleId, setExamModuleId] = useState("");
  const [examStart, setExamStart] = useState("08:00");
  const [examEnd, setExamEnd] = useState("10:00");
  const [examLocation, setExamLocation] = useState("");
  const [examPassword, setExamPassword] = useState("");
  const [examBusy, setExamBusy] = useState(false);
  const [examMessage, setExamMessage] = useState("");
  const [examError, setExamError] = useState("");
  const selectedDayDetailsRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // The calendar date is initialized after hydration to avoid a server/client date mismatch.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setViewDate(new Date());
  }, []);

  useEffect(() => {
    if (!selectedDate) return;
    selectedDayDetailsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [selectedDate]);

  const range = useMemo(() => {
    if (!viewDate) return null;
    const first = new Date(viewDate.getFullYear(), viewDate.getMonth(), 1);
    const last = new Date(viewDate.getFullYear(), viewDate.getMonth() + 1, 0);
    return { start: dateKey(first), end: dateKey(last) };
  }, [viewDate]);
  const sessionsPath =
    selectedClassId && range
      ? "seances/?classe=" + encodeURIComponent(selectedClassId) + "&du=" + range.start + "&au=" + range.end
      : null;
  const { data, loading, error, reload } = useApiResource<SessionOccurrence[]>(sessionsPath);
  const sessions = data ?? [];
  const { data: programmesData, loading: programmesLoading, reload: reloadProgrammes } = useApiResource<PageData<WeeklyProgramme>>(
    selectedClassId ? `programmations/?classe=${encodeURIComponent(selectedClassId)}` : null,
  );
  const programmes = !programmesData ? [] : Array.isArray(programmesData) ? programmesData : programmesData.results;
  const completedPath = user?.role === "DIRECTEUR" && selectedClassId
    ? `modules/?classe=${encodeURIComponent(selectedClassId)}`
    : null;
  const { data: completedModulesData, reload: reloadModules } = useApiResource<CompletedModule[]>(completedPath);
  // Exceptional closures are eligible for an exam but remain visibly distinct as a status.
  const completedModules = (completedModulesData ?? []).filter(
    (module) => ["TERMINE", "CLOTURE_EXCEPTIONNEL"].includes(module.statut),
  );
  const availableExamModules = completedModules.filter(
    (module) => !["PROGRAMME", "REPROGRAMME", "COMPOSE"].includes(module.dernier_examen_type ?? ""),
  );
  const examsPath = selectedClassId && range
    ? `examens/?classe=${encodeURIComponent(selectedClassId)}&du=${range.start}&au=${range.end}`
    : null;
  const { data: examData, reload: reloadExams } = useApiResource<ExamEvent[]>(examsPath);
  const examRows = examData ?? [];

  if (!viewDate) {
    return (
      <div className="space-y-6">
        <PageHeader title="Calendrier pédagogique" description="Consultez les séances officielles de votre classe." />
        <Card className="grid min-h-80 place-items-center">
          <span className="h-8 w-8 animate-spin rounded-full border-2 border-primary/20 border-t-primary" role="status" />
        </Card>
      </div>
    );
  }

  const year = viewDate.getFullYear();
  const month = viewDate.getMonth();
  const firstDay = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const today = new Date();
  const isCurrentMonth = today.getFullYear() === year && today.getMonth() === month;
  const monthLabel = viewDate.toLocaleString("fr-FR", { month: "long", year: "numeric" });
  const monthName = viewDate.toLocaleString("fr-FR", { month: "short" });
  const events: CalendarEvent[] = sessions.map((session) => ({
    ...session,
    day: Number(session.date.slice(-2)),
    color: statusColor(session),
  }));
  const eventsByDay = new Map<number, CalendarEvent[]>();
  events.forEach((event) =>
    eventsByDay.set(event.day, [...(eventsByDay.get(event.day) ?? []), event]),
  );
  const upcoming = [...events].sort((a, b) =>
    (a.date + "T" + a.heure_debut).localeCompare(b.date + "T" + b.heure_debut),
  );
  const totalMinutes = sessions.reduce((sum, item) => sum + item.duree_minutes, 0);
  const completedCount = sessions.filter(
    (item) => item.statut_suivi === "EFFECTUE" || item.statut_suivi === "PARTIEL",
  ).length;
  const pendingCount = sessions.filter((item) => item.statut_suivi === "NON_RENSEIGNE").length;
  const moveMonth = (offset: number) => { setViewDate(new Date(year, month + offset, 1)); setSelectedDate(null); };
  const goToday = () => { setViewDate(new Date()); setSelectedDate(null); };
  const selectedDaySessions = selectedDate ? events.filter((event) => event.date === selectedDate) : [];
  const selectedProgramme = selectedDate
    ? programmes.find((item) => item.date_debut <= selectedDate && selectedDate <= item.date_fin)
    : undefined;
  const examsByDay = new Map<string, ExamEvent[]>();
  examRows.filter((exam) => exam.type !== "ANNULE").forEach((exam) => {
    examsByDay.set(exam.date, [...(examsByDay.get(exam.date) ?? []), exam]);
  });
  const selectedDayExams = selectedDate ? (examsByDay.get(selectedDate) ?? []) : [];

  async function scheduleExam(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedClassId || !selectedDate || !examModuleId) return;
    setExamBusy(true);
    setExamError("");
    setExamMessage("");
    try {
      const auth = await apiRequest<{ token: string }>("auth/reauth/", {
        method: "POST",
        body: JSON.stringify({ password: examPassword }),
      });
      await apiRequest("examens/", {
        method: "POST",
        headers: { "Idempotency-Key": createUuid() },
        body: JSON.stringify({
          module_id: examModuleId,
          date: selectedDate,
          heure_debut: examStart,
          heure_fin: examEnd,
          lieu: examLocation,
          reauth_token: auth.token,
        }),
      });
      setExamPassword("");
      setExamMessage("Examen programmé et inscrit dans l’historique de la classe.");
      reloadExams();
      reloadModules();
    } catch (cause) {
      setExamError(messageForError(cause));
    } finally {
      setExamBusy(false);
    }
  }

  async function markExamComposed(exam: ExamEvent) {
    if (!examPassword) {
      setExamError("Saisissez votre mot de passe dans le formulaire de programmation pour confirmer l’examen.");
      return;
    }
    setExamBusy(true);
    setExamError("");
    setExamMessage("");
    try {
      const auth = await apiRequest<{ token: string }>("auth/reauth/", {
        method: "POST",
        body: JSON.stringify({ password: examPassword }),
      });
      await apiRequest(`examens/${exam.examen_id}/composer/`, {
        method: "POST",
        headers: { "Idempotency-Key": createUuid() },
        body: JSON.stringify({ reauth_token: auth.token }),
      });
      setExamPassword("");
      setExamMessage(`${exam.module_nom} est maintenant marqué « terminé et composé ».`);
      reloadExams();
    } catch (cause) {
      setExamError(messageForError(cause));
    } finally {
      setExamBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Calendrier pédagogique"
        description={
          selectedClass
            ? "Séances officielles de " + selectedClass.nom + " · " + selectedClass.promotion + "."
            : "Consultez les séances officielles des classes qui vous sont attribuées."
        }
        actions={
          <Button variant="outline" onClick={() => { reload(); reloadProgrammes(); reloadExams(); reloadModules(); }} disabled={loading || !sessionsPath} isLoading={loading}>
            {!loading && <RefreshCw className="h-4 w-4" />}
            Actualiser
          </Button>
        }
      />

      <div className="grid gap-6 lg:grid-cols-3">
        <section className="space-y-4 lg:col-span-2">
          <Card className="overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border p-4">
              <div className="flex items-center gap-2">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10">
                  <CalendarDays className="h-4 w-4 text-primary" />
                </div>
                <h2 className="text-base font-semibold capitalize">{monthLabel}</h2>
              </div>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={goToday}>Aujourd’hui</Button>
                <div className="flex items-center gap-1">
                  <Button variant="ghost" size="icon" aria-label="Mois précédent" onClick={() => moveMonth(-1)}>
                    <ChevronLeft className="h-4 w-4" />
                  </Button>
                  <Button variant="ghost" size="icon" aria-label="Mois suivant" onClick={() => moveMonth(1)}>
                    <ChevronRight className="h-4 w-4" />
                  </Button>
                </div>
              </div>
            </div>

            {error && (
              <div className="m-4 rounded-lg border border-destructive/25 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">
                {error}
              </div>
            )}
            {!selectedClassId && !error && (
              <p className="p-8 text-center text-sm text-muted-foreground">
                Aucune classe n’est encore attribuée à ce compte.
              </p>
            )}

            <div className="p-2 sm:p-3">
              <div className="grid grid-cols-7 gap-1">
                {weekDays.map((day) => (
                  <div key={day} className="py-1 text-center text-2xs font-semibold uppercase tracking-wider text-muted-foreground">
                    {day}
                  </div>
                ))}
                {Array.from({ length: firstDay }).map((_, index) => (
                  <div key={"empty-" + index} className="min-h-[76px] rounded-lg sm:min-h-[96px]" />
                ))}
                {Array.from({ length: daysInMonth }, (_, index) => index + 1).map((day) => {
                  const isToday = isCurrentMonth && today.getDate() === day;
                  const dayEvents = eventsByDay.get(day) ?? [];
                  const dayKey = `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
                  const dayExams = examsByDay.get(dayKey) ?? [];
                  const dayProgramme = programmes.find((item) => item.date_debut <= dayKey && dayKey <= item.date_fin);
                  const isSelected = selectedDate === dayKey;
                  return (
                    <button
                      type="button"
                      key={day}
                      aria-label={`${new Date(`${dayKey}T12:00:00`).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" })}, ${dayEvents.length} séance(s), ${dayExams.length} examen(s)${dayProgramme ? `, semaine ${dayProgramme.numero_semaine}` : ""}`}
                      aria-pressed={isSelected}
                      aria-controls={isSelected ? "selected-day-agenda" : undefined}
                      onClick={() => setSelectedDate((current) => current === dayKey ? null : dayKey)}
                      className={`group flex min-h-[76px] w-full flex-col gap-1 rounded-lg border p-1 text-left transition-colors hover:border-primary/40 hover:bg-primary/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 sm:min-h-[96px] sm:p-1.5 ${isSelected ? "border-primary bg-primary/[0.06] ring-1 ring-primary/25" : "border-border"}`}
                    >
                      <div className="flex items-center justify-between">
                        <span className={"flex h-6 w-6 items-center justify-center rounded-full text-xs font-semibold " + (isToday ? "bg-primary text-primary-foreground" : "text-foreground group-hover:text-primary")}>
                          {day}
                        </span>
                        {dayProgramme && <span className="rounded bg-muted px-1 text-[9px] font-semibold text-muted-foreground sm:text-2xs">S{dayProgramme.numero_semaine}</span>}
                        {dayEvents.length > 0 && (
                          <span className="flex gap-0.5">
                            {dayEvents.slice(0, 3).map((event) => (
                              <span key={event.id} className={"h-1.5 w-1.5 rounded-full " + colorStyles[event.color].dot} />
                            ))}
                          </span>
                        )}
                        {dayExams.length > 0 && <span className="rounded bg-destructive px-1 text-[9px] font-semibold text-destructive-foreground">EXAM</span>}
                      </div>
                      {loading ? (
                        <span className="h-4 animate-pulse rounded bg-muted" />
                      ) : (
                        <div className="flex flex-col gap-1">
                          {dayEvents.slice(0, 2).map((event) => (
                            <div
                              key={event.id}
                              title={event.heure_debut + "–" + event.heure_fin + " · " + (event.intitule_source || "Séance")}
                              className={"overflow-hidden rounded-md border-l-2 px-1 py-0.5 " + colorStyles[event.color].chip}
                            >
                              <span className="block truncate text-2xs font-medium leading-tight">
                                <span className="sm:hidden">{event.heure_debut.slice(0, 5)}</span>
                                <span className="hidden sm:inline">{event.heure_debut.slice(0, 5)} {event.intitule_source || "Séance"}</span>
                              </span>
                            </div>
                          ))}
                          {dayEvents.length > 2 && (
                            <span className="px-1 text-2xs font-medium text-primary">+{dayEvents.length - 2} séances · ouvrir</span>
                          )}
                          {dayExams.slice(0, 1).map((exam) => (
                            <span key={exam.examen_id} className="truncate rounded-md border-l-2 border-destructive bg-destructive/10 px-1 py-0.5 text-2xs font-semibold text-destructive">{exam.heure_debut.slice(0, 5)} Examen</span>
                          ))}
                        </div>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="border-t border-border px-4 py-3 text-xs text-muted-foreground">
              Les dates et séances proviennent du planning officiel. Les jours sans cours restent vides.
            </div>
          </Card>

          {selectedDate && (
            <div id="selected-day-agenda" ref={selectedDayDetailsRef} className="scroll-mt-24">
              <Card className="overflow-hidden">
              <div className="flex flex-col gap-3 border-b border-border p-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h2 className="text-sm font-semibold">{new Date(`${selectedDate}T12:00:00`).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</h2>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {programmesLoading ? "Recherche de la semaine officielle…" : selectedProgramme ? `Semaine ${selectedProgramme.numero_semaine} · ${selectedProgramme.date_debut} au ${selectedProgramme.date_fin}` : "Aucune semaine officielle associée à cette date."}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                {user?.role === "DELEGUE" && (
                  <Link href={`/app/declarations?date=${encodeURIComponent(selectedDate)}`} className="inline-flex h-9 items-center justify-center gap-2 rounded-lg bg-primary px-3 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary-600">
                    <FileSignature className="h-4 w-4" />Déclarer cette journée
                  </Link>
                )}
                {user?.role === "DIRECTEUR" && (selectedProgramme?.version_courante_id ? (
                  <Link href={`/app/planning?programme=${encodeURIComponent(selectedProgramme.id)}`} className="inline-flex h-9 items-center justify-center gap-2 rounded-lg bg-primary px-3 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary-600">
                    <CalendarDays className="h-4 w-4" />Modifier cette semaine
                  </Link>
                ) : (
                  <Link href="/app/imports" className="inline-flex h-9 items-center justify-center gap-2 rounded-lg border border-border px-3 text-sm font-medium transition-colors hover:bg-accent">
                    <CalendarDays className="h-4 w-4" />Importer le planning
                  </Link>
                ))}
                </div>
              </div>
              {selectedDayExams.length > 0 && <div className="divide-y divide-destructive/15 border-b border-destructive/20 bg-destructive/[0.035]">{selectedDayExams.map((exam) => {
                const examHasEnded = new Date(`${exam.date}T${exam.heure_fin.slice(0, 5)}:00Z`) <= new Date();
                return <div key={exam.examen_id} className="flex flex-wrap items-center gap-3 px-4 py-3"><span className="rounded-md bg-destructive px-2 py-1 text-xs font-semibold text-destructive-foreground">EXAMEN</span><div className="min-w-0 flex-1"><p className="text-sm font-semibold">{exam.module_nom} · {exam.type === "COMPOSE" ? "Terminé et composé" : "Programmé"}</p><p className="text-xs text-muted-foreground">{exam.heure_debut.slice(0, 5)}–{exam.heure_fin.slice(0, 5)}{exam.lieu ? ` · ${exam.lieu}` : ""}</p></div>{user?.role === "DIRECTEUR" && exam.type === "PROGRAMME" && <Button size="sm" variant="outline" onClick={() => void markExamComposed(exam)} disabled={examBusy || !examHasEnded || !examPassword} title={!examHasEnded ? "Disponible après la fin prévue de l’examen" : undefined}>Marquer composé</Button>}</div>;
              })}</div>}
              {selectedDaySessions.length ? (
                <div className="divide-y divide-border">
                  {selectedDaySessions.map((event) => (
                    <div key={event.id} className="flex items-start gap-3 p-3 sm:p-4">
                      <span className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${colorStyles[event.color].dot}`} />
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-medium">{event.intitule_source || "Séance à préciser"}</p>
                        <p className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
                          <span className="inline-flex items-center gap-1"><Clock3 className="h-3.5 w-3.5" />{event.heure_debut.slice(0, 5)}–{event.heure_fin.slice(0, 5)}</span>
                          {event.enseignant_source && <span className="inline-flex items-center gap-1"><Users className="h-3.5 w-3.5" />{event.enseignant_source}</span>}
                          <span>{formatMinutes(event.duree_minutes)}</span>
                        </p>
                      </div>
                      <Badge variant={event.color === "success" ? "success" : event.color === "warning" ? "warning" : event.color === "destructive" ? "destructive" : "info"}>{statusLabel[event.statut_suivi]}</Badge>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="p-4 text-sm text-muted-foreground">Aucune séance officielle n’est prévue à cette date.</p>
              )}
              {user?.role === "DIRECTEUR" && (
                <div className="border-t border-border bg-muted/20 p-4">
                  <h3 className="text-sm font-semibold">Programmer un examen</h3>
                  <p className="mt-1 text-xs text-muted-foreground">Les modules terminés ou clôturés exceptionnellement, sans examen actif ou déjà composé, sont proposés. L’examen est enregistré séparément du planning et apparaît en rouge.</p>
                  {examError && <p role="alert" className="mt-3 rounded-lg border border-destructive/30 bg-destructive/5 p-2.5 text-sm text-destructive">{examError}</p>}
                  {examMessage && <p role="status" className="mt-3 rounded-lg border border-success/30 bg-success/5 p-2.5 text-sm text-success">{examMessage}</p>}
                  {availableExamModules.length === 0 ? <p className="mt-3 rounded-lg bg-background p-3 text-sm text-muted-foreground">Aucun module terminé ou clôturé exceptionnellement sans examen actif n’est disponible pour cette programmation.</p> : (
                    <form onSubmit={(event) => void scheduleExam(event)} className="mt-3 grid gap-3 sm:grid-cols-2">
                      <Select label="Module terminé ou clôturé exceptionnellement" required value={examModuleId} onChange={(event) => setExamModuleId(event.target.value)}>
                        <option value="">Choisir un module…</option>
                        {availableExamModules.map((module) => <option key={module.id} value={module.id}>{module.intitule_officiel}{module.statut === "CLOTURE_EXCEPTIONNEL" ? " · clôturé exceptionnellement" : ""}</option>)}
                      </Select>
                      <div className="grid grid-cols-2 gap-2">
                        <Input label="Début" type="time" required value={examStart} onChange={(event) => setExamStart(event.target.value)} />
                        <Input label="Fin" type="time" required value={examEnd} onChange={(event) => setExamEnd(event.target.value)} />
                      </div>
                      <Input label="Salle ou lieu (facultatif)" value={examLocation} maxLength={120} onChange={(event) => setExamLocation(event.target.value)} />
                      <Input label="Mot de passe directeur · programmer ou confirmer composé" type="password" autoComplete="current-password" required value={examPassword} onChange={(event) => setExamPassword(event.target.value)} />
                      <div className="sm:col-span-2"><Button type="submit" isLoading={examBusy} disabled={examBusy || !examModuleId}><CalendarDays className="h-4 w-4" />Programmer le {new Date(`${selectedDate}T12:00:00`).toLocaleDateString("fr-FR")}</Button></div>
                    </form>
                  )}
                </div>
              )}
              </Card>
            </div>
          )}
        </section>

        <aside className="space-y-6">
          <Card className="p-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Résumé du mois</h2>
              <Sparkles className="h-4 w-4 text-primary" />
            </div>
            <div className="mt-4 grid grid-cols-2 gap-3">
              <div className="rounded-lg bg-primary/10 p-3">
                <p className="text-xs text-muted-foreground">Séances prévues</p>
                <p className="mt-1 text-xl font-bold text-primary">{loading ? "…" : sessions.length}</p>
              </div>
              <div className="rounded-lg bg-success/10 p-3">
                <p className="text-xs text-muted-foreground">Volume planifié</p>
                <p className="mt-1 text-xl font-bold text-success">{loading ? "…" : formatMinutes(totalMinutes)}</p>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <Badge variant="success">{completedCount} renseignée(s)</Badge>
              <Badge variant={pendingCount ? "warning" : "secondary"}>{pendingCount} à renseigner</Badge>
            </div>
          </Card>

          <Card className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-border p-4">
              <h2 className="text-sm font-semibold">Séances du mois</h2>
              <span className="rounded-md bg-muted px-2 py-0.5 text-2xs font-medium capitalize text-muted-foreground">
                {monthName} {year}
              </span>
            </div>
            {loading ? (
              <p className="p-5 text-sm text-muted-foreground" role="status">Chargement du planning…</p>
            ) : upcoming.length === 0 ? (
              <p className="p-5 text-sm text-muted-foreground">Aucune séance publiée sur ce mois.</p>
            ) : (
              <div className="max-h-[390px] divide-y divide-border overflow-y-auto">
                {upcoming.slice(0, 30).map((event) => (
                  <div key={event.id} className="flex items-center gap-3 p-3">
                    <div className="flex flex-col items-center rounded-lg border border-border bg-muted/40 px-2 py-1.5">
                      <span className="text-sm font-bold leading-none">{event.day}</span>
                      <span className="text-2xs font-medium uppercase text-muted-foreground">{monthName}</span>
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium">{event.intitule_source || "Séance à préciser"}</p>
                      <p className="mt-0.5 flex items-center gap-1 text-2xs text-muted-foreground">
                        <Clock3 className="h-3 w-3" />{event.heure_debut.slice(0, 5)}–{event.heure_fin.slice(0, 5)}
                        {event.enseignant_source && <><span>·</span><Users className="h-3 w-3" /><span className="truncate">{event.enseignant_source}</span></>}
                      </p>
                    </div>
                    <span className={"h-2 w-2 shrink-0 rounded-full " + colorStyles[event.color].dot} />
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card className="p-4">
            <h2 className="text-sm font-semibold">État des séances</h2>
            <div className="mt-3 space-y-2">
              {[
                { label: "À renseigner", color: "info" as EventColor, count: sessions.filter((item) => item.statut_suivi === "NON_RENSEIGNE").length },
                { label: "Effectuées", color: "success" as EventColor, count: sessions.filter((item) => item.statut_suivi === "EFFECTUE" || item.statut_suivi === "PARTIEL").length },
                { label: "Reportées ou annulées", color: "warning" as EventColor, count: sessions.filter((item) => item.statut_suivi === "ANNULE" || item.statut_suivi === "REPORTE").length },
                { label: "Conflit de révision", color: "destructive" as EventColor, count: sessions.filter((item) => item.conflit_revision).length },
              ].map((item) => (
                <div key={item.label} className="flex items-center gap-2 text-sm">
                  <span className={"h-2.5 w-2.5 rounded-full " + colorStyles[item.color].dot} />
                  <span className="font-medium">{item.label}</span>
                  <span className="ml-auto text-muted-foreground">{loading ? "…" : item.count}</span>
                </div>
              ))}
            </div>
          </Card>
        </aside>
      </div>
    </div>
  );
}
