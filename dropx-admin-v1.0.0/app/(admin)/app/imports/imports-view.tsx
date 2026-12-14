"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { ArrowRight, FileUp, LoaderCircle, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, messageForError } from "@/lib/api-client";
import type { ImportDocument, Page } from "@/lib/pedago-types";
import { useApiResource } from "@/lib/use-api-resource";

const labels: Record<string, string> = {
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

export function ImportsView() {
  const router = useRouter();
  const { user, classes, selectedClassId, selectedClass, setSelectedClassId } = useSession();
  const inputRef = useRef<HTMLInputElement>(null);
  const query = selectedClassId ? `?classe=${encodeURIComponent(selectedClassId)}` : "";
  const { data, loading, error, reload } = useApiResource<Page<ImportDocument>>(`imports/${query}`);
  const pendingDirectorReview = (data?.results ?? []).filter((item) =>
    ["READY_FOR_REVIEW", "NEEDS_REVIEW"].includes(item.etat),
  );
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return;
    setBusy(true);
    setActionError("");
    try {
      const form = new FormData();
      form.set("fichier", file);
      if (selectedClassId) form.set("classe_cible_id", selectedClassId);
      const created = await apiRequest<ImportDocument>("imports/", { method: "POST", body: form });
      if (created.etat === "CONFIRMED") {
        setActionError("Ce PDF identique est déjà publié pour cette classe. Pour mettre le planning à jour, exportez puis envoyez le nouveau PDF modifié; la version publiée sera conservée dans l’historique.");
        setFile(null);
        if (inputRef.current) inputRef.current.value = "";
        reload();
        return;
      }
      router.push(`/app/imports/${created.id}`);
    } catch (cause) {
      setActionError(messageForError(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Imports de planning"
        description="Déposez un PDF, vérifiez les données extraites et publiez une version après revue."
        actions={
          <Button variant="outline" size="sm" onClick={reload}>
            <RefreshCw className="h-3.5 w-3.5" />
            Actualiser
          </Button>
        }
      />
      {user?.role === "DIRECTEUR" && pendingDirectorReview.length > 0 && (
        <Card className="mt-4 border-l-4 border-l-warning">
          <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="font-semibold">
                {pendingDirectorReview.length} planning(s) en attente de votre confirmation
              </p>
              <p className="mt-1 text-sm text-muted-foreground">
                Ouvrez une revue, vérifiez la classe, les séances, les modules et les enseignants, puis confirmez la programmation.
              </p>
            </div>
            <Link
              href={`/app/imports/${pendingDirectorReview[0].id}`}
              className="inline-flex h-8 shrink-0 items-center justify-center gap-2 rounded-lg bg-primary px-3 text-xs font-medium text-primary-foreground transition-colors hover:bg-primary-600"
            >
              Ouvrir la prochaine revue <ArrowRight className="h-4 w-4" />
            </Link>
          </CardContent>
        </Card>
      )}
      <div className="mt-5 grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(320px,0.8fr)]">
        <Card>
          <CardHeader>
            <CardTitle>Nouveau planning</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              PDF uniquement · 10 Mo maximum · l’analyse est réalisée par le backend.
            </p>
          </CardHeader>
          <CardContent>
            <form className="space-y-4" onSubmit={upload}>
              <input
                ref={inputRef}
                className="sr-only"
                type="file"
                accept="application/pdf,.pdf"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              />
              <button
                type="button"
                onClick={() => inputRef.current?.click()}
                className="flex min-h-28 w-full flex-col items-center justify-center rounded-xl border border-dashed border-primary/35 bg-primary/[0.025] p-5 text-center transition-colors hover:border-primary hover:bg-primary/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <FileUp className="h-6 w-6 text-primary" />
                <span className="mt-2 text-sm font-semibold">
                  {file?.name ?? "Choisir un fichier PDF"}
                </span>
                <span className="mt-1 text-xs text-muted-foreground">
                  {file
                    ? `${Math.ceil(file.size / 1024)} Ko · prêt à envoyer`
                    : "La classe sélectionnée sera proposée à l’analyse."}
                </span>
              </button>
              {actionError && (
                <p
                  role="alert"
                  className="rounded-lg border border-destructive/25 bg-destructive/5 p-3 text-sm text-destructive"
                >
                  {actionError}
                </p>
              )}
              <div className="flex flex-wrap items-center justify-between gap-3">
                {user?.role === "ADMIN_PLATEFORME" ? (
                  <div className="min-w-64 flex-1">
                    <Select label="Classe cible" required value={selectedClassId} onChange={(event) => setSelectedClassId(event.target.value)}>
                      <option value="">Choisir une classe</option>
                      {classes.map((item) => <option key={item.id} value={item.id}>{item.nom} · {item.promotion}</option>)}
                    </Select>
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    Classe cible : <span className="font-medium text-foreground">{selectedClass?.nom ?? "à déterminer par le serveur"}</span>
                  </p>
                )}
                <Button
                  type="submit"
                  isLoading={busy}
                  disabled={
                    !file || busy || (user?.role === "ADMIN_PLATEFORME" && !selectedClassId) || file.type !== "application/pdf" || file.size > 10 * 1024 * 1024
                  }
                >
                  <FileUp className="h-4 w-4" />
                  Envoyer pour analyse
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>À savoir</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm leading-relaxed text-muted-foreground">
            <p>
              Le PDF est analysé par les services configurés sur le backend. Une analyse terminée
              reste une proposition : les séances, enseignants et modules doivent être vérifiés.
            </p>
            <p>
              La confirmation crée une version de planning. Les personnes concernées verront alors
              le programme officiel de leur classe.
            </p>
            <p>
              Pour corriger une semaine déjà publiée, envoyez le PDF modifié pour la même classe. Si la semaine est officielle, le Directeur confirme la nouvelle version avec un motif; l’ancienne version et les signatures restent protégées.
            </p>
            <p>
              Un PDF strictement identique déjà publié est reconnu comme doublon. Il faut sélectionner le fichier actualisé contenant le nouveau cours du vendredi.
            </p>
          </CardContent>
        </Card>
      </div>
      <Card className="mt-5">
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle>Historique des imports</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              {selectedClass?.nom ?? "Imports visibles selon votre périmètre"}
            </p>
          </div>
          <Badge variant="outline">{data?.count ?? 0}</Badge>
        </CardHeader>
        <CardContent className="space-y-2.5">
          {error && (
            <p role="alert" className="rounded-lg bg-destructive/5 p-3 text-sm text-destructive">
              {error}
            </p>
          )}
          {loading && (
            <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
              <LoaderCircle className="h-4 w-4 animate-spin" />
              Chargement de l’historique…
            </div>
          )}
          {!loading && !error && (data?.results ?? []).length === 0 && (
            <p className="py-10 text-center text-sm text-muted-foreground">
              Aucun import pour cette classe.
            </p>
          )}
          {(data?.results ?? []).map((item) => (
            <Link
              key={item.id}
              href={`/app/imports/${item.id}`}
              className="flex flex-col gap-2 rounded-lg border border-border p-3 transition-colors hover:border-primary/30 hover:bg-muted/30 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold">
                  {user?.role === "DIRECTEUR" && ["READY_FOR_REVIEW", "NEEDS_REVIEW"].includes(item.etat)
                    ? "Planning à vérifier et confirmer"
                    : item.identification || `Document ${item.id.slice(0, 8)}`}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {new Date(item.created_at).toLocaleString("fr-FR")} ·{" "}
                  {item.score == null
                    ? item.etat === "UPLOADED"
                      ? "En attente de traitement"
                      : item.etat === "ANALYSING"
                        ? "Analyse en cours"
                        : "Confiance non disponible"
                    : `Confiance ${Math.round(item.score * 100)} %`}
                </p>
              </div>
              <span className="flex items-center gap-2">
                <Badge
                  variant={
                    item.etat === "CONFIRMED"
                      ? "success"
                      : item.etat === "BLOCKED" || item.etat === "FAILED"
                        ? "destructive"
                        : "warning"
                  }
                >
                  {user?.role === "DIRECTEUR" && ["READY_FOR_REVIEW", "NEEDS_REVIEW"].includes(item.etat)
                    ? "À valider par vous"
                    : labels[item.etat] ?? item.etat}
                </Badge>
                {user?.role === "DIRECTEUR" && ["READY_FOR_REVIEW", "NEEDS_REVIEW"].includes(item.etat)
                  ? <span className="text-xs font-semibold text-primary">Ouvrir et confirmer</span>
                  : <ArrowRight className="h-4 w-4 text-muted-foreground" />}
              </span>
            </Link>
          ))}
        </CardContent>
      </Card>
    </>
  );
}
