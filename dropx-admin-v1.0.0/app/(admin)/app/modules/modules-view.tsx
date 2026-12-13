"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { ApiError, apiRequest, createUuid, messageForError } from "@/lib/api-client";
import {
  classQuery,
  formatMinutes,
  type ModuleDetail,
  type ModuleProgress,
  type ModuleScheduleEntry,
} from "@/lib/pedago-types";
import { useApiResource } from "@/lib/use-api-resource";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Clock3,
  RotateCcw,
  Send,
  type LucideIcon,
} from "lucide-react";
import { useRef, useState, type FormEvent, type SyntheticEvent } from "react";

export function ModulesView() {
  const { user, selectedClass, selectedClassId } = useSession();
  const [statusFilter, setStatusFilter] = useState("TOUS");
  const path = selectedClassId ? `modules/${classQuery(selectedClassId)}` : "modules/";
  const { data, loading, error, reload } = useApiResource<ModuleProgress[]>(path);
  const modules = data ?? [];
  const totalMinutes = modules.reduce((sum, module) => sum + module.volume_minutes, 0);
  const remainingMinutes = modules.reduce((sum, module) => sum + module.heures_restantes_min, 0);
  const outstanding = modules.filter((module) => module.statut !== "TERMINE").length;
  const visibleModules = statusFilter === "TOUS"
    ? modules
    : statusFilter === "OUVERTS"
      ? modules.filter((module) => !["TERMINE", "CLOTURE_EXCEPTIONNEL"].includes(module.statut))
      : modules.filter((module) => module.statut === statusFilter);

  return (
    <>
      <PageHeader
        title="Modules et progression"
        description={
          selectedClass
            ? `Volumes et états pour ${selectedClass.nom} · ${selectedClass.promotion}.`
            : "Consultez les volumes officiels et les heures de cours réalisées."
        }
      />
      <div className="mt-5 grid gap-3 sm:grid-cols-3">
        <Summary icon={BookOpen} title="Modules" value={loading ? "…" : String(modules.length)} />
        <Summary
          icon={Clock3}
          title="Volume officiel"
          value={loading ? "…" : formatMinutes(totalMinutes)}
        />
        <Summary
          icon={AlertTriangle}
          title="Restant à effectuer"
          value={loading ? "…" : `${formatMinutes(remainingMinutes)} · ${outstanding} modules`}
          warn={remainingMinutes > 0}
        />
      </div>

      {error && (
        <div
          role="alert"
          className="mt-4 flex items-center justify-between gap-3 rounded-xl border border-destructive/25 bg-destructive/5 p-4 text-sm"
        >
          <span className="text-destructive">{error}</span>
          <Button size="sm" variant="outline" onClick={reload}>
            Réessayer
          </Button>
        </div>
      )}
      {loading && (
        <div className="mt-4 grid gap-3 lg:grid-cols-2">
          {[1, 2, 3, 4].map((item) => (
            <div
              key={item}
              className="h-44 animate-pulse rounded-xl border border-border bg-card"
            />
          ))}
        </div>
      )}
      {!loading && !error && modules.length === 0 && (
        <div className="mt-4 rounded-xl border border-dashed border-border bg-card p-10 text-center">
          <BookOpen className="mx-auto h-8 w-8 text-muted-foreground" />
          <h2 className="mt-3 text-base font-semibold">Aucun module dans ce périmètre</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Les modules apparaissent après la création du référentiel ou la confirmation d’un emploi
            du temps importé.
          </p>
        </div>
      )}

      {!loading && modules.length > 0 && (
        <>
        <Card className="mt-4">
          <CardContent className="flex flex-col gap-3 py-3 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <p className="text-sm font-semibold">Filtrer les modules</p>
              <p className="mt-1 text-xs text-muted-foreground">Retrouvez rapidement les modules terminés ou encore ouverts.</p>
            </div>
            <Select label="État du module" containerClassName="w-full sm:max-w-xs" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="TOUS">Tous les modules ({modules.length})</option>
              <option value="TERMINE">Terminés ({modules.filter((module) => module.statut === "TERMINE").length})</option>
              <option value="OUVERTS">Encore ouverts ({outstanding})</option>
              <option value="CLOTURE_EXCEPTIONNEL">Clôturés exceptionnellement</option>
              <option value="VOLUME_ATTEINT">Volume atteint · fin à signaler</option>
              <option value="EN_COURS">En cours</option>
              <option value="NON_COMMENCE">À commencer</option>
            </Select>
          </CardContent>
        </Card>
        {visibleModules.length === 0 ? (
          <Card className="mt-4"><CardContent className="py-10 text-center text-sm text-muted-foreground">Aucun module ne correspond à ce filtre.</CardContent></Card>
        ) : (
        <div className="mt-4 grid gap-3 lg:grid-cols-2">
          {visibleModules.map((module) => (
            <ModuleCard key={module.id} module={module} role={user?.role} onUpdated={reload} />
          ))}
        </div>
        )}
        </>
      )}
    </>
  );
}

