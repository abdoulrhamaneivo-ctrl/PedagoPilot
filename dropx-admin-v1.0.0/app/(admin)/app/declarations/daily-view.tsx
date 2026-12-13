"use client";

import { useRef, useState, type FormEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { PageHeader } from "@/components/layout/page-header";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, createUuid, messageForError } from "@/lib/api-client";
import { useApiResource } from "@/lib/use-api-resource";
import { CalendarDays, CheckCircle2, ChevronLeft, ChevronRight, Clock3, FileSignature, LoaderCircle } from "lucide-react";

type Seance = {
  id: string;
  seance_id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  duree_minutes: number;
  module_id: string | null;
  intitule_source: string;
  enseignant_source: string;
  statut_suivi: string;
  conflit_revision: boolean;
};
type Choice = {
  statut: string;
  observation: string;
  date_report: string;
  heure_debut_report: string;
  heure_fin_report: string;
};
const options = [
  { value: "EFFECTUE", label: "Cours effectué" },
  { value: "NON_EFFECTUE", label: "Cours non effectué" },
  { value: "ANNULE", label: "Séance annulée" },
  { value: "REPORTE", label: "Séance reportée" },
  { value: "PARTIEL", label: "Cours partiellement effectué" },
];
function abidjanNow() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Africa/Abidjan",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date());
  const get = (key: string) => parts.find((part) => part.type === key)?.value ?? "00";
  return {
    date: `${get("year")}-${get("month")}-${get("day")}`,
    time: `${get("hour")}:${get("minute")}`,
  };
}

function shiftDay(value: string, offset: number) {
  const day = new Date(`${value}T12:00:00`);
  day.setDate(day.getDate() + offset);
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
}

export function DailyDeclarationView() {
  const { user, selectedClassId } = useSession();
  const formRef = useRef<HTMLFormElement>(null);
  const [day, setDay] = useState(() => {
    if (typeof window !== "undefined") {
      const requestedDate = new URLSearchParams(window.location.search).get("date");
      if (requestedDate && /^\d{4}-\d{2}-\d{2}$/.test(requestedDate)) return requestedDate;
    }
    return abidjanNow().date;
  });
  const path = selectedClassId
    ? `seances/?classe=${encodeURIComponent(selectedClassId)}&date=${day}`
    : null;
  const { data, loading, error, reload } = useApiResource<Seance[]>(path);
  const sessions = data ?? [];
  const [choiceState, setChoiceState] = useState<{
    scope: string;
    values: Record<string, Choice>;
  }>({ scope: "", values: {} });
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [success, setSuccess] = useState("");
  const idempotencyKey = useRef<string | null>(null);
  const idempotencyScope = useRef<string | null>(null);
  const scope = `${selectedClassId ?? ""}:${day}`;
  const choices = choiceState.scope === scope ? choiceState.values : {};
  const now = abidjanNow();
  const alreadyDeclared = sessions.filter((session) => session.statut_suivi !== "NON_RENSEIGNE");
  const eligible = sessions.filter(
    (session) =>
      session.statut_suivi === "NON_RENSEIGNE" &&
      (session.date < now.date || (session.date === now.date && session.heure_debut <= now.time)),
  );
  const selected = eligible.filter((session) => choices[session.id]?.statut);

  function update(id: string, value: Partial<Choice>) {
    idempotencyKey.current = null;
    setChoiceState((current) => {
      const currentValues = current.scope === scope ? current.values : {};
      return {
        scope,
        values: {
          ...currentValues,
          [id]: {
            ...(currentValues[id] ?? {
              statut: "",
              observation: "",
              date_report: "",
              heure_debut_report: "",
              heure_fin_report: "",
            }),
            ...value,
          },
        },
      };
    });
  }

  async function sign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setActionError("");
    setSuccess("");
    try {
      if (!selectedClassId || selected.length === 0) {
        throw new Error("Choisissez au moins une séance avant de signer le lot.");
      }
      const declarations = selected.map((session) => {
        const choice = choices[session.id];
        if (["ANNULE", "REPORTE", "PARTIEL"].includes(choice.statut) && !choice.observation.trim())
          throw new Error(
            "Ajoutez un motif court pour chaque séance annulée, reportée ou partielle.",
          );
        if (
          choice.statut === "REPORTE" &&
          (!choice.date_report || !choice.heure_debut_report || !choice.heure_fin_report)
        )
          throw new Error("Pour un report, indiquez la date et les heures prévues.");
        return {
          seance_id: session.seance_id,
          statut: choice.statut,
          ...(choice.observation ? { observation: choice.observation } : {}),
          ...(choice.statut === "REPORTE"
            ? {
                date_report: choice.date_report,
                heure_debut_report: choice.heure_debut_report,
                heure_fin_report: choice.heure_fin_report,
              }
            : {}),
        };
      });
      if (idempotencyScope.current !== scope) {
        idempotencyScope.current = scope;
        idempotencyKey.current = null;
      }
      const key = idempotencyKey.current ?? createUuid();
      idempotencyKey.current = key;
      const auth = await apiRequest<{ token: string }>("auth/reauth/", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      await apiRequest("declarations/lots/", {
        method: "POST",
        headers: { "Idempotency-Key": key },
        body: JSON.stringify({
          classe_id: selectedClassId,
          date: day,
          declarations,
          cle_idempotence: key,
          reauth_token: auth.token,
        }),
      });
      idempotencyKey.current = null;
      setPassword("");
      setChoiceState({ scope, values: {} });
      setSuccess("Votre lot de déclarations a été signé et transmis au Directeur.");
      reload();
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Déclarer ma journée"
        description="Indiquez le résultat des séances de votre classe. La signature est enregistrée au nom du Délégué."
      />
      <Card className="mt-5">
        <CardContent className="grid gap-3 py-4 md:grid-cols-[minmax(210px,280px)_auto_1fr] md:items-end">
          <Input
            label="Date du planning"
            type="date"
            value={day}
            onChange={(event) => {
              setDay(event.target.value);
              idempotencyKey.current = null;
            }}
          />
          <div className="flex items-center gap-1">
            <Button type="button" size="icon" variant="outline" aria-label="Jour précédent" onClick={() => { setDay((value) => shiftDay(value, -1)); idempotencyKey.current = null; }}><ChevronLeft className="h-4 w-4" /></Button>
            <Button type="button" variant="outline" onClick={() => { setDay(abidjanNow().date); idempotencyKey.current = null; }}>Aujourd’hui</Button>
            <Button type="button" size="icon" variant="outline" aria-label="Jour suivant" onClick={() => { setDay((value) => shiftDay(value, 1)); idempotencyKey.current = null; }}><ChevronRight className="h-4 w-4" /></Button>
          </div>
          <p className="text-xs text-muted-foreground md:pb-2">
            Vous pouvez ouvrir directement une date depuis le calendrier. Fuseau métier : Africa/Abidjan ; une séance ne peut être signée avant son heure de début.
          </p>
        </CardContent>
      </Card>
      {(error || actionError) && (
        <p
          role="alert"
          className="mt-3 rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive"
        >
          {actionError || error}
          {actionError && user?.role === "DELEGUE" && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="ml-3 border-destructive/30 text-destructive"
              disabled={busy}
              onClick={() => formRef.current?.requestSubmit()}
            >
              Réessayer la signature
            </Button>
          )}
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
      {loading && (
        <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
          <LoaderCircle className="h-4 w-4 animate-spin" />
          Chargement des séances…
        </div>
      )}
      {!loading && sessions.length === 0 && (
        <Card className="mt-4">
          <CardContent className="py-12 text-center">
            <CalendarDays className="mx-auto h-8 w-8 text-muted-foreground" />
            <h2 className="mt-3 font-semibold">Aucun cours programmé à cette date</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              La date est déterminée à partir des semaines et dates réelles du planning.
            </p>
          </CardContent>
        </Card>
      )}
      {!loading && alreadyDeclared.length > 0 && (
        <Card className="mt-4">
          <CardHeader>
            <CardTitle>Déjà déclarées</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {alreadyDeclared.map((session) => (
              <div
                key={session.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-muted/50 p-3"
              >
                <div>
                  <p className="text-sm font-medium">
                    {session.heure_debut}–{session.heure_fin} · {session.intitule_source}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {session.enseignant_source || "Enseignant non indiqué"}
                  </p>
                </div>
                <Badge variant={session.statut_suivi === "EFFECTUE" ? "success" : "secondary"}>
                  {options.find((item) => item.value === session.statut_suivi)?.label ??
                    session.statut_suivi}
                </Badge>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
      {!loading && eligible.length === 0 && sessions.length > 0 && (
        <Card className="mt-4">
          <CardContent className="py-8 text-center text-sm text-muted-foreground">
            {alreadyDeclared.length === sessions.length
              ? "Toutes les séances de cette journée ont déjà été déclarées."
              : "Les séances encore non déclarées apparaîtront à leur heure de début, heure d’Abidjan, pour éviter une signature anticipée."}
          </CardContent>
        </Card>
      )}
      {eligible.length > 0 && user?.role !== "DELEGUE" && (
        <Card className="mt-4">
          <CardHeader>
            <CardTitle>Séances en attente de déclaration</CardTitle>
            <p className="mt-1 text-sm text-muted-foreground">
              Le Délégué de classe renseigne ces séances et signe leur transmission au Directeur.
            </p>
          </CardHeader>
          <CardContent className="space-y-2">
            {eligible.map((session) => (
              <div
                key={session.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-3"
              >
                <div>
                  <p className="text-sm font-medium">
                    {session.heure_debut}–{session.heure_fin} · {session.intitule_source}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {session.enseignant_source || "Enseignant non indiqué"}
                  </p>
                </div>
                <Badge variant="warning">En attente</Badge>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
      {eligible.length > 0 && user?.role === "DELEGUE" && (
        <form ref={formRef} onSubmit={(event) => void sign(event)} className="mt-4 space-y-3">
          {eligible.map((session) => {
            const choice = choices[session.id] ?? {
              statut: "",
              observation: "",
              date_report: "",
              heure_debut_report: "",
              heure_fin_report: "",
            };
            return (
              <Card key={session.id}>
                <CardContent className="grid gap-3 py-4 lg:grid-cols-[minmax(180px,0.8fr)_minmax(200px,1fr)_minmax(230px,1fr)] lg:items-start">
                  <div>
                    <div className="flex items-center gap-2 text-sm font-semibold tabular-nums">
                      <Clock3 className="h-4 w-4 text-primary" />
                      {session.heure_debut}–{session.heure_fin}
                    </div>
                    <p className="mt-2 text-sm font-medium">{session.intitule_source}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {session.enseignant_source || "Enseignant non indiqué"}
                    </p>
                    {session.conflit_revision && (
                      <Badge variant="warning" className="mt-2">
                        Planning révisé · conflit à vérifier
                      </Badge>
                    )}
                  </div>
                  <Select
                    label="Résultat de la séance"
                    required
                    value={choice.statut}
                    onChange={(event) => update(session.id, { statut: event.target.value })}
                  >
                    <option value="">Choisir…</option>
                    {options.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </Select>
                  {choice.statut && (
                    <div className="space-y-3">
                      {["ANNULE", "REPORTE", "PARTIEL"].includes(choice.statut) && (
                        <Input
                          label="Motif court obligatoire"
                          required
                          maxLength={1000}
                          value={choice.observation}
                          onChange={(event) =>
                            update(session.id, { observation: event.target.value })
                          }
                        />
                      )}
                      {choice.statut === "REPORTE" && (
                        <div className="grid grid-cols-2 gap-2">
                          <Input
                            label="Nouvelle date"
                            type="date"
                            required
                            value={choice.date_report}
                            onChange={(event) =>
                              update(session.id, { date_report: event.target.value })
                            }
                          />
                          <Input
                            label="Début"
                            type="time"
                            required
                            value={choice.heure_debut_report}
                            onChange={(event) =>
                              update(session.id, { heure_debut_report: event.target.value })
                            }
                          />
                          <Input
                            label="Fin"
                            type="time"
                            required
                            value={choice.heure_fin_report}
                            onChange={(event) =>
                              update(session.id, { heure_fin_report: event.target.value })
                            }
                          />
                        </div>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
          {user?.role === "DELEGUE" && (
            <Card>
              <CardHeader>
                <CardTitle>Signer et transmettre</CardTitle>
                <p className="mt-1 text-xs text-muted-foreground">
                  {selected.length} séance(s) sélectionnée(s) · la signature est transmise au
                  Directeur et ne peut pas être modifiée sans rectification tracée.
                </p>
              </CardHeader>
              <CardContent className="flex flex-col gap-3 sm:flex-row sm:items-end">
                <Input
                  label="Mot de passe actuel"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
                <Button
                  type="submit"
                  isLoading={busy}
                  disabled={busy || selected.length === 0 || !selectedClassId}
                >
                  <FileSignature className="h-4 w-4" />
                  Signer {selected.length ? `(${selected.length})` : "le lot"}
                </Button>
              </CardContent>
            </Card>
          )}
          {user?.role !== "DELEGUE" && (
            <p className="rounded-lg bg-muted p-3 text-sm text-muted-foreground">
              <CheckCircle2 className="mr-2 inline h-4 w-4" />
              La saisie et la signature des lots sont réservées au Délégué de classe.
            </p>
          )}
        </form>
      )}
    </>
  );
}