function Summary({
  icon: Icon,
  title,
  value,
  warn = false,
}: {
  icon: LucideIcon;
  title: string;
  value: string;
  warn?: boolean;
}) {
  return (
    <Card>
      <CardContent className="flex items-center gap-3 pt-4">
        <span
          className={`flex h-10 w-10 items-center justify-center rounded-lg ${warn ? "bg-warning/10 text-warning" : "bg-primary/8 text-primary"}`}
        >
          <Icon className="h-5 w-5" />
        </span>
        <div>
          <p className="text-xs text-muted-foreground">{title}</p>
          <p className="mt-1 text-lg font-semibold tabular-nums">{value}</p>
        </div>
      </CardContent>
    </Card>
  );
}

function ModuleCard({
  module,
  role,
  onUpdated,
}: {
  module: ModuleProgress;
  role?: string;
  onUpdated: () => void;
}) {
  const [password, setPassword] = useState("");
  const [justification, setJustification] = useState("");
  const [observation, setObservation] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [schedule, setSchedule] = useState<ModuleDetail | null>(null);
  const [scheduleLoading, setScheduleLoading] = useState(false);
  const [scheduleError, setScheduleError] = useState("");
  const idempotencyKey = useRef<string | null>(null);
  const scheduleRequested = useRef(false);
  const progress =
    module.volume_minutes > 0
      ? Math.min(100, Math.round((module.heures_effectuees_min / module.volume_minutes) * 100))
      : 0;
  const finished = ["TERMINE", "CLOTURE_EXCEPTIONNEL"].includes(module.statut);
  const canSignalEnd = role === "DELEGUE" && !finished;
  const canReopen = role === "DIRECTEUR" && finished;
  const statusLabel: Record<string, string> = {
    NON_COMMENCE: "À commencer",
    EN_COURS: "En cours",
    VOLUME_ATTEINT: "Volume atteint",
    TERMINE: "Terminé",
    CLOTURE_EXCEPTIONNEL: "Clôture exceptionnelle",
  };

  async function submitAction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    setError("");
    try {
      const auth = await apiRequest<{ token: string }>("auth/reauth/", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      const key = idempotencyKey.current ?? createUuid();
      idempotencyKey.current = key;
      await apiRequest(
        canSignalEnd ? `modules/${module.id}/signaler-fin/` : `modules/${module.id}/rouvrir/`,
        {
          method: "POST",
          headers: { "Idempotency-Key": key },
          body: JSON.stringify(
            canSignalEnd
              ? { reauth_token: auth.token, observation }
              : { reauth_token: auth.token, justification },
          ),
        },
      );
      idempotencyKey.current = null;
      setPassword("");
      setJustification("");
      setObservation("");
      setSchedule(null);
      scheduleRequested.current = false;
      setMessage(
        canSignalEnd ? "Fin du module signalée au Directeur." : "Le module a été rouvert.",
      );
      onUpdated();
    } catch (cause) {
      setError(
        cause instanceof ApiError && cause.status === 401
          ? "Mot de passe incorrect ou réauthentification expirée."
          : messageForError(cause),
      );
    } finally {
      setBusy(false);
    }
  }

  async function loadSchedule(event: SyntheticEvent<HTMLDetailsElement>) {
    if (!event.currentTarget.open || scheduleRequested.current) return;
    await refreshSchedule();
  }

  async function refreshSchedule() {
    scheduleRequested.current = true;
    setScheduleLoading(true);
    setScheduleError("");
    try {
      setSchedule(await apiRequest<ModuleDetail>(`modules/${module.id}/`));
    } catch (cause) {
      scheduleRequested.current = false;
      setScheduleError(messageForError(cause));
    } finally {
      setScheduleLoading(false);
    }
  }

  return (
    <Card className="overflow-hidden transition-[border-color,box-shadow] duration-200 hover:border-primary/25 hover:shadow-dropdown">
      <CardContent className="pt-5">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-2xs font-semibold uppercase tracking-wide text-muted-foreground">
              Semestre {module.semestre}
              {module.code ? ` · ${module.code}` : ""}
            </p>
            <h2 className="mt-1 truncate text-base font-semibold">{module.intitule_officiel}</h2>
          </div>
          <Badge
            variant={
              module.statut === "TERMINE"
                ? "success"
                : module.statut === "CLOTURE_EXCEPTIONNEL" || module.statut === "VOLUME_ATTEINT"
                  ? "warning"
                  : module.statut === "EN_COURS"
                    ? "info"
                    : "secondary"
            }
          >
            {module.statut === "TERMINE" && module.dernier_examen_type === "COMPOSE"
              ? "Terminé · composé"
              : statusLabel[module.statut] ?? module.statut}
          </Badge>
        </div>
        <div className="mt-4 flex items-baseline gap-2">
          <span className="text-lg font-semibold text-primary">
            {formatMinutes(module.heures_effectuees_min)}
          </span>
          <span className="text-xs text-muted-foreground">
            effectuées sur {formatMinutes(module.volume_minutes)} officielles
          </span>
          <span className="ml-auto text-xs font-semibold tabular-nums">{progress}%</span>
        </div>
        <div
          className="mt-2 h-2 overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-label={`Progression ${module.intitule_officiel}`}
          aria-valuenow={progress}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className="h-full rounded-full bg-primary transition-[width] duration-500 motion-reduce:transition-none"
            style={{ width: `${progress}%` }}
          />
        </div>
        <dl className="mt-4 grid grid-cols-3 gap-2 rounded-lg bg-muted/70 p-3 text-xs">
          <div>
            <dt className="text-muted-foreground">Restant officiel</dt>
            <dd className="mt-1 font-semibold">{formatMinutes(module.heures_restantes_min)}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Échu programmé</dt>
            <dd className="mt-1 font-semibold">
              {formatMinutes(module.heures_echues_programmees_min)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Capacité future</dt>
            <dd className="mt-1 font-semibold">{formatMinutes(module.capacite_future_min)}</dd>
          </div>
        </dl>
        {message && (
          <p
            role="status"
            className="mt-3 flex items-center gap-2 text-xs font-medium text-success"
          >
            <CheckCircle2 className="h-4 w-4" />
            {message}
          </p>
        )}
        {error && (
          <p role="alert" className="mt-3 text-xs text-destructive">
            {error}
          </p>
        )}
        {(canSignalEnd || canReopen) && (
          <details className="mt-4 border-t border-border pt-3">
            <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium text-primary">
              <span className="flex h-7 w-7 items-center justify-center rounded-md bg-primary/8">
                {canSignalEnd ? (
                  <Send className="h-3.5 w-3.5" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" />
                )}
              </span>
              {canSignalEnd ? "Signaler la fin du module" : "Rouvrir le module"}
            </summary>
            <form onSubmit={submitAction} className="mt-3 space-y-3">
              <p className="text-xs leading-relaxed text-muted-foreground">
                {canSignalEnd
                  ? "Le Directeur sera informé. La fin ne sera prise en compte qu’après validation des règles par le serveur."
                  : "Cette action est tracée et demande une nouvelle authentification."}
              </p>
              {canSignalEnd && (
                <Input
                  label="Observation (facultatif)"
                  maxLength={1000}
                  value={observation}
                  onChange={(event) => {
                    idempotencyKey.current = null;
                    setObservation(event.target.value);
                  }}
                />
              )}{" "}
              {canReopen && (
                <Input
                  label="Motif de réouverture"
                  required
                  maxLength={1000}
                  value={justification}
                  onChange={(event) => {
                    idempotencyKey.current = null;
                    setJustification(event.target.value);
                  }}
                />
              )}
              <Input
                label="Mot de passe actuel"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
              <Button type="submit" size="sm" isLoading={busy}>
                {canSignalEnd ? "Confirmer le signalement" : "Confirmer la réouverture"}
              </Button>
            </form>
          </details>
        )}
        <details className="mt-4 border-t border-border pt-3" onToggle={loadSchedule}>
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-sm font-medium">
            <span>Voir les séances et l’historique</span>
            <span className="text-xs font-normal text-muted-foreground">
              {schedule
                ? `${schedule.seances_programmees.length} séance(s) · ${schedule.historique_programmation.length} ancienne(s)`
                : "Planning du module"}
            </span>
          </summary>
          {scheduleLoading && (
            <p className="mt-3 text-xs text-muted-foreground" role="status">
              Chargement du planning du module…
            </p>
          )}
          {scheduleError && (
            <div className="mt-3 flex items-center justify-between gap-3 text-xs text-destructive" role="alert">
              <span>{scheduleError}</span>
              <Button size="sm" variant="outline" type="button" onClick={() => void refreshSchedule()}>
                Réessayer
              </Button>
            </div>
          )}
          {schedule && !scheduleLoading && (
            <div className="mt-3 space-y-4">
              <ScheduleSection title="Séances du planning actuel" entries={schedule.seances_programmees} />
              <ScheduleSection title="Anciennes versions publiées" entries={schedule.historique_programmation} historical />
              <section aria-label="Historique de fin et de réouverture du module">
                <h3 className="text-xs font-semibold">Historique des décisions</h3>
                {schedule.evenements_fin.length === 0 ? (
                  <p className="mt-1 text-xs text-muted-foreground">Aucune fin ou réouverture enregistrée.</p>
                ) : (
                  <ul className="mt-2 space-y-2">
                    {schedule.evenements_fin.map((item) => (
                      <li key={item.id} className="rounded-md bg-muted/60 px-3 py-2 text-xs">
                        <p className="font-medium">{lifecycleLabel[item.type] ?? item.type} · {formatAbidjanDateTime(item.le)}</p>
                        <p className="mt-1 text-muted-foreground">
                          {formatMinutes(item.heures_effectuees_min)} effectuées · {formatMinutes(item.heures_restantes_min)} restantes
                          {item.observation_ou_justification ? ` · ${item.observation_ou_justification}` : ""}
                        </p>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          )}
        </details>
      </CardContent>
    </Card>
  );
}

const declarationLabel: Record<string, string> = {
  EFFECTUE: "Effectué",
  NON_EFFECTUE: "Non effectué",
  PARTIEL: "Partiel",
  REPORTE: "Reporté",
  ANNULE: "Annulé",
  NON_RENSEIGNE: "Non renseigné",
};

const lifecycleLabel: Record<string, string> = {
  FIN_NORMALE: "Fin du module signalée",
  FIN_ANTICIPEE: "Clôture anticipée",
  REOUVERTURE: "Réouverture manuelle",
  REOUVERTURE_AUTO: "Réouverture automatique",
};

function formatScheduleDate(value: string): string {
  return new Intl.DateTimeFormat("fr-FR", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${value}T00:00:00Z`));
}

function formatAbidjanDateTime(value: string): string {
  return new Intl.DateTimeFormat("fr-FR", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Africa/Abidjan",
  }).format(new Date(value));
}

function ScheduleSection({
  title,
  entries,
  historical = false,
}: {
  title: string;
  entries: ModuleScheduleEntry[];
  historical?: boolean;
}) {
  return (
    <section>
      <h3 className="text-xs font-semibold">{title}</h3>
      {entries.length === 0 ? (
        <p className="mt-1 text-xs text-muted-foreground">Aucune séance à afficher.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {entries.map((entry) => (
            <li key={entry.id} className="flex flex-col gap-1 rounded-md bg-muted/60 px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between">
              <span>
                <span className="font-medium">Semaine {entry.numero_semaine} · {formatScheduleDate(entry.date)}</span>
                <span className="text-muted-foreground"> · {entry.heure_debut.slice(0, 5)}–{entry.heure_fin.slice(0, 5)} · {formatMinutes(entry.duree_minutes)}</span>
                <span className="block text-muted-foreground">
                  {entry.enseignant_nom || entry.enseignant_source || "Enseignant non renseigné"}
                  {entry.intitule_source ? ` · ${entry.intitule_source}` : ""}
                </span>
              </span>
              <Badge variant={historical ? "secondary" : entry.statut_declaration === "EFFECTUE" ? "success" : "outline"}>
                {historical ? `Version ${entry.numero_version} remplacée` : declarationLabel[entry.statut_declaration ?? "NON_RENSEIGNE"] ?? "Non renseigné"}
              </Badge>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
